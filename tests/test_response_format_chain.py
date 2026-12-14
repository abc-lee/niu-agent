"""链式集成：探测结论 → 写档 → 运行时解析（终审 F5）。

三条链路端到端串起来（全 mock，禁真实 LLM）：
1. bg 探测判出 json_schema → 写入器落盘 → `get_llm_config(use_lightrag_config=True)`
   读回 → `_resolve_response_format` 真的按该档构造，且 `allowed_openai_params` 放行
   response_format（否则档位写了但 provider 侧仍被拦）；
2. 降级结论（supported + prompt_only，共用核心对一切失败的返回形态）→ 文件一字不改、
   既有 json_schema 档位照常生效（一次瞬时失败不得清掉已验证档位）；
3. 写档不得抹掉主段 deny（F1 回归锁）：`lightrag_llm.model=""` 时 caps 走两段合并、
   deny 取并集，否则 K3/o1 类模型每次提取重发 temperature → 400。

禁真实 LLM：探测核心全程打桩；配置读写全部走 tmp_path（读侧 `niu_api.config.CONFIG_PATH`、
写侧 store 的 USER_CONFIG_PATH/NAMED_CONFIGS_PATH 三处重定向）。
"""

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import niu_api.compat as compat
import niu_api.config as niu_config
import niu_api.internal.response_format_mode_store as rf_store
from niu_api.internal.lightrag_manager import _resolve_response_format
from niu_api.llm_proxy import get_llm_config

MAIN_LLM = {
    "model": "main-m",
    "apiKey": "main-key",
    "apiBase": "https://gw-main/v1",
    "type": "openai",
}

# 真实用户配置文件（硬门禁对象）：测试一旦漏了路径隔离，这里直接红，
# 而不是把伪造档位/deny 悄悄落到用户配置里。
_REAL_CONFIG_FILES = (
    Path.home() / ".niu" / "config" / "user-config.json",
    Path.home() / ".niu" / "config" / "llm-configs.json",
)


def _real_config_fingerprint() -> dict:
    """真实配置的 (size, mtime_ns, sha256) 指纹；文件缺失记 None。"""
    finger: dict = {}
    for path in _REAL_CONFIG_FILES:
        try:
            raw = path.read_bytes()
            finger[str(path)] = {
                "size": len(raw),
                "mtime_ns": path.stat().st_mtime_ns,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        except FileNotFoundError:
            finger[str(path)] = None
    return finger


@pytest.fixture(scope="module", autouse=True)
def real_user_config_untouched():
    """模块级硬门禁：本文件跑前/跑后真实用户配置必须一字未动。"""
    before = _real_config_fingerprint()
    yield
    after = _real_config_fingerprint()
    assert after == before, (
        "测试改动了真实 ~/.niu/config —— 配置路径隔离失效：\n"
        f"跑前: {before}\n跑后: {after}"
    )


@pytest.fixture(autouse=True)
def tmp_config(monkeypatch, tmp_path):
    """autouse：每个用例都强制重定向配置路径（读侧 + 写侧两处常量）。"""
    monkeypatch.setattr(niu_config, "CONFIG_PATH", str(tmp_path / "user-config.json"))
    monkeypatch.setattr(rf_store, "USER_CONFIG_PATH", tmp_path / "user-config.json")
    monkeypatch.setattr(rf_store, "NAMED_CONFIGS_PATH", tmp_path / "llm-configs.json")
    assert str(niu_config.CONFIG_PATH).startswith(str(tmp_path))
    assert str(rf_store.USER_CONFIG_PATH).startswith(str(tmp_path))
    assert str(rf_store.NAMED_CONFIGS_PATH).startswith(str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    """上下文形式的 TestClient：非上下文模式下请求一返回事件循环就关，
    create_task 出去的后台探测会连同档位写入一起被取消。"""
    app = FastAPI()
    app.include_router(compat.router)
    with TestClient(app) as test_client:
        yield test_client


def _write_config(tmp_path, llm=None, lightrag_llm=None):
    data = {
        "llm": dict(MAIN_LLM) if llm is None else llm,
        "lightrag_llm": {"model": "", "apiBase": ""} if lightrag_llm is None else lightrag_llm,
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _wait_for(predicate, timeout=3.0, interval=0.02) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class _StubProbe:
    """打桩共用探测核心（bg 端点唯一委托对象）：记录 config，置 done 事件。"""

    def __init__(self, mode, result="supported"):
        self.result = result
        self.mode = mode
        self.configs: list[dict] = []
        self.done = threading.Event()

    async def __call__(self, config):
        self.configs.append(dict(config))
        self.done.set()
        return {"result": self.result, "mode": self.mode, "reason": "", "raw_response": ""}


def _trigger_bg(client):
    resp = client.post("/api/probe-response-format-bg")
    assert resp.status_code == 200
    assert resp.json() == {"triggered": True}


def test_bg_write_then_runtime_resolves(client, monkeypatch, tmp_config):
    """探测 → 写档 → 运行时解析的整条链：json_schema 落盘后运行时真的发送该档。"""
    path = _write_config(tmp_config)
    stub = _StubProbe(mode="json_schema")
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    _trigger_bg(client)
    assert stub.done.wait(3.0), "后台探测未运行"
    assert _wait_for(
        lambda: (_read(path)["lightrag_llm"].get("capabilities") or {}).get("response_format_mode")
        == "json_schema"
    ), "探测结论未落盘"

    cfg = get_llm_config(use_lightrag_config=True)
    rf = _resolve_response_format(cfg)
    assert rf is not None and rf["type"] == "json_schema", "档位写了但运行时读不到"
    assert "response_format" in (cfg["litellm_kwargs"]["allowed_openai_params"] or []), \
        "档位写入必须同次放行 allowed_openai_params，否则 provider 侧仍被拦"

    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["model"] == "main-m" and caps["api_base"] == "https://gw-main/v1", \
        "继承分支写入的绑定必须与运行时有效 (model, api_base) 同源"


def test_prompt_only_result_keeps_existing_tier(client, monkeypatch, tmp_config):
    """降级结论（supported + prompt_only = 共用核心对一切失败的返回形态）不写不改：
    既有 json_schema 档位与 allowed_openai_params 全部原样，运行时照旧按该档出站。"""
    path = _write_config(tmp_config, lightrag_llm={
        "model": "",
        "apiBase": "",
        "litellm_kwargs": {"allowed_openai_params": ["response_format"]},
        "capabilities": {
            "model": "main-m",
            "api_base": "https://gw-main/v1",
            "response_format_mode": "json_schema",
            "probed_at": "2026-01-01T00:00:00",
        },
    })
    before = path.read_bytes()
    stub = _StubProbe(mode="prompt_only")
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    _trigger_bg(client)
    assert stub.done.wait(3.0), "后台探测未运行"
    _wait_for(lambda: False, timeout=0.5)  # 写入紧跟探测返回，0.5s 足够暴露

    assert path.read_bytes() == before, "prompt_only 改写了文件 = 一次瞬时失败清掉已验证档位"
    rf = _resolve_response_format(get_llm_config(use_lightrag_config=True))
    assert rf is not None and rf["type"] == "json_schema", "既有档位必须继续生效"


def test_deny_survives_after_tier_write(client, monkeypatch, tmp_config):
    """F1 回归锁：写档器只写 {mode, model, api_base, probed_at}，继承分支若整块替换 caps
    就会抹掉主段 deny；合并语义下 deny 取并集，写档后必须还在。"""
    main_llm = dict(MAIN_LLM)
    main_llm["capabilities"] = {"deny": ["temperature"], "model": "main-m",
                               "api_base": "https://gw-main/v1"}
    path = _write_config(tmp_config, llm=main_llm, lightrag_llm={"model": "", "apiBase": ""})
    stub = _StubProbe(mode="json_schema")
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    _trigger_bg(client)
    assert stub.done.wait(3.0), "后台探测未运行"
    assert _wait_for(
        lambda: (_read(path)["lightrag_llm"].get("capabilities") or {}).get("response_format_mode")
        == "json_schema"
    ), "探测结论未落盘"

    cfg = get_llm_config(use_lightrag_config=True)
    caps = cfg.get("capabilities") or {}
    assert "temperature" in (caps.get("deny") or []), \
        "写档抹掉了主段 deny → 推理模型每次提取重发 temperature（400）"
    assert caps.get("response_format_mode") == "json_schema"
    assert _read(path)["llm"]["capabilities"]["deny"] == ["temperature"], "主段 deny 不得被写侧改动"

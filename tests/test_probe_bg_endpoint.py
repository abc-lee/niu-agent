"""后台探测端点 POST /api/probe-response-format-bg（plan 2026-12-14-save-not-gated-by-probe T4）。

覆盖：探测对象 = 后端**已保存**的有效配置（lightrag 继承 / customized 独立模型）、
立即返回 {triggered: true}（不等探测）、仅 result=="supported" 才写 capabilities、
probe_timeout 既不写新档位也不降级既有档位、expect_model/expect_api_base = 探测起点的有效值、
打桩共用核心 `probe_response_format_config` 即生效（禁两处实现）。

禁真实 LLM：探测核心全程打桩，不发任何请求；配置读写全部走 tmp_path。
"""
import asyncio
import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import niu_api.compat as compat
import niu_api.config as niu_config
import niu_api.internal.response_format_mode_store as rf_store

MAIN_LLM = {
    "model": "main-m",
    "apiKey": "main-key",
    "apiBase": "https://gw-main/v1",
    "type": "openai",
}


@pytest.fixture
def tmp_config(monkeypatch, tmp_path):
    """把 user-config.json 与档位写入器的路径常量重定向到 tmp_path（不碰真实 ~/.niu/config）。"""
    monkeypatch.setattr(niu_config, "CONFIG_PATH", str(tmp_path / "user-config.json"))
    monkeypatch.setattr(rf_store, "USER_CONFIG_PATH", tmp_path / "user-config.json")
    monkeypatch.setattr(rf_store, "NAMED_CONFIGS_PATH", tmp_path / "llm-configs.json")
    return tmp_path


@pytest.fixture
def client():
    """共享 portal 的 TestClient。

    必须用上下文形式：非上下文模式下每个请求各起一个 portal，请求一返回就关闭其事件循环，
    create_task 出去的后台任务会被取消，后台链路永远跑不到。
    """
    app = FastAPI()
    app.include_router(compat.router)
    with TestClient(app) as test_client:
        yield test_client


def _write_config(tmp_path, llm=None, lightrag_llm=None):
    """写 user-config.json 桩文件并返回其路径。"""
    data = {
        "llm": dict(MAIN_LLM) if llm is None else llm,
        "lightrag_llm": {"model": "", "apiBase": ""} if lightrag_llm is None else lightrag_llm,
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _wait_for(predicate, timeout=2.0, interval=0.02) -> bool:
    """等后台任务（跑在 portal 线程的事件循环里）把结果落地；超时返回最后一次判定。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class _StubProbe:
    """打桩共用探测核心：记录收到的 config，可注入延时/结果，结束时置事件（跨线程可读）。"""

    def __init__(self, result="supported", mode="json_schema", delay=0.0):
        self.result = result
        self.mode = mode
        self.delay = delay
        self.configs = []
        self.done = threading.Event()

    async def __call__(self, config):
        self.configs.append(dict(config))
        if self.delay:
            await asyncio.sleep(self.delay)
        self.done.set()
        return {"result": self.result, "mode": self.mode, "reason": "", "raw_response": ""}


class _StubWriter:
    """打桩档位写入器：按真实签名收参数，便于断言 expect_model/expect_api_base。"""

    def __init__(self):
        self.calls = []

    def __call__(self, mode, *, lightrag=True, config_path=None,
                 expect_model=None, expect_api_base=None):
        self.calls.append({
            "mode": mode,
            "lightrag": lightrag,
            "expect_model": expect_model,
            "expect_api_base": expect_api_base,
        })
        return True


def _post_bg(client):
    return client.post("/api/probe-response-format-bg")


def test_bg_reads_effective_config_including_inheritance(client, monkeypatch, tmp_config):
    """探测对象 = 已保存的有效配置：lightrag_llm.model="" → model/apiKey/apiBase 全继承主段
    （lightrag_llm.apiBase 是孤儿值，有效网关必须取主段），前端不参与拼装。"""
    _write_config(tmp_config, lightrag_llm={"model": "", "apiBase": "https://orphan-gw/v1"})
    stub = _StubProbe()
    # 全程 monkeypatch（with-patch 会在请求返回时就还原，后台任务随后调到真实核心）
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    resp = _post_bg(client)
    assert resp.status_code == 200
    assert resp.json() == {"triggered": True}
    assert stub.done.wait(2.0), "后台探测未运行"
    assert len(stub.configs) == 1, "一次触发只探测一次"
    cfg = stub.configs[0]
    assert cfg["model"] == "main-m"
    assert cfg["apibase"] == "https://gw-main/v1", "有效网关取错段 = 探测对象 ≠ 运行时对象"
    assert cfg["apikey"] == "main-key"


def test_bg_writes_capabilities_only_on_supported(client, monkeypatch, tmp_config):
    """supported → 档位写进 lightrag_llm.capabilities；非 supported（model_rejected + mode=None）
    → 写入器一次也不调（失败不写、也不降级既有档位）。"""
    path = _write_config(tmp_config)
    writer = _StubWriter()
    monkeypatch.setattr(rf_store, "write_response_format_mode", writer)

    ok_stub = _StubProbe(result="supported", mode="json_schema")
    monkeypatch.setattr(compat, "probe_response_format_config", ok_stub)
    assert _post_bg(client).json() == {"triggered": True}
    assert _wait_for(lambda: len(writer.calls) == 1), "supported 结论必须落进 capabilities"
    assert writer.calls[0]["mode"] == "json_schema"
    assert writer.calls[0]["lightrag"] is True
    assert _read(path)["lightrag_llm"].get("capabilities") is None, "写入器被打桩，文件不该被动"

    baseline = len(writer.calls)
    fail_stub = _StubProbe(result="model_rejected", mode=None)
    monkeypatch.setattr(compat, "probe_response_format_config", fail_stub)
    assert _post_bg(client).json() == {"triggered": True}
    assert fail_stub.done.wait(2.0)
    _wait_for(lambda: False, timeout=0.5)  # 写入在同一协程内紧跟探测返回，0.5s 足够暴露
    assert len(writer.calls) == baseline, "非 supported 结论不得写档位"


def test_bg_does_not_write_on_probe_timeout(client, monkeypatch, tmp_config):
    """probe_timeout（mode=None）→ 不写新档位，也不降级/清除既有档位。"""
    path = _write_config(tmp_config, lightrag_llm={
        "model": "",
        "apiBase": "",
        "capabilities": {
            "model": "main-m",
            "api_base": "https://gw-main/v1",
            "response_format_mode": "json_schema",
            "probed_at": "2026-01-01T00:00:00",
        },
    })
    before = _read(path)
    writer = _StubWriter()
    monkeypatch.setattr(rf_store, "write_response_format_mode", writer)
    stub = _StubProbe(result="probe_timeout", mode=None)
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    assert _post_bg(client).json() == {"triggered": True}
    assert stub.done.wait(2.0)
    _wait_for(lambda: False, timeout=0.5)

    assert writer.calls == [], "超时结论不得进写入器"
    assert _read(path) == before, "超时不得改写/清掉既有档位"


def test_bg_customized_section_also_updated(client, monkeypatch, tmp_config):
    """customized（lightrag_llm 有独立入库模型）不被特殊对待：读该段有效配置探测，
    档位写进 lightrag_llm 段（绑该独立模型），主 llm 段不受影响。"""
    path = _write_config(
        tmp_config,
        llm=dict(MAIN_LLM),
        lightrag_llm={
            "model": "lw-m",
            "apiKey": "lw-key",
            "apiBase": "https://gw-lw/v1",
            "type": "openai",
        },
    )
    stub = _StubProbe(result="supported", mode="json_object")
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    assert _post_bg(client).json() == {"triggered": True}
    assert stub.done.wait(2.0)

    assert stub.configs[0]["model"] == "lw-m"
    assert stub.configs[0]["apibase"] == "https://gw-lw/v1"
    assert _wait_for(lambda: "response_format_mode" in (_read(path)["lightrag_llm"].get("capabilities") or {}))
    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["response_format_mode"] == "json_object"
    assert caps["model"] == "lw-m" and caps["api_base"] == "https://gw-lw/v1"
    assert "response_format_mode" not in (_read(path)["llm"].get("capabilities") or {}), "档位串到主段"


def test_bg_returns_immediately(client, monkeypatch, tmp_config):
    """立即返回：探测要 1s，端点也必须 <0.5s 返回（保存不被探测阻断的前提）。

    必须带 tmp_config：supported 结论会经真实写入器落盘，不隔离就写进用户真实配置。
    """
    stub = _StubProbe(result="supported", mode="json_schema", delay=1.0)
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    started = time.monotonic()
    resp = _post_bg(client)
    elapsed = time.monotonic() - started

    assert resp.status_code == 200
    assert resp.json() == {"triggered": True}
    assert elapsed < 0.5, f"端点等了探测（{elapsed:.2f}s）= 保存又被阻断了"
    assert stub.done.wait(3.0), "返回后台任务还得继续跑完"


def test_bg_passes_expect_model_and_api_base_to_writer(client, monkeypatch, tmp_config):
    """漂移守卫传参 = 探测起点的有效值（继承后的主段 model/apiBase，而非段内孤儿 apiBase）。"""
    _write_config(tmp_config, lightrag_llm={"model": "", "apiBase": "https://orphan-gw/v1"})
    writer = _StubWriter()
    monkeypatch.setattr(rf_store, "write_response_format_mode", writer)
    stub = _StubProbe(result="supported", mode="json_schema")
    monkeypatch.setattr(compat, "probe_response_format_config", stub)

    assert _post_bg(client).json() == {"triggered": True}
    assert _wait_for(lambda: len(writer.calls) == 1)

    call = writer.calls[0]
    assert call["expect_model"] == "main-m"
    assert call["expect_api_base"] == "https://gw-main/v1"
    assert call["mode"] == "json_schema"
    assert call["lightrag"] is True


def test_bg_uses_shared_core_not_duplicate(client, monkeypatch, tmp_config):
    """打桩 probe_response_format_config 即生效：bg 端点必须委托同一核心，
    不得复制探测逻辑（自带 LiteLLMSession 会话即炸）。"""
    _write_config(tmp_config)

    class _NoSelfProbeSession:
        def __init__(self, *args, **kwargs):
            raise AssertionError("bg 端点自带探测逻辑 = 两处实现")

    writer = _StubWriter()
    stub = _StubProbe(result="supported", mode="json_object")
    monkeypatch.setattr(rf_store, "write_response_format_mode", writer)
    monkeypatch.setattr(compat, "probe_response_format_config", stub)
    monkeypatch.setattr("agent.generic.litellm_adapter.LiteLLMSession", _NoSelfProbeSession)

    assert _post_bg(client).json() == {"triggered": True}
    assert stub.done.wait(2.0)
    assert len(stub.configs) == 1
    assert _wait_for(lambda: len(writer.calls) == 1)
    assert writer.calls[0]["mode"] == "json_object", "档位来自共用核心的结论"

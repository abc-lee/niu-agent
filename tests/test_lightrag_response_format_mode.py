"""运行时档位只读 capabilities（plan 2026-12-14-save-not-gated-by-probe T2）。

覆盖：`_resolve_response_format` 只认段内 `capabilities.response_format_mode`（model + api_base
双绑，任一不符即判废）；旧 `litellm_kwargs.response_format_mode` 与旧 `allowed_openai_params`
兼容升级分支一律失效（存量配置换模型/换网关自动判废，不再被当成已验证档位）；customized
（独立入库模型）段读自身 caps；`lightrag_llm.model=""` 继承主段连接时仍命中写进 lightrag_llm
段的 caps（走真 `get_llm_config`）；`_strip_response_format_mode` 仍只剔旧 kwargs 档位键
（防项目自定义字段透传给 provider）。

禁真实 LLM：只调纯函数 + tmp 配置桩，不发任何请求。
"""

import json

from niu_api.internal.lightrag_manager import (
    _resolve_response_format,
    _strip_response_format_mode,
)

MODEL = "glm-4-plus"
APIBASE = "https://gw.example.com/v1"

# 旧 kwargs 档位：当前机器存量配置的真实形态（探测结论曾写进 litellm_kwargs）。
# 各判废用例都带上它——既贴近存量，也确保「只看 capabilities」这条改动本身被测到
# （只给 caps 的用例在旧实现下同样返回 None，抓不到回归）。
LEGACY_KWARGS = {"response_format_mode": "json_schema"}


def _caps(mode: str, model: str = MODEL, api_base: str = APIBASE) -> dict:
    """`write_response_format_mode` 落盘后的段内 capabilities 形状。"""
    return {
        "model": model,
        "api_base": api_base,
        "response_format_mode": mode,
        "probed_at": "2026-12-14T00:00:00",
    }


def _config(model: str = MODEL, apibase: str = APIBASE, capabilities=None, litellm_kwargs=None) -> dict:
    """`get_llm_config(use_lightrag_config=True)` 的返回形状（键已小写化）。"""
    config = {
        "type": "openai",
        "apikey": "test-key",
        "model": model,
        "apibase": apibase,
        "reasoning_effort": "",
    }
    if capabilities is not None:
        config["capabilities"] = capabilities
    if litellm_kwargs is not None:
        config["litellm_kwargs"] = litellm_kwargs
    return config


def test_caps_mode_used_when_model_and_apibase_match():
    """双绑命中 → 按档位构造；prompt_only 是「不发档位」的结论，不是可发送档位。"""
    rf = _resolve_response_format(_config(capabilities=_caps("json_schema"), litellm_kwargs=LEGACY_KWARGS))
    assert rf is not None
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "keyword_extraction"
    assert rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"]["additionalProperties"] is False

    assert _resolve_response_format(_config(capabilities=_caps("json_object"))) == {"type": "json_object"}
    assert _resolve_response_format(_config(capabilities=_caps("prompt_only"))) is None


def test_legacy_kwargs_mode_without_caps_is_ignored():
    """当前机器存量配置（只有旧 kwargs 档位、无 capabilities）→ 不发 response_format。"""
    assert _resolve_response_format(_config(litellm_kwargs=dict(LEGACY_KWARGS))) is None
    # 白名单里留着 "response_format"（旧版写入）也不例外
    assert _resolve_response_format(
        _config(litellm_kwargs={"response_format_mode": "json_object", "allowed_openai_params": ["response_format"]})
    ) is None


def test_model_change_drops_mode():
    """capabilities 绑的是旧 model → 换模型后档位判废（旧 kwargs 档位不得放行）。"""
    for kwargs in (None, dict(LEGACY_KWARGS)):
        config = _config(model="new-model", capabilities=_caps("json_schema", model=MODEL), litellm_kwargs=kwargs)
        assert _resolve_response_format(config) is None


def test_apibase_change_drops_mode():
    """model 相同但网关（apibase）变了 → 档位判废：绑的是网关，不只是模型名。"""
    other_base = "https://other.example.com/v1"
    for kwargs in (None, dict(LEGACY_KWARGS)):
        config = _config(apibase=other_base, capabilities=_caps("json_object", api_base=APIBASE), litellm_kwargs=kwargs)
        assert _resolve_response_format(config) is None


def test_customized_section_still_uses_own_caps():
    """customized（独立入库模型）：档位绑在该段自己的 model/网关 → 命中；绑主段连接则判废。"""
    own_model, own_base = "custom-m", "https://custom.example.com/v1"
    hit = _config(
        model=own_model,
        apibase=own_base,
        capabilities=_caps("json_object", model=own_model, api_base=own_base),
        litellm_kwargs=LEGACY_KWARGS,
    )
    assert _resolve_response_format(hit) == {"type": "json_object"}

    stale = _config(model=own_model, apibase=own_base, capabilities=_caps("json_object", model=MODEL, api_base=APIBASE))
    assert _resolve_response_format(stale) is None


def test_legacy_allowed_openai_params_branch_removed():
    """旧升级分支（`allowed_openai_params` 含 response_format ⇒ 默认 json_schema 档）已删除：
    白名单只用于 provider 侧放行，不再凭空造出档位。"""
    assert _resolve_response_format(
        _config(litellm_kwargs={"allowed_openai_params": ["response_format", "temperature"]})
    ) is None
    # 绑定不符时也不得经白名单复活档位
    assert _resolve_response_format(
        _config(
            model="new-model",
            capabilities=_caps("json_schema", model=MODEL),
            litellm_kwargs={"allowed_openai_params": ["response_format"]},
        )
    ) is None


def test_inherited_model_reads_lightrag_capabilities(tmp_path, monkeypatch):
    """`lightrag_llm.model=""`（默认配置）：运行时 model/apibase 继承主 llm 段，档位写在 lightrag_llm 段
    capabilities —— 继承分支必须把它带到运行时并命中双绑（旧 kwargs 档位档不同，证明生效的是 caps）。"""
    user_config = {
        "llm": {"model": MODEL, "apiBase": APIBASE, "apiKey": "test-key", "presetId": ""},
        "lightrag_llm": {
            "model": "",
            "apiBase": "",
            "capabilities": _caps("json_schema"),
            "litellm_kwargs": {"response_format_mode": "json_object"},
        },
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(user_config, ensure_ascii=False), encoding="utf-8")

    import niu_api.config as cfg_mod

    monkeypatch.setattr(cfg_mod, "CONFIG_PATH", str(path))
    from niu_api.llm_proxy import get_llm_config

    config = get_llm_config(use_lightrag_config=True)
    # 先钉继承真值：读空/读错段时不让用例假通过
    assert (config.get("model"), config.get("apibase")) == (MODEL, APIBASE)

    rf = _resolve_response_format(config)
    assert rf is not None and rf["type"] == "json_schema"


def test_strip_removes_legacy_kwargs_mode_only():
    """旧档位键仍必须剔掉（防透传给 provider）；其它 kwargs 原样保留，且不修改原 config。"""
    config = _config(
        capabilities=_caps("json_schema"),
        litellm_kwargs={
            "response_format_mode": "json_object",
            "allowed_openai_params": ["response_format"],
            "thinking": {"type": "enabled"},
        },
    )
    stripped = _strip_response_format_mode(config)
    kwargs = stripped.get("litellm_kwargs") or {}
    assert "response_format_mode" not in kwargs
    assert kwargs["allowed_openai_params"] == ["response_format"]
    assert kwargs["thinking"] == {"type": "enabled"}
    # 无档位键 → 原样返回同一对象（不复制：_get_litellm_session 缓存键依赖同对象语义）
    plain = _config(capabilities=_caps("json_object"))
    assert _strip_response_format_mode(plain) is plain
    assert _strip_response_format_mode(_config(litellm_kwargs={"thinking": {"type": "enabled"}}))["litellm_kwargs"] == {"thinking": {"type": "enabled"}}
    # 无副作用：原 config 保持原样
    assert config["litellm_kwargs"]["response_format_mode"] == "json_object"

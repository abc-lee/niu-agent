"""response_format 探测（合作式有界）单元测试（plan 2026-12-14-save-not-gated-by-probe T3）。

覆盖：
- 预算常量：PROBE_MAX_TOKENS=1024 / PROBE_SAMPLES=2 / PROBE_TOTAL_BUDGET_SECONDS=20
- 提示词：合作式（直接要 {"verdict":"SCHEMA_ENFORCED"}，不再「写海洋句子 + 禁止 JSON」对抗式）
- 采样：单档 PROBE_SAMPLES 次、零重试（限流/超时/基础设施错误即刻返回该档结果，不 sleep 重发）
- 总预算：超预算立即 result="probe_timeout" + mode=None（不写档位、不降级既有档位、不发第二条请求）
- 降级链：任何探测错误一律继续降级，最终 supported + prompt_only（不阻断保存）
- 核心 `probe_response_format_config(config)`：不接收 Request，纯配置进、结果出
- adapter：`probe_mode` 会话零内部重试（流错误不重试、不走 socket 非流式兜底）

禁真实 LLM：全程 mock LiteLLMSession / litellm.completion，不发任何网络请求。
运行时档位只读 capabilities 的用例在 tests/test_lightrag_response_format_mode.py。
"""
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from niu_api.compat import (
    PROBE_MAX_TOKENS,
    PROBE_SAMPLES,
    PROBE_TOTAL_BUDGET_SECONDS,
    _build_probe_messages,
    _build_probe_response_format_json_object,
    _build_probe_response_format_json_schema,
    _classify_probe_response_tier1,
    _classify_probe_response_tier2,
    _probe_tier_samples_async,
    probe_response_format,
    probe_response_format_config,
)

BASE_CFG = {
    "apikey": "test-key",
    "apibase": "https://test.example.com",
    "model": "test-model",
    "type": "openai",
    "litellm_kwargs": {},
}

VERDICT_JSON = '{"verdict": "SCHEMA_ENFORCED"}'


def _cfg(**overrides) -> dict:
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in BASE_CFG.items()}
    cfg.update(overrides)
    return cfg


class _Resp:
    """假 MockResponse（探测只读 stream_error/error_msg/content）。"""

    def __init__(self, content: str = "", stream_error: bool = False, error_msg: str = ""):
        self.content = content
        self.stream_error = stream_error
        self.error_msg = error_msg
        self.thinking = ""


def _chat_returning(text: str):
    """假 session.chat：正常流式产出一段文本。"""

    def _chat(messages, response_format=None):
        def gen():
            yield text
            return _Resp(content=text)

        return gen()

    return _chat


def _chat_raising(exc: Exception):
    """假 session.chat：调用即抛（模拟 provider 4xx/5xx/限流/超时）。"""

    def _chat(messages, response_format=None):
        raise exc

    return _chat


def _chat_hanging(seconds: float = 1.0):
    """假 session.chat：流式挂起（网关对 response_format 请求不响应）。"""

    def _chat(messages, response_format=None):
        def gen():
            time.sleep(seconds)
            yield VERDICT_JSON
            return _Resp(content=VERDICT_JSON)

        return gen()

    return _chat


def _patch_session() -> patch:
    """把 LiteLLMSession 换成受控假类（compat 内是 call-time 局部 import，patch 模块属性即可）。"""
    return patch("agent.generic.litellm_adapter.LiteLLMSession")


def _fake_session(chat_side_effect) -> MagicMock:
    session = MagicMock()
    session.chat.side_effect = chat_side_effect
    return session


# ===== 预算常量 =====

def test_probe_budget_constants():
    """合作式有界探测的三枚常量（前端/后台端点共用同一真相源）"""
    assert PROBE_MAX_TOKENS == 1024
    assert PROBE_SAMPLES == 2
    assert PROBE_TOTAL_BUDGET_SECONDS == 20


# ===== 提示词与探测 response_format 构造 =====

def test_probe_prompt_is_cooperative():
    """提示词改合作式：直接要求 schema 的那个 JSON 对象。

    不再对抗式（写海洋句子 + 禁止输出 JSON）——旧设计把探测变成「schema 能否战胜
    prompt」，flaky 网关下同一请求时胜时败，只能靠多采样投票，单采样实测 19–214s。
    合作式提示让真支持的网关一次即过，鉴别力交给 schema/字段本身。
    """
    msgs = _build_probe_messages()
    assert len(msgs) == 1
    assert msgs[0]["role"] == "user"
    content = msgs[0]["content"]
    assert "verdict" in content
    assert "SCHEMA_ENFORCED" in content
    # OpenAI json_object 模式硬性要求 prompt 含 "json" 字样，否则直接 400
    assert "json" in content.lower()
    lowered = content.lower()
    assert "ocean" not in lowered
    assert "do not output json" not in lowered


def test_build_probe_response_format_json_schema_structure():
    """json_schema 档构造 strict schema（verdict 枚举单值）"""
    rf = _build_probe_response_format_json_schema()
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "probe_response_format"
    assert rf["json_schema"]["strict"] is True
    schema = rf["json_schema"]["schema"]
    assert schema["properties"]["verdict"]["enum"] == ["SCHEMA_ENFORCED"]
    assert schema["required"] == ["verdict"]
    assert schema["additionalProperties"] is False


def test_build_probe_response_format_json_object_structure():
    """json_object 档构造 {"type": "json_object"}"""
    rf = _build_probe_response_format_json_object()
    assert rf == {"type": "json_object"}


# ===== 响应分类（纯函数）=====

def test_classify_tier1_supported_when_verdict_schema_enforced():
    """响应是 {"verdict": "SCHEMA_ENFORCED"} → supported"""
    assert _classify_probe_response_tier1(VERDICT_JSON) == "supported"


def test_classify_tier1_supported_when_verdict_with_extra_fields():
    """响应含 verdict + 额外字段 → supported（容忍额外字段，部分厂商宽松处理 additionalProperties）"""
    assert _classify_probe_response_tier1('{"verdict": "SCHEMA_ENFORCED", "extra": "ignored"}') == "supported"


def test_classify_tier1_gateway_blocked_when_prompt_following_ok_json():
    """响应是 {"ok": true}（无 verdict）→ gateway_blocked"""
    assert _classify_probe_response_tier1('{"ok": true}') == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_plain_sentence():
    """响应是普通英文句子（网关未执行 schema）→ gateway_blocked"""
    assert _classify_probe_response_tier1(
        "Beneath the sun-dappled surface of the ocean, vibrant coral reefs teem with life."
    ) == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_wrong_verdict_value():
    """响应是 {"verdict": "WRONG"}（JSON 合法但 verdict 不匹配枚举）→ gateway_blocked"""
    assert _classify_probe_response_tier1('{"verdict": "WRONG"}') == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_plain_text():
    assert _classify_probe_response_tier1("I am doing fine.") == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_truncated_json():
    assert _classify_probe_response_tier1('{"verdict":') == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_empty():
    assert _classify_probe_response_tier1("") == "gateway_blocked"


def test_classify_tier1_gateway_blocked_when_markdown_wrapped():
    """```json 包裹 → gateway_blocked（strict schema 不会产 markdown）"""
    assert _classify_probe_response_tier1('```json\n{"verdict": "SCHEMA_ENFORCED"}\n```') == "gateway_blocked"


def test_classify_tier2_supported_when_valid_json_dict():
    """json_object 不约束字段名，合法 JSON dict 即可"""
    assert _classify_probe_response_tier2('{"foo": "bar"}') == "supported"


def test_classify_tier2_supported_when_json_with_ok_field():
    assert _classify_probe_response_tier2('{"ok": true}') == "supported"


def test_classify_tier2_gateway_blocked_when_plain_text():
    assert _classify_probe_response_tier2("I am doing fine.") == "gateway_blocked"


def test_classify_tier2_gateway_blocked_when_truncated_json():
    assert _classify_probe_response_tier2('{"ok": true}\n}') == "gateway_blocked"


def test_classify_tier2_gateway_blocked_when_empty():
    assert _classify_probe_response_tier2("") == "gateway_blocked"


# ===== 采样：PROBE_SAMPLES 次、零重试 =====

@pytest.mark.asyncio
async def test_probe_tier_sample_count_equals_probe_samples_when_all_pass():
    """该档全过才 supported，采样次数恰为 PROBE_SAMPLES"""
    mock_try = AsyncMock(return_value=("supported", VERDICT_JSON))
    result, raw = await _probe_tier_samples_async(mock_try, {"type": "json_schema"})
    assert result == "supported"
    assert raw == ""
    assert mock_try.call_count == PROBE_SAMPLES


@pytest.mark.asyncio
async def test_probe_tier_first_failure_stops_sampling_without_retry():
    """任一采样不通过 → 该档失败，立即返回，不再采样"""
    mock_try = AsyncMock(side_effect=[
        ("supported", VERDICT_JSON),
        ("gateway_blocked", "one plain sentence"),
    ])
    result, raw = await _probe_tier_samples_async(mock_try, {"type": "json_schema"})
    assert result == "gateway_blocked"
    assert raw == "one plain sentence"
    assert mock_try.call_count == 2


@pytest.mark.asyncio
async def test_probe_tier_transient_errors_are_not_retried():
    """限流/超时/基础设施错误一律不重发：探测期零内部重试，只让该档失败降级"""
    for tier_result, exc_result in (("rate_limited", "RateLimitError: 429"),
                                    ("timeout", "Timeout: 网关挂起"),
                                    ("infra_error", "AuthenticationError: 401")):
        mock_try = AsyncMock(return_value=(tier_result, exc_result))
        result, raw = await _probe_tier_samples_async(mock_try, {"type": "json_object"})
        assert result == tier_result
        assert raw == exc_result
        assert mock_try.call_count == 1


# ===== 核心：probe_response_format_config =====

@pytest.mark.asyncio
async def test_success_returns_mode_and_no_probe_key():
    """Tier 1 两次采样全过 → supported + json_schema；返回体不含 probe_key"""
    with _patch_session() as session_cls:
        session = _fake_session(_chat_returning(VERDICT_JSON))
        session_cls.return_value = session
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "json_schema"
    assert set(result) == {"result", "mode", "reason", "raw_response"}
    assert "probe_key" not in result
    # Tier 1 过即返回，不再跑 Tier 2
    assert session.chat.call_count == PROBE_SAMPLES


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [32768, None, 0])
async def test_probe_caps_max_tokens_1024(configured):
    """探测输出上限固定 PROBE_MAX_TOKENS，不再跟随用户配置透传"""
    cfg = _cfg(max_tokens=configured) if configured is not None else _cfg()
    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat_returning(VERDICT_JSON))
        result = await probe_response_format_config(cfg)

    assert result["result"] == "supported"
    sent_cfg = session_cls.call_args.kwargs["cfg"]
    assert sent_cfg["litellm_kwargs"]["max_tokens"] == PROBE_MAX_TOKENS
    assert sent_cfg["probe_mode"] is True


@pytest.mark.asyncio
async def test_timeout_returns_probe_timeout_not_supported():
    """总预算超时 → probe_timeout + mode=None（不写档位，也不降级既有档位）"""
    with _patch_session() as session_cls, \
            patch("niu_api.compat.PROBE_TOTAL_BUDGET_SECONDS", 0.2):
        session_cls.return_value = _fake_session(_chat_hanging(seconds=1.0))
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "probe_timeout"
    assert result["result"] != "supported"
    assert result["mode"] is None


@pytest.mark.asyncio
async def test_no_second_request_after_timeout():
    """超时立即返回：不得再发出第二条请求（采样计数 == 1）"""
    with _patch_session() as session_cls, \
            patch("niu_api.compat.PROBE_TOTAL_BUDGET_SECONDS", 0.2):
        session = _fake_session(_chat_hanging(seconds=1.0))
        session_cls.return_value = session
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "probe_timeout"
    assert session.chat.call_count == 1


@pytest.mark.asyncio
async def test_core_is_callable_without_request():
    """核心不接收 Request：直接 await 传 dict，结果与走 HTTP 端点一致"""
    cfg = _cfg()
    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat_returning(VERDICT_JSON))
        core_result = await probe_response_format_config(cfg)

    from fastapi import Request

    mock_request = AsyncMock(spec=Request)
    mock_request.json = AsyncMock(return_value=cfg)
    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat_returning(VERDICT_JSON))
        endpoint_result = await probe_response_format(mock_request)

    assert core_result == endpoint_result
    assert core_result["result"] == "supported"
    assert core_result["mode"] == "json_schema"


# ===== 降级链：任何探测错误都继续降级，最终 supported + prompt_only =====

@pytest.mark.asyncio
async def test_gateway_blocked_both_tiers_degrades_to_prompt_only():
    """两档都被网关静默忽略（响应非 JSON）→ supported + prompt_only（首采样失败即停该档）"""
    with _patch_session() as session_cls:
        session = _fake_session(_chat_returning("a plain sentence, no json"))
        session_cls.return_value = session
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"
    # 每档第一次不通过即停（零重试）→ 两档共 2 次请求
    assert session.chat.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("exc_cls,keyword", [
    ("RateLimitError", "rate_limited"),
    ("AuthenticationError", "infra_error"),
    ("InternalServerError", "infra_error"),
])
async def test_transient_and_infra_errors_degrade_to_prompt_only(exc_cls, keyword):
    """限流/基础设施错误不阻断：继续降级到 prompt_only，且零重发"""
    import litellm

    exc_map = {
        "RateLimitError": litellm.RateLimitError("429 rate limit", model="test-model", llm_provider="openai"),
        "AuthenticationError": litellm.AuthenticationError("401 invalid key", model="test-model", llm_provider="openai"),
        "InternalServerError": litellm.InternalServerError("500 boom", model="test-model", llm_provider="openai"),
    }
    with _patch_session() as session_cls:
        session = _fake_session(_chat_raising(exc_map[exc_cls]))
        session_cls.return_value = session
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"
    assert keyword in result["reason"]
    # 限流/基础设施错误不重发：每档只采样一次即降级
    assert session.chat.call_count == 2


@pytest.mark.asyncio
async def test_litellm_timeout_classified_and_degrades():
    """litellm.Timeout → 该档 timeout 失败（不重发）→ 降级 prompt_only"""
    import litellm

    exc = litellm.Timeout("APITimeoutError", model="test-model", llm_provider="openai")
    with _patch_session() as session_cls:
        session = _fake_session(_chat_raising(exc))
        session_cls.return_value = session
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"
    assert "Timeout" in result["reason"]
    assert session.chat.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("message,expected", [
    ("Invalid combination of reasoning_effort and thinking: high + disabled", "param_conflict"),
    ("reasoning_effort value invalid for this model", "param_conflict"),
    ("400 response_format not supported", "model_rejected"),
])
async def test_bad_request_classifies_by_keyword_and_degrades(message, expected):
    """400 按文案分 param_conflict / model_rejected——两者都只让该档失败，最终 prompt_only"""
    import litellm

    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(
            _chat_raising(litellm.BadRequestError(message, model="test-model", llm_provider="openai"))
        )
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"
    assert expected in result["reason"]


@pytest.mark.asyncio
async def test_stream_truncation_degrades_not_infra():
    """结构化输出被输出上限截断 → model_rejected → prompt_only（不是基础设施错误，不阻断保存）

    PROBE_MAX_TOKENS=1024 对长思考链模型仍可能触发 finish_reason=length，
    这条分类路径保证它只降级、不报错。
    """
    text = "structured output was incomplete (finish_reason=length); increase the output budget"

    def _chat(messages, response_format=None):
        def gen():
            if False:  # pragma: no cover
                yield ""
            return _Resp(content="", stream_error=True, error_msg=text)

        return gen()

    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat)
        result = await probe_response_format_config(_cfg())

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"


# ===== 配置校验与发送层口径 =====

@pytest.mark.asyncio
@pytest.mark.parametrize("bad_cfg", [
    {"apibase": "https://x.example.com", "model": "m"},
    {"apikey": "k", "model": "m"},
    {"apikey": "k", "apibase": "https://x.example.com"},
])
async def test_core_returns_probe_failed_without_sending_request(bad_cfg):
    """缺 apikey/apibase/model 是配置错误（不是探测错误）→ probe_failed，且不发任何请求"""
    with _patch_session() as session_cls:
        result = await probe_response_format_config(bad_cfg)

    assert result["result"] == "probe_failed"
    assert result["mode"] is None
    assert session_cls.call_count == 0


@pytest.mark.asyncio
async def test_local_gateway_exempt_from_apikey_requirement():
    """本地网关（127.0.0.1）无需 API Key：照常探测（此处全失败 → prompt_only）"""
    cfg = {"apibase": "http://127.0.0.1:19999/v1", "model": "local-model", "litellm_kwargs": {}}
    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat_raising(RuntimeError("connection refused")))
        result = await probe_response_format_config(cfg)

    assert result["result"] == "supported"
    assert result["mode"] == "prompt_only"


@pytest.mark.asyncio
async def test_probe_session_cfg_hygiene():
    """探测 cfg：probe_mode 开、sticky 头独立、剔项目自定义档位键、放行 response_format"""
    cfg = _cfg(litellm_kwargs={
        "response_format_mode": "json_schema",
        "thinking": {"type": "disabled"},
    })
    with _patch_session() as session_cls:
        session_cls.return_value = _fake_session(_chat_returning(VERDICT_JSON))
        await probe_response_format_config(cfg)

    sent_cfg = session_cls.call_args.kwargs["cfg"]
    assert sent_cfg["probe_mode"] is True
    assert sent_cfg["sticky_session_id"] == "probe-response-format"
    assert sent_cfg["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]
    assert "response_format_mode" not in sent_cfg["litellm_kwargs"]
    assert sent_cfg["litellm_kwargs"]["thinking"] == {"type": "disabled"}


# ===== HTTP 端点：只解析 + 委托（禁两处实现）=====

@pytest.mark.asyncio
async def test_endpoint_parses_body_and_delegates_to_core():
    """端点只做「解析 body + 键名归一 + 委托核心」"""
    from fastapi import Request

    body = {"apiKey": "k", "apiBase": "https://x.example.com/v1", "model": "m", "litellm_kwargs": {}}
    mock_request = AsyncMock(spec=Request)
    mock_request.json = AsyncMock(return_value=body)

    with patch("niu_api.compat.probe_response_format_config", new_callable=AsyncMock) as core:
        core.return_value = {"result": "supported", "mode": "json_schema", "reason": "", "raw_response": ""}
        result = await probe_response_format(mock_request)

    assert core.await_count == 1
    passed = core.await_args.args[0]
    assert {k.lower() for k in passed} >= {"apikey", "apibase", "model"}
    assert result["mode"] == "json_schema"


@pytest.mark.asyncio
async def test_endpoint_empty_body_delegates_saved_config():
    """空 body → 读已保存的有效配置（get_llm_config），仍委托同一个核心"""
    from fastapi import Request

    mock_request = AsyncMock(spec=Request)
    mock_request.json = AsyncMock(return_value={})

    with patch("niu_api.llm_proxy.get_llm_config") as get_config, \
            patch("niu_api.compat.probe_response_format_config", new_callable=AsyncMock) as core:
        get_config.return_value = _cfg()
        core.return_value = {"result": "probe_timeout", "mode": None, "reason": "", "raw_response": ""}
        result = await probe_response_format(mock_request)

    assert get_config.call_args.kwargs["use_lightrag_config"] is True
    assert core.await_args.args[0]["model"] == BASE_CFG["model"]
    assert result["result"] == "probe_timeout"


# ===== adapter：probe_mode 会话零内部重试 =====

def _adapter_cfg(probe_mode: bool) -> dict:
    cfg = {"apikey": "test", "apibase": "http://test", "model": "test-model", "read_timeout": 30}
    if probe_mode:
        cfg["probe_mode"] = True
    return cfg


def _count_completion_calls(probe_mode: bool, error_msg: str) -> int:
    """跑一次 chat：初始请求返回流，消费流时抛 error_msg；返回 litellm.completion 调用次数。

    探测会话必须只发一条请求（不重试、不走 socket 非流式兜底）；非探测会话保持既有重试形态。
    """
    from unittest.mock import patch as _patch

    from agent.generic.litellm_adapter import LiteLLMSession

    calls = {"n": 0}

    def mock_completion(**kwargs):
        calls["n"] += 1

        class _BrokenStream:
            """假流式响应：初始调用成功，消费流时才抛错（走 adapter 的流错误分支）。"""

            choices = None  # socket 非流式兜底分支读到即止

            def __iter__(self):
                raise RuntimeError(error_msg)

        return _BrokenStream()

    session = LiteLLMSession(cfg=_adapter_cfg(probe_mode))
    with _patch("litellm.completion", side_effect=mock_completion), \
            _patch("agent.generic.litellm_adapter.is_stop_requested", return_value=False):
        gen = session.chat(
            messages=[{"role": "user", "content": "ping"}],
            response_format={"type": "json_object"},
        )
        try:
            while True:
                next(gen)
        except StopIteration:
            pass

    return calls["n"]


def test_probe_mode_disables_adapter_retries():
    """探测会话：流错误不重试（1 次 completion）；对照组非探测会话仍重试 3 次"""
    assert _count_completion_calls(probe_mode=True, error_msg="burst protection") == 1
    assert _count_completion_calls(probe_mode=False, error_msg="burst protection") == 4


def test_probe_mode_skips_socket_non_stream_fallback():
    """探测会话：socket 错误也不发第二条请求（非流式兜底同样是重试）；对照组仍走兜底"""
    assert _count_completion_calls(probe_mode=True, error_msg="win socket 10054 reset") == 1
    assert _count_completion_calls(probe_mode=False, error_msg="win socket 10054 reset") == 2


# ===== /api/test-llm 连通性探测（另一条链路，不受本任务影响）=====

def _fake_probe_chat_gen():
    """假探测响应：产出一个文本 chunk，StopIteration value=None（无 MockResponse）。"""
    yield "ok"
    return None


@pytest.mark.asyncio
async def test_probe_uses_user_max_tokens():
    """test-llm 连通性探测（_probe_llm）用户配置 max_tokens 时透传（校验合法性）。"""
    from niu_api.compat import _probe_llm

    config = {
        "apikey": "test-key",
        "apibase": "https://test.example.com",
        "model": "test-model",
        "type": "openai",
        "max_tokens": 8192,
    }

    with patch("agent.generic.litellm_adapter.LiteLLMSession") as mock_session_class:
        mock_session = MagicMock()
        mock_session.chat.side_effect = lambda messages: _fake_probe_chat_gen()
        mock_session_class.return_value = mock_session

        success, _msg = await _probe_llm(config)

    assert success is True
    cfg = mock_session_class.call_args.kwargs["cfg"]
    assert cfg["litellm_kwargs"]["max_tokens"] == 8192


@pytest.mark.asyncio
async def test_probe_default_256_without_user_max_tokens():
    """无用户配置时保持 256（连通性探测提速，与 response_format 探测的 1024 无关）。"""
    from niu_api.compat import _probe_llm

    config = {
        "apikey": "test-key",
        "apibase": "https://test.example.com",
        "model": "test-model",
        "type": "openai",
    }

    with patch("agent.generic.litellm_adapter.LiteLLMSession") as mock_session_class:
        mock_session = MagicMock()
        mock_session.chat.side_effect = lambda messages: _fake_probe_chat_gen()
        mock_session_class.return_value = mock_session

        success, _msg = await _probe_llm(config)

    assert success is True
    cfg = mock_session_class.call_args.kwargs["cfg"]
    assert cfg["litellm_kwargs"]["max_tokens"] == 256

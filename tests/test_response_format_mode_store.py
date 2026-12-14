"""档位写入器/读取器（plan 2026-12-14-save-not-gated-by-probe T1）。

覆盖：capabilities 合并写（deny/input 保留）、串模型守卫（expect_model/expect_api_base 与文件
当前有效值不符 → 一律不写；缺绑定/非法档位/缺段同族）、生效 (model, api_base) 与
`get_llm_config` 逐条同源（lightrag.model="" 时 lightrag.apiBase 是孤儿值，交叉断言直接调它）、
lightrag_llm.model="" 继承主 model 且写进 lightrag_llm 段、prompt_only 删档位键、
原子写且不动其它段与命名合集、读侧 (model, api_base) 双绑判废、
allowed_openai_params 维护（追加/只删 response_format/幂等）、llm_proxy 继承分支透传 capabilities。

禁真实 LLM：全部走 tmp_path 文件读写（不发任何请求）。
"""

import json

from niu_api.internal.response_format_mode_store import (
    read_response_format_mode,
    write_response_format_mode,
)


def _cfg(tmp_path, data: dict):
    """写 user-config.json 桩文件，返回路径（同名重复调用＝整段覆写，用于同用例内换场景）。"""
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_write_json_schema_keeps_existing_caps_keys(tmp_path):
    """合并写：只加档位与绑定键——既有 deny/input 原样保留（防与参数 deny、vision 写侧互抹）。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "m1", "apiBase": "https://gw/v1", "presetId": ""},
        "lightrag_llm": {
            "model": "m1",
            "apiBase": "https://gw/v1",
            "capabilities": {
                "model": "m1",
                "api_base": "https://gw/v1",
                "deny": ["temperature"],
                "input": ["text"],
                "probed_at": "2026-01-01T00:00:00",
            },
        },
    })

    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True

    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["response_format_mode"] == "json_schema"
    assert caps["deny"] == ["temperature"], "deny 被抹 = 与参数可用性写侧互抹"
    assert caps["input"] == ["text"], "input 被抹 = 与 vision 写侧互抹"
    assert caps["model"] == "m1" and caps["api_base"] == "https://gw/v1"
    assert caps["probed_at"] != "2026-01-01T00:00:00"
    # 档位不得进 litellm_kwargs（会透传给 provider）
    assert "response_format_mode" not in _read(path)["lightrag_llm"].get("litellm_kwargs", {})


def test_write_drops_cross_model_deny_and_input(tmp_path):
    """跨模型残留（终审 F3）：caps 里的 deny/input 是**上一台模型**探测出的约束——换模型后
    重绑 model 必须丢弃，否则 A 的 deny 被标成 B 的（新模型带着旧模型约束出站）。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://gw/v1"},
        "lightrag_llm": {
            "model": "model-b",
            "apiBase": "https://gw/v1",
            "capabilities": {
                "model": "model-a",
                "api_base": "https://gw/v1",
                "deny": ["temperature"],
                "input": ["text"],
                "probed_at": "2026-01-01T00:00:00",
            },
        },
    })

    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True

    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert "deny" not in caps, "A 模型的 deny 被重绑到 model-b"
    assert "input" not in caps, "A 模型的 input 被重绑到 model-b"
    assert caps["model"] == "model-b" and caps["api_base"] == "https://gw/v1"
    assert caps["response_format_mode"] == "json_schema"

    # model 相同（同一模型重测）→ 模型绑定键原样保留
    path = _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://gw/v1"},
        "lightrag_llm": {
            "model": "model-b",
            "apiBase": "https://gw/v1",
            "capabilities": {"model": "model-b", "api_base": "https://gw/v1",
                             "deny": ["temperature"], "input": ["text"]},
        },
    })
    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True
    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["deny"] == ["temperature"] and caps["input"] == ["text"]


def test_write_skips_when_model_mismatch(tmp_path):
    """真·串模型守卫（fix1）：探测跑在 (model-a, gw-a)，写盘时文件已是 (model-b, gw-b)——
    异步窗口（读配置→探测 19–214s→写）内用户换了模型/网关 ⇒ A 的结论不得绑到新配置：
    False + 文件一字不动（既不写档位，也不新建 capabilities / allowed_openai_params）。

    同族守卫一并钉：缺模型绑定（两段 model 都空）、非法档位名、目标段缺失 → 同样 False + 不动文件。
    """
    original = {
        "llm": {"model": "model-b", "apiBase": "https://gw-b/v1"},
        "lightrag_llm": {"model": "", "apiBase": ""},
    }
    path = _cfg(tmp_path, original)

    # 探测 A、配置已是 B（lightrag.model="" → 有效值经继承仍是 B）→ 不写
    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model="model-a", expect_api_base="https://gw-a/v1",
    ) is False
    assert _read(path) == original, "串模型守卫触发时不得写盘"

    # 只换网关也不符（model 对、api_base 不对）
    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model="model-b", expect_api_base="https://gw-a/v1",
    ) is False
    assert _read(path) == original

    # 只换模型也不符（api_base 对、model 不对）
    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model="model-a", expect_api_base="https://gw-b/v1",
    ) is False
    assert _read(path) == original

    # 缺模型绑定（无 expect 时的兜底形态）：两段 model 皆空 → 档位无从绑定 → False + 不动文件
    no_model = {
        "llm": {"model": "", "apiBase": "https://gw/v1"},
        "lightrag_llm": {"model": "", "apiBase": ""},
    }
    _cfg(tmp_path, no_model)
    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path, expect_model="model-a"
    ) is False
    assert _read(path) == no_model

    # 非法档位名（探测永远不会产出）→ False + 不动文件
    assert write_response_format_mode("json_repair", lightrag=True, config_path=path) is False
    assert _read(path) == no_model

    # 目标段缺失（lightrag_llm 段不存在）→ 不新建段壳
    _cfg(tmp_path, {"llm": {"model": "m1", "apiBase": "https://gw/v1"}})
    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is False
    assert "lightrag_llm" not in _read(path)


def test_write_proceeds_when_expect_matches_config(tmp_path):
    """expect_* 与文件当前有效 (model, api_base) 一致 ⇒ 正常写入：继承形态（lightrag 段留空 →
    继承主 llm 段）与独立 model 形态（比对段自身 model/apiBase）都要能写进去。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://main/v1"},
        "lightrag_llm": {"model": "", "apiBase": ""},
    })

    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model="main-m", expect_api_base="https://main/v1",
    ) is True

    data = _read(path)
    caps = data["lightrag_llm"]["capabilities"]
    assert caps["response_format_mode"] == "json_schema"
    assert caps["model"] == "main-m" and caps["api_base"] == "https://main/v1"
    assert data["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]
    assert "capabilities" not in data["llm"]

    # 独立 model 段：expect 带段自身的 model/apiBase（不是主段的），一致即写
    _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://main/v1"},
        "lightrag_llm": {"model": "own-m", "apiBase": "https://own/v1"},
    })
    assert write_response_format_mode(
        "json_object", lightrag=True, config_path=path,
        expect_model="own-m", expect_api_base="https://own/v1",
    ) is True
    data = _read(path)
    assert data["lightrag_llm"]["capabilities"]["model"] == "own-m"
    assert data["lightrag_llm"]["capabilities"]["api_base"] == "https://own/v1"
    assert data["lightrag_llm"]["capabilities"]["response_format_mode"] == "json_object"
    assert read_response_format_mode(
        data["lightrag_llm"]["capabilities"], "own-m", "https://own/v1"
    ) == "json_object"
    assert "capabilities" not in data["llm"]
    assert "litellm_kwargs" not in data["llm"], "另一段不得被顺手写出 kwargs"


def test_effective_api_base_follows_inherited_main_section(tmp_path, monkeypatch):
    """承载性缺陷（fix2）：`lightrag_llm.model=""` 但 `lightrag_llm.apiBase` 非空时，
    生效连接必须与运行时真值同源的**主段** apiBase（get_llm_config 继承分支不读 lightrag.apiBase）——
    否则档位绑的网关读侧永远判废，且 T4 传 expect_api_base=cfg["apibase"] 每次误拒。

    交叉断言直接调 `get_llm_config`，不复制其逻辑。
    """
    import niu_api.config as niu_config
    from niu_api.llm_proxy import get_llm_config

    cfg = {
        "llm": {"model": "main-m", "apiBase": "https://main/v1", "apiKey": "k", "type": "openai"},
        "lightrag_llm": {"model": "", "apiBase": "https://orphan/v1"},
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(niu_config, "CONFIG_PATH", str(path))

    runtime = get_llm_config(use_lightrag_config=True)
    assert runtime["model"] == "main-m" and runtime["apibase"] == "https://main/v1", \
        "运行时真值：lightrag.apiBase 是孤儿值"

    # T4 式调用（expect_* 取自运行时真值）⇒ 不得误拒；绑定即运行时 apibase
    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model=runtime["model"], expect_api_base=runtime["apibase"],
    ) is True
    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["model"] == "main-m" and caps["api_base"] == "https://main/v1"

    # 写完立刻按运行时真值读得到（写侧绑定与运行时同源）
    got = get_llm_config(use_lightrag_config=True)
    assert read_response_format_mode(got.get("capabilities") or {}, got["model"], got["apibase"]) == "json_schema"

    # 拿 lightrag 段孤儿 apiBase 当 expect（≠ 运行时真值）→ 守卫拦下，已写内容不动
    assert write_response_format_mode(
        "json_object", lightrag=True, config_path=path,
        expect_model="main-m", expect_api_base="https://orphan/v1",
    ) is False
    after = _read(path)["lightrag_llm"]["capabilities"]
    assert after["api_base"] == "https://main/v1" and after["response_format_mode"] == "json_schema"

    # 独立 model 段：该分支 apiBase 生效（与 llm_proxy 独立分支继承规则一致）
    cfg["lightrag_llm"]["model"] = "own-m"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    runtime = get_llm_config(use_lightrag_config=True)
    assert runtime["model"] == "own-m" and runtime["apibase"] == "https://orphan/v1"
    assert write_response_format_mode(
        "json_object", lightrag=True, config_path=path,
        expect_model=runtime["model"], expect_api_base=runtime["apibase"],
    ) is True
    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["model"] == "own-m" and caps["api_base"] == "https://orphan/v1"


def test_write_lightrag_inherits_main_model(tmp_path):
    """lightrag_llm.model="" → 有效 model/apiBase 回落主 llm 段（与 get_llm_config 继承一致），
    档位仍写进 lightrag_llm 段（不随继承漂移），主 llm 段不受影响。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://main/v1", "apiKey": "k"},
        "lightrag_llm": {"model": "", "apiBase": ""},
    })

    assert write_response_format_mode("json_object", lightrag=True, config_path=path) is True

    data = _read(path)
    caps = data["lightrag_llm"]["capabilities"]
    assert caps["model"] == "main-m", "绑定的必须是继承后的有效 model"
    assert caps["api_base"] == "https://main/v1"
    assert caps["response_format_mode"] == "json_object"
    assert "capabilities" not in data["llm"], "写侧不得漂到主 llm 段"
    assert data["llm"]["model"] == "main-m"


def test_new_kwargs_section_inherits_effective_kwargs(tmp_path, monkeypatch):
    """承载性缺陷（fix3）：目标段无 litellm_kwargs 时**不得**新建稀疏 dict——llm_proxy 继承分支
    「lightrag 段有 litellm_kwargs 就整段替换主段」，只含 allowed_openai_params 的稀疏 dict 会把主段
    thinking/max_tokens 整体遮蔽，档位写入悄悄改变 lightrag 调用行为。基底 = 有效段 kwargs 深拷贝
    （与 get_llm_config 同语义），且不得与主段共享同一对象（顺手污染主段）。交叉断言直接调 get_llm_config。
    """
    import niu_api.config as niu_config
    from niu_api.llm_proxy import get_llm_config

    main_kwargs = {"thinking": {"type": "disabled"}, "max_tokens": 123}
    cfg = {
        "llm": {"model": "main-m", "apiBase": "https://main/v1", "apiKey": "k", "type": "openai",
                "litellm_kwargs": dict(main_kwargs)},
        "lightrag_llm": {"model": "", "apiBase": ""},
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(niu_config, "CONFIG_PATH", str(path))

    assert write_response_format_mode(
        "json_schema", lightrag=True, config_path=path,
        expect_model="main-m", expect_api_base="https://main/v1",
    ) is True

    runtime = get_llm_config(use_lightrag_config=True)
    kwargs = runtime["litellm_kwargs"]
    assert kwargs["thinking"] == {"type": "disabled"}, "主段 kwargs 被稀疏 dict 遮蔽"
    assert kwargs["max_tokens"] == 123
    assert kwargs["allowed_openai_params"] == ["response_format"]

    data = _read(path)
    assert data["llm"]["litellm_kwargs"] == main_kwargs, "深拷贝：不得与主段共享对象、不得顺手污染主段"
    assert data["lightrag_llm"]["litellm_kwargs"]["thinking"] == {"type": "disabled"}

    # 独立 model 段：基底取该段自身 kwargs（照 get_llm_config 独立分支），主段 kwargs 不入
    cfg["lightrag_llm"] = {"model": "own-m", "apiBase": "https://own/v1",
                           "litellm_kwargs": {"temperature": 0.2}}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert write_response_format_mode(
        "json_object", lightrag=True, config_path=path,
        expect_model="own-m", expect_api_base="https://own/v1",
    ) is True
    data = _read(path)
    assert data["lightrag_llm"]["litellm_kwargs"] == {
        "temperature": 0.2, "allowed_openai_params": ["response_format"]
    }, "已有 kwargs 走原合并：只挂 allowed，不把主段 thinking 塞进独立段"
    assert data["llm"]["litellm_kwargs"] == main_kwargs
    runtime = get_llm_config(use_lightrag_config=True)
    assert runtime["litellm_kwargs"]["temperature"] == 0.2
    assert runtime["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]

    # 独立 model 段但自身无 kwargs → 基底回落主段（照 get_llm_config 独立分支的 litellm_kwargs 回落）
    cfg["lightrag_llm"] = {"model": "own-m", "apiBase": "https://own/v1"}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert write_response_format_mode("json_object", lightrag=True, config_path=path) is True
    data = _read(path)
    assert data["lightrag_llm"]["litellm_kwargs"]["thinking"] == {"type": "disabled"}
    assert data["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]
    assert data["llm"]["litellm_kwargs"] == main_kwargs

    # 段内是空 dict kwargs：get_llm_config 视同「没有 kwargs」（`not lightrag_llm.get("litellm_kwargs")` →
    # 回落主段）⇒ 同样不得只挂 allowed（那还是稀疏 dict，照样遮蔽主段 thinking/max_tokens）
    cfg["llm"] = {"model": "main-m", "apiBase": "https://main/v1", "apiKey": "k", "type": "openai",
                  "litellm_kwargs": dict(main_kwargs)}
    cfg["lightrag_llm"] = {"model": "", "apiBase": "", "litellm_kwargs": {}}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True
    data = _read(path)
    assert data["lightrag_llm"]["litellm_kwargs"] == {
        "thinking": {"type": "disabled"}, "max_tokens": 123,
        "allowed_openai_params": ["response_format"],
    }, "空 dict 上挂 allowed 仍是稀疏 dict"
    runtime = get_llm_config(use_lightrag_config=True)
    assert runtime["litellm_kwargs"]["thinking"] == {"type": "disabled"}
    assert runtime["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]
    assert data["llm"]["litellm_kwargs"] == main_kwargs

    # 独立 model 段 + 空 dict kwargs：get_llm_config 独立分支同样按真值回落主段 ⇒ 基底仍取主段
    cfg["lightrag_llm"] = {"model": "own-m", "apiBase": "https://own/v1", "litellm_kwargs": {}}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert write_response_format_mode("json_object", lightrag=True, config_path=path) is True
    data = _read(path)
    assert data["lightrag_llm"]["litellm_kwargs"] == {
        "thinking": {"type": "disabled"}, "max_tokens": 123,
        "allowed_openai_params": ["response_format"],
    }
    assert data["llm"]["litellm_kwargs"] == main_kwargs

    # 主段自己（lightrag=False）无 kwargs → 不注入任何基底，只挂 allowed
    cfg["llm"] = {"model": "main-m", "apiBase": "https://main/v1", "apiKey": "k"}
    cfg["vision_llm"] = {"model": "v1"}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert write_response_format_mode("json_schema", lightrag=False, config_path=path) is True
    data = _read(path)
    assert data["llm"]["litellm_kwargs"] == {"allowed_openai_params": ["response_format"]}
    assert data["vision_llm"] == {"model": "v1"}


def test_prompt_only_removes_mode_key(tmp_path):
    """prompt_only == 删除 response_format_mode（保留 deny/input/probed_at），读侧随即判废。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "m1", "apiBase": "https://gw/v1"},
        "lightrag_llm": {
            "model": "m1",
            "apiBase": "https://gw/v1",
            "capabilities": {
                "model": "m1",
                "api_base": "https://gw/v1",
                "response_format_mode": "json_schema",
                "deny": ["temperature"],
                "input": ["text"],
                "probed_at": "2026-01-01T00:00:00",
            },
        },
    })

    assert write_response_format_mode("prompt_only", lightrag=True, config_path=path) is True

    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert "response_format_mode" not in caps
    assert caps["deny"] == ["temperature"] and caps["input"] == ["text"]
    assert caps["model"] == "m1" and caps["api_base"] == "https://gw/v1"
    assert read_response_format_mode(caps, "m1", "https://gw/v1") is None


def test_write_is_atomic_and_preserves_other_sections(tmp_path, monkeypatch):
    """原子写（无 .tmp 残留）+ 只改目标段：其它顶层段/字段原样；命名合集 presetId 条目两段快照同步、
    其它条目不动。"""
    import niu_api.internal.response_format_mode_store as store

    named = tmp_path / "llm-configs.json"
    monkeypatch.setattr(store, "NAMED_CONFIGS_PATH", named)
    named.write_text(json.dumps({"configs": {
        "prod": {"llm": {"model": "old"}, "lightrag_llm": {"model": "old"}},
        "dev": {"llm": {"model": "dev-m"}, "lightrag_llm": {"model": "dev-m"}},
    }}, ensure_ascii=False), encoding="utf-8")

    original = {
        "llm": {"model": "m1", "apiBase": "https://gw/v1", "presetId": "prod"},
        "lightrag_llm": {"model": "", "apiBase": "", "temperature": 0.3},
        "vision_llm": {"model": "v1"},
        "storage": {"documentRoot": "/docs"},
        "custom": {"keep": [1, 2, 3]},
    }
    path = _cfg(tmp_path, original)

    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True

    data = _read(path)
    assert data["vision_llm"] == {"model": "v1"}
    assert data["storage"] == {"documentRoot": "/docs"}
    assert data["custom"] == {"keep": [1, 2, 3]}
    assert data["lightrag_llm"]["temperature"] == 0.3
    assert data["llm"]["model"] == "m1" and "capabilities" not in data["llm"]
    assert data["lightrag_llm"]["capabilities"]["response_format_mode"] == "json_schema"
    assert not list(tmp_path.glob("*.tmp")), "原子写不得留临时文件"

    configs = _read(named)["configs"]
    assert configs["prod"]["lightrag_llm"]["capabilities"]["response_format_mode"] == "json_schema"
    assert configs["prod"]["llm"]["model"] == "m1"
    assert configs["dev"] == {"llm": {"model": "dev-m"}, "lightrag_llm": {"model": "dev-m"}}, \
        "合集其它条目不得被整体覆写"

    # 真原子性：落盘只经 rename——rename 失败 ⇒ 活文件一字未改 + False + 不留残临时文件
    def _boom(*a, **kw):
        raise OSError("replace blocked")

    monkeypatch.setattr(store.os, "replace", _boom)
    assert write_response_format_mode("json_object", lightrag=True, config_path=path) is False
    assert _read(path)["lightrag_llm"]["capabilities"]["response_format_mode"] == "json_schema"
    assert _read(named)["configs"]["prod"]["lightrag_llm"]["capabilities"]["response_format_mode"] == "json_schema", \
        "主配置写失败 → 命名快照不得先行分叉"
    assert not list(tmp_path.glob("*.tmp")), "写失败不得留临时文件"


def test_read_requires_model_and_apibase_match():
    """读侧 fail-closed（首参 = capabilities 对象本身，与 T2 `_resolve_response_format` 调用式一致）：
    model 与 api_base 都核对上才采信；任一不符/缺键/非档位值 → None（换模型自动失效）。"""
    caps = {"model": "m1", "api_base": "https://gw/v1", "response_format_mode": "json_schema"}

    assert read_response_format_mode(caps, "m1", "https://gw/v1") == "json_schema"
    assert read_response_format_mode(caps, "m2", "https://gw/v1") is None
    assert read_response_format_mode(caps, "m1", "https://other/v1") is None
    # 段内无 capabilities → T2 传 {} → 判废
    assert read_response_format_mode({}, "m1", "https://gw/v1") is None
    # 旧 caps 无 api_base 键 → 网关无从核对 → 判废
    assert read_response_format_mode(
        {"model": "m1", "response_format_mode": "json_object"}, "m1", ""
    ) is None
    for mode in ("prompt_only", "json_repair", ""):
        assert read_response_format_mode(
            {**caps, "response_format_mode": mode}, "m1", "https://gw/v1"
        ) is None, f"{mode!r} 不是可发送档位"


def test_json_schema_adds_allowed_openai_params_preserving_others(tmp_path):
    """档位写必须同次维护 litellm_kwargs.allowed_openai_params（litellm_adapter.py:1090：
    只有 kwargs 里的 allowed_openai_params 能把 response_format 带到顶层参数）——已有列表追加且保留其它项，
    无 kwargs 则新建 ["response_format"]。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "main-m", "apiBase": "https://gw/v1",
                "litellm_kwargs": {"thinking": {"type": "disabled"}}},
        "lightrag_llm": {"model": "", "apiBase": "",
                         "litellm_kwargs": {"allowed_openai_params": ["thinking", "tools"],
                                            "temperature": 0.2}},
    })

    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True

    data = _read(path)
    kwargs = data["lightrag_llm"]["litellm_kwargs"]
    assert kwargs["allowed_openai_params"] == ["thinking", "tools", "response_format"]
    assert kwargs["temperature"] == 0.2, "kwargs 其它项不得被整数组覆盖抹掉"
    assert "response_format_mode" not in kwargs, "档位不得写进 litellm_kwargs"
    assert "capabilities" not in data["llm"]
    assert data["llm"]["litellm_kwargs"] == {"thinking": {"type": "disabled"}}, "另一段 kwargs 不得漂"

    assert write_response_format_mode("json_object", lightrag=False, config_path=path) is True
    data = _read(path)
    assert data["llm"]["litellm_kwargs"]["allowed_openai_params"] == ["response_format"]
    assert data["llm"]["litellm_kwargs"]["thinking"] == {"type": "disabled"}
    assert data["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"] == ["thinking", "tools", "response_format"]
    assert data["llm"]["capabilities"]["response_format_mode"] == "json_object"


def test_prompt_only_removes_only_response_format_from_allowed(tmp_path):
    """prompt_only 只移除 response_format：其它项保留（顺序不变）；列表清空 → 删除该键（不写空数组）。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "m1", "apiBase": "https://gw/v1"},
        "lightrag_llm": {"model": "m1", "apiBase": "https://gw/v1",
                         "litellm_kwargs": {"allowed_openai_params": ["thinking", "response_format", "tools"],
                                            "thinking": {"type": "enabled"}},
                         "capabilities": {"model": "m1", "api_base": "https://gw/v1",
                                          "response_format_mode": "json_schema"}},
    })

    assert write_response_format_mode("prompt_only", lightrag=True, config_path=path) is True

    kwargs = _read(path)["lightrag_llm"]["litellm_kwargs"]
    assert kwargs["allowed_openai_params"] == ["thinking", "tools"]
    assert kwargs["thinking"] == {"type": "enabled"}

    _cfg(tmp_path, {
        "llm": {"model": "m1", "apiBase": "https://gw/v1"},
        "lightrag_llm": {"model": "m1", "apiBase": "https://gw/v1",
                         "litellm_kwargs": {"allowed_openai_params": ["response_format"],
                                            "temperature": 0.2}},
    })
    assert write_response_format_mode("prompt_only", lightrag=True, config_path=path) is True
    kwargs = _read(path)["lightrag_llm"]["litellm_kwargs"]
    assert "allowed_openai_params" not in kwargs, "空数组不得落盘"
    assert kwargs["temperature"] == 0.2


def test_allowed_params_write_is_idempotent(tmp_path):
    """重复写同一 mode：不产生重复项、不改变其它项顺序、档位键单值；prompt_only 重复写同样幂等。"""
    path = _cfg(tmp_path, {
        "llm": {"model": "m1", "apiBase": "https://gw/v1"},
        "lightrag_llm": {"model": "m1", "apiBase": "https://gw/v1",
                         "litellm_kwargs": {"allowed_openai_params": ["thinking", "tools"]}},
    })

    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True
    after_first = _read(path)["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"]
    assert write_response_format_mode("json_schema", lightrag=True, config_path=path) is True
    after_second = _read(path)["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"]

    assert after_first == ["thinking", "tools", "response_format"]
    assert after_second == after_first
    assert after_second.count("response_format") == 1
    caps = _read(path)["lightrag_llm"]["capabilities"]
    assert caps["response_format_mode"] == "json_schema"

    assert write_response_format_mode("prompt_only", lightrag=True, config_path=path) is True
    assert _read(path)["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"] == ["thinking", "tools"]
    assert write_response_format_mode("prompt_only", lightrag=True, config_path=path) is True
    assert _read(path)["lightrag_llm"]["litellm_kwargs"]["allowed_openai_params"] == ["thinking", "tools"]


def test_llm_proxy_inherits_lightrag_capabilities_when_model_empty(tmp_path, monkeypatch):
    """读侧可达性：继承分支（lightrag_llm.model=""）此前只覆盖 reasoning_effort/provider/
    litellm_kwargs/temperature/read_timeout/max_tokens，不含 capabilities——不补则档位写进
    lightrag_llm 段后运行时永远读不到（model="" 正是默认配置）。"""
    import niu_api.config as niu_config
    from niu_api.llm_proxy import get_llm_config

    caps = {"model": "main-m", "api_base": "https://gw/v1",
            "response_format_mode": "json_object", "deny": ["temperature"]}
    cfg = {
        "llm": {"model": "main-m", "apiBase": "https://gw/v1", "apiKey": "k", "type": "openai",
                "litellm_kwargs": {"allowed_openai_params": ["response_format"]}},
        "lightrag_llm": {"model": "", "apiBase": "", "capabilities": caps},
    }
    path = tmp_path / "user-config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(niu_config, "CONFIG_PATH", str(path))

    got = get_llm_config(use_lightrag_config=True)
    assert got["model"] == "main-m" and got["apibase"] == "https://gw/v1"
    assert got["capabilities"]["response_format_mode"] == "json_object"
    assert read_response_format_mode(
        got.get("capabilities") or {}, got["model"], got["apibase"]
    ) == "json_object", "T2 调用式：运行时必须读得到档位"

    # 段内无 capabilities → 不注入（读侧 fail-closed）
    cfg["lightrag_llm"].pop("capabilities")
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    got = get_llm_config(use_lightrag_config=True)
    assert read_response_format_mode(got.get("capabilities") or {}, "main-m", "https://gw/v1") is None

    # 独立 model 分支（llm = lightrag_llm）天然读自身 caps
    cfg["lightrag_llm"]["model"] = "own-m"
    cfg["lightrag_llm"]["capabilities"] = {**caps, "model": "own-m"}
    path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    got = get_llm_config(use_lightrag_config=True)
    assert got["model"] == "own-m"
    assert read_response_format_mode(got.get("capabilities") or {}, "own-m", "https://gw/v1") == "json_object"

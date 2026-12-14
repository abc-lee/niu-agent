"""capabilities 两段合并（终审 F1/F2 的唯一实现）。

`llm` 段与 `lightrag_llm` 段的 `capabilities` 各管一批键，运行时（`get_llm_config`
继承分支）与探测会话（`compat._inject_persisted_capabilities`）必须同口径，否则
「探测时被过滤的参数」与「运行时发出去的参数」漂移。

两个调用方共用本模块：禁止各自复制一份合并逻辑。

合并语义（钉死）：
- 逐键覆盖：`override`（lightrag 段）有则以其为准，`input` 等缺键回落主段；
- `deny` 取**两段并集**（`sorted(set)`）——两段各自命中的模型参数约束都必须继续生效：
  写档器 `write_response_format_mode` 只写 `{mode, model, api_base, probed_at}`，
  「override 段整块替换」会把主段 deny 抹掉 → K3/o1 类模型重发 temperature 每次 400；
- 两段都没有可用 caps → `None`（调用方不设键，维持「无约束」现状）。

不修改入参（返回新 dict）；`deny` 里非字符串项被丢弃（deny 只承载参数名）。
"""

# 参数约束键（两段并集的唯一键；`input` 走普通覆盖语义，见模块 docstring）
DENY_KEY = "deny"


def _deny_union(main: dict, override: dict) -> dict:
    """两段 deny 并集；两段都无该键 → 空 dict（不凭空写空数组冒充约束）。"""
    names: set[str] = set()
    has_any = False
    for caps in (main, override):
        value = caps.get(DENY_KEY)
        if isinstance(value, (list, tuple, set)):
            has_any = True
            names.update(x for x in value if isinstance(x, str))
        elif value is not None:
            # 非列表形态（历史脏数据）：既无从并集，也不擅自丢弃——override 优先，回落 main
            has_any = True
    if not has_any:
        return {}
    if not names:
        # 只有非列表形态的脏值
        return {DENY_KEY: override[DENY_KEY] if DENY_KEY in override else main.get(DENY_KEY)}
    return {DENY_KEY: sorted(names)}


def merge_capabilities(main: dict | None, override: dict | None) -> dict | None:
    """按键合并两段 capabilities，`deny` 取并集。两段皆空/非对象 → None。"""
    main_caps = main if isinstance(main, dict) and main else {}
    override_caps = override if isinstance(override, dict) and override else {}
    if not main_caps and not override_caps:
        return None
    if not main_caps:
        return dict(override_caps)
    if not override_caps:
        return dict(main_caps)
    merged = {**main_caps, **override_caps}
    merged.update(_deny_union(main_caps, override_caps))
    return merged

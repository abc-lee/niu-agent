"""response_format 档位存取（plan 2026-12-14-save-not-gated-by-probe T1）。

档位只存在 user-config.json 对应段的 `capabilities` 内（与 model+api_base 三元绑定、
不进 provider 请求体）：换模型/换网关即判废，探测失败与超时不写档位。
`litellm_kwargs` 只维护 `allowed_openai_params` 一个键——litellm_adapter.py:1090 实证
只有 kwargs 里的 allowed_openai_params 能把 response_format 带到顶层参数，T2 删除旧
兼容分支后这是 volcengine 类网关接受 response_format 的唯一保证；档位本身绝不写进 kwargs。

写入纪律照 niu_api/model_probe.py `_write_param_deny`（同源骨架：读文件 → 串模型守卫 →
合并而非覆盖 → 原子写 tempfile+os.replace → 命名配置快照同步；永不抛，写失败只 log），
差异仅在写入的键、allowed_openai_params 同次维护，以及 `prompt_only` 语义 = 删除档位键
（保留 deny/input/probed_at）。
"""

import copy
import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# 档位取值域：json_schema / json_object 是可发送档位；prompt_only = 不发 response_format
MODE_JSON_SCHEMA = "json_schema"
MODE_JSON_OBJECT = "json_object"
MODE_PROMPT_ONLY = "prompt_only"
SENDABLE_MODES = (MODE_JSON_SCHEMA, MODE_JSON_OBJECT)
VALID_MODES = SENDABLE_MODES + (MODE_PROMPT_ONLY,)

MODE_KEY = "response_format_mode"
RESPONSE_FORMAT_PARAM = "response_format"

# 模型绑定键（终审 F3）：capabilities 里这些键是「某台模型」探测出的约束
# （deny = 该模型拒绝的参数名，input = 该模型的视觉输入能力），换模型后不适用。
# 写档重绑 model 前必须丢弃，否则 A 模型的约束被标成 B 的。
CROSS_MODEL_KEYS = ("deny", "input")

# 模块级路径常量（让测试 monkeypatch 生效，对齐 model_probe 同名常量模式）
USER_CONFIG_PATH = Path.home() / ".niu" / "config" / "user-config.json"
NAMED_CONFIGS_PATH = Path.home() / ".niu" / "config" / "llm-configs.json"


def _atomic_write_json(path: Path, data: dict) -> bool:
    """原子 JSON 写（tempfile + os.replace——reader 永远看到完整文件）。

    失败 → log 并返回 False（不抛——档位写不得毒化后台探测，同 model_probe 写纪律）。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except Exception as e:  # noqa: BLE001 - 写失败降级为跳过，不毒化调用方
        logger.warning("[rf_mode] %s 写入失败: %s", path.name, e)
        return False
    return True


def _sync_named_config_snapshot(name: str, user_data: dict) -> None:
    """upsert 命名配置条目（llm/lightrag_llm 两段快照——与 model_probe 同款原子 upsert，
    复制其逻辑，不跨模块 import 私有函数）。

    写时刻重读合集单条 upsert；文件不存在 = 空合集；JSON 损坏/configs 非对象 → 跳过同步
    （防"损坏=空合集"整体覆写销毁全部条目）。永不抛。
    """
    path = Path(NAMED_CONFIGS_PATH)
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            configs = raw.get("configs", {})
            if not isinstance(configs, dict):
                raise ValueError(f"配置合集文件损坏: configs 应为对象，实际为 {type(configs).__name__}")
        else:
            configs = {}
    except Exception as e:  # noqa: BLE001 - 损坏跳过同步（原坏文件保留不写）
        logger.warning("[rf_mode] llm-configs.json 损坏，跳过命名配置同步: %s", e)
        return
    configs[name] = {
        "llm": user_data.get("llm", {}),
        "lightrag_llm": user_data.get("lightrag_llm", {}),
    }
    _atomic_write_json(path, {"configs": configs})


def _effective_connection(data: dict, section: dict, lightrag: bool) -> tuple[str, str]:
    """段内有效 (model, api_base)——与 `get_llm_config(use_lightrag_config=True)` 逐条同语义。

    lightrag 段两分支的继承规则不对称（llm_proxy.py `get_llm_config`）：
    - 有独立 model → `llm = lightrag_llm`，该段 apiBase 生效（留空才回落主段）；
    - 无独立 model（model=""）→ `llm = dict(llm)` 走**主段**，该分支根本不读 lightrag_llm.apiBase，
      连 lightrag_llm.apiBase 非空也是孤儿值。
    故生效 model 来自主段时，api_base 必须同样取主段——否则档位绑的网关与运行时 `config["apibase"]`
    不同源：写侧绑定永远读不到（读侧 apibase 判废），且 T4 传 `expect_api_base=cfg["apibase"]`
    （主段真值）会被守卫每次误拒。compat `_inject_persisted_capabilities` 的绑定判定同源。
    """
    main = data.get("llm") or {}
    if not lightrag:
        return section.get("model") or "", section.get("apiBase") or ""
    own_model = section.get("model") or ""
    if own_model:
        return own_model, section.get("apiBase") or (main.get("apiBase") or "")
    return main.get("model") or "", main.get("apiBase") or ""


def _effective_kwargs(data: dict) -> dict:
    """本模块**新建** litellm_kwargs 时的基底 = 主 llm 段 kwargs 深拷贝（照 `get_llm_config` 的回落语义）。

    llm_proxy 继承分支是「lightrag 段有 litellm_kwargs 就整段替换主段」：若在无 kwargs 的 lightrag 段上
    新建只含 allowed_openai_params 的稀疏 dict，主段的 thinking / max_tokens 等 kwargs 会被整体遮蔽，
    lightrag 调用行为被档位写入悄悄改变。故新建必须以有效基底起步。
    只在目标段无 dict 形态 `litellm_kwargs` 时被调用（`_apply_allowed_openai_params` 的新建分支），
    此时两条继承路径的基底都落到主 llm 段：继承分支（`model=""`）本就取主段；独立 model 分支自身缺
    kwargs 也回落主段（`get_llm_config`：`if not lightrag_llm.get("litellm_kwargs"): = llm[...]`）。
    深拷贝：两段绝不共享对象——写 lightrag 段的 allowed 不得顺手污染主段。
    目标段已有 kwargs 时不走这里（原合并，用户在该段的显式配置不被顶回来）。
    """
    base = (data.get("llm") or {}).get("litellm_kwargs")
    return copy.deepcopy(base) if isinstance(base, dict) else {}


def _apply_allowed_openai_params(data: dict, section: dict, *, sendable: bool) -> None:
    """同次维护 litellm_kwargs.allowed_openai_params（规则钉死，不整数组覆盖用户其它项）。

    - sendable（json_schema/json_object）→ 必须含 "response_format"：已有列表去重追加
      （保留用户其它项与顺序）；该段无 kwargs 时**以主段 kwargs 深拷贝为基底**新建
      （见 `_effective_kwargs`：稀疏 dict 会被继承分支整段替换而遮蔽主段 thinking 等键），
      再挂上 ["response_format"]；
    - 非 sendable（prompt_only）→ **只**移除 "response_format"，其它项与顺序保留；
      列表因此为空则删除该键（不写空数组，也不为此新建/注入 kwargs）。
    """
    kwargs = section.get("litellm_kwargs")
    own = kwargs if isinstance(kwargs, dict) and kwargs else None
    # 空 dict 视同「本段没有 kwargs」（照 get_llm_config 的真值判定：not litellm_kwargs → 回落主段），
    # 否则在其上挂 allowed 就得到稀疏 dict，经继承分支整段替换照样遮蔽主段 thinking
    existing = own.get("allowed_openai_params") if own else None

    if sendable:
        items = list(existing) if isinstance(existing, list) else []
        if RESPONSE_FORMAT_PARAM not in items:
            items.append(RESPONSE_FORMAT_PARAM)
        if own:
            own["allowed_openai_params"] = items
        else:
            base = _effective_kwargs(data)
            base["allowed_openai_params"] = items
            section["litellm_kwargs"] = base
        return

    if not own or not isinstance(existing, list):
        return  # 无列表可清（kwargs 不存在/空/本就非列表）→ 不动
    kept = [x for x in existing if x != RESPONSE_FORMAT_PARAM]
    if kept:
        own["allowed_openai_params"] = kept
    else:
        own.pop("allowed_openai_params", None)


def write_response_format_mode(
    mode: str,
    *,
    lightrag: bool = True,
    config_path: Path | None = None,
    expect_model: str | None = None,
    expect_api_base: str | None = None,
) -> bool:
    """探测结论 → user-config.json 对应段 capabilities.response_format_mode（档位唯一写入点）。

    写形状：`capabilities = {…原键…, "model": 有效 model, "api_base": 有效 apiBase,
    "response_format_mode": mode, "probed_at": ISO}`；prompt_only = 删除档位键（保留
    deny/input/probed_at）。目标段始终是 `lightrag`（True→lightrag_llm / False→llm）选中的段，
    不随继承漂到另一段。
    **换模型则会丢弃模型绑定键**（`CROSS_MODEL_KEYS`：deny/input）——它们属于上一次探测的
    那台模型，重绑 model 后留着会让新模型带着旧模型的约束出站；model 相同则保留。

    串模型守卫（照 `_write_param_deny` R2-B P1-b）：`expect_model`/`expect_api_base` = 本次探测
    实际连接的 (model, api_base)（调用方=T4 端点从其读到的 `get_llm_config` 结果带进来）。写盘前
    与文件当前有效值逐条比对，任一不等 ⇒ 不写 + log + False（文件一字不改）。异步流程
    「读配置→探测（实测 19–214s）→写」之间用户换了模型/网关时，这条守卫挡掉「A 的探测结论绑到 B」
    ——不传 expect_* 就只剩「有效 model 非空」这一条兜底，绑错仍然会经读侧 model 匹配放行。
    传 None = 该项不比对。

    不写并返回 False 的情况：mode 不在取值域 / 文件缺失或 JSON 损坏 / 顶层或目标段非对象 /
    段内无有效 model（缺模型绑定——档位无从绑定模型，读侧必然判废，照 plan「失败/超时/缺模型绑定
    一律不写」）/ expect_* 与文件当前有效值不符。有效 (model, api_base) 计算照
    `get_llm_config`（`_effective_connection`）：lightrag_llm 段有独立 model → 用该段
    model/apiBase（apiBase 留空才回落主段）；无独立 model → 两者都取主 llm 段（该继承分支
    不读 lightrag_llm.apiBase）。

    成功写盘（原子）后：llm.presetId 非空 → 同步命名配置快照；主配置写失败 → 不同步（防分叉）。
    永不抛。
    """
    path = Path(config_path) if config_path else Path(USER_CONFIG_PATH)
    if mode not in VALID_MODES:
        logger.warning("[rf_mode] 非法档位 %r（取值域 %s），跳过写入", mode, list(VALID_MODES))
        return False
    if not path.exists():
        logger.info("[rf_mode] user-config.json 不存在，跳过档位写入")
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 - 损坏不写坏文件
        logger.warning("[rf_mode] user-config.json 读取失败，跳过档位写入: %s", e)
        return False
    if not isinstance(data, dict):
        logger.warning("[rf_mode] user-config.json 顶层非对象，跳过档位写入")
        return False

    section_key = "lightrag_llm" if lightrag else "llm"
    section = data.get(section_key)
    if not isinstance(section, dict):
        logger.warning("[rf_mode] user-config.json 无 %s 段，跳过档位写入", section_key)
        return False

    eff_model, eff_api_base = _effective_connection(data, section, lightrag)
    if not eff_model:
        # 缺模型绑定：无有效 model → 档位绑不上模型，写了也永远判废
        logger.info("[rf_mode] %s 段无有效 model，跳过档位写入（缺模型绑定）", section_key)
        return False
    # 串模型守卫（R2-B P1-b）：探测期间配置被换（探测 19–214s 的异步窗口）→ 结论不得绑到新模型/新网关
    if expect_model is not None and eff_model != expect_model:
        logger.info(
            "[rf_mode] 配置模型 %r ≠ 探测模型 %r，跳过档位写入（串模型守卫）",
            eff_model, expect_model,
        )
        return False
    if expect_api_base is not None and eff_api_base != expect_api_base:
        logger.info(
            "[rf_mode] 配置网关 %r ≠ 探测网关 %r，跳过档位写入（串网关守卫）",
            eff_api_base, expect_api_base,
        )
        return False

    caps = section.get("capabilities")
    merged = dict(caps) if isinstance(caps, dict) else {}
    # 跨模型残留（终审 F3）：caps 里的 deny/input 绑的是**上一次探测的那台模型**，
    # 本次写盘会把它重绑到 eff_model。型号变了（含主段换模型后继承分支有效 model 变化）
    # → 旧约束一律丢弃；model 相同（同一模型重测）→ 原样保留。
    old_model = merged.get("model")
    if old_model and old_model != eff_model:
        for key in CROSS_MODEL_KEYS:
            merged.pop(key, None)
    if mode in SENDABLE_MODES:
        merged[MODE_KEY] = mode
    else:
        merged.pop(MODE_KEY, None)
    merged["model"] = eff_model
    merged["api_base"] = eff_api_base
    merged["probed_at"] = datetime.now().isoformat(timespec="seconds")
    section["capabilities"] = merged

    _apply_allowed_openai_params(data, section, sendable=mode in SENDABLE_MODES)

    if not _atomic_write_json(path, data):
        return False  # 主配置写失败 → 不同步命名配置（同 model_probe 写纪律）

    name = (data.get("llm") or {}).get("presetId", "")
    if name:
        _sync_named_config_snapshot(name, data)
    logger.info(
        "[rf_mode] %s 段档位写入: %s（model=%s api_base=%s）",
        section_key, mode, eff_model, eff_api_base,
    )
    return True


def read_response_format_mode(section: dict, model: str, apibase: str) -> str | None:
    """capabilities（`config["capabilities"]`）→ 可发送档位；任一绑定不符即判废（换模型/换网关自动失效）。

    fail-closed：非档位值（含 prompt_only/未知/陈旧键）、缺 capabilities、缺 api_base 键
    （网关无从核对）→ None，运行时退回 prompt_only（不发 response_format）。
    """
    mode = section.get(MODE_KEY)
    if mode not in SENDABLE_MODES:
        return None
    if section.get("model") != model:
        return None
    if section.get("api_base") != apibase:
        return None
    return mode

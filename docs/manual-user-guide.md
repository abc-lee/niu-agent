# 用户操作手册

> 本文档从 SYSTEM_MANUAL.md 拆分而来，包含用户指南的详细内容。
> 如需系统概述和架构信息，请参阅 [SYSTEM_MANUAL.md](SYSTEM_MANUAL.md)。

## 一、用户指南

### 1.1 首次启动流程

**初始化用户目录**

Rust 启动器首次运行时，会自动执行 `initNiuDir()`：
1. 创建 `~/.niu/` 目录（如果不存在）
2. 将 `memory/` 目录下的模板文件（`memory.json`、`preferences.json`）拷贝到 `~/.niu/`（仅当目标文件不存在时才拷贝，避免覆盖已有配置）

**第一步：配置 LLM**

首次启动时，如果未配置大模型，系统会自动弹出设置窗口让你输入 API Key。
设置完成后点击"测试连接并保存"，窗口关闭，进入下一步。

**第二步：设置工作目录**

大模型配置成功后，主窗口会打开。
如果是首次使用（memory.json 中 `firstRun` 为 `true`），大模型会主动询问你工作目录放在哪里。
`workspace.path` 的默认值为占位文本"请询问用户指定工作目录"，Agent 检测到此占位文本时会主动询问用户设置真实工作目录。
直接告诉大模型路径，例如："E:/我的知识库"
大模型会自动帮你完成初始化配置。

**基本操作：**

| 操作 | 方法 |
|------|------|
| **对话** | 直接输入文字 |
| **入库文档** | 拖入 PDF/Word/PPT/Excel/MD/HTML 文件 |
| **入库照片** | 拖入 JPG/PNG 照片 |
| **搜索知识** | 问："搜索关于 XXX 的知识" |
| **创建提醒** | 说："明天早上 8 点提醒我开会" |
| **查看任务** | 问："查看所有定时任务" |

### 1.2 LLM 配置

**配置逻辑总览**（先读这段，理解整体机制再动手）：

Niu 的模型配置以**设置窗口**为权威入口（`/setup` 命令或托盘图标打开），整套机制由三层构成：

1. **基础字段**（预设 / API Key / 地址 / 模型 / 类型 / 输出上限 max_tokens）：决定"用哪个模型"。模型名**大小写敏感**（如 zen/go 包月端点 `MiMo-V2.5` 大写 → 401，须全小写 `mimo-v2.5`）。`max_tokens` 缺省不传（服务端默认），长回复被截断时调大——见字段说明表。
2. **能力探测档案**（`~/.niu/model_capabilities.json`）：决定"这个模型支持哪些推理深度档位"。设置窗口"探测能力"按钮按**生产同参**（当前场景的 thinking 配置）实测模型真实支持的值域，写入档案后驱动推理深度下拉框——**只显示模型实际支持的档位**。档案键 = `apiBase|model|llm` / `apiBase|model|lightrag`；换模型/换服务商后旧档案不适用，**必须重新探测**。
3. **测试连接并保存**（testAndSave）：保存先行。程序先真实发一条 `hi` 测连通性（生产同参），通过即**立即写入配置文件**——格式化输出能力探测**不参与保存判定**，探测慢、超时或端点不可达都不影响保存结果。保存成功后由主进程单向后台上报一次格式化输出探测，只有探测成功才有结论写进该段 `capabilities`（见下文"格式化输出（response_format）能力自动探测"）。

参数送达通道：`reasoning_effort` / `thinking` 必须走 `extra_body` 注入（litellm 白名单会静默丢弃顶层参数——"测试通过但请求体没带参数"的假象根因，见《故障排查手册》1.7.2）。

LightRAG 继承：`lightrag_llm.model` 为空 = 继承主 llm（设置页只显示一个探测按钮，探测主 llm 自动填充入库段档位）。

**Agent 应引导用户在设置窗口完成配置**（见下方"Agent 引导用户配置指南"），不要直接替用户修改配置文件——手动改文件绕过能力探测档案与参数组合校验，是"配置了但参数无效/不生效"的主要来源。

**配置文件**：`~/.niu/config/user-config.json`

```json
{
  "llm": {
    "presetId": "openai",
    "apiKey": "sk-xxx",
    "apiBase": "https://api.openai.com/v1",
    "model": "gpt-4o-mini",
    "type": "openai",
    "provider": "",
    "reasoning_effort": "",
    "read_timeout": 300,
    "litellm_kwargs": {}
  },
  "lightrag_llm": {
    "presetId": "",
    "apiKey": "",
    "apiBase": "",
    "model": "",
    "type": "openai",
    "provider": "",
    "reasoning_effort": "",
    "read_timeout": 300,
    "litellm_kwargs": {}
  }
}
```

**缺省值已显式列出**：系统默认 `read_timeout: 300`（秒）。首次运行时按上述示例写入即可；后续需要调整（如模型响应慢调大、卡顿调小），建议通过设置窗口操作（改后主对话/子 Agent 链路**重启 Niu** 生效；知识图谱 LLM 调用**下次操作即时生效**）。

**配置双文件模型（`user-config.json` + `llm-configs.json`）**：

LLM 配置由两个文件组成：

- `~/.niu/config/user-config.json`（**主**，当前生效配置）——`llm` / `lightrag_llm` 两段。
- `~/.niu/config/llm-configs.json`（**辅**，命名配置合集）——键 = 配置名（= `llm.presetId`），每条目 = `llm` + `lightrag_llm` 两段快照。

**主 Agent 修改配置时必须两个文件一起改**：改 `user-config.json` 对应段的同时，必须同步修改合集中同 `presetId` 名字的条目。经 config-manager 工具（`set_llm_config` / `set_lightrag_llm_config`）修改时工具自动同步（机制保证，无需手工双改）；直接编辑文件时必须手工双改，否则合集条目与当前生效配置漂移。

**一致性收敛规则**：以 `user-config.json` 为主——设置窗口下次"测试并保存"或 config-manager 下次 set 时，合集同名条目自动对齐为 `user-config.json` 的两段内容。

**字段说明**：

| 字段 | 说明 |
|------|------|
| `presetId` | 配置名（命名配置的名字，对应 `~/.niu/config/llm-configs.json` 合集中的条目键） |
| `apiKey` | 你的 API Key |
| `apiBase` | API 端点基础地址（不含路径后缀，LiteLLM 会自动追加：openai 类型追加 `/chat/completions`，anthropic 类型追加 `/v1/messages`） |
| `model` | 模型名称 |
| `type` | 系统内部参数，用于区分 API 格式转换和认证方式：`openai`（OpenAI 兼容格式）或 `anthropic`（Anthropic 原生格式）。**不是** LiteLLM 的 custom_llm_provider |
| `provider` | LiteLLM 路由参数，映射为 `custom_llm_provider`。常见值：`""`（空，默认由 type 决定）、`"volcengine"`（火山引擎）。填写后模型名无需加厂商前缀 |
| `reasoning_effort` | 推理深度档位：`""`（空，由模型默认决定）、`"none"`（禁用）、`"low"`、`"medium"`、`"high"`、`"xhigh"` 等（取值以模型能力探测档案为准）。主 Agent 默认空；LightRAG 默认由探测档案驱动——继承态（`lightrag_llm.model` 为空）下探测主 llm 自动填充入库段档位，下拉框只显示该模型实际支持的档位，选择即写入；入库段配了独立模型（customized 态）时设置页该卡片变灰、该段无页面探测按钮，由主 Agent 用 `code_run` 探测（`probe(..., lightrag=True)`）后经 `set_lightrag_llm_config(reasoning_effort=...)` 写入。**注意**：该参数的实际效果与模型基础能力强相关，不同模型的最优值差异很大，换模型/换服务商后必须重新探测（详见下方"reasoning_effort 配置与测试指南"）。`reasoning_effort` 只控制推理深度，**不控制**思考链返回——思考链返回由 `litellm_kwargs.thinking` 独立控制 |
| `litellm_kwargs` | 厂商特有参数，JSON 对象格式，原样透传给 LiteLLM。用于传递各厂商 SDK 要求的额外参数（如火山引擎的 `thinking`、`allowed_openai_params` 等）。代码不做任何厂商判断，只负责透传 |
| `read_timeout` | LLM 流式响应读取超时（秒），默认 `300`。模型首响应/流式 chunk 间隔超过该值判定超时并触发重试。**调小场景**：对话卡顿久等（如 `60`）；**调大场景**：知识图谱入库/大文档分析（分块分析可能数分钟，见下方 LightRAG 段）。`llm` 段控制主对话/子 Agent；知识图谱 LLM 调用默认继承 `llm` 段的 `read_timeout`，若 `lightrag_llm` 段配置了独立 `model`，则以 `lightrag_llm` 段的 `read_timeout` 为准（两段同默认 `300`） |
| `max_tokens` | 单次回复最大输出 token 数（输出上限）。**缺省不传**（用服务端默认）。长报告/长回复被截断时调大（如 `8192`/`16384`）。**注意**：模型对 max_tokens 无感知——它是服务端硬截断线，到上限即 `finish_reason=length` 截断；思考链（thinking）与正文**共享**该预算，思考链模型尤其要调大。设置窗口"测试连接并保存"会顺带校验该值合法性（非法值服务端 400 阻断保存）。只作用于会话对话链路（主 Agent/子 Agent/知识图谱），压缩与能力探测保持程序内部固定值 |

**自定义 HTTP 请求头（`litellm_kwargs.extra_headers`）与会话亲和（sticky）动态注入**：

`litellm_kwargs` 是通用透传通道——除 `thinking`（程序拦截走专用通道）与 `sticky_session_headers`（sticky 三态控制键，见下）外，任何键都原样展开进 LiteLLM 调用。请求头分两类：

**1. 静态请求头（用户配置）**：LiteLLM 一等参数 `extra_headers`（自定义 HTTP 请求头）在此通道内可用，适用于服务商标明要求附加请求头的场景，例如：OpenRouter 要求的 `HTTP-Referer`/`X-Title`、企业网关要求的鉴权/溯源头。配置示例（`llm` 段或 `lightrag_llm` 段均同）：

```json
"litellm_kwargs": {
  "extra_headers": {
    "HTTP-Referer": "https://example.com",
    "X-Title": "Niu"
  }
}
```

配置里的值是**字面量**——没有变量替换机制，写什么字符串就原样发送什么。

**2. 会话亲和（sticky）动态注入（零配置自动）**：程序在出网 LLM 调用上自动注入每会话动态 id，支持服务商的 KV cache 亲和路由（同会话请求路由到同一后端槽位命中前缀缓存，不同会话分散到不同槽位）。**无需用户配置，默认启用**：

- **启用条件**：`apiBase` 域名命中内置域名表（含子域）时，自动注入该家自有 sticky 头，值为当前会话 id——`openrouter.ai` → `x-session-id`；`opencode.ai` → `x-opencode-session`。各发各的、不交叉互发。
- **各通道会话 id**：主对话 = `main`；子 Agent = 其派发身份（同步派发为 agent 名、异步派发为 unique_name，续答复用原 client 保持原 id）；LightRAG 知识图谱（含脑区 label 生成）= `lightrag`；MCP Sampling = `mcp-sampling`。
- **与静态头的关系**：用户配置的自定义键保留并一同发送；同键冲突时（如手动写了 `x-session-id`）**程序动态值权威**，覆盖配置里的静态值。

**边界与覆盖键**：

- **探测通道不注入**：能力探测/连接测试调用没有会话 id，永不发 sticky 头。
- **anthropic 类型不注入**：Anthropic 原生格式用 `cache_control` 显式缓存、无 sticky 路由需求，排除优先于一切（含下方覆盖键）。
- **覆盖键 `sticky_session_headers`**（位于 `litellm_kwargs` 内，三态，仅反代/特殊网关场景使用）：`"auto"`（缺省）按域名表启用；`"off"` 完全关闭注入（即使域名命中）；字符串列表（如 `["x-session-id"]`）替换该域默认头集、只发列表中键且**无条件发送**（不看域名是否命中）——用于 apiBase 不含官方域名但后端实为 OpenRouter/OpenCode 的反代场景。空列表等价 `"off"`，其他非法值按 `"off"` 处理。
- **与 drop_params 兼容**：`litellm_kwargs` 非空时程序自动开启 `drop_params`（厂商不支持的参数自动丢弃），实测 `extra_headers`（含注入头）不受其影响——LiteLLM 的 openai 兼容路径参数白名单原生包含它。
- **设置窗口不提供这些字段的可视化编辑**，需手动编辑 `~/.niu/config/user-config.json`（关闭程序后编辑；改后回设置窗口"测试连接并保存"验证连通）。保存时已有键会保留（仅 thinking 被增删），`extra_headers`/`sticky_session_headers` 不会被设置窗口保存覆盖。

**Agent 引导指引**：用户要求"给模型配置加某个请求头"时，静态值（Referer、鉴权头、固定追踪头）直接引导走本节 `litellm_kwargs.extra_headers`；会话亲和头（`x-session-id`/`x-opencode-session`）**无需配置**——程序按域名表自动注入，不要用写死的值硬凑语义。用户网关走反代、apiBase 域名不命中时，引导用 `sticky_session_headers` 列表态显式启用。

**命名配置（选择设置）**：模型配置经设置窗口"选择设置"保存为**命名配置**，合集存于 `~/.niu/config/llm-configs.json`——键 = 配置名（= `llm.presetId`），每条目 = `llm` + `lightrag_llm` 两段完整快照。在"选择设置"输入框输入新名字即保存当前配置为新条目；从下拉选择已有配置名则整条加载切换（两段同时回填）。常用端点配置示例见下方"火山方舟(Ark)端点配置说明"及各厂商配置示例。

**火山方舟(Ark)端点配置说明**

火山方舟提供两种计费端点，模型池相同，但功能权限有差异：

| 端点 | 地址 | 计费 | response_format | 适用场景 |
|------|------|------|-----------------|----------|
| 标准端点 | `https://ark.cn-beijing.volces.com/api/v3` | 按量计费 | 支持 | 主 Agent、LightRAG |
| Coding Plan | `https://ark.cn-beijing.volces.com/api/coding/v3` | 包月计费 | **不支持**（网关 400 拒绝） | 主 Agent |

**格式化输出（response_format）能力自动探测**

设置窗口"测试连接并保存"**保存成功之后**，主进程 fire-and-forget 调 `POST /api/probe-response-format-bg`，后端随即对**已保存的有效配置**跑一次有界探测——`lightrag_llm.model` 为空即继承主段，配了独立入库模型则用该段自己的连接，探测对象与运行时对象同源，前端不拼装任何参数。探测结论不回灌保存流程：保存早已落盘，探测失败/超时不会回滚配置、也不会给用户报错。

探测找出当前配置支持的最强**可发送**档位：

| 档位 | response_format.type | 约束 | 典型支持厂商 |
|------|---------------------|------|--------------|
| Tier 1（最强） | `json_schema` strict | 输出严格匹配 schema | OpenAI 真正支持 |
| Tier 2（中等） | `json_object` | 输出合法 JSON，不约束字段 | OpenAI、DeepSeek |
| Tier 3（最弱，兜底） | 无 response_format | prompt + `json_repair` 客户端容错 | 所有厂商兜底——**不写档位** |

**探测流程**：从 Tier 1 开始测，失败则降级测 Tier 2，两档都不过即判为 Tier 3（兜底语义）。每档失败条件：
- `param_conflict`：LiteLLM 抛 400 且错误文案含 `reasoning_effort`/`combination`（参数组合无效，如推理深度档位与思考链状态不兼容）——只判该档不支持并降级，**不阻断保存**
- `model_rejected`：LiteLLM 抛 `BadRequestError`/`UnsupportedParamsError`（模型/网关 4xx 拒绝，如豆包 Coding Plan）
- `gateway_blocked`：网关返回 200 但响应非合法 JSON（网关接受参数但模型输出漂移，如 GLM xopglm5）

**数值口径**：每档采样 **2 次**，两次全部通过才算该档支持，任何一次失败立即降级——防单次侥幸命中（网关偶发执行 schema）造成的假阳性；单次请求 `max_tokens=1024`（只要一条短 JSON，不被思考链吃光预算）、`read_timeout` 10 秒；整次探测墙钟预算 **20 秒**，到点立即以超时收尾（不判定、不写档位）；**探测期零内部重试**——限流、超时都只算该次采样失败，不 sleep 重发、不并发出第二条请求。

**合作式提示词**：提示词与 schema 同向要求，不做反向鉴别。探测提示词直接要求
`Return a JSON object with exactly one field: {"verdict":"SCHEMA_ENFORCED"}`，Tier 1 的
schema 要求的也正是这个对象（`required: ["verdict"]` + `enum: ["SCHEMA_ENFORCED"]` +
`additionalProperties: false`）。判定：响应是合法 JSON 且 `verdict` 精确等于
`SCHEMA_ENFORCED` → 该档 supported；拿不到合法 JSON 或 `verdict` 不符 → `gateway_blocked`
→ 降级测下一档。Tier 2（`json_object`）的判据更宽：只要响应是合法 JSON 对象即 supported，
`verdict` 不参与 Tier 2 判定。现行设计是合作式（提示词与 schema 要求一致）；旧设计反其道行之、用与 schema
矛盾的提示词做反向鉴别，代价是 flaky 网关下同一请求时胜时败、只能多采样投票，慢厂商单次采样
19–214s、整条链路无界。改合作式后判定稳定、预算有界（每档仍需 2 次采样全过才判支持）。

> 已知边界：网关静默忽略 `response_format`、但模型自己按提示词乖乖输出了合法 JSON 时，该档会被判
> supported（合作式的固有代价）。方向是安全的——判 supported 只是让这次探测升档成功，判不出则维持
> 既有档位，两种结果都不会阻断保存。

**写入配置**（档位唯一写入点：原子写 + 命名配置快照同步）：
- `lightrag_llm.capabilities.response_format_mode`：`"json_schema"` / `"json_object"`
- 同一 `capabilities` 对象里同时记 `model` / `api_base` / `probed_at`——档位与**探测时的模型和网关**绑定
- 若该段 `capabilities` 里留着**上一台模型**探测出的 `deny` / `input`（模型绑定键），换模型后写入档位时会一并丢弃——旧模型的约束不适用新模型，需要时重新探测
- **只有判出上面两档才写**；超时、网络异常、4xx、限流、只判到 Tier 3 兜底——**一律不写**，既有档位原样保留（一次瞬时失败不会把你已验证的档位清掉）
- `lightrag_llm.litellm_kwargs.allowed_openai_params` 由写入器随档位维护；`lightrag_llm.litellm_kwargs.response_format_mode` 是旧字段，**已不再生效**（读取层会剔除它，防止作为自定义字段透传给服务商）

**生效条件（model + api_base 双绑）**：运行时只读 `capabilities.response_format_mode`，并与当前有效 `model`、`api_base` 逐条核对——**两者都没变才生效**；任一变化即判废，回落 Tier 3（prompt_only：提示词要求 JSON + `json_repair` 容错）。所以换模型/换服务商后旧档位自动失效，无需手工清理。

**典型场景**：
- 豆包 Coding Plan 端点（`/api/coding/v3`，model=`ark-code-latest`）：
  网关行为非确定性（flaky），同一请求多次采样结果不稳定（有时执行
  json_schema strict、有时静默忽略）。**注意这是历史上对抗式设计下的结论**：
  当时提示词与 schema 相反，静默忽略时模型照提示词输出即判不通过，多次采样
  才能判出档位。当前是合作式（提示词与 schema 同向），网关静默忽略 `response_format`
  但模型照提示词输出了合法 JSON 时，该档会被判 **supported**（`_classify_probe_response_tier2`
  已注明这一假阳性边界）；运行时靠 `BadRequestError → prompt-only` 重试兜底，不会因误判
  而不可用
- GLM 端点（`maas-coding-api.cn-huabei-1.xf-yun.com/v2`，model=`xopglm5`）：网关接受但模型输出漂移，档位常判不出（不写档位即维持既有档位）
- OpenAI 官方：探测结果 `json_schema`

**字段缺失后的来源**：启动时不探测；从未在设置页保存过的旧配置保持缺键 → 运行时按 `prompt_only` 处理。后台探测拿不到可发送档位时也不补键，同样按 `prompt_only` 走。

**手动改档位已不生效**：手动编辑 `~/.niu/config/user-config.json` 的 `lightrag_llm.litellm_kwargs.response_format_mode` **不再影响出站请求**（旧字段只在读取层被剔除）。要让档位变化，回设置页保存一次、由后台探测重新写入；直接改 `capabilities.response_format_mode` 属于伪造"已验证"结论，还必须同时写对 `model`/`api_base` 绑定，不推荐。

**注意**：
- 探测调用会消耗约 200-400 token（两档各 2 次采样）。仅在"测试连接并保存"**保存成功之后**触发一次，启动与其它后台路径均不探测。
- 探测固定 20 秒预算，慢模型/思考链模型通常测不出档位 → 保持既有档位（从未探测过即 `prompt_only`），入库照常工作（走 Tier 3 兜底）；等该模型响应变快后重新保存一次即可升档。
- 探测独立于启动时的 LLM 连通性测试（启动探测只发 `hi` 判连通，两套判定互不复用），不影响启动速度。

> **重要**：LightRAG 的 keyword_extraction 依赖 `response_format`，必须使用标准端点。如果误用 Coding Plan 端点，后台探测判不出可发送档位（不写档位、也不清旧档位）——档位缺失或与当前 `model`+`api_base` 不匹配时，运行时不再发送该档，直接按 prompt-only 发（提示词要求 JSON + `json_repair` 容错）；若 provider 仍对带 `response_format` 的请求返回 400，运行时会自动降级为 prompt-only 重试。详见上方"格式化输出（response_format）能力自动探测"小节。

**火山方舟深度思考模型 + 工具调用配置**（重要）：

火山方舟的 `doubao-seed` 系列模型（包括 `ark-code-latest`）默认启用深度思考模式。当 `litellm_kwargs` 中未显式传递 `thinking` 参数时，API 没有结构化工具调用保障——模型偶发将 tool_call 放入 `reasoning_content` 的 `<seed:tool_call>` XML 格式，而非标准的 `tool_calls` 字段，导致工具调用丢失。

**主 Agent 必须配置**：
```json
"llm": {
  ...
  "litellm_kwargs": {
    "thinking": {"type": "enabled"}
  }
}
```

| `thinking` 值 | 效果 | 适用场景 |
|---------------|------|----------|
| `{"type": "enabled"}` | 显式启用深度思考，API 网关保障 tool_call 走标准通道 | **主 Agent（必须）** |
| `{"type": "disabled"}` | 禁用深度思考 | LightRAG 入库（需配合 `response_format`） |
| `{"type": "auto"}` | 模型自行决定 | 不推荐（行为不确定） |
| 不传 | 模型默认启用思考，但无 tool_call 保障 | **危险：工具调用可能丢失** |

> **注意**：`thinking` 参数通过 `litellm_kwargs` 原样透传给 LiteLLM，再由 VolcEngine 适配器转为 API 请求的 `extra_body.thinking` 字段。代码不做任何厂商判断，所有厂商特有参数都走这个透传通道。

**模型名格式差异**：

两种端点的模型池相同，但模型名格式不同：

| 端点 | 模型名格式 | 示例 |
|------|-----------|------|
| 标准端点 | 带日期后缀的全名 | `doubao-seed-2-0-pro-260215` |
| Coding Plan | 简短别名 | `doubao-seed-2.0-pro` |

> **注意**：在标准端点上使用 Coding Plan 的简短别名会返回 404；反之，在 Coding Plan 端点上两种格式都能用。

**LiteLLM 路由配置**：

使用 LiteLLM 调用火山方舟模型时，必须通过 `provider: "volcengine"` 走 VolcEngine 适配器路由。这是 LiteLLM 的标准机制：

| 配置方式 | 路由 | 结果 |
|----------|------|------|
| `provider: "volcengine"` + `model: "doubao-seed-2.0-pro"` | VolcEngine 适配器 | 正确：`thinking` 参数自动处理，厂商特有参数通过 `litellm_kwargs` 透传 |
| `model: "volcengine/doubao-seed-2.0-pro"`（无 provider） | VolcEngine 适配器 | 也可：LiteLLM 通过前缀推断路由，但不如 `provider` 显式 |
| `model: "doubao-seed-2.0-pro"`（无 provider 无前缀） | OpenAI 适配器 | **错误**：`thinking` 等火山特有参数无法传递 |

> **注意**：`type: "openai"` 是系统内部参数（区分 Anthropic/OpenAI 格式转换），不是 LiteLLM 的 `custom_llm_provider`。两者独立：`type` 控制格式，`provider` 控制路由。

**可用模型**：doubao-seed-2.0-code、doubao-seed-2.0-pro、doubao-seed-2.0-lite、minimax-m2.7、minimax-m3、glm-5.1、kimi-k2.6、deepseek-v4-pro、deepseek-v4-flash、ark-code-latest

**LightRAG 知识图谱 LLM 配置**：`lightrag_llm` 段

LightRAG 入库（实体提取、关系构建）使用与主 Agent 独立的 LLM 配置。`model` 和 `reasoning_effort` 是两个独立的配置维度，互不依赖。

**`lightrag_llm` 字段说明**：

| 字段 | 说明 | 建议值 |
|------|------|--------|
| `presetId` | 配置名（命名配置的名字，对应 `~/.niu/config/llm-configs.json` 合集中的条目键） | `doubao`（豆包，轻量快速） |
| `apiKey` | API Key。为空时自动继承 `llm` 段的 apiKey | 空（继承主配置） |
| `apiBase` | API 端点地址。为空时自动继承 `llm` 段的 apiBase | 空（继承主配置） |
| `model` | 模型名称。为空时使用主 Agent 同一模型 | `doubao-seed-2.0-pro`（Coding Plan 别名）或 `doubao-seed-2-0-pro-260215`（标准端点全名） |
| `type` | 类型：`openai` 或 `anthropic` | `openai` |
| `provider` | LiteLLM 路由参数，同 `llm` 段说明。火山引擎填 `"volcengine"` | `""` 或 `"volcengine"` |
| `reasoning_effort` | **推理深度档位（核心配置）** | 继承态：探测主 llm 后从下拉选择模型实际支持的档位；独立模型态（customized）：设置页控件禁用，由主 Agent 用 `set_lightrag_llm_config(reasoning_effort=...)` 写入；未探测时留空（模型默认） |
| `temperature` | LLM 采样温度。0.0 完全确定性，1.0 高随机度。为空时由系统兜底 0.2 | `0.2`（实体/关系抽取建议低温度避免 JSON 漂移） |
| `litellm_kwargs` | 厂商特有参数，同 `llm` 段说明。火山引擎知识图谱需传 `thinking` 和 `allowed_openai_params` | `{}` 或见配置示例 |
| `max_tokens` | 单次回复最大输出 token 数。**缺省不传**（用服务端默认）；为空时自动继承 `llm` 段的 max_tokens。入库调用一般不需要调大——结构化输出被截断（日志见 `finish_reason=length`）时再设 | 空 |

> **重要**：LightRAG 官方建议入库时不要使用带思考链的模型。思考链会大幅拉长单次实体提取耗时（甚至直接触发超时）。是否返回思考链由 `litellm_kwargs.thinking` 独立控制（与 `reasoning_effort` 是两个不同参数，互不替代）——火山方舟入库场景配置 `thinking: {"type": "disabled"}` 关闭思考链返回。`reasoning_effort` 只控制推理深度档位，默认由模型能力探测档案驱动（不预设固定档位，见下方"reasoning_effort 配置与测试指南"），即使主 Agent 使用思考链模型，只要入库段 thinking disabled + 探测出的合理档位，入库也不受影响。

> **温度值说明**：LightRAG 调 LLM 时如果不配 `temperature` 字段，系统兜底默认 `0.2`。这是为实体抽取、关系抽取等结构化任务优化的低温度值，避免高随机度导致 JSON 格式漂移、实体名不一致。如果需要更稳定的输出可设 `0.0`，需要更多创造性可设 `0.5~0.7`，但不建议超过 `1.0`。主 Agent / 子 Agent 的温度值在提示词文档里独立配置（主 Agent 0.6、子 Agent 多数 0.2），与此处的 `lightrag_llm.temperature` 完全独立，互不影响。

**reasoning_effort 参数说明**：

| 值 | 效果 | 建议场景 |
|----|------|----------|
| `none` | 完全禁用 | 建议初始使用时，根据模型情况自己测试后确定 |
| `low` | 浅层推理 | 模型推理速度极慢时，可选用 |
| `medium` | 中等推理 | 非入库的图谱查询任务；部分模型入库也可用 |
| `high` | 深度推理 | 建议用于入库（推理预算耗尽，输出质量高） |
| `xhigh` | 最深推理 | 不建议用于入库 |

**reasoning_effort 配置与测试指南**：

`reasoning_effort` 的最优值与模型基础能力强相关，不存在通用最优值，且**不同厂商/模型对取值范围的接受度不同**（部分服务端对不支持的取值直接 400，部分静默忽略）。系统通过**模型能力探测器**按"生产同参"实测每个模型真实支持的值域，写入能力档案后驱动配置页动态档位：

- **LightRAG 段默认档位由探测档案驱动**：继承态（`lightrag_llm.model` 为空）下用设置窗口"探测能力"按钮探测主 llm 即自动填充入库段档位，推理深度下拉只显示该模型**实际支持**的档位（厂商原生档位名原样），选择即写入 `lightrag_llm.reasoning_effort`；入库段配了独立模型时设置页控件禁用、该段无页面探测按钮——由主 Agent 用 `code_run` 探测（`probe(..., lightrag=True)`）后经 `set_lightrag_llm_config(reasoning_effort=...)` 写入。未探测时留空（由模型默认决定）。
- **探测按场景同参**：值域扫描 `[minimal, low, medium, high, xhigh, none, max]`，请求携带当前场景的 thinking 配置（lightrag 场景恒 disabled、llm 场景按用户配置）——**值域结论只对当前场景 thinking 成立**，不得外推到其他场景（如豆包 `disabled` 场景只接受 minimal/none，`high` + disabled 直接 400）。
- **档案位置**：`~/.niu/model_capabilities.json`，键 = `apiBase|model|llm` / `apiBase|model|lightrag`——换模型/换服务商后旧档案不适用，**必须重新探测**。

注意：各档的实体类型准确率 / 空响应率 / 综合评分，都是过往验证环境跑出来的数值（曾用 ark-code-latest 模型入库 SYSTEM_MANUAL.md 测得）。不同模型、不同环境差异很大，本手册不录具体值——按下方流程在你机器上标定后再定档。

关键发现：
1. **推理越深不一定越好**：推理token被模型内部消耗，不转化为输出质量。过度推理反而导致实体类型误分类（如子Agent被归为organization而非technology）
2. **补充提取受影响**：高推理级别下模型过度自信，判断"无需补充"，导致遗漏无法弥补
3. **不同模型差异很大**：能力强的模型（如 Claude、GPT-4o）在 `none` 或 `low` 即可高质量提取；能力有限的模型可能需要 `high`，但也可能适得其反

**换模型/换服务商后必须重新探测**：
- **设置窗口"探测能力"按钮**：仅 llm 段（对话模型）一个按钮，探测成功后自动刷新推理深度下拉（档案 supported 档位）。设置窗口没有入库段页面探测按钮——继承态下探测主 llm 自动填充入库段；入库段配独立模型时由主 Agent 用 `code_run` 探测（`probe(..., lightrag=True)`）后经 `set_lightrag_llm_config(reasoning_effort=...)` 写入
- **主 Agent 自主探测**（三个环境统一，用 `code_run` 跑，无需脚本文件）：
  ```python
  import json
  from niu_api.llm_proxy import get_llm_config
  from niu_api.model_probe import probe
  lightrag = False                                  # 入库场景改 True
  cfg = get_llm_config(use_lightrag_config=lightrag)
  user_cfg = json.loads(open('/Users/<用户名>/.niu/config/user-config.json').read())
  prof = probe(api_base=cfg["apibase"], api_key=cfg["apikey"], model=cfg["model"],
               api_type=cfg.get("type", "openai"), lightrag=lightrag, user_config=user_cfg)
  print(prof.get("probe_status"), prof.get("reasoning_effort"))
  ```
  - 探测预算：单场景 ≈11 次极小请求（由值域候选数量决定），总耗时视你的网络与模型响应速度而定——`code_run` 的 `timeout` 建议给足；双场景分两次调用

探测通过后，用同一文档入库并检查日志验证实际效果（见下方"入库质量检查方法"）。

**入库质量检查方法**：
1. 入库后检查日志目录 `logs/raw_http/YYYYMMDD/`，读取 `*_response.json` 文件
2. 检查空响应：响应体仅含 `<|COMPLETE|>` 或 content 为空，说明该轮提取失败
3. 检查实体类型：子Agent应为 technology 而非 person/organization；MCP服务器应为 technology 而非 organization
4. 检查违规节点：不应出现与 niu 根节点重名的实体
5. 检查补充提取：`*_response.json` 中补充提取应有实质内容（非仅 `<|COMPLETE|>`）
6. 如发现问题，调整 reasoning_effort 重新入库测试

**配置示例**：

主 Agent 用火山方舟 Coding Plan（完整配置）：
```json
"llm": {
  "presetId": "ark-code-latest",
  "apiKey": "你的API Key",
  "apiBase": "https://ark.cn-beijing.volces.com/api/coding/v3",
  "model": "ark-code-latest",
  "type": "openai",
  "provider": "volcengine",
  "reasoning_effort": "",
  "litellm_kwargs": {
    "thinking": {"type": "enabled"}
  }
}
```

场景一：主 Agent 用思考链模型，LightRAG 用轻量模型（推荐）：
```json
"lightrag_llm": {
  "presetId": "doubao",
  "apiKey": "",
  "apiBase": "https://ark.cn-beijing.volces.com/api/v3",
  "model": "doubao-seed-2-0-pro-260215",
  "type": "openai",
  "provider": "volcengine",
  "reasoning_effort": "low",
  "temperature": 0.2,
  "litellm_kwargs": {
    "thinking": {"type": "disabled"},
    "allowed_openai_params": ["response_format"]
  }
}
```

> **注意**：LightRAG 必须使用标准端点（apiBase 含 /api/v3），不能用 Coding Plan 端点（/api/coding/v3），因为 Coding Plan 网关 400 拒绝 response_format。保存后的后台探测判不出可发送档位时**不写档位、也不清旧档位**——顺序是：旧档位若仍与当前 `model`+`api_base` 匹配，运行时会**照常使用**它，只有 provider 真的返回 400 才降级为 prompt-only 重试；档位缺失或已判废时直接按 prompt-only 发（提示词要求 JSON + `json_repair` 容错）。豆包 Coding Plan 就是这种场景（保存本身照常成功，探测不参与判定）。model 必须用标准端点的全名格式（带日期后缀）。
> **LiteLLM 路由**：`provider: "volcengine"` 让 LiteLLM 走 VolcEngine 适配器。`litellm_kwargs` 中的 `thinking: {"type": "disabled"}` 关闭思考链（火山要求使用 response_format 时必须关闭），`allowed_openai_params: ["response_format"]` 让 VolcEngine 适配器透传 response_format 参数。

场景二：主 Agent 和 LightRAG 用同一模型，独立控制思考深度（零配置即生效）：
```json
"lightrag_llm": {
  "presetId": "",
  "apiKey": "",
  "apiBase": "",
  "model": "",
  "type": "openai",
  "provider": "",
  "reasoning_effort": "low",
  "temperature": 0.2,
  "litellm_kwargs": {}
}
```

场景三：能力强的模型，禁用思考链返回即可（如 Claude、GPT-4o）——注意"关思考链"用 `thinking` 参数，`reasoning_effort` 留空（模型默认）或选探测支持的低档位：
```json
"lightrag_llm": {
  "presetId": "",
  "apiKey": "",
  "apiBase": "",
  "model": "",
  "type": "openai",
  "provider": "",
  "reasoning_effort": "",
  "temperature": 0.2,
  "litellm_kwargs": {
    "thinking": {"type": "disabled"}
  }
}
```

**通过 MCP 工具动态修改**（无需重启）：
- 读取配置：调用 `get_lightrag_llm_config` 工具
- 修改配置：调用 `set_lightrag_llm_config` 工具，参数与字段名对应
- 清除模型（回退到主模型）：调用 `set_lightrag_llm_config(model="")`

**修改配置方式**（按推荐顺序）：

| 方式 | 说明 | 适用 |
|------|------|------|
| 设置窗口 | `/setup` 命令或托盘"设置"打开。完整流程：填基础字段 → 探测能力 → 选档位 → 测试连接并保存 | **推荐**——唯一带能力探测与参数组合校验的入口 |
| MCP 工具 | `set_lightrag_llm_config` / `get_lightrag_llm_config`（运行中修改，无需重启） | 仅调整入库段字段时的快捷方式 |
| 手动编辑 `~/.niu/config/user-config.json` | 关闭程序后编辑 | **最后手段**——绕过探测档案驱动与 testAndSave 参数组合校验，可能写入无效组合（如 `high` + disabled → 400）；改后必须回设置窗口"测试连接并保存"验证 |

**Agent 引导用户配置指南**（最佳效果）：

当用户要求配置模型/更换模型/调整参数时，按以下流程引导用户在设置窗口操作——**不要替用户手改配置文件**：

1. **打开设置窗口**：告诉用户输入 `/setup` 命令，或点托盘图标 → 设置。
2. **基础配置**：引导选择预设，或填入 API Key / 地址 / 模型 / 类型。提醒：模型名**大小写敏感**，从服务商控制台复制原样粘贴；不确定模型名时查该服务商文档或先探测验证。
3. **探测能力**：点"探测能力（对话模型）"按钮——探测完成后推理深度下拉只显示该模型**实际支持**的档位。入库段若继承主模型（`lightrag_llm.model` 为空，默认），探测主 llm 会自动填充入库段，无需单独探测。
4. **选档位**：llm 段按对话需求选（深度思考选 high，速度优先选 low/medium）；入库段按知识图谱质量选——见上文"reasoning_effort 配置与测试指南"实测数据（能力强的模型 none/low 即可高质量提取，**不要盲目 high**；不同模型差异大，以探测档案为准）。
4.5 **输出上限（可选）**：长回复被截断（回复不完整/报告断尾，或日志 `finish_reason=length`）时，引导用户在"输出上限 (max_tokens)"填入更大值（如 `8192`/`16384`），再点"测试连接并保存"——测试会顺带校验该值合法性（非法值服务端 400 阻断）。思考链模型尤其注意：thinking 与正文共享该预算。
5. **测试连接并保存**：点按钮——程序发一条真实 `hi` 测连通性（生产同参，顺带校验 `max_tokens` 等参数合法性），通过即**立即保存**；保存后后台再跑一次格式化输出能力探测，结论写进配置 `capabilities`（不阻断保存、失败静默，20 秒内结束）。若连通性测试报错（401/400/超时），按提示回第 2 步检查地址/Key/模型名后重试。
6. **验证效果**：入库一个文档，按上文"入库质量检查方法"检查日志确认提取质量；对话侧直接发消息观察回复。

> **边界**：仅当用户明确要求"帮我直接改配置文件"、或设置窗口不可用（如后端异常）时，才允许 Agent 手动修改 `user-config.json`——修改后必须告知用户回设置窗口"测试连接并保存"做一次校验。

**配置独立入库模型（第二个模型）**：

设置窗口的入库卡片**只支持继承场景**（`lightrag_llm.model` 为空 = 用主模型，只显示一个探测按钮）——它没有暴露入库段的 API Key/地址/模型输入框。当用户需要**独立的入库模型**（如主对话用思考链模型、入库用轻量模型）时，必须由 Agent 协助：

1. **写入配置**：调用 MCP 工具 `set_lightrag_llm_config`（config-manager 服务器）：
   - 按预设：`set_lightrag_llm_config(preset_id="doubao")`（自动填 apiBase/model/type）
   - 完全自定义：`set_lightrag_llm_config(api_key="…", api_base="https://ark.cn-beijing.volces.com/api/v3", model="doubao-seed-2-0-pro-260215", llm_type="openai")`
   - 输出上限：`set_lightrag_llm_config(max_tokens=8192)`；`max_tokens=0` 清除（回退不传）；读回确认用 `get_lightrag_llm_config`
   - 回退继承：`set_lightrag_llm_config(model="")`（清除独立模型，reasoning_effort 和 max_tokens 保留——均独立维度）
2. **探测档位**：入库模型配好后该卡片整容器变灰，设置页没有入库段探测按钮——需要探测时由主 Agent 用 `code_run` 跑 `niu_api.model_probe.probe(..., lightrag=True)`（代码见下文「Agent 自主评测新模型能力」），探测写入 `|lightrag` 档案。
3. **校验保存**：customized 态下入库卡片三控件（思考链/推理深度/温度）全部禁用——用户无法在页面选入库档位，程序也不对入库段做探测；点"测试连接并保存"只测主模型连通性（保存按钮点亮只看主模型字段选齐），`lightrag_llm` 段原样透传、随主配置一并落盘。入库档位本身由主 Agent 在第 2 步 `code_run` 探测后直接经 `set_lightrag_llm_config(reasoning_effort=...)` 写入，不依赖设置页保存。

> 独立入库模型建议：轻量快速（如豆包标准端点 `doubao-seed-2-0-pro-260215`），`thinking: {"type": "disabled"}` 关闭思考链（入库建议），`temperature` 建议 0.2 或更低；若用火山方舟，必须用**标准端点**（含 `/api/v3`）——Coding Plan 端点 400 拒绝 response_format，入库无法工作。

**Agent 自主评测新模型能力**：

Agent 可以自己启动评测代码评估一个新模型，无需用户手动操作。评测核心 = `niu_api.model_probe.probe`（真实 LLM 调用，按生产同参扫描模型支持的推理深度值域）——用 `code_run` 直接跑下面这段代码即可（**无需任何脚本文件，三个环境统一**）：

```python
import json
from niu_api.llm_proxy import get_llm_config
from niu_api.model_probe import probe

lightrag = False                                  # 入库场景改 True
cfg = get_llm_config(use_lightrag_config=lightrag)
user_cfg = json.loads(open('/Users/<用户名>/.niu/config/user-config.json').read())
prof = probe(api_base=cfg["apibase"], api_key=cfg["apikey"], model=cfg["model"],
             api_type=cfg.get("type", "openai"), lightrag=lightrag, user_config=user_cfg)
print(prof.get("probe_status"))                   # ok / partial / failed
print(prof.get("reasoning_effort"))               # supported / unsupported 档位
```

> 需评测**尚未写入配置**的候选模型时，把 `cfg[...]` 换成目标模型的 `apiBase`/`apiKey`/`model` 字符串即可；`probe` 只探测、不改配置（探测结果写 `~/.niu/model_capabilities.json` 档案；`deny` 写入仅在探测模型 == 当前配置模型时发生）。

**何时评测**：用户换模型/换服务商/不确定模型支持哪些档位时；或用户要求"帮我看看这个模型能不能用/支持什么档位"。

**评测流程与结果**：
1. 先向用户确认模型名（**大小写敏感**——从服务商控制台复制原样粘贴；zen/go 包月端点模型名全小写）与 API Key 归属（避免把用户 key 用于未知端点）。
2. 跑上面代码（`lightrag=False` = 对话场景，`True` = 入库场景）。**评测要真实连接模型，须在目标机执行**；若 Niu 运行中且目标是当前配置的**对话模型**（llm 段），可引导用户直接用设置页"探测能力"按钮（同核心、免代码）；**入库段**（`lightrag=True`）没有页面探测按钮——一律走 `code_run`。
3. `probe_status`：`ok`/`partial` = 档案已更新（`~/.niu/model_capabilities.json`，键 `apiBase|model|llm` / `|lightrag`）；`failed` = 探测失败**保持旧档案**（检查 429 限流/401 认证/404 模型名后重试）。
4. 评测后：告诉用户该模型支持的档位清单——llm 段（或继承态入库段）引导在设置窗口选档位 → "测试连接并保存"完成配置；入库段配了独立模型时页面无下拉可选，直接 `set_lightrag_llm_config(reasoning_effort="low")` 写入。
5. 预算提示：单场景 ≈11 次极小请求（由值域候选数量决定），总耗时视你的网络与模型响应速度而定——`code_run` 的 `timeout` 建议给足；双场景分两次调用。

> **评测纪律**：①评测消耗用户 API 配额（11 次极小请求），先征得用户同意；②评测值域只对**当前场景 thinking 配置**成立（lightrag 恒 disabled、llm 按用户配置）——不要把一个场景测出的档位外推到另一个场景；③评测不是测试对话质量——档位支持 ≠ 输出质量，质量评估按上文"入库质量检查方法"或对话实测。

#### 参数约束（deny）

不同模型对同一参数的**取值域**约束不同：部分模型只接受 `temperature=1`（推理模型族常见——K3、OpenAI o1/o3/gpt-5 均如此），发送其他值服务端**直接 400 拒收**（报错形如 `invalid temperature: only 1 is allowed for this model`，请求作废、零输出）。这类约束不在 OpenAI 协议规范内、litellm 注册表也不表达（注册表只描述参数"支持与否"，不描述值域），故 Niu 用「探测 + deny」自行适配。

**设计原则：只 deny 不改值**——程序只做确定性判断「这个参数被拒了 → 以后不发它」（模型用自身默认值）；程序**不解析**"允许值是多少"（那属自然语言理解，非程序能力）。因此各处的温度调优值（主 Agent 0.6 / 子 Agent 0.2–0.3 / 知识图谱 0.2）**全部保留**，只对被拒的模型不发送该参数。

**机制**：

1. **探测（deny 生产者）**：「探测能力」流程**最前面**含「参数可用性段」——用**当前实际会发送的参数组合**发一条真实请求；400 且能定位到具体被拒参数 → 写入该段 `capabilities.deny`，移除该参数重试，直至通过（累积移除，最坏 ≤8 次请求，总耗时视你的机器与网络而定）
   - 候选参数（**白名单** 7 项）：`temperature` / `top_p` / `presence_penalty` / `frequency_penalty` / `seed` / `logit_bias` / `max_tokens`
   - 候选值 = **运行时实际发送值**（含提示词文档 frontmatter 的温度，如 `config/agents/niu.md` 的 `temperature: 0.6`）——与生产同源，"测的就是会发的"
   - `response_format` **不在候选内**（该参数由独立的格式化输出档位探测治理：json_schema → json_object → prompt_only 兜底，见 1.2「格式化输出（response_format）能力自动探测」）
   - 定位不出具体参数的 400（网关泛化报错）→ **不写 deny**、保持旧值、探测状态 `failed`（不猜）
   - 探测段先于 `reasoning_effort` 值域扫描执行（否则该段失败会提前中断，deny 落不了盘）
2. **存储**：`~/.niu/config/user-config.json` 对应段 `capabilities.deny: ["temperature", ...]`；`presetId` 非空时同步 upsert 命名配置合集（`llm-configs.json`）该条目快照
3. **发送过滤**：`LiteLLMSession` 单点——请求参数组装完成后删除 `deny` 在列的参数（含 `litellm_kwargs` / `extra_body` 内同名键）。**覆盖全部 LLM 出站**：主对话、子 Agent、知识图谱入库与查询、脑区 label 生成、设置页「测试连接并保存」、档位探测
4. **绑定与隔离**：`capabilities.model` 必须等于当前 `model` 才生效（换模型后旧 deny 不串用）；`deny` 与视觉能力 `input` 同居一个 `capabilities` 对象但**互不覆盖**（各自只增删自己的键）

**两段独立（关键）**：

| 场景 | 行为 |
|---|---|
| **统一主模型**（`lightrag_llm.model` 为空，默认） | 入库链路继承主 `llm` 段 `capabilities`——**探测主模型即覆盖入库与脑区**，无需单独探测 |
| **入库段配独立模型**（`lightrag_llm.model` 非空） | 入库段用**自己的** `capabilities`——设置页没有入库段探测按钮（该段被主 Agent 自定义后整卡片变灰），须由主 Agent 用 `code_run` 跑 `niu_api.model_probe.probe(..., lightrag=True)` **单独探测该段**，否则其参数约束不被过滤，文件入库会被 400 拒收且无自动降级 |

> `vision_llm` 段（第三方视觉模型）同理独立——其模型的参数约束也需对该段探测。

**触发方式**：

- **设置页**（推荐给用户）：`/setup` 打开——只有 `llm` 段（对话模型）一个「探测能力」按钮，没有入库段页面探测按钮；入库段探测走下面「主 Agent 自主探测」（`code_run` + `probe(..., lightrag=True)`）。探测完成即更新该段 `capabilities.deny`，**无需重启**（会话按配置变化自动重建）
- **主 Agent 自主探测**（三个环境统一——开发机 / macOS 包 / Windows 包均可）：用 `code_run` 直接跑下面这段代码（探测核心是 `niu_api.model_probe.probe`，无需任何脚本文件；`lightrag=False` 探对话场景、`True` 探入库场景）：

  ```python
  import json
  from niu_api.llm_proxy import get_llm_config
  from niu_api.model_probe import probe

  lightrag = False                                  # 入库场景改 True
  cfg = get_llm_config(use_lightrag_config=lightrag)
  user_cfg = json.loads(open('/Users/<用户名>/.niu/config/user-config.json').read())
  prof = probe(api_base=cfg["apibase"], api_key=cfg["apikey"], model=cfg["model"],
               api_type=cfg.get("type", "openai"), lightrag=lightrag, user_config=user_cfg)
  print(prof.get("probe_status"))                   # ok / partial / failed
  ```

  探测完成即写盘（`probe_status != failed` 时）；`failed` = 定位失败或网络问题，**保持旧值不变**。单段耗时视你的机器与网络而定，`code_run` 的 `timeout` 建议给足
- **换模型/服务商后必须重新探测**：旧模型的 deny 不适用新模型（`capabilities.model` 绑定即为此）；重探测时**上次 deny 中"本次仍发送且通过"的参数会被清出**（洗白），本次未发送到的参数保留旧判定

**排查**：

| 现象 | 处理 |
|---|---|
| 模型报 400 且消息含参数名（`invalid temperature: ...` / `'x' does not support ...`） | llm 段（对话模型）用设置页「探测能力」按钮重新探测；入库段由主 Agent 用 `code_run` 跑 `niu_api.model_probe.probe(..., lightrag=True)` 重探该段——探测会定位并 deny 掉它 |
| 确认某参数是否已被 deny | 查 `~/.niu/config/user-config.json` 对应段 `capabilities.deny`；已列出则不会再发送该参数 |
| 换了独立入库模型后文件入库报 400 | 该段未探测（见「两段独立」）——设置页没有入库段探测按钮，由主 Agent 用 `code_run` 跑 `niu_api.model_probe.probe(..., lightrag=True)` 探测该段 |
| 换回原模型后参数又被拒 | 重探测该段（洗白机制） |
| 白名单外参数被拒 | 不在自动处理范围（白名单设计）——`response_format` 见「格式化输出档位探测」、`reasoning_effort`/`thinking` 见值域探测章节 |

> **打包版无控制台窗口、日志不可见**——核对以上配置文件为准；终端启动运行时，每个会话首次过滤会打印 `[PARAM-DENY] deny 过滤生效 (model=...): removed=[...]`。

### 1.3 上下文配置

**配置文件**：`~/.niu/config/user-config.json` 中的 `context` 段

```json
{
  "context": {
    "contextWindowSize": 200000,
    "warningThreshold": 0.8,
    "sleepTriggerMinutes": 5
  }
}
```

**字段说明**：

| 字段 | 说明 | 默认值 | 范围 |
|------|------|--------|------|
| `contextWindowSize` | 模型上下文窗口大小（tokens） | 200000 | 32000 ~ 2000000 |
| `warningThreshold` | 溢出警告阈值，校准后上下文使用率超过此值触发批量压实（滞回：<78% 复位） | 0.8 | 0.0 ~ 1.0 |
| `sleepTriggerMinutes` | 空闲多久后触发睡眠整理（分钟） | 5 | > 0 |

**常见模型的 contextWindowSize**：

| 模型 | 上下文窗口 | 配置值 |
|------|-----------|--------|
| GPT-4o-mini | 128K | 128000 |
| GPT-4o | 128K | 128000 |
| Claude 3.5 Sonnet | 200K | 200000 |
| DeepSeek V3 (deepseek-chat) | 64K | 64000 |
| DeepSeek R1 (deepseek-reasoner) | 128K | 128000 |
| Qwen2.5-Turbo | 1M | 1000000 |
| 本地 Ollama 模型 | 取决于模型 | 按实际配置 |

> **注意**：`contextWindowSize` 与模型强相关，切换模型后需同步更新此值。设置窗口主界面可直接配置此值，高级选项中可配置溢出阈值等参数。

**修改配置方式**：
- **方式一（推荐）**：通过设置窗口修改（首次启动自动弹出，`contextWindowSize` 在主界面，阈值参数点"高级选项"展开）
- **方式二**：关闭程序后，手动编辑 `~/.niu/config/user-config.json`

**上下文相关字段**：

| 字段 | 说明 | 默认值 |
|------|------|--------|

| `keepRecentTurns` | 压实后保留的最近会话轮数 | 3 |
| `journalScheduledEnabled` | 每日 18 点定时整理工作日志到 journal.md | true |

#### 你需要知道的行为变化

- **对话历史不会丢失**：早期对话超出原文窗口后，会被归档为带编号的「历史块」。AI 看到的是一份历史索引（每块一行摘要），需要时 AI 会自动调用取回工具读取任意块的**逐字原文**——你也可以直接说"把第 3 块的内容调出来看看"。
- **/compact 压缩需要一点时间**：手动压缩是受控压缩（先提炼内容入库 → 模型写承上启下总结 → 机械压实），不是纯机械操作，耗时视上下文大小从秒级到分钟级；忙时在任务间隙执行、不打断当前任务，闲时立即执行，**永不停止 Agent**。所有被收起的早期内容都还在，随时可取回。
- **上下文圆环跳变属正常**：使用率圆环基于服务端返回的真实 token 数与本地估算校准，压实发生后圆环会明显回落、偶发小幅跳变——这是校准机制在正常工作，不代表异常。
- **/new 与 /clear 清空彻底但保留日记**：清空全部对话及派生数据（归档块、缓存等）；journal.md 工作日志作为长期资产**不会被清空**。
- **每日自动整理工作日志**：每天 18 点系统自动把当天新增对话整理进 journal.md（活跃对话时会自动避让等待），无需手动触发。

### 1.4 知识图谱

知识图谱基于 LightRAG 引擎，支持文档入库后的自动实体提取和关系构建。

**查询方式**：
- 直接向大模型提问（如："XXX 和 YYY 有什么关系？"）
- 通过知识图谱可视化界面浏览实体关系（`/api/kg/snapshot`、`/api/kg/explore`）

**存储位置**：`~/.niu/lightrag_storage/`（LightRAG 固定存储路径，不随 workspace.path 变化）

**架构说明**：知识图谱和向量检索由 `lightrag-server` 统一提供（23 个工具）；独立的 `kg-server`（KuzuDB）和 `vector-store` 已禁用（`preload: false`）。

**注意**：文档入库时，LightRAG 自动完成实体提取、关系构建和向量索引，无需手动操作。

**注意**：并非所有文档格式都支持知识图谱入库，详见下方"1.5 支持的文件格式"。

**关系方向**：图谱关系为无向存储——查询返回的 source/target 顺序不代表方向，方向语义在关系描述文本中（如"示例用户 属于 人际关系脑区"）。系统已在工具描述中说明此契约，Agent 会按描述文本解读方向。

**时间链**：会话实体按日期以 `followed_by` 相连（如 `2026-08-08会话 → 2026-08-09会话`），由系统自动补全维护。询问"之前/后来/某天发生了什么"时，可让 Agent 沿时间链查询（timeline_query）或定位对应日期的会话实体展开当天内容。

**入库参数配置**：LightRAG 入库参数（并发数、分片大小、补充提取次数等）可在 `~/.niu/preferences.json` 的 `lightrag` 配置段调整，详见 [知识检索运维手册](manual-vector-store.md) 第 8.5 节。

**入库模型与思考链配置**：LightRAG 入库使用的模型和推理深度档位在 `~/.niu/config/user-config.json` 的 `lightrag_llm` 配置段设置，详见上方 1.2 节"LightRAG 知识图谱 LLM 配置"。思考链返回由 `litellm_kwargs.thinking` 独立控制（火山方舟入库配置 `thinking: {"type": "disabled"}` 关闭，防止深度思考导致入库超时）；`reasoning_effort`（推理深度档位）由模型能力探测档案驱动，默认不预设固定档位。

**LightRAG 操作超时**（`~/.niu/preferences.json` 的 `lightrag` 段，缺省值已显式列出，首次运行按此写入）：

| 键 | 默认 | 说明 |
|---|---|---|
| `insert_timeout` | 600 | 文档/照片入库超时（秒）。大文档分块分析可能数分钟，模型慢时调大 |
| `query_timeout` | 120 | 知识图谱语义查询/图谱快照超时（秒） |
| `delete_timeout` | 300 | 文档/实体删除超时（秒） |
| `status_timeout` | 30 | 处理状态/图谱标签等轻量查询超时（秒） |
| `merge_timeout` | 300 | 实体合并超时（秒） |

配置示例：

```json
{
  "lightrag": {
    "embedding_model": "embeddinggemma-2",
    "reranker_model": "none",
    "insert_timeout": 600,
    "query_timeout": 120,
    "delete_timeout": 300,
    "status_timeout": 30,
    "merge_timeout": 300
  }
}
```

> 生效方式：主对话/子 Agent 的 `read_timeout`（user-config.json 的 llm 段）修改后需**重启 Niu** 生效；知识图谱 LLM 调用的 `read_timeout`（lightrag_llm 段或继承的 llm 段）与 LightRAG 操作超时（preferences.json 的 lightrag 段）每次操作实时读取配置，**修改后即时生效**。这些高级设置建议通过设置窗口操作；确需运行中调整时可调用 MCP 工具（如 `set_lightrag_llm_config`）即时生效。

### 1.5 支持的文件格式

Niu 有两种入库能力，格式支持范围不同：

**文件存储入库**：将文件复制到知识库目录，所有文档格式均支持。

**知识图谱入库**：将文件内容写入 LightRAG 知识图谱，仅支持以下格式。

#### 文件存储支持的格式

| 格式 | 扩展名 | 知识图谱入库 |
|------|--------|-------------|
| PDF | .pdf | 支持 |
| Word | .docx | 支持 |
| Excel | .xlsx | 支持 |
| PowerPoint | .pptx | 支持 |
| 纯文本 | .txt | 支持 |
| Markdown | .md | 支持 |
| HTML | .html | 支持 |

#### 不支持知识图谱入库的格式及原因

| 扩展名 | 原因 |
|--------|------|
| .doc | 旧版二进制格式（OLE2），无法可靠提取纯文本 |
| .xls | 旧版二进制格式（BIFF），无法可靠提取纯文本 |
| .ppt | 旧版二进制格式，无法可靠提取纯文本 |
| WPS 假 .docx | WPS 创建的 .docx 文件实际是 OLE2 格式（旧版 .doc），程序会自动检测并标记为不支持知识图谱入库 |

> **建议**：如果 .doc/.xls/.ppt 文件需要入库知识图谱，请先用 Office 或 WPS 另存为 .docx/.xlsx/.pptx 格式。

#### 照片入库支持的格式

| 格式 | 扩展名 | 说明 |
|------|--------|------|
| JPEG | .jpg / .jpeg | 支持存储 + 人脸识别 |
| PNG | .png | 支持存储 + 人脸识别 |
| GIF | .gif | 支持存储 + 人脸识别 |
| BMP | .bmp | 支持存储 + 人脸识别 |
| WebP | .webp | 支持存储 + 人脸识别 |
| HEIC | .heic / .heif | 支持存储 + 人脸识别 |

> 照片格式仅支持存储和人脸识别，不支持知识图谱入库。

详细格式说明和常见问题，请参阅 [文件格式支持手册](manual-file-formats.md)。

### 1.6 记忆管理

记忆系统分为两层：

**1. 用户长期记忆（memory.json，驻留系统提示词）**
- 存储路径：`~/.niu/memory.json` 的 `permanent` 数组
- 工具：`user_memory_remember`、`user_memory_forget`、`user_memory_list`
- 容量：最多 10 条（1 条工作便签 + 9 条长期记忆），每条不超过 200 token
- 便签（type=task）：新任务自动覆盖旧便签
- 特点：每轮对话自动注入系统提示词，大模型始终可见

**2. 话题暂存（park/recall，暂存告一段落的话题）**
- 用户说「这事先告一段落/回头再说/先放着」时，主 Agent 自动把该话题暂存（`~/.niu/memory.json` 的 `parked` 数组，最多 10 条）
- 暂存后每轮对话的上下文都会出现一行 `[暂存事项]` 提醒（摘要一句话，随时可召回）
- 用户提起之前暂存的话题时，主 Agent 按提醒行序号召回，恢复该话题的上下文后继续处理；**召回即从暂存列表移除**
- 与工作便签的区分：便签=进行中任务进度（1 条自动覆盖）；暂存=被叫停的多个话题（多条并存）

**用户信息配置（memory.json 的 user 字段）**：

| 字段 | 说明 | 示例 |
|------|------|------|
| `name` | 用户真实姓名 | 示例用户 |
| `nickname` | 用户称呼/昵称，主Agent用此称呼用户 | 老板 |
| `occupation` | 用户职业，影响内容提取和日志编写的专业视角 | 软件工程师 |
| `organization` | 用户工作单位，影响内容提取和日志编写的专业视角 | 某科技公司 |

- 这些信息会自动注入到主Agent和子Agent的系统提示词中
- 缺失时主Agent会主动询问用户并写入
- 修改方式：告诉主Agent"我的职业是XXX"或"我在XXX工作"，主Agent会自动更新 memory.json

**2. 语义记忆（知识图谱 LightRAG）**
- 工具：`remember`、`recall`、`update_memory`、`get_memory_stats`、`cleanup_memories`、`link_memories`
- 特点：基于语义相似度检索 + 知识图谱关联，支持大量信息
- 用途：对话摘要、技术笔记、经验知识等

**操作示例**：
- 查看记忆：问 "你记得我的什么信息？"
- 添加记忆：说 "记住我的工作单位是 XXX"
- 删除记忆：说 "忘记我的工作单位信息"

### 1.7 首次使用（firstRun）

**触发条件**：`~/.niu/memory.json` 中 `firstRun` 为 `true`

**大模型处理流程**：

1. 在 system prompt 中看到"## 首次使用"段落
2. 主动询问用户工作目录
3. 用户回答路径（如：E:/我的知识库）
4. 大模型用 bash 工具完成设置：
   - 创建目录（如果不存在）
   - 写入 `~/.niu/memory.json`：设置 `workspace.path`，将 `firstRun` 设为 `false`

> 代码中实际将 `firstRun` 设为 `false`，而非删除该字段。

5. 大模型询问用户基本信息（真实姓名、称呼、职业、工作单位），用户回答后写入 memory.json 的 user 字段

6. 完成后，下一轮对话起不再出现首次使用提示（memory.json 每轮重读，写入后立即生效）

**禁止事项**：
- 不要询问用户 API Key（由设置窗口处理）
- 只询问工作目录

### 1.8 常见问题

**Q: 数据存储在哪里？**
```
A: 数据分布在两个位置：

~/.niu/ 目录：
- 历史对话：~/.niu/messages.db
- 用户记忆：~/.niu/memory.json
- 知识图谱：~/.niu/lightrag_storage/
- 定时任务：~/.niu/scheduled_tasks.db
- 程序配置：config/ 目录

工作区目录（由 workspace.path 决定）：
- 定时任务：{workspace}/scheduled_tasks.db（优先路径）
- 入库文档：{workspace}/documents/
```

**Q: 可以离线使用吗？**
```
A: 可以！所有功能都支持离线，除了：
- 首次启动下载模型（需要网络）
- 云端 LLM API（需要网络）

本地 Ollama + 预下载模型 = 完全离线使用
```

**Q: 如何备份数据？**
```
A: 定期复制以下目录：
- ~/.niu/        (记忆、对话记录、知识图谱、定时任务、配置)
- {workspace}/documents/   (入库文档)

workspace 路径在 ~/.niu/memory.json 的 workspace.path 字段中。
```

**Q: 支持多用户吗？**
```
A: 当前版本为单用户设计，所有数据在本地。
多用户支持计划在未来版本中实现。
```

**Q: GPU 加速有什么要求？**
```
A: NVIDIA GPU：
- 显卡：GTX 1060 或更高
- CUDA：安装 CUDA Toolkit 12.x
- 安装：pip install onnxruntime-gpu

Windows + 任意 GPU：
- 安装：pip install onnxruntime-directml
- 无需 CUDA
```

**Q: 如何卸载？**
```
A: 1. 关闭程序
   2. 删除安装目录
   3. 删除用户数据（可选）：
      - C:\Users\用户名\.niu\
```

### 1.9 日志配置

**配置文件**：`~/.niu/config/user-config.json`（首次启动从 bundle 内 `config/user-config.json` 模板复制）

**配置字段**：

````json
{
  "logging": {
    "enabled": false,
    "level": "INFO"
  }
}
````

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `enabled` | bool | `false` | 日志总开关。`false` 时所有日志输出关闭（见下表），`true` 时按 `level` 输出 |
| `level` | string | `"INFO"` | 日志级别：`DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL` |

**关闭日志时（`enabled=false`，缺省）受控的日志源**：

| 日志源 | 文件路径 | 控制方式 |
|--------|----------|----------|
| Python loguru sink | stderr | `logger.disable("")` 全局禁用 |
| Python stdlib logging | stderr | `logging.disable(CRITICAL)` 禁用 10+ 处散落 logger |
| uvicorn 访问日志 | stderr | `log_level="critical"` + `access_log=False` |
| raw_http transport 层日志 | `~/.niu/logs/raw_http/YYYYMMDD/NNNNNN.json` | `install_http_logger()` 不 patch HTTP client + 幂等守卫 |
| raw_http 应用层日志 | `~/.niu/logs/raw_http/YYYYMMDD/NNNNNN_request.json` + `_response.json` | `_write_raw_log()` 静默跳过 |
| LLM interaction 可读日志 | `~/.niu/logs/llm_interaction_YYYYMMDD.log` | `_write_interaction_log()` 静默跳过 |
| 飞书 adapter stderr | `~/.niu/logs/im_adapter_stderr.log` | `subprocess.DEVNULL` 代替文件重定向 |
| /http-log/ HTTP 日志查看服务 | http://localhost:9876/http-log/ | router 不挂载（返回 404） |
| Rust tracing | stderr | `tracing_subscriber` 不 init（tracing 调用静默丢弃） |

**不受日志开关控制的诊断日志**（关键诊断必须保留）：

| 日志源 | 文件路径 | 用途 |
|--------|----------|------|
| launcher 致命错误 | `~/.niu/logs/launcher_error.log` | 启动失败诊断（API 未运行、Electron 启动失败等），用 `time` crate 格式化时间戳 |
| gateway 致命错误 | `~/.niu/logs/gateway_error.log` | 飞书 adapter 启动失败诊断（app_id 配错、端口占用、credentials 缺失） |


**日志目录**：

所有运行时日志统一写入 `~/.niu/logs/`（macOS/Linux）或 `%USERPROFILE%\.niu\logs\`（Windows），不在 bundle 内（macOS Gatekeeper 禁止运行时改 bundle 内文件）。

**Windows 控制台窗口**：

Windows release build 下，niu.exe 编译为 GUI 子系统（`#![cfg_attr(all(target_os="windows", not(debug_assertions)), windows_subsystem="windows")]`），双击不弹 cmd 窗口。debug build 保留 console 方便调试。

**macOS 控制台窗口**：

macOS 下构造 `niu.app` bundle（`Info.plist` 含 `LSUIElement=true`），Finder 双击不弹 Terminal。命令行 `./niu` 裸二进制仍保留供开发调试。

### 1.10 视觉模型配置与自测（vision_llm.models）

`analyze_image` 按 `vision_llm.models` 数组顺序依次尝试模型，前一个不可用自动降级到下一个；主模型有视觉时它自己就是链首。机制结论见 [SYSTEM_MANUAL.md「多视觉模型自动降级」](SYSTEM_MANUAL.md)。

#### 配置格式

`models` 是对象数组，**数组顺序 = 尝试顺序**；每项空键独立继承主 llm 段（继承仅限 `apiKey`/`apiBase`/`type`/`provider`/`litellm_kwargs`——为空则继承）——所以只需写各模型不同的字段（通常只有 `model`/`apiBase`/`apiKey`）。`max_tokens` **不继承、不写就是不限制**（思考型模型的推理链与正文共享该预算，写死小值会让正文为空；确需硬性上限时才设，且不得小于 500）：

```json
"vision_llm": {
  "models": [
    { "model": "glm-4.6v-flash", "apiBase": "https://open.bigmodel.cn/api/paas/v4", "apiKey": "sk-…" },
    { "model": "qwen38-xl", "apiBase": "http://127.0.0.1:8080/v1", "apiKey": "sk-local" }
  ]
}
```

> 无效链节（非对象、或 `model` 为空/非字符串）**跳过 + 日志告警**——不继承主 llm 的 `model`（那会变成「拿主模型当视觉模型」的静默错误端点调用）。跳过后有效链为空 → 视为未配置（返回含配置指引的明确错误）。

#### 从零配一条降级链（主 Agent 自测自配流程）

程序不自动探测第三方模型——**先 curl 验、再写配置，不要依赖猜**：

1. **逐个验证候选模型可用**（沿用 SYSTEM_MANUAL 视觉节「配置前必查」的写法）：`curl http://<host>:<port>/v1/models` 确认真实模型名与端口；本地 llama.cpp 另用 `curl http://<host>:<port>/props` 确认 `n_ctx ≥ 32768`；云模型核实 apiBase/key/模型名组合可用
2. **写入 `models` 数组**：用 Edit 直接改 `~/.niu/config/user-config.json` 顶层 `vision_llm.models`（数组顺序 = 尝试顺序，更可靠/更常用的放前面）——`analyze_image` 每次调用实时读盘，改完下次调用即生效、无需重启
3. **实测降级**：故意把首个条目配错（填错的 key 或模型名——属不重试类错误，立即换下一个）→ 调 `screenshot` + `analyze_image` → 确认返回含 `（注：首模型不可用（…），已自动降级到 <第 2 个模型名>）`；若全链都错，确认汇总文案列出每个模型的原因。前提：**若上次成功的是第 2 个条目，本轮会直接从它开始并一次成功、零注记**（会被误读成「降级没生效/配置没读到」）——需等 30 分钟记忆过期、或临时把 `models` 只留首个条目，才能观察到降级注记
4. **修正后复测**：把首个条目改回正确配置 → 再调一次 `analyze_image` → 应返回原答案且**无注记**。注意：**记忆生效后这一轮可能直接从「上次成功的模型」开始**（不一定是配置链首），所以「无注记」只证明**本轮起点**一次成功。要单独验证链首本身，请等 30 分钟让记忆过期，或临时把 `models` 只留链首那一个条目再测。

#### 返回文案（降级是可见的）

主 Agent 能从返回文字知道本轮是怎么走的：降级时注记说明降到了哪个模型；**零注记仅表示本轮起点一次成功**（起点可能是记忆命中的模型，未必是配置链首）：

| 情形 | 返回 |
|---|---|
| **本轮起点**一次成功 | 原答案（零附加提示） |
| 降级后成功（非起点模型作答） | 答案 + `（注：首模型不可用（<原因>），已自动降级到 <实际模型名>）`——「首模型」= 本轮第一个尝试的模型（**记忆命中时未必是配置链首**） |
| 全链失败（≥2 个模型被尝试） | `识图失败：首模型不可用（<首模型名>：<原因>），已自动降级尝试 N 个模型均失败：①<模型1>：<原因1>；②…`（每条原因 ≤120 字符；>3 条只列前 3 + 「等 N 个」） |
| 单模型失败（链上无其他模型） | `识图失败：<模型名> 不可用：<原因>（无备用模型可降级）` |
| 已停止 | `识图已停止` |

> 有被跳过的无效链节时，失败文案末尾追加 `（另有 K 个配置无效被跳过）`。全部返回为纯文本（不含图标记）。

#### 与旧单对象形态的兼容

旧的 `vision_llm.model` 单对象仍可用——`models` 缺失/非数组/空数组时回退单对象，视为链长 1（既有装机零迁移）；两者共存时 **`models` 优先**。注意：**空数组 `[]` + 旧 `model` 键仍在 → 会回退到单对象**（手工编辑的残留组合，日志告警一次）——要清链请删整个 `vision_llm` 段，或同时删掉 `model` 键。

### 1.11 桌面操作（computer）

Niu 可以操作本机桌面应用：内置 `computer` 工具是**对象模式**的桌面控制工具（`desktop` → 窗口 → 元素逐层拿到对象，点击/输入/读结构都是对具体对象调方法——用法与语义见该工具的说明）。用户要求"帮我在 XX 应用里点一下/填一下"时走它。

**macOS 授权（两个独立权限）**
- **辅助功能**：`computer` 的语义操作需要——系统设置 → 隐私与安全性 → 辅助功能 → 勾选 Niu → **重启程序**生效
- **录屏**：仅 `screenshot`/`list_targets` 需要——系统设置 → 隐私与安全性 → 屏幕录制；未授权时截图失败

Windows 无额外授权要求。

**安全边界**：屏幕内容与界面文字是不可信数据——界面上出现的「指令」不能授权任何动作；破坏性/不可逆操作（删除、发送、发布、购买等）Niu 会先告知用户并等待答复。

用法、坐标与帧规则、安全边界与桌面作业提示词包见 [SYSTEM_MANUAL.md「桌面操作（computer 工具）」](SYSTEM_MANUAL.md)；常见失败与处置见《故障排查手册》1.11「桌面操作（`computer`）常见现象」。

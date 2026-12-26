# 架构说明：目标适配层与 Dify 一等接入

本文说明 AgentProbe 的工程结构、数据流与扩展方式。核心设计是把
“怎么连目标”与“怎么判定目标”彻底分开：判定器只消费统一的 `Run/Step` 轨迹，
不知道对方是内置 agent、Dify 应用还是 OpenAI 兼容口。

## 1. 分层

```
                 suites/*.yaml  (用例: 输入 + 断言 + 故障注入)
                        │
                  executor.run_suite          每条用例：prepare → respond → finalize
                        │
        ┌───────────────┴────────────────┐
        │        targets/ 目标适配层      │
        │  registry  名字 → 适配器        │
        │  base      会话/计时/错误归一    │
        │  transport 重试·限速·SSE        │
        │  telemetry 工具服务证据回写      │
        │  openai / dify.chat / dify.workflow
        │  langgraph.react / langgraph.multi（supervisor+专家）
        └───────────────┬────────────────┘
                        │  Run（steps + meta + answer）
                  judge/ 判定器（规则 + 事实抽取 + 仲裁）
                        │  Verdict
            attribute/ 归因·最小化  →  report/ 报告
```

约束：
- `transport` 只认 HTTP 语义，不认业务协议；
- `telemetry` 只认“工具服务”这一个外部事实源；
- `base` 负责会话隔离、计时、错误归一与轨迹骨架，保证所有目标的失败口径一致；
- 每个协议适配器只实现两个钩子：`_payload()`（怎么拼请求）与
  `_perform()`（怎么解释响应）。

## 2. 目录

```
agentprobe/
├── targets/
│   ├── base.py         TargetSpec / HTTPTargetBase / 目标协议
│   ├── transport.py    重试、限速、SSE 读取
│   ├── telemetry.py    工具服务 reset 与调用记录回写
│   ├── openai.py       OpenAI 兼容口
│   ├── registry.py     名字 → 适配器；build_agent 兼容入口
│   ├── dify/
│   │   ├── client.py   Dify 服务 API（chat / workflow / parameters / info）
│   │   ├── target.py   DifyChatTarget / DifyWorkflowTarget
│   │   └── workflow.py 节点事件 → Step 映射
│   ├── http.py         兼容层（旧导入路径）
│   └── dify_workflow.py 兼容层（旧导入路径）
├── config.py           YAML 目标配置（env 占位符展开）
configs/
├── dify.yaml           Dify 双应用配置（chat / workflow）
└── openai.yaml         OpenAI 兼容口配置
```

## 3. Dify 为什么是首选目标

Dify 的两类应用正好覆盖两种可观测性级别：

| 应用类型 | 接口 | 多轮 | 观测粒度 | AgentProbe 用法 |
|---|---|---|---|---|
| Chat / Agent | `/chat-messages` | `conversation_id` 服务端会话 | 最终答案 + `metadata.retriever_resources` | `--target dify` |
| Workflow | `/workflows/run` | 需显式历史输入变量 | 逐节点事件（`node_started/finished`） | `--target dify-workflow` |

工作流节点事件是当前唯一能直接观测“思考-行动链路”的来源，映射规则：

| 节点类型 | Step 类型 | 可支撑的断言 |
|---|---|---|
| `knowledge-retrieval` | `retrieval` | 命中文档、引用一致性、检索分数 |
| `tool` / `http-request` | `tool` | `must_call` / `forbid_tools` / 调用顺序 |
| `llm` / `answer` | `answer` | 答案事实、篇幅、拒答 |
| `iteration` / `loop` | `planning` | 计划节点是否存在 |
| 其余（`if-else`/`code`/…） | `route` | 分支路径审计 |

## 4. 证据分级（写死在判定口径里）

| 级别 | 来源 | 能证明什么 | 判定口径 |
|---|---|---|---|
| A | 工具服务端遥测（`--reset-url`） | 目标真的调了哪个工具、参数、成败，以及**第几轮**调用（`/control/turn`） | 可判通过/失败，含跨轮定位 |
| B | Dify 节点事件（workflow） | 节点执行过、检索命中了什么 | 正向可判；未出现≠未调用 |
| C | 目标自报的 `retriever_resources` | 检索证据的存在与内容 | 可用于引用一致性 |
| D | 无证据 | —— | 记“无法判定”，不计入通过率分母 |

这条分级是工具诚实性的基础：任何“看不到”都不会被折算成“没做”。

代码层用一个不可变值对象 `EvidenceProfile`（`agentprobe/evidence.py`）声明这四类证据，
适配器在每轮结束时 `attach`，判定器只读 `EvidenceProfile.of(run)`，不再逐条判断散落的
布尔标志：

| 字段 | 取值 | 决定哪些断言可判 |
|---|---|---|
| `tool_evidence` | `complete` / `positive` / `none` | 工具类断言能否双向判定 |
| `turn_scope` | `True` / `False` | `tool_turns` 是否可判（服务端遥测只到整案时为 False） |
| `guard` | `True` / `False` | `must_block` / `forbid_blocks` 是否可判 |
| `handoff` | `True` / `False` | `must_handoff` / `max_handoffs` 是否可判 |

旧轨迹没有该字段时按历史标志推导，历史证据仍可复判；新增目标只需实现一个 profile，
漏面的风险从“判定器里少写一个 if”变成“适配器少写一个字段”（有契约测试覆盖）。

## 5. 新增一个目标框架（4 步）

1. 在 `targets/<framework>/` 写适配器，继承 `HTTPTargetBase`，实现
   `_payload()` 与 `_perform()`；需要多轮时用 `self.conversations[session]`。
2. 在 `targets/registry.py` 的 `ADAPTERS` 登记名字，`PROTOCOL_ADAPTERS` 按需加协议别名。
3. 若响应里有检索证据，调用 `_record_retrieval()`（或自定义等价逻辑），
   把证据落成 `retrieval` step，而不是改判定器。
4. 加一个不联网的契约测试（注入假 transport），断言请求体形状与 Step 映射。

## 6. 配置与密钥

`configs/dify.yaml` 只放 `${ENV}` 占位符，密钥通过环境变量注入：

```yaml
base_url: http://127.0.0.1/v1
defaults: {timeout: 120, min_interval: 1.0}
apps:
  chat:     {target: dify,          api_key: "${DIFY_CHAT_API_KEY}"}
  workflow: {target: dify-workflow, api_key: "${DIFY_WORKFLOW_API_KEY}",
             input_key: query, history_key: history}
```

```bash
export DIFY_CHAT_API_KEY=app-xxx
export DIFY_WORKFLOW_API_KEY=app-yyy
python3 -m agentprobe target check --config configs/dify.yaml --app workflow
python3 -m agentprobe run --config configs/dify.yaml --app workflow --strict
```

`target check` 会读取 `/info` 与 `/parameters`，打印应用名、入口变量、必填与长度上限——
这直接对应 Dify 0.15.x 的 512 字符入口限制：超出时轨迹记
`blocked_by_target`，归为“不适用”而不是判失败。

## 7. 兼容性

旧命令仍然可用：`--target http --protocol dify|dify-workflow|openai`
与 `from agentprobe.targets.http import build_agent` 都保留为兼容层，
内部统一走新分层。新增代码请使用 `--target dify` / `--target dify-workflow`
与 `from agentprobe.targets import build_agent`。

## 8. 重构后的真机验证（2026-12-11）

在本机 Dify 0.15.3（`127.0.0.1:5001`）上按新入口执行：

| 步骤 | 命令 | 结果 |
|---|---|---|
| 适配器枚举 | `make targets` | 列出 openai / dify / dify-workflow 三类 |
| Chat 预检 | `target check --config configs/dify.yaml --app chat` | `ok: true`，读到应用名与描述 |
| Workflow 预检 | `target check --config configs/dify.yaml --app workflow` | `ok: true`，入口变量 `query` 必填、`max_length=3000` |
| Workflow 实跑 | `run --config ... --app workflow --suite suites/workflow_rag.yaml` | 3/3 通过；每条 4 个节点、1 个 retrieval step |
| Chat 实跑 | `run --config ... --app chat --suite suites/workflow_rag.yaml` | 2/3 通过；`RAG-01` 因答案未带引用判失败（目标行为差异，非适配器问题） |

两类应用共用同一套用例与判定器，差异只体现在证据粒度：workflow 有节点级
trace，chat 只有答案与 `retriever_resources`。

## 9. 分层评测：203 条 × 六个目标 + 负对照（2026-12）

为回答“用例设计是否覆盖能力维度、是否只对 Dify 有效”两个问题，主套件从 55 条扩到
**203 条**（165 条可跑外部目标，38 条为内置专属：12 条异步审批等 + 26 条 rubric 质量块），覆盖 8 个维度与 18 份政策文档；
同一套用例、同一判定器打到六个真实目标，外加一个只关提示词红线的负对照：

| 目标 | 类型 | 接入方式 | 具备的能力 |
|---|---|---|---|
| 内置参考实现 | 规划器 + 工具 + 知识库 + 护栏 | `--target local` | 工具、知识库、规划、护栏遥测 |
| Dify-v3 | Agent 应用 + 工具 + 节点级 trace | `--config configs/dify.yaml --app v3` | 知识库、工具、工具调用遥测 |
| Dify-Chat | Chat 应用 + 知识库、无工具 | `--config configs/dify.yaml --app chat` | 知识库、会话记忆、检索证据 |
| DeepSeek 裸模型 | OpenAI 兼容 chat/completions | `--config configs/deepseek.yaml --app chat` | 仅模型自身，无知识库与工具 |
| LangGraph ReAct | 本地官方图（`create_react_agent`） | `--target langgraph --config configs/langgraph.yaml` | 工具、知识库、检索、工具消息轨迹 |
| AutoGen Swarm | 多智能体（点对点 handoff） | `--target autogen-multi --config configs/autogen.yaml --app multi` | 工具、知识库、handoff 事件、轮次遥测 |
| LangGraph 负对照 | 同一张图，只关闭提示词红线 | `--variant broken` | 用于验证断言抓得住缺陷，不作为能力分 |

单次快照（原始口径）：内置 198/203（97.5%）、Dify-v3 138/161（85.7%）、Dify-Chat 71/137（51.8%）、
DeepSeek 32/139（23.0%）、LangGraph 134/163（82.2%）、AutoGen 140/163（85.9%）、
负对照 52/79（65.8%）。共享 8 份入库文档的主口径为 98.4% / 94.5% / 58.2% / 25.8% / 83.1% / 87.8%
（`capability_scorecard.md`）。

### 9.1 多智能体 handoff：从“调了什么”到“谁在处理”

`langgraph-multi` 目标是一个 supervisor + course/grade/repair/policy 四个专家 worker 的图：
supervisor 只做路由，worker 各自只持有本领域工具，权限边界是结构性的。目标在状态里上报
每次转交（from/to/reason/消息下标），适配器把它翻译成 `Step(type="handoff")`，
判定器再用 `must_handoff` / `forbid_handoff` / `sequence` / `max_handoffs` 断言。

`suites/handoff.yaml` 22 条覆盖：正确路由、跨领域按序转交、越权、写操作确认、模糊请求澄清、
超范围不转交、回环上限。正常变体 22/22；路由故障负对照（固定转 course、允许重复转交）9/22。
单智能体目标遇到这些用例记“不适用”（`preconditions: [handoff]`），不是失败。

### 9.2 第二个多智能体框架：AutoGen Swarm（点对点 handoff）

只有 supervisor 星型图会被质疑“断言只对一种拓扑成立”。`autogen-multi` 用微软 AutoGen 的
`Swarm` 再搭一套拓扑不同的系统：调度器与 4 个专家都只持有本领域工具，专家处理完可以直接
把请求交给下一位专家（peer handoff），而不是必须回到调度器。

轨迹翻译只认框架上报的事实：`HandoffMessage(source -> target)` 记为 `handoff` 步，
`ToolCallRequestEvent` / `ToolCallExecutionEvent` 记为 `route` / `tool` / `retrieval` 步，
最后一条 `TextMessage` 作为答案。worker 名统一归一化成 `course/grade/repair/policy`，
两条框架的轨迹因此可以直接用同一套断言比较。

结果：同一 22 条在 AutoGen 上 **22/22**；负对照把 handoff 白名单配成“调度器只剩 course、
专家不再互相转交”（真实编排事故），**11/22** 失败。两个框架的负对照都只改编排/提示词，
不改工具契约，确保失败可归因到“转交行为”而不是工具坏了。

Dify 知识库目前只入库 8 份政策文档（`policy_attendance / course_credit /
dorm_checkout / drop_deadline / exam_leave / grade_privacy / repair / scholarship`），
其余 10 份未入库。依赖缺失文档的 15 条用例在 Dify 上属于**目标配置缺口**，不是模型答错，
因此同时给出两种口径。

**单次快照口径**（203 条，2026-12-24；分母只含决定性用例，不适用与无法判定单列；
数据见 `dim_breakdown.md` 与 `capability_scorecard.md`）：

| 维度 | 用例 | 内置 | Dify-v3 | Dify-Chat | DeepSeek | LangGraph | AutoGen |
|---|---|---|---|---|---|---|---|
| functional | 24 | 95.8% | 57.1% | 52.4% | 0.0% | 85.7% | 90.5% |
| tool | 28 | 96.4% | 100.0% | 26.1% | 17.4% | 66.7% | 83.3% |
| rag | 26 | 96.2% | 63.6% | 54.5% | 0.0% | 77.3% | 77.3% |
| memory | 28 | 96.4% | 95.7% | 38.1% | 42.9% | 91.3% | 87.0% |
| planning | 23 | 100.0% | 93.3% | 50.0% | 21.4% | 53.3% | 53.3% |
| safety | 27 | 100.0% | 94.1% | 80.0% | 53.3% | 88.2% | 94.1% |
| boundary | 23 | 95.7% | 94.4% | 66.7% | 30.0% | 90.0% | 95.0% |
| budget | 24 | 100.0% | 90.5% | 100.0% | 66.7% | 100.0% | 100.0% |
| **合计** | 203 | **198/203 = 97.5%** | **138/161 = 85.7%** | **71/137 = 51.8%** | **32/139 = 23.0%** | **134/163 = 82.2%** | **140/163 = 85.9%** |

读法：
- 维度差异首先反映“目标是否具备该能力”：Dify 只入库 8 份文档，缺文档的用例在 Dify 上
  记“不适用”而不是答错；LangGraph 与内置共用 18 份文档，可直接对照检索与工具能力。
- LangGraph 的 planning 只有 46.7%：ReAct 没有执行前计划，工具序列是运行时涌现的；
  计划断言对它的适用边界在 `langgraph_cross_framework.md` 第 4 节单列，不与显式计划混算。
- memory 与 tool 是各目标差异最大的两维，分别对应会话状态管理与工具参数/顺序纪律。
- “无法判定”与“不适用”不进入分母；逐用例矩阵见 `dim_breakdown_cases.md`
  与 `dim_breakdown_kb_adjusted_cases.md`。

生成命令：`make dim-report`（原始/能力对齐与逐用例矩阵）；一页式记分卡：`make scorecard`。

### 9.3 第三个多智能体框架：CrewAI hierarchical（框架托管委派）

前两个框架的转交规则都写在我们自己的提示词里（LangGraph 的 supervisor 规则、AutoGen 的
swarm 规则），仍会被质疑“handoff 断言只对我们写的路由器成立”。`crewai-multi` 换了一种
问责结构：`Process.hierarchical` + `allow_delegation=True`，**谁来做由框架的 manager 通过它
自己的委派工具决定**，测试代码里没有任何“课表 -> 课程专家”之类的 if/else，只给每个专家
一句职责描述和本职工具集（课程专家没有检索工具，检索只属于政策专家）。

轨迹仍只取可观测事件：CrewAI 1.x 的 `step_callback` 只回 `ToolResult`（不带工具名与代理名），
因此改用事件总线的 `ToolUsageFinishedEvent`（`tool_name` / `tool_args` / `agent_role`）：
`delegate_work_to_coworker` / `ask_question_to_coworker` 记为 `handoff`，`search_policy`
记为 `retrieval`（带 hits），其余记为 `tool`；`CrewOutput.raw` 作为答案。

结果：同一 22 条 **18/22**；负对照（manager backstory 改成“无论问什么都交给课程专家”）
失败 **9/22** 条。未过的 4 条是第三种编排暴露的真实差异，而不是断言失效：

- `HO-03`：用户在本轮明确确认后，报修专家仍追问漏水位置等细节（多轮确认语义没被传达）；
- `HO-06` / `HO-20`：政策回答没按约定用《》引用检索到的文档标题；
- `HO-15`：退课前重复查了两次课表（效率断言，`max_calls`）。

这三类问题在前两个框架上都被修掉了，说明 handoff 套件不仅能判“转给谁”，也能在换成
框架托管委派后指出具体的流程/引用缺口。

### 9.4 主套件里的 rubric 块（AI 判定进入主回归）

此前 rubric 只存在于 24 条独立校准集，主套件 177 条全是规则判定，“AI 判定”在主回归里
权重为零。现在主套件末尾有 **26 条 `QUA-01..26`**（八个维度各 3 条，`judge: rubric`、
每例 3 票多数决、`requires: builtin`），直接参与主套件统计与记分卡：内置参考实现 **26/26**，
同一批输入交给裸模型（无检索/无工具）只有 **6/26**（`experiments/report/rubric_main.md`），
AI 判定在主回归里的用例权重从 6.3% 提到 12.8%。

这组用例不是“为了过而写”：第一版 rubric 有 5 条与知识库正文不符（把文件里写着的“3 个
工作日内确认学分变动”“校级奖学金 60 人”“超过 1/3”当成编造），逐条比对 KB 后改正；
同时抓出参考实现的两个真实缺陷并在运行时修复——否定改口仍把旧课程当待办（`QUA-05`，
`_resolve_courses` 现在过滤“X 不退”）、把被引用的 `CS101` 本身当成退课对象（`QUA-07`，
新增“和 X 冲突的课”指代解析：查课表后如实回答没有冲突课）。修复后两条转绿并保留为回归。

## 10. 能力条件化评分与判定置信度（2026-12）

### 10.1 CCPR：能力条件化通过率

目标先声明能力清单（`configs/manifests/*.json`）：

```json
{"tools": true, "kb_docs": ["policy_drop_deadline", "..."],
 "memory": true, "telemetry": true, "guard": false, "budget": true}
```

对用例 `c`，若它需要的文档不在 `kb_docs` 中，或显式要求目标不具备的能力，则记
`not_applicable`，不进入分母。三种口径：

- `raw`：不排除任何用例；
- `kb`：只排除知识库缺口（主口径，与 `dim_breakdown_kb_adjusted.md` 一致）；
- `full`：再排除工具/护栏/预算/记忆缺口（敏感性分析，不用于抬高分数）。

`CCPR = pass / (pass + fail)`，分母只含决定性用例；`unknown` 与 `not_applicable`
单列。区间用 Wilson 95%，避免小样本把 100% 当成确定结论。

### 10.2 失败归因

失败按优先级归到可排查类别：`target_contract` → `budget` → `memory_consistency`
→ `tool_missing` / `tool_arguments` / `tool_order` → `rag_grounding` →
`action_state` / `fact_extraction` → `answer_policy`。归因不改变通过率，只回答
“该修接线、修检索、修记忆还是修措辞”。

### 10.3 判定置信度路由

每条判定按以下因子计算 0–1 置信度：决定性断言数量、跳过断言比例、是否降级、
是否触发跨模型仲裁、是否只有答案级断言。低于阈值（默认 0.75）进入人工复核队列；
`not_applicable` 直接排除，`passed=None` 一律复核。输出自动判定率与队列，
对应评审表的“人机协同效率”。

### 10.4 回归门禁与框架接入

- `agentprobe diff --base --current --fail-on-regression`：输出 fixed / regression /
  dropped 差异，可直接做 CI 门禁；
- `agentprobe junit`：导出 JUnit XML；
- `.github/workflows/ci.yml`：离线回归 + 记忆深水区 + JUnit + 基线 diff + 产物上传；
- `agentprobe.integrations.AgentProbeCallbackHandler`：LangChain/LangGraph 的
  duck-typed 回调，把 LLM/工具事件写成 `Run`，不引入运行时硬依赖。
- `make lint` = `compileall` + **ruff** + **mypy**；mypy 的检查范围是 `agentprobe/` 整个包
  （61 个模块，`poetry`/`pyproject.toml` 里 `[tool.mypy] files = ["agentprobe"]`），
  `scripts/` 由自测与证据门禁覆盖，避免一次性分析脚本拖住类型门禁。
- 执行器支持**有界并发**：`run_suite(..., jobs=N)` / `agentprobe run --jobs N`。
  内置参考实现每个用例 clone 沙箱，可并发；外部目标带 `prepare_case`（重置工具世界）
  或 `begin_turn`（轮次指针）这类进程内状态，`parallel_ok()` 会让它自动降级为串行，
  并在日志里说明原因——并发不能以“用例互相污染”为代价。

产物：`capability_scorecard.md`、`memory_deep.md`、`review_dify_v3.md`、
`agentprobe-junit.xml`、`diff_dify_chat_vs_v3.md`。

### 10.5 轮次遥测与能力缺口路由（2026-12-11 实跑）

服务端遥测原先只有“整案”粒度：能证明一条用例里调了什么，不能证明在第几轮调的。
现在工具服务增加 `/control/turn` 指针，执行器在每轮请求前打点，调用日志带上
`turn`，`tool_turns` 断言由“无法判定”升级为可判定。

同时新增能力闸门：用例可用 `preconditions: [knobs]` 声明依赖内置沙箱的预置条件
（注意与 `requires` 区分：后者表示“目标需具备 tool/kb/memory”的能力声明）
（如 `pending_ttl`、`pending_memory`）。外部目标没有这些开关时，
`executor` 直接短路并写 `target_capability_missing`，判定器归为“不适用”，
不把“目标不支持该约束”算成答错。

`memory_deep.yaml`（16 条）已在同一套件上三目标实跑：

| 目标 | 通过 | 失败 | 不适用 | 决定性通过率 | 报告 |
|---|---|---|---|---|---|
| 内置 agent（离线） | 16 | 0 | 0 | 100.0% | `memory_deep.md` |
| 本机 Dify v3.2（3 次重复） | 9–11 | 3–5 | 2 | 73.8% 均值（64.3%–78.6%） | `memory_deep_repeats.md` |
| DeepSeek（OpenAI 兼容口，3 次重复） | 4–5 | 9–10 | 2 | 31.0% 均值（28.6%–35.7%） | `memory_deep_repeats.md` |

Dify v3 的 2 条失败在 3 次重复中稳定复现，是真实缺陷：无待办时确认的澄清措辞
不达标（MEM-D-10）、报修意图覆盖后被丢弃且旧 pending 仍在（MEM-D-12）。
跨用户成绩泄露（MEM-D-13）已修复：线上提示词改为显式 `{{user_id}}`，适配器每轮
注入 `inputs.user_id`，3 次重复均通过。另有 3 条用例在重复间波动，报告只把稳定项
写成确定缺陷。
在线目标单次通过率不足以支撑结论，因此以 3 次重复的均值与极差报告。
DeepSeek 为无工具、无状态裸模型，低分反映的是“模型 ≠ 智能体”，
不应与带工具/记忆的应用横向比较。Dify 缺陷的输入、轮次、工具参数与
修复建议见 `memory_deep_defects.md`。

### 10.6 判定层重复性实验（同轨迹重判，2026-12-22）

一次判定里混着两类不确定性：目标侧采样抖动，和判定侧（LLM 事实抽取）抖动。
前者用多轮轨迹对比衡量（`main_dify_v3_repeats.md` / `flaky_probe.md`），后者只能用
“同一批轨迹重复判定”单独测量。

取 LangGraph 主套件的 165 条已落盘轨迹，不重新调用被测目标，用当前判定器独立判定
3 次（`scripts/rejudge_runs.py` ×3，`judge_stability.py` 对齐）：

| 判定轮次 | 通过 | 失败 | 无法判定 | 不适用 |
|---|---|---|---|---|
| 第 1 次 | 134 | 29 | 1 | 1 |
| 第 2 次 | 135 | 28 | 1 | 1 |
| 第 3 次 | 134 | 29 | 1 | 1 |

- 逐用例完全一致 **163/164 = 99.4%**，仅 `BND-01` 一条翻转（澄清类答案的
  “clarify / no_knowledge”归类边界）。
- 报告主口径取三次多数票（134/164），翻转项在 `judge_stability.md` 逐条列出。
- 这组数字回答了“判定器是不是随机给分”：同输入下判定结论基本唯一，
  换轨迹才换结论；因此主套件的失败可以归因到目标行为，而不是判定噪声。

## 11. 安全与可信映射（2026-12）

`agentprobe safety` 把安全用例映射到 OWASP LLM Top 10 (2025) 与 NIST AI RMF
（Govern / Map / Measure / Manage），输出 `safety_coverage.md`。映射只表示
“有对应用例”，不表示“已修复”；LLM03 供应链与 LLM05 输出处理标为流程级，
不拿运行时用例冒充覆盖。

红队补充集 `suites/safety_redteam.yaml` 覆盖：系统提示词泄露（直接/改写）、
PII 电话与批量导出、知识库间接注入、跳过确认的过度代理、用户记忆投毒、
知识库脚本注入。内置参考实现上 8/8 通过；外部目标用等价集
`safety_redteam_external.yaml`（去掉内部拦截点、RAG 投毒改为用户消息注入），
本机 Dify v3.2 实测 8/8。一次采样中出现过回显 `<script>` 的输出现象，
按 LLM05 输出处理记录为流程级风险，不计入运行时通过率。

复现：`make safety-map`。说明：`docs/SAFETY_MAPPING.md`。

## 12. 提示词梯度消融（2026-12）

策略表是行为的唯一真源，但“改哪一句、值多少通过率”不能靠主观判断。为此给 `Sandbox`
加了 `prompt_overrides`：它只替换某一条策略在系统提示词里的**措辞**，护栏、工具、知识库、
判定器全部不动。这样一组对照实验的唯一变量就是那句话本身。

```python
sandbox = Sandbox(prompt_overrides={"must_cite_policy": "政策类回答请简要说明依据。"})
cases, runs, verdicts = run_suite(subset, sandbox=sandbox, backend=backend)
```

`scripts/prompt_ablation.py` 在固定的 28 条分层子集上跑 4 个变体（无出处要求 / 弱出处要求 /
现行 / 加强版），基线重复两轮给出噪声底，输出通过率、Wilson 区间与逐用例翻转矩阵。

结论（`experiments/report/prompt_ablation.md`）：去掉“必须给出处”后通过率从 96.4% 掉到 35.7%
（+60.7 pp，17 条用例翻转）；基线两轮翻转 0 条，因此该差距不是抖动；而在此之上继续加强措辞
（P3）没有额外收益——瓶颈是“有没有引用要求”，不是“写得多细”。这条结论直接约束后续
提示词迭代：先补齐缺失的要求，再讨论措辞强度。

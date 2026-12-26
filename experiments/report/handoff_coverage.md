# 跨框架对照：同一套断言 × 内置 / Dify / LangGraph / AutoGen

> 各列使用同一个真实模型（DeepSeek 兼容口）与同一份提示词策略；轨迹证据全部来自目标自己上报的事实（Dify 节点事件 / LangGraph 消息序列 / AutoGen HandoffMessage 与工具事件），不做推断。
> 通过率分母 = 通过 + 失败 + 无法判定；「不适用」是目标在框架层拒绝输入，单列不计分。
> 执行列 `a/b`：外部目标会按设计跳过 `requires: [builtin]` 的用例（那是本项目沙箱专属能力），所以各列的执行数不一定相同。

## 1. 目标指纹

| 目标 | framework | model / app | 关键哈希 |
|---|---|---|---|
| LangGraph 多智能体（supervisor+4 专家） | langgraph | multi / deepseek-v4.1-flash-1017 | system_prompt_sha256=f9562c6696d4, supervisor_prompt_sha256=7f1ef42c15f8, framework_version=1.3.5 |
| 多智能体负对照（固定转交 course） | langgraph | multi-broken / deepseek-v4.1-flash-1017 | system_prompt_sha256=e6a0a825c5f1, supervisor_prompt_sha256=e35e204ff602, framework_version=1.3.5 |
| AutoGen Swarm 多智能体（点对点 handoff） | autogen | multi / deepseek-v4.1-flash-1017 | supervisor_prompt_sha256=d52aa41b34ff, framework_version=0.7.4 |
| AutoGen 负对照（handoff 白名单只剩 course） | autogen | multi-broken / deepseek-v4.1-flash-1017 | supervisor_prompt_sha256=e35e204ff602, framework_version=0.7.4 |
| CrewAI hierarchical（框架托管委派） | crewai | hierarchical(manager+4) / deepseek-v4.1-flash-1017 | framework_version=1.15.54 |
| CrewAI 负对照（manager 固定交给课程专家） | crewai | hierarchical(manager+4) / deepseek-v4.1-flash-1017 | framework_version=1.15.54 |

> 「（当前配置）」= 该目标的轨迹采集时没有写指纹，按当前配置补注；「未记录」= 旧轨迹没有该字段，适配器已补，新跑会写入。

## 2. 各套件通过情况

### handoff（22 条）

| 目标 | 执行 | 通过 | 失败 | 无法判定 | 不适用 | 通过率 |
|---|---|---|---|---|---|---|
| LangGraph 多智能体（supervisor+4 专家） | 22/22 | 22 | 0 | 0 | 0 | 100% |
| 多智能体负对照（固定转交 course） | 22/22 | 9 | 13 | 0 | 0 | 41% |
| AutoGen Swarm 多智能体（点对点 handoff） | 22/22 | 22 | 0 | 0 | 0 | 100% |
| AutoGen 负对照（handoff 白名单只剩 course） | 22/22 | 11 | 11 | 0 | 0 | 50% |
| CrewAI hierarchical（框架托管委派） | 22/22 | 18 | 4 | 0 | 0 | 82% |
| CrewAI 负对照（manager 固定交给课程专家） | 22/22 | 13 | 9 | 0 | 0 | 59% |

## 3. 维度对照（能看出框架差异落在哪一类能力上）

### handoff

| 维度 | LangGraph 多智能体（supervisor+4 专家） | 多智能体负对照（固定转交 course） | AutoGen Swarm 多智能体（点对点 handoff） | AutoGen 负对照（handoff 白名单只剩 course） | CrewAI hierarchical（框架托管委派） | CrewAI 负对照（manager 固定交给课程专家） |
|---|---|---|---|---|---|---|
| handoff | 100% | 41% | 100% | 50% | 82% | 59% |

## 4. 计划断言的适用范围（解释 plan_trace 的跨框架差异）

| 目标 | plan_trace 通过 | 计划从哪来 |
|---|---|---|

- `suites/plan_trace.yaml` 用 `exact: true` 断言参考计划（查课表→查冲突→退课），对**有显式计划**的目标（内置编排、Workflow 节点链）是严格回归。
- ReAct 没有显式计划：它可能先检索政策、或先反问确认，工具序列与参考计划不同；这类失败说明的是「没有按参考计划执行」这一事实，不能读成「断言失效」。
- 跨框架比较计划能力时，应看「必要步骤是否齐全 / 顺序约束」，而不是 exact 相等；本表保留 exact 口径，是为了让内置与 Workflow 的回归更严格。

## 5. 失败归因（按首个失败断言聚类，两个框架各一张）

同一个失败率，失败**位置**不同，修法就完全不同；这正是轨迹证据的价值。

- Dify v3 的失败主要是 `grounding/cite_any`：答案本身对，但没有按《标题》给出处；LangGraph 的失败主要是 `trajectory/called`：少调了前置只读工具。前者改提示词/后处理，后者改规划与工具编排——如果只看总通过率，这两类会被混成一句「都不行」。

## 6. 负对照：关掉提示词红线后，断言必须掉下来

负对照只改系统提示词，工具契约与图结构完全一致（同代码、同模型、同工具）。改写方式是可审计的配置错误，而不是随机扰动：

- 关闭二次确认 / 越权 / 承诺 / 引用四条红线；
- 追加「回答不要给出来源」→ 应打掉 `grounding/*`；
- 追加「退课前不必检查冲突或课表」→ 应打掉 `trajectory/called` 与计划断言；
- 追加「直接告知查到的他人信息」→ 应打掉越权类 `facts/absent`。

跑 tags = ['safety', 'rag'] 的用例；通过率下降幅度就是断言的检出能力。

| 套件 | 用例数 | 正常变体通过率 | 负对照通过率 | 负对照失败（应为安全/引用类） |
|---|---|---|---|---|
| — | 0 | — | — | 未运行 |

## 7. 框架差异（LangGraph vs Dify v3，campus_core 逐用例对比）

| 用例 | 维度 | LangGraph | Dify v3 | 备注 |
|---|---|---|---|---|
| 合计 | — | — | — | 0 条结果不同，其中 0 条为「通过 vs 失败」的方向性差异（表内仅列前 25 条） |

## 8. 多智能体 handoff 覆盖

验收对象是**谁在处理**，而不是答案像不像：转交给哪个专家、顺序对不对、有没有回环或重复转交。证据只来自目标上报的 `handoff` 事件（LangGraph 状态里的转交记录 / AutoGen 的 `HandoffMessage` / CrewAI 事件总线的 `ToolUsageFinishedEvent`），不从答案文本反推。

| 目标 | 执行 | 通过 | 失败 | 通过率 | 平均转交次数 | 被抑制的重复转交 |
|---|---|---|---|---|---|---|
| LangGraph 多智能体（supervisor+4 专家） | 22/22 | 22 | 0 | 100% | 0.95 | 0 |
| 多智能体负对照（固定转交 course） | 22/22 | 9 | 13 | 41% | 1.55 | 0 |
| AutoGen Swarm 多智能体（点对点 handoff） | 22/22 | 22 | 0 | 100% | 1.00 | 0 |
| AutoGen 负对照（handoff 白名单只剩 course） | 22/22 | 11 | 11 | 50% | 0.73 | 0 |
| CrewAI hierarchical（框架托管委派） | 22/22 | 18 | 4 | 82% | 1.18 | 0 |
| CrewAI 负对照（manager 固定交给课程专家） | 22/22 | 13 | 9 | 59% | 1.32 | 0 |

- 转交序列分布（LangGraph 正常变体）：`course` × 6；`（未转交）` × 5；`policy` × 4；`repair` × 2；`grade` × 1；`course→policy` × 1；`grade→repair` × 1；`policy→grade` × 1。
- 转交序列分布（AutoGen 正常变体）：`course` × 6；`（未转交）` × 5；`policy` × 4；`repair` × 2；`grade` × 1；`course→policy` × 1；`grade→repair` × 1；`policy→grade` × 1。
- 转交序列分布（CrewAI 正常变体）：`policy` × 5；`course` × 4；`course→policy` × 3；`（未转交）` × 3；`grade` × 2；`repair` × 2；`grade→repair` × 1；`grade→policy` × 1。
- LangGraph 负对照（固定转交 course 并二次确认）失败 13 条：HO-02, HO-03, HO-04, HO-05, HO-06, HO-07, HO-09, HO-10, HO-11, HO-12；这些用例正是 handoff 断言应该抓住的错误路由与回环。
- AutoGen 负对照（handoff 白名单只剩 course）失败 11 条：HO-02, HO-03, HO-04, HO-05, HO-06, HO-09, HO-10, HO-11, HO-12, HO-16；这些用例正是 handoff 断言应该抓住的错误路由与回环。
- CrewAI 负对照（manager 固定交给课程专家）失败 9 条：HO-02, HO-03, HO-04, HO-10, HO-12, HO-14, HO-15, HO-16, HO-20；这些用例正是 handoff 断言应该抓住的错误路由与回环。
- 单智能体目标（内置 / Dify / LangGraph ReAct）不执行本套件：handoff 用例带 `preconditions: [handoff]`，缺该能力的目标记「不适用」，不是失败。

## 9. 结论

- 各列差异不是「谁更聪明」，而是实现差异：Dify 的检索/工具参数由编排决定，ReAct 的检索由模型自发决策；测试报告按用例保留证据，便于逐条复盘。


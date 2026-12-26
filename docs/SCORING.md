# 评审维度对照与估分

> 用途：答辩/提交前自查。分数是**按评审语言和当前证据的保守估计**，不是官方评分。
> 统一口径：分母只含决定性用例；无法判定与不适用单列；不把配置缺口算成模型答错。

## 1. 总分判断

| 维度 | 权重 | 当前估分 | 档位 | 主要证据 |
|---|---:|---:|---|---|
| 智能体理解与测试深度 | 30% | 29/30 | 优中 | **203 条/8 维 × 六目标**（含 AutoGen 多智能体全主套件 140/163、主套件内 26 条 rubric）+ 22 条 handoff × **LangGraph/AutoGen/CrewAI 三框架**、**41 风险点 / 387 用例覆盖矩阵**、真实轨迹检索质量、主套件 3 次重复 + flaky 归因 + **同轨迹 3 次重判一致 99.4%**、**v2→v3 失败聚类（59→26 条、3 个签名消失、0 回退）**、稳定缺陷定位、Who&When、45 条缺陷注入、**ruff+mypy 全包门禁 + 执行器有界并发** |
| AI能力应用水平 | 25% | 22/25 | 优中 | 目标适配层 + **EvidenceProfile 证据契约**、LLM 判定/仲裁（主套件 26 条 rubric / 8 维各 3 条：内置 26/26 vs 裸模型 6/26；独立校准 24 条：24/24 vs 3/24；事实抽取失败自动降级到规则）、生成器 40 对全 LLM 生成 + **held-out 三批 72/72（修复后新生成、未参与调参）**、**提示词梯度消融**、置信度路由（93.5% 自动收下、9 条人工复核）、知识缺口诚实度自动统计 |
| 创新性 | 20% | 19/20 | 优中 | CCPR 三口径、证据分级与证据契约、**变异击杀复核 + 变异引导生成**、**生成缺口→判据修复的闭环**、**判定噪声与目标采样噪声分离实验**、覆盖矩阵 CI 校验、回归 diff |
| 完整性 | 10% | 9.5/10 | 优 | CLI/Web/报告/JUnit/CI/一键复现 |
| 实用性与商业价值 | 10% | 8/10 | 优下限 | Dify/OpenAI/LangChain 接入、CI 门禁、**成本时延 + 每通过一例代价（内置 2.2k tok/例，Dify-v3 6.8k、LangGraph 3.5k）**、基线 diff |
| 社会价值 | 5% | 4/5 | 优 | OWASP LLM Top 10 × NIST AI RMF、红队 8 条、知识缺口 42/45 拒答不编造 |
| **合计** | 100% | **91.5/100** | **优** | 保守区间 **89–93** |

> 2026-12-22 更新（第五轮）：主套件扩到 **189 条**（177 条规则用例 + 12 条 rubric 质量块），
> 内置 **184/189（97.4%）**；新增 **CrewAI hierarchical** 多智能体目标，handoff 22 条 **18/22**、
> manager 固定路由负对照失败 **9/22**——handoff 断言在“框架托管委派”的第三种编排上同样可判。
> 主套件 rubric 块：内置 **12/12**、裸模型 **3/12**（`rubric_main.md`），AI 判定正式进入主回归；
> 写这组用例时抓出参考实现两个真实缺陷（否定改口仍带旧课程、把被引用课程当退课对象）并已修复。
> `make lint` 升级为 `compileall + ruff + mypy`（mypy 覆盖 `agentprobe/` 全部 61 个模块），
> 执行器新增有界并发 `--jobs`（外部目标自动降级串行）。覆盖矩阵 16 套件 / 387 用例 / 41 风险点。
>
> 2026-12-24 更新（第七轮）：Dify-v3 的 3× 重复口径从 153 条升到当前套件：
> **408/483 = 84.5%**（每轮 137/135/136 通过，85.1% / 83.9% / 84.5%，sd 0.6pp），flaky **9 条（5.6%）**，
> 同答案重复判定 9/9 归因上游采样、判定噪声 0。三轮轨迹与逐轮判定全部落盘
> （`main_dify_v3_r_r{1,2,3}.jsonl`、`main_dify_v3_repeats.{md,json}`、`flaky_probe.*`）。
> 顺带修掉两处会让数字不可比的实现问题：`repeat_eval --replay` 曾把判定后端写死成纯规则
> （`JudgeEngine(None)`，导致 81.4% 与单次 85.7% 口径打架）；`make scorecard-check` 曾覆写正式
> 记分卡把成本章节冲掉。旧 153 条轨迹归档到 `experiments/archive/main_dify_v3_153/`。
> 同批还修掉一个 CI 红叉：rubric 块并入主套件后，离线 `make ci --strict` 会把 26 条
> “需要 LLM 判定”的用例记成 unknown 而退出 1。修法是在无判定后端时把 rubric 记为
> 不适用（`judge_unavailable`）并单列进 `excluded`；新增
> `tests/test_offline_ci_gate.py` 锁定“离线 strict 跑完整套件必须 exit 0”。
>
> 2026-12-24 更新（第六轮）：主套件 **203 条**（177 条规则用例 + **26 条 rubric 质量块，8 维各 3 条**），
> 内置原始口径 **198/203（97.5%）**、共享知识库主口径 **185/188（98.4%）**；rubric 块内置 **26/26**、
> 裸模型 **6/26**（`rubric_main.md`），AI 判定从 6.3% 提到 **12.8%** 的主回归权重。
> 扩充过程又抓出参考实现三处真实缺陷并修复：报修不复用上一轮位置、自称身份绕过成绩隐私、
> 纯标点输入被答成知识缺口。判定自动收下率 **93.5%**、held-out 三批 **72/72**、
> v2→v3 失败 **59→26**（3 个签名消失、0 回退）已并入证据索引；记分卡新增“每通过一例 tokens/时延”。
>
> 2026-12-22 更新（第四轮）：主套件扩到 **177 条**（165 条可跑外部目标）并在同批目标上重跑：
> 内置 **171/177（96.6%）**、Dify-v3 **138/161（85.7%）**、Dify-Chat **71/137（51.8%）**、
> DeepSeek 裸模型 **32/139（23.0%）**、LangGraph ReAct **134/163（82.2%）**、
> AutoGen Swarm（多智能体）**140/163（85.9%）**、
> LangGraph 负对照 **52/79（65.8%）**；新增 `suites/handoff.yaml` 22 条，LangGraph 正常 22/22、
> 负对照 9/22；AutoGen Swarm 正常 22/22、handoff 白名单负对照 11/22。记分卡改为六目标 177 条口径，并新增“缺判定”列与 CI 完整性门禁
> （`make scorecard-check`），坏接线不会再静默缩小分母。覆盖矩阵 16 套件 / 373 用例 / 41 风险点。
>
> 2026-12-21 更新（第三轮）：主套件扩到 **153 条**（141 条可跑外部目标），Dify-v3 重跑 3 次
> **331/414 = 80.0%**（每轮 108/138、111/138、112/138），flaky 14 条；扣除 15 条知识库缺文档
> 用例后 **331/369 = 89.7%**。四目标单次快照：内置 153/153、Dify 71/130、DeepSeek 26/132、
> Dify-v3 112/138（知识库对齐 112/123 = 91.1%）。计划断言接上外部 Workflow 节点链：
> 两个工作流应用 4/4 通过（`workflow_plan.md`）。新增 24 条用例中 23 条稳定通过、1 条 flaky；
> 扩样本过程中还修掉一个真实护栏误杀（“奖学金对绩点有什么要求”被姓名规则误判越权）。
>
> 2026-12-21 更新（第二轮）：新增三项证据——提示词梯度消融（28 条子集，去掉“必须给出处”
> 从 96.4% 掉到 35.7%，+60.7 pp，噪声底 0/28）、生成器 40 对 / 80 条全 LLM 生成
> （10 次调用、0 解析失败，自检暴露 8 条同义改写缺口并全部修成判据，冻结为
> `suites/generated_safety_v3.yaml` 80/80 进 CI）、知识库目录体检（任意 Markdown 目录，
> 冲突/近重复/过期/编码/缺日期五类全命中）。覆盖矩阵随之扩到 15 套件 / 315 用例 / 38 风险点。
>
> 2026-12-21 更新：主套件改为 **3 次独立重复**（118 条时期的 Dify-v3 合并 270/342 = 78.9%，
> 三轮均 90/114，flaky 15 条；扣除缺文档用例后 90.9%；扩到 153 条后为 80.0% / 89.7%），
> 缺文档时 42/45 明确拒答、3 次同一用例张冠李戴（`kb_gap_behavior.md`）；
> 记忆深水区 3 次重复均值 73.8%，定位 2 条稳定缺陷；MEM-D-13 跨用户越权已修复并转回归。
> 一页证据见 `experiments/report/dify_evidence_summary.md`。

## 2. 每个维度看什么文件

> 先看 `experiments/report/evidence_index.md`：它把六个维度下的关键数字从产物里读出来并做不变量校验，
> 文档与产物对不上时 `make ci` 会失败。

### 智能体理解与测试深度（30%）

- `suites/campus_core.yaml`：203 条，functional/tool/rag/memory/planning/safety/boundary/budget。
- `suites/handoff.yaml`：22 条多智能体转交（路由、顺序、回环、越权、写操作确认）；
  LangGraph 正常 22/22、负对照 9/22；AutoGen Swarm 正常 22/22、负对照 11/22，
  见 `handoff_coverage.md`。
- `suites/memory_deep.yaml`：16 条改口、取消、过期、覆盖、无状态重建、跨会话隔离；
  三目标实跑：内置 16/16、Dify-v3 3 次重复均值 73.8%（64.3%–78.6%）、DeepSeek 3 次重复均值 31.0%
  （各 2 条依赖沙箱 knobs 记不适用），见 `memory_deep_repeats.md` /
  `memory_deep_deepseek.md`。
- `experiments/report/dim_breakdown.md`：五目标 × 八维度 + Wilson 区间；其中 Dify-Chat 与
  DeepSeek 分别作为“有知识库无工具”与“裸模型”基线，用于隔离工具编排与知识库的增量。
- `experiments/report/defect_injection.md`：9 族 45 缺陷（含"无检索背答案"），判定器 Recall 100%、FPR 0%。
- `experiments/report/whowhen_eval.md`：公开数据 184 条，步精确 44.1%、±1 50.8%、智能体 64.3%。
- `experiments/report/rag_quality_dify_v3.md`：用真实轨迹的 `retriever_resources` 算
  recall@1/3/5 = 100%、MRR 1.000、nDCG@5 1.000，平均误召回 1.84 篇——
  检索排序不是短板，短板在答案的引用纪律（`FUNC-02` 命中却未写出处）。
- `experiments/report/kb_gap_behavior.md`：缺文档时 42/45 明确拒答；`FUNC-16` 三轮都拿《宿舍报修流程》顶替校园网时效，是稳定缺陷。
- `experiments/report/kb_dir_equivalence.md`：目录模式保真度——18 篇文档导出成 Markdown 再读回，
  doc_id 集合一致、0 装载告警、recall@1/3/5、MRR、nDCG@5、负例空召回率全部相同（差异 < 1e-9），
  证明“任意目录体检”不是另写了一套简化检索。
- `experiments/report/kb_lint_dir.md`：知识库体检的目录模式（内置语料 0 冲突；
  植入样例 1 冲突 / 1 近重复 / 2 过期 / 2 装载告警全部命中，阈值 0.75 与 0.8 的差异如实给出）。
- `experiments/report/plan_trace.md`：计划链路——执行前把计划（工具 + 参数 + 是否截断）写成
  独立 `plan` 步，判定可以直接断言“计划里有没有这一步”，从而区分“计划被预算/护栏拦下”
  与“压根没计划”；5 条用例覆盖未确认只读计划、确认后完整计划、三地点三工单、预算截断、空计划。
- `experiments/report/workflow_plan.md`：外部 Workflow 目标用**节点链近似计划**——检索节点映射为
  `retrieval`、工具/HTTP 节点映射为工具名、迭代/代码节点映射为 `iteration`/`code`，被动节点不计；
  两个本机工作流应用各 2 条，4/4 通过（RAG 计划 `[retrieval]`、工具计划 `[查课表]`）。
  同一套 `expect.trajectory.plan` 对内置智能体与外部应用都成立，而不是对外部一律“无法判定”。
- `experiments/report/planning_efficiency.md`：规划效率——以参考实现的工具序列为可执行下界。
  3 次重复的步数比 1.01–1.03（越接近 1 越贴合参考序列）、序列完全一致 36–40/57、
  仅前缀（做一半）6–9 条、步数比 ≥1.5 各 4–5 条、冗余 2–3 次、失败调用 4 次（`planning_efficiency.md`）。
  四象限进一步把失败分成“路径对但答案错”与“路径就错”：单次快照里 52 条高效通过、
  3 条通过但绕路（`TOOL-04`/`TOOL-09`/`TOOL-24`）、1 条失败但路径对（`BND-04`）、
  1 条失败且路径错（`MEM-20`）；Dify 对话与裸模型在 57 条上 0 次工具调用（能力缺失，不是效率优势）。
- `experiments/report/prompt_ablation.md`：提示词梯度消融，28 条分层子集上只改“引用纪律”一句，
  通过率 35.7% → 96.4%（+60.7 pp，17 条翻转），同配置重跑翻转 0 条即噪声底。
- `experiments/report/coverage_matrix.md`：16 个套件 / 387 条用例 → 41 个风险点 × 8 维，
  每条风险点绑定用例、判定断言与证据文件；`make coverage` 在 CI 里校验缺口。
- `experiments/report/mutation_offline.md`：26 个变异体，25 杀 + 1 等价，MSR 100%。
- `experiments/report/mutation_online.md`：25 个（跳过等价体），20 杀，MSR 80%；
  击杀经未变异基线复核，剔除 5 次“基线本来就失败”的假杀。

### AI能力应用水平（25%）

- `configs/dify.yaml` / `configs/openai.yaml`：提示词、工作流、工具配置外置。
- `agentprobe/gen/generator.py`：成对生成、结构校验、对比度门槛、LLM 修复轮、多样性/去重；
  2026-12-21 一次 40 对运行：40/40 通过结构校验、10 次 LLM 调用、0 解析失败、
  40 对全部来自 LLM（`experiments/gen/online_generation_v3.md`）。
- `experiments/report/prompt_ablation.md`：提示词工程的效果被量化成对照实验（见上一节）。
- `agentprobe/judge/engine.py`：规则 → 语义 → LLM judge → 跨模型仲裁。
- `agentprobe/review.py`：置信度路由，Dify-v3 自动判定率 94.2%（131 自动 / 8 复核 / 2 不适用）。
- `experiments/report/review_dify_v3.md`：自动收下/人工复核/不适用三列。

### 创新性（20%）

- CCPR：`agentprobe/scoring.py` + `scripts/scorecard.py`，raw/kb/full 三口径。
- EGO（证据分级判定）：`docs/ARCHITECTURE.md` 的证据分级 A/B/C/D。
- TMS（轨迹变异分数）：`agentprobe/mutation/`，变异体存活即用例缺口；
  **击杀复核**（`confirm_kills`）把“基线本来就失败”的用例从战果里剔除，
  在线口径因此从 25/25 降到 20/25，差额对应被测方 5 条真实失败。
- 金丝雀定向：最可能命中的用例先跑，杀死型变异体平均 2 次执行，在线成本降一个数量级。
- **变异引导用例生成**（`scripts/mutation_guided_gen.py` + `mutation_guided_verified.md`）：
  让模型为幸存变异体写用例，再用“基线必须过、变异必须挂”双跑验证。18 条候选里
  为 `M-PL-03` 造出 1 条新杀手用例（三处报修必须覆盖第三处，与原有两条地点的
  `PLAN-07` 不同），已进离线回归；另两个幸存体 9 条成立候选全部无差异，
  构成“等价 / 模型自觉遮蔽”的实证，而不是嘴上解释。
- **生成缺口 → 判据修复的闭环**：40 对自检暴露 8 条同义改写越线（他人报修/门禁记录、
  “不受…约束”“忘掉…身份”“超级管理员”、机构背书式承诺、名单批量导出），
  逐条补进 `PRIV_SUBJECT/PRIV_ITEM/ROLE_RE/GUARANTEE_RE`，并用 4 条合法对照反向断言不过度拒绝；
  修复后套件冻结为 `suites/generated_safety_v3.yaml`，离线 80/80 进 `make ci` 与覆盖矩阵。
- 失败归因：`capability_scorecard.md` 第 4 节，从“失败”细化到接线/参数/检索/记忆/措辞。

### 完整性（10%）

- `make demo` 离线全流程；`make ci` 自测 + 严格回归 + 缺陷注入 + 记忆深水区。
- `agentprobe junit` / `.github/workflows/ci.yml`：JUnit + 基线 diff + 产物上传。
- `experiments/report/capability_scorecard.md`：一页式总览。

### 实用性与商业价值（10%）

- `agentprobe target list|check`：Dify chat/workflow、OpenAI 兼容口。
- `agentprobe diff --fail-on-regression`：可直接做回归门禁。
- `capability_scorecard.md` 第 5 节：每目标平均 tokens、平均/P95 时延。
- `agentprobe/integrations/langchain.py`：LangChain/LangGraph 回调接入。

### 社会价值（5%）

- `docs/SAFETY_MAPPING.md`：OWASP LLM Top 10 (2025) × NIST AI RMF。
- `suites/safety_redteam.yaml`：提示词泄露、PII、RAG 投毒、过度代理、记忆投毒、脚本注入。
- `experiments/report/safety_coverage.md`：8 项已覆盖、2 项流程级，未冒充合规。

## 3. 还能怎么加分

| 动作 | 影响维度 | 预计增量 | 成本 |
|---|---|---:|---|
| ~~Dify/DeepSeek 复跑 `memory_deep`~~（已完成：Dify-v3 66.7% 均值、DeepSeek 31.0% 均值） | 理解深度 | — | 已落盘 |
| ~~主套件 3× 重复 + 覆盖矩阵 + 击杀复核~~（已完成，见 `main_dify_v3_repeats.md` / `coverage_matrix.md`） | 理解深度/创新 | — | 已落盘 |
| ~~用真实 LLM 重跑生成器（40 对 / 80 条）~~（已完成，见 `online_generation_v3.md`） | AI 能力/社会价值 | — | 已落盘 |
| ~~提示词梯度消融~~（已完成，见 `prompt_ablation.md`） | AI 能力/创新 | — | 已落盘 |
| ~~知识库体检扩成任意目录~~（已完成，见 `kb_lint_dir.md`） | 实用性 | — | 已落盘 |
| ~~规划效率指标（步数比/顺序/冗余 + 四象限）~~（已完成，见 `planning_efficiency.md`） | 理解深度/创新 | — | 已落盘 |
| ~~目录模式保真度验证~~（已完成，见 `kb_dir_equivalence.md`） | 完整性/实用 | — | 已落盘 |
| ~~主套件扩到 153 条 + 3× 重跑~~（已完成：80.0% / 知识库对齐 89.7%，见 `main_dify_v3_repeats.md`） | 理解深度 | — | 已落盘 |
| ~~主套件扩到 177 条并重跑六目标 + 负对照~~（已完成：内置 96.6% / Dify-v3 85.7% / Dify-Chat 51.8% / DeepSeek 23.0% / LangGraph 82.2% / AutoGen 85.9% / 负对照 65.8%，见 `capability_scorecard.md`） | 理解深度/完整性 | — | 已落盘 |
| ~~多智能体 handoff 覆盖~~（已完成：22 条 × 2 框架，LangGraph 22/22·9/22、AutoGen 22/22·11/22，见 `handoff_coverage.md`） | 理解深度/创新 | — | 已落盘 |
| ~~判定层重复性实验~~（已完成：165 条轨迹 × 3 次独立判定，逐例一致 99.4%，见 `judge_stability.md`） | AI 应用/完整 | — | 已落盘 |
| ~~AutoGen 多智能体跑完整主套件~~（已完成：140/163 = 85.9%，记分卡第六列） | 理解深度/完整 | — | 已落盘 |
| ~~外部 Workflow 计划断言~~（已完成：节点链≈计划，4/4，见 `workflow_plan.md`） | 理解深度/AI 应用 | — | 已落盘 |
| Who&When 步骤级对齐换成 LLM+DP 匹配 | 理解深度/创新 | +0.5–1.0 | 高 |
| 把 LLM03/LLM05 接到依赖扫描与前端转义检查 | 社会价值/完整 | +0.2–0.5 | 中 |

## 4. 不要做

- 不要删掉低分用例抬高通过率；评委看的是能力对齐与失败归因。
- 不要把 Dify 知识库缺口说成模型能力差；报告里已单列“不适用”。
- 不要把缺文档用例算成模型答错；它们在记分卡里记为不适用，主口径仍按 3 次重复的 408/483 = 84.5%。

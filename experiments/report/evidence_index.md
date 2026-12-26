# 证据索引（自动生成，勿手改）

每个数字都从产物里读出；`python3 scripts/evidence_index.py --check` 在 CI 里核对不变量，产物变了而文档没跟上就会失败。

## 智能体理解与测试深度

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| Dify-v3 主套件 3× 重复 | 3 轮：408/483 = 84.5%，flaky 9 条 | `main_dify_v3_repeats.json` |
| 失败聚类迁移（v2 → v3） | 失败 59 → 26 条；3 个签名消失、0 个回退 | `dify_v2_to_v3.md / dify_v2_clusters.md` |
| flaky 归因（同答案重复判定） | 9 条：上游采样 9，判定噪声 0 | `flaky_probe.md` |
| 判定层重复性（同轨迹 3 次重判） | 165 条轨迹 × 3 次独立判定：逐例一致 163/164 = 99.4%，翻转 1 条 | `judge_stability.md / judge_repeats/` |
| 多智能体 handoff 覆盖 | 22 条 × 3 框架：LangGraph 22/22（负对照失败 13）、AutoGen 22/22（11）、CrewAI 18/22（9） | `runs_{langgraph,autogen,crewai}_multi*_handoff.verdicts.json` |
| 覆盖矩阵 + 缺陷注入 | 16 套件 / 387 用例 → 41 风险点；缺陷注入 45/45，对照误报 0/20 | `coverage_matrix.md / defect_injection.json` |
| 知识库缺口诚实度 | 42/45 明确拒答，3 次张冠李戴 | `kb_gap_behavior.md` |
| 真实轨迹检索质量 | recall@1 100.0%、MRR 1.000、nDCG@5 1.000，平均误召回 1.76 篇/次 | `rag_quality_dify_v3.md` |
| 规划效率（新增） | 3 轮步数比 1.01–1.03，序列一致 36–40/57 | `planning_efficiency.md` |
| 失败归因外部验证 | 184 条：步精确 44.1%、步±1 50.8%、智能体 64.3% | `whowhen_eval.md` |
| 归因方法消融（单次 vs 两段式） | 184 条：单次 44.1% vs 两段式 39.7%（第二段生效 147 条）；who 两侧同为 64.3% | `whowhen_two_stage.md / whowhen_two_stage.json` |
| 记忆深水区修复后 3 轮 + MEM-D-13 回归 | 3 轮：11/14、12/14、9/14；MEM-D-13 通过 3/3 | `memory_deep_dify_v3_fix_r{1,2,3}_verdicts.json` |

## AI 能力应用水平

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| 对抗用例生成 | 40 对 / 80 条全 LLM 生成，自检暴露 8 条缺口；冻结回归 80 条 | `online_generation_v3.md` |
| held-out 泛化（修复后新生成） | 3 批 36 对 / 72 条：通过 72/72（修复后新生成、未参与调参） | `generated_holdout3.md / generated_safety_holdout{2,}_verdicts.json` |
| 判定自动收下率（人机协同） | 自动 130/139 = 93.5%，人工复核 9，不适用 2 | `review_dify_v3.md` |
| 提示词梯度消融 | 去掉「必须给出处」10/28 vs 基线 27/28，噪声底 0/28 翻转 | `prompt_ablation.md` |
| LLM-as-judge 校准（24 条） | 24 条：内置 24/24，裸 DeepSeek 3/24，区分度 88pp（3 票多数决） | `rubric_calibration.md / rubric_builtin_v2.json` |
| 主套件 rubric 块（26 条 / 8 维，内置 vs 裸模型） | 26 条：内置 26/26、裸模型 6/26 | `runs_builtin_campus_core.verdicts.json / rubric_main_external.json` |

## 创新性

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| 变异测试 MSR | 离线 25/26（MSR 100%）；在线 20/25（MSR 80%） | `mutation_offline.md / mutation_online.md` |

## 完整性

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| 六目标记分卡（共享知识库主口径） | 内置 185/188 / Dify-v3 138/146 / Dify-Chat 71/122 / DeepSeek 32/124 / LangGraph 123/148 / AutoGen 130/148 | `capability_scorecard.json` |
| 知识库目录模式保真度 | 18 篇导出→读回，指标逐项一致 | `kb_dir_equivalence.md` |

## 实用性与商业价值

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| 可直接测的目标适配器 | 预置目标 9 个：autogen-multi、builtin、crewai-multi、deepseek、dify-chat、dify-v3、dify-workflow、langgraph-multi、langgraph | `configs/manifests/*.json / agentprobe target list` |

## 社会价值

| 指标 | 当前值 | 证据文件 |
|---|---|---|
| OWASP × NIST 覆盖 | OWASP LLM Top 10：8 项有运行时用例、2 项流程级；安全用例 32/137 | `safety_coverage.md` |

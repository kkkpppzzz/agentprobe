# 作品文档 7 项核心内容核对

> 对应提交要求：作品介绍文档需包含 7 项核心内容，缺一不可。
> 本清单只做**材料索引**，具体正文以最终 DOCX/PDF 为准。

| # | 要求 | 本仓库对应材料 | 状态 |
|---|---|---|---|
| 1 | 项目详情及使用方式：背景、目标用户、核心功能、操作步骤 | `README.md`“60 秒跑通”“界面”“测别人家的 agent”；`make demo` / `make ci`；`agentprobe --help` | 已具备 |
| 2 | 项目亮点：测试方法论、AI 技术应用、工具设计创新 | `README.md` 十个能力；`docs/ARCHITECTURE.md` 证据分级、CCPR、置信度路由；`docs/SCORING.md` 创新性一节 | 已具备 |
| 3 | AI 能力应用说明：智能体搭建方案 + 测试环节 AI 辅助 | `configs/dify.yaml`（提示词/应用/工具）、`demos/dify/`；`agentprobe/gen/`（AI 生成用例）、`agentprobe/judge/`（AI 判定/仲裁）、`agentprobe/review.py`（人机协同） | 已具备 |
| 4 | 关键技术说明：工作流架构图、测试方案图、核心代码/Prompt 样例 | `docs/ARCHITECTURE.md` 第 1–11 节；`docs/diagrams/`；`agentprobe/agent/prompts.py`；`experiments/report/capability_scorecard.md` | 已具备 |
| 5 | 项目相关图片/截图：交互界面、测试执行、报告样例 | `demos/shots/`；`experiments/report/agentprobe_report.{md,html}`；`capability_scorecard.md`；`safety_coverage.md` | 已具备 |
| 6 | 过往发表或获奖情况 | 无 | 填“无” |
| 7 | 优化说明：基于其他项目优化需标注 | 本项目为完全自研，无基于其他项目的优化；设计要点包括 203 条套件（含 26 条 rubric 质量块）+ 22 条 handoff（LangGraph + AutoGen + CrewAI 三框架）、六目标 + 负对照跨框架对照、判定层 3 次重复一致性、记忆深水区、OWASP/NIST 映射，见 `docs/PROJECT_INTRODUCTION.md` 第 7 节与 `docs/ARCHITECTURE.md` | 已具备 |

## 证据入口

- `experiments/report/evidence_index.md`：六个评审维度 × 关键指标 × 证据文件，数字全部由
  `scripts/evidence_index.py` 从产物读出；`make evidence` 生成、`--check` 进 CI。
- 覆盖矩阵：`experiments/report/coverage_matrix.md`（16 套件 / 387 用例 / 41 风险点）。

## 提交前 5 分钟检查

- `make ci` 通过；`make scorecard`、`make safety-map`、`make review`、`make junit` 均可复现。
- 离线 `--strict` 跑完整 203 条套件必须 exit 0：rubric 用例在无判定后端时记“不适用
  （`judge_unavailable`）”而不是 unknown，由 `tests/test_offline_ci_gate.py` 的 7 条锁定。
- 文档中出现的数字与 `experiments/report/capability_scorecard.md`、`dim_breakdown*.md` 一致。
- 不把“不适用”写成“失败”；不把“流程级”写成“已覆盖”。
- 不在仓库中提交任何 API key；`configs/*.yaml` 只引用环境变量。

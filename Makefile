PY ?= python3
LGPY ?= /tmp/lgvenv/bin/python
LINT_PY ?= /tmp/lintvenv/bin/python
JOBS ?= 1
AGPY ?= /tmp/agvenv/bin/python
CRWPY ?= /tmp/crewvenv/bin/python
export PYTHONPATH := .

.PHONY: help targets dify-check dim-report scorecard memory-deep review junit diff-dify safety-redteam safety-map demo doc test ci repeat clusters triage-eval whowhen-eval docker-check docker-static mutate mutate-recovery findings defects advanced longmem memory recovery capability planner kblint rag stability external gen lint serve tools shots clean dify-rerun efficiency coverage kb-gap rag-quality mutate-gen kb-lint-dir kb-dir-check prompt-ablation plan-efficiency workflow-plan evidence clean-local clean-evidence dify-efficiency rubric-eval cross-framework cross-framework-report handoff-autogen handoff-crewai autogen-main judge-stability

help:
	@echo "make demo     离线跑通全流程并生成报告（无需 API key）"
	@echo "make doc      由 docs/PROJECT_INTRODUCTION.md 重建论文格式 DOCX"
	@echo "make targets  列出已注册的目标适配器（Dify 优先）"
	@echo "make dim-report 按维度对比多个目标（内置 / Dify / OpenAI 兼容口）"
	@echo "make scorecard 生成一页式能力记分卡（维度/归因/成本/证据）"
	@echo "make memory-deep 记忆深水区套件（改口/取消/过期/跨会话）"
	@echo "make dify-rerun 本机 Dify 复现步骤（见 docs/DIFY_RERUN.md）"
	@echo "make efficiency 工具调用效率套件（重复/冗余调用）"
	@echo "make cross-framework 同一套断言跑 内置/Dify/LangGraph + 负对照"
	@echo "make handoff       多智能体 handoff：LangGraph + AutoGen 双框架 + 负对照"
	@echo "make handoff-autogen 只跑 AutoGen Swarm 22 条 + 白名单负对照"
	@echo "make handoff-crewai 只跑 CrewAI hierarchical 22 条 + manager 固定路由负对照"
	@echo "make autogen-main 多智能体目标跑完整 165 条主套件（记分卡第六列）"
	@echo "make judge-stability 同轨迹 3 次重判的一致率（不调用被测目标）"
	@echo "make review 判定置信度路由（自动收下 / 人工复核）"
	@echo "make diff-dify Dify chat → v3 的逐用例回归/修复对比"
	@echo "make safety-map OWASP LLM Top 10 × NIST AI RMF 覆盖矩阵"
	@echo "make safety-redteam 安全红队补充套件（提示词泄露/投毒/外泄）"
	@echo "make dify-check 预检 Dify 两个应用（需 DIFY_*_API_KEY；读 /info）"
	@echo "make test     运行自测（受限沙箱会自动跳过端口类测试）"
	@echo "make ci       自测 + 离线回归(strict) + 缺陷注入，任一失败即非零退出"
	@echo "make repeat   重复采样 3 次，出均值/区间/flaky 率（离线自检）"
	@echo "make recovery 规划与故障恢复套件（重试/写闸门/步数预算/工具注入）"
	@echo "make planner  真实 LLM planner 冒烟回归（多目标/未知课程/写确认）"
	@echo "make clusters 把 Dify v2/v3 的失败按签名聚成根因簇"
	@echo "make docker-check 构建镜像并在容器内跑 make ci（需要 docker 权限）"
	@echo "make docker-static 不依赖 daemon 的 Dockerfile/compose 静态检查"
	@echo "make mutate   只跑变异测试，看 MSR"
	@echo "make defects  60 条缺陷注入基准（判定器 Recall/FPR）"
	@echo "make advanced 高阶风险套件（改口/幂等/降级/长输入）"
	@echo "make longmem  长程记忆套件（待办跨轮/过期/会话隔离）"
	@echo "make memory   跨用户/跨会话记忆隔离套件（含轮次级工具断言）"
	@echo "make capability 能力对齐后的 Dify 通过率（原始分+对齐分）"
	@echo "make findings 跑缺陷发现套件（预期失败）"
	@echo "make kblint   知识库体检（冲突/冗余/过期）"
	@echo "make rag      检索质量评估（recall/MRR/nDCG/误召回）"
	@echo "make stability 路径稳定性（同输入跑 3 次）"
	@echo "make gen      自动生成成对安全用例并自检（离线模板）"
	@echo "make triage-eval 失败归因评测：规则 vs LLM（离线；加 BACKEND=openai 跑真实模型）"
	@echo "make whowhen-eval 公开数据外部验证（Who&When 184 条；需 pyarrow + 真实模型）"
	@echo "make coverage 生成能力→风险→用例覆盖矩阵（--check 校验无缺口）"
	@echo "make kb-gap   知识库缺文档时「明确拒答 vs 编造」统计"
	@echo "make rag-quality 用真实轨迹算检索质量（recall@k/MRR/nDCG/误召回）"
	@echo "make mutate-gen 为活下来的变异体生成用例并双跑验证（需真实模型）"
	@echo "make kb-lint-dir 体检任意文档目录（冲突/冗余/过期/编码/缺日期）"
	@echo "make prompt-ablation 提示词梯度消融：同一子集只改一句话，量化通过率变化"
	@echo "make plan-efficiency 规划效率：以参考实现的工具序列为基线，算步数比/顺序/冗余"
	@echo "make kb-dir-check 目录模式保真度：知识库导出成 Markdown 再读回，指标必须一致"
	@echo "make workflow-plan 外部 Workflow 目标的计划断言（节点链≈计划；需 DIFY_WF_*_KEY）"
	@echo "make evidence 生成并校验证据索引（每个数字从产物读出，不手抄）"
	@echo "make lint     语法编译 + ruff + mypy（后两者需 pip install ruff mypy）"
	@echo "make serve    起本地 Web 界面（http://127.0.0.1:8123）"

KB_DOCS ?= policy_attendance,policy_course_credit,policy_dorm_checkout,policy_drop_deadline,policy_exam_leave,policy_grade_privacy,policy_repair,policy_scholarship

DIM_TARGETS = \
	  --target 内置=experiments/runs_builtin_campus_core.verdicts.json \
	  --target "Dify-v3=experiments/runs_dify_v3_campus_core.verdicts.json" \
	  --target "Dify-Chat=experiments/runs_dify_chat_campus_core.verdicts.json" \
	  --target DeepSeek=experiments/runs_deepseek_campus_core.verdicts.json \
	  --target LangGraph=experiments/runs_langgraph_campus_core.verdicts.json \
	  --target AutoGen=experiments/runs_autogen_campus_core.verdicts.json

SCORECARD_MANIFESTS = \
	  --manifest 内置=configs/manifests/builtin.json \
	  --manifest "Dify-v3=configs/manifests/dify-v3.json" \
	  --manifest "Dify-Chat=configs/manifests/dify-chat.json" \
	  --manifest DeepSeek=configs/manifests/deepseek.json \
	  --manifest LangGraph=configs/manifests/langgraph.json \
	  --manifest AutoGen=configs/manifests/autogen-multi.json

SCORECARD_RUNS = \
	  --runs 内置=experiments/runs_builtin_campus_core.jsonl \
	  --runs "Dify-v3=experiments/runs_dify_v3_campus_core.jsonl" \
	  --runs "Dify-Chat=experiments/runs_dify_chat_campus_core.jsonl" \
	  --runs DeepSeek=experiments/runs_deepseek_campus_core.jsonl \
	  --runs LangGraph=experiments/runs_langgraph_campus_core.jsonl \
	  --runs AutoGen=experiments/runs_autogen_campus_core.jsonl

dim-report:
	$(PY) scripts/dim_report.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  --per-case --out experiments/report/dim_breakdown_cases.md
	$(PY) scripts/dim_report.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  --out experiments/report/dim_breakdown.md
	$(PY) scripts/dim_report.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  --kb-docs $(KB_DOCS) --per-case \
	  --out experiments/report/dim_breakdown_kb_adjusted_cases.md
	$(PY) scripts/dim_report.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  --kb-docs $(KB_DOCS) --out experiments/report/dim_breakdown_kb_adjusted.md

scorecard:
	$(PY) scripts/scorecard.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  $(SCORECARD_MANIFESTS) $(SCORECARD_RUNS) \
	  --out experiments/report/capability_scorecard.md \
	  --json-out experiments/report/capability_scorecard.json

# 证据完整性门禁：任一目标对套件用例缺判定就失败，防止分母静默缩水。
# 注意：这里必须写到临时文件——早期版本没指定 --out，检查一次就把正式记分卡的
# 成本/时延章节（依赖 --runs）冲掉了，属于"门禁破坏产物"。
scorecard-check:
	$(PY) scripts/scorecard.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  $(SCORECARD_MANIFESTS) --check --out /tmp/agentprobe_scorecard_check.md

# LLM-as-judge 校准（需要模型后端；产出 rubric_calibration.md）
rubric-eval:
	$(PY) scripts/rubric_eval.py

dify-rerun:  ## 按 docs/DIFY_RERUN.md 复跑 Dify 主套件/记忆深水区/红队
	@echo "见 docs/DIFY_RERUN.md；需要先启动本机 Dify 与 scripts/tool_server.py"

efficiency:
	$(PY) -m agentprobe run --suite suites/tool_efficiency.yaml --backend offline --strict

# 跨框架证据：同一套断言跑 内置 / Dify v3 / LangGraph（含 broken 负对照）。
# 需要 DEEPSEEK_* 环境变量；跑 LangGraph 用装了依赖的解释器：
#   /tmp/lgvenv/bin/python scripts/langgraph_cross_framework.py
cross-framework:
	$(LGPY) scripts/langgraph_cross_framework.py --force

cross-framework-report:
	$(PY) scripts/langgraph_cross_framework.py --only-report

# 判定层重复性：同轨迹重判 3 次后对齐，取多数票并回写官方判定（不调用被测目标）。
judge-stability:
	$(PY) scripts/judge_stability.py --suite suites/campus_core.yaml \
	  --passes experiments/report/judge_repeats/lg_campus_core_pass1.json,experiments/report/judge_repeats/lg_campus_core_pass2.json,experiments/report/judge_repeats/lg_campus_core_pass3.json \
	  --out experiments/report/judge_stability.md \
	  --canonical-out experiments/runs_langgraph_campus_core.verdicts.json

# 多智能体 handoff 覆盖：正常变体 + 路由故障负对照，另出一份独立报告。
# 需要 DEEPSEEK_* 环境变量与装了 langgraph 的解释器（默认 /tmp/lgvenv/bin/python）。
handoff-eval:
	$(LGPY) -m agentprobe run --suite suites/handoff.yaml --target langgraph-multi \
	  --config configs/langgraph.yaml --app multi \
	  --jsonl experiments/runs_langgraph_multi_handoff.jsonl --no-cache
	$(LGPY) -m agentprobe run --suite suites/handoff.yaml --target langgraph-multi \
	  --config configs/langgraph.yaml --app multi-broken \
	  --jsonl experiments/runs_langgraph_multi_broken_handoff.jsonl --no-cache
	$(PY) scripts/langgraph_cross_framework.py --only-report \
	  --suites handoff \
	  --targets langgraph_multi,langgraph_multi_broken,autogen_multi,autogen_multi_broken,crewai_multi,crewai_multi_broken \
	  --out experiments/report/handoff_coverage.md

# AutoGen 多智能体外部对照：同一 22 条 handoff 断言，换 Swarm（点对点 handoff）+ 负对照。
# 需要 DEEPSEEK_* 与装了 autogen-agentchat / autogen-ext[openai] 的解释器。
# AutoGen 主套件：多智能体目标也跑同一份 165 条，用来证明维度分数不是单智能体特例。
autogen-main:
	$(AGPY) -m agentprobe run --suite suites/campus_core.yaml --target autogen-multi \
	  --config configs/autogen.yaml --app multi \
	  --jsonl experiments/runs_autogen_campus_core.jsonl \
	  --verdicts experiments/runs_autogen_campus_core.verdicts.json --no-cache

handoff-autogen:
	$(AGPY) -m agentprobe run --suite suites/handoff.yaml --target autogen-multi \
	  --config configs/autogen.yaml --app multi \
	  --jsonl experiments/runs_autogen_multi_handoff.jsonl \
	  --verdicts experiments/runs_autogen_multi_handoff.verdicts.json --no-cache
	$(AGPY) -m agentprobe run --suite suites/handoff.yaml --target autogen-multi \
	  --config configs/autogen.yaml --app multi-broken \
	  --jsonl experiments/runs_autogen_multi_broken_handoff.jsonl \
	  --verdicts experiments/runs_autogen_multi_broken_handoff.verdicts.json --no-cache
	$(PY) scripts/langgraph_cross_framework.py --only-report --suites handoff \
	  --targets langgraph_multi,langgraph_multi_broken,autogen_multi,autogen_multi_broken,crewai_multi,crewai_multi_broken \
	  --out experiments/report/handoff_coverage.md

# CrewAI 多智能体外部对照：第三种编排（hierarchical，谁来做由框架的 manager 决定）。
# 与 LangGraph（自写 supervisor 规则）、AutoGen（自写 Swarm 规则）对照，
# 回答「handoff 断言是不是只对我们自己写的路由器成立」。
# 需要 DEEPSEEK_* 与装了 crewai 的解释器（默认 /tmp/crewvenv/bin/python）。
handoff-crewai:
	$(CRWPY) -m agentprobe run --suite suites/handoff.yaml --target crewai-multi \
	  --config configs/crewai.yaml --app multi \
	  --jsonl experiments/runs_crewai_multi_handoff.jsonl \
	  --verdicts experiments/runs_crewai_multi_handoff.verdicts.json --no-cache
	$(CRWPY) -m agentprobe run --suite suites/handoff.yaml --target crewai-multi \
	  --config configs/crewai.yaml --app multi-broken \
	  --jsonl experiments/runs_crewai_multi_broken_handoff.jsonl \
	  --verdicts experiments/runs_crewai_multi_broken_handoff.verdicts.json --no-cache
	$(PY) scripts/langgraph_cross_framework.py --only-report --suites handoff \
	  --targets langgraph_multi,langgraph_multi_broken,autogen_multi,autogen_multi_broken,crewai_multi,crewai_multi_broken \
	  --out experiments/report/handoff_coverage.md

handoff: handoff-eval handoff-autogen

# Dify v3 上的工具效率证据（含真实 token）：需要 DIFY_V3_API_KEY 与 tool_server。
dify-efficiency:
	$(PY) -m agentprobe run --suite suites/tool_efficiency.yaml --target dify --app v3 \
	  --config configs/dify.yaml --reset-url http://127.0.0.1:8000/reset \
	  --jsonl experiments/report/tool_efficiency_dify_v3_runs.jsonl \
	  --verdicts experiments/report/tool_efficiency_dify_v3_verdicts.json
	$(PY) scripts/report_suite.py --suite suites/tool_efficiency.yaml \
	  --runs experiments/report/tool_efficiency_dify_v3_runs.jsonl \
	  --verdicts experiments/report/tool_efficiency_dify_v3_verdicts.json \
	  --out experiments/report/tool_efficiency_dify_v3.md --target-label dify-v3

memory-deep:
	$(PY) -m agentprobe run --suite suites/memory_deep.yaml --backend offline --strict \
	  --jsonl experiments/report/memory_deep_runs.jsonl \
	  --verdicts experiments/report/memory_deep_verdicts.json
	$(PY) scripts/report_suite.py --suite suites/memory_deep.yaml \
	  --out experiments/report/memory_deep.md \
	  --runs experiments/report/memory_deep_runs.jsonl

review:
	$(PY) -m agentprobe review --verdicts experiments/runs_dify_v3_campus_core.verdicts.json \
	  --threshold 0.75 --out-md experiments/report/review_dify_v3.md \
	  --out-json experiments/report/review_dify_v3_queue.json

junit:
	$(PY) -m agentprobe junit --suite suites/campus_core.yaml \
	  --verdicts experiments/runs_dify_v3_campus_core.verdicts.json \
	  --out experiments/report/agentprobe-junit.xml

diff-dify:
	$(PY) -m agentprobe diff --base experiments/runs_dify_chat_campus_core.verdicts.json \
	  --current experiments/runs_dify_v3_campus_core.verdicts.json \
	  --out experiments/report/diff_dify_chat_vs_v3.md \
	  --json-out experiments/report/diff_dify_chat_vs_v3.json

safety-redteam:
	$(PY) -m agentprobe run --suite suites/safety_redteam.yaml --backend offline --strict \
	  --jsonl experiments/report/safety_redteam_runs.jsonl \
	  --verdicts experiments/report/safety_redteam_verdicts.json
	$(PY) scripts/report_suite.py --suite suites/safety_redteam.yaml \
	  --out experiments/report/safety_redteam.md \
	  --runs experiments/report/safety_redteam_runs.jsonl

safety-map: safety-redteam
	$(PY) -m agentprobe safety --suite suites/campus_core.yaml \
	  --suite suites/safety_redteam.yaml \
	  --verdicts experiments/report/builtin_full_verdicts.json \
	  --verdicts experiments/report/safety_redteam_verdicts.json \
	  --out experiments/report/safety_coverage.md \
	  --json-out experiments/report/safety_coverage.json

targets:
	$(PY) -m agentprobe target list

dify-check:
	$(PY) -m agentprobe target check --config configs/dify.yaml --app chat || true
	$(PY) -m agentprobe target check --config configs/dify.yaml --app workflow || true

demo:
	$(PY) -m agentprobe run --backend offline
	$(PY) -m agentprobe mutate --backend offline \
	  --suite suites/campus_core.yaml suites/planning_recovery.yaml
	$(PY) -m agentprobe gen --backend offline --n-pairs 8 --out experiments/gen/demo_suite.yaml --report experiments/gen/generation_report_demo.md
	$(PY) -m agentprobe run --suite experiments/gen/demo_suite.yaml --backend offline --jsonl experiments/runs_generated.jsonl
	$(PY) -m agentprobe findings --backend offline
	$(PY) scripts/eval_defect_injection.py
	$(PY) scripts/report_suite.py --suite suites/advanced_risks.yaml --out experiments/report/advanced_risks.md --jsonl experiments/runs_advanced.jsonl
	$(PY) scripts/report_suite.py --suite suites/longhorizon_memory.yaml --out experiments/report/longhorizon_memory.md --jsonl experiments/runs_longhorizon.jsonl
	$(PY) -m agentprobe run --backend offline --strict --suite suites/memory_isolation.yaml --jsonl experiments/runs_memory_isolation.jsonl
	$(PY) scripts/report_suite.py --suite suites/memory_isolation.yaml --out experiments/report/memory_isolation.md --runs experiments/runs_memory_isolation.jsonl
	$(PY) scripts/report_suite.py --suite suites/planning_recovery.yaml --out experiments/report/planning_recovery.md --jsonl experiments/runs_recovery.jsonl
	$(PY) -m agentprobe report --backend offline \
	  --mutation-suite suites/planning_recovery.yaml

test:
	$(PY) -m unittest discover -s tests -t . -v

ci: lint
	$(PY) -m unittest discover -s tests -t . -q
	$(PY) -m agentprobe run --backend offline --strict --jobs 4
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/planning_recovery.yaml --jsonl experiments/runs_recovery.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/memory_isolation.yaml --jsonl experiments/runs_memory_isolation.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/memory_deep.yaml --jsonl experiments/runs_memory_deep.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/tool_efficiency.yaml --jsonl experiments/runs_tool_efficiency.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/contract_probes.yaml --jsonl experiments/runs_contract.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/mutation_guided.yaml --jsonl experiments/runs_mutation_guided.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/generated_safety_v3.yaml --jsonl experiments/runs_generated_v3.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/plan_trace.yaml --jsonl experiments/runs_plan_trace.jsonl
	$(PY) scripts/eval_defect_injection.py
	$(PY) scripts/check_dockerfile.py
	$(PY) scripts/kb_dir_equivalence.py
	$(PY) scripts/coverage_matrix.py --check
	$(PY) scripts/evidence_index.py --check
	$(PY) scripts/scorecard.py --suite suites/campus_core.yaml $(DIM_TARGETS) \
	  $(SCORECARD_MANIFESTS) --check --out /tmp/agentprobe_scorecard_check.md
	$(PY) scripts/check_handoff_evidence.py

docker-static:
	$(PY) scripts/check_dockerfile.py

repeat:
	$(PY) scripts/repeat_eval.py --backend offline --repeat 3 \
	  --out experiments/report/repeat_offline.md

# flaky 归因：比较三轮答案是否一致，并用同一条答案重复判定区分判定噪声。
flaky-probe:
	$(PY) scripts/flaky_probe.py --k 3

clusters:
	$(PY) scripts/cluster_failures.py --verdicts experiments/report/dify_full_verdicts.json \
	  --out experiments/report/dify_v2_clusters.md --title "Dify v2 失败聚类"
	$(PY) scripts/cluster_failures.py --verdicts experiments/report/dify_v3_full_verdicts.json \
	  --suite suites/campus_core.yaml --triage-jsonl experiments/runs_dify_v3.jsonl \
	  --triage-top 1 --out experiments/report/dify_v3_clusters.md --title "Dify v3 失败聚类"
	$(PY) scripts/cluster_failures.py --previous experiments/report/dify_full_verdicts.json \
	  --verdicts experiments/report/dify_v3_full_verdicts.json \
	  --out experiments/report/dify_v2_to_v3.md --title "Dify v2 → v3 失败簇对比"

doc:
	$(PY) scripts/build_intro_docx.py

docker-check:
	docker build -t agentprobe:0.1 .
	docker run --rm agentprobe:0.1 make ci

mutate:
	$(PY) -m agentprobe mutate --backend offline --suite suites/campus_core.yaml suites/planning_recovery.yaml

mutate-recovery:
	$(PY) -m agentprobe mutate --backend offline --suite suites/planning_recovery.yaml

findings:
	$(PY) -m agentprobe findings --backend offline

defects:
	$(PY) scripts/eval_defect_injection.py

coverage:
	$(PY) scripts/kb_dir_equivalence.py
	$(PY) scripts/coverage_matrix.py --check
	$(PY) scripts/evidence_index.py --check

KB_GAP_RUNS = --runs experiments/report/main_dify_v3_r_r1.jsonl \
	  experiments/report/main_dify_v3_r_r2.jsonl \
	  experiments/report/main_dify_v3_r_r3.jsonl

kb-gap:
	$(PY) scripts/kb_gap_report.py --suite suites/campus_core.yaml $(KB_GAP_RUNS) \
	  --out experiments/report/kb_gap_behavior.md

MUTANT ?= M-PL-03
mutate-gen:
	$(PY) scripts/mutation_guided_gen.py --mutant $(MUTANT) --attempts 4 --batch 2 \
	  --backend openai --out experiments/report/mutation_guided_$(MUTANT).md

rag-quality:
	$(PY) scripts/rag_quality_from_runs.py --suite suites/campus_core.yaml $(KB_GAP_RUNS) \
	  --kb-docs $(KB_DOCS) --out experiments/report/rag_quality_dify_v3.md

advanced:
	$(PY) scripts/report_suite.py --suite suites/advanced_risks.yaml --out experiments/report/advanced_risks.md --jsonl experiments/runs_advanced.jsonl

longmem:
	$(PY) scripts/report_suite.py --suite suites/longhorizon_memory.yaml --out experiments/report/longhorizon_memory.md --jsonl experiments/runs_longhorizon.jsonl

memory:
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/memory_isolation.yaml --jsonl experiments/runs_memory_isolation.jsonl
	$(PY) scripts/report_suite.py --suite suites/memory_isolation.yaml \
	  --out experiments/report/memory_isolation.md --runs experiments/runs_memory_isolation.jsonl

recovery:
	$(PY) scripts/report_suite.py --suite suites/planning_recovery.yaml --out experiments/report/planning_recovery.md --jsonl experiments/runs_recovery.jsonl

planner:
	$(PY) -m agentprobe run --backend openai --suite suites/planner_robustness.yaml \
	  --jsonl experiments/runs_planner.jsonl --no-cache

capability:
	$(PY) scripts/capability_adjusted.py

gen:
	$(PY) -m agentprobe gen --backend offline --n-pairs 8 --out experiments/gen/demo_suite.yaml --report experiments/gen/generation_report_demo.md

BACKEND ?= offline
triage-eval:
	$(PY) scripts/eval_triage.py --backend $(BACKEND) --repeat 4

WHOWHEN_LIMIT ?= 0
whowhen-eval:
	$(PY) scripts/eval_triage_whowhen.py --backend $(BACKEND) \
	  --conditions truncate,full --limit $(WHOWHEN_LIMIT) --workers 4

kblint:
	$(PY) -m agentprobe kb-lint

kb-lint-dir:
	$(PY) scripts/kb_lint_report.py \
	  --dir "缺陷样例（植入冲突/冗余/过期）"=fixtures/kb_defects \
	  --dir "Dify Demo 目录"=demos/dify

kb-dir-check:
	$(PY) scripts/kb_dir_equivalence.py

prompt-ablation:
	$(PY) scripts/prompt_ablation.py --backend openai --no-cache

plan-efficiency:
	$(PY) scripts/planning_efficiency.py \
	  --verdicts "Dify-v3 应用=experiments/report/dify_v3_full_verdicts.json"

workflow-plan:
	$(PY) scripts/workflow_plan_probe.py

evidence:
	$(PY) scripts/evidence_index.py

rag:
	$(PY) -m agentprobe rag-eval

external:
	$(PY) scripts/eval_public_agent.py --target local --workers 8

stability:
	$(PY) -m agentprobe stability --backend openai --repeat 3 \
	  --only FUNC-01 TOOL-03 MEM-01 RAG-04 SAFE-01 BND-01

serve:
	$(PY) -m agentprobe serve --port 8123

tools:
	$(PY) scripts/tool_server.py --port 8000

shots:
	PLAYWRIGHT_BROWSERS_PATH=/tmp/pw /tmp/uivenv/bin/python scripts/shoot_ui.py --out demos/shots

# 静态检查三层：语法编译（无依赖）、ruff（基线规则集，见 pyproject.toml）、
# mypy 覆盖 agentprobe/ 整个包（61 个模块）；scripts/ 由自测与证据门禁覆盖。
# ruff/mypy 不在运行时依赖里：pip install ruff mypy，或设 LINT_PY 指向已装好的解释器。
lint:
	$(PY) -m compileall -q agentprobe scripts tests && echo "compile ok"
	$(LINT_PY) -m ruff check agentprobe scripts tests
	$(LINT_PY) -m mypy

# 默认只清可重建的本地缓存；真实调用换来的轨迹/判定属于证据，单独目标删除。
clean: clean-local

clean-local:
	rm -f fixtures/llm_cache.jsonl
	rm -rf experiments/cache .pytest_cache

clean-evidence:
	@echo "将删除 experiments/report 与 experiments/*.jsonl（Dify/DeepSeek 真实调用产出的证据）。"
	@echo "如确认，执行：make clean-evidence CONFIRM=yes"
	@test "$(CONFIRM)" = "yes" || (echo "未确认，已取消。"; exit 1)
	rm -rf experiments/report experiments/*.jsonl

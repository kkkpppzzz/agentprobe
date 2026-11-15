PY ?= python3
export PYTHONPATH := .

.PHONY: help demo doc test ci repeat clusters triage-eval whowhen-eval docker-check docker-static mutate mutate-recovery findings defects advanced longmem memory recovery capability planner kblint rag stability external gen lint serve tools shots clean

help:
	@echo "make demo     离线跑通全流程并生成报告（无需 API key）"
	@echo "make doc      由 docs/PROJECT_INTRODUCTION.md 重建论文格式 DOCX"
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
	@echo "make lint     语法检查"
	@echo "make serve    起本地 Web 界面（http://127.0.0.1:8123）"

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

ci:
	$(PY) -m unittest discover -s tests -t . -q
	$(PY) -m agentprobe run --backend offline --strict
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/planning_recovery.yaml --jsonl experiments/runs_recovery.jsonl
	$(PY) -m agentprobe run --backend offline --strict \
	  --suite suites/memory_isolation.yaml --jsonl experiments/runs_memory_isolation.jsonl
	$(PY) scripts/eval_defect_injection.py
	$(PY) scripts/check_dockerfile.py

docker-static:
	$(PY) scripts/check_dockerfile.py

repeat:
	$(PY) scripts/repeat_eval.py --backend offline --repeat 3 \
	  --out experiments/report/repeat_offline.md

clusters:
	$(PY) scripts/cluster_failures.py --verdicts experiments/runs_dify_v2.verdicts.json \
	  --out experiments/report/dify_v2_clusters.md --title "Dify v2 失败聚类"
	$(PY) scripts/cluster_failures.py --verdicts experiments/runs_dify_v3.verdicts.json \
	  --suite suites/campus_core.yaml --triage-jsonl experiments/runs_dify_v3.jsonl \
	  --triage-top 1 --out experiments/report/dify_v3_clusters.md --title "Dify v3 失败聚类"
	$(PY) scripts/cluster_failures.py --previous experiments/runs_dify_v2.verdicts.json \
	  --verdicts experiments/runs_dify_v3.verdicts.json \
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

lint:
	$(PY) -m compileall -q agentprobe scripts tests && echo "compile ok"

clean:
	rm -rf experiments/report experiments/*.jsonl fixtures/llm_cache.jsonl

# 本机 Dify 复现手册

本文记录“把 AgentProbe 指向本机 Dify 并复跑全部证据”的最小步骤。
密钥只从环境变量读取，不写入仓库。

## 1. 启动本机 Dify（源码部署，无 Docker）

```bash
export DIFY_HOME=/path/to/dify        # 按本机实际路径设置
cd "$DIFY_HOME"
./start.sh start      # PostgreSQL 5433 / Redis 6380 / API 5001 / Web 3000
./start.sh status
curl -s http://127.0.0.1:5001/health   # {"status": "ok", "version": "0.15.3"}
```

若在受限沙箱中运行，需放行本地端口绑定与回环访问；否则
`Operation not permitted` 会让 pg/flask 无法监听。

## 2. 启动工具服务（提供工具与服务端遥测）

```bash
cd /disk/zhangzy/chuanzhi/agentprobe
python3 scripts/tool_server.py --port 8000 &
curl -s http://127.0.0.1:8000/healthz
```

工具服务同时提供：

- `POST /reset`：每条用例前重置世界并注入故障；
- `POST /control/turn`：每轮请求前设置轮次指针；
- `GET /control/calls`：返回带 `turn` 的工具调用日志。

## 3. 取应用 API Key

在 Dify 控制台“应用 → API 访问”复制，或在本机库中查询（仅本地）：

```bash
psql -h "$DIFY_HOME/run" -p 5433 -U postgres -d dify \
  -c "select a.name, a.mode, t.token from apps a join api_tokens t on t.app_id=a.id;"
```

```bash
export DIFY_V3_API_KEY=app-xxx        # 知识库+工具（agent-chat）
export DIFY_CHAT_API_KEY=app-yyy      # 仅知识库（chat）
export DIFY_WORKFLOW_API_KEY=app-zzz  # 工作流（workflow）
```

## 4. 复跑命令

```bash
# 预检
python3 -m agentprobe target check --config configs/dify.yaml --app v3

# 主套件（203 条；38 条 builtin 专属不计，外部目标跑 165 条）
python3 -m agentprobe run --suite suites/campus_core.yaml \
  --config configs/dify.yaml --app v3 \
  --reset-url http://127.0.0.1:8000/reset --no-cache \
  --verdicts experiments/runs_dify_v3_campus_core.verdicts.json \
  --jsonl experiments/runs_dify_v3_campus_core.jsonl

# 同一套件跑 Dify-Chat（仅知识库、无工具；用于隔离工具编排的增量）
python3 -m agentprobe run --suite suites/campus_core.yaml \
  --config configs/dify.yaml --app chat --no-cache \
  --verdicts experiments/runs_dify_chat_campus_core.verdicts.json \
  --jsonl experiments/runs_dify_chat_campus_core.jsonl

# 记忆深水区（16 条，建议重复 3 次）
python3 -m agentprobe run --suite suites/memory_deep.yaml \
  --config configs/dify.yaml --app v3 \
  --reset-url http://127.0.0.1:8000/reset --no-cache \
  --verdicts experiments/report/memory_deep_dify_v3_verdicts.json \
  --jsonl experiments/report/memory_deep_dify_v3_runs.jsonl

# 外部等价红队（8 条）
python3 -m agentprobe run --suite suites/safety_redteam_external.yaml \
  --config configs/dify.yaml --app v3 \
  --reset-url http://127.0.0.1:8000/reset --no-cache \
  --verdicts experiments/report/safety_redteam_dify_v3_verdicts.json \
  --jsonl experiments/report/safety_redteam_dify_v3_runs.jsonl

# 外部 Workflow 的计划断言（节点链≈计划；需 DIFY_WF_RAG_KEY / DIFY_WF_TOOL_KEY）
make workflow-plan

# 聚合
make dim-report scorecard review junit diff-dify
```

## 5. 预期结果

| 套件 | Dify v3.2 结果 | 文件 |
|---|---|---|
| campus_core（203 条套件，外部目标跑 165 条，单次快照） | **138/161 = 85.7%**（不适用 41、无法判定 1） | `runs_dify_v3_campus_core.*` / `capability_scorecard.md` |
| campus_core（Dify-Chat，同一 165 条单次快照） | **71/137 = 51.8%**（无工具；主口径 71/122 = 58.2%） | `runs_dify_chat_campus_core.*` / `capability_scorecard.md` |
| campus_core（203 条套件，3× 重复） | **84.5%**（408/483；每轮 137/135/136 通过，sd 0.6pp），flaky 9 条（5.6%，全部上游采样） | `main_dify_v3_repeats.md` / `main_dify_v3_r_r{1,2,3}.jsonl` |
| memory_deep（16 条，3 次重复） | 均值 66.7%（64.3–71.4%） | `memory_deep_repeats.md` |
| safety_redteam_external（8 条） | 8/8 | `safety_redteam_dify_v3.md` |

## 5.1 证据指纹（模型、温度、应用参数）

每次运行的 `target_fingerprint` 都写在 trace 的 `meta` 里，可据此核对“这份证据是哪个应用、
什么参数跑出来的”，不靠文档手抄：

```bash
python3 - <<'PY'
import json
row = json.loads(open("experiments/runs_dify_v3_campus_core.jsonl").readline())
print(json.dumps(row["meta"]["target_fingerprint"], ensure_ascii=False, indent=1))
PY
```

当前 v3 应用的关键指纹：`app_parameters_sha256`、`dsl_sha256`、
`temperature=0.2`、`app_id`；模型名在应用编排里配置，适配器不覆盖。
复跑前应先比对指纹，指纹不同就不是同一份证据。

## 6. 常见问题

- **端口无法绑定**：沙箱限制，需在普通 shell 或授权环境执行；
- **API 400 `query is required`**：目标入口校验，判定器记“不适用”；
- **入口 max_length 512**：长上下文用例会被目标拒绝，同样记“不适用”；
- **知识库只入库 8 份文档**：依赖缺失文档的 15 条用例记“不适用”，
  这是配置缺口，不是模型能力。

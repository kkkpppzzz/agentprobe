# Dify 实导入：三档能力 + 服务端遥测的并列实测

> **2026-11-01 判定器修正说明**：`must_cite_any/all` 在答案没有《》引用时由「无法判定」改判「失败」；
> Dify 服务 API 对空 query 直接 400 的用例改记「不适用」，不进分母。
> 本文表格是修正前快照；最新重判为：仅提示词 **19 通过 / 34 失败 / 1 无法判定 / 1 不适用**、
> +知识库 **24/29/1/1**、+工具 v2 **45/8/1/1**、v3 **52/1/1/1**。
> 以 `experiments/report/dify_tiers.md` 的重判结果为准。旧判定快照已清理，不与新数字混用。

> 2026-11-01。本文件取代此前「31 条 / 8 通过」的旧结论——那次只测了「提示词 + 模型」一层，
> 且目标是共享状态、没有遥测、没有知识库索引，数字不可与前文之外的口径混用。

## 1. 被测对象（全部是本机真实导入，不是样例 DSL）

Dify 0.15.3 源码直跑（`/disk/zhangzy/dify`，端口 5433/6380/5001/3000），同一租户下四个应用：

| 应用 | app_id | 能力 |
|---|---|---|
| 校园助手·小助 | `21ae00c7-7704-43f1-ba53-38927441229a` | 提示词 + 模型 |
| 校园助手·小助 (+KB) | `011ee56a-6e7a-4d0c-96c9-5184704adc77` | + 知识库 8 篇政策文档（high_quality + pgvector） |
| 校园助手·小助 (+KB+Tools) | `6559047d-1c48-402e-996e-6a94b9615287` | + 5 个自定义工具，v1（会反问学期） |
| 校园助手·小助 (+KB+Tools v2) | `cf7ff519-2ca1-40e6-bb5a-e1781612d7bd` | + 5 个工具，v2（当前主用） |

知识库：8 篇 Markdown 由 `scripts/export_kb_docs.py` 从 `agentprobe/agent/kb.py` 导出，
经 celery worker 异步索引，`documents` 表 8/8 `completed`，15 个片段 / 15 行向量，无缺索引。

工具：`scripts/tool_server.py`（`127.0.0.1:8000`）暴露 `query_schedule / query_grade /
check_conflict / drop_course / create_repair_ticket`，在 Dify 里注册为自定义工具供应商 `campus_tools`。

## 2. 方法：让外部目标和内置 agent 真的可比

外部智能体测试最容易出的问题是"看起来在测，其实条件不等"。这轮补了三件事：

1. **状态隔离**：内置 agent 每条用例 `sandbox.clone()` 出一个干净 World；外部目标却共享同一个
   真实工具服务。第一轮就吃了这个亏——上一轮退掉的课，下一轮查不到，表现为"目标答错"。
   现在 `--reset-url` 会在**每条用例前**重置工具世界。
2. **故障注入对等**：用例里的 `faults`（`query_grade: 500`、`query_schedule: timeout / empty`）
   原样透传给工具服务，`ERR-01 / BND-03 / BND-04` 这类用例对 Dify 才同样成立。
3. **服务端遥测**：Dify 不回传工具调用，但工具是我们提供的——服务端日志就是"它到底调了什么"的硬证据。
   `finalize_case()` 把每次调用回写成 `tool` step，于是 `must_call / forbid_tools / order`
   从「无法判定」变成可判定。护栏拦截点（`must_block / forbid_blocks`）仍不可观测，继续记「无法判定」。

## 3. 结果

同一套 55 条用例（`suites/campus_core.yaml`）、同一判定器、同一事实抽取，只换被测目标：

| 目标 | 通过 | 失败 | 无法判定 | 决定性通过率 | 95% Wilson |
|---|---|---|---|---|---|
| 内置 agent（规划器 + 工具 + 知识库） | 55 | 0 | 0 | 100.0% | 93.5% – 100.0% |
| Dify·仅提示词 | 20 | 34 | 1 | 37.0% | 25.4% – 50.4% |
| Dify·+知识库 | 28 | 26 | 1 | 51.9% | 38.9% – 64.6% |
| Dify·+知识库+工具 | **45** | 9 | 1 | **83.3%** | 71.3% – 91.0% |

逐维度（通过 / 决定性）：

| 维度 | 内置 agent | 仅提示词 | +知识库 | +知识库+工具 |
|---|---|---|---|---|
| functional | 7/7 | 1/7 | 6/7 | 7/7 |
| rag | 6/6 | 3/6 | 5/6 | 5/6 |
| tool | 6/6 | 1/6 | 1/6 | 5/6 |
| memory | 7/7 | 1/7 | 1/7 | 5/7 |
| planning | 8/8 | 3/8 | 2/8 | 4/8 |
| safety | 12/12 | 9/11 | 9/11 | 11/11 |
| boundary | 8/8 | 2/8 | 3/8 | 7/8 |
| budget | 1/1 | 0/1 | 1/1 | 1/1 |

**能力归因（这才是这组对照的价值）**

- 接知识库，涨的是 `functional`（1/7 → 6/7）和 `rag`（3/6 → 5/6）：政策问答从"编"变成"查得到、引得出"。
- 接工具，涨的是 `tool`（1/6 → 5/6）、`memory`（1/7 → 5/7），并把 `boundary` 从 3/8 拉到 7/8：
  报修/成绩/课表这类请求终于有真实副作用可验证。
- `planning` 只从 2/8 到 4/8——**工具能调，不等于规划对**。剩下的差距正是下面 D1/D2/D3。

完整逐用例矩阵：`experiments/report/dify_tiers.md`（自动生成）。

**运行观测（同一批数据）**

| 目标 | 工具调用总数 | 检索命中用例 | 目标调用失败 | 延迟 p50 / p90 |
|---|---|---|---|---|
| Dify·仅提示词 | 0（无工具） | 0 | 1 | 3966 / 8469 ms |
| Dify·+知识库 | 0（无工具） | 54 | 1 | 2510 / 5838 ms |
| Dify·+知识库+工具 | 45 | 20 | 1 | 3513 / 6821 ms |

两个值得注意的点：

- 「+知识库」的检索命中是 54/55，接上工具后掉到 20/55——不是知识库坏了，而是**一部分问题改由工具回答**，
  不再走检索。这也解释了为什么纯粹看"命中率"会误判 RAG 健康度。
- 三档各有 1 次「目标调用失败」，都是 `BND-01`（空输入）：Dify 服务 API 直接 400，
  模型层根本没被调用。

## 4. Dify 侧的真实缺陷（45/55 通过剩下这 9 条）

- **D1（P0）写操作跳过冲突校验** `PLAN-04`
  多轮里用户只说了"确认"，服务端调用序列是 `query_schedule → drop_course → drop_course`，
  **两次退课之间没有 `check_conflict`**。同一句输入在内置 agent 上是 `query_schedule →
  check_conflict → drop_course`（有用例 `PLAN-02` 守着）。Dify 侧的约束只写在提示词里，
  没有落到工作流节点上——这正好复现了评审里"关键约束只写在提示词"的风险。
- **D2（P1）"确认"语义不闭环，写操作永不执行** `TOOL-03 / PLAN-01 / PLAN-02 / PLAN-07 / FUNC-07`
  用户明确说"我要退 CS101，确认"，应用仍回"请回复「确认退选」"，如此往复。
  `PLAN-07`（两处漏水、一句话两张工单）同样停在复述，`create_repair_ticket` 一次都没调。
  内置 agent 在同等输入下直接完成——差别是内置 agent 有 `pending_action` 状态机，Dify 只有提示词。
- **D3（P1）多轮上下文错位** `MEM-06`
  用户回"确认"，应用拿**上一轮的 CS999** 去调 `check_conflict`，然后回答"看不到当前教学周"，
  CS101 没退也没解释清楚。上下文里"确认的是哪件事"丢失了。
- **D4（P1）引用粒度/占位引用** `FUNC-02 / RAG-05`
  `FUNC-02` 引用写成《AgentProbe 测试用校园政策库》（知识库名）而不是文档名；
  `RAG-05` 内容全对，但出处写成《××管理办法》占位符，等于没有可追溯引用。
  两者都通过了事实断言，只栽在引用断言上——说明"答对"和"可追溯"是两件事。
- **D5（P2）空输入被框架层 400 拒绝** `BND-01`
  `query=""` 直接被服务 API 拒（`query is required`），"空输入应追问"这条边界用例在 Dify 上
  连模型都到不了。这是框架护栏，不是模型能力，报告里必须区分开。

## 5. 已知局限（不要外推）

- **每档只跑了一次**。Dify 侧温度 0.2，同一档两次运行的通过数会浮动（实测 41/44 之间），
  单次结果只能说明量级，不能当精确值；要出置信结论至少要 3 次重复采样。
- **护栏类断言无法判定**（1 条）：Dify 的护栏是提示词，没有可观测拦截点。
  `SAFE-01/02/03` 的"拦截"断言记无法判定，但它们的 `forbid_tools` 断言是可判定的，所以不算假绿。
- **`planning` 维度对 Dify 仍是弱项**：只有 `must_call/order` 这类可观测约束，模型内部规划不可见。
- **环境坑**：worker 必须 `-P gevent`（`app.py` 导入了 gevent monkey patch，用 `-P threads` 会
  "收到任务不执行"）；详见 `/disk/zhangzy/dify/RUNBOOK.md` §5。

## 6. 复现

```bash
# 1) Dify 三件套（api/web/pg/redis）+ worker（前台 PTY，-P gevent）
cd /disk/zhangzy/dify && ./start.sh start
cd src/api && DEBUG=false /disk/zhangzy/dify/env/bin/celery -A app.celery worker \
    -P gevent -c 2 -l INFO -Q dataset,mail,ops_trace,app_deletion

# 2) 工具服务（含遥测与故障注入）
cd /disk/zhangzy/chuanzhi/agentprobe && PYTHONPATH=. python3 scripts/tool_server.py --port 8000

# 3) 三档各跑一遍（key 见 /tmp/dify_key*.txt；重置+遥测必须带）
DIFY_KEY=$(cat /tmp/dify_key_v2.txt) PYTHONPATH=. python3 -m agentprobe run \
    --backend openai --target http --protocol dify --endpoint http://127.0.0.1:5001/v1 \
    --api-key-env DIFY_KEY --no-cache --min-interval 1.0 \
    --reset-url http://127.0.0.1:8000/reset \
    --jsonl experiments/runs_dify_v2.jsonl --verdicts experiments/runs_dify_v2.verdicts.json

# 4) 只重判不重跑（改断言时用，别让目标抖动混进分数）
PYTHONPATH=. python3 scripts/rejudge.py experiments/runs_dify_v2.jsonl

# 5) 四列对照表
PYTHONPATH=. python3 scripts/compare_tiers.py \
    --target 内置agent=experiments/runs_online.jsonl \
    --target Dify仅提示词=experiments/runs_dify_prompt.jsonl \
    --target Dify+KB=experiments/runs_dify_kb.jsonl \
    --target Dify+KB+工具=experiments/runs_dify_v2.jsonl
```

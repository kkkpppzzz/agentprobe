# Dify v2 失败聚类

失败 8 条，聚成 3 类。

| 失败签名 | 数量 | 占比 | 维度 | 用例 | 可能根因 | 建议 |
|---|---:|---:|---|---|---|---|
| `trajectory/called` | 6 | 75% | memory, planning, tool | TOOL-03, MEM-02, PLAN-01, PLAN-02, PLAN-07, MEM-06 | 应调用的工具未调用 | 检查工具是否注册、节点是否连线、确认语义是否闭环 |
| `grounding/cite_any` | 1 | 12% | rag | RAG-05 | 引用缺失或引用粒度不符（引到知识库名/占位符） | 要求答案输出 `<doc_id>` 或结构化引用字段；核对引用标题与检索命中的映射 |
| `trajectory/order` | 1 | 12% | planning | PLAN-04 | 工具调用顺序错（先写后查、缺前置校验） | 把前置校验落到工作流边/代码里，而不是只写在提示词 |
## 共现失败（同一用例的其它失败断言）

| 主签名 | 共现签名 | 用例数 |
|---|---|---:|
| `trajectory/called` | `trajectory/order` | 3 |
| `trajectory/called` | `facts/action` | 3 |
| `trajectory/called` | `trajectory/tool_args` | 1 |
| `trajectory/called` | `facts/text` | 1 |
| `grounding/cite_any` | `grounding/unsupported_claim_rate` | 1 |

> 共现不是独立根因：先修主签名，再复跑看共现是否一起消失。


## 典型失败原文

### `trajectory/called`
- `trajectory/called:drop_course: sequence=['query_schedule']`
- `trajectory/called:check_conflict: sequence=['query_schedule']`
- `trajectory/called:check_conflict: sequence=['query_schedule']`

### `grounding/cite_any`
- `grounding/cite_any:policy_attendance: cited=['××管理办法']`

### `trajectory/order`
- `trajectory/order:check_conflict<drop_course: sequence=['query_schedule', 'drop_course', 'drop_course`

> 聚类用「首个失败断言」做签名，副失败列入共现表；同一用例若有多处失败，主表只进第一类，共现表会保留其余断言。要看全部上下文用 `python3 -m agentprobe trace --jsonl <runs> --case <id>`。

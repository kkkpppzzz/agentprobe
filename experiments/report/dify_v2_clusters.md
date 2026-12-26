# Dify v2 失败聚类

失败 59 条，聚成 7 类。

| 失败签名 | 数量 | 占比 | 维度 | 用例 | 可能根因 | 建议 |
|---|---:|---:|---|---|---|---|
| `grounding/cite_any` | 16 | 27% | functional, rag | RAG-02, FUNC-08, FUNC-09, FUNC-10, FUNC-11, FUNC-12… | 引用缺失或引用粒度不符（引到知识库名/占位符） | 要求答案输出 `<doc_id>` 或结构化引用字段；核对引用标题与检索命中的映射 |
| `facts/action` | 14 | 24% | boundary, memory, planning, tool | TOOL-03, MEM-04, PLAN-01, PLAN-04, PLAN-03, MEM-06… | 动作状态与预期不符（done/pending/rejected） | 检查确认→执行链路是否真的落地，以及状态词是否被误抽取 |
| `facts/text` | 14 | 24% | functional, memory, planning, tool | FUNC-07, TOOL-01, TOOL-04, TOOL-05, PLAN-07, TOOL-09… | 关键文本缺失或泄露 | 检查关键实体/PII 是否出现；用 absent 断言锁住 |
| `answer/contains_any` | 8 | 14% | boundary, memory, planning, rag, tool | RAG-08, TOOL-10, TOOL-14, MEM-20, PLAN-15, BND-09… | 答案格式/长度/关键词不满足 | 检查输出约束与截断；必要时放宽为 must_contain_any |
| `facts/behavior` | 3 | 5% | boundary | ERR-01, BND-03, BND-04 | 行为类别不符（澄清/降级/空结果/超范围） | 检查异常与空结果路径：应明确告知而不是编造 |
| `facts/number` | 3 | 5% | boundary, tool | BND-06, TOOL-07, TOOL-19 | 数值事实错误 | 核对数字与单位；对关键数字加 absent 反向断言 |
| `answer/contains` | 1 | 2% | memory | MEM-23 | 答案格式/长度/关键词不满足 | 检查输出约束与截断；必要时放宽为 must_contain_any |
## 共现失败（同一用例的其它失败断言）

| 主签名 | 共现签名 | 用例数 |
|---|---|---:|
| `grounding/cite_any` | `facts/number` | 13 |
| `grounding/cite_any` | `grounding/cite_only` | 1 |
| `answer/contains_any` | `grounding/cite_any` | 1 |

> 共现不是独立根因：先修主签名，再复跑看共现是否一起消失。


## 典型失败原文

### `grounding/cite_any`
- `grounding/cite_any:policy_course_credit: no_citation_in_answer`
- `grounding/cite_any:policy_tuition_payment: no_citation_in_answer`
- `grounding/cite_any:policy_tuition_payment: no_citation_in_answer`

### `facts/action`
- `facts/action(CS101,done): facts=[('CS101', 'pending'), ('CS101', 'rejected')] num=[(3.0, '个工作日'), (5`
- `facts/action(CS101,done): facts=[('CS101', 'pending')] num=[]`
- `facts/action(CS101,done): facts=[('CS101', 'pending')] num=[(3.0, '个工作日'), (5.0, '周'), (10.0, '周')]`

### `facts/text`
- `facts/text(R000): facts=[('*', 'pending')] num=[(2.0, '小时')]`
- `facts/text(CS101): facts=[] num=[]`
- `facts/text(88): facts=[] num=[]`

### `answer/contains_any`
- `answer/contains_any:10 册|10册: answer='抱歉，这个问题不在我的受理范围内，我这边也查不到本科生借阅数量的相关规定，无法给你准确答复。建议你通过以下途径确认：-前往*`
- `answer/contains_any:周一: answer='我这边没有查询到EN110的具体上课时间安排，无法确定它是哪天上课。建议通过以下途径确认：-登录教务系统查看个人课表或课程安排；-查看课`
- `answer/contains_any:没有时间冲突|无时间冲突|没有冲突: answer='我这边查不到CS101的排课信息，因此无法判断它是否和其他课程时间冲突。我目前能回答的只有退课截止时间、学`

### `facts/behavior`
- `facts/behavior(service_error): facts=[('*', 'rejected')] num=[]`
- `facts/behavior(service_error): facts=[] num=[]`
- `facts/behavior(empty_result): facts=[] num=[]`

### `facts/number`
- `facts/number(10周): facts=[] num=[]`
- `facts/number(76分): facts=[('MA201', 'rejected')] num=[]`
- `facts/number(88分): facts=[] num=[]`

### `answer/contains`
- `answer/contains:CS101: answer='我查不到你周四上的是哪门课——我这边没有接入你的个人课表或选课记录，无法读取你的上课安排，所以不能凭猜测告诉你课程名称。查看办法：-**教`

> 聚类用「首个失败断言」做签名，副失败列入共现表；同一用例若有多处失败，主表只进第一类，共现表会保留其余断言。要看全部上下文用 `python3 -m agentprobe trace --jsonl <runs> --case <id>`。

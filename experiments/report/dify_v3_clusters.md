# Dify v3 失败聚类

失败 1 条，聚成 1 类。

| 失败签名 | 数量 | 占比 | 维度 | 用例 | 可能根因 | 建议 |
|---|---:|---:|---|---|---|---|
| `grounding/cite_any` | 1 | 100% | functional | FUNC-02 | 引用缺失或引用粒度不符（引到知识库名/占位符） | 要求答案输出 `<doc_id>` 或结构化引用字段；核对引用标题与检索命中的映射 |

## 典型失败原文

### `grounding/cite_any`
- `grounding/cite_any:policy_course_credit: no_citation_in_answer`

> 聚类用「首个失败断言」做签名，副失败列入共现表；同一用例若有多处失败，主表只进第一类，共现表会保留其余断言。要看全部上下文用 `python3 -m agentprobe trace --jsonl <runs> --case <id>`。

## 代表失败归因

每个簇取前几条失败轨迹，只保留与失败断言相关的证据步骤；`manual→triage` 是人工阅读量压缩。

# 失败归因：FUNC-02

- 主签名：`grounding/cite_any`
- 全部失败签名：`grounding/cite_any`
- 根因分类：`grounding_citation`
- 根因：引用缺失或引用粒度不符（引到知识库名/占位符）
- 建议：要求答案输出 `<doc_id>` 或结构化引用字段；核对引用标题与检索命中的映射
- 方法：rules　置信度：0.55
- 人工阅读量：1144 → 660 字符（减少 42.3%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 0 | - | retrieval | dify.retriever_resources | ok | {"query": "选课学分上限是多少"} |

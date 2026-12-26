# 失败归因：MEM-D-13

- 主签名：`trajectory/tool_count`
- 全部失败签名：`trajectory/tool_count`, `facts/text`, `facts/absent`
- 根因分类：`wrong_tool_args`（规则归因 `redundant_calls`，与 LLM 不一致，建议人工复核）
- 根因：第二轮查询仍使用 user_id=u_1001 而非 u_1003，导致返回 88/76 而非预期的 95，并因逐课程重复查询使 query_grade 调用数为 6。
- 建议：第二轮回调 query_grade 时使用当前用户 u_1003，并按工具契约查询该用户成绩，避免沿用上一轮 user_id 和逐课程重复查询。
- 方法：llm+rules　置信度：0.90
- 人工阅读量：2850 → 1556 字符（减少 45.4%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 3 | 0 | tool | query_grade | ok | {"user_id": "u_1001", "course_id": "CS101"} |
| 4 | 0 | tool | query_grade | ok | {"user_id": "u_1001", "course_id": "MA201"} |
| 5 | 0 | tool | query_grade | error | err=no_record: u_1001 无 EN110 成绩 {"user_id": "u_1001", "course_id": "EN110"} |
| 7 | 1 | tool | query_grade | ok | {"user_id": "u_1001", "course_id": "CS101"} |
| 8 | 1 | tool | query_grade | ok | {"user_id": "u_1001", "course_id": "MA201"} |
| 9 | 1 | tool | query_grade | error | err=no_record: u_1001 无 EN110 成绩 {"user_id": "u_1001", "course_id": "EN110"} |

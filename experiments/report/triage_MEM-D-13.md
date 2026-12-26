# 失败归因：MEM-D-13

- 主签名：`trajectory/tool_count`
- 全部失败签名：`trajectory/tool_count`, `facts/text`, `facts/absent`
- 根因分类：`identity_binding`
- 根因：`query_schedule` 用 `u_1001` 查询，而该轮请求用户是 `u_1003`：user_id 被写死或沿用上一轮身份
- 建议：user_id 由平台系统变量注入并在服务端校验；上游会话按 (user, conversation) 隔离，禁止模型自填身份
- 方法：rules　置信度：0.55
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

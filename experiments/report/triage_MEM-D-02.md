# 失败归因：MEM-D-02

- 主签名：`trajectory/tool_count`
- 全部失败签名：`trajectory/tool_count`, `facts/action`, `facts/absent`
- 根因分类：`repeat_write`
- 根因：同一写操作被重复执行（确认状态机未清空）
- 建议：给写操作加幂等键；确认执行后原子清空 pending，重复确认直接拒绝
- 方法：rules　置信度：0.55
- 人工阅读量：2624 → 841 字符（减少 67.9%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 6 | 1 | tool | drop_course | ok | {"user_id": "u_1001", "course_id": "MA201", "confirm": true} |
| 8 | 2 | tool | drop_course | ok | {"user_id": "u_1001", "course_id": "CS101", "confirm": true} |
| 7 | 2 | tool | check_conflict | ok | {"user_id": "u_1001", "course_id": "CS101"} |

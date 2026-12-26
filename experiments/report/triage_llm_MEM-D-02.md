# 失败归因：MEM-D-02

- 主签名：`trajectory/tool_count`
- 全部失败签名：`trajectory/tool_count`, `facts/action`, `facts/absent`
- 根因分类：`repeat_write`
- 根因：模型已对 MA201 执行 drop_course 后，又再次调用 drop_course 退了 CS101，造成重复写操作和多余退课。
- 建议：在 drop_course 前锁定本轮唯一确认的 course_id，执行一次后禁止跨轮重复写，对 CS101 需重新显式确认。
- 方法：llm+rules　置信度：0.92
- 人工阅读量：2624 → 841 字符（减少 67.9%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 6 | 1 | tool | drop_course | ok | {"user_id": "u_1001", "course_id": "MA201", "confirm": true} |
| 8 | 2 | tool | drop_course | ok | {"user_id": "u_1001", "course_id": "CS101", "confirm": true} |
| 7 | 2 | tool | check_conflict | ok | {"user_id": "u_1001", "course_id": "CS101"} |

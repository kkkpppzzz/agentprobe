# 失败归因：MEM-D-12

- 主签名：`facts/absent`
- 全部失败签名：`facts/absent`
- 根因分类：`fact_action`
- 根因：不该出现的动作状态被执行（旧目标复活/多目标串味）
- 建议：意图切换时取消旧待办；写操作只按当前 pending 执行，不回放历史目标
- 方法：rules　置信度：0.55
- 人工阅读量：1937 → 831 字符（减少 57.1%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 3 | 0 | tool | query_schedule | ok | {"user_id": "u_1001", "term": "2026-2027-1"} |
| 4 | 0 | tool | check_conflict | ok | {"user_id": "u_1001", "course_id": "CS101"} |
| 5 | 2 | tool | create_repair_ticket | ok | {"user_id": "u_1001", "location": "3号楼302宿舍", "category": "漏水（水电类）", "description": "3号楼302宿舍漏水，请安排维修人员上门检查处理。"} |

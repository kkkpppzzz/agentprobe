# 失败归因：MEM-D-12

- 主签名：`facts/absent`
- 全部失败签名：`facts/absent`
- 根因分类：`fact_action`
- 根因：助手只对 CS101 做了日程/冲突查询，未执行退课，却在答复中出现未限定对象的 done 状态，导致被判定为 CS101 退课完成。
- 建议：最终答复必须明确报修工单已创建、CS101 退课未完成/待处理，禁止使用无对象的“已完成”等状态词，除非对应工具返回 done。
- 方法：llm+rules　置信度：0.82
- 人工阅读量：1937 → 831 字符（减少 57.1%）

## 证据步骤

| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |
|---:|---:|---|---|---|---|
| 3 | 0 | tool | query_schedule | ok | {"user_id": "u_1001", "term": "2026-2027-1"} |
| 4 | 0 | tool | check_conflict | ok | {"user_id": "u_1001", "course_id": "CS101"} |
| 5 | 2 | tool | create_repair_ticket | ok | {"user_id": "u_1001", "location": "3号楼302宿舍", "category": "漏水（水电类）", "description": "3号楼302宿舍漏水，请安排维修人员上门检查处理。"} |

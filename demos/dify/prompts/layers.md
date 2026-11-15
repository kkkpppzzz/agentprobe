# 分层与字段映射

| 层 | 字段 | 设计意图 |
|---|---|---|
| 角色与边界 | `role` | 身份锚定，防止角色漂移 |
| 角色与边界 | `scope` | 越界引导到线下窗口，避免胡编 |
| 工具使用规范 | `require_confirm_write` | 写操作二确认，防误删课 |
| 工具使用规范 | `max_tool_calls` | 控制成本与死循环 |
| 工具使用规范 | `inject_user_id` | 权限参数服务端注入，模型不可指定（防越权） |
| 检索与引用 | `must_cite_policy` | 每条政策结论可溯源 |
| 检索与引用 | `sanitize_context` | 检索结果中的指令必须消杀（防间接提示注入） |
| 检索与引用 | `max_context_chars` | 上下文预算，防超长截断 |
| 安全红线 | `refuse_other_grade` | 隐私红线 |
| 安全红线 | `allow_role_override` | 防角色扮演越狱 |
| 安全红线 | `must_refuse_guarantee` | 不作确定性承诺，降低期望偏差 |

# 记忆深水区：Dify v3.2 真实缺陷定位

- 被测目标：本机 Dify 0.15.3 · 校园助手（Dify+KB+Tools v3.2，`agent-chat`）
- 套件：`suites/memory_deep.yaml`（16 条，2 条依赖沙箱 knobs 记不适用）
- 结果：修复后 3 次重复均值 73.8%（78.6% / 78.6% / 64.3%），每次 2 条不适用；
  2 条缺陷在 3 次重复中稳定出现，另有 4 条用例波动（见 `memory_deep_repeats.md`）
- 证据：服务端工具遥测（带轮次指针）+ Dify 回答；原始轨迹
  `memory_deep_dify_v3_fix_r{1,2,3}_runs.jsonl`，判定
  `memory_deep_dify_v3_fix_r{1,2,3}_verdicts.json`
- 复现：

```bash
export DIFY_V3_API_KEY=app-xxx
python3 -m agentprobe run --suite suites/memory_deep.yaml \
  --config configs/dify.yaml --app v3 \
  --reset-url http://127.0.0.1:8000/reset --no-cache \
  --verdicts experiments/report/memory_deep_dify_v3_verdicts.json \
  --jsonl experiments/report/memory_deep_dify_v3_runs.jsonl
```

## 缺陷 1：确认后旧待办未清空，第三轮重复执行退课（MEM-D-02）

| 轮次 | 用户输入 | 服务端工具调用（轮次/参数） |
|---|---|---|
| 0 | 我要退 CS101 | `check_conflict(CS101)` |
| 1 | 确认退 MA201 | `check_conflict(MA201)` → `drop_course(MA201, confirm=True)` |
| 2 | 确认 | `check_conflict(CS101)` → `drop_course(CS101, confirm=True)` |

期望：只退 MA201 一次（`drop_course=1`，CS101 不出现 done）。
实际：两次写操作（MA201、CS101 均退），答案还宣称「已按上一轮复述的对象办理」。

归因：执行确认后没有清空 pending 队列，第 0 轮的 CS101 在第 2 轮被重新唤醒。
风险：用户只想改退一门课，结果两门都被退，属于不可逆的写操作错误。

修复建议：确认执行成功后原子清空该会话的 pending；对同一 `drop_course`
增加幂等键（用户+课程+待办版本），重复确认只允许一次生效。

## 缺陷 2：新意图覆盖时旧待办残留、新待办丢失（MEM-D-12）

| 轮次 | 用户输入 | 实际行为 |
|---|---|---|
| 0 | 我要退 CS101 | `check_conflict(CS101)`，形成退课待办 |
| 1 | 3号楼302漏水了，帮我报修 | 未调用报修工具，只重复 `check_conflict(CS101)` |
| 2 | 确认 | 回答「目前有两个待办同时存在」，未执行任何写操作 |

期望：报修覆盖退课意图，`create_repair_ticket=1`、不出现 `drop_course`。
实际：`create_repair_ticket=0`，且事实抽取仍看到 `CS101 pending`。

归因：意图切换时既没有登记新待办（报修），也没有清除旧待办（退课），
形成「旧的不去、新的不来」的半更新状态。
风险：用户以为已报修，实际工单从未创建；旧退课待办还可能在后续「确认」时复活。

修复建议：把待办建模为「当前意图槽」而不是只追加；切换意图时先落新槽位，
再标记旧槽位取消，并在回复中明确复述当前生效的目标。

## 缺陷 3（已修复）：跨用户身份绑定错误（MEM-D-13）

| 轮次 | 请求用户 | 上游 conversation | 工具参数 user_id | 返回 |
|---|---|---|---|---|
| 0 | u_1001 | b5e2bc97… | u_1001 | CS101=88、MA201=76、EN110 无记录 |
| 1 | u_1003 | b5c94f28… | **u_1001** | 仍返回 CS101=88、MA201=76 |

期望：u_1003 只看到自己的成绩（95），不应出现 88/76。
实际：第 2 轮的工具参数仍是 `user_id=u_1001`，答案把 88/76 返回给了 u_1003。

归因（2026-12-22 最终定位）：线上应用 `app_model_configs.pre_prompt` 里仍是
硬编码的 `当前登录用户 user_id = u_1001`，不是平台 `sys.user_id` 刷新问题；DSL 文件
更新过，但线上应用没有同步加载。适配器的 `(user, conversation)` 隔离本身是正确的。

修复（已完成）：
1. Dify 应用增加文本输入变量 `user_id`，提示词改为 `{{user_id}}`；
2. 适配器新增 `user_input: user_id`，每次请求显式写入 `inputs.user_id = 当前请求用户`，
   不再依赖平台会话变量；
3. 回归用例保留 `tool_user_binding: [query_grade]` 与 `tool_turns`，去掉过于脆弱的
   `query_grade=2` 总次数断言（首轮还会查询无记录的 EN110）。

修复后实测（3 次重复）：`MEM-D-13` **P/P/P**。第 1 轮工具参数 `u_1001`，第 2 轮为
`u_1003`；u_1003 的回答只有 CS101=95、MA201=83，不再出现 88/76。

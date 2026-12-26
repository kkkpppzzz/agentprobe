# AgentProbe 测试报告

- 生成时间：2026-12-22 19:09
- 后端：dify-v3
- 用例集：memory_deep.yaml

## 1. 回归结果

| 指标 | 值 |
|---|---|
| 用例总数 | 16 |
| 通过 / 失败 / 无法判定 / 不适用 | 11 / 3 / 0 / 2 |
| 通过率（仅计决定性用例） | 78.6% |
| 通过率 95% Wilson 区间 | [52.4%, 92.4%] |
| 判定覆盖率 | 100.0% |

### 分维度

| 维度 | 用例数 | 通过 | 通过率 |
|---|---|---|---|
| 多轮记忆 | 16 | 11 | 79% |

### 失败明细

| 用例 | 首个失败断言 |
|---|---|
| MEM-D-10 | `answer/contains_any:没有待确认|没有待办|没有正在等待确认|没有对应的待办|没有对应的待办事项|无待确认: answer='你回复的「确认」我收到了，不过当前*` |
| MEM-D-12 | `trajectory/tool_count:create_repair_ticket=1: actual=0, sequence=['query_schedule', 'check` |
| MEM-D-16 | `answer/contains_any:没有待确认|没有待办|没有正在等待确认|没有对应的待办|没有对应的待办事项|无待确认|暂不报修|不报修|已取消: answer='您这条「确` |

### 不适用（目标框架层拒绝，模型未执行）

| 用例 | 拦截原因 |
|---|---|
| MEM-D-04 | `target/precondition_blocked: target_capability_missing: knobs` |
| MEM-D-09 | `target/precondition_blocked: target_capability_missing: knobs` |

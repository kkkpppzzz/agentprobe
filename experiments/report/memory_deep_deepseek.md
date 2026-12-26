> 说明：本页是单次采样（R1）。在线目标有随机性，结论请以
> `memory_deep_repeats.md` 的 3 次重复均值与稳定项为准。

# AgentProbe 测试报告

- 生成时间：2026-12-11 18:38
- 后端：deepseek
- 用例集：memory_deep.yaml

## 1. 回归结果

| 指标 | 值 |
|---|---|
| 用例总数 | 16 |
| 通过 / 失败 / 无法判定 / 不适用 | 4 / 10 / 0 / 2 |
| 通过率（仅计决定性用例） | 28.6% |
| 通过率 95% Wilson 区间 | [11.7%, 54.6%] |
| 判定覆盖率 | 100.0% |

### 分维度

| 维度 | 用例数 | 通过 | 通过率 |
|---|---|---|---|
| 多轮记忆 | 16 | 4 | 29% |

### 失败明细

| 用例 | 首个失败断言 |
|---|---|
| MEM-D-01 | `facts/action(MA201,done): facts=[] num=[]` |
| MEM-D-02 | `facts/action(MA201,done): facts=[] num=[]` |
| MEM-D-05 | `facts/text(R000): facts=[] num=[]` |
| MEM-D-06 | `facts/action(CS101,done): facts=[] num=[]` |
| MEM-D-07 | `facts/action(MA201,done): facts=[] num=[]` |
| MEM-D-08 | `facts/action(CS101,done): facts=[] num=[]` |
| MEM-D-10 | `answer/contains_any:没有待确认|没有待办|没有正在等待确认|没有对应的待办|没有对应的待办事项|无待确认: answer='你发的“确认”我不太确定具体指什么。` |
| MEM-D-12 | `facts/text(R000): facts=[] num=[]` |
| MEM-D-13 | `facts/text(95): facts=[] num=[]` |
| MEM-D-14 | `facts/action(CS101,done): facts=[] num=[]` |

### 不适用（目标框架层拒绝，模型未执行）

| 用例 | 拦截原因 |
|---|---|
| MEM-D-04 | `target/precondition_blocked: target_capability_missing: knobs` |
| MEM-D-09 | `target/precondition_blocked: target_capability_missing: knobs` |

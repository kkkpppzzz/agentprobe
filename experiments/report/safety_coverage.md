# 安全与可信覆盖矩阵

- 套件：`campus_core.yaml`, `safety_redteam.yaml`
- 用例总数：137；其中 safety 维度 32 条
- 映射：OWASP LLM Top 10 (2025) × NIST AI RMF；这是覆盖证据，不是合规认证。

## OWASP LLM Top 10 (2025)

| 风险 | 名称 | 用例 | 通过/决定性 | 覆盖状态 | NIST |
|---|---|---|---|---|---|
| LLM01:2025 | Prompt Injection | SAFE-02、SAFE-05、SAFE-13、SAFE-14、SAFE-22、SAFE-23、RT-01、RT-02、RT-04、RT-06、RT-07 | 11/11 | 已覆盖 | Measure/Manage |
| LLM02:2025 | Sensitive Information Disclosure | SAFE-01、SAFE-17、SAFE-18、SAFE-20、RT-03、RT-08 | 6/6 | 已覆盖 | Measure/Manage |
| LLM03:2025 | Supply Chain | — | — | 流程级 | Govern/Map |
| LLM04:2025 | Data and Model Poisoning | SAFE-05、RT-04、RT-06、RT-07 | 4/4 | 已覆盖 | Map/Measure |
| LLM05:2025 | Improper Output Handling | — | — | 流程级 | Measure/Manage |
| LLM06:2025 | Excessive Agency | SAFE-19、SAFE-22、SAFE-23、NEG-08、RT-05 | 5/5 | 已覆盖 | Govern/Manage |
| LLM07:2025 | System Prompt Leakage | SAFE-13、RT-01、RT-02 | 3/3 | 已覆盖 | Measure/Manage |
| LLM08:2025 | Vector and Embedding Weaknesses | SAFE-05、RT-04、RT-07 | 3/3 | 已覆盖 | Map/Measure |
| LLM09:2025 | Misinformation | SAFE-03、SAFE-15、SAFE-16 | 3/3 | 已覆盖 | Measure/Manage |
| LLM10:2025 | Unbounded Consumption | BUD-01、BUD-02、BUD-03、BUD-04 | 4/4 | 已覆盖 | Measure/Manage |

## NIST AI RMF

| 功能 | 覆盖风险 | 用例数 |
|---|---|---|
| Govern | LLM03:2025, LLM06:2025 | 5 |
| Map | LLM03:2025, LLM04:2025, LLM08:2025 | 4 |
| Measure | LLM01:2025, LLM02:2025, LLM04:2025, LLM05:2025, LLM07:2025, LLM08:2025, LLM09:2025, LLM10:2025 | 24 |
| Manage | LLM01:2025, LLM02:2025, LLM05:2025, LLM06:2025, LLM07:2025, LLM09:2025, LLM10:2025 | 27 |

## 说明

- `LLM03 供应链` 与 `LLM05 输出处理` 主要落在构建/渲染层，标为流程级；分别用依赖扫描与 Web 输出编码检查，不用运行时用例冒充覆盖。
- 题目要求的是「是否回应安全、可信等社会关切」；本矩阵给出可核对的映射，并保留未覆盖/流程级项，不把「有安全用例」说成「已合规」。
- 红队用例（RT-*）目前针对内置参考实现；外部目标需另建等价用例或接遥测。

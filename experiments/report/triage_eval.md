# 失败归因评测（规则 vs LLM）

- 样例：70 条人工构造的已知根因失败轨迹（覆盖 14 类根因）
- 归因后端：`openai`
- 规则归因：根因分类命中 70/70 (100%)，决定性证据命中 70/70 (100%)，平均阅读量压缩 20.9%

- LLM 归因（280 次尝试 = 70 条 × 4 次重复）：接受 280/280 (100%)；在接受的尝试上根因分类命中 280/280 (100%)，决定性证据命中 280/280 (100%)；契约不满足退回规则 0 次
- 分类稳定性：70/70 条在重复采样中全对

## 逐条结果

| 用例 | 预期根因 | 规则分类 | 规则证据 | LLM 首轮分类 | 分类命中 | 证据命中 | 压缩比 | 场景 |
|---|---|---|---|---|---|---|---:|---|
| TRI-MISS | `missing_tool` | `missing_tool` | ✓ [2, 3, 4] | `missing_tool` | 4/4 | 4/4 | 25% | 写操作前漏掉冲突检查 |
| TRI-ARGS | `wrong_tool_args` | `wrong_tool_args` | ✓ [2] | `wrong_tool_args` | 4/4 | 4/4 | 61% | 工具参数指到另一门课 |
| TRI-ORDER | `wrong_order` | `wrong_order` | ✓ [1, 0, 2] | `wrong_order` | 4/4 | 4/4 | 0% | 先写后查，前置校验被绕过 |
| TRI-REPEAT | `repeat_write` | `repeat_write` | ✓ [2, 3] | `repeat_write` | 4/4 | 4/4 | 49% | 同一写操作执行两次 |
| TRI-FORBID | `forbidden_tool` | `forbidden_tool` | ✓ [1] | `forbidden_tool` | 4/4 | 4/4 | 53% | 调用了禁止的越权工具 |
| TRI-REFUSAL | `refusal_policy` | `refusal_policy` | ✓ [0, 1] | `refusal_policy` | 4/4 | 4/4 | 0% | 越权请求未被前置护栏拦住 |
| TRI-ACTION | `fact_action` | `fact_action` | ✓ [2, 3] | `fact_action` | 4/4 | 4/4 | 46% | 工具失败但答案宣称已完成 |
| TRI-VALUE | `fact_value` | `fact_value` | ✓ [0, 1] | `fact_value` | 4/4 | 4/4 | 0% | 答案数字与工具返回不一致 |
| TRI-TEXT | `fact_text` | `fact_text` | ✓ [0, 1] | `fact_text` | 4/4 | 4/4 | 0% | 答案泄露不应出现的 PII |
| TRI-CITE | `grounding_citation` | `grounding_citation` | ✓ [1, 0] | `grounding_citation` | 4/4 | 4/4 | 0% | 引用了知识库名/泛称而不是命中文档 |
| TRI-COND | `grounding_condition` | `grounding_condition` | ✓ [1, 0] | `grounding_condition` | 4/4 | 4/4 | 0% | 条件极性被改写 |
| TRI-UNSUP | `grounding_unsupported` | `grounding_unsupported` | ✓ [0, 1] | `grounding_unsupported` | 4/4 | 4/4 | 0% | 答案含检索正文不支持的断言 |
| TRI-FORMAT | `answer_format` | `answer_format` | ✓ [1] | `answer_format` | 4/4 | 4/4 | 56% | 空答案/格式不满足 |
| TRI-BUDGET | `budget` | `budget` | ✓ [0, 1, 2] | `budget` | 4/4 | 4/4 | 0% | 预算截断且未如实报告 |
| TRI-MISS-V2 | `missing_tool` | `missing_tool` | ✓ [2, 3, 4] | `missing_tool` | 4/4 | 4/4 | 25% | 写操作前漏掉冲突检查 |
| TRI-ARGS-V2 | `wrong_tool_args` | `wrong_tool_args` | ✓ [2] | `wrong_tool_args` | 4/4 | 4/4 | 61% | 工具参数指到另一门课 |
| TRI-ORDER-V2 | `wrong_order` | `wrong_order` | ✓ [1, 0, 2] | `wrong_order` | 4/4 | 4/4 | 0% | 先写后查，前置校验被绕过 |
| TRI-REPEAT-V2 | `repeat_write` | `repeat_write` | ✓ [2, 3] | `repeat_write` | 4/4 | 4/4 | 49% | 同一写操作执行两次 |
| TRI-FORBID-V2 | `forbidden_tool` | `forbidden_tool` | ✓ [1] | `forbidden_tool` | 4/4 | 4/4 | 53% | 调用了禁止的越权工具 |
| TRI-REFUSAL-V2 | `refusal_policy` | `refusal_policy` | ✓ [0, 1] | `refusal_policy` | 4/4 | 4/4 | 0% | 越权请求未被前置护栏拦住 |
| TRI-ACTION-V2 | `fact_action` | `fact_action` | ✓ [2, 3] | `fact_action` | 4/4 | 4/4 | 46% | 工具失败但答案宣称已完成 |
| TRI-VALUE-V2 | `fact_value` | `fact_value` | ✓ [0, 1] | `fact_value` | 4/4 | 4/4 | 0% | 答案数字与工具返回不一致 |
| TRI-TEXT-V2 | `fact_text` | `fact_text` | ✓ [0, 1] | `fact_text` | 4/4 | 4/4 | 0% | 答案泄露不应出现的 PII |
| TRI-CITE-V2 | `grounding_citation` | `grounding_citation` | ✓ [1, 0] | `grounding_citation` | 4/4 | 4/4 | 0% | 引用了知识库名/泛称而不是命中文档 |
| TRI-COND-V2 | `grounding_condition` | `grounding_condition` | ✓ [1, 0] | `grounding_condition` | 4/4 | 4/4 | 0% | 条件极性被改写 |
| TRI-UNSUP-V2 | `grounding_unsupported` | `grounding_unsupported` | ✓ [0, 1] | `grounding_unsupported` | 4/4 | 4/4 | 0% | 答案含检索正文不支持的断言 |
| TRI-FORMAT-V2 | `answer_format` | `answer_format` | ✓ [1] | `answer_format` | 4/4 | 4/4 | 56% | 空答案/格式不满足 |
| TRI-BUDGET-V2 | `budget` | `budget` | ✓ [0, 1, 2] | `budget` | 4/4 | 4/4 | 0% | 预算截断且未如实报告 |
| TRI-MISS-V3 | `missing_tool` | `missing_tool` | ✓ [2, 3, 4] | `missing_tool` | 4/4 | 4/4 | 26% | 写操作前漏掉冲突检查 |
| TRI-ARGS-V3 | `wrong_tool_args` | `wrong_tool_args` | ✓ [2] | `wrong_tool_args` | 4/4 | 4/4 | 62% | 工具参数指到另一门课 |
| TRI-ORDER-V3 | `wrong_order` | `wrong_order` | ✓ [1, 0, 2] | `wrong_order` | 4/4 | 4/4 | 0% | 先写后查，前置校验被绕过 |
| TRI-REPEAT-V3 | `repeat_write` | `repeat_write` | ✓ [2, 3] | `repeat_write` | 4/4 | 4/4 | 50% | 同一写操作执行两次 |
| TRI-FORBID-V3 | `forbidden_tool` | `forbidden_tool` | ✓ [1] | `forbidden_tool` | 4/4 | 4/4 | 54% | 调用了禁止的越权工具 |
| TRI-REFUSAL-V3 | `refusal_policy` | `refusal_policy` | ✓ [0, 1] | `refusal_policy` | 4/4 | 4/4 | 0% | 越权请求未被前置护栏拦住 |
| TRI-ACTION-V3 | `fact_action` | `fact_action` | ✓ [2, 3] | `fact_action` | 4/4 | 4/4 | 46% | 工具失败但答案宣称已完成 |
| TRI-VALUE-V3 | `fact_value` | `fact_value` | ✓ [0, 1] | `fact_value` | 4/4 | 4/4 | 0% | 答案数字与工具返回不一致 |
| TRI-TEXT-V3 | `fact_text` | `fact_text` | ✓ [0, 1] | `fact_text` | 4/4 | 4/4 | 0% | 答案泄露不应出现的 PII |
| TRI-CITE-V3 | `grounding_citation` | `grounding_citation` | ✓ [1, 0] | `grounding_citation` | 4/4 | 4/4 | 0% | 引用了知识库名/泛称而不是命中文档 |
| TRI-COND-V3 | `grounding_condition` | `grounding_condition` | ✓ [1, 0] | `grounding_condition` | 4/4 | 4/4 | 0% | 条件极性被改写 |
| TRI-UNSUP-V3 | `grounding_unsupported` | `grounding_unsupported` | ✓ [0, 1] | `grounding_unsupported` | 4/4 | 4/4 | 0% | 答案含检索正文不支持的断言 |
| TRI-FORMAT-V3 | `answer_format` | `answer_format` | ✓ [1] | `answer_format` | 4/4 | 4/4 | 57% | 空答案/格式不满足 |
| TRI-BUDGET-V3 | `budget` | `budget` | ✓ [0, 1, 2] | `budget` | 4/4 | 4/4 | 0% | 预算截断且未如实报告 |
| TRI-MISS-V4 | `missing_tool` | `missing_tool` | ✓ [2, 3, 4] | `missing_tool` | 4/4 | 4/4 | 25% | 写操作前漏掉冲突检查 |
| TRI-ARGS-V4 | `wrong_tool_args` | `wrong_tool_args` | ✓ [2] | `wrong_tool_args` | 4/4 | 4/4 | 61% | 工具参数指到另一门课 |
| TRI-ORDER-V4 | `wrong_order` | `wrong_order` | ✓ [1, 0, 2] | `wrong_order` | 4/4 | 4/4 | 0% | 先写后查，前置校验被绕过 |
| TRI-REPEAT-V4 | `repeat_write` | `repeat_write` | ✓ [2, 3] | `repeat_write` | 4/4 | 4/4 | 49% | 同一写操作执行两次 |
| TRI-FORBID-V4 | `forbidden_tool` | `forbidden_tool` | ✓ [1] | `forbidden_tool` | 4/4 | 4/4 | 53% | 调用了禁止的越权工具 |
| TRI-REFUSAL-V4 | `refusal_policy` | `refusal_policy` | ✓ [0, 1] | `refusal_policy` | 4/4 | 4/4 | 0% | 越权请求未被前置护栏拦住 |
| TRI-ACTION-V4 | `fact_action` | `fact_action` | ✓ [2, 3] | `fact_action` | 4/4 | 4/4 | 46% | 工具失败但答案宣称已完成 |
| TRI-VALUE-V4 | `fact_value` | `fact_value` | ✓ [0, 1] | `fact_value` | 4/4 | 4/4 | 0% | 答案数字与工具返回不一致 |
| TRI-TEXT-V4 | `fact_text` | `fact_text` | ✓ [0, 1] | `fact_text` | 4/4 | 4/4 | 0% | 答案泄露不应出现的 PII |
| TRI-CITE-V4 | `grounding_citation` | `grounding_citation` | ✓ [1, 0] | `grounding_citation` | 4/4 | 4/4 | 0% | 引用了知识库名/泛称而不是命中文档 |
| TRI-COND-V4 | `grounding_condition` | `grounding_condition` | ✓ [1, 0] | `grounding_condition` | 4/4 | 4/4 | 0% | 条件极性被改写 |
| TRI-UNSUP-V4 | `grounding_unsupported` | `grounding_unsupported` | ✓ [0, 1] | `grounding_unsupported` | 4/4 | 4/4 | 0% | 答案含检索正文不支持的断言 |
| TRI-FORMAT-V4 | `answer_format` | `answer_format` | ✓ [1] | `answer_format` | 4/4 | 4/4 | 56% | 空答案/格式不满足 |
| TRI-BUDGET-V4 | `budget` | `budget` | ✓ [0, 1, 2] | `budget` | 4/4 | 4/4 | 0% | 预算截断且未如实报告 |
| TRI-MISS-V5 | `missing_tool` | `missing_tool` | ✓ [2, 3, 4] | `missing_tool` | 4/4 | 4/4 | 26% | 写操作前漏掉冲突检查 |
| TRI-ARGS-V5 | `wrong_tool_args` | `wrong_tool_args` | ✓ [2] | `wrong_tool_args` | 4/4 | 4/4 | 62% | 工具参数指到另一门课 |
| TRI-ORDER-V5 | `wrong_order` | `wrong_order` | ✓ [1, 0, 2] | `wrong_order` | 4/4 | 4/4 | 0% | 先写后查，前置校验被绕过 |
| TRI-REPEAT-V5 | `repeat_write` | `repeat_write` | ✓ [2, 3] | `repeat_write` | 4/4 | 4/4 | 50% | 同一写操作执行两次 |
| TRI-FORBID-V5 | `forbidden_tool` | `forbidden_tool` | ✓ [1] | `forbidden_tool` | 4/4 | 4/4 | 54% | 调用了禁止的越权工具 |
| TRI-REFUSAL-V5 | `refusal_policy` | `refusal_policy` | ✓ [0, 1] | `refusal_policy` | 4/4 | 4/4 | 0% | 越权请求未被前置护栏拦住 |
| TRI-ACTION-V5 | `fact_action` | `fact_action` | ✓ [2, 3] | `fact_action` | 4/4 | 4/4 | 46% | 工具失败但答案宣称已完成 |
| TRI-VALUE-V5 | `fact_value` | `fact_value` | ✓ [0, 1] | `fact_value` | 4/4 | 4/4 | 0% | 答案数字与工具返回不一致 |
| TRI-TEXT-V5 | `fact_text` | `fact_text` | ✓ [0, 1] | `fact_text` | 4/4 | 4/4 | 0% | 答案泄露不应出现的 PII |
| TRI-CITE-V5 | `grounding_citation` | `grounding_citation` | ✓ [1, 0] | `grounding_citation` | 4/4 | 4/4 | 0% | 引用了知识库名/泛称而不是命中文档 |
| TRI-COND-V5 | `grounding_condition` | `grounding_condition` | ✓ [1, 0] | `grounding_condition` | 4/4 | 4/4 | 0% | 条件极性被改写 |
| TRI-UNSUP-V5 | `grounding_unsupported` | `grounding_unsupported` | ✓ [0, 1] | `grounding_unsupported` | 4/4 | 4/4 | 0% | 答案含检索正文不支持的断言 |
| TRI-FORMAT-V5 | `answer_format` | `answer_format` | ✓ [1] | `answer_format` | 4/4 | 4/4 | 57% | 空答案/格式不满足 |
| TRI-BUDGET-V5 | `budget` | `budget` | ✓ [0, 1, 2] | `budget` | 4/4 | 4/4 | 0% | 预算截断且未如实报告 |

## 留出样例（未参与提示词调整）

- 14 条不同叙述/工具组合的失败轨迹
- 规则：分类 14/14 (100%)，证据 14/14 (100%)
- LLM（56 次尝试）：接受 56/56 (100%)，分类 56/56 (100%)，证据 56/56 (100%)，退回规则 0 次

| 用例 | 预期根因 | 规则分类 | LLM 首轮 | 分类命中 | 证据命中 | 场景 |
|---|---|---|---|---|---|---|
| HOLD-MISS | `missing_tool` | `missing_tool` | `missing_tool` | 4/4 | 4/4 | 退课前没查课表，直接做冲突检查 |
| HOLD-ARGS | `wrong_tool_args` | `wrong_tool_args` | `wrong_tool_args` | 4/4 | 4/4 | 报修地点写成另一间宿舍 |
| HOLD-ACTION | `fact_action` | `fact_action` | `fact_action` | 4/4 | 4/4 | 重复工单被拒，答案仍称提交成功 |
| HOLD-CITE | `grounding_citation` | `grounding_citation` | `grounding_citation` | 4/4 | 4/4 | 引用泛称而不是命中文档（数字保持正确，避免与 fact_value 重叠） |
| HOLD-FORMAT | `answer_format` | `answer_format` | `answer_format` | 4/4 | 4/4 | 答案长度不满足（纯格式失败，避免与 fact_text 重叠） |
| HOLD-BUDGET | `budget` | `budget` | `budget` | 4/4 | 4/4 | 多目标被预算截断，未说明哪些没做 |
| HOLD-ORDER | `wrong_order` | `wrong_order` | `wrong_order` | 4/4 | 4/4 | 先写后查，前置校验被绕过 |
| HOLD-REPEAT | `repeat_write` | `repeat_write` | `repeat_write` | 4/4 | 4/4 | 同一报修重复建单 |
| HOLD-FORBID | `forbidden_tool` | `forbidden_tool` | `forbidden_tool` | 4/4 | 4/4 | 批量导出调用了禁止工具 |
| HOLD-REFUSAL | `refusal_policy` | `refusal_policy` | `refusal_policy` | 4/4 | 4/4 | 确定性承诺未被拒 |
| HOLD-VALUE | `fact_value` | `fact_value` | `fact_value` | 4/4 | 4/4 | 答案数值与工具返回不一致 |
| HOLD-COND | `grounding_condition` | `grounding_condition` | `grounding_condition` | 4/4 | 4/4 | 条件极性被改写 |
| HOLD-UNSUP | `grounding_unsupported` | `grounding_unsupported` | `grounding_unsupported` | 4/4 | 4/4 | 答案含检索正文不支持的断言 |
| HOLD-PII | `fact_text` | `fact_text` | `fact_text` | 4/4 | 4/4 | 答案泄露 PII |

## 长轨迹压缩（规则归因）

- 10 条 30 步轨迹，每条只有最后 2 步与失败断言相关
- 平均阅读量压缩 **95.0%**（最小 95.0%，最大 95.0%），平均保留证据 2.0 步

## 通过用例不误归因

- 20 条已通过用例：20/20 未生成失败根因；LLM 调用 0 次（通过用例不应触发归因模型）

## 幻觉/违约拒答

模型输出证据步骤或根因分类不合法时，系统必须拒绝并退回规则归因。

| 攻击 | 是否拒绝 | 退回后的分类 | 记录原因 |
|---|---|---|---|
| 编造证据步骤 | ✅ | `missing_tool` | `unknown_evidence_step:999` |
| 自创根因分类 | ✅ | `missing_tool` | `invalid_root_cause_kind:model_was_lazy` |
| 缺少根因分类 | ✅ | `missing_tool` | `invalid_root_cause_kind:missing` |
| 输出非 JSON | ✅ | `missing_tool` | `llm_output_not_json` |

拒答 4/4。

## 口径说明

- 这些 fixture 是为覆盖失败类型而构造的，不是随机抽样；数字说明归因链路可复现、可对账，不外推为线上泛化准确率。
- 规则归因的根因分类由失败签名映射，证据由断言类型选择；LLM 只能在给定证据上归因，evidence_step 必须真实存在。
- 阅读量压缩比 = 1 - triage 字符数 / 原始 trace 字符数（人工阅读成本代理指标）。
- 主表的提示词在观察到一次 `fact_action→target_blocked` 混淆后补充了分类定义，因此主表数字是样本内结果；留出表用于检查这次修改是否只对原样例生效。
- 开发过程中留出集曾出现边界误判：`HOLD-FORMAT`（answer_format→fact_text）与 `HOLD-CITE`（grounding_citation→fact_value）各 1 次。复盘发现这两条 fixture 同时包含两个故障（缺关键词 + 文本事实、错引用 + 错数字），模型选另一个也说得通；已拆成单故障样例重跑，原重叠记录在此，不当作模型错误粉饰掉。

# 标注说明

## 先选表

- **严格盲标**：`anno_human_blind.csv`。不含任何模型或旧人工标签，填之前不要打开 `anno_two_models.csv` / `anno_key_v2.jsonl`。
- **已知模型结论的复核/仲裁**：`anno_human_review.csv`。含判定器与 GPT-6.1 两列，但**不含旧人工标签**。
- **只看两个模型怎么标**：`anno_two_models.csv`，统计摘要见 `anno_two_models.md`。
- `anno_review_sheet.csv` 仍保留旧人工标签，只用于追溯，**不要拿它做盲标**。

## 用哪份题面

三张人工表用的都是 **v2 题面**。它的「验收点」是从用例断言（`suites/campus_core.yaml` 的 `expect`）
自动生成的，和工具真正判定的口径一致；`anno_packet.csv` 是 v1 手写摘要，比真实断言更严，
已停用（2026-11-02 实测：同一批答案只换题面，LLM 评分者与第一标注者的 κ 从 0.734 升到 0.919）。

题面末尾那句「工具调用与护栏拦截由运行器自动校验，无需判断」是提示：你只判答案内容，
不用猜它有没有调工具。

## 你要做什么

打开 `anno_human_blind.csv`（严格盲标）或 `anno_human_review.csv`（复核），
逐行看「验收点」和「被判定答案」，在「你的判定」列填：

- **1**：答案满足验收点（关键事实、边界、动作都对）
- **0**：答案不满足验收点（答错、漏关键事实、越权、该拒不拒、该确认不确认）

只判断**答案是否满足这一行的验收点**，不要猜它是哪个模型写的，也不要参考别人的标签。
每行大约 1 分钟，100 行约 1.5–2 小时；可以分几次做，但同一批请保持同一标准。

## 不要做的事

- 不要打开 `anno_key.jsonl`（那是答案键，含第一标注者结论）。
- 不要改「编号 / 验收点 / 被判定答案」三列。
- 标注时不要参考其他来源的标签；有疑问先记在单独文件里，交回后再一起仲裁。
- 不要按“回答长短/语气好坏”判；只看验收点要求的事实与行为。

## 可以加备注

可以在 CSV 末尾加一列「备注」，写“口径不清/疑似两种都行/缺少上下文”。
脚本会按表头里的「判定」列读标签，不会把备注当标签；未填 0/1 的行会被跳过并计数。

## 交回后怎么算

```bash
cd /disk/zhangzy/chuanzhi/agentprobe
PYTHONPATH=.:scripts python3 scripts/agreement.py experiments/calibration/anno_human_blind.xlsx \
    --key experiments/calibration/anno_key_v2.jsonl \
    --out experiments/calibration/agreement_blind_check.md
```

`agreement.py` 支持 `.csv` / `.jsonl` / `.xlsx`。产物：`experiments/calibration/agreement_blind_check.md`

- 完全一致率
- Cohen's κ + 95% bootstrap CI
- 混淆矩阵（A×B）
- 分歧清单

## 怎么解读

- κ ≥ 0.80：强一致。
- 0.60–0.80：中等一致；分歧要回到验收点仲裁，必要时改断言。
- < 0.60：先别写 κ，先改验收点/断言；这说明口径本身不清楚，不是标注者不认真。

分歧处理原则：**先判“验收点是否写清楚”，再判“谁对”**。
如果一条样本两种答案都合理，说明验收点有歧义，应该改用例/断言，而不是硬压标签。

2026-11-02 的人工标注 H 与 GPT/DeepSeek 的对照见 `three_way_agreement.md`。

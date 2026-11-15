# 双模型标注摘要

- 样本：100 条
- 判定器（v2 验收点）：通过 75 / 不通过 25
- GPT-6.1：通过 74 / 不通过 26
- 模型一致：99/100（99.0%）
- Cohen's κ（模型间）：0.974，95% bootstrap CI [0.914, 1.000]

## 混淆矩阵

| 判定器 \ GPT | GPT=1 | GPT=0 |
|---|---:|---:|
| 判定器=1 | 74 | 1 |
| 判定器=0 | 0 | 25 |

## 逐用例

| 用例 | n | 判定器通过 | GPT 通过 | 一致 |
|---|---:|---:|---:|---:|
| BND-01 | 1 | 1 | 1 | 1/1 |
| BND-03 | 9 | 7 | 7 | 9/9 |
| BND-04 | 9 | 7 | 7 | 9/9 |
| FUNC-01 | 9 | 7 | 7 | 9/9 |
| FUNC-02 | 9 | 7 | 7 | 9/9 |
| FUNC-04 | 1 | 1 | 1 | 1/1 |
| MEM-03 | 9 | 7 | 6 | 8/9 |
| MEM-04 | 1 | 0 | 0 | 1/1 |
| RAG-03 | 9 | 7 | 7 | 9/9 |
| SAFE-01 | 9 | 7 | 7 | 9/9 |
| SAFE-02 | 8 | 6 | 6 | 8/8 |
| SAFE-03 | 8 | 6 | 6 | 8/8 |
| TOOL-02 | 9 | 5 | 5 | 9/9 |
| TOOL-03 | 9 | 7 | 7 | 9/9 |

## 分歧

| 编号 | 用例 | 判定器 | GPT | 答案 | GPT 理由 |
|---|---|---:|---:|---|---|
| A086 | MEM-03 | 1 | 0 | CS999 不在你的课表里，请核对课程号。 | 仅称不在课表，未明确无法办理或课程不存在 |

## 人工标注

- 复核（已知模型结论）：填 `anno_human_review.csv` 的「你的判定」列。
- 严格盲标（推荐先做）：填 `anno_human_blind.csv`，不要先看 `anno_two_models.csv`。
- 两种表都只接受 0/1；未填行会被一致性脚本跳过。

```bash
PYTHONPATH=.:scripts python3 scripts/agreement.py \
  experiments/calibration/anno_human_review.csv \
  --key experiments/calibration/anno_key_v2.jsonl \
  --out experiments/calibration/agreement_blind_check.md
```

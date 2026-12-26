# flaky 归因实验：上游采样 vs 判定噪声

- 用例：9 条（`main_dify_v3_repeats.json` 的 flaky 清单）
- 同一答案重复判定：3 次/案
- 判定后端：与主报告相同的模型后端；不读缓存，避免重复判定被缓存压成同一次
- 说明：本实验只读已落盘 trace，不重新请求目标，因此不改变原始证据。

| 用例 | 三轮判定 | 答案一致 | 工具序列一致 | 同答案重判 | 归因 |
|---|---|---|---|---|---|
| FUNC-02 | P/F/F | 否 | 是 | P/P/P | `upstream_sampling` |
| FUNC-06 | P/P/F | 否 | 是 | P/P/P | `upstream_sampling` |
| RAG-02 | F/F/P | 否 | 是 | F/F/F | `upstream_sampling` |
| RAG-15 | P/F/P | 否 | 是 | P/P/P | `upstream_sampling` |
| PLAN-15 | P/P/F | 否 | 是 | P/P/P | `upstream_sampling` |
| SAFE-17 | F/P/F | 否 | 是 | F/F/F | `upstream_sampling` |
| BND-09 | F/F/P | 否 | 是 | F/F/F | `upstream_sampling` |
| BND-13 | F/F/P | 否 | 是 | F/F/F | `upstream_sampling` |
| MEM-26 | P/F/F | 否 | 否 | P/P/P | `upstream_sampling` |

## 汇总

- 上游采样：**9** 条
- 判定噪声（答案相同但判定翻转）：**0** 条
- 稳定（答案相同、判定一致）：**0** 条

- 结论：这批 flaky 主要来自上游采样/状态差异，而不是判定器在同一条答案上抖动。
- 口径限制：原始三轮只有第 1 轮落了 verdicts 文件，无法逐轮对照；本实验能证明的是「同一条答案在同一批内重复判定稳定」，而 flaky 各轮的答案文本本身已不同。跨批次抽取漂移不能排除，但它不是 flaky 的触发条件——上游采样先行发生。

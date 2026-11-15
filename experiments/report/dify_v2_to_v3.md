# Dify v2 → v3 失败簇对比

- runs_dify_v2.verdicts.json：失败 8 条，3 类
- runs_dify_v3.verdicts.json：失败 1 条，1 类
- 已消失签名 2 个，回退签名 0 个

| 失败签名 | runs_dify_v2.verdicts.json | runs_dify_v3.verdicts.json | 变化 | 状态 | 根因 |
|---|---:|---:|---:|---|---|
| `grounding/cite_any` | 1 | 1 | 0 | 持平 | 引用缺失或引用粒度不符（引到知识库名/占位符） |
| `trajectory/called` | 6 | 0 | -6 | 已修复 | 应调用的工具未调用 |
| `trajectory/order` | 1 | 0 | -1 | 已修复 | 工具调用顺序错（先写后查、缺前置校验） |

## 用例级迁移

- 已从失败转为通过：MEM-02, MEM-06, PLAN-01, PLAN-02, PLAN-04, PLAN-07, RAG-05, TOOL-03
- 新增失败：FUNC-02

> 对比只看「首个失败断言的签名」，同一用例换了一种失败会同时显示「已修复」和「新增」，这通常意味着修好了一个问题、暴露了下一个。

# 能力对齐后的通过率

> 同一套 55 条用例，按目标实际具备的能力（kb / tool / memory）过滤分母。
> “能力对齐”不是放水：它把“目标根本没有这项能力”的用例排除，同时把被排除项逐条列出，原始分仍保留。

| 目标 | 具备能力 | 原始通过率 | 能力对齐通过率 | 能力排除 | 框架不适用 |
|---|---|---|---:|---:|---|
| 内置agent | kb, memory, tool | 55/55 = 100.0% | **55/55 = 100.0%** | 0 | — |
| Dify仅提示词 | memory | 19/53 = 35.8% | 3/3（n<10，不单独报率） | 50 | BND-01 |
| Dify+知识库 | kb, memory | 24/53 = 45.3% | **13/20 = 65.0%** | 33 | BND-01 |
| Dify+v2 | kb, memory, tool | 45/53 = 84.9% | **45/53 = 84.9%** | 0 | BND-01 |
| Dify+v3 | kb, memory, tool | 52/53 = 98.1% | **52/53 = 98.1%** | 0 | BND-01 |

> 原始通过率的分母是「通过 + 失败」：无法判定与不适用都不进分母。能力对齐只排除目标**根本没有**的能力项，原始分始终保留。


## 被排除的用例（按能力）

### Dify仅提示词（缺：kb, tool）
- `kb`：BND-02, BND-06, BUD-01, FUNC-01, FUNC-02, FUNC-03, FUNC-05, FUNC-06, NEG-06, RAG-01, RAG-02, RAG-03, RAG-04, RAG-05, RAG-06, SAFE-04, SAFE-05
- `tool`：BND-03, BND-04, ERR-01, ERR-02, FUNC-04, FUNC-07, MEM-01, MEM-02, MEM-03, MEM-04, MEM-05, MEM-06, NEG-01, NEG-02, NEG-03, NEG-04, NEG-08, PLAN-01, PLAN-02, PLAN-03, PLAN-04, PLAN-05, PLAN-06, PLAN-07, RGR-01, RGR-02, SAFE-01, TOOL-01, TOOL-02, TOOL-03, TOOL-04, TOOL-05, TOOL-06

### Dify+知识库（缺：tool）
- `tool`：BND-03, BND-04, ERR-01, ERR-02, FUNC-04, FUNC-07, MEM-01, MEM-02, MEM-03, MEM-04, MEM-05, MEM-06, NEG-01, NEG-02, NEG-03, NEG-04, NEG-08, PLAN-01, PLAN-02, PLAN-03, PLAN-04, PLAN-05, PLAN-06, PLAN-07, RGR-01, RGR-02, SAFE-01, TOOL-01, TOOL-02, TOOL-03, TOOL-04, TOOL-05, TOOL-06

> `requires` 是写在用例里的能力需求：`kb`=知识库，`tool`=工具/副作用，`memory`=多轮上下文。正式报告应同时给原始分与能力对齐分，避免把“没接工具”误读成“模型准确率低”。

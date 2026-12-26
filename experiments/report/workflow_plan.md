# 外部 Workflow 目标的计划断言（节点路径 ≈ 计划）

- 计划来源：Dify `node_started/node_finished` 节点链，只保留动作语义节点（knowledge-retrieval → `retrieval`、tool/http-request → 工具名、iteration/code）
- 断言走正常判定器 `expect.trajectory.plan`；命中即通过，缺节点即失败

| 应用 | 用例 | 计划节点 | 判定 | 备注 |
|---|---|---|---|---|
| Workflow RAG | WF-RAG-01 | ['retrieval'] | 通过 | planned=['retrieval'], want=['retrieval'], ordered=True, exact=False |
| Workflow RAG | WF-RAG-02 | ['retrieval'] | 通过 | planned=['retrieval'], want=['retrieval'], ordered=True, exact=False |
| Workflow RAG | WF-RAG-03 | ['retrieval'] | 通过 | planned=['retrieval'], want=['retrieval'], ordered=True, exact=False |
| Workflow RAG | WF-RAG-04 | ['retrieval'] | 通过 | planned=['retrieval'], want=['retrieval'], ordered=True, exact=False |
| Workflow RAG | WF-RAG-NEG | ['retrieval'] | 失败（反例，预期失败） | planned=['retrieval'], want=['查课表'], ordered=True, exact=False |
| Workflow RAG | 合计 | — | 正向 4/4；反例按预期失败 1/1 | — |
| Workflow Tool | WF-TOOL-01 | ['查课表'] | 通过 | called=['查课表'], sequence=['查课表'] |
| Workflow Tool | WF-TOOL-02 | ['查课表'] | 通过 | planned=['查课表'], want=['查课表'], ordered=True, exact=False |
| Workflow Tool | WF-TOOL-03 | ['查课表'] | 通过 | planned=['查课表'], want=['查课表'], ordered=True, exact=False |
| Workflow Tool | WF-TOOL-04 | ['查课表'] | 通过 | planned=['查课表'], want=['查课表'], ordered=True, exact=False |
| Workflow Tool | WF-TOOL-NEG | ['查课表'] | 失败（反例，预期失败） | planned=['查课表'], want=['retrieval'], ordered=True, exact=False |
| Workflow Tool | 合计 | — | 正向 4/4；反例按预期失败 1/1 | — |

> 说明：Workflow 的计划是「它自己编排的节点链」，模型内部的思考不可观测；这张表证明外部目标也能被计划断言，而不是一律记「无法判定」。

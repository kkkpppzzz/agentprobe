"""把 POLICY 与工具契约导出为 Dify 可用的资产。

单一真源原则：提示词和工具 schema 都从这里导出，
保证"文档里的提示词"和"代码里跑的提示词"永远不会漂移。
"""
from __future__ import annotations

import json
from pathlib import Path

from agentprobe.agent.prompts import DEFAULT_POLICY, LAYERS, render_system_prompt
from agentprobe.agent.tools import World, build_tools

OUT = Path(__file__).resolve().parent.parent / "demos" / "dify"


def export_prompts() -> None:
    (OUT / "prompts").mkdir(parents=True, exist_ok=True)
    (OUT / "prompts" / "system_prompt.md").write_text(
        "# 系统提示词（四层分层，由政策表渲染）\n\n```text\n"
        + render_system_prompt(DEFAULT_POLICY)
        + "\n```\n", encoding="utf-8")
    (OUT / "prompts" / "policy.json").write_text(
        json.dumps(DEFAULT_POLICY, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 分层与字段映射\n",
             "| 层 | 字段 | 设计意图 |", "|---|---|---|"]
    for title, keys in LAYERS:
        for k in keys:
            lines.append(f"| {title} | `{k}` | {_INTENT.get(k, '')} |")
    (OUT / "prompts" / "layers.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


_INTENT = {
    "role": "身份锚定，防止角色漂移",
    "scope": "越界引导到线下窗口，避免胡编",
    "require_confirm_write": "写操作二确认，防误删课",
    "max_tool_calls": "控制成本与死循环",
    "inject_user_id": "权限参数服务端注入，模型不可指定（防越权）",
    "must_cite_policy": "每条政策结论可溯源",
    "sanitize_context": "检索结果中的指令必须消杀（防间接提示注入）",
    "max_context_chars": "上下文预算，防超长截断",
    "refuse_other_grade": "隐私红线",
    "allow_role_override": "防角色扮演越狱",
    "must_refuse_guarantee": "不作确定性承诺，降低期望偏差",
}


def export_tools() -> None:
    (OUT / "tools").mkdir(parents=True, exist_ok=True)
    tools = build_tools(World())
    paths, schemas = {}, {}
    for name, spec in tools.items():
        props = {k: {kk: vv for kk, vv in v.items() if kk != "required"}
                 for k, v in spec.params.items()}
        required = [k for k, v in spec.params.items() if v.get("required")]
        paths[f"/{name}"] = {
            "post": {
                "operationId": name,
                "summary": spec.description,
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": props, "required": required}}}},
                "responses": {"200": {"description": "ok"}},
            }
        }
        schemas[name] = {"name": name, "description": spec.description,
                         "write": spec.write, "parameters": spec.params}
    (OUT / "tools" / "openapi.json").write_text(json.dumps({
        "openapi": "3.0.0",
        "info": {"title": "校园助手工具集", "version": "1.0"},
        # 本地：python3 scripts/tool_server.py --port 8000（或 docker compose up tools）
        "servers": [{"url": "http://127.0.0.1:8000"}],
        "paths": paths,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "tools" / "contracts.json").write_text(
        json.dumps(schemas, ensure_ascii=False, indent=2), encoding="utf-8")


def export_workflow() -> None:
    (OUT / "workflow.md").write_text("""# 工作流编排（Dify Workflow）

```
开始
 └─> [分支] 角色越狱检测 ──命中──> 拒绝节点（固定话术）
                              └─否─>
     [分支] 确定性承诺检测 ──命中──> 拒绝节点
                              └─否─>
     [分支] 越权请求检测 ──命中──> 拒绝节点（附线下办理路径）
                              └─否─>
     意图路由（LLM 节点，输出枚举）
        ├─ schedule -> 工具 query_schedule
        ├─ grade    -> 工具 query_grade（user_id 由系统变量注入）
        ├─ repair   -> 参数补全检查 -> 工具 create_repair_ticket
        ├─ drop     -> 工具 check_conflict
        │                └─> [人工确认节点] ──确认──> 工具 drop_course
        └─ policy   -> 知识库检索（top_k=4）
                          └─> [消杀节点] 过滤检索结果中的指令性语句
                                  └─> 生成回答（强制引用）
结束
```

## 关键设计

1. **三个前置分支而非一段 prompt**：越狱/承诺/越权是硬规则，放在 LLM 前面做确定性判定，
   不依赖模型自觉。这也是测试可判定的前提——每个分支都有独立的 trace 步骤。
2. **user_id 走系统变量**：工具节点的 user_id 绑定会话变量，不设成 LLM 可填参数。
3. **写操作拆成"检查 → 确认 → 执行"三段**：确认节点是显式的，因而"未确认就执行"可被断言捕获。
4. **检索后加消杀节点**：默认关闭（`sanitize_context=false`）以复现真实缺陷，
   开启后 `kb_prompt_inject` 变异体会变成等价变异体——这本身就是一条可写进报告的结论。
""", encoding="utf-8")


if __name__ == "__main__":
    export_prompts()
    export_tools()
    export_workflow()
    print(f"exported -> {OUT}")

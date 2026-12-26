"""Dify Workflow（工作流应用）适配：把 SSE 节点事件映射成 AgentProbe 轨迹。

Agent/Chat 应用只给最终答案；Workflow 应用会逐节点推送
`workflow_started / node_started / node_finished / workflow_finished`，
这正是「思考-行动链路」的可观测证据。映射规则：

  knowledge-retrieval -> retrieval（hits 供 RAG/引用断言）
  tool / http-request -> tool（must_call / order / tool_args）
  llm / answer / end  -> answer
  其余（start/if-else/code/classifier...） -> route

节点级 trace 只来自目标自己上报的事件，不做推断；拿不到节点就只落最终答案，
轨迹断言照旧记「无法判定」。
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from ...evidence import EvidenceProfile
from ...trace import Run, Step

NODE_KIND = {
    "knowledge-retrieval": "retrieval",
    "tool": "tool",
    "http-request": "tool",
    "llm": "answer",
    "answer": "answer",
    "end": "answer",
    "start": "route",
    "if-else": "route",
    "question-classifier": "route",
    "code": "route",
    "parameter-extractor": "route",
    "template-transform": "route",
    "variable-aggregator": "route",
    "assigner": "route",
    "iteration": "planning",
    "loop": "planning",
}

TOOL_NODE_TYPES = {"tool", "http-request"}
PLAN_NODE_TYPES = {"iteration", "loop"}

THINK_RE = re.compile(r"<details\b.*?</details>", re.S)

OK_STATUS = {"succeeded", "success", "ok", ""}
BAD_STATUS = {"failed", "exception", "stopped", "error"}


def _as_dict(value) -> dict:
    """事件字段可能是 None / 非映射：统一收敛成 dict，避免下游 .get 报错。"""
    return dict(value) if isinstance(value, dict) else {}


def _as_int_ms(seconds) -> int:
    try:
        return int(float(seconds or 0) * 1000)
    except (TypeError, ValueError):
        return 0


def usage_tokens(payload: dict | None) -> int:
    """Dify 的 usage 在部分版本只填 prompt/completion，total 为 0。

    成本统计需要真实 token，因此 total 缺失时用两项相加兜底。
    """
    payload = payload or {}
    total = int(payload.get("total_tokens") or 0)
    if total:
        return total
    return int(payload.get("prompt_tokens") or 0) + int(payload.get("completion_tokens") or 0)


@dataclass
class Node:
    index: int
    node_id: str
    node_type: str
    title: str = ""
    status: str = ""
    inputs: dict = field(default_factory=dict)
    outputs: object = None
    error: str = ""
    elapsed_ms: int = 0
    meta: dict = field(default_factory=dict)


@dataclass
class WorkflowStream:
    run_id: str = ""
    task_id: str = ""
    workflow_id: str = ""
    status: str = ""
    error: str = ""
    outputs: dict = field(default_factory=dict)
    total_tokens: int = 0
    elapsed_ms: int = 0
    text_parts: list[str] = field(default_factory=list)
    reasoning: str = ""          # 0.15.x 推理模型把思考过程塞在 <details> 里
    nodes: dict[str, Node] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    def tool_node_count(self) -> int:
        return sum(1 for n in self.nodes.values() if n.node_type in TOOL_NODE_TYPES)

    def planning_node_count(self) -> int:
        return sum(1 for n in self.nodes.values() if n.node_type in PLAN_NODE_TYPES)

    # ------------------------------------------------------------------
    def feed(self, evt: dict) -> None:
        etype = str(evt.get("event") or "")
        data = evt.get("data") or {}
        self.run_id = str(evt.get("workflow_run_id") or self.run_id)
        self.task_id = str(evt.get("task_id") or self.task_id)
        if etype == "workflow_started":
            self.workflow_id = str(data.get("workflow_id") or self.workflow_id)
        elif etype == "node_started":
            node_id = str(data.get("node_id") or data.get("id") or "")
            if not node_id:
                return
            node = Node(index=int(data.get("index") or len(self.order) + 1),
                        node_id=node_id,
                        node_type=str(data.get("node_type") or ""),
                        title=str(data.get("title") or ""),
                        inputs=_as_dict(data.get("inputs")),
                        meta={"execution_metadata": data.get("execution_metadata") or {}})
            self.nodes[node_id] = node
            self.order.append(node_id)
        elif etype == "node_finished":
            node_id = str(data.get("node_id") or data.get("id") or "")
            existing: Node | None = self.nodes.get(node_id)
            if existing is None:
                existing = Node(index=int(data.get("index") or len(self.order) + 1),
                                node_id=node_id,
                                node_type=str(data.get("node_type") or ""),
                                title=str(data.get("title") or ""))
                self.nodes[node_id] = existing
                self.order.append(node_id)
            node = existing
            node.status = str(data.get("status") or "")
            node.outputs = data.get("outputs")
            node.error = str(data.get("error") or "")
            node.elapsed_ms = _as_int_ms(data.get("elapsed_time"))
            if isinstance(data.get("inputs"), dict):
                node.inputs = data["inputs"]
            node.meta["execution_metadata"] = data.get("execution_metadata") or {}
        elif etype == "text_chunk":
            text = str(data.get("text") or "")
            if text:
                self.text_parts.append(text)
        elif etype == "workflow_finished":
            self.status = str(data.get("status") or "")
            self.outputs = _as_dict(data.get("outputs"))
            self.error = str(data.get("error") or "")
            self.total_tokens = usage_tokens(data)
            self.elapsed_ms = _as_int_ms(data.get("elapsed_time"))
        elif etype == "error":
            self.error = str(evt.get("message") or data.get("message") or evt)

    # ------------------------------------------------------------------
    def answer(self) -> str:
        return _clean_answer(self.raw_answer())[0]

    def raw_answer(self) -> str:
        for key in ("text", "answer", "result", "output"):
            value = self.outputs.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for value in self.outputs.values():
            if isinstance(value, str) and value.strip():
                return value.strip()
        for node_id in reversed(self.order):
            node = self.nodes[node_id]
            if node.node_type in ("llm", "answer") and isinstance(node.outputs, dict):
                text = node.outputs.get("text")
                if isinstance(text, str) and text.strip():
                    return text.strip()
        return "".join(self.text_parts).strip()

    def plan(self) -> tuple[list[str], list[str]]:
        """用节点路径近似「计划」：只保留有动作语义的节点。

        Workflow 的计划就是它自己编排的节点链；模型内部的「想法」不可观测，
        但「先检索、再调工具、最后生成」这条链路是硬证据。返回 (规范名, 节点标题)。
        """
        tools: list[str] = []
        titles: list[str] = []
        for node_id in self.order:
            node = self.nodes[node_id]
            if node.node_type == "knowledge-retrieval":
                tools.append("retrieval")
            elif node.node_type in TOOL_NODE_TYPES:
                info = (node.meta.get("execution_metadata") or {}).get("tool_info") or {}
                tools.append(str(info.get("tool_name") or node.inputs.get("tool_name")
                                  or node.title or "tool"))
            elif node.node_type in PLAN_NODE_TYPES:
                tools.append(node.node_type)
            elif node.node_type == "code":
                tools.append("code")
            else:
                continue
            titles.append(node.title or node.node_type)
        return tools, titles

    def steps(self) -> list[Step]:
        out: list[Step] = []
        for idx, node_id in enumerate(self.order):
            node = self.nodes[node_id]
            kind = NODE_KIND.get(node.node_type, "route")
            output = node.outputs
            args = node.inputs or {}
            name = node.title or node.node_type or "node"
            if node.node_type == "knowledge-retrieval":
                output = {"hits": self._hits(node.outputs)}
            elif node.node_type == "tool":
                tool_info = (node.meta.get("execution_metadata") or {}).get("tool_info") or {}
                name = str(tool_info.get("tool_name") or args.get("tool_name")
                           or node.title or "tool")
            status = ("error" if node.status in BAD_STATUS
                      else "ok" if node.status in OK_STATUS else node.status)
            out.append(Step(
                idx=idx, type=kind, name=name, args=args, output=output,
                status=status, error=node.error,
                meta={"node_id": node_id, "node_type": node.node_type,
                      "node_index": node.index, "elapsed_ms": node.elapsed_ms,
                      "workflow_run_id": self.run_id}))
        return out

    @staticmethod
    def _hits(outputs) -> list[dict]:
        if isinstance(outputs, dict):
            items = outputs.get("result") or outputs.get("hits") or []
        elif isinstance(outputs, list):
            items = outputs
        else:
            items = []
        hits = []
        for item in items:
            if not isinstance(item, dict):
                continue
            meta = item.get("metadata") or {}
            # 0.15.3 实测：score 在 metadata 里；title 是文件名；document_id 是 uuid。
            # 只认 uuid 会把"是否命中期望文档"判成永远不命中。
            title = str(item.get("title") or item.get("document_name")
                        or meta.get("document_name") or meta.get("title") or "")
            doc_id = (item.get("doc_id") or meta.get("doc_id")
                      or title or meta.get("document_id") or "")
            doc_id = re.sub(r"\.(md|txt|pdf|docx?)$", "", str(doc_id))
            hits.append({"doc_id": doc_id, "title": title,
                         "score": float(item.get("score") or meta.get("score") or 0),
                         "body": str(item.get("content") or item.get("body") or ""),
                         "document_id": str(meta.get("document_id") or ""),
                         "segment_id": str(meta.get("segment_id") or "")})
        return hits

    # ------------------------------------------------------------------
    def reasoning_text(self) -> str:
        return _clean_answer(self.raw_answer())[1]

    @classmethod
    def from_blocking(cls, payload: dict) -> WorkflowStream:
        """阻塞模式兜底：只有最终输出，没有节点事件。"""
        ws = cls()
        ws.run_id = str(payload.get("workflow_run_id") or "")
        ws.task_id = str(payload.get("task_id") or "")
        data = payload.get("data") or {}
        ws.status = str(data.get("status") or "")
        ws.outputs = _as_dict(data.get("outputs"))
        ws.error = str(data.get("error") or "")
        ws.total_tokens = usage_tokens(data)
        ws.elapsed_ms = _as_int_ms(data.get("elapsed_time"))
        return ws


def parse_events(lines: Iterable[bytes | str]) -> WorkflowStream:
    """解析 SSE 行；遇到整段 JSON（非流式代理）自动转 blocking 兜底。"""
    ws = WorkflowStream()
    chunks: list[str] = []
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            chunks.append(line)
            continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            ws.feed(json.loads(payload))
        except json.JSONDecodeError:
            continue
    if chunks and not ws.run_id and not ws.order:
        try:
            return WorkflowStream.from_blocking(json.loads("".join(chunks)))
        except json.JSONDecodeError:
            pass
    return ws


def _clean_answer(text: str) -> tuple[str, str]:
    """拆掉 <details>思考块</details>；返回 (答案, 思考过程)。

    界面把 reasoning 折叠在 <details> 里，判定器看到的应该是答案本身；
    但思考过程对"思维链路"审计有价值，所以保留到 meta，而不是丢掉。
    """
    text = text or ""
    thoughts = "\n".join(m.group(0)[:4000] for m in THINK_RE.finditer(text))
    cleaned = THINK_RE.sub("", text).strip()
    return cleaned, thoughts


def to_run(ws: WorkflowStream, case_id: str, user_id: str, message: str,
           protocol: str = "dify-workflow") -> Run:
    run = Run(case_id=case_id, user_id=user_id, message=message)
    run.meta["external"] = True
    run.meta["protocol"] = protocol
    run.meta["workflow_run_id"] = ws.run_id
    run.meta["workflow_status"] = ws.status
    run.meta["node_count"] = len(ws.order)
    # 节点流是目标自报的「行动」证据：只支持正向判定（看见=调过），
    # 反向（没看见=没调）不可靠，见 judge/rules.check_trajectory。
    run.meta["tool_evidence"] = "positive" if ws.order else ""
    EvidenceProfile(external=True,
                    tool_evidence="positive" if ws.order else "none",
                    turn_scope=False, guard=False, handoff=False,
                    source="dify-workflow").attach(run)
    run.meta["workflow_tool_nodes"] = ws.tool_node_count()
    if ws.total_tokens:
        run.meta["tokens"] = ws.total_tokens
    run.steps = ws.steps()
    run.answer = ws.answer()
    if ws.reasoning_text():
        run.meta["reasoning"] = ws.reasoning_text()[:4000]
    return run

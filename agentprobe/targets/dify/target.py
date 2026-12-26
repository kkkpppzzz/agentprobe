"""Dify 目标适配：Chat/Agent 应用与 Workflow 应用各一个类。

两者共享 DifyClient 与会话规则，差别只在「请求怎么拼、响应怎么解释」：
  Chat      —— 有 conversation_id，多轮靠服务端会话；检索证据在 metadata
  Workflow  —— 无会话，多轮需显式历史输入；节点事件提供链路级证据
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error

from ...evidence import EvidenceProfile
from ...trace import Run, Step
from ..base import HTTPTargetBase, TargetSpec
from .client import DifyClient, usage_tokens


class _DifyBase(HTTPTargetBase):
    label = "dify"

    def __init__(self, spec: TargetSpec):
        super().__init__(spec)
        self.client = DifyClient(spec.endpoint, spec.api_key,
                                 transport=self.transport)

    def _enrich_fingerprint(self, run: Run) -> None:
        """首次调用时补两条「线上真实状态」指纹：应用名与 /parameters 哈希。

        配置里的 DSL 哈希只能证明「本地文件是什么」，证明不了「线上加载的是什么」；
        这两条来自 API 本身，能把两者对上。
        """
        if getattr(self, "_fp_done", False):
            return
        self._fp_done = True
        fp = self.spec.fingerprint
        try:
            info = self.client.app_info()
            if info.get("name"):
                fp["dify_app_name"] = str(info["name"])
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ValueError, OSError):
            pass
        try:
            params = self.client.parameters(run.user_id)
            blob = json.dumps(params, sort_keys=True, ensure_ascii=False)
            fp["app_parameters_sha256"] = hashlib.sha256(
                blob.encode("utf-8")).hexdigest()[:12]
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                ValueError, OSError):
            pass
        if fp:
            run.meta["target_fingerprint"] = dict(fp)

    def _record_retrieval(self, run: Run, data: dict, message: str) -> None:
        """把 Dify 返回的检索证据落成 retrieval step。

        只有目标主动给出证据时才写；没有证据不臆造，RAG 断言仍会记「无法判定」。
        """
        resources = ((data.get("metadata") or {}).get("retriever_resources") or [])
        hits = []
        for rsrc in resources:
            name = str(rsrc.get("document_name") or rsrc.get("dataset_name") or "")
            if not name:
                continue
            hits.append({"doc_id": re.sub(r"\.(md|txt|pdf|docx?)$", "", name),
                         "title": name, "score": float(rsrc.get("score") or 0),
                         # content 是目标自己返回的检索正文；没有它就沒法做
                         # 「答案里的数字/结论能不能被检索到的东西支撑」这类核对。
                         "body": str(rsrc.get("content") or ""),
                         "segment_id": str(rsrc.get("segment_id") or "")})
        if hits:
            run.steps.append(Step(idx=len(run.steps), type="retrieval",
                                  name="dify.retriever_resources",
                                  args={"query": message}, output={"hits": hits}))
            run.meta["retriever_resources"] = len(hits)


class DifyChatTarget(_DifyBase):
    """Dify 对话类应用（Chat / Agent）。"""

    protocol = "dify"
    label = "dify-chat"

    def _payload(self, session, message, history):
        inputs = ({self.spec.dify_user_input: session[0]}
                  if self.spec.dify_user_input else {})
        body = {"inputs": inputs, "query": message, "response_mode": "blocking",
                "user": session[0],
                "conversation_id": self.conversations.get(session, "")}
        return self.spec.endpoint.rstrip("/") + "/chat-messages", body, self.client.headers()

    def _perform(self, run: Run, session, message, url, body, headers):
        self._enrich_fingerprint(run)
        try:
            data = self.transport.post_json(url, body, headers)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            if exc.code == 400 and "does not support blocking mode" in detail:
                # Agent 应用只支持流式：自动回退，而不是让整轮用例报错
                data = self.client.chat_stream(
                    session[0], message, self.conversations.get(session, ""), body.get("inputs"))
            else:
                raise urllib.error.HTTPError(
                    exc.url, exc.code, f"{exc.reason}: {detail[:200]}",
                    exc.headers, None) from exc
        usage = (data.get("metadata") or {}).get("usage") or {}
        if data.get("conversation_id"):
            self.conversations[session] = data["conversation_id"]
        self._record_retrieval(run, data, message)
        return str(data.get("answer", "")), usage_tokens(usage)


class DifyWorkflowTarget(_DifyBase):
    """Dify 工作流应用：只拿节点级证据，不臆造工具调用。"""

    protocol = "dify-workflow"
    label = "dify-workflow"

    def _inputs(self, message: str, history: list[dict]) -> dict:
        spec = self.spec
        inputs = {spec.dify_input_key or "query": message}
        if spec.dify_history_key and history:
            inputs[spec.dify_history_key] = "\n".join(
                f"{h.get('role', 'user')}: {h.get('content', '')}" for h in history)
        return inputs

    def _payload(self, session, message, history):
        body = {"inputs": self._inputs(message, history),
                "response_mode": "streaming", "user": session[0]}
        return self.spec.endpoint.rstrip("/") + "/workflows/run", body, self.client.headers()

    def _note_history(self, run: Run, history: list[dict]) -> None:
        if history and not self.spec.dify_history_key:
            # Workflow 应用没有 conversation_id：不给 history 输入变量，
            # 多轮用例其实是"每轮独立"在跑。不记下来就会被当成被测方失忆。
            run.meta["history_dropped"] = len(history)
            self._warn_history_once(
                "[warn] dify-workflow 未配置 --dify-history-key："
                "多轮历史不会传给目标，多轮用例的结论需谨慎解读。")

    def _perform(self, run: Run, session, message, url, body, headers):
        self._enrich_fingerprint(run)
        ws = self.client.workflow(session[0], body["inputs"])
        run.meta["workflow_run_id"] = ws.run_id
        run.meta["workflow_status"] = ws.status
        run.meta["node_count"] = len(ws.order)
        run.meta["workflow_tool_nodes"] = ws.tool_node_count()
        run.meta["workflow_planning_nodes"] = ws.planning_node_count()
        # Workflow 节点事件是正向证据：看见 tool 节点=确实调过；
        # 没看见不能反推"没调"（条件分支未执行、节点内部调用不可见）。
        run.meta["tool_evidence"] = "positive" if ws.order else ""
        EvidenceProfile(external=True,
                        tool_evidence="positive" if ws.order else "none",
                        turn_scope=False, guard=False, handoff=False,
                        source="dify-chat").attach(run)
        run.steps.extend(ws.steps())
        # 节点链就是计划：让外部 Workflow 目标也能被计划断言（而不是一律「无法判定」）。
        plan_tools, plan_titles = ws.plan()
        if plan_tools:
            run.meta["plan_source"] = "workflow_nodes"
            run.steps.append(Step(idx=len(run.steps), type="plan", name="workflow_nodes",
                                  output={"tools": plan_tools, "titles": plan_titles,
                                          "truncated": False,
                                          "source": "workflow_nodes"}))
        if ws.reasoning_text():
            # 0.15.x 推理模型的思考过程：答案侧剥掉，审计侧保留
            run.meta["reasoning"] = ws.reasoning_text()[:4000]
        return ws.answer(), ws.total_tokens

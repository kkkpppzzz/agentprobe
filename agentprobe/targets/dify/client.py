"""Dify 服务 API 客户端（Chat 应用 / Workflow 应用）。

Dify 是当前首选目标框架：它把「应用」暴露成两条标准入口——
  /chat-messages   对话类应用（Chat / Agent），支持 blocking 与 streaming
  /workflows/run   工作流应用，只支持 streaming，但会逐节点推送事件
工作流节点事件是唯一能直接观测「思考-行动链路」的来源，因此本项目把
节点级 trace 作为一等公民：解析、断言、可视化都围绕它设计。

本模块只做「请求-响应」的翻译，不做断言；断言在 judge/ 里，与目标无关。
"""
from __future__ import annotations

import json
import re
import urllib.error

from ..transport import HttpTransport, StreamRetry, is_retryable
from .workflow import WorkflowStream, parse_events, usage_tokens

__all__ = ["DifyClient", "WorkflowStream", "parse_events", "usage_tokens"]

DETAILS_RE = re.compile(r"<details.*?</details>", re.S)


def input_fields(form) -> list[dict]:
    """把 Dify 两种入口表单形状归一成 [{variable,type,required,max_length}]。

    0.15.x 的 workflow 返回 `[{"text-input": {...}}]`，部分版本返回扁平
    `[{"variable": ..., "type": ...}]`；两种都认，否则长度上限读不出来。
    """
    out: list[dict] = []
    for item in form or []:
        if not isinstance(item, dict):
            continue
        if "variable" in item and "type" in item:
            out.append({k: item.get(k) for k in
                        ("variable", "type", "required", "max_length", "label")})
            continue
        for kind, body in item.items():
            if isinstance(body, dict):
                out.append({"variable": body.get("variable"), "type": kind,
                            "required": body.get("required"),
                            "max_length": body.get("max_length"),
                            "label": body.get("label")})
    return out


class DifyClient:
    """按 base_url + api_key 绑定一个 Dify 应用。"""

    def __init__(self, base_url: str, api_key: str = "", timeout: int = 120,
                 retries: int = 2, transport: HttpTransport | None = None):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.transport = transport or HttpTransport(timeout=timeout, retries=retries)

    # ------------------------------------------------------------------
    def _url(self, path: str) -> str:
        return self.base_url + path

    def headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    # -- 对话类应用 ------------------------------------------------------
    def chat(self, user: str, query: str, conversation_id: str = "",
             inputs: dict | None = None, response_mode: str = "blocking") -> dict:
        body = {"inputs": inputs or {}, "query": query,
                "response_mode": response_mode, "user": user,
                "conversation_id": conversation_id or ""}
        return self.transport.post_json(self._url("/chat-messages"), body, self.headers())

    def chat_stream(self, user: str, query: str, conversation_id: str = "",
                    inputs: dict | None = None) -> dict:
        """收 SSE 增量并聚合成与 blocking 同义的 {answer, metadata, conversation_id}。

        Agent 应用只支持 streaming；`message_end.metadata` 里同样带
        retriever_resources，所以检索证据不会因为换成流式而丢失。
        """
        body = {"inputs": inputs or {}, "query": query, "response_mode": "streaming",
                "stream": True, "auto_generate_name": False, "user": user,
                "conversation_id": conversation_id or ""}

        def once() -> dict:
            parts: list[str] = []
            metadata: dict = {}
            conversation = ""
            with self.transport.open_stream(self._url("/chat-messages"), body,
                                            self.headers()) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        evt = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    conversation = evt.get("conversation_id") or conversation
                    etype = evt.get("event")
                    if etype in ("message", "agent_message"):
                        parts.append(evt.get("answer") or "")
                    elif etype == "message_end":
                        metadata = evt.get("metadata") or {}
                    elif etype == "error":
                        msg = str(evt.get("message") or evt)
                        raise StreamRetry(f"{evt.get('code') or ''} {msg}".strip(),
                                          retryable=is_retryable(msg))
            text = "".join(parts)
            if not text and not metadata:
                raise StreamRetry("流式响应为空（无 answer / 无 metadata）", retryable=True)
            # Agent 应用会把「思考过程」以 <details>…</details> 内联在 answer 里；
            # 那是界面展示，不是答案。留着会污染事实抽取与引用判定。
            return {"answer": DETAILS_RE.sub("", text).strip(),
                    "metadata": metadata, "conversation_id": conversation}

        return self.transport.retry_stream(once)

    # -- 工作流应用 ------------------------------------------------------
    def workflow(self, user: str, inputs: dict, response_mode: str = "streaming") -> WorkflowStream:
        body = {"inputs": inputs or {}, "response_mode": response_mode, "user": user}

        def once() -> WorkflowStream:
            with self.transport.open_stream(self._url("/workflows/run"), body,
                                            self.headers()) as resp:
                ws = parse_events(resp)
            if not ws.run_id and not ws.order and not ws.status:
                raise StreamRetry("workflow 响应为空（无 run_id / 无节点事件）", retryable=True)
            if ws.error:
                raise StreamRetry(f"workflow 返回错误：{ws.error}", retryable=False)
            return ws

        if response_mode != "streaming":
            data = self.transport.post_json(self._url("/workflows/run"), body, self.headers())
            return WorkflowStream.from_blocking(data)
        return self.transport.retry_stream(once)

    # -- 预检（不参与测试判定，只回答「接得上吗」）------------------------
    def app_info(self) -> dict:
        return self.transport.get_json(self._url("/info"), self.headers())

    def parameters(self, user: str = "agentprobe") -> dict:
        return self.transport.get_json(
            self._url(f"/parameters?user={user}"), self.headers())

    def conversation_variables(self, conversation_id: str, user: str = "agentprobe") -> list:
        data = self.transport.get_json(
            self._url(f"/conversations/{conversation_id}/variables?user={user}"),
            self.headers())
        return data.get("data") or data.get("variables") or []

    def check(self, user: str = "agentprobe") -> dict:
        """连通性预检：返回结构化结果而不是抛异常，供 CLI 打印。"""
        out: dict = {"base_url": self.base_url, "ok": False}
        try:
            info = self.app_info()
            out["app"] = {k: info.get(k) for k in
                          ("name", "description", "tags", "mode") if k in info}
            out["ok"] = True
        except urllib.error.HTTPError as exc:
            out["error"] = f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
        try:
            params = self.parameters(user)
            out["input_schema"] = input_fields(params.get("user_input_form"))
            out["file_upload"] = (params.get("file_upload") or {}).get("enabled", False)
        except (urllib.error.HTTPError, urllib.error.URLError, OSError,
                TimeoutError, json.JSONDecodeError) as exc:
            out["parameters_error"] = f"{type(exc).__name__}: {exc}"
        return out

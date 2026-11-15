"""外部智能体适配器：用 HTTP 把用例打到别人部署好的 agent 上。

支持三种协议：
  openai          POST {endpoint}/chat/completions（任意 OpenAI 兼容口、vLLM、DeepSeek 直连）
  dify            POST {endpoint}/chat-messages（Dify Chat 应用「服务 API」，blocking/streaming）
  dify-workflow   POST {endpoint}/workflows/run（Dify Workflow 应用，SSE 节点级 trace）

重要的诚实性约束：外部目标**没有工具遥测**，所以轨迹类断言（must_call/forbid_tools/…）
一律标记为「无法判定」而不是判失败——见 judge/rules.check_trajectory。
例外：Dify 的 blocking 响应会带 `metadata.retriever_resources`（检索命中的文档与分数），
这是目标自己给出的证据，可以写成 retrieval step 供 RAG 断言使用；没带就不写，仍记无法判定。
"""
from __future__ import annotations

import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from ..trace import Run, Step
from .dify_workflow import parse_events


# 流式链路上「重试有意义」的错误特征：限流、排队失败、上游 5xx、连接被掐断。
# RESOURCE_EXHAUSTED 是 MaaS/网关侧的容量不足，隔几秒重试通常能排上。
_RETRYABLE_HINTS = (
    "resource_exhausted", "resource exhausted", "serviceunavailable",
    "service unavailable", "rate limit", "ratelimit", "too many requests",
    "429", "500", "502", "503", "504", "timeout", "timed out",
    "connection reset", "temporarily unavailable", "overloaded",
)


class _StreamRetry(Exception):
    """流内错误。retryable=False 时不重试，直接冒泡成调用失败。"""

    def __init__(self, msg: str, retryable: bool):
        super().__init__(msg)
        self.retryable = retryable


def _is_retryable(msg: str) -> bool:
    low = msg.lower()
    return any(h in low for h in _RETRYABLE_HINTS)


def mark_target_block(run, exc, code=None) -> None:
    """把「目标框架层拦住了本次请求」记进 meta，供判定器归为「不适用」。

    只认目标自己明确报出的约束（缺必填 query / 入口变量限长），不猜。
    """
    low = str(exc).lower()
    if "query is required" in low and ("400" in low or code == 400):
        run.meta["blocked_by_target"] = True
        run.meta["target_block_reason"] = "target_http_400: query is required"
    # 目标在入口表单就限长（Dify 0.15.3 的 start 变量 max_length 默认 512）。
    # 这不是被测模型答不出来，也不是用例写错：如实记成「目标约束导致不适用」，
    # 否则长上下文用例会永远以「失败」污染分母。
    limit = re.search(r"must be less than (\d+) characters", str(exc))
    if limit:
        run.meta["blocked_by_target"] = True
        run.meta["target_input_limit"] = int(limit.group(1))
        run.meta["target_block_reason"] = f"target_input_limit: {limit.group(1)} chars"


@dataclass
class HttpConfig:
    endpoint: str
    protocol: str = "openai"       # openai | dify
    model: str = "default"
    api_key: str = ""
    timeout: int = 120
    system: str = ""
    min_interval: float = 0.0
    reset_url: str = ""            # 被测方所用工具服务的 /reset（可选，用于状态隔离与遥测）      # 两次请求之间的最小间隔（秒），用于避开上游并发限流
    dify_input_key: str = "query"   # workflow 应用的输入变量名
    dify_history_key: str = ""      # 可选：把多轮历史拼进这个输入变量


class HttpAgent:
    """与 CampusAssistant 同签名：respond(user_id, message, history, case_id,
    conversation_id) -> Run。"""

    def __init__(self, cfg: HttpConfig):
        self.cfg = cfg
        # (user_id, conversation_id) -> 上游 conversation_id：同一用户两个窗口
        # 必须各自持有自己的 Dify 会话，不能只按 user_id 存。
        self._conversations: dict[tuple[str, str], str] = {}
        self._case_of: dict[tuple[str, str], str] = {}
        self._last_call = 0.0
        self._telemetry_error = ""
        self._warned_history = False
        self.retries = 2

    # ------------------------------------------------------------------
    def _payload(self, session: tuple[str, str], message: str,
                 history: list[dict]) -> tuple[str, dict, dict]:
        c = self.cfg
        user_id = session[0]
        headers = {"Content-Type": "application/json"}
        if c.api_key:
            headers["Authorization"] = f"Bearer {c.api_key}"
        if c.protocol == "dify-workflow":
            inputs = {c.dify_input_key or "query": message}
            if c.dify_history_key and history:
                inputs[c.dify_history_key] = "\n".join(
                    f"{h.get('role', 'user')}: {h.get('content', '')}" for h in history)
            body = {"inputs": inputs, "response_mode": "streaming", "user": user_id}
            return c.endpoint.rstrip("/") + "/workflows/run", body, headers
        if c.protocol == "dify":
            body = {"inputs": {}, "query": message, "response_mode": "blocking",
                    "user": user_id,
                    "conversation_id": self._conversations.get(session, "")}
            return c.endpoint.rstrip("/") + "/chat-messages", body, headers
        messages = ([{"role": "system", "content": c.system}] if c.system else []) \
            + [{"role": h.get("role", "user"), "content": h.get("content", "")} for h in history] \
            + [{"role": "user", "content": message}]
        body = {"model": c.model, "messages": messages, "temperature": 0.0, "stream": False}
        return c.endpoint.rstrip("/") + "/chat/completions", body, headers

    def _parse(self, data: dict) -> tuple[str, int]:
        if self.cfg.protocol == "dify":
            if data.get("conversation_id"):
                pass
            usage = data.get("metadata", {}).get("usage", {})
            return str(data.get("answer", "")), int(usage.get("total_tokens", 0) or 0)
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or choice.get("text") or ""
        return str(text), int((data.get("usage") or {}).get("total_tokens", 0) or 0)

    # ------------------------------------------------------------------
    def _post(self, url: str, body: dict, headers: dict) -> dict:
        """429/5xx/网络错误重试；其它 4xx 直接抛（重试也不会好）。"""
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                req = urllib.request.Request(
                    url, data=json.dumps(body, ensure_ascii=False).encode(),
                    headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code != 429 and exc.code < 500:
                    raise
                time.sleep(0.6 * (2 ** attempt))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
                time.sleep(0.6 * (2 ** attempt))
        raise last if last else RuntimeError("http post failed")

    @property
    def reset_target(self) -> str:
        """接受服务根或完整 /reset 两种写法，统一成 .../reset。"""
        url = (self.cfg.reset_url or "").rstrip("/")
        if not url:
            return ""
        return url if url.endswith("/reset") else url + "/reset"

    @property
    def calls_url(self) -> str:
        """由 reset_url 推 calls_url：.../reset 或服务根 -> .../control/calls。"""
        target = self.reset_target
        if not target:
            return ""
        return target[: -len("/reset")] + "/control/calls"

    def prepare_case(self, case: dict) -> None:
        """每条用例前把工具服务恢复到干净世界，并按需注入故障。

        内置 agent 每条用例都 `sandbox.clone()` 出一个新 World；外部目标用的是
        同一个 HTTP 工具服务，不重置就会串状态——上一轮退掉的课，下一轮就查不到，
        表现为"目标答错"，其实是测试环境没隔离。faults 也一并透传，这样
        ERR-01/BND-03/BND-04 这类故障注入用例对外部目标才同样成立。
        """
        if not self.reset_target:
            return
        body = json.dumps({"faults": case.get("faults") or {}}, ensure_ascii=False).encode()
        req = urllib.request.Request(self.reset_target, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            self._telemetry_error = f"工具服务 reset 失败：{exc}"

    def finalize_case(self, run: Run) -> None:
        """把工具服务侧的调用记录写回轨迹（服务端遥测）。

        这些工具是本项目提供给被测方使用的，所以服务端日志就是"它到底调了什么"
        的硬证据；比让模型自述可靠。没有接 reset_url 时什么都不写，
        轨迹断言仍然记「无法判定」。
        """
        url = self.calls_url
        if not url:
            return
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            # 静默失败会把"没有遥测"伪装成"没有调用"，必须在轨迹里留痕
            run.meta["tool_telemetry_error"] = f"{type(exc).__name__}: {exc}"
            return
        calls = data.get("calls") or []
        for call in calls:
            run.steps.append(Step(
                idx=len(run.steps), type="tool", name=str(call.get("tool")),
                args=call.get("args") or {},
                output={"status": call.get("status"), "ok": call.get("ok"),
                        "error": call.get("error") or ""},
                status="ok" if call.get("ok") else "error",
                error=str(call.get("error") or ""),
                meta={"server_side": True, "ms": call.get("ms")}))
        run.meta["tool_telemetry"] = True
        run.meta["tool_calls"] = len(calls)

    def _throttle(self) -> None:
        """串行跑外部目标时按最小间隔限速，避免把上游打爆后自己吃 503。"""
        gap = self.cfg.min_interval
        if gap > 0:
            wait = gap - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
        self._last_call = time.time()

    def _post_stream(self, url: str, body: dict, headers: dict) -> dict:
        """Dify 的 Agent 应用只支持 streaming：按 SSE 收 `agent_message` 增量。

        拼接后的 answer 与 blocking 模式同义；`message_end.metadata` 里同样带
        retriever_resources，所以检索证据不会因为换成流式而丢失。

        限流/排队失败（RESOURCE_EXHAUSTED、503…）在这里指数退避重试；重试耗尽后
        抛 URLError——那是 `respond()` 认识的可恢复错误，单条用例记「目标调用失败」，
        不会把一整轮回归打断。鉴权/参数错误不重试。
        """
        return self._stream_retry(lambda: self._post_stream_once(url, body, headers))

    def _stream_retry(self, once):
        """SSE 调用的统一重试：限流/5xx/断流重试，4xx 直接放弃。"""
        attempts = self.retries + 1
        tries = 0
        last_err = "未知错误"
        for attempt in range(attempts):
            tries = attempt + 1
            try:
                return once()
            except _StreamRetry as exc:
                last_err = str(exc)
                if not exc.retryable or attempt == attempts - 1:
                    break
                time.sleep(2.0 * (2 ** attempt))       # 2s → 4s → 8s
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                last_err = f"HTTP {exc.code}: {detail[:200]}"
                if exc.code != 429 and exc.code < 500:
                    raise urllib.error.URLError(last_err) from exc
                if attempt == attempts - 1:
                    break
                time.sleep(2.0 * (2 ** attempt))
            except (urllib.error.URLError, http.client.HTTPException,
                    TimeoutError, OSError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt == attempts - 1:
                    break
                time.sleep(2.0 * (2 ** attempt))
        raise urllib.error.URLError(
            f"Dify 流式调用失败（尝试 {tries}/{attempts} 次）：{last_err}")

    def _post_workflow(self, url: str, body: dict, headers: dict):
        return self._stream_retry(lambda: self._post_workflow_once(url, body, headers))

    def _post_workflow_once(self, url: str, body: dict, headers: dict):
        req = urllib.request.Request(
            url, data=json.dumps(body, ensure_ascii=False).encode(),
            headers={**headers, "Accept": "text/event-stream"}, method="POST")
        with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
            ws = parse_events(resp)
        if not ws.run_id and not ws.order and not ws.status:
            raise _StreamRetry("workflow 响应为空（无 run_id / 无节点事件）", retryable=True)
        if ws.error:
            raise _StreamRetry(f"workflow 返回错误：{ws.error}", retryable=False)
        return ws

    def _post_stream_once(self, url: str, body: dict, headers: dict) -> dict:
        body = {**body, "response_mode": "streaming",
                "stream": True, "auto_generate_name": False}
        req = urllib.request.Request(
            url, data=json.dumps(body, ensure_ascii=False).encode(),
            headers={**headers, "Accept": "text/event-stream"}, method="POST")
        parts: list[str] = []
        metadata: dict = {}
        conversation = ""
        with urllib.request.urlopen(req, timeout=self.cfg.timeout) as resp:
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
                etype = evt.get("event")
                conversation = evt.get("conversation_id") or conversation
                if etype in ("message", "agent_message"):
                    parts.append(evt.get("answer") or "")
                elif etype == "message_end":
                    metadata = evt.get("metadata") or {}
                elif etype == "error":
                    msg = str(evt.get("message") or evt)
                    raise _StreamRetry(f"{evt.get('code') or ''} {msg}".strip(),
                                       retryable=_is_retryable(msg))
        text = "".join(parts)
        if not text and not metadata:
            # 既没增量也没元数据：多半是上游在生成前就断了，值得再试一次
            raise _StreamRetry("流式响应为空（无 answer / 无 metadata）", retryable=True)
        # Agent 应用会把「思考过程」以 <details>…</details> 内联在 answer 里；
        # 那是界面展示，不是答案。留着会污染事实抽取与引用判定。
        text = re.sub(r"<details.*?</details>", "", text, flags=re.S).strip()
        return {"answer": text, "metadata": metadata,
                "conversation_id": conversation}

    def respond(self, user_id: str, message: str, history: list[dict] | None = None,
                case_id: str = "adhoc", conversation_id: str | None = None) -> Run:
        session = (user_id, conversation_id or "default")
        # 换用例必须换会话：否则上一个用例的 conversation_id 会串到下一个用例
        if self._case_of.get(session) != case_id:
            self._conversations.pop(session, None)
            self._case_of[session] = case_id
        run = Run(case_id=case_id, user_id=user_id, message=message)
        run.meta["external"] = True
        run.meta["protocol"] = self.cfg.protocol
        run.meta["conversation_id"] = conversation_id or "default"
        hist = list(history or [])
        if (self.cfg.protocol == "dify-workflow" and hist
                and not self.cfg.dify_history_key):
            # Workflow 应用没有 conversation_id：不给 history 输入变量，
            # 多轮用例其实是"每轮独立"在跑。不记下来就会被当成被测方失忆。
            run.meta["history_dropped"] = len(hist)
            if not self._warned_history:
                self._warned_history = True
                print("[warn] dify-workflow 未配置 --dify-history-key："
                      "多轮历史不会传给目标，多轮用例的结论需谨慎解读。", file=sys.stderr)
        url, body, headers = self._payload(session, message, hist)
        self._throttle()
        started = time.time()
        try:
            if self.cfg.protocol == "dify-workflow":
                ws = self._post_workflow(url, body, headers)
                run.meta["workflow_run_id"] = ws.run_id
                run.meta["workflow_status"] = ws.status
                run.meta["node_count"] = len(ws.order)
                run.meta["workflow_tool_nodes"] = ws.tool_node_count()
                run.meta["workflow_planning_nodes"] = ws.planning_node_count()
                # Workflow 节点事件是正向证据：看见 tool 节点=确实调过；
                # 没看见不能反推"没调"（条件分支未执行、节点内部调用不可见）。
                run.meta["tool_evidence"] = "positive" if ws.order else ""
                run.steps.extend(ws.steps())
                answer, tokens = ws.answer(), ws.total_tokens
                if ws.reasoning_text():
                    # 0.15.x 推理模型的思考过程：答案侧剥掉，审计侧保留
                    run.meta["reasoning"] = ws.reasoning_text()[:4000]
            else:
                try:
                    data = self._post(url, body, headers)
                except urllib.error.HTTPError as exc:
                    detail = exc.read().decode("utf-8", "replace")
                    if (self.cfg.protocol == "dify" and exc.code == 400
                            and "does not support blocking mode" in detail):
                        # Agent 应用只支持流式：自动回退，而不是让整轮用例报错
                        data = self._post_stream(url, body, headers)
                    else:
                        raise urllib.error.HTTPError(
                            exc.url, exc.code, f"{exc.reason}: {detail[:200]}",
                            exc.headers, None) from exc
                answer, tokens = self._parse(data)
                if self.cfg.protocol == "dify" and data.get("conversation_id"):
                    self._conversations[session] = data["conversation_id"]
                self._record_retrieval(run, data, message)
            status, err = "ok", ""
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                json.JSONDecodeError, OSError) as exc:
            answer, tokens, status, err = f"[目标调用失败] {type(exc).__name__}: {exc}", 0, "error", str(exc)
            code = getattr(exc, "code", None)
            if code:
                run.meta["target_http_status"] = code
            mark_target_block(run, exc, code)
        latency = int((time.time() - started) * 1000)
        run.steps.append(Step(idx=len(run.steps), type="http", name=self.cfg.protocol,
                              args={"url": url},
                              output={"status": status, "chars": len(answer),
                                      "conversation": self._conversations.get(session, "")},
                              status=status, error=err,
                              meta={"latency_ms": latency, "tokens": tokens}))
        run.answer = answer
        return run

    def _record_retrieval(self, run: Run, data: dict, message: str) -> None:
        """把 Dify 返回的检索证据落成 retrieval step。

        只有目标主动给出证据时才写；没有证据不臆造，RAG 断言仍会记「无法判定」。
        """
        if self.cfg.protocol != "dify":
            return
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


def build_agent(target: str = "local", endpoint: str = "", protocol: str = "openai",
                model: str = "default", api_key: str = "", system: str = "",
                min_interval: float = 0.0, timeout: int = 120,
                reset_url: str = "", dify_input_key: str = "query",
                dify_history_key: str = "") -> HttpAgent | None:
    """target=local 时返回 None（由调用方使用内置 CampusAssistant）。"""
    if target == "local":
        return None
    return HttpAgent(HttpConfig(endpoint=endpoint, protocol=protocol, model=model,
                                api_key=api_key, system=system,
                                min_interval=min_interval, timeout=timeout,
                                reset_url=reset_url,
                                dify_input_key=dify_input_key,
                                dify_history_key=dify_history_key))

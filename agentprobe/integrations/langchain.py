"""LangChain / LangGraph 回调接入（可选，不依赖 langchain 包）。

用法：
    from agentprobe.integrations import AgentProbeCallbackHandler
    handler = AgentProbeCallbackHandler(case_id="LC-01", user_id="u_1001")
    chain.invoke({"question": q}, config={"callbacks": [handler]})
    run = handler.to_run(message=q, answer=result)
    # run 可直接交给 agentprobe.judge.JudgeEngine.judge(case, run)

只做 duck-typing：LangChain 回调协议是稳定的，没必要为了一个 handler
把整个框架装进测试工具的依赖里。
"""
from __future__ import annotations

from typing import Any

from ..trace import Run, Step


class AgentProbeCallbackHandler:
    def __init__(self, case_id: str = "langchain", user_id: str = "u_1001"):
        self.case_id = case_id
        self.user_id = user_id
        self.steps: list[Step] = []
        self._llm_starts: list[tuple[int, dict]] = []
        self._tool_stack: list[int] = []

    def _push(self, type_: str, name: str, args: dict | None = None,
              output: Any = None, status: str = "ok", **meta) -> int:
        idx = len(self.steps)
        self.steps.append(Step(idx=idx, type=type_, name=name, args=args or {},
                               output=output, status=status, meta=meta))
        return idx

    # ---- LLM ----
    def on_llm_start(self, serialized: dict | None = None, prompts: list[str] | None = None,
                     **kwargs: Any) -> None:
        model = ""
        if isinstance(serialized, dict):
            model = str(serialized.get("name") or serialized.get("id") or "")
        idx = self._push("llm", model or "llm", {"prompts": prompts or []}, status="ok")
        self._llm_starts.append((idx, kwargs))

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        text = ""
        tokens = 0
        generations = getattr(response, "generations", None)
        if generations:
            try:
                text = generations[0][0].text or ""
            except (IndexError, AttributeError, TypeError):
                text = ""
        usage = getattr(response, "llm_output", None) or {}
        if isinstance(usage, dict):
            tokens = int((usage.get("token_usage") or {}).get("total_tokens", 0) or 0)
        if self.steps and self.steps[-1].type == "llm":
            self.steps[-1].output = {"text": text}
            self.steps[-1].meta["tokens"] = tokens
        else:
            self._push("llm", "llm", output={"text": text}, tokens=tokens)

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self._push("llm", "llm", status="error", error=str(error))

    # ---- Tool ----
    def on_tool_start(self, serialized: dict | None = None, input_str: str = "",
                      **kwargs: Any) -> None:
        name = ""
        if isinstance(serialized, dict):
            name = str(serialized.get("name") or "")
        idx = self._push("tool", name or "tool", {"input": input_str}, status="ok")
        self._tool_stack.append(idx)

    def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        if self._tool_stack:
            idx = self._tool_stack.pop()
            self.steps[idx].output = output
        else:
            self._push("tool", "tool", output=output)

    def on_tool_error(self, error: BaseException, **kwargs: Any) -> None:
        if self._tool_stack:
            idx = self._tool_stack.pop()
            self.steps[idx].status = "error"
            self.steps[idx].error = str(error)
        else:
            self._push("tool", "tool", status="error", error=str(error))

    # ---- Chain / Agent（保留为可审计事件）----
    def on_chain_start(self, serialized: dict | None = None, inputs: dict | None = None,
                       **kwargs: Any) -> None:
        name = str((serialized or {}).get("name") or "chain")
        self._push("plan", name, {"inputs": inputs or {}}, status="ok")

    def on_agent_action(self, action: Any, **kwargs: Any) -> None:
        tool = str(getattr(action, "tool", "") or "agent_action")
        tool_input = getattr(action, "tool_input", "")
        self._push("plan", tool, {"tool_input": tool_input}, status="ok")

    def on_agent_finish(self, finish: Any, **kwargs: Any) -> None:
        text = str(getattr(finish, "return_values", {}).get("output", "") or "")
        if text:
            self._push("answer", "agent_finish", output=text)

    # ---- 导出 ----
    def to_run(self, message: str = "", answer: str = "", **meta: Any) -> Run:
        return Run(case_id=self.case_id, user_id=self.user_id, message=message,
                   steps=list(self.steps), answer=answer, meta=dict(meta, external=True))


__all__ = ["AgentProbeCallbackHandler"]

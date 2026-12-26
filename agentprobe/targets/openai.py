"""OpenAI 兼容口适配：vLLM / DeepSeek / 任意 chat/completions 服务。"""
from __future__ import annotations

from ..trace import Run
from .base import HTTPTargetBase


class OpenAITarget(HTTPTargetBase):
    protocol = "openai"
    label = "openai-compatible"

    def _payload(self, session, message, history):
        spec = self.spec
        headers = {"Content-Type": "application/json"}
        if spec.api_key:
            headers["Authorization"] = f"Bearer {spec.api_key}"
        messages = ([{"role": "system", "content": spec.system}] if spec.system else []) \
            + [{"role": h.get("role", "user"), "content": h.get("content", "")}
               for h in history] \
            + [{"role": "user", "content": message}]
        body = {"model": spec.model, "messages": messages,
                "temperature": 0.0, "stream": False}
        return spec.endpoint.rstrip("/") + "/chat/completions", body, headers

    def _perform(self, run: Run, session, message, url, body, headers):
        data = self.transport.post_json(url, body, headers)
        choice = (data.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content") or choice.get("text") or ""
        return str(text), int((data.get("usage") or {}).get("total_tokens", 0) or 0)

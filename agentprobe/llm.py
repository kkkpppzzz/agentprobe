"""LLM 后端抽象。

设计要点：
  * 默认走 OfflineBackend —— 不联网也能跑通全流程，评测端把 rubric 判定标记为 skipped。
  * 接真实模型只需设置 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL，
    对 DeepSeek、Qwen(DashScope 兼容模式)、GLM 都是同一套 OpenAI 协议。
  * CachedBackend 按 (model, system, user, temperature) 哈希缓存响应，用于控成本与离线回放。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class LLMReply:
    text: str
    tokens: int = 0
    latency_ms: int = 0
    model: str = ""
    finish_reason: str = ""
    truncated: bool = False    # 达到 max_tokens 被硬截断：答案不完整，必须显式标记


class LLMBackend:
    available = False

    def complete(self, system: str, user: str, temperature: float = 0.0,
                 max_tokens: int = 1024) -> Optional[LLMReply]:
        raise NotImplementedError


class OfflineBackend(LLMBackend):
    """无模型可用。返回 None，由调用方降级为模板生成。"""

    name = "offline"

    def complete(self, *args, **kwargs) -> Optional[LLMReply]:  # noqa: D401
        return None


class OpenAIBackend(LLMBackend):
    available = True
    name = "openai"

    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: int = 60, retries: int = 2):
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL")
                         or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).rstrip("/")
        self.api_key = (api_key or os.getenv("OPENAI_API_KEY")
                        or os.getenv("DEEPSEEK_API_KEY", ""))
        self.model = (model or os.getenv("OPENAI_MODEL")
                      or os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))
        self.timeout = timeout
        self.retries = retries
        if not self.api_key:
            self.available = False

    def complete(self, system: str, user: str, temperature: float = 0.0,
                 max_tokens: int = 1024) -> Optional[LLMReply]:
        if not self.available:
            return None
        budget = max_tokens
        last_err: Exception | None = None
        for attempt in range(self.retries + 3):
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": temperature,
                "max_tokens": budget,
                "stream": False,
            }
            body = json.dumps(payload).encode("utf-8")
            started = time.time()
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.api_key}"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError) as exc:
                last_err = exc
                time.sleep(0.8 * (2 ** min(attempt, 3)))
                continue

            choice = data["choices"][0]
            msg = choice.get("message", {})
            text = (msg.get("content") or "").strip()
            usage = data.get("usage", {})
            finish = choice.get("finish_reason")

            # 推理模型把预算花在 reasoning_content 上：截断或空都要放大预算重试
            if (finish == "length" or not text) and budget < 8192:
                budget = min(budget * 3, 8192)
                last_err = RuntimeError(f"truncated (finish={finish}), retry with {budget}")
                continue
            if not text:
                raise RuntimeError("empty content from model")

            # 预算已放到上限还是被截断：不再静默返回半截答案
            return LLMReply(
                text=text,
                tokens=int(usage.get("total_tokens", 0)),
                latency_ms=int((time.time() - started) * 1000),
                model=self.model,
                finish_reason=str(finish or ""),
                truncated=(finish == "length"),
            )
        raise RuntimeError(f"LLM call failed after retries: {last_err}")


_CACHE_VERSION = "v2"   # 改变请求语义（如 max_tokens 策略）时必须递增，否则脏缓存会固化旧结果


class CachedBackend(LLMBackend):
    """给任意后端加一层磁盘缓存，等价于"录制"；命中即回放。"""

    def __init__(self, inner: LLMBackend, path: str | Path):
        self.inner = inner
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._mem: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        if self.path.exists():
            with self.path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        rec = json.loads(line)
                        self._mem[rec["key"]] = rec

    @property
    def name(self) -> str:  # type: ignore[override]
        return f"{getattr(self.inner, 'name', '?')}+cache"

    @property
    def available(self) -> bool:  # type: ignore[override]
        return self.inner.available or bool(self._mem)

    def _fingerprint(self) -> str:
        """缓存必须绑定具体模型/端点，否则换模型会读到旧模型的答案。"""
        inner = self.inner
        return "|".join([str(getattr(inner, "name", "?")),
                         str(getattr(inner, "model", "")),
                         str(getattr(inner, "base_url", ""))])

    def _key(self, system: str, user: str, temperature: float, max_tokens: int) -> str:
        raw = json.dumps([_CACHE_VERSION, self._fingerprint(), system, user,
                          temperature, max_tokens], ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def complete(self, system: str, user: str, temperature: float = 0.0,
                 max_tokens: int = 1024) -> Optional[LLMReply]:
        key = self._key(system, user, temperature, max_tokens)
        with self._lock:
            if key in self._mem:
                self.hits += 1
                rec = self._mem[key]
                # 回放时带上原始延迟：否则全命中缓存的那次复跑会把平均延迟算成 0
                return LLMReply(rec["text"], rec["tokens"], rec.get("latency", 0), rec["model"],
                                rec.get("finish_reason", ""), bool(rec.get("truncated", False)))
            self.misses += 1
        reply = self.inner.complete(system, user, temperature, max_tokens)
        if reply is None:
            return None
        rec = {"key": key, "text": reply.text, "tokens": reply.tokens,
               "model": reply.model, "latency": reply.latency_ms,
               "finish_reason": reply.finish_reason, "truncated": reply.truncated}
        with self._lock:
            self._mem[key] = rec
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return reply


def build_backend(mode: str = "auto", cache_path: str | Path | None = None) -> LLMBackend:
    """mode: offline | openai | auto"""
    if mode == "offline":
        return OfflineBackend()
    if mode == "openai":
        backend: LLMBackend = OpenAIBackend()
    else:
        has_key = bool(os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY"))
        backend = OpenAIBackend() if has_key else OfflineBackend()
    if cache_path:
        backend = CachedBackend(backend, cache_path)
    return backend

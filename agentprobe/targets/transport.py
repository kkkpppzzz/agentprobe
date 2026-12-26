"""HTTP 传输层：把重试、限速、SSE 读取从具体目标里拆出来。

这一层不关心对方是 OpenAI 兼容口、Dify Chat 还是 Dify Workflow，
只负责「把请求可靠地发出去、把流可靠地收回来」。目标适配只描述
请求体怎么拼、响应怎么解释。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

# 流式链路上「重试有意义」的错误特征：限流、排队失败、上游 5xx、连接被掐断。
# RESOURCE_EXHAUSTED 是 MaaS/网关侧的容量不足，隔几秒重试通常能排上。
RETRYABLE_HINTS = (
    "resource_exhausted", "resource exhausted", "serviceunavailable",
    "service unavailable", "rate limit", "ratelimit", "too many requests",
    "429", "500", "502", "503", "504", "timeout", "timed out",
    "connection reset", "temporarily unavailable", "overloaded",
)


class StreamRetry(Exception):
    """流内错误。retryable=False 时不重试，直接冒泡成调用失败。"""

    def __init__(self, msg: str, retryable: bool):
        super().__init__(msg)
        self.retryable = retryable


def is_retryable(msg: str) -> bool:
    low = msg.lower()
    return any(hint in low for hint in RETRYABLE_HINTS)


class HttpTransport:
    """带指数退避的 JSON / SSE 客户端。

    - post_json：429 与 5xx 重试，其它 4xx 立即抛（重试也不会好）；
    - retry_stream：SSE 中途限流/断流重试，4xx 直接放弃；
    - throttle：串行打外部目标时按最小间隔限速，避免把上游打爆后自己吃 503。
    """

    def __init__(self, timeout: int = 120, retries: int = 2,
                 min_interval: float = 0.0):
        self.timeout = timeout
        self.retries = retries
        self.min_interval = min_interval
        self._last_call = 0.0

    # ------------------------------------------------------------------
    def throttle(self) -> None:
        gap = self.min_interval
        if gap > 0:
            wait = gap - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
        self._last_call = time.time()

    @staticmethod
    def build(url: str, body: dict, headers: dict, method: str = "POST"):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        return urllib.request.Request(url, data=data, headers=headers, method=method)

    # ------------------------------------------------------------------
    def post_json(self, url: str, body: dict, headers: dict) -> dict:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(
                        self.build(url, body, headers), timeout=self.timeout) as resp:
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

    def get_json(self, url: str, headers: dict | None = None) -> dict:
        req = urllib.request.Request(url, headers=headers or {}, method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def open_stream(self, url: str, body: dict, headers: dict):
        """POST 并返回 SSE 响应对象；调用方负责逐行读取。"""
        req = self.build(url, body, {**headers, "Accept": "text/event-stream"})
        return urllib.request.urlopen(req, timeout=self.timeout)

    # ------------------------------------------------------------------
    def retry_stream(self, once):
        """SSE 调用的统一重试：限流/5xx/断流重试，4xx 直接放弃。"""
        attempts = self.retries + 1
        last_err = "未知错误"
        for attempt in range(attempts):
            try:
                return once()
            except StreamRetry as exc:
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
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt == attempts - 1:
                    break
                time.sleep(2.0 * (2 ** attempt))
        raise urllib.error.URLError(last_err)

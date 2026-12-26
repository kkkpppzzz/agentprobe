"""目标抽象层：描述「测什么」以及一次调用的统一骨架。

分层约定：
  transport  只负责可靠收发（重试/限速/SSE）
  telemetry  只负责工具服务侧证据（reset / 调用记录回写）
  base       本文件：会话隔离、计时、错误归一、轨迹骨架
  <protocol> openai / dify.chat / dify.workflow：只描述请求体与响应解释

这样新增一个目标框架时，只需要写「怎么发请求、怎么解释响应」两个钩子，
重试语义、失败判定与轨迹结构都自动一致。
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from ..evidence import EvidenceProfile
from ..trace import Run, Step
from .telemetry import ToolTelemetry
from .transport import HttpTransport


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
class TargetSpec:
    """一个被测目标的全部连接参数；可由 YAML 配置生成。"""

    endpoint: str = ""
    protocol: str = "openai"
    model: str = "default"
    api_key: str = ""
    timeout: int = 120
    system: str = ""
    min_interval: float = 0.0
    reset_url: str = ""
    dify_input_key: str = "query"
    dify_history_key: str = ""
    # Dify Chat 的显式用户变量：请求时写入 inputs.<key>，避免依赖平台
    # sys.user_id 在跨用户会话中的绑定行为。
    dify_user_input: str = ""
    retries: int = 2
    # 目标指纹：app_id / DSL 哈希 / 模型 / 温度。同一套件的两次运行只有指纹一致
    # 才可比；否则「提示词改了但命令没变」会被误当成回归。
    fingerprint: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

    def with_overrides(self, **kw) -> TargetSpec:
        data = {k: v for k, v in self.__dict__.items() if k != "extra"}
        data["extra"] = dict(self.extra)
        merged_extra = kw.pop("extra", {})
        data["extra"].update(merged_extra or {})
        data.update({k: v for k, v in kw.items() if v is not None})
        return TargetSpec(**data)


@runtime_checkable
class AgentTarget(Protocol):
    """被测目标需要满足的最小接口（内置 CampusAssistant 同签名）。"""

    def prepare_case(self, case: dict) -> None: ...

    def finalize_case(self, run: Run) -> None: ...

    def respond(self, user_id: str, message: str, history: list[dict] | None = None,
                case_id: str = "adhoc", conversation_id: str | None = None) -> Run: ...


class HTTPTargetBase:
    """一次回调的统一骨架：会话隔离 → 限速 → 调用 → 错误归一 → 落轨迹。"""

    protocol = "openai"
    label = "http"
    # 外部目标的预置条件能力：沙箱 knobs（TTL/无状态记忆等）只有内置 agent 能施加。
    # 判定器据此把依赖它们的用例记「不适用」，而不是拿目标做不到的事判失败。
    capabilities: dict[str, bool] = {"knobs": False, "policy": False,
                                     "kb_poison": False, "handoff": False}

    def __init__(self, spec: TargetSpec):
        self.spec = spec
        self.transport = HttpTransport(timeout=spec.timeout, retries=spec.retries,
                                       min_interval=spec.min_interval)
        self.telemetry = ToolTelemetry(spec.reset_url)
        # (user_id, conversation_id) -> 上游 conversation_id：同一用户两个窗口
        # 必须各自持有自己的会话，不能只按 user_id 存。
        self.conversations: dict[tuple[str, str], str] = {}
        self._case_of: dict[tuple[str, str], str] = {}
        self._warned_history = False

    # -- 兼容旧入口 ------------------------------------------------------
    @property
    def cfg(self) -> TargetSpec:
        return self.spec

    @property
    def retries(self) -> int:
        return self.transport.retries

    @retries.setter
    def retries(self, value: int) -> None:
        self.transport.retries = value

    @property
    def reset_target(self) -> str:
        return self.telemetry.reset_target

    @property
    def calls_url(self) -> str:
        return self.telemetry.calls_url

    def prepare_case(self, case: dict) -> None:
        self.telemetry.prepare_case(case)

    def begin_turn(self, turn: int) -> None:
        self.telemetry.begin_turn(turn)

    def finalize_case(self, run: Run) -> None:
        self.telemetry.finalize_case(run)

    # -- 子类钩子 --------------------------------------------------------
    def _payload(self, session: tuple[str, str], message: str,
                 history: list[dict]) -> tuple[str, dict, dict]:
        raise NotImplementedError

    def _perform(self, run: Run, session: tuple[str, str], message: str,
                 url: str, body: dict, headers: dict) -> tuple[str, int]:
        raise NotImplementedError

    def _note_history(self, run: Run, history: list[dict]) -> None:
        """多轮历史被丢弃时在轨迹里留痕；默认不丢。"""

    # -- 主流程 ----------------------------------------------------------
    def respond(self, user_id: str, message: str, history: list[dict] | None = None,
                case_id: str = "adhoc", conversation_id: str | None = None) -> Run:
        session = (user_id, conversation_id or "default")
        # 换用例必须换会话：否则上一个用例的 conversation_id 会串到下一个用例
        if self._case_of.get(session) != case_id:
            self.conversations.pop(session, None)
            self._case_of[session] = case_id
        run = Run(case_id=case_id, user_id=user_id, message=message)
        run.meta["external"] = True
        run.meta["protocol"] = self.protocol
        run.meta["conversation_id"] = conversation_id or "default"
        # 默认最保守的证据契约：外部 Chat，没有工具/护栏/handoff 证据。
        # 具体适配器在拿到真实证据后覆盖（本地图会升级为 complete+turn）。
        EvidenceProfile(external=True, tool_evidence="none", turn_scope=False,
                        guard=False, handoff=False, source=self.protocol).attach(run)
        if self.spec.fingerprint:
            run.meta["target_fingerprint"] = dict(self.spec.fingerprint)
        hist = list(history or [])
        self._note_history(run, hist)
        url, body, headers = self._payload(session, message, hist)
        self.transport.throttle()
        started = time.time()
        try:
            answer, tokens = self._perform(run, session, message, url, body, headers)
            status, err = "ok", ""
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                json.JSONDecodeError, OSError) as exc:
            answer = f"[目标调用失败] {type(exc).__name__}: {exc}"
            tokens, status, err = 0, "error", str(exc)
            code = getattr(exc, "code", None)
            if code:
                run.meta["target_http_status"] = code
            mark_target_block(run, exc, code)
        latency = int((time.time() - started) * 1000)
        if str(url).startswith("inproc://"):
            # 进程内目标没有真实 HTTP 往返：写一条幻影 http 步会让 max_steps 多算 1，
            # 把「执行了 N 步」的系统误判成 N+1。token/延迟改存 meta，由 Run 属性汇总。
            run.meta["tokens"] = tokens
            run.meta["latency_ms"] = latency
        else:
            run.steps.append(Step(idx=len(run.steps), type="http", name=self.protocol,
                                  args={"url": url},
                                  output={"status": status, "chars": len(answer),
                                          "conversation": self.conversations.get(session, "")},
                                  status=status, error=err,
                                  meta={"latency_ms": latency, "tokens": tokens}))
        run.answer = answer
        return run

    # -- 工具 ------------------------------------------------------------
    def _warn_history_once(self, text: str) -> None:
        if not self._warned_history:
            self._warned_history = True
            print(text, file=sys.stderr)

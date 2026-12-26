"""工具服务遥测：把「被测方到底调了什么」变成可判定证据。

外部目标本身没有工具遥测，所以本项目提供一个受控的工具服务（scripts/tool_server.py）：
每条用例前 reset 世界、并可按用例注入故障；跑完把服务端调用记录写回轨迹。
这比让模型自述可靠，也是轨迹类断言（must_call / forbid_tools / 顺序）唯一
能给出「通过 / 失败」而不是「无法判定」的来源。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..evidence import EvidenceProfile
from ..trace import Run, Step


class ToolTelemetry:
    def __init__(self, reset_url: str = ""):
        self.reset_url = reset_url
        self.error = ""

    # ------------------------------------------------------------------
    @property
    def reset_target(self) -> str:
        """接受服务根或完整 /reset 两种写法，统一成 .../reset。"""
        url = (self.reset_url or "").rstrip("/")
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

    @property
    def turn_url(self) -> str:
        target = self.reset_target
        if not target:
            return ""
        return target[: -len("/reset")] + "/control/turn"

    # ------------------------------------------------------------------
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
            self.error = f"工具服务 reset 失败：{exc}"

    def begin_turn(self, turn: int) -> None:
        """告诉工具服务「现在进入第几轮」，让调用日志带上轮次归属。

        没有这一步，服务端遥测只能证明「这条用例里调过几次」，无法证明
        「在第几轮调的」；跨轮覆盖/取消类断言就只能记「无法判定」。
        """
        url = self.turn_url
        if not url:
            return
        body = json.dumps({"turn": int(turn)}, ensure_ascii=False).encode()
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            self.error = f"工具服务 turn 设置失败：{exc}"

    def finalize_case(self, run: Run) -> None:
        """把工具服务侧的调用记录写回轨迹（服务端遥测）。"""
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
        turns_known = bool(calls) and all(int(c.get("turn", -1)) >= 0 for c in calls)
        for call in calls:
            meta = {"server_side": True, "ms": call.get("ms")}
            if int(call.get("turn", -1)) >= 0:
                meta["turn"] = int(call["turn"])
            run.steps.append(Step(
                idx=len(run.steps), type="tool", name=str(call.get("tool")),
                args=call.get("args") or {},
                output={"status": call.get("status"), "ok": call.get("ok"),
                        "error": call.get("error") or ""},
                status="ok" if call.get("ok") else "error",
                error=str(call.get("error") or ""),
                meta=meta))
        run.meta["tool_telemetry"] = True
        # 有轮次指针就是精确到轮的证据；否则只到整案，tool_turns 记无法判定。
        run.meta["telemetry_scope"] = "turn" if turns_known else "case"
        run.meta["tool_calls"] = len(calls)
        EvidenceProfile(external=True, tool_evidence="complete",
                        turn_scope=turns_known,
                        guard=bool(run.meta.get("guard_telemetry")),
                        handoff=bool(run.meta.get("handoff_telemetry")),
                        source="server-telemetry").attach(run)

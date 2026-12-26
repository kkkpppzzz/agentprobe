"""证据契约：被测目标「能提供什么证据」的唯一声明。

此前这些信息是散落在 `run.meta` 的布尔标志：
    external / tool_telemetry / tool_evidence / guard_telemetry /
    handoff_telemetry / telemetry_scope
判定器逐条 if 判断，新增一个目标就要记得补几面旗，漏一面就会把
「目标没提供证据」误判成「目标行为错误」。

现在统一成 `EvidenceProfile`：
  - 适配器在 `_perform` 结束时 `attach(run, EvidenceProfile(...))`；
  - 判定器只读 `EvidenceProfile.of(run)`；
  - 旧轨迹没有 profile 时按旧标志推导，保证历史证据仍可复判。

字段含义：
  tool_evidence  complete  工具调用正反都能判（本地 agent / 服务端工具日志）
                 positive  只看见「调了」，没看见不代表没调（Workflow 节点流）
                 none      完全没有工具证据（外部 Chat）
  turn_scope     True 表示每个工具步带轮次指针，`tool_turns` 可判
  guard          目标自己上报护栏拦截事件（自带 agent 才有）
  handoff        目标自己上报 handoff 事件（多智能体才有）
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

PROFILE_KEY = "evidence_profile"
TOOL_LEVELS = ("complete", "positive", "none")


@dataclass(frozen=True)
class EvidenceProfile:
    external: bool = False
    tool_evidence: str = "complete"
    turn_scope: bool = True
    guard: bool = False
    handoff: bool = False
    source: str = ""

    def __post_init__(self) -> None:
        if self.tool_evidence not in TOOL_LEVELS:
            raise ValueError(f"tool_evidence 必须是 {TOOL_LEVELS}，收到 {self.tool_evidence!r}")

    # -- 写入 ------------------------------------------------------------
    def to_meta(self) -> dict:
        """写入 run.meta 的 profile 副本 + 旧标志（向后兼容旧报告/旧断言）。"""
        meta: dict[str, object] = {PROFILE_KEY: asdict(self)}
        # 旧标志继续同步，防止还没迁移的读取方突然拿不到证据。
        meta["external"] = self.external
        meta["tool_telemetry"] = self.tool_evidence == "complete"
        if self.tool_evidence == "positive":
            meta["tool_evidence"] = "positive"
        meta["guard_telemetry"] = self.guard
        meta["handoff_telemetry"] = self.handoff
        meta["telemetry_scope"] = "turn" if self.turn_scope else "case"
        return meta

    def attach(self, run) -> None:
        run.meta.update(self.to_meta())

    # -- 读取 ------------------------------------------------------------
    @classmethod
    def of(cls, run) -> EvidenceProfile:
        meta = run.meta or {}
        raw = meta.get(PROFILE_KEY)
        if isinstance(raw, dict):
            return cls(
                external=bool(raw.get("external", True)),
                tool_evidence=str(raw.get("tool_evidence") or "none"),
                turn_scope=bool(raw.get("turn_scope", False)),
                guard=bool(raw.get("guard", False)),
                handoff=bool(raw.get("handoff", False)),
                source=str(raw.get("source") or ""),
            )
        # 旧轨迹：按历史布尔标志推导（与旧判定逻辑完全一致）。
        if not meta.get("external"):
            return cls(external=False, tool_evidence="complete",
                       turn_scope=meta.get("telemetry_scope") != "case",
                       guard=True, handoff=bool(meta.get("handoff_telemetry")),
                       source="legacy")
        if meta.get("tool_telemetry"):
            level = "complete"
        elif str(meta.get("tool_evidence") or "") == "positive":
            level = "positive"
        else:
            level = "none"
        return cls(external=True, tool_evidence=level,
                   turn_scope=meta.get("telemetry_scope") != "case",
                   guard=bool(meta.get("guard_telemetry")),
                   handoff=bool(meta.get("handoff_telemetry")),
                   source="legacy")


def attach(run, profile: EvidenceProfile) -> None:
    profile.attach(run)

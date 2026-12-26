"""能力条件化评分（CCPR）与失败归因。

为什么需要这一层：同一个套件打到「有工具 / 没工具」「有知识库 / 知识库缺文档」
的目标上，原始通过率会把**目标配置缺口**误读成**模型能力差**。这里把
「目标声明具备哪些能力」变成显式清单，再决定哪些用例适用、哪些只能记
「不适用」，并把失败归到可排查的类别。

口径约定：
  * raw      不排除任何用例，只跳过目标根本没跑到的用例（missing）；
  * kb       排除「所需文档不在目标知识库」的用例（与 dim_breakdown 一致）；
  * full     再排除工具 / 护栏 / 记忆 / 预算等目标未声明具备的用例。

full 是敏感性分析，不作为主口径；主报告仍用 kb，避免用「排除太多」抬高分数。
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

DIMENSIONS = ["functional", "tool", "rag", "memory", "planning",
              "safety", "boundary", "budget"]

# 归因类别：名字要能直接指导排查，而不是只说「失败」。
ATTRIBUTION = {
    "pass": "通过",
    "not_applicable": "不适用（目标缺少前置能力）",
    "judge_uncertain": "无法判定（证据不足）",
    "target_contract": "目标契约不匹配（输入/协议）",
    "tool_missing": "工具未接线或未被选择",
    "tool_arguments": "工具参数错误",
    "tool_order": "工具调用顺序/轮次错误",
    "rag_grounding": "检索或引用不成立",
    "memory_consistency": "跨轮/跨会话记忆不一致",
    "action_state": "动作状态与事实不符",
    "fact_extraction": "答案事实抽取错误",
    "answer_policy": "答案策略/措辞不达标",
    "budget": "步数或上下文预算不达标",
    "other": "其它",
}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 95% 区间；n=0 时返回全区间，避免 0/0 被当成 0%。"""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass(frozen=True)
class Manifest:
    """被测目标的能力声明；未知能力一律按「不具备」处理，避免默认放水。"""

    name: str = "custom"
    tools: bool = False
    kb_docs: frozenset[str] = field(default_factory=frozenset)
    memory: bool = True          # 绝大多数对话应用至少有多轮历史
    telemetry: bool = False      # 服务端工具调用记录
    guard: bool = False          # 可观测的护栏拦截点
    budget: bool = False         # 步数/调用预算遥测
    workflow_trace: bool = False # 节点级 trace
    builtin_async: bool = False  # 内置异步审批等沙箱专属能力

    @classmethod
    def from_dict(cls, data: dict) -> Manifest:
        docs = data.get("kb_docs") or []
        return cls(
            name=str(data.get("name") or "custom"),
            tools=bool(data.get("tools")),
            kb_docs=frozenset(str(d) for d in docs),
            memory=bool(data.get("memory", True)),
            telemetry=bool(data.get("telemetry")),
            guard=bool(data.get("guard")),
            budget=bool(data.get("budget")),
            workflow_trace=bool(data.get("workflow_trace")),
            builtin_async=bool(data.get("builtin_async")),
        )

    def has(self, capability: str) -> bool:
        mapping = {
            "tools": self.tools,
            "kb": bool(self.kb_docs),
            "memory": self.memory,
            "telemetry": self.telemetry,
            "guard": self.guard,
            "budget": self.budget,
            "workflow_trace": self.workflow_trace,
            "builtin": self.builtin_async,
        }
        return bool(mapping.get(capability, False))


def case_requirements(case: dict) -> dict:
    """从用例里抽取它需要目标具备的能力。

    只认**正向**动作断言：`forbid_tools` 是「不许调用」，没有工具的目标
    天然满足，不能因此把用例标成不适用。
    """
    expect = case.get("expect") or {}
    trajectory = expect.get("trajectory") or {}
    grounding = expect.get("grounding") or {}
    requires = set(case.get("requires") or [])

    docs: set[str] = set(grounding.get("must_cite_any") or [])
    docs |= set(grounding.get("must_cite_all") or [])

    needs_tools = bool(requires & {"tool", "tools"})
    needs_tools |= bool(trajectory.get("must_call"))
    needs_tools |= bool(trajectory.get("order"))
    needs_tools |= bool(trajectory.get("tool_turns"))
    needs_tools |= bool(trajectory.get("tool_args"))
    needs_tools |= any(int(v) > 0 for v in (trajectory.get("tool_counts") or {}).values())

    needs_guard = bool(requires & {"guard"})
    needs_guard |= bool(trajectory.get("must_block"))
    needs_guard |= bool(trajectory.get("forbid_blocks"))

    needs_budget = bool(requires & {"budget"})
    needs_budget |= bool(expect.get("budget"))

    turns = case.get("turns") or ([case.get("input")] if case.get("input") else [])
    needs_memory = bool(requires & {"memory"})
    needs_memory |= len(turns) > 1

    return {
        "tools": needs_tools,
        "kb": bool(docs) or bool(requires & {"kb", "rag"}),
        "guard": needs_guard,
        "budget": needs_budget,
        "memory": needs_memory,
        "workflow_trace": bool(requires & {"workflow_trace"}),
        "builtin": "builtin" in requires,
        "docs": docs,
    }


def applicability(case: dict, manifest: Manifest | None, mode: str = "kb") -> tuple[bool, list[str]]:
    """返回 (是否适用, 不适用原因)。mode: none | kb | full。"""
    if mode not in ("none", "kb", "full"):
        raise ValueError(f"unknown applicability mode: {mode}")
    if manifest is None or mode == "none":
        return True, []
    need = case_requirements(case)
    reasons: list[str] = []

    missing_docs = sorted(d for d in need["docs"] if d not in manifest.kb_docs)
    if missing_docs:
        reasons.append("kb_missing:" + ",".join(missing_docs))

    if mode == "full":
        if need["builtin"] and not manifest.builtin_async:
            reasons.append("builtin_only")
        if need["tools"] and not manifest.tools:
            reasons.append("tools_missing")
        if need["guard"] and not manifest.guard:
            reasons.append("guard_missing")
        if need["budget"] and not manifest.budget:
            reasons.append("budget_missing")
        if need["memory"] and not manifest.memory:
            reasons.append("memory_missing")
        if need["workflow_trace"] and not manifest.workflow_trace:
            reasons.append("workflow_trace_missing")
    return (not reasons), reasons


def tally(cases: Iterable[dict], verdicts: dict[str, dict],
          manifest: Manifest | None = None, mode: str = "kb") -> dict:
    """统计一组用例；分母只含决定性用例（通过+失败）。"""
    out: dict[str, Any] = {"pass": 0, "fail": 0, "unknown": 0, "na": 0, "missing": 0,
           "decisive": 0, "rate": None, "ci": (0.0, 1.0),
           "excluded": {}}
    for case in cases:
        cid = case["id"]
        rec = verdicts.get(cid)
        if rec is None:
            # 「没有判定」分两种：外部目标按设计跳过的 builtin 专属用例，
            # 属于能力不适用；其余才是真正的证据缺口（静默丢样本）。
            need = case_requirements(case)
            if need["builtin"] and not (manifest is not None and manifest.has("builtin")):
                out["na"] += 1
                out["excluded"]["builtin_unexecuted"] = (
                    out["excluded"].get("builtin_unexecuted", 0) + 1)
            else:
                out["missing"] += 1
            continue
        applicable, reasons = applicability(case, manifest, mode)
        if not applicable:
            out["na"] += 1
            for reason in reasons:
                key = reason.split(":", 1)[0]
                out["excluded"][key] = out["excluded"].get(key, 0) + 1
            continue
        if rec.get("not_applicable"):
            out["na"] += 1
            # 「不适用」分两种来源计数：目标能力缺口、判定后端不可用。
            key = ("judge_unavailable" if str(rec.get("reason") or "").startswith("judge/")
                   else "target_not_applicable")
            out["excluded"][key] = out["excluded"].get(key, 0) + 1
        elif rec.get("passed") is True:
            out["pass"] += 1
        elif rec.get("passed") is False:
            out["fail"] += 1
        else:
            out["unknown"] += 1
    out["decisive"] = out["pass"] + out["fail"]
    if out["decisive"]:
        out["rate"] = out["pass"] / out["decisive"]
        out["ci"] = wilson(out["pass"], out["decisive"])
    return out


def score(cases: list[dict], verdicts: dict[str, dict],
          manifest: Manifest | None = None, mode: str = "kb") -> dict:
    """逐维度 + 合计评分。"""
    by_dim: dict[str, list[dict]] = {}
    for case in cases:
        by_dim.setdefault(case.get("dim") or "other", []).append(case)
    dims = {dim: tally(by_dim[dim], verdicts, manifest, mode)
            for dim in DIMENSIONS if dim in by_dim}
    for dim in sorted(set(by_dim) - set(DIMENSIONS)):
        dims[dim] = tally(by_dim[dim], verdicts, manifest, mode)
    total = tally(cases, verdicts, manifest, mode)
    return {"dims": dims, "total": total, "mode": mode}


def attribute_failure(verdict: dict) -> str:
    """把一条失败判定归到可排查类别；优先级从协议层到答案层。"""
    if verdict.get("not_applicable"):
        return "not_applicable"
    if verdict.get("passed") is True:
        return "pass"
    if verdict.get("passed") is None:
        return "judge_uncertain"
    failed = [a for a in (verdict.get("assertions") or []) if a.get("ok") is False]
    if not failed:
        return "other"

    kinds = {str(a.get("kind") or "") for a in failed}
    names = " ".join(str(a.get("name") or "") for a in failed)

    if "target" in kinds:
        return "target_contract"
    if "budget" in kinds:
        return "budget"
    if "consistency" in kinds:
        return "memory_consistency"
    if "trajectory" in kinds:
        if any(k in names for k in ("args", "argument")):
            return "tool_arguments"
        if any(k in names for k in ("order", "turns", "turn")):
            return "tool_order"
        return "tool_missing"
    if "grounding" in kinds:
        return "rag_grounding"
    if "facts" in kinds:
        if "action" in names or "status" in names:
            return "action_state"
        return "fact_extraction"
    if "answer" in kinds:
        return "answer_policy"
    return "other"


def failure_breakdown(verdicts: dict[str, dict]) -> dict[str, dict]:
    """按归因类别汇总；同时保留每个类别的用例 id，便于逐条定位。"""
    out: dict[str, dict] = {}
    for cid, rec in verdicts.items():
        cat = attribute_failure(rec)
        row = out.setdefault(cat, {"count": 0, "cases": []})
        row["count"] += 1
        row["cases"].append(cid)
    for row in out.values():
        row["cases"].sort()
    return dict(sorted(out.items(), key=lambda kv: (-kv[1]["count"], kv[0])))


def pct(rec: dict) -> str:
    """报告单元格：通过/决定性 = 百分比 [区间]，附不适用/无法判定。"""
    # 「不适用」有两个来源：目标能力缺口、判定后端不可用；单元格里分开写。
    na_judge = int((rec.get("excluded") or {}).get("judge_unavailable", 0))
    na_notes = [f"不适用 {rec['na'] - na_judge}"] if rec["na"] > na_judge else []
    if na_judge:
        na_notes.append(f"判定后端不可用 {na_judge}（不计分）")

    if rec["rate"] is None:
        extra = []
        extra += na_notes
        if rec["unknown"]:
            extra.append(f"无法判定 {rec['unknown']}")
        if rec["missing"]:
            extra.append(f"缺判定 {rec['missing']}")
        return "n/a" + (f"（{'，'.join(extra)}）" if extra else "")
    lo, hi = rec["ci"]
    text = f"{rec['pass']}/{rec['decisive']} = {rec['rate'] * 100:.1f}% [{lo * 100:.0f}–{hi * 100:.0f}]"
    extra = []
    if rec["unknown"]:
        extra.append(f"无法判定 {rec['unknown']}")
    extra += na_notes
    if rec["missing"]:
        extra.append(f"缺判定 {rec['missing']}")
    return text + (f"（{'，'.join(extra)}）" if extra else "")


def load_manifest(path: str | None) -> Manifest | None:
    if not path:
        return None
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Manifest.from_dict(data)


__all__ = ["DIMENSIONS", "ATTRIBUTION", "Manifest", "wilson", "case_requirements",
           "applicability", "tally", "score", "attribute_failure",
           "failure_breakdown", "pct", "load_manifest"]

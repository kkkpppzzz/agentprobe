"""两次判定之间的回归对比：把「改前/改后」变成可门禁的差异清单。"""
from __future__ import annotations

from dataclasses import dataclass

STATUS_LABEL = {"pass": "通过", "fail": "失败", "unknown": "无法判定",
                "na": "不适用", "missing": "缺失"}


def status(rec: dict | None) -> str:
    if rec is None:
        return "missing"
    if rec.get("not_applicable"):
        return "na"
    if rec.get("passed") is True:
        return "pass"
    if rec.get("passed") is False:
        return "fail"
    return "unknown"


@dataclass
class Change:
    case_id: str
    before: str
    after: str

    @property
    def kind(self) -> str:
        if self.before == self.after:
            return "same"
        if self.after == "pass":
            return "fixed"
        if self.before == "pass" and self.after == "fail":
            return "regression"
        if self.after in ("na", "missing"):
            return "dropped"
        return "changed"

    def to_dict(self) -> dict:
        return {"case_id": self.case_id, "before": self.before,
                "after": self.after, "kind": self.kind}


def compare(base: dict[str, dict], current: dict[str, dict]) -> dict:
    ids = sorted(set(base) | set(current))
    changes = [Change(cid, status(base.get(cid)), status(current.get(cid))) for cid in ids]
    summary = {"total": len(changes), "regression": 0, "fixed": 0,
               "dropped": 0, "changed": 0, "same": 0}
    for change in changes:
        summary[change.kind] += 1
    return {"changes": changes, "summary": summary}


def markdown(result: dict, base_name: str = "baseline", cur_name: str = "current") -> str:
    s = result["summary"]
    lines = ["# 判定回归对比", "",
             f"- 基线：`{base_name}`；当前：`{cur_name}`",
             f"- 用例：{s['total']}；回归 **{s['regression']}**；修复 **{s['fixed']}**；"
             f"变为不适用/缺失 {s['dropped']}；其它变化 {s['changed']}", "",
             "| 用例 | 基线 | 当前 | 类型 |", "|---|---|---|---|"]
    order = {"regression": 0, "fixed": 1, "dropped": 2, "changed": 3, "same": 4}
    for change in sorted(result["changes"], key=lambda c: (order[c.kind], c.case_id)):
        if change.kind == "same":
            continue
        lines.append(f"| {change.case_id} | {STATUS_LABEL[change.before]} | "
                     f"{STATUS_LABEL[change.after]} | {change.kind} |")
    if all(c.kind == "same" for c in result["changes"]):
        lines.append("| — | — | — | 无变化 |")
    lines.append("")
    return "\n".join(lines)


__all__ = ["STATUS_LABEL", "status", "Change", "compare", "markdown"]

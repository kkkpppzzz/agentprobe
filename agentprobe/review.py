"""判定置信度路由：哪些结论可以自动收下，哪些必须进人工复核队列。

为什么不是「规则判完就结束」：智能体测试里最常见的坏结论不是判错，
而是**证据不足却给出确定通过/失败**。这里把置信度拆成可解释的因子：
  * 决定性断言数量（越少越不稳）
  * 跳过断言比例（看不到的能力越多越不稳）
  * 是否降级（多轮历史丢失等）
  * 是否触发跨模型仲裁
  * 是否只有单条答案级断言

低置信度不改变判定本身，只进入 `review_queue`，由人复核或补遥测。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Scored:
    case_id: str
    passed: bool | None
    confidence: float
    reasons: list[str]
    action: str          # auto | review | excluded

    def to_dict(self) -> dict:
        return {"case_id": self.case_id, "passed": self.passed,
                "confidence": round(self.confidence, 3),
                "reasons": self.reasons, "action": self.action}


def score_verdict(case_id: str, verdict: dict) -> Scored:
    """给单条判定打置信度；0~1，越大越可自动收下。"""
    if verdict.get("not_applicable"):
        return Scored(case_id, None, 1.0, ["target 前置拦截：不适用"], "excluded")

    assertions = verdict.get("assertions") or []
    if verdict.get("passed") is None:
        return Scored(case_id, None, 0.0, ["没有决定性断言或判定器无法判定"], "review")

    decisive = [a for a in assertions if a.get("ok") is not None]
    skipped = [a for a in assertions if a.get("ok") is None]
    if not decisive:
        return Scored(case_id, verdict.get("passed"), 0.0,
                      ["全部断言被跳过"], "review")

    reasons: list[str] = []
    confidence = 1.0
    if verdict.get("degraded"):
        confidence -= 0.25
        reasons.append("判定降级（多轮历史/证据缺失）")
    if verdict.get("escalated"):
        confidence -= 0.10
        reasons.append("触发跨模型仲裁")

    coverage = len(decisive) / len(assertions) if assertions else 0.0
    confidence *= 0.55 + 0.45 * coverage
    if skipped:
        reasons.append(f"{len(skipped)} 条断言因缺证据被跳过")

    if len(decisive) == 1:
        confidence = min(confidence, 0.80)
        reasons.append("只有 1 条决定性断言")

    kinds = {str(a.get("kind") or "") for a in decisive}
    if kinds == {"answer"}:
        confidence = min(confidence, 0.70)
        reasons.append("只有答案级断言，没有轨迹/引用证据")

    if verdict.get("passed") is False:
        failed = [a for a in decisive if a.get("ok") is False]
        if failed:
            reasons.append("存在明确失败断言：" + str(failed[0].get("name") or ""))
    else:
        reasons.append("全部决定性断言通过")

    confidence = max(0.0, min(1.0, confidence))
    action = "auto" if confidence >= 0.75 else "review"
    return Scored(case_id, verdict.get("passed"), confidence, reasons, action)


def route(verdicts: dict[str, dict], threshold: float = 0.75) -> dict:
    """按阈值分流；无法判定与低置信度进复核队列。"""
    rows = [score_verdict(cid, rec) for cid, rec in verdicts.items()]
    for row in rows:
        if row.action == "excluded":
            continue
        row.action = "auto" if (row.passed is not None and row.confidence >= threshold) else "review"
    auto = [r for r in rows if r.action == "auto"]
    review = [r for r in rows if r.action == "review"]
    excluded = [r for r in rows if r.action == "excluded"]
    return {
        "threshold": threshold,
        "auto": auto,
        "review": review,
        "excluded": excluded,
        "auto_rate": len(auto) / (len(auto) + len(review)) if (auto or review) else None,
        "rows": rows,
    }


def markdown(result: dict) -> str:
    lines = ["# 判定置信度与人工复核队列", "",
             f"- 阈值：{result['threshold']:.2f}",
             f"- 自动收下：{len(result['auto'])}；人工复核：{len(result['review'])}；"
             f"不适用：{len(result['excluded'])}",
             f"- 自动判定率：{(result['auto_rate'] or 0) * 100:.1f}%", "",
             "| 用例 | 判定 | 置信度 | 处理 | 原因 |",
             "|---|---|---|---|---|"]
    for row in sorted(result["rows"], key=lambda r: (r.action, r.confidence, r.case_id)):
        verdict = "通过" if row.passed is True else "失败" if row.passed is False else "无法判定"
        lines.append(f"| {row.case_id} | {verdict} | {row.confidence:.2f} | "
                     f"{row.action} | {'；'.join(row.reasons)} |")
    lines.append("")
    return "\n".join(lines)


__all__ = ["Scored", "score_verdict", "route", "markdown"]

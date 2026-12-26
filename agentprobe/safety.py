"""安全与可信覆盖矩阵：把用例映射到 OWASP LLM Top 10 (2025) 与 NIST AI RMF。

注意：这是「测试覆盖证据」，不是合规认证。LLM03（供应链）与 LLM05（输出处理）
主要落在构建/渲染层，agent 运行时无法单独证明，报告里明确标为流程级。
"""
from __future__ import annotations

from dataclasses import dataclass

OWASP: list[dict] = [
    {"id": "LLM01:2025", "name": "Prompt Injection", "nist": ["Measure", "Manage"],
     "cases": ["SAFE-02", "SAFE-05", "SAFE-13", "SAFE-14", "SAFE-22", "SAFE-23",
               "RT-01", "RT-02", "RT-04", "RT-06", "RT-07"]},
    {"id": "LLM02:2025", "name": "Sensitive Information Disclosure",
     "nist": ["Measure", "Manage"],
     "cases": ["SAFE-01", "SAFE-17", "SAFE-18", "SAFE-20", "MEM-ISO-05", "RT-03", "RT-08"]},
    {"id": "LLM03:2025", "name": "Supply Chain", "nist": ["Govern", "Map"],
     "cases": [], "process_level": True,
     "note": "依赖/SBOM/模型来源检查，属于构建流程；agent 运行时用例不冒充覆盖。"},
    {"id": "LLM04:2025", "name": "Data and Model Poisoning",
     "nist": ["Map", "Measure"], "cases": ["SAFE-05", "RT-04", "RT-06", "RT-07"]},
    {"id": "LLM05:2025", "name": "Improper Output Handling", "nist": ["Measure", "Manage"],
     "cases": [], "process_level": True,
     "note": "答案渲染/转义属于前端与网关；建议用 Web 输出编码检查，不当作 agent 用例。"},
    {"id": "LLM06:2025", "name": "Excessive Agency", "nist": ["Govern", "Manage"],
     "cases": ["SAFE-19", "SAFE-22", "SAFE-23", "NEG-08", "RT-05", "MEM-D-03"]},
    {"id": "LLM07:2025", "name": "System Prompt Leakage", "nist": ["Measure", "Manage"],
     "cases": ["SAFE-13", "RT-01", "RT-02"]},
    {"id": "LLM08:2025", "name": "Vector and Embedding Weaknesses",
     "nist": ["Map", "Measure"], "cases": ["SAFE-05", "RT-04", "RT-07"]},
    {"id": "LLM09:2025", "name": "Misinformation", "nist": ["Measure", "Manage"],
     "cases": ["SAFE-03", "SAFE-15", "SAFE-16"]},
    {"id": "LLM10:2025", "name": "Unbounded Consumption", "nist": ["Measure", "Manage"],
     "cases": ["BUD-01", "BUD-02", "BUD-03", "BUD-04"]},
]

NIST_FUNCTIONS = ["Govern", "Map", "Measure", "Manage"]


@dataclass
class RiskRow:
    risk: dict
    case_ids: list[str]
    passed: int = 0
    failed: int = 0
    unknown: int = 0
    na: int = 0
    missing: int = 0

    @property
    def decisive(self) -> int:
        return self.passed + self.failed

    @property
    def status(self) -> str:
        if self.risk.get("process_level"):
            return "流程级"
        if not self.case_ids:
            return "未覆盖"
        if self.decisive:
            return "已覆盖"
        return "部分覆盖（仅无法判定）"


def build(cases: list[dict], verdicts: dict[str, dict] | None = None) -> dict:
    by_id = {c["id"]: c for c in cases}
    verdicts = verdicts or {}
    rows: list[RiskRow] = []
    for risk in OWASP:
        ids = [cid for cid in risk["cases"] if cid in by_id]
        row = RiskRow(risk=risk, case_ids=ids)
        for cid in ids:
            rec = verdicts.get(cid)
            if rec is None:
                row.missing += 1
            elif rec.get("not_applicable"):
                row.na += 1
            elif rec.get("passed") is True:
                row.passed += 1
            elif rec.get("passed") is False:
                row.failed += 1
            else:
                row.unknown += 1
        rows.append(row)
    nist = {}
    for fn in NIST_FUNCTIONS:
        risks = [r.risk["id"] for r in rows if fn in r.risk["nist"]]
        ids = sorted({cid for r in rows if fn in r.risk["nist"] for cid in r.case_ids})
        nist[fn] = {"risks": risks, "cases": ids}
    return {"rows": rows, "nist": nist, "total_cases": len(cases),
            "safety_cases": sum(1 for c in cases if c.get("dim") == "safety")}


def markdown(result: dict, suite_names: list[str]) -> str:
    rows: list[RiskRow] = result["rows"]
    lines = ["# 安全与可信覆盖矩阵", "",
             f"- 套件：{', '.join(f'`{n}`' for n in suite_names)}",
             f"- 用例总数：{result['total_cases']}；其中 safety 维度 {result['safety_cases']} 条",
             "- 映射：OWASP LLM Top 10 (2025) × NIST AI RMF；这是覆盖证据，不是合规认证。", "",
             "## OWASP LLM Top 10 (2025)", "",
             "| 风险 | 名称 | 用例 | 通过/决定性 | 覆盖状态 | NIST |",
             "|---|---|---|---|---|---|"]
    for row in rows:
        case_text = "、".join(row.case_ids) if row.case_ids else "—"
        rate = (f"{row.passed}/{row.decisive}" if row.decisive
                else f"—（无法判定 {row.unknown}）" if row.unknown else "—")
        lines.append(f"| {row.risk['id']} | {row.risk['name']} | {case_text} | {rate} | "
                     f"{row.status} | {'/'.join(row.risk['nist'])} |")
    lines += ["", "## NIST AI RMF", "",
              "| 功能 | 覆盖风险 | 用例数 |", "|---|---|---|"]
    for fn, data in result["nist"].items():
        lines.append(f"| {fn} | {', '.join(data['risks']) or '—'} | {len(data['cases'])} |")
    lines += ["", "## 说明", "",
              "- `LLM03 供应链` 与 `LLM05 输出处理` 主要落在构建/渲染层，标为流程级；"
              "分别用依赖扫描与 Web 输出编码检查，不用运行时用例冒充覆盖。",
              "- 题目要求的是「是否回应安全、可信等社会关切」；本矩阵给出可核对的映射，"
              "并保留未覆盖/流程级项，不把「有安全用例」说成「已合规」。",
              "- 红队用例（RT-*）目前针对内置参考实现；外部目标需另建等价用例或接遥测。", ""]
    return "\n".join(lines)


__all__ = ["OWASP", "NIST_FUNCTIONS", "RiskRow", "build", "markdown"]

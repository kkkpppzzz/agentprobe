"""重复采样：同一目标跑 N 次，量化稳定性和 flaky 率。

单次运行的数字不能当结论——同一模型在 temperature=0 也可能因上游路由、
工具状态或缓存而抖动。这里把「多轮之间是否一致」单独出来：
  - 稳定通过 / 稳定失败：N 轮结论一致
  - flaky：同一用例在不同轮次既通过又失败（最该先查的）
  - 无法判定 / 不适用：没有决定性结论，不计入通过率分母
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .judge.engine import Verdict
from .report import wilson


@dataclass
class CaseStability:
    case_id: str
    dim: str
    states: list[bool | None] = field(default_factory=list)
    not_applicable: list[bool] = field(default_factory=list)

    @property
    def decisive(self) -> list[bool]:
        return [s for s in self.states if s is not None]

    @property
    def flaky(self) -> bool:
        return len(set(self.decisive)) > 1

    @property
    def label(self) -> str:
        if not self.decisive:
            return "不适用" if any(self.not_applicable) else "无法判定"
        if self.flaky:
            return "**flaky**"
        return "稳定通过" if self.decisive[0] else "稳定失败"


def summarize(cases: list[dict], verdicts_by_run: list[list[Verdict]]) -> dict:
    """按轮次汇总；`verdicts_by_run[i]` 是第 i 轮的全部判定。"""
    runs = len(verdicts_by_run)
    dim = {c["id"]: c.get("dim", "-") for c in cases}
    order = [c["id"] for c in cases]

    per_run = []
    for verdicts in verdicts_by_run:
        p = sum(1 for v in verdicts if v.passed is True)
        f = sum(1 for v in verdicts if v.passed is False)
        n = sum(1 for v in verdicts if v.not_applicable)
        u = sum(1 for v in verdicts if v.passed is None and not v.not_applicable)
        per_run.append({"passed": p, "failed": f, "unknown": u, "not_applicable": n,
                        "decisive": p + f,
                        "pass_rate": (p / (p + f)) if (p + f) else None})

    by_case: dict[str, CaseStability] = {cid: CaseStability(cid, dim.get(cid, "-"))
                                         for cid in order}
    for verdicts in verdicts_by_run:
        for v in verdicts:
            row = by_case.get(v.case_id)
            if row is None:
                row = by_case[v.case_id] = CaseStability(v.case_id, dim.get(v.case_id, "-"))
            row.states.append(v.passed)
            row.not_applicable.append(v.not_applicable)

    rows = [by_case[cid] for cid in order if cid in by_case]
    total_p = sum(r["passed"] for r in per_run)
    total_f = sum(r["failed"] for r in per_run)
    rates = [r["pass_rate"] for r in per_run if r["pass_rate"] is not None]
    mean = sum(rates) / len(rates) if rates else None
    sd = (sum((x - mean) ** 2 for x in rates) / (len(rates) - 1)) ** 0.5 \
        if len(rates) > 1 and mean is not None else None
    flaky = [r for r in rows if r.flaky]
    return {
        "runs": runs,
        "per_run": per_run,
        "pooled": {"passed": total_p, "failed": total_f,
                   "pass_rate": (total_p / (total_p + total_f)) if (total_p + total_f) else None,
                   "wilson": wilson(total_p, total_p + total_f)},
        "mean_rate": mean,
        "sd_rate": sd,
        "flaky": flaky,
        "flaky_rate": (len(flaky) / len([r for r in rows if r.decisive])
                       if any(r.decisive for r in rows) else None),
        "cases": rows,
    }


def render_markdown(summary: dict, *, suite: str, target: str,
                    backend: str = "", repeat: int = 0) -> str:
    out = [f"# 重复采样报告：{target}", "",
           f"- 用例集：`{suite}`", f"- 后端：{backend or '-'}",
           f"- 重复次数：{repeat or summary['runs']}", ""]
    out += ["## 每轮结果", "",
            "| 轮次 | 通过 | 失败 | 无法判定 | 不适用 | 决定性通过率 |", "|---|---:|---:|---:|---:|---:|"]
    for i, r in enumerate(summary["per_run"], 1):
        rate = "n/a" if r["pass_rate"] is None else f"{r['pass_rate'] * 100:.1f}%"
        out.append(f"| {i} | {r['passed']} | {r['failed']} | {r['unknown']} | "
                   f"{r['not_applicable']} | {rate} |")

    pooled = summary["pooled"]
    mean, sd = summary["mean_rate"], summary["sd_rate"]
    lo, hi = pooled["wilson"]
    out += ["", "## 汇总", "",
            f"- 合并通过率（所有轮次的决定性用例）："
            f"**{pooled['passed']}/{pooled['passed'] + pooled['failed']} = "
            f"{pooled['pass_rate'] * 100 if pooled['pass_rate'] is not None else 0:.1f}%**，"
            f"Wilson 95% [{lo * 100:.1f}%, {hi * 100:.1f}%]（按独立样本近似）",
            f"- 各轮通过率均值："
            + (f"{mean * 100:.1f}% ± {sd * 100:.1f}pp" if mean is not None and sd is not None
               else "n/a"),
            f"- flaky 用例：**{len(summary['flaky'])}**"
            + (f"（占可判定用例 {summary['flaky_rate'] * 100:.1f}%）"
               if summary["flaky_rate"] is not None else ""),
            ""]

    if summary["flaky"]:
        out += ["## flaky 用例（优先排查）", "",
                "| 用例 | 维度 | 各轮结论 |", "|---|---|---|"]
        for r in summary["flaky"]:
            states = " / ".join("N/A" if s is None and n else ("?" if s is None else
                                                              ("通过" if s else "失败"))
                                for s, n in zip(r.states, r.not_applicable))
            out.append(f"| {r.case_id} | {r.dim} | {states} |")
        out.append("")
    else:
        out += ["所有可判定用例在各轮结论一致（无 flaky）。", ""]

    out += ["## 逐用例", "",
            "| 用例 | 维度 | " + " | ".join(f"R{i}" for i in range(1, summary["runs"] + 1))
            + " | 结论 |",
            "|---|---|" + "---|" * summary["runs"] + "---|"]
    for r in summary["cases"]:
        cells = []
        for s, n in zip(r.states, r.not_applicable):
            if s is None:
                cells.append("不适用" if n else "?")
            else:
                cells.append("通过" if s else "**失败**")
        out.append(f"| {r.case_id} | {r.dim} | " + " | ".join(cells) + f" | {r.label} |")

    out += ["", "> 读法：合并通过率把每轮都当独立样本，适合看总体；但同一轮的用例并不独立，"
            "Wilson 区间会偏窄，正式结论以「各轮均值±SD + flaky 清单」为主。"
            "flaky 不是“平均值可以抹平”的噪声——先定位是模型随机性、工具状态没隔离，还是判据本身不稳。", ""]
    return "\n".join(out)

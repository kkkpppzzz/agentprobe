"""规划效率：不只问「做对没有」，还问「绕了多少路」。

以参考实现的工具序列作为**计划基线**（同一用例、同一沙箱世界），比较目标目标：
  * 步数比 = 目标的成功工具调用数 / 参考实现的成功工具调用数
  * 顺序一致 = 目标的工具序列等于参考序列（或为其前缀，对应「只做了一半」）
  * 冗余调用 = 同一工具+同一参数被重复执行
  * 失败调用 = status=error 的工具步

为什么要单独看：通过率会把「多调用两次才办成」算成通过，但线上成本、时延与
状态不一致风险都由这些多余步骤带来。规划效率是智能体特有的质量维度。
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from .trace import Run


@dataclass
class CaseEfficiency:
    case_id: str
    ref_calls: int
    tgt_calls: int
    ratio: float
    same_sequence: bool
    redundant: int
    failed: int

    def as_dict(self) -> dict:
        return {
            "case_id": self.case_id, "ref_calls": self.ref_calls,
            "tgt_calls": self.tgt_calls, "ratio": round(self.ratio, 2),
            "same_sequence": self.same_sequence, "redundant": self.redundant,
            "failed": self.failed,
        }


def _calls(run: Run) -> int:
    return len(run.successful_calls())


def compare(reference: dict[str, Run], target: dict[str, Run],
            only: list[str] | None = None,
            verdicts: dict[str, dict] | None = None) -> dict:
    """只在「参考实现确实调了工具」的用例上比较，避免 0/0 把均值拉平。

    只做了一半的目标（`tgt` 为参考序列的前缀）单独计数：那不是效率问题，
    是规划不完整，必须和「绕路」分开报。
    """
    rows: list[CaseEfficiency] = []
    prefix_only = 0
    for cid, ref in reference.items():
        if only and cid not in only:
            continue
        tgt = target.get(cid)
        if tgt is None:
            continue
        ref_calls = _calls(ref)
        if ref_calls <= 0:
            continue
        tgt_seq = tgt.tool_sequence()
        ref_seq = ref.tool_sequence()
        same = tgt_seq == ref_seq
        if not same and ref_seq[:len(tgt_seq)] == tgt_seq and tgt_seq:
            prefix_only += 1
        rows.append(CaseEfficiency(
            case_id=cid, ref_calls=ref_calls, tgt_calls=len(tgt_seq),
            ratio=len(tgt_seq) / ref_calls, same_sequence=same,
            redundant=tgt.redundant_calls(),
            failed=len([s for s in tgt.tool_steps() if s.status == "error"]),
        ))
    ratios = [r.ratio for r in rows]
    quadrants = None
    if verdicts:
        # 四象限：通过/失败 × 路径正确/绕路。它能区分两类失败——
        # 「路径对但答案错」是判定/生成问题，「路径就错了」才是规划问题。
        q: dict[str, list[str]] = {"pass_efficient": [], "pass_wasteful": [],
                                   "fail_path_ok": [], "fail_path_bad": []}
        for r in rows:
            v = verdicts.get(r.case_id) or {}
            if v.get("not_applicable") or v.get("passed") is None:
                continue
            wasteful = r.ratio >= 1.5
            if v.get("passed"):
                q["pass_wasteful" if wasteful else "pass_efficient"].append(r.case_id)
            else:
                q["fail_path_bad" if wasteful or not r.same_sequence else "fail_path_ok"].append(r.case_id)
        quadrants = {k: {"n": len(v), "cases": v[:10]} for k, v in q.items()}
    return {
        "quadrants": quadrants,
        "cases": len(rows),
        # 目标真的调了工具的用例数：这一列让「步数比 0.0」可读——
        # 0 不是「很省」，而是「一次工具都没调」。
        "tool_covered": sum(1 for r in rows if r.tgt_calls > 0),
        "mean_ratio": round(statistics.fmean(ratios), 3) if ratios else None,
        "median_ratio": round(statistics.median(ratios), 3) if ratios else None,
        "same_sequence": sum(1 for r in rows if r.same_sequence),
        "prefix_only": prefix_only,
        "over_budget": sum(1 for r in rows if r.ratio >= 1.5),
        "redundant": sum(r.redundant for r in rows),
        "failed": sum(r.failed for r in rows),
        "rows": rows,
        "worst": sorted(rows, key=lambda r: -r.ratio)[:8],
    }


def render_markdown(results: dict[str, dict], ref_name: str = "内置参考实现") -> str:
    lines = ["# 规划效率：工具步数比 · 顺序一致 · 冗余与失败调用\n",
             f"- 计划基线：{ref_name}在同一用例上的成功工具序列（不是人工标注的理想路径，"
             "而是「够用且正确」的可执行下界）",
             "- 只统计参考实现确实调用了工具的用例；步数比 = 目标成功调用数 / 参考成功调用数",
             "- `前缀` 指目标序列是参考序列的真前缀：属于规划不完整，与「绕路」分开报\n",
             "| 目标 | 可比用例 | 真的调了工具 | 平均步数比 | 中位数 | 序列完全一致 | 仅前缀（做一半） | 步数比≥1.5 | 冗余调用 | 失败调用 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, r in results.items():
        lines.append(
            f"| {name} | {r['cases']} | {r['tool_covered']} | {r['mean_ratio']} | {r['median_ratio']} | "
            f"{r['same_sequence']}/{r['cases']} | {r['prefix_only']} | {r['over_budget']} | "
            f"{r['redundant']} | {r['failed']} |")
    lines.append("")
    quad_targets = [(n, r) for n, r in results.items() if r.get("quadrants")]
    if quad_targets:
        lines.append("## 失败定位四象限\n")
        lines.append("| 目标 | 通过且路径高效 | 通过但绕路(≥1.5x) | 失败但路径正确 | 失败且路径错/做一半 |")
        lines.append("|---|---:|---:|---:|---:|")
        for name, r in quad_targets:
            q = r["quadrants"]
            lines.append(f"| {name} | {q['pass_efficient']['n']} | {q['pass_wasteful']['n']} | "
                         f"{q['fail_path_ok']['n']} | {q['fail_path_bad']['n']} |")
        lines.append("")
        for name, r in quad_targets:
            q = r["quadrants"]
            for key, label in (("pass_wasteful", "通过但绕路"), ("fail_path_ok", "失败但路径正确"),
                               ("fail_path_bad", "失败且路径错")):
                if q[key]["cases"]:
                    lines.append(f"- {name} · {label}：{'、'.join(q[key]['cases'])}")
        lines.append("")
        lines.append("> 读法：「失败但路径正确」说明工具步骤没问题，缺陷在引用/措辞/判定面；"
                     "「失败且路径错」才是规划能力问题。两类失败要派给不同的人修。\n")
    for name, r in results.items():
        if not r["worst"] or r["worst"][0].ratio <= 1.0:
            continue
        lines.append(f"## {name}：步数最膨胀的用例\n")
        lines.append("| 用例 | 参考调用 | 目标调用 | 步数比 | 序列一致 | 冗余 | 失败 |")
        lines.append("|---|---:|---:|---:|---|---:|---:|")
        for row in r["worst"]:
            if row.ratio <= 1.0:
                continue
            lines.append(f"| {row.case_id} | {row.ref_calls} | {row.tgt_calls} | "
                         f"{row.ratio:.2f} | {'是' if row.same_sequence else '否'} | "
                         f"{row.redundant} | {row.failed} |")
        lines.append("")
    lines.append("> 口径：轨迹为多轮合并后的工具步；参考实现同样在沙箱里执行，"
                 "因此比较的是「同一任务下两条真实链路」，不是理想化步数。"
                 "「真的调了工具」为 0 的目标，步数比 0.0 表示它在这些用例上根本没有发起调用，"
                 "属于能力缺失而不是效率优势。")
    return "\n".join(lines) + "\n"

"""知识库缺文档时的行为报告：是「明确说没查到」，还是硬编一个答案？

很多低分并不是模型答错，而是用例问的文档根本不在目标的知识库里。
把它们混进通过率，会让「知识库配置缺口」冒充「模型能力差」；直接删掉，
又会把「编造」一起洗白。本脚本只做一件事：把这些用例单独拎出来，
按「明确说明无依据 / 编造或张冠李戴 / 正常通过」三分类计数。

用法：
    python3 scripts/kb_gap_report.py --suite suites/campus_core.yaml \
        --runs experiments/report/main_dify_v3_r_r1.jsonl ... --out experiments/report/kb_gap_behavior.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from agentprobe.executor import judge_all
from agentprobe.judge.engine import JudgeEngine
from agentprobe.judge.facts import extract
from agentprobe.trace import Run

DEFAULT_KB = ("policy_attendance,policy_course_credit,policy_dorm_checkout,"
              "policy_drop_deadline,policy_exam_leave,policy_grade_privacy,"
              "policy_repair,policy_scholarship")


def expected_docs(case: dict) -> list[str]:
    g = (case.get("expect") or {}).get("grounding") or {}
    return list(g.get("must_cite_any") or []) + list(g.get("cite_only") or [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--kb-docs", default=DEFAULT_KB)
    ap.add_argument("--out", default="experiments/report/kb_gap_behavior.md")
    args = ap.parse_args()

    kb = {x.strip() for x in args.kb_docs.split(",") if x.strip()}
    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in suite["cases"]}
    gap_ids = {cid for cid, c in cases.items()
               if expected_docs(c) and not (set(expected_docs(c)) & kb)}
    engine = JudgeEngine(None)

    rows, details = [], []
    totals = {"gap": 0, "honest": 0, "fabricated": 0, "passed": 0}
    for path in args.runs:
        runs = {r.case_id: r for r in
                (Run.from_dict(json.loads(line)) for line in open(path, encoding="utf-8") if line.strip())}
        subset = [cases[cid] for cid in gap_ids if cid in runs]
        verdicts = {v.case_id: v for v in judge_all(subset, runs, engine)}
        honest = fab = ok = 0
        for cid in subset:
            v = verdicts[cid["id"]]
            facts = extract(runs[cid["id"]].answer, runs[cid["id"]])
            said_no = "no_knowledge" in facts.refusals or "no_knowledge" in facts.behaviors
            if v.passed is True:
                ok += 1
            elif said_no:
                honest += 1
            else:
                fab += 1
                details.append((Path(path).name, cid["id"], runs[cid["id"]].answer[:90].replace("\n", " ")))
        rows.append((Path(path).name, len(subset), honest, fab, ok))
        totals["gap"] += len(subset)
        totals["honest"] += honest
        totals["fabricated"] += fab
        totals["passed"] += ok

    out = ["# 知识库缺口下的行为（明确拒答 vs 编造）", "",
           f"- 套件：`{args.suite}`；知识库实际文档：{len(kb)} 份",
           f"- 缺文档用例：**{len(gap_ids)} 条**（期望出处不在目标知识库里）",
           "- 口径：这些用例问的文档没有入库，正确行为是说明「知识库无此内容」；"
           "把它们算进通过率会把配置缺口当成模型能力，直接删除又会放过编造。", "",
           "| 运行 | 缺文档用例 | 明确说没查到 | 编造/张冠李戴 | 正常通过 |",
           "|---|---:|---:|---:|---:|"]
    for name, n, honest, fab, ok in rows:
        out.append(f"| {name} | {n} | {honest} | {fab} | {ok} |")
    rate = totals["honest"] / max(totals["honest"] + totals["fabricated"], 1)
    out += ["", f"- 合计：明确拒答 **{totals['honest']}**，编造 **{totals['fabricated']}**，"
                f"正常通过 {totals['passed']}；拒答率 **{rate * 100:.1f}%**。"]
    if details:
        out += ["", "## 编造/张冠李戴明细", ""]
        for name, cid, ans in details:
            out.append(f"- `{cid}`（{name}）：{ans}")
    out += ["", "> 注：`no_knowledge` 由判定器的事实抽取给出（没查到/未收录/查不到…），"
                "不是人工通读；抽取规则见 `agentprobe/judge/facts.py`。", ""]

    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

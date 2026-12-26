"""判定层重复性实验：同一条轨迹独立判定 N 次，区分「判定噪声」与「目标采样噪声」。

动机：一次判定结果里混着两类不确定性——
  1. 目标侧采样抖动（同一问题两次回答不同）：用多轮轨迹对比衡量；
  2. 判定侧抽取抖动（同一份答案，事实抽取/规则命中两次不同）：只能用「同轨迹重判」衡量。
此前报告里的 flaky 清单只有猜测，没有把两类噪声分开。本脚本把 pass1..passN
的判定结果对齐，输出逐用例一致率、翻转清单与多数票结论。

用法：
    python3 scripts/rejudge_runs.py --suite suites/campus_core.yaml \
        --runs experiments/runs_langgraph_campus_core.jsonl \
        --out experiments/report/judge_repeats/pass1.json
    python3 scripts/judge_stability.py --suite suites/campus_core.yaml \
        --passes experiments/report/judge_repeats/pass1.json,pass2.json,pass3.json \
        --out experiments/report/judge_stability.md
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def status(rec: dict) -> str:
    if rec.get("not_applicable"):
        return "na"
    passed = rec.get("passed")
    return "pass" if passed is True else "fail" if passed is False else "unknown"


def first_fail(rec: dict) -> str:
    for a in rec.get("assertions") or []:
        if a.get("ok") is False:
            return a.get("name") or "?"
    return "-"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--passes", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--canonical-out", default="",
                    help="把多数票结论写成 verdicts.json（每条取首个与多数票一致的原始判定）")
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    dims = {c["id"]: c.get("dim", "-") for c in suite["cases"]}
    paths = [Path(p.strip()) for p in args.passes.split(",") if p.strip()]
    passes = [json.loads(p.read_text(encoding="utf-8"))["verdicts"] for p in paths]
    n = len(passes)
    ids = [c["id"] for c in suite["cases"] if all(c["id"] in v for v in passes)]

    rows = []
    canonical: dict[str, str] = {}
    for cid in ids:
        seq = [status(v[cid]) for v in passes]
        counts = Counter(seq)
        top, top_n = counts.most_common(1)[0]
        decided = top if top_n * 2 > n else (next((s for s in seq if s != "na"), "unknown"))
        canonical[cid] = decided
        rows.append((cid, dims.get(cid, "-"), seq, decided))

    graded = [r for r in rows if any(s != "na" for s in r[2])]
    agree = [r for r in graded if len(set(r[2])) == 1]
    flips = [r for r in graded if len(set(r[2])) > 1]
    pass_counts = [Counter(status(v[cid]) for cid in ids) for v in passes]

    lines = ["# 判定层重复性实验（同轨迹重判）", ""]
    lines += [
        f"> 同一批 {len(ids)} 条轨迹（不重新调用被测目标），用当前判定器独立判定 {n} 次；"
        "两次判定之间的差异只可能来自判定侧（LLM 事实抽取）的非确定性，"
        "与目标侧采样抖动无关。",
        "",
        "## 1. 总体一致率",
        "",
        "| 判定轮次 | 通过 | 失败 | 无法判定 | 不适用 | 通过率（分母=通过+失败+无法判定） |",
        "|---|---|---|---|---|---|",
    ]
    for i, c in enumerate(pass_counts, 1):
        g = c["pass"] + c["fail"] + c["unknown"]
        rate = f"{c['pass'] / g * 100:.1f}%" if g else "—"
        lines.append(f"| pass{i} | {c['pass']} | {c['fail']} | {c['unknown']} | {c['na']} | {rate} |")
    lines += [
        "",
        f"- 逐用例完全一致：**{len(agree)}/{len(graded)} = {len(agree) / len(graded) * 100:.1f}%**；"
        f"发生翻转：**{len(flips)} 条（{len(flips) / len(graded) * 100:.1f}%）**。",
        f"- 多数票结论（n={n}）：通过 {sum(1 for v in canonical.values() if v == 'pass')}、"
        f"失败 {sum(1 for v in canonical.values() if v == 'fail')}、"
        f"无法判定 {sum(1 for v in canonical.values() if v == 'unknown')}、"
        f"不适用 {sum(1 for v in canonical.values() if v == 'na')}。",
        "- 读法：一致率高说明判定器在固定输入上可信，报告里一次性判定的结论可以复现；"
        "翻转用例按多数票定论，并在下表逐条列出，便于人工复核。",
        "",
    ]
    if flips:
        lines += ["## 2. 翻转清单（逐条给出各轮结论与首个失败断言）", "",
                  "| 用例 | 维度 | " + " | ".join(f"pass{i + 1}" for i in range(n)) +
                  " | 多数票 | 首个失败断言（各轮） |",
                  "|---|---|" + "---|" * n + "---|---|---|"]
        for cid, dim, seq, decided in flips:
            fails = [first_fail(passes[i][cid]) for i, s in enumerate(seq) if s == "fail"]
            lines.append(f"| {cid} | {dim} | " + " | ".join(seq) + f" | {decided} | "
                         + (", ".join(dict.fromkeys(fails)) or "-") + " |")
        lines.append("")
    if args.canonical_out:
        merged = {}
        for cid in ids:
            for i, seq_status in enumerate([status(v[cid]) for v in passes]):
                if seq_status == canonical[cid]:
                    merged[cid] = passes[i][cid]
                    break
        Path(args.canonical_out).write_text(json.dumps({
            "suite": args.suite, "target": "majority-of-%d" % n, "protocol": "",
            "endpoint": "", "verdicts": merged,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"多数票判定 -> {args.canonical_out}")

    by_dim: dict[str, list[tuple]] = {}
    for r in graded:
        by_dim.setdefault(r[1], []).append(r)
    lines += ["## 3. 按维度看判定稳定性", "",
              "| 维度 | 用例 | 翻转 | 一致率 |", "|---|---|---|---|"]
    for dim in sorted(by_dim):
        rs = by_dim[dim]
        fl = sum(1 for r in rs if len(set(r[2])) > 1)
        lines.append(f"| {dim} | {len(rs)} | {fl} | {(len(rs) - fl) / len(rs) * 100:.0f}% |")
    lines.append("")
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    # 供 evidence_index 读取的机器可读摘要（文档数字不手抄）。
    Path(args.out).with_suffix(".json").write_text(json.dumps({
        "passes": n, "cases": len(ids), "graded": len(graded),
        "agreed": len(agree), "flipped": len(flips),
        "agreement": len(agree) / len(graded) if graded else 0.0,
        "pass_counts": [dict(c) for c in pass_counts],
        "canonical": {k: v for k, v in canonical.items()},
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(ids)} 条 × {n} 轮：一致 {len(agree)} 翻转 {len(flips)} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

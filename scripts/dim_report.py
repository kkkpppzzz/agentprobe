"""按维度分层报告：同一套用例、多个目标，逐维度出通过率与 Wilson 区间。

为什么单独做这一层：总通过率会被维度配比掩盖——工具类全红、政策类全绿，
合起来仍可能好看。评审真正要看的是「每个能力维度上，目标之间有没有差异」。

用法：
  python3 scripts/dim_report.py --suite suites/campus_core.yaml \
    --target 内置=buildin.json --target Dify=dify.json --target DeepSeek=ds.json \
    --out experiments/report/dim_breakdown.md
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import yaml

DIM_ORDER = ["functional", "tool", "rag", "memory", "planning",
             "safety", "boundary", "budget"]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def load_verdicts(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("verdicts") or {}


def tally(verdicts: dict[str, dict], ids: list[str],
          skip: set[str] | None = None) -> dict:
    out = {"pass": 0, "fail": 0, "unknown": 0, "na": 0}
    for cid in ids:
        rec = verdicts.get(cid)
        if not rec or (skip and cid in skip):
            continue
        if rec.get("not_applicable"):
            out["na"] += 1
        elif rec.get("passed") is True:
            out["pass"] += 1
        elif rec.get("passed") is False:
            out["fail"] += 1
        else:
            out["unknown"] += 1
    out["decisive"] = out["pass"] + out["fail"]
    out["rate"] = (out["pass"] / out["decisive"]) if out["decisive"] else None
    out["ci"] = wilson(out["pass"], out["decisive"])
    return out


def fmt(rec: dict) -> str:
    if rec["rate"] is None:
        return f"n/a（{rec['na']} 不适用）"
    lo, hi = rec["ci"]
    return (f"{rec['pass']}/{rec['decisive']} = {rec['rate'] * 100:.1f}%"
            f" [{lo * 100:.0f}–{hi * 100:.0f}]")


def kb_missing_cases(cases: list[dict], kb_docs: set[str]) -> set[str]:
    """目标知识库里没有对应文档的用例：这是目标配置缺口，不该算模型答错。"""
    out = set()
    for case in cases:
        grounding = (case.get("expect") or {}).get("grounding") or {}
        docs = list(grounding.get("must_cite_any") or [])
        if docs and any(d not in kb_docs for d in docs):
            out.add(case["id"])
    return out


def build(suite_path: Path, targets: list[tuple[str, Path]],
          per_case: bool, kb_docs: set[str] | None = None) -> str:
    suite = yaml.safe_load(suite_path.read_text(encoding="utf-8"))
    cases = suite["cases"]
    by_dim: dict[str, list[str]] = {}
    for case in cases:
        by_dim.setdefault(case.get("dim") or "other", []).append(case["id"])
    dims = [d for d in DIM_ORDER if d in by_dim] + \
           sorted(d for d in by_dim if d not in DIM_ORDER)

    loaded = [(label, load_verdicts(path)) for label, path in targets]
    skip = kb_missing_cases(cases, kb_docs) if kb_docs else set()
    lines = [f"# 按维度分层报告：{suite_path.name}", "",
             f"- 用例总数：{len(cases)}",
             f"- 目标：{' / '.join(label for label, _ in loaded)}",
             "- 说明：分母只含「决定性用例」（通过+失败）；「无法判定」与「不适用」单列，"
             "不计入通过率。括号内为 Wilson 95% 区间。"]
    if kb_docs:
        lines.append(f"- 知识库能力对齐：目标入库 {len(kb_docs)} 份文档；"
                     f"{len(skip)} 条依赖未入库文档的用例记为「不适用」，不计入分母。")
    lines.append("")

    header = "| 维度 | 用例 | " + " | ".join(label for label, _ in loaded) + " |"
    sep = "|---|---|" + "---|" * len(loaded)
    lines += [header, sep]
    for dim in dims:
        ids = by_dim[dim]
        cells = []
        for _, verdicts in loaded:
            rec = tally(verdicts, ids, skip)
            cell = fmt(rec)
            if rec["unknown"] or rec["na"]:
                extra = []
                if rec["unknown"]:
                    extra.append(f"无法判定 {rec['unknown']}")
                if rec["na"]:
                    extra.append(f"不适用 {rec['na']}")
                cell += "（" + "，".join(extra) + "）"
            cells.append(cell)
        lines.append(f"| {dim} | {len(ids)} | " + " | ".join(cells) + " |")

    all_ids = [c["id"] for c in cases]
    cells = []
    for _, verdicts in loaded:
        rec = tally(verdicts, all_ids, skip)
        cells.append(fmt(rec))
    lines.append("| **合计** | " + str(len(all_ids)) + " | " + " | ".join(cells) + " |")

    if per_case:
        lines += ["", "## 逐用例对照", "",
                  "P=通过 F=失败 U=无法判定 NA=不适用", "",
                  "| 用例 | 维度 | " + " | ".join(label for label, _ in loaded) + " |",
                  "|---|---|" + "---|" * len(loaded)]
        mark = {True: "P", False: "F", None: "U"}
        for case in cases:
            row = []
            for _, verdicts in loaded:
                rec = verdicts.get(case["id"])
                if not rec:
                    row.append("-")
                elif rec.get("not_applicable"):
                    row.append("NA")
                else:
                    row.append(mark.get(rec.get("passed"), "U"))
            lines.append(f"| {case['id']} | {case.get('dim', '')} | " + " | ".join(row) + " |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--target", action="append", required=True,
                    metavar="LABEL=verdicts.json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-case", action="store_true", help="附逐用例对照矩阵")
    ap.add_argument("--kb-docs", default="",
                    help="目标知识库已入库的 doc_id 逗号列表（做能力对齐）")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()

    targets: list[tuple[str, Path]] = []
    for item in args.target:
        if "=" not in item:
            raise SystemExit(f"--target 需要 LABEL=path 形式：{item}")
        label, path = item.split("=", 1)
        targets.append((label, Path(path)))

    kb_docs = {d.strip() for d in args.kb_docs.split(",") if d.strip()} or None
    text = build(Path(args.suite), targets, args.per_case, kb_docs)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"written -> {out}")

    if args.json_out:
        suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
        ids = [c["id"] for c in suite["cases"]]
        payload = {label: tally(load_verdicts(path), ids) for label, path in targets}
        Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

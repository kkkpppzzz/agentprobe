"""把知识库体检结果固化成可复核的报告（内置语料 + 任意目录）。

    python3 scripts/kb_lint_report.py --dir 缺陷样例=fixtures/kb_defects
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agentprobe import kblint
from agentprobe.agent.runtime import Sandbox

ROOT = Path(__file__).resolve().parent.parent


def _row(name: str, r: dict) -> str:
    st = r.get("stats") or {"docs": 0, "chars": 0, "with_effective": 0, "vocab": 0}
    return (f"| {name} | {st['docs']} | {st['chars']} | {len(r['conflicts'])} | "
            f"{len(r['redundancy'])} | {len(r['stale'])} | "
            f"{len(r.get('warnings') or [])} | {len(r.get('undated') or [])} |")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", action="append", default=[],
                    help="名称=路径，可重复；总是包含内置知识库")
    ap.add_argument("--threshold", type=float, default=0.75)
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "kb_lint_dir.md"))
    args = ap.parse_args()

    corpora: list[tuple[str, dict]] = [("内置校园知识库", kblint.lint(Sandbox().kb))]

    def resolve(p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else (ROOT / q)

    for spec in args.dir:
        name, _, path = spec.partition("=")
        r = kblint.lint_dir(resolve(path), threshold=args.threshold)
        r["_path"] = path
        corpora.append((name or path, r))

    lines = ["# 知识库体检（冲突 / 冗余 / 过期 / 装载告警）\n",
             f"- 近重复阈值：bigram Jaccard ≥ {args.threshold}",
             "- 检测是启发式“候选”，不直接断言错误；每条候选都给出命中位置便于人工复核\n",
             "| 语料 | 文档数 | 字数 | 冲突候选 | 近重复 | 过期 | 装载告警 | 无日期 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    lines += [_row(n, r) for n, r in corpora]
    lines.append("")
    for name, r in corpora:
        lines.append(f"## {name}\n")
        if r["conflicts"]:
            lines.append("| 冲突 | 文档 | 数值 | 上下文 |")
            lines.append("|---|---|---|---|")
            for c in r["conflicts"]:
                lines.append(f"| {c['unit']} | {' / '.join(c['docs'])} | "
                             f"{' vs '.join(c['values'])} | {' ‖ '.join(c['context'])} |")
            lines.append("")
        if r["redundancy"]:
            for x in r["redundancy"]:
                lines.append(f"- 近重复：{' / '.join(x['docs'])}（相似度 {x['similarity']}）")
            lines.append("")
        if r["stale"]:
            for x in r["stale"]:
                lines.append(f"- 过期：{x['doc']}（生效 {x['effective']}，已 {x['age_days']} 天）")
            lines.append("")
        for w in r.get("warnings") or []:
            lines.append(f"- 装载告警（{w['type']}）：{w['doc']}")
        if not (r["conflicts"] or r["redundancy"] or r["stale"] or r.get("warnings")):
            lines.append("- 未发现冲突、近重复、过期或装载问题。")
        lines.append("")
    lines.append("> 口径：内置语料用项目自带 schema；目录模式直接扫 Markdown/文本，"
                 "标题取首个标题行，生效日期取自正文，缺日期会单独列为风险"
                 "（过期检测对这类文档失效）。")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(out.with_suffix(".json")).write_text(
        json.dumps({n: r for n, r in corpora}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

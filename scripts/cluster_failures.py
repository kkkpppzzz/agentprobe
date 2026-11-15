"""把逐条失败聚成根因簇，替代人工逐条读失败。

    python3 scripts/cluster_failures.py \
        --verdicts experiments/runs_dify_v2.verdicts.json \
        --out experiments/report/dify_v2_clusters.md
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml

from agentprobe.attribute.triage import markdown as triage_markdown
from agentprobe.attribute.triage import triage_case
from agentprobe.cluster import cluster, render_compare, render_markdown
from agentprobe.judge.engine import Verdict
from agentprobe.judge.rules import Assertion
from agentprobe.llm import build_backend
from agentprobe.trace import TraceStore


def load_verdicts(path: Path) -> list[Verdict]:
    stored = json.loads(path.read_text(encoding="utf-8"))["verdicts"]
    out = []
    for cid, rec in stored.items():
        out.append(Verdict(
            case_id=cid, passed=rec.get("passed"),
            assertions=[Assertion(**a) for a in rec.get("assertions", [])],
            layer=rec.get("layer", "rule"),
            not_applicable=bool(rec.get("not_applicable"))))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verdicts", required=True)
    ap.add_argument("--previous", default="",
                    help="可选：上一版 verdicts.json，给出则输出跨版本簇对比")
    ap.add_argument("--suite", default="suites/campus_core.yaml")
    ap.add_argument("--out", default="")
    ap.add_argument("--title", default="失败聚类")
    ap.add_argument("--triage-jsonl", default="",
                    help="轨迹 JSONL；给了就为每个簇生成代表失败归因")
    ap.add_argument("--triage-top", type=int, default=2,
                    help="每个簇最多归因几条代表用例（默认 2）")
    ap.add_argument("--triage-backend", default="offline", choices=["offline", "auto", "openai"],
                    help="offline=规则归因；openai=额外调用受证据约束的 LLM 归因")
    ap.add_argument("--triage-out", default="",
                    help="归因段落单独落盘的路径（默认追加到聚类报告）")
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    dim_of = {c["id"]: c.get("dim", "-") for c in suite["cases"]}
    verdicts = load_verdicts(Path(args.verdicts))
    failures = [v for v in verdicts if v.passed is False]
    groups = cluster(verdicts, dim_of)
    if args.previous:
        prev = load_verdicts(Path(args.previous))
        prev_groups = cluster(prev, dim_of)
        md = render_compare(prev_groups, groups,
                            before_label=Path(args.previous).name,
                            after_label=Path(args.verdicts).name, title=args.title)
    else:
        md = render_markdown(groups, len(failures), title=args.title)

    triage_md = ""
    if args.triage_jsonl:
        runs = TraceStore(args.triage_jsonl).latest_per_case()
        vmap = {v.case_id: v for v in verdicts}
        cmap = {c["id"]: c for c in suite["cases"]}
        backend = None
        if args.triage_backend != "offline":
            backend = build_backend(args.triage_backend)
            if not backend.available:
                print("提示：归因后端不可用，退回规则归因")
                backend = None
        lines = ["", "## 代表失败归因", "",
                 "每个簇取前几条失败轨迹，只保留与失败断言相关的证据步骤；"
                 "`manual→triage` 是人工阅读量压缩。", ""]
        missing = 0
        for group in groups:
            picked = 0
            for cid in group.cases:
                if picked >= args.triage_top:
                    break
                run = runs.get(cid)
                case = cmap.get(cid)
                if run is None or case is None or cid not in vmap:
                    missing += 1
                    continue
                t = triage_case(case, run, vmap[cid], backend=backend)
                lines.append(triage_markdown(t))
                picked += 1
            if not picked:
                lines.append(f"### {group.signature}\n\n轨迹 JSONL 中找不到该簇用例，跳过。\n")
        if missing:
            lines.append(f"（{missing} 条用例在轨迹 JSONL 中缺失，未归因。）\n")
        triage_md = "\n".join(lines)

    out = Path(args.out) if args.out else Path(args.verdicts).with_suffix(".clusters.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    if triage_md:
        md = md.rstrip() + "\n" + triage_md
    out.write_text(md, encoding="utf-8")
    if triage_md and args.triage_out:
        tpath = Path(args.triage_out)
        tpath.parent.mkdir(parents=True, exist_ok=True)
        tpath.write_text(triage_md.lstrip(), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(
        [{"signature": c.signature, "count": c.count, "cases": c.cases,
          "dims": sorted(c.dims), "cause": c.cause, "advice": c.advice,
          "co_signatures": c.co_signatures}
         for c in groups], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(failures)} 条失败 -> {len(groups)} 类")
    for c in groups:
        print(f"  {c.signature:32s} {c.count:3d}  {', '.join(c.cases[:5])}")
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

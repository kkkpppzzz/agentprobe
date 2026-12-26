"""给任意套件生成 Markdown 报告（不改主报告）。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json

from agentprobe.audit import load_runs
from agentprobe.executor import load_suite, run_suite
from agentprobe.judge.engine import JudgeEngine, Verdict, judge_all
from agentprobe.judge.rules import Assertion
from agentprobe.llm import OfflineBackend
from agentprobe.report import markdown


def load_verdicts(path: Path) -> list[Verdict]:
    stored = json.loads(path.read_text(encoding="utf-8"))["verdicts"]
    return [Verdict(case_id=cid, passed=rec.get("passed"),
                    assertions=[Assertion(**a) for a in rec.get("assertions", [])],
                    layer=rec.get("layer", "rule"),
                    not_applicable=bool(rec.get("not_applicable")),
                    degraded=bool(rec.get("degraded"))) for cid, rec in stored.items()]


def planner_markdown(cases: list[dict], runs: dict) -> str:
    rows = []
    for case in cases:
        run = runs.get(case["id"])
        if run is None:
            continue
        p = (run.meta or {}).get("planner")
        if not p:
            continue
        rows.append((case["id"], p))
    if not rows:
        return ""
    total = {k: sum(int(p.get(k, 0) or 0) for _, p in rows)
             for k in ("calls", "parse_errors", "retries", "tool_attempts", "filled_writes")}
    stalls = sum(1 for _, p in rows if p.get("stalled"))
    out = ["", "## Planner 健康度（落盘 trace 复核）", "",
           f"- 模型规划调用：{total['calls']} 次",
           f"- JSON 解析失败：{total['parse_errors']} 次",
           f"- 只读工具重试：{total['retries']} 次",
           f"- 停滞用例：{stalls} 条",
           f"- 运行时补写：{total['filled_writes']} 次", "",
           "| 用例 | calls | parse_errors | retries | tool_attempts | filled_writes | stalled |",
           "|---|---:|---:|---:|---:|---:|---|"]
    for cid, p in rows:
        out.append(f"| {cid} | {p.get('calls', 0)} | {p.get('parse_errors', 0)} | "
                   f"{p.get('retries', 0)} | {p.get('tool_attempts', 0)} | "
                   f"{p.get('filled_writes', 0)} | {p.get('stalled') or '-'} |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jsonl", default="")
    ap.add_argument("--runs", default="",
                    help="读取已落盘 trace 并判定，不重跑、不覆盖原始 jsonl")
    ap.add_argument("--verdicts", default="",
                    help="读取已落盘 verdicts 渲染（外部目标用：不重跑、不重判）")
    ap.add_argument("--target-label", default="offline")
    args = ap.parse_args()
    suite = load_suite(args.suite)
    runs = None
    if args.runs:
        # 在线 trace 是证据：只读判定，绝不拿离线后端重跑覆盖它。
        runs = load_runs(args.runs)
        cases = [c for c in suite["cases"] if c["id"] in runs]
        verdicts = judge_all(cases, runs, JudgeEngine(None))
    elif args.verdicts:
        # 外部目标（Dify 等）跑完后直接出报告：结论来自落盘判定，不重新生成
        verdicts = load_verdicts(Path(args.verdicts))
        cases = suite["cases"]
    else:
        cases, runs, verdicts = run_suite(
            suite, backend=OfflineBackend(),
            store_path=args.jsonl or None,
        )
    fp = {}
    if runs:
        fp = next((r.meta.get("target_fingerprint") for r in runs.values()
                   if (r.meta or {}).get("target_fingerprint")), {})
    text = markdown(cases, verdicts, meta={"backend": args.target_label,
                                           "suite": Path(args.suite).name,
                                           "target_fingerprint": fp})
    if runs is not None:
        text += planner_markdown(cases, runs)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [v.case_id for v in verdicts if v.passed is False]
    print(f"{len(cases)} cases, failed={failed or 'none'} -> {args.out}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())

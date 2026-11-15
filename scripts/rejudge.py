"""只重判、不重跑：改断言/判定器后，用已落盘的轨迹重新出判定。

    python3 scripts/rejudge.py experiments/runs_dify_v2.jsonl \
        --suite suites/campus_core.yaml --out experiments/runs_dify_v2.verdicts.json

为什么单独做：被测目标（尤其商业 API 的智能体）调用一次有成本、结果还有随机性。
调判据时如果每次都重跑，就分不清"分数变了"是因为判据还是因为目标抖动。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agentprobe.executor import load_suite
from agentprobe.judge.engine import JudgeEngine, judge_all
from agentprobe.llm import build_backend
from agentprobe.trace import Run, Step

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs")
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--out", default="")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--no-llm", action="store_true",
                    help="只用规则层重判（不联网、不调模型）")
    args = ap.parse_args()

    rp = Path(args.runs)
    suite = load_suite(Path(args.suite))
    runs: dict[str, Run] = {}
    for line in rp.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        runs[rec["case_id"]] = Run(case_id=rec["case_id"], user_id=rec.get("user_id", ""),
                                   message=rec.get("message", ""),
                                   steps=[Step(**s) for s in rec.get("steps", [])],
                                   answer=rec.get("answer", ""), meta=rec.get("meta", {}) or {})
    if args.no_llm:
        judge_backend = None
    else:
        cache = None if args.no_cache else (ROOT / "experiments" / "calibration"
                                            / "extract_cache.jsonl")
        backend = build_backend("auto", cache_path=cache)
        judge_backend = backend if backend.available else None
    verdicts = judge_all(suite["cases"], runs, JudgeEngine(judge_backend))

    p = f = u = n = 0
    for v in verdicts:
        p += v.passed is True
        f += v.passed is False
        n += v.not_applicable
        u += v.passed is None and not v.not_applicable
    print(f"通过 {p} | 失败 {f} | 无法判定 {u} | 不适用 {n}")
    for v in verdicts:
        if v.passed is False:
            print(f"  FAIL {v.case_id}  {v.first_failure()[:100]}")
        elif v.not_applicable:
            print(f"  N/A  {v.case_id}  {v.reason()[:100]}")

    out = Path(args.out) if args.out else rp.with_suffix(".verdicts.json")
    out.write_text(json.dumps({"suite": args.suite, "target": "rejudge",
                               "verdicts": {v.case_id: v.to_dict() for v in verdicts}},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"-> {out}")
    return 0 if f == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

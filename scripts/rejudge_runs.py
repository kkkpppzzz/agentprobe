"""对已落盘的轨迹重新判定，不重新调用被测目标。

用途：判定器升级（例如证据契约、事实抽取）后，复用真实轨迹重算结论，
避免为了改判定再花一遍模型调用；也用于上游抽取偶发失败后的重判。

    python3 scripts/rejudge_runs.py --suite suites/campus_core.yaml \\
        --runs experiments/runs_langgraph_campus_core.jsonl \\
        --out experiments/runs_langgraph_campus_core.verdicts.json [--backend offline]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentprobe.executor import summarize  # noqa: E402
from agentprobe.judge.engine import JudgeEngine  # noqa: E402
from agentprobe.llm import build_backend  # noqa: E402
from agentprobe.trace import Run, Step  # noqa: E402


def load_runs(path: Path) -> dict[str, Run]:
    out: dict[str, Run] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        out[rec["case_id"]] = Run(
            case_id=rec["case_id"], user_id=rec.get("user_id", ""),
            message=rec.get("message", ""),
            steps=[Step(**s) for s in rec.get("steps", [])],
            answer=rec.get("answer", ""), meta=dict(rec.get("meta") or {}))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--backend", default="auto", choices=["auto", "offline", "openai"])
    ap.add_argument("--cache", default=str(ROOT / "fixtures" / "llm_cache.jsonl"))
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    runs = load_runs(Path(args.runs))
    backend = build_backend(args.backend, cache_path=args.cache)
    engine = JudgeEngine(backend if backend and backend.available else None)
    verdicts = [engine.judge(c, runs[c["id"]]) for c in suite["cases"] if c["id"] in runs]
    payload = {
        "suite": args.suite, "target": "rejudge", "protocol": "",
        "endpoint": "",
        "verdicts": {
            v.case_id: {
                "passed": v.passed, "reason": v.reason(), "layer": v.layer,
                "not_applicable": getattr(v, "not_applicable", False),
                "degraded": getattr(v, "degraded", False),
                "escalated": getattr(v, "escalated", False),
                "assertions": [a.__dict__ for a in v.assertions],
            } for v in verdicts
        },
        "summary": summarize(verdicts),
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    s = payload["summary"]
    print(f"{len(verdicts)} 条：通过 {s['passed']} 失败 {s['failed']} "
          f"无法判定 {s['unknown']} 不适用 {s['not_applicable']} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

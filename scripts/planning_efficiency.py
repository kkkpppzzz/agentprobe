"""用参考实现的工具序列做基线，量化外部目标的规划效率。

    python3 scripts/planning_efficiency.py
    python3 scripts/planning_efficiency.py --target "Dify-v3=experiments/report/dify_v3_full_runs.jsonl"
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agentprobe.planning import compare, render_markdown
from agentprobe.trace import TraceStore

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REF = ROOT / "experiments" / "report" / "builtin_full_runs.jsonl"
DEFAULT_TARGETS = {
    "Dify 对话应用": ROOT / "experiments" / "report" / "dify_full_runs.jsonl",
    "DeepSeek 裸模型": ROOT / "experiments" / "report" / "deepseek_full_runs.jsonl",
    "Dify-v3 应用": ROOT / "experiments" / "report" / "dify_v3_full_runs.jsonl",
    # 3 次独立重复的轨迹：用同一参考序列比较，看步数比在轮间稳不稳
    "Dify-v3 第1轮": ROOT / "experiments" / "report" / "main_dify_v3_r_r1.jsonl",
    "Dify-v3 第2轮": ROOT / "experiments" / "report" / "main_dify_v3_r_r2.jsonl",
    "Dify-v3 第3轮": ROOT / "experiments" / "report" / "main_dify_v3_r_r3.jsonl",
}


def load(path: Path) -> dict:
    return {r.case_id: r for r in TraceStore(path).read_all()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reference", default=str(DEFAULT_REF))
    ap.add_argument("--target", action="append", default=[],
                    help="名称=轨迹 JSONL，可重复；缺省用三份既有产物")
    ap.add_argument("--verdicts", action="append", default=[],
                    help="名称=判定 JSON，用于四象限；只给有判定文件的目标加这一列")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "planning_efficiency.md"))
    ap.add_argument("--json-out", default=str(ROOT / "experiments" / "report" / "planning_efficiency.json"))
    args = ap.parse_args()

    ref_path = Path(args.reference)
    if not ref_path.is_absolute():
        ref_path = ROOT / ref_path
    reference = load(ref_path)
    if not reference:
        print(f"参考轨迹为空：{ref_path}")
        return 2

    targets = {}
    for spec in args.target or [f"{k}={v}" for k, v in DEFAULT_TARGETS.items()]:
        name, _, path = spec.partition("=")
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        runs = load(p)
        if not runs:
            print(f"跳过（轨迹为空）：{name} {p}")
            continue
        targets[name] = runs

    verdicts: dict[str, dict] = {}
    for spec in args.verdicts:
        name, _, path = spec.partition("=")
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        data = json.loads(p.read_text(encoding="utf-8"))
        verdicts[name] = data.get("verdicts") or data

    results = {name: compare(reference, runs, verdicts=verdicts.get(name))
               for name, runs in targets.items()}
    Path(args.out).write_text(render_markdown(results), encoding="utf-8")
    Path(args.json_out).write_text(json.dumps(
        {name: {k: v for k, v in r.items() if k not in ("rows", "worst")}
         | {"worst": [w.as_dict() for w in r["worst"]]}
         for name, r in results.items()}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {args.out}")
    for name, r in results.items():
        print(f"{name}: 平均步数比 {r['mean_ratio']}，序列一致 {r['same_sequence']}/{r['cases']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

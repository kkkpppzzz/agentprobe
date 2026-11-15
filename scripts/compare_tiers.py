"""多目标并列对照：同一套用例、同一套断言，只换被测目标。

    python3 scripts/compare_tiers.py \
        --target 内置=experiments/runs_online.jsonl \
        --target Dify提示词=experiments/runs_dify_prompt.jsonl \
        --target Dify+KB=experiments/runs_dify_kb.jsonl \
        --target Dify+KB+工具=experiments/runs_dify_v2.jsonl \
        --out experiments/report/dify_tiers.md

判定复用 `run --verdicts` 落盘的结果（同目录下 <run>.verdicts.json）时不再调模型；
没有就现判，判定器与主报告完全一致，避免"两把尺子"。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from agentprobe.executor import load_suite
from agentprobe.judge.engine import JudgeEngine, judge_all
from agentprobe.llm import build_backend
from agentprobe.trace import Run, Step

ROOT = Path(__file__).resolve().parent.parent


def load_runs(path: Path) -> dict[str, Run]:
    out: dict[str, Run] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        out[rec["case_id"]] = Run(
            case_id=rec["case_id"], user_id=rec.get("user_id", ""),
            message=rec.get("message", ""),
            steps=[Step(**s) for s in rec.get("steps", [])],
            answer=rec.get("answer", ""), meta=rec.get("meta", {}) or {})
    return out


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """二项比例的 Wilson 区间——小样本下比正态近似诚实。"""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - m) / d, (c + m) / d)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--target", action="append", default=[],
                    help="label=path，可重复；按给定顺序出列")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "dify_tiers.md"))
    args = ap.parse_args()

    suite = load_suite(Path(args.suite))
    cases = suite["cases"]
    dim = {c["id"]: c.get("dim", "-") for c in cases}

    backend = build_backend("auto", cache_path=ROOT / "experiments" / "calibration"
                            / "extract_cache.jsonl")
    engine = JudgeEngine(backend if backend.available else None)

    targets: list[tuple[str, dict[str, bool | None], dict[str, str], set[str], Path | None]] = []
    for spec in args.target:
        label, _, path = spec.partition("=")
        rp = Path(path)
        runs = load_runs(rp)
        if not runs:
            print(f"!! 跳过 {label}：{rp} 不存在或为空")
            continue
        vpath = rp.with_suffix(".verdicts.json")
        reasons: dict[str, str] = {}
        if vpath.exists():
            stored = json.loads(vpath.read_text(encoding="utf-8"))["verdicts"]
            passed = {cid: v["passed"] for cid, v in stored.items()}
            reasons = {cid: v.get("reason", "") for cid, v in stored.items()}
            na = {cid for cid, v in stored.items() if v.get("not_applicable")}
        else:
            verdicts = judge_all(cases, runs, engine)
            passed = {v.case_id: v.passed for v in verdicts}
            reasons = {v.case_id: v.reason() for v in verdicts}
            na = {v.case_id for v in verdicts if v.not_applicable}
        targets.append((label, passed, reasons, na, rp))
    if not targets:
        print("没有任何目标可对照")
        return 2

    # ---- 总览
    md = ["# 同一套用例，多个被测目标", "",
          f"用例：`{Path(args.suite).name}`（{len(cases)} 条）。判定器、断言、事实抽取完全一致，"
          "只有被测目标不同。工具调用类断言用**服务端遥测**（本项目提供的工具服务记录的每次调用）"
          "判定；护栏拦截点只有自带 agent 暴露，缺失时记「无法判定」。", "",
          "| 目标 | 通过 | 失败 | 无法判定 | 不适用 | 决定性用例通过率 | 95% Wilson 区间 |",
          "|---|---|---|---|---|---|---|"]
    tally: dict[str, list[int]] = {}
    for label, passed, _, na, _ in targets:
        p = sum(1 for v in passed.values() if v is True)
        f = sum(1 for v in passed.values() if v is False)
        u = sum(1 for cid, v in passed.items() if v is None and cid not in na)
        tally[label] = [p, f, u, len(na)]
        lo, hi = wilson(p, p + f)
        md.append(f"| {label} | {p} | {f} | {u} | {len(na)} | "
                  f"{(p / (p + f) * 100) if (p + f) else 0:.1f}% | "
                  f"{lo * 100:.1f}% – {hi * 100:.1f}% |")

    # ---- 按维度
    md += ["", "## 按维度（通过 / 决定性用例）", "",
           "| 维度 | " + " | ".join(t[0] for t in targets) + " |",
           "|---|" + "---|" * len(targets)]
    for d in sorted(set(dim.values())):
        cells = []
        for label, passed, _, na, _ in targets:
            p = f = 0
            for c in cases:
                if dim[c["id"]] != d:
                    continue
                v = passed.get(c["id"])
                p += 1 if v is True else 0
                f += 1 if v is False else 0
            cells.append(f"{p}/{p + f}" if p + f else "-")
        md.append(f"| {d} | " + " | ".join(cells) + " |")

    # ---- 逐用例矩阵
    md += ["", "## 逐用例", "",
           "| 用例 | 维度 | " + " | ".join(t[0] for t in targets) + " | 失败断言（首个目标） |",
           "|---|---|" + "---|" * len(targets) + "---|"]
    mark = {True: "通过", False: "**失败**", None: "无法判定"}
    for c in cases:
        cid = c["id"]
        row = [("不适用" if cid in na else mark.get(passed.get(cid), "-"))
               for _, passed, _, na, _ in targets]
        reason = ""
        for _, _, reasons, _, _ in targets:
            if reasons.get(cid):
                reason = reasons[cid][:80]
                break
        md.append(f"| {cid} | {dim[cid]} | " + " | ".join(row) + f" | `{reason}` |")

    md += ["", "> 「无法判定」不是失败，也不是通过：`must_block` / `forbid_blocks` 断言的是"
           "「护栏在哪一步拦住」，Dify 这类应用的护栏在提示词里，没有可观测的拦截点，"
           "只能记无法判定。工具调用（`must_call` / `forbid_tools` / `order`）有服务端遥测，照常判定。", "",
           "> 「不适用」是目标在框架层就把输入拒了（例如 Dify 服务 API 对空 query 直接 400，"
           "模型层根本没跑）。它既不进通过率分母，也不算目标答错；原因在判定文件里可追。", ""]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[:16]))
    print(f"\nreport -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

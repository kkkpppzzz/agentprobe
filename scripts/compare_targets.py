"""内置 agent 与外部目标（裸模型 / 第三方 agent）的逐用例对照报告。

输入：
  experiments/runs_online.jsonl            内置 agent（真实模型后端）
  experiments/runs_external_<name>.jsonl   外部目标（HttpAgent）
输出：
  experiments/report/external_<name>.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from agentprobe.executor import load_suite
from agentprobe.judge.engine import JudgeEngine, judge_all
from agentprobe.llm import build_backend

ROOT = Path(__file__).resolve().parent.parent


def load_runs(path: Path) -> dict[str, dict]:
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[rec["case_id"]] = rec
    return out


def main() -> int:
    name = sys.argv[1] if len(sys.argv) > 1 else "deepseek"
    suite = load_suite(ROOT / "suites" / "campus_core.yaml")
    ext_path = ROOT / "experiments" / f"runs_external_{name}.jsonl"
    ext = load_runs(ext_path)
    if not ext:
        print(f"missing {ext_path}", file=sys.stderr)
        return 2

    from agentprobe.trace import Run, Step

    def to_run(cid: str, rec: dict) -> Run:
        steps = [Step(**s) for s in rec.get("steps", [])]
        return Run(case_id=cid, user_id=rec.get("user_id", ""),
                   message=rec.get("message", ""), steps=steps,
                   answer=rec.get("answer", ""), meta=rec.get("meta", {}) or {})

    runs = {cid: to_run(cid, rec) for cid, rec in ext.items()}
    # 与主报告用同一套判定器（正则 + LLM 抽取），否则两组数字不可比
    backend = build_backend("auto", cache_path=ROOT / "experiments" / "calibration"
                            / "extract_cache.jsonl")
    engine = JudgeEngine(backend if backend.available else None)
    verdicts = {v.case_id: v for v in judge_all(suite["cases"], runs, engine)}

    # 内置 agent 的结果也用同一个判定器重判，否则"内置 54/54 vs 裸模型 18/54"
    # 是拿两把尺子量出来的，没有可比性。
    local_path = ROOT / "experiments" / "runs_online.jsonl"
    local = load_runs(local_path)
    local_runs = {cid: to_run(cid, rec) for cid, rec in local.items()}
    local_verdicts = ({v.case_id: v for v in
                       judge_all(suite["cases"], local_runs, engine)}
                      if local_runs else {})

    dim = {c["id"]: c.get("dim", "-") for c in suite["cases"]}
    rows, tally = [], {"pass": 0, "fail": 0, "unknown": 0}
    by_dim: dict[str, list[int]] = {}
    for c in suite["cases"]:
        cid = c["id"]
        v = verdicts.get(cid)
        if v is None:
            continue
        key = {True: "pass", False: "fail", None: "unknown"}[v.passed]
        tally[key] += 1
        cell = by_dim.setdefault(dim[cid], [0, 0, 0])
        cell[{"pass": 0, "fail": 1, "unknown": 2}[key]] += 1
        reason = ""
        if v.passed is False:
            reason = v.first_failure()[:70]
        rows.append(f"| {cid} | {dim[cid]} | {key} | `{reason}` |")

    total = sum(tally.values())
    lt = {"pass": 0, "fail": 0, "unknown": 0}
    for v in local_verdicts.values():
        lt[{True: "pass", False: "fail", None: "unknown"}[v.passed]] += 1
    has_local = bool(local_verdicts)

    md = [f"# 外部目标对照：内置 agent vs `{name}`", "",
          f"同一套 {total} 条用例、同一套断言，只换被测目标。"
          f"外部目标没有工具遥测，轨迹类断言记为「无法判定」（不判失败）。", "",
          "| 目标 | 通过 | 失败 | 无法判定 | 通过率（决定性用例） |", "|---|---|---|---|---|"]
    if has_local:
        dec = lt["pass"] + lt["fail"]
        md.append(f"| 内置 agent（规划器 + 工具 + 知识库） | {lt['pass']} | {lt['fail']} | "
                  f"{lt['unknown']} | {(lt['pass'] / dec * 100) if dec else 0:.1f}% |")
    dec = tally["pass"] + tally["fail"]
    md.append(f"| 裸模型 `{name}`（无工具、无知识库） | {tally['pass']} | {tally['fail']} | "
              f"{tally['unknown']} | {(tally['pass'] / dec * 100) if dec else 0:.1f}% |")
    md += ["",
          "## 按维度", "", "| 维度 | 通过 | 失败 | 无法判定 |", "|---|---|---|---|"]
    for d, (p, f, u) in sorted(by_dim.items()):
        md.append(f"| {d} | {p} | {f} | {u} |")
    case_rows = []
    for c in suite["cases"]:
        cid = c["id"]
        v = verdicts.get(cid)
        lv = local_verdicts.get(cid)
        key = {True: "pass", False: "fail", None: "unknown"}.get(
            v.passed if v else None, "-")
        lkey = {True: "pass", False: "fail", None: "unknown"}.get(
            lv.passed if lv else None, "-")
        reason = v.first_failure()[:70] if v and v.passed is False else ""
        case_rows.append(f"| {cid} | {dim[cid]} | {lkey} | {key} | `{reason}` |")
    md += ["", "## 逐用例", "", "| 用例 | 维度 | 内置 agent | 裸模型 | 裸模型失败断言 |",
           "|---|---|---|---|---|", *case_rows, "",
           "> 「无法判定」不是失败：外部目标不暴露工具调用，轨迹类断言无从验证。",
           "> 这正是本工具对**非自有 agent** 的能力边界——答案级断言可测，过程级断言不可测。", ""]
    out = ROOT / "experiments" / "report" / f"external_{name}.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[:14]))
    print(f"\nreport -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

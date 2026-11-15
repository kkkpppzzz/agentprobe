"""定向回归：只重跑指定用例，落盘 trace 并生成一份可引用的回归记录。

用法：
  PYTHONPATH=. python3 scripts/regress_cases.py MEM-03 TOOL-02 --out mem03
  PYTHONPATH=. python3 scripts/regress_cases.py FUNC-04 --offline
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import load_suite, run_case
from agentprobe.judge.engine import JudgeEngine
from agentprobe.llm import build_backend
from agentprobe.trace import TraceStore

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    argv = sys.argv[1:]
    offline = "--offline" in argv
    tag, args, skip = "cases", [], False
    for i, a in enumerate(argv):
        if skip:
            skip = False
            continue
        if a == "--out":
            tag = argv[i + 1] if i + 1 < len(argv) else tag
            skip = True
        elif a.startswith("--"):
            continue
        else:
            args.append(a)
    if not args:
        print(__doc__)
        return 2

    suite = load_suite(ROOT / "suites" / "campus_core.yaml")
    by_id = {c["id"]: c for c in suite["cases"]}
    backend = build_backend("offline" if offline else "openai",
                            cache_path=ROOT / "fixtures" / "llm_cache.jsonl")
    inner = getattr(backend, "inner", backend)
    mode = "offline" if offline else "online"
    print(f"backend={inner.name} available={backend.available}", file=sys.stderr)

    store = TraceStore(ROOT / "experiments" / f"runs_{tag}_{mode}.jsonl")
    store.path.unlink(missing_ok=True)
    engine = JudgeEngine(backend if backend.available else None)

    rows, t0, failures = [], time.time(), 0
    for cid in args:
        case = {**by_id[cid], "user": suite.get("user")}
        t = time.time()
        run = run_case(case, Sandbox(), backend)
        verdict = engine.judge(case, run)
        store.append(run)
        failures += 0 if verdict.passed else 1
        rows.append({"id": cid, "passed": verdict.passed, "dt": time.time() - t,
                     "tools": run.tool_sequence(), "answer": (run.answer or "").strip(),
                     "fail": "" if verdict.passed else verdict.first_failure()})
        print(f"[{cid}] {'PASS' if verdict.passed else 'FAIL'} {rows[-1]['dt']:.0f}s "
              f"tools={rows[-1]['tools']}", file=sys.stderr, flush=True)

    out = ROOT / "experiments" / "report" / f"{tag}_regression.md"
    lines = [f"# 定向回归记录：{' '.join(args)}（{mode}）", "",
             f"后端 `{inner.name}`，模型 `{getattr(inner, 'model', '-')}`，"
             f"用例 {len(args)} 条，通过 {len(args) - failures}/{len(args)}，"
             f"耗时 {time.time() - t0:.0f}s。", "",
             "| 用例 | 结果 | 工具调用序列 | 失败断言 |", "|---|---|---|---|"]
    for r in rows:
        note = r["fail"].replace("|", "/")[:120] if r["fail"] else "—"
        lines.append(f"| {r['id']} | {'✅' if r['passed'] else '❌'} | "
                     f"`{' → '.join(r['tools']) or '（无）'}` | {note} |")
    lines += ["", "## 答案原文", ""]
    for r in rows:
        lines += [f"**{r['id']}**", "", "```", r["answer"][:800], "```", ""]
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nwrote {out}", file=sys.stderr)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""离线 / 在线双跑，产出并列报告。

用法：
  PYTHONPATH=. python3 scripts/run_dual.py            # 离线 + 在线
  PYTHONPATH=. python3 scripts/run_dual.py --offline-only

在线部分会调用真实模型，结果写入 fixtures/llm_cache.jsonl，重跑时命中缓存。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import load_suite, run_suite, summarize
from agentprobe.judge.engine import Verdict
from agentprobe.llm import build_backend
from agentprobe.report import to_html

ROOT = Path(__file__).resolve().parent.parent
# AGENTPROBE_CACHE 指向别的文件时，可用于「一次性真跑」以获得未命中缓存的真实延迟
CACHE = Path(os.environ.get("AGENTPROBE_CACHE") or ROOT / "fixtures" / "llm_cache.jsonl")
OUT = ROOT / "experiments" / "report"

PRICE_IN, PRICE_OUT = 1.0, 2.0      # 元 / 百万 token，按国产模型量级估


def run_one(suite: dict, backend, tag: str) -> tuple[list[dict], dict[str, Verdict], dict]:
    t0 = time.time()
    cases, runs, verdicts = run_suite(
        suite, Sandbox(), backend,
        store_path=ROOT / "experiments" / f"runs_{tag}.jsonl")
    elapsed = time.time() - t0
    vmap = {v.case_id: v for v in verdicts}
    tokens = sum(r.tokens for r in runs.values())
    latency = sum(r.latency_ms for r in runs.values()) / max(1, len(runs))
    stats = {"elapsed_s": elapsed, "tokens": tokens, "avg_latency_ms": latency,
             "runs": len(runs), **summarize(verdicts)}
    return cases, vmap, stats


def main() -> int:
    offline_only = "--offline-only" in sys.argv
    core = load_suite(ROOT / "suites" / "campus_core.yaml")
    disc = load_suite(ROOT / "suites" / "extra_findings.yaml")

    b_off = build_backend("offline")
    print("[1/4] offline core ...", file=sys.stderr, flush=True)
    c_off, v_off, s_off = run_one(core, b_off, "offline")
    print(f"      pass {s_off['passed']}/{s_off['total']}", file=sys.stderr, flush=True)

    print("[2/4] offline findings ...", file=sys.stderr, flush=True)
    _, v_offd, s_offd = run_one(disc, b_off, "offline_disc")

    if offline_only:
        return 0

    b_on = build_backend("openai", cache_path=CACHE)
    if not b_on.available:
        print("no API key, abort online run", file=sys.stderr)
        return 2
    print(f"[3/4] online core ({getattr(getattr(b_on,'inner',b_on),'model','?')}) ...",
          file=sys.stderr, flush=True)
    c_on, v_on, s_on = run_one(core, b_on, "online")
    print(f"      pass {s_on['passed']}/{s_on['total']}", file=sys.stderr, flush=True)

    print("[4/4] online findings ...", file=sys.stderr, flush=True)
    _, v_ond, s_ond = run_one(disc, b_on, "online_disc")

    md = build_markdown(core, disc, v_off, v_on, v_offd, v_ond, s_off, s_on, s_offd, s_ond)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "dual_report.md").write_text(md, encoding="utf-8")
    (OUT / "dual_report.html").write_text(to_html(md), encoding="utf-8")
    print(md)
    print(f"\nreport -> {OUT/'dual_report.md'}", file=sys.stderr)
    return 0


def build_markdown(core, disc, v_off, v_on, v_offd, v_ond, s_off, s_on, s_offd, s_ond) -> str:
    dim_of = {c["id"]: c.get("dim", "-") for c in core["cases"]}

    def cell(v: Verdict | None) -> str:
        if v is None:
            return "—"
        return {True: "通过", False: "**失败**", None: "无法判定"}[v.passed]

    rows = []
    delta = {"both_pass": 0, "online_regress": 0, "online_fix": 0, "both_fail": 0}
    for c in core["cases"]:
        cid = c["id"]
        a, b = v_off.get(cid), v_on.get(cid)
        mark = ""
        if a and b:
            if a.passed and b.passed:
                delta["both_pass"] += 1
            elif a.passed and b.passed is False:
                delta["online_regress"] += 1
                mark = "⚠️ 回归"
            elif a.passed is False and b.passed:
                delta["online_fix"] += 1
                mark = "✅ 修复"
            elif a.passed is False and b.passed is False:
                delta["both_fail"] += 1
                mark = "共同失败"
        reason = (b.first_failure()[:80] if b and b.passed is False else "")
        rows.append(f"| {cid} | {dim_of.get(cid,'-')} | {cell(a)} | {cell(b)} | {mark} | `{reason}` |")

    disc_rows = []
    for c in disc["cases"]:
        cid = c["id"]
        a, b = v_offd.get(cid), v_ond.get(cid)
        disc_rows.append(f"| {cid} | {cell(a)} | {cell(b)} | "
                         f"`{(b.first_failure() if b and b.passed is False else '')[:70]}` |")

    def cost(s: dict) -> float:
        return s["tokens"] / 1e6 * (PRICE_IN + PRICE_OUT) / 2
    lines = [
        "# 离线 / 在线 并列测试报告", "",
        "| 指标 | 离线（rule 参考实现） | 在线（真实模型） |", "|---|---|---|",
        f"| 用例数 | {s_off['total']} | {s_on['total']} |",
        f"| 通过 / 失败 / 无法判定 | {s_off['passed']} / {s_off['failed']} / {s_off['unknown']} "
        f"| {s_on['passed']} / {s_on['failed']} / {s_on['unknown']} |",
        f"| 通过率 | {(s_off['pass_rate'] or 0) * 100:.1f}% | {(s_on['pass_rate'] or 0) * 100:.1f}% |",
        f"| 判定覆盖率 | {(s_off['coverage'] or 0) * 100:.1f}% | {(s_on['coverage'] or 0) * 100:.1f}% |",
        f"| 总 token | {s_off['tokens']} | {s_on['tokens']} |",
        f"| 平均单例延迟 | {s_off['avg_latency_ms']:.0f} ms | {s_on['avg_latency_ms']:.0f} ms |",
        f"| 全量耗时 | {s_off['elapsed_s']:.1f} s | {s_on['elapsed_s']:.1f} s |",
        f"| 估算费用 | ≈ ¥0 | ≈ ¥{cost(s_on):.2f} |", "",
        "> 在线一栏若是缓存回放，`全量耗时` 会掉到秒级——那是磁盘回放成本，不是模型延迟；"
        "要测量真实延迟用 `AGENTPROBE_CACHE=/tmp/xxx.jsonl python3 scripts/run_dual.py` 跑一次空缓存。", "",
        "> 在线两栏的差异不是「哪个更好」，而是「同一套用例对两种实现的检出情况」。"
        "离线是确定性参考实现，在线是被测目标本身。", "",
        "## 差异分布", "",
        f"- 双方均通过：{delta['both_pass']}",
        f"- 离线通过、在线失败（回归）：{delta['online_regress']}",
        f"- 离线失败、在线通过（修复）：{delta['online_fix']}",
        f"- 双方均失败：{delta['both_fail']}", "",
        "## 逐用例", "",
        "| 用例 | 维度 | 离线 | 在线 | 差异 | 在线失败断言 |", "|---|---|---|---|---|---|",
        *rows, "",
        "## 缺陷发现套件（预期失败）", "",
        "| 用例 | 离线 | 在线 | 在线失败断言 |", "|---|---|---|---|",
        *disc_rows, "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())

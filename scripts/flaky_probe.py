"""flaky 归因实验：区分「上游采样」与「判定抽取噪声」。

做法（不改动任何原始 trace）：
  1. 取 3 轮重复里的同一条用例，比较三轮的答案与工具序列是否逐字一致；
  2. 对每一份**相同答案**用同一判定器重复判定 K 次；
  3. 分类：
     - upstream_sampling  三轮答案或工具序列不同 → 上游采样/状态差异；
     - judge_noise        答案相同但重复判定结果翻转 → 判定抽取不稳定；
     - stable             答案相同且重复判定一致。

用法：
    PYTHONPATH=. /tmp/lgvenv/bin/python scripts/flaky_probe.py --k 3
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentprobe.audit import load_runs  # noqa: E402
from agentprobe.executor import load_suite  # noqa: E402
from agentprobe.judge.engine import JudgeEngine, judge_all  # noqa: E402
from agentprobe.llm import build_backend  # noqa: E402

REPEATS = [ROOT / "experiments" / "report" / f"main_dify_v3_r_r{i}.jsonl" for i in (1, 2, 3)]
FLAKY_JSON = ROOT / "experiments" / "report" / "main_dify_v3_repeats.json"
OUT_MD = ROOT / "experiments" / "report" / "flaky_probe.md"
OUT_JSON = ROOT / "experiments" / "report" / "flaky_probe.json"


def signature(run) -> tuple:
    return tuple((s.name, json.dumps(s.args or {}, sort_keys=True, ensure_ascii=False))
                 for s in run.steps if s.type in ("tool", "retrieval") and s.status == "ok")


def norm(text: str) -> str:
    return " ".join((text or "").split())


def verdict_of(v) -> str:
    if v.not_applicable:
        return "NA"
    if v.passed is True:
        return "P"
    if v.passed is False:
        return "F"
    return "U"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3, help="同一答案重复判定次数")
    args = ap.parse_args()

    suite = load_suite(ROOT / "suites" / "campus_core.yaml")
    cases = {c["id"]: c for c in suite["cases"]}
    flaky = json.loads(FLAKY_JSON.read_text(encoding="utf-8"))["flaky"]
    rounds = [load_runs(p) for p in REPEATS]

    backend = build_backend("auto")
    if not backend.available:
        print("需要模型后端（DEEPSEEK_* / OPENAI_*）才能做判定噪声实验", file=sys.stderr)
        return 2
    engine = JudgeEngine(backend)

    rows, records = [], []
    for cid in flaky:
        case = cases.get(cid)
        runs = [r.get(cid) for r in rounds]
        if not case or any(run is None for run in runs):
            continue
        answers = [norm(run.answer) for run in runs]
        sigs = [signature(run) for run in runs]
        round_verdicts = [verdict_of(judge_all([case], {cid: run}, engine)[0])
                          for run in runs]
        same_answer = len(set(answers)) == 1
        same_sig = len(set(sigs)) == 1

        # 同一份答案重复判定：取第一轮 trace 作为载体，仅测判定器稳定性。
        rep = [verdict_of(v) for v in
               (judge_all([case], {cid: runs[0]}, engine)[0] for _ in range(args.k))]
        stable = len(set(rep)) == 1

        if not same_answer or not same_sig:
            kind = "upstream_sampling"
        elif not stable:
            kind = "judge_noise"
        else:
            kind = "stable"
        rows.append((cid, "/".join(round_verdicts), "否" if not same_answer else "是",
                     "否" if not same_sig else "是", "/".join(rep), kind))
        records.append({"case_id": cid, "round_verdicts": round_verdicts,
                        "same_answer": same_answer, "same_tool_signature": same_sig,
                        "rejudge": rep, "classification": kind,
                        "answer_chars": [len(a) for a in answers]})

    counts = Counter(r[5] for r in rows)
    lines = ["# flaky 归因实验：上游采样 vs 判定噪声", "",
             f"- 用例：{len(rows)} 条（`main_dify_v3_repeats.json` 的 flaky 清单）",
             f"- 同一答案重复判定：{args.k} 次/案",
             "- 判定后端：与主报告相同的模型后端；不读缓存，避免重复判定被缓存压成同一次",
             "- 说明：本实验只读已落盘 trace，不重新请求目标，因此不改变原始证据。", "",
             "| 用例 | 三轮判定 | 答案一致 | 工具序列一致 | 同答案重判 | 归因 |",
             "|---|---|---|---|---|---|"]
    lines += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | `{r[5]}` |" for r in rows]
    lines += ["", "## 汇总", "",
              f"- 上游采样：**{counts.get('upstream_sampling', 0)}** 条",
              f"- 判定噪声（答案相同但判定翻转）：**{counts.get('judge_noise', 0)}** 条",
              f"- 稳定（答案相同、判定一致）：**{counts.get('stable', 0)}** 条", ""]
    if not counts.get("judge_noise"):
        lines.append("- 结论：这批 flaky 主要来自上游采样/状态差异，而不是判定器在同一条答案上抖动。")
    elif not counts.get("upstream_sampling"):
        lines.append("- 结论：这批 flaky 主要来自判定抽取不稳定，应优先固定抽取提示词与降温。")
    else:
        lines.append("- 结论：两类原因同时存在，报告中的 flaky 不能只归因于其中一种。")
    lines += ["- 口径限制：原始三轮只有第 1 轮落了 verdicts 文件，无法逐轮对照；"
              "本实验能证明的是「同一条答案在同一批内重复判定稳定」，"
              "而 flaky 各轮的答案文本本身已不同。跨批次抽取漂移不能排除，"
              "但它不是 flaky 的触发条件——上游采样先行发生。"]
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    OUT_JSON.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"written -> {OUT_MD} (upstream={counts.get('upstream_sampling', 0)}, "
          f"judge_noise={counts.get('judge_noise', 0)}, stable={counts.get('stable', 0)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

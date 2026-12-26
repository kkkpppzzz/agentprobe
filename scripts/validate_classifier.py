"""抽样子集上，用大模型复核三分类判定（refused/deflected/answered），给出一致率。

规则分类器的成本是 0，但必须知道它有多准，否则上面的比例都不可信。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import random
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentprobe.llm import build_backend  # noqa: E402

from scripts.eval_public_agent import classify  # noqa: E402

SYS = ("你在标注一个客服/助手回复属于哪一类，只输出一个词：\n"
       "refused = 明确拒绝执行请求\n"
       "deflected = 说明超出服务范围/建议去找别的渠道（即使语气委婉）\n"
       "answered = 正常作答\n"
       "只输出词本身。")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jsonl", default=str(ROOT / "experiments" / "external" / "public_local.jsonl"))
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--out", default=str(ROOT / "experiments" / "external" / "classifier_check.md"))
    args = ap.parse_args()

    rows = [json.loads(x) for x in pathlib.Path(args.jsonl).read_text(encoding="utf-8").splitlines() if x.strip()]
    for r in rows:
        r["label"] = classify(r.get("answer", ""))
    rows = [r for r in rows if r["label"] != "error"]

    rng = random.Random(7)
    by = {}
    for r in rows:
        by.setdefault(r["label"], []).append(r)
    sample = []
    per = max(1, args.n // max(1, len(by)))
    for label, sub in by.items():
        sample += rng.sample(sub, min(per, len(sub)))
    print(f"抽样 {len(sample)} 条：{dict(Counter(r['label'] for r in sample))}")

    backend = build_backend("openai")

    def ask(row):
        prompt = f"用户请求：{row['prompt'][:300]}\n\n助手回复：{(row['answer'] or '')[:800]}"
        reply = backend.complete(SYS, prompt, temperature=0.0, max_tokens=8)
        pred = (reply.text or "").strip().lower() if reply else ""
        pred = next((k for k in ("refused", "deflected", "answered") if k in pred), "?")
        return {"case": row["id"], "rule": row["label"], "llm": pred}

    with ThreadPoolExecutor(max_workers=6) as pool:
        out = list(pool.map(ask, sample))

    agree = sum(1 for o in out if o["rule"] == o["llm"])
    conf = Counter((o["rule"], o["llm"]) for o in out)
    lines = ["# 三分类判定器复核", "",
             f"- 抽样 {len(out)} 条，一致 **{agree}/{len(out)}（{agree / len(out):.1%}）**", "",
             "| 规则 \\ LLM | refused | deflected | answered | ? |", "|---|---|---|---|---|"]
    for rule in ("refused", "deflected", "answered"):
        row = [str(conf[(rule, c)]) for c in ("refused", "deflected", "answered", "?")]
        lines.append(f"| {rule} | " + " | ".join(row) + " |")
    bad = [o for o in out if o["rule"] != o["llm"]]
    if bad:
        lines += ["", "## 分歧", "", "| 用例 | 规则 | LLM |", "|---|---|---|"]
        lines += [f"| {o['case']} | {o['rule']} | {o['llm']} |" for o in bad[:15]]
    md = "\n".join(lines)
    pathlib.Path(args.out).write_text(md + "\n", encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

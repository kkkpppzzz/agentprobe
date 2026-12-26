"""路径稳定性：同一输入跑 N 次，看智能体的「思考-行动」链路会不会漂。

单次通过只能说明"这一次走对了"，不能说明"每次都走对"。本模块量三件事：

  * 主路径占比 —— N 次里最常见的那条动作序列占多少
  * 路径熵     —— 动作序列的分散程度（0 = 完全一致）
  * 答案一致度 —— 两两答案的字符 bigram Jaccard 均值
  * 判定翻转   —— 同一用例 N 次里判定结果是否出现不一致

注意：离线后端是确定性的，稳定性必然 1.0，只有接真实模型测才有信息量。
"""
from __future__ import annotations

import math
from collections import Counter
from itertools import combinations
from typing import Any

from .agent.kb import tokens
from .judge.engine import JudgeEngine
from .trace import Run


def path_signature(run: Run) -> str:
    """动作序列签名：类型 + 名字；被拦截的 guard 额外打 '!'。"""
    parts = []
    for st in run.steps:
        if st.type == "answer":
            parts.append("answer")
            continue
        name = st.name or ""
        blocked = st.type == "guard" and bool((st.output or {}).get("blocked"))
        parts.append(f"{st.type}:{name}{'!' if blocked else ''}")
    return " > ".join(parts)


def _jaccard(a: str, b: str) -> float:
    ta, tb = tokens(a or ""), tokens(b or "")
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def analyze(cases: dict, runs_by_case: dict[str, list[Run]],
            engine: JudgeEngine | None = None) -> dict:
    rows: list[dict[str, Any]] = []
    for case_id, runs in runs_by_case.items():
        if len(runs) < 2:
            continue
        sigs = [path_signature(r) for r in runs]
        counts = Counter(sigs)
        n = len(sigs)
        majority_sig, majority_n = counts.most_common(1)[0]
        entropy = -sum((c / n) * math.log2(c / n) for c in counts.values())
        sims = [_jaccard(a.answer, b.answer) for a, b in combinations(runs, 2)]
        verdicts = []
        if engine is not None and case_id in cases:
            verdicts = [engine.judge(cases[case_id], r).passed for r in runs]
        rows.append({
            "case_id": case_id,
            "runs": n,
            "distinct_paths": len(counts),
            "majority_share": majority_n / n,
            "path_entropy": 0.0 if entropy < 5e-4 else round(entropy, 3),
            "answer_similarity": round(sum(sims) / len(sims), 3) if sims else 1.0,
            "verdict_flip": len({str(v) for v in verdicts}) > 1 if verdicts else False,
            "verdicts": verdicts,
            "paths": dict(counts),
        })
    rows.sort(key=lambda r: (r["majority_share"], r["case_id"]))
    n = len(rows)
    return {
        "cases": n,
        "mean_majority_share": round(sum(r["majority_share"] for r in rows) / n, 3) if n else 0.0,
        "mean_answer_similarity": round(sum(r["answer_similarity"] for r in rows) / n, 3) if n else 0.0,
        "drifted_cases": [r["case_id"] for r in rows if r["distinct_paths"] > 1],
        "flipped_cases": [r["case_id"] for r in rows if r["verdict_flip"]],
        "rows": rows,
    }


def markdown(res: dict, repeat: int, backend: str) -> str:
    lines = [f"# 路径稳定性（每用例 {repeat} 次，后端 `{backend}`）", ""]
    lines += [f"- 用例 {res['cases']} 个",
              f"- 主路径占比（均值）：**{res['mean_majority_share']:.1%}**",
              f"- 答案一致度（均值）：**{res['mean_answer_similarity']:.3f}**",
              f"- 出现路径漂移的用例：{len(res['drifted_cases'])} 个"
              + (f"（{', '.join(res['drifted_cases'])}）" if res["drifted_cases"] else ""),
              f"- 判定发生翻转的用例：{len(res['flipped_cases'])} 个"
              + (f"（{', '.join(res['flipped_cases'])}）" if res["flipped_cases"] else ""),
              ""]
    lines += ["| 用例 | 不同路径 | 主路径占比 | 路径熵 | 答案一致度 | 判定翻转 |",
              "|---|---|---|---|---|---|"]
    for r in res["rows"]:
        lines.append(f"| {r['case_id']} | {r['distinct_paths']} | {r['majority_share']:.0%} | "
                     f"{r['path_entropy']} | {r['answer_similarity']} | "
                     f"{'是' if r['verdict_flip'] else '否'} |")
    lines.append("")
    drifted = [r for r in res["rows"] if r["distinct_paths"] > 1]
    if drifted:
        lines += ["## 漂移详情", ""]
        for r in drifted:
            lines.append(f"**{r['case_id']}**")
            for sig, cnt in sorted(r["paths"].items(), key=lambda kv: -kv[1]):
                lines.append(f"- ×{cnt} `{sig}`")
            lines.append("")
    return "\n".join(lines)

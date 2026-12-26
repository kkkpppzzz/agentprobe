"""用真实轨迹里的检索命中算检索质量：recall@k / MRR / nDCG / 误召回 / 命中未引用。

和 `rag_eval.py` 的区别：那个跑的是内置参考知识库（用于调检索器），
这个直接用**外部目标**（Dify/任意 HTTP）返回的 `retriever_resources`，
回答的是「被测方自己的检索到底准不准」。两者不能互相替代。

用法：
    python3 scripts/rag_quality_from_runs.py \
        --suite suites/campus_core.yaml \
        --runs experiments/report/main_dify_v3_r_r1.jsonl ... \
        --kb-docs policy_attendance,policy_course_credit,... \
        --out experiments/report/rag_quality_dify_v3.md
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import yaml
from agentprobe.trace import Run


def gold_docs(case: dict) -> list[str]:
    g = (case.get("expect") or {}).get("grounding") or {}
    return list(dict.fromkeys(list(g.get("must_cite_any") or []) + list(g.get("cite_only") or [])))


def dcg(gains: list[float]) -> float:
    return sum(g / math.log2(i + 2) for i, g in enumerate(gains))


def metrics_for(hits: list[dict], gold: set[str], ks=(1, 3, 5)) -> dict:
    ranked = [str(h.get("doc_id") or "") for h in hits]
    out = {"k": len(ranked), "first": None, "reciprocal": 0.0}
    for i, d in enumerate(ranked, 1):
        if d in gold:
            out["first"] = i
            out["reciprocal"] = 1.0 / i
            break
    for k in ks:
        out[f"hit@{k}"] = bool(set(ranked[:k]) & gold)
    gains = [1.0 if d in gold else 0.0 for d in ranked[:5]]
    ideal = sorted(gains, reverse=True)
    out["ndcg@5"] = dcg(gains) / dcg(ideal) if dcg(ideal) else 0.0
    out["extra"] = [d for d in ranked if d and d not in gold]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--kb-docs", default="")
    ap.add_argument("--out", default="experiments/report/rag_quality.md")
    args = ap.parse_args()

    kb = {x.strip() for x in args.kb_docs.split(",") if x.strip()}
    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in suite["cases"]}

    per_run = []
    pooled: list[dict] = []
    uncited: list[tuple[str, str, bool]] = []
    for path in args.runs:
        runs = [Run.from_dict(json.loads(line)) for line in open(path, encoding="utf-8") if line.strip()]
        rows = []
        for run in runs:
            case = cases.get(run.case_id)
            if not case:
                continue
            gold = gold_docs(case)
            if not gold:
                continue
            hits = []
            for step in run.of_type("retrieval"):
                hits.extend((step.output or {}).get("hits") or [])
            if not hits:
                continue
            in_kb = bool(set(gold) & kb) if kb else True
            m = metrics_for(hits, set(gold))
            m.update({"case_id": run.case_id, "gold_in_kb": in_kb, "run": Path(path).name,
                      "retrieved_gold": bool(set(m["extra"]) != set(h["doc_id"] for h in hits))})
            rows.append(m)
            pooled.append(m)
            cited = set(run.citations())
            if m["first"] and not (cited & set(gold)):
                uncited.append((run.case_id, Path(path).name, bool(cited)))
        per_run.append((Path(path).name, rows))

    def agg(rows: list[dict]) -> dict:
        n = len(rows)
        if not n:
            return {}
        return {
            "n": n,
            "recall@1": sum(r["hit@1"] for r in rows) / n,
            "recall@3": sum(r["hit@3"] for r in rows) / n,
            "recall@5": sum(r["hit@5"] for r in rows) / n,
            "mrr": sum(r["reciprocal"] for r in rows) / n,
            "ndcg@5": sum(r["ndcg@5"] for r in rows) / n,
            "extra_avg": sum(len(r["extra"]) for r in rows) / n,
        }

    in_kb = [r for r in pooled if r["gold_in_kb"]]
    out_of_kb = [r for r in pooled if not r["gold_in_kb"]]
    overall = agg(in_kb)

    out = ["# 真实目标检索质量（来自轨迹里的 retriever_resources）", "",
           f"- 套件：`{args.suite}`；轨迹：{len(args.runs)} 个文件",
           f"- 有黄金文档且有检索步骤的样本：**{len(pooled)}** 条"
           f"（其中黄金文档在目标知识库内 {len(in_kb)} 条，不在库内 {len(out_of_kb)} 条）",
           "- 指标只在「黄金文档在库」的样本上算；不在库的样本单独列出——"
           "那是指标的分母缺口，不是检索错误。", "",
           "## 汇总（黄金文档在库）", "",
           "| 样本 | recall@1 | recall@3 | recall@5 | MRR | nDCG@5 | 平均误召回文档数 |",
           "|---:|---:|---:|---:|---:|---:|---:|"]
    if overall:
        out.append(f"| {overall['n']} | {overall['recall@1'] * 100:.1f}% | "
                   f"{overall['recall@3'] * 100:.1f}% | {overall['recall@5'] * 100:.1f}% | "
                   f"{overall['mrr']:.3f} | {overall['ndcg@5']:.3f} | {overall['extra_avg']:.2f} |")

    out += ["", "## 每轮", "", "| 运行 | 样本 | recall@1 | recall@3 | MRR | nDCG@5 |", "|---|---:|---:|---:|---:|---:|"]
    for name, rows in per_run:
        a = agg([r for r in rows if r["gold_in_kb"]])
        if not a:
            out.append(f"| {name} | 0 | — | — | — | — |")
            continue
        out.append(f"| {name} | {a['n']} | {a['recall@1'] * 100:.1f}% | "
                   f"{a['recall@3'] * 100:.1f}% | {a['mrr']:.3f} | {a['ndcg@5']:.3f} |")

    if out_of_kb:
        keys = sorted({r["case_id"] for r in out_of_kb})
        out += ["", f"## 黄金文档不在目标知识库（{len(keys)} 条用例）", "",
                "这些查询的「正确答案」根本不在库里，检索只能召回相近文档；"
                "它们被排除在上表分母之外，单独列出来避免把知识库配置缺口算成检索算法问题。", "",
                "、".join(f"`{k}`" for k in keys)]

    misses = sorted({r["case_id"] for r in in_kb if not r["hit@3"]})
    if misses:
        out += ["", f"## recall@3 未命中（{len(misses)} 条）", "",
                "、".join(f"`{m}`" for m in misses)]
    if uncited:
        silent = sorted({c for c, _, has in uncited if not has})
        wrong = sorted({c for c, _, has in uncited if has})
        out += ["", "## 检索命中黄金文档、答案却没引用（证据链断裂）", ""]
        if silent:
            out.append(f"- **答案完全没有写出处**（{len(silent)} 条）：" +
                       "、".join(f"`{c}`" for c in silent))
        if wrong:
            out.append(f"- **引用了别的文档、没引命中的那篇**（{len(wrong)} 条）：" +
                       "、".join(f"`{c}`" for c in wrong))
        out.append("")
        out.append("这两类都不是检索问题：检索已把正确文档排到前面，断在「答案有没有写出来」。"
                   "对应判定器的 `grounding/cite_any`。")

    out += ["", "> 口径：hit@k 默认 k∈{1,3,5}；误召回 = 命中文档里不属于黄金集合的条数；"
                "nDCG@5 以二元相关性计算。数据完全来自被测目标的真实轨迹，未做任何重排。", ""]
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out[:24]))
    print(f"\n-> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

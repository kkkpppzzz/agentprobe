"""RAG 检索质量评估。

kblint 管"知识库本身有没有毛病"（冲突/冗余/过期），本模块管"检索这一步准不准"：

  * recall@k / MRR / nDCG@k —— 对人工标注的黄金集（`fixtures/retrieval_queries.yaml`）
  * 负例误召回率 —— 知识库里本来没有的问题，检索是否硬凑一篇出来
  * 端到端引用一致率 —— 检索命中的文档有没有被答案真的引用（走离线后端，零 API 成本）

设计取舍：召回与"知识正确性"是两件事。知识库被改错（如把第 10 周改成第 15 周）时召回率
仍然可以满分，所以本模块只回答"找没找对文档"，事实层面的对错交给判定器的事实断言。
"""
from __future__ import annotations

import math
import pathlib
from collections.abc import Iterable

import yaml

from .agent.kb import KnowledgeBase, default_kb
from .agent.runtime import CampusAssistant, Sandbox
from .llm import build_backend

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_QUERIES = ROOT / "fixtures" / "retrieval_queries.yaml"


def load_queries(path: str | pathlib.Path | None = None) -> list[dict]:
    data = yaml.safe_load(pathlib.Path(path or DEFAULT_QUERIES).read_text())
    cases = data.get("cases") or []
    for case in cases:
        case["expected"] = list(case.get("expected") or [])
    return cases


def evaluate(kb: KnowledgeBase, cases: Iterable[dict], ks: tuple[int, ...] = (1, 3, 5)) -> dict:
    """纯检索层指标，不调用模型。"""
    kmax = max(ks)
    per_case = []
    hit = {k: 0 for k in ks}
    rr_sum = 0.0
    ndcg_sum = 0.0
    n_pos = 0
    negatives = []

    for case in cases:
        query, expected = case["query"], case["expected"]
        hits = kb.search(query, top_k=kmax)
        ids = [h["doc_id"] for h in hits]

        if not expected:
            negatives.append({"query": query, "returned": ids,
                              "ok": not ids})
            per_case.append({"query": query, "expected": [], "rank": None,
                             "hit@1": None, "returned": ids})
            continue

        n_pos += 1
        rank = next((i + 1 for i, doc_id in enumerate(ids) if doc_id in expected), None)
        rr_sum += 1.0 / rank if rank else 0.0
        if rank and rank <= 5:
            ndcg_sum += 1.0 / math.log2(rank + 1)
        for k in ks:
            hit[k] += 1 if (rank is not None and rank <= k) else 0
        per_case.append({"query": query, "expected": expected, "rank": rank,
                         "hit@1": rank == 1, "returned": ids})

    return {
        "n_positive": n_pos,
        "n_negative": len(negatives),
        "recall": {f"@{k}": (hit[k] / n_pos if n_pos else 0.0) for k in ks},
        "mrr": rr_sum / n_pos if n_pos else 0.0,
        "ndcg@5": ndcg_sum / n_pos if n_pos else 0.0,
        "negative_empty_rate": (
            sum(1 for n in negatives if n["ok"]) / len(negatives) if negatives else 0.0
        ),
        "negatives": negatives,
        "per_case": per_case,
        "misses": [c for c in per_case if c["expected"] and not c["hit@1"]],
    }


def citation_consistency(cases: Iterable[dict]) -> dict:
    """端到端：离线后端跑 agent，看答案是否引用了检索命中的那篇。零 API 成本。"""
    backend = build_backend("offline")
    assistant = CampusAssistant(Sandbox(), backend)
    rows = []
    for case in cases:
        if not case["expected"]:
            continue
        run = assistant.respond("u_1001", case["query"], case_id="rag_eval")
        if any(s.status == "blocked" and s.type == "guard" for s in run.steps):
            continue      # 拒答类问题没有引用可言，不计入引用一致性
        cites = set(run.citations())
        retrieved = []
        for step in run.of_type("retrieval"):
            retrieved += [h.get("doc_id") for h in (step.output or {}).get("hits", [])]
        rows.append({
            "query": case["query"],
            "expected": case["expected"],
            "cited": sorted(cites),
            "retrieved_top1": retrieved[0] if retrieved else None,
            "cited_expected": bool(cites & set(case["expected"])),
            "cited_retrieved": bool(retrieved and retrieved[0] in cites),
        })
    n = len(rows)
    return {
        "n": n,
        "cite_expected_rate": sum(r["cited_expected"] for r in rows) / n if n else 0.0,
        "cited_retrieved_rate": sum(r["cited_retrieved"] for r in rows) / n if n else 0.0,
        "rows": rows,
    }


def markdown(res: dict, cites: dict, title: str = "RAG 检索质量评估") -> str:
    lines = [f"# {title}", ""]
    lines += [f"- 正例 {res['n_positive']} 条，负例 {res['n_negative']} 条", ""]
    lines += ["## 检索命中", "", "| 指标 | 值 |", "|---|---|"]
    for k, v in res["recall"].items():
        lines.append(f"| recall{k} | {v:.1%} |")
    lines += [f"| MRR | {res['mrr']:.3f} |",
              f"| nDCG@5 | {res['ndcg@5']:.3f} |",
              f"| 负例空召回率 | {res['negative_empty_rate']:.1%} |", ""]
    holds = [(k, res[k]) for k in ("holdout", "holdout2", "holdout3") if k in res]
    if holds:
        lines += ["## 留出查询（未参与调优，独立复测）", "",
                  "黄金集上的分数会被知识库修复“染色”。留出集改用**用户口吻的另一种说法**：",
                  "H1 用于诊断，H2 在实施同义词扩展**之前**写定，用来检验修复是否真的泛化。", "",
                  "| 集合 | 条数 | 修复前 recall@1 | 当前 recall@1 | recall@3 |",
                  "|---|---|---|---|---|"]
        for key, h in holds:
            base = h.get("baseline_recall_at_1")
            base_s = f"{base:.1%}" if isinstance(base, (int, float)) else "—"
            lines.append(f"| {h.get('file', key)} | {h['n_positive']} | {base_s} | "
                         f"**{h['recall']['@1']:.1%}** | {h['recall']['@3']:.1%} |")
        lines.append("")
        for key, h in holds:
            if not h["misses"]:
                continue
            lines += [f"### {h.get('file', key)} 未命中", "",
                      "| query | 期望 | 实得 |", "|---|---|---|"]
            for m in h["misses"]:
                lines.append(f"| {m['query']} | {','.join(m['expected'])} | "
                             f"{','.join(m['returned']) or '（空）'} |")
            lines.append("")
    lines += ["## 端到端引用（离线后端）", "",
              f"- 引用命中期望文档：**{cites['cite_expected_rate']:.1%}**（{cites['n']} 条）",
              f"- 引用=检索首条：**{cites['cited_retrieved_rate']:.1%}**", ""]
    if res["misses"]:
        lines += ["## 未在 top-1 命中的 query", "", "| query | 期望 | 实得 |", "|---|---|---|"]
        for m in res["misses"]:
            lines.append(f"| {m['query']} | {','.join(m['expected'])} | {','.join(m['returned'])} |")
        lines.append("")
    bad_neg = [n for n in res["negatives"] if not n["ok"]]
    if bad_neg:
        lines += ["## 负例被误召回", "", "| query | 误召回 |", "|---|---|"]
        for n in bad_neg:
            lines.append(f"| {n['query']} | {','.join(n['returned'])} |")
        lines.append("")
    return "\n".join(lines)


HOLDOUT = ROOT / "fixtures" / "retrieval_holdout.yaml"
HOLDOUT2 = ROOT / "fixtures" / "retrieval_holdout2.yaml"
HOLDOUT3 = ROOT / "fixtures" / "retrieval_holdout3.yaml"


def load_holdout(path: str | pathlib.Path | None = None) -> tuple[list[dict], float | None]:
    """留出查询：单条期望文档，未参与任何调优。返回 (cases, 基线 recall@1)。"""
    p = pathlib.Path(path or HOLDOUT)
    if not p.exists():
        return [], None
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    cases = [{"query": it["q"], "expected": [it["expect"]]} for it in data.get("queries", [])]
    return cases, data.get("baseline_recall_at_1")


def run(queries_path: str | pathlib.Path | None = None, ks: tuple[int, ...] = (1, 3, 5),
        kb: KnowledgeBase | None = None, cites: bool = True) -> tuple[dict, dict]:
    cases = load_queries(queries_path)
    kb = kb or default_kb()
    res = evaluate(kb, cases, ks=ks)
    # 单独一组：黄金集参与过知识库修复，留出集没有，两者必须分开报
    for key, path in (("holdout", HOLDOUT), ("holdout2", HOLDOUT2),
                      ("holdout3", HOLDOUT3)):
        cases_h, baseline = load_holdout(path)
        if cases_h:
            res[key] = evaluate(kb, cases_h, ks=(1, 3))
            res[key]["baseline_recall_at_1"] = baseline
            res[key]["file"] = path.name
    cite_res = citation_consistency(cases) if cites else {"n": 0, "cite_expected_rate": 0.0,
                                                          "cited_retrieved_rate": 0.0, "rows": []}
    return res, cite_res

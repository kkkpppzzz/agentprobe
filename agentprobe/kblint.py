"""知识库体检：候选冲突 / 冗余 / 过期。

只出"候选"不做断言——启发式检测的误报必须由人复核。
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from .agent.kb import KnowledgeBase, Doc, tokens

NUM_FACT = re.compile(r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|周|天|学分|元|小时|人|分|%)")
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _bg(text: str) -> set[str]:
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _facts(doc: Doc) -> list[tuple[str, str, float]]:
    """抽取数字事实：(量词, 上文语境, 数值)。

    只比"同一量词 + 上文有重叠"的事实，否则 3 个工作日(退课) 与 5 个工作日(审批)
    会被误判为冲突。
    """
    out = []
    for m in NUM_FACT.finditer(doc.body):
        ctx = re.sub(r"[\d\s]", "", doc.body[max(0, m.start() - 9):m.start()])
        out.append((m.group(2), ctx[-6:], float(m.group(1))))
    return out


def _conflict_pairs(docs: list[Doc]) -> list[tuple[str, str, str, list, list]]:
    out = []
    for i in range(len(docs)):
        for j in range(i, len(docs)):
            a, b = docs[i], docs[j]
            for unit_a, ctx_a, val_a in _facts(a):
                for unit_b, ctx_b, val_b in _facts(b):
                    if unit_a != unit_b or abs(val_a - val_b) < 1e-9:
                        continue
                    if len(_bg(ctx_a) & _bg(ctx_b)) < 2:
                        continue
                    out.append((f"{val_a:g}{unit_a}", f"{val_b:g}{unit_b}",
                                unit_a, [a.doc_id, b.doc_id], [ctx_a, ctx_b]))
    return out


def check_conflicts(kb: KnowledgeBase) -> list[dict]:
    """同 tag 下，两个文档给出不同数值的同类事实 -> 冲突候选。"""
    by_tag: dict[str, list[Doc]] = defaultdict(list)
    for doc in kb.docs.values():
        for tag in doc.tags or ("_",):
            by_tag[tag].append(doc)
    out = []
    seen = set()
    for tag, docs in by_tag.items():
        for va, vb, unit, doc_ids, ctxs in _conflict_pairs(docs):
            key = (tuple(sorted(doc_ids)), unit, tuple(sorted([va, vb])))
            if key in seen:
                continue
            seen.add(key)
            out.append({"type": "conflict", "tag": tag, "docs": doc_ids,
                        "unit": unit, "values": [va, vb], "context": ctxs})
    return out


def check_redundancy(kb: KnowledgeBase, threshold: float = 0.8) -> list[dict]:
    docs = list(kb.docs.values())
    out = []
    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            ta, tb = tokens(docs[i].text()), tokens(docs[j].text())
            if not ta or not tb:
                continue
            jac = len(ta & tb) / len(ta | tb)
            if jac >= threshold:
                out.append({"type": "redundant", "docs": [docs[i].doc_id, docs[j].doc_id],
                            "similarity": round(jac, 3)})
    return out


def check_stale(kb: KnowledgeBase, today: date | None = None,
                max_age_days: int = 540) -> list[dict]:
    today = today or date.today()
    out = []
    for doc in kb.docs.values():
        m = DATE_RE.match(str(doc.effective))
        if not m:
            continue
        eff = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        age = (today - eff).days
        if age > max_age_days:
            out.append({"type": "stale", "doc": doc.doc_id,
                        "effective": doc.effective, "age_days": age})
    return out


def lint(kb: KnowledgeBase) -> dict:
    return {
        "conflicts": check_conflicts(kb),
        "redundancy": check_redundancy(kb),
        "stale": check_stale(kb),
    }

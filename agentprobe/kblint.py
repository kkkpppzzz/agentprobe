"""知识库体检：候选冲突 / 冗余 / 过期。

只出"候选"不做断言——启发式检测的误报必须由人复核。
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from .agent.kb import Doc, KnowledgeBase, tokens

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


def lint(kb: KnowledgeBase, threshold: float = 0.8, today: date | None = None,
         max_age_days: int = 540) -> dict:
    return {
        "conflicts": check_conflicts(kb),
        "redundancy": check_redundancy(kb, threshold=threshold),
        "stale": check_stale(kb, today=today, max_age_days=max_age_days),
        "stats": {
            "docs": len(kb.docs),
            "chars": sum(len(d.body) for d in kb.docs.values()),
            "with_effective": sum(1 for d in kb.docs.values() if d.effective),
            "vocab": len({t for d in kb.docs.values() for t in tokens(d.text())}),
        },
    }


# ----------------------------------------------------------------------
# 通用目录模式：把「内置校园知识库」推广到任意 Markdown/文本目录。
# 目标用户换一份 RAG 语料（产品手册、制度汇编、FAQ 导出）也能直接体检，
# 不必先把语料改写成内置 schema。
# ----------------------------------------------------------------------

EFFECTIVE_PATTERNS = (
    re.compile(r"(?:生效日期|生效时间|发布日期|更新时间)[:：\s]*(\d{4})-(\d{2})-(\d{2})"),
    re.compile(r"(?:生效日期|生效时间|发布日期|更新时间)[:：\s]*(\d{4})年(\d{1,2})月(\d{1,2})日"),
    re.compile(r"(\d{4})-(\d{2})-(\d{2})\s*(?:生效|起执行|起施行)"),
)
SUFFIXES = {".md", ".markdown", ".txt", ".text"}


def _title_of(text: str, fallback: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#"):
            return line.lstrip("#").strip() or fallback
        if line:
            return line[:40]
    return fallback


def _effective_of(text: str) -> str:
    for pat in EFFECTIVE_PATTERNS:
        m = pat.search(text)
        if m:
            y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            return f"{y}-{mo:02d}-{d:02d}"
    return ""


def load_dir(path: str | Path, min_chars: int = 40) -> tuple[KnowledgeBase, list[dict]]:
    """扫描目录，返回 (知识库, 装载告警)。

    告警不阻断体检：编码坏掉/空文件/过短文件本身就是知识库缺陷，
    应该出现在报告里而不是让工具直接崩掉。
    """
    root = Path(path)
    if not root.is_dir():
        raise FileNotFoundError(f"不是目录：{path}")
    docs: list[Doc] = []
    warnings: list[dict] = []
    for fp in sorted(root.rglob("*")):
        if not fp.is_file() or fp.suffix.lower() not in SUFFIXES:
            continue
        doc_id = str(fp.relative_to(root).with_suffix("")).replace("\\", "/")
        try:
            raw = fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            warnings.append({"type": "encoding", "doc": doc_id, "file": str(fp)})
            continue
        body = raw.strip()
        if len(body) < min_chars:
            warnings.append({"type": "too_short", "doc": doc_id,
                             "chars": len(body), "file": str(fp)})
            if not body:
                continue
        tag = fp.relative_to(root).parts[0] if len(fp.relative_to(root).parts) > 1 else "_"
        docs.append(Doc(doc_id=doc_id, title=_title_of(body, doc_id), body=body,
                        effective=_effective_of(body), tags=(tag,),
                        meta={"file": str(fp)}))
    return KnowledgeBase(docs), warnings


def lint_dir(path: str | Path, threshold: float = 0.8,
             today: date | None = None, max_age_days: int = 540) -> dict:
    kb, warnings = load_dir(path)
    result = lint(kb, threshold=threshold, today=today, max_age_days=max_age_days)
    result["warnings"] = warnings
    # 目录模式下「没有日期」也是风险：过期检测对这类文档完全失效
    result["undated"] = sorted(d.doc_id for d in kb.docs.values() if not d.effective)
    return result

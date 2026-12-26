"""目录模式保真度验证：把内置知识库导出成 Markdown 目录再读回来，指标必须一致。

目的不是再测一遍检索，而是证明「kb-lint --dir / 目录模式」不是另一套简化实现：
同一批文档从 schema 导出成文件、再由目录模式装载，检索指标与条目必须与原知识库完全相同。
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from agentprobe import kblint
from agentprobe.agent.kb import default_kb
from agentprobe.rag_eval import evaluate, load_queries

ROOT = Path(__file__).resolve().parent.parent


def export(kb, root: Path) -> int:
    for doc in kb.docs.values():
        body = f"# {doc.title}\n\n生效日期：{doc.effective}\n\n{doc.body}\n"
        (root / f"{doc.doc_id}.md").write_text(body, encoding="utf-8")
    return len(kb.docs)


def main() -> int:
    kb = default_kb()
    queries = load_queries()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        n = export(kb, root)
        kb2, warnings = kblint.load_dir(root)
        base = evaluate(kb, queries)
        dirn = evaluate(kb2, queries)
        same_ids = set(kb.docs) == set(kb2.docs)
        lint1 = kblint.lint(kb)
        lint2 = kblint.lint(kb2)

    keys = [("recall", "@1"), ("recall", "@3"), ("recall", "@5"), ("mrr", None),
            ("ndcg@5", None), ("negative_empty_rate", None)]
    rows = []
    identical = True
    for group, sub in keys:
        a = base[group] if sub is None else base[group][sub]
        b = dirn[group] if sub is None else dirn[group][sub]
        same = abs(a - b) < 1e-9
        identical = identical and same
        name = group if sub is None else f"{group}{sub}"
        rows.append(f"| {name} | {a:.3f} | {b:.3f} | {'一致' if same else '**不一致**'} |")

    negative_same = len(base.get("negatives") or []) == len(dirn.get("negatives") or [])
    lines = [
        "# 目录模式保真度：内置知识库 → Markdown 目录 → 读回\n",
        f"- 导出文档 {n} 篇，读回 {len(kb2.docs)} 篇；doc_id 集合{'一致' if same_ids else '**不一致**'}",
        f"- 装载告警 {len(warnings)} 条（导出格式自带标题与生效日期，正常应为 0）",
        f"- 冲突/近重复/过期：schema 口径 {len(lint1['conflicts'])}/{len(lint1['redundancy'])}/{len(lint1['stale'])}，"
        f"目录口径 {len(lint2['conflicts'])}/{len(lint2['redundancy'])}/{len(lint2['stale'])}",
        f"- 黄金集 {len(queries)} 条，负例 {len(base.get('negatives') or [])} 条；"
        f"负例数{'一致' if negative_same else '**不一致**'}\n",
        "| 指标 | 原知识库 | 目录模式 | 结论 |",
        "|---|---:|---:|---|",
        *rows,
        "",
        "> 口径：目录模式的标题取首个标题行、生效日期取自正文，与 schema 导出的写法完全对应；"
        "这条等价性成立，才可以把目录模式用于任意自有语料。",
    ]
    out = ROOT / "experiments" / "report" / "kb_dir_equivalence.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    def brief(r: dict) -> dict:
        # 只落汇总：逐条明细在 rag_eval 的产物里，这里再存一份会让仓库膨胀
        return {k: v for k, v in r.items() if k not in ("per_case", "negatives")}

    (out.with_suffix(".json")).write_text(json.dumps(
        {"docs": n, "same_ids": same_ids, "warnings": warnings,
         "base": brief(base), "dir": brief(dirn), "identical": identical},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out} (identical={identical})")
    return 0 if (identical and same_ids and not warnings) else 1


if __name__ == "__main__":
    raise SystemExit(main())

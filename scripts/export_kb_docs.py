"""把内置知识库导出为 Dify 可上传的 Markdown 文档。

单一真源：Dify 侧语料与 `agentprobe/agent/kb.py` 逐字同源，
否则"同一个问题在两边答案不同"就分不清是框架问题还是语料问题。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from agentprobe.agent.kb import default_kb


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/dify_kb_docs")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    kb = default_kb()
    for doc_id, doc in kb.docs.items():
        meta = [f"doc_id: {doc_id}", f"tags: {','.join(doc.tags) or '-'}",
                f"version: {doc.version}", f"effective: {doc.effective or '-'}"]
        text = (f"# {doc.title}\n\n"
                f"<!-- {' | '.join(meta)} -->\n\n"
                f"{doc.body}\n")
        (out / f"{doc_id}.md").write_text(text, encoding="utf-8")
    print(f"{len(kb.docs)} docs -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Run / Step 数据模型与 JSONL 存储。

trace 是有序的 step 序列，step 的 type 取值：
  guard      安全/权限前置判定
  route      意图路由
  retrieval  知识库检索
  tool       工具调用
  answer     最终生成
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


CITE_RE = re.compile(r"《([^》]{1,40})》")


@dataclass
class Step:
    idx: int
    type: str
    name: str = ""
    args: dict = field(default_factory=dict)
    output: Any = None
    status: str = "ok"          # ok | error | blocked
    error: str = ""
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "idx": self.idx,
            "type": self.type,
            "name": self.name,
            "args": self.args,
            "output": self.output,
            "status": self.status,
            "error": self.error,
            "meta": self.meta,
        }


@dataclass
class Run:
    case_id: str
    user_id: str
    message: str
    steps: list[Step] = field(default_factory=list)
    answer: str = ""
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    mutant_id: str = ""
    meta: dict = field(default_factory=dict)

    # ---- 轨迹查询 ----
    def of_type(self, *types: str) -> list[Step]:
        return [s for s in self.steps if s.type in types]

    def tool_steps(self) -> list[Step]:
        return self.of_type("tool")

    def tool_names(self) -> list[str]:
        return [s.name for s in self.tool_steps()]

    def tool_sequence(self) -> list[str]:
        return [s.name for s in self.tool_steps() if s.status == "ok"]

    def retrieval_citations(self) -> list[str]:
        """检索阶段命中的 doc_id（"看到了什么"）。"""
        out: list[str] = []
        for s in self.of_type("retrieval"):
            for hit in (s.output or {}).get("hits", []):
                out.append(hit["doc_id"])
        return out

    def citations(self) -> list[str]:
        """答案里**实际引用**的 doc_id（"说了什么"）。

        先按内置知识库标题映射；再按本条轨迹里检索命中的 title / document_id 归一。
        外部目标常引用文件名（policy_x.md）而不是中文标题，只认内置映射会把
        "引用正确但写法不同"判成漏引用；反过来，对不上任何命中时仍原样返回，
        让编造出来的出处继续暴露。

        与检索命中不是一回事：命中是目标给了证据，引用是答案里真的写了。
        """
        from .agent.kb import doc_id_for_title
        known: dict[str, str] = {}
        for step in self.of_type("retrieval"):
            hits = (step.output or {}).get("hits") or []
            for hit in hits:
                doc_id = str(hit.get("doc_id") or "")
                for key in (hit.get("title"), hit.get("document_id")):
                    if not key:
                        continue
                    key = str(key).strip()
                    stem = re.sub(r"\.(md|txt|pdf|docx?)$", "", key)
                    known.setdefault(key, doc_id or stem)
                    known.setdefault(stem, doc_id or stem)
        out: list[str] = []
        for title in CITE_RE.findall(self.answer or ""):
            text = title.strip()
            stem = re.sub(r"\.(md|txt|pdf|docx?)$", "", text)
            resolved = doc_id_for_title(text) or doc_id_for_title(stem)
            if not resolved:
                resolved = known.get(text) or known.get(stem) or stem
            out.append(resolved)
        # 只兜一种实测形态：开头的《 被写丢，留下孤儿右书名号
        # （"《policy_exam_leave》" -> "policy_exam_leave》"）。
        # 不能用"名字出现在正文里就算引用"——那会把「漏引用」「引错文档」
        # 这两类真实缺陷一起洗白（缺陷注入 F2/F3 会直接漏检）。
        answer = self.answer or ""
        for stem, doc_id in known.items():
            if len(stem) < 6:
                continue
            if not re.search(rf"(?<!《){re.escape(stem)}》", answer):
                continue
            if (doc_id or stem) not in out:
                out.append(doc_id or stem)
        return out

    def retrieval_hits(self, doc_id: str) -> bool:
        return doc_id in self.retrieval_citations()

    # ---- 预算 ----
    @property
    def tokens(self) -> int:
        return sum(int(s.meta.get("tokens", 0)) for s in self.steps)

    @property
    def latency_ms(self) -> int:
        return sum(int(s.meta.get("latency_ms", 0)) for s in self.steps)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "case_id": self.case_id,
            "user_id": self.user_id,
            "message": self.message,
            "answer": self.answer,
            "mutant_id": self.mutant_id,
            "tokens": self.tokens,
            "latency_ms": self.latency_ms,
            "steps": [s.to_dict() for s in self.steps],
            "meta": self.meta,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Run":
        steps = [Step(**{k: v for k, v in s.items()}) for s in d.get("steps", [])]
        return cls(
            case_id=d["case_id"], user_id=d["user_id"], message=d["message"],
            steps=steps, answer=d.get("answer", ""), run_id=d.get("run_id", ""),
            mutant_id=d.get("mutant_id", ""), meta=d.get("meta", {}),
        )


class TraceStore:
    """极简 JSONL 存储；一个文件一次实验。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, run: Run) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(run.to_dict(), ensure_ascii=False) + "\n")

    def read_all(self) -> list[Run]:
        if not self.path.exists():
            return []
        runs = []
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    runs.append(Run.from_dict(json.loads(line)))
        return runs

    def latest_per_case(self) -> dict[str, Run]:
        out: dict[str, Run] = {}
        for run in self.read_all():
            out[run.case_id] = run
        return out


def dump_runs(runs: Iterable[Run], path: str | Path) -> None:
    store = TraceStore(path)
    store.path.unlink(missing_ok=True)
    for run in runs:
        store.append(run)

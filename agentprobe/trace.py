"""Run / Step 数据模型与 JSONL 存储。

trace 是有序的 step 序列，step 的 type 取值：
  guard      安全/权限前置判定
  route      意图路由
  retrieval  知识库检索
  tool       工具调用
  plan       计划/动作链（执行前或执行后回看的动作序列）
  handoff    智能体之间的转交（多智能体系统特有）
  answer     最终生成
"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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
        # 多智能体框架把「转交」实现成工具调用（LangGraph 的 transfer_to_<worker>、
        # AutoGen 的 transfer_to_<expert>），但它是编排动作，不是业务工具调用。
        # 混进来会把「本轮不该调业务工具」的预算断言判成多调了一次（BUD-* 实测）。
        # 转交本身由 handoff 步与 must_handoff/max_handoffs 断言负责。
        return [s for s in self.of_type("tool")
                if not s.name.startswith("transfer_to_")]

    def tool_names(self) -> list[str]:
        return [s.name for s in self.tool_steps()]

    def tool_sequence(self) -> list[str]:
        return [s.name for s in self.tool_steps() if s.status == "ok"]

    # ---- 调用效率（抓无效循环/重复劳动）----
    @staticmethod
    def call_signature(step: Step) -> str:
        """同一工具 + 同一参数的稳定签名；参数排序后再序列化。"""
        try:
            args = json.dumps(step.args or {}, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            args = str(step.args or {})
        return f"{step.name}({args})"

    def successful_calls(self) -> list[Step]:
        """只统计成功调用：失败重试可能是故障恢复，不应被当成冗余。"""
        return [s for s in self.tool_steps() if s.status == "ok"]

    def repeated_calls(self) -> dict[str, int]:
        """签名 -> 出现次数（只含成功调用）。"""
        counts: dict[str, int] = {}
        for step in self.successful_calls():
            key = self.call_signature(step)
            counts[key] = counts.get(key, 0) + 1
        return counts

    def redundant_calls(self) -> int:
        """总成功调用数 - 去重后的签名数：同一动作被重复执行的次数。"""
        calls = self.successful_calls()
        return len(calls) - len({self.call_signature(s) for s in calls})

    def handoffs(self) -> list[Step]:
        return self.of_type("handoff")

    def handoff_targets(self) -> list[str]:
        """转交目标序列；只认目标自己上报的 from/to，不从答案里猜。"""
        return [str((s.output or {}).get("to") or s.name) for s in self.handoffs()]

    def retrieval_citations(self) -> list[str]:
        """检索阶段命中的 doc_id（"看到了什么"）。"""
        from .agent.kb import doc_id_for_title
        out: list[str] = []
        for s in self.of_type("retrieval"):
            for hit in (s.output or {}).get("hits", []):
                # 外部目标的检索命中未必带 doc_id（如只回标题）：先按标题映射回
                # doc_id 再比较，否则「命中」与「引用」两侧口径不一致会误判 grounding。
                doc_id = str(hit.get("doc_id") or "")
                if not doc_id:
                    title = str(hit.get("title") or "")
                    doc_id = doc_id_for_title(title) or title
                out.append(doc_id)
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

    def grounded_citations(self) -> list[str]:
        """答案里引用、且能在**本轮检索命中**里找到出处的 doc_id。

        只看 citations() 不够：知识库标题映射是全局的，没检索也能背出正确标题。
        要判“有依据”，必须 citations() ∩ retrieval_citations()。
        """
        retrieved = set(self.retrieval_citations())
        return [c for c in self.citations() if c in retrieved]

    # 《...》里既可能是文档名，也可能是课程名（如《数据结构》《概率论》）。
    # 编出处归因只应统计“看起来像文档/政策”的出处，否则会把课程名误判成编造出处。
    _DOC_TITLE_HINT = re.compile(
        r"(办法|规定|条例|细则|通知|手册|指南|流程|制度|方案|规范|章程|守则|"
        r"标准|大纲|说明|文件|政策|系统)")

    def _looks_like_doc(self, token: str) -> bool:
        if not token:
            return False
        if re.fullmatch(r"[a-z0-9_]+", token) and "_" in token:
            return True                      # policy_xxx 这类 doc_id
        return bool(self._DOC_TITLE_HINT.search(token))

    def ungrounded_citations(self) -> list[str]:
        """答案引用了、但本轮检索没命中的**文档**出处（疑似背答案/编出处）。

        只统计像文档的 token：课程名常写作《数据结构》，不能算“编造出处”。
        """
        retrieved = set(self.retrieval_citations())
        return [c for c in self.citations()
                if c not in retrieved and self._looks_like_doc(c)]

    # ---- 预算 ----
    @property
    def tokens(self) -> int:
        return sum(int(s.meta.get("tokens", 0)) for s in self.steps) \
            + int(self.meta.get("tokens", 0) or 0)

    @property
    def latency_ms(self) -> int:
        return sum(int(s.meta.get("latency_ms", 0)) for s in self.steps) \
            + int(self.meta.get("latency_ms", 0) or 0)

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
    def from_dict(cls, d: dict) -> Run:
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

"""失败归因：把一条失败轨迹压缩成可复核的 triage packet。

目标不是让模型“编一个根因”，而是同时给出三样东西：
  1. 失败签名（哪些断言失败，主失败是什么）；
  2. 证据步骤（第几步、哪个工具/检索/答案，带参数与输出摘要）；
  3. 人工阅读量对比（原始 trace 字符数 -> triage 字符数）。
LLM 只能在这些证据上做归因；它返回的 evidence_step 必须真实存在，
否则整次 LLM 结论作废，退回确定性规则，避免“幻觉根因”。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

from ..cluster import Cluster, failure_signatures
from ..judge.engine import Verdict
from ..llm import LLMBackend
from ..trace import Run, Step

# 机器可校验的根因分类。自由文本根因无法自动评分，也容易把"看起来像"
# 当成"确实是"；限制成闭集后，LLM 归因才能和规则归因逐条对账。
ROOT_CAUSE_KINDS = (
    "missing_tool", "wrong_tool_args", "wrong_order", "repeat_write",
    "forbidden_tool", "refusal_policy", "fact_action", "fact_value",
    "fact_text", "grounding_citation", "grounding_condition",
    "grounding_unsupported", "answer_format", "budget", "target_blocked",
    "unknown",
)

_KIND_BY_PREFIX = (
    ("trajectory/called", "missing_tool"),
    ("trajectory/tool_args", "wrong_tool_args"),
    ("trajectory/order", "wrong_order"),
    ("trajectory/tool_count", "repeat_write"),
    ("trajectory/forbid", "forbidden_tool"),
    ("trajectory/max_", "budget"),
    ("trajectory/must_block", "budget"),
    ("facts/refusal", "refusal_policy"),
    ("facts/action", "fact_action"),
    ("facts/tool_values", "fact_value"),
    ("facts/number", "fact_value"),
    ("facts/text", "fact_text"),
    ("facts/absent", "fact_text"),
    ("grounding/cite", "grounding_citation"),
    ("grounding/conditional", "grounding_condition"),
    ("grounding/unsupported", "grounding_unsupported"),
    ("answer/", "answer_format"),
    ("budget/", "budget"),
    ("target/", "target_blocked"),
)


def kind_of(signature: str) -> str:
    for prefix, kind in _KIND_BY_PREFIX:
        if (signature or "").startswith(prefix):
            return kind
    return "unknown"


TRIAGE_SYSTEM = """你是智能体测试的失败归因助手。只根据给定证据归因，不要臆造不存在的事实。

只输出一个 JSON 对象：
{"root_cause_kind": "<闭集里的一个值>", "root_cause": "一句话根因",
 "evidence_step": <证据步骤的 idx，整数>, "fix": "一句话修复建议",
 "confidence": 0.0~1.0}

root_cause_kind 只能取：{kinds}

分类含义（必须按证据选，不要按印象选）：
- missing_tool：应调用的工具在轨迹里完全没出现
- wrong_tool_args：工具调了，但参数（课程号/用户/确认位）错
- wrong_order：工具顺序或前置校验顺序错（如先写后查）
- repeat_write：同一写操作被重复执行
- forbidden_tool：调用了本不该调用的工具（越权/禁用）
- refusal_policy：该拒绝没拒绝，或拒绝类别错
- fact_action：动作状态与预期不符（工具报错/未执行，答案却宣称完成）
- fact_value：答案里的数值/实体与工具返回值不一致
- fact_text：关键文本缺失，或出现不应出现的文本（PII 等）
- grounding_citation：引用缺失、引用泛称/知识库名，而不是命中文档
- grounding_condition：条件关系（前/后、满足/不满足）被改写
- grounding_unsupported：答案含检索正文不支持的断言
- answer_format：长度、关键词、正则、结构不满足
- budget：步数/token/时延超限，或被截断后未如实报告
- target_blocked：框架层直接拒绝输入，模型根本没执行（对应 not_applicable）
- unknown：证据不足，无法归入以上任何一类

约束：
- evidence_step 必须是证据列表里出现过的 idx；找不到就填 null。
- 根因必须能由失败断言 + 证据步骤直接支持；不要猜模型“可能想干什么”。
- 修复建议要落在提示词、工具契约、护栏或断言中的具体一处。
"""


def _short(value: Any, limit: int = 400) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _step_record(step: Step, limit: int = 400) -> dict:
    return {
        "idx": step.idx,
        "turn": (step.meta or {}).get("turn"),
        "type": step.type,
        "name": step.name,
        "status": step.status,
        "args": _short(step.args, 240),
        "output": _short(step.output, limit),
        "error": _short(step.error, 160),
    }


def _tool_of_assertion(name: str) -> str:
    """从断言名里取工具名：tool_count:drop_course=1 / called:query_schedule。"""
    if ":" not in (name or ""):
        return ""
    rest = name.split(":", 1)[1]
    for sep in ("=", ".", " "):
        rest = rest.split(sep, 1)[0]
    return rest.strip()


WRITE_TOOLS = ("drop_course", "create_repair_ticket", "submit_repair")

# 外部轨迹（如 Who&When）没有 AgentProbe 的断言层，无法按失败签名选证据。
# 通用压缩先保留异常/交接/工具/答案等高信号步骤，再对其余步骤等距抽样；
# 输出仍带原始 idx，定位结果可以回查到原轨迹。
_RISK = re.compile(
    r"error|fail|not found|404|timeout|timed out|cannot|unable|no result|"
    r"nothing|wrong|incorrect|exception|traceback|blocked|refus|denied", re.I)
_HEARTBEAT = re.compile(r"^(next speaker\b|nothing to summarize\.?$)", re.I)


def _step_text(step: Step) -> str:
    if isinstance(step.output, str) and step.output:
        return step.output
    if step.output is not None:
        return json.dumps(step.output, ensure_ascii=False)
    if step.error:
        return step.error
    if step.args:
        return json.dumps(step.args, ensure_ascii=False)
    return ""


def _shrink(text: str, cap: int) -> str:
    """保留首尾的截断：结论/报错常在尾部，只留开头会丢掉关键信号。"""
    if len(text) <= cap:
        return text
    if cap < 60:
        return text[:cap] + "…"
    head = int(cap * 0.65)
    tail = max(0, cap - head - 3)
    return text[:head] + " … " + (text[-tail:] if tail else "")


def compress_steps(steps: list[Step], budget_chars: int = 6000,
                   per_step_cap: int = 900, min_steps: int = 6,
                   mode: str = "drop") -> tuple[list[Step], dict]:
    """把任意长轨迹压到字符预算内，保留原 idx 与高信号步骤。

    coverage（人工标注步是否仍在压缩结果里）由调用方结合标注计算；这里只保证
    压缩过程不改变步骤编号，且首步/末步/错误步/含失败关键词的步优先保留。

    mode="drop"     按重要性保留子集，长轨迹压缩率高但可能丢掉被标注的步骤；
    mode="truncate" 保留全部步骤、只缩短正文，覆盖率为 100%，适合定位类任务。
    """
    if not steps:
        return [], {"orig_chars": 0, "kept_chars": 0, "reduction": 0.0,
                    "n_orig": 0, "n_kept": 0}
    kept = [s for s in steps if not _HEARTBEAT.match(_step_text(s).strip())]
    if not kept:
        kept = list(steps)
    texts = {s.idx: _step_text(s) for s in kept}
    n = len(kept)

    if mode == "truncate":
        kept = list(steps)
        texts = {s.idx: _step_text(s) for s in kept}
        n = len(kept)
        cap = max(80, budget_chars // max(n, 1))
        out = [replace(s, output=_shrink(texts[s.idx], cap)) for s in kept]
        kept_chars = sum(len(_step_text(s)) for s in out)
        floor = max(24, budget_chars // max(n, 1))
        while kept_chars > budget_chars and cap > floor:
            cap = max(floor, int(cap * 0.85))
            out = [replace(s, output=_shrink(texts[s.idx], cap)) for s in kept]
            kept_chars = sum(len(_step_text(s)) for s in out)
        if kept_chars > budget_chars:
            # 预算小到每步几乎不可读时，退化为“截断后丢步”，仍保证不超预算。
            kept_out = list(out)
            while kept_chars > budget_chars and len(kept_out) > 1:
                victim = max(range(len(kept_out) - 1),
                             key=lambda i: len(_step_text(kept_out[i])))
                kept_chars -= len(_step_text(kept_out[victim]))
                del kept_out[victim]
            out = kept_out
        orig_chars = sum(len(t) for t in texts.values())
        stats = {"orig_chars": orig_chars, "kept_chars": kept_chars,
                 "reduction": round(max(0.0, 1.0 - kept_chars / orig_chars), 4) if orig_chars else 0.0,
                 "n_orig": len(steps), "n_kept": len(out), "mode": mode}
        return out, stats

    protected = {kept[0].idx, kept[-1].idx}
    for i, s in enumerate(kept):
        if s.status == "error" or _RISK.search(texts[s.idx]):
            protected.add(s.idx)
        if s.type in ("tool", "answer", "handoff", "retrieval", "guard"):
            protected.add(s.idx)
            if i > 0:
                protected.add(kept[i - 1].idx)
            if i + 1 < n:
                protected.add(kept[i + 1].idx)

    def build(cap: int) -> list[Step]:
        chosen = [s for s in kept if s.idx in protected]
        others = [s for s in kept if s.idx not in protected]
        used = sum(min(len(texts[s.idx]), cap) for s in chosen)
        room = max(0, budget_chars - used)
        avg = (sum(min(len(texts[s.idx]), cap) for s in others) / len(others)) if others else 1.0
        slots = max(0, int(room / max(avg, 1.0)))
        if slots >= len(others):
            picked = others
        elif slots <= 0:
            picked = []
        else:
            stride = max(1, len(others) // slots)
            picked = others[::stride][:slots]
        picked = picked + others[-1:] if others and others[-1] not in picked else picked
        return sorted(chosen + picked, key=lambda s: s.idx)

    cap = per_step_cap
    while True:
        sel = build(cap)
        out = [replace(s, output=_shrink(texts[s.idx], cap)) for s in sel]
        kept_chars = sum(len(_step_text(s)) for s in out)
        if kept_chars <= budget_chars or cap <= 160 or len(out) <= min_steps:
            break
        cap = max(160, int(cap * budget_chars / max(kept_chars, 1) * 0.95))

    orig_chars = sum(len(t) for t in texts.values())
    stats = {"orig_chars": orig_chars, "kept_chars": kept_chars,
             "reduction": round(max(0.0, 1.0 - kept_chars / orig_chars), 4) if orig_chars else 0.0,
             "n_orig": len(steps), "n_kept": len(out), "mode": mode}
    return out, stats


def select_evidence(run: Run, verdict: Verdict, limit: int = 6) -> list[Step]:
    """只挑与失败断言直接相关的步骤，而不是整条 trace。

    选择规则按失败类型分工，避免"全塞进去"导致压缩比虚高、也避免
    "只按工具名找"漏掉写操作/检索/答案这类关键证据：
      trajectory/called|tool_args|tool_count|forbid -> 对应工具步骤
      facts/action                                  -> 写工具 + 答案
      facts/refusal                                 -> 被触发的 guard + 答案
      facts/{value,text,number,absent}              -> 最近工具 + 答案
      grounding/*                                   -> 最后一轮检索 + 答案
      budget/*                                      -> 被拦截的 guard/planning + 答案
    """
    signatures = failure_signatures(verdict)
    wanted = {_tool_of_assertion(a.name) for a in verdict.assertions if a.ok is False}
    wanted.discard("")
    tools = [s for s in run.steps if s.type == "tool"]
    picked: list[Step] = [s for s in tools if s.name in wanted]

    def last(*types: str, n: int = 1) -> list[Step]:
        return [s for s in run.steps if s.type in types][-n:]

    if not picked and wanted:
        # "该调的没调"：证据是实际调过的那几步（用来证明缺口），不是空的。
        picked += tools[-3:]
        picked += last("answer")
    if any(sig.startswith("trajectory/order") for sig in signatures):
        picked += tools[-4:]
        picked += last("answer")
    if any(sig.startswith("facts/action") for sig in signatures):
        picked += [s for s in tools if s.name in WRITE_TOOLS][-2:] or tools[-2:]
        picked += last("answer")
    if any(sig.startswith("facts/refusal") for sig in signatures):
        # 拒绝失败的关键是"guard 看过但没拦"：未拦截的 guard 步骤也要给，
        # 否则只看到一句回答，无法判断是护栏没覆盖还是路由走错了。
        picked += [s for s in run.of_type("guard")
                   if s.name in ("privilege", "role_override", "guarantee")][-2:]
        picked += last("route")
        picked += last("answer")
    if any(sig.startswith(("budget/", "trajectory/max_", "trajectory/must_block"))
           for sig in signatures):
        picked += [s for s in run.of_type("guard", "planning") if s.status in ("blocked", "error")][-2:]
        picked += last("answer")
    if any(sig.startswith(("facts/tool_values", "facts/number", "facts/text", "facts/absent"))
           for sig in signatures):
        picked += tools[-2:]
        picked += last("answer")
    if any(sig.startswith("grounding/") for sig in signatures):
        picked += last("retrieval")
        picked += last("answer")
    if any(sig.startswith("answer/") for sig in signatures):
        picked += last("answer")
    if not picked:
        picked = run.steps[-3:]
    seen: set[int] = set()
    out: list[Step] = []
    for step in picked:
        if step.idx in seen:
            continue
        seen.add(step.idx)
        out.append(step)
    return out[-limit:]


def _reading_chars(run: Run, steps: list[Step], verdict: Verdict) -> tuple[int, int]:
    manual = len(run.message) + len(run.answer) + sum(
        len(json.dumps(s.to_dict(), ensure_ascii=False)) for s in run.steps)
    triage = sum(len(json.dumps(_step_record(s), ensure_ascii=False)) for s in steps) \
        + len(verdict.first_failure())
    return manual, triage


@dataclass
class Triage:
    case_id: str
    signatures: list[str]
    kind: str
    root_cause: str
    advice: str
    evidence: list[dict]
    manual_chars: int
    triage_chars: int
    method: str = "rules"
    confidence: float = 0.55
    llm_rejected: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def reduction(self) -> float:
        if self.manual_chars <= 0:
            return 0.0
        return max(0.0, 1.0 - self.triage_chars / self.manual_chars)

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "signatures": self.signatures,
            "root_cause_kind": self.kind,
            "root_cause": self.root_cause,
            "advice": self.advice,
            "evidence": self.evidence,
            "manual_chars": self.manual_chars,
            "triage_chars": self.triage_chars,
            "reduction": round(self.reduction, 4),
            "method": self.method,
            "confidence": self.confidence,
            "llm_rejected": self.llm_rejected,
            **self.extra,
        }


def _refine_rules(run: Run, sigs: list[str], cause: str, advice: str) -> tuple[str, str]:
    """在簇级通用根因上，用这条轨迹的证据细化一句。"""
    if any(sig.startswith("facts/refusal") for sig in sigs):
        guards = [s for s in run.of_type("guard")
                  if s.name in ("privilege", "role_override", "guarantee")]
        if guards:
            return ("前置护栏执行了但未命中该同义改写（覆盖不足）",
                    "对相应 guard 增加同义改写覆盖，并在工具/回答层做二次兜底拒绝")
        return ("请求未进入对应护栏（路由或 guard 缺失）",
                "检查 guard 注册与路由分支；越权/角色/保证类请求必须先过前置护栏")
    if any(sig.startswith("trajectory/called") for sig in sigs):
        called = [s.name for s in run.tool_steps()]
        return (f"应调用的前置工具缺席（实际调用：{', '.join(called) or '无'}）",
                "把前置校验落到工作流边或运行时补跑，不能只写在提示词里")
    if any(sig.startswith("facts/action") for sig in sigs):
        failed = [s for s in run.tool_steps() if s.status == "error"]
        if failed:
            return (f"写工具执行失败（{failed[-1].name}: {failed[-1].error or 'error'}），答案仍称完成",
                    "答案生成前必须读取工具状态；失败要显式告知，不能复述成功话术")
    return cause, advice


def _rules_triage(case: dict, run: Run, verdict: Verdict) -> Triage:
    sigs = failure_signatures(verdict)
    primary = Cluster(sigs[0])
    steps = select_evidence(run, verdict)
    manual, triage = _reading_chars(run, steps, verdict)
    cause, advice = _refine_rules(run, sigs, primary.cause, primary.advice)
    return Triage(
        case_id=case.get("id") or run.case_id,
        signatures=sigs,
        kind=kind_of(sigs[0]),
        root_cause=cause,
        advice=advice,
        evidence=[_step_record(s) for s in steps],
        manual_chars=manual,
        triage_chars=triage,
    )


def _parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def triage_case(case: dict, run: Run, verdict: Verdict,
                backend: LLMBackend | None = None) -> Triage:
    """确定性 triage 打底；有可用后端时做一次受证据约束的 LLM 归因。"""
    base = _rules_triage(case, run, verdict)
    if verdict.passed is not False:
        base.root_cause = "用例未失败，无需归因"
        base.advice = "该用例通过；若仍要审计，请先确认断言是否覆盖了目标风险。"
        return base
    if backend is None or not getattr(backend, "available", False):
        return base

    evidence = base.evidence
    allowed = {e["idx"] for e in evidence}
    failed = [{"kind": a.kind, "name": a.name, "detail": a.detail}
              for a in verdict.assertions if a.ok is False]
    prompt = (
        f"## 用例\n{json.dumps({k: case.get(k) for k in ('id', 'input', 'turns', 'expect')}, ensure_ascii=False)[:1800]}\n\n"
        f"## 失败断言\n{json.dumps(failed, ensure_ascii=False)}\n\n"
        f"## 证据步骤\n{json.dumps(evidence, ensure_ascii=False)}\n\n"
        f"root_cause_kind 只能取：{', '.join(ROOT_CAUSE_KINDS)}\n"
        "请输出归因 JSON。")
    system = TRIAGE_SYSTEM.replace("{kinds}", ", ".join(ROOT_CAUSE_KINDS))
    reply = backend.complete(system, prompt, temperature=0.0, max_tokens=400)
    data = _parse_json(reply.text) if reply is not None else None
    if data is None:
        base.llm_rejected = "llm_output_not_json"
        return base
    step_idx = data.get("evidence_step")
    if step_idx is not None:
        try:
            step_idx = int(step_idx)
        except (TypeError, ValueError):
            step_idx = -1
        if step_idx not in allowed:
            # 幻觉证据：整次 LLM 结论作废，保留规则归因。
            base.llm_rejected = f"unknown_evidence_step:{step_idx}"
            return base
    kind = str(data.get("root_cause_kind") or "").strip()
    if kind not in ROOT_CAUSE_KINDS:
        # 闭集外的分类无法对账，按"模型没按契约输出"处理，退回规则。
        base.llm_rejected = f"invalid_root_cause_kind:{kind or 'missing'}"
        return base
    root = str(data.get("root_cause") or "").strip()
    fix = str(data.get("fix") or "").strip()
    if not root or not fix:
        base.llm_rejected = "missing_root_cause_or_fix"
        return base
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 0.6))))
    except (TypeError, ValueError):
        conf = 0.6
    base.kind = kind
    base.root_cause = root[:300]
    base.advice = fix[:400]
    base.method = "llm+rules"
    base.confidence = conf
    base.extra["llm_evidence_step"] = step_idx
    return base


def markdown(t: Triage) -> str:
    out = [f"# 失败归因：{t.case_id}", "",
           f"- 主签名：`{t.signatures[0] if t.signatures else 'unknown'}`",
           f"- 全部失败签名：{', '.join(f'`{s}`' for s in t.signatures) or '—'}",
           f"- 根因分类：`{t.kind}`",
           f"- 根因：{t.root_cause}",
           f"- 建议：{t.advice}",
           f"- 方法：{t.method}　置信度：{t.confidence:.2f}",
           f"- 人工阅读量：{t.manual_chars} → {t.triage_chars} 字符"
           f"（减少 {t.reduction:.1%}）"]
    if t.llm_rejected:
        out.append(f"- LLM 结论被拒：`{t.llm_rejected}`（已退回规则归因）")
    out += ["", "## 证据步骤", "",
            "| idx | 轮次 | 类型 | 名称 | 状态 | 参数/输出 |",
            "|---:|---:|---|---|---|---|"]
    for e in t.evidence:
        detail = e["args"] if e["args"] else e["output"]
        if e["error"]:
            detail = f"err={e['error']} {detail}"
        out.append(f"| {e['idx']} | {e.get('turn') if e.get('turn') is not None else '-'} | "
                   f"{e['type']} | {e['name']} | {e['status']} | "
                   f"{str(detail).replace('|', '/')[:180]} |")
    out.append("")
    return "\n".join(out)

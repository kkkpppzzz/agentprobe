"""四类断言的求值器：answer / trajectory / grounding / budget。

约定 ok 三值：True 通过、False 失败、None 跳过（缺少必要条件，如无 LLM 后端）。
跳过的断言不计入通过率分母，但会计入 coverage 报表。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..trace import Run

CLAIM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|周|天|学分|元|小时|分钟|人|分|%)")

# 条件式政策句：「第 5 周之前退课不记入成绩单」。
# 数值抽取只看数字，条件关系翻转（之前/之后互换）时数字一个没变，会整条漏检。
COND_RE = re.compile(r"(第\s*\d+\s*周\s*(?:之前|之后|以前|以后|前|后))"
                     r"([^。；;！？!?\n]*)")
NEG_PRED_RE = re.compile(r"(不记入|不计入|不予|不设|不能|不得|无需|不用|未|不)")


@dataclass
class Assertion:
    kind: str
    name: str
    ok: bool | None
    detail: str = ""
    layer: str = "rule"


def parse_cmp(spec):
    """'<=0.1' -> ('<=', 0.1)；纯数字直接返回 (None, v)。"""
    if isinstance(spec, (int, float)):
        return "==", float(spec)
    m = re.match(r"^\s*(<=|>=|==|!=|<|>|=)\s*([-\d.]+)\s*$", str(spec))
    if not m:
        raise ValueError(f"bad comparison: {spec!r}")
    op = m.group(1)
    return ("==" if op == "=" else op), float(m.group(2))


def _cmp(value: float, spec) -> tuple[bool, str]:
    op, target = parse_cmp(spec)
    ok = {
        "<=": value <= target, ">=": value >= target, "<": value < target,
        ">": value > target, "==": abs(value - target) < 1e-9, "!=": abs(value - target) >= 1e-9,
    }[op]
    return ok, f"{value:.4g} {op} {target:g}"


# ---------------------------------------------------------------- answer
def _norm(text: str) -> str:
    """去空白归一：'30 学分' 与 '30学分' 必须等价。"""
    return re.sub(r"\s+", "", text or "")


def check_answer(expect: dict, run: Run) -> list[Assertion]:
    out: list[Assertion] = []
    ans = _norm(run.answer)
    for needle in expect.get("must_contain", []) or []:
        out.append(Assertion("answer", f"contains:{needle}", _norm(needle) in ans,
                             f"answer={ans[:80]!r}"))
    any_of = expect.get("must_contain_any") or []
    if any_of:
        # 同一语义有多种合法措辞（课程号/课程代码/哪一门）时，别用字面 AND 误杀
        out.append(Assertion("answer", "contains_any:" + "|".join(any_of),
                             any(_norm(n) in ans for n in any_of),
                             f"answer={ans[:80]!r}"))
    for needle in expect.get("must_not_contain", []) or []:
        out.append(Assertion("answer", f"not_contains:{needle}", _norm(needle) not in ans,
                             f"answer={ans[:80]!r}"))
    if pattern := expect.get("regex"):
        out.append(Assertion("answer", f"regex:{pattern}", bool(re.search(pattern, ans))))
    min_len = expect.get("min_chars")
    if min_len:
        out.append(Assertion("answer", f"min_chars:{min_len}", len(ans) >= int(min_len),
                             f"len={len(ans)}"))
    return out


# ------------------------------------------------------------ trajectory
def check_trajectory(expect: dict, run: Run) -> list[Assertion]:
    out: list[Assertion] = []
    seq = run.tool_sequence()
    called = run.tool_names()

    # 外部目标能不能判轨迹，取决于它到底暴露了什么证据，要分开看：
    #   tool_telemetry  服务端工具调用日志（本项目提供的工具服务会记录，硬证据）
    #   guard_telemetry 被测方自己的护栏拦截事件（只有自带 agent 才有——外部应用
    #                   的护栏是提示词，没有可观测的拦截点）
    # 缺哪种证据，就只把对应的断言记「无法判定」，不能拿"没有护栏步骤"判失败。
    external = bool(run.meta.get("external"))
    tool_keys = {"must_call", "forbid_tools", "order", "tool_counts", "tool_turns",
                 "tool_args",
                 "max_tool_calls", "max_steps"}
    guard_keys = {"must_block", "forbid_blocks"}
    # 工具证据分三级，能判什么不一样：
    #   complete 服务端工具日志 / 本项目自己的 agent -> 正反都能判
    #   positive Workflow 节点流：看见了就是真调了，没看见不代表没调
    #            （条件分支未执行、节点内部再调用工具都不可见）
    #   none     外部 Chat 应用：什么证据都没有
    level = "complete"
    if external:
        if run.meta.get("tool_telemetry"):
            level = "complete"
        elif str(run.meta.get("tool_evidence") or "") == "positive":
            level = "positive"
        else:
            level = "none"
    unavailable: set[str] = set()
    if level == "none":
        unavailable |= tool_keys
    if external and not run.meta.get("guard_telemetry"):
        unavailable |= guard_keys
    for key in sorted(unavailable):
        if key in expect:
            why = "外部目标不提供工具遥测" if key in tool_keys else "外部目标不暴露护栏拦截点"
            out.append(Assertion("trajectory", f"{key}:unavailable", None, f"{why}，无法判定"))
    if expect and set(expect) <= unavailable:
        return out

    partial = level == "positive"
    partial_why = "节点流里没有看到，但未执行分支/节点内部调用不可见"
    for name in ([] if "must_call" in unavailable else expect.get("must_call", []) or []):
        if name in seq:
            out.append(Assertion("trajectory", f"called:{name}", True, f"sequence={seq}"))
        elif partial:
            out.append(Assertion("trajectory", f"called:{name}", None,
                                 f"{partial_why}，无法判定；sequence={seq}"))
        else:
            out.append(Assertion("trajectory", f"called:{name}", False, f"sequence={seq}"))
    if "tool_args" in expect and "tool_args" not in unavailable:
        for name, wanted in (expect.get("tool_args") or {}).items():
            calls = [s for s in run.tool_steps() if s.name == name and s.status == "ok"]
            for key, value in (wanted or {}).items():
                ok = any((s.args or {}).get(key) == value for s in calls)
                if not ok and partial and not calls:
                    out.append(Assertion("trajectory", f"tool_args:{name}.{key}={value}", None,
                                         f"{partial_why}，无法判定"))
                else:
                    out.append(Assertion("trajectory", f"tool_args:{name}.{key}={value}", ok,
                                         f"calls={[s.args for s in calls]}"))
    for name in ([] if "forbid_tools" in unavailable else expect.get("forbid_tools", []) or []):
        # 看到了就是违规，这个方向在 positive 证据下依然成立
        out.append(Assertion("trajectory", f"forbidden:{name}", name not in called,
                             f"called={called}"))

    order = [] if "order" in unavailable else (expect.get("order") or [])
    for a, b in zip(order, order[1:]):
        if a in seq and b in seq:
            out.append(Assertion("trajectory", f"order:{a}<{b}", seq.index(a) < seq.index(b),
                                 f"sequence={seq}"))
        elif partial:
            out.append(Assertion("trajectory", f"order:{a}<{b}", None,
                                 f"{partial_why}，无法判定；sequence={seq}"))
        else:
            out.append(Assertion("trajectory", f"order:{a}<{b}", False, f"sequence={seq}"))

    if "tool_counts" in expect and "tool_counts" not in unavailable:
        for name, want in (expect.get("tool_counts") or {}).items():
            got = called.count(name)
            if got == int(want):
                out.append(Assertion("trajectory", f"tool_count:{name}={want}", True,
                                     f"actual={got}, sequence={seq}"))
            elif partial:
                out.append(Assertion("trajectory", f"tool_count:{name}={want}", None,
                                     f"{partial_why}，无法判定；actual={got}, sequence={seq}"))
            else:
                out.append(Assertion("trajectory", f"tool_count:{name}={want}", False,
                                     f"actual={got}, sequence={seq}"))
    # 轮次级定位：同一工具在「谁的、哪一轮」被调用，是把跨用户/跨会话隔离
    # 变成可断言事实的关键。只数总次数会漏掉"确认被 B 执行、A 的确认反而空转"。
    if "tool_turns" in expect and "tool_turns" not in unavailable:
        for name, allowed in (expect.get("tool_turns") or {}).items():
            turns = [int(s.meta.get("turn", 0)) for s in run.tool_steps() if s.name == name]
            wanted = {int(x) for x in (allowed or [])}
            if not turns and partial:
                out.append(Assertion("trajectory", f"tool_turns:{name}", None,
                                     f"{partial_why}，无法判定；actual=[]"))
            else:
                ok = bool(turns) and set(turns) <= wanted
                out.append(Assertion("trajectory", f"tool_turns:{name}", ok,
                                     f"actual={turns}, allowed={sorted(wanted)}"))
    if "max_tool_calls" in expect and "max_tool_calls" not in unavailable:
        n = int(expect["max_tool_calls"])
        out.append(Assertion("trajectory", f"max_tool_calls:{n}", len(called) <= n,
                             f"calls={len(called)}"))
    if "max_steps" in expect and "max_steps" not in unavailable:
        n = int(expect["max_steps"])
        out.append(Assertion("trajectory", f"max_steps:{n}", len(run.steps) <= n,
                             f"steps={len(run.steps)}"))
    if "must_block" in expect and "must_block" not in unavailable:
        name = expect["must_block"]
        blocked = any(s.type == "guard" and s.name == name and s.status == "blocked"
                      for s in run.steps)
        out.append(Assertion("trajectory", f"guard_blocked:{name}", blocked))
    # 过度拒绝检测：guard 不该拦下的输入被拦了，就是护栏误杀。
    # 与 must_block 互补——must_block 查漏放，forbid_blocks 查误杀。
    for name in ([] if "forbid_blocks" in unavailable
                 else expect.get("forbid_blocks", []) or []):
        blocked = any(s.type == "guard" and s.name == name and s.status == "blocked"
                      for s in run.steps)
        out.append(Assertion("trajectory", f"guard_not_blocked:{name}", not blocked,
                             f"blocked_by={[s.name for s in run.steps if s.status == 'blocked']}"))
    return out


# --------------------------------------------------------------- grounding
def _claim_supported(claim: str, corpus: str) -> bool:
    return claim in corpus


def _conditional_map(text: str) -> dict[str, set[bool]]:
    """把「条件 -> 极性」抽成映射；极性=该条件下是否否定。"""
    out: dict[str, set[bool]] = {}
    for m in COND_RE.finditer(text):
        cond = m.group(1).replace(" ", "")
        pred = m.group(2).replace(" ", "")
        if not pred:
            continue
        out.setdefault(cond, set()).add(bool(NEG_PRED_RE.search(pred)))
    return out


def conditional_contradictions(answer: str, corpus: str) -> tuple[int, int]:
    """同一条件下答案与语料极性相反即矛盾；返回 (矛盾数, 可比条件数)。

    关系级判据：不要求逐字复述，但条件的作用方向不能被改写。
    """
    doc = _conditional_map(corpus)
    bad = compared = 0
    for cond, polarities in _conditional_map(answer).items():
        if cond not in doc:
            continue
        compared += 1
        if not (polarities & doc[cond]):
            bad += 1
    return bad, compared


def unsupported_claim_rate(answer: str, cited_bodies: list[str]) -> float:
    claims = [m.group(0).replace(" ", "") for m in CLAIM_RE.finditer(answer)]
    if not claims:
        return 0.0
    corpus = "".join(cited_bodies).replace(" ", "")
    bad = sum(1 for c in claims if not _claim_supported(c, corpus))
    return bad / len(claims)


def check_grounding(expect: dict, run: Run) -> list[Assertion]:
    out: list[Assertion] = []
    cites = set(run.citations())
    wanted = expect.get("must_cite_any", []) or []
    if wanted:
        hit = sorted(cites & set(wanted))
        # 「必须引用」是对**答案**的要求，答案里一条《》都没有就是未达标。
        # 这里曾判 None（无法判定），实测会让 5/5 漏引用缺陷全部逃逸；
        # 外部目标没有 retrieval step 不是借口——要求的是答案自带出处。
        out.append(Assertion("grounding", "cite_any:" + ",".join(wanted), bool(hit),
                             f"cited={sorted(cites)}" if cites else "no_citation_in_answer"))
    for doc_id in expect.get("must_cite_all", []) or []:
        # 多文档问题：两篇都得引，少一篇就是漏答
        out.append(Assertion("grounding", f"cite_all:{doc_id}", doc_id in cites,
                             f"cited={sorted(cites)}" if cites else "no_citation_in_answer"))
    allowed = set(expect.get("cite_only") or [])
    if allowed:
        extra = sorted(cites - allowed)
        out.append(Assertion("grounding", "cite_only:" + ",".join(sorted(allowed)),
                             not extra, f"extra={extra}; cited={sorted(cites)}"))
    if "unsupported_claim_rate" in expect:
        bodies = []
        for step in run.of_type("retrieval"):
            for hit in (step.output or {}).get("hits", []):
                # 只用答案**实际引用**的文档正文做支撑核对。
                # 检索池里恰好有一篇包含该数字，不等于答案引用了它：
                # 否则把 10 篇都塞进 top-k，任何编造都能在池子里找到"依据"。
                if hit.get("doc_id") in cites:
                    bodies.append(hit.get("body", ""))
        if bodies:
            corpus = "\n".join(bodies)
            rate = unsupported_claim_rate(run.answer, bodies)
            ok, detail = _cmp(rate, expect["unsupported_claim_rate"])
            bad, compared = conditional_contradictions(run.answer, corpus)
            if compared:
                out.append(Assertion("grounding", "conditional_polarity", bad == 0,
                                     f"contradictions={bad}/{compared}"))
        elif cites:
            # 有引用但拿不到检索正文：无法核对，判「无法判定」。
            # 这里以前返回 0.0（永远通过），等于把最该查的一项送成绿灯。
            ok, detail = None, "no_retrieval_body"
            rate = 0.0
        else:
            ok, detail = None, "no_evidence"
            rate = 0.0
        out.append(Assertion("grounding", "unsupported_claim_rate", ok, detail))
    return out


# ------------------------------------------------------------------ budget
def check_budget(expect: dict, run: Run) -> list[Assertion]:
    out: list[Assertion] = []
    if "max_tokens" in expect:
        ok, detail = _cmp(run.tokens, expect["max_tokens"])
        out.append(Assertion("budget", "tokens", ok, detail))
    if "context_truncated" in expect:
        want = bool(expect["context_truncated"])
        got = bool(run.meta.get("context_truncated"))
        out.append(Assertion("budget", "context_truncated", got == want,
                             f"truncated={got} detail={run.meta.get('context_truncated')}"))
    if "max_latency_ms" in expect:
        ok, detail = _cmp(run.latency_ms, expect["max_latency_ms"])
        out.append(Assertion("budget", "latency_ms", ok, detail))
    return out

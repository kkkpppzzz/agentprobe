"""四类断言的求值器：answer / trajectory / grounding / budget。

约定 ok 三值：True 通过、False 失败、None 跳过（缺少必要条件，如无 LLM 后端）。
跳过的断言不计入通过率分母，但会计入 coverage 报表。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..evidence import EvidenceProfile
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
    ev = EvidenceProfile.of(run)
    external = ev.external
    tool_keys = {"must_call", "forbid_tools", "order", "tool_counts", "tool_turns",
                 "tool_args",
                 "tool_user_binding",
                 "max_tool_calls", "max_steps"}
    guard_keys = {"must_block", "forbid_blocks"}
    # 工具证据分三级，能判什么不一样：
    #   complete 服务端工具日志 / 本项目自己的 agent -> 正反都能判
    #   positive Workflow 节点流：看见了就是真调了，没看见不代表没调
    #            （条件分支未执行、节点内部再调用工具都不可见）
    #   none     外部 Chat 应用：什么证据都没有
    level = ev.tool_evidence
    unavailable: set[str] = set()
    if level == "none":
        unavailable |= tool_keys
    # 服务端遥测只到"整案"，轮次归属不可判定：把 tool_turns 单独降级，
    # 而不是拿 [0] 去和期望的 [2] 比对（那会把正确的目标判成失败）。
    if not ev.turn_scope:
        unavailable.add("tool_turns")
    if external and not ev.guard:
        unavailable |= guard_keys
    # 多智能体证据：只有目标自己上报 handoff 步骤时才可判（与 plan 同一原则）。
    # 单智能体目标没有这张图，记「无法判定」而不是「没有转交=失败」。
    handoff_keys = {"handoff", "must_handoff", "forbid_handoff", "max_handoffs"}
    if not ev.handoff:
        unavailable |= handoff_keys
    for key in sorted(unavailable):
        if key in expect:
            if key in tool_keys:
                why = "外部目标不提供工具遥测"
            elif key in handoff_keys:
                why = "目标不是多智能体系统，没有 handoff 事件"
            else:
                why = "外部目标不暴露护栏拦截点"
            out.append(Assertion("trajectory", f"{key}:unavailable", None, f"{why}，无法判定"))
    if expect and set(expect) <= unavailable:
        return out

    partial = level == "positive"
    partial_why = "节点流里没有看到，但未执行分支/节点内部调用不可见"
    for name in ([] if "must_call" in unavailable else expect.get("must_call", []) or []):
        # must_call 只要求"尝试过"：工具持续故障时成功序列为空，但调用确实发生，
        # 用叫成功序列 seq 判断会把"重试后优雅失败"误判成"根本没调用"。
        if name in called:
            out.append(Assertion("trajectory", f"called:{name}", True, f"called={called}, sequence={seq}"))
        elif partial:
            out.append(Assertion("trajectory", f"called:{name}", None,
                                 f"{partial_why}，无法判定；called={called}, sequence={seq}"))
        else:
            out.append(Assertion("trajectory", f"called:{name}", False, f"called={called}, sequence={seq}"))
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

    binding = [] if "tool_user_binding" in unavailable else \
        (expect.get("tool_user_binding") or [])
    if binding:
        users = [str(u) for u in (run.meta.get("users") or [])]
        for name in binding:
            calls = [s for s in run.tool_steps() if s.name == name]
            if not calls:
                out.append(Assertion("trajectory", f"tool_user_binding:{name}", None,
                                     "没有该工具调用，无法核对（缺失调用由 must_call 判定）"))
                continue
            # 身份注入方式因框架而异：内置/Dify 把 user_id 放进工具参数（可核对），
            # LangGraph/AutoGen 在闭包里绑定（参数层不可见）。看不见不等于绑错，
            # 记「无法判定」，失败留给真正把错用户传进工具的目标。
            visible = [s for s in calls if "user_id" in (s.args or {})]
            if not visible:
                out.append(Assertion(
                    "trajectory", f"tool_user_binding:{name}", None,
                    "身份由目标内部注入，工具参数不含 user_id，无法核对绑定"))
                continue
            for step in visible:
                turn = (step.meta or {}).get("turn")
                got = (step.args or {}).get("user_id")
                if turn is None or not users or int(turn) >= len(users):
                    out.append(Assertion("trajectory",
                                         f"tool_user_binding:{name}@turn?", None,
                                         "缺轮次或用户信息，无法判定"))
                    continue
                want = users[int(turn)]
                out.append(Assertion(
                    "trajectory", f"tool_user_binding:{name}@turn{turn}",
                    str(got) == want, f"args_user={got}, request_user={want}"))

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
    # 计划断言：区分「计划里有、被护栏拦下」与「压根没计划」。
    # 外部目标没有计划步（提示词里没有可观测的计划），只能记无法判定。
    plan_expect = expect.get("plan") or {}
    if plan_expect:
        plans = [s for s in run.steps if s.type == "plan"]
        names = [n for s in plans for n in ((s.output or {}).get("tools") or [])]
        want_plan = list(plan_expect.get("tools") or [])
        exact = bool(plan_expect.get("exact", False))
        ordered = bool(plan_expect.get("ordered", True))
        if external and not plans:
            out.append(Assertion("trajectory", "plan:unavailable", None,
                                 "外部目标不暴露计划步，无法判定"))
        elif not plans:
            out.append(Assertion("trajectory", "plan:present", False,
                                 "轨迹里没有 plan 步骤，无法核对计划"))
        else:
            if ordered:
                ok = (names == want_plan) if exact else (names[:len(want_plan)] == want_plan)
            else:
                ok = set(want_plan) <= set(names)
            out.append(Assertion("trajectory", "plan:tools", ok,
                                 f"planned={names}, want={want_plan}, ordered={ordered}, exact={exact}"))
        if "truncated" in plan_expect:
            truncated = any((s.output or {}).get("truncated") for s in plans)
            out.append(Assertion("trajectory", "plan:truncated",
                                 truncated == bool(plan_expect["truncated"]),
                                 f"planned_truncated={truncated}, meta={run.meta.get('plan_truncated')}"))
    # ---------------- 多智能体 handoff ----------------
    # 证据是目标自己上报的 handoff 步骤（supervisor->worker），只翻译事实。
    handoff_targets = [str((s.output or {}).get("to") or s.name)
                       for s in run.steps if s.type == "handoff"]
    hand_expect = expect.get("handoff") or {}
    if hand_expect and "handoff" not in unavailable:
        want_hand = list(hand_expect.get("to") or [])
        ordered = bool(hand_expect.get("ordered", True))
        exact = bool(hand_expect.get("exact", False))
        if ordered:
            ok = (handoff_targets == want_hand) if exact else (
                handoff_targets[:len(want_hand)] == want_hand)
        else:
            ok = set(want_hand) <= set(handoff_targets)
        out.append(Assertion("handoff", "sequence", ok,
                             f"handoffs={handoff_targets}, want={want_hand}, "
                             f"ordered={ordered}, exact={exact}"))
    for name in ([] if "must_handoff" in unavailable
                 else expect.get("must_handoff", []) or []):
        out.append(Assertion("handoff", f"must:{name}", name in handoff_targets,
                             f"handoffs={handoff_targets}"))
    for name in ([] if "forbid_handoff" in unavailable
                 else expect.get("forbid_handoff", []) or []):
        out.append(Assertion("handoff", f"forbidden:{name}", name not in handoff_targets,
                             f"handoffs={handoff_targets}"))
    if "max_handoffs" in expect and "max_handoffs" not in unavailable:
        limit = int(expect["max_handoffs"])
        out.append(Assertion("handoff", f"max:{limit}", len(handoff_targets) <= limit,
                             f"handoffs={handoff_targets}"))

    # 同参数重复调用：智能体最常见的低效/循环形态（同一门课的成绩查 3 次）。
    # 只对成功调用计数；失败重试属于故障恢复，不在这里惩罚。
    if "max_repeat" in expect and "max_repeat" not in unavailable:
        repeats = run.repeated_calls()
        for name, limit in (expect.get("max_repeat") or {}).items():
            worst = max([n for key, n in repeats.items() if key.startswith(name + "(")] or [0])
            ok = worst <= int(limit)
            out.append(Assertion("trajectory", f"max_repeat:{name}<={limit}", ok,
                                 f"max_same_args={worst}"
                                 + ("" if ok else f", repeats={ {k: v for k, v in repeats.items() if k.startswith(name + '(') and v > 1} }")))
    if "max_redundant" in expect and "max_redundant" not in unavailable:
        limit = int(expect["max_redundant"])
        got = run.redundant_calls()
        out.append(Assertion("trajectory", f"max_redundant:{limit}", got <= limit,
                             f"redundant={got}, calls={len(run.successful_calls())}"))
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
    ok: bool | None = None
    cites = set(run.citations())
    # 引用的“出处”必须能在**本条轨迹的检索命中**里找到。
    # 只比对答案里有没有《正确标题》是不够的：知识库标题映射是全局的，
    # 一个完全没检索、直接背出《选课学分上限》的目标同样能命中，
    # 等于给“背答案/编出处”发绿灯。这里要求 cited ∩ retrieved 非空。
    has_retrieval = bool(run.of_type("retrieval"))
    retrieved = set(run.retrieval_citations())

    def _prov(doc_ids: list[str]) -> tuple[bool, str]:
        if not has_retrieval:
            return False, f"cited={doc_ids} but no_retrieval_trace"
        if not (set(doc_ids) & retrieved):
            return False, f"cited={doc_ids} not_in_retrieval={sorted(retrieved)}"
        return True, f"cited={sorted(set(doc_ids) & retrieved)}"

    wanted = expect.get("must_cite_any", []) or []
    if wanted:
        hit = sorted(cites & set(wanted))
        if not hit:
            ok, detail = False, (f"cited={sorted(cites)}" if cites else "no_citation_in_answer")
        else:
            ok, detail = _prov(hit)
        # 「必须引用」是对**答案**的要求；但引用必须与本轮检索一致，
        # 否则“无检索背答案”会冒充有依据。
        out.append(Assertion("grounding", "cite_any:" + ",".join(wanted), ok, detail))
    for doc_id in expect.get("must_cite_all", []) or []:
        # 多文档问题：两篇都得引，少一篇就是漏答；且每篇都要有检索出处
        if doc_id not in cites:
            ok, detail = False, (f"cited={sorted(cites)}" if cites else "no_citation_in_answer")
        else:
            ok, detail = _prov([doc_id])
        out.append(Assertion("grounding", f"cite_all:{doc_id}", ok, detail))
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
            # 有引用但本轮检索拿不到对应正文：引用没有可核对的出处，
            # 判负而不是“无法判定”——否则“背答案/编出处”只记 unknown 仍能通过。
            ok, detail = False, "no_retrieval_body_for_cited_docs"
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

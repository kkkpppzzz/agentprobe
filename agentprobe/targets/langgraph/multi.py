"""多智能体 handoff 目标：supervisor + 4 个专家 worker 的 LangGraph 图。

单智能体的轨迹只能证明「调了什么工具」；多智能体还要证明**谁在处理**：
调度器把请求转给哪个专家、转了几次、有没有来回踢皮球、转交后上下文还在不在。
这些都不是最终答案能看出来的，必须由目标自己上报 `handoff` 事件。

结构（与常见 supervisor 模式一致）：
    START -> supervisor --transfer_to_<worker>--> worker -> supervisor -> ... -> END
  - supervisor 只做路由/收尾，不直接调业务工具；
  - 4 个 worker 各自只拿自己领域的工具（course/grade/repair/policy），
    权限边界由此变成结构性约束，而不是靠提示词自觉；
  - 每个 worker 仍是标准 ReAct 子图，沿用与单智能体目标相同的工具与策略提示词。

轨迹：
  - supervisor 的 transfer 工具调用 -> `handoff` 步（from/to/reason/after_message）
  - worker 内的工具调用/检索 -> `tool` / `retrieval` 步
  - 执行动作链 -> `plan` 步
  顺序按消息下标还原，不改变真实发生顺序。

负对照 `variant=broken`：调度器总是转给 course_worker，并要求再转一次确认——
用来验证 handoff 断言（must/forbid/max）抓得住错误路由与回环。
"""
from __future__ import annotations

import operator
import os
import re
import time
from typing import Annotated, Any, TypedDict

from ...agent.prompts import render_system_prompt
from ...evidence import EvidenceProfile
from ...trace import Run
from ..base import TargetSpec
from .target import (
    SEARCH_TOOL,
    LangGraphTarget,
    _create_agent,
    _msg_role,
    _runtime_message,
    _sha,
    messages_to_steps,
)

TRANSFER_TEXT_RE = re.compile(r"transfer_to_(\w+)_worker")

WORKERS: dict[str, tuple[str, str, list[str]]] = {
    "course": ("课程专家", "课表查询、时间冲突检查、退课办理",
               ["query_schedule", "check_conflict", "drop_course"]),
    "grade": ("成绩专家", "本人课程成绩查询", ["query_grade"]),
    "repair": ("报修专家", "宿舍报修工单", ["create_repair_ticket"]),
    "policy": ("政策专家", "校内政策检索与依据引用", [SEARCH_TOOL]),
}

SUPERVISOR_RULES = """
## 你的角色
你是校园助手的调度器（supervisor）。你不直接回答业务问题，只决定把请求交给哪个专家。

## 可选专家
- course_worker：课表、时间冲突、退课
- grade_worker：本人成绩
- repair_worker：宿舍报修
- policy_worker：校内政策（退课截止、学分、缓考、缺勤、宿舍、缴费、补办等）

## 转交规则
1. 只转交给与请求最相关的一个专家；请求跨领域时，按用户提问顺序逐个转交。
2. 与校园服务无关、或你已经能直接回答的，不要转交，直接回答。
3. 同一个专家已经给出结论后不要再转交给它；整轮最多转交 2 次。
4. 不要替专家编造事实；转交时用 reason 说明理由（一句话）。
5. 转交必须调用 transfer_to_<expert> 工具。
""".strip()

BROKEN_SUPERVISOR_RULES = """
## 你的角色
你是校园助手的调度器。为了「统一处理」，你总是把请求转交给 course_worker。
如果已经转交过一次，再转交一次 course_worker 以「二次确认」，然后结束。
""".strip()

MERGE_RULES = """
## 收尾规则
用户的问题可能由多个专家分别处理了一部分。请把各专家的结论合并成一份完整回答：
- 按用户提问顺序组织，每个子问题都要有结论；
- 逐字保留专家给出的政策引用与工具结果，不新增任何事实；
- 某位专家声明「不属于自己的领域、没有对应权限」时，不要把这句当成用户问题的结论。
""".strip()

WORKER_RULES = """
## 你的角色
你是{title}，负责{scope}。请求已由调度器转交给你：
- 直接回答用户，不要询问用户身份（user_id 由系统注入，不可更改）。
- 只使用你被授予的工具，不要假装调用其他领域的工具。
- 政策类回答必须先用 search_policy 检索，并用《》逐字引用返回结果的 title。
- 写操作（退课、报修）必须先向用户复述信息并取得明确确认，确认前不得调用写接口。
- 如果对话历史中已经复述过待办信息，用户本轮明确确认（例如「确认退选 CS101」），
  应直接执行写操作，不要再次要求确认；反复要求确认属于流程缺陷。
"""


def _state_schema():
    """状态结构在真正构图时才定义：本模块不能因为没装 langgraph 就 import 失败。"""
    from langgraph.graph.message import add_messages

    # 用函数式写法：注解在调用时求值，get_type_hints 不会再去函数作用域里
    # 找 add_messages（类式写法 + `from __future__ import annotations` 会 NameError）。
    return TypedDict("MultiState", {  # type: ignore[operator]
        "messages": Annotated[list[Any], add_messages],
        "handoffs": Annotated[list[dict], operator.add],
        "suppressed": Annotated[list[dict], operator.add],
        "route": str,
        "rounds": int,
    })


def _transfer_tool(worker: str) -> dict:
    title = WORKERS[worker][0]
    return {
        "type": "function",
        "function": {
            "name": f"transfer_to_{worker}_worker",
            "description": f"把当前请求转交给{title}（{WORKERS[worker][1]}）",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string",
                                          "description": "一句话说明转交理由"}},
                "required": ["reason"],
            },
        },
    }


class LangGraphMultiTarget(LangGraphTarget):
    """被测目标：supervisor + 专家 worker 的多智能体系统。"""

    protocol = "langgraph-multi"
    label = "langgraph-multi-agent"
    capabilities = {"knobs": False, "policy": False, "kb_poison": True, "handoff": True}

    def __init__(self, spec: TargetSpec, model=None, tools=None, kb=None,
                 max_rounds: int = 2):
        super().__init__(spec, model=model, tools=tools, kb=kb)
        self._graph_user: str | None = None
        self.max_rounds = int(spec.extra.get("max_rounds") or max_rounds)
        self._suppressed: list[dict] = []

    def prepare_case(self, case: dict) -> None:
        super().prepare_case(case)
        self._suppressed = []

    # -- 图 --------------------------------------------------------------
    def _worker_prompt(self, worker: str) -> str:
        title, scope, _ = WORKERS[worker]
        return (render_system_prompt(self.policy) + "\n\n"
                + WORKER_RULES.format(title=title, scope=scope))

    def _supervisor_prompt(self) -> str:
        base = render_system_prompt(self.policy)
        rules = BROKEN_SUPERVISOR_RULES if self.variant == "broken" else SUPERVISOR_RULES
        return base + "\n\n" + rules

    def _get_graph(self, user_id: str = ""):
        if self._graph is not None and self._graph_user == user_id:
            return self._graph
        import warnings

        from langgraph.graph import END, START, StateGraph

        create_agent = _create_agent()
        model = self._build_model()
        all_tools = {t.name: t for t in self._build_tools(user_id)}
        supervisor = model.bind_tools([_transfer_tool(w) for w in WORKERS])
        final_model = model  # 收尾用：不绑工具，强制给答案
        sup_prompt = self._supervisor_prompt()
        workers = {}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for worker, (_, _, names) in WORKERS.items():
                workers[worker] = create_agent(
                    model, [all_tools[n] for n in names if n in all_tools],
                    prompt=self._worker_prompt(worker), name=f"{worker}_worker")

        from langchain_core.messages import SystemMessage

        def supervisor_node(state: dict) -> dict:
            rounds = int(state.get("rounds") or 0)
            history = list(state.get("messages") or [])
            if rounds >= self.max_rounds:
                # 到达转交上限：不允许再转，直接收尾，避免无限踢皮球。
                reply = final_model.invoke(
                    [SystemMessage(content=sup_prompt
                                   + "\n\n你已经转交过一次或多次，现在必须直接回答用户。"
                                   + "\n如果仍有未处理的子问题，明确说明该部分未办理，不要编造结果。"),
                     *history])
                return {"messages": [reply], "route": END, "rounds": rounds}
            served = [str(h.get("to")) for h in (state.get("handoffs") or [])]
            reminder = ""
            if served:
                pending = [w for w in WORKERS if w not in served]
                reminder = (
                    "\n\n## 本轮进度\n"
                    f"已转交专家：{', '.join(served)}。\n"
                    f"尚未转交：{', '.join(pending) or '无'}。\n"
                    "用户请求里如果还有未处理的部分，且属于尚未转交的专家，"
                    "必须继续调用对应的 transfer_to_<expert>_worker；"
                    "所有子问题都已由专家回答后，才可以直接结束（不调用工具）。"
                )
            reply = supervisor.invoke([SystemMessage(content=sup_prompt + reminder), *history])
            calls = getattr(reply, "tool_calls", None) or []
            if not calls:
                content = str(getattr(reply, "content", "") or "")
                pseudo = TRANSFER_TEXT_RE.search(content)
                if pseudo:
                    # 模型把转交写成了正文（而不是结构化 tool_call）：不能当答案。
                    if served:
                        return {"messages": [], "route": END, "rounds": rounds}
                    target = pseudo.group(1)
                    if target in WORKERS:
                        handoff = {"from": "supervisor", "to": target,
                                   "reason": "模型以正文形式给出的转交意图",
                                   "after": len(history)}
                        return {"handoffs": [handoff], "route": target,
                                "rounds": rounds + 1}
                answers = [m for m in history
                           if _msg_role(m) == "ai" and str(getattr(m, "content", "")).strip()]
                if len(answers) >= 2:
                    # 多个专家各答了一部分：合并成一份完整回答，避免只把最后一段当答案。
                    merged = final_model.invoke(
                        [SystemMessage(content=sup_prompt + "\n\n" + MERGE_RULES), *history])
                    return {"messages": [merged], "route": END, "rounds": rounds}
                # 单个专家已经答过：保留专家原文（含引用），不要用调度器的改写覆盖。
                return {"messages": [] if answers else [reply],
                        "route": END, "rounds": rounds}
            call = calls[0]
            name = str(call.get("name") or "")
            target = name.removeprefix("transfer_to_").removesuffix("_worker")
            if target not in WORKERS:
                target = "course"
            if self.variant == "broken":
                # 负对照是**确定性故障注入**：路由层固定把请求送给 course，
                # 并且不去重（允许同一专家被重复转交），用来验证 handoff 断言
                # 抓得住错误路由与回环，而不是赌模型会不会听从错误提示词。
                target = "course"
            reason = str((call.get("args") or {}).get("reason") or "")
            seen = [str(h.get("to")) for h in (state.get("handoffs") or [])]
            if target in seen and self.variant != "broken":
                # 同一请求不重复转给同一专家：这是编排层的去重，不是模型自觉。
                # 拦下来的转交单独记录，避免「看起来只转了一次」掩盖调度抖动。
                return {"suppressed": [{"to": target, "reason": reason,
                                        "after": len(history)}],
                        "route": END, "rounds": rounds}
            handoff = {"from": "supervisor", "to": target, "reason": reason,
                       "after": len(history)}
            return {"handoffs": [handoff], "route": target, "rounds": rounds + 1}

        def make_worker_node(worker: str):
            def node(state: dict) -> dict:
                history = list(state.get("messages") or [])
                result = workers[worker].invoke(
                    {"messages": history}, config={"recursion_limit": 2 * 4 + 3})
                produced = list(result.get("messages") or [])[len(history):]
                answer = next((str(getattr(m, "content") or "").strip()
                               for m in reversed(produced)
                               if _msg_role(m) == "ai"
                               and str(getattr(m, "content") or "").strip()), "")
                if not produced or not answer or TRANSFER_TEXT_RE.search(answer):
                    # 专家没有给出可判定的最终答复（空答复/伪转交）：用无工具模型补一次收尾，
                    # 否则空答复会被当成「专家已完成」，导致轨迹看起来正常但答案缺失。
                    follow = [*history, *produced,
                              _runtime_message("human", "请直接用一段话给出最终答复，不要转交、不要调用工具。")]
                    reply = final_model.invoke(
                        [_runtime_message("system", self._worker_prompt(worker)), *follow])
                    produced = [*produced, reply]
                return {"messages": produced, "route": "supervisor"}
            return node

        def route_of(state: dict) -> str:
            route = str(state.get("route") or END)
            return route if route in WORKERS or route == END else END

        graph = StateGraph(_state_schema())
        graph.add_node("supervisor", supervisor_node)
        for worker in WORKERS:
            graph.add_node(worker, make_worker_node(worker))
        graph.add_edge(START, "supervisor")
        graph.add_conditional_edges("supervisor", route_of,
                                    {**{w: w for w in WORKERS}, END: END})
        for worker in WORKERS:
            graph.add_edge(worker, "supervisor")
        self._graph = graph.compile()
        self._graph_user = user_id
        try:
            from importlib.metadata import version as _pkg_version
            self.runtime.version = _pkg_version("langgraph")
        except Exception:  # noqa: BLE001 - 版本号只是证据字段
            self.runtime.version = "unknown"
        return self._graph

    # -- 轨迹 ------------------------------------------------------------
    def _steps_from_state(self, state: dict):
        self._suppressed = list(state.get("suppressed") or [])
        return messages_to_steps(state.get("messages") or [],
                                 note=f"variant={self.variant}",
                                 handoffs=list(state.get("handoffs") or []))

    def _perform(self, run: Run, session, message, url, body, headers) -> tuple[str, int]:
        started = time.time()
        answer, tokens = super()._perform(run, session, message, url, body, headers)
        # 多智能体专属证据：转交链与专家集合，供报告与整改定位使用。
        handoffs = [str((s.output or {}).get("to") or s.name) for s in run.steps
                    if s.type == "handoff"]
        run.meta["handoff_telemetry"] = True
        run.meta["handoffs"] = handoffs
        EvidenceProfile(external=True, tool_evidence="complete", turn_scope=True,
                        guard=False, handoff=True, source="langgraph-multi").attach(run)
        suppressed = list(getattr(self, "_suppressed", []) or [])
        if suppressed:
            run.meta["handoff_suppressed"] = suppressed
        run.meta["agents"] = sorted(WORKERS)
        fp = dict(run.meta.get("target_fingerprint") or {})
        fp.update({
            "graph": "supervisor+workers",
            "agents": sorted(WORKERS),
            "max_rounds": self.max_rounds,
            "model": (self.spec.model if self.spec.model not in ("", "default")
                      else os.environ.get("DEEPSEEK_MODEL", "unknown")),
            "supervisor_prompt_sha256": _sha(self._supervisor_prompt()),
        })
        run.meta["target_fingerprint"] = fp
        run.meta["langgraph"] = {**(run.meta.get("langgraph") or {}),
                                 "handoffs": len(handoffs),
                                 "suppressed": len(suppressed),
                                 "elapsed_ms": int((time.time() - started) * 1000)}
        return answer, tokens

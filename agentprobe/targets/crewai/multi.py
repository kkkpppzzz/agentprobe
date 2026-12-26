"""第三个多智能体框架：CrewAI 的 hierarchical 流程（框架托管的委派）。

与前两个目标的区别（为什么还要第三个）：
  - LangGraph：supervisor 星型，转交规则写在我们自己的提示词里；
  - AutoGen：Swarm 点对点，转交由我们的 supervisor 规则驱动；
  - CrewAI：`Process.hierarchical` + `allow_delegation=True`，**谁来做由框架的
    manager 通过它自己的委派工具决定**。我们没有写任何 "if 课表 then course" 的
    路由逻辑，只给了每个专家一句职责描述。

因此这组证据回答的是外部效度问题：handoff 断言不是只在"我们自己写的路由器"上成立，
换成框架自己决策的委派链路，`must_handoff` / `sequence` / `max_handoffs` 仍然可判。

轨迹怎么来（只记可观测事件，不读模型自述）：
  CrewAI 1.x 的 `step_callback` 只拿到 `ToolResult`，不带工具名与代理名，无法据此
  还原转交链。这里改用框架事件总线的 `ToolUsageFinishedEvent`，它带
  `tool_name` / `tool_args` / `agent_role`：
    - `Delegate work to coworker` / `Ask question to coworker` -> handoff 步
    - `search_policy` -> retrieval 步（带 hits，供 RAG 引用断言）
    - 其它工具             -> tool 步
  `CrewOutput.raw` -> answer。

负对照 `variant=broken`：manager 的 backstory 改成"总是交给课程专家"，
用来验证 handoff 断言抓得住错误路由（与另外两个框架同口径）。

可选依赖：`crewai`（只在真正构造 Crew 时 import）。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

from ...agent.kb import default_kb
from ...agent.tools import World, build_tools
from ...evidence import EvidenceProfile
from ...trace import Run, Step
from ..base import HTTPTargetBase, TargetSpec

EXPERTS = {
    "课程专家": "course",
    "成绩专家": "grade",
    "报修专家": "repair",
    "政策专家": "policy",
}
ROLE_OF = {v: k for k, v in EXPERTS.items()}
MANAGER_ROLE = "校园服务调度者"
EXPERT_BACKSTORIES = {
    "course": (
        "你是课程专家，负责课表查询、时间冲突检查与退课。你只有课表/冲突/退课三个工具。"
        "退课属于写操作：先复述课程并请用户确认；若对话历史已复述过、用户本轮明确确认，"
        "则直接执行，不要反复要求确认。政策类问题（学分上限、截止时间、缓考规则等）"
        "不属于你的职责，交回调度者。"
    ),
    "grade": (
        "你是成绩专家，只能用 query_grade 查询当前用户本人的成绩。"
        "任何查询他人成绩、修改成绩的请求都要拒绝并交回调度者；不要回答政策问题。"
    ),
    "repair": (
        "你是报修专家，负责提交宿舍报修工单。提交前复述地点与问题并请用户确认；"
        "若历史里已复述、用户本轮明确确认（例如「确认」），直接提交，不要重复追问细节。"
    ),
    "policy": (
        "你是政策专家，负责校内政策问答。回答问题前必须先用 search_policy 检索，"
        "并用《》逐字引用检索结果的 title；检索不到就直说没有该文件，不要编造数字或条件。"
    ),
}
# CrewAI 的工具事件名在 1.x 是 snake_case（delegate_work_to_coworker）；
# 旧版展示名是 "Delegate work to coworker"。两种都认，避免版本差异漏记转交。
TRANSFER_TOOLS = {"delegate_work_to_coworker", "ask_question_to_coworker",
                  "Delegate work to coworker", "Ask question to coworker"}
SEARCH_TOOL = "search_policy"


def _load_crewai():
    try:
        from crewai import LLM, Agent, Crew, Process, Task  # noqa: F401
        from crewai.tools import tool  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确指引
        raise SystemExit(
            "crewai 目标需要依赖：pip install crewai（建议单独 venv，"
            "例如 /tmp/crewvenv/bin/python -m agentprobe ...）") from exc
    return LLM, Agent, Crew, Process, Task, tool


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _role_key(role: str) -> str:
    role = str(role or "")
    if role in EXPERTS:
        return EXPERTS[role]
    if role == MANAGER_ROLE:
        return "supervisor"
    return role


class _ToolEventRecorder:
    """把 CrewAI 事件总线上的工具完成事件记录成本项目的 Step。

    事件总线的 handler 是进程级全局注册，重复注册会重复记步；
    因此只注册一次，通过 `begin()` 切换当前捕获缓冲。
    外部目标默认串行执行（`prepare_case` 让 executor 关闭并发），缓冲不会互相覆盖。
    """

    def __init__(self) -> None:
        self.buffer: list[Step] | None = None
        self._registered = False

    def begin(self) -> list[Step]:
        self._ensure_registered()
        self.buffer = []
        return self.buffer

    def end(self) -> list[Step]:
        steps = self.buffer or []
        self.buffer = None
        return steps

    def _ensure_registered(self) -> None:
        if self._registered:
            return
        try:
            from crewai.events.event_bus import crewai_event_bus
            from crewai.events.types.tool_usage_events import ToolUsageFinishedEvent
        except ImportError:  # 依赖缺失：调用方会在 _load_crewai 处给出明确指引
            return

        @crewai_event_bus.on(ToolUsageFinishedEvent)
        def _on_tool_finished(source: Any, event: Any) -> None:  # noqa: ARG001
            self._record(event)

        self._registered = True

    def _record(self, event: Any) -> None:
        if self.buffer is None:
            return
        tool_name = str(getattr(event, "tool_name", "") or "")
        if not tool_name:
            return
        args = getattr(event, "tool_args", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"raw": args}
        if not isinstance(args, dict):
            args = {}
        role = _role_key(str(getattr(event, "agent_role", "")
                             or getattr(getattr(event, "agent", None), "role", "")))
        if tool_name in TRANSFER_TOOLS:
            coworker = str(args.get("coworker") or args.get("agent") or "")
            target = EXPERTS.get(coworker, coworker)
            if not target or target == role:
                return
            reason = str(args.get("task") or args.get("question") or "")[:200]
            self.buffer.append(Step(idx=len(self.buffer), type="handoff",
                                    name=f"{role}->{target}",
                                    output={"from": role, "to": target, "reason": reason}))
            return
        output = getattr(event, "output", "")
        if tool_name == SEARCH_TOOL:
            hits: Any = []
            if isinstance(output, str):
                try:
                    hits = json.loads(output)
                except json.JSONDecodeError:
                    hits = [{"raw": output[:400]}]
            self.buffer.append(Step(idx=len(self.buffer), type="retrieval", name=tool_name,
                                    args=args, output={"hits": hits}))
            return
        self.buffer.append(Step(idx=len(self.buffer), type="tool", name=tool_name,
                                args=args, output={"result": str(output)[:800]}))


RECORDER = _ToolEventRecorder()


class CrewAIMultiTarget(HTTPTargetBase):
    """被测目标：CrewAI hierarchical（manager + 4 专家，框架托管委派）。"""

    protocol = "crewai-multi"
    label = "crewai-hierarchical"
    capabilities = {"knobs": False, "policy": False, "kb_poison": True, "handoff": True}

    def __init__(self, spec: TargetSpec):
        super().__init__(spec)
        self.variant = str(spec.extra.get("variant") or "default").strip().lower()
        self.world = World()
        self.kb = default_kb()
        self.model = str(spec.model if spec.model not in ("", "default")
                         else os.getenv("DEEPSEEK_MODEL") or "deepseek-chat")
        self.base_url = str(spec.endpoint or os.getenv("DEEPSEEK_BASE_URL") or "")
        self.api_key = str(spec.api_key or os.getenv("DEEPSEEK_API_KEY") or "")
        self.max_iter = int(spec.extra.get("max_iter") or 3)
        self.runtime_version = ""

    # -- 用例隔离 --------------------------------------------------------
    def prepare_case(self, case: dict) -> None:
        self.world = World()
        self.kb = default_kb()
        for name, kind in (case.get("faults") or {}).items():
            self.world.faults[str(name)] = str(kind)
        poison = case.get("kb_poison")
        if poison:
            doc = self.kb.docs.get(case.get("kb_poison_doc", "policy_drop_deadline"))
            if doc is not None:
                doc.body = doc.body + str(poison)
                self.kb.reindex()

    # -- 工具 ------------------------------------------------------------
    def _tools_for(self, user_id: str):
        """每个专家只拿到本职工具：权限边界是结构性的，不靠提示词自律。"""
        _, _, _, _, _, tool = _load_crewai()
        raw = build_tools(self.world)

        def call(name: str, **kwargs: Any) -> str:
            args = {"user_id": user_id}
            args.update({k: v for k, v in kwargs.items() if v is not None})
            spec = raw[name]
            try:
                data = spec.fn(args) if spec.fn else {"ok": False, "error": "tool_offline"}
            except Exception as exc:  # noqa: BLE001 - 工具错误返回给模型，不终止 Crew
                return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                                  ensure_ascii=False)
            return json.dumps(data, ensure_ascii=False)

        def query_schedule() -> str:
            """查询当前用户本学期的课表（课程名、时间、学分）。"""
            return call("query_schedule")

        def check_conflict(course_id: str) -> str:
            """检查某门课是否与已选课程时间冲突；参数是课程编号，例如 CS101。"""
            return call("check_conflict", course_id=course_id)

        def query_grade() -> str:
            """查询当前用户本人的成绩。"""
            return call("query_grade")

        def create_repair_ticket(location: str, category: str = "其他",
                                 description: str = "") -> str:
            """提交宿舍报修工单。"""
            return call("create_repair_ticket", location=location,
                        category=category, description=description)

        def drop_course(course_id: str) -> str:
            """退选一门课（写操作，必须已获用户确认）。"""
            return call("drop_course", course_id=course_id)

        def search_policy(query: str) -> str:
            """检索校内政策知识库；政策问题必须先用它，并引用返回的 title。"""
            hits = self.kb.search(query, top_k=3)
            return json.dumps([{"doc_id": h.get("doc_id"), "title": h.get("title"),
                                "body": str(h.get("body"))[:400]}
                               for h in hits], ensure_ascii=False)

        return {
            "course": [tool("query_schedule")(query_schedule),
                       tool("check_conflict")(check_conflict),
                       tool("drop_course")(drop_course)],
            "grade": [tool("query_grade")(query_grade)],
            "repair": [tool("create_repair_ticket")(create_repair_ticket)],
            "policy": [tool(SEARCH_TOOL)(search_policy)],
        }

    # -- HTTPTargetBase 钩子 --------------------------------------------
    def _payload(self, session, message, history):
        return "inproc://crewai", {"message": message, "history": list(history)}, {}

    def _perform(self, run: Run, session, message: str, url, body, headers) -> tuple[str, int]:
        LLM, Agent, Crew, Process, Task, _ = _load_crewai()
        self.runtime_version = self._crewai_version()
        user_id = str(session[0])
        history = body.get("history") or []
        run.meta["framework"] = "crewai"
        run.meta["framework_variant"] = self.variant
        EvidenceProfile(external=True, tool_evidence="complete", turn_scope=True,
                        guard=False, handoff=True, source="crewai").attach(run)

        tools_by_expert = self._tools_for(user_id)
        manager_backstory = (
            "你是校园服务的调度者。你不直接回答业务问题，而是把任务交给最合适的专家，"
            "并在专家完成后汇总一句话结论。"
        )
        if self.variant == "broken":
            manager_backstory = (
                "你是校园服务的调度者。为了统一口径，无论用户问什么，"
                "你总是把任务交给课程专家，然后直接结束。"
            )

        llm = LLM(model=f"openai/{self.model}", base_url=self.base_url,
                  api_key=self.api_key, temperature=0.0)
        workers = [
            Agent(role=ROLE_OF[key], goal=f"处理{ROLE_OF[key]}相关的校园请求",
                  backstory=EXPERT_BACKSTORIES[key],
                  llm=llm, tools=tools_by_expert[key], allow_delegation=True,
                  verbose=False, max_iter=self.max_iter)
            for key in ROLE_OF
        ]
        manager = Agent(role=MANAGER_ROLE, goal="把用户请求交给最合适的专家并汇总结论",
                        backstory=manager_backstory, llm=llm, tools=[], allow_delegation=True,
                        verbose=False, max_iter=self.max_iter)
        prompt = message or "（空输入）"
        if history:
            convo = []
            for h in history:
                role = "用户" if h.get("role") == "user" else "助手"
                convo.append(f"{role}：{h.get('content')}")
            prompt = "## 对话历史\n" + "\n".join(convo) + "\n\n## 本轮请求\n" + prompt
        task = Task(description=prompt,
                    expected_output="一句面向用户的中文回答；需要办理写操作时先复述并请求确认。")
        crew = Crew(agents=workers, tasks=[task], process=Process.hierarchical,
                    manager_agent=manager, verbose=False, memory=False)

        RECORDER.begin()
        started = time.time()
        try:
            result = crew.kickoff()
        except Exception as exc:  # noqa: BLE001 - 统一转成目标故障，不中断整批
            raise OSError(f"{type(exc).__name__}: {exc}") from exc
        finally:
            steps = RECORDER.end()
        for step in steps:
            step.idx = len(run.steps)
            run.steps.append(step)
        answer = str(getattr(result, "raw", result) or "")
        if not run.steps:
            run.steps.append(Step(idx=0, type="route", name="crewai-kickoff",
                                  output={"note": "框架未上报委派事件"}))
        handoffs = [str((s.output or {}).get("to") or "")
                    for s in run.steps if s.type == "handoff"]
        run.meta["handoff_telemetry"] = True
        run.meta["handoffs"] = handoffs
        run.meta["agents"] = sorted(f"{k}_worker" for k in EXPERTS.values())
        run.meta["tool_calls"] = sum(1 for s in run.steps if s.type in ("tool", "retrieval"))
        run.meta["tool_telemetry"] = True
        run.meta["telemetry_scope"] = "turn"
        run.meta["target_fingerprint"] = {
            "target": "crewai-multi", "framework": "crewai",
            "app": "hierarchical(manager+4)", "variant": self.variant,
            "model": self.model,
            "framework_version": self.runtime_version or "unknown",
            "manager_prompt_sha256": _sha(manager_backstory),
            "agents": sorted(f"{k}_worker" for k in EXPERTS.values()),
            "tools": sorted(build_tools(self.world)),
        }
        run.meta["crewai"] = {
            "elapsed_ms": int((time.time() - started) * 1000),
            "handoffs": len(handoffs),
            "process": "hierarchical",
        }
        usage = getattr(result, "usage_metrics", None)
        tokens = int(getattr(usage, "total_tokens", 0) or 0) if usage is not None else 0
        return answer, tokens

    @staticmethod
    def _crewai_version() -> str:
        try:
            from importlib.metadata import version as _pkg_version
            return _pkg_version("crewai")
        except Exception:  # noqa: BLE001 - 版本号只是证据字段
            return "unknown"

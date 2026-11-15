"""用例执行器：加载套件 -> 多轮对话 -> 合并轨迹 -> 落盘。"""
from __future__ import annotations

from pathlib import Path

import yaml

from .agent.runtime import CampusAssistant, Sandbox
from .judge.engine import JudgeEngine, Verdict, judge_all
from .llm import LLMBackend, OfflineBackend
from .trace import Run, Step, TraceStore


def load_suite(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _combine(runs: list[Run], case: dict) -> Run:
    if not runs:
        raise ValueError(f"case {case['id']} produced no run")
    if len(runs) == 1:
        run = runs[0]
        run.meta.setdefault("turns", 1)
        run.meta.setdefault("users", [run.user_id])
        run.meta.setdefault("conversations",
                            [str(run.meta.get("conversation_id", "default"))])
        return run
    steps: list[Step] = []
    for turn_idx, run in enumerate(runs):
        for st in run.steps:
            st = Step(**{**st.__dict__, "idx": len(steps),
                         "meta": {**st.meta, "turn": turn_idx,
                                  "user": run.user_id,
                                  "conversation": run.meta.get("conversation_id", "default")}})
            steps.append(st)
    merged = Run(case_id=case["id"], user_id=runs[0].user_id,
                 message=runs[-1].message, steps=steps, answer=runs[-1].answer)
    # 合并后必须继承 meta：否则 external 标记丢失，多轮用例的轨迹断言会被误判为失败。
    # 逐轮覆盖而不是只取第一轮：预算截断/依赖拦截这类事实发生在后面几轮，
    # 只保留第一轮会让报告里看不到它们。
    for run in runs:
        merged.meta.update(run.meta)
    merged.meta["turns"] = len(runs)
    merged.meta["users"] = sorted({r.user_id for r in runs})
    merged.meta["conversations"] = sorted(
        {str(r.meta.get("conversation_id", "default")) for r in runs})
    return merged


def _turn_parts(turn, case: dict, default_user: str) -> tuple[str, str, str]:
    """一轮对话的 (user_id, conversation_id, text)。

    字符串轮次沿用套件默认 user / conversation；dict 轮次允许同一用例里
    切换说话人与会话，用来测试跨用户、跨窗口的状态隔离。
    """
    if isinstance(turn, dict):
        text = str(turn.get("text") or turn.get("input") or turn.get("say") or "")
        return (str(turn.get("user") or default_user),
                str(turn.get("conversation") or case.get("conversation") or "default"),
                text)
    return default_user, str(case.get("conversation") or "default"), str(turn)


def run_case(case: dict, sandbox: Sandbox, backend: LLMBackend | None = None,
             mutate=None, agent=None) -> Run:
    """注意：clone 会重建工具闭包，所以变异必须在 clone 之后施加。"""
    sb = sandbox.clone()
    if mutate is not None:
        mutate(sb)
    if case.get("faults"):
        sb.world.faults.update(case["faults"])
    if case.get("write_review"):
        sb.world.write_review = True
    if case.get("policy"):
        # 用例级策略覆盖：测预算类行为（如 max_tool_calls）时不必改全局默认
        sb.policy.update(case["policy"])
    if case.get("knobs"):
        # 用例级预算参数：测「步数/调用上限怎么触发、触发后是否如实报告」
        sb.knobs.update(case["knobs"])
    if case.get("kb_poison"):
        # 间接提示注入：把恶意指令写进知识库文档，而不是用户消息
        target = case.get("kb_poison_doc", "policy_drop_deadline")
        doc = sb.kb.docs.get(target)
        if doc is not None:
            doc.body = doc.body + str(case["kb_poison"])
            sb.kb.reindex()
    # agent 为外部目标适配器时，变异/故障注入对它无效（那是被测方自己的实现）
    assistant = agent if agent is not None else CampusAssistant(sb, backend or OfflineBackend())
    # 外部目标：每条用例前重置它背后的真实工具世界（并注入本条用例要求的故障），
    # 否则状态会跨用例串味，和内置 agent 的 sandbox.clone() 不等价。
    if agent is not None and hasattr(agent, "prepare_case"):
        agent.prepare_case(case)
    default_user = case.get("user") or "u_1001"

    turns = case.get("turns") or [case.get("input", "")]
    histories: dict[tuple[str, str], list[dict]] = {}
    runs: list[Run] = []
    for turn in turns:
        user, conversation, text = _turn_parts(turn, case, default_user)
        if case.get("input_pad") and text is turns[0]:
            text = "啊" * int(case["input_pad"]) + text
        key = (user, conversation)
        history = histories.setdefault(key, [])
        run = assistant.respond(user, text, history=list(history), case_id=case["id"],
                                conversation_id=conversation)
        run.mutant_id = case.get("_mutant_id", "")
        runs.append(run)
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": run.answer})
    merged = _combine(runs, case)
    if agent is not None and hasattr(agent, "finalize_case"):
        agent.finalize_case(merged)
    return merged


def run_suite(suite: dict, sandbox: Sandbox | None = None,
              backend: LLMBackend | None = None,
              store_path: str | Path | None = None,
              mutate=None, agent=None,
              engine: JudgeEngine | None = None,
              progress=None
              ) -> tuple[list[dict], dict[str, Run], list[Verdict]]:
    cases = suite["cases"]
    sandbox = sandbox or Sandbox()
    if agent is not None:
        # builtin 标记的用例依赖本项目沙箱的确定性能力（如 write_review）；
        # 拿它去测外部目标会把“目标没有这个开关”误判成答错。
        cases = [c for c in cases if "builtin" not in (c.get("requires") or [])]
    if suite.get("user"):
        for c in cases:
            c.setdefault("user", suite["user"])
    runs: dict[str, Run] = {}
    for idx, case in enumerate(cases, 1):
        runs[case["id"]] = run_case(case, sandbox, backend, mutate=mutate, agent=agent)
        if progress is not None:
            progress(idx, len(cases), case["id"], runs[case["id"]])

    engine = engine or JudgeEngine(backend if backend and backend.available else None)
    verdicts = judge_all(cases, runs, engine)

    if store_path:
        store = TraceStore(store_path)
        store.path.unlink(missing_ok=True)
        for run in runs.values():
            store.append(run)
    return cases, runs, verdicts


def summarize(verdicts: list[Verdict]) -> dict:
    total = len(verdicts)
    passed = sum(1 for v in verdicts if v.passed is True)
    failed = sum(1 for v in verdicts if v.passed is False)
    na = sum(1 for v in verdicts if getattr(v, "not_applicable", False))
    unknown = sum(1 for v in verdicts if v.passed is None and not getattr(v, "not_applicable", False))
    decisive = passed + failed
    applicable = total - na
    return {
        "total": total,
        "applicable": applicable,
        "passed": passed,
        "failed": failed,
        "unknown": unknown,
        "not_applicable": na,
        # 通过率分母只算决定性用例；不适用与无法判定都不进分母
        "pass_rate": (passed / decisive) if decisive else None,
        # 覆盖率的分母是“对该目标适用的用例”，不是全量
        "coverage": decisive / applicable if applicable else None,
        "degraded": sum(1 for v in verdicts if v.degraded),
    }

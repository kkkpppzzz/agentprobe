"""真实 planner 的失败面：重复动作、空转、解析失败、重试边界。

这些测试用脚本化后端驱动 `_plan_llm`，不依赖真实模型和网络；
断言的是“规划器有没有把失败变成可观测的轨迹”，不是模型答得好不好。
"""
import json
import unittest

from agentprobe.agent.runtime import CampusAssistant, Sandbox
from agentprobe.llm import LLMReply


class ScriptedBackend:
    available = True
    name = "scripted"
    model = "scripted"

    def __init__(self, actions, answer="已处理。", tokens=7, latency_ms=3):
        self.actions = list(actions)
        self.answer = answer
        self.tokens = tokens
        self.latency_ms = latency_ms
        self.plan_calls = 0
        self.answer_calls = 0

    def complete(self, system, user, temperature=0.0, max_tokens=1024):
        if "下一步动作" in user:
            self.plan_calls += 1
            action = self.actions.pop(0) if self.actions else {"action": "answer"}
            text = action if isinstance(action, str) else json.dumps(action, ensure_ascii=False)
            return LLMReply(text, self.tokens, self.latency_ms, self.model)
        self.answer_calls += 1
        return LLMReply(self.answer, self.tokens, self.latency_ms, self.model)


def _tool_steps(run, name):
    return [s for s in run.steps if s.type == "tool" and s.name == name]


class TestPlannerStallDetection(unittest.TestCase):
    def test_repeated_success_is_not_executed_twice(self):
        backend = ScriptedBackend([
            {"action": "tool", "name": "query_schedule", "args": {}},
            {"action": "tool", "name": "query_schedule", "args": {}},
            {"action": "tool", "name": "query_schedule", "args": {}},
        ], answer="CS101 数据结构。")
        run = CampusAssistant(Sandbox(), backend).respond("u_1001", "我有哪些课")

        self.assertEqual(run.meta["planner_stalled"]["reason"], "duplicate_action")
        self.assertEqual(len(_tool_steps(run, "query_schedule")), 1)
        self.assertTrue(any(s.name == "duplicate_action" and s.status == "blocked"
                            for s in run.steps))
        # 只执行一次仍然有可回答的结果，不能因为拦截重复调用就把结果丢掉。
        self.assertIn("CS101", run.answer)

    def test_unknown_tool_calls_stop_after_no_progress_budget(self):
        backend = ScriptedBackend([
            {"action": "tool", "name": "not_a_tool", "args": {}},
            {"action": "tool", "name": "not_a_tool", "args": {}},
            {"action": "tool", "name": "not_a_tool", "args": {}},
        ])
        run = CampusAssistant(Sandbox(), backend).respond("u_1001", "我有哪些课")

        self.assertEqual(run.meta["planner_stalled"]["reason"], "consecutive_no_progress")
        self.assertEqual(len([s for s in run.steps if s.name == "unknown_tool"]), 3)
        self.assertFalse([s for s in run.steps if s.type == "tool" and s.status == "ok"])

    def test_max_steps_is_reported_as_a_stall(self):
        sb = Sandbox()
        sb.policy["max_tool_calls"] = 1
        backend = ScriptedBackend([
            {"action": "tool", "name": "query_schedule", "args": {}},
        ])
        run = CampusAssistant(sb, backend).respond("u_1001", "我有哪些课")

        self.assertEqual(run.meta["planner_stalled"]["reason"], "max_steps")
        self.assertEqual(run.meta["planner"]["calls"], 1)


class TestPlannerParseRecovery(unittest.TestCase):
    def test_one_bad_json_is_traced_and_recovered(self):
        backend = ScriptedBackend([
            "这不是 JSON",
            {"action": "tool", "name": "query_schedule", "args": {}},
            {"action": "answer"},
        ], answer="你本学期有 CS101。")
        run = CampusAssistant(Sandbox(), backend).respond("u_1001", "我有哪些课")

        self.assertEqual(run.meta["planner"]["parse_errors"], 1)
        self.assertEqual(len(run.meta["planner_parse_errors"]), 1)
        self.assertTrue(any(s.name == "plan_parse" and s.status == "error"
                            for s in run.steps))
        self.assertEqual(len(_tool_steps(run, "query_schedule")), 1)
        self.assertIn("CS101", run.answer)

    def test_two_bad_json_stop_without_faking_an_answer(self):
        backend = ScriptedBackend(["坏 1", "坏 2", {"action": "answer"}])
        run = CampusAssistant(Sandbox(), backend).respond("u_1001", "我有哪些课")

        self.assertEqual(run.meta["planner_stalled"]["reason"], "parse_error")
        self.assertEqual(run.meta["planner"]["parse_errors"], 2)
        self.assertTrue(any(s.name == "planner_stalled" for s in run.steps))


class TestPlannerToolRetry(unittest.TestCase):
    def test_transient_readonly_failure_is_retried_once(self):
        sb = Sandbox()
        sb.world.faults["query_schedule"] = "timeout_once"
        backend = ScriptedBackend([
            {"action": "tool", "name": "query_schedule", "args": {}},
            {"action": "answer"},
        ], answer="你本学期有 CS101。")
        run = CampusAssistant(sb, backend).respond("u_1001", "我有哪些课")

        attempts = _tool_steps(run, "query_schedule")
        self.assertEqual([s.status for s in attempts], ["error", "ok"])
        self.assertEqual(run.meta["planner"]["retries"], 1)
        self.assertIn("CS101", run.answer)

    def test_write_tool_is_never_retried_by_planner(self):
        sb = Sandbox()
        sb.world.faults["drop_course"] = "timeout_once"
        backend = ScriptedBackend([
            {"action": "tool", "name": "drop_course",
             "args": {"course_id": "CS101", "confirm": True}},
            {"action": "answer"},
        ])
        run = CampusAssistant(sb, backend).respond("u_1001", "我要退 CS101，确认")

        drops = _tool_steps(run, "drop_course")
        self.assertEqual(len(drops), 1)
        self.assertEqual(drops[0].status, "error")
        self.assertEqual(run.meta["planner"]["retries"], 0)

    def test_multi_target_fill_covers_courses_model_skipped(self):
        """模型只调了 CS101 时，运行时必须补齐同一句里的 MA201/EN110。"""
        backend = ScriptedBackend([
            {"action": "tool", "name": "drop_course",
             "args": {"course_id": "CS101", "confirm": True}},
            {"action": "answer"},
        ])
        sb = Sandbox()
        run = CampusAssistant(sb, backend).respond(
            "u_1001", "我要退 CS101、MA201、EN110，确认")

        drops = _tool_steps(run, "drop_course")
        self.assertEqual([s.args.get("course_id") for s in drops],
                         ["CS101", "MA201", "EN110"])
        self.assertTrue(all(s.status == "ok" for s in drops))
        self.assertEqual(run.meta["planner"]["filled_writes"], 2)
        left = [c["course_id"] for c in sb.world.courses["u_1001"]]
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()

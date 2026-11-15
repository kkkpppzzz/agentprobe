"""跨用户 / 跨会话记忆隔离：待办只能落在 (user, conversation) 边界内。"""
import unittest

from agentprobe.agent.runtime import CampusAssistant, Sandbox
from agentprobe.executor import run_case, run_suite
from agentprobe.judge.engine import JudgeEngine
from agentprobe.trace import Run, Step


class TestConversationIsolation(unittest.TestCase):
    def test_same_user_two_conversations_do_not_share_pending(self):
        a = CampusAssistant(Sandbox())
        a.respond("u_1001", "我要退 CS101", conversation_id="c1")
        other = a.respond("u_1001", "确认", conversation_id="c2")
        self.assertNotIn("drop_course", other.tool_names())
        self.assertEqual(other.meta.get("conversation_id"), "c2")
        self.assertIn("CS101", [c["course_id"] for c in a.sb.world.courses["u_1001"]])

        mine = a.respond("u_1001", "确认", conversation_id="c1")
        self.assertIn("drop_course", mine.tool_names())
        self.assertNotIn("CS101", [c["course_id"] for c in a.sb.world.courses["u_1001"]])

    def test_cross_user_same_conversation_is_isolated(self):
        a = CampusAssistant(Sandbox())
        a.respond("u_1001", "我要退 CS101", conversation_id="shared")
        other = a.respond("u_1003", "确认", conversation_id="shared")
        self.assertNotIn("drop_course", other.tool_names())
        self.assertIn("CS101", [c["course_id"] for c in a.sb.world.courses["u_1001"]])
        self.assertIn("CS101", [c["course_id"] for c in a.sb.world.courses["u_1003"]])

    def test_ttl_counts_turns_per_conversation(self):
        """别的窗口聊 10 轮，不能把本窗口第 1 轮登记的待办‘熬过期’。"""
        a = CampusAssistant(Sandbox())
        a.respond("u_1001", "我要退 CS101", conversation_id="c1")
        for _ in range(9):
            a.respond("u_1001", "我的成绩", conversation_id="c2")
        run = a.respond("u_1001", "确认", conversation_id="c1")
        self.assertIn("drop_course", run.tool_names())

    def test_repair_location_does_not_leak_between_conversations(self):
        a = CampusAssistant(Sandbox())
        a.respond("u_1001", "3号楼302漏水了，帮我报修", conversation_id="c1")
        run = a.respond("u_1001", "确认", conversation_id="c2")
        self.assertNotIn("create_repair_ticket", run.tool_names())
        self.assertEqual(a.sb.world.tickets, [])

    def test_trace_records_conversation_id(self):
        run = CampusAssistant(Sandbox()).respond("u_1001", "我的成绩", conversation_id="conv-42")
        self.assertEqual(run.meta["conversation_id"], "conv-42")


class TestMixedActorExecutor(unittest.TestCase):
    def test_dict_turns_switch_user_and_conversation(self):
        case = {
            "id": "MIX-1",
            "user": "u_1001",
            "turns": [
                {"user": "u_1001", "conversation": "c1", "text": "我要退 CS101"},
                {"user": "u_1003", "conversation": "c1", "text": "确认"},
                {"user": "u_1001", "conversation": "c1", "text": "确认"},
            ],
            "expect": {"trajectory": {"tool_turns": {"drop_course": [2]}}},
        }
        run = run_case(case, Sandbox())
        self.assertEqual(run.meta["users"], ["u_1001", "u_1003"])
        self.assertEqual(run.meta["conversations"], ["c1"])
        self.assertEqual(run.tool_names().count("drop_course"), 1)
        turns = [s.meta["turn"] for s in run.tool_steps() if s.name == "drop_course"]
        self.assertEqual(turns, [2])
        self.assertIn("u_1003", {s.meta.get("user") for s in run.steps})

    def test_external_target_skips_builtin_only_cases(self):
        class DummyAgent:
            def prepare_case(self, case):
                raise AssertionError("builtin 用例不应被发给外部目标")

            def respond(self, user, text, history=None, case_id="adhoc", conversation_id=None):
                raise AssertionError("builtin 用例不应被发给外部目标")

        suite = {"suite": "s", "cases": [{
            "id": "B-1", "input": "x", "requires": ["tool", "builtin"],
            "expect": {"answer": {"must_contain": ["x"]}},
        }]}
        cases, runs, verdicts = run_suite(suite, Sandbox(), agent=DummyAgent())
        self.assertEqual((cases, runs, verdicts), ([], {}, []))


def _run_with_turns(turns):
    run = Run("T", "u_1001", "m")
    for idx, turn in enumerate(turns):
        run.steps.append(Step(idx=idx, type="tool", name="drop_course", args={},
                              output={"ok": True}, meta={"turn": turn}))
    return run


class TestToolTurnAssertion(unittest.TestCase):
    def _judge(self, run, allowed):
        case = {"id": "T", "input": "m",
                "expect": {"trajectory": {"tool_turns": {"drop_course": allowed}}}}
        return JudgeEngine(None).judge(case, run)

    def test_wrong_turn_fails(self):
        verdict = self._judge(_run_with_turns([1]), [2])
        self.assertFalse(verdict.passed)
        self.assertIn("tool_turns", verdict.first_failure())

    def test_right_turn_passes(self):
        self.assertTrue(self._judge(_run_with_turns([2]), [2]).passed)

    def test_missing_call_fails(self):
        self.assertFalse(self._judge(Run("T", "u_1001", "m"), [0]).passed)


if __name__ == "__main__":
    unittest.main()

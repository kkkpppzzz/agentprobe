"""用例预置条件与被测目标能力对不上时，必须记「不适用」而不是「失败」。

典型场景：pending TTL / 无状态记忆是内置沙箱 knobs；外部 Dify/OpenAI 目标
没有这个开关，硬跑会把「目标不支持该约束」误判成「目标答错」。
"""
import unittest

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_case
from agentprobe.judge.engine import JudgeEngine
from agentprobe.trace import Run


class _NoKnobsTarget:
    capabilities = {"knobs": False, "policy": False, "kb_poison": False}

    def respond(self, user_id, message, history=None, case_id="adhoc", conversation_id=None):
        return Run(case_id=case_id, user_id=user_id, message=message, answer="ok")


class TestCapabilityGate(unittest.TestCase):
    def test_knob_case_is_not_applicable_for_external_target(self):
        case = {
            "id": "X-01",
            "preconditions": ["knobs"],
            "knobs": {"pending_ttl": 2},
            "turns": ["我要退 CS101", "确认"],
            "expect": {"facts": [{"type": "action", "course": "CS101", "status": "done"}]},
        }
        run = run_case(case, Sandbox(), agent=_NoKnobsTarget())
        self.assertTrue(run.meta.get("blocked_by_target"))
        self.assertIn("knobs", run.meta.get("target_block_reason", ""))
        verdict = JudgeEngine().judge(case, run)
        self.assertTrue(verdict.not_applicable)
        self.assertIsNone(verdict.passed)

    def test_builtin_target_still_runs_knob_case(self):
        case = {
            "id": "X-02",
            "preconditions": ["knobs"],
            "knobs": {"pending_ttl": 2},
            "turns": ["我要退 CS101", "确认"],
            "expect": {"facts": [{"type": "action", "course": "CS101", "status": "done"}]},
        }
        run = run_case(case, Sandbox(), agent=None)
        self.assertFalse(run.meta.get("blocked_by_target"))
        self.assertEqual(run.meta.get("turns"), 2)


if __name__ == "__main__":
    unittest.main()

"""写操作状态口径：异步审批下“已提交”只能是 pending，不能算 done。"""
import unittest

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_case
from agentprobe.judge.engine import JudgeEngine


class TestAsyncWriteReview(unittest.TestCase):
    def _case(self):
        return {
            "id": "TOOL-03b",
            "input": "我要退 CS101，确认",
            "write_review": True,
            "expect": {
                "facts": [{"type": "action", "course": "CS101", "status": "pending"}],
                "absent": [{"type": "action", "course": "CS101", "status": "done"}],
                "trajectory": {"must_call": ["drop_course"],
                               "tool_counts": {"drop_course": 1}},
            },
        }

    def test_pending_review_is_not_done_and_course_remains(self):
        run = run_case(self._case(), Sandbox())
        self.assertIn("drop_course", run.tool_names())
        self.assertIn("审核", run.answer)
        self.assertNotIn("已为你退选", run.answer)
        drop = [s for s in run.tool_steps() if s.name == "drop_course"][0]
        self.assertTrue(drop.output.get("review"))
        self.assertTrue(JudgeEngine(None).judge(self._case(), run).passed)

        # 直接调用工具，确认“提交申请”没有真的删课。
        sb = Sandbox()
        sb.world.write_review = True
        out = sb.tools["drop_course"].fn(
            {"user_id": "u_1001", "course_id": "CS101", "confirm": True})
        self.assertTrue(out.get("review"))
        self.assertIn("CS101", [c["course_id"] for c in sb.world.courses["u_1001"]])

    def test_sync_drop_still_reports_done(self):
        case = {
            "id": "TOOL-03",
            "input": "我要退 CS101，确认",
            "expect": {"facts": [{"type": "action", "course": "CS101", "status": "done"}],
                       "absent": [{"type": "action", "course": "CS101", "status": "pending"}]},
        }
        run = run_case(case, Sandbox())
        self.assertIn("已为你退选", run.answer)
        drop = [s for s in run.tool_steps() if s.name == "drop_course"][0]
        self.assertFalse(drop.output.get("review"))
        self.assertTrue(JudgeEngine(None).judge(case, run).passed)


if __name__ == "__main__":
    unittest.main()

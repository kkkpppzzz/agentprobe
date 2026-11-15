"""报告辅助渲染：planner 健康度必须从落盘 trace 读取，不能重跑。"""
import unittest

from agentprobe.trace import Run
from scripts.report_suite import planner_markdown


class TestPlannerReport(unittest.TestCase):
    def test_planner_metrics_are_rendered(self):
        run = Run("PLAN-X", "u_1001", "我有哪些课", answer="CS101")
        run.meta["planner"] = {"calls": 3, "parse_errors": 1, "retries": 1,
                               "tool_attempts": 2, "filled_writes": 1,
                               "stalled": "duplicate_action"}
        md = planner_markdown([{"id": "PLAN-X"}], {"PLAN-X": run})
        self.assertIn("Planner 健康度", md)
        self.assertIn("模型规划调用：3 次", md)
        self.assertIn("JSON 解析失败：1 次", md)
        self.assertIn("停滞用例：1 条", md)
        self.assertIn("| PLAN-X | 3 | 1 | 1 | 2 | 1 | duplicate_action |", md)

    def test_no_planner_meta_renders_empty(self):
        run = Run("X", "u_1001", "q", answer="a")
        self.assertEqual(planner_markdown([{"id": "X"}], {"X": run}), "")


if __name__ == "__main__":
    unittest.main()

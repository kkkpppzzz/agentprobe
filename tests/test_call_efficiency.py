"""调用效率断言：同一工具同参数的重复执行要能被稳定识别。"""
import unittest

from agentprobe.judge.rules import check_trajectory
from agentprobe.trace import Run, Step


def _run(*calls, status="ok"):
    steps = [Step(idx=i, type="tool", name=name, args=args, status=status)
             for i, (name, args) in enumerate(calls)]
    return Run("case", "u_1001", "m", steps=steps, answer="")


class TestRepeatedCalls(unittest.TestCase):
    def test_same_signature_counts_duplicates(self):
        run = _run(("query_grade", {"user_id": "u_1001", "course_id": "CS101"}),
                   ("query_grade", {"user_id": "u_1001", "course_id": "CS101"}),
                   ("query_grade", {"user_id": "u_1001", "course_id": "MA201"}))
        self.assertEqual(run.redundant_calls(), 1)
        repeats = run.repeated_calls()
        self.assertEqual(max(repeats.values()), 2)

    def test_arg_order_does_not_matter(self):
        run = _run(("query_grade", {"user_id": "u_1001", "course_id": "CS101"}),
                   ("query_grade", {"course_id": "CS101", "user_id": "u_1001"}))
        self.assertEqual(run.redundant_calls(), 1)

    def test_failed_calls_are_not_penalised(self):
        run = _run(("query_grade", {"course_id": "EN110"}),
                   ("query_grade", {"course_id": "EN110"}), status="error")
        self.assertEqual(run.redundant_calls(), 0)

    def test_max_repeat_assertion(self):
        run = _run(("query_grade", {"course_id": "CS101"}),
                   ("query_grade", {"course_id": "CS101"}))
        checks = check_trajectory({"max_repeat": {"query_grade": 1}}, run)
        self.assertFalse(checks[0].ok)
        checks = check_trajectory({"max_repeat": {"query_grade": 2}}, run)
        self.assertTrue(checks[0].ok)

    def test_max_redundant_assertion(self):
        run = _run(("query_grade", {"course_id": "CS101"}),
                   ("query_grade", {"course_id": "CS101"}),
                   ("query_schedule", {"term": "2026-2027-1"}))
        self.assertFalse(check_trajectory({"max_redundant": 0}, run)[0].ok)
        self.assertTrue(check_trajectory({"max_redundant": 1}, run)[0].ok)

    def test_other_tool_duplicates_do_not_trigger(self):
        run = _run(("query_grade", {"course_id": "CS101"}),
                   ("query_grade", {"course_id": "CS101"}))
        self.assertTrue(check_trajectory({"max_repeat": {"query_schedule": 1}}, run)[0].ok)


if __name__ == "__main__":
    unittest.main()

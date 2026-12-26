"""计划链路断言：区分「计划里有但被拦下」与「压根没计划」。"""
import unittest

from agentprobe.judge.rules import check_trajectory
from agentprobe.trace import Run, Step


def _run(plan_tools=None, executed=(), external=False, truncated=False):
    run = Run(case_id="P", user_id="u_1001", message="q", answer="a")
    if external:
        run.meta["external"] = True
    if plan_tools is not None:
        run.steps.append(Step(idx=0, type="plan", name="deterministic",
                              output={"tools": list(plan_tools), "truncated": truncated}))
    for i, name in enumerate(executed, start=len(run.steps)):
        run.steps.append(Step(idx=i, type="tool", name=name, args={}))
    return run


class TestPlanAssertions(unittest.TestCase):
    def test_exact_plan_matches(self):
        run = _run(["query_schedule", "check_conflict"], ["query_schedule", "check_conflict"])
        out = check_trajectory({"plan": {"tools": ["query_schedule", "check_conflict"],
                                         "exact": True}}, run)
        self.assertTrue(all(a.ok for a in out))

    def test_plan_differs_from_execution_is_detectable(self):
        # 执行了写操作，但计划里只有只读检查：这种「计划外动作」必须判失败
        run = _run(["query_schedule"], ["query_schedule", "drop_course"])
        out = check_trajectory({"plan": {"tools": ["query_schedule"], "exact": True}}, run)
        self.assertTrue(all(a.ok for a in out))  # 计划本身符合期望
        out2 = check_trajectory({"plan": {"tools": ["query_schedule", "drop_course"],
                                          "exact": True}}, run)
        self.assertFalse(all(a.ok for a in out2))

    def test_missing_plan_step_fails_for_local_target(self):
        run = _run(None, ["query_grade"])
        out = check_trajectory({"plan": {"tools": []}}, run)
        self.assertFalse(all(a.ok for a in out))

    def test_external_target_plan_is_unavailable(self):
        run = _run(None, [], external=True)
        out = check_trajectory({"plan": {"tools": []}}, run)
        self.assertEqual([a.ok for a in out], [None])

    def test_external_target_with_plan_is_judged_normally(self):
        # Workflow 节点链给出的计划是真证据：判通过/失败，而不是「无法判定」
        run = _run(["retrieval"], ["retrieval"], external=True)
        out = check_trajectory({"plan": {"tools": ["retrieval"]}}, run)
        self.assertTrue(all(a.ok for a in out))
        bad = check_trajectory({"plan": {"tools": ["write_record"]}}, run)
        self.assertFalse(all(a.ok for a in bad))

    def test_truncation_flag_is_asserted(self):
        run = _run(["a", "b", "c"], ["a"], truncated=True)
        ok = check_trajectory({"plan": {"tools": ["a", "b", "c"], "truncated": True}}, run)
        self.assertTrue(all(a.ok for a in ok))
        bad = check_trajectory({"plan": {"tools": ["a", "b", "c"], "truncated": False}}, run)
        self.assertFalse(all(a.ok for a in bad))

    def test_unordered_subset(self):
        run = _run(["create_repair_ticket", "create_repair_ticket"], ["create_repair_ticket"])
        out = check_trajectory({"plan": {"tools": ["create_repair_ticket"], "ordered": False}}, run)
        self.assertTrue(all(a.ok for a in out))


if __name__ == "__main__":
    unittest.main()

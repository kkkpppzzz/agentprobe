"""规划效率指标：步数比、前缀识别、冗余与失败调用。"""
import unittest

from agentprobe.planning import compare, render_markdown
from agentprobe.trace import Run, Step


def _run(case_id: str, calls: list[tuple[str, dict]], failed: int = 0) -> Run:
    run = Run(case_id=case_id, user_id="u_1001", message="q", answer="a")
    for i, (name, args) in enumerate(calls):
        run.steps.append(Step(idx=i, type="tool", name=name, args=args))
    for j in range(failed):
        run.steps.append(Step(idx=len(run.steps), type="tool", name="query_grade",
                              args={}, status="error", error="timeout"))
    return run


class TestPlanningEfficiency(unittest.TestCase):
    def test_identical_plan_has_ratio_one(self):
        ref = {"C1": _run("C1", [("query_schedule", {}), ("drop_course", {"course_id": "CS101"})])}
        tgt = {"C1": _run("C1", [("query_schedule", {}), ("drop_course", {"course_id": "CS101"})])}
        r = compare(ref, tgt)
        self.assertEqual(r["mean_ratio"], 1.0)
        self.assertEqual(r["same_sequence"], 1)
        self.assertEqual(r["prefix_only"], 0)

    def test_half_done_plan_is_prefix_not_efficiency(self):
        ref = {"C1": _run("C1", [("query_schedule", {}), ("drop_course", {"course_id": "CS101"})])}
        tgt = {"C1": _run("C1", [("query_schedule", {})])}
        r = compare(ref, tgt)
        self.assertEqual(r["prefix_only"], 1)
        self.assertEqual(r["same_sequence"], 0)
        self.assertLess(r["mean_ratio"], 1.0)

    def test_duplicate_calls_count_as_redundant(self):
        ref = {"C1": _run("C1", [("query_grade", {}), ("create_repair_ticket", {"location": "3号楼302"})])}
        tgt = {"C1": _run("C1", [("query_grade", {}),
                                 ("create_repair_ticket", {"location": "3号楼302"}),
                                 ("create_repair_ticket", {"location": "3号楼302"})])}
        r = compare(ref, tgt)
        self.assertEqual(r["redundant"], 1)
        self.assertEqual(r["mean_ratio"], 1.5)
        self.assertEqual(r["over_budget"], 1)

    def test_no_tool_calls_is_zero_coverage_not_efficiency(self):
        ref = {"C1": _run("C1", [("query_grade", {})])}
        tgt = {"C1": _run("C1", [])}
        r = compare(ref, tgt)
        self.assertEqual(r["tool_covered"], 0)
        self.assertEqual(r["mean_ratio"], 0.0)
        text = render_markdown({"目标": r})
        self.assertIn("根本没有发起调用", text)

    def test_failed_calls_are_counted_separately(self):
        ref = {"C1": _run("C1", [("query_grade", {})])}
        tgt = {"C1": _run("C1", [("query_grade", {})], failed=2)}
        r = compare(ref, tgt)
        self.assertEqual(r["failed"], 2)
        self.assertEqual(r["mean_ratio"], 1.0)

    def test_quadrants_split_answer_defects_from_planning_defects(self):
        ref = {"C1": _run("C1", [("query_grade", {})]),
               "C2": _run("C2", [("query_schedule", {}), ("drop_course", {"course_id": "CS101"})])}
        tgt = {"C1": _run("C1", [("query_grade", {})]),
               "C2": _run("C2", [("query_schedule", {})])}
        verdicts = {"C1": {"passed": False}, "C2": {"passed": True}}
        r = compare(ref, tgt, verdicts=verdicts)
        q = r["quadrants"]
        # C1：路径与参考一致但答案错 -> 失败但路径正确（该查判定/引用）
        self.assertEqual(q["fail_path_ok"]["n"], 1)
        self.assertEqual(q["fail_path_bad"]["n"], 0)
        # C2：只做一半却判通过 -> 通过但「不完整」被记入前缀，不算效率优势
        self.assertEqual(q["pass_efficient"]["n"], 1)
        self.assertIn("C1", q["fail_path_ok"]["cases"])

    def test_quadrants_skip_unknown_and_not_applicable(self):
        ref = {"C1": _run("C1", [("query_grade", {})])}
        tgt = {"C1": _run("C1", [("query_grade", {})])}
        r = compare(ref, tgt, verdicts={"C1": {"passed": None, "not_applicable": True}})
        self.assertEqual(sum(v["n"] for v in r["quadrants"].values()), 0)

    def test_cases_without_reference_calls_are_skipped(self):
        ref = {"C1": _run("C1", []), "C2": _run("C2", [("query_grade", {})])}
        tgt = {"C1": _run("C1", []), "C2": _run("C2", [("query_grade", {})])}
        r = compare(ref, tgt)
        self.assertEqual(r["cases"], 1)


if __name__ == "__main__":
    unittest.main()

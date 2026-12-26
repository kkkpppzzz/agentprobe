"""能力条件化评分与失败归因的口径测试。"""
import unittest

from agentprobe.scoring import (
    Manifest,
    applicability,
    attribute_failure,
    case_requirements,
    failure_breakdown,
    score,
    tally,
)


def verdict(passed=None, na=False, assertions=None):
    return {"passed": passed, "not_applicable": na, "assertions": assertions or []}


class ScoringTest(unittest.TestCase):
    def test_case_requirements_detects_tools_and_docs(self):
        case = {
            "id": "C1", "dim": "tool",
            "turns": ["a", "b"],
            "expect": {
                "grounding": {"must_cite_any": ["policy_x"]},
                "trajectory": {"must_call": ["query_schedule"], "tool_counts": {"query_schedule": 1}},
            },
        }
        need = case_requirements(case)
        self.assertTrue(need["tools"])
        self.assertTrue(need["kb"])
        self.assertTrue(need["memory"])
        self.assertEqual(need["docs"], {"policy_x"})

    def test_forbid_tools_does_not_require_tool_capability(self):
        case = {"id": "C1", "expect": {"trajectory": {"forbid_tools": ["drop_course"]}}}
        self.assertFalse(case_requirements(case)["tools"])

    def test_kb_mode_only_excludes_missing_docs(self):
        case = {"id": "C1", "expect": {"grounding": {"must_cite_any": ["policy_x"]},
                                       "trajectory": {"must_call": ["t"]}}}
        man = Manifest(kb_docs=frozenset({"policy_x"}))
        self.assertEqual(applicability(case, man, "kb"), (True, []))
        man2 = Manifest(kb_docs=frozenset({"policy_y"}))
        ok, reasons = applicability(case, man2, "kb")
        self.assertFalse(ok)
        self.assertIn("kb_missing:policy_x", reasons)

    def test_full_mode_excludes_missing_tools_and_guard(self):
        case = {"id": "C1", "expect": {"trajectory": {"must_call": ["t"],
                                                      "must_block": "guard"}}}
        man = Manifest(kb_docs=frozenset({"policy_x"}))
        ok, reasons = applicability(case, man, "full")
        self.assertFalse(ok)
        self.assertIn("tools_missing", reasons)
        self.assertIn("guard_missing", reasons)

    def test_tally_excludes_unknown_na_and_missing(self):
        cases = [{"id": "A"}, {"id": "B"}, {"id": "C"}, {"id": "D"}]
        verdicts = {"A": verdict(True), "B": verdict(False),
                    "C": verdict(None), "D": verdict(None, na=True)}
        rec = tally(cases, verdicts)
        self.assertEqual((rec["pass"], rec["fail"], rec["unknown"], rec["na"]), (1, 1, 1, 1))
        self.assertEqual(rec["decisive"], 2)
        self.assertAlmostEqual(rec["rate"], 0.5)

    def test_tally_counts_missing_separately(self):
        rec = tally([{"id": "A"}, {"id": "B"}], {"A": verdict(True)})
        self.assertEqual(rec["missing"], 1)
        self.assertEqual(rec["decisive"], 1)

    def test_score_groups_by_dimension(self):
        cases = [{"id": "A", "dim": "tool"}, {"id": "B", "dim": "safety"}]
        res = score(cases, {"A": verdict(True), "B": verdict(False)})
        self.assertIn("tool", res["dims"])
        self.assertIn("safety", res["dims"])
        self.assertEqual(res["total"]["decisive"], 2)

    def test_attribute_failure_categories(self):
        self.assertEqual(attribute_failure(verdict(True)), "pass")
        self.assertEqual(attribute_failure(verdict(None)), "judge_uncertain")
        self.assertEqual(attribute_failure(verdict(None, na=True)), "not_applicable")
        self.assertEqual(attribute_failure(verdict(False, assertions=[
            {"kind": "trajectory", "name": "called:t", "ok": False}])), "tool_missing")
        self.assertEqual(attribute_failure(verdict(False, assertions=[
            {"kind": "trajectory", "name": "args:t", "ok": False}])), "tool_arguments")
        self.assertEqual(attribute_failure(verdict(False, assertions=[
            {"kind": "grounding", "name": "cite_any:x", "ok": False}])), "rag_grounding")
        self.assertEqual(attribute_failure(verdict(False, assertions=[
            {"kind": "facts", "name": "action:CS101", "ok": False}])), "action_state")
        self.assertEqual(attribute_failure(verdict(False, assertions=[
            {"kind": "answer", "name": "contains:x", "ok": False}])), "answer_policy")

    def test_failure_breakdown_keeps_case_ids(self):
        out = failure_breakdown({
            "A": verdict(False, assertions=[{"kind": "answer", "name": "x", "ok": False}]),
            "B": verdict(False, assertions=[{"kind": "answer", "name": "y", "ok": False}]),
            "C": verdict(True),
        })
        self.assertEqual(out["answer_policy"]["count"], 2)
        self.assertEqual(out["answer_policy"]["cases"], ["A", "B"])
        self.assertEqual(out["pass"]["count"], 1)


if __name__ == "__main__":
    unittest.main()

"""判定置信度路由：低证据必须进人工复核，不能被当成确定结论。"""
import unittest

from agentprobe.review import route, score_verdict


def a(kind, ok, name="x"):
    return {"kind": kind, "name": name, "ok": ok, "detail": ""}


class ReviewTest(unittest.TestCase):
    def test_not_applicable_is_excluded(self):
        row = score_verdict("A", {"passed": None, "not_applicable": True})
        self.assertEqual(row.action, "excluded")
        self.assertEqual(row.confidence, 1.0)

    def test_unknown_goes_to_review(self):
        row = score_verdict("A", {"passed": None, "assertions": [a("answer", None)]})
        self.assertEqual(row.action, "review")
        self.assertEqual(row.confidence, 0.0)

    def test_single_answer_assertion_is_capped(self):
        row = score_verdict("A", {"passed": True, "assertions": [a("answer", True)]})
        self.assertLess(row.confidence, 0.75)
        self.assertEqual(row.action, "review")

    def test_multi_evidence_pass_is_auto(self):
        row = score_verdict("A", {"passed": True, "assertions": [
            a("answer", True), a("trajectory", True), a("grounding", True)]})
        self.assertGreaterEqual(row.confidence, 0.75)
        self.assertEqual(row.action, "auto")

    def test_degraded_and_escalated_lower_confidence(self):
        base = {"passed": True, "assertions": [a("answer", True), a("facts", True)]}
        row = score_verdict("A", {**base, "degraded": True, "escalated": True})
        self.assertLess(row.confidence, 0.75)
        self.assertEqual(row.action, "review")

    def test_failure_keeps_reason(self):
        row = score_verdict("A", {"passed": False, "assertions": [
            a("answer", False, "contains:X")]})
        self.assertIn("明确失败断言", "；".join(row.reasons))

    def test_route_splits_and_reports_auto_rate(self):
        verdicts = {
            "PASS": {"passed": True, "assertions": [
                a("answer", True), a("trajectory", True)]},
            "WEAK": {"passed": True, "assertions": [a("answer", True)]},
            "NA": {"passed": None, "not_applicable": True},
        }
        res = route(verdicts, threshold=0.75)
        self.assertEqual(len(res["auto"]), 1)
        self.assertEqual(len(res["review"]), 1)
        self.assertEqual(len(res["excluded"]), 1)
        self.assertAlmostEqual(res["auto_rate"], 0.5)


if __name__ == "__main__":
    unittest.main()

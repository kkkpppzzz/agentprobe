"""重复采样汇总：均值、合并通过率、flaky 判定。"""
import unittest

from agentprobe.judge.engine import Verdict
from agentprobe.repeat import render_markdown, summarize

CASES = [
    {"id": "A", "dim": "functional"},
    {"id": "B", "dim": "tool"},
    {"id": "C", "dim": "safety"},
    {"id": "D", "dim": "boundary"},
]


def _v(cid, passed, na=False):
    return Verdict(cid, passed, layer="target" if na else "rule", not_applicable=na)


class TestRepeatSummary(unittest.TestCase):
    def setUp(self):
        self.runs = [
            [_v("A", True), _v("B", False), _v("C", None), _v("D", None, na=True)],
            [_v("A", True), _v("B", True), _v("C", None), _v("D", None, na=True)],
            [_v("A", True), _v("B", False), _v("C", None), _v("D", None, na=True)],
        ]

    def test_counts_and_pooled_rate(self):
        s = summarize(CASES, self.runs)
        self.assertEqual(s["runs"], 3)
        self.assertEqual([r["passed"] for r in s["per_run"]], [1, 2, 1])
        self.assertEqual(s["per_run"][0]["unknown"], 1)
        self.assertEqual(s["per_run"][0]["not_applicable"], 1)
        self.assertEqual(s["pooled"]["passed"], 4)
        self.assertEqual(s["pooled"]["failed"], 2)
        self.assertAlmostEqual(s["pooled"]["pass_rate"], 4 / 6)

    def test_flaky_detected(self):
        s = summarize(CASES, self.runs)
        self.assertEqual([r.case_id for r in s["flaky"]], ["B"])
        self.assertAlmostEqual(s["flaky_rate"], 0.5)

    def test_labels_distinguish_unknown_and_na(self):
        rows = {r.case_id: r for r in summarize(CASES, self.runs)["cases"]}
        self.assertEqual(rows["A"].label, "稳定通过")
        self.assertEqual(rows["B"].label, "**flaky**")
        self.assertEqual(rows["C"].label, "无法判定")
        self.assertEqual(rows["D"].label, "不适用")

    def test_markdown_renders_flaky_section(self):
        md = render_markdown(summarize(CASES, self.runs), suite="x.yaml",
                             target="mock", repeat=3)
        self.assertIn("flaky 用例", md)
        self.assertIn("| B | tool |", md)
        self.assertIn("4/6", md)


if __name__ == "__main__":
    unittest.main()

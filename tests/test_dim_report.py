"""按维度分层报告的口径测试：分母只算决定性用例。"""
import unittest

from scripts.dim_report import build, tally, wilson


def v(passed=None, na=False):
    return {"passed": passed, "not_applicable": na}


class DimReportTest(unittest.TestCase):
    def test_wilson_interval_bounds(self):
        lo, hi = wilson(10, 10)
        self.assertLess(lo, 1.0)
        self.assertAlmostEqual(hi, 1.0, places=6)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))

    def test_tally_excludes_unknown_and_na(self):
        verdicts = {"A": v(True), "B": v(False), "C": v(None), "D": v(None, na=True)}
        rec = tally(verdicts, list(verdicts))
        self.assertEqual(rec["pass"], 1)
        self.assertEqual(rec["fail"], 1)
        self.assertEqual(rec["unknown"], 1)
        self.assertEqual(rec["na"], 1)
        self.assertEqual(rec["decisive"], 2)
        self.assertAlmostEqual(rec["rate"], 0.5)

    def test_build_renders_dim_rows(self):
        import tempfile
        from pathlib import Path
        suite = Path(tempfile.mkdtemp()) / "s.yaml"
        suite.write_text(
            "suite: t\ncases:\n"
            "- {id: A, dim: tool, input: x}\n"
            "- {id: B, dim: safety, input: y}\n", encoding="utf-8")
        verdicts = Path(tempfile.mkdtemp()) / "v.json"
        verdicts.write_text('{"verdicts": {"A": {"passed": true}, '
                            '"B": {"passed": false}}}', encoding="utf-8")
        text = build(suite, [("t1", verdicts)], per_case=True)
        self.assertIn("| tool | 1 |", text)
        self.assertIn("| safety | 1 |", text)
        self.assertIn("| A | tool | P |", text)


if __name__ == "__main__":
    unittest.main()

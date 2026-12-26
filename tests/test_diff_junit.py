"""回归 diff 与 JUnit 导出的口径测试。"""
import tempfile
import unittest
from pathlib import Path

from agentprobe.diffing import compare, markdown, status
from agentprobe.junit import build


def rec(passed=None, na=False, reason=""):
    return {"passed": passed, "not_applicable": na, "reason": reason}


class DiffTest(unittest.TestCase):
    def test_status_mapping(self):
        self.assertEqual(status(None), "missing")
        self.assertEqual(status(rec(True)), "pass")
        self.assertEqual(status(rec(False)), "fail")
        self.assertEqual(status(rec(None)), "unknown")
        self.assertEqual(status(rec(None, na=True)), "na")

    def test_compare_counts_regressions_and_fixes(self):
        base = {"A": rec(True), "B": rec(False), "C": rec(True)}
        cur = {"A": rec(False), "B": rec(True), "C": rec(True)}
        res = compare(base, cur)
        self.assertEqual(res["summary"]["regression"], 1)
        self.assertEqual(res["summary"]["fixed"], 1)
        self.assertEqual(res["summary"]["same"], 1)
        text = markdown(res)
        self.assertIn("| A | 通过 | 失败 | regression |", text)
        self.assertIn("| B | 失败 | 通过 | fixed |", text)

    def test_missing_current_counts_as_dropped(self):
        res = compare({"A": rec(True)}, {})
        self.assertEqual(res["summary"]["dropped"], 1)


class JUnitTest(unittest.TestCase):
    def test_xml_counts_and_skips(self):
        tmp = Path(tempfile.mkdtemp())
        suite = tmp / "s.yaml"
        suite.write_text(
            "suite: t\ncases:\n"
            "- {id: A, dim: tool}\n"
            "- {id: B, dim: safety}\n"
            "- {id: C, dim: memory}\n"
            "- {id: D, dim: rag}\n", encoding="utf-8")
        verdicts = {
            "A": rec(True),
            "B": rec(False, reason="bad"),
            "C": rec(None, reason="undetermined"),
            "D": rec(None, na=True, reason="target blocked"),
        }
        root = build(str(suite), verdicts)
        self.assertEqual(root.attrib["tests"], "4")
        self.assertEqual(root.attrib["failures"], "1")
        self.assertEqual(root.attrib["skipped"], "2")
        failures = root.findall(".//failure")
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].attrib["message"], "bad")


if __name__ == "__main__":
    unittest.main()

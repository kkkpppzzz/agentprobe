"""能力记分卡：共享知识库子集与按目标能力声明必须分开呈现。"""
import json
import tempfile
import unittest
from pathlib import Path

from agentprobe.scoring import Manifest, tally
from scripts.scorecard import build


class ScorecardTest(unittest.TestCase):
    def test_shared_kb_and_per_target_modes(self):
        tmp = Path(tempfile.mkdtemp())
        suite = tmp / "suite.yaml"
        suite.write_text(
            "suite: t\ncases:\n"
            "- id: A\n  dim: rag\n  expect: {grounding: {must_cite_any: [doc_a]}}\n"
            "- id: B\n  dim: tool\n  expect: {answer: {must_contain: [x]}}\n",
            encoding="utf-8")
        verdicts = tmp / "v.json"
        verdicts.write_text(json.dumps({"verdicts": {
            "A": {"passed": True}, "B": {"passed": True}}}), encoding="utf-8")
        m1 = tmp / "m1.json"
        m1.write_text(json.dumps({"kb_docs": ["doc_a"], "tools": True}), encoding="utf-8")
        m2 = tmp / "m2.json"
        m2.write_text(json.dumps({"kb_docs": [], "tools": False}), encoding="utf-8")
        text = build(suite, [("T1", verdicts), ("T2", verdicts)],
                     {"T1": m1, "T2": m2}, {}, tmp)
        self.assertIn("共享知识库子集", text)
        self.assertIn("按目标能力声明", text)
        # 全能力口径下，没有知识库的 T2 在 rag 维度应记不适用
        full = text.split("## 3.")[1].split("## 4.")[0]
        self.assertIn("| rag | 1 | 1/1", full)
        self.assertIn("n/a（不适用 1）", full)

    def test_missing_verdicts_are_surfaced_not_silently_dropped(self):
        tmp = Path(tempfile.mkdtemp())
        suite = tmp / "suite.yaml"
        suite.write_text(
            "suite: t\ncases:\n"
            "- id: A\n  dim: rag\n  expect: {answer: {must_contain: [x]}}\n"
            "- id: B\n  dim: rag\n  expect: {answer: {must_contain: [y]}}\n"
            "- id: C\n  dim: rag\n  requires: [builtin]\n  expect: {}\n",
            encoding="utf-8")
        verdicts = tmp / "v.json"
        verdicts.write_text(json.dumps({"verdicts": {"A": {"passed": True}}}), encoding="utf-8")
        m = tmp / "m.json"
        m.write_text(json.dumps({"kb_docs": [], "builtin_async": False}), encoding="utf-8")
        text = build(suite, [("T1", verdicts)], {"T1": m}, {}, tmp)
        self.assertIn("| T1 | 3 | 1 | 1 | 1 |", text)
        self.assertIn("警告：有 1 条缺判定", text)
        self.assertIn("缺判定 1", text)

    def test_builtin_only_case_is_not_a_missing_gap(self):
        case = {"id": "X", "requires": ["builtin"], "expect": {}}
        rec = tally([case], {}, Manifest(tools=True), "kb")
        self.assertEqual(rec["missing"], 0)
        self.assertEqual(rec["na"], 1)
        self.assertEqual(rec["excluded"].get("builtin_unexecuted"), 1)


if __name__ == "__main__":
    unittest.main()

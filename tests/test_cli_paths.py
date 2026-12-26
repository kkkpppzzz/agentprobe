"""CLI 落盘路径：不同套件不能共用同一个 trace 文件。"""
import unittest

from agentprobe.cli import _default_jsonl


class DefaultJsonlTest(unittest.TestCase):
    def test_per_suite_name(self):
        a = _default_jsonl("suites/campus_core.yaml")
        b = _default_jsonl("suites/memory_deep.yaml")
        self.assertNotEqual(a, b)
        self.assertEqual(a.name, "runs_campus_core.jsonl")
        self.assertEqual(b.name, "runs_memory_deep.jsonl")


if __name__ == "__main__":
    unittest.main()

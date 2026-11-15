"""失败聚类：签名归一、分簇、根因映射。"""
import unittest

from agentprobe.cluster import (cluster, compare, failure_signatures,
                               render_compare, render_markdown, signature)
from agentprobe.judge.engine import Verdict
from agentprobe.judge.rules import Assertion


def _fail(cid, kind, name):
    return Verdict(cid, False, [Assertion(kind, name, False, "detail")])


class TestCluster(unittest.TestCase):
    def test_signature_strips_instance(self):
        v = _fail("RAG-05", "grounding", "cite_any:policy_attendance")
        self.assertEqual(signature(v), "grounding/cite_any")

    def test_groups_and_causes(self):
        verdicts = [
            _fail("A", "trajectory", "called:query_schedule"),
            _fail("B", "trajectory", "called:drop_course"),
            _fail("C", "grounding", "cite_any:policy_x"),
            Verdict("D", True, []),
            Verdict("E", None, [], not_applicable=True),
        ]
        groups = cluster(verdicts, {"A": "tool", "B": "memory", "C": "rag"})
        self.assertEqual([g.signature for g in groups],
                         ["trajectory/called", "grounding/cite_any"])
        self.assertEqual(groups[0].count, 2)
        self.assertEqual(groups[0].dims, {"tool", "memory"})
        self.assertIn("未调用", groups[0].cause)
        self.assertIn("引用", groups[1].cause)

    def test_compare_marks_fixed_regressed_and_flat(self):
        before = cluster([_fail("A", "trajectory", "called:query_schedule"),
                          _fail("B", "trajectory", "called:drop_course"),
                          _fail("C", "grounding", "cite_any:policy_x")])
        after = cluster([_fail("C", "grounding", "cite_any:policy_x"),
                         _fail("D", "trajectory", "order:check<drop")])
        rows = {r.signature: r for r in compare(before, after)}
        self.assertEqual(rows["trajectory/called"].status, "已修复")
        self.assertEqual(rows["trajectory/order"].status, "新增")
        self.assertEqual(rows["grounding/cite_any"].status, "持平")
        md = render_compare(before, after, "v2", "v3")
        self.assertIn("已从失败转为通过：A, B", md)
        self.assertIn("新增失败：D", md)

    def test_markdown_has_table_and_share(self):
        groups = cluster([_fail("A", "facts", "action(CS101,done)"),
                          _fail("B", "facts", "action(CS999,rejected)")])
        md = render_markdown(groups, 2)
        self.assertIn("| `facts/action` | 2 | 100% |", md)
        self.assertIn("A, B", md)

    def test_multiple_failures_keep_primary_and_co_signatures(self):
        v = Verdict("A", False, [
            Assertion("trajectory", "tool_count:drop_course=1", False, "actual=0"),
            Assertion("facts", "action(CS101,done)", False, "missing"),
            Assertion("grounding", "cite_any:policy_drop_deadline", False, "no cite"),
        ])
        self.assertEqual(failure_signatures(v), [
            "trajectory/tool_count", "facts/action", "grounding/cite_any"])
        self.assertEqual(signature(v), "trajectory/tool_count")
        groups = cluster([v])
        self.assertEqual(groups[0].co_signatures,
                         {"facts/action": 1, "grounding/cite_any": 1})
        md = render_markdown(groups, 1)
        self.assertIn("共现失败", md)
        self.assertIn("`facts/action`", md)


if __name__ == "__main__":
    unittest.main()

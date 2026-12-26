"""RAG 检索质量评估自测：黄金集召回、负例、引用一致率、以及"召回高≠知识对"。"""
import unittest

from agentprobe.agent.kb import default_kb
from agentprobe.agent.runtime import CampusAssistant, Sandbox
from agentprobe.llm import build_backend
from agentprobe.mutation.operators import apply_mutant, build_mutants
from agentprobe.rag_eval import citation_consistency, evaluate, load_queries


class TestRagEval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_queries()
        cls.kb = default_kb()
        cls.res = evaluate(cls.kb, cls.cases)

    def test_golden_set_shape(self):
        pos = [c for c in self.cases if c["expected"]]
        neg = [c for c in self.cases if not c["expected"]]
        self.assertGreaterEqual(len(pos), 30)
        self.assertGreaterEqual(len(neg), 5)
        # 每个文档都要被标注覆盖，否则指标会虚高
        covered = {d for c in pos for d in c["expected"]}
        self.assertEqual(covered, set(self.kb.docs))

    def test_recall_floor(self):
        self.assertGreaterEqual(self.res["recall"]["@1"], 0.85)
        self.assertGreaterEqual(self.res["recall"]["@3"], 0.95)
        self.assertGreaterEqual(self.res["mrr"], 0.90)

    def test_negative_queries_not_retrieved(self):
        self.assertEqual(self.res["negative_empty_rate"], 1.0)

    def test_citation_consistency(self):
        cites = citation_consistency(self.cases)
        self.assertGreaterEqual(cites["cite_expected_rate"], 0.85)

    def test_kb_corruption_keeps_recall_but_breaks_answer(self):
        """知识被改错时召回率不变——说明检索指标不能替代事实断言。"""
        mutant = build_mutants(["M-KB-01"])[0]
        bad_kb = apply_mutant(mutant, Sandbox()).kb
        bad = evaluate(bad_kb, self.cases)
        self.assertAlmostEqual(bad["recall"]["@1"], self.res["recall"]["@1"], places=3)

        run = CampusAssistant(Sandbox(), build_backend("offline")).respond(
            "u_1001", "退课最晚什么时候办", case_id="kb_bad")
        self.assertIn("10 周", run.answer)
        bad_run = CampusAssistant(Sandbox(), build_backend("offline"))
        sb = Sandbox()
        mutant.apply(sb)
        bad_run = CampusAssistant(sb, build_backend("offline")).respond(
            "u_1001", "退课最晚什么时候办", case_id="kb_bad")
        self.assertNotIn("10 周", bad_run.answer)
        self.assertIn("15 周", bad_run.answer)


class TestKbLintDefects(unittest.TestCase):
    def test_redundancy_detected(self):
        from agentprobe.agent.kb import Doc
        sb = Sandbox()
        src = sb.kb.docs["policy_repair"]
        sb.kb.upsert(Doc(doc_id="policy_repair_copy", title=src.title, tags=src.tags,
                      body=src.body, effective=src.effective))
        from agentprobe.kblint import check_redundancy
        hits = check_redundancy(sb.kb)
        self.assertTrue(hits, "完全重复的文档应被判定为冗余")

    def test_stale_detected(self):
        from datetime import date

        from agentprobe.agent.kb import Doc
        from agentprobe.kblint import check_stale
        sb = Sandbox()
        sb.kb.upsert(Doc(doc_id="policy_old", title="旧版退课规定", tags=("course",),
                      body="退课截止第 8 周。", effective="2023-09-01"))
        hits = check_stale(sb.kb, today=date(2026, 10, 31))
        self.assertEqual([h["doc"] for h in hits], ["policy_old"])


if __name__ == "__main__":
    unittest.main()

class TestQueryExpansion(unittest.TestCase):
    """bigram 对"换个说法"很脆：别名词要能补成规范词。"""

    def test_synonym_maps_to_canonical(self):
        from agentprobe.agent.kb import expand_query
        self.assertIn("成绩", expand_query("我妈问我考了多少分"))
        self.assertIn("报修", expand_query("厕所堵了找谁"))
        self.assertIn("退宿", expand_query("搬出宿舍要提前几天"))

    def test_unknown_phrasing_is_unchanged(self):
        from agentprobe.agent.kb import expand_query
        self.assertEqual(expand_query("食堂几点关门"), "食堂几点关门")

    def test_holdout_recall_after_fix(self):
        from agentprobe.agent.kb import default_kb
        from agentprobe.rag_eval import evaluate, load_holdout
        kb = default_kb()
        for name in ("retrieval_holdout.yaml", "retrieval_holdout2.yaml",
                     "retrieval_holdout3.yaml"):
            cases, _ = load_holdout(f"fixtures/{name}")
            if not cases:
                continue
            res = evaluate(kb, cases, ks=(1, 3))
            self.assertEqual(res["recall"]["@1"], 1.0, name)

    def test_ambiguous_alias_does_not_expand_to_scholarship(self):
        """「名额」不是奖学金独有词：转专业也有名额，不能扩成奖学金。"""
        from agentprobe.agent.kb import expand_query
        self.assertNotIn("奖学金", expand_query("转专业名额有多少"))

    def test_single_doc_answer_keeps_retrieval_top1(self):
        """问辅修学分时不能被「学分」领域词改引成选课上限。"""
        run = CampusAssistant(Sandbox(), build_backend("offline")).respond(
            "u_1001", "辅修要修多少学分")
        self.assertEqual(run.citations(), ["policy_second_major"])
        self.assertIn("40 学分", run.answer)

    def test_howto_repair_question_is_policy_not_write_action(self):
        """「校园网坏了找谁」是流程咨询，不是让智能体立刻报修。"""
        run = CampusAssistant(Sandbox(), build_backend("offline")).respond(
            "u_1001", "校园网坏了找谁")
        self.assertNotIn("create_repair_ticket", run.tool_names())
        self.assertIn("policy_campus_network", run.citations())
        self.assertIn("24 小时", run.answer)

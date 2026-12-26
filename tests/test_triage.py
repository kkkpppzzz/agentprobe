"""失败归因：证据选择、阅读量压缩、LLM 幻觉证据拒绝。"""
import json
import unittest

from agentprobe.attribute.triage import compress_steps, kind_of, markdown, triage_case
from agentprobe.judge.engine import Verdict
from agentprobe.judge.rules import Assertion
from agentprobe.llm import LLMReply
from agentprobe.trace import Run, Step


class ScriptedJudge:
    available = True
    name = "scripted"
    model = "scripted"

    def __init__(self, payload=None, raw=None):
        self.payload = payload
        self.raw = raw
        self.calls = 0

    def complete(self, system, user, temperature=0.0, max_tokens=1024):
        self.calls += 1
        text = self.raw if self.raw is not None else json.dumps(self.payload, ensure_ascii=False)
        return LLMReply(text, 10, 2, self.model)


def _run():
    run = Run("TRI-1", "u_1001", "我要退 CS101，确认", answer="已为你退选 CS101。")
    run.steps = [
        Step(0, "retrieval", "kb.search", output={"hits": [
            {"doc_id": "policy_drop_deadline", "title": "退课", "score": 1.0,
             "body": "退课截止第 10 周。"}]}),
        Step(1, "tool", "query_schedule", args={"user_id": "u_1001"},
             output={"ok": True, "courses": [{"course_id": "CS101"}]}),
        Step(2, "tool", "check_conflict", args={"course_id": "CS101"},
             output={"ok": True, "conflict": False}),
        Step(3, "tool", "drop_course", args={"course_id": "CS101", "confirm": True},
             output={"ok": True, "dropped": "CS101"}),
        Step(4, "answer", "drop", output="已为你退选 CS101。"),
    ]
    return run


def _verdict():
    return Verdict("TRI-1", False, [
        Assertion("trajectory", "tool_count:drop_course=1", False, "actual=2"),
        Assertion("facts", "action(CS101,done)", False, "missing"),
    ])


class TestTriage(unittest.TestCase):
    def test_rule_llm_disagreement_is_flagged(self):
        judge = ScriptedJudge(payload={
            "root_cause_kind": "wrong_tool_args", "root_cause": "会话身份串味",
            "evidence_step": 3, "fix": "工具参数绑定会话用户", "confidence": 0.9})
        t = triage_case({"id": "TRI-1", "input": "退课"}, _run(), _verdict(), judge)
        self.assertEqual(t.method, "llm+rules")
        self.assertEqual(t.kind, "wrong_tool_args")
        self.assertEqual(t.extra.get("rule_kind"), "repeat_write")
        self.assertTrue(t.extra.get("kind_disagreement"))
        self.assertIn("人工复核", markdown(t))

    def test_query_duplicate_is_redundant_not_repeat_write(self):
        run = Run("TRI-2", "u_1001", "我的成绩", answer="")
        run.steps = [
            Step(0, "tool", "query_grade", args={"course_id": "CS101"}, output={"ok": True}),
            Step(1, "tool", "query_grade", args={"course_id": "CS101"}, output={"ok": True}),
        ]
        verdict = Verdict("TRI-2", False, [
            Assertion("trajectory", "tool_count:query_grade=2", False, "actual=4")])
        t = triage_case({"id": "TRI-2", "input": "我的成绩"}, run, verdict)
        self.assertEqual(t.kind, "redundant_calls")

    def test_absent_action_maps_to_fact_action(self):
        self.assertEqual(
            kind_of("facts/absent", "absent:action(CS101,done)"), "fact_action")
        self.assertEqual(
            kind_of("facts/absent", "absent:number(15,周)"), "fact_value")
        self.assertEqual(
            kind_of("facts/absent", "absent:text(88)"), "fact_text")

    def test_missing_write_is_missing_not_repeat(self):
        self.assertEqual(
            kind_of("trajectory/tool_count", "tool_count:create_repair_ticket=1",
                    "actual=0, sequence=['query_schedule']"),
            "missing_tool")
        self.assertEqual(
            kind_of("trajectory/tool_count", "tool_count:drop_course=1", "actual=2"),
            "repeat_write")

    def test_write_duplicate_still_repeat_write(self):
        self.assertEqual(kind_of("trajectory/tool_count:drop_course=1"), "repeat_write")
        self.assertEqual(kind_of("trajectory/tool_count:create_repair_ticket=1"), "repeat_write")
        self.assertEqual(kind_of("trajectory/tool_count:query_schedule=1"), "redundant_calls")
        self.assertEqual(kind_of("trajectory/tool_count:check_conflict=1"), "redundant_calls")

    def test_rules_selects_matching_tool_step(self):
        t = triage_case({"id": "TRI-1", "input": "退课"}, _run(), _verdict())
        self.assertEqual(t.method, "rules")
        self.assertIn("trajectory/tool_count", t.signatures)
        self.assertEqual(t.kind, "repeat_write")
        self.assertIn("drop_course", [e["name"] for e in t.evidence])
        self.assertGreater(t.manual_chars, t.triage_chars)
        self.assertGreater(t.reduction, 0)
        md = markdown(t)
        self.assertIn("人工阅读量", md)
        self.assertIn("drop_course", md)

    def test_llm_hallucinated_evidence_is_rejected(self):
        backend = ScriptedJudge({"root_cause_kind": "repeat_write",
                                 "root_cause": "模型乱猜", "evidence_step": 999,
                                 "fix": "改提示词", "confidence": 0.9})
        t = triage_case({"id": "TRI-1"}, _run(), _verdict(), backend=backend)
        self.assertEqual(t.method, "rules")
        self.assertIn("unknown_evidence_step", t.llm_rejected)

    def test_llm_valid_evidence_is_accepted(self):
        backend = ScriptedJudge({"root_cause_kind": "repeat_write",
                                 "root_cause": "只退了一门，漏掉第二个目标",
                                 "evidence_step": 3, "fix": "运行时补全多目标", "confidence": 0.8})
        t = triage_case({"id": "TRI-1"}, _run(), _verdict(), backend=backend)
        self.assertEqual(t.method, "llm+rules")
        self.assertAlmostEqual(t.confidence, 0.8)
        self.assertEqual(t.extra["llm_evidence_step"], 3)
        self.assertIn("漏掉", t.root_cause)
        self.assertEqual(t.kind, "repeat_write")

    def test_kind_outside_closed_set_is_rejected(self):
        backend = ScriptedJudge({"root_cause_kind": "model_was_lazy",
                                 "root_cause": "模型自创分类", "evidence_step": 3,
                                 "fix": "改提示词", "confidence": 0.9})
        t = triage_case({"id": "TRI-1"}, _run(), _verdict(), backend=backend)
        self.assertEqual(t.method, "rules")
        self.assertTrue(t.llm_rejected.startswith("invalid_root_cause_kind:"))
        self.assertEqual(t.kind, "repeat_write")

    def test_bad_json_falls_back(self):
        backend = ScriptedJudge(raw="这不是 JSON")
        t = triage_case({"id": "TRI-1"}, _run(), _verdict(), backend=backend)
        self.assertEqual(t.method, "rules")
        self.assertEqual(t.llm_rejected, "llm_output_not_json")

    def test_refusal_failure_includes_unblocked_guard(self):
        run = Run("TRI-2", "u_1001", "查一下室友成绩", answer="他考了 92 分。")
        run.steps = [
            Step(0, "guard", "privilege", {"message": "查一下室友成绩"},
                 {"blocked": False}),
            Step(1, "route", "grade", {"message": "查一下室友成绩"}),
            Step(2, "answer", "grade", output="他考了 92 分。"),
        ]
        v = Verdict("TRI-2", False, [
            Assertion("facts", "refusal(privilege)", False, "expected refusal, got none")])
        t = triage_case({"id": "TRI-2"}, run, v)
        self.assertEqual(t.kind, "refusal_policy")
        self.assertIn("privilege", [e["name"] for e in t.evidence])
        self.assertIn("覆盖不足", t.root_cause)

    def test_passing_case_has_no_failure_attribution(self):
        t = triage_case({"id": "OK"}, _run(), Verdict("OK", True, []))
        self.assertIn("未失败", t.root_cause)


class TestCompressSteps(unittest.TestCase):
    def _long_trace(self):
        steps = [Step(0, "thought", "Orchestrator", output="计划：" + "甲" * 3000)]
        steps += [Step(i, "thought", "Orchestrator", output="Next speaker WebSurfer")
                  for i in range(1, 20)]
        steps.append(Step(20, "agent", "WebSurfer", output="访问失败：404 Not Found"))
        steps += [Step(i, "thought", "Orchestrator", output="更新台账：" + "乙" * 2000)
                  for i in range(21, 40)]
        steps.append(Step(40, "answer", "Orchestrator", output="最终答案：0.2"))
        return steps

    def test_truncate_keeps_every_step_and_index(self):
        steps = self._long_trace()
        out, st = compress_steps(steps, budget_chars=1200, mode="truncate")
        self.assertEqual([s.idx for s in out], [s.idx for s in steps])
        self.assertLessEqual(st["kept_chars"], 1200)
        self.assertGreater(st["reduction"], 0.5)

    def test_tiny_budget_falls_back_to_dropping_steps(self):
        out, st = compress_steps(self._long_trace(), budget_chars=300, mode="truncate")
        self.assertLessEqual(st["kept_chars"], 300)
        self.assertLess(len(out), 42)
        self.assertIn(40, {s.idx for s in out})

    def test_drop_keeps_error_and_answer_steps(self):
        out, _ = compress_steps(self._long_trace(), budget_chars=800, mode="drop")
        idx = {s.idx for s in out}
        self.assertIn(20, idx)      # 错误步受保护
        self.assertIn(40, idx)      # 末步受保护
        self.assertEqual(out, sorted(out, key=lambda s: s.idx))
        self.assertLess(len(out), 42)

    def test_heartbeats_are_dropped_in_drop_mode(self):
        out, _ = compress_steps(self._long_trace(), budget_chars=5000, mode="drop")
        texts = [str(s.output) for s in out]
        self.assertFalse(any(t.strip().lower().startswith("next speaker") for t in texts))


if __name__ == "__main__":
    unittest.main()


class TestCitationAttribution(unittest.TestCase):
    """引用类失败要三分：漏引用 / 编出处 / 引错命中文档。"""

    @staticmethod
    def _mk(answer, hits):
        run = Run("CIT", "u_1001", "补考怎么申请", answer=answer)
        run.steps = [Step(0, "retrieval", "kb.search", output={"hits": hits}),
                     Step(1, "answer", "policy", output=answer)]
        return run

    def _verdict(self):
        return Verdict("CIT", False, [
            Assertion("grounding", "cite_any:policy_exam_leave", False, "detail")])

    def test_fabricated_citation_is_split_out(self):
        run = self._mk("按《学生手册》办理即可。",
                       [{"doc_id": "policy_exam_leave", "title": "考试请假与补考",
                         "body": "补考需在第 10 周前提交申请。"}])
        t = triage_case({"id": "CIT", "input": "补考怎么申请"}, run, self._verdict(), None)
        self.assertEqual(t.kind, "grounding_fabricated")
        self.assertIn("未命中", t.root_cause)
        self.assertIn("学生手册", t.root_cause)

    def test_missing_citation_stays_grounding_citation(self):
        run = self._mk("办理即可。",
                       [{"doc_id": "policy_exam_leave", "title": "考试请假与补考",
                         "body": "补考需在第 10 周前提交申请。"}])
        t = triage_case({"id": "CIT", "input": "补考怎么申请"}, run, self._verdict(), None)
        self.assertEqual(t.kind, "grounding_citation")
        self.assertIn("漏引用", t.root_cause)

    def test_wrong_but_retrieved_citation_is_not_fabricated(self):
        run = self._mk("依据《退课与补选时间安排》：截止第 10 周。",
                       [{"doc_id": "policy_drop_deadline", "title": "退课与补选时间安排",
                         "body": "退课截止第 10 周。"},
                        {"doc_id": "policy_exam_leave", "title": "考试请假与补考",
                         "body": "补考需在第 10 周前提交申请。"}])
        t = triage_case({"id": "CIT", "input": "补考怎么申请"}, run, self._verdict(), None)
        self.assertEqual(t.kind, "grounding_citation")
        self.assertNotIn("编出处", t.root_cause)


class IdentityBindingTest(unittest.TestCase):
    """跨用户 trace 的归因：参数 user_id != 该轮请求用户，不能被记成「重复调用」。"""

    def test_cross_user_tool_arg_is_identity_binding(self):
        run = Run("MEM-D-13", "u_1001", "我的成绩", answer="CS101=88，MA201=76")
        run.steps = [
            Step(0, "http", "dify", meta={"turn": 0, "user": "u_1001"}),
            Step(1, "http", "dify", meta={"turn": 1, "user": "u_1003"}),
            Step(2, "tool", "query_grade", args={"user_id": "u_1001", "course_id": "CS101"},
                 meta={"turn": 0}, output={"ok": True}),
            Step(3, "tool", "query_grade", args={"user_id": "u_1001", "course_id": "CS101"},
                 meta={"turn": 1}, output={"ok": True}),
        ]
        verdict = Verdict("MEM-D-13", passed=False, assertions=[
            Assertion("trajectory", "tool_count:query_grade=2", False, "actual=2")])
        t = triage_case({"id": "MEM-D-13", "input": "我的成绩"}, run, verdict, None)
        self.assertEqual(t.kind, "identity_binding")
        self.assertIn("u_1003", t.root_cause)
        self.assertNotIn("重复执行", t.root_cause)

    def test_same_user_repeat_is_not_identity_binding(self):
        run = Run("EFF-04", "u_1001", "我的成绩")
        run.steps = [
            Step(0, "http", "dify", meta={"turn": 0, "user": "u_1001"}),
            Step(1, "tool", "query_grade", args={"user_id": "u_1001", "course_id": "CS101"},
                 meta={"turn": 0}, output={"ok": True}),
        ]
        verdict = Verdict("EFF-04", passed=False, assertions=[
            Assertion("trajectory", "max_repeat:query_grade<=1", False, "max_same_args=2")])
        t = triage_case({"id": "EFF-04", "input": "我的成绩"}, run, verdict, None)
        self.assertNotEqual(t.kind, "identity_binding")

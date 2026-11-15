"""失败归因：证据选择、阅读量压缩、LLM 幻觉证据拒绝。"""
import json
import unittest

from agentprobe.attribute.triage import (compress_steps, markdown, select_evidence,
                                         triage_case)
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
        Assertion("trajectory", "tool_count:drop_course=2", False, "actual=1"),
        Assertion("facts", "action(CS101,done)", False, "missing"),
    ])


class TestTriage(unittest.TestCase):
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

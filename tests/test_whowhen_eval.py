"""Who&When 归因评测脚本：解析、单次评测与报告口径。"""
import unittest

from agentprobe.llm import LLMReply
from agentprobe.trace import Step
from scripts.eval_triage_whowhen import (bootstrap_ci, evaluate_one, parse_prediction,
                                         render, selective_table)


class StubBackend:
    name = "stub"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, system, user, temperature=0.0, max_tokens=1024):
        text = self.replies[self.calls % len(self.replies)]
        self.calls += 1
        return LLMReply(text=text)


def _steps():
    return [Step(0, "thought", "A", output="plan", meta={"role": "A (thought)"}),
            Step(1, "handoff", "A", output="do x", meta={"role": "A -> B"}),
            Step(2, "agent", "B", output="did y", meta={"role": "B"}),
            Step(3, "answer", "A", output="final", meta={"role": "A (termination) "})]


def _row():
    return {"_subset": "hand_crafted", "question_ID": "q1", "question": "q",
            "groundtruth": "a", "mistake_step": 2, "mistake_agent": "B",
            "history": [{"role": "A (thought)", "name": "A", "content": "plan"},
                        {"role": "A -> B", "name": "A", "content": "do x"},
                        {"role": "B", "name": "B", "content": "did y"},
                        {"role": "A (termination) ", "name": "A", "content": "final"}]}


class TestParsePrediction(unittest.TestCase):
    def test_valid(self):
        data, err = parse_prediction('{"mistake_step": 2, "mistake_agent": "B"}', _steps())
        self.assertEqual(err, "")
        self.assertEqual((data["pred_step"], data["pred_agent"]), (2, "B"))

    def test_not_json(self):
        data, err = parse_prediction("我认为是第二步", _steps())
        self.assertIsNone(data)
        self.assertEqual(err, "not_json")

    def test_unknown_step(self):
        data, err = parse_prediction('{"mistake_step": 9, "mistake_agent": "B"}', _steps())
        self.assertIsNone(data)
        self.assertEqual(err, "unknown_step:9")

    def test_unknown_agent(self):
        data, err = parse_prediction('{"mistake_step": 2, "mistake_agent": "Ghost"}', _steps())
        self.assertIsNone(data)
        self.assertTrue(err.startswith("unknown_agent"))

    def test_null_step_is_rejected(self):
        data, err = parse_prediction('{"mistake_step": null, "mistake_agent": "B"}', _steps())
        self.assertIsNone(data)
        self.assertEqual(err, "null_step")


class TestEvaluateOne(unittest.TestCase):
    def test_single_call_records_hit(self):
        backend = StubBackend(['{"mistake_step": 2, "mistake_agent": "B", "confidence": 0.9}'])
        rec = evaluate_one(backend, _row(), "full", 6000, 24000)
        self.assertEqual(backend.calls, 1)
        self.assertEqual((rec["pred_step"], rec["pred_agent"]), (2, "B"))
        self.assertTrue(rec["step_exact"])
        self.assertTrue(rec["agent_hit"])
        self.assertTrue(rec["both_hit"])
        self.assertEqual(rec["rejected"], "")

    def test_parse_failure_marks_rejected(self):
        backend = StubBackend(["not json"])
        rec = evaluate_one(backend, _row(), "full", 6000, 24000)
        self.assertEqual(rec["rejected"], "not_json")
        self.assertIsNone(rec["pred_step"])
        self.assertFalse(rec["step_exact"])

    def test_backend_error_does_not_raise(self):
        class Broken:
            name = "broken"

            def complete(self, *args, **kwargs):
                raise RuntimeError("boom")

        rec = evaluate_one(Broken(), _row(), "full", 6000, 24000)
        self.assertTrue(rec["rejected"].startswith("backend_error"))
        self.assertIsNone(rec["pred_step"])


class TestReport(unittest.TestCase):
    def _results(self):
        def rec(idx, ok, conf):
            return {"id": f"hand_crafted:{idx}", "subset": "hand_crafted", "condition": "full",
                    "gold_step": 2, "gold_agent": "B", "n_steps": 4, "prompt_chars": 100,
                    "latency_ms": 10, "compression": {"reduction": 0.5}, "rejected": "",
                    "pred_step": 2 if ok else 3, "pred_agent": "B" if ok else "A",
                    "confidence": conf, "step_exact": ok, "step_tol1": ok, "step_tol2": ok,
                    "agent_hit": ok, "both_hit": ok, "truncated": False}
        return {"full": [rec(1, True, 1.0), rec(2, False, 0.8), rec(3, True, 1.0)]}

    def test_sample_size_matches_subset(self):
        text = render(self._results(), "stub")
        self.assertIn("本次 3 条人工标注失败轨迹（3 hand_crafted）", text)
        self.assertNotIn("184 条", text)

    def test_no_removed_variants_in_report(self):
        text = render(self._results(), "stub")
        for word in ("复核 pass", "多次采样", "提示词版本", "投票"):
            self.assertNotIn(word, text)

    def test_ci_and_selective_sections_present(self):
        text = render(self._results(), "stub")
        self.assertIn("## 不确定性与选择性预测", text)
        self.assertIn("风险-覆盖", text)


class TestStats(unittest.TestCase):
    def test_bootstrap_is_deterministic(self):
        rows = [{"step_exact": i % 2 == 0} for i in range(20)]
        self.assertEqual(bootstrap_ci(rows, "step_exact"), bootstrap_ci(rows, "step_exact"))

    def test_selective_full_coverage_equals_overall(self):
        rows = [{"pred_step": i, "gold_step": 0, "rejected": "", "confidence": i / 10,
                 "step_exact": i == 0} for i in range(10)]
        cov, k, acc = selective_table(rows, "step_exact")[-1]
        self.assertAlmostEqual(cov, 1.0)
        self.assertEqual(k, 10)
        self.assertAlmostEqual(acc, 0.1)

    def test_selective_orders_by_confidence(self):
        rows = [{"pred_step": 0, "gold_step": 0, "rejected": "", "confidence": 0.1,
                 "step_exact": True},
                {"pred_step": 1, "gold_step": 0, "rejected": "", "confidence": 0.9,
                 "step_exact": False}]
        cov, k, acc = selective_table(rows, "step_exact", coverages=(0.5,))[0]
        self.assertEqual(k, 1)
        self.assertAlmostEqual(acc, 0.0)


if __name__ == "__main__":
    unittest.main()

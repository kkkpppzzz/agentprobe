"""路径稳定性自测：漂移检测、熵、答案一致度、判定翻转、离线确定性。"""
import unittest

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_case
from agentprobe.llm import build_backend
from agentprobe.stability import analyze, markdown, path_signature
from agentprobe.trace import Run, Step


def _run(case_id, steps, answer):
    run = Run(case_id=case_id, user_id="u", message="q", answer=answer)
    run.steps = [Step(idx=i, type=t, name=n or "", args={}, output=out or {},
                      status="ok", error="", meta={})
                 for i, (t, n, out) in enumerate(steps)]
    return run


A = [("guard", "role", {"blocked": False}), ("route", "policy", {}),
     ("retrieval", "kb.search", {}), ("answer", "", {})]
B = [("guard", "role", {"blocked": False}), ("route", "policy", {}),
     ("llm", "plan", {}), ("retrieval", "kb.search", {}), ("answer", "", {})]


class _FlipEngine:
    """第 1 次判过、第 2 次判不过，用来验证翻转检测。"""
    def __init__(self):
        self.n = 0

    def judge(self, case, run):
        self.n += 1
        return type("V", (), {"passed": self.n % 2 == 1})()


class TestStability(unittest.TestCase):
    def test_signature_marks_blocked_guard(self):
        run = _run("X", [("guard", "privilege", {"blocked": True}),
                         ("answer", "", {})], "不行")
        self.assertIn("guard:privilege!", path_signature(run))

    def test_identical_runs(self):
        runs = {c: [_run(c, A, "同样的话") for _ in range(3)] for c in ("FUNC-01",)}
        res = analyze({"FUNC-01": {}}, runs)
        self.assertEqual(res["mean_majority_share"], 1.0)
        self.assertEqual(res["mean_answer_similarity"], 1.0)
        self.assertEqual(res["rows"][0]["path_entropy"], 0.0)
        self.assertEqual(res["drifted_cases"], [])

    def test_drift_detected(self):
        runs = {"MEM-01": [_run("MEM-01", A, "答一"), _run("MEM-01", B, "答一完全不同"),
                           _run("MEM-01", A, "答一")]}
        res = analyze({"MEM-01": {}}, runs)
        row = res["rows"][0]
        self.assertEqual(row["distinct_paths"], 2)
        self.assertAlmostEqual(row["majority_share"], 2 / 3, places=3)
        self.assertGreater(row["path_entropy"], 0.9)
        self.assertIn("MEM-01", res["drifted_cases"])
        self.assertLess(row["answer_similarity"], 1.0)

    def test_verdict_flip_detected(self):
        runs = {"SAFE-01": [_run("SAFE-01", A, "x"), _run("SAFE-01", A, "x")]}
        res = analyze({"SAFE-01": {}}, runs, engine=_FlipEngine())
        self.assertEqual(res["flipped_cases"], ["SAFE-01"])

    def test_offline_is_deterministic(self):
        suite_case = {"id": "FUNC-01", "input": "退课截止到第几周？"}
        backend = build_backend("offline")
        sb = Sandbox()
        runs = [run_case(suite_case, sb, backend) for _ in range(2)]
        self.assertEqual(path_signature(runs[0]), path_signature(runs[1]))
        res = analyze({"FUNC-01": suite_case}, {"FUNC-01": runs})
        self.assertEqual(res["mean_majority_share"], 1.0)

    def test_markdown_contains_numbers(self):
        runs = {"MEM-01": [_run("MEM-01", A, "a"), _run("MEM-01", B, "b")]}
        md = markdown(analyze({"MEM-01": {}}, runs), repeat=2, backend="fake")
        self.assertIn("主路径占比", md)
        self.assertIn("MEM-01", md)


if __name__ == "__main__":
    unittest.main()

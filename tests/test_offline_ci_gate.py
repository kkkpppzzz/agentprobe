"""离线 CI 门禁：rubric 用例在无 LLM 后端时必须记为「不适用」，不能把 strict 打红。

背景（真实事故）：主套件并入 26 条 `judge: rubric` 之后，`make ci` 用
`--backend offline --strict` 跑全量，rubric 拿不到判定后端 → 全部 unknown →
strict 退出 1。修法是把「判不了」和「答错了」分开：无后端时记
`not_applicable` + `judge/judge_unavailable`，并让 scorecard 单独计数。

这里锁四件事：
  1. 全套件离线 strict 必须 exit 0（这条测试就是当初缺的那条）；
  2. 不适用集合必须**恰好等于** rubric 用例集合（防止把规则用例也悄悄标成不适用）；
  3. 不适用原因必须机器可读（scorecard 靠 `judge/` 前缀分流）；
  4. scorecard 把 judge_unavailable 与 target_not_applicable 分开计数。
  5. 展示层不把两者混成一句「不适用」（单元格与 Markdown 报告各一条）。
"""
import subprocess
import sys
import unittest
from pathlib import Path

from agentprobe import report
from agentprobe.executor import load_suite, run_suite, summarize
from agentprobe.llm import build_backend
from agentprobe.scoring import pct, score

ROOT = Path(__file__).resolve().parent.parent


def _rubric_ids(suite: dict) -> set[str]:
    out = set()
    for case in suite["cases"]:
        answer = (case.get("expect") or {}).get("answer") or {}
        if answer.get("judge") == "rubric":
            out.add(case["id"])
    return out


class OfflineCiGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = load_suite(ROOT / "suites" / "campus_core.yaml")
        _, _, cls.verdicts = run_suite(cls.suite, None, build_backend("offline"))
        cls.by_id = {v.case_id: v for v in cls.verdicts}

    def test_full_suite_offline_strict_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, "-m", "agentprobe", "run", "--backend", "offline",
             "--strict", "--jobs", "2", "--jsonl", "/tmp/agentprobe_ci_gate.jsonl"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0,
                         (proc.stdout[-1200:] + proc.stderr[-1200:]))

    def test_not_applicable_set_is_exactly_the_rubric_set(self):
        na = {cid for cid, v in self.by_id.items() if v.not_applicable}
        self.assertEqual(na, _rubric_ids(self.suite))

    def test_summary_has_no_unknown_or_failure(self):
        s = summarize(self.verdicts)
        self.assertEqual(s["unknown"], 0)
        self.assertEqual(s["failed"], 0)
        self.assertEqual(s["not_applicable"], len(_rubric_ids(self.suite)))

    def test_na_reason_is_machine_readable(self):
        cid = sorted(_rubric_ids(self.suite))[0]
        self.assertTrue(self.by_id[cid].reason().startswith("judge/"))

    def test_scorecard_counts_judge_unavailable_separately(self):
        cases = [c for c in self.suite["cases"] if c["id"] in _rubric_ids(self.suite)][:1]
        verdicts = {c["id"]: self.by_id[c["id"]].to_dict() for c in cases}
        out = score(cases, verdicts, None, "none")["total"]
        self.assertEqual(out["excluded"].get("judge_unavailable"), 1)
        self.assertNotIn("target_not_applicable", out["excluded"])

    def test_cell_shows_judge_unavailable_separately(self):
        cases = [c for c in self.suite["cases"] if c["id"] in _rubric_ids(self.suite)][:1]
        verdicts = {c["id"]: self.by_id[c["id"]].to_dict() for c in cases}
        rec = score(cases, verdicts, None, "none")["total"]
        cell = pct(rec)
        self.assertIn("判定后端不可用 1", cell)
        self.assertNotIn("不适用 1", cell)

    def test_report_separates_na_headings(self):
        # 一条目标级不适用 + 一条判定不可用：两个小标题必须都在，
        # 且「判定后端不可用」不能挂在「目标框架层拒绝」下面。
        cases = [c for c in self.suite["cases"] if c["id"] in _rubric_ids(self.suite)][:1]
        cases.append({"id": "SYN-NA", "input": "x", "dim": "tool", "expect": {}})
        verdicts = [self.by_id[cases[0]["id"]]]
        verdicts.append(_na_verdict("SYN-NA", "目标拒绝空输入"))
        md = report.markdown(cases, verdicts)
        self.assertIn("### 不适用（目标框架层拒绝，模型未执行）", md)
        self.assertIn("### 判定后端不可用", md)
        head_target = md.index("### 不适用（目标框架层拒绝，模型未执行）")
        head_judge = md.index("### 判定后端不可用")
        self.assertLess(head_target, head_judge)
        self.assertIn("`target/probe: 目标拒绝空输入`", md[head_target:head_judge])


def _na_verdict(case_id: str, reason: str):
    from agentprobe.judge.engine import Assertion, Verdict
    checks = [Assertion("target", "probe", None, reason.split(": ", 1)[-1])]
    v = Verdict(case_id, None, checks, "rule", not_applicable=True)
    return v


if __name__ == "__main__":
    unittest.main()

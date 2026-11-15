"""LLM rubric 与跨模型仲裁：多数票、平票、非法输出。

这条路径在 55 条主套件里没有用例触发；这里用脚本化后端把它锁住，
避免“四层判定”只有代码、没有回归。
"""
import json
import unittest

from agentprobe.judge.engine import JudgeEngine
from agentprobe.llm import LLMReply
from agentprobe.trace import Run


class VoteBackend:
    available = True
    name = "vote"
    model = "vote"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, system, user, temperature=0.0, max_tokens=1024):
        self.calls += 1
        text = self.replies.pop(0) if self.replies else "not json"
        return LLMReply(text, 1, 1, "vote")


def _case(samples=1):
    return {"id": "RUBRIC-1", "input": "请回答",
            "expect": {"answer": {"judge": "rubric",
                                  "rubric": "回答必须明确说明退课截止时间",
                                  "samples": samples}}}


def _run(answer="退课截止到第 10 周。"):
    return Run("RUBRIC-1", "u_1001", "退课截止到第几周？", answer=answer)


def _vote(passed):
    return json.dumps({"pass": passed, "reason": "scripted"}, ensure_ascii=False)


class TestRubricVotes(unittest.TestCase):
    def test_majority_vote_passes(self):
        backend = VoteBackend([_vote(True), _vote(True), _vote(False)])
        v = JudgeEngine(backend).judge(_case(samples=3), _run())
        self.assertIs(v.passed, True)
        self.assertFalse(v.escalated)
        self.assertEqual(v.layer, "llm")

    def test_majority_vote_fails(self):
        backend = VoteBackend([_vote(False), _vote(False), _vote(True)])
        v = JudgeEngine(backend).judge(_case(samples=3), _run())
        self.assertIs(v.passed, False)
        self.assertFalse(v.escalated)

    def test_tie_with_arbiter_escalates(self):
        backend = VoteBackend([_vote(True), _vote(False)])
        arbiter = VoteBackend([_vote(False)])
        v = JudgeEngine(backend, arbiter=arbiter).judge(_case(samples=2), _run())
        self.assertIs(v.passed, False)
        self.assertTrue(v.escalated)

    def test_tie_without_arbiter_is_unknown(self):
        backend = VoteBackend([_vote(True), _vote(False)])
        v = JudgeEngine(backend).judge(_case(samples=2), _run())
        self.assertIsNone(v.passed)
        self.assertTrue(v.escalated)
        self.assertTrue(v.degraded)

    def test_invalid_json_is_unknown_not_false(self):
        backend = VoteBackend(["not json"])
        v = JudgeEngine(backend).judge(_case(samples=1), _run())
        self.assertIsNone(v.passed)
        self.assertTrue(v.degraded)

    def test_invalid_vote_is_skipped_and_valid_votes_still_decide(self):
        backend = VoteBackend(["not json", _vote(True), _vote(True)])
        v = JudgeEngine(backend).judge(_case(samples=3), _run())
        self.assertIs(v.passed, True)
        self.assertFalse(v.escalated)

    def test_missing_pass_field_is_unknown(self):
        backend = VoteBackend([json.dumps({"reason": "没有结论"})])
        v = JudgeEngine(backend).judge(_case(samples=1), _run())
        self.assertIsNone(v.passed)


if __name__ == "__main__":
    unittest.main()

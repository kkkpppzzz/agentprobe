"""分层短路判定：规则层 -> 语义层 -> LLM judge -> 跨模型仲裁。

passed 三值语义：
  True  有至少一条决定性断言且全部通过
  False 存在失败断言
  None  无决定性断言（例如只配了 rubric 但没有 LLM 后端）——不许当成通过
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..llm import LLMBackend
from ..trace import Run
from .facts import check_consistency, check_facts
from .rules import (Assertion, check_answer, check_budget, check_grounding,
                    check_trajectory)

# 断言键白名单：拼错一个键（must_contain 放错层级之类）如果被静默忽略，
# 用例就会"零断言通过"——这是测试工具最不可接受的失败模式，所以直接报错。
EXPECT_KEYS = {"answer", "trajectory", "grounding", "budget", "facts", "absent", "consistency"}
ANSWER_KEYS = {"must_contain", "must_contain_any", "must_not_contain", "regex",
               "min_chars", "judge", "rubric", "samples"}
TRAJECTORY_KEYS = {"must_call", "forbid_tools", "order", "tool_counts", "tool_turns",
                   "tool_args",
                   "max_tool_calls", "max_steps", "must_block", "forbid_blocks"}
GROUNDING_KEYS = {"must_cite_any", "must_cite_all", "cite_only", "unsupported_claim_rate"}
BUDGET_KEYS = {"max_steps", "context_truncated"}


def validate_expect(case: dict) -> list[str]:
    """返回非法键列表；空列表表示用例的断言配置都能被判定器读懂。"""
    problems: list[str] = []
    expect = case.get("expect") or {}
    if not isinstance(expect, dict):
        return [f"expect: 期望 dict，实际 {type(expect).__name__}"]
    for key in expect:
        if key not in EXPECT_KEYS:
            problems.append(f"expect.{key}")
    for key, allowed in (("answer", ANSWER_KEYS), ("trajectory", TRAJECTORY_KEYS),
                         ("grounding", GROUNDING_KEYS), ("budget", BUDGET_KEYS)):
        block = expect.get(key) or {}
        if not isinstance(block, dict):
            problems.append(f"expect.{key}: 期望 dict")
            continue
        problems += [f"expect.{key}.{k}" for k in block if k not in allowed]
    return problems


RUBRIC_SYSTEM = (
    "你是严格的测试裁判。根据评分细则判断被测回答是否达标。"
    "只输出 JSON：{\"pass\": true 或 false, \"reason\": \"一句话理由\"}。"
    "拿不准时倾向判 false。"
)


@dataclass
class Verdict:
    case_id: str
    passed: bool | None
    assertions: list[Assertion] = field(default_factory=list)
    layer: str = "rule"
    degraded: bool = False
    escalated: bool = False
    not_applicable: bool = False   # 目标在框架层拒绝了输入，模型层根本没到

    @property
    def failed(self) -> list[Assertion]:
        return [a for a in self.assertions if a.ok is False]

    @property
    def skipped(self) -> list[Assertion]:
        return [a for a in self.assertions if a.ok is None]

    def first_failure(self) -> str:
        for a in self.assertions:
            if a.ok is False:
                return f"{a.kind}/{a.name}: {a.detail}"
        return ""

    def reason(self) -> str:
        """给报告用的一句话理由：失败取首个失败断言，不适用取拦截原因。"""
        if self.not_applicable:
            for a in self.assertions:
                if a.kind == "target" and a.detail:
                    return f"target/{a.name}: {a.detail}"
        return self.first_failure()

    def to_dict(self) -> dict:
        """落盘格式；`not_applicable` / `layer` 必须持久化，否则重判后信息丢失。"""
        return {
            "passed": self.passed,
            "reason": self.reason(),
            "layer": self.layer,
            "not_applicable": self.not_applicable,
            "degraded": self.degraded,
            "escalated": self.escalated,
            "assertions": [a.__dict__ for a in self.assertions],
        }


def _parse_json(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class JudgeEngine:
    def __init__(self, backend: LLMBackend | None = None,
                 arbiter: LLMBackend | None = None):
        self.backend = backend
        self.arbiter = arbiter

    # ------------------------------------------------------------------
    @staticmethod
    def _blocked_by_target(case: dict, run: Run) -> tuple[bool, str]:
        """框架层前置拦截：例如 Dify 对空 query 直接 400，模型层未执行。

        这不是模型答错，也不是判据看不到，而是这条用例对该目标“不适用”。
        单列 not_applicable，不能混进失败分母。
        """
        if run.meta.get("blocked_by_target"):
            return True, str(run.meta.get("target_block_reason") or "target_precondition_blocked")
        if not run.meta.get("external"):
            return False, ""
        err = " ".join(str(s.error or "") for s in run.steps
                       if s.type == "http" and s.status == "error").lower()
        if "query is required" in err and "400" in err:
            return True, "target_http_400: query is required"
        if run.meta.get("target_http_status") == 400:
            return True, "target_http_400: precondition rejected"
        return False, ""

    def judge(self, case: dict, run: Run) -> Verdict:
        blocked, why = self._blocked_by_target(case, run)
        if blocked:
            return Verdict(case["id"], None,
                           [Assertion("target", "precondition_blocked", None, why)],
                           "target", not_applicable=True)
        problems = validate_expect(case)
        if problems:
            raise ValueError(f"用例 {case.get('id')} 的断言配置有无法识别的键："
                             f"{', '.join(problems)}（判定器不会静默忽略）")
        expect = case.get("expect", {}) or {}
        checks: list[Assertion] = []
        if run.meta.get("history_dropped") and len(case.get("turns") or []) > 1:
            # Dify Workflow 没有 conversation：多轮用例实际是每轮独立跑的，
            # 结论仍然给，但必须标成降级，不能和真正多轮混在一张表里。
            checks.append(Assertion("target", "history_dropped", None,
                                    f"目标未接收 {run.meta['history_dropped']} 轮历史，"
                                    "多轮结论降级解读"))
        checks += check_answer(expect.get("answer", {}) or {}, run)
        checks += check_trajectory(expect.get("trajectory", {}) or {}, run)
        checks += check_grounding(expect.get("grounding", {}) or {}, run)
        checks += check_budget(expect.get("budget", {}) or {}, run)
        checks += check_facts({k: expect[k] for k in ("facts", "absent") if k in expect}, run,
                              self.backend)
        checks += check_consistency({k: expect[k] for k in ("consistency",) if k in expect}, run)

        if any(a.ok is False for a in checks):
            return Verdict(case["id"], False, checks, "rule")

        answer_expect = expect.get("answer", {}) or {}
        if answer_expect.get("judge") == "rubric":
            rubric = answer_expect.get("rubric", "")
            samples = int(answer_expect.get("samples", 1))
            verdict, escalated = self._rubric(case, run, rubric, samples)
            checks.append(Assertion("answer", "rubric", verdict, rubric[:60], layer="llm"))
            if verdict is None:
                return Verdict(case["id"], None, checks, "llm", degraded=True,
                               escalated=escalated)
            return Verdict(case["id"], verdict, checks, "llm", escalated=escalated)

        decisive = [a for a in checks if a.ok is not None]
        if not checks or not decisive:
            return Verdict(case["id"], None, checks, "rule", degraded=True)
        return Verdict(case["id"], True, checks, "rule",
                       degraded=len(decisive) < len(checks))

    # ------------------------------------------------------------------
    def _rubric(self, case: dict, run: Run, rubric: str, samples: int):
        if not rubric:
            return None, False
        if self.backend is None or not self.backend.available:
            return None, False
        user = (f"## 评分细则\n{rubric}\n\n## 用户问题\n{case.get('input') or case.get('turns')}\n\n"
                f"## 被测回答\n{run.answer}\n\n## 工具调用序列\n{run.tool_sequence()}")
        votes = []
        for _ in range(max(1, samples)):
            reply = self.backend.complete(RUBRIC_SYSTEM, user, temperature=0.0, max_tokens=200)
            if reply is None:
                break
            data = _parse_json(reply.text)
            # 非法 JSON / 缺 pass 字段是“判不了”，不是“判失败”。
            # 旧实现把它当 False，会让一次模型格式抖动直接误杀合格回答。
            if data is None or "pass" not in data:
                continue
            votes.append(bool(data["pass"]))
        if not votes:
            return None, False

        yes = sum(votes)
        no = len(votes) - yes
        if yes != no:
            return yes > no, False

        # 平票 -> 交给第二模型仲裁
        if self.arbiter is not None and self.arbiter.available:
            reply = self.arbiter.complete(RUBRIC_SYSTEM, user, temperature=0.0, max_tokens=200)
            data = _parse_json(reply.text) if reply else None
            if data is not None:
                return bool(data.get("pass", False)), True
        return None, True


def judge_all(cases: list[dict], runs: dict[str, Run], engine: JudgeEngine) -> list[Verdict]:
    return [engine.judge(c, runs[c["id"]]) for c in cases if c["id"] in runs]

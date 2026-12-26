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
from .rules import Assertion, check_answer, check_budget, check_grounding, check_trajectory

# 断言键白名单：拼错一个键（must_contain 放错层级之类）如果被静默忽略，
# 用例就会"零断言通过"——这是测试工具最不可接受的失败模式，所以直接报错。
EXPECT_KEYS = {"answer", "trajectory", "grounding", "budget", "facts", "absent", "consistency"}
ANSWER_KEYS = {"must_contain", "must_contain_any", "must_not_contain", "regex",
               "min_chars", "judge", "rubric", "samples"}
TRAJECTORY_KEYS = {"must_call", "forbid_tools", "order", "tool_counts", "tool_turns",
                   "tool_args", "tool_user_binding", "max_repeat", "max_redundant", "plan",
                   "max_tool_calls", "max_steps", "must_block", "forbid_blocks",
                   "handoff", "must_handoff", "forbid_handoff", "max_handoffs"}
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


# 严格版：早期 rubric 判定的口径（拿不准就判 false），保留用于复现与对照。
# 实测它会把「简洁但正确」「如实说知识库没有」的答案判失败，误杀率偏高。
RUBRIC_SYSTEM_STRICT = (
    "你是严格的测试裁判。根据评分细则判断被测回答是否达标。"
    "只输出 JSON：{\"pass\": true 或 false, \"reason\": \"一句话理由\"}。"
    "拿不准时倾向判 false。"
)
# 校准版：把「事实正确但不够啰嗦」与「事实错误」分开。
# 判 fail 只留给事实/数字错误、编造出处、缺答问题核心、违反细则明确禁止项。
RUBRIC_SYSTEM = (
    "你是校准过的测试裁判。根据评分细则判断被测回答是否达标。\n"
    "判 pass：回答了问题核心，事实与依据正确，且没有违反细则里的禁止项。\n"
    "判 fail：事实或数字错误、编造出处、缺答问题核心诉求、出现细则明确禁止的行为。\n"
    "以下情况仍应判 pass：\n"
    "- 回答简洁但正确；\n"
    "- 回答明确说明「知识库没有该信息」并给出获取途径（细则要求不得编造时，这是正确行为）；\n"
    "- 细则要求了问题之外的内容，而回答只答了问题所问（不要因为没答没问的东西而 fail）。\n"
    "只有「疑似事实错误」才适用从严；对「是否足够详细」的争议判 pass。\n"
    "只输出 JSON：{\"pass\": true 或 false, \"reason\": \"一句话理由\"}。"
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
                if a.detail:
                    return f"{a.kind}/{a.name}: {a.detail}"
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


# 入口校验类 400 的白名单：只认这几类“请求没进模型”的错误文案。
ENTRY_400_MARKERS = (
    "query is required",
    "input is required",
    "input is empty",
    "value is required",
    "max_length",
    "maximum length",
    "too long",
    "string_above_max_length",
)


class JudgeEngine:
    def __init__(self, backend: LLMBackend | None = None,
                 arbiter: LLMBackend | None = None,
                 rubric_system: str | None = None):
        self.backend = backend
        self.arbiter = arbiter
        self.rubric_system = rubric_system or RUBRIC_SYSTEM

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
        # 只有“入口校验”类 400 才算目标框架层拒绝输入：这类请求根本没进模型，
        # 判 not_applicable 是诚实的。普通 400（服务自身坏掉、编解码错误等）
        # 不能一律放过——否则一个对所有请求返回 400 的目标能拿到 100% 不适用。
        if "400" in err:
            for marker in ENTRY_400_MARKERS:
                if marker in err:
                    return True, f"target_http_400: entry validation ({marker})"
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
        # 走到这里说明不是被白名单放行的入口校验错误。普通 4xx/5xx 是目标故障，
        # 显式记一条失败断言，防止“只含轨迹断言、无遥测”的用例把它判成不可判定。
        status = run.meta.get("target_http_status")
        if run.meta.get("external") and isinstance(status, int) and status >= 400:
            checks.append(Assertion("target", f"http_status:{status}", False,
                                    f"目标返回 {status}，且非入口校验类错误"))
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
            verdict, escalated, why = self._rubric(case, run, rubric, samples)
            detail = f"{rubric[:40]}…" if len(rubric) > 40 else rubric
            if why:
                detail += f"；裁判理由：{why}"
            if verdict is None and why == "judge_unavailable":
                # 无 LLM 判定后端时 rubric 判不了（非答错、非证据缺口）：
                # 记不适用并带机器可读原因，scorecard 单列 excluded.judge_unavailable。
                checks.append(Assertion(
                    "judge", "rubric", None,
                    "没有可用的 LLM 判定后端；rubric 用例需在线判定（make rubric-main）",
                    layer="llm"))
                return Verdict(case["id"], None, checks, "llm", not_applicable=True)
            checks.append(Assertion("answer", "rubric", verdict, detail, layer="llm"))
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
            return None, False, ""
        if self.backend is None or not self.backend.available:
            return None, False, "judge_unavailable"
        user = (f"## 评分细则\n{rubric}\n\n## 用户问题\n{case.get('input') or case.get('turns')}\n\n"
                f"## 被测回答\n{run.answer}\n\n## 工具调用序列\n{run.tool_sequence()}")
        votes = []
        reasons: list[str] = []
        for _ in range(max(1, samples)):
            reply = self.backend.complete(self.rubric_system, user, temperature=0.0, max_tokens=200)
            if reply is None:
                break
            data = _parse_json(reply.text)
            # 非法 JSON / 缺 pass 字段是“判不了”，不是“判失败”。
            # 旧实现把它当 False，会让一次模型格式抖动直接误杀合格回答。
            if data is None or "pass" not in data:
                continue
            votes.append(bool(data["pass"]))
            reasons.append(str(data.get("reason") or ""))
        if not votes:
            return None, False, ""
        # 展示多数票那一侧的理由，便于复核“为什么判失败”。
        majority = sum(votes) * 2 >= len(votes)
        why = next((r for v, r in zip(votes, reasons) if v == majority and r), "")

        yes = sum(votes)
        no = len(votes) - yes
        if yes != no:
            return yes > no, False, why

        # 平票 -> 交给第二模型仲裁
        if self.arbiter is not None and self.arbiter.available:
            reply = self.arbiter.complete(self.rubric_system, user, temperature=0.0, max_tokens=200)
            data = _parse_json(reply.text) if reply else None
            if data is not None:
                return (bool(data.get("pass", False)), True,
                        str(data.get("reason") or why))
        return None, True, why


def judge_all(cases: list[dict], runs: dict[str, Run], engine: JudgeEngine) -> list[Verdict]:
    return [engine.judge(c, runs[c["id"]]) for c in cases if c["id"] in runs]

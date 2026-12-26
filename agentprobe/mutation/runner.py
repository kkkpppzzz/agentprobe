"""变异测试执行：定向执行 + 首次杀死即停 + MSR 计算。

成本控制的关键（朴素全交叉会跑 22 x 30 = 660 次）：
  1) 定向：只跑 tag 与算子匹配的用例；
  2) early exit：被任一用例杀死后不再跑剩余用例；
  3) 回放：判定器不重复调模型。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..agent.runtime import Sandbox
from ..executor import run_case
from ..judge.engine import JudgeEngine
from ..llm import LLMBackend
from .operators import Mutant, apply_mutant  # noqa: F401


@dataclass
class MutantResult:
    mutant_id: str
    family: str
    operator: str
    description: str
    status: str = "survived"     # killed | survived | no_target | error
    killed_by: str = ""
    runs: int = 0
    detail: str = ""
    targeted: int = 0
    flaky_kills: list[str] = field(default_factory=list)


@dataclass
class MutationReport:
    results: list[MutantResult] = field(default_factory=list)
    equivalent: set[str] = field(default_factory=set)
    equivalent_notes: dict = field(default_factory=dict)
    baseline_ok: bool = True

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def killed(self) -> int:
        return sum(1 for r in self.results if r.status == "killed")

    @property
    def live(self) -> list[MutantResult]:
        return [r for r in self.results if r.status != "no_target"]

    def msr(self, exclude_equivalent: bool = True) -> float | None:
        pool = [r for r in self.live
                if not (exclude_equivalent and r.mutant_id in self.equivalent)]
        if not pool:
            return None
        return sum(1 for r in pool if r.status == "killed") / len(pool)

    def by_family(self) -> dict[str, dict]:
        """分族 MSR 与总 MSR 同口径：登记等价的变异体不进分母。"""
        out: dict[str, dict] = {}
        for r in self.live:
            if r.mutant_id in self.equivalent:
                continue
            row = out.setdefault(r.family, {"total": 0, "killed": 0})
            row["total"] += 1
            row["killed"] += r.status == "killed"
        for row in out.values():
            row["msr"] = row["killed"] / row["total"] if row["total"] else None
        return out

    def survivors(self) -> list[MutantResult]:
        return [r for r in self.live if r.status == "survived"]


SuiteLike = dict | list


def _as_cases(suite: SuiteLike) -> list[dict]:
    """允许一次传多个套件：变异体的目标用例可以分散在不同风险面。"""
    if isinstance(suite, list):
        return [c for s in suite for c in s.get("cases", [])]
    return list(suite.get("cases", []))


def targeted_cases(suite: SuiteLike, mutant: Mutant) -> list[dict]:
    tags = set(mutant.tags)
    hits = [c for c in _as_cases(suite) if set(c.get("tags", [])) & tags]
    if mutant.canary:
        canary = set(mutant.canary)
        hits = sorted(hits, key=lambda c: c["id"] not in canary)
    return hits


def run_mutation(suite: SuiteLike, mutant: Mutant, sandbox: Sandbox,
                 backend: LLMBackend | None = None,
                 early_exit: bool = True,
                 confirm_kills: bool = True) -> MutantResult:
    cases = targeted_cases(suite, mutant)
    result = MutantResult(mutant.id, mutant.family, mutant.operator,
                          mutant.description, targeted=len(cases))
    if not cases:
        result.status = "no_target"
        return result

    # 先跑确定性 oracle：知识库冲突、工具契约漂移这类缺陷具有确定判定面，
    # 不该因为模型这一次的采样恰好没复述出来就记“幸存”。
    if mutant.oracle is not None:
        probe = sandbox.clone()
        try:
            mutant.apply(probe)
            detected, why = mutant.oracle(probe)
        except Exception as exc:  # noqa: BLE001
            detected, why = False, f"oracle_error: {type(exc).__name__}: {exc}"
        if detected:
            result.status = "killed"
            result.killed_by = f"oracle:{mutant.operator}"
            result.detail = why
            return result

    engine = JudgeEngine(backend if backend and backend.available else None)
    try:
        for case in cases:
            run = run_case(case, sandbox, backend, mutate=mutant.apply)
            verdict = engine.judge(case, run)
            result.runs += 1
            if verdict.passed is False:
                # 击杀必须可归因：同一用例在**未变异**的沙箱上重跑一次。
                # 若基线同样失败，说明这条用例本来就抓不住（被测方自身缺陷或采样波动），
                # 不能算作用例发现了这个变异体。
                if confirm_kills:
                    base_run = run_case(case, sandbox, backend)
                    base_verdict = engine.judge(case, base_run)
                    result.runs += 1
                    if base_verdict.passed is False:
                        result.flaky_kills.append(case["id"])
                        continue
                result.status = "killed"
                result.killed_by = case["id"]
                result.detail = verdict.first_failure()
                if early_exit:
                    return result
        if result.status != "killed":
            result.status = "survived"
            result.detail = "全部定向用例均通过，缺陷未被发现"
            if result.flaky_kills:
                result.detail += (f"（另有 {len(result.flaky_kills)} 次击杀在未变异基线上同样失败，"
                                  f"按「不可归因」不计：{'/'.join(result.flaky_kills)}）")
    except Exception as exc:  # noqa: BLE001
        result.status = "error"
        result.detail = f"{type(exc).__name__}: {exc}"
    return result


def run_mutation_suite(suite: SuiteLike, mutants: list[Mutant], sandbox: Sandbox,
                       backend: LLMBackend | None = None,
                       equivalent: set[str] | None = None,
                       early_exit: bool = True,
                       equivalent_notes: dict | None = None,
                       confirm_kills: bool = True) -> MutationReport:
    report = MutationReport(equivalent=equivalent or set(),
                            equivalent_notes=equivalent_notes or {})
    for mutant in mutants:
        report.results.append(run_mutation(suite, mutant, sandbox, backend, early_exit,
                                           confirm_kills=confirm_kills))
    return report

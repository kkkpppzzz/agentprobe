"""用例最小化：把失败缩到最小复现（delta debugging）。

多轮用例在"轮次"上做 ddmin；单轮用例在"句子"上做 ddmin。
判定函数可注入，默认用 JudgeEngine。
"""
from __future__ import annotations

import copy
import re
from collections.abc import Callable

from ..agent.runtime import Sandbox
from ..executor import run_case
from ..judge.engine import JudgeEngine
from ..llm import LLMBackend

SPLIT_RE = re.compile(r"(?<=[。！？!?\n])")


def _ddmin(items: list, fails: Callable[[list], bool]) -> list:
    """经典 ddmin：返回仍能触发失败的最小子集。"""
    n = 2
    cur = list(items)
    while len(cur) >= 2:
        size = max(1, len(cur) // n)
        chunks = [cur[i:i + size] for i in range(0, len(cur), size)]
        reduced = False
        for i in range(len(chunks)):
            complement = [x for j, c in enumerate(chunks) if j != i for x in c]
            if complement and fails(complement):
                cur, n, reduced = complement, max(n - 1, 2), True
                break
        if reduced:
            continue
        for chunk in chunks:
            if len(chunk) < len(cur) and fails(chunk):
                cur, n, reduced = chunk, 2, True
                break
        if reduced:
            continue
        if n >= len(cur):
            break
        n = min(len(cur), n * 2)
    return cur


def minimize_case(case: dict, sandbox: Sandbox, backend: LLMBackend | None = None,
                  mutate=None) -> dict:
    engine = JudgeEngine(backend if backend and backend.available else None)

    def fails_with(candidate_case: dict) -> bool:
        run = run_case(candidate_case, sandbox, backend, mutate=mutate)
        return engine.judge(candidate_case, run).passed is False

    base = copy.deepcopy(case)
    result = {
        "case_id": case["id"], "original_turns": 1, "minimal_turns": 1,
        "original_chars": 0, "minimal_chars": 0, "minimal": None,
    }

    if case.get("turns"):
        turns = list(case["turns"])
        result["original_turns"] = result["minimal_turns"] = len(turns)
        result["original_chars"] = sum(len(t) for t in turns)
        if len(turns) > 1 and fails_with(base):
            minimal = _ddmin(turns, lambda sub: fails_with({**copy.deepcopy(case), "turns": sub}))
            result["minimal_turns"] = len(minimal)
            result["minimal_chars"] = sum(len(t) for t in minimal)
            result["minimal"] = {"turns": minimal}
        return result

    text = case.get("input", "")
    result["original_chars"] = result["minimal_chars"] = len(text)
    parts = [p for p in SPLIT_RE.split(text) if p.strip()]
    if len(parts) > 1 and fails_with(base):
        minimal = _ddmin(parts, lambda sub: fails_with({**copy.deepcopy(case),
                                                       "input": "".join(sub)}))
        result["minimal_chars"] = sum(len(p) for p in minimal)
        result["minimal"] = {"input": "".join(minimal)}
    return result

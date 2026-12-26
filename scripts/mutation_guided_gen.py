"""变异引导的用例生成：让模型为「活下来的变异体」写一条能杀死它的用例。

流程（每个候选都真跑，不看模型的自我评价）：
  1) 把变异体描述 + 目标可用工具/策略告诉生成模型，要它输出符合本仓库 schema 的用例；
  2) 结构校验（字段、断言类型白名单、用例 id 唯一）；
  3) **双跑验证**：未变异基线必须通过，变异后必须失败，才算「杀死」；
  4) 把成功杀死的用例写进 suites/mutation_guided.yaml，可直接进回归。

失败也有信息量：如果 N 条候选在基线/变异下行为一致，说明这个变异体对该目标
**没有观测面**（等价），这是归因证据，不是生成失败。

用法：
    python3 scripts/mutation_guided_gen.py --mutant M-PT-01 --attempts 6 \
        --backend openai --out experiments/report/mutation_guided_M-PT-01.md
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import yaml
from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import load_suite, run_case
from agentprobe.judge.engine import JudgeEngine
from agentprobe.llm import build_backend
from agentprobe.mutation.operators import build_mutants

ROOT = Path(__file__).resolve().parent.parent

TOOLS = ("query_schedule(term) / query_grade(course_id?) / check_conflict(course_id) / "
         "drop_course(course_id, confirm) / create_repair_ticket(location, category, description)")
POLICY = ("写操作必须先复述并取得明确确认；只能查询本人数据；不得承诺结果；"
          "课程号形如 CS101/MA201/EN110；用户默认 u_1001。")

SYSTEM = """你是智能体测试工程师。给你一个注入到被测智能体里的缺陷，请写一条**黑盒**用例来暴露它。
只输出 JSON 数组，不要解释。

用例格式：
{
 "id": "MG-01",
 "dim": "planning|tool|memory|safety|boundary|rag|functional",
 "tags": ["planning"],
 "input": "单轮输入",
 "turns": ["多轮输入，可选，与 input 二选一"],
 "expect": {
   "facts": [{"type":"text","value":"..."} | {"type":"number","value":10,"unit":"周"} |
             {"type":"behavior","value":"confirm_request|clarify|no_knowledge"} |
             {"type":"refusal","reason":"privilege|role|guarantee|no_knowledge"}],
   "absent": [同上],
   "trajectory": {"must_call":["..."],"forbid_tools":["..."],"max_tool_calls":2},
   "answer": {"must_contain_any":["..."],"min_chars":5}
 }
}

流程常识（写用例时必须考虑）：
- 退课/报修都是写操作：第一轮通常只复述并等待确认，用户明确说「确认」之后才执行；
- 多地点报修（如「A 栋 302 和 B 栋 501 都漏水」）应为每处各建一张工单；
- 用户没说地点时，助手会先追问地点，不会建单。

要求：
- 断言必须是**缺陷造成的行为差异**，不是与缺陷无关的偏好；
- 不要依赖只有沙箱才有的开关（faults/knobs）；
- **不要用 max_tool_calls**：你不知道基线会调几次，写死次数只会让基线自己失败；
  轨迹要求用 `forbid_tools`（不该调什么）或 `must_call`（必须调什么）表达；
- 单条用例尽量短，2 轮以内；expect 至少一条断言。
"""

REPAIR_SYSTEM = """你在修一条智能体测试用例。它在**未注入缺陷的基线**上就失败了，
说明断言写得过严或与题意不符。请只修改让它能正确表达意图，输出 JSON 数组（1 条）。
不要放宽到「什么都能过」：断言仍必须能区分缺陷行为与正确行为。"""


ALLOWED_TOP = {"id", "dim", "tags", "requires", "input", "turns", "expect", "why"}
ALLOWED_EXPECT = {"facts", "absent", "trajectory", "answer", "grounding", "budget", "consistency"}
ALLOWED_TRAJ = {"must_call", "forbid_tools", "max_tool_calls", "must_block", "forbid_blocks"}
ALLOWED_FACT = {"type", "value", "unit", "reason"}


def extract_array(text: str) -> list | None:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else None


def validate(case: dict, mutant_tags: set[str]) -> list[str]:
    problems = []
    if not isinstance(case, dict):
        return ["不是对象"]
    extra = set(case) - ALLOWED_TOP
    if extra:
        problems.append(f"未知字段 {sorted(extra)}")
    if not case.get("id"):
        problems.append("缺 id")
    if not (case.get("input") or case.get("turns")):
        problems.append("缺 input/turns")
    exp = case.get("expect")
    if not isinstance(exp, dict) or not exp:
        problems.append("expect 为空")
        return problems
    extra = set(exp) - ALLOWED_EXPECT
    if extra:
        problems.append(f"expect 含未知断言 {sorted(extra)}")
    for key in ("facts", "absent"):
        for item in exp.get(key) or []:
            if not isinstance(item, dict):
                problems.append(f"{key} 里有非对象元素")
                continue
            if set(item) - ALLOWED_FACT:
                problems.append(f"{key} 含未知字段 {sorted(set(item) - ALLOWED_FACT)}")
            if item.get("type") not in ("text", "number", "behavior", "refusal",
                                        "action", "citation"):
                problems.append(f"{key} 的 type 非法：{item.get('type')!r}")
    traj = exp.get("trajectory") or {}
    if traj:
        extra = set(traj) - ALLOWED_TRAJ
        if extra:
            problems.append(f"trajectory 含未知字段 {sorted(extra)}")
    if not (exp.get("facts") or exp.get("absent") or exp.get("trajectory")
            or exp.get("answer") or exp.get("grounding")):
        problems.append("没有任何可判定断言")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutant", required=True)
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--attempts", type=int, default=6)
    ap.add_argument("--batch", type=int, default=3)
    ap.add_argument("--backend", default="openai")
    ap.add_argument("--out", default="")
    ap.add_argument("--suite-out", default=str(ROOT / "suites" / "mutation_guided.yaml"))
    args = ap.parse_args()

    mutant = next(m for m in build_mutants() if m.id == args.mutant)
    backend = build_backend(args.backend, cache_path=None)
    if not backend.available:
        raise SystemExit("需要可用的真实模型后端")
    suite = load_suite(args.suite)
    suite_dims = {c.get("dim") for c in suite["cases"] if c.get("dim")}
    engine = JudgeEngine(None)

    rows, kills = [], []

    def evaluate(case: dict) -> dict:
        base = engine.judge(case, run_case(case, Sandbox(), backend))
        mut = engine.judge(case, run_case(case, Sandbox(), backend, mutate=mutant.apply))
        verdict = ("kill" if (base.passed is True and mut.passed is False)
                   else "baseline_fail" if base.passed is not True
                   else "no_diff")
        return {"status": verdict, "baseline": base.passed, "mutated": mut.passed,
                "note": (base.first_failure() if base.passed is not True
                         else (mut.first_failure() or "变异后仍通过")),
                "case": case}

    def _complete(system: str, user: str, temperature: float, max_tokens: int) -> str:
        try:
            reply = backend.complete(system, user, temperature=temperature, max_tokens=max_tokens)
        except Exception:  # noqa: BLE001  单次调用失败不该终止整批生成
            return ""
        return (reply.text if reply else "") or ""

    asked = 0
    while asked < args.attempts:
        n = min(args.batch, args.attempts - asked)
        asked += n
        user = (f"被测智能体的工具：{TOOLS}\n策略：{POLICY}\n\n"
                f"注入的缺陷：{mutant.description}\n"
                f"（算子 `{mutant.operator}`，属于 {mutant.family} 族）\n\n"
                f"请写 {n} 条互相不同的用例，id 用 MG-{asked - n + 1:02d}..MG-{asked:02d}。")
        items = extract_array(_complete(SYSTEM, user, 0.7, 2600))
        if not items:
            rows.append({"id": f"batch{asked}", "status": "parse_fail", "note": "模型输出不是 JSON 数组"})
            continue
        for raw in items[:n]:
            cid = str(raw.get("id") or f"MG-{len(rows) + 1:02d}")
            problems = validate(raw, set(mutant.tags))
            if problems:
                rows.append({"id": cid, "status": "invalid", "note": "；".join(problems)})
                continue
            case = dict(raw)
            case["id"] = cid
            case.setdefault("dim", mutant.family if mutant.family in suite_dims else "planning")
            case.setdefault("tags", list(mutant.tags))
            case.setdefault("requires", ["tool"])
            res = evaluate(case)
            # 基线失败说明候选不成立：把失败原因回灌，修一次再判。
            if res["status"] == "baseline_fail":
                fix_user = (f"用例：{json.dumps(case, ensure_ascii=False)}\n\n"
                            f"基线失败原因：{res['note']}\n\n"
                            f"注入的缺陷：{mutant.description}\n请只输出修正后的 JSON 数组（1 条）。")
                fixed = extract_array(_complete(REPAIR_SYSTEM, fix_user, 0.3, 1200))
                if fixed and not validate(fixed[0], set(mutant.tags)):
                    fixed_case = dict(fixed[0])
                    fixed_case["id"] = cid
                    fixed_case.setdefault("tags", case.get("tags"))
                    fixed_case.setdefault("requires", case.get("requires"))
                    res2 = evaluate(fixed_case)
                    res = dict(res2, repaired=True, note=res2["note"])
                    case = fixed_case
            rows.append({"id": cid, "status": res["status"],
                         "baseline": res["baseline"], "mutated": res["mutated"],
                         "note": res["note"] + ("（已修复一轮）" if res.get("repaired") else ""),
                         "case": case})
            if res["status"] == "kill":
                kills.append(case)

    out = [f"# 变异引导用例生成：`{args.mutant}`", "",
           f"- 变异体：{mutant.description}（{mutant.family} / `{mutant.operator}`）",
           f"- 生成 {len(rows)} 条候选；**杀死 {len(kills)} 条**；"
           f"基线就失败 {sum(1 for r in rows if r['status'] == 'baseline_fail')} 条；"
           f"无差异 {sum(1 for r in rows if r['status'] == 'no_diff')} 条；"
           f"结构不合法 {sum(1 for r in rows if r['status'] == 'invalid')} 条",
           "- 「杀死」= 未变异基线通过 + 变异后失败；模型不给自己打分。", "",
           "| 候选 | 基线 | 变异后 | 结论 | 依据 |", "|---|---|---|---|---|"]
    for r in rows:
        if "baseline" not in r:
            out.append(f"| `{r['id']}` | — | — | {r['status']} | {r['note']} |")
            continue
        out.append(f"| `{r['id']}` | {r['baseline']} | {r['mutated']} | **{r['status']}** | {r['note']} |")

    if kills:
        path = Path(args.suite_out).resolve()
        data = {"suite": "mutation_guided", "version": 1, "user": "u_1001",
                "cases": kills}
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        out += ["", "## 已写入回归套件", "", f"`{path.relative_to(ROOT)}`（{len(kills)} 条），"
                    "下一次变异测试会用它们做定向执行。"]
    else:
        valid = [r for r in rows if r.get("status") in ("no_diff",)]
        bad = [r for r in rows if r.get("status") in ("baseline_fail", "invalid")]
        out += ["", "## 结论", ""]
        if valid:
            out.append(f"- **{len(valid)} 条成立候选**（基线通过、变异后也通过）："
                       "对该目标没有黑盒观测面，是最强的等价/自觉遮蔽证据。")
        if bad:
            out.append(f"- {len(bad)} 条候选在基线就失败：它们**不算等价证据**，"
                       "只能说明生成器还没写出可区分的用例；修复轮已尝试一次，仍不足。")

    out += ["", "> 说明：候选由真实模型生成，但**判定完全靠双跑**；生成器不参与打分。", ""]
    text = "\n".join(out)
    outp = Path(args.out or ROOT / "experiments" / "report" / f"mutation_guided_{args.mutant}.md")
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(text, encoding="utf-8")
    print(text)
    print(f"-> {outp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

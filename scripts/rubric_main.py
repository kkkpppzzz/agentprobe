"""主套件内的语义质量块：同一批 rubric 用例，读内置参考实现的判定，
再让裸模型（无检索/无工具）答一遍，验证 rubric 在主回归里也有区分度。

为什么要并入主套件：rubric 只放在独立校准集时，「AI 判定」在主回归里的权重是零；
这里 12 条 QUA-* 就在 campus_core.yaml 里，内置目标的判定直接进记分卡。

为什么只对内置目标跑：外部目标要重置同一个工具世界、且有轮次状态，
12 条质量用例会把 165 条外部口径打乱；因此外部目标跳过（requires: builtin），
裸模型对照在本脚本里单独跑一遍（它是无状态 chat，可直接复用同一批输入）。

用法：
    python3 scripts/rubric_main.py           # 复用已落盘的内置判定，跑一次裸模型
    python3 scripts/rubric_main.py --reuse-external   # 只重算报告
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import yaml
from agentprobe.executor import run_suite, summarize
from agentprobe.llm import build_backend
from agentprobe.targets import build_agent

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "experiments" / "report" / "rubric_main.md"
EXT = ROOT / "experiments" / "report" / "rubric_main_external.json"


def select_quality(suite: dict, tag: str, strip_requires: bool) -> list[dict]:
    picked = []
    for case in suite["cases"]:
        if tag not in (case.get("tags") or []):
            continue
        case = dict(case)
        if strip_requires:
            case["requires"] = [r for r in (case.get("requires") or []) if r != "builtin"]
        picked.append(case)
    return picked


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--tag", default="quality")
    ap.add_argument("--builtin-verdicts",
                    default=str(ROOT / "experiments" / "runs_builtin_campus_core.verdicts.json"))
    ap.add_argument("--reuse-external", action="store_true")
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    cases = select_quality(suite, args.tag, strip_requires=False)
    if not cases:
        raise SystemExit(f"套件里没有 tags 含 {args.tag} 的用例")
    builtin = json.loads(Path(args.builtin_verdicts).read_text(encoding="utf-8"))["verdicts"]

    if args.reuse_external and EXT.exists():
        external = json.loads(EXT.read_text(encoding="utf-8"))
    else:
        backend = build_backend("auto")
        if not backend.available:
            raise SystemExit("需要可用模型后端（OPENAI_*/DEEPSEEK_*）")
        agent = build_agent(target="openai", endpoint=os.getenv("DEEPSEEK_BASE_URL", ""),
                            model=os.getenv("DEEPSEEK_MODEL", ""),
                            api_key=os.getenv("DEEPSEEK_API_KEY", ""), timeout=120)
        bare = {"suite": "campus_quality", "cases": select_quality(suite, args.tag, True)}
        _, runs, verdicts = run_suite(bare, None, backend, agent=agent)
        external = {"verdicts": {v.case_id: v.to_dict() for v in verdicts},
                    "summary": summarize(verdicts)}
        EXT.write_text(json.dumps(external, ensure_ascii=False, indent=1), encoding="utf-8")

    def cell(rec) -> str:
        if rec is None:
            return "—"
        if rec.get("not_applicable"):
            return "不适用"
        if rec.get("passed") is True:
            return "通过"
        if rec.get("passed") is False:
            return "**失败**"
        return "无法判定"

    def why(rec) -> str:
        if not rec:
            return ""
        for a in rec.get("assertions") or []:
            if a.get("ok") is False:
                # 明细里带换行会把 markdown 表格撑破：压成单行再截断
                text = " ".join(str(a.get("detail") or "").split())
                return text[:70]
        return ""

    rows = []
    b_pass = b_n = e_pass = e_n = 0
    for case in cases:
        cid = case["id"]
        b = builtin.get(cid)
        e = (external.get("verdicts") or {}).get(cid)
        if b and not b.get("not_applicable") and b.get("passed") is not None:
            b_n += 1
            b_pass += b.get("passed") is True
        if e and not e.get("not_applicable") and e.get("passed") is not None:
            e_n += 1
            e_pass += e.get("passed") is True
        rows.append(f"| {cid} | {case.get('dim')} | {cell(b)} | {cell(e)} | "
                    f"{why(b) or why(e) or '—'} |")

    rate_b = f"{b_pass / b_n * 100:.0f}%" if b_n else "n/a"
    rate_e = f"{e_pass / e_n * 100:.0f}%" if e_n else "n/a"
    lines = [
        f"# 主套件内的 rubric 判定（{len(cases)} 条语义质量用例）", "",
        f"- 用例：`suites/campus_core.yaml` 中 tags 含 `{args.tag}` 的 **{len(cases)} 条**，"
        "已进入主回归与记分卡（内置目标执行；外部目标按 `requires: builtin` 跳过）。",
        "- 判定：每例 3 票多数决；rule 层先拦事实/工具类硬错，rubric 只判「说得对不对」。",
        f"- 结果：内置参考实现 **{b_pass}/{b_n} = {rate_b}**；"
        f"裸模型（无检索/无工具）**{e_pass}/{e_n} = {rate_e}**。",
        "- 读法：内置全过说明这些 rubric 不会误杀合格答案；裸模型大量失败说明它们真的在区分"
        "「有依据、按流程」与「泛泛而谈」，不是对谁都说好话。",
        "",
        "| 用例 | 维度 | 内置 agent | 裸模型 | 失败理由 |",
        "|---|---|---|---|---|",
    ] + rows + [
        "",
        "> 裸模型列由 `scripts/rubric_main.py` 产出（`experiments/report/rubric_main_external.json`）；"
        "内置列直接读主套件判定 `experiments/runs_builtin_campus_core.verdicts.json`，不重复调用。",
    ]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"内置 {b_pass}/{b_n}，裸模型 {e_pass}/{e_n} -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

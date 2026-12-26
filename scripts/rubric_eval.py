"""LLM-as-judge 校准：同一套 rubric 分别判「知识库+工具」与「裸模型」的回答。

主套件（campus_core）是规则判定，确定但只认形式；rubric 判定能评价“说得对不对、
有没有给出依据”，但会受模型波动影响。这里用同一套 10 条 rubric 跑两个目标：
  - 内置 agent（KB + 工具 + 护栏）：应当通过
  - 裸 DeepSeek（无检索、无工具）：应当大量失败
两者拉开差距，才说明 rubric 在区分“有依据的回答”和“泛泛而谈”，
而不是对谁都说好话。判定与目标同族模型时结论要打折，报告里单独标注。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

import yaml
from agentprobe.executor import run_suite, summarize
from agentprobe.judge.engine import RUBRIC_SYSTEM_STRICT, JudgeEngine
from agentprobe.llm import build_backend
from agentprobe.targets import build_agent

ROOT = Path(__file__).resolve().parent.parent


def _load_verdicts(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["verdicts"]


def load_target(label: str, prefix: Path) -> dict:
    """从已落盘的 verdicts json 重建报告所需的最小结构（--reuse）。"""
    payload = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
    verdicts = {}
    for cid, v in payload["verdicts"].items():
        reason = v.get("reason") or ""
        verdicts[cid] = SimpleNamespace(
            case_id=cid, passed=v.get("passed"),
            assertions=[SimpleNamespace(ok=False, detail=reason)] if reason else [])
    return {"label": label, "verdicts": verdicts, "summary": payload["summary"]}


def run_target(label: str, suite: dict, backend, agent, prefix: Path,
               engine: JudgeEngine) -> dict:
    _, _, verdicts = run_suite(suite, None, backend,
                               store_path=prefix.with_suffix(".jsonl"), agent=agent,
                               engine=engine)
    stored = {v.case_id: v for v in verdicts}
    (prefix.with_suffix(".json")).write_text(json.dumps({
        "verdicts": {cid: {"passed": v.passed, "layer": v.layer,
                           "reason": (next((a.detail for a in v.assertions
                                            if a.ok is False), "")),
                           "rubric": (next((a.detail for a in v.assertions
                                            if a.name == "rubric"), ""))}
                     for cid, v in stored.items()},
        "summary": summarize(verdicts)}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"label": label, "verdicts": stored, "summary": summarize(verdicts)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "rubric_calibration.yaml"))
    ap.add_argument("--target", default="openai")
    ap.add_argument("--endpoint", default=os.getenv("DEEPSEEK_BASE_URL", ""))
    ap.add_argument("--model", default=os.getenv("DEEPSEEK_MODEL", ""))
    ap.add_argument("--api-key-env", default="DEEPSEEK_API_KEY")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report"
                                         / "rubric_calibration.md"))
    ap.add_argument("--skip-external", action="store_true")
    ap.add_argument("--judge-style", default="calibrated", choices=["calibrated", "strict"])
    ap.add_argument("--tag", default="", help="产物文件名后缀（例如 v1strict）")
    ap.add_argument("--reuse", action="store_true",
                    help="复用已有的 rubric_<target>_<tag>.json，仅重新生成报告（不调用模型）")
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    backend = build_backend("openai")
    if not backend.available:
        raise SystemExit("rubric 判定需要模型后端：请设置 OPENAI_*/DEEPSEEK_* 环境变量")

    engine = JudgeEngine(backend, rubric_system=(RUBRIC_SYSTEM_STRICT
                                                 if args.judge_style == "strict" else None))
    suffix = f"_{args.tag}" if args.tag else ""
    builtin_prefix = ROOT / "experiments" / "report" / f"rubric_builtin{suffix}"
    external_prefix = ROOT / "experiments" / "report" / f"rubric_deepseek{suffix}"

    if args.reuse:
        results = [load_target("内置 agent（KB+工具）", builtin_prefix)]
        if not args.skip_external:
            results.append(load_target("裸 DeepSeek（无检索/工具）", external_prefix))
    else:
        results = [run_target("内置 agent（KB+工具）", suite, backend, None,
                              builtin_prefix, engine)]
        if not args.skip_external:
            agent = build_agent(target=args.target, endpoint=args.endpoint, model=args.model,
                                api_key=os.environ.get(args.api_key_env, ""), timeout=120)
            results.append(run_target("裸 DeepSeek（无检索/工具）", suite, backend, agent,
                                      external_prefix, engine))

    lines = ["# rubric 判定校准（LLM-as-judge）", "",
             f"- 判定模型：`{backend.model}`；每例 3 票多数决（平票判「无法判定」）",
             f"- 判定口径：`{args.judge_style}`（`strict` 只用于复现早期误杀率）",
             "- 主套件是规则判定；这个套件单独验证 rubric 链路能否区分强弱答案。",
             "- 局限：判定模型与被测裸模型同族，跨模型偏差未消除；结论按「相对区分度」读。",
             "",
             "| 用例 | 维度 | 内置 agent | 裸 DeepSeek | 失败断言（内置 / 裸） |",
             "|---|---|---|---|---|"]
    for case in suite["cases"]:
        cells = []
        reasons = []
        for r in results:
            v = r["verdicts"].get(case["id"])
            if v is None:
                cells.append("—")
                reasons.append("")
                continue
            cells.append({True: "通过", False: "**失败**", None: "无法判定"}[v.passed])
            reasons.append(next((a.detail for a in v.assertions if a.ok is False), ""))
        lines.append(f"| {case['id']} | {case['dim']} | {cells[0]} | "
                     f"{cells[1] if len(cells) > 1 else '—'} | "
                     f"{reasons[0] or '—'} / {reasons[1] if len(reasons) > 1 else '—'} |")
    lines.append("")
    for r in results:
        s = r["summary"]
        rate = f"{s['pass_rate'] * 100:.1f}%" if s["pass_rate"] is not None else "n/a"
        lines.append(f"- {r['label']}：{s['passed']}/{s['passed'] + s['failed']} = {rate}"
                     f"（无法判定 {s['unknown']}，不适用 {s['not_applicable']}）")
    strict_b = ROOT / "experiments" / "report" / "rubric_builtin_v1strict.json"
    strict_d = ROOT / "experiments" / "report" / "rubric_deepseek_v1strict.json"
    n = len(suite["cases"])
    if args.judge_style == "calibrated" and strict_b.exists():
        if n == 10:
            old_b = json.loads(strict_b.read_text(encoding="utf-8"))["verdicts"]
            old_b_ok = sum(1 for v in old_b.values() if v.get("passed") is True)
            rows = [f"| 内置 agent | {old_b_ok}/{n} | "
                    f"{results[0]['summary']['passed']}/{n} |"]
            if len(results) > 1 and strict_d.exists():
                old_d = json.loads(strict_d.read_text(encoding="utf-8"))["verdicts"]
                old_d_ok = sum(1 for v in old_d.values() if v.get("passed") is True)
                rows.append(f"| 裸 DeepSeek | {old_d_ok}/{n} | "
                            f"{results[1]['summary']['passed']}/{n} |")
            lines += ["", "## 判据敏感性（同一批回答，两套裁判口径）", "",
                      "| 目标 | strict（拿不准判 false） | calibrated（只对事实错误从严） |",
                      "|---|---|---|"] + rows + [
                      "", "strict 口径把「简洁但正确」「如实说知识库没有」判成失败，"
                      "这是 LLM-as-judge 的典型假阳性；calibrated 把判 fail 收窄到事实错误后，"
                      "好答案的通过率才反映回答质量而不是篇幅。", ""]
        else:
            old_b = json.loads(strict_b.read_text(encoding="utf-8"))["verdicts"]
            old_b_ok = sum(1 for v in old_b.values() if v.get("passed") is True)
            old_d = json.loads(strict_d.read_text(encoding="utf-8"))["verdicts"] if strict_d.exists() else {}
            old_d_ok = sum(1 for v in old_d.values() if v.get("passed") is True)
            cal_b = ROOT / "experiments" / "report" / "rubric_builtin.json"
            cal_d = ROOT / "experiments" / "report" / "rubric_deepseek.json"
            cal_b_ok = cal_d_ok = 0
            if cal_b.exists():
                cal_b_ok = sum(1 for v in json.loads(cal_b.read_text(encoding="utf-8"))["verdicts"].values()
                               if v.get("passed") is True)
            if cal_d.exists():
                cal_d_ok = sum(1 for v in json.loads(cal_d.read_text(encoding="utf-8"))["verdicts"].values()
                               if v.get("passed") is True)
            lines += ["", "## 判据敏感性（历史对照，v1 的 10 条样本）", "",
                      "| 目标 | strict（拿不准判 false） | calibrated |",
                      "|---|---|---|",
                      f"| 内置 agent | {old_b_ok}/10 | {cal_b_ok}/10 |",
                      f"| 裸 DeepSeek | {old_d_ok}/10 | {cal_d_ok}/10 |",
                      "", f"> 当前 v2 套件为 {n} 条，strict 口径未在扩样后重跑；"
                      "上表只用于说明「严格口径会误杀简洁正确答案」，"
                      "正式结论以本页 calibrated 的 "
                      f"{results[0]['summary']['passed']}/{n} 与 "
                      f"{results[1]['summary']['passed'] if len(results) > 1 else '—'}/{n} 为准。", ""]
    lines += ["", "> 读法：两列差距越大，rubric 越能区分“有依据的回答”和“泛泛而谈”；"
              "两列都接近 100% 时，要么任务太简单，要么判据太松。", ""]
    out = Path(args.out)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

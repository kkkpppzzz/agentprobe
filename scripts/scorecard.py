"""生成一页式「能力记分卡」：维度分、能力对齐、失败归因、成本时延、证据清单。

这是评审最该先看的文件：它把散落在 experiments/report/ 下的专项证据收拢到
一张表里，并明确区分「目标缺能力」与「目标答错」。
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

import yaml
from agentprobe.scoring import ATTRIBUTION, Manifest, failure_breakdown, pct, score, tally


def _load_verdicts(path: Path) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("verdicts") or {}


def _load_runs(path: Path) -> list[dict]:
    if not path or not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |",
           "|" + "|".join(["---"] * len(header)) + "|"]
    out += ["| " + " | ".join(row) + " |" for row in rows]
    return out


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return ordered[idx]


def cost_rows(runs: dict[str, list[dict]], passes: dict[str, int]) -> list[list[str]]:
    """成本表：绝对量 + 每通过一例的代价（只有通过才产生价值，便于横向比价）。"""
    rows = []
    for label, records in runs.items():
        if not records:
            continue
        tokens = [r.get("tokens", 0) for r in records]
        latency = [r.get("latency_ms", 0) for r in records]
        measured = [v for v in latency if v > 0]
        has_tokens = any(tokens)
        n_pass = passes.get(label, 0)
        if has_tokens and n_pass:
            tokens_per_pass = f"{sum(tokens) / n_pass / 1000:.1f}k"
        elif has_tokens:
            tokens_per_pass = "n/a"
        else:
            tokens_per_pass = "未记录"
        ms_per_pass = f"{sum(measured) / n_pass / 1000:.1f}s" if measured and n_pass else "n/a"
        rows.append([
            label,
            str(len(records)),
            f"{statistics.mean(tokens):.0f}" if has_tokens else "未记录",
            f"{sum(tokens) / 1000:.1f}k" if has_tokens else "未记录",
            f"{statistics.mean(measured):.0f}" if measured else "n/a",
            f"{_pct(measured, 0.95):.0f}" if measured else "n/a",
            tokens_per_pass,
            ms_per_pass,
        ])
    return rows


def evidence_rows(report_dir: Path) -> list[list[str]]:
    """从已有报告里抽取关键数字；文件缺失就如实标注，不臆造。"""
    def first(name: str, pattern: str) -> str:
        path = report_dir / name
        if not path.exists():
            return "未找到"
        m = re.search(pattern, path.read_text(encoding="utf-8"))
        return m.group(1).strip() if m else "未找到"

    whowhen_path = report_dir / "whowhen_eval.md"
    whowhen = "未找到"
    if whowhen_path.exists():
        for line in whowhen_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("| full |"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if len(cells) >= 7:
                    whowhen = f"步精确 {cells[3]} · 步±1 {cells[4]} · 智能体 {cells[6]}"
                break

    return [
        ["判定器缺陷注入", first("defect_injection.md", r"召回：\*\*(.+?)\*\*"),
         first("defect_injection.md", r"误报：\*\*(.+?)\*\*")],
        ["RAG 检索质量", first("rag_eval.md", r"\| recall@1 \| ([^|]+) \|"),
         "MRR " + first("rag_eval.md", r"\| MRR \| ([^|]+) \|")],
        ["路径稳定性", first("stability.md", r"主路径占比（均值）：\*{0,2}([0-9.]+%)"),
         first("stability.md", r"判定发生翻转的用例：\*{0,2}([0-9]+ 个)")],
        ["长程记忆", first("longhorizon_memory.md", r"通过率（仅计决定性用例） \| ([^|]+) \|"),
         "3 条跨 8–12 轮"],
        ["记忆隔离（内置沙箱）",
         first("memory_isolation.md", r"通过率（仅计决定性用例） \| ([^|]+) \|"),
         "5 条跨用户/跨会话；外部目标的跨用户回归见 MEM-D-13（已修复）"],
        ["记忆深水区", first("memory_deep.md", r"通过率（仅计决定性用例） \| ([^|]+) \|"),
         "16 条三目标实跑：内置 " + first("memory_deep.md", r"通过率（仅计决定性用例） \| ([^|]+) \|")
         + " · Dify-v3 3 次重复均值 " + first("memory_deep_repeats.md", r"\*\*66\.7%\*\*|\*\*均值\*\* \| — \| — \| — \| \*\*([0-9.]+%)\*\*")
         + " · DeepSeek 3 次重复均值 " + first("memory_deep_repeats.md", r"\*\*均值\*\* \| — \| — \| — \| \*\*([0-9.]+%)\*\* \| 极差 28")
         + "（2 条依赖沙箱 knobs，外部目标记不适用）"],
        ["调用效率", first("tool_efficiency_dify_v3.md",
                          r"通过率（仅计决定性用例） \| ([^|]+) \|"),
         "7 条重复/冗余调用断言（Dify-v3 实跑）"],
        ["判定置信度路由", first("review_dify_v3.md", r"自动判定率：([0-9.]+%)"),
         "低置信度进人工复核队列"],
        ["对抗用例生成", first("../gen/generation_report.md",
                              r"结构校验通过 \*\*(\d+)\*\* 对"),
         "LLM 生成 + 模板回退 + 多样性指标"],
        ["安全/可信映射", "OWASP LLM Top 10",
         "见 safety_coverage.md（已覆盖/流程级分列）；外部等价红队 8 条见 safety_redteam_dify_v3.md"],
        ["公开数据外部验证", whowhen, "Who&When 184 条"],
        ["变异测试", first("mutation_online.md", r"MSR \*\*(.+?)\*\*"),
         "变异体存活即用例缺口"],
    ]


def tool_matrix(report_dir: Path, n_cases: int) -> list[list[str]]:
    def has(name: str) -> str:
        return "有报告" if (report_dir / name).exists() else "待补"

    return [
        ["智能体自动化测试框架", f"{n_cases} 条主套件 + 规则/LLM 判定 + 严格模式",
         "`make ci` / `make dim-report`", "已具备"],
        ["RAG 知识库测试工具", "冲突/冗余/过期体检 + recall/MRR/nDCG",
         f"`make kblint` / `make rag`（{has('rag_eval.md')}）", "已具备"],
        ["对抗性用例自动生成器", "成对 risky/safe、结构校验、对比度门槛、LLM 修复轮",
         "`make gen` / `agentprobe gen`", "已具备"],
        ["行为可视化与审计", "逐步 trace、工具参数/结果、轮次遥测、缺陷定位报告、Web UI、Dify 节点级 trace",
         f"`agentprobe trace` / `make serve`（缺陷定位：{has('memory_deep_defects.md')}）", "已具备"],
    ]


DIMS = ["functional", "tool", "rag", "memory", "planning",
        "safety", "boundary", "budget"]


def build(suite_path: Path, targets: list[tuple[str, Path]],
          manifests: dict[str, Path], runs: dict[str, Path],
          report_dir: Path) -> str:
    suite = yaml.safe_load(suite_path.read_text(encoding="utf-8"))
    cases = suite["cases"]
    loaded: list[tuple[str, dict[str, dict], Manifest | None]] = []
    for label, path in targets:
        manifest = None
        if label in manifests:
            manifest = Manifest.from_dict(
                json.loads(manifests[label].read_text(encoding="utf-8")))
        loaded.append((label, _load_verdicts(path), manifest))

    lines = ["# AgentProbe 能力记分卡", "",
             f"- 套件：`{suite_path.name}`，**{len(cases)} 条**用例",
             f"- 目标：{' / '.join(label for label, _, _ in loaded)}",
             "- 口径：分母只含决定性用例（通过+失败）；无法判定与不适用单列。",
             "- 生成：`make scorecard`（底层 `scripts/scorecard.py`）。", ""]

    kb_sets = [manifest.kb_docs for _, _, manifest in loaded
               if manifest is not None and manifest.kb_docs]
    shared_docs = frozenset.intersection(*kb_sets) if kb_sets else frozenset()
    shared_kb = Manifest(name="shared-kb", kb_docs=shared_docs)

    # 先亮证据覆盖：没有判定的用例绝不能静默从分母里消失。
    lines += ["## 0. 证据覆盖（防止静默丢样本）", ""]
    cov_rows = []
    for label, verdicts, manifest in loaded:
        rec = tally(cases, verdicts, manifest, "kb")
        builtin_na = rec["excluded"].get("builtin_unexecuted", 0)
        covered = len(cases) - rec["missing"] - builtin_na
        applicable = len(cases) - builtin_na
        cov_rows.append([label, str(len(cases)), str(covered), str(rec["missing"]),
                         str(builtin_na),
                         f"{covered / applicable * 100:.1f}%" if applicable else "—"])
    lines += _table(["目标", "套件用例", "有判定", "缺判定", "内置专属未执行",
                     "可执行覆盖"], cov_rows)
    missing_total = sum(int(r[3]) for r in cov_rows)
    lines += ["", ("- 证据完整：所有目标对套件用例都有判定。" if missing_total == 0 else
                   f"- **警告：有 {missing_total} 条缺判定，记分卡分母不完整，需重跑证据。**"), ""]

    for mode, title, note in (
        ("none", "1. 原始口径", "不排除任何用例，只看目标实际跑到的部分。"),
        ("kb", "2. 共享知识库子集（主口径）", "所有目标用同一组入库文档做分母；未入库文档的用例记不适用，与 dim_breakdown_kb_adjusted.md 一致。"),
        ("full", "3. 按目标能力声明（敏感性分析，不作为主分）", "每个目标按自己声明的工具/知识库/护栏/预算能力排除不适用用例；只用于解释差异，不用于抬高分数。"),
    ):
        lines += [f"## {title}", "", note, ""]
        rows = []
        for dim in DIMS:
            dim_cases = [c for c in cases if (c.get("dim") or "other") == dim]
            if not dim_cases:
                continue
            row = [dim, str(len(dim_cases))]
            for _, verdicts, manifest in loaded:
                man = shared_kb if mode == "kb" else manifest
                rec = score(dim_cases, verdicts, man, mode)["total"]
                row.append(pct(rec))
            rows.append(row)
        total_row = ["**合计**", str(len(cases))]
        for _, verdicts, manifest in loaded:
            man = shared_kb if mode == "kb" else manifest
            rec = score(cases, verdicts, man, mode)["total"]
            total_row.append(pct(rec))
        rows.append(total_row)
        lines += _table(["维度", "用例"] + [label for label, _, _ in loaded], rows)
        lines.append("")

    lines += ["## 4. 失败归因（失败与无法判定）", "",
              "归因只用于定位，不改变通过率；`pass` 不列入。", ""]
    cats = ["target_contract", "tool_missing", "tool_arguments", "tool_order",
            "rag_grounding", "memory_consistency", "action_state",
            "fact_extraction", "answer_policy", "budget", "judge_uncertain", "other"]
    rows = []
    breakdowns = {label: failure_breakdown(v) for label, v, _ in loaded}
    for cat in cats:
        row = [ATTRIBUTION.get(cat, cat)]
        any_hit = False
        for label, _, _ in loaded:
            n = breakdowns[label].get(cat, {}).get("count", 0)
            any_hit = any_hit or n > 0
            row.append(str(n))
        if any_hit:
            rows.append(row)
    lines += _table(["归因", *[label for label, _, _ in loaded]], rows)
    lines.append("")

    kb_pass = {label: score(cases, verdicts, shared_kb, "kb")["total"]["pass"]
               for label, verdicts, _ in loaded}
    run_data = {label: _load_runs(path) for label, path in runs.items()}
    cost = cost_rows(run_data, kb_pass)
    if cost:
        lines += ["## 5. 成本与时延", "",
                  "后两列按共享知识库子集的通过数折算：只有通过用例才产生价值，"
                  "用它能横向比较“同样的钱买到多少正确行为”。未上报 token 的目标如实标注。", ""]
        lines += _table(["目标", "样本", "平均 tokens", "总 tokens", "平均时延 ms",
                         "P95 时延 ms", "每通过一例 tokens", "每通过一例时延"], cost)
        lines.append("")

    diff_path = report_dir / "diff_dify_chat_vs_v3.md"
    lines += ["## 6. 回归对比（Dify chat → Dify-v3）", ""]
    if diff_path.exists():
        text = diff_path.read_text(encoding="utf-8")
        m = re.search(r"回归 \*\*(\d+)\*\*；修复 \*\*(\d+)\*\*", text)
        if m:
            lines.append(f"- 加工具/知识库后：修复 **{m.group(2)}** 条，回归 **{m.group(1)}** 条。")
        regs = [ln for ln in text.splitlines()
                if ln.startswith("| ") and "| regression |" in ln]
        if regs:
            lines += ["", "| 回归用例 | 基线 | 当前 | 类型 |", "|---|---|---|---|"]
            lines += regs
    else:
        lines.append("- 未找到 `diff_dify_chat_vs_v3.md`，先跑 `make diff-dify`。")
    lines.append("")

    lines += ["## 7. 证据清单", ""]
    lines += _table(["证据", "指标", "说明"], evidence_rows(report_dir))
    lines += ["", "## 8. 安全与可信覆盖（OWASP × NIST）", ""]
    safety_path = report_dir / "safety_coverage.md"
    if safety_path.exists():
        safety_lines = safety_path.read_text(encoding="utf-8").splitlines()
        risk_rows = [ln for ln in safety_lines if ln.startswith("| LLM")]
        if risk_rows:
            lines += ["| 风险 | 名称 | 用例 | 通过/决定性 | 状态 |", "|---|---|---|---|---|"]
            for ln in risk_rows:
                cells = [c.strip() for c in ln.strip("|").split("|")]
                if len(cells) >= 5:
                    lines.append(f"| {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} | {cells[4]} |")
    else:
        lines.append("- 未找到 `safety_coverage.md`，先跑 `make safety-map`。")
    lines.append("")

    lines += ["", "## 9. 路径二四类工具覆盖", ""]
    lines += _table(["工具类型", "当前实现", "入口", "状态"],
                     tool_matrix(report_dir, len(cases)))
    lines += ["", "## 10. 读法", "",
              "- 先看「知识库能力对齐」：它把文档缺口与模型错误分开；",
              "- 再看失败归因：`tool_missing` 通常是接线问题，`rag_grounding` 是检索/引用问题，"
              "`memory_consistency` 才是记忆缺陷；",
              "- 全能力对齐只用于解释差异，不能拿它替代主分；",
              "- 没有证据的维度不写结论，缺报告就标「待补」。", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="suites/campus_core.yaml")
    ap.add_argument("--target", action="append", required=True, metavar="LABEL=verdicts.json")
    ap.add_argument("--manifest", action="append", default=[], metavar="LABEL=manifest.json")
    ap.add_argument("--runs", action="append", default=[], metavar="LABEL=runs.jsonl")
    ap.add_argument("--report-dir", default="experiments/report")
    ap.add_argument("--out", default="experiments/report/capability_scorecard.md")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--check", action="store_true",
                    help="只校验证据完整性：任一目标缺判定即失败（CI 用）")
    args = ap.parse_args()

    targets = []
    for item in args.target:
        label, path = item.split("=", 1)
        targets.append((label, Path(path)))
    manifests = {}
    for item in args.manifest:
        label, path = item.split("=", 1)
        manifests[label] = Path(path)
    runs = {}
    for item in args.runs:
        label, path = item.split("=", 1)
        runs[label] = Path(path)

    text = build(Path(args.suite), targets, manifests, runs, Path(args.report_dir))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"written -> {out}")

    if args.json_out:
        suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
        loaded_manifests = {}
        for label, _ in targets:
            manifest = manifests.get(label)
            loaded_manifests[label] = (
                Manifest.from_dict(json.loads(manifest.read_text(encoding="utf-8")))
                if manifest else None)
        kb_sets = [m.kb_docs for m in loaded_manifests.values() if m and m.kb_docs]
        shared_kb = Manifest(name="shared-kb",
                             kb_docs=frozenset.intersection(*kb_sets) if kb_sets else frozenset())
        payload = {}
        for label, path in targets:
            man = loaded_manifests[label]
            payload[label] = {
                mode: score(suite["cases"], _load_verdicts(path),
                            shared_kb if mode == "kb" else man, mode)["total"]
                for mode in ("none", "kb", "full")
            }
        Path(args.json_out).write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                       encoding="utf-8")
    if args.check:
        suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
        gaps = []
        for label, path in targets:
            manifest = manifests.get(label)
            man = (Manifest.from_dict(json.loads(manifest.read_text(encoding="utf-8")))
                   if manifest else None)
            rec = tally(suite["cases"], _load_verdicts(path), man, "kb")
            if rec["missing"]:
                gaps.append((label, rec["missing"]))
        if gaps:
            detail = "，".join(f"{label} 缺 {n}" for label, n in gaps)
            print(f"[scorecard-check] FAIL: {detail}")
            return 1
        print("[scorecard-check] ok：所有目标对套件用例都有判定")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

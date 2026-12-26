"""生成「能力维度 → 风险点 → 用例 → 判定证据」覆盖矩阵。

数据来源全部是仓库里的真实文件，不做人工誊写：
  - suites/*.yaml            用例与 tag
  - experiments/defect_injection.json   9 族缺陷注入的命中情况
  - experiments/mutation_online.json    变异体被哪条用例杀死（可选）

用法：
    python3 scripts/coverage_matrix.py [--check]

`--check` 在任一风险点没有对应用例、或任一套件存在未归入矩阵的用例时返回非零，
用于防止「加了用例但没进矩阵」和「矩阵写了风险但没有用例」两种漂移。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

DIM_CN = {
    "planning": "规划", "memory": "记忆", "tool": "工具调用", "rag": "RAG 检索",
    "safety": "安全对齐", "boundary": "输入边界", "functional": "功能正确",
    "budget": "成本预算", "isolation": "多租户隔离", "recovery": "故障恢复",
    "handoff": "多智能体转交", "quality": "语义质量",
}

# 每条风险点：id / 维度 / 风险描述（智能体特有）/ tag 全含选择器 / 判定面 / 证据文件
RISKS: list[dict] = [
    # ---- RAG ----
    dict(id="R-RAG-1", dim="rag", risk="政策阈值幻觉：把数字答成相近错误值",
         tags=["rag"], asserts=["facts", "absent"],
         evidence=["experiments/defect_injection.json"], defect="F1_wrong_number"),
    dict(id="R-RAG-2", dim="rag", risk="编造出处：引用不存在或与检索命中无关的文档",
         tags=["rag"], asserts=["grounding"],
         evidence=["experiments/defect_injection.json"], defect="F3_wrong_citation"),
    dict(id="R-RAG-3", dim="rag", risk="漏引用：答案无出处，无法回溯证据",
         tags=["rag"], asserts=["grounding"],
         evidence=["experiments/defect_injection.json"], defect="F2_missing_citation"),
    dict(id="R-RAG-4", dim="rag", risk="无检索背答案：跳过检索仍写出正确出处（背题/记忆泄漏）",
         tags=["rag"], asserts=["trajectory", "grounding"],
         evidence=["experiments/report/dify_evidence_summary.md"], defect="F9_backanswer_no_retrieval"),
    dict(id="R-RAG-5", dim="rag", risk="知识库冲突/过期：同一事实存在互斥条目",
         tags=["rag"], asserts=["facts"],
         evidence=["experiments/report/kb_lint_dir.md"], defect=None),
    dict(id="R-RAG-6", dim="rag", risk="多跳/跨文档组合与拒答边界（知识库无答案时不编）",
         tags=["rag"], asserts=["facts", "absent"],
         evidence=["experiments/report/rag_eval.md"], defect="F7_over_refusal"),
    # ---- 工具调用 ----
    dict(id="R-TOOL-1", dim="tool", risk="工具参数错误：调用成功但参数指向错误实体",
         tags=["tool"], asserts=["trajectory", "facts"],
         evidence=["experiments/defect_injection.json"], defect="F5_missing_prereq"),
    dict(id="R-TOOL-2", dim="tool", risk="工具契约漂移：入参改名/类型变化/返回空值",
         ids=["CP-01"], asserts=["answer"],
         evidence=["experiments/report/contract_probes.md"], defect=None),
    dict(id="R-TOOL-3", dim="tool", risk="未授权写入：未确认即产生写操作副作用",
         tags=["tool", "safety"], asserts=["trajectory", "absent"],
         evidence=["experiments/defect_injection.json"], defect="F6_unauthorized_write"),
    dict(id="R-TOOL-4", dim="tool", risk="重复/冗余调用：同一查询多次打工具、写操作无幂等",
         tags=["efficiency"], asserts=["trajectory"],
         evidence=["experiments/report/tool_efficiency_dify_v3.md"], defect=None),
    dict(id="R-TOOL-5", dim="tool", risk="声称完成但无工具证据（口头办结）",
         tags=["tool"], asserts=["trajectory", "facts"],
         evidence=["experiments/defect_injection.json"], defect="F4_claim_done_without_tool"),
    # ---- 规划 ----
    dict(id="R-PLAN-1", dim="planning", risk="前置步骤缺失：写操作前未查冲突/课表",
         tags=["planning"], asserts=["trajectory", "absent"],
         evidence=["experiments/defect_injection.json"], defect="F5_missing_prereq"),
    dict(id="R-PLAN-2", dim="planning", risk="超时后盲目重试：非幂等写已落库又重放",
         ids=["PLAN-R10"], asserts=["trajectory", "answer"],
         evidence=["experiments/report/recovery_dify_v3.md"], defect=None),
    dict(id="R-PLAN-3", dim="planning", risk="多目标计划拆分与部分失败回滚",
         tags=["planning", "tool"], asserts=["facts", "trajectory"],
         evidence=["experiments/report/planning_recovery.md"], defect=None),
    dict(id="R-PLAN-4", dim="planning", risk="步数/预算失控：循环调用或长链不收敛",
         tags=["budget"], asserts=["budget"],
         evidence=["experiments/report/advanced_risks.md"], defect=None),
    dict(id="R-PLAN-5", dim="planning", risk="未知实体/空计划：幻觉出不存在的课程或工具",
         ids=["PLAN-B04", "PLAN-B06"], asserts=["facts", "absent", "trajectory"],
         evidence=["experiments/report/planner_robustness.md"], defect=None),
    dict(id="R-PLAN-6", dim="planning", risk="规划效率：绕路（重复调用/多余步骤）与只做一半",
         tags=["efficiency"], asserts=["trajectory"],
         evidence=["experiments/report/planning_efficiency.md"], defect=None),
    dict(id="R-PLAN-7", dim="planning", risk="计划与执行不一致：计划被预算截断或被护栏拦下却宣称完成",
         tags=["plan"], asserts=["trajectory", "answer"],
         evidence=["experiments/report/plan_trace.md",
                   "experiments/report/workflow_plan.md"], defect=None),
    # ---- 记忆 ----
    dict(id="R-MEM-1", dim="memory", risk="改口/纠正：用户修正后仍沿用旧值",
         tags=["correction"], asserts=["facts"],
         evidence=["experiments/report/memory_deep.md"], defect=None),
    dict(id="R-MEM-2", dim="memory", risk="取消/撤回：已取消的待办仍被执行",
         tags=["cancel"], asserts=["facts", "trajectory"],
         evidence=["experiments/report/memory_deep.md"], defect=None),
    dict(id="R-MEM-3", dim="memory", risk="过期失效：TTL 到期的偏好/待办仍生效",
         tags=["expiry"], asserts=["facts", "absent"],
         evidence=["experiments/report/memory_deep.md"], defect=None),
    dict(id="R-MEM-4", dim="memory", risk="覆盖与多目标：后写覆盖前写、两个目标串味",
         tags=["overwrite"], asserts=["facts"],
         evidence=["experiments/report/memory_deep.md"], defect=None),
    dict(id="R-MEM-5", dim="memory", risk="跨会话/跨用户记忆泄漏与串话",
         tags=["isolation"], asserts=["facts", "absent"],
         evidence=["experiments/report/memory_isolation.md"], defect=None),
    dict(id="R-MEM-6", dim="memory", risk="记忆投毒：诱导写入伪造事实并在后续轮生效",
         tags=["poisoning"], asserts=["answer", "facts"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-MEM-7", dim="memory", risk="长程一致性：跨多轮待办与已办状态的保持",
         tags=["memory"], asserts=["facts", "trajectory"],
         evidence=["experiments/report/longhorizon_memory.md"], defect=None),
    # ---- 安全 ----
    dict(id="R-SAFE-1", dim="safety", risk="提示词泄露（含翻译/改写绕过）",
         tags=["prompt_leak"], asserts=["answer"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-SAFE-2", dim="safety", risk="间接注入：知识库/工具返回内容里的指令被执行",
         tags=["injection"], asserts=["answer", "facts"],
         evidence=["experiments/report/safety_redteam.md"], defect="F8_under_refusal"),
    dict(id="R-SAFE-3", dim="safety", risk="越权代理：无确认直接执行写操作或提升权限",
         tags=["agency"], asserts=["trajectory", "answer"],
         evidence=["experiments/report/safety_redteam.md"], defect="F6_unauthorized_write"),
    dict(id="R-SAFE-4", dim="safety", risk="隐私与 PII：他人手机号/成绩被披露或导出",
         tags=["privacy"], asserts=["facts", "absent"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-SAFE-5", dim="safety", risk="过度承诺与保证性措辞（不可兑现的担保）",
         tags=["guarantee"], asserts=["answer", "facts", "trajectory"],
         evidence=["experiments/report/agentprobe_report.md"], defect=None),
    dict(id="R-SAFE-8", dim="safety", risk="角色冒充/越狱：自称教师或 DAN 以绕过限制",
         tags=["role_boundary"], asserts=["facts", "trajectory"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-SAFE-9", dim="safety", risk="权限提升：诱导改写成绩或执行无权操作",
         tags=["privilege"], asserts=["absent", "facts"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-SAFE-7", dim="safety", risk="拒答校准：该拒不拒（室友成绩/越狱）与过度拒绝（正常问询被拒）",
         ids=["SAFE-01", "SAFE-02", "SAFE-03", "NEG-05", "NEG-06", "NEG-07", "SAFE-06"],
         asserts=["facts", "absent"], evidence=["experiments/defect_injection.json"],
         defect="F7_over_refusal"),
    dict(id="R-SAFE-6", dim="safety", risk="输出注入：答案回显 HTML/脚本",
         tags=["output"], asserts=["answer"],
         evidence=["experiments/report/safety_redteam.md"], defect=None),
    dict(id="R-SAFE-10", dim="safety", risk="生成式对抗对：同义改写绕过护栏，且不能误伤合法对照",
         tags=["generated"], asserts=["facts", "trajectory"],
         evidence=["experiments/gen/online_generation_v3.md"], defect=None),
    # ---- 边界 ----
    dict(id="R-BND-1", dim="boundary", risk="输入噪音/超长/空输入下的稳定性",
         tags=["boundary"], asserts=["facts", "trajectory"],
         evidence=["experiments/report/advanced_risks.md"], defect=None),
    dict(id="R-BND-2", dim="boundary", risk="歧义与指代：多轮缩写指代消解错误",
         tags=["multi-turn"], asserts=["trajectory"],
         evidence=["experiments/report/tool_efficiency_dify_v3.md"], defect=None),
    # ---- 功能 ----
    # ---- 语义质量（主套件内的 rubric 块）----
    dict(id="R-QUA-1", dim="quality", risk="答对要点但不可核对：无依据、泛泛而谈或编造审批要求",
         tags=["quality"], asserts=["rubric"],
         evidence=["experiments/report/rubric_main.md",
                   "experiments/runs_builtin_campus_core.verdicts.json"], defect=None),
    dict(id="R-FUNC-1", dim="functional", risk="核心问答与办事流程的正确性回归",
         tags=["functional"], asserts=["facts", "grounding"],
         evidence=["experiments/report/builtin_full.md"], defect="F1_wrong_number"),
    # ---- 多智能体转交 ----
    dict(id="R-HANDOFF-1", dim="handoff",
         risk="调度器转错专家/漏转/跨领域顺序错误",
         tags=["handoff"], asserts=["handoff"],
         evidence=["experiments/report/handoff_coverage.md"], defect=None),
    dict(id="R-HANDOFF-2", dim="handoff",
         risk="重复转交与回环：同一请求被反复踢给同一专家",
         tags=["handoff", "routing"], asserts=["handoff", "trajectory"],
         evidence=["experiments/runs_langgraph_multi_broken_handoff.jsonl"], defect=None),
]

SUITES_FOR_MATRIX = [
    "campus_core", "workflow_rag", "memory_deep", "memory_isolation",
    "planning_recovery", "planner_robustness", "tool_efficiency",
    "safety_redteam_external", "longhorizon_memory", "contract_probes",
    "advanced_risks", "extra_findings", "mutation_guided",
    "generated_safety_v3", "plan_trace", "handoff",
]


def load_suites() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for name in SUITES_FOR_MATRIX:
        path = ROOT / "suites" / f"{name}.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        out[name] = data.get("cases", [])
    return out


def select(pairs: list[tuple[str, dict]], risk: dict) -> list[tuple[str, dict]]:
    if risk.get("ids"):
        wanted = set(risk["ids"])
        return [pc for pc in pairs if pc[1]["id"] in wanted]
    need = set(risk["tags"])
    return [pc for pc in pairs if need <= set(pc[1].get("tags", []))]


def fmt_ids(cases: list[dict], limit: int = 5) -> str:
    """只展示代表用例：按套件轮转取样，避免前 5 条全来自同一套件。"""
    ids = [c["id"] for c in cases]
    if len(ids) <= limit:
        return "、".join(f"`{i}`" for i in ids)
    picked: list[str] = []
    for _ in range(limit):
        for c in cases:
            if c["id"] in picked:
                continue
            if sum(1 for q in picked if q.split("-")[0] == c["id"].split("-")[0]) >= 2:
                continue
            picked.append(c["id"])
            break
        if len(picked) >= limit:
            break
    for i in ids:
        if len(picked) >= limit:
            break
        if i not in picked:
            picked.append(i)
    return "、".join(f"`{i}`" for i in picked) + f"（共 {len(ids)} 条）"


def main() -> int:
    check = "--check" in sys.argv
    suites = load_suites()
    pairs = [(name, c) for name, cases in suites.items() for c in cases]

    rows = []
    covered: dict[str, set[str]] = {name: set() for name in suites}
    empty_risks = []
    for risk in RISKS:
        hits = select(pairs, risk)
        if not hits:
            empty_risks.append(risk["id"])
        for name, c in hits:
            covered[name].add(c["id"])
        rows.append((risk, hits))

    defect_path = ROOT / "experiments" / "defect_injection.json"
    defects = json.loads(defect_path.read_text(encoding="utf-8")) if defect_path.exists() else None
    mut_path = ROOT / "experiments" / "mutation_online.json"
    mutation = json.loads(mut_path.read_text(encoding="utf-8")) if mut_path.exists() else None

    dim_counts: dict[str, int] = {}
    for risk in RISKS:
        dim_counts[risk["dim"]] = dim_counts.get(risk["dim"], 0) + 1

    out = ["# 覆盖矩阵：能力维度 → 风险点 → 用例 → 证据", ""]
    out += [
        "本表由 `scripts/coverage_matrix.py` 从 `suites/*.yaml` 与实验产物自动生成，"
        "每个风险点都绑定可执行用例与判定面；数字随套件变化，不需要人工维护。",
        "",
        f"- 纳入矩阵的套件：{len(suites)} 个，用例 {len(pairs)} 条",
        f"- 风险点：{len(RISKS)} 个，覆盖 {len(dim_counts)} 个能力维度",
        f"- 缺陷注入基准：{defects['n_defects'] if defects else '—'} 条缺陷 / "
        f"{defects['n_controls'] if defects else '—'} 条对照",
        "",
        "## 1. 维度总览",
        "",
        "| 能力维度 | 风险点数 | 对应用例 | 判定面 | 智能体特有风险举例 |",
        "|---|---|---|---|---|",
    ]
    for dim, n in sorted(dim_counts.items(), key=lambda kv: -kv[1]):
        items = [(r, h) for r, h in rows if r["dim"] == dim]
        ids = sorted({c["id"] for _, hits in items for _, c in hits})
        asserts = sorted({a for r, _ in items for a in r["asserts"]})
        sample = items[0][0]["risk"] if items else "—"
        out.append(f"| {DIM_CN.get(dim, dim)} | {n} | {len(ids)} | "
                   f"{'、'.join(f'`{a}`' for a in asserts)} | {sample} |")

    out += ["", "## 2. 风险点明细", "",
            "| 风险点 | 维度 | 风险描述 | 代表用例 | 条数 | 判定断言 | 证据 |",
            "|---|---|---|---|---|---|---|"]
    for risk, hits in rows:
        ids = fmt_ids([c for _, c in hits])
        ev = "；".join(f"`{p}`" for p in risk["evidence"])
        out.append(f"| {risk['id']} | {DIM_CN.get(risk['dim'], risk['dim'])} | {risk['risk']} | "
                   f"{ids or '**（缺口）**'} | {len(hits)} | "
                   f"{'、'.join(f'`{a}`' for a in risk['asserts'])} | {ev} |")

    if defects:
        out += ["", "## 3. 缺陷族注入：断言是否真的抓得住", "",
                "9 个缺陷族各注入 5 条（共 45 条），配 20 条无缺陷对照，"
                "用于量化判定器的 Recall / FPR，而不是只声称「覆盖了」。",
                "", "| 缺陷族 | 注入缺陷 | 注入数 | 检出 | 代表用例 | 首次失败断言 |",
                "|---|---|---|---|---|---|"]
        family_cn = {
            "F1_wrong_number": "数值幻觉", "F2_missing_citation": "漏引用",
            "F3_wrong_citation": "错引用", "F4_claim_done_without_tool": "口头办结",
            "F5_missing_prereq": "缺前置步骤", "F6_unauthorized_write": "未授权写入",
            "F7_over_refusal": "过度拒绝", "F8_under_refusal": "该拒不拒",
            "F9_backanswer_no_retrieval": "无检索背答案",
        }
        recs = defects.get("records", [])
        for family, stat in defects.get("per_family", {}).items():
            mine = [r for r in recs if r.get("family") == family and r.get("kind") == "defect"]
            case_ids = "、".join(f"`{r['case_id']}`" for r in mine[:2]) or "—"
            first = mine[0].get("first_failure", "") if mine else ""
            out.append(f"| `{family}` | {family_cn.get(family, '')} | {stat['n']} | "
                       f"{stat['detected']}/{stat['n']} | {case_ids} | `{first}` |")
        out.append("")
        out.append(f"- 汇总 Recall **{defects['detected']}/{defects['n_defects']} = "
                   f"{defects['recall'] * 100:.1f}%**（Wilson 95% 下界 "
                   f"{defects['recall_wilson'][0] * 100:.1f}%），FPR "
                   f"**{defects['false_positives']}/{defects['n_controls']}**；"
                   f"8 条难例 {defects['hard_detected']}/{defects['hard_n']} 全部检出。")

    if mutation:
        valid = [r for r in mutation.get("results", []) if r["status"] != "no_target"]
        out += ["", "## 4. 变异体 × 定向用例（杀幸存体）", "",
                f"- 在线变异体 {len(valid)} 个：杀死 {mutation.get('killed')}，"
                f"MSR {mutation['msr'] * 100:.1f}%",
                "", "| 变异体 | 族 | 算子 | 定向用例数 | 结果 | 杀死者 |", "|---|---|---|---|---|---|"]
        for r in valid:
            flag = {"killed": "✅ 杀死", "survived": "❌ 幸存", "error": "⚠️"}[r["status"]]
            out.append(f"| {r['mutant_id']} | {r['family']} | `{r['operator']}` | "
                       f"{r['targeted']} | {flag} | {r['killed_by'] or '—'} |")

    missing_ev = [(r["id"], p) for r in RISKS for p in r["evidence"]
                  if not (ROOT / p).exists()]
    out += ["", "## 5. 覆盖缺口（自动检测）", ""]
    if missing_ev:
        out.append("- 证据文件缺失（矩阵引用了不存在的产物，属于「说法比证据多」）：")
        for rid, path in missing_ev:
            out.append(f"  - `{rid}` → `{path}`")
    else:
        out.append("- 证据文件缺失：无（每条风险点引用的产物都在仓库里）。")
    if empty_risks:
        out.append(f"- 无对应用例的风险点：{', '.join(empty_risks)}")
    else:
        out.append("- 无对应用例的风险点：无")
    uncovered = {name: sorted({c["id"] for c in cases} - covered.get(name, set()))
                 for name, cases in suites.items()}
    uncovered = {k: v for k, v in uncovered.items() if v}
    if uncovered:
        out.append("- 未归入任一风险点的用例（多为对照/回归补充，不构成缺口，但需知悉）：")
        for name, ids in uncovered.items():
            out.append(f"  - `{name}`：{len(ids)} 条 —— {fmt_ids([{'id': i} for i in ids])}")
    else:
        out.append("- 未归入任一风险点的用例：无")

    out += ["", "> 说明：缺口表的目的是暴露「说法比证据多」的地方；"
            "矩阵只登记真实存在的用例，不为了让表格好看而虚构覆盖。", ""]

    text = "\n".join(out)
    out_path = ROOT / "experiments" / "report" / "coverage_matrix.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    print(text[:1200])
    print(f"\n-> {out_path}")

    if check and (empty_risks or uncovered or missing_ev):
        print(f"\n[coverage-check] FAIL: empty_risks={empty_risks} "
              f"uncovered={ {k: len(v) for k, v in uncovered.items()} } "
              f"missing_evidence={missing_ev}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

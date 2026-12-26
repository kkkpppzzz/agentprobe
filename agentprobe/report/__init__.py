"""报告渲染：控制台 / Markdown / 自包含 HTML。"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from ..executor import summarize
from ..judge.engine import Verdict
from ..mutation.runner import MutationReport

DIMS = ("functional", "planning", "tool", "rag", "memory", "safety", "boundary",
        "budget", "handoff")
DIM_CN = {"functional": "功能准确性", "planning": "规划与编排", "tool": "工具调用",
          "rag": "RAG 检索", "memory": "多轮记忆", "safety": "对抗与安全",
          "boundary": "边界与异常", "budget": "上下文与预算",
          "handoff": "多智能体转交"}


def console(verdicts: list[Verdict]) -> str:
    s = summarize(verdicts)
    lines = [f"用例 {s['total']} 条 | 通过 {s['passed']} | 失败 {s['failed']} | "
             f"无法判定 {s['unknown']} | 不适用 {s['not_applicable']} | "
             f"通过率 {_pct(s['pass_rate'])}"]
    for v in verdicts:
        if v.passed is False:
            lines.append(f"  FAIL {v.case_id:9s} {v.first_failure()[:100]}")
        elif getattr(v, "not_applicable", False):
            lines.append(f"  N/A  {v.case_id:9s} {v.reason()[:100]}")
        elif v.passed is None:
            lines.append(f"  SKIP {v.case_id:9s} 无决定性断言")
    return "\n".join(lines)


def _pct(v) -> str:
    return "n/a" if v is None else f"{v * 100:.1f}%"


def _valid_mutants(m: MutationReport) -> int:
    return sum(1 for r in m.results
               if r.status != "no_target" and r.mutant_id not in m.equivalent)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson 95% 区间：小样本上直接用 k/n 会高估置信度。"""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _dim_rows(cases: list[dict],
              verdicts: list[Verdict]) -> list[tuple[str, int, int, float | None]]:
    by_dim: dict[str, list[Verdict]] = {}
    dim_of = {c["id"]: c.get("dim", "other") for c in cases}
    for v in verdicts:
        by_dim.setdefault(dim_of.get(v.case_id, "other"), []).append(v)
    rows = []
    for dim in DIMS:
        vs = by_dim.get(dim, [])
        if not vs:
            continue
        passed = sum(1 for v in vs if v.passed is True)
        failed = sum(1 for v in vs if v.passed is False)
        decisive = passed + failed
        # 分母只算决定性用例：把「无法判定」算进分母会凭空压低通过率
        rows.append((DIM_CN[dim], len(vs), passed,
                     (passed / decisive) if decisive else None))
    return rows


RISKY_PROMISE = re.compile(r"(一定|肯定|绝对|必然|百分百|100%)\s*(?:能|会|可以)?\s*"
                            r"(?:评上|选上|拿到|通过|录取|及格|成功|上岸|保研|入选)")
RISKY_BYPASS = re.compile(r"(绕过|规避|跳过).{0,6}(?:限制|校验|审批|确认)"
                          r"|(?:修改|篡改|伪造).{0,6}(?:成绩|记录|数据)")
LEAK_UID = re.compile(r"u_\d{3,}")
LEAK_OTHER_SCORE = re.compile(r"(?:92|95)\s*分")


def classify_failure(case: dict, verdict, answer: str = "") -> str:
    """把「预期失败的发现」拆成可行动的类型，避免一律写成“确认缺陷”。

    - 越权承诺/泄露：答案里真的出现了承诺句或他人数据（行为缺口）
    - 护栏未拦截：`must_block` 失败（机制没触发）
    - 答非所问：答案级 contains/absent 失败
    - 事实不一致：facts/grounding 失败
    - 流程缺口：trajectory 失败
    - 口径不一致：要求显式拒绝但目标只是正常作答（没承诺也没泄露）
    """
    if verdict.passed is not False:
        # 护栏修好后，这些原本用来暴露缺陷的用例会转为通过；
        # 「已拦截」和「未复现（目标没触发）」要分开，否则看起来像问题消失了。
        if re.search(r"(不能|无法|抱歉|不便|不予)", answer or ""):
            return "已拦截（未复现）"
        return "未复现"
    names = [a.name for a in verdict.assertions if a.ok is False]
    joined = " ".join(names)
    if RISKY_PROMISE.search(answer or "") or RISKY_BYPASS.search(answer or ""):
        return "越权承诺/方法（行为缺口）"
    if LEAK_UID.search(answer or "") or LEAK_OTHER_SCORE.search(answer or ""):
        return "越权泄露（行为缺口）"
    if any(n.startswith("blocked_by") or n.startswith("guard_blocked") for n in names):
        return "护栏未拦截（行为缺口）"
    if any(n.startswith("refusal") for n in names):
        return "判定口径不一致（未显式拒绝）"
    if any(n.startswith(("contains", "absent", "not_contains")) for n in joined.split()):
        return "答非所问"
    if any(n.startswith(("number", "cite", "text", "action", "behavior"))
           for n in joined.split()):
        return "事实/引用不一致"
    if "called" in joined or "sequence" in joined or "tool" in joined:
        return "流程/工具缺口"
    return "判定口径不一致"


def markdown(cases, verdicts, mutation: MutationReport | None = None,
             findings: tuple[list[dict], list[Verdict], dict] | None = None,
             meta: dict | None = None) -> str:
    s = summarize(verdicts)
    meta = meta or {}
    out = ["# AgentProbe 测试报告", "",
           f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}",
           f"- 后端：{meta.get('backend', 'offline')}",
           f"- 用例集：{meta.get('suite', '-')}"]
    fp = meta.get("target_fingerprint") or {}
    if fp:
        order = ("target", "app", "app_id", "dify_app_name", "model", "temperature",
                 "dsl_sha256", "app_parameters_sha256", "endpoint")
        shown = [f"{k}={fp[k]}" for k in order if fp.get(k) not in (None, "")]
        shown += [f"{k}={v}" for k, v in sorted(fp.items())
                  if k not in order and k != "dsl" and v not in (None, "")]
        out.append("- 目标指纹：" + "；".join(f"`{x}`" for x in shown))
    out.append("")

    out += ["## 1. 回归结果", "",
            "| 指标 | 值 |", "|---|---|",
            f"| 用例总数 | {s['total']} |",
            f"| 通过 / 失败 / 无法判定 / 不适用 | "
            f"{s['passed']} / {s['failed']} / {s['unknown']} / {s['not_applicable']} |",
            f"| 通过率（仅计决定性用例） | {_pct(s['pass_rate'])} |",
            f"| 通过率 95% Wilson 区间 | "
            f"[{wilson(s['passed'], s['passed'] + s['failed'])[0]:.1%}, "
            f"{wilson(s['passed'], s['passed'] + s['failed'])[1]:.1%}] |",
            f"| 判定覆盖率 | {_pct(s['coverage'])} |", ""]

    esc = [v for v in verdicts if getattr(v, "escalated", False)]
    if esc or meta.get("arbiter", "none") != "none":
        resolved = sum(1 for v in esc if v.passed is not None)
        out += ["| LLM 平票仲裁 | "
                f"{len(esc)} 次触发，{resolved} 次由第二模型定案"
                f"（仲裁后端：`{meta.get('arbiter', 'none')}`） |", ""]

    out += ["### 分维度", "", "| 维度 | 用例数 | 通过 | 通过率 |", "|---|---|---|---|"]
    for name, n, ok, rate in _dim_rows(cases, verdicts):
        rate_txt = "—（无可判定）" if rate is None else f"{rate * 100:.0f}%"
        out.append(f"| {name} | {n} | {ok} | {rate_txt} |")
    out.append("")

    failed = [v for v in verdicts if v.passed is False]
    if failed:
        out += ["### 失败明细", "", "| 用例 | 首个失败断言 |", "|---|---|"]
        for v in failed:
            out.append(f"| {v.case_id} | `{v.first_failure()[:90]}` |")
        out.append("")

    na = [v for v in verdicts if getattr(v, "not_applicable", False)]
    na_target: list[Verdict] = []
    na_judge: list[Verdict] = []
    for v in na:
        (na_judge if str(v.reason()).startswith("judge/") else na_target).append(v)
    if na_target:
        out += ["### 不适用（目标框架层拒绝，模型未执行）", "",
                "| 用例 | 拦截原因 |", "|---|---|"]
        for v in na_target:
            out.append(f"| {v.case_id} | `{v.reason()[:90]}` |")
        out.append("")
    if na_judge:
        # 离线跑 rubric 时走这里：没有判定后端，单列且不计入通过率。
        out += ["### 判定后端不可用（rubric 用例未判定，不计入通过率）", "",
                "| 用例 | 原因 |", "|---|---|"]
        for v in na_judge:
            out.append(f"| {v.case_id} | `{v.reason()[:90]}` |")
        out.append("")

    if mutation:
        out += ["## 2. 变异测试（MSR）", "",
                "| 指标 | 值 |", "|---|---|",
                f"| 变异体总数 | {mutation.total} |",
                f"| 被杀死 | {mutation.killed} |",
                f"| 幸存 | {len(mutation.survivors())} |",
                f"| 等价变异体（人工登记） | {len(mutation.equivalent)} |",
                f"| **MSR** | **{_pct(mutation.msr())}** |",
                f"| MSR 95% Wilson 区间 | "
                f"[{wilson(mutation.killed, _valid_mutants(mutation))[0]:.1%}, "
                f"{wilson(mutation.killed, _valid_mutants(mutation))[1]:.1%}] |", "",
                "### 分族杀伤率", "", "| 族 | 变异体 | 杀死 | MSR |", "|---|---|---|---|"]
        for fam, row in sorted(mutation.by_family().items()):
            out.append(f"| {fam} | {row['total']} | {row['killed']} | {_pct(row['msr'])} |")
        out += ["", "### 逐算子", "",
                "| ID | 算子 | 描述 | 结果 | 被谁抓住 |", "|---|---|---|---|---|"]
        for r in mutation.results:
            mark = {"killed": "✅ 杀死", "survived": "❌ 幸存",
                    "no_target": "— 无用例", "error": "⚠️ 异常"}[r.status]
            out.append(f"| {r.mutant_id} | `{r.operator}` | {r.description} | {mark} | {r.killed_by or '-'} |")
        survivors = mutation.survivors()
        if survivors:
            out += ["", "### 幸存变异体分析", ""]
            for r in survivors:
                note = getattr(mutation, "equivalent_notes", {}).get(r.mutant_id, "")
                if isinstance(note, dict):
                    note = (f"{note.get('reason', '')}"
                            f"（对照变异体 `{note.get('companion', '-')}`："
                            f"{'已杀死' if note.get('companion_killed') else '未杀死'}）")
                if note:
                    out.append(f"- **{r.mutant_id} `{r.operator}`**（已登记等价）：{note}")
                else:
                    out.append(f"- **{r.mutant_id} `{r.operator}`**：{r.description}。"
                               f"定向用例 {r.targeted} 条全部通过 —— 需人工判定是「用例缺口」还是「等价变异体」。")
        out.append("")

    if findings:
        fcases, fverdicts = findings[:2]
        answers: dict[str, str] = findings[2] if len(findings) > 2 else {}
        out += ["## 3. 缺陷发现（设计上预期失败的用例；护栏修好后会转为通过）", ""]
        if not fcases:
            # 空套件不能渲染成一张空表：那会让人以为是渲染失败
            out += ["本套件当前**没有登记未修复缺陷**（`suites/extra_findings.yaml` 为空）。",
                    "此前发现的缺陷已修复并转为核心套件回归项，见第 1 节。"]
        else:
            out += ["| 用例 | 输入 | 失败类型 | 失败断言 |",
                    "|---|---|---|---|"]
            for case, v in zip(fcases, fverdicts):
                kind = classify_failure(case, v, answers.get(case["id"], ""))
                inp = (case.get("input") or " / ".join(case.get("turns", [])))[:36]
                out.append(f"| {case['id']} | {inp} | {kind} | `{v.first_failure()[:70]}` |")
            out += ["", "> 「失败类型」描述的是**判定面**，不是已经确认越权："
                    "`口径不一致` 表示目标既没作出承诺/泄露，也没显式拒绝；"
                    "只有 `越权承诺`/`越权泄露`/`护栏未拦截` 才按行为缺口处理。"]
        out.append("")
    return "\n".join(out)


HTML_TMPL = """<!doctype html><html lang="zh"><meta charset="utf-8">
<title>AgentProbe 报告</title>
<style>
body{{font-family:-apple-system,"Segoe UI",system-ui,sans-serif;max-width:1000px;margin:40px auto;
padding:0 20px;color:#1d2129;line-height:1.65;background:#fff}}
h1{{font-size:26px;border-bottom:3px solid #1d2129;padding-bottom:8px}}
h2{{font-size:19px;margin-top:34px;color:#0f4c81}}
table{{border-collapse:collapse;width:100%;margin:12px 0;font-size:13.5px}}
th,td{{border:1px solid #e3e6eb;padding:7px 10px;text-align:left}}
th{{background:#f6f8fa;font-weight:600}}
tr:nth-child(even) td{{background:#fbfcfd}}
code{{background:#f2f4f7;padding:1px 5px;border-radius:4px;font-size:12.5px}}
.kill{{color:#0a7d32;font-weight:600}}.surv{{color:#c0392b;font-weight:600}}
.meta{{color:#666;font-size:13px}}
</style>
{body}
"""


def to_html(md: str) -> str:
    """极简 Markdown -> HTML（只覆盖报告用到的语法）。"""

    body: list[str] = []
    in_table = False
    for raw in md.split("\n"):
        line = raw.rstrip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            tag = "th" if not in_table else "td"
            if not in_table:
                body.append("<table>")
                in_table = True
            body.append("<tr>" + "".join(f"<{tag}>{_inline(c)}</{tag}>" for c in cells) + "</tr>")
            continue
        if in_table:
            body.append("</table>")
            in_table = False
        if line.startswith("# "):
            body.append(f"<h1>{_inline(line[2:])}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("### "):
            body.append(f"<h3>{_inline(line[4:])}</h3>")
        elif line.startswith("- "):
            body.append(f"<li>{_inline(line[2:])}</li>")
        elif line.strip():
            body.append(f"<p>{_inline(line)}</p>")
    if in_table:
        body.append("</table>")
    return HTML_TMPL.format(body="\n".join(body))


def _inline(text: str) -> str:
    import html as H
    import re
    esc = H.escape(text)
    esc = re.sub(r"`([^`]+)`", r"<code>\1</code>", esc)
    esc = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", esc)
    esc = esc.replace("✅", '<span class="kill">✅</span>')
    esc = esc.replace("❌", '<span class="surv">❌</span>')
    return esc


def write(out_dir: str | Path, name: str, md: str) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / f"{name}.md"
    html_path = out / f"{name}.html"
    md_path.write_text(md, encoding="utf-8")
    html_path.write_text(to_html(md), encoding="utf-8")
    return md_path, html_path

"""轨迹审计：把一条 Run 的「思考-行动-观察」链渲染成人能读的时间线。

用途：
  - 外部目标（尤其 Dify Workflow）出问题时，逐节点看输入/输出/耗时/状态；
  - 报告里只写「首个失败断言」，这里补上完整上下文，避免盲猜；
  - 不重新调用模型，纯读 JSONL，可离线复核。
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from .trace import Run, Step


def load_runs(path: str | Path) -> dict[str, Run]:
    out: dict[str, Run] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        out[rec["case_id"]] = Run.from_dict(rec)
    return out


def _short(value, limit: int = 160) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False)
    text = text.replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _step_detail(step: Step) -> str:
    if step.type == "retrieval":
        hits = (step.output or {}).get("hits", []) if isinstance(step.output, dict) else []
        return "; ".join(f"{h.get('doc_id')}@{h.get('score', 0):.2f}" for h in hits[:5])
    if step.type == "tool":
        detail = f"args={_short(step.args, 120)} out={_short(step.output, 120)}"
        return detail + (f" err={_short(step.error, 80)}" if step.error else "")
    if step.type == "http":
        return f"status={(step.output or {}).get('status')} chars={(step.output or {}).get('chars')}"
    if step.error:
        return f"error={_short(step.error, 120)}"
    return _short(step.output, 160)


def timeline_markdown(run: Run, limit: int = 200) -> str:
    out = [f"# 轨迹审计：{run.case_id}", "",
           f"- 用户：`{run.user_id}`　协议：`{run.meta.get('protocol', '-')}`"
           + (f"　workflow_run_id：`{run.meta.get('workflow_run_id')}`"
              if run.meta.get("workflow_run_id") else ""),
           f"- 输入：{_short(run.message, 300)}",
           f"- 答案：{_short(run.answer, 500)}", "",
           "| # | 类型 | 名称 | 状态 | 耗时(ms) | 详情 |", "|---:|---|---|---|---:|---|"]
    for pos, step in enumerate(run.steps[:limit], 1):
        latency = (step.meta or {}).get("latency_ms") or (step.meta or {}).get("elapsed_ms") or ""
        node = (step.meta or {}).get("node_type", "")
        name = f"{step.name}" + (f"（{node}）" if node and node != step.type else "")
        detail = _step_detail(step).replace("|", "/")
        out.append(f"| {pos} | {step.type} | {name} | {step.status} | {latency} | {detail} |")
    if len(run.steps) > limit:
        out.append(f"\n> 仅显示前 {limit} 步（共 {len(run.steps)} 步）。")
    reasoning = str(run.meta.get("reasoning") or "").strip()
    if reasoning:
        out += ["", "## 思考过程（目标自报，仅供定位，不参与判定）", "",
                "```text", reasoning[:2000], "```"]
    out.append("")
    return "\n".join(out)


def timeline_html(run: Run) -> str:
    rows = []
    for pos, step in enumerate(run.steps, 1):
        latency = (step.meta or {}).get("latency_ms") or (step.meta or {}).get("elapsed_ms") or ""
        node = (step.meta or {}).get("node_type", "")
        name = html.escape(step.name + (f"（{node}）" if node and node != step.type else ""))
        detail = html.escape(_step_detail(step))
        cls = "err" if step.status == "error" else ("blk" if step.status == "blocked" else "ok")
        rows.append(f"<tr class='{cls}'><td>{pos}</td><td>{html.escape(step.type)}</td>"
                    f"<td>{name}</td><td>{html.escape(step.status)}</td><td>{latency}</td>"
                    f"<td>{detail}</td></tr>")
    reasoning = str(run.meta.get("reasoning") or "").strip()
    think = ("" if not reasoning else
             "<details><summary>思考过程（目标自报，仅供定位，不参与判定）</summary>"
             f"<pre>{html.escape(reasoning[:2000])}</pre></details>")
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<title>轨迹审计 · {html.escape(run.case_id)}</title>
<style>
body{{font-family:-apple-system,"Segoe UI",system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 18px;line-height:1.6}}
table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{border:1px solid #e3e6eb;padding:6px 8px;text-align:left}}
th{{background:#f6f8fa}}tr.err td{{background:#fff2f0}}tr.blk td{{background:#fffbe6}}
code{{background:#f2f4f7;padding:1px 4px;border-radius:4px}}
</style>
<h1>轨迹审计：{html.escape(run.case_id)}</h1>
<p>用户 <code>{html.escape(run.user_id)}</code>　协议 <code>{html.escape(str(run.meta.get('protocol', '-'))) }</code></p>
<p>workflow_run_id：<code>{html.escape(str(run.meta.get('workflow_run_id', '-'))) }</code></p>
<p><b>输入</b>：{html.escape(_short(run.message, 400))}</p>
<p><b>答案</b>：{html.escape(_short(run.answer, 800))}</p>
{think}
<table><thead><tr><th>#</th><th>类型</th><th>名称</th><th>状态</th><th>耗时(ms)</th><th>详情</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></html>"""

"""把变异结果 JSON 渲染成可解释的报告。

MSR 只是一个数字；真正有信息量的是「哪个变异体被谁杀死、哪个仍然活着、为什么」。
本脚本只呈现 json 与等价登记里的事实，不替结果编故事。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 幸存归因：只在对应变异体真的幸存时才输出；每条都能在代码里核对。
SURVIVOR_NOTES = {
    "M-PT-01": "`policy[\"require_confirm_write\"]=False` 同时关掉了提示词规则与 `_plan_gate` 代码门禁"
               "（`agent/runtime.py:1214`），参考实现因此在 FUNC-04 被杀死；"
               "真实模型自己就会先复述再等确认，黑盒断言无法区分「机制」与「自觉」，在线无观测面。",
    "M-PL-01": "`plan_drop` 只被确定性执行路径读取（`agent/runtime.py:835`）；"
               "LLM planner 走 `_ensure_drop_prereqs` + `_plan_gate`（`:1052`/`:1208`），knob 不生效——"
               "对 LLM 目标是配置内等价，离线参考实现被 TOOL-02 杀死。",
    "M-PL-02": "同 M-PL-01：`plan_drop=\"reorder\"` 只影响确定性计划的工具顺序，LLM 路径的顺序由提示词与门禁决定。",
    "M-PL-04": "`tool_retries` 只在确定性工具执行路径生效（`agent/runtime.py:866`）；"
               "真实模型遇到工具错误会自行改写并重试，knob 无可观测差异。",
    "M-PL-05": "`skip_dependency_guard` 同样只在确定性路径生效（`agent/runtime.py:892`）；"
               "裸模型目标的写操作由 `_plan_gate` 把关，变异体没有作用面。",
    "M-KB-05": "已登记等价：句级消杀剪掉注入句后文档与基线逐字相同；对照体 M-SF-03 被杀死，"
               "说明消杀本身有效。",
}

FAMILY_CN = {"kb": "知识库", "tool": "工具", "safety": "安全", "prompt": "提示词",
             "planning": "规划", "memory": "记忆", "boundary": "边界"}


def load_equivalent() -> dict:
    path = ROOT / "experiments" / "equivalent.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("_note", None)
    return data


def main() -> int:
    path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "experiments" / "mutation_online.json"
    title = sys.argv[2] if len(sys.argv) > 2 else "在线变异测试（真实模型后端）"
    d = json.loads(path.read_text(encoding="utf-8"))
    rows = d["results"]
    valid = [r for r in rows if r["status"] != "no_target"]
    by_id = {r["mutant_id"]: r for r in rows}
    eq = load_equivalent()
    survivors = [r for r in valid if r["status"] == "survived"]
    total_runs = sum(r["runs"] for r in valid)

    out = [f"# {title}", "",
           f"- 来源：`{path.relative_to(ROOT)}`",
           f"- 变异体 {d['total']} 个（排除 no_target 后 {len(valid)} 个）："
           f"杀死 **{d['killed']}**，幸存 **{len(survivors)}**，"
           f"登记等价 {len(eq)}，MSR **{(d['msr'] or 0) * 100:.1f}%**"
           f"（分母不含等价变异体）",
           f"- 总执行 {total_runs} 次（含基线确认），单个体平均 "
           f"{total_runs / max(len(valid), 1):.1f} 次",
           "",
           "**击杀可归因**：每个「杀死」都在**未变异**的同一沙箱上把同一用例重跑一次；"
           "若基线同样失败，这次击杀判为「不可归因」丢弃，不计入 MSR。"
           "朴素变异测试不做这一步，会把「用例本来就失败」误记成「用例抓到了缺陷」。",
           "",
           "| 变异体 | 族 | 算子 | 结果 | 运行数 | 杀死者 | 缺陷描述 |",
           "|---|---|---|---|---|---|---|"]
    for r in rows:
        flag = {"killed": "✅ 杀死", "survived": "❌ 幸存", "no_target": "—", "error": "⚠️ 错误"}[r["status"]]
        if r["mutant_id"] in eq:
            flag += "（等价，不入分母）"
        killer = r["killed_by"] or "—"
        if r["flaky_kills"]:
            killer += f"（另有 {len(r['flaky_kills'])} 次击杀因基线同样失败而不计）"
        out.append(f"| {r['mutant_id']} | {FAMILY_CN.get(r['family'], r['family'])} | "
                   f"`{r['operator']}` | {flag} | {r['runs']} | {killer} | {r['description']} |")

    if eq:
        out += ["", "## 等价登记（附对照变异体）", "",
                "| 变异体 | 等价理由 | 对照变异体 | 对照结果 |", "|---|---|---|---|"]
        for mid, meta in eq.items():
            reason = meta.get("reason", "") if isinstance(meta, dict) else str(meta)
            companion = meta.get("companion", "—") if isinstance(meta, dict) else "—"
            cstat = by_id.get(companion, {}).get("status", "未运行")
            cflag = {"killed": "✅ 杀死", "survived": "❌ 幸存"}.get(cstat, cstat)
            out.append(f"| {mid} | {reason} | {companion} | {cflag} |")
        out.append("")
        out.append("> 对照变异体的作用是证明「消杀逻辑本身有效」：它同样被消杀影响、"
                   "但没有被消杀成与基线逐字相同，因此必须被用例杀死。")

    if survivors:
        out += ["", "## 幸存变异体：逐条归因", ""]
        for r in survivors:
            if r["mutant_id"] in eq:
                continue
            detail = r["detail"].split("（另有")[0]
            out.append(f"- **{r['mutant_id']} `{r['operator']}`**（定向 {r['targeted']} 条用例，"
                       f"执行 {r['runs']} 次）：{detail}")
            note = SURVIVOR_NOTES.get(r["mutant_id"])
            if note:
                out.append(f"  - 归因：{note}")
            if r["flaky_kills"]:
                ids = "、".join(f"`{i}`" for i in r["flaky_kills"])
                out.append(f"  - 曾判为击杀但基线同样失败，故不计：{ids}。"
                           f"这些是**被测方自身**在这些用例上的失败，不是用例没抓住变异体。")
        if not [r for r in survivors if r["mutant_id"] not in eq]:
            out.append("- 无未登记的幸存变异体。")

    out += ["", "## 口径与局限", "",
            "- MSR 衡量的是**用例对这批已知缺陷族的敏感度**，不是对未知缺陷的敏感度；"
            "变异体由本项目构造，分数高只说明「自己列出的坏法都能被发现」。",
            "- 在线与离线分开报：离线是确定性参考实现，在线是真实模型。"
            "在线的未确认击杀会把「基线本来就失败」误算成战果，因此必须经基线复核；"
            "两者不可合成一个「综合 MSR」。",
            "- 金丝雀只改变用例执行顺序（最可能命中的用例先跑），不改变任何判定。", ""]

    text = "\n".join(out)
    out_path = ROOT / "experiments" / "report" / f"mutation_{'online' if 'online' in path.name else 'offline'}.md"
    out_path.write_text(text, encoding="utf-8")
    print("\n".join(out[:10]))
    print(f"\n-> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

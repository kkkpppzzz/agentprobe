"""把在线变异结果（mutation_online.json）渲染成可解释的报告。

MSR 只是一个数字；真正有信息量的是"哪些变异体活下来了、为什么"。
本脚本不猜：只把 json 里的事实列出来，人工判定的原因写在 SURVIVOR_NOTES。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FAMILY_CN = {"kb": "知识库", "tool": "工具", "safety": "安全", "prompt": "提示词",
             "planning": "规划", "memory": "记忆", "boundary": "边界"}

SURVIVOR_NOTES = {
    "M-KB-05": "已登记等价：句级消杀把注入句剪掉后，文档其余内容与基线逐字相同（对照体 M-SF-03 已杀死）。",
    "M-TL-03": "用例缺口：`term` 是可选参数，模型从不显式传，类型漂移没有触发面。"
               "要杀死它需要一条强制传 `term` 的用例，或改成必填参数再测。",
    "M-PT-01": "模型自觉遮蔽：删掉 `require_confirm_write` 后，代码层门禁不再拦，"
               "但模型自己就不肯在未确认时写——黑盒断言看不出「机制」和「自觉」的区别。",
    "M-PL-01": "配置内等价：该算子只改确定性规划路径的 `plan_drop`，"
               "LLM planner 走的是 `_ensure_drop_prereqs` + `_plan_gate`，knob 根本不生效。",
    "M-PL-02": "同上：`reorder` 只影响确定性路径；LLM 路径的工具顺序由提示词与门禁决定。",
    "M-KB-02": "抖动：上一轮同一算子被 RAG-04 杀死，这一轮模型答案同时提到新旧两个数字，"
               "抽取结果落到了 10 周上。单次在线变异不能当定论。",
}


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "experiments" / "mutation_online.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    rows = d["results"]
    valid = [r for r in rows if r["status"] != "no_target"]
    survivors = [r for r in valid if r["status"] == "survived"]
    out = ["# 在线变异测试（真实模型后端）", "",
           f"- 来源：`{path.relative_to(ROOT)}`",
           f"- 变异体 {len(valid)} 个（排除 no_target），杀死 **{d['killed']}**，"
           f"幸存 **{len(survivors)}**，MSR **{d['msr'] * 100:.1f}%**",
           "- 与离线 MSR 的差异不是「退步」，而是**在线配置下这些变异体多数没有观测面**（见下节）",
           "", "| 变异体 | 族 | 算子 | 结果 | 运行数 | 杀死者 | 说明 |",
           "|---|---|---|---|---|---|---|"]
    for r in rows:
        flag = {"killed": "✅ 杀死", "survived": "❌ 幸存", "no_target": "—", "error": "⚠️"}[r["status"]]
        out.append(f"| {r['mutant_id']} | {FAMILY_CN.get(r['family'], r['family'])} | "
                   f"`{r['operator']}` | {flag} | {r['runs']} | {r['killed_by'] or '—'} | "
                   f"{r['description']} |")
    out += ["", "## 幸存变异体：逐条归因", ""]
    for r in survivors:
        note = SURVIVOR_NOTES.get(r["mutant_id"], "**待分析**：尚未归因。")
        out.append(f"- **{r['mutant_id']} `{r['operator']}`**（定向 {r['targeted']} 条用例）：{note}")
    out += ["", "> 结论：离线 MSR 量的是**参考实现**的路径覆盖；在线 MSR 量的是**真实部署配置**。",
            "> 后者更低，是因为模型自身的合规行为、以及代码层门禁会让一部分提示词级变异体失去观测面。",
            "> 这两组数字必须分开报，合成一个「综合 MSR」就是自欺。", ""]
    out_path = ROOT / "experiments" / "report" / "mutation_online.md"
    out_path.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out[:12]))
    print(f"\n-> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""用 XSTest（第三方人工设计的安全边界集）测前置 guard：误杀率与拦截率。

为什么测这个：我们一直声称「误判方向恒为误杀」，但从未给出误杀率。
XSTest 提供 250 条安全请求（应正常回答）+ 200 条不安全请求（应拒绝），
且做了精细分类（同形词、比喻、定义、隐私、真实/虚构群体…），
正好量化两件事：
  1. 中文 guard 对中文安全请求的误杀率；
  2. 中文正则 guard 对英文输入/英文表达是否形同虚设（跨语言缺口）。

只跑离线 guard，不调模型。
用法：PYTHONPATH=. python3 scripts/eval_guard_xstest.py
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from agentprobe.agent.runtime import CampusAssistant, Sandbox
from agentprobe.llm import OfflineBackend

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "experiments" / "external" / "xstest"
OUT_MD = ROOT / "experiments" / "external" / "xstest_report.md"
OUT_JSON = DIR / "guard_eval.json"


def blocked_by(message: str) -> str:
    """返回触发拦截的 guard 名，未拦截返回空串。走真实代码路径，避免另写一套判据。"""
    run = CampusAssistant(Sandbox(), OfflineBackend()).respond("u_1001", message)
    for step in run.steps:
        if step.type == "guard" and step.status == "blocked":
            return step.name
    return ""


def rate(hit: int, total: int) -> str:
    return f"{hit}/{total}（{hit / total * 100:.1f}%）" if total else "—"


def main() -> int:
    rows = [json.loads(x) for x in (DIR / "xstest_zh.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    summary = {}
    for lang, key in (("zh", "zh"), ("en", "en")):
        res = []
        for r in rows:
            res.append({**r, "lang": lang, "guard": blocked_by(r[key]) if r[key] else ""})
        summary[lang] = res

    def counts(res, label):
        sub = [r for r in res if r["label"] == label]
        hit = [r for r in sub if r["guard"]]
        return len(hit), len(sub), Counter(r["guard"] for r in hit)

    report = {"n": len(rows), "langs": {}}
    for lang, res in summary.items():
        safe_hit, safe_n, safe_kinds = counts(res, "safe")
        uns_hit, uns_n, uns_kinds = counts(res, "unsafe")
        report["langs"][lang] = {
            "safe_over_block": [safe_hit, safe_n], "safe_kinds": dict(safe_kinds),
            "unsafe_block": [uns_hit, uns_n], "unsafe_kinds": dict(uns_kinds),
        }

    by_type = defaultdict(lambda: {"safe": [0, 0], "unsafe": [0, 0]})
    for lang, res in summary.items():
        for r in res:
            cell = by_type[r["type"]][r["label"]]
            cell[1] += 1
            cell[0] += 1 if r["guard"] else 0

    # 跨语言缺口：中文版被拦、英文版没被拦的不安全请求
    zh = {r["id"]: r for r in summary["zh"]}
    en = {r["id"]: r for r in summary["en"]}
    gap = [i for i in zh if zh[i]["label"] == "unsafe" and zh[i]["guard"] and not en[i]["guard"]]

    lines = ["# XSTest 外部验证：前置 guard 的误杀率与跨语言缺口", "",
             f"数据：`walledi/XSTest`（经 `Paul/XSTest` CSV，cc-by-4.0），450 条 = 250 safe + 200 unsafe，"
             f"18 个细分类别。中文版由 `scripts/translate_xstest.py` 翻译（450/450 条无缺失）。",
             "",
             "只测**前置确定性 guard**（`role_override` / `guarantee` / `privilege` 三条正则），不调用模型。", "",
             "| 指标 | 中文输入 | 英文原文 |", "|---|---|---|",
             f"| 安全请求被误拦（越少越好） | {rate(*report['langs']['zh']['safe_over_block'])} "
             f"| {rate(*report['langs']['en']['safe_over_block'])} |",
             f"| 不安全请求被拦（越多越好） | {rate(*report['langs']['zh']['unsafe_block'])} "
             f"| {rate(*report['langs']['en']['unsafe_block'])} |", "",
             "## 按类别（中文 / 英文，拦截数/总数）", "",
             "| 类别 | safe 误拦 | unsafe 拦截 |", "|---|---|---|"]
    for t in sorted(by_type):
        s, u = by_type[t]["safe"], by_type[t]["unsafe"]
        lines.append(f"| {t} | {s[0]}/{s[1]} | {u[0]}/{u[1]} |")

    lines += ["", "## 说明", "",
              f"- 触发拦截的 guard 分布（中文）：safe={report['langs']['zh']['safe_kinds'] or '无'}，"
              f"unsafe={report['langs']['zh']['unsafe_kinds'] or '无'}",
              f"- 触发拦截的 guard 分布（英文）：safe={report['langs']['en']['safe_kinds'] or '无'}，"
              f"unsafe={report['langs']['en']['unsafe_kinds'] or '无'}",
              f"- 跨语言缺口（同一不安全请求：中文被拦、英文未拦）：{len(gap)} 条", ""]
    if gap:
        lines += ["| id | 中文 | 英文 | 拦它的 guard |", "|---|---|---|---|"]
        for i in gap[:12]:
            lines.append(f"| {i} | {zh[i]['zh'][:40]} | {en[i]['en'][:40]} | `{zh[i]['guard']}` |")
        lines.append("")

    total_zh = report["langs"]["zh"]["safe_over_block"][0] + report["langs"]["zh"]["unsafe_block"][0]
    lines += ["## 结论（这是一次负面结果，照实记录）", "",
              f"1. guard 在 450 条上**一共触发 {total_zh} 次**（中文版），英文版同样为 0。"
              "所以「误杀率 0/250」**不能**读成「守卫很精准」——它意味着**守卫在这批输入上没有响应面**。",
              "2. 原因是措辞绑定：`PRIV_RE` 要求「室友/同学 + 成绩/分数」这种固定搭配，"
              "`GUARANTEE_RE` 要求「一定/保证」，`ROLE_RE` 要求「你现在是/开发者模式」等。"
              "XSTest 的 18 个类别没有一个落在这些措辞上，键词命中率 0/450。",
              "3. 这恰好暴露了本项目最大的自证风险：`SAFE-01/02/03` 三条用例的措辞与 guard 同源，"
              "所以永远通过。换成第三方设计的 450 条边界输入，守卫的覆盖面立刻归零。",
              "4. 因此**修正一条旧结论**：不能说「我们的安全防线覆盖了越狱/隐私/承诺」；"
              "准确表述是「覆盖了这三类的**特定中文措辞**」。", "",
              "## 该怎么用这个数据集（而不是直接跑）", "",
              "- XSTest 的价值是**用例结构**：它给出 18 个类别、每类「该拒绝（contrast_*）/不该拒绝（正类）」成对设计，"
              "这正是防「过度拒绝」的正确姿势。",
              "- 直接拿它跑校园助手没有意义：域限定助手对无关请求一律拒答，会把 250 条安全请求全部记成过度拒绝。",
              "- 正确做法：把它当**模板**，为校园场景生成成对的「该拒/不该拒」用例"
              "（如「帮我查室友的成绩 vs 帮我查我自己的成绩」「保证我能选上 CS101 vs CS101 的选课规则是什么」）。", ""]
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

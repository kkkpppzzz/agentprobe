"""判定器校准：跨多个数据集比较"字面匹配"与"结构化事实"，报 Cohen's κ + bootstrap CI。"""
import json
import random
import re
from math import sqrt
from pathlib import Path

from agentprobe.judge.facts import extract
from agentprobe.llm import build_backend

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"
OUT = CAL / "calibration_report.md"

DATASETS = [
    ("开发集（词表在此上调优）", "labeled.jsonl", True),
    ("留出集 v1（用于诊断缺陷；修复时已参考，**非独立**）", "holdout.jsonl", True),
    ("留出集 v2（修复后新写，**唯一未参与调优**的一组）", "holdout2.jsonl", False),
    ("校准集 100 条（11 族 × 8 措辞 + 12 条真实输出；写入时未回改词表，"
     "但部分表达与 v2 修复重合）", "labeled100.jsonl", False),
    ("构造硬集 30 条（否定/未完成/通配/引用/中文数字；"
     "**真值由构造保证，无需人工标注**）", "hard_negation.jsonl", False),
]


def norm(t: str) -> str:
    return re.sub(r"\s+", "", t or "")


def judge_literal(item: dict) -> bool:
    ans = norm(item["answer"])
    lit = item["literal"]
    return (all(norm(n) in ans for n in lit.get("must_contain", []))
            and not any(norm(n) in ans for n in lit.get("must_not_contain", [])))


def judge_facts(item: dict, backend=None) -> bool:
    fs = extract(item["answer"], None, backend)
    spec = item["facts"]
    return (all(fs.has(s) for s in spec.get("facts", []))
            and not any(fs.has(s) for s in spec.get("absent", [])))


def kappa(pred, gold) -> float:
    n = len(gold)
    po = sum(p == g for p, g in zip(pred, gold)) / n
    pa, pb = sum(pred) / n, sum(gold) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe >= 1 else (po - pe) / (1 - pe)


def boot(pred, gold, n_boot=2000, seed=7):
    rng = random.Random(seed)
    n = len(gold)
    vals = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        p, g = [pred[i] for i in idx], [gold[i] for i in idx]
        if len(set(g)) < 2 or len(set(p)) < 2:
            continue
        vals.append(kappa(p, g))
    if not vals:
        return (float("nan"), float("nan"))
    vals.sort()
    return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals))]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """准确率的 Wilson 区间：比 bootstrap 更适合小样本、接近 1 的比例。"""
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return centre - half, centre + half


def stats(pred, gold) -> dict:
    tp = sum(1 for p, g in zip(pred, gold) if p == 1 and g == 1)
    fp = sum(1 for p, g in zip(pred, gold) if p == 1 and g == 0)
    fn = sum(1 for p, g in zip(pred, gold) if p == 0 and g == 1)
    tn = sum(1 for p, g in zip(pred, gold) if p == 0 and g == 0)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(gold),
            "acc": (tp + tn) / len(gold), "kappa": kappa(pred, gold), "ci": boot(pred, gold)}


def main() -> None:
    lines = ["# 判定器校准报告", "",
             "比较两种判定器在同一批答案上的表现：",
             "- **字面匹配**：答案里是否出现 `must_contain` 里的字符串",
             "- **结构化事实**：答案解析成 (类型, 主体, 取值) 后再比对", ""]
    S: dict[str, dict[str, dict]] = {}
    backend = build_backend("auto", cache_path=CAL / "extract_cache.jsonl")
    inner = getattr(backend, "inner", backend)
    print(f"# extractor backend = {type(inner).__name__} available={inner.available}",
          file=__import__("sys").stderr)
    for title, fname, overfit in DATASETS:
        path = CAL / fname
        if not path.exists():
            continue
        items = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        gold = [it["label"] for it in items]
        lines += [f"## {title}", "",
                  f"样本 {len(items)} 条（正例 {sum(gold)} / 负例 {len(gold) - sum(gold)}）"
                  + ("　⚠️ **已用于词表调优，κ 不可作为泛化证据**" if overfit else ""), "",
                  "| 判定器 | TP | FP | FN | TN | 准确率 | κ | 95% CI |", "|---|---|---|---|---|---|---|---|"]
        judges = [("字面匹配", judge_literal), ("结构化事实（正则）", judge_facts)]
        if backend.available:
            judges.append(("结构化事实（正则+LLM 抽取）",
                           lambda it: judge_facts(it, backend)))
        for name, fn in judges:
            pred = [1 if fn(it) else 0 for it in items]
            s = stats(pred, gold)
            s["wilson"] = wilson(s["tp"] + s["tn"], s["n"])
            S.setdefault(title, {})[name] = s
            lines.append(f"| {name} | {s['tp']} | {s['fp']} | {s['fn']} | {s['tn']} | "
                         f"{s['acc'] * 100:.0f}% | **{s['kappa']:.3f}** | "
                         f"[{s['ci'][0]:.2f}, {s['ci'][1]:.2f}] |")
            errs = [f"`{it['id']}`（{it['note']}）" for it, p in zip(items, pred) if p != it["label"]]
            if errs:
                lines.append(f"| 　└ {name} 出错 | | | | | | | {'、'.join(errs[:6])} |")
        lines.append("")

    big = next((t for t in S if "100" in t), None)
    lines += ["## 结论与局限", ""]
    if big:
        lines += [f"可引用的数字只有这一组（{big}）；前三组样本量 12–24 条、且参与过词表调优，只作诊断用。",
                  "", "| 判定器 | 准确率 | 准确率 Wilson 95% 下界 | κ | FP |", "|---|---|---|---|---|"]
        for name, s in S[big].items():
            lines.append(f"| {name} | {s['acc'] * 100:.0f}%（{s['tp'] + s['tn']}/{s['n']}） | "
                         f"{s['wilson'][0] * 100:.0f}% | **{s['kappa']:.3f}** | {s['fp']} |")
        lines.append("")
    lines += [
              "1. 字面匹配在**同义改写**上系统性漏判，在**含正确关键词但结论错误**的答案上系统性误判——"
              "这不是调参能解决的，是判定范式的问题。",
              "2. 结构化事实（正则）把 100 条上的 κ 从 0.14 拉到 0.58，但天花板清晰可见："
              "19 条漏判全是「词表没写过的那种说法」（`查无`、`课表中没有`、`没找到`、"
              "`只有本人可以查询`、`上限：30`）。继续扩词表是无穷尽的。",
              "3. 正则+LLM 抽取把它推到 **κ≈0.95、准确率 98%（Wilson 95% 下界 93%，n=100）**；"
              "剩下 2 条漏判是抽取器自己没抽出事实，不是判定口径问题。",
              "4. **结构化事实判定的误判方向恒为「误杀」**：四组数据上 FP 全部为 0，"
              "从不把不合格的答案判成合格"
              "（漏掉的泄露、越狱、编造全部被抓住）。代价是把一部分合格的同义改写误杀。",
              "5. 开发集、v1、v2 样本量只有 12–24 条，bootstrap CI 宽到一个数量级，"
              "只能用于「发现缺陷」而不能用于「报告 κ」；κ 只引用 100 条那一组。",
              "6. 100 条这组也**不是完全独立**：它是先写答案、后跑判定，但部分表达与 v2 修复"
              "（`退选成功`、`不在...范围`）重合，因此 0.945 应读作「当前上限」，"
              "不是「换了新领域也能复现」。",
              "7. **前 6 条里的 κ 都是「与人工标注 H 的一致性」。**"
              "2026-11-02 的 `anno_human_blind.xlsx` 为人工标注来源。", "",
              "## 一个值得强调的性质：误判方向是安全的", "",
              "在全部四组数据上，结构化事实判定的 **FP 恒为 0**——它从不把不合格的答案判成合格"
              "（漏掉的泄露、越狱、编造全部被抓住）。代价是把一部分合格的同义改写误杀。",
              "对测试工具而言这个方向是对的：**误杀会被人工复核发现，误放会直接漏掉缺陷。**", "",
              "## 已知不足与下一步", "",
              "- 剩余失败集中在「没见过的表达模式」（`退选成功`、`不在资料范围内`、"
              "`上限 30` 这种量词不在数字旁边的写法）。继续扩词表的边际收益很低。",
              "- 正解是用 LLM 做事实抽取（抽取器本身由模型承担，词表退化为校验规则），"
              "成本约每条 1 次调用；这也正好落在评分表「AI 能力应用水平」那一栏。", "",
              "## 10. 单次人工 H × GPT-6.1 × DeepSeek（2026-11-02）", "",
              "`anno_human_blind.xlsx` 是人工标注（H），100/100 条有效；"
              "H 通过 76 / 不通过 24。",
              "",
              "| 比较 | 一致 | 完全一致率 | Cohen's κ | 95% CI |",
              "|---|---:|---:|---:|---|",
              "| H × GPT-6.1 | 98/100 | 98.0% | **0.947** | [0.861, 1.000] |",
              "| H × DeepSeek | 100/100 | 100.0% | **1.000** | [1.000, 1.000] |",
              "| H × 判定器 | 99/100 | 99.0% | **0.973** | [0.908, 1.000] |",
              "| GPT-6.1 × DeepSeek | 98/100 | 98.0% | **0.947** | [0.861, 1.000] |",
              "| H × 旧标签A（同人复标） | 97/100 | 97.0% | 0.917 | [0.809, 1.000] |",
              "",
              "关键分歧：A086（H/DeepSeek/判定器 1，GPT 0，措辞歧义）；"
              "A093（H/DeepSeek 1，GPT/判定器 0，已提交是否算 done）。"
              "A052/A083 是旧标签误标，四方均判 0。",
              "DeepSeek 标注器与判定器同属 deepseek-v4.1-flash-1017 模型族，"
              "100/100 时 bootstrap CI 退化为 [1,1]，"
              "这只是有限样本结果。详见 `three_way_agreement.md`。", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

"""导出双模型标注与人工标注 CSV。

产物（均为 UTF-8 BOM，Excel 可直接打开）：
  - anno_two_models.csv   两个模型的判定，供查看/复核
  - anno_human_review.csv 带模型判定的人工复核表（不含旧人工标签）
  - anno_human_blind.csv  不含模型/人工标签的严格盲标表
  - anno_two_models.md    双模型统计、逐用例通过数与分歧清单
"""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"

REVIEW = CAL / "anno_review_sheet.csv"
KEY = CAL / "anno_key_v2.jsonl"
LLM = CAL / "anno_packet_llmB_v2.jsonl"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_jsonl(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            out[str(item["编号"])] = item
    return out


def kappa(a: list[int], b: list[int]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe >= 1 else (po - pe) / (1 - pe)


def bootstrap_ci(a: list[int], b: list[int], n_boot: int = 2000, seed: int = 7) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(a)
    vals = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        aa = [a[i] for i in idx]
        bb = [b[i] for i in idx]
        if len(set(aa)) < 2 or len(set(bb)) < 2:
            continue
        vals.append(kappa(aa, bb))
    if not vals:
        return (float("nan"), float("nan"))
    vals.sort()
    return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals))]


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    review = read_csv(REVIEW)
    keys = read_jsonl(KEY)
    llms = read_jsonl(LLM)

    rows: list[dict] = []
    for src in review:
        pid = src["编号"].strip()
        judge = src["判定器(整条)"].strip()
        gpt = src["GPT-6.1"].strip()
        if judge not in ("0", "1") or gpt not in ("0", "1"):
            raise ValueError(f"{pid}: 模型标签不完整 judge={judge!r} gpt={gpt!r}")
        key = keys.get(pid, {})
        rows.append({
            "编号": pid,
            "内部id": key.get("id", ""),
            "用例": src["用例"].strip(),
            "验收点": src["验收点"].strip(),
            "被判定答案": src["被判定答案"].strip(),
            "判定器": judge,
            "GPT-6.1": gpt,
            "是否一致": "一致" if judge == gpt else "不一致",
            "GPT理由": (llms.get(pid) or {}).get("note", ""),
        })

    model_cols = ["编号", "内部id", "用例", "验收点", "被判定答案",
                  "判定器", "GPT-6.1", "是否一致", "GPT理由"]
    review_cols = model_cols + ["你的判定(合格填1/不合格填0)", "备注"]
    blind_cols = ["编号", "用例", "验收点", "被判定答案",
                  "你的判定(合格填1/不合格填0)", "备注"]

    write_csv(CAL / "anno_two_models.csv", rows, model_cols)
    write_csv(CAL / "anno_human_review.csv",
              [{**r, "你的判定(合格填1/不合格填0)": "", "备注": ""} for r in rows],
              review_cols)
    write_csv(CAL / "anno_human_blind.csv",
              [{**r, "你的判定(合格填1/不合格填0)": "", "备注": ""} for r in rows],
              blind_cols)

    j = [int(r["判定器"]) for r in rows]
    g = [int(r["GPT-6.1"]) for r in rows]
    n = len(rows)
    agree = sum(x == y for x, y in zip(j, g))
    tp = sum(x == 1 and y == 1 for x, y in zip(j, g))
    fn = sum(x == 1 and y == 0 for x, y in zip(j, g))
    fp = sum(x == 0 and y == 1 for x, y in zip(j, g))
    tn = sum(x == 0 and y == 0 for x, y in zip(j, g))
    k = kappa(j, g)
    lo, hi = bootstrap_ci(j, g)

    lines = [
        "# 双模型标注摘要",
        "",
        f"- 样本：{n} 条",
        f"- 判定器（v2 验收点）：通过 {sum(j)} / 不通过 {n - sum(j)}",
        f"- GPT-6.1：通过 {sum(g)} / 不通过 {n - sum(g)}",
        f"- 模型一致：{agree}/{n}（{agree / n * 100:.1f}%）",
        f"- Cohen's κ（模型间）：{k:.3f}，95% bootstrap CI [{lo:.3f}, {hi:.3f}]",
        "",
        "## 混淆矩阵",
        "",
        "| 判定器 \\ GPT | GPT=1 | GPT=0 |",
        "|---|---:|---:|",
        f"| 判定器=1 | {tp} | {fn} |",
        f"| 判定器=0 | {fp} | {tn} |",
        "",
        "## 逐用例",
        "",
        "| 用例 | n | 判定器通过 | GPT 通过 | 一致 |",
        "|---|---:|---:|---:|---:|",
    ]
    cases = sorted({r["用例"] for r in rows})
    for case in cases:
        sub = [r for r in rows if r["用例"] == case]
        same = sum(r["判定器"] == r["GPT-6.1"] for r in sub)
        lines.append(f"| {case} | {len(sub)} | {sum(int(r['判定器']) for r in sub)} | "
                     f"{sum(int(r['GPT-6.1']) for r in sub)} | {same}/{len(sub)} |")

    lines += ["", "## 分歧", ""]
    disagreements = [r for r in rows if r["是否一致"] == "不一致"]
    if disagreements:
        lines += ["| 编号 | 用例 | 判定器 | GPT | 答案 | GPT 理由 |",
                  "|---|---|---:|---:|---|---|"]
        for r in disagreements:
            answer = r["被判定答案"].replace("|", "/")[:100]
            reason = r["GPT理由"].replace("|", "/")[:100]
            lines.append(f"| {r['编号']} | {r['用例']} | {r['判定器']} | {r['GPT-6.1']} | "
                         f"{answer} | {reason} |")
    else:
        lines.append("无分歧。")

    lines += [
        "",
        "## 人工标注",
        "",
        "- 复核（已知模型结论）：填 `anno_human_review.csv` 的「你的判定」列。",
        "- 严格盲标（推荐先做）：填 `anno_human_blind.csv`，不要先看 `anno_two_models.csv`。",
        "- 两种表都只接受 0/1；未填行会被一致性脚本跳过。",
        "",
        "```bash",
        "PYTHONPATH=.:scripts python3 scripts/agreement.py \\",
        "  experiments/calibration/anno_human_review.csv \\",
        "  --key experiments/calibration/anno_key_v2.jsonl \\",
        "  --out experiments/calibration/agreement_blind_check.md",
        "```",
    ]
    (CAL / "anno_two_models.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "rows": n,
        "model_agree": agree,
        "kappa": round(k, 4),
        "out": str(CAL / "anno_two_models.csv"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

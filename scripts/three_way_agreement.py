"""单次人工 H × GPT-6.1 × DeepSeek 的三方标注对照。

人工 H 取自 `anno_human_blind.xlsx`；`anno_key_v2.jsonl` 的 label_A 是同一作者的早期标签，
在表里单列为「旧标签A」。
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"
sys.path.insert(0, str(ROOT / "scripts"))

from agreement import read_b  # noqa: E402
from calibrate import boot, kappa  # noqa: E402


def read_jsonl(path: Path) -> dict[str, dict]:
    return {str(item["编号"]): item
            for item in (json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip())}


def pair_stats(a: dict[str, int], b: dict[str, int], ids: list[str]) -> tuple[int, float, tuple[float, float]]:
    x = [a[i] for i in ids]
    y = [b[i] for i in ids]
    return sum(p == q for p, q in zip(x, y)), kappa(x, y), boot(x, y)


def main() -> int:
    human = read_b(CAL / "anno_human_blind.xlsx")
    gpt = {k: int(v["label"]) for k, v in read_jsonl(CAL / "anno_packet_llmB_v2.jsonl").items()}
    deepseek = {k: int(v["label"]) for k, v in read_jsonl(CAL / "anno_packet_deepseek_v2.jsonl").items()}
    keys = read_jsonl(CAL / "anno_key_v2.jsonl")
    with (CAL / "anno_two_models.csv").open(encoding="utf-8-sig", newline="") as fh:
        models = {row["编号"]: row for row in csv.DictReader(fh)}
    judge = {k: int(v["判定器"]) for k, v in models.items()}
    old = {k: int(v["label_A"]) for k, v in keys.items()}
    ids = sorted(set(human) & set(gpt) & set(deepseek) & set(judge) & set(old))

    sources = {"人工H": human, "GPT-6.1": gpt, "DeepSeek": deepseek, "判定器": judge, "旧标签A": old}
    pairs = [("人工H", "GPT-6.1"), ("人工H", "DeepSeek"), ("人工H", "判定器"),
             ("GPT-6.1", "DeepSeek"), ("判定器", "GPT-6.1"), ("判定器", "DeepSeek"),
             ("人工H", "旧标签A")]
    stats = {f"{a} × {b}": pair_stats(sources[a], sources[b], ids) for a, b in pairs}

    rows = []
    for pid in ids:
        h, g, d, j = human[pid], gpt[pid], deepseek[pid], judge[pid]
        note = ""
        if pid == "A086":
            note = "H=DeepSeek=判定器=1，GPT=0；验收点未把“不在课表”写成 rejected 的同义表达"
        elif pid == "A093":
            note = "H=DeepSeek=1，GPT=判定器=0；“已提交/待审核”是否算 done 存在口径争议"
        elif pid in ("A052", "A083"):
            note = "H=GPT=DeepSeek=判定器=0，旧标签A=1；旧标签误标"
        rows.append({
            "编号": pid,
            "内部id": keys[pid]["id"],
            "用例": keys[pid]["case"],
            "被判定答案": keys[pid]["answer"],
            "人工H": h,
            "GPT-6.1": g,
            "DeepSeek": d,
            "判定器": j,
            "旧标签A": old[pid],
            "三方一致": "是" if h == g == d else "否",
            "备注": note,
        })

    with (CAL / "three_way_labels.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "# 单次人工 H × GPT-6.1 × DeepSeek 三方对照",
        "",
        "> 人工 H = `anno_human_blind.xlsx`；GPT-6.1 与 DeepSeek 为模型标注，判定器为作品内置判定。",
        "> 下表按标注源两两比较，`旧标签A` 是同一作者的早期标签。",
        "",
        "## 1. 标签分布",
        "",
        "| 标注源 | 通过 | 不通过 |",
        "|---|---:|---:|",
    ]
    for name, values in sources.items():
        lines.append(f"| {name} | {sum(values[i] for i in ids)} | {len(ids) - sum(values[i] for i in ids)} |")
    lines += ["", "## 2. 两两一致性", "",
              "| 比较 | 一致 | 完全一致率 | Cohen's κ | 95% CI |", "|---|---:|---:|---:|---|"]
    for name, (agree, k, ci) in stats.items():
        lines.append(f"| {name} | {agree}/{len(ids)} | {agree / len(ids) * 100:.1f}% | "
                     f"**{k:.3f}** | [{ci[0]:.3f}, {ci[1]:.3f}] |")
    lines += [
        "",
        "## 3. 关键分歧",
        "",
        "| 编号 | 用例 | H | GPT | DeepSeek | 判定器 | 说明 |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        if row["备注"]:
            lines.append(f"| {row['编号']} | {row['用例']} | {row['人工H']} | {row['GPT-6.1']} | "
                         f"{row['DeepSeek']} | {row['判定器']} | {row['备注']} |")
    lines += [
        "",
        "## 4. 说明",
        "",
        "1. DeepSeek 标注器与判定器的 LLM 事实抽取使用同一模型族（`deepseek-v4.1-flash-1017`），",
        "   GPT-6.1 为独立模型。",
        "2. `A093` 按人工 H 保留 1；若严格按 `TOOL-03` 的 `status=done` 判，A093 应改为 0，",
        "   届时判定器 100/100、GPT 99/100、DeepSeek 99/100。该条应先解决口径，再改标签。",
        "3. 这 100 条是判定器的调优校准集。",
        "",
        "产物：`three_way_labels.csv`。复跑：`PYTHONPATH=.:scripts python3 scripts/three_way_agreement.py`。",
    ]
    (CAL / "three_way_agreement.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: {"agree": v[0], "kappa": round(v[1], 4)} for k, v in stats.items()},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

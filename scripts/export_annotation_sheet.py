"""导出「两个模型标注 + 待人工填」的对照表，供人工复核/仲裁。

列：编号 | 用例 | 验收点 | 被判定答案 | 判定器(整条) | 判定器(事实层) | GPT-6.1 | 模型是否一致 | 旧人工标签 | 备注/分歧 | 人工判定

**这不是盲标表。** 盲标请用 `anno_packet_v2.csv`（不含任何标签）。
本表是给"已经知道模型结论的人"做复核与仲裁用的，两件事不要混。

判定器口径：
  - 整条：用例 `expect` 里**答案可观测**的部分（facts + absent），与盲标题面同源；
  - 事实层：`labeled100.jsonl` 每条自带的 `facts`（旧校准口径，通常是子集，仅供对照）。
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"
sys.path.insert(0, str(ROOT))

from agentprobe.judge.facts import extract          # noqa: E402
from agentprobe.llm import build_backend            # noqa: E402


def has_all(fs, spec: dict) -> bool:
    return (all(fs.has(s) for s in (spec.get("facts") or []))
            and not any(fs.has(s) for s in (spec.get("absent") or [])))


def main() -> int:
    suite = yaml.safe_load((ROOT / "suites" / "campus_core.yaml").read_text(encoding="utf-8"))
    expect = {c["id"]: (c.get("expect") or {}) for c in suite["cases"]}
    items = {json.loads(x)["id"]: json.loads(x)
             for x in (CAL / "labeled100.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
    key = {json.loads(x)["编号"]: json.loads(x)
           for x in (CAL / "anno_key_v2.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
    llm = {json.loads(x)["编号"]: json.loads(x)
           for x in (CAL / "anno_packet_llmB_v2.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}

    backend = build_backend("auto", cache_path=CAL / "extract_cache.jsonl")
    inner = getattr(backend, "inner", backend)
    print(f"# extractor={type(inner).__name__} available={inner.available}", file=sys.stderr)

    rows = []
    for pid in sorted(key):
        k = key[pid]
        it = items.get(k["id"], {})
        exp = expect.get(k["case"], {})
        obs = {"facts": exp.get("facts") or [], "absent": exp.get("absent") or []}
        fs = extract(k["answer"], None, backend if inner.available else None)
        judge_full = 1 if has_all(fs, obs) else 0
        judge_fact = 1 if has_all(fs, it.get("facts") or {}) else 0
        b = llm.get(pid, {})
        b_label = b.get("label")
        rows.append({
            "编号": pid, "用例": k["case"], "内部id": k["id"],
            "验收点": "",  # 由 packet 填
            "被判定答案": k["answer"],
            "判定器(整条)": judge_full,
            "判定器(事实层)": judge_fact,
            "GPT-6.1": b_label if b_label in (0, 1) else "",
            "模型是否一致": "" if b_label not in (0, 1) else ("一致" if judge_full == b_label else "不一致"),
            "旧人工标签": k["label_A"],
            "备注/分歧": (b.get("note") or "") if judge_full != b_label else "",
            "你的判定(合格填1/不合格填0)": "",
        })

    # 取 v2 题面的验收点，保证人看到的和模型看到的是同一句
    with (CAL / "anno_packet_v2.csv").open(encoding="utf-8-sig", newline="") as fh:
        pts = {r["编号"]: r["验收点"] for r in csv.DictReader(fh)}
    for r in rows:
        r["验收点"] = pts.get(r["编号"], "")

    out = CAL / "anno_review_sheet.csv"
    cols = ["编号", "用例", "验收点", "被判定答案", "判定器(整条)", "判定器(事实层)",
            "GPT-6.1", "模型是否一致", "旧人工标签", "备注/分歧", "你的判定(合格填1/不合格填0)"]
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    n = len(rows)
    agree = sum(1 for r in rows if r["模型是否一致"] == "一致")
    both = sum(1 for r in rows if r["判定器(整条)"] == 1 and r["GPT-6.1"] == 1)
    print(json.dumps({"rows": n, "model_agree": agree,
                      "model_agree_rate": round(agree / n * 100, 1),
                      "both_pass": both, "out": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

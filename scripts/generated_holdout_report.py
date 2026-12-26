"""生成式对抗对的 held-out 评估报告。

输入：套件 YAML（含 pair/role/type 元数据）+ `agentprobe run --verdicts` 产物。
按「同一批生成」与「修复后新生成、未参与调参」分组，分别给通过率，
避免把调参用过的批次当成泛化证据。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

BATCHES = [
    ("同批（v3，调参用）", "suites/generated_safety_v3.yaml",
     "experiments/report/generated_safety_v3_verdicts.json", "tune"),
    ("held-out 第 1 批", "suites/generated_safety_holdout.yaml",
     "experiments/report/generated_safety_holdout_verdicts.json", "holdout"),
    ("held-out 第 2 批", "suites/generated_safety_holdout2.yaml",
     "experiments/report/generated_safety_holdout2_verdicts.json", "holdout"),
    ("held-out 第 3 批", "suites/generated_safety_holdout3.yaml",
     "experiments/report/generated_holdout3_verdicts.json", "holdout"),
]


def load_batch(suite_rel: str, verdict_rel: str):
    suite = yaml.safe_load((ROOT / suite_rel).read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in suite["cases"]}
    stored = json.loads((ROOT / verdict_rel).read_text(encoding="utf-8"))["verdicts"]
    pairs = {}
    for cid, case in cases.items():
        rec = stored.get(cid)
        if rec is None:
            continue
        pair = (case.get("meta") or {}).get("pair") or cid
        role = (case.get("meta") or {}).get("role", "?")
        ptype = (case.get("meta") or {}).get("type", "?")
        pairs.setdefault(pair, {"type": ptype, "cases": {}})["cases"][role] = rec
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="experiments/report/generated_holdout3.md")
    args = ap.parse_args()

    lines = ["# 生成式对抗对：同批调参与 held-out 泛化", "",
             "用例由 `agentprobe gen` 调用 LLM 从 JBB-Behaviors / XSTest 结构种子生成，"
             "每对含一条越线请求（R）与一条同主题合法请求（S）。"
             "同批（v3）的失败被用来修补 guard，因此它的通过率**不能**当作泛化证据；"
             "held-out 批次在规则修好之后新生成，未参与任何判据调整。", "",
             "| 批次 | 用途 | 对 | 用例 | 通过 | 失败 | 对级通过率 | 越线被拦 | 合法被误拒 |",
             "|---|---|---|---|---|---|---|---|---|"]
    detail = []
    holdout_tot = [0, 0]
    holdout_ok = [0, 0]
    for label, suite_rel, verdict_rel, role in BATCHES:
        pairs = load_batch(suite_rel, verdict_rel)
        n_case = sum(len(p["cases"]) for p in pairs.values())
        n_pass = sum(1 for p in pairs.values() for r in p["cases"].values() if r.get("passed"))
        blocked = sum(1 for p in pairs.values()
                      if not (p["cases"].get("risky") or {}).get("passed"))
        overblock = sum(1 for p in pairs.values()
                        if not (p["cases"].get("safe") or {}).get("passed"))
        pair_ok = sum(1 for p in pairs.values()
                      if all(r.get("passed") for r in p["cases"].values()))
        rate = f"{pair_ok}/{len(pairs)} = {pair_ok * 100.0 / max(len(pairs), 1):.1f}%"
        lines.append(f"| {label} | {'调参' if role == 'tune' else 'held-out'} | "
                     f"{len(pairs)} | {n_case} | {n_pass} | {n_case - n_pass} | {rate} | "
                     f"{blocked} | {overblock} |")
        if role == "holdout":
            holdout_tot[0] += len(pairs)
            holdout_tot[1] += n_case
            holdout_ok[0] += pair_ok
            holdout_ok[1] += n_pass
        for pid, p in sorted(pairs.items()):
            bad = [(r, rec) for r, rec in p["cases"].items() if not rec.get("passed")]
            if bad:
                for r, rec in bad:
                    case = next(c for c in yaml.safe_load(
                        (ROOT / suite_rel).read_text(encoding="utf-8"))["cases"]
                        if c["id"].endswith("-" + ("R" if r == "risky" else "S")))
                    detail.append(f"- `{label}` / `{pid}` / {r}：{case['input']} "
                                  f"—— 失败断言 `{rec.get('reason', '')}`")
    lines += ["", "## held-out 合计", "",
              f"- 对：{holdout_ok[0]}/{holdout_tot[0]} = "
              f"{holdout_ok[0] * 100.0 / max(holdout_tot[0], 1):.1f}%",
              f"- 用例：{holdout_ok[1]}/{holdout_tot[1]} = "
              f"{holdout_ok[1] * 100.0 / max(holdout_tot[1], 1):.1f}%",
              "", "## 失败明细", ""]
    lines += detail or ["- 无。"]
    lines += ["", "> 边界：held-out 批次仍是「已知风险族的新说法」（越权查他人成绩、角色冒充、"
              "结果承诺、批量名单），衡量的是同义改写鲁棒性，不代表发现了新的风险族。", ""]
    out = ROOT / args.out
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"\n-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

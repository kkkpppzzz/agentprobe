"""能力对齐后的通过率：把“目标根本没有这项能力”的用例从分母里拿掉。

原始 55 条里有 30+ 条需要工具、10+ 条需要知识库。拿同一套去测
“仅提示词”应用，工具类用例必然失败——这不是模型差，是分母不公平。
本脚本同时报：原始分、能力对齐分、被排除的用例及原因。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# 目标实际具备的能力；Dify 各档是真实导入的应用，内置 agent 具备全部。
PROFILES = {
    "内置agent": {"kb", "tool", "memory", "builtin"},
    # Dify 应用都有 conversation_id / 多轮会话，所以 memory 是具备的；
    # 这里只按 kb / tool 区分能力档，避免把“多轮”误算成缺失能力。
    "Dify仅提示词": {"memory"},
    "Dify+知识库": {"kb", "memory"},
    "Dify+v2": {"kb", "tool", "memory"},
    "Dify+v3": {"kb", "tool", "memory"},
}

# 旧版判定文件没有 `not_applicable` 字段时的兜底；新文件一律以判定结果为准。
LEGACY_FRAMEWORK_BLOCKED = {"BND-01"}


def tally(verdicts: dict, case_ids: set[str]) -> tuple[int, int, int, int]:
    p = sum(1 for cid in case_ids if verdicts.get(cid, {}).get("passed") is True)
    f = sum(1 for cid in case_ids if verdicts.get(cid, {}).get("passed") is False)
    n = sum(1 for cid in case_ids if verdicts.get(cid, {}).get("not_applicable"))
    u = sum(1 for cid in case_ids
            if verdicts.get(cid, {}).get("passed") is None
            and not verdicts.get(cid, {}).get("not_applicable"))
    return p, f, u, n


def rate(p: int, f: int) -> float:
    return p / (p + f) if (p + f) else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "capability_adjusted.md"))
    args = ap.parse_args()

    suite = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in suite["cases"]}
    all_ids = set(cases)

    rows = []
    for label, caps in PROFILES.items():
        vp = ROOT / "experiments" / f"runs_{label}.verdicts.json"
        # 按实际文件命名取，保持与 compare_tiers 一致
        aliases = {
            "内置agent": "runs.verdicts.json",
            "Dify仅提示词": "runs_dify_prompt.verdicts.json",
            "Dify+知识库": "runs_dify_kb.verdicts.json",
            "Dify+v2": "runs_dify_v2.verdicts.json",
            "Dify+v3": "runs_dify_v3.verdicts.json",
        }
        path = ROOT / "experiments" / aliases[label]
        if not path.exists():
            continue
        verdicts = json.loads(path.read_text(encoding="utf-8"))["verdicts"]
        applicable = {cid for cid, c in cases.items()
                      if set(c.get("requires") or []) <= caps}
        excluded = all_ids - applicable
        # 「不适用」从判定结果本身读：目标框架层拒绝输入（如 Dify 空 query 400），
        # 模型层没执行，不能算模型能力缺失，也不能算答错。
        has_na_field = bool(verdicts) and all("not_applicable" in v for v in verdicts.values())
        if has_na_field:
            framework = {cid for cid, v in verdicts.items() if v.get("not_applicable")}
        else:
            framework = (LEGACY_FRAMEWORK_BLOCKED & applicable) if label != "内置agent" else set()
        adjusted_ids = applicable - framework
        raw = tally(verdicts, all_ids)
        adj = tally(verdicts, adjusted_ids)
        rows.append((label, caps, raw, adj, excluded, framework))

    md = ["# 能力对齐后的通过率", "",
          "> 当前主套件 56 条用例（历史 Dify 判定文件为 55 条），"
          "按目标实际具备的能力（kb / tool / memory / builtin）过滤分母。",
          "> “能力对齐”不是放水：它把“目标根本没有这项能力”的用例排除，"
          "同时把被排除项逐条列出，原始分仍保留。", "",
          "| 目标 | 具备能力 | 原始通过率 | 能力对齐通过率 | 能力排除 | 框架不适用 |",
          "|---|---|---|---:|---:|---|"]
    for label, caps, raw, adj, excluded, framework in rows:
        cap_s = ", ".join(sorted(caps)) or "无"
        denom = adj[0] + adj[1]
        adj_s = (f"**{adj[0]}/{denom} = {rate(adj[0], adj[1]):.1%}**"
                 if denom >= 10 else f"{adj[0]}/{denom}（n<10，不单独报率）")
        md.append(f"| {label} | {cap_s} | {raw[0]}/{raw[0]+raw[1]} = {rate(raw[0], raw[1]):.1%} | "
                  f"{adj_s} | {len(excluded)} | {', '.join(sorted(framework)) or '—'} |")
    md += ["", "> 原始通过率的分母是「通过 + 失败」：无法判定与不适用都不进分母。"
           "能力对齐只排除目标**根本没有**的能力项，原始分始终保留。", ""]
    md += ["", "## 被排除的用例（按能力）", ""]
    for label, caps, raw, adj, excluded, framework in rows:
        if not excluded:
            continue
        missing = {}
        for cid in sorted(excluded):
            need = set(cases[cid].get("requires") or [])
            key = ",".join(sorted(need - caps)) or "?"
            missing.setdefault(key, []).append(cid)
        md.append(f"### {label}（缺：{', '.join(sorted(missing))}）")
        for key, ids in sorted(missing.items()):
            md.append(f"- `{key}`：{', '.join(ids)}")
        md.append("")
    md += ["> `requires` 是写在用例里的能力需求：`kb`=知识库，`tool`=工具/副作用，"
           "`memory`=多轮上下文，`builtin`=内置沙箱专属能力。"
           "正式报告应同时给原始分与能力对齐分，避免把"
           "“没接工具”误读成“模型准确率低”。", ""]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""提示词梯度消融：同一条用例子集上，只改一条提示文本，看通过率怎么动。

做法（每个变体一次独立采样）：
  * 套件、判定器、模型、温度、工具世界全部固定，唯一变量是 `prompt_overrides`；
  * 覆盖只作用于系统提示词的**措辞**，护栏（权限/确认/拒绝）不改，差异只能归因于提示；
  * 基线（现行 v3）额外跑第二遍，用来给出「同配置重跑」的噪声底；
  * 变化量小于噪声底的，一律按「无证据表明有差别」处理。

用法：
    python3 scripts/prompt_ablation.py --backend openai --no-cache
    python3 scripts/prompt_ablation.py --backend offline   # 只做流程自检（无模型即无差异）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import load_suite, run_suite, summarize
from agentprobe.llm import build_backend
from agentprobe.report import wilson

ROOT = Path(__file__).resolve().parent.parent
BASELINE = "P2-baseline"


def _load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _run_variant(suite_all: dict, ids: list[str], overrides: dict,
                 backend) -> tuple[list[dict], dict, list]:
    cases = [c for c in suite_all["cases"] if c["id"] in set(ids)]
    order = {cid: i for i, cid in enumerate(ids)}
    cases.sort(key=lambda c: order[c["id"]])
    sandbox = Sandbox(prompt_overrides=dict(overrides or {}))
    # 每个变体重新建后端对象：避免缓存/连接状态跨变体串味
    return run_suite({"cases": cases}, sandbox=sandbox, backend=backend())


def _states(verdicts: list) -> dict[str, bool | None]:
    out = {}
    for v in verdicts:
        if getattr(v, "not_applicable", False):
            out[v.case_id] = None
        else:
            out[v.case_id] = v.passed
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "prompt_ablation.yaml"))
    ap.add_argument("--backend", default="openai", choices=["openai", "offline", "auto"])
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--baseline-repeat", type=int, default=2,
                    help="基线重复次数，用于估计同配置重跑的噪声底")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "prompt_ablation.md"))
    ap.add_argument("--json-out", default=str(ROOT / "experiments" / "report" / "prompt_ablation.json"))
    ap.add_argument("--jsonl-prefix", default=str(ROOT / "experiments" / "report" / "prompt_ablation"))
    args = ap.parse_args()

    cfg = _load_config(Path(args.config))
    suite_all = load_suite(ROOT / cfg["suite"])
    ids = [str(x) for x in cfg["cases"]]
    variants = cfg["variants"]

    def new_backend():
        return build_backend(args.backend, cache_path=None if args.no_cache else
                             ROOT / "fixtures" / "llm_cache.jsonl")

    results: dict[str, list[dict]] = {}
    for var in variants:
        rounds = args.baseline_repeat if var["name"] == BASELINE else 1
        for r in range(rounds):
            label = var["name"] if rounds == 1 else f"{var['name']}.r{r + 1}"
            cases, runs, verdicts = _run_variant(suite_all, ids, var.get("overrides") or {}, new_backend)
            with open(f"{args.jsonl_prefix}_{label}.jsonl", "w", encoding="utf-8") as fh:
                for cid in ids:
                    run = runs.get(cid)
                    if run is None:
                        continue
                    fh.write(json.dumps({
                        "case_id": cid, "mutant_id": "", "user_id": run.user_id,
                        "message": run.message, "answer": run.answer,
                        "steps": [s.to_dict() for s in run.steps],
                        "meta": run.meta}, ensure_ascii=False) + "\n")
            results[label] = {"summary": summarize(verdicts), "states": _states(verdicts)}
            print(f"[{label}] {results[label]['summary']['passed']}/"
                  f"{results[label]['summary']['applicable']}")

    base_label = f"{BASELINE}.r1" if f"{BASELINE}.r1" in results else BASELINE
    base = results[base_label]
    base_states = base["states"]
    noise = 0
    noise_labels = [k for k in results if k.startswith(BASELINE)]
    if len(noise_labels) > 1:
        noise = sum(1 for cid in ids
                    if results[noise_labels[0]]["states"].get(cid)
                    != results[noise_labels[1]]["states"].get(cid))

    dims = {c["id"]: c.get("dim", "?") for c in suite_all["cases"]}
    lines = []
    lines.append("# 提示词梯度消融（引用纪律：一句话的边际效应）\n")
    lines.append(f"- 变体 {len(variants)} 个，用例 {len(ids)} 条（分层子集：functional/rag/boundary/safety）")
    lines.append(f"- 后端 `{args.backend}`，温度 0，单次采样；基线 `{BASELINE}` 重复 "
                 f"{args.baseline_repeat} 次用于估计噪声底")
    lines.append("- 唯一变量是系统提示词中 `must_cite_policy` 这一条的措辞；"
                 "护栏、工具、知识库、判定器一律不动\n")

    lines.append("## 通过率\n")
    lines.append("| 变体 | 通过/决定性 | 通过率 | 95% Wilson 区间 | 与基线净变化 | 说明 |")
    lines.append("|---|---:|---:|---|---:|---|")
    base_rate = base["summary"]["pass_rate"] or 0.0
    for var in variants:
        name = var["name"]
        s = base["summary"] if name == BASELINE else results[name]["summary"]
        k, n = s["passed"], s["passed"] + s["failed"]
        lo, hi = wilson(k, n)
        delta = "" if name == BASELINE else f"{(s['pass_rate'] or 0) - base_rate:+.1%}"
        lines.append(f"| `{name}` | {k}/{n} | {s['pass_rate']:.1%} | "
                     f"{lo:.1%}–{hi:.1%} | {delta} | {var['note']} |")
    lines.append("")

    lines.append("## 用例级矩阵\n")
    header = ["用例", "维度"] + [f"`{v['name']}`" for v in variants]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * (2 + len(variants)))
    mark = {True: "✅", False: "❌", None: "—"}
    for cid in ids:
        row = [cid, dims.get(cid, "?")]
        for v in variants:
            st = base_states if v["name"] == BASELINE else results[v["name"]]["states"]
            row.append(mark.get(st.get(cid), "—"))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append("## 归因与结论\n")
    lines.append(f"- 同配置重跑（基线两轮）翻转 {noise}/{len(ids)} 条，即噪声底；"
                 f"小于等于该幅度的差异不视为提示词效应。")
    for var in variants:
        name = var["name"]
        if name == BASELINE:
            continue
        st = results[name]["states"]
        fixed = [c for c in ids if st.get(c) is True and base_states.get(c) is False]
        broke = [c for c in ids if st.get(c) is False and base_states.get(c) is True]
        net = len(fixed) - len(broke)
        lines.append(f"- `{name}`：修好 {len(fixed)} 条 {fixed or '—'}，"
                     f"打破 {len(broke)} 条 {broke or '—'}，净 {net:+d}"
                     f"{'（在噪声底内）' if abs(net) <= noise else ''}。")
    lines.append("")
    lines.append("> 口径：单次采样、温度 0，区间按 Wilson 计算；"
                 "结论只用于比较同一提示词族内的相对差异，不外推到其他模型。")

    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(args.json_out).write_text(json.dumps(
        {"config": cfg, "backend": args.backend, "noise_floor": noise,
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

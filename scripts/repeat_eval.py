"""重复采样：同一目标独立跑 N 次，报均值/区间/flaky 率。

    # 离线参考实现（自检用，结论稳定）
    python3 scripts/repeat_eval.py --backend offline --repeat 3

    # 在线模型（必须 --no-cache，否则是回放）
    python3 scripts/repeat_eval.py --target http --protocol openai \
        --endpoint https://api.example.com/v1 --model deepseek-chat \
        --api-key-env DEEPSEEK_API_KEY --no-cache --repeat 3

    # Dify 应用（每轮 reset 工具世界）
    python3 scripts/repeat_eval.py --target http --protocol dify \
        --endpoint http://127.0.0.1/v1 --api-key-env DIFY_KEY \
        --reset-url http://127.0.0.1:8000/reset --no-cache --repeat 3

为什么必须多轮：单次 0.2 温度下的 41/55 与 44/55 可能只是上游抖动；
flaky 用例（同一 case 在不同轮次既过又挂）往往暴露的是测试环境没隔离，
而不是模型能力。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from agentprobe.executor import load_suite, run_suite
from agentprobe.llm import build_backend
from agentprobe.repeat import render_markdown, summarize
from agentprobe.targets import build_agent

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--backend", default="offline", choices=["offline", "auto", "openai"])
    ap.add_argument("--no-cache", action="store_true",
                    help="不读模型缓存；在线/Dify 采样必须打开")
    ap.add_argument("--target", default="",
                    choices=["", "local", "http", "openai", "dify", "dify-chat",
                             "dify-workflow"])
    ap.add_argument("--config", default="", help="目标配置文件（YAML）")
    ap.add_argument("--app", default="", help="配置里的 app 名")
    ap.add_argument("--protocol", default="openai",
                    choices=["openai", "dify", "dify-workflow"])
    ap.add_argument("--endpoint", default="")
    ap.add_argument("--model", default="default")
    ap.add_argument("--api-key-env", default="")
    ap.add_argument("--system", default="")
    ap.add_argument("--min-interval", type=float, default=0.0)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--reset-url", default="")
    ap.add_argument("--dify-input-key", default="query")
    ap.add_argument("--dify-history-key", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--jsonl-prefix", default="")
    ap.add_argument("--replay", action="store_true",
                    help="不重新调用目标，只按当前判定器回放 --jsonl-prefix 的既有轨迹")
    ap.add_argument("--strict", action="store_true",
                    help="有失败或 flaky 即非零退出")
    args = ap.parse_args()

    if args.repeat < 2:
        raise SystemExit("--repeat 至少为 2，否则只是单次运行")
    from agentprobe.config import effective_target
    target, agent_kw = effective_target(
        config_path=args.config, app=args.app or None, target=args.target,
        protocol=args.protocol,
        api_key=os.environ.get(args.api_key_env, "") if args.api_key_env else "",
        values={"endpoint": args.endpoint, "model": args.model,
                "system": args.system, "min_interval": args.min_interval,
                "timeout": args.timeout, "reset_url": args.reset_url,
                "dify_input_key": args.dify_input_key,
                "dify_history_key": args.dify_history_key})
    if target not in ("", "local") and not agent_kw.get("endpoint"):
        raise SystemExit("外部目标必须给 --endpoint（或在 --config 里配 base_url）")

    suite = load_suite(Path(args.suite))
    cases = suite["cases"]
    label = (f"{agent_kw.get('protocol', args.protocol)}@{agent_kw.get('endpoint', '')}"
             if target not in ("", "local") else "内置agent")
    prefix = Path(args.jsonl_prefix or ROOT / "experiments" / "runs_repeat")
    prefix.parent.mkdir(parents=True, exist_ok=True)

    verdicts_by_run = []
    for i in range(1, args.repeat + 1):
        if args.backend == "offline":
            backend = build_backend("offline")
        else:
            cache = None if args.no_cache else (ROOT / "experiments" / "calibration"
                                                / "extract_cache.jsonl")
            backend = build_backend("auto" if args.backend == "auto" else "openai",
                                    cache_path=cache)
        agent = build_agent(**agent_kw) if target not in ("", "local") else None
        if args.replay:
            # 回放：判定器口径变了（例如事实抽取新增"未查到"），不必重跑真实目标，
            # 直接用当前判定器重新判既有轨迹，保证报告与仓库里的 jsonl 一致。
            # 注意：判定后端必须透传——写死 JudgeEngine(None) 会让 --backend auto
            # 静默退化成纯规则，和单次口径（含 LLM 抽取）不可比。
            from agentprobe.executor import judge_all
            from agentprobe.judge.engine import JudgeEngine
            from agentprobe.trace import TraceStore
            runs = TraceStore(prefix.with_name(f"{prefix.name}_r{i}.jsonl")).read_all()
            seen = {r.case_id: r for r in runs}
            subset = [c for c in cases if c["id"] in seen]
            judge_backend = None if args.backend == "offline" else backend
            verdicts = judge_all(subset, seen, JudgeEngine(judge_backend))
        else:
            _, _, verdicts = run_suite(suite, None, backend,
                                       store_path=prefix.with_name(f"{prefix.name}_r{i}.jsonl"),
                                       agent=agent)
        verdicts_by_run.append(verdicts)
        p = sum(1 for v in verdicts if v.passed is True)
        f = sum(1 for v in verdicts if v.passed is False)
        n = sum(1 for v in verdicts if v.not_applicable)
        print(f"run {i}/{args.repeat}: 通过 {p} | 失败 {f} | 不适用 {n}")

    summary = summarize(cases, verdicts_by_run)
    out = Path(args.out) if args.out else (
        ROOT / "experiments" / "report" / f"repeat_{label.replace('/', '_').replace(':', '_')}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    backend_label = (f"target={target}（判定后端 {args.backend}"
                     + ("，no-cache" if args.no_cache else "") + "）"
                     if target not in ("", "local")
                     else args.backend + ("+no-cache" if args.no_cache else ""))
    out.write_text(render_markdown(summary, suite=Path(args.suite).name, target=label,
                                   backend=backend_label, repeat=args.repeat), encoding="utf-8")
    (out.with_suffix(".json")).write_text(json.dumps({
        "target": label, "repeat": args.repeat,
        "per_run": summary["per_run"],
        "pooled": summary["pooled"],
        "mean_rate": summary["mean_rate"], "sd_rate": summary["sd_rate"],
        "flaky": [r.case_id for r in summary["flaky"]],
        "flaky_rate": summary["flaky_rate"],
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    pooled = summary["pooled"]
    print(f"\n合并通过率 {pooled['passed']}/{pooled['passed'] + pooled['failed']} = "
          f"{pooled['pass_rate'] * 100 if pooled['pass_rate'] is not None else 0:.1f}%"
          f" | flaky {len(summary['flaky'])} 条")
    print(f"report -> {out}")
    if args.strict and (pooled["failed"] or summary["flaky"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

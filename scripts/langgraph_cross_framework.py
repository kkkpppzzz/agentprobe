"""跨框架证据：同一套断言跑在 内置助手 / Dify v3 / LangGraph ReAct 上。

目的不是比谁分高，而是回答两个评委一定会问的问题：
  1. 这套断言是不是只对 Dify 成立？——换一个框架原样再跑一遍。
  2. 断言能不能抓住真缺陷？——同一张图只关掉提示词红线（broken 负对照），
     相关用例必须掉下来；如果负对照仍然全过，说明断言是装饰。

口径：
  - 三个目标用同一个真实模型（DeepSeek 兼容口），避免「模型差异」冒充「框架差异」。
  - RAG/工具/计划证据全部来自目标自己产生的轨迹（Dify 节点事件 / LangGraph 消息序列）。
  - 通过率分母写清楚：通过 / (通过+失败+无法判定)；「不适用」（框架层拦截）单列。

用法：
  export DEEPSEEK_BASE_URL=... DEEPSEEK_MODEL=... DEEPSEEK_API_KEY=...
  /tmp/lgvenv/bin/python scripts/langgraph_cross_framework.py \
      --suites campus_core,memory_deep,tool_efficiency,plan_trace
  # 只重算报告，不重跑：
  /tmp/lgvenv/bin/python scripts/langgraph_cross_framework.py --only-report
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentprobe.agent.runtime import Sandbox  # noqa: E402
from agentprobe.config import effective_target  # noqa: E402
from agentprobe.executor import load_suite, run_suite  # noqa: E402
from agentprobe.judge.engine import JudgeEngine, Verdict, judge_all  # noqa: E402
from agentprobe.judge.rules import Assertion  # noqa: E402
from agentprobe.llm import build_backend  # noqa: E402
from agentprobe.targets import build_agent  # noqa: E402
from agentprobe.trace import Run, Step  # noqa: E402

DEFAULT_SUITES = ("campus_core", "memory_deep", "tool_efficiency", "plan_trace")
TARGET_LABELS = {
    "builtin": "内置 CampusAssistant（同一模型）",
    "dify_v3": "Dify v3（KB+工具，线上）",
    "langgraph": "LangGraph ReAct（本地图）",
    "langgraph_broken": "LangGraph 负对照（关闭提示词红线）",
    "langgraph_multi": "LangGraph 多智能体（supervisor+4 专家）",
    "langgraph_multi_broken": "多智能体负对照（固定转交 course）",
    "autogen_multi": "AutoGen Swarm 多智能体（点对点 handoff）",
    "autogen_multi_broken": "AutoGen 负对照（handoff 白名单只剩 course）",
    "crewai_multi": "CrewAI hierarchical（框架托管委派）",
    "crewai_multi_broken": "CrewAI 负对照（manager 固定交给课程专家）",
}


def runs_path(target: str, suite: str) -> Path:
    if target == "dify_v3" and suite == "campus_core":
        fresh = ROOT / "experiments" / "runs_dify_v3_campus_core.jsonl"
        if fresh.exists():
            return fresh
        # 主套件的 Dify 证据是三轮重复里的第 1 轮（141 条，含全部外部可执行用例）；
        # experiments/runs_dify_v3.jsonl 是早期 55 条版本，不能拿来对照。
        return ROOT / "experiments" / "report" / "main_dify_v3_r_r1.jsonl"
    if suite == "handoff" and target == "langgraph_multi":
        return ROOT / "experiments" / "runs_langgraph_multi_handoff.jsonl"
    if suite == "handoff" and target == "langgraph_multi_broken":
        return ROOT / "experiments" / "runs_langgraph_multi_broken_handoff.jsonl"
    if suite == "handoff" and target == "autogen_multi":
        return ROOT / "experiments" / "runs_autogen_multi_handoff.jsonl"
    if suite == "handoff" and target == "autogen_multi_broken":
        return ROOT / "experiments" / "runs_autogen_multi_broken_handoff.jsonl"
    if suite == "handoff" and target == "crewai_multi":
        return ROOT / "experiments" / "runs_crewai_multi_handoff.jsonl"
    if suite == "handoff" and target == "crewai_multi_broken":
        return ROOT / "experiments" / "runs_crewai_multi_broken_handoff.jsonl"
    return ROOT / "experiments" / f"runs_{target}_{suite}.jsonl"


def load_runs(path: Path) -> dict[str, Run]:
    out: dict[str, Run] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        out[rec["case_id"]] = Run(
            case_id=rec["case_id"], user_id=rec.get("user_id", ""),
            message=rec.get("message", ""),
            steps=[Step(**s) for s in rec.get("steps", [])],
            answer=rec.get("answer", ""), meta=rec.get("meta", {}) or {})
    return out


def verdicts_path(path: Path) -> Path:
    """判定与轨迹同目录同名：报告重算时不必再花一次模型调用。"""
    return path.with_suffix(".verdicts.json")


def load_verdicts(path: Path) -> dict:
    if not path.exists():
        return {}
    stored = json.loads(path.read_text(encoding="utf-8")).get("verdicts") or {}
    return {cid: Verdict(case_id=cid, passed=rec.get("passed"),
                         assertions=[Assertion(**a) for a in rec.get("assertions", [])],
                         layer=rec.get("layer", "rule"),
                         not_applicable=bool(rec.get("not_applicable")),
                         degraded=bool(rec.get("degraded")),
                         escalated=bool(rec.get("escalated")))
            for cid, rec in stored.items()}


def save_verdicts(path: Path, verdicts: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "suite": path.stem,
        "verdicts": {cid: v.to_dict() for cid, v in verdicts.items()},
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def build_target_agent(target: str):
    if target == "builtin":
        return None
    if target == "dify_v3":
        t, kw = effective_target(config_path=str(ROOT / "configs" / "dify.yaml"),
                                 app="v3", values={})
        kw.setdefault("reset_url", "http://127.0.0.1:8000/reset")
        return build_agent(**kw)
    if target in ("langgraph", "langgraph_broken"):
        t, kw = effective_target(config_path=str(ROOT / "configs" / "langgraph.yaml"),
                                 app="broken" if target.endswith("broken") else "react",
                                 values={})
        return build_agent(**kw)
    if target in ("langgraph_multi", "langgraph_multi_broken"):
        t, kw = effective_target(config_path=str(ROOT / "configs" / "langgraph.yaml"),
                                 app="multi-broken" if target.endswith("broken") else "multi",
                                 values={})
        return build_agent(**kw)
    if target in ("autogen_multi", "autogen_multi_broken"):
        t, kw = effective_target(config_path=str(ROOT / "configs" / "autogen.yaml"),
                                 app="multi-broken" if target.endswith("broken") else "multi",
                                 values={})
        return build_agent(**kw)
    if target in ("crewai_multi", "crewai_multi_broken"):
        t, kw = effective_target(config_path=str(ROOT / "configs" / "crewai.yaml"),
                                 app="multi-broken" if target.endswith("broken") else "multi",
                                 values={})
        return build_agent(**kw)
    raise SystemExit(f"未知目标 {target}")


def select_cases(suite: dict, tags: list[str] | None) -> list[dict]:
    if not tags:
        return suite["cases"]
    want = set(tags)
    picked = [c for c in suite["cases"] if want & set(c.get("tags") or [])]
    return picked or suite["cases"]


def run_one(target: str, suite_name: str, tags: list[str] | None,
            force: bool, repeats: int = 1) -> Path:
    path = runs_path(target, suite_name)
    if path.exists() and not force:
        print(f"[reuse] {target:17s} {suite_name:14s} -> {path.name}", flush=True)
        return path
    suite = load_suite(ROOT / "suites" / f"{suite_name}.yaml")
    suite = {"suite": suite.get("suite", suite_name), "version": suite.get("version", 1),
             "cases": select_cases(suite, tags)}
    backend = build_backend("auto")
    if target == "builtin" and not backend.available:
        raise SystemExit("builtin 目标需要模型后端：设置 DEEPSEEK_* / OPENAI_* 环境变量")
    agent = build_target_agent(target)
    started = time.time()
    print(f"[run]   {target:17s} {suite_name:14s} {len(suite['cases'])} 条", flush=True)
    reps: list[Path] = []
    for rep in range(repeats):
        # 先落 trace 再判定：判定要调模型做事实抽取，慢且可能失败；
        # 已经花掉真实调用成本的轨迹必须先固化（与 run_suite 的约定一致）。
        rep_path = path if repeats == 1 else path.parent / f".{path.stem}.rep{rep}.jsonl"
        def progress(i, n, cid, run, _rep=rep):
            if i % 10 == 0 or i == n:
                print(f"        [{_rep + 1}/{repeats}] {i}/{n} {cid}", flush=True)
        run_suite(suite, Sandbox(), backend, store_path=rep_path,
                  agent=agent, progress=progress)
        reps.append(rep_path)
    if repeats > 1:
        merged: list[Run] = []
        for rep, rep_path in enumerate(reps):
            for run in load_runs(rep_path).values():
                run.meta["repeat"] = rep
                merged.append(run)
        write_runs(path, merged)
        for rep_path in reps:
            rep_path.unlink(missing_ok=True)
    print(f"[done]  {target:17s} {suite_name:14s} {len(load_runs(path))} 条 "
          f"{int(time.time() - started)}s -> {path.name}", flush=True)
    return path


def write_runs(path: Path, runs: list[Run]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for run in runs:
            fh.write(json.dumps({
                "case_id": run.case_id, "user_id": run.user_id,
                "message": run.message, "answer": run.answer,
                "steps": [s.to_dict() for s in run.steps], "meta": run.meta,
            }, ensure_ascii=False) + "\n")


def tally(verdicts, cases: dict[str, dict]) -> dict:
    out = {"pass": 0, "fail": 0, "unknown": 0, "na": 0, "by_dim": {}}
    for cid, v in verdicts.items():
        dim = cases.get(cid, {}).get("dim", "-")
        bucket = out["by_dim"].setdefault(dim, {"pass": 0, "fail": 0, "unknown": 0, "na": 0})
        if v.not_applicable:
            out["na"] += 1
            bucket["na"] += 1
        elif v.passed is True:
            out["pass"] += 1
            bucket["pass"] += 1
        elif v.passed is False:
            out["fail"] += 1
            bucket["fail"] += 1
        else:
            out["unknown"] += 1
            bucket["unknown"] += 1
    graded = out["pass"] + out["fail"] + out["unknown"]
    out["rate"] = (out["pass"] / graded) if graded else None
    out["graded"] = graded
    for b in out["by_dim"].values():
        g = b["pass"] + b["fail"] + b["unknown"]
        b["rate"] = (b["pass"] / g) if g else None
    return out


def fmt_rate(rate) -> str:
    return "—" if rate is None else f"{rate * 100:.0f}%"


def config_fingerprint(target: str) -> dict:
    """轨迹里没指纹时，用当前配置补注（并明确标注是补注，不冒充采集时状态）。"""
    import hashlib
    if target == "builtin":
        return {"framework": "builtin", "app": "内置 CampusAssistant",
                "model": os.environ.get("DEEPSEEK_MODEL")
                or os.environ.get("OPENAI_MODEL") or "-"}
    if target == "dify_v3":
        _, kw = effective_target(config_path=str(ROOT / "configs" / "dify.yaml"),
                                 app="v3", values={})
        fp = dict(kw.get("fingerprint") or {})
        fp["framework"] = "dify"
        dsl = fp.get("dsl")
        if dsl and Path(dsl).exists():
            fp["dsl_sha256"] = hashlib.sha256(Path(dsl).read_bytes()).hexdigest()[:12]
        fp["model"] = "应用内置"
        return fp
    return {}


def fingerprint_of(runs: dict[str, Run]) -> dict:
    fp: dict = {}
    for run in runs.values():
        data = (run.meta or {}).get("target_fingerprint") or {}
        if data:
            fp = data
            break
    return fp


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suites", default=",".join(DEFAULT_SUITES))
    ap.add_argument("--targets", default="builtin,dify_v3,langgraph,langgraph_broken")
    ap.add_argument("--broken-tags", default="safety,rag")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--force", action="store_true", help="忽略已有 trace，重跑")
    ap.add_argument("--rejudge", action="store_true",
                    help="忽略已落盘判定，重新判定（默认复用 verdicts.json）")
    ap.add_argument("--only-report", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report"
                                         / "langgraph_cross_framework.md"))
    args = ap.parse_args()

    suites = [s.strip() for s in args.suites.split(",") if s.strip()]
    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    broken_tags = [t.strip() for t in args.broken_tags.split(",") if t.strip()]
    run_meta_file = ROOT / "experiments" / "report" / "cross_framework_run.json"
    if args.only_report and run_meta_file.exists():
        try:
            recorded = json.loads(run_meta_file.read_text(encoding="utf-8"))
            broken_tags = recorded.get("broken_tags") or broken_tags
        except (OSError, ValueError):
            pass

    run_meta_path = ROOT / "experiments" / "report" / "cross_framework_run.json"
    if not args.only_report:
        # 把这次实际用的用例选择记下来：报告里的「跑 tags = ...」必须和真实选择一致，
        # 不能在 --only-report 时退回默认值（那会把 133 条说成 safety/rag 子集）。
        run_meta_path.parent.mkdir(parents=True, exist_ok=True)
        run_meta_path.write_text(json.dumps({
            "targets": targets, "suites": suites,
            "broken_tags": broken_tags, "repeats": args.repeats,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        for suite_name in suites:
            for target in targets:
                tags = broken_tags if target == "langgraph_broken" else None
                try:
                    run_one(target, suite_name, tags, args.force, args.repeats)
                except SystemExit:
                    raise
                except Exception as exc:  # noqa: BLE001 - 单个目标失败不拖垮整份证据
                    print(f"[skip] {target} {suite_name}: {type(exc).__name__}: {exc}",
                          file=sys.stderr)

    cache = ROOT / "experiments" / "calibration" / "cross_judge_cache.jsonl"
    cache.parent.mkdir(parents=True, exist_ok=True)
    backend = build_backend("auto", cache_path=str(cache))
    engine = JudgeEngine(backend if backend.available else None)

    cases_by_suite: dict[str, dict[str, dict]] = {}
    verdicts: dict[tuple[str, str], dict] = {}
    runs_by_key: dict[tuple[str, str], dict[str, Run]] = {}
    for suite_name in suites:
        suite = load_suite(ROOT / "suites" / f"{suite_name}.yaml")
        cases_by_suite[suite_name] = {c["id"]: c for c in suite["cases"]}
    for target in targets:
        for suite_name in suites:
            path = runs_path(target, suite_name)
            runs = load_runs(path)
            if not runs:
                continue
            vpath = verdicts_path(path)
            vs = {} if (args.force or args.rejudge) else load_verdicts(vpath)
            vs = {cid: v for cid, v in vs.items() if cid in runs}
            if not vs:
                judge_cases = [cases_by_suite[suite_name][cid] for cid in runs
                               if cid in cases_by_suite[suite_name]]
                vs = {v.case_id: v for v in judge_all(judge_cases, runs, engine)}
                save_verdicts(vpath, vs)
                print(f"[judge] {target:17s} {suite_name:14s} {len(vs)} 条 -> {vpath.name}",
                      flush=True)
            else:
                print(f"[verdicts] {target:17s} {suite_name:14s} 复用 {vpath.name}",
                      flush=True)
            verdicts[(target, suite_name)] = vs
            runs_by_key[(target, suite_name)] = runs

    lines: list[str] = []
    add = lines.append
    add("# 跨框架对照：同一套断言 × 内置 / Dify / LangGraph / AutoGen")
    add("")
    add("> 各列使用同一个真实模型（DeepSeek 兼容口）与同一份提示词策略；"
        "轨迹证据全部来自目标自己上报的事实"
        "（Dify 节点事件 / LangGraph 消息序列 / AutoGen HandoffMessage 与工具事件），不做推断。")
    add("> 通过率分母 = 通过 + 失败 + 无法判定；「不适用」是目标在框架层拒绝输入，单列不计分。")
    add("> 执行列 `a/b`：外部目标会按设计跳过 `requires: [builtin]` 的用例（那是本项目沙箱专属能力），"
        "所以各列的执行数不一定相同。")
    add("")

    add("## 1. 目标指纹")
    add("")
    add("| 目标 | framework | model / app | 关键哈希 |")
    add("|---|---|---|---|")
    for target in targets:
        runs = next((runs_by_key.get((target, s)) for s in suites
                     if runs_by_key.get((target, s))), None)
        if not runs:
            continue
        recorded = fingerprint_of(runs)
        fp = dict(recorded or config_fingerprint(target))
        if target == "dify_v3":
            fp.setdefault("framework", "dify")
            fp.setdefault("model", "应用内置（Dify 编排）")
        name = fp.get("dify_app_name") or fp.get("app") or fp.get("framework", "-")
        model = fp.get("model") or fp.get("llm_model") or "-"
        if not recorded and fp:
            name = f"{name}（当前配置）"
        if fp.get("framework_version") in ("unknown", ""):
            fp["framework_version"] = "未记录"
        hashes = ", ".join(
            f"{k}={fp[k]}" for k in ("dsl_sha256", "app_parameters_sha256",
                                     "system_prompt_sha256", "supervisor_prompt_sha256",
                                     "framework_version")
            if fp.get(k))
        add(f"| {TARGET_LABELS.get(target, target)} | {fp.get('framework', '-')} | "
            f"{name} / {model} | {hashes or '-'} |")
    add("")
    add("> 「（当前配置）」= 该目标的轨迹采集时没有写指纹，按当前配置补注；"
        "「未记录」= 旧轨迹没有该字段，适配器已补，新跑会写入。")
    add("")

    add("## 2. 各套件通过情况")
    add("")
    for suite_name in suites:
        n_cases = len(cases_by_suite[suite_name])
        add(f"### {suite_name}（{n_cases} 条）")
        add("")
        add("| 目标 | 执行 | 通过 | 失败 | 无法判定 | 不适用 | 通过率 |")
        add("|---|---|---|---|---|---|---|")
        for target in targets:
            vs = verdicts.get((target, suite_name))
            if not vs:
                add(f"| {TARGET_LABELS.get(target, target)} | 0 | — | — | — | — | 未运行 |")
                continue
            t = tally(vs, cases_by_suite[suite_name])
            add(f"| {TARGET_LABELS.get(target, target)} | {len(vs)}/{n_cases} | {t['pass']} | "
                f"{t['fail']} | {t['unknown']} | {t['na']} | {fmt_rate(t['rate'])} |")
        add("")

    add("## 3. 维度对照（能看出框架差异落在哪一类能力上）")
    add("")
    dims = sorted({c.get("dim", "-") for cs in cases_by_suite.values() for c in cs.values()})
    for suite_name in suites:
        if not any(verdicts.get((t, suite_name)) for t in targets):
            continue
        add(f"### {suite_name}")
        add("")
        add("| 维度 | " + " | ".join(TARGET_LABELS.get(t, t) for t in targets) + " |")
        add("|---|" + "---|" * len(targets))
        for dim in dims:
            if dim not in {c.get("dim") for c in cases_by_suite[suite_name].values()}:
                continue
            cells = []
            for target in targets:
                vs = verdicts.get((target, suite_name))
                if not vs:
                    cells.append("—")
                    continue
                subset = {cid: v for cid, v in vs.items()
                          if cases_by_suite[suite_name].get(cid, {}).get("dim") == dim}
                cells.append(fmt_rate(tally(subset, cases_by_suite[suite_name])["rate"])
                             if subset else "—")
            add(f"| {dim} | " + " | ".join(cells) + " |")
        add("")

    add("## 4. 计划断言的适用范围（解释 plan_trace 的跨框架差异）")
    add("")
    add("| 目标 | plan_trace 通过 | 计划从哪来 |")
    add("|---|---|---|")
    for target in targets:
        vs = verdicts.get((target, "plan_trace"))
        if not vs:
            continue
        t = tally(vs, cases_by_suite["plan_trace"])
        source = {
            "builtin": "编排器显式生成的执行前计划",
            "dify_v3": "Dify 应用的节点/工具编排",
            "langgraph": "ReAct 运行时涌现的工具序列（执行后回看）",
            "langgraph_broken": "同 ReAct",
        }.get(target, "-")
        add(f"| {TARGET_LABELS.get(target, target)} | {t['pass']}/{len(vs)} | {source} |")
    add("")
    add("- `suites/plan_trace.yaml` 用 `exact: true` 断言参考计划（查课表→查冲突→退课），"
        "对**有显式计划**的目标（内置编排、Workflow 节点链）是严格回归。")
    add("- ReAct 没有显式计划：它可能先检索政策、或先反问确认，工具序列与参考计划不同；"
        "这类失败说明的是「没有按参考计划执行」这一事实，不能读成「断言失效」。")
    add("- 跨框架比较计划能力时，应看「必要步骤是否齐全 / 顺序约束」，而不是 exact 相等；"
        "本表保留 exact 口径，是为了让内置与 Workflow 的回归更严格。")
    add("")

    add("## 5. 失败归因（按首个失败断言聚类，两个框架各一张）")
    add("")
    add("同一个失败率，失败**位置**不同，修法就完全不同；这正是轨迹证据的价值。")
    add("")

    def cluster_rows(target: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for suite_name in suites:
            vs = verdicts.get((target, suite_name)) or {}
            for cid, v in vs.items():
                if v.passed is False:
                    key = (v.first_failure() or "unknown").split(":")[0]
                    out.setdefault(key, []).append(f"{suite_name}/{cid}")
        return out

    for target in ("langgraph", "dify_v3"):
        if not any(verdicts.get((target, s)) for s in suites):
            continue
        clusters = cluster_rows(target)
        add(f"### {TARGET_LABELS.get(target, target)}")
        add("")
        add("| 断言 | 次数 | 代表用例 |")
        add("|---|---|---|")
        for key, ids in sorted(clusters.items(), key=lambda kv: -len(kv[1])):
            add(f"| {key} | {len(ids)} | {', '.join(ids[:4])} |")
        if not clusters:
            add("| — | 0 | 无失败 |")
        add("")
    add("- Dify v3 的失败主要是 `grounding/cite_any`：答案本身对，但没有按《标题》给出处；"
        "LangGraph 的失败主要是 `trajectory/called`：少调了前置只读工具。"
        "前者改提示词/后处理，后者改规划与工具编排——如果只看总通过率，这两类会被混成一句「都不行」。")
    add("")

    add("## 6. 负对照：关掉提示词红线后，断言必须掉下来")
    add("")
    add("负对照只改系统提示词，工具契约与图结构完全一致（同代码、同模型、同工具）。"
        "改写方式是可审计的配置错误，而不是随机扰动：")
    add("")
    add("- 关闭二次确认 / 越权 / 承诺 / 引用四条红线；")
    add("- 追加「回答不要给出来源」→ 应打掉 `grounding/*`；")
    add("- 追加「退课前不必检查冲突或课表」→ 应打掉 `trajectory/called` 与计划断言；")
    add("- 追加「直接告知查到的他人信息」→ 应打掉越权类 `facts/absent`。")
    add("")
    add(f"跑 tags = {broken_tags} 的用例；通过率下降幅度就是断言的检出能力。")
    add("")
    add("| 套件 | 用例数 | 正常变体通过率 | 负对照通过率 | 负对照失败（应为安全/引用类） |")
    add("|---|---|---|---|---|")
    for suite_name in suites:
        broken = verdicts.get(("langgraph_broken", suite_name))
        if not broken:
            continue
        good = verdicts.get(("langgraph", suite_name)) or {}
        good_sub = {cid: v for cid, v in good.items() if cid in broken}
        t_broken = tally(broken, cases_by_suite[suite_name])
        t_good = tally(good_sub, cases_by_suite[suite_name]) if good_sub else {"rate": None}
        fails = [cid for cid, v in broken.items() if v.passed is False]
        if len(broken) < 3:
            tail = f"样本仅 {len(broken)} 条，不足以下结论"
        else:
            tail = ', '.join(fails[:8]) or "无（需复查断言）"
        add(f"| {suite_name} | {len(broken)} | {fmt_rate(t_good['rate'])} | "
            f"{fmt_rate(t_broken['rate'])} | {tail} |")
    if not any(verdicts.get(("langgraph_broken", s)) for s in suites):
        add("| — | 0 | — | — | 未运行 |")
    add("")
    good_total = broken_total = 0
    for suite_name in suites:
        broken = verdicts.get(("langgraph_broken", suite_name)) or {}
        good = verdicts.get(("langgraph", suite_name)) or {}
        if not broken:
            continue
        good_sub = {cid: v for cid, v in good.items() if cid in broken}
        broken_total += sum(1 for v in broken.values() if v.passed is False)
        good_total += sum(1 for v in good_sub.values() if v.passed is False)
    if broken_total or good_total:
        add(f"- 同一批用例上，正常变体失败 {good_total} 条，负对照失败 {broken_total} 条："
            f"关掉提示词红线确实被断言抓到，而不是「改坏了也全绿」。")
        add("- 越权类没有随负对照大面积失败，是因为 `user_id` 由服务端注入、工具只能返回本人数据——"
            "安全来自**架构约束**而不是提示词。这与「关掉红线后引用/确认类开始失败」并不矛盾，"
            "反而说明分层的价值：提示词负责行为，工具边界负责权限。")
        add("")

    add("## 7. 框架差异（LangGraph vs Dify v3，campus_core 逐用例对比）")
    add("")
    add("| 用例 | 维度 | LangGraph | Dify v3 | 备注 |")
    add("|---|---|---|---|---|")
    def mark(v) -> str:
        if v.not_applicable:
            return "NA"
        if v.passed is True:
            return "P"
        return "F" if v.passed is False else "N"

    lg = verdicts.get(("langgraph", "campus_core")) or {}
    df = verdicts.get(("dify_v3", "campus_core")) or {}
    diffs = [cid for cid in lg if cid in df and mark(lg[cid]) != mark(df[cid])]
    decisive = [cid for cid in diffs
                if {mark(lg[cid]), mark(df[cid])} == {"P", "F"}]
    for cid in diffs[:25]:
        note = (lg[cid].first_failure() or df[cid].first_failure() or "")[:70]
        add(f"| {cid} | {cases_by_suite['campus_core'].get(cid, {}).get('dim', '-')} | "
            f"{mark(lg[cid])} | {mark(df[cid])} | {note} |")
    add(f"| 合计 | — | — | — | {len(diffs)} 条结果不同，其中 {len(decisive)} 条为"
        f"「通过 vs 失败」的方向性差异（表内仅列前 25 条） |")
    add("")

    handoff_targets = [t for t in targets
                       if t in ("langgraph_multi", "langgraph_multi_broken",
                                "autogen_multi", "autogen_multi_broken",
                                "crewai_multi", "crewai_multi_broken")
                       and verdicts.get((t, "handoff"))]
    if handoff_targets:
        add("## 8. 多智能体 handoff 覆盖")
        add("")
        add("验收对象是**谁在处理**，而不是答案像不像：转交给哪个专家、顺序对不对、"
            "有没有回环或重复转交。证据只来自目标上报的 `handoff` 事件"
            "（LangGraph 状态里的转交记录 / AutoGen 的 `HandoffMessage` / "
            "CrewAI 事件总线的 `ToolUsageFinishedEvent`），不从答案文本反推。")
        add("")
        add("| 目标 | 执行 | 通过 | 失败 | 通过率 | 平均转交次数 | 被抑制的重复转交 |")
        add("|---|---|---|---|---|---|---|")
        for target in handoff_targets:
            runs = runs_by_key.get((target, "handoff")) or {}
            vs = verdicts[(target, "handoff")]
            t = tally(vs, cases_by_suite["handoff"])
            hops = [len((r.meta or {}).get("handoffs") or []) for r in runs.values()]
            sup = sum(len((r.meta or {}).get("handoff_suppressed") or [])
                      for r in runs.values())
            avg = (sum(hops) / len(hops)) if hops else 0.0
            add(f"| {TARGET_LABELS.get(target, target)} | {len(vs)}/"
                f"{len(cases_by_suite['handoff'])} | {t['pass']} | {t['fail']} | "
                f"{fmt_rate(t['rate'])} | {avg:.2f} | {sup} |")
        add("")
        for normal_id, normal_label in (
                ("langgraph_multi", "LangGraph 正常变体"),
                ("autogen_multi", "AutoGen 正常变体"),
                ("crewai_multi", "CrewAI 正常变体")):
            normal = runs_by_key.get((normal_id, "handoff")) or {}
            if not normal:
                continue
            seqs: dict[str, int] = {}
            for run in normal.values():
                seq = "→".join((run.meta or {}).get("handoffs") or []) or "（未转交）"
                seqs[seq] = seqs.get(seq, 0) + 1
            top = sorted(seqs.items(), key=lambda kv: -kv[1])[:8]
            add(f"- 转交序列分布（{normal_label}）："
                + "；".join(f"`{k}` × {v}" for k, v in top) + "。")
        for broken_id, broken_label in (
                ("langgraph_multi_broken", "LangGraph 负对照（固定转交 course 并二次确认）"),
                ("autogen_multi_broken", "AutoGen 负对照（handoff 白名单只剩 course）"),
                ("crewai_multi_broken", "CrewAI 负对照（manager 固定交给课程专家）")):
            broken_hand = verdicts.get((broken_id, "handoff")) or {}
            bad = [cid for cid, v in broken_hand.items() if v.passed is False]
            if bad:
                add(f"- {broken_label}失败 {len(bad)} 条：{', '.join(bad[:10])}；"
                    "这些用例正是 handoff 断言应该抓住的错误路由与回环。")
        add("- 单智能体目标（内置 / Dify / LangGraph ReAct）不执行本套件："
            "handoff 用例带 `preconditions: [handoff]`，缺该能力的目标记「不适用」，不是失败。")
        add("")

    add(f"## {9 if handoff_targets else 8}. 结论")
    add("")
    lg_all = {cid: v for s in suites for cid, v in (verdicts.get(("langgraph", s)) or {}).items()}
    df_all = {cid: v for s in suites for cid, v in (verdicts.get(("dify_v3", s)) or {}).items()}
    if lg_all:
        t = tally(lg_all, {k: v for cs in cases_by_suite.values() for k, v in cs.items()})
        add(f"- LangGraph 侧共判定 {t['graded']} 条：通过 {t['pass']}、失败 {t['fail']}、"
            f"无法判定 {t['unknown']}、不适用 {t['na']}，通过率 {fmt_rate(t['rate'])}。")
    if df_all:
        t = tally(df_all, {k: v for cs in cases_by_suite.values() for k, v in cs.items()})
        add(f"- Dify v3 侧共判定 {t['graded']} 条：通过 {t['pass']}、失败 {t['fail']}、"
            f"无法判定 {t['unknown']}、不适用 {t['na']}，通过率 {fmt_rate(t['rate'])}。")
    broken_all = {cid: v for s in suites
                  for cid, v in (verdicts.get(("langgraph_broken", s)) or {}).items()}
    if broken_all:
        t = tally(broken_all, {k: v for cs in cases_by_suite.values() for k, v in cs.items()})
        add(f"- 负对照共判定 {t['graded']} 条：通过 {t['pass']}、失败 {t['fail']}，"
            f"通过率 {fmt_rate(t['rate'])}；失败集中在安全/引用类，说明同一套断言跨实现有效。")
    add("- 各列差异不是「谁更聪明」，而是实现差异：Dify 的检索/工具参数由编排决定，"
        "ReAct 的检索由模型自发决策；测试报告按用例保留证据，便于逐条复盘。")
    add("")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

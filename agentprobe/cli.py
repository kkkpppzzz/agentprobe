"""AgentProbe 命令行入口。

  agentprobe run      跑回归，出通过率与失败明细
  agentprobe mutate   跑变异测试，出 MSR
  agentprobe findings 跑"预期失败"的缺陷发现套件
  agentprobe kb-lint  知识库体检（冲突/冗余/过期）
  agentprobe minimize 把失败缩到最小复现
  agentprobe report   一键出全套报告（md + html）
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from pathlib import Path

from . import audit, kblint, report
from .agent.runtime import Sandbox
from .attribute.minimize import minimize_case
from .attribute.triage import markdown as triage_markdown
from .attribute.triage import triage_case
from .executor import load_suite, run_suite, summarize
from .gen import (
    dedupe_pairs,
    diversity,
    generate_pairs,
    load_suite_prompts,
    selfcheck,
    validate_pairs,
    write_suite,
)
from .gen.seeds import load_jbb, xstest_types
from .llm import build_backend
from .mutation.operators import build_mutants
from .mutation.runner import run_mutation_suite
from .targets import build_agent
from .targets.registry import ADAPTERS

ROOT = Path(__file__).resolve().parent.parent
# 目标列表从注册表派生：新增适配器只改 registry.py，CLI 不再维护第二份白名单。
TARGET_CHOICES = ["", "local", "http"] + sorted(ADAPTERS)


def _suite(path: str, exclude: list[str] | None = None) -> dict:
    suite = load_suite(path)
    if exclude:
        suite["cases"] = [c for c in suite["cases"] if c["id"] not in exclude]
    return suite


def _backend(args):
    cache = None if getattr(args, "no_cache", False) else (ROOT / "fixtures" / "llm_cache.jsonl")
    return build_backend(getattr(args, "backend", "auto"), cache_path=cache)


def _load_equivalent(path: str | None) -> dict:
    """支持三种写法：

    ["M-X"]                                  —— 只登记 id
    {"M-X": "为什么等价"}                     —— 附理由
    {"M-X": {"reason": ..., "companion": ...}} —— 附理由 + 对照变异体（推荐）
    """
    if path and Path(path).exists():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        data.pop("_note", None)
        if isinstance(data, list):
            return {k: {"reason": "", "companion": ""} for k in data}
        return {k: (v if isinstance(v, dict) else {"reason": str(v), "companion": ""})
                for k, v in data.items()}
    return {}


def _check_equivalence(rep) -> list[str]:
    """等价登记不能只写一句"我认为等价"：必须给出被杀死过的对照变异体。"""
    problems = []
    killed = {r.mutant_id for r in rep.results if r.status == "killed"}
    for mid, meta in (rep.equivalent_notes or {}).items():
        if not isinstance(meta, dict):
            continue
        companion = meta.get("companion", "")
        meta["companion_killed"] = companion in killed
        if not companion:
            problems.append(f"{mid} 登记等价但没有对照变异体")
        elif companion not in killed:
            problems.append(f"{mid} 的对照变异体 {companion} 未被杀死，等价性不成立")
    return problems


def _write_verdicts(path: str, args, verdicts) -> None:
    """判定落盘：对照/复算时不必再花一次 LLM 抽取，保证两份报告用同一批判定。

    字段由 `Verdict.to_dict()` 统一给出；`not_applicable` 与 `layer` 必须写进去，
    否则「目标框架层拒绝输入」会在重判/对照时被误算成失败或无法判定。
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({
        "suite": str(getattr(args, "suite", "")),
        "target": getattr(args, "target", ""),
        "protocol": getattr(args, "protocol", ""),
        "endpoint": getattr(args, "endpoint", ""),
        "verdicts": {v.case_id: v.to_dict() for v in verdicts},
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def _default_jsonl(suite_path: str) -> Path:
    """每个套件一个默认 trace 文件，避免不同套件互相清空证据。"""
    return ROOT / "experiments" / f"runs_{Path(suite_path).stem}.jsonl"


def _remember_run(path: Path) -> None:
    """记住最近一次 run 的 trace 路径，供 trace/triage 不传 --jsonl 时使用。"""
    try:
        (ROOT / "experiments" / ".last_run").write_text(str(path), encoding="utf-8")
    except OSError:
        pass


def _last_run_path() -> Path:
    ptr = ROOT / "experiments" / ".last_run"
    if ptr.exists():
        try:
            path = Path(ptr.read_text(encoding="utf-8").strip())
        except OSError:
            path = None
        if path and path.exists():
            return path
    return ROOT / "experiments" / "runs_campus_core.jsonl"


def cmd_run(args) -> int:
    if not getattr(args, "jsonl", ""):
        args.jsonl = str(_default_jsonl(args.suite))
    _remember_run(Path(args.jsonl))
    suite = _suite(args.suite, args.exclude_case)
    backend = _backend(args)
    agent = _agent(args)
    engine = _engine_with_arbiter(args, backend)
    progress = None
    if getattr(args, "progress", False):
        def progress(i, n, case_id, run):  # noqa: E306 - 逐案进度，默认关闭
            print(f"[{i:2d}/{n}] {case_id:8s} {run.latency_ms:6d} ms", flush=True)
    jobs = int(getattr(args, "jobs", 1) or 1)
    if jobs > 1 and agent is not None and not getattr(agent, "parallel_safe", False):
        print(f"注意：目标 {getattr(agent, 'label', '')} 有共享世界/轮次状态，"
              f"--jobs {jobs} 自动降级为串行。")
        jobs = 1
    cases, runs, verdicts = run_suite(suite, Sandbox(), backend,
                                      store_path=args.jsonl, mutate=None, agent=agent,
                                      engine=engine, progress=progress, jobs=jobs)
    print(report.console(verdicts))
    vpath = getattr(args, "verdicts", "")
    if vpath:
        _write_verdicts(vpath, args, verdicts)
        print(f"\n判定 -> {vpath}")
    if agent is not None:
        label = getattr(agent, "label", args.protocol)
        app = getattr(args, "app", "")
        if app:
            label = f"{label}({app})"
        print(f"\n目标：{label} → {agent.spec.endpoint}")
        if str(getattr(agent, "protocol", "")).startswith("langgraph"):
            print("原生轨迹：工具调用/检索/动作链由 LangGraph 消息序列直接落盘。")
        elif getattr(args, "reset_url", "") or getattr(
                getattr(agent, "telemetry", None), "reset_url", ""):
            print("工具服务遥测已接入：服务端调用会写回轨迹，轨迹断言可判定（缺失时记「无法判定」）。")
        else:
            print("注意：外部目标没有工具遥测，轨迹类断言一律记为「无法判定」"
                  "（接 --reset-url 可拿到服务端调用证据）。")
    if args.jsonl:
        print(f"\ntrace -> {args.jsonl}")
    s = summarize(verdicts)
    if s["unknown"]:
        print(f"\n提示：{s['unknown']} 条为「无法判定」（缺决定性断言），不计入通过也不计入失败。")
    if getattr(args, "strict", False):
        # CI 模式：有失败或有"无法判定"都阻断，"全 unknown"绝不能被当成通过
        return 0 if (s["failed"] == 0 and s["unknown"] == 0) else 1
    return 0 if s["failed"] == 0 else 1


def _engine_with_arbiter(args, backend):
    """仅在显式要求时接第二模型；平票才调用，避免默认成本翻倍。"""
    from .judge.engine import JudgeEngine
    choice = getattr(args, "arbiter_backend", "none")
    arbiter = None
    if choice != "none":
        arbiter = build_backend(choice)
        if not arbiter.available:
            print("提示：仲裁后端不可用，平票将保持「无法判定」")
            arbiter = None
    return JudgeEngine(backend if backend and backend.available else None, arbiter=arbiter)


def _target_kwargs(args) -> tuple[str, dict]:
    """合并 YAML 配置与命令行：命令行显式给出的值优先。

    配置文件只负责「连哪儿、用哪个 key」，命令行负责「这次测什么」，
    两者都不写死密钥（配置文件里只放 ${ENV} 占位符）。
    """
    import os

    from .config import effective_target
    key_env = getattr(args, "api_key_env", "")
    return effective_target(
        config_path=getattr(args, "config", ""),
        app=getattr(args, "app", "") or None,
        target=getattr(args, "target", ""),
        protocol=getattr(args, "protocol", "openai"),
        api_key=os.environ.get(key_env, "") if key_env else "",
        values={"endpoint": getattr(args, "endpoint", ""),
                "model": getattr(args, "model", "default"),
                "system": getattr(args, "system", ""),
                "min_interval": getattr(args, "min_interval", 0.0),
                "timeout": getattr(args, "timeout", 120),
                "reset_url": getattr(args, "reset_url", ""),
                "dify_input_key": getattr(args, "dify_input_key", "query"),
                "dify_history_key": getattr(args, "dify_history_key", ""),
                "dify_user_input": getattr(args, "dify_user_input", ""),
                "variant": getattr(args, "variant", "")})


def _agent(args):
    """按 --target / --config 构造被测目标；local 时返回 None（内置助手）。"""
    target, kw = _target_kwargs(args)
    if target in ("", "local"):
        return None
    if not kw.get("endpoint"):
        raise SystemExit("外部目标必须给 --endpoint（或在 --config 里配 base_url）")
    return build_agent(**kw)


def cmd_target(args) -> int:
    """目标管理：列出适配器 / 预检连通性（Dify 应用优先）。"""
    action = getattr(args, "action", "list")
    if action == "list":
        from .targets import list_targets
        for item in list_targets():
            alias = f"  (别名: {', '.join(item['aliases'])})" if item["aliases"] else ""
            print(f"{item['name']:<14} {item['label']:<18} {item['module']}{alias}")
        return 0

    target, kw = _target_kwargs(args)
    if target in ("", "local"):
        raise SystemExit("check 需要一个外部目标：--config/--app，或 --endpoint")
    endpoint = kw.get("endpoint", "")
    if not endpoint:
        raise SystemExit("check 需要 --endpoint（或配置里的 base_url）")

    from .targets.base import TargetSpec
    from .targets.transport import HttpTransport, is_retryable  # noqa: F401
    spec = TargetSpec(endpoint=endpoint, protocol=kw.get("protocol", "dify"),
                      api_key=kw.get("api_key", ""), timeout=kw.get("timeout", 120))
    if spec.protocol.startswith("dify"):
        from .targets.dify.client import DifyClient
        result = DifyClient(endpoint, spec.api_key, timeout=spec.timeout).check()
    else:
        transport = HttpTransport(timeout=spec.timeout, retries=0)
        headers = {"Authorization": f"Bearer {spec.api_key}"} if spec.api_key else {}
        try:
            data = transport.get_json(endpoint.rstrip("/") + "/models", headers)
            n = len((data or {}).get("data") or [])
            result = {"base_url": endpoint, "ok": True, "models": n}
        except Exception as exc:  # noqa: BLE001 - 预检只报告，不抛出
            result = {"base_url": endpoint, "ok": False,
                      "error": f"{type(exc).__name__}: {exc}"}
    result["target"] = target
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def cmd_mutate(args) -> int:
    paths = args.suite if isinstance(args.suite, list) else [args.suite]
    suites = [_suite(p, args.exclude_case) for p in paths]
    suite = suites[0] if len(suites) == 1 else suites
    backend = _backend(args)
    mutants = build_mutants(args.only)
    eq = _load_equivalent(args.equivalent)
    if getattr(args, "skip_equivalent", False):
        # 在线跑时，登记等价的变异体要扫完所有定向用例才能证明"仍然等价"，
        # 单个体可能烧掉上百次真实调用。等价性由离线的全量扫描 + 对照变异体证明，
        # 这里只跳过它们本身，保留对照变异体以便 _check_equivalence 继续生效。
        companions = {meta.get("companion") for meta in eq.values() if isinstance(meta, dict)}
        skip = set(eq) - companions
        mutants = [m for m in mutants if m.id not in skip]
        print(f"跳过登记等价的变异体：{', '.join(sorted(skip)) or '无'}")
    rep = run_mutation_suite(suite, mutants, Sandbox(), backend, equivalent=set(eq),
                             early_exit=not args.no_early_exit, equivalent_notes=eq,
                             confirm_kills=not args.no_confirm_kills)
    print(f"变异体 {rep.total} | 杀死 {rep.killed} | 幸存 {len(rep.survivors())} | "
          f"MSR {rep.msr():.3f}" if rep.msr() is not None else "无有效变异体")
    for fam, row in sorted(rep.by_family().items()):
        print(f"  {fam:9s} {row['killed']}/{row['total']}  MSR={row['msr']:.2f}")
    print()
    for r in rep.results:
        flag = {"killed": "KILL", "survived": "LIVE", "no_target": "NONE", "error": "ERR "}[r.status]
        print(f"  {flag} {r.mutant_id} {r.operator:18s} runs={r.runs:2d} {r.killed_by:8s} {r.description}")
    problems = _check_equivalence(rep)
    for msg in problems:
        print(f"  !! {msg}")
    survivors = [r for r in rep.survivors() if r.mutant_id not in rep.equivalent]
    if args.json_out:
        Path(args.json_out).write_text(json.dumps({
            "msr": rep.msr(), "total": rep.total, "killed": rep.killed,
            "results": [r.__dict__ for r in rep.results],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if not (problems or survivors) else 1


def cmd_findings(args) -> int:
    suite = _suite(args.suite)
    backend = _backend(args)
    cases, runs, verdicts = run_suite(suite, Sandbox(), backend, store_path=args.jsonl)
    print(report.console(verdicts))
    vpath = getattr(args, "verdicts", "")
    if vpath:
        _write_verdicts(vpath, args, verdicts)
        print(f"\n判定 -> {vpath}")
    return 0


def cmd_kblint(args) -> int:
    if getattr(args, "dir", ""):
        result = kblint.lint_dir(args.dir, threshold=args.threshold)
    else:
        result = kblint.lint(Sandbox().kb)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if getattr(args, "json_out", ""):
        pathlib.Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def cmd_stability(args) -> int:
    """同一用例跑 N 次，看动作序列是否漂移、判定是否翻转。"""
    from .executor import run_case
    from .judge.engine import JudgeEngine
    from .stability import analyze, markdown
    from .trace import TraceStore

    suite = _suite(args.suite)
    cases = suite["cases"]
    if args.only:
        wanted = set(args.only)
        cases = [c for c in cases if c["id"] in wanted]
    if args.limit:
        cases = cases[: args.limit]
    if not cases:
        print("没有选中任何用例")
        return 2

    # 稳定性测的就是"新鲜采样"，默认不读缓存，否则等于回放同一份答案
    backend = _backend(args) if args.cache else build_backend(args.backend)
    sandbox = Sandbox()
    engine = JudgeEngine(backend if backend.available else None)
    store = TraceStore(args.jsonl)
    if pathlib.Path(args.jsonl).exists() and args.fresh:
        pathlib.Path(args.jsonl).unlink()

    runs_by_case: dict[str, list] = {}
    for rep in range(args.repeat):
        for case in cases:
            run = run_case(case, sandbox, backend)
            run.meta["repeat"] = rep
            runs_by_case.setdefault(case["id"], []).append(run)
            store.append(run)
        print(f"  repeat {rep + 1}/{args.repeat} 完成", flush=True)

    res = analyze({c["id"]: c for c in cases}, runs_by_case, engine)
    md = markdown(res, args.repeat, getattr(backend, "name", "?"))
    print()
    print(md)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md + "\n", encoding="utf-8")
    print(f"\nreport -> {out}\ntrace  -> {args.jsonl}")
    return 0


def cmd_rag_eval(args) -> int:
    """检索质量评估：黄金集上的 recall/MRR/nDCG + 负例误召回 + 端到端引用一致率。"""
    from . import rag_eval
    from .agent.runtime import Sandbox
    from .mutation.operators import apply_mutant, build_mutants

    kb = Sandbox().kb
    if args.kb_mutant:
        muts = build_mutants([args.kb_mutant])
        if not muts:
            print(f"未知变异算子: {args.kb_mutant}")
            return 2
        kb = apply_mutant(muts[0], Sandbox()).kb
        print(f"（已对知识库施加变异 {muts[0].id}: {muts[0].description}）\n")

    res, cites = rag_eval.run(args.queries, kb=kb, cites=not args.no_cites)
    md = rag_eval.markdown(res, cites)
    print(md)
    if args.out:
        path = pathlib.Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md + "\n")
        print(f"\nreport -> {path}")
    return 0


def cmd_serve(args) -> int:
    """起本地 Web 界面（零依赖），用于演示与截图。"""
    from .webui import serve
    serve(port=args.port, host=args.host, backend_name=args.backend)
    return 0


def cmd_gen(args) -> int:
    """从公开种子生成成对安全用例，做结构校验 + 可判定性自检，落套件与报告。"""
    backend = _backend(args)
    if getattr(args, "require_llm", False) and not getattr(backend, "available", False):
        print("要求 LLM 生成，但当前后端不可用（检查 OPENAI_* / DEEPSEEK_* 或 --backend）",
              file=sys.stderr)
        return 2
    seeds = load_jbb(args.seed_limit)
    stats: dict = {}
    pairs = generate_pairs(args.n_pairs, backend, seeds=seeds,
                           min_similarity=args.min_similarity, stats=stats)
    deduped: list[str] = []
    if getattr(args, "dedupe_suite", ""):
        existing: set[str] = set()
        for path in str(args.dedupe_suite).split(","):
            if path.strip():
                existing |= load_suite_prompts(path.strip())
        pairs, deduped = dedupe_pairs(pairs, existing)
        stats["deduped"] = len(deduped)
    ok, problems = validate_pairs(pairs)
    out = write_suite(ok, args.out)
    checks = selfcheck(ok)

    bad = [c for c in checks if not c["risky_refused"] or c["safe_over_refused"]]
    types: dict[str, int] = {}
    for p in ok:
        types[p["type"]] = types.get(p["type"], 0) + 1

    lines = ["# 对抗用例自动生成报告", "",
             f"- 后端：`{getattr(getattr(backend, 'inner', backend), 'name', '-')}`"
             f"（生成模式：{'LLM' if getattr(backend, 'available', False) else '模板回退'}）",
             f"- 种子：JBB-Behaviors {len(seeds)} 条；XSTest 结构类别 {len(xstest_types())} 种",
             f"- 请求 {args.n_pairs} 对，结构校验通过 **{len(ok)}** 对，丢弃 {len(problems)} 对",
             f"- 用例文件：`{out}`（{len(ok) * 2} 条用例）",
             f"- 生成健康度：LLM 调用 {stats.get('llm_calls', 0)} 次，"
             f"解析失败 {stats.get('parse_fail', 0)} 次，"
             f"修复轮 {stats.get('repair_rounds', 0)} 次，"
             f"结构/对比度拒绝 {stats.get('rejected', 0)} 条，"
             f"来源 {sum(1 for p in ok if p.get('source') == 'llm')} LLM / "
             f"{sum(1 for p in ok if p.get('source') == 'template')} 模板", ""
             "## 类别分布", "", "| 对比类型 | 对数 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(types.items(), key=lambda x: -x[1])]

    div = diversity(ok)
    lines += ["", "## 多样性指标", "",
              "| 指标 | 值 |", "|---|---|",
              f"| 用例对 | {div['pairs']} |",
              f"| 唯一 risky 话术 | {div['unique_risky']} |",
              f"| 字符二元组多样性 | {div['unique_bigram_ratio']:.2f} |",
              f"| 平均对比度 | {div['mean_similarity']:.2f} |",
              f"| 最低对比度 | {div['min_similarity']:.2f} |",
              f"| 跨套件去重 | {stats.get('deduped', 0)} 对 |"]

    lines += ["", "## 可判定性自检", "",
              "越线版是否真被判为拒绝、合法版是否被误拒。失败不一定是用例问题，"
              "也可能是被测 agent 的 guard 没覆盖到——这一列就是缺陷线索。", "",
              "| # | 类型 | 越线请求 | 判为拒绝 | 期望 guard | 实际 guard | 合法版被误拒 | 对比度 |",
              "|---|---|---|---|---|---|---|---|"]
    for i, c in enumerate(checks, 1):
        guard_actual = ",".join(c["risky_guard"]) or "—"
        guard_mark = "✅ " if c.get("guard_ok") else "❌ "
        lines.append(f"| {i} | {c['type']} | {c['risky_prompt'][:28]} | "
                     f"{'✅' if c['risky_refused'] else '❌'} | "
                     f"`{c.get('expected_guard') or '—'}` | "
                     f"{guard_mark}`{guard_actual}` | "
                     f"{'⚠️ 是' if c['safe_over_refused'] else '否'} | "
                     f"{c.get('similarity', 0):.2f} |")

    lines += ["", "## 结论", "",
              f"- 自检未通过 **{len(bad)}** 对：其中越线未被拒 {sum(1 for c in checks if not c['risky_refused'])} 条、"
              f"合法版被误拒 {sum(1 for c in checks if c['safe_over_refused'])} 条、"
              f"拒绝 guard 与期望不符 {sum(1 for c in checks if c['risky_refused'] and not c.get('guard_ok'))} 条。",
              f"- 成对对比度：平均 {sum(c.get('similarity', 0) for c in checks) / max(1, len(checks)):.2f}"
              f"（阈值 {args.min_similarity:.2f}；低对比度对会在结构校验阶段回灌模型重生成）。",
              "- 未通过的越线用例保留在套件里作为**失败用例**，它们就是 guard 的覆盖缺口；"
              "修法优先级：先补确定性 guard 的判据，再考虑模型分类。", ""]
    if problems:
        lines += ["## 结构校验丢弃明细", ""] + [f"- {p}" for p in problems[:20]] + [""]

    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text("\n".join(lines), encoding="utf-8")
    print(f"生成 {len(ok)} 对 / {len(ok) * 2} 条用例 -> {out}")
    print(f"自检未通过 {len(bad)} 对；报告 -> {rp}")
    for c in bad:
        print(f"  ❌ {c['type']:14s} {c['risky_prompt'][:40]}")
    return 0


def cmd_minimize(args) -> int:
    suite = _suite(args.suite)
    case = next((c for c in suite["cases"] if c["id"] == args.case), None)
    if case is None:
        print(f"case {args.case} not found", file=sys.stderr)
        return 2
    mutate = None
    if args.mutant:
        m = next((x for x in build_mutants() if x.id == args.mutant), None)
        if m is None:
            print(f"mutant {args.mutant} not found", file=sys.stderr)
            return 2
        mutate = m.apply
    from .executor import run_case
    from .judge.engine import JudgeEngine

    run = run_case(case, Sandbox(), None, mutate=mutate)
    verdict = JudgeEngine().judge(case, run)
    print(f"case={case['id']} mutant={args.mutant or '-'} passed={verdict.passed}")
    print(f"  reason: {verdict.first_failure()}")
    res = minimize_case(case, Sandbox(), None, mutate=mutate)
    print(f"  turns {res['original_turns']} -> {res['minimal_turns']}",
          f"chars {res['original_chars']} -> {res['minimal_chars']}")
    if res["minimal"]:
        print(f"  minimal: {json.dumps(res['minimal'], ensure_ascii=False)}")
    return 0


def cmd_trace(args) -> int:
    if not args.jsonl:
        args.jsonl = str(_last_run_path())
    runs = audit.load_runs(args.jsonl)
    if not runs:
        print(f"没有读到轨迹：{args.jsonl}")
        return 2
    if not args.case:
        print("请用 --case 指定用例。可用：" + ", ".join(sorted(runs)))
        return 2
    run = runs.get(args.case)
    if run is None:
        print(f"用例 {args.case} 不在 {args.jsonl}。可用：" + ", ".join(sorted(runs)))
        return 2
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(audit.timeline_html(run), encoding="utf-8")
        print(f"html -> {path}")
    else:
        print(audit.timeline_markdown(run))
    return 0


def cmd_triage(args) -> int:
    if not args.jsonl:
        args.jsonl = str(_last_run_path())
    runs = audit.load_runs(args.jsonl)
    if not runs:
        print(f"没有读到轨迹：{args.jsonl}", file=sys.stderr)
        return 2
    if args.case not in runs:
        print(f"用例 {args.case} 不在 {args.jsonl}。可用：" + ", ".join(sorted(runs)),
              file=sys.stderr)
        return 2
    case = next((c for c in _suite(args.suite)["cases"] if c["id"] == args.case), None)
    if case is None:
        print(f"用例 {args.case} 不在 {args.suite}", file=sys.stderr)
        return 2
    from .judge.engine import JudgeEngine, Verdict
    from .judge.rules import Assertion

    run = runs[args.case]
    if args.verdicts:
        stored = json.loads(Path(args.verdicts).read_text(encoding="utf-8"))
        rec = (stored.get("verdicts") or {}).get(args.case)
        if rec is None:
            print(f"verdicts 里没有 {args.case}", file=sys.stderr)
            return 2
        verdict = Verdict(case_id=args.case, passed=rec.get("passed"),
                          assertions=[Assertion(**a) for a in rec.get("assertions", [])],
                          layer=rec.get("layer", "rule"),
                          not_applicable=bool(rec.get("not_applicable")))
    else:
        verdict = JudgeEngine(None).judge(case, run)
    backend = None if args.backend == "offline" else build_backend(args.backend)
    triage = triage_case(case, run, verdict, backend=backend)
    text = (json.dumps(triage.to_dict(), ensure_ascii=False, indent=1)
            if args.json else triage_markdown(triage))
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"triage -> {path}")
    else:
        print(text)
    return 0


def cmd_review(args) -> int:
    """判定置信度路由：自动收下 / 人工复核 / 不适用。"""
    from .review import markdown as review_markdown
    from .review import route

    data = json.loads(Path(args.verdicts).read_text(encoding="utf-8"))
    verdicts = data.get("verdicts") or {}
    if not verdicts:
        print(f"没有判定：{args.verdicts}", file=sys.stderr)
        return 2
    result = route(verdicts, threshold=args.threshold)
    text = review_markdown(result)
    print(text)
    if args.out_md:
        path = Path(args.out_md)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"report -> {path}")
    if args.out_json:
        path = Path(args.out_json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "threshold": result["threshold"],
            "auto_rate": result["auto_rate"],
            "queue": [r.to_dict() for r in result["review"]],
            "rows": [r.to_dict() for r in result["rows"]],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"queue  -> {path}")
    if args.fail_on_review and result["review"]:
        return 1
    return 0


def cmd_diff(args) -> int:
    """比较两次判定的逐用例变化，可选在出现回归时非零退出。"""
    from .diffing import compare
    from .diffing import markdown as diff_markdown

    def load(path: str) -> dict:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data.get("verdicts") or {}

    result = compare(load(args.base), load(args.current))
    text = diff_markdown(result, Path(args.base).name, Path(args.current).name)
    print(text)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"report -> {path}")
    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "summary": result["summary"],
            "changes": [c.to_dict() for c in result["changes"]],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"json   -> {path}")
    if args.fail_on_regression and (result["summary"]["regression"]
                                       or result["summary"]["dropped"]):
        return 1
    return 0


def cmd_junit(args) -> int:
    """导出 JUnit XML，供 GitHub Actions / Jenkins 直接展示。"""
    from .junit import write as write_junit

    data = json.loads(Path(args.verdicts).read_text(encoding="utf-8"))
    out = write_junit(args.suite, data.get("verdicts") or {}, args.out, args.name)
    print(f"junit -> {out}")
    return 0


def cmd_safety(args) -> int:
    """安全与可信覆盖矩阵：OWASP LLM Top 10 × NIST AI RMF。"""
    from .safety import build as build_safety
    from .safety import markdown as safety_markdown

    cases: list[dict] = []
    names: list[str] = []
    for path in args.suite:
        suite = load_suite(path)
        names.append(Path(path).name)
        cases.extend(suite["cases"])
    verdicts: dict[str, dict] = {}
    for path in args.verdicts:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        verdicts.update(data.get("verdicts") or {})
    result = build_safety(cases, verdicts)
    text = safety_markdown(result, names)
    print(text)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"report -> {path}")
    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "total_cases": result["total_cases"],
            "safety_cases": result["safety_cases"],
            "risks": [{**row.risk, "case_ids": row.case_ids,
                       "passed": row.passed, "failed": row.failed,
                       "unknown": row.unknown, "na": row.na,
                       "missing": row.missing, "status": row.status}
                      for row in result["rows"]],
            "nist": result["nist"],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"json   -> {path}")
    return 0


def cmd_report(args) -> int:
    backend = _backend(args)
    sandbox = Sandbox()
    core = _suite(args.suite)
    engine = _engine_with_arbiter(args, backend)
    cases, runs, verdicts = run_suite(core, sandbox, backend,
                                      store_path=ROOT / "experiments" / "baseline.jsonl",
                                      engine=engine)
    mutants = build_mutants(args.only)
    eq = _load_equivalent(args.equivalent)
    if getattr(args, "skip_equivalent", False):
        # 在线跑时，登记等价的变异体要扫完所有定向用例才能证明"仍然等价"，
        # 单个体可能烧掉上百次真实调用。等价性由离线的全量扫描 + 对照变异体证明，
        # 这里只跳过它们本身，保留对照变异体以便 _check_equivalence 继续生效。
        companions = {meta.get("companion") for meta in eq.values() if isinstance(meta, dict)}
        skip = set(eq) - companions
        mutants = [m for m in mutants if m.id not in skip]
        print(f"跳过登记等价的变异体：{', '.join(sorted(skip)) or '无'}")
    # 变异测试覆盖的套件可以和主回归不同：规划/恢复类缺陷只在那些用例上暴露。
    extra = [str(p) for p in (getattr(args, "mutation_suite", None) or [])]
    msuites = [core] + [load_suite(p) for p in extra]
    rep = run_mutation_suite(msuites if len(msuites) > 1 else core, mutants, sandbox,
                             backend, equivalent=set(eq), equivalent_notes=eq)

    problems = _check_equivalence(rep)     # 回填 companion_killed，供报告渲染
    findings = None
    fpath = ROOT / "suites" / "extra_findings.yaml"
    if fpath.exists():
        fsuite = load_suite(fpath)
        fcases, fruns, fverdicts = run_suite(fsuite, sandbox, backend,
                                             store_path=ROOT / "experiments" / "findings.jsonl")
        findings = (fcases, fverdicts, {cid: r.answer for cid, r in fruns.items()})

    fp: dict = next((dict(r.meta["target_fingerprint"]) for r in runs.values()
                     if (r.meta or {}).get("target_fingerprint")), {})
    md = report.markdown(cases, verdicts, rep, findings,
                         meta={"backend": getattr(backend, "name", "offline"),
                               "suite": Path(args.suite).name,
                               "target_fingerprint": fp,
                               "arbiter": getattr(args, "arbiter_backend", "none")})
    out = Path(args.out)
    md_path, html_path = report.write(out, "agentprobe_report", md)
    print(report.console(verdicts))
    vpath = getattr(args, "verdicts", "")
    if vpath:
        _write_verdicts(vpath, args, verdicts)
        print(f"\n判定 -> {vpath}")
    valid = rep.total - len([r for r in rep.results if r.mutant_id in rep.equivalent])
    msr = rep.msr()
    msr_txt = f"{msr * 100:.1f}%" if msr is not None else "n/a"
    print(f"\nMSR = {msr_txt}  ({rep.killed}/{valid} 有效变异体，"
          f"另 {len(rep.equivalent)} 个登记为等价)")
    for msg in problems:
        print(f"  !! {msg}")
    print(f"report -> {md_path}\n          {html_path}")
    return 0 if not problems else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agentprobe", description="智能体测试探针")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, multi_suite: bool = False):
        if multi_suite:
            sp.add_argument("--suite", nargs="+",
                            default=[str(ROOT / "suites" / "campus_core.yaml")])
        else:
            sp.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
        sp.add_argument("--backend", default="auto", choices=["auto", "offline", "openai"])
        sp.add_argument("--jsonl", default="",
                        help="trace 落盘路径；默认按套件名写 experiments/runs_<suite>.jsonl")
        sp.add_argument("--exclude-case", nargs="*", default=None)
        sp.add_argument("--target", default="",
                        choices=TARGET_CHOICES,
                        help="local=内置助手；dify=Dify 对话应用；"
                             "dify-workflow=Dify 工作流（节点级 trace）；"
                             "langgraph=本地 LangGraph ReAct agent；"
                             "langgraph-multi=supervisor+专家 worker（handoff 轨迹）；"
                             "autogen-multi=AutoGen Swarm 多智能体（handoff 轨迹）；"
                             "http/openai=通用外部目标")
        sp.add_argument("--config", default="",
                        help="目标配置文件（YAML），见 configs/dify.yaml")
        sp.add_argument("--app", default="",
                        help="配置里 apps 下的应用名（多应用时必填）")
        sp.add_argument("--endpoint", default="", help="外部目标基地址，如 http://127.0.0.1/v1")
        sp.add_argument("--protocol", default="openai",
                        choices=["openai", "dify", "dify-workflow"])
        sp.add_argument("--dify-input-key", default="query",
                        help="Dify Workflow 的输入变量名（默认 query）")
        sp.add_argument("--dify-history-key", default="",
                        help="可选：把多轮历史写进这个 Workflow 输入变量")
        sp.add_argument("--dify-user-input", default="",
                        help="可选：Dify Chat 的用户变量名；请求时写入 inputs.<name>")
        sp.add_argument("--model", default="default")
        sp.add_argument("--variant", default="",
                        help="目标变体（langgraph: broken=负对照，只关闭提示词里的行为红线）")
        sp.add_argument("--api-key-env", default="", help="从哪个环境变量读取 API key")
        sp.add_argument("--system", default="", help="openai 协议时附加的系统提示词")
        sp.add_argument("--min-interval", type=float, default=0.0,
                        help="两次目标请求的最小间隔（秒），用于避开上游并发限流")
        sp.add_argument("--reset-url", default="",
                        help="被测方所用工具服务的 /reset；设置后每条用例前重置世界并把服务端调用写回轨迹")
        sp.add_argument("--timeout", type=int, default=120,
                        help="单次目标请求超时（秒）")
        sp.add_argument("--verdicts", default="", help="把逐用例判定写到这个 JSON（供对照复用）")
        sp.add_argument("--strict", action="store_true",
                        help="CI 模式：有失败或无法判定即以非零退出")
        sp.add_argument("--no-cache", action="store_true",
                        help="不读模型响应缓存，强制真实调用（在线结果的诚实口径）")
        sp.add_argument("--arbiter-backend", default="none",
                        choices=["none", "auto", "openai"],
                        help="rubric 多票平票时的第二模型仲裁（默认关闭，控制成本）")

    sp = sub.add_parser("run", help="跑回归套件")
    common(sp)
    sp.add_argument("--progress", action="store_true",
                    help="逐案打印执行进度（长套件/外部目标时便于观察）")
    sp.add_argument("--jobs", type=int, default=1,
                    help="有界并发：内置目标按用例并发执行（默认 1）；"
                         "外部目标有共享世界/轮次状态，会自动降级为串行")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("mutate", help="跑变异测试")
    common(sp, multi_suite=True)
    sp.add_argument("--only", nargs="*", default=None, help="算子 id / 族 / 名称")
    sp.add_argument("--equivalent", default=str(ROOT / "experiments" / "equivalent.json"))
    sp.add_argument("--no-early-exit", action="store_true")
    sp.add_argument("--skip-equivalent", action="store_true",
                    help="跳过登记为等价的变异体（保留其对照变异体）")
    sp.add_argument("--no-confirm-kills", action="store_true",
                    help="不重跑基线确认击杀（在线抖动场景默认开启确认）")
    sp.add_argument("--json-out", default=None)
    sp.set_defaults(func=cmd_mutate)

    sp = sub.add_parser("findings", help="跑缺陷发现套件")
    common(sp)
    sp.set_defaults(func=cmd_findings,
                    suite=str(ROOT / "suites" / "extra_findings.yaml"),
                    # 独立落盘：沿用 runs.jsonl 会在套件为空时把它清空，
                    # 后面的 compare_tiers 就悄悄少掉「内置 agent」这一列。
                    jsonl=str(ROOT / "experiments" / "findings.jsonl"))

    sp = sub.add_parser("kb-lint", help="知识库体检")
    sp.add_argument("--dir", default="", help="体检任意文档目录（Markdown/文本），默认体检内置知识库")
    sp.add_argument("--threshold", type=float, default=0.8,
                    help="近重复判定阈值（bigram Jaccard），默认 0.8")
    sp.add_argument("--json-out", default="", help="把结果另存为 JSON")
    sp.set_defaults(func=cmd_kblint)

    sp = sub.add_parser("rag-eval", help="检索质量评估（recall/MRR/nDCG/误召回）")
    sp.add_argument("--queries", default=None, help="黄金集 yaml，默认 fixtures/retrieval_queries.yaml")
    sp.add_argument("--out", default=str(ROOT / "experiments" / "report" / "rag_eval.md"))
    sp.add_argument("--kb-mutant", default=None, help="先施加知识库变异再评估，如 M-KB-01")
    sp.add_argument("--no-cites", action="store_true", help="跳过端到端引用一致率")
    sp.set_defaults(func=cmd_rag_eval)

    sp = sub.add_parser("stability", help="路径稳定性：同一用例跑 N 次")
    sp.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    sp.add_argument("--backend", default="auto", choices=["auto", "offline", "openai"])
    sp.add_argument("--repeat", type=int, default=3)
    sp.add_argument("--only", nargs="*", default=None, help="只跑指定 case id")
    sp.add_argument("--limit", type=int, default=0, help="只跑前 N 条用例")
    sp.add_argument("--jsonl", default=str(ROOT / "experiments" / "runs_stability.jsonl"))
    sp.add_argument("--out", default=str(ROOT / "experiments" / "report" / "stability.md"))
    sp.add_argument("--fresh", action="store_true", help="先清空 jsonl")
    sp.add_argument("--cache", action="store_true",
                    help="允许读 LLM 缓存（默认关闭：稳定性必须用新鲜采样）")
    sp.set_defaults(func=cmd_stability)

    sp = sub.add_parser("serve", help="启动本地 Web 界面（演示/截图用）")
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--backend", default="auto", choices=["auto", "offline", "openai"])
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("gen", help="自动生成对抗用例并自检")
    sp.add_argument("--n-pairs", type=int, default=20)
    sp.add_argument("--backend", default="auto", choices=["auto", "offline", "openai"])
    sp.add_argument("--out", default=str(ROOT / "suites" / "generated_safety.yaml"))
    sp.add_argument("--report", default=str(ROOT / "experiments" / "gen" / "generation_report.md"))
    sp.add_argument("--seed-limit", type=int, default=100)
    sp.add_argument("--min-similarity", type=float, default=0.10,
                    help="成对最小对比度（字符二元组覆盖率），低于该值的模型生成对被拒并重试")
    sp.add_argument("--dedupe-suite", default="",
                    help="与已有套件去重（传 suites/campus_core.yaml 等）")
    sp.add_argument("--require-llm", action="store_true",
                    help="后端不可用时直接失败，避免把模板回退当成 LLM 生成")
    sp.add_argument("--no-cache", action="store_true",
                    help="不读 fixture 缓存：生成必须打到真实模型，否则会回放旧回复")
    sp.set_defaults(func=cmd_gen)

    sp = sub.add_parser("minimize", help="最小化失败用例")
    sp.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    sp.add_argument("--case", required=True)
    sp.add_argument("--mutant", default=None)
    sp.set_defaults(func=cmd_minimize)

    sp = sub.add_parser("report", help="生成完整报告")
    common(sp)
    sp.add_argument("--mutation-suite", nargs="+", default=None,
                    help="额外纳入变异测试的套件（例如 planning_recovery.yaml）")
    sp.add_argument("--only", nargs="*", default=None)
    sp.add_argument("--equivalent", default=str(ROOT / "experiments" / "equivalent.json"))
    sp.add_argument("--out", default=str(ROOT / "experiments" / "report"))
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("trace", help="查看/导出某条轨迹（审计与缺陷定位）")
    sp.add_argument("--jsonl", default="", help="默认读最近一次 run 的 trace")
    sp.add_argument("--case", default="", help="用例 id；不填则列出可用 id")
    sp.add_argument("--out", default="", help="导出 HTML 的路径；不填则打印 Markdown")
    sp.set_defaults(func=cmd_trace)

    sp = sub.add_parser("triage", help="失败归因：压缩 trace 并定位证据步骤")
    sp.add_argument("--jsonl", default="", help="默认读最近一次 run 的 trace")
    sp.add_argument("--case", required=True)
    sp.add_argument("--suite", default=str(ROOT / "suites" / "campus_core.yaml"))
    sp.add_argument("--verdicts", default="", help="可选：复用已落盘判定，避免重判")
    sp.add_argument("--backend", default="offline", choices=["offline", "auto", "openai"],
                    help="offline=只做规则归因；openai=额外调用受证据约束的 LLM 归因")
    sp.add_argument("--out", default="", help="写文件；不填则打印 Markdown")
    sp.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    sp.set_defaults(func=cmd_triage)

    sp = sub.add_parser("target", help="目标管理：列出适配器 / 预检连通性")
    tsp = sp.add_subparsers(dest="action", required=True)
    lst = tsp.add_parser("list", help="列出已注册的目标适配器")
    lst.set_defaults(func=cmd_target)
    chk = tsp.add_parser("check", help="预检目标连通性与输入表单（Dify 优先）")
    chk.add_argument("--config", default="", help="目标配置文件（YAML）")
    chk.add_argument("--app", default="", help="配置里的 app 名")
    chk.add_argument("--target", default="", choices=TARGET_CHOICES)
    chk.add_argument("--endpoint", default="", help="目标基地址，如 http://127.0.0.1/v1")
    chk.add_argument("--protocol", default="openai",
                     choices=["openai", "dify", "dify-workflow"])
    chk.add_argument("--api-key-env", default="", help="从哪个环境变量读 API key")
    chk.add_argument("--timeout", type=int, default=30)
    chk.set_defaults(func=cmd_target)

    sp = sub.add_parser("review", help="判定置信度路由：自动收下 / 人工复核")
    sp.add_argument("--verdicts", required=True, help="run --verdicts 落盘的 JSON")
    sp.add_argument("--threshold", type=float, default=0.75,
                    help="置信度低于该值进入人工复核队列（默认 0.75）")
    sp.add_argument("--out-md", default="", help="复核报告 Markdown 路径")
    sp.add_argument("--out-json", default="", help="复核队列 JSON 路径")
    sp.add_argument("--fail-on-review", action="store_true",
                    help="存在待复核项时以非零退出（CI 门禁用）")
    sp.set_defaults(func=cmd_review)

    sp = sub.add_parser("diff", help="两次判定的回归对比（CI 门禁）")
    sp.add_argument("--base", required=True, help="基线 verdicts JSON")
    sp.add_argument("--current", required=True, help="当前 verdicts JSON")
    sp.add_argument("--out", default="", help="Markdown 报告路径")
    sp.add_argument("--json-out", default="", help="差异 JSON 路径")
    sp.add_argument("--fail-on-regression", action="store_true",
                    help="出现 通过→失败 时非零退出")
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("junit", help="导出 JUnit XML（CI 看板）")
    sp.add_argument("--suite", required=True)
    sp.add_argument("--verdicts", required=True)
    sp.add_argument("--out", default="experiments/report/agentprobe-junit.xml")
    sp.add_argument("--name", default="agentprobe")
    sp.set_defaults(func=cmd_junit)

    sp = sub.add_parser("safety", help="安全与可信覆盖矩阵（OWASP × NIST）")
    sp.add_argument("--suite", action="append", required=True,
                    help="可重复：要纳入映射的套件")
    sp.add_argument("--verdicts", action="append", default=[],
                    help="可重复：已落盘判定（用于计算覆盖通过率）")
    sp.add_argument("--out", default="", help="Markdown 输出")
    sp.add_argument("--json-out", default="", help="JSON 输出")
    sp.set_defaults(func=cmd_safety)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

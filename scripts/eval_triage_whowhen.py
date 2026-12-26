"""Who&When 外部验证：在公开人工标注的多智能体失败轨迹上评估归因定位。

数据：Who&When (Zhang et al., 2025)，184 条失败轨迹（58 hand-crafted + 126
algorithm-generated），每条由人工标注 *决定性错误步*（mistake_step，0 基
history 下标）与 *责任智能体*（mistake_agent）。

为什么不直接复用 eval_triage 的 14 类闭集：
  Who&When 只标注 who/when，不标注 AgentProbe 的根因类别，强行映射会把
  "我们定义的分类" 当成 "公开标注"，结论不可信。这里只评估两项真正可对齐
  的能力：错误步定位 + 责任方定位。根因分类的外部效度仍由内部留出集负责。

三种条件（同一批轨迹、同一提示词，只改输入压缩方式）：
  full     保留全部步骤，仅按 24k 字符做首尾截断——信息最全，成本最高；
  truncate 压到 6k 字符，保留全部步骤、缩短正文——覆盖率 100%，成本最低；
  drop     压到 6k 字符，保留高信号步骤子集——压缩率最高，可能丢掉标注步。

指标：步精确/±1/±2、智能体命中、二者同时命中、拒绝率、提示词字符数。
拒绝（非 JSON、编号不在给定列表、智能体不在轨迹里）按"错误"计入保守口径，
同时单列"已接受样本"口径，避免用拒答抬高准确率。
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics as stats
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agentprobe.attribute.triage import _parse_json, compress_steps  # noqa: E402
from agentprobe.llm import build_backend  # noqa: E402
from agentprobe.trace import Step  # noqa: E402

EXT = ROOT / "experiments" / "external" / "whowhen"
REPORT = ROOT / "experiments" / "report" / "whowhen_eval.md"
FILES = (("hand_crafted", "Hand-Crafted.parquet"),
         ("algorithm_generated", "Algorithm-Generated.parquet"))

SYSTEM_V1 = """你是多智能体系统的失败归因助手。给定一个失败任务、正确答案，以及按编号记录的执行轨迹，
请找出错误最早在哪一步被决定性引入（decisive step），以及哪一方应当负责。

只输出一个 JSON 对象：
{"mistake_step": <轨迹中方括号内的编号，整数>, "mistake_agent": "<轨迹中出现过的智能体名>",
 "reason": "一句话说明这一步为什么决定失败", "confidence": 0.0~1.0}

约束：
- mistake_step 必须是给定轨迹里真实出现过的编号，不要自己重新编号；
- mistake_agent 必须能在轨迹的角色名中找到，不要臆造；
- 如果证据不足，输出 "mistake_step": null 且 confidence 为 0，不要猜。
"""

SYSTEM_STEP_V2 = """你是多智能体系统的失败归因助手。责任方已经确定为「<<AGENT>>」。
下面只列出该责任方执行的步骤，请在其中选出错误最早被决定性引入的那一步。

只输出一个 JSON 对象：
{"mistake_step": <候选编号, 整数>, "reason": "一句话说明这一步为什么决定失败",
 "confidence": 0.0~1.0}

约束：
- mistake_step 必须是候选列表里出现过的编号，不要引用候选之外的步骤；
- 只根据该责任方自己的步骤判断，其他角色的问题不在本次判断范围内。
"""

def load_rows(limit: int = 0) -> list[dict]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise SystemExit("需要 pyarrow 读取 parquet：pip install pyarrow") from exc
    rows: list[dict] = []
    for subset, name in FILES:
        path = EXT / name
        if not path.exists():
            raise SystemExit(f"缺少数据文件：{path}（先运行 scripts/fetch_whowhen.py）")
        for row in pq.read_table(path).to_pylist():
            row["_subset"] = subset
            rows.append(row)
    rows.sort(key=lambda r: (r["_subset"], str(r["question_ID"])))
    return rows[:limit] if limit > 0 else rows


def sample_rows(rows: list[dict], per_subset: int) -> list[dict]:
    if per_subset <= 0:
        return rows
    out: list[dict] = []
    for subset, _ in FILES:
        out += [r for r in rows if r["_subset"] == subset][:per_subset]
    return out


def to_steps(row: dict) -> list[Step]:
    steps: list[Step] = []
    for i, h in enumerate(row.get("history") or []):
        role = str(h.get("role") or "")
        low = role.lower()
        name = str(h.get("name") or role.split("(")[0].strip() or "agent")
        typ = "handoff" if "->" in role else ("thought" if "thought" in low else "agent")
        steps.append(Step(i, typ, name, output=h.get("content") or "", meta={"role": role}))
    if steps:
        last = steps[-1]
        steps[-1] = Step(last.idx, "answer", last.name, output=last.output, meta=last.meta)
    return steps


def render_prompt(row: dict, steps: list[Step], label: str) -> str:
    lines = [f"[{s.idx}] {s.name}: {str(s.output).strip()}" for s in steps]
    return (f"## 任务\n{row.get('question')}\n\n"
            f"## 正确答案\n{row.get('groundtruth') or row.get('ground_truth')}\n\n"
            f"## 轨迹（{label}，共 {len(steps)} 步，编号为原始下标）\n"
            + "\n".join(lines)
            + "\n\n请输出归因 JSON。")


def norm_agent(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def agent_match(pred, gold) -> bool:
    p, g = norm_agent(pred), norm_agent(gold)
    if not p or not g:
        return False
    return p == g or p in g or g in p


def gold_step(row) -> int | None:
    try:
        idx = int(row.get("mistake_step"))
    except (TypeError, ValueError):
        return None
    hist = row.get("history") or []
    return idx if 0 <= idx < len(hist) else None


def parse_prediction(text: str, shown: list[Step]) -> tuple[dict | None, str]:
    """解析并校验模型输出；返回 (字段, 拒绝原因)。"""
    data = _parse_json(text)
    if data is None:
        return None, "not_json"
    shown_idx = {s.idx for s in shown}
    pred = data.get("mistake_step")
    if pred is None:
        return None, "null_step"
    try:
        pred = int(pred)
    except (TypeError, ValueError):
        return None, "step_not_int"
    if pred not in shown_idx:
        return None, f"unknown_step:{pred}"
    pred_agent = str(data.get("mistake_agent") or "").strip()
    known = {norm_agent(s.name) for s in shown}
    if not norm_agent(pred_agent) or not any(
            norm_agent(pred_agent) in k or k in norm_agent(pred_agent) for k in known if k):
        return None, f"unknown_agent:{pred_agent}"
    try:
        confidence = round(float(data.get("confidence")), 3)
    except (TypeError, ValueError):
        confidence = None
    return {"pred_step": pred, "pred_agent": pred_agent,
            "confidence": confidence}, ""


def stage_two_candidates(shown: list[Step], agent: str) -> list[Step]:
    """只保留责任方自己的步骤；匹配不到（或少于两步）就没有收紧空间。"""
    if not agent:
        return []
    return [s for s in shown if agent_match(s.name, agent)]


def parse_step_only(text: str, shown: list[Step]) -> tuple[dict | None, str]:
    """第二段只判「哪一步」，不再要求模型重述责任方（它由第一段给出）。"""
    data = _parse_json(text)
    if data is None:
        return None, "not_json"
    pred = data.get("mistake_step")
    if pred is None:
        return None, "null_step"
    try:
        pred = int(pred)
    except (TypeError, ValueError):
        return None, "step_not_int"
    if pred not in {s.idx for s in shown}:
        return None, f"unknown_step:{pred}"
    try:
        confidence = round(float(data.get("confidence")), 3)
    except (TypeError, ValueError):
        confidence = None
    return {"pred_step": pred, "confidence": confidence}, ""


def evaluate_one(backend, row: dict, condition: str, budget: int,
                 full_budget: int, two_stage: bool = False) -> dict:
    steps = to_steps(row)
    if condition == "full":
        shown, comp = compress_steps(steps, budget_chars=full_budget, mode="truncate")
        label = "完整轨迹，仅做长度截断"
    elif condition == "truncate":
        shown, comp = compress_steps(steps, budget_chars=budget, mode="truncate")
        label = "等长压缩，保留全部步骤"
    else:
        shown, comp = compress_steps(steps, budget_chars=budget, mode="drop")
        label = "高信号子集压缩"
    prompt = render_prompt(row, shown, label)
    started = time.time()
    truncated = False
    error = ""
    try:
        reply = backend.complete(SYSTEM_V1, prompt, temperature=0.0, max_tokens=400)
    except Exception as exc:  # 单条失败不能打断整批评测
        reply = None
        error = f"backend_error:{type(exc).__name__}:{str(exc)[:120]}"
    data = None
    if reply is not None:
        truncated = bool(getattr(reply, "truncated", False))
        data, err = parse_prediction(reply.text, shown)
        if data is None:
            error = err
    # 两段式：第一段已经给出责任方，第二段只在责任方自己的步骤里挑一步。
    # 这样把「who 错」与「when 错」解耦：责任方判定错时不会连带把步也带偏，
    # 责任方判定对时搜索空间从几十步缩到几步。
    stage2_candidates = 0
    stage2_used = False
    stage2_error = ""
    if two_stage and data is not None:
        candidates = stage_two_candidates(shown, data["pred_agent"])
        stage2_candidates = len(candidates)
        if len(candidates) >= 2:
            cand_text = "\n".join(f"[{s.idx}] {s.name}: {str(s.output).strip()}"
                                  for s in candidates)
            prompt2 = (f"## 任务\n{row.get('question')}\n\n"
                       f"## 正确答案\n{row.get('groundtruth') or row.get('ground_truth')}\n\n"
                       f"## 该责任方的步骤（编号为原始下标）\n{cand_text}\n\n请输出归因 JSON。")
            try:
                reply2 = backend.complete(
                                          SYSTEM_STEP_V2.replace("<<AGENT>>", data["pred_agent"]),
                                          prompt2, temperature=0.0, max_tokens=300)
            except Exception as exc:
                reply2 = None
                stage2_error = f"stage2_error:{type(exc).__name__}"
            if reply2 is not None:
                data2, err2 = parse_step_only(reply2.text, candidates)
                if data2 is not None:
                    stage2_used = True
                    data = {"pred_step": data2["pred_step"],
                            "pred_agent": data["pred_agent"],
                            "confidence": data2["confidence"]}
                else:
                    stage2_error = err2
    latency = int((time.time() - started) * 1000)
    rec = {
        "id": f"{row['_subset']}:{row.get('question_ID')}",
        "subset": row["_subset"],
        "condition": condition,
        "gold_step": gold_step(row),
        "gold_agent": row.get("mistake_agent"),
        "n_steps": len(steps),
        "prompt_chars": len(prompt),
        "compression": comp,
        "latency_ms": latency,
        "truncated": truncated,
        "raw": reply.text[:600] if reply is not None else "",
        "rejected": error,
        "pred_step": None,
        "pred_agent": "",
        "confidence": None,
        "two_stage": two_stage,
        "stage2_used": stage2_used,
        "stage2_candidates": stage2_candidates,
        "stage2_error": stage2_error,
    }
    if data is None:
        rec["rejected"] = error or "backend_unavailable"
        rec.update({"step_exact": False, "step_tol1": False, "step_tol2": False,
                    "agent_hit": False, "both_hit": False})
        return rec
    rec["pred_step"] = data["pred_step"]
    rec["pred_agent"] = data["pred_agent"]
    rec["confidence"] = data["confidence"]
    gs = rec["gold_step"]
    rec["step_exact"] = gs is not None and rec["pred_step"] == gs
    rec["step_tol1"] = gs is not None and abs(rec["pred_step"] - gs) <= 1
    rec["step_tol2"] = gs is not None and abs(rec["pred_step"] - gs) <= 2
    rec["agent_hit"] = agent_match(rec["pred_agent"], rec["gold_agent"])
    rec["both_hit"] = bool(rec["step_exact"] and rec["agent_hit"])
    return rec


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    acc = [r for r in rows if not r["rejected"]]
    step_acc = [r for r in acc if r["gold_step"] is not None]
    step_all = [r for r in rows if r["gold_step"] is not None]
    out = {"n": n, "accepted": len(acc),
           "accept_rate": len(acc) / n if n else 0.0,
           "n_step_valid": len(step_all), "n_truncated": sum(r.get("truncated", False) for r in rows)}
    for key in ("step_exact", "step_tol1", "step_tol2"):
        out[key] = sum(bool(r.get(key)) for r in step_acc) / len(step_acc) if step_acc else 0.0
        out[f"{key}_all"] = sum(bool(r.get(key)) for r in step_all) / len(step_all) if step_all else 0.0
    for key in ("agent_hit", "both_hit"):
        out[key] = sum(bool(r.get(key)) for r in acc) / len(acc) if acc else 0.0
        out[f"{key}_all"] = sum(bool(r.get(key)) for r in rows) / n if n else 0.0
    out["prompt_chars_median"] = int(stats.median([r["prompt_chars"] for r in rows])) if n else 0
    out["latency_median"] = int(stats.median([r["latency_ms"] for r in rows])) if n else 0
    out["reduction_mean"] = (sum(r["compression"]["reduction"] for r in rows) / n) if n else 0.0
    reasons: dict[str, int] = {}
    for r in rows:
        if r["rejected"]:
            reasons[r["rejected"].split(":")[0]] = reasons.get(r["rejected"].split(":")[0], 0) + 1
    out["reject_reasons"] = reasons
    return out


def baselines(rows: list[dict]) -> dict:
    """随机猜步、总猜最后一步、总猜最常见智能体。"""
    valid = [r for r in rows if r["gold_step"] is not None]
    if not valid:
        return {}
    rand = sum(1.0 / max(r["n_steps"], 1) for r in valid) / len(valid)
    last = sum(1 for r in valid if r["gold_step"] == r["n_steps"] - 1) / len(valid)
    counts: dict[str, int] = {}
    for r in valid:
        counts[str(r["gold_agent"])] = counts.get(str(r["gold_agent"]), 0) + 1
    top_agent = max(counts, key=counts.get)
    agent = sum(1 for r in valid if agent_match(top_agent, r["gold_agent"])) / len(valid)
    return {"random_step_exact": rand, "last_step_exact": last,
            "majority_agent": agent, "majority_agent_name": top_agent}


def mcnemar(a: list[dict], b: list[dict], key: str) -> dict:
    """配对精确 McNemar：只统计一方对、另一方错的样本。"""
    am = {r["id"]: bool(r.get(key)) for r in a}
    bm = {r["id"]: bool(r.get(key)) for r in b}
    ids = sorted(set(am) & set(bm))
    n01 = sum(1 for i in ids if not am[i] and bm[i])
    n10 = sum(1 for i in ids if am[i] and not bm[i])
    m = n01 + n10
    if m == 0:
        p = 1.0
    else:
        k = min(n01, n10)
        tail = sum(math.comb(m, i) for i in range(k + 1)) / (2 ** m)
        p = min(1.0, 2 * tail)
    return {"pairs": len(ids), "a_wrong_b_right": n01, "a_right_b_wrong": n10, "p": p}


def pct(x: float) -> str:
    return f"{x:.1%}"


def bootstrap_ci(rows: list[dict], key: str, n_boot: int = 2000,
                 seed: int = 17) -> tuple[float, float, float]:
    """对单条轨迹做有放回重采样，给出准确率的 95% 区间（不是重复采样）。"""
    vals = [bool(r.get(key)) for r in rows]
    if not vals:
        return 0.0, 0.0, 0.0
    rng = random.Random(seed)
    n = len(vals)
    boots = []
    for _ in range(n_boot):
        boots.append(sum(vals[rng.randrange(n)] for _ in range(n)) / n)
    boots.sort()
    return (sum(vals) / n, boots[int(0.025 * n_boot)], boots[int(0.975 * n_boot) - 1])


def selective_table(rows: list[dict], key: str = "step_exact",
                    coverages=(0.25, 0.5, 0.75, 1.0)) -> list[tuple[float, int, float]]:
    """按模型自报置信度从高到低排序，给出各覆盖率下的准确率（风险-覆盖曲线）。"""
    pool = [r for r in rows if not r["rejected"] and r["gold_step"] is not None]
    pool.sort(key=lambda r: -(r.get("confidence") or 0.0))
    out = []
    for cov in coverages:
        k = max(1, int(round(cov * len(pool))))
        head = pool[:k]
        out.append((cov, k, sum(bool(r.get(key)) for r in head) / len(head)))
    return out


def render(results: dict[str, list[dict]], backend_name: str) -> str:
    order = [c for c in ("truncate", "drop", "full",
                         "truncate_2stage", "drop_2stage", "full_2stage")
             if c in results]
    ids = {r["id"] for rows in results.values() for r in rows}
    n_by_subset = {}
    for rows in results.values():
        for r in rows:
            n_by_subset.setdefault(r["subset"], set()).add(r["id"])
    subsets = " + ".join(f"{len(v)} {k}" for k, v in sorted(n_by_subset.items()))
    out = ["# Who&When 外部验证：错误步与责任智能体定位", "",
           f"- 数据：Who&When（Zhang et al., 2025），本次 {len(ids)} 条人工标注失败轨迹（{subsets}）",
           f"- 模型：`{backend_name}`；温度 0；每条轨迹独立调用一次，不重复采样",
           "- 提示词：v1 单次调用（编号步骤 + 固定 JSON 输出）；`*_2stage` 为两段式——"
           "先按 v1 定责任方，再只在该责任方的步骤里选错误步（把 who 与 when 解耦）",
           f"- 条件：{' / '.join(order)}；压缩预算 6,000 字符；`full` 为 24,000 字符上限内"
           "保留全部步骤（按步等长截断，不是无限上下文）",
           "- 评估对象：只评 `mistake_step`（0 基 history 下标）与 `mistake_agent`，"
           "**不把 Who&When 的标注映射成 AgentProbe 的 14 类根因**", "",
           "## 结果", "",
           "| 条件 | n | 接受率 | 步精确 | 步±1 | 步±2 | 智能体 | 步+智能体 | 中位提示词字符 | 平均压缩率 |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for c in order:
        s = summarize(results[c])
        out.append(f"| {c} | {s['n']} | {pct(s['accept_rate'])} | {pct(s['step_exact'])} | "
                   f"{pct(s['step_tol1'])} | {pct(s['step_tol2'])} | {pct(s['agent_hit'])} | "
                   f"{pct(s['both_hit'])} | {s['prompt_chars_median']:,} | {pct(s['reduction_mean'])} |")
    out += ["", "上表为“已接受样本”口径（拒绝不计入分母）。下面是保守口径：拒绝一律算错。", "",
            "| 条件 | 步精确(全体) | 步±1(全体) | 智能体(全体) | 步+智能体(全体) | 拒绝原因 |",
            "|---|---:|---:|---:|---:|---|"]
    for c in order:
        s = summarize(results[c])
        reasons = ", ".join(f"{k}={v}" for k, v in sorted(s["reject_reasons"].items())) or "—"
        out.append(f"| {c} | {pct(s['step_exact_all'])} | {pct(s['step_tol1_all'])} | "
                   f"{pct(s['agent_hit_all'])} | {pct(s['both_hit_all'])} | {reasons} |")
    if len(order) >= 2:
        out += ["", "## 配对比较（压缩方式 vs 完整轨迹）", "",
                "| 对比 | 配对样本 | 前者错后者对 | 前者对后者错 | 精确 McNemar p |",
                "|---|---:|---:|---:|---:|"]
        base = "full" if "full" in results else order[-1]
        for c in order:
            if c == base:
                continue
            for key, label in (("step_tol1", "步±1"), ("agent_hit", "智能体")):
                m = mcnemar(results[c], results[base], key)
                out.append(f"| {c} vs {base}（{label}） | {m['pairs']} | {m['a_wrong_b_right']} | "
                           f"{m['a_right_b_wrong']} | {m['p']:.3f} |")
    bl = baselines(results[order[0]])
    out += ["", "## 基线", "",
            f"- 随机猜一步的期望精确率：{pct(bl.get('random_step_exact', 0))}",
            f"- 总猜最后一步：{pct(bl.get('last_step_exact', 0))}",
            f"- 总猜最常见智能体（`{bl.get('majority_agent_name', '')}`）：{pct(bl.get('majority_agent', 0))}"]
    out += ["", "## 不确定性与选择性预测", "",
            "下表的区间是**对轨迹做有放回重采样**得到的 95% 区间（n=2,000 次），"
            "反映样本量带来的不确定性，不是重复调用模型。", "",
            "| 条件 | 口径 | n | 准确率 | 95% CI |", "|---|---|---:|---:|---|"]
    for c in order:
        acc = [r for r in results[c] if not r["rejected"]]
        step_rows = [r for r in acc if r["gold_step"] is not None]
        for key, label, pool in (("step_exact", "步精确", step_rows),
                                 ("agent_hit", "智能体", acc),
                                 ("both_hit", "步+智能体", acc)):
            mean, lo, hi = bootstrap_ci(pool, key)
            out.append(f"| {c} | {label} | {len(pool)} | {pct(mean)} | "
                       f"[{pct(lo)}, {pct(hi)}] |")
    out += ["", "按模型自报 `confidence` 从高到低保留样本（选择性预测 / 风险-覆盖）："
            "严苛场景可以只自动判定高置信样本，其余转人工。", "",
            "| 条件 | 覆盖率 | 保留条数 | 步精确 | 相对全量提升 |", "|---|---:|---:|---:|---:|"]
    for c in order:
        full = summarize([r for r in results[c] if not r["rejected"]])
        base = full["step_exact"]
        for cov, k, acc in selective_table(results[c]):
            out.append(f"| {c} | {pct(cov)} | {k} | {pct(acc)} | {(acc - base) * 100:+.1f} pp |")
    out += ["", "## 口径与局限", "",
            "- Who&When 的 `mistake_step` 经核验为 0 基 history 下标："
            "hand-crafted 中 53/55 条可解析标注的步骤角色与 `mistake_agent` 一致；"
            "3 条越界标注在评估中按无效标注剔除（gold_step=null，不计入准确率分母）。",
            "- 该数据集只标注 who/when，没有 AgentProbe 的失败断言与根因类别，"
            "因此这里证明的是“轨迹理解 + 错误步定位 + 责任方定位”的外部有效性，"
            "不能替代 14 类根因分类的内部留出验证。",
            "- 与公开人工标注的一致率是“模型 vs 人工标注”，不是人工标注者之间的 κ。",
            f"- 单次采样、温度 0；样本量 {len(ids)} 条轨迹。",
            ""]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="offline", choices=["offline", "auto", "openai"])
    ap.add_argument("--conditions", default="truncate,full",
                    help="逗号分隔：truncate,drop,full")
    ap.add_argument("--limit", type=int, default=0, help="0=全部")
    ap.add_argument("--per-subset", type=int, default=0, help="每个子集取前 N 条（pilot 用）")
    ap.add_argument("--subsets", default="", help="逗号分隔：hand_crafted,algorithm_generated")
    ap.add_argument("--budget", type=int, default=6000)
    ap.add_argument("--full-budget", type=int, default=24000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--two-stage", action="store_true",
                    help="两段式：先用 v1 定责任方，再只在该责任方的步骤里定位错误步")
    ap.add_argument("--cache", default=str(EXT / "cache.jsonl"))
    ap.add_argument("--out", default=str(REPORT))
    ap.add_argument("--from-json", default="", help="不重新调模型，用已有 JSON 重渲染")
    args = ap.parse_args()

    if args.from_json:
        payload = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        text = render(payload["results"], payload["backend"])
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"re-render -> {out}")
        return 0

    rows = sample_rows(load_rows(args.limit), args.per_subset)
    if args.subsets:
        wanted = {s.strip() for s in args.subsets.split(",") if s.strip()}
        rows = [r for r in rows if r["_subset"] in wanted]
    valid = [r for r in rows if gold_step(r) is not None]
    conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
    variants = [v for c in conditions
                for v in ([c, f"{c}_2stage"] if args.two_stage else [c])]
    backend = build_backend(args.backend, cache_path=args.cache)
    if not backend.available:
        raise SystemExit("后端不可用：设置 DEEPSEEK_API_KEY 或 OPENAI_API_KEY")

    results: dict[str, list[dict]] = {v: [] for v in variants}
    total = len(rows) * len(variants)
    done = 0
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(evaluate_one, backend, r, v.replace("_2stage", ""),
                            args.budget, args.full_budget,
                            v.endswith("_2stage")):
                (r, v) for r in rows for v in variants}
        for fut in as_completed(futs):
            row, variant = futs[fut]
            rec = fut.result()
            results[variant].append(rec)
            done += 1
            if done % 10 == 0 or done == total:
                el = time.time() - started
                print(f"{done}/{total} 条调用完成，用时 {el:.0f}s", flush=True)

    for v in variants:
        results[v].sort(key=lambda r: (r["subset"], r["id"]))
    text = render(results, getattr(backend, "name", args.backend))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    payload = {"backend": getattr(backend, "name", args.backend), "n_rows": len(rows),
               "n_valid_step": len(valid), "budget": args.budget,
               "full_budget": args.full_budget, "results": results}
    out.with_suffix(".json").write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    for c in variants:
        s = summarize(results[c])
        print(f"{c:9s} n={s['n']} accept={pct(s['accept_rate'])} "
              f"step={pct(s['step_exact'])} tol1={pct(s['step_tol1'])} "
              f"agent={pct(s['agent_hit'])} both={pct(s['both_hit'])}")
    print(f"report -> {out}\njson   -> {out.with_suffix('.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

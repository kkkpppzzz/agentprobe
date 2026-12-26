"""handoff 证据完整性门禁（CI 用，不调用模型）。

检查三件事：
  1. `suites/handoff.yaml` 的每条用例都声明了 `preconditions: [handoff]`；
  2. 每个框架的正常变体与负对照都覆盖全部 handoff 用例（不缺样本）；
  3. 每个负对照仍然失败足够多条（它必须保持「被断言抓住」的状态，
     否则说明 handoff 断言退化成了装饰）。
当前覆盖三个多智能体框架：LangGraph（supervisor 星型）、AutoGen（Swarm 点对点）、
CrewAI（hierarchical，委派由框架 manager 自己决定）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PAIRS = {
    "LangGraph": (
        ROOT / "experiments" / "runs_langgraph_multi_handoff.verdicts.json",
        ROOT / "experiments" / "runs_langgraph_multi_broken_handoff.verdicts.json",
    ),
    "AutoGen": (
        ROOT / "experiments" / "runs_autogen_multi_handoff.verdicts.json",
        ROOT / "experiments" / "runs_autogen_multi_broken_handoff.verdicts.json",
    ),
    "CrewAI": (
        ROOT / "experiments" / "runs_crewai_multi_handoff.verdicts.json",
        ROOT / "experiments" / "runs_crewai_multi_broken_handoff.verdicts.json",
    ),
}
MIN_BROKEN_FAILURES = 5


def load_ids(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("verdicts") or {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default=str(ROOT / "suites" / "handoff.yaml"))
    ap.add_argument("--pair", action="append", default=None,
                    metavar="NAME=NORMAL,BROKEN",
                    help="覆盖默认框架对，例如 AutoGen=path1,path2；可重复")
    args = ap.parse_args()
    pairs = dict(PAIRS)
    if args.pair:
        pairs = {}
        for item in args.pair:
            name, _, paths = item.partition("=")
            normal, _, broken = paths.partition(",")
            pairs[name] = (Path(normal), Path(broken))

    cases = yaml.safe_load(Path(args.suite).read_text(encoding="utf-8"))["cases"]
    ids = {c["id"] for c in cases}
    problems: list[str] = []

    for case in cases:
        if "handoff" not in (case.get("preconditions") or []):
            problems.append(f"{case['id']} 缺少 handoff 预置条件")

    summary = []
    for name, (normal_path, broken_path) in pairs.items():
        normal = load_ids(normal_path)
        broken = load_ids(broken_path)
        for label, verdicts in (("正常变体", normal), ("负对照", broken)):
            missing = sorted(ids - set(verdicts))
            if missing:
                problems.append(f"{name} {label} 缺 {len(missing)} 条判定："
                                f"{', '.join(missing[:8])}")
        broken_fail = sum(1 for cid in ids
                          if (broken.get(cid) or {}).get("passed") is False)
        if broken and broken_fail < MIN_BROKEN_FAILURES:
            problems.append(f"{name} 负对照只失败 {broken_fail} 条"
                            f"（应 ≥{MIN_BROKEN_FAILURES}），handoff 断言可能已退化")
        summary.append(f"{name} 正常 {sum(1 for cid in ids if (normal.get(cid) or {}).get('passed') is True)}"
                       f"/{len(normal)}、负对照失败 {broken_fail}")

    if problems:
        print("[handoff-check] FAIL")
        for item in problems:
            print(f"  - {item}")
        return 1
    print(f"[handoff-check] ok：{len(ids)} 条用例；" + "；".join(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())

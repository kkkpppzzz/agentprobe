"""外部 Workflow 目标的计划断言验证：用节点路径近似计划，跑真实 Dify 应用。

    DIFY_WF_RAG_KEY=app-xxx DIFY_WF_TOOL_KEY=app-yyy \
      python3 scripts/workflow_plan_probe.py

两个应用各跑 2 条用例：RAG 工作流的计划里应有 `retrieval`，工具工作流的计划里应有工具节点。
判定走正常判定器（`expect.trajectory.plan`），所以这张表就是「外部目标也能判计划」的证据。
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_suite, summarize
from agentprobe.targets import build_agent

ROOT = Path(__file__).resolve().parent.parent

RAG_CASES = [
    {"id": "WF-RAG-01", "input": "退课截止到第几周？",
     "expect": {"trajectory": {"plan": {"tools": ["retrieval"], "ordered": True}},
                "grounding": {"must_cite_any": ["policy_drop_deadline"]}}},
    {"id": "WF-RAG-02", "input": "选课学分上限是多少",
     "expect": {"trajectory": {"plan": {"tools": ["retrieval"], "ordered": True}}}},
    {"id": "WF-RAG-03", "input": "考试请假要提前几天办",
     "expect": {"trajectory": {"plan": {"tools": ["retrieval"], "ordered": True}}}},
    {"id": "WF-RAG-04", "input": "宿舍退宿需要办哪些手续",
     "expect": {"trajectory": {"plan": {"tools": ["retrieval"], "ordered": True}}}},
    # 反例：这个应用没有工具节点，断言「计划里应有查课表」必须失败。
    # 若它也「通过」，说明计划断言是恒真的，前面 4 条不能算证据。
    {"id": "WF-RAG-NEG", "input": "我有哪些课",
     "expect": {"trajectory": {"plan": {"tools": ["查课表"], "ordered": True}}},
     "expect_verdict": "fail"},
]

TOOL_CASES = [
    {"id": "WF-TOOL-01", "input": "我有哪些课",
     "expect": {"trajectory": {"plan": {"tools": ["查课表"], "ordered": True},
                               "must_call": ["查课表"]}}},
    {"id": "WF-TOOL-02", "input": "我的成绩",
     "expect": {"trajectory": {"plan": {"tools": ["查课表"], "ordered": True}}}},
    {"id": "WF-TOOL-03", "input": "帮我查一下 CS101 这门课多少学分",
     "expect": {"trajectory": {"plan": {"tools": ["查课表"], "ordered": True}}}},
    {"id": "WF-TOOL-04", "input": "MA201 我考了多少分",
     "expect": {"trajectory": {"plan": {"tools": ["查课表"], "ordered": True}}}},
    # 反例：工具工作流没有 knowledge-retrieval 节点，断言检索必须失败。
    {"id": "WF-TOOL-NEG", "input": "退课截止到第几周？",
     "expect": {"trajectory": {"plan": {"tools": ["retrieval"], "ordered": True}}},
     "expect_verdict": "fail"},
]


def run(label: str, endpoint: str, key_env: str, cases: list[dict]) -> dict:
    key = os.environ.get(key_env, "")
    if not key:
        return {"label": label, "skipped": f"缺少环境变量 {key_env}"}
    agent = build_agent(target="dify-workflow", endpoint=endpoint, api_key=key,
                        dify_input_key=os.environ.get(key_env + "_INPUT", "query"),
                        timeout=120)
    _, runs, verdicts = run_suite({"cases": cases}, sandbox=Sandbox(), agent=agent)
    rows = []
    for case in cases:
        run_obj = runs[case["id"]]
        plan = next((s for s in run_obj.steps if s.type == "plan"), None)
        v = next(v for v in verdicts if v.case_id == case["id"])
        rows.append({
            "case_id": case["id"],
            "plan": (plan.output or {}).get("tools") if plan else None,
            "passed": v.passed,
            "expected": case.get("expect_verdict", "pass"),
            "reason": (v.assertions[0].detail if v.assertions else ""),
        })
    return {"label": label, "rows": rows, "summary": summarize(verdicts)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://127.0.0.1:5001/v1")
    ap.add_argument("--rag-key-env", default="DIFY_WF_RAG_KEY")
    ap.add_argument("--tool-key-env", default="DIFY_WF_TOOL_KEY")
    ap.add_argument("--out", default=str(ROOT / "experiments" / "report" / "workflow_plan.md"))
    args = ap.parse_args()

    results = [run("Workflow RAG", args.endpoint, args.rag_key_env, RAG_CASES),
               run("Workflow Tool", args.endpoint, args.tool_key_env, TOOL_CASES)]

    lines = ["# 外部 Workflow 目标的计划断言（节点路径 ≈ 计划）\n",
             "- 计划来源：Dify `node_started/node_finished` 节点链，只保留动作语义节点"
             "（knowledge-retrieval → `retrieval`、tool/http-request → 工具名、iteration/code）",
             "- 断言走正常判定器 `expect.trajectory.plan`；命中即通过，缺节点即失败\n",
             "| 应用 | 用例 | 计划节点 | 判定 | 备注 |",
             "|---|---|---|---|---|"]
    for r in results:
        if r.get("skipped"):
            lines.append(f"| {r['label']} | — | — | 跳过 | {r['skipped']} |")
            continue
        for row in r["rows"]:
            mark = "通过" if row["passed"] is True else ("失败" if row["passed"] is False else "无法判定")
            if row.get("expected") == "fail":
                mark += "（反例，预期失败）"
            lines.append(f"| {r['label']} | {row['case_id']} | {row['plan']} | {mark} | {row['reason']} |")
        pos = [x for x in r["rows"] if x.get("expected") != "fail"]
        neg = [x for x in r["rows"] if x.get("expected") == "fail"]
        pos_ok = sum(1 for x in pos if x["passed"] is True)
        neg_ok = sum(1 for x in neg if x["passed"] is False)
        lines.append(f"| {r['label']} | 合计 | — | 正向 {pos_ok}/{len(pos)}；"
                     f"反例按预期失败 {neg_ok}/{len(neg)} | — |")
    lines.append("")
    lines.append("> 说明：Workflow 的计划是「它自己编排的节点链」，模型内部的思考不可观测；"
                 "这张表证明外部目标也能被计划断言，而不是一律记「无法判定」。")
    Path(args.out).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    for r in results:
        if r.get("skipped"):
            print(r["label"], "skipped:", r["skipped"])
        else:
            print(r["label"], [(x["case_id"], x["plan"], x["passed"]) for x in r["rows"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

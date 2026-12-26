"""Workflow 节点链 → 计划断言：外部目标也能判「计划」，而不是一律无法判定。"""
import unittest
from pathlib import Path

from agentprobe.judge.rules import check_trajectory
from agentprobe.targets.base import TargetSpec
from agentprobe.targets.dify.target import DifyWorkflowTarget
from agentprobe.targets.dify.workflow import WorkflowStream, parse_events
from agentprobe.trace import Run

FIXTURE = Path(__file__).parent / "fixtures" / "dify_0_15_3_workflow_rag.sse.txt"


def _stream(events: list[dict]) -> WorkflowStream:
    ws = WorkflowStream()
    for evt in events:
        ws.feed(evt)
    return ws


def _node(node_id, node_type, title="", status="succeeded", inputs=None, em=None):
    return [
        {"event": "node_started",
         "data": {"node_id": node_id, "node_type": node_type, "title": title,
                  "index": 1, "inputs": inputs}},
        {"event": "node_finished",
         "data": {"node_id": node_id, "node_type": node_type, "title": title,
                  "index": 1, "inputs": inputs, "status": status,
                  "outputs": {}, "execution_metadata": em}},
    ]


class TestWorkflowPlan(unittest.TestCase):
    def test_real_fixture_plan_is_retrieval(self):
        ws = parse_events(FIXTURE.read_text(encoding="utf-8").splitlines())
        tools, titles = ws.plan()
        self.assertEqual(tools, ["retrieval"])
        self.assertEqual(titles, ["知识检索"])

    def test_tool_node_uses_tool_name(self):
        ws = _stream([{"event": "workflow_started", "data": {"workflow_id": "w"}}]
                     + _node("t1", "tool", "查课表", inputs={"tool_name": "查课表"},
                             em={"tool_info": {"tool_name": "查课表"}}))
        self.assertEqual(ws.plan()[0], ["查课表"])

    def test_iteration_and_code_are_plan_actions(self):
        ws = _stream(_node("it", "iteration", "逐条处理") + _node("c1", "code", "拼装"))
        self.assertEqual(ws.plan()[0], ["iteration", "code"])

    def test_passive_nodes_are_not_plan_actions(self):
        ws = _stream(_node("s", "start", "开始") + _node("l", "llm", "生成答案")
                     + _node("e", "end", "结束"))
        self.assertEqual(ws.plan()[0], [])

    def test_target_attaches_plan_step_and_source(self):
        ws = parse_events(FIXTURE.read_text(encoding="utf-8").splitlines())
        target = DifyWorkflowTarget(TargetSpec(endpoint="http://d/v1", api_key="k",
                                               protocol="dify-workflow",
                                               dify_input_key="query"))
        target.client.workflow = lambda user, inputs: ws
        run = Run(case_id="WF-RAG-01", user_id="u", message="退课截止到第几周？")
        target._perform(run, ("u", 0), run.message, "", {"inputs": {"query": run.message}}, {})
        plans = [s for s in run.steps if s.type == "plan"]
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0].output["tools"], ["retrieval"])
        self.assertEqual(run.meta["plan_source"], "workflow_nodes")

    def test_plan_assertion_passes_on_external_run(self):
        ws = parse_events(FIXTURE.read_text(encoding="utf-8").splitlines())
        target = DifyWorkflowTarget(TargetSpec(endpoint="http://d/v1", api_key="k",
                                               protocol="dify-workflow",
                                               dify_input_key="query"))
        target.client.workflow = lambda user, inputs: ws
        run = Run(case_id="WF-RAG-01", user_id="u", message="退课截止到第几周？")
        target._perform(run, ("u", 0), run.message, "", {"inputs": {"query": run.message}}, {})
        out = check_trajectory({"plan": {"tools": ["retrieval"], "ordered": True}}, run)
        self.assertTrue(all(a.ok for a in out), out)


if __name__ == "__main__":
    unittest.main()

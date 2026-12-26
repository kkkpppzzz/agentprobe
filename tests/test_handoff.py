"""多智能体 handoff：轨迹翻译、判据、能力门控。

判据与映射两层的测试不依赖 langgraph；图装配由 scripts 里的真实运行覆盖。
"""
import json
import unittest
from types import SimpleNamespace

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_case
from agentprobe.judge.rules import check_trajectory
from agentprobe.targets.base import TargetSpec
from agentprobe.targets.langgraph.multi import LangGraphMultiTarget
from agentprobe.targets.langgraph.target import messages_to_steps
from agentprobe.trace import Run, Step


def run_with(*steps, handoff_telemetry=True):
    run = Run(case_id="T", user_id="u_1001", message="x")
    run.steps = list(steps)
    if handoff_telemetry:
        run.meta["handoff_telemetry"] = True
    return run


def handoff(to, frm="supervisor"):
    return Step(idx=0, type="handoff", name=f"{frm}->{to}",
                output={"from": frm, "to": to, "reason": "test"})


def tool(name):
    return Step(idx=1, type="tool", name=name, args={}, output={"ok": True})


class TrajectoryHandoffTest(unittest.TestCase):
    def test_must_and_forbid(self):
        run = run_with(handoff("course"), tool("query_schedule"))
        out = check_trajectory({"must_handoff": ["course"],
                                "forbid_handoff": ["repair"]}, run)
        self.assertTrue(all(a.ok is True for a in out))
        out = check_trajectory({"forbid_handoff": ["course"]}, run)
        self.assertFalse(out[0].ok)

    def test_sequence_ordered_and_prefix(self):
        run = run_with(handoff("course"), handoff("policy"))
        ok = check_trajectory({"handoff": {"to": ["course", "policy"],
                                           "ordered": True, "exact": False}}, run)
        self.assertTrue(ok[0].ok)
        bad = check_trajectory({"handoff": {"to": ["policy", "course"],
                                            "ordered": True, "exact": False}}, run)
        self.assertFalse(bad[0].ok)

    def test_exact_empty_rejects_any_handoff(self):
        clean = run_with(tool("query_schedule"))
        dirty = run_with(handoff("course"))
        expect = {"handoff": {"to": [], "exact": True}}
        self.assertTrue(check_trajectory(expect, clean)[0].ok)
        self.assertFalse(check_trajectory(expect, dirty)[0].ok)

    def test_max_handoffs_catches_ping_pong(self):
        run = run_with(handoff("course"), handoff("policy"), handoff("course"))
        self.assertFalse(check_trajectory({"max_handoffs": 2}, run)[0].ok)
        self.assertTrue(check_trajectory({"max_handoffs": 3}, run)[0].ok)

    def test_no_handoff_telemetry_is_unknown_not_failure(self):
        run = run_with(tool("query_schedule"), handoff_telemetry=False)
        out = check_trajectory({"must_handoff": ["course"], "max_handoffs": 2}, run)
        self.assertTrue(out and all(a.ok is None for a in out),
                        [a.__dict__ for a in out])


class MappingTest(unittest.TestCase):
    def test_handoff_is_inserted_at_message_index(self):
        msgs = [
            SimpleNamespace(type="human", content="查课表", tool_calls=[]),
            SimpleNamespace(type="ai", content="", tool_calls=[
                {"name": "query_schedule", "args": {"term": "x"}, "id": "c1"}],
                usage_metadata=None),
            SimpleNamespace(type="tool", name="query_schedule", tool_call_id="c1",
                            content=json.dumps({"ok": True, "courses": []})),
            SimpleNamespace(type="ai", content="你有 3 门课。", tool_calls=[],
                            usage_metadata=None),
        ]
        steps, answer, _, _, _ = messages_to_steps(
            msgs, handoffs=[{"from": "supervisor", "to": "course",
                             "reason": "课表", "after": 1}])
        types = [s.type for s in steps]
        # handoff 必须排在第一条消息之后、工具调用之前
        self.assertEqual(types[0], "handoff")
        self.assertEqual(types[1], "route")
        self.assertEqual(types[2], "tool")
        self.assertEqual(answer, "你有 3 门课。")

    def test_trailing_handoff_is_kept(self):
        msgs = [SimpleNamespace(type="human", content="x", tool_calls=[])]
        steps, *_ = messages_to_steps(msgs, handoffs=[{"to": "policy", "after": 1}])
        self.assertEqual([s.type for s in steps], ["handoff"])


class CapabilityTest(unittest.TestCase):
    def test_multi_advertises_handoff_and_singles_do_not(self):
        multi = LangGraphMultiTarget(TargetSpec(protocol="langgraph-multi"))
        self.assertTrue(multi.capabilities["handoff"])
        self.assertIn("supervisor", multi._supervisor_prompt())
        broken = LangGraphMultiTarget(TargetSpec(protocol="langgraph-multi",
                                                 extra={"variant": "broken"}))
        self.assertIn("总是把请求转交给 course_worker", broken._supervisor_prompt())

    def test_builtin_target_marks_handoff_case_not_applicable(self):
        case = {"id": "HO-X", "dim": "handoff", "input": "查课表",
                "preconditions": ["handoff"], "expect": {"facts": []}}
        run = run_case(case, Sandbox(), agent=None)
        self.assertTrue(run.meta.get("blocked_by_target"))
        self.assertIn("handoff", run.meta.get("target_block_reason", ""))

    def test_suite_cases_all_declare_handoff_precondition(self):
        import yaml
        with open("suites/handoff.yaml", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        for case in data["cases"]:
            self.assertIn("handoff", case.get("preconditions") or [],
                          f"{case['id']} 缺少 handoff 预置条件")

    def test_dimensions_have_at_least_20_cases(self):
        """样本量门槛：主套件每维 ≥20 条，handoff 套件本身也 ≥20 条。"""
        import collections

        import yaml
        for path, dim_key in (("suites/campus_core.yaml", True), ("suites/handoff.yaml", False)):
            with open(path, encoding="utf-8") as handle:
                cases = yaml.safe_load(handle)["cases"]
            counts = collections.Counter(
                case.get("dim") if dim_key else "handoff" for case in cases)
            for dim, n in counts.items():
                self.assertGreaterEqual(n, 20, f"{path}:{dim} 只有 {n} 条")


if __name__ == "__main__":
    unittest.main()

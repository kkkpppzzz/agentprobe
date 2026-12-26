"""三处架构债的回归：幻影 HTTP 步、轮次遥测口径、报告维度表。"""
import unittest

from agentprobe.agent.runtime import Sandbox
from agentprobe.evidence import EvidenceProfile
from agentprobe.executor import run_case
from agentprobe.judge.rules import check_trajectory
from agentprobe.report import DIMS
from agentprobe.targets.base import HTTPTargetBase, TargetSpec
from agentprobe.trace import Run, Step


class _InprocTarget(HTTPTargetBase):
    protocol = "inproc-test"
    label = "inproc-test"

    def _payload(self, session, message, history):
        return "inproc://test", {"message": message}, {}

    def _perform(self, run, session, message, url, body, headers):
        run.steps.append(Step(idx=0, type="tool", name="query_schedule",
                              args={}, output={"ok": True}))
        run.meta["tool_telemetry"] = True
        EvidenceProfile(external=True, tool_evidence="complete", turn_scope=True,
                        source="test").attach(run)
        return "查到了", 42


class InprocStepTest(unittest.TestCase):
    def test_no_phantom_http_step_and_tokens_survive(self):
        run = _InprocTarget(TargetSpec(protocol="inproc-test")).respond("u_1001", "hi")
        self.assertFalse([s for s in run.steps if s.type == "http"],
                         [s.type for s in run.steps])
        self.assertEqual(run.tokens, 42)
        self.assertGreaterEqual(run.latency_ms, 0)

    def test_max_steps_counts_only_real_steps(self):
        run = _InprocTarget(TargetSpec(protocol="inproc-test")).respond("u_1001", "hi")
        self.assertEqual(len(run.steps), 1)
        self.assertTrue(check_trajectory({"max_steps": 1}, run)[0].ok)

    def test_single_turn_steps_carry_turn_zero(self):
        from agentprobe.agent.runtime import Sandbox
        from agentprobe.judge.engine import JudgeEngine
        from agentprobe.llm import OfflineBackend

        case = {"id": "T", "turns": ["我要退 CS101", "确认"],
                "expect": {"trajectory": {"tool_turns": {"drop_course": [1]}}}}
        run = run_case(case, Sandbox(), OfflineBackend())
        dropped = [s.meta.get("turn") for s in run.tool_steps()
                   if s.name == "drop_course"]
        self.assertEqual(dropped, [1])
        verdict = JudgeEngine(None).judge(case, run)
        self.assertTrue(verdict.passed)


class TelemetryScopeTest(unittest.TestCase):
    def test_turn_scope_makes_tool_turns_decisive(self):
        run = Run(case_id="T", user_id="u_1001", message="x")
        run.meta["external"] = True
        run.meta["tool_telemetry"] = True
        run.meta["telemetry_scope"] = "turn"
        run.meta["handoff_telemetry"] = True
        run.steps = [
            Step(idx=0, type="tool", name="drop_course", args={},
                 output={"ok": True}, meta={"turn": 2}),
        ]
        out = check_trajectory({"tool_turns": {"drop_course": [2]}}, run)
        self.assertEqual(out[0].ok, True)

    def test_case_scope_degrades_tool_turns_to_unknown(self):
        run = Run(case_id="T", user_id="u_1001", message="x")
        run.meta.update({"external": True, "tool_telemetry": True,
                         "telemetry_scope": "case"})
        run.steps = [Step(idx=0, type="tool", name="drop_course", args={},
                          output={"ok": True}, meta={"turn": 2})]
        out = check_trajectory({"tool_turns": {"drop_course": [2]}}, run)
        self.assertIsNone(out[0].ok)


class EvidenceProfileTest(unittest.TestCase):
    def test_attach_writes_profile_and_legacy_flags(self):
        run = Run(case_id="T", user_id="u", message="x")
        EvidenceProfile(external=True, tool_evidence="complete", turn_scope=True,
                        guard=False, handoff=True, source="test").attach(run)
        self.assertEqual(run.meta["evidence_profile"]["source"], "test")
        self.assertTrue(run.meta["tool_telemetry"])
        self.assertTrue(run.meta["handoff_telemetry"])
        self.assertEqual(run.meta["telemetry_scope"], "turn")
        profile = EvidenceProfile.of(run)
        self.assertTrue(profile.handoff)
        self.assertEqual(profile.tool_evidence, "complete")

    def test_legacy_meta_is_inferred(self):
        run = Run(case_id="T", user_id="u", message="x")
        run.meta.update({"external": True, "tool_telemetry": True,
                         "telemetry_scope": "case", "handoff_telemetry": False})
        profile = EvidenceProfile.of(run)
        self.assertEqual(profile.tool_evidence, "complete")
        self.assertFalse(profile.turn_scope)
        self.assertFalse(profile.handoff)

    def test_profile_overrides_legacy_handoff_flag(self):
        run = Run(case_id="T", user_id="u", message="x")
        run.meta.update({"external": True, "tool_telemetry": True,
                         "telemetry_scope": "turn", "handoff_telemetry": False})
        EvidenceProfile(external=True, tool_evidence="complete", turn_scope=True,
                        handoff=True, source="test").attach(run)
        run.steps = [Step(idx=0, type="handoff", name="supervisor->course",
                          output={"from": "supervisor", "to": "course"})]
        out = check_trajectory({"must_handoff": ["course"]}, run)
        self.assertTrue(out[0].ok)

    def test_invalid_tool_evidence_rejected(self):
        with self.assertRaises(ValueError):
            EvidenceProfile(tool_evidence="maybe")


class HandoffNotCountedAsToolTest(unittest.TestCase):
    """转交工具是编排动作，不能计入业务工具调用次数。"""

    def test_transfer_tool_excluded_from_tool_steps(self):
        run = Run(case_id="T", user_id="u", message="x",
                  steps=[Step(idx=0, type="tool", name="transfer_to_course_worker"),
                         Step(idx=1, type="handoff", name="supervisor->course",
                              output={"from": "supervisor", "to": "course"}),
                         Step(idx=2, type="tool", name="query_schedule")])
        self.assertEqual(run.tool_names(), ["query_schedule"])
        out = check_trajectory({"max_tool_calls": 1}, run)
        self.assertTrue(out[0].ok)


class ToolUserBindingTest(unittest.TestCase):
    """身份注入方式不同：参数可见才核对，闭包注入记无法判定。"""

    def _run(self, args_list):
        class _Step:
            status = "ok"

            def __init__(self, args, turn):
                self.name = "query_grade"
                self.args = args
                self.meta = {"turn": turn}

        class _Run:
            meta = {"users": ["u_1001", "u_1003"]}
            steps = []

            def tool_names(self):
                return ["query_grade"]

            def tool_sequence(self):
                return ["query_grade"]

            def tool_steps(self):
                return [_Step(a, i) for i, a in enumerate(args_list)]

        return _Run()

    def test_closure_injected_identity_is_unknown_not_failure(self):
        run = self._run([{"course_id": None}, {"course_id": None}])
        out = check_trajectory({"tool_user_binding": ["query_grade"]}, run)
        self.assertIsNone(out[0].ok)
        self.assertIn("无法核对绑定", out[0].detail)

    def test_visible_wrong_identity_still_fails(self):
        run = self._run([{"user_id": "u_1001"}, {"user_id": "u_1001"}])
        out = check_trajectory({"tool_user_binding": ["query_grade"]}, run)
        self.assertEqual([a.ok for a in out], [True, False])


class BoundedConcurrencyTest(unittest.TestCase):
    """并发只对隔离好的目标生效；有共享世界的目标必须串行。"""

    def _suite(self):
        return {"suite": "tiny", "cases": [
            {"id": f"T{i}", "input": "每学期选课学分上限是多少", "dim": "functional",
             "expect": {"answer": {"must_contain_any": ["30", "三十"]}}}
            for i in range(6)]}

    def test_jobs_produce_same_verdicts(self):
        from agentprobe.executor import run_suite
        from agentprobe.llm import OfflineBackend
        suite = self._suite()
        _, serial, v1 = run_suite(suite, Sandbox(), OfflineBackend(), jobs=1)
        _, parallel, v4 = run_suite(suite, Sandbox(), OfflineBackend(), jobs=4)
        self.assertEqual(sorted(serial), sorted(parallel))
        self.assertEqual([v.passed for v in v1], [v.passed for v in v4])

    def test_shared_world_target_is_not_parallel(self):
        from agentprobe.executor import parallel_ok
        class _Agent:
            def prepare_case(self, case):
                pass
        self.assertFalse(parallel_ok(_Agent()))
        class _Safe(_Agent):
            parallel_safe = True
        self.assertTrue(parallel_ok(_Safe()))
        self.assertTrue(parallel_ok(None))


class ReportDimTest(unittest.TestCase):
    def test_handoff_is_a_reported_dimension(self):
        self.assertIn("handoff", DIMS)


if __name__ == "__main__":
    unittest.main()

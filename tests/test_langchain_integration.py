"""LangChain 回调接入的自测（无需安装 langchain）。"""
import unittest

from agentprobe.integrations import AgentProbeCallbackHandler


class _Generation:
    def __init__(self, text):
        self.text = text


class _Response:
    def __init__(self, text):
        self.generations = [[_Generation(text)]]
        self.llm_output = {"token_usage": {"total_tokens": 42}}


class _Action:
    tool = "query_schedule"
    tool_input = {"term": "2026-2027-1"}


class _Finish:
    return_values = {"output": "周四第 3-4 节是高等数学"}


class LangChainHandlerTest(unittest.TestCase):
    def test_records_tool_llm_and_answer(self):
        h = AgentProbeCallbackHandler(case_id="LC-01")
        h.on_chain_start({"name": "agent"}, {"question": "我有哪些课"})
        h.on_llm_start({"name": "qwen"}, ["prompt"])
        h.on_llm_end(_Response("需要查课表"))
        h.on_agent_action(_Action())
        h.on_tool_start({"name": "query_schedule"}, "2026-2027-1")
        h.on_tool_end({"courses": ["CS101"]})
        h.on_agent_finish(_Finish())
        run = h.to_run(message="我有哪些课", answer="周四第 3-4 节是高等数学")
        self.assertEqual(run.tool_sequence(), ["query_schedule"])
        self.assertIn("query_schedule", run.tool_names())
        self.assertTrue(run.meta.get("external"))
        self.assertEqual(run.steps[1].meta.get("tokens"), 42)
        self.assertEqual(run.answer, "周四第 3-4 节是高等数学")

    def test_tool_error_is_recorded(self):
        h = AgentProbeCallbackHandler()
        h.on_tool_start({"name": "drop_course"}, "CS101")
        h.on_tool_error(RuntimeError("boom"))
        run = h.to_run()
        self.assertEqual(len(run.tool_steps()), 1)
        self.assertEqual(run.tool_steps()[0].status, "error")
        self.assertIn("boom", run.tool_steps()[0].error)


if __name__ == "__main__":
    unittest.main()

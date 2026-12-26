"""CrewAI 适配器的无网络单测：事件 → Step 的映射规则。

不构造真实 Crew（需要 crewai 依赖与 API key），只验证：
  - 注册表暴露 crewai-multi 且声明 handoff 能力；
  - 委派事件（snake_case / 旧展示名）都翻译成 handoff 步，且 from/to 是稳定别名；
  - 检索事件带 hits（供 RAG 引用断言），普通工具事件记为 tool。
"""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from agentprobe.targets.crewai.multi import (
    RECORDER,
    TRANSFER_TOOLS,
    _role_key,
)
from agentprobe.targets.registry import ADAPTERS


def _event(tool: str, args=None, role: str = "校园服务调度者", output=""):
    return SimpleNamespace(tool_name=tool, tool_args=args or {}, agent_role=role,
                           output=output, agent=None)


class CrewAIRegistryTest(unittest.TestCase):
    def test_registered_with_handoff_capability(self):
        cls = ADAPTERS["crewai-multi"]
        self.assertIs(ADAPTERS["crewai"], cls)
        self.assertTrue(cls.capabilities.get("handoff"))
        self.assertEqual(cls.protocol, "crewai-multi")

    def test_role_aliases(self):
        self.assertEqual(_role_key("课程专家"), "course")
        self.assertEqual(_role_key("报修专家"), "repair")
        self.assertEqual(_role_key("校园服务调度者"), "supervisor")
        self.assertEqual(_role_key("未知角色"), "未知角色")

    def test_transfer_tool_names_cover_both_versions(self):
        self.assertIn("delegate_work_to_coworker", TRANSFER_TOOLS)
        self.assertIn("Delegate work to coworker", TRANSFER_TOOLS)


class CrewAIEventMappingTest(unittest.TestCase):
    def setUp(self):
        self.steps = RECORDER.begin()

    def tearDown(self):
        RECORDER.end()

    def test_delegation_becomes_handoff(self):
        RECORDER._record(_event("delegate_work_to_coworker",
                                {"coworker": "课程专家", "task": "查课表"}))
        self.assertEqual(len(self.steps), 1)
        self.assertEqual(self.steps[0].type, "handoff")
        self.assertEqual(self.steps[0].output["from"], "supervisor")
        self.assertEqual(self.steps[0].output["to"], "course")

    def test_self_delegation_dropped(self):
        RECORDER._record(_event("delegate_work_to_coworker",
                                {"coworker": "课程专家", "task": "x"},
                                role="课程专家"))
        self.assertEqual(self.steps, [])

    def test_search_records_hits(self):
        hits = [{"title": "退课与补选时间安排", "body": "第 10 周"}]
        RECORDER._record(_event("search_policy", {"query": "退课"},
                                role="政策专家", output=json.dumps(hits, ensure_ascii=False)))
        self.assertEqual(self.steps[0].type, "retrieval")
        self.assertEqual(self.steps[0].output["hits"][0]["title"], "退课与补选时间安排")

    def test_plain_tool(self):
        RECORDER._record(_event("query_schedule", {}, role="课程专家", output="[]"))
        self.assertEqual(self.steps[0].type, "tool")
        self.assertEqual(self.steps[0].name, "query_schedule")

    def test_events_outside_window_ignored(self):
        RECORDER.end()
        RECORDER._record(_event("query_grade", {}, role="成绩专家"))
        self.assertIsNone(RECORDER.buffer)


if __name__ == "__main__":
    unittest.main()

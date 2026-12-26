"""目标注册表与分层的契约测试：名字→适配器、参数透传、旧入口兼容。"""
import unittest

from agentprobe.targets import build_agent, build_target, list_targets
from agentprobe.targets.base import HTTPTargetBase, TargetSpec
from agentprobe.targets.dify.target import DifyChatTarget, DifyWorkflowTarget
from agentprobe.targets.openai import OpenAITarget


class RegistryTest(unittest.TestCase):
    def test_named_targets(self):
        spec = TargetSpec(endpoint="http://x/v1")
        self.assertIsInstance(build_target("dify", spec), DifyChatTarget)
        self.assertIsInstance(build_target("dify-chat", spec), DifyChatTarget)
        self.assertIsInstance(build_target("dify-workflow", spec), DifyWorkflowTarget)
        self.assertIsInstance(build_target("openai", spec), OpenAITarget)
        self.assertIsNone(build_target("local", spec))

    def test_legacy_http_entry_dispatches_by_protocol(self):
        for protocol, cls in (("openai", OpenAITarget),
                              ("dify", DifyChatTarget),
                              ("dify-workflow", DifyWorkflowTarget)):
            agent = build_agent("http", "http://x/v1", protocol)
            self.assertIsInstance(agent, cls)
            self.assertEqual(agent.spec.protocol, protocol)

    def test_unknown_target_fails_loudly(self):
        with self.assertRaises(SystemExit):
            build_target("nope", TargetSpec(endpoint="http://x/v1"))

    def test_label_and_protocol_are_distinct_axes(self):
        # 标签用于报告展示，协议用于判定与证据口径，两者不能混用
        chat = build_target("dify", TargetSpec(endpoint="http://x/v1"))
        self.assertEqual(chat.label, "dify-chat")
        self.assertEqual(chat.protocol, "dify")
        self.assertIsInstance(chat, HTTPTargetBase)

    def test_list_targets_dedups_aliases(self):
        items = {i["name"]: i for i in list_targets()}
        self.assertIn("dify", items)
        self.assertIn("dify-chat", items["dify"]["aliases"])

    def test_spec_override_keeps_extra(self):
        spec = TargetSpec(endpoint="http://x/v1", extra={"k": 1})
        out = spec.with_overrides(timeout=9)
        self.assertEqual(out.timeout, 9)
        self.assertEqual(out.extra, {"k": 1})
        self.assertEqual(spec.timeout, 120)


if __name__ == "__main__":
    unittest.main()

"""AutoGen 目标适配器：能力声明、负对照提示词、工具返回值解析。

Swarm 的真实运行由 `make handoff-autogen` 覆盖；这里只测不依赖 autogen 安装的纯逻辑，
保证没装可选依赖的环境（CI）也能跑。
"""
import unittest

from agentprobe.targets.autogen.multi import AutoGenMultiTarget, _parse_payload
from agentprobe.targets.base import TargetSpec


class AutoGenTargetTest(unittest.TestCase):
    def test_capabilities_declare_handoff(self):
        target = AutoGenMultiTarget(TargetSpec(protocol="autogen-multi"))
        self.assertTrue(target.capabilities["handoff"])
        self.assertEqual(target.protocol, "autogen-multi")

    def test_broken_variant_prompt_is_wired(self):
        normal = AutoGenMultiTarget(TargetSpec(protocol="autogen-multi"))
        broken = AutoGenMultiTarget(TargetSpec(protocol="autogen-multi",
                                                extra={"variant": "broken"}))
        self.assertIn("只决定把请求交给哪个专家", normal._supervisor_prompt())
        self.assertIn("总是把请求转交给 course_worker", broken._supervisor_prompt())
        self.assertNotEqual(normal._supervisor_prompt(), broken._supervisor_prompt())

    def test_tool_payload_parses_python_repr(self):
        data = _parse_payload("{'ok': True, 'hits': [{'doc_id': 'policy_drop_deadline'}]}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["hits"][0]["doc_id"], "policy_drop_deadline")
        self.assertTrue(_parse_payload('{"ok": false, "error": "bad"}')["ok"] is False)
        self.assertEqual(_parse_payload("plain text")["text"], "plain text")


if __name__ == "__main__":
    unittest.main()

"""目标指纹：同一命令的两次运行只有指纹一致才可比。"""
import unittest

from agentprobe.config import effective_target
from agentprobe.judge.engine import Verdict
from agentprobe.report import markdown
from agentprobe.targets import build_agent


class FingerprintTest(unittest.TestCase):
    def test_config_carries_app_id_and_dsl_hash(self):
        target, kw = effective_target(config_path="configs/dify.yaml", app="v3", values={})
        self.assertEqual(target, "dify")
        agent = build_agent(**kw)
        fp = agent.spec.fingerprint
        self.assertEqual(fp["app"], "v3")
        self.assertIn("app_id", fp)
        self.assertEqual(fp["temperature"], 0.2)
        # 哈希的是真实 DSL 文件，不是路径字符串；文件变了指纹就变
        self.assertRegex(fp["dsl_sha256"], r"^[0-9a-f]{12}$")

    def test_report_shows_fingerprint(self):
        text = markdown([], [Verdict("X", True)], meta={
            "backend": "dify", "suite": "s.yaml",
            "target_fingerprint": {"app": "v3", "dsl_sha256": "abc123"}})
        self.assertIn("目标指纹", text)
        self.assertIn("dsl_sha256=abc123", text)


if __name__ == "__main__":
    unittest.main()

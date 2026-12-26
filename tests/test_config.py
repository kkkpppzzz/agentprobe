"""YAML 目标配置：env 展开与 app 解析。"""
import os
import tempfile
import unittest
from pathlib import Path

from agentprobe.config import effective_target, expand_env, load_config, resolve_app

YAML = """
base_url: http://dify.local/v1
defaults: {timeout: 60, min_interval: 0.5, target: dify-workflow}
apps:
  chat: {target: dify, api_key: "${AP_CHAT}"}
  flow: {api_key: "${AP_FLOW:-fallback}", input_key: query, history_key: history}
"""


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.yaml"
        self.path.write_text(YAML, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_expand_env_with_default(self):
        os.environ.pop("AP_FLOW", None)
        self.assertEqual(expand_env("${AP_FLOW:-fb}"), "fb")
        self.assertEqual(expand_env("${AP_FLOW}"), "")
        os.environ["AP_FLOW"] = "k1"
        try:
            self.assertEqual(expand_env("${AP_FLOW:-fb}"), "k1")
        finally:
            os.environ.pop("AP_FLOW", None)

    def test_resolve_app_applies_defaults(self):
        os.environ["AP_CHAT"] = "app-chat"
        try:
            cfg = load_config(self.path)
        finally:
            os.environ.pop("AP_CHAT", None)
        target, kw = resolve_app(cfg, "chat")
        self.assertEqual(target, "dify")
        self.assertEqual(kw["endpoint"], "http://dify.local/v1")
        self.assertEqual(kw["api_key"], "app-chat")
        self.assertEqual(kw["timeout"], 60)
        self.assertEqual(kw["protocol"], "dify")

    def test_defaults_target_used_when_app_omits_it(self):
        cfg = load_config(self.path)
        target, kw = resolve_app(cfg, "flow")
        self.assertEqual(target, "dify-workflow")
        self.assertEqual(kw["protocol"], "dify-workflow")
        self.assertEqual(kw["dify_input_key"], "query")
        self.assertEqual(kw["dify_history_key"], "history")

    def test_multiple_apps_require_explicit_choice(self):
        cfg = load_config(self.path)
        with self.assertRaises(SystemExit):
            resolve_app(cfg)

    def test_missing_app_fails_loudly(self):
        with self.assertRaises(SystemExit):
            resolve_app(load_config(self.path), "nope")

    def test_cli_default_model_does_not_override_config(self):
        cfg = YAML.replace(
            'chat: {target: dify, api_key: "${AP_CHAT}"}',
            'chat: {target: openai, model: deepseek-v4.1-flash-1017, api_key: "${AP_CHAT}"}')
        self.path.write_text(cfg, encoding="utf-8")
        target, kw = effective_target(config_path=self.path, app="chat",
                                      target="openai", values={"model": "default"})
        self.assertEqual(target, "openai")
        self.assertEqual(kw["model"], "deepseek-v4.1-flash-1017")


if __name__ == "__main__":
    unittest.main()

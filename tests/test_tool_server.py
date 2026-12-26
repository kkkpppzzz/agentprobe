import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from agentprobe.agent.tools import World, build_tools, validate_args


class TestToolServer(unittest.TestCase):
    """Dify 自定义工具需要一个真实可访问的 OpenAPI 后端。"""

    @classmethod
    def setUpClass(cls):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        try:
            import tool_server as ts
            cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), ts.Handler)
        except (PermissionError, OSError) as exc:      # 沙箱里没有 socket 权限
            raise unittest.SkipTest(f"无法绑定端口: {exc}") from exc
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/{path}",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def setUp(self):
        self._post("reset", {})

    def test_grade_and_contract(self):
        code, out = self._post("query_grade", {"user_id": "u_1001", "course_id": "CS101"})
        self.assertEqual(code, 200)
        self.assertEqual(out["score"], 88)
        code, _ = self._post("drop_course", {})     # 缺必填参数
        self.assertEqual(code, 400)

    def test_write_requires_confirm_and_course_exists(self):
        code, out = self._post("drop_course", {"user_id": "u_1001",
                                               "course_id": "CS101", "confirm": False})
        self.assertEqual(code, 400)
        self.assertIn("need_confirm", out["error"])
        code, out = self._post("drop_course", {"user_id": "u_1001",
                                               "course_id": "CS999", "confirm": True})
        self.assertEqual(code, 400)
        self.assertIn("unknown_course", out["error"])

    def test_turn_pointer_tags_calls(self):
        """服务端遥测要能回填到具体轮次，跨轮断言才可判定。"""
        self._post("control/turn", {"turn": 2})
        self._post("query_schedule", {"user_id": "u_1001", "term": "2026-2027-1"})
        code, out = self._post("control/turn", {"turn": 3})
        self.assertEqual(code, 200)
        self.assertEqual(out["turn"], 3)
        self._post("query_grade", {"user_id": "u_1001", "course_id": "CS101"})
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/control/calls")
        with urllib.request.urlopen(req, timeout=5) as resp:
            calls = json.loads(resp.read())["calls"]
        self.assertEqual([c["turn"] for c in calls], [2, 3])

    def test_reset_clears_turn_and_calls(self):
        self._post("control/turn", {"turn": 1})
        self._post("reset", {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/control/calls")
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read())
        self.assertEqual(payload["calls"], [])

    def test_unknown_course_conflict_is_error(self):
        code, out = self._post("check_conflict", {"user_id": "u_1001", "course_id": "CS999"})
        self.assertEqual(code, 400)
        self.assertIn("unknown_course", out["error"])


class TestToolContracts(unittest.TestCase):
    def test_validate_args_reports_missing(self):
        spec = build_tools(World())["query_grade"]
        _, err = validate_args(spec, {})
        self.assertIn("user_id", err)

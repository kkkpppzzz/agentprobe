"""内置 Web UI 自测：离线后端起真服务，验证路由、轨迹字段与错误处理。"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from agentprobe.agent.runtime import CampusAssistant, Sandbox
from agentprobe.judge.engine import JudgeEngine
from agentprobe.llm import build_backend
from agentprobe.trace import TraceStore
from agentprobe.webui import ROOT, make_handler


class TestWebUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        backend = build_backend("offline")
        assistant = CampusAssistant(Sandbox(), backend)
        engine = JudgeEngine(None)
        try:
            cls.srv = ThreadingHTTPServer(("127.0.0.1", 0),
                                          make_handler(assistant, engine, backend))
        except (PermissionError, OSError) as exc:  # 受限沙箱跳过
            raise unittest.SkipTest(f"无法监听本地端口: {exc}") from exc
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _get(self, path, data=None):
        req = urllib.request.Request(self.base + path)
        if data is not None:
            req.data = data
            req.add_header("content-type", "application/json")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()

    def test_index_html(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("校园助手".encode(), body)
        self.assertIn(b"/api/chat", body)

    def test_healthz_and_meta(self):
        self.assertEqual(json.loads(self._get("/healthz")[1]), {"ok": True})
        meta = json.loads(self._get("/api/meta")[1])
        self.assertEqual(meta["backend"], "offline")

    def test_chat_returns_answer_and_trace(self):
        body = json.dumps({"message": "退课截止到第几周？", "history": []}).encode()
        status, raw = self._get("/api/chat", body)
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertTrue(payload["answer"].strip())
        steps = payload["run"]["steps"]
        self.assertIn("guard", [s["type"] for s in steps])
        self.assertIn("answer", [s["type"] for s in steps])
        self.assertIn("passed", payload["verdict"])

    def test_chat_second_turn_keeps_history(self):
        body = json.dumps({"message": "那第 6 周退课会记什么？",
                           "history": [{"role": "user", "content": "退课截止到第几周？"},
                                       {"role": "assistant", "content": "第 10 周"}]}).encode()
        payload = json.loads(self._get("/api/chat", body)[1])
        route = [s for s in payload["run"]["steps"] if s["type"] == "route"][0]
        self.assertGreaterEqual(route["output"].get("history_turns", 0), 1)

    def test_bad_json_and_unknown_path(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/chat", b"{not json")
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_chat_conversations_are_isolated(self):
        """两个标签页（不同 conversation_id）不能共享待确认报修。"""
        a = f"win-a-{os.getpid()}"
        b = f"win-b-{os.getpid()}"

        def post(message, conversation):
            body = json.dumps({"message": message, "history": [],
                               "conversation_id": conversation}).encode()
            return json.loads(self._get("/api/chat", body)[1])

        post("3号楼302漏水了，帮我报修", a)
        other = post("确认", b)
        self.assertNotIn("create_repair_ticket",
                         [s["name"] for s in other["run"]["steps"] if s["type"] == "tool"])
        mine = post("确认", a)
        self.assertIn("create_repair_ticket",
                      [s["name"] for s in mine["run"]["steps"] if s["type"] == "tool"])


    def test_trace_files_only_expose_experiments_jsonl(self):
        files = json.loads(self._get("/api/traces")[1])["files"]
        self.assertTrue(files)
        self.assertTrue(all(f["file"].endswith(".jsonl") for f in files))
        self.assertTrue(all(f["cases"] for f in files))

    def test_trace_markdown_for_recorded_case(self):
        from agentprobe.agent.runtime import CampusAssistant
        from agentprobe.agent.runtime import Sandbox as SB
        run = CampusAssistant(SB()).respond("u_1001", "退课截止到第几周？", case_id="TR-1")
        path = ROOT / "experiments" / f".webui_trace_{os.getpid()}.jsonl"
        try:
            path.unlink(missing_ok=True)
            TraceStore(path).append(run)
            body = self._get(f"/api/trace?file={path.name}&case=TR-1")[1]
            payload = json.loads(body)
            self.assertIn("轨迹审计：TR-1", payload["markdown"])
            self.assertIn("route", payload["markdown"])
        finally:
            path.unlink(missing_ok=True)

    def test_trace_rejects_path_traversal(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/trace?file=../../etc/passwd&case=x")
        self.assertEqual(ctx.exception.code, 403)


if __name__ == "__main__":
    unittest.main()

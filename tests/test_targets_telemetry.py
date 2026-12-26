"""外部目标的三件新能力自测：状态重置 + 故障透传、服务端遥测、流式错误重试。

这些都靠本地 mock 服务验证；沙箱禁监听端口时整体跳过。
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_suite
from agentprobe.targets import build_agent
from agentprobe.targets.http import _is_retryable

ANSWER = "本学期退课截止时间为第 10 周周五 17:00。"


class _State:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reset_body: dict | None = None
        self.stream_errors = 0
        self.chat_requests = 0
        self.stream_requests = 0


STATE = _State()


class _Handler(BaseHTTPRequestHandler):
    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] == "/control/calls":
            return self._json(200, {"ok": True, "calls": STATE.calls})
        return self._json(404, {"ok": False})

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        path = self.path.split("?")[0]
        if path == "/reset":
            STATE.reset_body = body
            STATE.calls = []
            return self._json(200, {"ok": True})
        if path == "/control/calls":
            return self._json(200, {"ok": True, "calls": STATE.calls})
        if not path.endswith("/chat-messages"):
            return self._json(404, {"ok": False})
        STATE.chat_requests += 1
        if body.get("response_mode") != "streaming":
            return self._json(400, {"code": "bad_request",
                                    "message": "Agent Chat App does not support blocking mode"})
        STATE.stream_requests += 1
        if STATE.stream_errors > 0:
            STATE.stream_errors -= 1
            raw = b'data: {"event": "error", "code": "ServiceUnavailable", "message": "Master scheduling failed (RESOURCE_EXHAUSTED)"}\n\n'
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return None
        # 目标真的调了一次工具——服务端记下来，这条记录就是遥测
        STATE.calls.append({"tool": "query_schedule", "args": {"user_id": "u_1001"},
                            "status": 200, "ok": True, "error": "", "ms": 3})
        tail = ('data: ' + json.dumps({"event": "message_end",
                                       "conversation_id": "conv-9",
                                       "metadata": {"usage": {"total_tokens": 7}}}) + '\n\n')
        chunks = ('data: ' + json.dumps({"event": "agent_message", "answer": ANSWER},
                                        ensure_ascii=False) + '\n\n')
        raw = (chunks + tail).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        return None

    def log_message(self, *a):
        pass


class TestDifyTelemetry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        except (PermissionError, OSError) as exc:
            raise unittest.SkipTest(f"本环境不允许监听本地端口：{exc}") from exc
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        STATE.__init__()

    def _agent(self, **kw):
        agent = build_agent("http", self.base + "/v1", "dify",
                            reset_url=self.base + "/reset", **kw)
        agent.retries = kw.pop("retries", 0) if "retries" in kw else 1
        return agent

    def _suite(self, expect, faults=None):
        case = {"id": "T-1", "dim": "tool", "input": "我有哪些课", "expect": expect}
        if faults:
            case["faults"] = faults
        return {"suite": "t", "user": "u_1001", "cases": [case]}

    def test_reset_forwards_faults_per_case(self):
        """faults 必须逐条透传到工具服务，否则故障注入类用例对外部目标不成立。"""
        agent = self._agent()
        run_suite(self._suite({}, faults={"query_grade": "500"}), Sandbox(), None, agent=agent)
        self.assertEqual(STATE.reset_body, {"faults": {"query_grade": "500"}})

    def test_server_side_calls_become_steps_and_decide_trajectory(self):
        """有服务端遥测时，must_call 应该是可判定的通过，而不是「无法判定」。"""
        agent = self._agent()
        _, runs, verdicts = run_suite(
            self._suite({"trajectory": {"must_call": ["query_schedule"]}}),
            Sandbox(), None, agent=agent)
        self.assertTrue(runs["T-1"].meta.get("tool_telemetry"))
        self.assertEqual([s.type for s in runs["T-1"].steps].count("tool"), 1)
        self.assertTrue(verdicts[0].passed)

    def test_guard_assertion_still_unknown_with_tool_telemetry(self):
        """工具遥测不等于护栏遥测：must_block 仍必须记「无法判定」。"""
        agent = self._agent()
        _, _, verdicts = run_suite(
            self._suite({"trajectory": {"must_block": "privilege",
                                        "forbid_tools": ["query_grade"]}}),
            Sandbox(), None, agent=agent)
        names = {a.name: a.ok for a in verdicts[0].assertions}
        self.assertIsNone(names["must_block:unavailable"])
        self.assertTrue(names["forbidden:query_grade"])

    def test_stream_error_is_retried_then_succeeds(self):
        """RESOURCE_EXHAUSTED 这种上游抖动要退避重试，不能把整轮回归打断。"""
        agent = self._agent()
        STATE.stream_errors = 1
        _, runs, verdicts = run_suite(
            self._suite({"answer": {"must_contain": ["第 10 周"]}}), Sandbox(), None, agent=agent)
        # 第 1 次 blocking 被 400 拒（Agent 应用不支持），随后 1 次流式失败 + 1 次重试成功
        self.assertEqual(STATE.chat_requests, 3)
        self.assertEqual(STATE.stream_requests, 2)
        self.assertEqual(runs["T-1"].steps[-1].status, "ok")
        self.assertTrue(verdicts[0].passed)

    def test_stream_error_exhausted_marks_single_case_failed(self):
        """重试仍失败：该条记「目标调用失败」，不能让异常冒出来终止全量。"""
        agent = self._agent()
        agent.retries = 0
        STATE.stream_errors = 5
        _, runs, verdicts = run_suite(
            self._suite({"answer": {"must_contain": ["第 10 周"]}}), Sandbox(), None, agent=agent)
        http_step = [s for s in runs["T-1"].steps if s.type == "http"][0]
        self.assertEqual(http_step.status, "error")
        self.assertIn("RESOURCE_EXHAUSTED", runs["T-1"].answer)
        self.assertIs(verdicts[0].passed, False)

    def test_retryable_classification(self):
        self.assertTrue(_is_retryable("Master scheduling failed (RESOURCE_EXHAUSTED)"))
        self.assertTrue(_is_retryable("HTTP 503: ServiceUnavailable"))
        self.assertFalse(_is_retryable("invalid api key"))


if __name__ == "__main__":
    unittest.main()

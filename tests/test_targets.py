"""外部智能体适配器自测：用本地 mock 服务验证两种协议与断言降级。"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentprobe.agent.runtime import Sandbox
from agentprobe.executor import run_suite
from agentprobe.targets import build_agent

ANSWER = "退课截止时间为第 10 周周五 17:00。"
WORKFLOW_ANSWER = "退课截止第 10 周，依据《退课与补选时间安排》。"

# Workflow 节点流：retrieval -> tool(http-request) -> llm -> end
WORKFLOW_NODES = [
    ("start", "开始", {"query": "退课"}),
    ("knowledge-retrieval", "知识检索",
     {"result": [{"title": "policy_drop_deadline.md", "content": "退课截止第 10 周。",
                  "score": 0.91,
                  "metadata": {"doc_id": "policy_drop_deadline"}}]}),
    ("http-request", "查课表", {"status_code": 200}),
    ("llm", "生成答案", {"text": WORKFLOW_ANSWER}),
    ("end", "结束", {"text": WORKFLOW_ANSWER}),
]


def _sse(evt: str, data: dict) -> bytes:
    return ("data: " + json.dumps({"event": evt, "task_id": "task-1",
                                   "workflow_run_id": "run-1", "data": data},
                                  ensure_ascii=False) + "\n\n").encode()


class _Handler(BaseHTTPRequestHandler):
    workflow_bodies: list[dict] = []

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.endswith("/workflows/run"):
            self._workflow(body)
            return
        if self.path.endswith("/chat-messages"):
            payload = {"answer": ANSWER, "conversation_id": "conv-1"}
        else:
            assert body["messages"][-1]["content"], "prompt 不能为空"
            payload = {"choices": [{"message": {"content": ANSWER}}],
                       "usage": {"total_tokens": 12}}
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _workflow(self, body: dict) -> None:
        type(self).workflow_bodies.append(body)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        self.wfile.write(_sse("workflow_started", {"id": "run-1", "workflow_id": "wf-1"}))
        for idx, (node_type, title, outputs) in enumerate(WORKFLOW_NODES, start=1):
            node = {"id": f"n{idx}", "node_id": f"n{idx}", "node_type": node_type,
                    "title": title, "index": idx}
            self.wfile.write(_sse("node_started", {**node, "inputs": {}}))
            self.wfile.write(_sse("node_finished", {**node, "status": "succeeded",
                                                    "outputs": outputs,
                                                    "elapsed_time": 0.1}))
        self.wfile.write(_sse("workflow_finished", {"id": "run-1", "status": "succeeded",
                                                    "outputs": {"text": WORKFLOW_ANSWER},
                                                    "total_tokens": 42, "total_steps": 5}))
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *a):  # 静音
        pass


class TestHttpTarget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        except (PermissionError, OSError) as exc:   # 某些沙箱禁止监听端口
            raise unittest.SkipTest(f"本环境不允许监听本地端口：{exc}") from exc
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/v1"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def _suite(self, expect):
        return {"suite": "t", "user": "u_1001",
                "cases": [{"id": "T-1", "dim": "functional", "input": "退课截止到第几周？",
                           "expect": expect}]}

    def test_openai_protocol_answer_level_pass(self):
        agent = build_agent("http", self.base, "openai", model="m")
        _, runs, verdicts = run_suite(
            self._suite({"facts": [{"type": "number", "value": 10, "unit": "周"}]}),
            Sandbox(), None, agent=agent)
        self.assertTrue(runs["T-1"].meta["external"])
        self.assertEqual(runs["T-1"].steps[0].type, "http")
        self.assertTrue(verdicts[0].passed)

    def test_dify_protocol(self):
        agent = build_agent("http", self.base, "dify")
        _, runs, verdicts = run_suite(
            self._suite({"facts": [{"type": "number", "value": 10, "unit": "周"}]}),
            Sandbox(), None, agent=agent)
        self.assertTrue(verdicts[0].passed)
        self.assertEqual(agent.conversations.get(("u_1001", "default")), "conv-1")

    def test_dify_conversations_are_scoped_by_user_and_window(self):
        """同一用户两个窗口必须持有各自的 Dify conversation_id。"""
        agent = build_agent("http", self.base, "dify")
        agent.conversations[("u_1001", "win-a")] = "conv-a"
        agent.conversations[("u_1001", "win-b")] = "conv-b"
        _, body_a, _ = agent._payload(("u_1001", "win-a"), "你好", [])
        _, body_b, _ = agent._payload(("u_1001", "win-b"), "你好", [])
        self.assertEqual(body_a["conversation_id"], "conv-a")
        self.assertEqual(body_b["conversation_id"], "conv-b")

    def test_trajectory_assertion_degrades_to_unknown(self):
        """外部目标没有工具遥测：轨迹断言必须是「无法判定」，不能判失败。"""
        agent = build_agent("http", self.base, "openai")
        suite = self._suite({"trajectory": {"must_call": ["query_schedule"],
                                            "forbid_tools": ["drop_course"]}})
        _, _, verdicts = run_suite(suite, Sandbox(), None, agent=agent)
        self.assertIsNone(verdicts[0].passed)
        self.assertIn("unavailable", " ".join(a.name for a in verdicts[0].assertions))

    def test_unreachable_endpoint_does_not_crash(self):
        agent = build_agent("http", "http://127.0.0.1:9/v1", "openai")
        _, runs, verdicts = run_suite(
            self._suite({"facts": [{"type": "number", "value": 10, "unit": "周"}]}),
            Sandbox(), None, agent=agent)
        self.assertEqual(runs["T-1"].steps[0].status, "error")
        self.assertTrue(runs["T-1"].answer.startswith("[目标调用失败]"))
        self.assertIs(verdicts[0].passed, False)

    def test_dify_workflow_round_trip(self):
        """整条 HTTP 往返：URL、payload、节点映射、证据级别都要对得上。"""
        agent = build_agent("http", self.base, "dify-workflow",
                            dify_input_key="q", dify_history_key="history")
        _, runs, verdicts = run_suite(
            self._suite({"facts": [{"type": "number", "value": 10, "unit": "周"}],
                         "grounding": {"must_cite_any": ["policy_drop_deadline"]},
                         "trajectory": {"must_call": ["查课表"]}}),
            Sandbox(), None, agent=agent)
        run = runs["T-1"]
        self.assertTrue(verdicts[0].passed, verdicts[0].first_failure())
        self.assertEqual(run.answer, WORKFLOW_ANSWER)
        self.assertEqual(run.meta["workflow_run_id"], "run-1")
        self.assertEqual(run.meta["node_count"], 5)
        self.assertEqual(run.meta["workflow_tool_nodes"], 1)
        self.assertEqual(run.meta["tool_evidence"], "positive")
        # 节点链同时落一个 plan 步（外部目标也能被判计划），再是 HTTP 遥测步
        self.assertEqual([s.type for s in run.steps],
                         ["route", "retrieval", "tool", "answer", "answer", "plan", "http"])
        self.assertEqual(run.meta["plan_source"], "workflow_nodes")
        sent = _Handler.workflow_bodies[-1]
        self.assertEqual(sent["inputs"]["q"], "退课截止到第几周？")
        self.assertEqual(sent["response_mode"], "streaming")
        self.assertEqual(sent["user"], "u_1001")

    def test_workflow_negative_evidence_is_unknown(self):
        """节点流里没看到的工具只能记「无法判定」：未执行分支不可见。"""
        agent = build_agent("http", self.base, "dify-workflow")
        _, _, verdicts = run_suite(
            self._suite({"trajectory": {"must_call": ["drop_course"]}}),
            Sandbox(), None, agent=agent)
        self.assertIsNone(verdicts[0].passed)
        self.assertIn("无法判定", " ".join(a.detail for a in verdicts[0].assertions))

    def test_reset_url_accepts_root_or_reset(self):
        """服务根与 /reset 两种写法都要推出正确的 reset/calls 地址。"""
        for prefix in ("http://127.0.0.1:8000", "http://127.0.0.1:8000/",
                       "http://127.0.0.1:8000/reset"):
            agent = build_agent("http", self.base, "dify", reset_url=prefix)
            self.assertEqual(agent.reset_target, "http://127.0.0.1:8000/reset")
            self.assertEqual(agent.calls_url, "http://127.0.0.1:8000/control/calls")

    def test_local_target_returns_none(self):
        self.assertIsNone(build_agent("local"))


if __name__ == "__main__":
    unittest.main()

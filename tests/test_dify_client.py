"""DifyClient 契约测试（不联网：注入假 transport）。"""
import json
import unittest
import urllib.error

from agentprobe.targets.dify.client import DifyClient


class FakeResponse:
    def __init__(self, lines):
        self._lines = [ln.encode() if isinstance(ln, str) else ln for ln in lines]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)


class FakeTransport:
    def __init__(self, json_result=None, lines=None, get_results=None):
        self.json_result = json_result or {}
        self.lines = lines or []
        self.get_results = get_results or {}
        self.posts = []
        self.gets = []

    def post_json(self, url, body, headers):
        self.posts.append((url, body, headers))
        return self.json_result

    def get_json(self, url, headers=None):
        self.gets.append(url)
        if url in self.get_results:
            value = self.get_results[url]
            if isinstance(value, Exception):
                raise value
            return value
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    def open_stream(self, url, body, headers):
        self.posts.append((url, body, headers))
        return FakeResponse(self.lines)

    def retry_stream(self, once):
        return once()


class DifyClientTest(unittest.TestCase):
    def test_chat_posts_service_api_shape(self):
        t = FakeTransport(json_result={"answer": "hi", "conversation_id": "c1"})
        c = DifyClient("http://d/v1", "app-key", transport=t)
        out = c.chat("u1", "hello", conversation_id="c0")
        url, body, headers = t.posts[0]
        self.assertEqual(url, "http://d/v1/chat-messages")
        self.assertEqual(body["query"], "hello")
        self.assertEqual(body["conversation_id"], "c0")
        self.assertEqual(headers["Authorization"], "Bearer app-key")
        self.assertEqual(out["answer"], "hi")

    def test_chat_stream_aggregates_and_strips_details(self):
        lines = [
            'data: {"event":"agent_message","answer":"<details>think</details>答","conversation_id":"c9"}\n',
            'data: {"event":"agent_message","answer":"案"}\n',
            'data: {"event":"message_end","metadata":{"usage":{"total_tokens":7}}}\n',
            "data: [DONE]\n",
        ]
        t = FakeTransport(lines=lines)
        out = DifyClient("http://d/v1", "k", transport=t).chat_stream("u", "q")
        self.assertEqual(out["answer"], "答案")
        self.assertEqual(out["conversation_id"], "c9")
        self.assertEqual(out["metadata"]["usage"]["total_tokens"], 7)

    def test_workflow_stream_maps_nodes_to_steps(self):
        events = [
            {"event": "workflow_started", "workflow_run_id": "r1",
             "data": {"workflow_id": "w1"}},
            {"event": "node_started", "data": {"node_id": "n1", "index": 1,
                                               "node_type": "knowledge-retrieval"}},
            {"event": "node_finished", "data": {"node_id": "n1", "index": 1,
                                                "node_type": "knowledge-retrieval",
                                                "status": "succeeded",
                                                "outputs": {"result": [
                                                    {"title": "a.md", "score": 0.9}]}}},
            {"event": "workflow_finished", "data": {"status": "succeeded",
                                                    "outputs": {"text": "ok"},
                                                    "total_tokens": 3}},
        ]
        lines = [f"data: {json.dumps(e)}\n" for e in events] + ["data: [DONE]\n"]
        t = FakeTransport(lines=lines)
        ws = DifyClient("http://d/v1", "k", transport=t).workflow("u", {"query": "q"})
        self.assertEqual(ws.run_id, "r1")
        self.assertEqual(ws.status, "succeeded")
        steps = ws.steps()
        self.assertEqual(steps[0].type, "retrieval")
        self.assertEqual(steps[0].output["hits"][0]["doc_id"], "a")
        self.assertEqual(ws.answer(), "ok")

    def test_check_reports_app_and_input_schema(self):
        t = FakeTransport(get_results={
            "http://d/v1/info": {"name": "校园助手", "mode": "workflow"},
            "http://d/v1/parameters?user=agentprobe": {
                "user_input_form": [{"variable": "query", "type": "text-input",
                                     "required": True, "max_length": 512}]},
        })
        res = DifyClient("http://d/v1", "k", transport=t).check()
        self.assertTrue(res["ok"])
        self.assertEqual(res["app"]["name"], "校园助手")
        self.assertEqual(res["input_schema"][0]["max_length"], 512)

    def test_check_reports_error_instead_of_raising(self):
        t = FakeTransport(get_results={
            "http://d/v1/info": urllib.error.URLError("connection refused")})
        res = DifyClient("http://d/v1", "k", transport=t).check()
        self.assertFalse(res["ok"])
        self.assertIn("connection refused", res["error"])


if __name__ == "__main__":
    unittest.main()

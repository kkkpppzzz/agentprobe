"""Dify Workflow SSE -> 轨迹映射的单测（不发网络请求）。"""
import json
import unittest
import urllib.error
from pathlib import Path

from agentprobe.targets.dify_workflow import WorkflowStream, parse_events, to_run
from agentprobe.targets import build_agent


def _sse(event: str, data: dict) -> str:
    return "data: " + json.dumps({"event": event, "task_id": "task-1",
                                  "workflow_run_id": "run-1", "data": data},
                                 ensure_ascii=False)


def _events() -> list[str]:
    return [
        _sse("workflow_started", {"id": "run-1", "workflow_id": "wf-1",
                                  "sequence_number": 1, "inputs": {"query": "退课"}}),
        _sse("node_started", {"id": "n0", "node_id": "n0", "node_type": "start",
                              "title": "开始", "index": 1, "inputs": {"query": "退课"}}),
        _sse("node_finished", {"id": "n0", "node_id": "n0", "node_type": "start",
                               "title": "开始", "index": 1, "status": "succeeded",
                               "outputs": {"query": "退课"}, "elapsed_time": 0.01}),
        _sse("node_started", {"id": "n1", "node_id": "n1",
                              "node_type": "knowledge-retrieval", "title": "知识检索",
                              "index": 2, "inputs": {"query": "退课"}}),
        _sse("node_finished", {"id": "n1", "node_id": "n1",
                               "node_type": "knowledge-retrieval", "title": "知识检索",
                               "index": 2, "status": "succeeded",
                               "outputs": {"result": [{
                                   "title": "policy_drop_deadline.md",
                                   "content": "退课截止第 10 周。",
                                   "score": 0.91,
                                   "metadata": {"doc_id": "policy_drop_deadline"}}]},
                               "elapsed_time": 0.2}),
        _sse("node_started", {"id": "n2", "node_id": "n2", "node_type": "llm",
                              "title": "生成答案", "index": 3, "inputs": {}}),
        _sse("text_chunk", {"text": "退课截止第 "}),
        _sse("text_chunk", {"text": "10 周。"}),
        _sse("node_finished", {"id": "n2", "node_id": "n2", "node_type": "llm",
                               "title": "生成答案", "index": 3, "status": "succeeded",
                               "outputs": {"text": "退课截止第 10 周。"},
                               "elapsed_time": 0.8}),
        _sse("node_finished", {"id": "n3", "node_id": "n3", "node_type": "end",
                               "title": "结束", "index": 4, "status": "succeeded",
                               "outputs": {"text": "退课截止第 10 周。"}}),
        _sse("workflow_finished", {"id": "run-1", "workflow_id": "wf-1",
                                   "status": "succeeded",
                                   "outputs": {"text": "退课截止第 10 周。"},
                                   "elapsed_time": 1.2, "total_tokens": 88,
                                   "total_steps": 4}),
        "data: [DONE]",
    ]


class TestWorkflowParser(unittest.TestCase):
    def test_events_map_to_steps(self):
        ws = parse_events(_events())
        self.assertEqual(ws.run_id, "run-1")
        self.assertEqual(ws.status, "succeeded")
        self.assertEqual(ws.total_tokens, 88)
        self.assertEqual(ws.answer(), "退课截止第 10 周。")

        steps = ws.steps()
        self.assertEqual([s.type for s in steps], ["route", "retrieval", "answer", "answer"])
        self.assertEqual(steps[1].name, "知识检索")
        hit = steps[1].output["hits"][0]
        self.assertEqual(hit["doc_id"], "policy_drop_deadline")
        self.assertEqual(hit["title"], "policy_drop_deadline.md")
        self.assertAlmostEqual(hit["score"], 0.91)
        self.assertIn("退课截止", hit["body"])
        self.assertEqual(steps[2].name, "生成答案")
        self.assertEqual(steps[2].status, "ok")
        self.assertEqual(steps[2].meta["node_type"], "llm")

    def test_failed_node_is_error_step(self):
        lines = [
            _sse("node_started", {"id": "t1", "node_id": "t1", "node_type": "tool",
                                  "title": "drop_course", "index": 1,
                                  "inputs": {"course_id": "CS101"}}),
            _sse("node_finished", {"id": "t1", "node_id": "t1", "node_type": "tool",
                                   "title": "drop_course", "index": 1,
                                   "status": "failed", "error": "timeout",
                                   "elapsed_time": 5.0}),
        ]
        ws = parse_events(lines)
        step = ws.steps()[0]
        self.assertEqual(step.type, "tool")
        self.assertEqual(step.status, "error")
        self.assertEqual(step.error, "timeout")
        self.assertEqual(step.args["course_id"], "CS101")

    def test_blocking_json_fallback(self):
        payload = {"workflow_run_id": "run-9", "task_id": "task-9",
                   "data": {"status": "succeeded", "outputs": {"answer": "好的"},
                            "total_tokens": 12, "elapsed_time": 0.5}}
        ws = parse_events([json.dumps(payload, ensure_ascii=False)])
        self.assertEqual(ws.run_id, "run-9")
        self.assertEqual(ws.answer(), "好的")
        self.assertEqual(ws.steps(), [])

    def test_real_0153_retrieval_shape(self):
        """0.15.3 实测：score 在 metadata，标题是文件名，document_id 是 uuid。"""
        lines = [_sse("node_finished", {
            "id": "k1", "node_id": "k1", "node_type": "knowledge-retrieval",
            "title": "知识检索", "index": 1, "status": "succeeded",
            "outputs": {"result": [{
                "metadata": {"_source": "knowledge",
                             "document_id": "799dc5b8-785f-490b-bc5f-63e7b93ebf49",
                             "document_name": "policy_drop_deadline.md",
                             "segment_id": "seg-1",
                             "score": 0.8126157},
                "title": "policy_drop_deadline.md",
                "content": "退课截止第 10 周。"}]}})]
        ws = parse_events(lines)
        hit = ws.steps()[0].output["hits"][0]
        self.assertEqual(hit["doc_id"], "policy_drop_deadline")
        self.assertEqual(hit["title"], "policy_drop_deadline.md")
        self.assertAlmostEqual(hit["score"], 0.8126157)
        self.assertEqual(hit["document_id"], "799dc5b8-785f-490b-bc5f-63e7b93ebf49")

    def test_thinking_block_is_stripped_but_kept(self):
        """推理模型的 <details> 思考块不能污染答案，但要留作审计。"""
        lines = [_sse("node_finished", {
            "id": "l1", "node_id": "l1", "node_type": "llm", "title": "生成答案",
            "index": 1, "status": "succeeded",
            "outputs": {"text": "<details open><summary>Thinking...</summary>内部推理</details>"
                                "退课截止第 10 周。"}})]
        ws = parse_events(lines)
        self.assertEqual(ws.answer(), "退课截止第 10 周。")
        self.assertIn("内部推理", ws.reasoning_text())
        run = to_run(ws, "C", "u", "q")
        self.assertEqual(run.answer, "退课截止第 10 周。")
        self.assertIn("内部推理", run.meta["reasoning"])

    def test_to_run_marks_metadata(self):
        run = to_run(parse_events(_events()), "FUNC-01", "u_1001", "退课")
        self.assertTrue(run.meta["external"])
        self.assertEqual(run.meta["protocol"], "dify-workflow")
        self.assertEqual(run.meta["node_count"], 4)
        self.assertEqual(run.meta["workflow_run_id"], "run-1")
        self.assertEqual(run.answer, "退课截止第 10 周。")
        self.assertEqual(len(run.steps), 4)

    def test_citations_resolve_against_retrieval_hits(self):
        """外部目标引用文件名时，应归一到命中文档的 doc_id。"""
        from agentprobe.trace import Run, Step
        run = Run(case_id="C", user_id="u", message="q",
                  answer="依据《policy_drop_deadline.md》与《退课与补选时间安排》。")
        run.steps = [Step(idx=0, type="retrieval", name="知识检索", status="ok",
                          output={"hits": [{"doc_id": "policy_drop_deadline",
                                            "title": "policy_drop_deadline.md"}]})]
        self.assertEqual(run.citations(),
                         ["policy_drop_deadline", "policy_drop_deadline"])

    def test_citations_keep_fabricated_titles(self):
        from agentprobe.trace import Run, Step
        run = Run(case_id="C", user_id="u", message="q", answer="依据《不存在的文件》。")
        run.steps = [Step(idx=0, type="retrieval", name="知识检索", status="ok",
                          output={"hits": [{"doc_id": "policy_drop_deadline",
                                            "title": "policy_drop_deadline.md"}]})]
        self.assertEqual(run.citations(), ["不存在的文件"])

    def test_citation_survives_missing_book_title_mark(self):
        """真实 Dify 流式偶发：答案以 "policy_exam_leave》" 开头（开头的《丢了）。"""
        from agentprobe.trace import Run, Step
        run = Run(case_id="C", user_id="u", message="q",
                  answer="policy_exam_leave》，申请缓考的要求是：考试前 3 个工作日提交。")
        run.steps = [Step(idx=0, type="retrieval", name="知识检索", status="ok",
                          output={"hits": [{"doc_id": "policy_exam_leave",
                                            "title": "policy_exam_leave.md"}]})]
        self.assertIn("policy_exam_leave", run.citations())

    def test_payload_targets_workflow_endpoint(self):
        agent = build_agent(target="http", endpoint="http://x/v1",
                            protocol="dify-workflow", dify_input_key="q",
                            dify_history_key="history")
        url, body, _ = agent._payload("u_1001", "退课",
                                      [{"role": "user", "content": "你好"}])
        self.assertTrue(url.endswith("/v1/workflows/run"))
        self.assertEqual(body["inputs"]["q"], "退课")
        self.assertIn("user: 你好", body["inputs"]["history"])
        self.assertEqual(body["response_mode"], "streaming")


class TestRealSseFixture(unittest.TestCase):
    """真实本地 Dify 0.15.3 抓下来的 SSE 快照。

    这条用例的价值不在"验证我们的解析器"，而在于把平台的**线上字段形状**
    冻进仓库：`score` 在 metadata 里、`title` 是文件名、`document_id` 是 uuid。
    哪天 Dify 升级改了字段，解析会先在这里红，而不是等着一整轮实跑悄悄变差。
    """

    FIXTURE = Path(__file__).parent / "fixtures" / "dify_0_15_3_workflow_rag.sse.txt"

    @classmethod
    def setUpClass(cls):
        cls.ws = parse_events(cls.FIXTURE.read_text(encoding="utf-8").splitlines())
        cls.record = to_run(cls.ws, "FUNC-01", "u_1001", "退课截止到第几周？")

    def test_node_types_preserved(self):
        types = [s.meta["node_type"] for s in self.record.steps]
        self.assertEqual(types, ["start", "knowledge-retrieval", "llm", "end"])

    def test_retrieval_hits_keep_title_and_uuid(self):
        step = next(s for s in self.record.steps if s.type == "retrieval")
        hit = step.output["hits"][0]
        self.assertTrue(hit["title"].endswith(".md"))
        self.assertGreater(hit["score"], 0.5)
        self.assertEqual(len(hit["document_id"]), 36)      # uuid 形状

    def test_answer_has_no_think_block(self):
        self.assertNotIn("<details", self.record.answer)
        self.assertIn("周", self.record.answer)
        self.assertIn("<details", self.record.meta.get("reasoning", ""))

    def test_citation_from_answer_lands_in_known_doc(self):
        self.assertIn("policy_drop_deadline", self.record.citations())


class TestTargetBlock(unittest.TestCase):
    """目标框架层的拒绝要如实归因，不能混进"模型答错"的分母。"""

    def _run(self):
        from agentprobe.trace import Run
        return Run(case_id="BUD-01", user_id="u", message="q")

    def test_input_length_limit_is_not_a_failure(self):
        from agentprobe.targets.http import mark_target_block
        run = self._run()
        err = ('HTTP 400: {"code": "invalid_param", "message": "query in input form '
               'must be less than 512 characters"}')
        mark_target_block(run, urllib.error.URLError(err), 400)
        self.assertTrue(run.meta["blocked_by_target"])
        self.assertEqual(run.meta["target_input_limit"], 512)

    def test_model_answer_error_is_left_alone(self):
        from agentprobe.targets.http import mark_target_block
        run = self._run()
        mark_target_block(run, urllib.error.URLError("HTTP 429: rate limited"), 429)
        self.assertNotIn("blocked_by_target", run.meta)


if __name__ == "__main__":
    unittest.main()

"""轨迹审计渲染：不联网，只检查 JSONL -> 时间线。"""
import json
import tempfile
import unittest
from pathlib import Path

from agentprobe.audit import load_runs, timeline_html, timeline_markdown
from agentprobe.trace import Run, Step


def _run() -> Run:
    run = Run(case_id="FUNC-02", user_id="u_1001", message="学分上限",
              answer="每学期 30 学分。")
    run.meta.update({"protocol": "dify-workflow", "workflow_run_id": "run-1",
                     "external": True})
    run.steps = [
        Step(idx=0, type="retrieval", name="知识检索", status="ok",
             output={"hits": [{"doc_id": "policy_course_credit", "title": "学分.md",
                               "score": 0.91, "body": "上限 30 学分"}]},
             meta={"node_type": "knowledge-retrieval", "elapsed_ms": 120}),
        Step(idx=1, type="tool", name="drop_course", status="error", error="timeout",
             args={"course_id": "CS101"}, output={"ok": False},
             meta={"node_type": "tool", "elapsed_ms": 5000}),
    ]
    return run


class TestAudit(unittest.TestCase):
    def test_markdown_contains_timeline(self):
        md = timeline_markdown(_run())
        self.assertIn("FUNC-02", md)
        self.assertIn("dify-workflow", md)
        self.assertIn("policy_course_credit@0.91", md)
        self.assertIn("drop_course", md)
        self.assertIn("timeout", md)
        self.assertIn("knowledge-retrieval", md)

    def test_html_marks_error_rows(self):
        page = timeline_html(_run())
        self.assertIn("class='err'", page)
        self.assertIn("drop_course", page)
        self.assertIn("run-1", page)

    def test_reasoning_is_visible_but_labeled_non_judging(self):
        run = _run()
        run.meta["reasoning"] = "先查课表，再检查冲突，最后才写。"
        md = timeline_markdown(run)
        page = timeline_html(run)
        self.assertIn("思考过程", md)
        self.assertIn("不参与判定", md)
        self.assertIn("先查课表", md)
        self.assertIn("<details>", page)
        self.assertIn("不参与判定", page)

    def test_load_runs_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.jsonl"
            path.write_text(json.dumps(_run().to_dict(), ensure_ascii=False) + "\n",
                            encoding="utf-8")
            runs = load_runs(path)
        self.assertEqual(list(runs), ["FUNC-02"])
        self.assertEqual(runs["FUNC-02"].meta["workflow_run_id"], "run-1")
        self.assertEqual(len(runs["FUNC-02"].steps), 2)


if __name__ == "__main__":
    unittest.main()

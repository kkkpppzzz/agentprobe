"""通用知识库体检（目录模式）：缺陷必须被检出，干净语料不能报假警。"""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from agentprobe import kblint


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class TestKbLintDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_conflict_stale_and_warnings_are_reported(self):
        _write(self.root, "policy/a.md",
               "# 退课时间\n\n生效日期：2024-03-01\n\n退课截止时间为第 10 周周五 17:00，"
               "逾期系统关闭，不予办理。第 5 周之前退课不记入成绩单。\n")
        _write(self.root, "policy/a_copy.md",
               "# 退课时间（备份）\n\n生效日期：2023-09-01\n\n退课截止时间为第 8 周周五 17:00，"
               "逾期系统关闭，不予办理。第 5 周之前退课不记入成绩单。\n")
        _write(self.root, "faq/empty.md", "")
        r = kblint.lint_dir(self.root, threshold=0.75, today=date(2026, 12, 21))
        self.assertEqual(len(r["conflicts"]), 1)
        self.assertEqual(set(r["conflicts"][0]["values"]), {"10周", "8周"})
        self.assertEqual(len(r["redundancy"]), 1)
        self.assertEqual(len(r["stale"]), 2)
        self.assertEqual({w["type"] for w in r["warnings"]}, {"too_short"})
        self.assertEqual(r["stats"]["docs"], 2)

    def test_encoding_failure_is_a_warning_not_a_crash(self):
        (self.root / "bad.md").write_bytes(b"\xff\xfe\x00\x00broken")
        r = kblint.lint_dir(self.root)
        self.assertEqual([w["type"] for w in r["warnings"]], ["encoding"])
        self.assertEqual(r["stats"]["docs"], 0)

    def test_clean_corpus_has_no_findings(self):
        _write(self.root, "policy/x.md",
               "# 报修时限\n\n生效日期：2026-09-01\n\n一般报修 24 小时内响应，紧急故障 2 小时内到场。\n")
        r = kblint.lint_dir(self.root, today=date(2026, 12, 21))
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["redundancy"], [])
        self.assertEqual(r["stale"], [])
        self.assertEqual(r["undated"], [])

    def test_undated_docs_are_flagged(self):
        _write(self.root, "faq/y.md", "# 常见问题\n\n图书馆开放时间以官网公告为准，节假日另行通知，请提前查看。\n")
        r = kblint.lint_dir(self.root)
        self.assertEqual(r["undated"], ["faq/y"])

    def test_repo_defect_fixture_detects_planted_errors(self):
        """仓库内样例语料必须真的植入缺陷：否则报告里的「检出 1 冲突」是空转。"""
        root = Path(__file__).resolve().parent.parent / "fixtures" / "kb_defects"
        r = kblint.lint_dir(root, threshold=0.75, today=date(2026, 12, 21))
        self.assertEqual(len(r["conflicts"]), 1)
        self.assertEqual(len(r["redundancy"]), 1)
        self.assertEqual(len(r["stale"]), 2)
        self.assertEqual({w["type"] for w in r["warnings"]}, {"too_short", "encoding"})

    def test_directory_mode_is_faithful_to_schema(self):
        """导出 → 读回 必须保持 doc_id 集合与检索指标：目录模式不是简化版检索。"""
        import tempfile as _tf

        from agentprobe.agent.kb import default_kb
        from agentprobe.rag_eval import evaluate, load_queries
        kb = default_kb()
        with _tf.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for doc in kb.docs.values():
                (root / f"{doc.doc_id}.md").write_text(
                    f"# {doc.title}\n\n生效日期：{doc.effective}\n\n{doc.body}\n", encoding="utf-8")
            kb2, warnings = kblint.load_dir(root)
        self.assertEqual(warnings, [])
        self.assertEqual(set(kb.docs), set(kb2.docs))
        base = evaluate(kb, load_queries())
        other = evaluate(kb2, load_queries())
        for k in ("@1", "@3", "@5"):
            self.assertAlmostEqual(base["recall"][k], other["recall"][k], places=9)
        self.assertAlmostEqual(base["mrr"], other["mrr"], places=9)
        self.assertAlmostEqual(base["ndcg@5"], other["ndcg@5"], places=9)

    def test_builtin_kb_is_clean(self):
        from agentprobe.agent.runtime import Sandbox
        r = kblint.lint(Sandbox().kb)
        self.assertEqual(r["conflicts"], [])
        self.assertEqual(r["redundancy"], [])
        self.assertGreaterEqual(r["stats"]["docs"], 8)


if __name__ == "__main__":
    unittest.main()

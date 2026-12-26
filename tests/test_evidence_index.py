"""证据索引：不变量必须与产物一致；产物缺失时跳过而不是误报。"""
import unittest
from pathlib import Path

from scripts import evidence_index

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = [
    ROOT / "experiments" / "report" / "main_dify_v3_repeats.json",
    ROOT / "experiments" / "report" / "coverage_matrix.md",
]


class TestEvidenceIndex(unittest.TestCase):
    def setUp(self):
        if not all(p.exists() for p in REQUIRED):
            raise unittest.SkipTest("实验产物不完整（干净检出），跳过证据索引校验")

    def build(self):
        return evidence_index.build()

    def test_invariants_hold(self):
        lines, failures, values = self.build()
        self.assertEqual(failures, [])
        self.assertIn("智能体理解与测试深度", "\n".join(lines))

    def test_every_section_has_rows(self):
        lines, _, values = self.build()
        self.assertGreaterEqual(len(values), 10)
        for dim in ("智能体理解与测试深度", "AI 能力应用水平", "创新性", "完整性",
                    "实用性与商业价值", "社会价值"):
            self.assertIn(f"## {dim}", "\n".join(lines))

    def test_markdown_is_generated_deterministically(self):
        a, _, _ = self.build()
        b, _, _ = self.build()
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()

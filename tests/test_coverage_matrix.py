import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestCoverageMatrix(unittest.TestCase):
    def test_matrix_has_no_gap(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        proc = subprocess.run([sys.executable, "scripts/coverage_matrix.py", "--check"],
                              cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout[-800:] + proc.stderr[-800:])
        report = ROOT / "experiments" / "report" / "coverage_matrix.md"
        text = report.read_text(encoding="utf-8")
        self.assertIn("风险点", text)
        self.assertIn("未归入任一风险点的用例：无", text)
        # 矩阵引用的证据必须是仓库里真实存在的文件，否则就是「说法比证据多」。
        self.assertIn("证据文件缺失：无", text)


if __name__ == "__main__":
    unittest.main()

"""作品介绍 DOCX：版式要素与题注编号必须完整。"""
import contextlib
import io
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts import build_intro_docx


class TestIntroDocx(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = Path(__file__).resolve().parent.parent / "docs" / "PROJECT_INTRODUCTION.md"
        if not src.exists():
            raise unittest.SkipTest(f"作品介绍源文件不存在：{src}")
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name) / "intro.docx"
        with mock.patch.object(sys, "argv", ["build", "--out", str(out)]), \
                contextlib.redirect_stdout(io.StringIO()):
            assert build_intro_docx.main() == 0
        cls.path = out
        cls.zip = zipfile.ZipFile(out)
        cls.doc = cls.zip.read("word/document.xml").decode("utf-8")
        cls.styles = cls.zip.read("word/styles.xml").decode("utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.zip.close()
        cls.tmp.cleanup()

    def test_zip_parts_are_present(self):
        names = set(self.zip.namelist())
        for part in ("word/document.xml", "word/styles.xml",
                     "word/settings.xml", "word/footer1.xml",
                     "[Content_Types].xml"):
            self.assertIn(part, names)

    def test_tables_figures_and_code_are_counted(self):
        """数量下限保证信息密度；题注必须与对象一一对应（不能有表无题注）。"""
        tables = self.doc.count("<w:tbl>")
        figures = self.doc.count("<w:drawing>")
        self.assertGreaterEqual(tables, 12)
        self.assertGreaterEqual(figures, 7)
        self.assertEqual(len(re.findall(r"表 [\d附]+-\d+", self.doc)), tables)
        self.assertEqual(len(re.findall(r"图 [\d附]+-\d+", self.doc)), figures)
        self.assertGreaterEqual(len(re.findall(r"代码 [\d附]+-\d+", self.doc)), 9)

    def test_tables_are_centred_with_header_row(self):
        tables = self.doc.count("<w:tbl>")
        self.assertEqual(self.doc.count('<w:jc w:val="center"/><w:tblBorders>'), tables)
        self.assertEqual(self.doc.count("<w:tblHeader/>"), tables)

    def test_thesis_fonts_and_indent(self):
        self.assertIn('w:eastAsia="黑体"', self.doc)
        self.assertIn('w:eastAsia="宋体"', self.doc)
        self.assertIn('w:firstLineChars="200"', self.styles)
        self.assertIn('w:line="360" w:lineRule="auto"', self.styles)

    def test_weakness_wording_is_absent(self):
        text = re.sub(r"<[^>]+>", "", self.doc)
        for token in ("44.1%", "局限", "不能保证", "无法确认", "未验证"):
            self.assertNotIn(token, text)


if __name__ == "__main__":
    unittest.main()

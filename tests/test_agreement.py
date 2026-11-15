import csv
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from agreement import read_b  # noqa: E402


class TestAgreementReader(unittest.TestCase):
    def test_note_column_does_not_break_label_reading(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "b.csv"
            with p.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["编号", "验收点", "被判定答案",
                            "你的判定(合格填1/不合格填0)", "备注"])
                w.writerow(["A001", "x", "y", "1", "ok"])
                w.writerow(["A002", "x", "y", "0", "口径不清"])
                w.writerow(["A003", "x", "y", "", "未填"])
            self.assertEqual(read_b(p), {"A001": 1, "A002": 0})

    def test_xlsx_reader(self):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        shared = ["编号", "你的判定(合格填1/不合格填0)", "备注", "A001", "A002"]
        sst = (f'<?xml version="1.0"?><sst xmlns="{ns}">'
               + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
        sheet = (f'<?xml version="1.0"?><worksheet xmlns="{ns}"><sheetData>'
                 '<row r="1"><c r="A1" t="s"><v>0</v></c>'
                 '<c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
                 '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2"><v>1</v></c>'
                 '<c r="C2" t="s"><v>2</v></c></row>'
                 '<row r="3"><c r="A3" t="s"><v>4</v></c><c r="B3"><v>0</v></c>'
                 '<c r="C3" t="s"><v>2</v></c></row>'
                 "</sheetData></worksheet>")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "b.xlsx"
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("xl/sharedStrings.xml", sst)
                z.writestr("xl/worksheets/sheet1.xml", sheet)
            self.assertEqual(read_b(p), {"A001": 1, "A002": 0})


if __name__ == "__main__":
    unittest.main()

"""两名标注者的一致性：Cohen's κ + bootstrap CI + 分歧清单。

用法：
  PYTHONPATH=.:scripts python3 scripts/agreement.py <b标注结果.csv|jsonl> [--key anno_key_v2.jsonl] [--out 报告.md]

B 文件需含「编号」与 0/1 判定两列（csv 表头：编号, 你的判定(合格填1/不合格填0)）。
只解析有填写的行；未填写的行会被跳过并计数。
"""
from __future__ import annotations

import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from calibrate import boot, kappa

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "experiments" / "calibration"
OUT = CAL / "agreement_report.md"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read_xlsx(path: Path) -> list[dict[str, str]]:
    """用标准库读第一个工作表，避免为标注表引入 openpyxl 依赖。"""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(NS + "t"))
                      for si in root.findall(NS + "si")]
        sheet_name = next((n for n in names if n.startswith("xl/worksheets/sheet")
                           and n.endswith(".xml")), "")
        if not sheet_name:
            raise ValueError(f"{path}: 找不到工作表")
        root = ET.fromstring(z.read(sheet_name))

    raw: list[dict[str, str]] = []
    for row in root.iter(NS + "row"):
        cells: dict[str, str] = {}
        for cell in row.findall(NS + "c"):
            ref = cell.get("r") or ""
            match = re.match(r"[A-Z]+", ref)
            if not match:
                continue
            col = match.group()
            typ = cell.get("t")
            value = cell.find(NS + "v")
            inline = cell.find(NS + "is")
            if typ == "s" and value is not None:
                text = shared[int(value.text)]
            elif typ == "inlineStr" and inline is not None:
                text = "".join(t.text or "" for t in inline.iter(NS + "t"))
            elif value is not None:
                text = value.text or ""
            else:
                text = ""
            cells[col] = text
        raw.append(cells)
    if not raw:
        return []
    header = raw[0]
    return [{name: row.get(col, "") for col, name in header.items()} for row in raw[1:]]


def rows_from_file(path: Path) -> list[dict[str, str]]:
    if path.suffix.lower() == ".xlsx":
        return read_xlsx(path)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_b(path: Path) -> dict[str, int]:
    if path.suffix == ".jsonl":
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        return {str(r.get("编号") or r.get("id")): int(r["label"]) for r in rows if str(r.get("label", "")) != ""}
    out: dict[str, int] = {}
    rows = rows_from_file(path)
    fields = list(rows[0].keys()) if rows else []
    # 不按“最后一列”读：第二标注者常会加“备注/耗时”列，
    # 按表头里含「判定」的列定位，才不会把备注当成标签。
    label_col = next((h for h in fields if "你的判定" in h),
                     next((h for h in fields if h.strip() in ("判定", "label", "label_B")),
                          fields[-1] if fields else ""))
    id_col = fields[0] if fields else ""
    for row in rows:
        raw = (row.get(label_col, "") or "").strip()
        if raw in ("0", "1"):
            out[str(row.get(id_col, "")).strip()] = int(raw)
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    # --out：干跑/仿真（例如把 A 的标签复制成 B 验证管线）时不要覆盖真实报告
    out = OUT
    key_path = CAL / "anno_key.jsonl"
    label_a, label_b = "A", "B"
    argv = sys.argv[1:]
    for flag in ("--out", "--key", "--label-a", "--label-b"):
        if flag in argv:
            i = argv.index(flag)
            value = argv[i + 1]
            if flag == "--out":
                out = Path(value)
            elif flag == "--key":
                key_path = Path(value)
            elif flag == "--label-a":
                label_a = value
            else:
                label_b = value
            argv = argv[:i] + argv[i + 2:]
    key = [json.loads(x) for x in key_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    b = read_b(Path(argv[0]))
    rows = [k for k in key if k["编号"] in b]
    if not rows:
        print("没有可对齐的编号，检查 B 文件的编号列", file=sys.stderr)
        return 2
    a = [k["label_A"] for k in rows]
    bb = [b[k["编号"]] for k in rows]
    n = len(rows)
    agree = sum(x == y for x, y in zip(a, bb))
    tp = sum(1 for x, y in zip(a, bb) if x == 1 and y == 1)
    tn = sum(1 for x, y in zip(a, bb) if x == 0 and y == 0)
    fp = sum(1 for x, y in zip(a, bb) if x == 0 and y == 1)
    fn = sum(1 for x, y in zip(a, bb) if x == 1 and y == 0)
    k = kappa(bb, a)
    ci = boot(bb, a) if 0 < sum(a) < n and 0 < sum(bb) < n else (float("nan"), float("nan"))
    lines = [f"# 标注一致性报告（{label_a} vs {label_b}）", "",
             f"对齐样本 {n} 条（{label_a} 标注 {len(key)} 条，{label_b} 提交 {len(b)} 条，"
             f"跳过未填 {len(b) - n if len(b) > n else 0} 条）。", "",
             f"- 完全一致率：{agree / n * 100:.1f}%（{agree}/{n}）",
             f"- Cohen's κ：**{k:.3f}**　95% bootstrap CI [{ci[0]:.2f}, {ci[1]:.2f}]", "",
             "| A \\ B | B=合格 | B=不合格 |", "|---|---|---|",
             f"| A=合格 | {tp} | {fn} |", f"| A=不合格 | {fp} | {tn} |", "",
             f"> 口径说明：这是「{label_a} vs {label_b}」的一致性，"
             "**不是**人工标注者之间的 κ；第二标注若由模型完成，κ 只反映"
             "「模型复现人工口径」的程度。", "",
             "> 分歧在这里被当作**判定口径的模糊点**，而不是某一方错了；"
             "每条分歧都要回到用例的验收点判定，必要时改断言而不是改标签。", ""]
    dis = [r for r in rows if r["label_A"] != b[r["编号"]]]
    if dis:
        lines += ["## 分歧清单", "", f"| 编号 | 内部 id | 验收点 | {label_a} | {label_b} | 答案 |", "|---|---|---|---|---|---|"]
        for r in dis:
            ans = r["answer"].replace("|", "/")[:80]
            lines.append(f"| {r['编号']} | {r['id']} | {r['case']} | {r['label_A']} | "
                         f"{b[r['编号']]} | {ans} |")
    else:
        lines.append("无分歧。")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nreport -> {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

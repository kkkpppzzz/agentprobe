"""Build the thesis-formatted DOCX for docs/PROJECT_INTRODUCTION.md.

Usage:
    python3 scripts/build_intro_docx.py
    python3 scripts/build_intro_docx.py --src docs/PROJECT_INTRODUCTION.md \
        --out docs/AgentProbe_作品介绍.docx
"""

from __future__ import annotations

import argparse
import re
import struct
import zipfile
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"

BODY_EA = "宋体"
HEAD_EA = "黑体"
LATIN = "Times New Roman"
MONO = "Consolas"

EMU_PER_CM = 360000
TEXT_WIDTH_CM = 15.5


def esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a png: {path}")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def run(text: str, *, ea: str = BODY_EA, size: int = 24, bold: bool = False,
        mono: bool = False, color: str | None = None) -> str:
    props = [f'<w:rFonts w:hint="eastAsia" w:ascii="{MONO if mono else LATIN}" '
             f'w:hAnsi="{MONO if mono else LATIN}" w:eastAsia="{ea}"/>']
    if bold:
        props.append("<w:b/><w:bCs/>")
    if color:
        props.append(f'<w:color w:val="{color}"/>')
    props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    return f'<w:r><w:rPr>{"".join(props)}</w:rPr><w:t xml:space="preserve">{esc(text)}</w:t></w:r>'


def inline(text: str, *, ea: str = BODY_EA, size: int = 24, bold: bool = False) -> str:
    out: list[str] = []
    pattern = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")
    pos = 0
    for match in pattern.finditer(text):
        if match.start() > pos:
            out.append(run(text[pos:match.start()], ea=ea, size=size, bold=bold))
        token = match.group(0)
        if token.startswith("**"):
            out.append(run(token[2:-2], ea=ea, size=size, bold=True))
        else:
            out.append(run(token[1:-1], ea=ea, size=size, bold=bold, mono=True))
        pos = match.end()
    if pos < len(text):
        out.append(run(text[pos:], ea=ea, size=size, bold=bold))
    return "".join(out)


def para(content: str, style: str, *, align: str | None = None,
         extra_ppr: str = "") -> str:
    ppr = [f'<w:pStyle w:val="{style}"/>', extra_ppr]
    if align:
        ppr.append(f'<w:jc w:val="{align}"/>')
    return f"<w:p><w:pPr>{''.join(ppr)}</w:pPr>{content}</w:p>"


def page_break() -> str:
    return '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


def caption_para(text: str) -> str:
    return para(inline(text, size=21), "Caption", align="center",
                extra_ppr="<w:keepNext/>")


def table_xml(rows: list[list[str]], widths: list[int]) -> str:
    total = sum(widths)
    grid = "".join(f'<w:gridCol w:w="{int(8300 * w / total)}"/>' for w in widths)
    borders = (
        '<w:tblBorders>'
        '<w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
        '<w:left w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
        '<w:right w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:insideH w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '<w:insideV w:val="none" w:sz="0" w:space="0" w:color="auto"/>'
        '</w:tblBorders>'
    )
    tbl_pr = (
        '<w:tblPr>'
        '<w:tblW w:w="5000" w:type="pct"/>'
        '<w:jc w:val="center"/>'
        + borders +
        '<w:tblLayout w:type="autofit"/>'
        '<w:tblCellMar>'
        '<w:top w:w="40" w:type="dxa"/><w:left w:w="90" w:type="dxa"/>'
        '<w:bottom w:w="40" w:type="dxa"/><w:right w:w="90" w:type="dxa"/>'
        '</w:tblCellMar>'
        '<w:tblLook w:val="04A0" w:firstRow="1" w:lastRow="0" w:firstColumn="0" '
        'w:lastColumn="0" w:noHBand="0" w:noVBand="1"/>'
        '</w:tblPr>'
    )
    body: list[str] = ['<w:tbl>', tbl_pr, '<w:tblGrid>', grid, '</w:tblGrid>']
    for row_idx, row in enumerate(rows):
        header = row_idx == 0
        tr_pr = "<w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if header else "") + "</w:trPr>"
        cells: list[str] = []
        for col_idx, cell in enumerate(row):
            width = int(8300 * widths[col_idx] / total)
            tc_borders = (
                '<w:tcBorders><w:bottom w:val="single" w:sz="6" w:space="0" '
                'w:color="000000"/></w:tcBorders>' if header else ""
            )
            content = inline(cell, size=21, bold=header)
            p = ('<w:p><w:pPr><w:pStyle w:val="TableText"/>'
                 '<w:spacing w:before="20" w:after="20" w:line="240" w:lineRule="auto"/>'
                 '<w:jc w:val="center"/></w:pPr>' + (content or run("")) + "</w:p>")
            cells.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{tc_borders}'
                '<w:vAlign w:val="center"/></w:tcPr>' + p + "</w:tc>"
            )
        body.append(f"<w:tr>{tr_pr}{''.join(cells)}</w:tr>")
    body.append("</w:tbl>")
    return "".join(body)


def image_xml(rel_id: str, img_id: int, width_cm: float, height_cm: float) -> str:
    cx = int(width_cm * EMU_PER_CM)
    cy = int(height_cm * EMU_PER_CM)
    return (
        '<w:p><w:pPr><w:pStyle w:val="Figure"/><w:keepNext/></w:pPr><w:r><w:drawing>'
        f'<wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        f'<wp:docPr id="{img_id}" name="Picture {img_id}"/>'
        f'<wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="{A_NS}" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        f'<a:graphic xmlns:a="{A_NS}"><a:graphicData uri="{PIC_NS}">'
        f'<pic:pic xmlns:pic="{PIC_NS}">'
        f'<pic:nvPicPr><pic:cNvPr id="{img_id}" name="image{img_id}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
    )


def code_xml(lines: list[str]) -> str:
    body = "<w:br/>".join(run(line or " ", ea=BODY_EA, size=18, mono=True) for line in lines)
    return (
        '<w:p><w:pPr><w:pStyle w:val="Code"/>'
        '<w:pBdr>'
        '<w:top w:val="single" w:sz="4" w:space="4" w:color="C9D2DA"/>'
        '<w:left w:val="single" w:sz="4" w:space="4" w:color="C9D2DA"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="4" w:color="C9D2DA"/>'
        '<w:right w:val="single" w:sz="4" w:space="4" w:color="C9D2DA"/>'
        '</w:pBdr>'
        '<w:shd w:val="clear" w:color="auto" w:fill="F4F6F8"/>'
        '</w:pPr>' + body + "</w:p>"
    )


def build_styles() -> str:
    def heading(style_id: str, name: str, size: int, align: str, before: int,
                after: int, outline: int, page_break: bool = False) -> str:
        return (
            f'<w:style w:type="paragraph" w:styleId="{style_id}">'
            f'<w:name w:val="{name}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
            '<w:qFormat/>'
            '<w:pPr><w:keepNext/><w:keepLines/>'
            f'{"<w:pageBreakBefore/>" if page_break else ""}'
            f'<w:spacing w:before="{before}" w:after="{after}" w:line="360" w:lineRule="auto"/>'
            f'<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="{align}"/>'
            f'<w:outlineLvl w:val="{outline}"/></w:pPr>'
            '<w:rPr>'
            f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{HEAD_EA}"/>'
            '<w:b/><w:bCs/>'
            f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
            '</w:rPr></w:style>'
        )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        f'<w:rFonts w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}" w:cs="{LATIN}"/>'
        '<w:sz w:val="24"/><w:szCs w:val="24"/>'
        '<w:lang w:val="en-US" w:eastAsia="zh-CN"/>'
        '</w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:line="360" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
        '</w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/><w:qFormat/>'
        '<w:pPr><w:widowControl/><w:spacing w:before="0" w:after="0" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:firstLine="480" w:firstLineChars="200"/><w:jc w:val="both"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}"/>'
        '<w:sz w:val="24"/><w:szCs w:val="24"/>'
        '</w:rPr></w:style>'
        + heading("Heading1", "heading 1", 32, "center", 240, 240, 0, True)
        + heading("Heading2", "heading 2", 28, "left", 240, 120, 1)
        + heading("Heading3", "heading 3", 24, "left", 180, 90, 2)
        + heading("Heading4", "heading 4", 24, "left", 120, 60, 3)
        + '<w:style w:type="paragraph" w:styleId="Title">'
        '<w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
        '<w:pPr><w:spacing w:before="600" w:after="240" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{HEAD_EA}"/>'
        '<w:b/><w:bCs/><w:sz w:val="52"/><w:szCs w:val="52"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Subtitle">'
        '<w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
        '<w:pPr><w:spacing w:before="0" w:after="240" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{HEAD_EA}"/>'
        '<w:sz w:val="36"/><w:szCs w:val="36"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="CoverMeta">'
        '<w:name w:val="Cover Meta"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="60" w:after="60" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}"/>'
        '<w:sz w:val="28"/><w:szCs w:val="28"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption">'
        '<w:name w:val="caption"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
        '<w:pPr><w:spacing w:before="120" w:after="60" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}"/>'
        '<w:b/><w:bCs/><w:sz w:val="21"/><w:szCs w:val="21"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="TableText">'
        '<w:name w:val="Table Text"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="20" w:after="20" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}"/>'
        '<w:sz w:val="21"/><w:szCs w:val="21"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Code">'
        '<w:name w:val="Code"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:keepLines/>'
        '<w:spacing w:before="120" w:after="180" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:left="240" w:right="120" w:firstLine="0" w:firstLineChars="0"/>'
        '<w:jc w:val="left"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{MONO}" w:hAnsi="{MONO}" w:eastAsia="{BODY_EA}"/>'
        '<w:sz w:val="18"/><w:szCs w:val="18"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Figure">'
        '<w:name w:val="Figure"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:keepNext/>'
        '<w:spacing w:before="180" w:after="60" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/></w:pPr>'
        '</w:style>'
        '<w:style w:type="paragraph" w:styleId="Quote">'
        '<w:name w:val="Quote"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="60" w:after="60" w:line="300" w:lineRule="auto"/>'
        '<w:ind w:left="420" w:right="420" w:firstLine="0" w:firstLineChars="0"/>'
        '<w:jc w:val="both"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{BODY_EA}"/>'
        '<w:sz w:val="21"/><w:szCs w:val="21"/>'
        '</w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="ListItem">'
        '<w:name w:val="List Item"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="0" w:after="0" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:left="480" w:hanging="240" w:firstLine="0" w:firstLineChars="0"/>'
        '<w:jc w:val="both"/></w:pPr>'
        '</w:style>'
        '<w:style w:type="paragraph" w:styleId="TOCHeading">'
        '<w:name w:val="TOC Heading"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
        '<w:pPr><w:spacing w:before="240" w:after="240" w:line="360" w:lineRule="auto"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/><w:jc w:val="center"/>'
        '<w:outlineLvl w:val="9"/></w:pPr>'
        '<w:rPr>'
        f'<w:rFonts w:hint="eastAsia" w:ascii="{LATIN}" w:hAnsi="{LATIN}" w:eastAsia="{HEAD_EA}"/>'
        '<w:b/><w:bCs/><w:sz w:val="32"/><w:szCs w:val="32"/>'
        '</w:rPr></w:style>'
        '</w:styles>'
    )


def build_settings() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:settings xmlns:w="{W_NS}">'
        '<w:zoom w:percent="100"/><w:defaultTabStop w:val="420"/>'
        '<w:compat><w:compatSetting w:name="compatibilityMode" '
        'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat>'
        '<w:updateFields w:val="true"/>'
        '</w:settings>'
    )


def footer_xml(with_page: bool) -> str:
    if not with_page:
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:ftr xmlns:w="{W_NS}"><w:p/></w:ftr>')
    field = (
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        + run("1", size=18) +
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:ftr xmlns:w="{W_NS}"><w:p><w:pPr><w:jc w:val="center"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/></w:pPr>'
        + field + '</w:p></w:ftr>'
    )


def split_row(line: str) -> list[str]:
    cells = line.strip().strip("|").split("|")
    return [c.strip().replace("\\|", "|") for c in cells]


def display_width(text: str) -> int:
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def parse(md: str):
    lines = md.splitlines()
    blocks: list[dict] = []
    i = 0
    pending_caption: str | None = None
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            inner = stripped[4:-3].strip()
            if inner.startswith("caption:"):
                pending_caption = inner[len("caption:"):].strip()
            i += 1
            continue
        if stripped == "---":
            i += 1
            continue
        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            i += 1
            code: list[str] = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i].rstrip("\n"))
                i += 1
            i += 1
            blocks.append({"type": "code", "lang": lang, "lines": code,
                           "caption": pending_caption})
            pending_caption = None
            continue
        if stripped.startswith("|"):
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                raw = lines[i].strip()
                if re.fullmatch(r"\|[\s:\-|]+\|", raw):
                    i += 1
                    continue
                rows.append(split_row(raw))
                i += 1
            blocks.append({"type": "table", "rows": rows, "caption": pending_caption})
            pending_caption = None
            continue
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            text = stripped[level:].strip()
            blocks.append({"type": "heading", "level": level, "text": text})
            pending_caption = None
            i += 1
            continue
        if stripped.startswith(">"):
            quote: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            blocks.append({"type": "quote", "lines": quote})
            pending_caption = None
            continue
        image = re.fullmatch(r"!\[(.*?)\]\((.*?)\)", stripped)
        if image:
            blocks.append({"type": "image", "alt": image.group(1), "path": image.group(2),
                           "caption": pending_caption})
            pending_caption = None
            i += 1
            continue
        ordered = re.match(r"^(\d+)\.\s+(.*)$", stripped)
        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        if ordered or bullet:
            items: list[dict] = []
            while i < len(lines):
                cur = lines[i].strip()
                m_ord = re.match(r"^(\d+)\.\s+(.*)$", cur)
                m_bul = re.match(r"^[-*]\s+(.*)$", cur)
                if not cur:
                    break
                if m_ord:
                    items.append({"marker": f"{m_ord.group(1)}. ", "text": m_ord.group(2)})
                elif m_bul:
                    items.append({"marker": "•", "text": m_bul.group(1)})
                else:
                    break
                i += 1
            blocks.append({"type": "list", "items": items})
            pending_caption = None
            continue
        para_lines = [stripped]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if (not nxt or nxt.startswith("#") or nxt.startswith("|") or
                    nxt.startswith("```") or nxt.startswith(">") or
                    nxt.startswith("<!--") or nxt == "---" or
                    re.match(r"^(\d+)\.\s+", nxt) or re.match(r"^[-*]\s+", nxt) or
                    re.fullmatch(r"!\[(.*?)\]\((.*?)\)", nxt)):
                break
            para_lines.append(nxt)
            i += 1
        text = para_lines[0]
        for extra in para_lines[1:]:
            joiner = "" if (text and text[-1] in "。，；：、）】：" or
                            (text and ord(text[-1]) > 0x2E80)) else " "
            text += joiner + extra
        blocks.append({"type": "paragraph", "text": text})
        pending_caption = None
    return blocks


MERMAID_IMAGES = [
    ("角色越狱检测", "docs/diagrams/dify_workflow.png"),
    ("suites/*.yaml", "docs/diagrams/platform_architecture.png"),
    ("测试设计", "docs/diagrams/test_plan.png"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="docs/PROJECT_INTRODUCTION.md")
    ap.add_argument("--out", default="docs/AgentProbe_作品介绍.docx")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    src = (root / args.src).resolve()
    out = (root / args.out).resolve()
    md = src.read_text(encoding="utf-8")
    blocks = parse(md)

    body: list[str] = []
    media: dict[str, bytes] = {}
    rels: list[tuple[str, str, str]] = []
    img_counter = 0

    def add_image(path: Path, caption: str) -> str:
        nonlocal img_counter
        img_counter += 1
        media_name = f"image{img_counter}.png"
        media[media_name] = path.read_bytes()
        rel_id = f"rIdImg{img_counter}"
        rels.append((rel_id, "image", f"media/{media_name}"))
        px_w, px_h = png_size(path)
        width_cm = min(TEXT_WIDTH_CM, px_w / 96 * 2.54)
        height_cm = width_cm * px_h / px_w
        if height_cm > 19.0:
            height_cm = 19.0
            width_cm = height_cm * px_w / px_h
        xml = image_xml(rel_id, img_counter, width_cm, height_cm)
        xml += caption_para(caption)
        return xml

    # cover
    title_text = "AgentProbe"
    subtitle = "面向 LLM 智能体的可判定、可度量、可定位测试平台"
    meta_lines: list[str] = []
    header_quote = next((b for b in blocks if b["type"] == "quote"), None)
    if header_quote:
        for line in header_quote["lines"]:
            if line.startswith(("赛道", "文档日期")):
                meta_lines.append(line)
    for _ in range(4):
        body.append(para("", "Normal", extra_ppr='<w:ind w:firstLine="0" w:firstLineChars="0"/>'))
    body.append(para(run(title_text, ea=HEAD_EA, size=52, bold=True), "Title"))
    body.append(para(run("作品介绍文档", ea=HEAD_EA, size=36, bold=True), "Subtitle"))
    body.append(para(run(subtitle, ea=HEAD_EA, size=28), "CoverMeta"))
    body.append(para("", "Normal"))
    for line in meta_lines:
        body.append(para(run(line, ea=BODY_EA, size=28), "CoverMeta"))
    body.append(page_break())

    # toc
    body.append(para(run("目　录", ea=HEAD_EA, size=32, bold=True), "TOCHeading"))
    body.append(
        '<w:p><w:pPr><w:pStyle w:val="Normal"/>'
        '<w:ind w:firstLine="0" w:firstLineChars="0"/></w:pPr>'
        '<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        + run("目录", ea=BODY_EA, size=21) +
        '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    )

    chapter = 0
    chapter_label = "0"
    table_no = figure_no = code_no = 0
    total_tables = total_figures = total_code = 0
    started = False
    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            level = block["level"]
            text = block["text"]
            if level == 1:
                continue
            if level == 2:
                m = re.match(r"^(\d+)\.", text)
                if m:
                    chapter = int(m.group(1))
                    chapter_label = str(chapter)
                else:
                    chapter_label = "附"
                table_no = figure_no = code_no = 0
                body.append(para(inline(text, ea=HEAD_EA, size=32, bold=True), "Heading1"))
                continue
            style = "Heading2" if level == 3 else ("Heading3" if level == 4 else "Heading4")
            size = 28 if level == 3 else 24
            body.append(para(inline(text, ea=HEAD_EA, size=size, bold=True), style))
            continue
        if kind == "paragraph":
            body.append(para(inline(block["text"]), "Normal"))
            continue
        if kind == "quote":
            if block is header_quote:
                continue
            for line in block["lines"]:
                body.append(para(inline(line, size=21), "Quote"))
            continue
        if kind == "list":
            for item in block["items"]:
                body.append(para(run(item["marker"] + " ", size=24) +
                                 inline(item["text"]), "ListItem"))
            continue
        if kind == "table":
            rows = block["rows"]
            if not rows:
                continue
            cols = max(len(r) for r in rows)
            rows = [r + [""] * (cols - len(r)) for r in rows]
            widths = []
            for c in range(cols):
                widths.append(max(8, max(display_width(r[c]) for r in rows)))
            table_no += 1
            total_tables += 1
            title = block["caption"] or ""
            label = f"表 {chapter_label}-{table_no}"
            caption_text = f"{label}　{title}" if title else label
            body.append(caption_para(caption_text))
            body.append(table_xml(rows, widths))
            body.append(para("", "Normal", extra_ppr='<w:ind w:firstLine="0" w:firstLineChars="0"/>'))
            continue
        if kind == "image":
            figure_no += 1
            total_figures += 1
            label = f"图 {chapter_label}-{figure_no}"
            title = block["caption"] or block["alt"]
            path = (src.parent / block["path"]).resolve()
            body.append(add_image(path, f"{label}　{title}"))
            continue
        if kind == "code":
            lang = block["lang"].lower()
            if lang == "mermaid":
                joined = "\n".join(block["lines"])
                target = next((p for key, p in MERMAID_IMAGES if key in joined), None)
                if target and (root / target).exists():
                    figure_no += 1
                    total_figures += 1
                    label = f"图 {chapter_label}-{figure_no}"
                    title = block["caption"] or "流程图"
                    body.append(add_image(root / target, f"{label}　{title}"))
                    continue
            code_no += 1
            total_code += 1
            label = f"代码 {chapter_label}-{code_no}"
            title = block["caption"] or ""
            body.append(caption_para(f"{label}　{title}" if title else label))
            body.append(code_xml(block["lines"]))
            continue

    sect = (
        '<w:sectPr>'
        '<w:footerReference w:type="default" r:id="rIdFooter"/>'
        '<w:footerReference w:type="first" r:id="rIdFooterFirst"/>'
        '<w:type w:val="nextPage"/>'
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1418" w:right="1418" w:bottom="1418" w:left="1701" '
        'w:header="851" w:footer="992" w:gutter="0"/>'
        '<w:cols w:space="425"/><w:titlePg/>'
        '<w:docGrid w:type="lines" w:linePitch="312"/>'
        '</w:sectPr>'
    )

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:wp="{WP_NS}" '
        f'xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}">'
        '<w:body>' + "".join(body) + sect + '</w:body></w:document>'
    )

    rel_xml = [
        ('rIdStyles', 'styles', 'styles.xml'),
        ('rIdSettings', 'settings', 'settings.xml'),
        ('rIdFooter', 'footer', 'footer1.xml'),
        ('rIdFooterFirst', 'footer', 'footer2.xml'),
    ] + rels
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{typ}" '
            f'Target="{target}"/>' for rid, typ, target in rel_xml
        ) + '</Relationships>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
        '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
        '<Override PartName="/word/footer2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        '</Types>'
    )

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        '</Relationships>'
    )

    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        '<dc:title>AgentProbe 作品介绍文档</dc:title>'
        '<dc:creator>AgentProbe</dc:creator>'
        '<cp:lastModifiedBy>AgentProbe</cp:lastModifiedBy>'
        '<dcterms:created xsi:type="dcterms:W3CDTF">2026-11-15T00:00:00Z</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-11-15T00:00:00Z</dcterms:modified>'
        '</cp:coreProperties>'
    )

    app = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        '<Application>AgentProbe</Application></Properties>'
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", build_styles())
        z.writestr("word/settings.xml", build_settings())
        z.writestr("word/footer1.xml", footer_xml(True))
        z.writestr("word/footer2.xml", footer_xml(False))
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        for name, data in media.items():
            z.writestr(f"word/media/{name}", data)
    print(f"wrote {out} ({out.stat().st_size} bytes), blocks={len(blocks)}, "
          f"tables={total_tables}, figures={total_figures}, code={total_code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

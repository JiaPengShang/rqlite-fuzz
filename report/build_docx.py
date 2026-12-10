"""Build report.docx from report.md with pandoc and a Chinese-style reference doc
(A4, 宋体/Times New Roman body 12pt, 黑体 headings, 1.5 line spacing, grid tables).

usage: python report/build_docx.py
"""

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF_DEFAULT = HERE / "ref-default.docx"
REF = HERE / "reference.docx"
OUT = HERE / "report.docx"

# PREVIEW=1 swaps in fonts LibreOffice can see on macOS, only for checking the layout;
# the real document uses 宋体/黑体 (SimSun/SimHei, shipped with Word and Windows).
PREVIEW = os.environ.get("PREVIEW") == "1"
SONG, HEI = ("Songti SC", "Heiti SC") if PREVIEW else ("宋体", "黑体")
if PREVIEW:
    OUT = Path(os.environ.get("PREVIEW_OUT", "/tmp/report-preview.docx"))
BODY_FONTS = f'<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="{SONG}" w:cs="Times New Roman" />'
HEAD_FONTS = f'<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="{HEI}" w:cs="Arial" />'


def style_block(s: str, sid: str) -> tuple[int, int]:
    m = re.search(r'<w:style [^>]*w:styleId="%s".*?</w:style>' % sid, s, re.S)
    assert m, sid
    return m.start(), m.end()


def set_style(s: str, sid: str, ppr: str | None = None, rpr: str | None = None) -> str:
    a, b = style_block(s, sid)
    block = s[a:b]
    if ppr is not None:
        block = re.sub(r"<w:pPr>.*?</w:pPr>", "", block, flags=re.S)
    if rpr is not None:
        block = re.sub(r"<w:rPr>.*?</w:rPr>", "", block, flags=re.S)
    add = (f"<w:pPr>{ppr}</w:pPr>" if ppr is not None else "") + (f"<w:rPr>{rpr}</w:rPr>" if rpr is not None else "")
    block = block.replace("</w:style>", add + "</w:style>")
    return s[:a] + block + s[b:]


def make_reference() -> None:
    if not REF_DEFAULT.exists():
        subprocess.run(["pandoc", "-o", str(REF_DEFAULT), "--print-default-data-file", "reference.docx"], check=True)
    tmp = HERE / "_ref"
    shutil.rmtree(tmp, ignore_errors=True)
    zipfile.ZipFile(REF_DEFAULT).extractall(tmp)
    st = (tmp / "word/styles.xml").read_text(encoding="utf-8")
    st = re.sub(r"(<w:rPrDefault>\s*<w:rPr>\s*)<w:rFonts[^>]*/>", r"\1" + BODY_FONTS, st)
    st = st.replace('<w:lang w:val="en-US" w:eastAsia="en-US" w:bidi="ar-SA" />',
                    '<w:lang w:val="en-US" w:eastAsia="zh-CN" w:bidi="ar-SA" />')
    st = re.sub(r'(<w:pPrDefault>\s*<w:pPr>\s*)<w:spacing w:after="200" />', r'\1<w:spacing w:after="0" />', st)
    body_ppr = '<w:spacing w:before="0" w:after="60" w:line="360" w:lineRule="auto" /><w:ind w:firstLineChars="200" w:firstLine="480" /><w:jc w:val="both" />'
    st = set_style(st, "BodyText", ppr=body_ppr)
    st = set_style(st, "Compact", ppr='<w:spacing w:before="20" w:after="20" w:line="276" w:lineRule="auto" /><w:ind w:firstLineChars="0" w:firstLine="0" /><w:jc w:val="left" />',
                   rpr='<w:sz w:val="21" /><w:szCs w:val="21" />')
    heads = {"Heading1": (32, 360, 180, 0), "Heading2": (28, 240, 120, 1), "Heading3": (24, 180, 60, 2)}
    for sid, (sz, before, after, lvl) in heads.items():
        st = set_style(st, sid,
                       ppr=f'<w:keepNext /><w:keepLines /><w:spacing w:before="{before}" w:after="{after}" w:line="300" w:lineRule="auto" /><w:outlineLvl w:val="{lvl}" />',
                       rpr=f'{HEAD_FONTS}<w:b /><w:bCs /><w:color w:val="000000" /><w:sz w:val="{sz}" /><w:szCs w:val="{sz}" />')
    st = set_style(st, "Title", ppr='<w:spacing w:before="600" w:after="120" /><w:jc w:val="center" />',
                   rpr=f'{HEAD_FONTS}<w:b /><w:color w:val="000000" /><w:sz w:val="40" /><w:szCs w:val="40" />')
    st = set_style(st, "Subtitle", ppr='<w:spacing w:before="0" w:after="480" /><w:jc w:val="center" />',
                   rpr=f'{HEAD_FONTS}<w:color w:val="000000" /><w:sz w:val="28" /><w:szCs w:val="28" />')
    st = set_style(st, "TOCHeading", ppr='<w:spacing w:before="240" w:after="240" /><w:jc w:val="center" />',
                   rpr=f'{HEAD_FONTS}<w:b /><w:color w:val="000000" /><w:sz w:val="32" /><w:szCs w:val="32" />')
    st = set_style(st, "TableCaption", ppr='<w:keepNext /><w:spacing w:before="180" w:after="60" /><w:ind w:firstLineChars="0" w:firstLine="0" /><w:jc w:val="center" />',
                   rpr=f'{HEAD_FONTS}<w:i w:val="0" /><w:iCs w:val="0" /><w:sz w:val="21" /><w:szCs w:val="21" />')
    for sid in ("ImageCaption",):
        st = set_style(st, sid, ppr='<w:spacing w:before="60" w:after="180" /><w:ind w:firstLineChars="0" w:firstLine="0" /><w:jc w:val="center" />',
                       rpr=f'{HEAD_FONTS}<w:i w:val="0" /><w:iCs w:val="0" /><w:sz w:val="21" /><w:szCs w:val="21" />')
    # grid table borders
    borders = "".join(f'<w:{e} w:val="single" w:sz="4" w:space="0" w:color="000000" />'
                      for e in ("top", "left", "bottom", "right", "insideH", "insideV"))
    st = st.replace('<w:tblInd w:w="0" w:type="dxa" />\n      <w:tblCellMar>',
                    f'<w:tblInd w:w="0" w:type="dxa" /><w:tblBorders>{borders}</w:tblBorders>\n      <w:tblCellMar>', 1)
    (tmp / "word/styles.xml").write_text(st, encoding="utf-8")
    # A4 page, margins 2.54 cm (top/bottom) and 3.17 cm (left/right)
    doc = (tmp / "word/document.xml").read_text(encoding="utf-8")
    sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838" />'
            '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800" w:header="851" w:footer="992" w:gutter="0" />'
            '</w:sectPr>')
    doc = re.sub(r"<w:sectPr.*?</w:sectPr>", sect, doc, flags=re.S) if "<w:sectPr" in doc else doc.replace("</w:body>", sect + "</w:body>")
    (tmp / "word/document.xml").write_text(doc, encoding="utf-8")
    REF.unlink(missing_ok=True)
    with zipfile.ZipFile(REF, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(tmp.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(tmp).as_posix())
    shutil.rmtree(tmp)


def main() -> None:
    make_reference()
    subprocess.run(["pandoc", "report.md", "-o", str(OUT), "--reference-doc", str(REF),
                    "--resource-path", str(HERE), "--no-highlight"], check=True, cwd=HERE)
    # ask Word to refresh the TOC field when the document is opened
    tmp = HERE / "_out"
    shutil.rmtree(tmp, ignore_errors=True)
    zipfile.ZipFile(OUT).extractall(tmp)
    sp = tmp / "word/settings.xml"
    st = sp.read_text(encoding="utf-8")
    if "updateFields" not in st:
        st = st.replace("</w:settings>", '<w:updateFields w:val="true" /></w:settings>')
        sp.write_text(st, encoding="utf-8")
    OUT.unlink()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(tmp.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(tmp).as_posix())
    shutil.rmtree(tmp)
    print("wrote", OUT)


if __name__ == "__main__":
    main()

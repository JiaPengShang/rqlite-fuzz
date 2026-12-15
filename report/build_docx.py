"""Build report.docx from report.md with pandoc and a Chinese-style reference doc
(A4, SimSun/Times New Roman body 12pt, SimHei headings, 1.5 line spacing, grid tables).
report.md is not part of the repository.

usage: python report/build_docx.py
"""

import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
REF_DEFAULT = HERE / "ref-default.docx"
REF = HERE / "reference.docx"
OUT = HERE / "report.docx"

# PREVIEW=1 swaps in fonts LibreOffice can see on macOS, only for checking the layout;
# the real document uses SimSun/SimHei, which Word and Windows ship under their Chinese names.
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
    st = set_style(st, "Figure", ppr='<w:keepNext /><w:spacing w:before="120" w:after="0" /><w:jc w:val="center" />')
    # numbered/bulleted lists use the same size and line spacing as the body text
    extra = ('<w:style w:customStyle="1" w:styleId="ListBody" w:type="paragraph"><w:name w:val="List Body" /><w:basedOn w:val="BodyText" />'
             '<w:pPr><w:spacing w:before="0" w:after="40" w:line="360" w:lineRule="auto" /><w:ind w:firstLineChars="0" w:firstLine="0" /><w:jc w:val="left" /></w:pPr></w:style>')
    extra += ('<w:style w:customStyle="1" w:styleId="Reference" w:type="paragraph"><w:name w:val="Reference" /><w:basedOn w:val="Normal" />'
              '<w:pPr><w:spacing w:before="0" w:after="60" w:line="320" w:lineRule="auto" /><w:ind w:left="480" w:hanging="480" /></w:pPr>'
              '<w:rPr><w:sz w:val="21" /><w:szCs w:val="21" /></w:rPr></w:style>')
    for n, left in ((1, 0), (2, 240)):
        extra += (f'<w:style w:styleId="TOC{n}" w:type="paragraph"><w:name w:val="toc {n}" /><w:basedOn w:val="Normal" /><w:next w:val="Normal" /><w:uiPriority w:val="39" />'
                  f'<w:pPr><w:tabs><w:tab w:val="right" w:leader="dot" w:pos="8296" /></w:tabs><w:spacing w:before="{20 if n == 1 else 0}" w:after="0" w:line="240" w:lineRule="auto" /><w:ind w:left="{left}" /></w:pPr><w:rPr><w:sz w:val="21" /><w:szCs w:val="21" /></w:rPr></w:style>')
    extra += ('<w:style w:styleId="Footer" w:type="paragraph"><w:name w:val="footer" /><w:basedOn w:val="Normal" />'
              '<w:pPr><w:jc w:val="center" /></w:pPr><w:rPr><w:sz w:val="18" /><w:szCs w:val="18" /></w:rPr></w:style>')
    if 'w:styleId="Footer"' in st:
        extra = extra[:extra.index('<w:style w:styleId="Footer"')]
    st = st.replace("</w:styles>", extra + "</w:styles>")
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


TOC_PAGES = HERE / "toc_pages.json"  # heading -> page, from the preview PDF; Word refreshes it on open
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def polish(tmp: Path) -> None:
    """Page numbers, table look, list size, references and a pre-filled table of contents."""
    dp = tmp / "word/document.xml"
    d = dp.read_text(encoding="utf-8")
    # centred page number in the footer, none on the cover page
    (tmp / "word/footer1.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {W}><w:p><w:pPr><w:pStyle w:val="Footer" /><w:jc w:val="center" /></w:pPr>'
        '<w:r><w:fldChar w:fldCharType="begin" /></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate" /></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end" /></w:r></w:p></w:ftr>', encoding="utf-8")
    ct = tmp / "[Content_Types].xml"
    ct.write_text(ct.read_text(encoding="utf-8").replace("</Types>", '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml" /></Types>'), encoding="utf-8")
    rel = tmp / "word/_rels/document.xml.rels"
    rel.write_text(rel.read_text(encoding="utf-8").replace("</Relationships>", '<Relationship Id="rIdFooter1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml" /></Relationships>'), encoding="utf-8")
    a, b = d.rsplit("<w:sectPr>", 1)
    if "xmlns:r=" not in d[:3000]:
        raise SystemExit("document.xml has no r: namespace")
    b = b.replace("</w:sectPr>", "<w:titlePg /></w:sectPr>", 1)
    d = a + '<w:sectPr><w:footerReference w:type="default" r:id="rIdFooter1" />' + b
    # lists outside tables: same size as the body text
    parts = re.split(r"(<w:tbl>.*?</w:tbl>)", d, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r'<w:pStyle w:val="(?:Compact|BodyText)" />(<w:numPr>)', r'<w:pStyle w:val="ListBody" />\1', parts[i])
        if i:  # some space between a table and the text below it
            parts[i] = re.sub(r'^(\s*<w:p><w:pPr><w:pStyle w:val="(?:FirstParagraph|BodyText)" />)(</w:pPr>)', r'\1<w:spacing w:before="160" />\2', parts[i])
    for i in range(1, len(parts), 2):  # tables: rows stay on one page, header row bold on light grey
        x = re.sub(r"<w:tr>(?!<w:trPr>)", "<w:tr><w:trPr><w:cantSplit /></w:trPr>", parts[i])
        x = x.replace('<w:trPr><w:tblHeader', '<w:trPr><w:cantSplit /><w:tblHeader')
        def head(m):
            r = m.group(0).replace("<w:tcPr />", '<w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="EDEDED" /></w:tcPr>')
            r = re.sub(r"<w:r><w:rPr>(?!.*?<w:b />)", "<w:r><w:rPr>", r)
            r = re.sub(r'<w:r><w:rPr>(<w:rFonts [^>]*/>)?', lambda k: f'<w:r><w:rPr>{k.group(1) or ""}<w:b /><w:bCs />', r)
            return r.replace('<w:r><w:t ', '<w:r><w:rPr><w:b /><w:bCs /></w:rPr><w:t ')
        parts[i] = re.sub(r'<w:tr><w:trPr><w:cantSplit /><w:tblHeader.*?</w:tr>', head, x, flags=re.S)
    d = "".join(parts)
    # references: hanging indent
    if "参考文献</w:t>" in d:
        i = d.rindex("参考文献</w:t>")
        j = d.index('<w:pStyle w:val="Heading1" />', i)
        d = d[:i] + re.sub(r'<w:pStyle w:val="(?:FirstParagraph|BodyText)" />', '<w:pStyle w:val="Reference" />', d[i:j]) + d[j:]
    # table of contents
    if TOC_PAGES.exists():
        rows = json.loads(TOC_PAGES.read_text(encoding="utf-8"))
        i = d.index(' TOC \\o')
        a = d.rindex("<w:p>", 0, i)
        b = d.index("</w:p>", i) + len("</w:p>")
        out = []
        for k, (lvl, text, page) in enumerate(rows):
            pre = ('<w:r><w:fldChar w:fldCharType="begin" w:dirty="true" /></w:r><w:r><w:instrText xml:space="preserve"> TOC \\o "1-2" \\h \\z \\u </w:instrText></w:r>'
                   '<w:r><w:fldChar w:fldCharType="separate" /></w:r>') if k == 0 else ""
            post = '<w:r><w:fldChar w:fldCharType="end" /></w:r>' if k == len(rows) - 1 else ""
            out.append(f'<w:p><w:pPr><w:pStyle w:val="TOC{lvl}" /></w:pPr>{pre}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r><w:r><w:tab /></w:r><w:r><w:t>{page}</w:t></w:r>{post}</w:p>')
        d = d[:a] + "".join(out) + d[b:]
    dp.write_text(d, encoding="utf-8")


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
        # the schema wants updateFields before any of these elements
        st = re.sub(r"<w:(?:hdrShapeDefaults|footnotePr|endnotePr|compat|docVars|rsids|themeFontLang|clrSchemeMapping)\b|<m:mathPr\b|</w:settings>",
                    lambda m: '<w:updateFields w:val="true" />' + m.group(0), st, count=1)
        sp.write_text(st, encoding="utf-8")
    polish(tmp)
    OUT.unlink()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(tmp.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(tmp).as_posix())
    shutil.rmtree(tmp)
    print("wrote", OUT)


if __name__ == "__main__":
    main()

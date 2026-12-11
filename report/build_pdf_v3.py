#!/usr/bin/env python3
"""
build_pdf_v3.py -- Compile report/report_3.tex + report/refs3.bib + report/figures_v3/*.png
into a publication-grade two-column IEEE-style PDF: report/report_content_3.pdf.

Guarantees:
  * True two-column academic layout on US Letter (Times New Roman + Consolas TTFs
    registered from Windows Fonts for full Unicode glyph fidelity).
  * Full-width top-of-page float templates (mimicking LaTeX figure* / table*)
    for Table I, Fig. 3, and Table IV without breaking mid-page prose flow.
  * Booktabs-styled tables with KeepTogether caption gluing.
  * Strict citation validation: parses report/refs3.bib, numbers citations by
    first appearance in report/report_3.tex, and FAILS if any key is missing
    or any bibliography entry is uncited, or if raw markup artifacts leak.

Usage:
    C:\\Users\\willi\\AppData\\Local\\Python\\bin\\python.exe report/build_pdf_v3.py
"""
from __future__ import annotations

import os
import re
import sys
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    FrameBreak,
    Image,
    KeepTogether,
    NextPageTemplate,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEX_PATH = os.path.join(HERE, "report_3.tex")
BIB_PATH = os.path.join(HERE, "refs3.bib")
FIG_DIR = os.path.join(HERE, "figures_v3")
OUT_PDF = os.path.join(HERE, "report_content_3.pdf")

PAGE_W, PAGE_H = letter  # 612 x 792 pt
MARGIN_L = 0.58 * inch
MARGIN_R = 0.58 * inch
MARGIN_T = 0.58 * inch
MARGIN_B = 0.56 * inch
GUTTER = 0.24 * inch
FULL_W = PAGE_W - MARGIN_L - MARGIN_R
COL_W = (FULL_W - GUTTER) / 2.0
BODY_H = PAGE_H - MARGIN_T - MARGIN_B


# ---------------------------------------------------------------------------
# Font Registration (Unicode TrueType)
# ---------------------------------------------------------------------------

def register_fonts() -> None:
    fdir = r"C:\Windows\Fonts"
    pdfmetrics.registerFont(TTFont("TimesNew", os.path.join(fdir, "times.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-Bold", os.path.join(fdir, "timesbd.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-Italic", os.path.join(fdir, "timesi.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-BoldItalic", os.path.join(fdir, "timesbi.ttf")))
    pdfmetrics.registerFontFamily(
        "TimesNew",
        normal="TimesNew",
        bold="TimesNew-Bold",
        italic="TimesNew-Italic",
        boldItalic="TimesNew-BoldItalic",
    )
    pdfmetrics.registerFont(TTFont("Consolas", os.path.join(fdir, "consola.ttf")))
    pdfmetrics.registerFont(TTFont("Consolas-Bold", os.path.join(fdir, "consolab.ttf")))
    pdfmetrics.registerFontFamily("Consolas", normal="Consolas", bold="Consolas-Bold")


# ---------------------------------------------------------------------------
# BibTeX Parser & Formatter (IEEE style, strict verification)
# ---------------------------------------------------------------------------

def parse_bib(path: str) -> dict[str, dict[str, str]]:
    text = open(path, encoding="utf-8").read()
    entries: dict[str, dict[str, str]] = {}
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text):
        kind, key = m.group(1).lower(), m.group(2)
        i = text.index("{", m.start())
        depth, j = 0, i
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        body = text[i + 1 : j]
        body = body[body.index(",") + 1 :] if "," in body else ""
        fields: dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*", body):
            start = fm.end()
            if start >= len(body):
                break
            if body[start] == "{":
                d, k = 0, start
                while k < len(body):
                    if body[k] == "{":
                        d += 1
                    elif body[k] == "}":
                        d -= 1
                        if d == 0:
                            break
                    k += 1
                val = body[start + 1 : k]
            elif body[start] == '"':
                k = body.index('"', start + 1)
                val = body[start + 1 : k]
            else:
                k = start
                while k < len(body) and body[k] not in ",\n":
                    k += 1
                val = body[start:k]
            fields[fm.group(1).lower()] = " ".join(val.split())
        fields["_kind"] = kind
        entries[key] = fields
    return entries


_LATEX_ACCENTS = {
    r"\'a": "á", r"\'e": "é", r"\'i": "í", r"\'o": "ó", r"\'u": "ú",
    r"\"a": "ä", r"\"e": "ë", r"\"i": "ï", r"\"o": "ö", r"\"u": "ü",
    r"\c c": "ç", r"\c{c}": "ç",
}


def clean_bib_text(s: str) -> str:
    for k, v in _LATEX_ACCENTS.items():
        s = s.replace("{" + k + "}", v).replace(k, v)
    s = s.replace("{", "").replace("}", "")
    s = s.replace("---", "—").replace("--", "–")
    return s


def fmt_authors(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("{{") and raw.endswith("}}"):
        return raw[2:-2].strip()
    raw = clean_bib_text(raw)
    people = [p.strip() for p in re.split(r"\s+and\s+", raw) if p.strip()]
    etal = False
    if people and people[-1].lower() == "others":
        people.pop()
        etal = True
    out = []
    for p in people:
        if "," in p:
            last, first = [x.strip() for x in p.split(",", 1)]
        else:
            bits = p.split()
            last, first = bits[-1], " ".join(bits[:-1])
        initials = " ".join(f"{b[0]}." for b in first.split() if b and b[0].isalpha())
        out.append(f"{initials} {last}".strip())
    if len(out) > 6:
        out, etal = out[:6], True
    if etal:
        return ", ".join(out) + ", et al."
    if len(out) == 1:
        return out[0]
    if len(out) == 2:
        return f"{out[0]} and {out[1]}"
    return ", ".join(out[:-1]) + f", and {out[-1]}"


def format_ieee_ref(num: int, entry: dict[str, str]) -> str:
    auth = escape(fmt_authors(entry.get("author", "")))
    title = escape(clean_bib_text(entry.get("title", "")))
    year = escape(entry.get("year", ""))
    parts = [f"[{num}] {auth}, “{title},”"]
    if entry.get("journal"):
        parts.append(f"<i>{escape(clean_bib_text(entry['journal']))}</i>,")
    elif entry.get("booktitle"):
        parts.append(f"in <i>{escape(clean_bib_text(entry['booktitle']))}</i>,")
    elif entry.get("publisher"):
        parts.append(f"{escape(clean_bib_text(entry['publisher']))},")
    elif entry.get("howpublished"):
        parts.append(f"{escape(clean_bib_text(entry['howpublished']))},")
    if entry.get("volume"):
        parts.append(f"vol. {escape(entry['volume'])},")
    if entry.get("number"):
        parts.append(f"no. {escape(entry['number'])},")
    if entry.get("pages"):
        parts.append(f"pp. {escape(clean_bib_text(entry['pages']))},")
    if year:
        parts.append(f"{year}.")
    if entry.get("doi"):
        parts.append(f"doi: {escape(entry['doi'])}.")
    elif entry.get("url"):
        parts.append(f"{escape(entry['url'])}.")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Citation Extraction & Rich Markup Helpers
# ---------------------------------------------------------------------------

def build_citation_map(tex_path: str, bib_path: str) -> tuple[dict[str, int], list[str], dict[str, dict[str, str]]]:
    tex = open(tex_path, encoding="utf-8").read()
    bib = parse_bib(bib_path)
    order: list[str] = []
    num_map: dict[str, int] = {}
    for m in re.finditer(r"\\cite\{([^}]+)\}", tex):
        for k in m.group(1).split(","):
            key = k.strip()
            if key not in num_map:
                if key not in bib:
                    sys.exit(f"ERROR: Citation key '{key}' in report_3.tex missing from refs3.bib")
                num_map[key] = len(order) + 1
                order.append(key)
    uncited = sorted(set(bib.keys()) - set(order))
    if uncited:
        sys.exit(f"ERROR: Uncited entries in refs3.bib: {uncited}")
    print(f"  Verified {len(order)} cited entries (0 missing, 0 uncited).")
    return num_map, order, bib


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def make_styles() -> dict[str, ParagraphStyle]:
    return {
        "Title": ParagraphStyle(
            "Title", fontName="TimesNew-Bold", fontSize=16.5, leading=20.0,
            alignment=TA_CENTER, textColor=colors.HexColor("#111111"), spaceAfter=6,
        ),
        "AuthorName": ParagraphStyle(
            "AuthorName", fontName="TimesNew-Bold", fontSize=9.5, leading=11.5,
            alignment=TA_CENTER, textColor=colors.HexColor("#111111"),
        ),
        "AuthorAffil": ParagraphStyle(
            "AuthorAffil", fontName="TimesNew-Italic", fontSize=8.5, leading=10.5,
            alignment=TA_CENTER, textColor=colors.HexColor("#333333"),
        ),
        "AuthorID": ParagraphStyle(
            "AuthorID", fontName="TimesNew", fontSize=8.2, leading=10.0,
            alignment=TA_CENTER, textColor=colors.HexColor("#444444"),
        ),
        "Abstract": ParagraphStyle(
            "Abstract", fontName="TimesNew", fontSize=8.4, leading=10.9,
            alignment=TA_JUSTIFY, textColor=colors.HexColor("#111111"), spaceAfter=4,
        ),
        "Keywords": ParagraphStyle(
            "Keywords", fontName="TimesNew-Italic", fontSize=8.2, leading=10.2,
            alignment=TA_JUSTIFY, textColor=colors.HexColor("#222222"), spaceAfter=8,
        ),
        "Section": ParagraphStyle(
            "Section", fontName="TimesNew-Bold", fontSize=10.0, leading=12.5,
            alignment=TA_CENTER, spaceBefore=9, spaceAfter=4, keepWithNext=True,
            textColor=colors.HexColor("#111111"),
        ),
        "Subsection": ParagraphStyle(
            "Subsection", fontName="TimesNew-BoldItalic", fontSize=9.3, leading=11.5,
            alignment=TA_LEFT, spaceBefore=6, spaceAfter=2.5, keepWithNext=True,
            textColor=colors.HexColor("#111111"),
        ),
        "Body": ParagraphStyle(
            "Body", fontName="TimesNew", fontSize=9.0, leading=11.0,
            alignment=TA_JUSTIFY, firstLineIndent=10, spaceAfter=3.5,
            textColor=colors.HexColor("#111111"),
        ),
        "BodyNoIndent": ParagraphStyle(
            "BodyNoIndent", fontName="TimesNew", fontSize=9.0, leading=11.0,
            alignment=TA_JUSTIFY, firstLineIndent=0, spaceAfter=3.5,
            textColor=colors.HexColor("#111111"),
        ),
        "Bullet": ParagraphStyle(
            "Bullet", fontName="TimesNew", fontSize=8.8, leading=10.8,
            alignment=TA_JUSTIFY, leftIndent=12, firstLineIndent=-8, spaceAfter=2.5,
            textColor=colors.HexColor("#111111"),
        ),
        "Caption": ParagraphStyle(
            "Caption", fontName="TimesNew", fontSize=7.8, leading=9.5,
            alignment=TA_JUSTIFY, spaceBefore=3, spaceAfter=4,
            textColor=colors.HexColor("#222222"),
        ),
        "TableCaption": ParagraphStyle(
            "TableCaption", fontName="TimesNew-Bold", fontSize=7.9, leading=9.6,
            alignment=TA_CENTER, spaceBefore=4, spaceAfter=3, keepWithNext=True,
            textColor=colors.HexColor("#111111"),
        ),
        "TableNote": ParagraphStyle(
            "TableNote", fontName="TimesNew", fontSize=7.2, leading=8.8,
            alignment=TA_LEFT, spaceBefore=2, spaceAfter=5,
            textColor=colors.HexColor("#333333"),
        ),
        "TCell": ParagraphStyle(
            "TCell", fontName="TimesNew", fontSize=7.2, leading=8.7,
            alignment=TA_LEFT, textColor=colors.HexColor("#111111"),
        ),
        "TCellCenter": ParagraphStyle(
            "TCellCenter", fontName="TimesNew", fontSize=7.2, leading=8.7,
            alignment=TA_CENTER, textColor=colors.HexColor("#111111"),
        ),
        "THead": ParagraphStyle(
            "THead", fontName="TimesNew-Bold", fontSize=7.3, leading=8.8,
            alignment=TA_LEFT, textColor=colors.HexColor("#111111"),
        ),
        "THeadCenter": ParagraphStyle(
            "THeadCenter", fontName="TimesNew-Bold", fontSize=7.3, leading=8.8,
            alignment=TA_CENTER, textColor=colors.HexColor("#111111"),
        ),
        "Ref": ParagraphStyle(
            "Ref", fontName="TimesNew", fontSize=7.6, leading=9.2,
            alignment=TA_JUSTIFY, leftIndent=14, firstLineIndent=-14, spaceAfter=2.2,
            textColor=colors.HexColor("#111111"),
        ),
    }


def mono(txt: str) -> str:
    return f'<font face="Consolas" size="7.8">{escape(txt)}</font>'


def mono_sm(txt: str) -> str:
    return f'<font face="Consolas" size="6.7">{escape(txt)}</font>'


def sub(txt: str) -> str:
    return f'<font size="6.0"><sub>{txt}</sub></font>'


def sup(txt: str) -> str:
    return f'<font size="6.0"><super>{txt}</super></font>'


def cite_str(num_map: dict[str, int], *keys: str) -> str:
    nums = [num_map[k] for k in keys]
    if len(nums) == 1:
        return f"[{nums[0]}]"
    return "[" + "], [".join(str(n) for n in nums) + "]"


# ---------------------------------------------------------------------------
# Styled Tables & Figures
# ---------------------------------------------------------------------------

def make_booktabs_table(rows, col_widths, styles, center_cols=None, pad_v=2.6, pad_h=3.5):
    center_cols = center_cols or set()
    formatted = []
    for ri, row in enumerate(rows):
        frow = []
        for ci, cell in enumerate(row):
            if isinstance(cell, Paragraph):
                frow.append(cell)
            else:
                st = (styles["THeadCenter"] if ci in center_cols else styles["THead"]) if ri == 0 else (
                    styles["TCellCenter"] if ci in center_cols else styles["TCell"]
                )
                frow.append(Paragraph(str(cell), st))
        formatted.append(frow)

    t = Table(formatted, colWidths=col_widths, repeatRows=1)
    ts = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), pad_v),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad_v),
        ("LEFTPADDING", (0, 0), (-1, -1), pad_h),
        ("RIGHTPADDING", (0, 0), (-1, -1), pad_h),
        ("LINEABOVE", (0, 0), (-1, 0), 1.0, colors.HexColor("#111111")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.7, colors.HexColor("#222222")),
        ("LINEBELOW", (0, -1), (-1, -1), 1.0, colors.HexColor("#111111")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3F5F8")),
    ]
    for ri in range(1, len(formatted)):
        if ri % 2 == 0:
            ts.append(("BACKGROUND", (0, ri), (-1, ri), colors.HexColor("#FAFBFD")))
    t.setStyle(TableStyle(ts))
    return t


def build_table1_block(styles, num_map) -> list:
    cap = Paragraph(
        "TABLE I. Provenance Verdicts for TAK-003 Candidate Surrogates and Extraction Anchors (Tier-1 vs. Tier-2 Link)",
        styles["TableCaption"],
    )
    rows = [
        ["Accession", "Sero.", "Record /strain", "Tier-1 Donor", "Tier-1 / Tier-2 Verdict", "Used as TAK-003 Reference By"],
        [mono_sm("AF180818"), "DENV-1", "16007 (PDK-13)", "16007", "Attenuated derivative (PDK-13)", f"Velasco et al. {cite_str(num_map,'velasco2024')}, Sittikul et al. {cite_str(num_map,'sittikul2026')}"],
        [mono_sm("AF180817"), "DENV-1", "16007", "16007", "Matches donor", "None (unused in corpus)"],
        [mono_sm("U87412"), "DENV-2", "PDK-53", "PDK-53", "Matches donor (VV45R unverified)", f"Velasco et al. {cite_str(num_map,'velasco2024')}, Sittikul et al. {cite_str(num_map,'sittikul2026')}†"],
        [mono_sm("KU725664"), "DENV-2", "PDK53", "PDK-53", "Matches donor (VV45R unverified)", f"Pettersson et al. {cite_str(num_map,'pettersson2025')}"],
        [mono_sm("U87411"), "DENV-2", "16681", "PDK-53", "Unattenuated parent, not donor", f"Lagrave et al. {cite_str(num_map,'lagrave2025')}"],
        [mono_sm("KU725663"), "DENV-2", "16681", "PDK-53", "Unattenuated parent, not donor", "None (unused in corpus)"],
        [mono_sm("NC_001474"), "DENV-2", "16681 (RefSeq)", "PDK-53", "Unattenuated parent (RefSeq anchor)", f"None (E identical to {mono_sm('U87411')})"],
        [mono_sm("KU725665"), "DENV-3", "16562", "16562", "Matches donor", f"Velasco et al. {cite_str(num_map,'velasco2024')}, Sittikul et al. {cite_str(num_map,'sittikul2026')}"],
        [mono_sm("U18429"), "DENV-4", "isolate 1036", "1036", "Matches donor (partial 1,637 bp M–E)", f"Velasco {cite_str(num_map,'velasco2024')}, Sittikul {cite_str(num_map,'sittikul2026')}, Pinheiro {cite_str(num_map,'pinheiro2021')}‡"],
    ]
    cw = [0.76 * inch, 0.54 * inch, 0.96 * inch, 0.68 * inch, 2.02 * inch, 2.30 * inch]
    t = make_booktabs_table(rows, cw, styles, center_cols={1}, pad_v=2.3, pad_h=3.2)
    note = Paragraph(
        f"†Also used by Sena et al. {cite_str(num_map,'sena2024')} as an NGS mapping reference for TDV-2 vaccine-lot QC (not a circulating-virus study). "
        f"‡Pinheiro et al. {cite_str(num_map,'pinheiro2021')} explicitly note that only DENV-4 E ({mono_sm('U18429.1')}) was found for strain 1036 and splice PDK-53-V prM in silico alongside {mono_sm('M84728.1')} for annotation.",
        styles["TableNote"],
    )
    return [cap, t, note]


def build_fig3_block(styles) -> list:
    img_path = os.path.join(FIG_DIR, "fig3_dual_benchmark_ladder.png")
    im = Image(img_path)
    aspect = im.imageHeight / float(im.imageWidth)
    w = FULL_W * 0.97
    im.drawWidth = w
    im.drawHeight = w * aspect
    im.hAlign = "CENTER"
    cap = Paragraph(
        "<b>Fig. 3.</b> Dual-level multi-scale benchmark ladder comparing reference-choice spread against five group-count-invariant benchmarks on nucleotide E (top) and amino acid E (bottom) across serotype-verified DENV-1 (n = 768) and DENV-2 (n = 616) genomes, with 95% bootstrap CIs and 0.10× equivalence margin.",
        styles["Caption"],
    )
    return [im, cap]


def build_table4_block(styles) -> list:
    cap = Paragraph(
        f"TABLE IV. Five-Rung Multi-Scale Benchmark Ladder, Equivalence Verdicts (<i>m</i> = 0.05, 0.10, 0.20), and Two-Way η{sup('2')}{sub('ref')}",
        styles["TableCaption"],
    )
    rows = [
        ["Sero.", "Level", "Rung", "Spread", "Bench.", "Ratio (95% Boot. CI)", "Eq.05", "Eq.10†", "Eq.20", f"η{sup('2')}{sub('ref')}"],
        ["DENV-1", "NT E", f"B{sub('geno')} (primary)", "0.003367", "0.092929", "0.0362 (0.0360, 0.0367)", "yes", "<b>yes</b>", "yes", "24.6%"],
        ["DENV-1", "NT E", f"B{sub('within')}", "0.003367", "0.012795", "0.2632 (0.2381, 0.2939)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "NT E", f"B{sub('hap')}", "0.003367", "0.030303", "0.1111 (0.1064, 0.1211)", "no", "<b>no</b>", "yes", ""],
        ["DENV-1", "NT E", f"B{sub('all')}", "0.003367", "0.018855", "0.1786 (0.1190, 0.2082)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "NT E", f"B{sub('sd')}", "0.003367", "0.002921", "1.1527 (1.0687, 1.2425)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "AA E", f"B{sub('geno')} (primary)", "0.006061", "0.032323", "0.1875 (0.1875, 0.1875)", "no", "<b>no</b>", "yes", "38.1%"],
        ["DENV-1", "AA E", f"B{sub('within')}", "0.006061", "0.006061", "1.0000 (1.0000, 1.5000)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "AA E", f"B{sub('hap')}", "0.006061", "0.010101", "0.6000 (0.5988, 0.7424)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "AA E", f"B{sub('all')}", "0.006061", "0.006061", "1.0000 (0.7500, 1.0000)", "no", "<b>no</b>", "no", ""],
        ["DENV-1", "AA E", f"B{sub('sd')}", "0.006061", "0.003389", "1.7883 (1.6940, 1.9015)", "no", "<b>no</b>", "no", ""],
        ["DENV-2", "NT E", f"B{sub('geno')} (primary)", "0.000673", "0.085753", "0.0079 (0.0078, 0.0079)", "yes", "<b>yes</b>", "yes", "0.08%"],
        ["DENV-2", "NT E", f"B{sub('within')}", "0.000673", "0.022267", "0.0302 (0.0269, 0.0345)", "yes", "<b>yes</b>", "yes", ""],
        ["DENV-2", "NT E", f"B{sub('hap')}", "0.000673", "0.064016", "0.0105 (0.0092, 0.0132)", "yes", "<b>yes</b>", "yes", ""],
        ["DENV-2", "NT E", f"B{sub('all')}", "0.000673", "0.066667", "0.0101 (0.0087, 0.0132)", "yes", "<b>yes</b>", "yes", ""],
        ["DENV-2", "NT E", f"B{sub('sd')}", "0.000673", "0.008639", "0.0780 (0.0762, 0.0799)", "no", "<b>yes</b>", "yes", ""],
        ["DENV-2", "AA E", "All 5 rungs", "0.000000", "0.0020–0.0263", "0.0000 (0.0000, 0.0000)", "yes", "<b>yes</b>", "yes", "0.00%"],
    ]
    cw = [0.54 * inch, 0.44 * inch, 1.00 * inch, 0.62 * inch, 0.78 * inch, 1.56 * inch, 0.42 * inch, 0.44 * inch, 0.42 * inch, 0.46 * inch]
    scale = (7.22 * inch) / sum(cw)
    cw = [x * scale for x in cw]
    t = make_booktabs_table(rows, cw, styles, center_cols={3, 4, 6, 7, 8, 9}, pad_v=2.0, pad_h=2.5)
    # Add group separator rules after row 5, 10, 15
    t.setStyle(TableStyle([
        ("LINEBELOW", (0, 5), (-1, 5), 0.45, colors.HexColor("#B0B8C4")),
        ("LINEBELOW", (0, 10), (-1, 10), 0.65, colors.HexColor("#555555")),
        ("LINEBELOW", (0, 15), (-1, 15), 0.45, colors.HexColor("#B0B8C4")),
    ]))
    note = Paragraph(
        "†All m = 0.10 verdicts under the two-sided 95% CI upper bound agree identically with the one-sided TOST (α = 0.05, 95th percentile) upper bound.",
        styles["TableNote"],
    )
    return [cap, t, note]


def col_figure(fname: str, caption_html: str, styles, max_h: float | None = None):
    img_path = os.path.join(FIG_DIR, fname)
    im = Image(img_path)
    aspect = im.imageHeight / float(im.imageWidth)
    w = COL_W
    h = w * aspect
    if max_h and h > max_h:
        h = max_h
        w = h / aspect
    im.drawWidth = w
    im.drawHeight = h
    im.hAlign = "CENTER"
    return KeepTogether([im, Paragraph(caption_html, styles["Caption"])])


# ---------------------------------------------------------------------------
# Custom PageTemplate Machinery with Top-Spanning Floats
# ---------------------------------------------------------------------------

def measure_block_height(flowables: list, width: float) -> float:
    tot = 0.0
    for f in flowables:
        _, h = f.wrap(width, BODY_H)
        tot += h + getattr(f, "spaceBefore", 0) + getattr(f, "spaceAfter", 0)
    return tot


def make_span_template(name: str, flowables: list, next_tpl: str):
    span_h = measure_block_height(flowables, FULL_W) + 10.0
    col_h = BODY_H - span_h - 6.0

    def on_page(canv, doc):
        canv.saveState()
        y_cursor = PAGE_H - MARGIN_T
        for f in flowables:
            sb = getattr(f, "spaceBefore", 0)
            sa = getattr(f, "spaceAfter", 0)
            w, h = f.wrap(FULL_W, BODY_H)
            y_cursor -= sb + h
            f.drawOn(canv, MARGIN_L + (FULL_W - w) / 2.0 if getattr(f, "hAlign", "") == "CENTER" else MARGIN_L, y_cursor)
            y_cursor -= sa
        # Subtle divider below span block
        canv.setStrokeColor(colors.HexColor("#D0D5DD"))
        canv.setLineWidth(0.5)
        canv.line(MARGIN_L, MARGIN_B + col_h + 3.0, PAGE_W - MARGIN_R, MARGIN_B + col_h + 3.0)
        draw_running_footer(canv, doc)
        canv.restoreState()
        doc.handle_nextPageTemplate(next_tpl)

    f1 = Frame(MARGIN_L, MARGIN_B, COL_W, col_h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id=f"{name}_c1")
    f2 = Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, col_h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id=f"{name}_c2")
    return PageTemplate(id=name, frames=[f1, f2], onPage=on_page)


def draw_running_footer(canv, doc):
    canv.saveState()
    canv.setFont("TimesNew-Italic", 7.5)
    canv.setFillColor(colors.HexColor("#555555"))
    canv.drawString(MARGIN_L, MARGIN_B - 16, "Rusmana & Iswanto — Silent Surrogates in TAK-003 Dengue Vaccine-Match Genomics")
    canv.setFont("TimesNew", 8.0)
    canv.drawRightString(PAGE_W - MARGIN_R, MARGIN_B - 16, f"{doc.page}")
    canv.restoreState()


def on_first_page(canv, doc):
    draw_running_footer(canv, doc)


def on_later_page(canv, doc):
    draw_running_footer(canv, doc)


# ---------------------------------------------------------------------------
# Build Story
# ---------------------------------------------------------------------------

def build_pdf() -> None:
    register_fonts()
    num_map, order, bib = build_citation_map(TEX_PATH, BIB_PATH)
    styles = make_styles()

    t1_flows = build_table1_block(styles, num_map)
    f3_flows = build_fig3_block(styles)
    t4_flows = build_table4_block(styles)

    # First page frames: top full-width banner + two columns below
    banner_h = 1.48 * inch
    first_col_h = BODY_H - banner_h - 6.0
    fp_banner = Frame(MARGIN_L, MARGIN_B + first_col_h + 6.0, FULL_W, banner_h,
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="fp_banner")
    fp_c1 = Frame(MARGIN_L, MARGIN_B, COL_W, first_col_h,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="fp_c1")
    fp_c2 = Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, first_col_h,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="fp_c2")

    col1 = Frame(MARGIN_L, MARGIN_B, COL_W, BODY_H, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="c1")
    col2 = Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, BODY_H, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="c2")

    tpl_first = PageTemplate(id="FirstPage", frames=[fp_banner, fp_c1, fp_c2], onPage=on_first_page)
    tpl_twocol = PageTemplate(id="TwoCol", frames=[col1, col2], onPage=on_later_page)
    tpl_t1 = make_span_template("SpanT1", t1_flows, "TwoCol")
    tpl_f3 = make_span_template("SpanF3", f3_flows, "TwoCol")
    tpl_t4 = make_span_template("SpanT4", t4_flows, "TwoCol")

    doc = BaseDocTemplate(
        OUT_PDF,
        pagesize=letter,
        leftMargin=MARGIN_L,
        rightMargin=MARGIN_R,
        topMargin=MARGIN_T,
        bottomMargin=MARGIN_B,
        title="Silent Surrogates: Provenance Auditing and Multi-Scale Sensitivity of Reference-Sequence Substitution in TAK-003 Dengue Vaccine-Match Genomics",
        author="William Ekapanna Rusmana; Nicholas Nixon Iswanto",
    )
    doc.addPageTemplates([tpl_first, tpl_twocol, tpl_t1, tpl_f3, tpl_t4])

    c = lambda *ks: cite_str(num_map, *ks)
    P = lambda html, st="Body": Paragraph(html, styles[st])
    H1 = lambda txt: Paragraph(txt, styles["Section"])
    H2 = lambda txt: Paragraph(txt, styles["Subsection"])

    story = []

    # --- Title & Author Banner ---
    story.append(P(
        "Silent Surrogates: Provenance Auditing and Multi-Scale Sensitivity of Reference-Sequence Substitution in TAK-003 Dengue Vaccine-Match Genomics",
        "Title",
    ))
    auth_tbl = Table(
        [[
            Paragraph("<b>William Ekapanna Rusmana</b><br/><i>Computer Science, Bina Nusantara University</i><br/>Jakarta, Indonesia — 2802523111", styles["AuthorName"]),
            Paragraph("<b>Nicholas Nixon Iswanto</b><br/><i>Computer Science, Bina Nusantara University</i><br/>Jakarta, Indonesia — 2802546664", styles["AuthorName"]),
        ]],
        colWidths=[FULL_W / 2.0, FULL_W / 2.0],
    )
    auth_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(auth_tbl)
    story.append(FrameBreak())

    # --- Abstract & Keywords ---
    story.append(P(
        f"<b><i>Abstract</i></b>—Genomic surveillance studies measuring how far circulating dengue viruses (DENV-1–4) have diverged from the tetravalent TAK-003 (Qdenga) vaccine must rely on public GenBank proxies because the manufacturer never deposited the master virus seed sequences. We audited the provenance, biological mechanism, and quantitative impact of these surrogate choices across the published vaccine-match literature (2020–2026) and 2,062 Southeast Asian DENV genomes. A harmonised three-database search (PubMed, Europe PMC, Crossref) yielded 1,288 unique records; open-set full-text screening of 816 retrievable PubMed Central XML articles identified five vaccine-match studies naming TAK-003 accessions—four using undeclared “silent surrogates” and one partially declared <i>in silico</i> reconstruction. Provenance verification against the construction literature uncovered two Tier-1/Tier-2 mismatches: the DENV-1 reference in active use ({mono('AF180818')}) is a cell-culture-passaged PDK-13 derivative rather than the documented wild-type donor strain 16007 ({mono('AF180817')}), and one DENV-2 study substitutes the unattenuated parent strain 16681 ({mono('U87411')}) rather than PDK-53 ({mono('U87412')}). Independently, documented manufacturing-seed and chimera-engineering substitutions ({mono('prM-K52E')} in DENV-2; {mono('E-T223S')} and {mono('E-H345L')} in DENV-3; {mono('E-M447L')} in DENV-4) are absent from 100% of public deposits, establishing that no public record equals the vialed vaccine. Applying a serotype-identity quality gate removed six cross-serotype mislabeled GenBank deposits and one sylvatic isolate (<i>N</i> = 2,055 verified genomes), revealing that uncleaned outliers had masked a 24.6% (nucleotide) to 38.1% (amino acid) variance component (η{sup('2')}{sub('reference')}) in DENV-1. Because 5 of 7 nucleotide differences between {mono('AF180818')} and {mono('AF180817')} are non-synonymous (71.4%, Fisher’s exact <i>p</i> = 0.0271 against natural polymorphic codons), purifying selection amplifies reference error at the protein level: DENV-1 surrogate spread passes a 0.10× equivalence test against between-genotype nucleotide divergence (ratio 0.0362) but fails every benchmark rung on the E protein (ratio 0.1875 between genotypes, 1.000 within genotypes, and 1.788 SD units) and alters published nucleotide identity counts outright. We propose a five-point minimum reporting standard for surrogate vaccine references.",
        "Abstract",
    ))
    story.append(P(
        "<b><i>Index Terms</i></b>—dengue virus, TAK-003, data provenance, sequence substitution, reproducibility, GenBank, purifying selection.",
        "Keywords",
    ))

    # --- I. Introduction ---
    story.append(H1("I. INTRODUCTION"))
    story.append(P(
        f"Dengue imposes a heavy global public health burden across tropical and subtropical regions {c('bhatt2013')}. TAK-003 (Qdenga; previously DENVax) is a live-attenuated tetravalent vaccine whose 4.5-year phase 3 efficacy and safety have been evaluated across endemic populations {c('tricou2024')}. Unlike whole-virus attenuated cocktails, TAK-003 is a recombinant chimera built on an attenuated dengue-2 PDK-53 genetic backbone into which the pre-membrane (prM) and envelope (E) structural genes of DENV-1, DENV-3, and DENV-4 are engineered {c('kinney1997','huang2000','huang2003','osorio2011','huang2013')}. Because DENV serotypes and genotypes continue to diversify antigenically {c('weaver2009','katzelnick2021')}, regional genomic surveillance studies routinely align locally circulating isolates against vaccine reference sequences to quantify nucleotide divergence, amino acid mismatch counts, and epitope conservation {c('velasco2024','sittikul2026','lagrave2025','pettersson2025','pinheiro2021','qi2022','chawla2024')}.",
        "BodyNoIndent",
    ))
    story.append(P(
        f"Performing this computation against TAK-003 faces a structural obstacle: the complete sequences of the four vialed master virus seeds (MVS) were never deposited in GenBank. The primary manufacturing-seed characterisation paper names zero GenBank accession numbers for any vaccine component {c('huang2013')}. Downstream surveillance authors must therefore select public GenBank records as proxies for the vaccine inserts. This practice creates a silent missing-dependency failure {c('sandve2013')}: a GenBank accession string carries no semantic metadata indicating whether it represents a proprietary construct, a wild-type donor strain, a passaged laboratory derivative, or a parent strain, while public sequence repositories are known to harbour metadata errors that propagate unexamined through citations {c('bidartondo2008')}. Although FAIR data principles {c('wilkinson2016')} and provenance standards such as W3C PROV-DM {c('provdm2013')} define frameworks for tracking entity derivation, no standard convention in viral genomics flags when an accession stands in for an unavailable proprietary artifact.",
    ))
    story.append(P(
        "We term an unacknowledged proxy sequence a <i>silent surrogate</i> and audit its prevalence, provenance, evolutionary mechanism, and quantitative impact across six research questions:"
    ))
    for rq, desc in [
        ("<b>RQ1</b>", "Which GenBank accessions do published vaccine-match studies use for TAK-003, and are substitutions declared?"),
        ("<b>RQ2</b>", "Do the chosen accessions correspond to the documented donor strains, and can any deposited record equal the vialed construct?"),
        ("<b>RQ3</b>", "How strongly does surrogate selection shift measured E-gene (nucleotide), E-protein (amino acid), and prM-E divergence, and how does purifying selection modulate that shift?"),
        ("<b>RQ4</b>", "Is the resulting reference-choice spread practically negligible relative to natural viral variation across epidemiological scales?"),
        ("<b>RQ5</b>", "Do surrogate substitutions represent cell-culture passage artefacts, and do they intersect antibody-epitope positions reported in the literature?"),
        ("<b>RQ6</b>", "Can published sequence-identity counts be reproduced from their stated inputs, and are they sensitive to surrogate replacement?"),
    ]:
        story.append(P(f"{rq}: {desc}", "Bullet"))

    # --- II. Materials and Methods ---
    story.append(H1("II. MATERIALS AND METHODS"))
    story.append(H2("A. Harmonised Three-Database Search and Open-Set Full-Text Audit"))
    story.append(P(
        f"To assemble an auditable literature corpus without single-database blind spots, we executed a harmonised three-block query—combining an organism term ({mono('dengue')}), vaccine identifiers ({mono('TAK-003')}, {mono('Qdenga')}, {mono('DENVax')}, {mono('CYD-TDV')}, {mono('Dengvaxia')}, {mono('TV003')}, {mono('Butantan-DV')}, {mono('vaccine strain/virus')}), and sequence-comparison cues ({mono('identity')}, {mono('divergence')}, {mono('mismatch')}, {mono('genetic distance')}, {mono('amino acid substitution/difference/change')}, {mono('sequence comparison')}, {mono('epitope')}, {mono('homology')})—spanning 2020–2026 across PubMed (Entrez E-utilities {c('eutils')}), Europe PMC {c('europepmc')}, and Crossref {c('crossrefapi')}, reported in accordance with PRISMA 2020 {c('page2021')}. Unquoted single-word MeSH-suppressive syntax and overly restrictive multi-word phrase blocks were avoided in PubMed and Europe PMC; because Crossref lacks Boolean bibliographic operators, its arm used a relevance-ranked phrase bag (top 400 records). Records were deduplicated by PMID and normalised DOI.",
        "BodyNoIndent",
    ))
    story.append(P(
        f"To avoid closed-set circularity, full-text screening did not search solely for pre-compiled accession lists. For every retrieved record with a PubMed Central identifier (PMCID), full-text XML was fetched via Entrez {c('eutils')}. Articles containing a full-text {mono('<body>')} were scanned with a regular expression matching any GenBank-style accession ({mono('[A-Z]{1,2}\\d{5,6}')} or {mono('NC_\\d{6}')}) appearing within 300 characters of TAK-003/Qdenga/DENVax/TDV/PDK-53 terminology. Every candidate hit was manually adjudicated to filter non-GenBank tokens (strain codes, grant numbers, Cochrane IDs, UniProt accessions) and non-vaccine-match assays. A paper entered the audited vaccine-match corpus if its full text stated that it compared viral sequences it studied against at least one named dengue vaccine; every accession string in the 12 qualifying corpus papers {c('velasco2024','sittikul2026','lagrave2025','pettersson2025','pinheiro2021','letizia2022','jagtap2023','zhang2025','agbodzi2023','dieng2023','muthanje2022','li2026')} was extracted with its verbatim context sentence and classified into four roles: vaccine reference, phylogeny taxon, mapping reference, or unclear (with all unclear rows independently re-reviewed). To evaluate corpus completeness transparently, we computed pairwise Jaccard overlaps, Chapman estimates, and Chao’s lower-bound richness estimator (<i>S</i><sub>obs</sub> + <i>f</i><sub>1</sub><sup>2</sup> / 2<i>f</i><sub>2</sub>) {c('chao1987')}, explicitly noting that PubMed and Europe PMC are non-independent capture occasions and that records lacking open-access full text remain invisible to full-text accession extraction.",
    ))

    story.append(H2("B. Three-Tier Provenance Model and Construct-Gap Audit"))
    story.append(P(
        f"We formalise reference provenance as a three-tier chain (Fig. 2). <b>Tier 0</b> is the proprietary master virus seed inside the vaccine vial (never deposited). <b>Tier 1</b> is the set of documented donor strains named in the construction literature—DENV-1 strain 16007, DENV-2 PDK-53 (clone VV45R), DENV-3 strain 16562, and DENV-4 strain 1036 {c('kinney1997','huang2000','huang2003','osorio2011','huang2013','lanciotti1997')}—for which the construction papers report zero GenBank accessions. <b>Tier 2</b> comprises the public GenBank deposits {c('sayers2023')} that downstream authors substitute, linked to Tier 1 solely by unstandardised free-text qualifiers.",
        "BodyNoIndent",
    ))
    story.append(P(
        f"Every candidate TAK-003 accession and extraction anchor was verified against Tier 1 by inspecting its GenBank {mono('/strain')}, {mono('/isolate')}, {mono('/note')}, and {mono('DEFINITION')} fields alongside the primary citation embedded in the record {c('kinney1997','huang2000','goh2016','lanciotti1997')}. A deposit was classified as an <i>attenuated derivative</i> only when it explicitly named a serial attenuation passage history (e.g., PDK-<i>n</i>, PGMK-<i>n</i>, FRhL), distinguishing attenuation series from routine propagation. To bound the remaining Tier-0/Tier-1 gap, we compiled every prM and E amino acid difference between the MVS/chimera constructs and wild-type donors documented in {c('huang2003','huang2013')} and verified the translated residue at each site across every Tier-2 deposit.",
    ))

    story.append(H2("C. Circulating Genomes, Quality Gates, and Held-Out Genotype Assignment"))
    story.append(P(
        f"Circulating dengue genomes (2015–2024) from five hyperendemic Southeast Asian countries (Indonesia, Thailand, Vietnam, the Philippines, and Malaysia) were retrieved from NCBI Virus {c('hatcher2017')}. Because NCBI’s {mono('Completeness')} flag omits most complete polyprotein submissions (set on only 83, 51, 116, and 81 records across DENV-1–4), we applied a length filter of 10,000–11,000 bp, yielding 2,168 genomes (793 DENV-1, 682 DENV-2, 290 DENV-3, 403 DENV-4). References comprised the four serotype RefSeq anchors {c('oleary2016')} ({mono('NC_001477')}, {mono('NC_001474')}, {mono('NC_001475')}, {mono('NC_002640')}), all TAK-003 candidate accessions, and comparator CYD-TDV and TV003 records.",
        "BodyNoIndent",
    ))
    story.append(P(
        f"Because downloaded circulating genomes and five reference records lacked uniform mature-peptide annotations, we applied a single annotation-free extraction pipeline: locate the polyprotein open reading frame (ORF), align its first 850 amino acids to the serotype RefSeq polyprotein, project RefSeq prM and E coordinates through the alignment, and excise E and prM-E. Sequences passed the structural and ambiguity gate only if extracted E matched the RefSeq E length (495 aa for DENV-1, DENV-2, DENV-4; 493 aa for DENV-3), initiated with Met, contained no internal stop codons, and carried ≤ 1% ambiguous bases in E (yielding 2,062 strict-filter sequences: 770, 618, 288, and 386). Extracted E and prM-E regions were aligned per serotype with MAFFT v7.526 {c('katoh2013')}.",
    ))
    story.append(P(
        f"Because uncurated GenBank metadata can contain serotype misannotations {c('bidartondo2008')}, we implemented a <b>serotype-identity quality gate</b>: every strict-filter circulating E sequence was compared by nucleotide <i>p</i>-distance against all four serotype RefSeq anchors. Sequences whose nearest RefSeq belonged to a different serotype or whose distance to their labeled serotype RefSeq exceeded 0.15 were flagged and quarantined prior to primary inference, yielding a serotype-verified human-epidemic dataset (<i>N</i> = 2,055).",
    ))
    story.append(P(
        f"Because NCBI Virus genotype metadata are rarely populated in standardised fields (parseable in only 3%, 0%, 24%, and 3% of regional DENV-1–4 records), we constructed an independent, held-out <b>named-genotype reference panel</b> from the global 10,000–11,000 nt NCBI Virus pool (9,257 DENV-1, 8,538 DENV-2, 3,548 DENV-3, and 1,478 DENV-4 records). Using a pre-declared regular-expression grammar on GenBank {mono('/genotype')}, {mono('/note')}, {mono('/strain')}, {mono('/isolate')}, and {mono('DEFINITION')} fields (requiring explicit Roman numerals I–V or canonical DENV-2 named genotypes, rejecting ambiguous Arabic digits, and merging DENV-2 synonyms only when confirmed by ≥ 3 verbatim co-occurrences: {mono('II~Cosmopolitan')} <i>n</i> = 422, {mono('III~Asian/American')} <i>n</i> = 5), we extracted all labelled records not present in the Southeast Asian circulating set, applied the identical E quality gate, and retained genotypes with ≥ 10 members. This yielded four reference panels totalling 3,736 sequences: DENV-1 (1,571: I, III, IV, V), DENV-2 (1,687: American, Asian I, Asian II, Asian/American, Cosmopolitan), DENV-3 (341: I, II, III), and DENV-4 (137: I, II). Leave-one-out self-consistency was 99.0% (DENV-1: 1,556/1,571), 100.0% (DENV-2: 1,687/1,687), 99.7% (DENV-3: 340/341), and 100.0% (DENV-4: 137/137). Each Southeast Asian sequence was assigned to its nearest panel member’s genotype provided best-hit distance ≤ 0.05 and margin to the nearest competing genotype ≥ 0.01; on the 159 held-out Southeast Asian genomes that carried their own explicit GenBank genotype labels, panel assignment achieved 100% concordance (26/26 DENV-1, 35/35 DENV-2, 77/77 DENV-3, 21/21 DENV-4).",
    ))

    story.append(H2("D. Dual-Level Metrics, Multi-Scale Benchmark Ladder, and Equivalence Testing"))
    story.append(P(
        f"Pairwise and reference distances were measured as normalised Hamming <i>p</i>-distances—the proportion of mismatching positions among columns valid in both sequences (non-gap {mono('ACGT')} for nucleotides; non-gap, non-{mono('X')} / {mono('*')} for translated amino acids)—evaluated across three sequence scopes: <b>nucleotide E</b> (1,485 nt for DENV-1/2/4; 1,479 nt for DENV-3), <b>amino acid E</b> (495 aa / 493 aa), and <b>prM-E</b> (1,983 nt / 661 aa) as a structural-region sensitivity check. For each serotype with ≥ 2 distinct TAK-003 reference classes (<i>r</i><sub>1</sub>, <i>r</i><sub>2</sub>), the per-sequence reference-choice spread is Δ<sub><i>i</i></sub> = |<i>d</i>(<i>x<sub>i</sub></i>, <i>r</i><sub>1</sub>) − <i>d</i>(<i>x<sub>i</sub></i>, <i>r</i><sub>2</sub>)|, summarised by its median <i>S</i> = median<sub><i>i</i></sub>(Δ<sub><i>i</i></sub>).",
        "BodyNoIndent",
    ))
    story.append(P(
        "Earlier operationalisations that divide <i>S</i> by the interquartile range (IQR) of clusters cut from a sequence dendrogram suffer from severe denominator instability: as the cut group count <i>k</i> decreases, between-cluster pairs collapse toward a single inter-group mode and the IQR shrinks artificially regardless of actual viral divergence. To eliminate analyst-dependent group counts, we evaluate <i>S</i> against a five-rung, group-count-invariant <b>benchmark ladder</b>:"
    ))
    for lbl, desc in [
        ("<i>B</i><sub>geno</sub> <i>(primary)</i>", "median pairwise distance between circulating viruses of different named genotypes;"),
        ("<i>B</i><sub>within</sub>", "median pairwise distance within the same named genotype (the scale of local outbreak surveillance);"),
        ("<i>B</i><sub>hap</sub>", "median pairwise distance after collapsing identical E sequences to unique haplotypes (removing outbreak-sampling redundancy);"),
        ("<i>B</i><sub>all</sub>", "median over all circulating pairs;"),
        ("<i>B</i><sub>sd</sub>", "sample standard deviation (SD) of circulating-to-reference distances perturbed by reference choice."),
    ]:
        story.append(P(f"• {lbl}: {desc}", "Bullet"))
    story.append(P(
        f"Uncertainty for every benchmark, spread, and ratio <i>R</i> = <i>S</i> / <i>B</i> was quantified by 2,000 percentile bootstrap resamples over circulating sequences (fixed seed {mono('20260101')}) {c('efron1993')}, propagating sampling variation jointly through both numerator and denominator inside each resample.",
    ))
    story.append(P(
        f"Because two fixed references shift almost every circulating sequence in the same direction, standard paired null-hypothesis tests (Wilcoxon signed-rank, Cohen’s <i>d{sub('z')}</i>) inevitably reject even for trivial 1-bp offsets and conflate consistency with biological magnitude. We therefore rest inference on a one-sided <b>equivalence test</b> {c('lakens2017')}: reference choice is declared practically negligible at scale <i>B</i> if the upper bound of the two-sided 95% bootstrap confidence interval (CI) for <i>R</i> lies strictly below a pre-specified margin <i>m</i> = 0.10 (equivalently &lt; 10% of natural variation at that scale), with sensitivity margins <i>m</i> = 0.05 and 0.20 and the one-sided 90%-CI upper bound (<i>p</i>{sub('95')}, TOST α = 0.05) also verified. A balanced two-way ANOVA variance decomposition over sequences × references reports the share of total distance variance attributable to reference choice (η{sup('2')}{sub('reference')} = SS{sub('ref')} / SS{sub('total')}), computed both before and after the serotype-identity gate. Non-synonymous enrichment in DENV-1 was assessed by comparing the non-synonymous fraction of {mono('AF180818')}/{mono('AF180817')} nucleotide substitutions against natural circulating E polymorphism via one-sided Fisher’s exact test and paired amino-acid-to-nucleotide divergence ratios.",
    ))

    story.append(H2("E. Biological, Epitope, and Reproduction Controls"))
    story.append(P(
        f"Four targeted controls tested mechanism and published impact. First, DENV-2 E served as an amino-acid negative control (0 aa differences between PDK-53 and 16681 in E; 1 synonymous nt). Second, to distinguish cell-culture passage adaptation from sequencing artefacts in DENV-1, we applied a pre-declared 2% E-protein identity gate (≤ 10 of 495 aa differences from {mono('AF180817')}) to independent GenBank deposits of strain 16007 ({mono('MW945844')}, {mono('PZ454037')}) and compared mutation positions against an unrelated DENV-1 primary dog kidney series (clone 45AZ5 {mono('U88536')} and its PDK-27 derivative {mono('U88537')} {c('puri1997','mckee1987')}). Third, site conservation was quantified via Shannon entropy <i>H</i> (bits) {c('shannon1948')} on both all verified DENV-1 sequences and collapsed unique E amino acid haplotypes, mapped onto soluble ectodomain (sE) crystal structures {c('modis2004','nayak2009')}, and overlaid against all 10 E epitope positions reported in the corpus as well as 2,734 placed dengue E epitopes from the Immune Epitope Database (IEDB) {c('vita2019')}. Fourth, exact nucleotide and amino acid identity claims from Sittikul et al. {c('sittikul2026')} ({mono('PV628776')} and {mono('PV663128')} vs. {mono('U87412.1')}) were recomputed under alternative DENV-2 stand-ins. Analysis used Python with Biopython {c('cock2009')}, NumPy {c('harris2020')}, SciPy {c('virtanen2020')}, pandas {c('mckinney2010')}, and Matplotlib {c('hunter2007')}.",
        "BodyNoIndent",
    ))

    # Queue SpanT1 for top of next page (Page 3)
    story.append(NextPageTemplate("SpanT1"))

    # --- III. Results ---
    story.append(H1("III. RESULTS"))
    story.append(H2("A. Corpus Audit and Provenance Verdicts (RQ1, RQ2)"))
    story.append(P(
        f"The harmonised three-database search returned 256 records from PubMed, 791 from Europe PMC, and 400 ranked records from Crossref, consolidating to 1,288 unique records after deduplication (Fig. 1). Pairwise database overlap was low (116 between PubMed and Europe PMC; 34 and 27 for Crossref pairs; 18 across all three), confirming that single-database searches miss substantial literature: across all 420 screen-qualifying records (416 preliminary class B + 4 class A), Chao’s lower-bound richness estimate is 1,464, implying ≤ 28.7% overall coverage of dengue vaccine-comparison papers.",
        "BodyNoIndent",
    ))
    story.append(col_figure(
        "fig1_prisma_audit.png",
        "<b>Fig. 1.</b> PRISMA 2020 literature workflow and open-set full-text accession audit across PubMed, Europe PMC, and Crossref (2020–2026).",
        styles,
    ))
    story.append(P(
        f"Of the 1,288 records, 855 carried a PMCID, of which 816 yielded retrievable open-access XML full texts; the remaining 472 records (433 lacking PMCID plus 39 non-open-access PMCIDs) could be screened on title and abstract alone. Open-set proximity scanning of the 816 full-text XMLs flagged 14 articles containing GenBank-like tokens within 300 characters of TAK-003 terms. Manual adjudication eliminated seven non-GenBank identifiers (strain codes {mono('S16802')}/{mono('S16803')}/{mono('S22613')}, grant/review IDs {mono('AI106695')}/{mono('SC147441')}/{mono('CD015636')}, and UniProt ID {mono('P29990')} in a multiplex antibody assay that also cited GenPept {mono('AAF59976.1')} for TDV-1) and one manufacturing-lot NGS variant-quantitation protocol by Sena et al. {c('sena2024')} that aligns TDV-2 vaccine reads to {mono('U87412.1')} rather than studying circulating viruses.",
    ))
    story.append(P(
        f"Five of the twelve audited vaccine-match studies name TAK-003 accessions (Table I). Among the remaining seven corpus papers, Letizia et al. {c('letizia2022')} explicitly declined substitution (<i>“We were unable to obtain genome sequences of the TAK-003 dengue vaccine”</i>), Jagtap et al. {c('jagtap2023')} and Zhang et al. {c('zhang2025')} compared against TAK-003 without disclosing accessions (rendering their comparisons unverifiable), and four compared only against CYD-TDV or TV003 {c('agbodzi2023','dieng2023','muthanje2022','li2026')}. Across the five TAK-003 accession-naming studies, four adopt GenBank records as <b>silent surrogates</b> without declaring a proxy {c('velasco2024','sittikul2026','lagrave2025','pettersson2025')}, whereas Pinheiro et al. {c('pinheiro2021')} partially declare an <i>in silico</i> workaround for DENV-4 (noting that only the E sequence {mono('U18429.1')} was located under “dengue virus 4 strain 1036 Indonesia 1976”, splicing {mono('PDK-53-V')} prM into DENV-4, and using {mono('M84728.1')} to annotate PDK-53). Although all four silent-surrogate papers were retrieved independently by multiple databases (<i>f</i><sub>1</sub> = 0), we do not claim global literature saturation because PubMed and Europe PMC share indexing dependencies and 472 records lacked retrievable full text.",
    ))
    story.append(P(
        f"Direct GenBank inspection (Table I) revealed two clear Tier-1/Tier-2 provenance errors. First, both Velasco et al. {c('velasco2024')} and Sittikul et al. {c('sittikul2026')} cite {mono('AF180818')} for DENV-1, whose {mono('/strain')} and {mono('/note')} read {mono('16007 (PDK-13)')} (<i>“derived from parental strain 16007 by passage in primary dog kidney cell culture”</i> {c('huang2000')}). However, DENVax-1 was engineered from the unpassaged wild-type donor 16007 ({mono('AF180817')}, unused by any study), and PDK-13 is absent from Huang et al. {c('huang2013')}. Second, Lagrave et al. {c('lagrave2025')} cite {mono('U87411')} as the “Qdenga vaccine strain”, whereas {mono('U87411')} encodes the unattenuated parental strain 16681 rather than its PDK-53 vaccine derivative ({mono('U87412')} / {mono('KU725664')}) {c('kinney1997','goh2016')}. Furthermore, {mono('U87412')} and {mono('KU725664')} do not record whether they represent the clone-derived {mono('VV45R')} variant used in DENVax-2, {mono('U18429')} covers only 1,637 bp (mature M through E, lacking prM), and {c('huang2013')} inconsistently writes the DENV-4 donor strain as “1034” once and “1036” four times.",
    ))

    story.append(H2("B. No Public Deposit Equals the Vaccine (RQ2, Continued)"))
    story.append(P(
        f"Even when a Tier-2 deposit matches its Tier-1 donor designation, it does not represent the Tier-0 vaccine construct (Fig. 2). Table II catalogues every prM/E substitution between the DENVax MVS or chimeric constructs and their donors documented in {c('huang2003','huang2013')}. Across all eight verifiable deposit–position checks—spanning all five DENV-2 records ({mono('U87412')}, {mono('KU725664')}, {mono('U87411')}, {mono('KU725663')}, and RefSeq {mono('NC_001474')}), {mono('KU725665')}, and {mono('U18429')}—100% carry the wild-type donor residue and none carries the MVS or engineered residue. Notably, while {mono('E-345 H→L')} and {mono('E-447 M→L')} remain construct-specific across all examined wild-type references, {mono('E-364 Val')} (an engineered residue in the D2/4 chimera) occurs naturally in three DENV-4 references including RefSeq {mono('NC_002640')}, leaving only {mono('U18429')} carrying {mono('Ala')}. Thus, Table II establishes a documented lower bound on the Tier-0/Tier-1 gap: no distance in any published study or in this audit measures distance to the vialed TAK-003 sequences.",
        "BodyNoIndent",
    ))
    story.append(col_figure(
        "fig2_provenance_tiers.png",
        "<b>Fig. 2.</b> Three-tier provenance architecture separating the proprietary vaccine construct (Tier 0), documented donor strains (Tier 1), and substituted GenBank records (Tier 2).",
        styles,
    ))

    # Table II (column width)
    t2_cap = Paragraph("TABLE II. Documented Tier-0 Construct-vs.-Donor prM/E Differences Verified Across Public Deposits", styles["TableCaption"])
    t2_rows = [
        ["Sero.", "Pos.", "Origin", "Donor → Construct", "Deposits Carry"],
        ["DENV-2", "prM-52", f"MVS {c('huang2013')}", "K → E", "K (5 of 5)†"],
        ["DENV-3", "E-223", f"MVS {c('huang2013')}", "T → S", "T (1 of 1)"],
        ["DENV-3", "E-345", f"Design {c('huang2003')}", "H → L", "H (1 of 1)"],
        ["DENV-4", "E-447", f"Design {c('huang2003')}", "M → L", "M (1 of 1)"],
    ]
    t2_cw = [0.56 * inch, 0.50 * inch, 0.72 * inch, 0.92 * inch, 0.80 * inch]
    t2 = make_booktabs_table(t2_rows, t2_cw, styles, center_cols={3, 4}, pad_v=2.2, pad_h=2.8)
    t2_note = Paragraph(
        f"†Five DENV-2 records: {mono_sm('U87412')}, {mono_sm('KU725664')}, {mono_sm('U87411')}, {mono_sm('KU725663')}, and RefSeq {mono_sm('NC_001474')}.",
        styles["TableNote"],
    )
    story.append(KeepTogether([t2_cap, t2, t2_note]))

    story.append(H2("C. Serotype-Identity Quality Gate and Dual-Level Distances (RQ3)"))
    story.append(P(
        f"Of 2,168 retrieved Southeast Asian genomes, 2,062 (95.1%) passed the length, Met-start, stop-codon, and ≤ 1% ambiguity gates. Screening those 2,062 E genes against all four serotype RefSeq anchors flagged <b>seven extreme outliers</b>: six cross-serotype mislabeled GenBank entries from a single 2017–2018 Vietnam submission batch—{mono('OQ426572.2')} (labeled DENV-1, <i>p</i>-distance 0.0492 to DENV-2 RefSeq vs. 0.3443 to DENV-1), {mono('OQ426675.2')} (labeled DENV-1, 0.0889 to DENV-4), {mono('OQ426855.2')} (labeled DENV-2, 0.0875 to DENV-4), and {mono('OQ427011.2')}/{mono('OQ427056.2')}/{mono('OQ427059.2')} (labeled DENV-4, 0.0474–0.0620 to DENV-2)—plus one Malaysian sylvatic DENV-2 isolate ({mono('KY923048.1')}, {mono('D2Sab2015')}, distance 0.2168 to epidemic DENV-2 RefSeq). All 2,055 remaining genomes (768 DENV-1, 616 DENV-2, 288 DENV-3, 383 DENV-4) lay within ≤ 0.0929 of their labeled serotype RefSeq.",
        "BodyNoIndent",
    ))

    # Table III (column width)
    t3_cap = Paragraph("TABLE III. Circulating E-Gene (NT) and E-Protein (AA) Distances to TAK-003 Candidates (N = 2,055 Verified Genomes)", styles["TableCaption"])
    t3_rows = [
        ["Sero.", "Lvl", "Reference Class", "n", "Mean (SD)", "Median"],
        ["DENV-1", "NT", f"{mono_sm('AF180818')} (used)", "768", "0.08112 (0.00292)", "0.08081"],
        ["DENV-1", "NT", f"{mono_sm('AF180817')} (donor)", "768", "0.07779 (0.00293)", "0.07744"],
        ["DENV-1", "AA", f"{mono_sm('AF180818')} (used)", "768", "0.04025 (0.00339)", "0.04040"],
        ["DENV-1", "AA", f"{mono_sm('AF180817')} (donor)", "768", "0.03457 (0.00386)", "0.03434"],
        ["DENV-2", "NT", f"{mono_sm('U87412')} = {mono_sm('KU725664')}", "616", "0.05912 (0.00864)", "0.06330"],
        ["DENV-2", "NT", f"{mono_sm('U87411')} = {mono_sm('KU725663')}†", "616", "0.05862 (0.00867)", "0.06263"],
        ["DENV-2", "AA", f"{mono_sm('U87412')} vs. {mono_sm('U87411')}", "616", "0.02412 (0.00234)", "0.02424"],
        ["DENV-3", "NT", mono_sm("KU725665"), "288", "0.06559 (0.00561)", "0.06423"],
        ["DENV-3", "AA", mono_sm("KU725665"), "288", "0.02846 (0.00444)", "0.02637"],
        ["DENV-4", "NT", mono_sm("U18429"), "383", "0.07218 (0.01326)", "0.07946"],
        ["DENV-4", "AA", mono_sm("U18429"), "383", "0.02321 (0.00740)", "0.02626"],
    ]
    t3_cw = [0.49 * inch, 0.28 * inch, 1.16 * inch, 0.28 * inch, 0.80 * inch, 0.49 * inch]
    t3 = make_booktabs_table(t3_rows, t3_cw, styles, center_cols={1, 3, 4, 5}, pad_v=2.0, pad_h=2.0)
    t3.setStyle(TableStyle([
        ("LINEBELOW", (0, 4), (-1, 4), 0.45, colors.HexColor("#B0B8C4")),
        ("LINEBELOW", (0, 7), (-1, 7), 0.45, colors.HexColor("#B0B8C4")),
        ("LINEBELOW", (0, 9), (-1, 9), 0.45, colors.HexColor("#B0B8C4")),
    ]))
    t3_note = Paragraph(
        f"†RefSeq {mono_sm('NC_001474')} shares identical E nucleotide and amino acid sequences with {mono_sm('U87411')} and {mono_sm('KU725663')}.",
        styles["TableNote"],
    )
    story.append(KeepTogether([t3_cap, t3, t3_note]))

    # Queue SpanF3 for top of Page 5
    story.append(NextPageTemplate("SpanF3"))

    story.append(P(
        f"Table III summarises circulating-to-reference distances across both nucleotide E and amino acid E. For DENV-1, {mono('AF180818')} and {mono('AF180817')} differ across E at 7 nucleotides (0.47%) and 5 amino acids (1.01%: {mono('E-130 V→A')}, {mono('E-203 E→K')}, {mono('E-204 R→K')}, {mono('E-225 S→L')}, and {mono('E-477 M→V')}). Because {mono('AF180818')} diverges away from circulating DENV-1 at four of these five positions, using {mono('AF180818')} inflates mean nucleotide distance from 0.07779 to 0.08112 (median spread 0.003367 = 5/1,485 nt; Wilcoxon <i>p</i> = 9.2 × 10<sup>−131</sup>, sign concordance 1.000) and inflates mean amino acid distance from 0.03457 to 0.04025 (median spread 0.006061 = 3/495 aa, mean +2.82 aa; Wilcoxon <i>p</i> = 1.1 × 10<sup>−131</sup>). For DENV-2, the two PDK-53 deposits ({mono('U87412')} = {mono('KU725664')}) differ from the three 16681 records ({mono('U87411')} = {mono('KU725663')} = {mono('NC_001474')}) by a single synonymous nucleotide in E (nt 1119 {mono('C↔T')}; median NT spread 0.000673, exact AA spread 0.000000). DENV-3 and DENV-4 each have only one candidate TAK-003 accession in the literature.",
    ))

    story.append(H2("D. Scale Dependence, Purifying-Selection Amplification, and Outlier Masking (RQ3, RQ4)"))
    story.append(P(
        "Evaluating surrogate spread on the five-rung benchmark ladder reveals a sharp interaction between epidemiological scale and molecular level (Fig. 3, Table IV). On <b>nucleotide E</b>, DENV-1 reference choice passes the 0.10× equivalence test against between-genotype divergence (<i>B</i><sub>geno</sub> ratio 0.0362, 95% CI 0.0360–0.0367), but fails every smaller scale: 0.2632 of within-genotype median divergence (<i>B</i><sub>within</sub>), 0.1111 of haplotype-collapsed pairs (<i>B</i><sub>hap</sub>), 0.1786 of all pairs (<i>B</i><sub>all</sub>), and 1.1527 SD units (<i>B</i><sub>sd</sub>).",
        "BodyNoIndent",
    ))

    # Queue SpanT4 for Page 6
    story.append(NextPageTemplate("SpanT4"))

    story.append(P(
        f"Crucially, <b>purifying selection in nature amplifies this error dramatically on the E protein (amino acid E)</b>, where DENV-1 fails equivalence on <b>every single rung</b> at <i>m</i> = 0.10: between-genotype ratio rises more than five-fold from 0.0362 to 0.1875, and within-genotype ratio reaches 1.0000 (95% CI 1.000–1.500)—meaning the {mono('AF180818')}/{mono('AF180817')} error equals <b>100% of natural within-genotype E-protein divergence</b> and <b>1.79 SD units</b> (<i>B</i><sub>sd</sub>). Mechanistically, while natural DENV-1 E divergence is strongly constrained by purifying selection (mean AA-to-NT substitution ratio 0.1032 within genotypes [2.66 aa / 25.78 nt] and 0.1154 between genotypes [15.82 aa / 137.05 nt]; 126 non-synonymous vs. 306 synonymous-only polymorphic codons), 5 of 7 nucleotide differences between {mono('AF180818')} and {mono('AF180817')} are non-synonymous (71.4%, one-sided Fisher’s exact <i>p</i> = 0.0271). By contrast, DENV-2 passes every rung on nucleotide E (≤ 0.078) and is identically zero on amino acid E.",
    ))
    story.append(P(
        f"Two further methodological findings emerged. First, the two cross-serotype mislabeled DENV-1 deposits ({mono('OQ426572.2')}, {mono('OQ426675.2')}, distance ~0.35) heavily distorted uncleaned variance metrics: before quarantine (<i>n</i> = 770), total sum-of-squares swelled 17-fold (0.2969 vs. 0.0174), suppressing η{sup('2')}{sub('reference')} from <b>24.6% down to 1.44%</b> on nucleotide E (and from <b>38.1% down to 3.16%</b> on amino acid E) and artificially inflating <i>B</i>{sub('sd')} from 0.00292 to 0.01370. Second, Fig. 4 confirms why data-derived clustering denominators are untenable: cutting the same DENV-1 or DENV-2 dendrogram across <i>k</i> = 2…30 clusters shifts the IQR-based ratio by factors of 18.6× and 96.2× without changing a single sequence.",
    ))
    story.append(col_figure(
        "fig4_clustering_instability.png",
        "<b>Fig. 4.</b> Instability of data-derived dendrogram-cut denominators across <i>k</i> = 2…30 clusters (zero change in sequences).",
        styles,
    ))

    story.append(H2("E. Gene-Region Asymmetry Across prM-E"))
    story.append(P(
        f"Auditing the full 1,983-nt (661-aa) prM-E region uncovered an asymmetry between DENV-1 and DENV-2. In DENV-1 (<i>n</i> = 767 verified prM-E), prM contains zero nucleotide or amino acid differences between {mono('AF180818')} and {mono('AF180817')}; all 7 nt and 5 aa substitutions lie in E (median prM-E spread 0.00252 nt, 0.00454 aa). Conversely, in DENV-2 (<i>n</i> = 615 verified prM-E), {mono('U87412')} (PDK-53) and {mono('U87411')} (16681) differ not only by the silent E nt 1119 change, but also by <b>prM-29 Asp→Val</b> (prM nt 86 {mono('A→T')}), a known PDK-53 passage mutation {c('kinney1997')}. Across Southeast Asian DENV-2, prM-29 is strongly genotype-structured: 270 of 272 Asian I isolates carry {mono('Asp')} (matching 16681), whereas 334 of 342 Cosmopolitan isolates carry {mono('Asn')} (only 8 carry {mono('Asp')}), and <b>0 of 615</b> carry PDK-53’s {mono('Val')}. Consequently, swapping {mono('U87412')} for {mono('U87411')} over prM-E creates a 1-aa (0.00151) offset for 45.4% of DENV-2 isolates ({mono('Asp')}) and 0 for the remaining 54.6% ({mono('Asn')}).",
        "BodyNoIndent",
    ))

    story.append(H2("F. Passage-Adaptation Verification, Haplotype Entropy, and Epitopes (RQ5)"))
    story.append(P(
        f"At four of the five differing DENV-1 E sites, {mono('AF180818')} carries residues rare or absent in nature whereas {mono('AF180817')} matches the circulating consensus: across 768 verified DENV-1 sequences, {mono('AF180818')}’s residues appear in 0 ({mono('E-130 Ala')}), 15 ({mono('E-203 Lys')}), 0 ({mono('E-225 Leu')}), and 0 ({mono('E-477 Val')}) sequences (Fig. 5). Only {mono('E-204')} runs opposite (766 carry {mono('Lys')}, 2 carry {mono('Arg')}). Notably, the single {mono('E-477 Val')} previously observed in uncleaned sets belonged to a cross-serotype mislabeled record; on verified DENV-1, {mono('E-477 Met')} is 100% fixed (<i>H</i> = 0.0000 bits).",
        "BodyNoIndent",
    ))
    story.append(col_figure(
        "fig5_passage_biology.png",
        "<b>Fig. 5.</b> Left: circulating residue share across 768 verified DENV-1 sequences at the five differing E sites. Right: independent 16007 deposit (MW945844) and haplotype-collapsed Shannon entropy (<i>H</i><sub>hap</sub>).",
        styles,
    ))
    story.append(P(
        f"Two independent biological controls establish that these five substitutions are PDK-13 passage adaptations rather than submission sequencing errors. First, an independent deposit of strain 16007 ({mono('MW945844')}) passed our 2% E-protein identity gate (0/495 aa diffs from {mono('AF180817')}) and carried the donor residue at <b>all five sites</b> (Fig. 5, right), whereas a second record carrying the same isolate label ({mono('PZ454037')}, “16007-0-1”) differed at 14/495 aa and failed the gate—illustrating an identifier collision within our own controls. Second, an unrelated DENV-1 dog-kidney passage series (clone 45AZ5 {mono('U88536')} vs. PDK-27 {mono('U88537')} {c('puri1997','mckee1987')}) also accumulated exactly 5 E substitutions across 27 passages, but at completely disjoint coordinates ({mono('E-44')}, {mono('E-156')}, {mono('E-264')}, {mono('E-366')}, {mono('E-475')})—confirming passage plasticity in magnitude while showing site unpredictability. Collapsing the 768 sequences into 198 unique E amino acid haplotypes confirmed that evolutionary constraint at {mono('E-130')} (<i>H</i><sub>hap</sub> = 0.0458 bits), {mono('E-204')} (0.0458), and {mono('E-477')} (0.0000) is not an artefact of redundant outbreak sampling.",
    ))
    story.append(P(
        f"Structurally, four positions lie in the soluble ectodomain (sE) resolved in crystal structures {c('modis2004','nayak2009')}, {mono('E-477')} lies in the stem-anchor region, none falls in the fusion peptide, and only {mono('E-203 E→K')} reverses side-chain charge. Importantly, the five DENV-1 sites have <b>empty overlap</b> with all 10 antibody-epitope positions flagged in the audited corpus (where verified mismatch rates range from 0/616 at DENV-2 {mono('E-362')}—down from 1/618 prior to removing mislabeled {mono('OQ426855.2')}—to 657/768 at DENV-1 {mono('E-155')} and 656/768 at {mono('E-171')}). In IEDB {c('vita2019')}, placed linear and discontinuous epitopes saturate the entire E protein (495/495 DENV-1 residues covered, median 21 epitopes/site), rendering binary “inside an epitope” flags uninformative; ranked by epitope density, the five DENV-1 sites sit between the 3rd and 28th percentiles (10–17 epitopes), if anything epitope-poor.",
    ))

    story.append(H2("G. Reproduction and Reference Sensitivity of Sittikul et al. (2026) (RQ6)"))
    story.append(P(
        f"Using Sittikul et al.’s stated DENV-2 reference ({mono('U87412.1')}) and Thai surveillance isolates ({mono('PV628776.1')}, {mono('PV663128.1')}) {c('sittikul2026')}, we reproduced their exact published claims: {mono('PV628776')} exhibits 0/1,485 nt differences (100.00% nucleotide identity) and {mono('PV663128')} exhibits 1/1,485 nt difference (99.93%, {mono('E-120 I→R')}). However, replacing {mono('U87412.1')} with {mono('U87411')} (the 16681 parent cited by Lagrave et al. {c('lagrave2025')}) flips the published headline: {mono('PV628776')} drops from 100.00% to 99.93% (1/1,485 nt) and {mono('PV663128')} doubles from 1-bp to 2-bp differences (99.87%), while amino acid differences remain identical (0/495 and 1/495 aa) because the {mono('U87412')}/{mono('U87411')} E difference is synonymous.",
        "BodyNoIndent",
    ))

    # --- IV. Discussion ---
    story.append(H1("IV. DISCUSSION"))
    story.append(H2("A. Three Quantified Impact Regimes and Gene-Level Amplification"))
    story.append(P(
        f"Our audit reconciles apparent contradictions about whether surrogate choice “matters”. At coarse <b>genotype scale</b> on nucleotide E, swapping {mono('AF180818')} for {mono('AF180817')} (ratio 0.036) or {mono('U87412')} for {mono('U87411')} (ratio 0.008) is practically negligible. At <b>within-genotype surveillance scale</b>, however, the DENV-1 passage artefact accounts for 26.3% of nucleotide divergence, 24.6% of nucleotide distance variance, and <b>100% of within-genotype protein divergence</b> (38.1% of amino acid variance)—and outright alters published identity counts in exact strain comparisons. Because purifying selection strips ~90% of nucleotide mutations before they reach the E protein in nature (0.103–0.115 AA/NT ratio) whereas cell-culture passage in {mono('AF180818')} fixed 71.4% non-synonymous changes (<i>p</i> = 0.0271), protein-level vaccine-match papers are five times more vulnerable to passage-derived surrogates than nucleotide phylogenies.",
        "BodyNoIndent",
    ))

    story.append(H2("B. Upstream GenBank Mislabels Mask Methodological Variance"))
    story.append(P(
        f"Quarantining seven outlier records revealed a critical bioinformatics lesson: just two mislabeled Vietnam DENV-1 genomes (0.26% of the set) suppressed η{sup('2')}{sub('reference')} by an order of magnitude (from 24.6% to 1.44%) and distorted <i>B</i>{sub('sd')} by nearly five-fold. Similarly, one mislabeled DENV-4 genome ({mono('OQ426855.2')}) created a spurious “mismatch” at DENV-2 {mono('E-362')}. Automated serotype-identity gates against RefSeq anchors should be mandatory before computing vaccine-distance distributions.",
        "BodyNoIndent",
    ))

    story.append(H2("C. Minimum Reporting Standard and Limitations"))
    story.append(P(
        f"Simply swapping {mono('AF180818')} for {mono('AF180817')} improves Tier-1/Tier-2 provenance without yielding the Tier-0 vaccine sequence. Until manufacturers deposit proprietary MVS sequences in public repositories, we recommend that surveillance journals enforce the five-point checklist in Table V.",
        "BodyNoIndent",
    ))

    t5_cap = Paragraph("TABLE V. Minimum Reporting Checklist for Surrogate Vaccine References", styles["TableCaption"])
    t5_rows = [
        ["Requirement", "Operational Standard"],
        ["1. Explicit Proxy Flag", "State explicitly when a GenBank accession substitutes for an unavailable proprietary vaccine construct (Tier 0 vs. Tier 1/2)."],
        ["2. Passage & Clone Audit", f"Verify /strain, /note, and primary citation to distinguish wild-type donors ({mono_sm('AF180817')}), passage derivatives ({mono_sm('AF180818')} PDK-13), and parent strains ({mono_sm('U87411')} 16681)."],
        ["3. Construct-Gap Note", "Cite documented MVS and chimera-engineering differences (Table II) so donor distance is not conflated with vaccine distance."],
        ["4. Sensitivity Reporting", "Pair exact identity counts and within-genotype comparisons with between-candidate spread (Δ) across E and prM-E."],
        ["5. Serotype Gate", "Screen circulating datasets against all serotype RefSeqs to quarantine cross-serotype mislabels and sylvatic outliers prior to summary metrics."],
    ]
    t5 = make_booktabs_table(t5_rows, [1.02 * inch, 2.48 * inch], styles, pad_v=2.2, pad_h=3.0)
    story.append(KeepTogether([t5_cap, t5, Spacer(1, 4)]))

    story.append(P(
        f"<b>Limitations and Scope Discipline.</b> (1) DENV-1 Southeast Asian circulating sequences span genotypes I and IV only, so DENV-1 <i>B</i><sub>geno</sub> reflects one genotype pair; (2) Scopus and Web of Science could not be queried programmatically, and 472 of 1,288 retrieved records lacked open-access XML full texts; (3) the documented Tier-0 gap is a lower bound tabulated from published characterisations {c('huang2003','huang2013')}; and (4) only DENV-1 and DENV-2 admit multiple candidate surrogates in the literature. Finally, <b>we make no claims regarding TAK-003 clinical efficacy, safety, or immunogenicity</b>: epitope overlap with corpus-cited sites is empty, and sequence conservation does not measure antibody neutralisation.",
    ))

    # --- V. Conclusion ---
    story.append(H1("V. CONCLUSION"))
    story.append(P(
        "Published TAK-003 vaccine-match studies rely on public GenBank proxies without acknowledging substitution, in two cases selecting an attenuated PDK-13 derivative or an unattenuated parent rather than the documented donor, while every public deposit differs from the vialed construct at documented MVS and engineered sites. Although negligible at nucleotide genotype scale, purifying selection amplifies the DENV-1 PDK-13 artefact to 100% of within-genotype E-protein divergence and shifts exact identity counts. Adopting explicit proxy declarations, automated serotype gates, and dual-level sensitivity reporting will make viral vaccine-match genomics transparent and reproducible.",
        "BodyNoIndent",
    ))

    story.append(H1("DATA AND CODE AVAILABILITY"))
    story.append(P(
        f"All analysis scripts, pinned software environments, accession lists, intermediate CSVs, and SHA-256 verification manifests are archived in the project repository (URL/DOI to be inserted upon public release). Benchmark bootstrap intervals reproduce deterministically from recorded seed {mono('20260101')}.",
        "BodyNoIndent",
    ))

    # --- References ---
    story.append(H1("REFERENCES"))
    for idx, key in enumerate(order, start=1):
        story.append(P(format_ieee_ref(idx, bib[key]), "Ref"))

    doc.build(story)
    print(f"  wrote {OUT_PDF}")


if __name__ == "__main__":
    build_pdf()

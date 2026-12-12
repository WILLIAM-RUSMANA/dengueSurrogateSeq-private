#!/usr/bin/env python3
r"""
build_pdf_v4.py -- Render report/report_4.tex + report/refs4.bib + report/figures_v4/*.png
into a two-column IEEE-style PDF: report/report_content_4.pdf.

Unlike build_pdf_v3.py, the prose is NOT duplicated in this file: report_4.tex is
the single source of truth and this module is a small LaTeX-subset renderer for it.

Supported subset
  \section, \section*, \subsection, paragraphs, itemize/enumerate (with \item[..]),
  figure / figure* / table / table* floats with \caption, \label and \ref,
  booktabs rules inside tabular, an optional "% widths: a b c" comment (inches),
  and inline \texttt \emph \textit \textbf \cite \ref, --, ---, ``quotes'', \%, \&,
  \_, \{, \}, \textbackslash, plus simple $...$ math (sub/superscripts, \eta,
  \Delta, \le, \ge, \times, \sim, \rightarrow, \ldots, \mathrm, \text).

Strict checks: every \cite key must exist in refs4.bib, every bib entry must be
cited, every \ref must resolve, and no raw backslash may survive into the PDF.

Usage:
    C:\Users\willi\AppData\Local\Python\bin\python.exe report/build_pdf_v4.py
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
TEX_PATH = os.path.join(HERE, "report_4.tex")
BIB_PATH = os.path.join(HERE, "refs4.bib")
OUT_PDF = os.path.join(HERE, "report_content_4.pdf")

PAGE_W, PAGE_H = letter
MARGIN_L = MARGIN_R = 0.58 * inch
MARGIN_T = 0.58 * inch
MARGIN_B = 0.56 * inch
GUTTER = 0.24 * inch
FULL_W = PAGE_W - MARGIN_L - MARGIN_R
COL_W = (FULL_W - GUTTER) / 2.0
BODY_H = PAGE_H - MARGIN_T - MARGIN_B

ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

def register_fonts() -> None:
    fdir = r"C:\Windows\Fonts"
    pdfmetrics.registerFont(TTFont("TimesNew", os.path.join(fdir, "times.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-Bold", os.path.join(fdir, "timesbd.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-Italic", os.path.join(fdir, "timesi.ttf")))
    pdfmetrics.registerFont(TTFont("TimesNew-BoldItalic", os.path.join(fdir, "timesbi.ttf")))
    pdfmetrics.registerFontFamily(
        "TimesNew", normal="TimesNew", bold="TimesNew-Bold",
        italic="TimesNew-Italic", boldItalic="TimesNew-BoldItalic",
    )
    pdfmetrics.registerFont(TTFont("Consolas", os.path.join(fdir, "consola.ttf")))
    pdfmetrics.registerFont(TTFont("Consolas-Bold", os.path.join(fdir, "consolab.ttf")))
    pdfmetrics.registerFontFamily("Consolas", normal="Consolas", bold="Consolas-Bold")


# ---------------------------------------------------------------------------
# BibTeX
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


_ACCENTS = {
    r"\'a": "á", r"\'e": "é", r"\'i": "í", r"\'o": "ó", r"\'u": "ú",
    r"\"a": "ä", r"\"e": "ë", r"\"i": "ï", r"\"o": "ö", r"\"u": "ü",
    r"\c c": "ç", r"\c{c}": "ç",
}


def clean_bib_text(s: str) -> str:
    for k, v in _ACCENTS.items():
        s = s.replace("{" + k + "}", v).replace(k, v)
    s = s.replace("{", "").replace("}", "")
    return s.replace("---", "—").replace("--", "–")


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


def format_ieee_ref(num: int, e: dict[str, str]) -> str:
    parts = [f"[{num}] {escape(fmt_authors(e.get('author', '')))}, “{escape(clean_bib_text(e.get('title', '')))},”"]
    if e.get("journal"):
        parts.append(f"<i>{escape(clean_bib_text(e['journal']))}</i>,")
    elif e.get("booktitle"):
        parts.append(f"in <i>{escape(clean_bib_text(e['booktitle']))}</i>,")
    elif e.get("publisher"):
        parts.append(f"{escape(clean_bib_text(e['publisher']))},")
    elif e.get("howpublished"):
        parts.append(f"{escape(clean_bib_text(e['howpublished']))},")
    for fld, pre in (("volume", "vol. "), ("number", "no. "), ("pages", "pp. ")):
        if e.get(fld):
            parts.append(f"{pre}{escape(clean_bib_text(e[fld]))},")
    if e.get("year"):
        parts.append(f"{escape(e['year'])}.")
    if e.get("doi"):
        parts.append(f"doi: {escape(e['doi'])}.")
    elif e.get("url"):
        parts.append(f"{escape(e['url'])}.")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Brace-aware helpers
# ---------------------------------------------------------------------------

def read_group(s: str, i: int) -> tuple[str, int]:
    """s[i] == '{'; return (contents, index just past matching '}')."""
    assert s[i] == "{"
    depth, j = 0, i
    while j < len(s):
        ch = s[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
        j += 1
    raise ValueError("unbalanced braces near: " + s[i : i + 60])


def find_macro_arg(s: str, macro: str) -> str | None:
    m = re.search(r"\\" + macro + r"\s*\{", s)
    if not m:
        return None
    return read_group(s, m.end() - 1)[0]


# ---------------------------------------------------------------------------
# Inline LaTeX -> reportlab mini-HTML
# ---------------------------------------------------------------------------

MATH_SYMBOLS = {
    "eta": "η", "Delta": "Δ", "alpha": "α", "beta": "β", "mu": "μ", "chi": "χ",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "times": "×", "sim": "~",
    "approx": "≈", "pm": "±", "rightarrow": "→", "to": "→", "leftrightarrow": "↔",
    "ldots": "…", "cdot": "·", "neq": "≠", "ll": "≪", "gg": "≫", "infty": "∞",
}

TEXT_SYMBOLS = {
    "textbackslash": "\\", "ldots": "…", "dots": "…", "emdash": "—",
    "LaTeX": "LaTeX", "TeX": "TeX", "copyright": "©",
}


def _mono(inner_html: str) -> str:
    return f'<font face="Consolas" size="7.8">{inner_html}</font>'


def _mono_sm(inner_html: str) -> str:
    return f'<font face="Consolas" size="6.7">{inner_html}</font>'


class Inline:
    """Converts a LaTeX fragment to reportlab paragraph markup."""

    def __init__(self, citer, refs: dict[str, str], small_mono: bool = False,
                 unknown: set[str] | None = None):
        self.citer = citer
        self.refs = refs
        self.mono = _mono_sm if small_mono else _mono
        self.unknown = unknown if unknown is not None else set()

    # -- math ------------------------------------------------------------
    def math(self, s: str) -> str:
        out: list[str] = []
        i = 0
        while i < len(s):
            ch = s[i]
            if ch == "\\":
                m = re.match(r"\\([A-Za-z]+)", s[i:])
                if not m:
                    out.append(escape(s[i + 1]))
                    i += 2
                    continue
                name = m.group(1)
                i += m.end()
                if name in ("mathrm", "text", "mathit", "mathbf"):
                    while i < len(s) and s[i] == " ":
                        i += 1
                    arg, i = read_group(s, i)
                    body = escape(arg)
                    if name == "mathbf":
                        body = f"<b>{body}</b>"
                    elif name == "mathit":
                        body = f"<i>{body}</i>"
                    out.append(body)
                elif name in MATH_SYMBOLS:
                    out.append(MATH_SYMBOLS[name])
                else:
                    self.unknown.add(name)
                    out.append(escape(name))
            elif ch in "^_":
                tag = "super" if ch == "^" else "sub"
                i += 1
                if i < len(s) and s[i] == "{":
                    arg, i = read_group(s, i)
                else:
                    arg, i = s[i], i + 1
                out.append(f'<font size="6.0"><{tag}>{self.math(arg)}</{tag}></font>')
            elif ch == "{":
                arg, i = read_group(s, i)
                out.append(self.math(arg))
            elif ch.isalpha():
                m = re.match(r"[A-Za-z]+", s[i:])
                out.append(f"<i>{escape(m.group(0))}</i>")
                i += m.end()
            else:
                out.append(escape(ch))
                i += 1
        return "".join(out)

    # -- text ------------------------------------------------------------
    def __call__(self, s: str) -> str:
        out: list[str] = []
        i = 0
        while i < len(s):
            ch = s[i]
            if ch == "%":  # comment to end of line
                nl = s.find("\n", i)
                i = len(s) if nl < 0 else nl + 1
                continue
            if ch == "$":
                j = s.index("$", i + 1)
                out.append(self.math(s[i + 1 : j]))
                i = j + 1
                continue
            if ch == "\\":
                m = re.match(r"\\([A-Za-z]+)\*?", s[i:])
                if not m:
                    nxt = s[i + 1] if i + 1 < len(s) else ""
                    if nxt in "%&_${}#":
                        out.append(escape(nxt))
                        i += 2
                        continue
                    i += 2
                    continue
                name = m.group(1)
                i += m.end()
                if name in ("texttt", "emph", "textit", "textbf", "cite", "ref", "label",
                            "textsc", "underline"):
                    while i < len(s) and s[i] in " \n":
                        i += 1
                    arg, i = read_group(s, i)
                    if name == "texttt":
                        out.append(self.mono(self(arg)))
                    elif name in ("emph", "textit"):
                        out.append(f"<i>{self(arg)}</i>")
                    elif name in ("textbf", "textsc"):
                        out.append(f"<b>{self(arg)}</b>")
                    elif name == "underline":
                        out.append(f"<u>{self(arg)}</u>")
                    elif name == "cite":
                        out.append(self.citer(arg))
                    elif name == "ref":
                        key = arg.strip()
                        if key not in self.refs:
                            sys.exit(f"ERROR: \\ref to unknown label '{key}'")
                        out.append(self.refs[key])
                    # \label: drop
                elif name in TEXT_SYMBOLS:
                    out.append(escape(TEXT_SYMBOLS[name]))
                    while i < len(s) and s[i] == " ":
                        i += 1
                elif name in ("small", "footnotesize", "centering", "normalsize",
                              "scriptsize", "noindent", "par"):
                    pass
                else:
                    self.unknown.add(name)
                    out.append(escape(name))
                continue
            if s.startswith("---", i):
                out.append("—")
                i += 3
                continue
            if s.startswith("--", i):
                out.append("–")
                i += 2
                continue
            if s.startswith("``", i):
                out.append("“")
                i += 2
                continue
            if s.startswith("''", i):
                out.append("”")
                i += 2
                continue
            if ch == "`":
                out.append("‘")
                i += 1
                continue
            if ch == "'":
                out.append("’")
                i += 1
                continue
            if ch == "~":
                out.append(" ")
                i += 1
                continue
            if ch == "\n":
                out.append(" ")
                i += 1
                continue
            out.append(escape(ch))
            i += 1
        return re.sub(r"  +", " ", "".join(out))


class Citer:
    """Numbers citation keys by order of first appearance."""

    def __init__(self, bib: dict[str, dict[str, str]]):
        self.bib = bib
        self.order: list[str] = []
        self.num: dict[str, int] = {}

    def __call__(self, arg: str) -> str:
        nums = []
        for key in [k.strip() for k in arg.split(",") if k.strip()]:
            if key not in self.bib:
                sys.exit(f"ERROR: citation key '{key}' is not in refs4.bib")
            if key not in self.num:
                self.order.append(key)
                self.num[key] = len(self.order)
            nums.append(self.num[key])
        return "[" + "], [".join(str(n) for n in nums) + "]"


# ---------------------------------------------------------------------------
# Document parsing
# ---------------------------------------------------------------------------

def parse_document(tex: str):
    title = " ".join((find_macro_arg(tex, "title") or "").split())
    author_raw = find_macro_arg(tex, "author") or ""
    authors: list[tuple[str, str]] = []
    for m in re.finditer(r"\\IEEEauthorblockN\s*\{", author_raw):
        name = read_group(author_raw, m.end() - 1)[0]
        rest = author_raw[m.end():]
        a = re.search(r"\\IEEEauthorblockA\s*\{", rest)
        affil = read_group(rest, a.end() - 1)[0] if a else ""
        affil = re.sub(r"\\textit\s*\{([^}]*)\}", r"\1", affil)
        affil = "|".join(" ".join(x.split()) for x in affil.split("\\\\") if x.strip())
        authors.append((" ".join(name.split()), affil))

    body = tex[tex.index("\\maketitle") + len("\\maketitle"):]
    if "\\bibliographystyle" in body:
        body = body[: body.index("\\bibliographystyle")]
    lines = body.split("\n")

    blocks: list[dict] = []
    para: list[str] = []

    def flush() -> None:
        txt = " ".join(x.strip() for x in para).strip()
        del para[:]
        if txt:
            blocks.append({"kind": "para", "text": txt})

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("%"):
            i += 1
            continue
        env = re.match(r"\\begin\{(abstract|IEEEkeywords|itemize|enumerate|figure\*?|table\*?)\}", stripped)
        if env:
            name = env.group(1)
            end = "\\end{" + name + "}"
            j, buf = i + 1, []
            while j < len(lines) and lines[j].strip() != end:
                buf.append(lines[j])
                j += 1
            flush()
            blocks.append(parse_env(name, buf))
            i = j + 1
            continue
        m = re.match(r"\\(section|subsection)(\*?)\s*\{", stripped)
        if m:
            flush()
            head = read_group(stripped, stripped.index("{"))[0]
            blocks.append({"kind": m.group(1), "starred": bool(m.group(2)), "text": head})
            i += 1
            continue
        lab = re.fullmatch(r"\\label\{([^}]*)\}", stripped)
        if lab and blocks and blocks[-1]["kind"] in ("section", "subsection"):
            blocks[-1]["label"] = lab.group(1).strip()
            i += 1
            continue
        if not stripped:
            flush()
            i += 1
            continue
        para.append(lines[i])
        i += 1
    flush()
    return title, authors, blocks


def parse_env(name: str, buf: list[str]) -> dict:
    text = "\n".join(buf)
    if name in ("abstract", "IEEEkeywords"):
        return {"kind": name, "text": " ".join(text.split())}

    if name in ("itemize", "enumerate"):
        items: list[tuple[str | None, str]] = []
        for raw in re.split(r"(?m)^\s*(?=\\item)", text):
            raw = raw.strip()
            if not raw.startswith("\\item"):
                continue
            rest = raw[len("\\item"):].strip()
            label = None
            if rest.startswith("["):
                depth, k = 0, 0
                while k < len(rest):
                    if rest[k] == "[":
                        depth += 1
                    elif rest[k] == "]":
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                label = rest[1:k]
                rest = rest[k + 1:].strip()
            items.append((label, " ".join(rest.split())))
        return {"kind": "list", "ordered": name == "enumerate", "items": items}

    span = name.endswith("*")
    caption = " ".join((find_macro_arg(text, "caption") or "").split())
    label = (find_macro_arg(text, "label") or "").strip()

    if name.startswith("figure"):
        g = re.search(r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^}]*)\}", text)
        if not g:
            sys.exit("ERROR: figure without \\includegraphics")
        return {"kind": "figure", "span": span, "path": g.group(1).strip(),
                "caption": caption, "label": label}

    widths: list[float] = []
    wm = re.search(r"%\s*widths:\s*([0-9eE.+\-\s]+)", text)
    if wm:
        widths = [float(x) * inch for x in wm.group(1).split()]

    tb = re.search(r"\\begin\{tabular\}\s*\{", text)
    if not tb:
        sys.exit("ERROR: table without tabular")
    colspec, after = read_group(text, tb.end() - 1)
    tab_body = text[after : text.index("\\end{tabular}", after)]
    if not widths:
        ps = re.findall(r"p\{([0-9.]+)(in|cm|mm)\}", colspec)
        if ps:
            unit = {"in": inch, "cm": inch / 2.54, "mm": inch / 25.4}
            widths = [float(v) * unit[u] for v, u in ps]
        else:
            ncol = max(1, len(re.findall(r"[lcr]", colspec)))
            avail = FULL_W if span else COL_W
            widths = [avail / ncol] * ncol

    rows: list[list[str]] = []
    midrules: set[int] = set()
    for raw in tab_body.split("\\\\"):
        chunk = raw
        for rule in ("\\toprule", "\\midrule", "\\bottomrule"):
            chunk = chunk.replace(rule, "")
        if "\\midrule" in raw and rows:
            midrules.add(len(rows) - 1)
        cells = [c.strip() for c in re.split(r"(?<!\\)&", chunk)]
        if len(cells) == 1 and not cells[0].strip():
            continue
        rows.append(cells)

    note = ""
    fl = re.search(r"\\begin\{flushleft\}(.*?)\\end\{flushleft\}", text, re.S)
    if fl:
        note = " ".join(fl.group(1).replace("\\footnotesize", " ").split())

    return {"kind": "table", "span": span, "caption": caption, "label": label,
            "widths": widths, "rows": rows, "midrules": midrules, "note": note}


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

def make_styles() -> dict[str, ParagraphStyle]:
    S = lambda **kw: ParagraphStyle(**kw)
    return {
        "Title": S(name="Title", fontName="TimesNew-Bold", fontSize=16.0, leading=19.5,
                   alignment=TA_CENTER, textColor=colors.HexColor("#111111"), spaceAfter=6),
        "AuthorName": S(name="AuthorName", fontName="TimesNew-Bold", fontSize=9.5, leading=11.5,
                        alignment=TA_CENTER, textColor=colors.HexColor("#111111")),
        "Abstract": S(name="Abstract", fontName="TimesNew", fontSize=8.4, leading=10.9,
                      alignment=TA_JUSTIFY, textColor=colors.HexColor("#111111"), spaceAfter=4),
        "Keywords": S(name="Keywords", fontName="TimesNew-Italic", fontSize=8.2, leading=10.2,
                      alignment=TA_JUSTIFY, textColor=colors.HexColor("#222222"), spaceAfter=8),
        "Section": S(name="Section", fontName="TimesNew-Bold", fontSize=10.0, leading=12.5,
                     alignment=TA_CENTER, spaceBefore=9, spaceAfter=4, keepWithNext=True,
                     textColor=colors.HexColor("#111111")),
        "Subsection": S(name="Subsection", fontName="TimesNew-BoldItalic", fontSize=9.3, leading=11.5,
                        alignment=TA_LEFT, spaceBefore=6, spaceAfter=2.5, keepWithNext=True,
                        textColor=colors.HexColor("#111111")),
        "Body": S(name="Body", fontName="TimesNew", fontSize=9.0, leading=11.0,
                  alignment=TA_JUSTIFY, firstLineIndent=10, spaceAfter=3.5,
                  textColor=colors.HexColor("#111111")),
        "BodyNoIndent": S(name="BodyNoIndent", fontName="TimesNew", fontSize=9.0, leading=11.0,
                          alignment=TA_JUSTIFY, firstLineIndent=0, spaceAfter=3.5,
                          textColor=colors.HexColor("#111111")),
        "Bullet": S(name="Bullet", fontName="TimesNew", fontSize=8.8, leading=10.8,
                    alignment=TA_JUSTIFY, leftIndent=12, firstLineIndent=-8, spaceAfter=2.5,
                    textColor=colors.HexColor("#111111")),
        "Caption": S(name="Caption", fontName="TimesNew", fontSize=7.8, leading=9.5,
                     alignment=TA_JUSTIFY, spaceBefore=3, spaceAfter=4,
                     textColor=colors.HexColor("#222222")),
        "TableCaption": S(name="TableCaption", fontName="TimesNew-Bold", fontSize=7.9, leading=9.6,
                          alignment=TA_CENTER, spaceBefore=4, spaceAfter=3, keepWithNext=True,
                          textColor=colors.HexColor("#111111")),
        "TableNote": S(name="TableNote", fontName="TimesNew", fontSize=7.2, leading=8.8,
                       alignment=TA_LEFT, spaceBefore=2, spaceAfter=5,
                       textColor=colors.HexColor("#333333")),
        "TCell": S(name="TCell", fontName="TimesNew", fontSize=7.2, leading=8.7,
                   alignment=TA_LEFT, textColor=colors.HexColor("#111111")),
        "TCellCenter": S(name="TCellCenter", fontName="TimesNew", fontSize=7.2, leading=8.7,
                         alignment=TA_CENTER, textColor=colors.HexColor("#111111")),
        "THead": S(name="THead", fontName="TimesNew-Bold", fontSize=7.3, leading=8.8,
                   alignment=TA_LEFT, textColor=colors.HexColor("#111111")),
        "THeadCenter": S(name="THeadCenter", fontName="TimesNew-Bold", fontSize=7.3, leading=8.8,
                         alignment=TA_CENTER, textColor=colors.HexColor("#111111")),
        "Ref": S(name="Ref", fontName="TimesNew", fontSize=7.6, leading=9.2,
                 alignment=TA_JUSTIFY, leftIndent=14, firstLineIndent=-14, spaceAfter=2.2,
                 textColor=colors.HexColor("#111111")),
    }


NUMERIC = re.compile(r"^(?:[\d.,()%/–—+\-\s]|yes|no|n/a|NT|AA)*$", re.I)


def make_table(rows_html: list[list[str]], widths: list[float], styles: dict,
               midrules: set[int], pad_v: float = 2.2, pad_h: float = 3.0) -> Table:
    ncol = len(rows_html[0])
    center = set()
    for ci in range(ncol):
        vals = [re.sub(r"<[^>]+>", "", r[ci]) for r in rows_html[1:] if ci < len(r)]
        if vals and all(NUMERIC.match(v.strip()) for v in vals):
            center.add(ci)
    formatted = []
    for ri, row in enumerate(rows_html):
        frow = []
        for ci, cell in enumerate(row):
            if ri == 0:
                st = styles["THeadCenter"] if ci in center else styles["THead"]
            else:
                st = styles["TCellCenter"] if ci in center else styles["TCell"]
            frow.append(Paragraph(cell, st))
        formatted.append(frow)
    t = Table(formatted, colWidths=widths, repeatRows=1)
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
    for ri in sorted(midrules):
        if 0 < ri < len(formatted) - 1:
            ts.append(("LINEBELOW", (0, ri), (-1, ri), 0.45, colors.HexColor("#B0B8C4")))
    t.setStyle(TableStyle(ts))
    return t


# ---------------------------------------------------------------------------
# Floats and page templates
# ---------------------------------------------------------------------------

def scaled_image(path: str, width: float) -> Image:
    im = Image(path)
    aspect = im.imageHeight / float(im.imageWidth)
    im.drawWidth = width
    im.drawHeight = width * aspect
    im.hAlign = "CENTER"
    return im


def measure_block_height(flowables: list, width: float) -> float:
    tot = 0.0
    for f in flowables:
        _, h = f.wrap(width, BODY_H)
        tot += h + getattr(f, "spaceBefore", 0) + getattr(f, "spaceAfter", 0)
    return tot


def draw_running_footer(canv, doc, footer_text: str) -> None:
    canv.saveState()
    canv.setFont("TimesNew-Italic", 7.5)
    canv.setFillColor(colors.HexColor("#555555"))
    canv.drawString(MARGIN_L, MARGIN_B - 16, footer_text)
    canv.setFont("TimesNew", 8.0)
    canv.drawRightString(PAGE_W - MARGIN_R, MARGIN_B - 16, f"{doc.page}")
    canv.restoreState()


def make_span_template(name: str, flowables: list, next_tpl: str, footer_text: str) -> PageTemplate:
    span_h = measure_block_height(flowables, FULL_W) + 10.0
    col_h = BODY_H - span_h - 6.0

    def on_page(canv, doc):
        canv.saveState()
        y = PAGE_H - MARGIN_T
        for f in flowables:
            sb = getattr(f, "spaceBefore", 0)
            sa = getattr(f, "spaceAfter", 0)
            w, h = f.wrap(FULL_W, BODY_H)
            y -= sb + h
            x = MARGIN_L + (FULL_W - w) / 2.0 if getattr(f, "hAlign", "") == "CENTER" else MARGIN_L
            f.drawOn(canv, x, y)
            y -= sa
        canv.setStrokeColor(colors.HexColor("#D0D5DD"))
        canv.setLineWidth(0.5)
        canv.line(MARGIN_L, MARGIN_B + col_h + 3.0, PAGE_W - MARGIN_R, MARGIN_B + col_h + 3.0)
        draw_running_footer(canv, doc, footer_text)
        canv.restoreState()
        doc.handle_nextPageTemplate(next_tpl)

    f1 = Frame(MARGIN_L, MARGIN_B, COL_W, col_h, leftPadding=0, rightPadding=0,
               topPadding=0, bottomPadding=0, id=name + "_c1")
    f2 = Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, col_h, leftPadding=0, rightPadding=0,
               topPadding=0, bottomPadding=0, id=name + "_c2")
    return PageTemplate(id=name, frames=[f1, f2], onPage=on_page)


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def build_pdf() -> None:
    register_fonts()
    tex = open(TEX_PATH, encoding="utf-8").read()
    bib = parse_bib(BIB_PATH)
    title, authors, blocks = parse_document(tex)
    styles = make_styles()

    # Pass 1: number the floats so \ref can resolve.
    refs: dict[str, str] = {}
    nfig = ntab = 0
    sec = sub = 0
    for b in blocks:
        kind = b["kind"]
        if kind == "figure":
            nfig += 1
            b["num"] = str(nfig)
        elif kind == "table":
            ntab += 1
            b["num"] = ROMAN[ntab] if ntab < len(ROMAN) else str(ntab)
        elif kind == "section":
            if not b["starred"]:
                sec += 1
                sub = 0
                b["num"] = ROMAN[sec]
        elif kind == "subsection":
            sub += 1
            b["num"] = f"{ROMAN[sec]}-{chr(ord('A') + sub - 1)}"
        else:
            continue
        if b.get("label") and b.get("num"):
            refs[b["label"]] = b["num"]

    citer = Citer(bib)
    unknown: set[str] = set()
    ink = Inline(citer, refs, unknown=unknown)
    ink_small = Inline(citer, refs, small_mono=True, unknown=unknown)

    story: list = []
    span_templates: list[PageTemplate] = []
    footer = "Rusmana & Iswanto — Silent Surrogates in TAK-003 Dengue Vaccine-Match Genomics"

    # Title banner
    story.append(Paragraph(ink(title), styles["Title"]))
    cells = []
    for name, affil in authors:
        parts = [x.strip() for x in affil.split("|") if x.strip()]
        if len(parts) >= 3:
            head = ", ".join(parts[:-1])
            tail = parts[-1]
            body = f"<i>{ink(head)}</i><br/>{ink(tail)}"
        else:
            body = f"<i>{ink(affil)}</i>"
        cells.append(Paragraph(f"<b>{ink(name)}</b><br/>{body}", styles["AuthorName"]))
    tbl = Table([cells], colWidths=[FULL_W / max(1, len(cells))] * max(1, len(cells)))
    tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("TOPPADDING", (0, 0), (-1, -1), 2),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story.append(tbl)
    story.append(FrameBreak())
    story.append(NextPageTemplate("TwoCol"))

    sec_n = 0
    sub_n = 0
    fresh_head = False

    for b in blocks:
        kind = b["kind"]
        if kind == "abstract":
            story.append(Paragraph("<b><i>Abstract</i></b>—" + ink(b["text"]), styles["Abstract"]))
        elif kind == "IEEEkeywords":
            story.append(Paragraph("<b><i>Index Terms</i></b>—" + ink(b["text"]) + ".", styles["Keywords"]))
        elif kind == "section":
            if b["starred"]:
                head = ink(b["text"]).upper()
            else:
                sec_n += 1
                sub_n = 0
                head = f"{ROMAN[sec_n]}. {ink(b['text']).upper()}"
            story.append(Paragraph(head, styles["Section"]))
            fresh_head = True
        elif kind == "subsection":
            sub_n += 1
            sub_letter = chr(ord("A") + sub_n - 1)
            story.append(Paragraph(f"{sub_letter}. {ink(b['text'])}", styles["Subsection"]))
            fresh_head = True
        elif kind == "para":
            story.append(Paragraph(ink(b["text"]), styles["BodyNoIndent" if fresh_head else "Body"]))
            fresh_head = False
        elif kind == "list":
            for idx, (label, text) in enumerate(b["items"], start=1):
                marker = ink(label) if label else (f"{idx})" if b["ordered"] else "•")
                story.append(Paragraph(f"{marker} {ink(text)}", styles["Bullet"]))
            fresh_head = False
        elif kind == "figure":
            path = os.path.join(HERE, b["path"].replace("/", os.sep))
            cap = Paragraph(f"<b>Fig. {b['num']}.</b> " + ink(b["caption"]), styles["Caption"])
            if b["span"]:
                im = scaled_image(path, FULL_W * 0.96)
                name = f"SpanFig{b['num']}"
                span_templates.append(make_span_template(name, [im, cap], "TwoCol", footer))
                story.append(NextPageTemplate(name))
            else:
                story.append(KeepTogether([scaled_image(path, COL_W), cap]))
            fresh_head = False
        elif kind == "table":
            rows_html = [[ink_small(c) for c in row] for row in b["rows"]]
            cap = Paragraph(f"TABLE {b['num']}. " + ink(b["caption"]), styles["TableCaption"])
            widths = b["widths"]
            avail = FULL_W if b["span"] else COL_W
            if abs(sum(widths) - avail) > 1.0:
                scale = avail / sum(widths)
                widths = [w * scale for w in widths]
            t = make_table(rows_html, widths, styles, b["midrules"],
                           pad_v=2.0 if b["span"] else 2.3, pad_h=2.6 if b["span"] else 3.2)
            parts = [cap, t]
            if b["note"]:
                parts.append(Paragraph(ink_small(b["note"]), styles["TableNote"]))
            if b["span"]:
                name = f"SpanTab{b['num']}"
                span_templates.append(make_span_template(name, parts, "TwoCol", footer))
                story.append(NextPageTemplate(name))
            else:
                story.append(KeepTogether(parts + [Spacer(1, 3)]))
            fresh_head = False

    # References
    uncited = sorted(set(bib) - set(citer.num))
    if uncited:
        sys.exit(f"ERROR: entries in refs4.bib are never cited: {uncited}")
    story.append(Paragraph("REFERENCES", styles["Section"]))
    for idx, key in enumerate(citer.order, start=1):
        story.append(Paragraph(format_ieee_ref(idx, bib[key]), styles["Ref"]))
    print(f"  {len(citer.order)} references, {nfig} figures, {ntab} tables.")

    if unknown:
        sys.exit(f"ERROR: unsupported LaTeX macros in report_4.tex: {sorted(unknown)}")

    banner_h = 1.48 * inch
    first_col_h = BODY_H - banner_h - 6.0
    frames_first = [
        Frame(MARGIN_L, MARGIN_B + first_col_h + 6.0, FULL_W, banner_h, leftPadding=0,
              rightPadding=0, topPadding=0, bottomPadding=0, id="fp_banner"),
        Frame(MARGIN_L, MARGIN_B, COL_W, first_col_h, leftPadding=0, rightPadding=0,
              topPadding=0, bottomPadding=0, id="fp_c1"),
        Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, first_col_h, leftPadding=0,
              rightPadding=0, topPadding=0, bottomPadding=0, id="fp_c2"),
    ]
    frames_two = [
        Frame(MARGIN_L, MARGIN_B, COL_W, BODY_H, leftPadding=0, rightPadding=0,
              topPadding=0, bottomPadding=0, id="c1"),
        Frame(MARGIN_L + COL_W + GUTTER, MARGIN_B, COL_W, BODY_H, leftPadding=0,
              rightPadding=0, topPadding=0, bottomPadding=0, id="c2"),
    ]
    page_cb = lambda canv, doc: draw_running_footer(canv, doc, footer)
    doc = BaseDocTemplate(OUT_PDF, pagesize=letter, leftMargin=MARGIN_L, rightMargin=MARGIN_R,
                          topMargin=MARGIN_T, bottomMargin=MARGIN_B, title=title,
                          author="; ".join(n for n, _ in authors))
    doc.addPageTemplates([
        PageTemplate(id="FirstPage", frames=frames_first, onPage=page_cb),
        PageTemplate(id="TwoCol", frames=frames_two, onPage=page_cb),
        *span_templates,
    ])
    doc.build(story)
    print(f"  wrote {OUT_PDF}")


if __name__ == "__main__":
    build_pdf()

#!/usr/bin/env python3
"""Build a plain-text PDF of the report from report.tex + refs.bib.

Content-focused: no IEEE two-column styling (that is report.tex's job on
Overleaf). What this DOES guarantee is the citation apparatus:

  * numbers are assigned by order of first appearance, as IEEE requires;
  * every \\cite key resolves to a bib entry, or the build fails;
  * every bib entry is cited, or the build reports it;
  * the reference list is rendered in IEEE style and ordered by number.

Usage:  python report/build_pdf.py [-o OUT.pdf]
"""
from __future__ import annotations

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEX = os.path.join(HERE, "report.tex")
BIB = os.path.join(HERE, "refs.bib")

# --tex / --bib retarget these, so the same citation apparatus builds
# report_content_2 (report_2.tex + refs2.bib) without a second copy of this
# script.  Set by main() before anything reads them.

# --------------------------------------------------------------- bib parsing

def parse_bib(path: str) -> dict[str, dict[str, str]]:
    text = open(path, encoding="utf-8").read()
    entries: dict[str, dict[str, str]] = {}
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", text):
        kind, key = m.group(1).lower(), m.group(2)
        # walk braces from the entry's opening brace to its match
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
        body = text[i + 1:j]
        body = body[body.index(",") + 1:] if "," in body else ""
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
                val = body[start + 1:k]
            elif body[start] == '"':
                k = body.index('"', start + 1)
                val = body[start + 1:k]
            else:
                k = start
                while k < len(body) and body[k] not in ",\n":
                    k += 1
                val = body[start:k]
            fields[fm.group(1).lower()] = " ".join(val.split())
        fields["_kind"] = kind
        entries[key] = fields
    return entries


def fmt_authors(raw: str) -> str:
    """'Lastname, First Middle and ...' -> 'F. M. Lastname, ... , and X. Y. Z'.

    A BibTeX corporate author is written {{Like This}}; the extra brace pair means
    "do not treat as a personal name", so emit it verbatim rather than initialising
    it into nonsense such as "N. C. f. B. Information".
    """
    raw = raw.strip()
    if raw.startswith("{") and raw.endswith("}"):
        inner = raw[1:-1].strip()
        if "{" not in inner and "}" not in inner:
            return inner
    raw = raw.replace("{", "").replace("}", "")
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
    # IEEE: list up to six, then et al.
    if len(out) > 6:
        out, etal = out[:6], True
    if etal:
        return ", ".join(out) + ", et al."
    if len(out) == 1:
        return out[0]
    if len(out) == 2:
        return f"{out[0]} and {out[1]}"
    return ", ".join(out[:-1]) + f", and {out[-1]}"


_ACCENTS = {
    "\\'a": "a", "\\'e": "e", "\\'i": "i", "\\'o": "o", "\\'u": "u", "\\'c": "c",
    '\\"a': "a", '\\"e': "e", '\\"i': "i", '\\"o': "o", '\\"u': "u",
    "\\`a": "a", "\\`e": "e", "\\`i": "i", "\\`o": "o", "\\`u": "u",
    "\\^a": "a", "\\^e": "e", "\\^i": "i", "\\^o": "o", "\\^u": "u",
    "\\~n": "n", "\\~a": "a", "\\c{c}": "c", "\\ss": "ss", "\\o": "o",
}


def de_accent(s: str) -> str:
    """LaTeX accent escapes -> plain ASCII (the base-14 PDF fonts lack the glyphs)."""
    for k, v in _ACCENTS.items():
        s = s.replace(k, v)
    return re.sub(r"\\[`'^\"~=.]\{?([A-Za-z])\}?", r"\1", s)


def to_ascii(s: str) -> str:
    """Times-Roman in reportlab is Latin-1; map the typographic characters we emit."""
    return (s.replace("\u2013", "-").replace("\u2014", "--")
             .replace("\u2018", "'").replace("\u2019", "'")
             .replace("\u201c", '"').replace("\u201d", '"')
             .replace("\u2022", "-").replace("\u00a0", " "))


def clean(s: str) -> str:
    return de_accent(s).replace("{", "").replace("}", "").replace("\\&", "&").strip()


def fmt_reference(e: dict[str, str]) -> str:
    """One IEEE-style reference string."""
    bits = []
    if e.get("author"):
        # IEEE puts a comma between the author list and the title.
        bits.append(fmt_authors(e["author"]).rstrip(",") + ",")
    title = clean(e.get("title", ""))
    if title:
        bits.append(f'"{title},"')
    if e["_kind"] == "article" and e.get("journal"):
        bits.append(clean(e["journal"]) + ",")
    elif e["_kind"] == "inproceedings" and e.get("booktitle"):
        bits.append("in " + clean(e["booktitle"]) + ",")
    elif e.get("howpublished"):
        bits.append(clean(e["howpublished"]) + ",")
    if e.get("volume"):
        bits.append(f"vol. {clean(e['volume'])},")
    if e.get("number"):
        bits.append(f"no. {clean(e['number'])},")
    if e.get("pages"):
        pp = clean(e["pages"]).replace("--", "\u2013")
        bits.append(f"pp. {pp},")
    if e.get("year"):
        bits.append(f"{clean(e['year'])},")
    if e.get("doi"):
        bits.append(f"doi: {clean(e['doi'])}.")
    elif e.get("url"):
        bits.append(f"{clean(e['url'])}.")
    out = " ".join(b for b in bits if b)
    out = re.sub(r",\s*$", ".", out)
    return to_ascii(re.sub(r"\s+", " ", out).strip())


# ------------------------------------------------------------- tex -> text

def tex_body(path: str) -> str:
    whole = open(path, encoding="utf-8").read()
    t = whole[whole.index("\\maketitle") + len("\\maketitle"):]
    for stop in ("\\bibliography{", "\\end{document}"):
        if stop in t:
            t = t[:t.index(stop)]
    t = re.sub(r"(?m)^\s*%.*$", "", t)
    return expand_newcommands(whole, t)


ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
         "XI", "XII"]


def expand_newcommands(whole: str, body: str) -> str:
    """Substitute \\newcommand-defined macros into the body.

    report.tex defines fourteen one-value macros in its preamble (\\NamedIqr...,
    \\UnclearReviewedN and so on) and uses them in the prose.  The generic
    command strip deleted them, so the preview silently rendered sentences
    like "the between-genotype IQR is , , and for DENV-1 to DENV-4" -- numbers
    gone, sentence still grammatical enough to read past.  Expanding them
    first is the fix.
    """
    defs: dict[str, str] = {}
    for m in re.finditer(r"\\newcommand\{\\([A-Za-z]+)\}\s*\{", whole):
        name = m.group(1)
        i = whole.index("{", m.end() - 1)
        depth, j = 0, i
        while j < len(whole):
            if whole[j] == "{":
                depth += 1
            elif whole[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        defs[name] = whole[i + 1:j]
    if not defs:
        return body
    # longest name first, so \NamedIqrDenvOne is not clipped by \NamedIqr
    for name in sorted(defs, key=len, reverse=True):
        body = re.sub(r"\\" + name + r"(?![A-Za-z])", defs[name], body)
    return body


def float_numbers(t: str) -> dict[str, str]:
    """Map each \\label inside a float to the number LaTeX will give it.

    Tables number in Roman and figures in Arabic, each in order of appearance,
    which is what IEEEtran does.  Without this every "Table~\\ref{...}" in the
    preview rendered as a bare "Table " -- the \\ref was simply deleted.
    """
    out: dict[str, str] = {}
    ntab = nfig = 0
    for m in re.finditer(r"\\begin\{(table|figure)\*?\}(.*?)\\end\{\1\*?\}",
                         t, flags=re.S):
        kind, body = m.group(1), m.group(2)
        if kind == "table":
            ntab += 1
            num = ROMAN[ntab] if ntab < len(ROMAN) else str(ntab)
        else:
            nfig += 1
            num = str(nfig)
        for lab in re.finditer(r"\\label\{([^}]*)\}", body):
            out[lab.group(1)] = num
    return out


def tabular_to_markdown(t: str) -> str:
    """Render each tabular body as a real Markdown table.

    The rows were previously emitted as ordinary paragraphs, so a reader of
    the preview saw pipe-separated plain text with no header rule -- which is
    not a table in any Markdown renderer.  Each row is tagged here and grouped
    later, after the rest of the stripping has run over its cells.
    """
    def one(m):
        body = m.group(2)
        body = re.sub(r"\\(hline|toprule|midrule|bottomrule)\s*", "", body)
        rows = [r.strip() for r in body.split(r"\\") if r.strip()]
        return "\n\n" + "\n\n".join("@@ROW@@" + r for r in rows) + "\n\n"
    return re.sub(r"\\begin\{tabular\}(\{[^}]*\}|\[[^\]]*\])*(.*?)"
                  r"\\end\{tabular\}", one, t, flags=re.S)


def strip_tex(t: str, number_of) -> str:
    # \nocite first: it fixes the numbering of keys in the order listed
    # WITHOUT printing anything, which is how report_2.tex keeps the
    # reference arrangement of the first report unchanged while adding new
    # sources after it.
    def nocite(m):
        for k in (x.strip() for x in m.group(1).split(",")):
            if k:
                number_of(k)
        return ""
    t = re.sub(r"\\nocite\{([^}]*)\}", nocite, t)

    # citations next, before any brace mangling
    def cite(m):
        keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
        return ", ".join(f"[{number_of(k)}]" for k in keys)
    t = re.sub(r"\\cite\{([^}]*)\}", cite, t)

    refnum = float_numbers(t)
    t = tabular_to_markdown(t)

    t = re.sub(r"\\begin\{abstract\}", "\nABSTRACT\n", t)
    t = re.sub(r"\\end\{abstract\}", "\n", t)
    t = re.sub(r"\\begin\{IEEEkeywords\}", "\nIndex Terms\u2014", t)
    t = re.sub(r"\\end\{IEEEkeywords\}", "\n", t)
    t = re.sub(r"\\section\*?\{([^}]*)\}", lambda m: f"\n\n@@H1@@{m.group(1)}\n", t)
    t = re.sub(r"\\subsection\*?\{([^}]*)\}", lambda m: f"\n\n@@H2@@{m.group(1)}\n", t)
    t = re.sub(r"\\caption\{", "\n@@CAP@@", t)
    # Keep the image path: the content PDF embeds the figure so a reader can
    # see which picture belongs to which caption.  Previously every
    # \includegraphics was deleted, leaving captions floating as loose text
    # after the nearest table, which made placement impossible to follow.
    t = re.sub(r"\\includegraphics(\[[^\]]*\])?\{([^}]*)\}",
               lambda m: f"\n\n@@IMG@@{m.group(2)}\n\n", t)
    t = re.sub(r"\\(label|centering|hline|toprule|midrule|bottomrule)"
               r"(\[[^\]]*\])?(\{[^}]*\})?", "", t)
    t = re.sub(r"\\(begin|end)\{(figure|table|tabular|center|itemize|enumerate)\*?\}"
               r"(\{[^}]*\}|\[[^\]]*\])*", "\n", t)
    t = re.sub(r"\\(textbf|emph|textit|texttt|textsc)\{([^{}]*)\}", r"\2", t)
    t = re.sub(r"\\(textbf|emph|textit|texttt|textsc)\{([^{}]*)\}", r"\2", t)
    t = re.sub(r"\\ref\{([^}]*)\}",
               lambda m: refnum.get(m.group(1), "?"), t)
    t = re.sub(r"\\item\b", "\n\u2022 ", t)
    t = t.replace("\\\\", "\n")
    # Escaped specials and the inter-sentence "\ " must resolve BEFORE the generic
    # command strip below, which only matches alphabetic commands and would leave
    # "\_" and "\ " behind. Protect "\&" so it survives the tabular-separator pass.
    t = t.replace("\\&", "\x00AMP\x00")
    t = t.replace("&", " | ")
    t = re.sub(r"\\([_%#$])", r"\1", t)
    t = re.sub(r"\\ ", " ", t)
    # Math mode: resolve the few constructs used, before the generic command strip
    # turns "$\rightarrow$" into a bare "$$".
    t = re.sub(r"\$\s*\\(rightarrow|to)\s*\$", "->", t)
    t = re.sub(r"\$\s*\\approx\s*\$", "~", t)
    # "$0.10\times$" otherwise lost its operator and read "0.10 the benchmark"
    t = re.sub(r"\\times", "×", t)
    # "$k=2\ldots30$" otherwise collapsed to "k=230", which reads as a number
    t = re.sub(r"\\(ldots|dots|cdots)", "…", t)
    t = re.sub(r"\$\^?\s*\\ddagger\s*\$", "++", t)
    t = re.sub(r"\$\^?\s*\\dagger\s*\$", "+", t)
    t = re.sub(r"\$([A-Za-z0-9]+)\$", r"\1", t)
    t = re.sub(r"\\[a-zA-Z]+\s?", "", t)
    t = t.replace("$", "")
    t = (t.replace("\x00AMP\x00", "&").replace("~", " ")
          .replace("{", "").replace("}", "")
          .replace("``", '"').replace("''", '"').replace("--", "\u2013"))
    t = de_accent(t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


# ------------------------------------------------------------------- render

TITLE = ("Silent Surrogates: Auditing Undeclared Reference-Sequence Substitution "
         "in TAK-003 Dengue Vaccine-Match Genomics")


def resolve(bib):
    """Strip the tex and assign citation numbers by first appearance."""
    order: list[str] = []
    missing: set[str] = set()

    def number_of(key: str) -> int:
        if key not in bib:
            missing.add(key)
        if key not in order:
            order.append(key)
        return order.index(key) + 1

    text = strip_tex(tex_body(TEX), number_of)
    return text, order, missing


def build_markdown(out_path: str) -> int:
    """Regenerate the Markdown preview FROM report.tex, so it cannot drift."""
    bib = parse_bib(BIB)
    text, order, missing = resolve(bib)
    if missing:
        print("ERROR: \\cite keys with no bib entry: " + ", ".join(sorted(missing)))
        return 1

    out = [f"# {TITLE}", "",
           f"*Generated from `report/{os.path.basename(TEX)}` by "
           "`report/build_pdf.py --md`; "
           "the .tex is authoritative. Citation numbers follow order of first "
           "appearance, as IEEEtran will number them.*", ""]
    pending: list[str] = []

    def flush_table():
        """Emit the accumulated @@ROW@@ cells as a Markdown table."""
        if not pending:
            return
        cells = [[c.strip() for c in r.split(" | ")] for r in pending]
        width = max(len(c) for c in cells)
        cells = [c + [""] * (width - len(c)) for c in cells]
        out.append("| " + " | ".join(cells[0]) + " |")
        out.append("|" + "|".join(["---"] * width) + "|")
        for row in cells[1:]:
            out.append("| " + " | ".join(row) + " |")
        out.append("")
        pending.clear()

    for block in text.split("\n\n"):
        b = block.strip()
        if not b:
            continue
        if b.startswith("@@ROW@@"):
            pending.append(" ".join(b[7:].split()))
            continue
        flush_table()
        if b.startswith("@@IMG@@"):
            # point at the .png sibling: Markdown viewers do not render a
            # .pdf inline, so the .tex's vector path would show nothing
            rel = b[7:].strip()
            if rel.lower().endswith(".pdf") and os.path.exists(
                    os.path.join(HERE, rel[:-4] + ".png")):
                rel = rel[:-4] + ".png"
            out += [f"![{rel.rsplit('/', 1)[-1]}]({rel})", ""]
            continue
        if b.startswith("@@H1@@"):
            out += [f"## {b[6:].strip()}", ""]
        elif b.startswith("@@H2@@"):
            out += [f"### {b[6:].strip()}", ""]
        elif b.startswith("@@CAP@@"):
            out += [f"> {' '.join(b[7:].split())}", ""]
        else:
            out += [" ".join(b.split()), ""]
    flush_table()
    out += ["## References", ""]
    for i, key in enumerate(order, 1):
        out.append(f"[{i}] {fmt_reference(bib[key])}  ")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    print(f"wrote {out_path} ({len(order)} references)")
    return 0


def build(out_path: str) -> int:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (Image, Paragraph, SimpleDocTemplate,
                                    Spacer)

    bib = parse_bib(BIB)
    body = tex_body(TEX)

    order: list[str] = []
    missing: set[str] = set()

    def number_of(key: str) -> int:
        if key not in bib:
            missing.add(key)
        if key not in order:
            order.append(key)
        return order.index(key) + 1

    text = strip_tex(body, number_of)

    if missing:
        print("ERROR: \\cite keys with no bib entry: " + ", ".join(sorted(missing)))
        return 1
    uncited = [k for k in bib if k not in order]

    ss = getSampleStyleSheet()
    norm = ParagraphStyle("n", parent=ss["Normal"], fontName="Times-Roman",
                          fontSize=10.5, leading=14.5, spaceAfter=7, alignment=4)
    h1 = ParagraphStyle("h1", parent=norm, fontName="Times-Bold", fontSize=13,
                        leading=17, spaceBefore=14, spaceAfter=6, alignment=0)
    h2 = ParagraphStyle("h2", parent=norm, fontName="Times-Bold", fontSize=11,
                        leading=15, spaceBefore=10, spaceAfter=4, alignment=0)
    cap = ParagraphStyle("cap", parent=norm, fontSize=9.5, leading=13,
                         leftIndent=10, textColor="#333333")
    ref = ParagraphStyle("ref", parent=norm, fontSize=9.5, leading=12.5,
                         leftIndent=22, firstLineIndent=-22, spaceAfter=3)
    row_s = ParagraphStyle("row", parent=norm, fontName="Courier",
                           fontSize=8, leading=10.5, spaceAfter=0,
                           leftIndent=10, alignment=0)
    title_s = ParagraphStyle("t", parent=norm, fontName="Times-Bold", fontSize=15,
                             leading=19, alignment=1, spaceAfter=12)

    def esc(s: str) -> str:
        s = to_ascii(de_accent(s))
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    story = [Paragraph(esc(TITLE), title_s)]

    for block in text.split("\n\n"):
        b = block.strip()
        if not b:
            continue
        if b.startswith("@@H1@@"):
            story.append(Paragraph(esc(b[6:].strip()), h1))
        elif b.startswith("@@H2@@"):
            story.append(Paragraph(esc(b[6:].strip()), h2))
        elif b.startswith("@@CAP@@"):
            story.append(Paragraph(esc(b[7:].strip()), cap))
        elif b.startswith("@@ROW@@"):
            # tabular_to_markdown tags every row for the Markdown writer; the
            # PDF writer must strip the tag, or it prints "@@ROW@@" literally
            # in front of each row, which is what shipped before this line.
            story.append(Paragraph(esc(" ".join(b[7:].split())), row_s))
        elif b.startswith("@@IMG@@"):
            rel = b[7:].strip()
            path = rel if os.path.isabs(rel) else os.path.join(HERE, rel)
            # The .tex cites the vector .pdf figure, which is right for
            # LaTeX but unreadable to PIL.  make_figures writes a .png
            # beside every .pdf, so prefer that here.
            if path.lower().endswith(".pdf"):
                png = path[:-4] + ".png"
                if os.path.exists(png):
                    path = png
            if not os.path.exists(path) or path.lower().endswith(".pdf"):
                story.append(Paragraph(
                    esc(f"[figure not embeddable here: {rel}; "
                        f"the LaTeX build uses the vector original]"), cap))
                continue
            img = ImageReader(path)
            iw, ih = img.getSize()
            width = min(170 * mm, iw * 0.75)
            story += [Spacer(1, 6),
                      Image(path, width=width, height=width * ih / iw),
                      Spacer(1, 2)]
        else:
            story.append(Paragraph(esc(" ".join(b.split())), norm))

    story += [Spacer(1, 10), Paragraph("REFERENCES", h1)]
    for i, key in enumerate(order, 1):
        story.append(Paragraph(f"[{i}] " + esc(fmt_reference(bib[key])), ref))

    SimpleDocTemplate(out_path, pagesize=A4, title="Silent Surrogates",
                      author="", leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=18 * mm, bottomMargin=18 * mm).build(story)

    print(f"wrote {out_path}")
    print(f"  citations resolved : {len(order)} unique keys, numbered by first appearance")
    print(f"  bib entries in file: {len(bib)}")
    print(f"  uncited (kept in refs.bib; BibTeX emits only cited ones): {len(uncited)}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out")
    ap.add_argument("--md", action="store_true",
                    help="regenerate the Markdown preview instead of the PDF")
    ap.add_argument("--tex", help="LaTeX source to build (default report.tex)")
    ap.add_argument("--bib", help="bib file to resolve against "
                                  "(default refs.bib)")
    a = ap.parse_args()
    if a.tex:
        TEX = a.tex if os.path.isabs(a.tex) else os.path.join(HERE, a.tex)
    if a.bib:
        BIB = a.bib if os.path.isabs(a.bib) else os.path.join(HERE, a.bib)
    if a.md:
        sys.exit(build_markdown(a.out or os.path.join(HERE, "report_preview.md")))
    sys.exit(build(a.out or os.path.join(HERE, "report_content.pdf")))

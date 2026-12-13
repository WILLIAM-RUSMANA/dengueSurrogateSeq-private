#!/usr/bin/env python3
"""
make_figure_venn.py -- three-source retrieval overlap as a Venn diagram.

Reads ONLY data/coverage/harmonised_hits.csv and derives all seven region
counts from the `sources` column, so the figure cannot drift from the data.
No matplotlib_venn dependency: the three circles are drawn directly, which
keeps this script offline and keeps the repo's dependency set unchanged.

Outputs vector PDF + 300-DPI PNG into report/figures_v4/.

Style follows report/make_figures3.py: Okabe-Ito colourblind-safe palette,
sans-serif typography, Type-42 embedded fonts.

Usage:
    python report/make_figure_venn.py
"""
from __future__ import annotations

import os
import sys
from collections import Counter

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import Circle

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HITS = os.path.join(ROOT, "data", "coverage", "harmonised_hits.csv")
OUT = os.path.join(HERE, "figures_v4")

# Okabe-Ito colourblind-safe palette (same as make_figures3.py)
BLUE = "#0072B2"
ORANGE = "#E69F00"
GREEN = "#009E73"
GREY = "#7F7F7F"

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
    "font.size": 7.5,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

# Canonical source names as written in the `sources` column.
PUBMED, EPMC, CROSSREF = "PubMed", "EuropePMC", "Crossref"

# Circle geometry: three equal circles on a near-equilateral triangle.
R = 0.90
CENTRES = {
    PUBMED: (-0.50, 0.28),
    EPMC: (0.50, 0.28),
    CROSSREF: (0.00, -0.55),
}
# Label anchor for each of the seven regions, verified to fall inside the
# intended circles and outside the others for the geometry above.
REGION_XY = {
    (PUBMED,):                    (-1.00, 0.55),
    (EPMC,):                      (1.00, 0.55),
    (CROSSREF,):                  (0.00, -1.15),
    (PUBMED, EPMC):               (0.00, 0.55),
    (PUBMED, CROSSREF):           (-0.62, -0.42),
    (EPMC, CROSSREF):             (0.62, -0.42),
    (PUBMED, EPMC, CROSSREF):     (0.00, 0.00),
}
# Where to put each source's name and retrieved total.
TITLE_XY = {
    PUBMED: (-1.32, 1.12),
    EPMC: (1.32, 1.12),
    CROSSREF: (0.00, -1.60),
}
TITLE_HA = {PUBMED: "center", EPMC: "center", CROSSREF: "center"}


def load_regions() -> tuple[dict[frozenset, int], int]:
    """-> ({frozenset of source names: count}, total unique records)."""
    if not os.path.exists(HITS):
        sys.exit(f"Missing required input: {HITS}")
    df = pd.read_csv(HITS, dtype=str).fillna("")
    if "sources" not in df.columns:
        sys.exit("harmonised_hits.csv has no `sources` column")
    counts: Counter[frozenset] = Counter()
    for raw in df["sources"]:
        parts = frozenset(p.strip() for p in str(raw).split("+") if p.strip())
        if parts:
            counts[parts] += 1
    known = {PUBMED, EPMC, CROSSREF}
    unexpected = {s for k in counts for s in k} - known
    if unexpected:
        sys.exit(f"Unexpected source name(s) in `sources`: {sorted(unexpected)}")
    return dict(counts), len(df)


def main() -> None:
    regions, total = load_regions()

    def cell(*names: str) -> int:
        return regions.get(frozenset(names), 0)

    # Per-source retrieved totals, summed from the region cells.
    retrieved = {
        s: sum(n for k, n in regions.items() if s in k)
        for s in (PUBMED, EPMC, CROSSREF)
    }
    # Pairwise overlaps INCLUDE the triple, matching how the paper reports them.
    pair = {
        (PUBMED, EPMC): cell(PUBMED, EPMC) + cell(PUBMED, EPMC, CROSSREF),
        (PUBMED, CROSSREF): cell(PUBMED, CROSSREF) + cell(PUBMED, EPMC, CROSSREF),
        (EPMC, CROSSREF): cell(EPMC, CROSSREF) + cell(PUBMED, EPMC, CROSSREF),
    }
    triple = cell(PUBMED, EPMC, CROSSREF)
    raw = sum(retrieved.values())
    exactly_one = sum(n for k, n in regions.items() if len(k) == 1)

    # Arithmetic self-check: inclusion-exclusion must reproduce the row count.
    recomputed = raw - sum(pair.values()) + triple
    if recomputed != total:
        sys.exit(f"Inclusion-exclusion gives {recomputed}, file has {total} rows")

    fig, ax = plt.subplots(figsize=(7.0, 5.8))
    ax.set_aspect("equal")
    ax.set_xlim(-2.05, 2.05)
    ax.set_ylim(-2.45, 1.50)
    ax.axis("off")

    colour = {PUBMED: BLUE, EPMC: ORANGE, CROSSREF: GREEN}
    for src, (cx, cy) in CENTRES.items():
        ax.add_patch(Circle((cx, cy), R, facecolor=colour[src], alpha=0.38,
                            edgecolor=colour[src], linewidth=1.5, zorder=2))

    # Region counts.
    for names, (x, y) in REGION_XY.items():
        n = cell(*names)
        ax.text(x, y, f"{n:,}", ha="center", va="center",
                fontsize=13 if len(names) == 1 else 11,
                fontweight="bold", color="#111111", zorder=4)
        if len(names) == 3:
            ax.text(x, y - 0.20, "all three", ha="center", va="center",
                    fontsize=6.8, color="#333333", style="italic", zorder=4)

    # Source names and retrieved totals.
    pretty = {PUBMED: "PubMed", EPMC: "Europe PMC", CROSSREF: "Crossref"}
    for src, (x, y) in TITLE_XY.items():
        ax.text(x, y, pretty[src], ha=TITLE_HA[src], va="center",
                fontsize=10.5, fontweight="bold", color=colour[src], zorder=4)
        ax.text(x, y - 0.17, f"{retrieved[src]:,} retrieved",
                ha=TITLE_HA[src], va="center", fontsize=8.2,
                color="#333333", zorder=4)

    ax.set_title(
        f"Three-database retrieval overlap: {raw:,} hits $\\rightarrow$ "
        f"{total:,} unique records",
        fontsize=11.5, fontweight="bold", pad=12)

    # Footer: the arithmetic, then the takeaway.
    pm_ep = pair[(PUBMED, EPMC)]
    pm_cr = pair[(PUBMED, CROSSREF)]
    ep_cr = pair[(EPMC, CROSSREF)]
    ax.text(0.0, -2.08,
            f"{raw:,} $-$ {pm_ep} $-$ {pm_cr} $-$ {ep_cr} $+$ {triple} "
            f"$=$ {total:,}",
            ha="center", va="center", fontsize=10.5, color="#111111")
    ax.text(0.0, -2.30,
            f"{raw - total} duplicate records removed; pairwise overlaps "
            f"include the {triple} found by all three",
            ha="center", va="center", fontsize=7.6, color="#333333")
    pct = 100.0 * exactly_one / total
    ax.text(0.0, 1.27,
            f"{exactly_one:,} of {total:,} records ({pct:.0f}%) were retrieved "
            f"by a single database",
            ha="center", va="center", fontsize=8.6, color=GREY)

    os.makedirs(OUT, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(OUT, f"fig6_source_venn.{ext}"),
                    dpi=300, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)

    print("  wrote report/figures_v4/fig6_source_venn.pdf and .png")
    print(f"  regions: {dict(('+'.join(sorted(k)), v) for k, v in regions.items())}")
    print(f"  retrieved: {retrieved}")
    print(f"  pairwise (incl. triple): PM&EP={pm_ep}, PM&CR={pm_cr}, EP&CR={ep_cr}")
    print(f"  inclusion-exclusion check: {raw} - {pm_ep} - {pm_cr} - {ep_cr} "
          f"+ {triple} = {recomputed} (file rows: {total}) OK")


if __name__ == "__main__":
    main()

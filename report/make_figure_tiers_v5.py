#!/usr/bin/env python3
"""make_figure_tiers_v5.py -- redraw the three-tier provenance diagram at IEEE
column width.

The v3/v4 diagram was drawn 7.0 in wide and then scaled into a 3.55 in column,
so its 7.6 pt titles reached the page at under 4 pt and no label was readable
at 100% zoom.  This script lays the same three tiers out vertically at the
column's own width, so every font size here is the size the reader sees.

Nothing is computed: the four documented construct-vs-donor residues are read
from data/construct_gap.csv so the figure cannot drift from Table II.

Writes report/figures_v5/fig1_provenance_tiers.{png,pdf}.
"""
from __future__ import annotations

import csv
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GAP_CSV = os.path.join(ROOT, "data", "construct_gap.csv")
OUT = os.path.join(HERE, "figures_v5")

BLUE = "#0072B2"
ORANGE = "#E69F00"
VERM = "#D55E00"

W, H = 3.48, 2.33          # inches; the text column is 3.55 in wide
TITLE_PT = 7.8
SUB_PT = 6.9
GAP_PT = 6.7
NOTE_PT = 6.5


def documented_gap() -> str:
    """One line naming every documented construct-vs-donor residue."""
    if not os.path.exists(GAP_CSV):
        sys.exit(f"Missing required input: {GAP_CSV}")
    seen, parts = set(), []
    with open(GAP_CSV, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            key = (r["serotype"], r["position"])
            if key in seen:
                continue
            seen.add(key)
            parts.append(f"{r['serotype'].replace('DENV-', 'D')} "
                         f"{r['position']} "
                         f"{r['donor_residue_expected']}→"
                         f"{r['construct_residue']}")
    return " · ".join(parts)


def box(ax, y0, h, color, title, sub):
    for z, face in ((2, color), (3, "none")):
        ax.add_patch(mpatches.FancyBboxPatch(
            (0.06, y0), W - 0.12, h,
            boxstyle="round,pad=0.012,rounding_size=0.06",
            facecolor=face, alpha=0.13 if z == 2 else 1.0,
            edgecolor=color, linewidth=1.0, zorder=z))
    ax.text(0.16, y0 + h - 0.135, title, fontsize=TITLE_PT,
            fontweight="bold", color="#111111", va="center", zorder=4)
    ax.text(0.16, y0 + h - 0.285, sub, fontsize=SUB_PT, color="#333333",
            va="center", zorder=4)


def gap(ax, y_top, y_bot, color, lines, text_color):
    ax.annotate("", xy=(0.30, y_top), xytext=(0.30, y_bot),
                arrowprops=dict(arrowstyle="<->", lw=1.1, color=color))
    ax.text(0.44, (y_top + y_bot) / 2.0, "\n".join(lines), fontsize=GAP_PT,
            color=text_color, va="center", linespacing=1.42, zorder=4)


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    fig = plt.figure(figsize=(W, H))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")

    box(ax, 1.88, 0.40, VERM,
        "Tier 0 — Master virus seed (in the vial)",
        "Never deposited. No accession, no public sequence.")

    gap(ax, 1.84, 1.41, VERM,
        ["Documented construct-vs-donor gap (Table II):",
         documented_gap(),
         "Every public record carries the donor residue."],
        "#8F3B00")

    box(ax, 0.97, 0.40, ORANGE,
        "Tier 1 — Documented donor strains",
        "16007, PDK-53, 16562, 1036. Their papers give no accession.")

    gap(ax, 0.93, 0.50, BLUE,
        ["Tier-1 / Tier-2 substitution audit (Table I):",
         "AF180818 = PDK-13 derivative  ·  U87411 = 16681 parent",
         "U18429 = partial M–E record, no prM."],
        "#1D3E5E")

    box(ax, 0.06, 0.40, BLUE,
        "Tier 2 — Deposited GenBank stand-ins",
        "What authors use. Tied to Tier 1 only by free text.")

    # The drawing must not grow past the column: a wider image is scaled down
    # by the renderer and the font sizes chosen above stop being the sizes the
    # reader sees, which is exactly the bug this figure replaces.
    bbox = fig.get_tightbbox(fig.canvas.get_renderer())
    if bbox.width > W + 0.02:
        sys.exit(f"figure is {bbox.width:.2f} in wide, over the {W} in column; "
                 "shorten the longest label")
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(OUT, f"fig1_provenance_tiers.{ext}"),
                    dpi=400 if ext == "png" else None,
                    bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)
    print(f"wrote {os.path.join(OUT, 'fig1_provenance_tiers.png')} "
          f"({bbox.width:.2f} x {bbox.height:.2f} in)")


if __name__ == "__main__":
    main()

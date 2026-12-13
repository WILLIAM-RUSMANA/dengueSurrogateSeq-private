#!/usr/bin/env python3
"""make_figure_ladder_v5.py -- rebuild the benchmark-ladder figure at IEEE column width.

The v4 draft placed this figure in a full-width (figure*) float; the renderer's
span-float queue dropped it, so the compiled PDF referenced a Fig. 3 that was
never drawn.  This script redraws the same data from
data/audit_v3/benchmark_ladder_v3.csv at single-column width so the float is an
ordinary one.  No number is recomputed here: every value is read from the
committed CSV.

Writes report/figures_v5/fig2_benchmark_ladder.{png,pdf}.
"""
from __future__ import annotations

import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "data", "audit_v3", "benchmark_ladder_v3.csv")
OUT = os.path.join(HERE, "figures_v5")

MARGIN = 0.10
PASS = "#0F8A5F"
FAIL = "#D1541F"
GREY = "#555555"

RUNG_LABEL = {
    "B_geno": r"$B_\mathrm{geno}$ (primary)",
    "B_within": r"$B_\mathrm{within}$",
    "B_hap": r"$B_\mathrm{hap}$",
    "B_all": r"$B_\mathrm{all}$",
    "B_sd": r"$B_\mathrm{sd}$",
}
ORDER = ["B_geno", "B_within", "B_hap", "B_all", "B_sd"]


def load():
    rows = {}
    with open(SRC, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if not r["ratio"]:
                continue
            rows[(r["serotype"], r["level"], r["rung"])] = r
    return rows


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    rows = load()

    groups = [
        ("DENV-1", "nucleotide_E", "DENV-1, nucleotide E"),
        ("DENV-1", "amino_acid_E", "DENV-1, protein E"),
        ("DENV-2", "nucleotide_E", "DENV-2, nucleotide E"),
    ]

    labels, ratios, los, his, cols, seps, heads = [], [], [], [], [], [], []
    y = 0
    for sero, level, head in groups:
        heads.append((y, head))
        for rung in ORDER:
            r = rows[(sero, level, rung)]
            ratio = float(r["ratio"])
            lo = float(r["ratio_ci_95_lo"])
            hi = float(r["ratio_ci_95_hi"])
            labels.append(RUNG_LABEL[rung])
            ratios.append(ratio)
            los.append(max(ratio - lo, 0.0))
            his.append(max(hi - ratio, 0.0))
            cols.append(PASS if r["equiv_m10"] == "yes" else FAIL)
            y += 1
        seps.append(y - 0.5)
        y += 1

    n = len(labels)
    ypos = []
    y = 0
    for _ in groups:
        for _ in ORDER:
            ypos.append(y)
            y += 1
        y += 1

    fig, ax = plt.subplots(figsize=(3.48, 2.95))
    ax.set_xscale("log")
    ax.axvline(MARGIN, color="#333333", lw=0.9, ls="--", zorder=1)
    ax.text(MARGIN * 1.14, max(ypos) + 0.55, "margin $m=0.10$", fontsize=5.6,
            color="#333333", va="center")

    for i in range(n):
        ax.errorbar(ratios[i], ypos[i], xerr=[[los[i]], [his[i]]], fmt="o",
                    ms=3.1, lw=0.9, capsize=1.6, color=cols[i],
                    ecolor=cols[i], zorder=3)

    for ysep in seps[:-1]:
        ax.axhline(ysep + 0.5, color="#DDDDDD", lw=0.6, zorder=0)

    ax.set_yticks(ypos)
    ax.set_yticklabels(labels, fontsize=6.0)
    ax.invert_yaxis()
    ax.set_xlim(0.004, 4.0)
    ax.set_ylim(max(ypos) + 1.0, -1.0)
    ax.set_xlabel("ratio $R=S/B$ (log scale), 95% bootstrap CI", fontsize=6.4)
    ax.tick_params(axis="x", labelsize=6.0, length=2.4, pad=1.5)
    ax.tick_params(axis="y", length=0, pad=1.5)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color("#AAAAAA")
    ax.spines["bottom"].set_color("#AAAAAA")
    ax.grid(axis="x", color="#EEEEEE", lw=0.5, zorder=0)
    ax.set_axisbelow(True)

    for ytop, head in heads:
        ax.text(0.0043, ytop - 0.78, head, fontsize=6.3, fontweight="bold",
                color="#111111", va="center", ha="left")

    ax.plot([], [], "o", ms=3.1, color=PASS, label="negligible at $m=0.10$")
    ax.plot([], [], "o", ms=3.1, color=FAIL, label="not negligible")
    ax.legend(fontsize=6.0, loc="lower center", bbox_to_anchor=(0.5, 1.005),
              ncol=2, frameon=False, handletextpad=0.25, columnspacing=1.2,
              borderaxespad=0.0)

    fig.tight_layout(pad=0.25)
    # pad_inches must be large enough that the italic "B" of the widest y-tick
    # label ("$B_\mathrm{geno}$ (primary)") is not clipped: mathtext italics
    # overhang the bounding box that bbox_inches="tight" computes.
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(OUT, f"fig2_benchmark_ladder.{ext}"),
                    dpi=400 if ext == "png" else None,
                    bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)
    print("wrote", os.path.join(OUT, "fig2_benchmark_ladder.png"))


if __name__ == "__main__":
    main()

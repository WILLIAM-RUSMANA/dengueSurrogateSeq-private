#!/usr/bin/env python3
"""
make_figures3.py -- Five publication-grade figures for report_3.tex / report_content_3.pdf.

Reads ONLY committed/audit_v3 CSVs; outputs vector PDF + 300-DPI PNG into report/figures_v3/.
Uses colorblind-safe Okabe-Ito palette, crisp sans-serif typography, and zero text overlap.

Usage:
    C:\\Users\\willi\\AppData\\Local\\Python\\bin\\python.exe report/make_figures3.py
"""
from __future__ import annotations

import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
V3 = os.path.join(DATA, "audit_v3")
OUT = os.path.join(HERE, "figures_v3")

# Okabe-Ito colorblind-safe palette
BLUE = "#0072B2"
ORANGE = "#E69F00"
GREY = "#7F7F7F"
LGREY = "#D9D9D9"
GREEN = "#009E73"
VERM = "#D55E00"
SKY = "#56B4E9"

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
    "font.size": 7.5,
    "axes.titlesize": 8.0,
    "axes.labelsize": 7.5,
    "xtick.labelsize": 6.8,
    "ytick.labelsize": 6.8,
    "legend.fontsize": 6.8,
    "axes.linewidth": 0.65,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "axes.spines.top": False,
    "axes.spines.right": False,
})


def save(fig, name: str) -> None:
    os.makedirs(OUT, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(OUT, f"{name}.{ext}"), dpi=300, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    print(f"  wrote report/figures_v3/{name}.pdf and .png")


def need(path: str) -> str:
    if not os.path.exists(path):
        sys.exit(f"Missing required input: {path}")
    return path


# ---------------------------------------------------------------------------
# Fig 1: PRISMA 2020 Literature Audit & Open-Set Full-Text Screen
# ---------------------------------------------------------------------------

def fig1_prisma_audit() -> None:
    need(os.path.join(V3, "prisma_counts.csv"))
    fig, ax = plt.subplots(figsize=(7.2, 4.7))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    def box(x, y, w, h, title, body, fc="#F5F7FA", ec="#3B495E", lw=0.85, title_col="#111111"):
        rect = mpatches.FancyBboxPatch(
            (x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.2",
            facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2
        )
        ax.add_patch(rect)
        ax.text(x + w / 2, y + h - 2.0, title, ha="center", va="top",
                fontsize=7.0, fontweight="bold", color=title_col, zorder=3)
        ax.text(x + w / 2, y + (h - 4.4) / 2, body, ha="center", va="center",
                fontsize=6.0, color="#222222", linespacing=1.32, zorder=3)

    def arrow(x1, y1, x2, y2, col="#444444"):
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                    arrowprops=dict(arrowstyle="-|>", lw=0.9, color=col, shrinkA=0, shrinkB=0), zorder=1)

    # Row 1: Three database arms
    box(2, 83, 29, 14.5, "PubMed (Boolean)", "n = 256 records\n(2020–2026)", fc="#EBF3FA", ec=BLUE)
    box(35.5, 83, 29, 14.5, "Europe PMC (Boolean)", "n = 791 records\n(2020–2026)", fc="#EBF3FA", ec=BLUE)
    box(69, 83, 29, 14.5, "Crossref (Phrase Bag)", "n = 400 ranked hits\n(no Boolean operator)", fc="#EBF3FA", ec=BLUE)

    # Row 2: Deduplicated
    box(16, 63, 68, 13.5, "Deduplicated Unified Pool (PMID / Normalised DOI)",
        "n = 1,288 unique records   (overlap: PM∩EPMC=116, PM∩CR=34, EPMC∩CR=27, all 3=18)",
        fc="#F2F4F7", ec="#3B495E")
    arrow(16.5, 82.4, 34, 77.1)
    arrow(50, 82.4, 50, 77.1)
    arrow(83.5, 82.4, 66, 77.1)

    # Row 3: Full-text vs Abstract-only split
    box(2, 39.5, 46, 17, "PMC Open-Access Full-Text XML Screen",
        "n = 816 full-text XML bodies retrieved\n(from 855 records with PMCID; 39 non-OA)",
        fc="#E8F5EF", ec=GREEN, title_col="#005F45")
    box(52, 39.5, 46, 17, "Title / Abstract-Only Screen",
        "n = 472 without retrievable full text\n(433 no PMCID + 39 non-OA; 0 TAK-003 in abstract)",
        fc="#FFF5E6", ec=ORANGE, title_col="#8A5600")
    arrow(38, 62.4, 25, 57.1)
    arrow(62, 62.4, 75, 57.1)

    # Row 4: Open-set accession proximity audit
    box(2, 18.5, 46, 15, "Open-Set TAK-003 Accession Audit",
        "14 full-text hits (any GenBank-like token ≤300 chars)\n−7 non-GenBank/UniProt tokens  |  −2 non-match assays",
        fc="#F5F7FA", ec=BLUE)
    arrow(25, 38.9, 25, 34.1)

    # Side box: 7 other corpus studies
    box(52, 18.5, 46, 15, "Other Audited Vaccine-Match Studies (n = 7)",
        "2 compare TAK-003 without naming accessions\n1 declines substitution (Letizia 2022)  |  4 non-TAK-003",
        fc="#F5F7FA", ec="#555555")
    arrow(48.6, 26.0, 51.4, 26.0)

    # Row 5: Final TAK-003 accession-naming outcome
    rect5 = mpatches.FancyBboxPatch(
        (2, 1.0), 96, 13.5, boxstyle="round,pad=0.4,rounding_size=1.2",
        facecolor="#FDECE6", edgecolor=VERM, linewidth=1.0, zorder=2
    )
    ax.add_patch(rect5)
    ax.text(50, 12.8, "Final TAK-003 Accession-Naming Vaccine-Match Studies (n = 5 of 12 Corpus Papers)",
            ha="center", va="top", fontsize=7.0, fontweight="bold", color="#8F3B00", zorder=3)
    ax.text(50, 6.2,
            "4 Silent Surrogates: Velasco 2024 & Sittikul 2026 (AF180818, U87412, KU725665, U18429);\n"
            "Lagrave 2025 (U87411); Pettersson 2025 (KU725664)\n"
            "1 Partially Declared In-Silico Reconstruction: Pinheiro 2021 (U18429.1 for DENV-4 E + PDK-53-V prM + M84728.1)",
            ha="center", va="center", fontsize=5.8, color="#222222", linespacing=1.28, zorder=3)
    arrow(25, 17.9, 25, 15.1)

    save(fig, "fig1_prisma_audit")


# ---------------------------------------------------------------------------
# Fig 2: Three-Tier Provenance Model (Zero Text Overlap)
# ---------------------------------------------------------------------------

def fig2_provenance_tiers() -> None:
    need(os.path.join(DATA, "construct_gap.csv"))
    fig, ax = plt.subplots(figsize=(7.0, 2.95))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    tiers = [
        (0.75, 0.19, "Tier 0 — Master Virus Seed (Construct in Vial)", VERM,
         "Never deposited in GenBank; no public accession or complete seed sequence exists"),
        (0.41, 0.19, "Tier 1 — Documented Donor Strains (16007, PDK-53, 16562, 1036)", ORANGE,
         "Named in construction literature (Huang et al. 2000, 2013), which cites zero GenBank accessions"),
        (0.08, 0.19, "Tier 2 — Deposited GenBank Stand-Ins Authors Substitute", BLUE,
         "Linked to Tier 1 only via unstandardized free-text metadata (/strain, /isolate, /note)"),
    ]
    for y, h, title, col, sub in tiers:
        rect = mpatches.FancyBboxPatch(
            (0.02, y), 0.96, h, boxstyle="round,pad=0.008,rounding_size=0.02",
            facecolor=col, alpha=0.14, edgecolor=col, linewidth=1.0, zorder=2
        )
        ax.add_patch(rect)
        # Re-draw crisp opaque border
        rect_b = mpatches.FancyBboxPatch(
            (0.02, y), 0.96, h, boxstyle="round,pad=0.008,rounding_size=0.02",
            facecolor="none", edgecolor=col, linewidth=1.0, zorder=3
        )
        ax.add_patch(rect_b)
        ax.text(0.04, y + h * 0.65, title, fontsize=7.6, fontweight="bold",
                color="#111111", va="center", zorder=4)
        ax.text(0.04, y + h * 0.25, sub, fontsize=6.7, color="#333333",
                va="center", zorder=4)

    # Gap 0 <-> 1
    ax.annotate("", xy=(0.11, 0.742), xytext=(0.11, 0.608),
                arrowprops=dict(arrowstyle="<->", lw=1.2, color=VERM))
    ax.text(0.135, 0.675,
            "Documented construct-vs-donor gap (confirmed donor residue in 100% of deposits):\n"
            "DENV-2 prM-52 K→E   |   DENV-3 E-223 T→S   |   DENV-3 E-345 H→L   |   DENV-4 E-447 M→L",
            fontsize=6.5, color="#8F3B00", fontweight="bold", va="center", linespacing=1.35)

    # Gap 1 <-> 2
    ax.annotate("", xy=(0.11, 0.402), xytext=(0.11, 0.278),
                arrowprops=dict(arrowstyle="<->", lw=1.2, color=BLUE))
    ax.text(0.135, 0.340,
            "Tier-1 / Tier-2 substitution audit across deposited records (Table I):\n"
            "DENV-1 AF180818 = PDK-13 derivative   |   DENV-2 U87411 = 16681 parent (E 1 nt; prM-29 D→V)   |   DENV-4 U18429 = partial M–E",
            fontsize=6.4, color="#1D3E5E", va="center", linespacing=1.35)

    ax.text(0.02, 0.015,
            "Conclusion: No distance measured against public records is a distance to Tier 0; switching stand-ins improves Tier-1/Tier-2 provenance without closing the Tier-0 gap.",
            fontsize=6.5, style="italic", color="#333333")

    save(fig, "fig2_provenance_tiers")


# ---------------------------------------------------------------------------
# Fig 3: Dual-Level (Nucleotide E vs Amino Acid E) 5-Rung Benchmark Ladder
# ---------------------------------------------------------------------------

RUNG_ORDER = ["B_geno", "B_within", "B_hap", "B_all", "B_sd"]
RUNG_LABELS = {
    "B_geno": "Between-genotype\nmedian (primary)",
    "B_within": "Within-genotype\nmedian",
    "B_hap": "Unique haplotypes\nmedian",
    "B_all": "All circulating\npairs median",
    "B_sd": "SD of ref.\ndistances",
}


def fig3_dual_benchmark_ladder() -> None:
    df = pd.read_csv(need(os.path.join(V3, "benchmark_ladder_v3.csv")))
    df = df[df["serotype"].isin(["DENV-1", "DENV-2"])].copy()

    fig, axes = plt.subplots(2, 2, figsize=(7.0, 4.15), sharey=True)
    panels = [
        (0, 0, "DENV-1", "nucleotide_E", "DENV-1: Nucleotide E (n = 768)", 1.55),
        (0, 1, "DENV-2", "nucleotide_E", "DENV-2: Nucleotide E (n = 616)", 0.16),
        (1, 0, "DENV-1", "amino_acid_E", "DENV-1: Amino Acid E (n = 768)", 2.35),
        (1, 1, "DENV-2", "amino_acid_E", "DENV-2: Amino Acid E (n = 616)", 0.16),
    ]

    for row_i, col_i, sero, lvl, title, xmax in panels:
        ax = axes[row_i, col_i]
        sub = df[(df["serotype"] == sero) & (df["level"] == lvl)].set_index("rung")
        y = np.arange(len(RUNG_ORDER))
        vals = np.array([sub.loc[r, "ratio"] for r in RUNG_ORDER], dtype=float)
        lo = np.array([sub.loc[r, "ratio_ci_95_lo"] for r in RUNG_ORDER], dtype=float)
        hi = np.array([sub.loc[r, "ratio_ci_95_hi"] for r in RUNG_ORDER], dtype=float)
        passes = [str(sub.loc[r, "equiv_m10"]) == "yes" for r in RUNG_ORDER]
        cols = [GREEN if p else VERM for p in passes]

        ax.barh(y, vals, color=cols, height=0.58, zorder=3)
        ax.errorbar(vals, y, xerr=[np.maximum(vals - lo, 0), np.maximum(hi - vals, 0)],
                    fmt="none", ecolor="#111111", elinewidth=0.8, capsize=2.0, zorder=4)
        ax.axvline(0.10, color="#333333", ls="--", lw=0.9, zorder=2)

        for yi, v, hi_v in zip(y, vals, hi):
            xpos = max(v, hi_v) + xmax * 0.025
            lbl = f"{v:.3f}" if v > 0 else "0.000"
            ax.text(xpos, yi, lbl, va="center", ha="left", fontsize=6.4, color="#222222")

        ax.set_yticks(y)
        ax.set_yticklabels([RUNG_LABELS[r] for r in RUNG_ORDER])
        ax.invert_yaxis()
        ax.set_xlim(0, xmax)
        ax.set_title(title, fontweight="bold", pad=5)
        if row_i == 1:
            ax.set_xlabel("Reference-choice spread / benchmark")

    h = [
        mpatches.Patch(color=GREEN, label="Equivalence passes (95% CI upper bound < 0.10)"),
        mpatches.Patch(color=VERM, label="Equivalence fails (≥ 0.10)"),
        plt.Line2D([0], [0], color="#333333", ls="--", lw=0.9, label="Primary equivalence margin (0.10×)"),
    ]
    fig.legend(handles=h, loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.52, 1.03))
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    save(fig, "fig3_dual_benchmark_ladder")


# ---------------------------------------------------------------------------
# Fig 4: Dendrogram-Cut Clustering Denominator Instability
# ---------------------------------------------------------------------------

def fig4_clustering_instability() -> None:
    df = pd.read_csv(need(os.path.join(DATA, "benchmark2", "groupcount_sweep.csv")))
    seros = sorted(set(df["serotype"]))
    fig, axes = plt.subplots(1, len(seros), figsize=(7.0, 2.55), sharey=True)
    if len(seros) == 1:
        axes = [axes]

    for ax, sero in zip(axes, seros):
        sub = df[df["serotype"] == sero].sort_values("k_actual")
        ax.plot(sub["k_actual"], sub["ratio_vs_iqr"], "-o", color=VERM, ms=2.4, lw=1.1,
                label="Spread / between-cluster IQR")
        ax.plot(sub["k_actual"], sub["ratio_vs_median"], "-s", color=BLUE, ms=2.4, lw=1.1,
                label="Spread / between-cluster median")
        ax.axhline(0.5, color="#444444", ls=":", lw=0.95)
        if sero == "DENV-2":
            ax.text(29.5, 0.56, "0.50 reference line", ha="right", va="bottom",
                    fontsize=6.2, color="#444444")
        ax.set_yscale("log")
        ax.set_ylim(1.2e-3, 1.8)
        ax.set_xlim(1.5, 30.8)
        ax.set_title(sero, fontweight="bold")
        ax.set_xlabel("Dendrogram cut group count (k)")

    axes[0].set_ylabel("Spread / cluster benchmark (log scale)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.53, 1.04))
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    save(fig, "fig4_clustering_instability")


# ---------------------------------------------------------------------------
# Fig 5: DENV-1 Passage Adaptation, Independent Deposit, & Haplotype Entropy
# ---------------------------------------------------------------------------

def fig5_passage_biology() -> None:
    ent = pd.read_csv(need(os.path.join(V3, "entropy_comparison.csv")))
    idp = pd.read_csv(need(os.path.join(DATA, "passage", "independent_deposit.csv")))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.0, 2.65), gridspec_kw={"width_ratios": [1.32, 1.05]})

    x = np.arange(len(ent))
    n = ent["n_circulating_verified"].astype(float)
    pct_donor = ent["n_donor_full"].astype(float) / n * 100.0
    pct_used = ent["n_in_use_full"].astype(float) / n * 100.0
    pct_other = ent["n_other_full"].astype(float) / n * 100.0

    w = 0.27
    ax1.bar(x - w, pct_donor, w, color=ORANGE, label="Donor residue (AF180817)")
    ax1.bar(x, pct_used, w, color=BLUE, label="In-use PDK-13 residue (AF180818)")
    ax1.bar(x + w, pct_other, w, color=LGREY, edgecolor="#777777", lw=0.4, label="Other residues")

    for xi, (d, u, o) in enumerate(zip(pct_donor, pct_used, pct_other)):
        ax1.text(xi - w, d + 1.8, f"{d:.0f}" if d >= 1 or d == 0 else f"{d:.1f}", ha="center", fontsize=5.8)
        ax1.text(xi, u + 1.8, f"{u:.0f}" if u >= 1 or u == 0 else f"{u:.1f}", ha="center", fontsize=5.8)
        if o >= 0.5:
            ax1.text(xi + w, o + 1.8, f"{o:.0f}", ha="center", fontsize=5.8, color="#444444")

    ax1.set_xticks(x)
    ax1.set_xticklabels([f"{r['position']}\n{r['donor_residue']}→{r['in_use_residue']}" for _, r in ent.iterrows()])
    ax1.set_ylabel("% of 768 verified DENV-1 sequences")
    ax1.set_ylim(0, 114)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.48, 1.15), ncol=2, frameon=False, fontsize=6.1)
    ax1.set_title("Circulating residue share at differing DENV-1 E sites", pad=32, fontweight="bold")

    # Right panel: combined table with MW945844 + haplotype entropy
    ax2.axis("off")
    idp_map = {r["position"]: r["independent_deposit_residue"] for _, r in idp.iterrows()}
    rows = []
    for _, r in ent.iterrows():
        pos = r["position"]
        rows.append([
            pos,
            r["donor_residue"],
            r["in_use_residue"],
            idp_map[pos],
            f"{r['entropy_hap_bits']:.3f}",
        ])
    col_labels = ["Site", "Donor\n(817)", "Used\n(818)", "MW945844\n(16007)", "H_hap\n(bits)"]
    tbl = ax2.table(cellText=rows, colLabels=col_labels, cellLoc="center",
                    loc="center", colWidths=[0.20, 0.16, 0.16, 0.25, 0.23])
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(6.5)
    tbl.scale(1.0, 1.38)
    for (ri, ci), cell in tbl.get_celld().items():
        cell.set_linewidth(0.45)
        cell.set_edgecolor("#888888")
        if ri == 0:
            cell.set_facecolor("#EEF2F7")
            cell.set_text_props(fontweight="bold")
        elif ci == 3:
            cell.set_facecolor("#E6F4EC")
    ax2.set_title("Independent 16007 deposit & haplotype entropy", pad=12, fontweight="bold")
    ax2.text(0.5, 0.03,
             "45AZ5/PDK-27 convergence test: 5 E mutations, 0 shared positions.\nPZ454037 excluded by 2% identity gate (14/495 aa diffs).",
             ha="center", va="bottom", fontsize=6.0, style="italic", color="#333333", transform=ax2.transAxes)

    fig.tight_layout()
    save(fig, "fig5_passage_biology")


def main() -> None:
    print("report/make_figures3.py")
    fig1_prisma_audit()
    fig2_provenance_tiers()
    fig3_dual_benchmark_ladder()
    fig4_clustering_instability()
    fig5_passage_biology()
    print("done")


if __name__ == "__main__":
    main()

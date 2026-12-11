#!/usr/bin/env python3
"""
make_figures2.py -- the four figures new to report_content_2.

Shares the style of report/make_figures.py (Okabe-Ito palette, 7 pt, PDF +
PNG at 300 dpi into report/figures/) and reads ONLY committed result files.

  fig_benchmark_ladder   (e) the corrected RQ4 statistic: the reference-choice
        spread as a fraction of each rung of the benchmark ladder, with 95 %
        bootstrap CIs and the equivalence margin drawn per rung
        <- data/benchmark2/decision_rule2.csv
  fig_groupcount_artifact (f) why the Stage-2 benchmark was replaced: ratio
        against between-group IQR and against between-group median, as the
        same dendrogram is cut into k = 2..30 groups
        <- data/benchmark2/groupcount_sweep.csv
  fig_provenance_tiers   (g) the three-tier provenance model, with the
        documented construct-vs-donor differences marked
        <- data/construct_gap.csv  (schematic layout is in this file)
  fig_passage_tests      (h) the DENV-1 substitutions: circulating frequency
        of the donor and in-use residues at each position, with the
        independent-deposit control
        <- data/passage/position_constraint.csv,
           data/passage/independent_deposit.csv

Run:  python report/make_figures2.py
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                        # noqa: E402
import pandas as pd                       # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(HERE, "figures")

BLUE, ORANGE, GREY, GREEN, VERM = ("#0072B2", "#E69F00", "#8c8c8c",
                                   "#009E73", "#D55E00")
PURPLE = "#CC79A7"

plt.rcParams.update({
    "font.size": 7, "axes.titlesize": 7.5, "axes.labelsize": 7,
    "xtick.labelsize": 6.5, "ytick.labelsize": 6.5, "legend.fontsize": 6.5,
    "axes.linewidth": 0.6, "pdf.fonttype": 42, "ps.fonttype": 42,
    "axes.spines.top": False, "axes.spines.right": False,
})


def save(fig, name):
    os.makedirs(OUT, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(OUT, f"{name}.{ext}"), dpi=300,
                    bbox_inches="tight")
    plt.close(fig)
    print(f"  wrote figures/{name}.pdf and .png")


def need(path):
    if not os.path.exists(path):
        sys.exit(f"missing input {path}; run the stage that produces it first")
    return path


# --------------------------------------------------------------- figure (e)

RUNG_LABEL = {
    "B_geno": "between-genotype\nmedian (primary)",
    "B_within": "within-genotype\nmedian",
    "B_hap": "all haplotype\npairs, median",
    "B_all": "all pairs,\nmedian",
    "B_sd": "SD of distances\nto the reference",
}
RUNG_ORDER = ["B_geno", "B_within", "B_hap", "B_all", "B_sd"]


def fig_benchmark_ladder():
    df = pd.read_csv(need(os.path.join(DATA, "benchmark2",
                                       "decision_rule2.csv")))
    df = df[df["ratio"].notna()]
    seros = [s for s in ("DENV-1", "DENV-2", "DENV-3", "DENV-4")
             if s in set(df["serotype"])]
    if not seros:
        print("  (no estimable serotype; figure skipped)")
        return
    fig, axes = plt.subplots(1, len(seros), figsize=(6.9, 2.5), sharey=True)
    if len(seros) == 1:
        axes = [axes]
    # One shared x-limit so the panels are comparable.  B_sd's upper CI runs
    # past it on DENV-1 (the SD of a distance set is unstable under
    # resampling when one sequence is far from the rest); the bar and the
    # verdict are unaffected and the caption says the whisker is clipped.
    XMAX = 0.35
    for ax, sero in zip(axes, seros):
        sub = df[df["serotype"] == sero].set_index("rung")
        rungs = [r for r in RUNG_ORDER if r in sub.index]
        y = np.arange(len(rungs))
        val = np.array([sub.loc[r, "ratio"] for r in rungs], dtype=float)
        lo = np.array([sub.loc[r, "ratio_ci_lo"] for r in rungs], dtype=float)
        hi = np.array([sub.loc[r, "ratio_ci_hi"] for r in rungs], dtype=float)
        passes = [str(sub.loc[r, "equivalence_passes"]) == "yes"
                  for r in rungs]
        cols = [GREEN if p else VERM for p in passes]
        ax.barh(y, val, color=cols, height=0.6, zorder=3)
        ax.errorbar(val, y, xerr=[np.maximum(val - lo, 0),
                                  np.maximum(hi - val, 0)],
                    fmt="none", ecolor="black", elinewidth=0.7,
                    capsize=1.8, zorder=4)
        # the equivalence margin is 0.10 of the benchmark, so on a
        # ratio axis it is the same vertical line on every rung
        ax.axvline(0.10, color=GREY, ls=":", lw=0.9, zorder=2)
        ax.set_yticks(y)
        ax.set_yticklabels([RUNG_LABEL.get(r, r) for r in rungs])
        ax.invert_yaxis()
        ax.set_title(sero)
        ax.set_xlabel("spread / benchmark")
        ax.set_xlim(0, XMAX)
    h = [plt.Rectangle((0, 0), 1, 1, color=GREEN),
         plt.Rectangle((0, 0), 1, 1, color=VERM),
         plt.Line2D([0], [0], color=GREY, ls=":", lw=0.9)]
    axes[0].legend(h, ["equivalence passes", "equivalence fails",
                       "margin (0.10)"], loc="lower right", frameon=False)
    fig.suptitle("Reference-choice spread against every rung of the "
                 "benchmark ladder, 95% bootstrap CI", y=1.04, fontsize=7.5)
    save(fig, "fig_benchmark_ladder")


# --------------------------------------------------------------- figure (f)

def fig_groupcount_artifact():
    df = pd.read_csv(need(os.path.join(DATA, "benchmark2",
                                       "groupcount_sweep.csv")))
    seros = sorted(set(df["serotype"]))
    fig, axes = plt.subplots(1, len(seros), figsize=(6.9, 2.4), sharey=True)
    if len(seros) == 1:
        axes = [axes]
    for ax, sero in zip(axes, seros):
        sub = df[df["serotype"] == sero].sort_values("k_actual")
        ax.plot(sub["k_actual"], sub["ratio_vs_iqr"], "-o", color=VERM,
                ms=2.2, lw=1.0, label="vs between-group IQR (Stage 2)")
        ax.plot(sub["k_actual"], sub["ratio_vs_median"], "-s", color=BLUE,
                ms=2.2, lw=1.0, label="vs between-group median")
        ax.axhline(0.5, color=GREY, ls=":", lw=0.9)
        ax.set_yscale("log")
        ax.set_title(sero)
        ax.set_xlabel("number of groups the dendrogram is cut into")
    axes[0].set_ylabel("spread / benchmark (log scale)")
    axes[0].legend(loc="upper left", frameon=False)
    fig.suptitle("The Stage-2 denominator depends on an analyst choice: the "
                 "sequences never change along either curve",
                 y=1.05, fontsize=7.5)
    save(fig, "fig_groupcount_artifact")


# --------------------------------------------------------------- figure (g)

def fig_provenance_tiers():
    gap = pd.read_csv(need(os.path.join(DATA, "construct_gap.csv")))
    fig, ax = plt.subplots(figsize=(6.9, 2.35))
    ax.axis("off")

    tiers = [
        (0.78, "Tier 0 — the construct in the vial (TAK-003 / DENVax "
               "master virus seed)", VERM,
         "never deposited in GenBank; no accession exists"),
        (0.48, "Tier 1 — documented donor strains 16007, PDK-53, 16562, "
               "1036", ORANGE,
         "named in the construction literature, which gives no accession"),
        (0.18, "Tier 2 — the GenBank records authors substitute", BLUE,
         "linked to Tier 1 only by a free-text strain designation"),
    ]
    for y, label, col, sub in tiers:
        ax.add_patch(plt.Rectangle((0.02, y), 0.96, 0.17,
                                   facecolor=col, alpha=0.18,
                                   edgecolor=col, lw=0.9,
                                   transform=ax.transAxes, zorder=2))
        ax.text(0.04, y + 0.115, label, fontsize=7.2, fontweight="bold",
                transform=ax.transAxes, zorder=3)
        ax.text(0.04, y + 0.035, sub, fontsize=6.6, color="#333333",
                transform=ax.transAxes, zorder=3)

    # the documented, verified gap between Tier 0 and Tier 1
    doc = gap[gap["record_matches"] == "carries the DONOR residue"]
    items = []
    for _, r in doc.iterrows():
        items.append(f"{r['serotype']} {r['position']} "
                     f"{r['donor_residue_expected']}→"
                     f"{r['construct_residue']}")
    uniq = sorted(set(items))
    half = (len(uniq) + 1) // 2
    gap_txt = ("documented gap, confirmed in every deposit:\n"
               + "   ".join(uniq[:half]) + "\n"
               + "   ".join(uniq[half:]))
    ax.annotate("", xy=(0.26, 0.78), xytext=(0.26, 0.65),
                xycoords=ax.transAxes, textcoords=ax.transAxes,
                arrowprops=dict(arrowstyle="<->", lw=1.0, color=VERM))
    ax.text(0.285, 0.715, gap_txt, fontsize=6.3, color=VERM, va="center",
            linespacing=1.35, transform=ax.transAxes)
    ax.annotate("", xy=(0.26, 0.48), xytext=(0.26, 0.35),
                xycoords=ax.transAxes, textcoords=ax.transAxes,
                arrowprops=dict(arrowstyle="<->", lw=1.0, color=GREY))
    ax.text(0.285, 0.415,
            "verdicts in Table I are about this link only",
            fontsize=6.4, color="#333333", va="center",
            transform=ax.transAxes)
    ax.text(0.02, 0.015,
            "No distance in this work, or in any corpus paper, is a distance "
            "to Tier 0.",
            fontsize=6.6, style="italic", transform=ax.transAxes)
    save(fig, "fig_provenance_tiers")


# --------------------------------------------------------------- figure (h)

def fig_passage_tests():
    pc = pd.read_csv(need(os.path.join(DATA, "passage",
                                       "position_constraint.csv")))
    idp = pd.read_csv(need(os.path.join(DATA, "passage",
                                        "independent_deposit.csv")))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6.9, 2.4),
                                   gridspec_kw={"width_ratios": [1.45, 1]})

    x = np.arange(len(pc))
    n = pc["n_circulating_scored"].astype(float)
    donor = pc["n_with_donor_residue"].astype(float) / n * 100
    used = pc["n_with_in_use_residue"].astype(float) / n * 100
    w = 0.38
    ax1.bar(x - w / 2, donor, w, color=ORANGE, label="donor record's residue")
    ax1.bar(x + w / 2, used, w, color=BLUE,
            label="residue in the record in use")
    for xi, (d, u) in enumerate(zip(donor, used)):
        ax1.text(xi - w / 2, d + 2, f"{d:.0f}", ha="center", fontsize=5.8)
        ax1.text(xi + w / 2, u + 2, f"{u:.0f}", ha="center", fontsize=5.8)
    ax1.set_xticks(x)
    ax1.set_xticklabels([f"{p}\n{s}" for p, s in
                         zip(pc["position"], pc["substitution"])])
    ax1.set_ylabel("% of 770 circulating DENV-1 sequences")
    ax1.set_ylim(0, 132)
    ax1.legend(loc="upper center", frameon=False, ncol=2,
               bbox_to_anchor=(0.5, 1.0))
    ax1.set_title("Which residue circulating virus carries", pad=14)

    # the independent-deposit control
    ok = idp[idp["verdict"].str.startswith("agrees with the DONOR")]
    ax2.axis("off")
    rows = [("position", "donor", "in use", "MW945844")]
    for _, r in idp.iterrows():
        rows.append((r["position"], r["donor_residue"], r["in_use_residue"],
                     r["independent_deposit_residue"]))
    tbl = ax2.table(cellText=rows[1:], colLabels=rows[0],
                    cellLoc="center", loc="center",
                    colWidths=[0.27, 0.2, 0.2, 0.33])
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(6.4)
    tbl.scale(1, 1.22)
    for (ri, ci), cell in tbl.get_celld().items():
        cell.set_linewidth(0.4)
        if ri == 0:
            cell.set_text_props(fontweight="bold")
        elif ci == 3:
            cell.set_facecolor("#E8F3EC")
    ax2.set_title(f"Independent deposit of strain 16007:\n"
                  f"agrees with the donor at {len(ok)} of {len(idp)} "
                  f"positions", fontsize=7)
    save(fig, "fig_passage_tests")


def main():
    print("report/make_figures2.py")
    fig_benchmark_ladder()
    fig_groupcount_artifact()
    fig_provenance_tiers()
    fig_passage_tests()
    print("done")


if __name__ == "__main__":
    main()

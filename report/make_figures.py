#!/usr/bin/env python3
"""
make_figures.py -- figures for report/report.tex.

Reads ONLY committed result files; writes PDF + PNG into report/figures/.
Run from anywhere:   python report/make_figures.py [--with-named]

  fig_distance_distributions  (a) per-serotype distribution of E-region
        distances from circulating sequences to each candidate reference
        <- data/distances/DENV{1..4}_E_to_references.csv,
           data/distances/reference_summary.csv (is_tak003_ref flag)
  fig_phase0_breakdown        (b) AF180818 vs AF180817 differences by region
        <- data/phase0_denv1_differences.csv
  fig_sittikul_reproduction   (c) reference sensitivity of the Sittikul et al.
        reproduction (nt differences to PV628776 / PV663128, by reference)
        <- table in data/phase5_validation.md
  fig_decision_rule           (d) decision-rule ratio per serotype
        <- data/distances/benchmark_summary.csv
        Optional second series (named-genotype benchmark, milestone M8) is
        added with --with-named from data/genotypes/decision_rule.csv
        (columns `serotype`, `ratio`, as written by phase6_genotypes.py).
        It is OFF by default so the report never silently mixes in numbers
        that have not been reviewed.
"""
import argparse
import os
import re
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(HERE, "figures")

# Colour-blind-safe palette (Okabe-Ito)
BLUE, ORANGE, GREY, GREEN, VERM = "#0072B2", "#E69F00", "#8c8c8c", "#009E73", "#D55E00"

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
    print("wrote", os.path.join("report", "figures", name + ".pdf"), "+ .png")


# ---------------------------------------------------------------- (a)
def fig_distance_distributions():
    summ = pd.read_csv(os.path.join(DATA, "distances", "reference_summary.csv"))
    summ = summ[summ.region == "E"]
    fig, axes = plt.subplots(1, 4, figsize=(7.16, 2.15), sharex=True)
    for ax, k in zip(axes, (1, 2, 3, 4)):
        sero = f"DENV-{k}"
        d = pd.read_csv(os.path.join(DATA, "distances",
                                     f"DENV{k}_E_to_references.csv"))
        refs = list(dict.fromkeys(d.reference))  # file order
        tak = set(summ[(summ.serotype == sero) & summ.is_tak003_ref].reference)
        data = [d[d.reference == r].distance.values for r in refs]
        bp = ax.boxplot(data, orientation="horizontal", showfliers=False, widths=0.62,
                        patch_artist=True, whis=(1, 99),
                        medianprops=dict(color="black", lw=0.8),
                        whiskerprops=dict(lw=0.6), capprops=dict(lw=0.6),
                        boxprops=dict(lw=0.6))
        for patch, r in zip(bp["boxes"], refs):
            patch.set_facecolor(BLUE if r in tak else "#d9d9d9")
        ax.set_yticks(range(1, len(refs) + 1))
        ax.set_yticklabels(refs)
        ax.invert_yaxis()
        n = d.circulating.nunique()
        ax.set_title(f"{sero} (n={n})")
        ax.set_xlabel("Hamming distance (E)")
    handles = [plt.Rectangle((0, 0), 1, 1, fc=BLUE, ec="k", lw=0.5),
               plt.Rectangle((0, 0), 1, 1, fc="#d9d9d9", ec="k", lw=0.5)]
    fig.legend(handles, ["TAK-003 candidate reference (as cited in corpus)",
                         "other vaccine / RefSeq record"],
               loc="lower center", ncol=2, frameon=False,
               bbox_to_anchor=(0.5, -0.1))
    fig.tight_layout()
    save(fig, "fig_distance_distributions")


# ---------------------------------------------------------------- (b)
def fig_phase0_breakdown():
    d = pd.read_csv(os.path.join(DATA, "phase0_denv1_differences.csv"))
    regions = ["prM", "E", "rest of genome"]
    key = {"prM": "prM", "E": "E", "rest of genome": "rest"}
    nt = [int(((d.level == "nt") & (d.region_group == key[r])).sum()) for r in regions]
    aa = [int(((d.level == "aa") & (d.region_group == key[r])).sum()) for r in regions]
    x = np.arange(len(regions))
    fig, ax = plt.subplots(figsize=(3.4, 2.0))
    b1 = ax.bar(x - 0.19, nt, 0.36, color=BLUE, label="nucleotide")
    b2 = ax.bar(x + 0.19, aa, 0.36, color=ORANGE, label="amino acid")
    for bars in (b1, b2):
        for r in bars:
            ax.text(r.get_x() + r.get_width() / 2, r.get_height() + 0.15,
                    f"{int(r.get_height())}", ha="center", va="bottom", fontsize=6.5)
    ax.set_xticks(x)
    ax.set_xticklabels(regions)
    ax.set_ylabel("differences, AF180818 vs AF180817")
    ax.set_ylim(0, max(nt + aa) + 1.8)
    ax.legend(frameon=False, loc="upper right")
    fig.tight_layout()
    save(fig, "fig_phase0_breakdown")


# ---------------------------------------------------------------- (c)
def parse_sittikul():
    """Rows `| ACC | n | n |` under the 'PV628776 diffs | PV663128 diffs' header."""
    lines = open(os.path.join(DATA, "phase5_validation.md"), encoding="utf-8").read().splitlines()
    start = next(i for i, l in enumerate(lines) if "PV628776 diffs" in l)
    rows = []
    for l in lines[start + 2:]:
        m = re.match(r"\|\s*([A-Z]{1,2}_?\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|", l)
        if not m:
            break
        rows.append((m.group(1), int(m.group(2)), int(m.group(3))))
    return rows


def fig_sittikul():
    rows = parse_sittikul()
    labels = {"U87412": "U87412\n(PDK-53)", "KU725664": "KU725664\n(PDK53)",
              "U87411": "U87411\n(16681)", "KU725663": "KU725663\n(16681)",
              "NC_001474": "NC_001474\n(16681)"}
    x = np.arange(len(rows))
    fig, ax = plt.subplots(figsize=(3.4, 2.1))
    ax.bar(x - 0.19, [r[1] for r in rows], 0.36, color=BLUE, label="PV628776 (Thailand 2023)")
    ax.bar(x + 0.19, [r[2] for r in rows], 0.36, color=ORANGE, label="PV663128 (Thailand 2024)")
    for xi, r in zip(x, rows):
        ax.text(xi - 0.19, r[1] + 0.03, str(r[1]), ha="center", fontsize=6.5)
        ax.text(xi + 0.19, r[2] + 0.03, str(r[2]), ha="center", fontsize=6.5)
    ax.set_xticks(x)
    ax.set_xticklabels([labels.get(r[0], r[0]) for r in rows], fontsize=5.8)
    ax.set_ylabel("nt differences (of 1485)")
    ax.set_ylim(0, 2.9)
    ax.set_yticks([0, 1, 2])
    ax.legend(frameon=False, loc="upper left", ncol=1)
    fig.tight_layout()
    save(fig, "fig_sittikul_reproduction")


# ---------------------------------------------------------------- (d)
def fig_decision_rule(with_named):
    b = pd.read_csv(os.path.join(DATA, "distances", "benchmark_summary.csv"))
    b = b.sort_values("serotype").reset_index(drop=True)
    b["ratio_proxy"] = b.between_reference_spread_median_tak003 / b.between_cluster_iqr
    series = [("cluster proxy (this report)", b.ratio_proxy.values, BLUE)]
    if with_named:
        p = os.path.join(DATA, "genotypes", "decision_rule.csv")
        if os.path.exists(p):
            n = pd.read_csv(p).set_index("serotype")
            vals = [pd.to_numeric(n.ratio.get(s), errors="coerce") if s in n.index
                    else np.nan for s in b.serotype]
            series.append(("named genotypes, IQR (M8)", np.array(vals, dtype=float), ORANGE))
            # Third series: the same spread measured against the between-genotype
            # MEDIAN rather than the IQR. The IQR of a between-group distance
            # distribution scales with the number of groups, so the DENV-1 reversal
            # in the orange series is a granularity effect; these bars show that
            # divergence-scaled, reference choice stays negligible. See Sec. IV-D.
            if "ratio_vs_median" in n.columns:
                mvals = [pd.to_numeric(n.ratio_vs_median.get(s), errors="coerce")
                         if s in n.index else np.nan for s in b.serotype]
                series.append(("named genotypes, median (M8)",
                               np.array(mvals, dtype=float), GREEN))
        else:
            print("note: --with-named given but data/genotypes/decision_rule.csv absent")
    x = np.arange(len(b))
    w = 0.8 / len(series)
    fig, ax = plt.subplots(figsize=(3.4, 2.15))
    for i, (lab, vals, col) in enumerate(series):
        off = (i - (len(series) - 1) / 2) * w
        for xi, v in zip(x, vals):
            if np.isnan(v):
                ax.text(xi, 0.02, "not\ntestable", ha="center", va="bottom",
                        fontsize=5.8, color="#555555")
            else:
                ax.bar(xi + off, v, w * 0.92, color=col, label=lab)
                lab = "_nolegend_"
                # All value labels are rotated: with three series the bars are
                # narrow enough that horizontal labels collide (e.g. DENV-2).
                txt = f"{v:.3f}" if v < 0.1 else f"{v:.2f}"
                ax.text(xi + off, v + 0.025, txt, ha="center", va="bottom",
                        fontsize=6.0, rotation=90)
    ax.axhline(1.0, color=VERM, lw=0.8, ls="--")
    ax.axhline(0.5, color=GREY, lw=0.7, ls=":")
    ax.text(len(b) - 0.5, 0.52, "0.5 (tabulation threshold)", ha="right", va="bottom", fontsize=6, color="#555555")
    ax.text(len(b) - 0.5, 1.03, "ratio = 1 (spread equals benchmark)", ha="right",
            va="bottom", fontsize=6, color=VERM)
    ax.set_xticks(x)
    ax.set_xticklabels(b.serotype)
    ax.set_ylabel("median between-reference spread\n/ between-genotype benchmark")
    ax.set_ylim(0, 1.45)
    handles, labs = ax.get_legend_handles_labels()
    if handles:
        ax.legend(frameon=False, loc="upper left", fontsize=6)
    fig.tight_layout()
    save(fig, "fig_decision_rule")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-named", action="store_true",
                    help="add the named-genotype (M8) series to the decision-rule chart")
    a = ap.parse_args()
    fig_distance_distributions()
    fig_phase0_breakdown()
    fig_sittikul()
    fig_decision_rule(a.with_named)


if __name__ == "__main__":
    sys.exit(main())

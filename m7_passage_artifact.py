#!/usr/bin/env python3
"""
M7 follow-up -- do the five AF180818/AF180817 E differences look like passage
artefacts, and does IEDB epitope density say anything about those sites?

Inputs (read-only): data/aligned/DENV1_E.aln.fasta (committed MAFFT output),
data/epitopes_iedb_overlay.csv (from m7_iedb_overlay.py).

Method, fixed before running: every DENV-1 sequence is gap-stripped and
translated (the Phase 4 convention, so residue numbers are E-protein numbers);
for each of E-130, 203, 204, 225, 477 the residue in AF180818 (the TAK-003
DENV-1 reference used by the corpus), in AF180817 (the 16007 donor record),
and in each of the 770 circulating sequences is read, and the circulating
sequences are counted as carrying the AF180818 residue, the AF180817 residue,
or neither. No threshold is applied.

Second table: IEDB epitope density. n_iedb_epitopes per DENV-1 E position
(tier-A coverage from m7_iedb_overlay.py) -> minimum, median, number of
positions with zero, and the percentile rank (share of the 495 positions with
STRICTLY FEWER epitopes) of each of the five positions. A position inside an
IEDB epitope is true of every position (coverage saturates), so this is
reported as the reason the coverage test carries no information, and is NOT
evidence that the substitutions do or do not hit immunologically important
sites.

Usage:  python3 m7_passage_artifact.py
Output: data/denv1_passage_artifact.csv (+ density table on stdout)
"""
import csv
import statistics
from Bio import SeqIO
from Bio.Seq import Seq

POS = [130, 203, 204, 225, 477]
ALN = "data/aligned/DENV1_E.aln.fasta"
OVL = "data/epitopes_iedb_overlay.csv"
OUT = "data/denv1_passage_artifact.csv"


def prot(seq):
    s = str(seq).replace("-", "").upper()
    return str(Seq(s[:len(s) - len(s) % 3]).translate())


def main():
    p818 = p817 = None
    circ = []
    for r in SeqIO.parse(ALN, "fasta"):
        if r.id == "AF180818":
            p818 = prot(r.seq)
        elif r.id == "AF180817":
            p817 = prot(r.seq)
        elif "circulating" in r.description:
            circ.append(prot(r.seq))
    rows = []
    print(f"circulating DENV-1 sequences: {len(circ)}")
    print(f"{'pos':<7}{'AF180818':>9}{'AF180817':>9}{'carry 818':>11}"
          f"{'carry 817':>11}{'neither':>9}")
    for p in POS:
        a, b = p818[p - 1], p817[p - 1]
        n = len(circ)
        c818 = sum(c[p - 1] == a for c in circ)
        c817 = sum(c[p - 1] == b for c in circ)
        other = n - c818 - c817
        rows.append({"position": f"E-{p}", "AF180818_residue": a,
                     "AF180817_residue": b, "circulating_n": n,
                     "carrying_AF180818_residue": c818,
                     "carrying_AF180817_residue": c817,
                     "carrying_neither": other})
        print(f"E-{p:<5}{a:>9}{b:>9}{c818:>11}{c817:>11}{other:>9}")
    with open(OUT, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    dens = {}
    for r in csv.DictReader(open(OVL, newline="")):
        if r["serotype"] == "DENV-1":
            dens[int(r["e_position"])] = int(r["n_iedb_epitopes"])
    v = list(dens.values())
    print(f"\nIEDB DENV-1 E coverage: {sum(x > 0 for x in v)}/{len(v)} "
          f"positions covered; epitopes per position min {min(v)}, "
          f"median {statistics.median(v)}, max {max(v)}")
    for p in POS:
        rank = 100 * sum(x < dens[p] for x in v) / len(v)
        print(f"  E-{p}: {dens[p]} epitopes; percentile rank {rank:.0f}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

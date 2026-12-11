"""Tests for refsens.py. Run from the project root: python -m pytest tests -q

Parity target: data/distances/reference_summary.csv, DENV-2 / E / U87412,
produced by the committed MAFFT pipeline (phase4_distances.py).
"""

import csv
import io
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout

import pytest
from Bio import SeqIO

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import refsens  # noqa: E402

E_FASTA = os.path.join(ROOT, "data", "extracted", "DENV2_E.fasta")
REF_SUMMARY = os.path.join(ROOT, "data", "distances", "reference_summary.csv")
BENCH = os.path.join(ROOT, "data", "distances", "benchmark_summary.csv")
FIELDS = ("n", "mean", "median", "min", "max", "q1", "q3")


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = refsens.main(argv)
    return code, out.getvalue(), err.getvalue()


def committed(ref, region="E", sero="DENV-2"):
    for r in csv.DictReader(open(REF_SUMMARY, newline="")):
        if (r["serotype"], r["region"], r["reference"]) == (sero, region, ref):
            return r
    raise KeyError(ref)


@pytest.fixture(scope="module")
def full_run():
    """All seven DENV-2 references, 618 circulating sequences (~30 s)."""
    code, out, err = run_cli([
        "--circulating", E_FASTA, "--header-contains", "circulating",
        "--reference", E_FASTA, "--reference-header-contains", "reference",
        "--serotype", "DENV-2", "--region", "E", "--json"])
    assert code == 0, err
    return json.loads(out)


def test_parity_u87412_hardcoded(full_run):
    row = next(r for r in full_run["references"] if r["reference"] == "U87412")
    assert row["n"] == 618
    assert f"{row['mean']:.6f}" == "0.060290"
    assert f"{row['median']:.6f}" == "0.063300"
    assert f"{row['min']:.6f}" == "0.041751"
    assert f"{row['max']:.6f}" == "0.353535"
    assert f"{row['q1']:.6f}" == "0.051178"
    assert f"{row['q3']:.6f}" == "0.067340"


def test_parity_every_reference_matches_committed_csv(full_run):
    assert len(full_run["references"]) == 7
    for row in full_run["references"]:
        c = committed(row["reference"])
        assert row["n"] == int(c["n_circulating"])
        for k in FIELDS[1:]:
            assert f"{row[k]:.6f}" == c[k], (row["reference"], k)


def test_spread_matches_committed_benchmark(full_run):
    b = next(r for r in csv.DictReader(open(BENCH, newline=""))
             if r["serotype"] == "DENV-2")
    sp = full_run["between_reference_spread"]
    assert f"{sp['median']:.6f}" == b["between_reference_spread_median_all"]
    assert f"{sp['max']:.6f}" == b["between_reference_spread_max_all"]
    assert full_run["benchmark_iqr"] == float(b["between_cluster_iqr"])


def test_never_selects_and_rule_wording(full_run):
    assert full_run["reference_selected_by_tool"] is None
    assert full_run["rule"] == (
        "reference choice matters if the between-reference spread is "
        "comparable to or larger than the between-genotype IQR")
    assert full_run["rule_fires"] is True    # 0.0428 spread vs 0.00404 IQR


def test_reference_from_full_genbank_genome_gives_same_row(tmp_path):
    """Route A (whole 10.7 kb record) must give the same E as the committed
    extracted FASTA and therefore the same parity row."""
    from Bio import SeqIO as S
    rec = S.read(os.path.join(ROOT, "data", "genbank", "U87412.gb"), "genbank")
    ref = tmp_path / "ref.fasta"
    ref.write_text(f">U87412\n{rec.seq}\n")
    small = tmp_path / "circ.fasta"
    recs = [r for r in SeqIO.parse(E_FASTA, "fasta")
            if "circulating" in r.description][:15]
    SeqIO.write(recs, small, "fasta")
    code, out, err = run_cli(["--circulating", str(small), "--reference",
                              str(ref), "--serotype", "DENV-2",
                              "--region", "E", "--json"])
    assert code == 0, err
    d = json.loads(out)
    # same extracted E as the committed file's U87412 record
    committed_e = next(str(r.seq).upper() for r in SeqIO.parse(E_FASTA, "fasta")
                       if r.id == "U87412")
    assert str(rec.seq).upper().find(committed_e) >= 0
    assert d["references"][0]["n"] == 15
    # single reference: rule not testable, stated as such
    assert d["verdict"].startswith("NOT TESTABLE")


def test_non_anchor_length_exits_2_naming_mafft(tmp_path):
    recs = [r for r in SeqIO.parse(E_FASTA, "fasta")
            if "circulating" in r.description][:3]
    bad = recs[0]
    bad.seq = bad.seq[:600] + bad.seq[609:]          # 9-nt in-frame deletion
    circ = tmp_path / "circ.fasta"
    SeqIO.write(recs, circ, "fasta")
    code, out, err = run_cli(["--circulating", str(circ), "--reference",
                              E_FASTA, "--reference-ids", "U87412",
                              "--serotype", "DENV-2", "--region", "E"])
    assert code == 2
    assert "MAFFT" in err and out == ""
    # explicit opt-in drops it and says so
    code, out, err = run_cli(["--circulating", str(circ), "--reference",
                              E_FASTA, "--reference-ids", "U87412",
                              "--serotype", "DENV-2", "--region", "E",
                              "--skip-nonconforming"])
    assert code == 0 and "DROPPED (needs MAFFT)" in out


def test_deterministic_and_help(tmp_path):
    recs = [r for r in SeqIO.parse(E_FASTA, "fasta")
            if "circulating" in r.description][:10]
    circ = tmp_path / "c.fasta"
    SeqIO.write(recs, circ, "fasta")
    argv = ["--circulating", str(circ), "--reference", E_FASTA,
            "--reference-header-contains", "reference",
            "--serotype", "DENV-2", "--region", "E"]
    a, b = run_cli(argv), run_cli(argv)
    assert a == b and a[0] == 0
    assert "NEVER SELECTS A REFERENCE" in a[1]
    j1, j2 = run_cli(argv + ["--json"]), run_cli(argv + ["--json"])
    assert j1 == j2
    with pytest.raises(SystemExit):
        with redirect_stdout(io.StringIO()) as h:
            refsens.main(["--help"])
    help_txt = refsens.build_parser().format_help()
    assert "NEVER SELECTS A REFERENCE" in help_txt
    assert "NO MAFFT" in help_txt and "PRE-DECLARED" in help_txt

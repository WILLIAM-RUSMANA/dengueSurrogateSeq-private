#!/usr/bin/env python3
"""
run_all.py -- single, ordered entry point for the TAK-003 reference-sequence
audit pipeline.

Each stage is one of the project's scripts, run as a subprocess with the SAME
interpreter that runs this file (sys.executable), from the repository root.

Safe-by-default design (this is meant to be demonstrable live):

  * A stage whose output files already exist is SKIPPED, not re-run. The
    committed repository already contains every output, so a plain
    `python run_all.py` re-runs nothing heavy and finishes in seconds,
    except the (offline) tests stage.
  * Nothing touches the network unless you pass --allow-network. A stage that
    would need the network is reported as BLOCKED instead of silently
    re-downloading.
  * The 2,168-genome download (phase3) is only needed to rebuild the
    gitignored FASTA files; when the downstream extraction outputs are
    present it is reported as NOT NEEDED.
  * MAFFT is only needed if data/aligned/*.aln.fasta are missing.
  * --force re-runs stages even if outputs exist. It OVERWRITES committed
    result files, so it requires an explicit window (--from/--to/--only).
  * Stages whose script does not exist yet (phase6_genotypes.py, refsens.py
    are produced by other milestones) are reported as ABSENT, not as errors.

Usage
  python run_all.py --list                     show stages and what they make
  python run_all.py --dry-run                  show what a run WOULD do
  python run_all.py                            run everything not up to date
  python run_all.py --from phase4a --to phase5 run a window of stages
  python run_all.py --only phase5 --force      re-run one stage
  python run_all.py --allow-network            permit stages that must download

Exit status: 0 all stages OK or skipped; 1 a stage FAILED; 2 a needed stage
was BLOCKED (missing input / network not allowed / MAFFT absent).
"""
import argparse
import csv
import glob
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
SEROS = ["DENV1", "DENV2", "DENV3", "DENV4"]


def P(*parts):
    return os.path.join(*parts)


def exists(rel):
    full = os.path.join(ROOT, rel)
    return os.path.isfile(full) and os.path.getsize(full) > 0


def has_glob(pattern):
    return bool(glob.glob(os.path.join(ROOT, pattern)))


def missing(paths):
    return [p for p in paths if not exists(p)]


# ---------------------------------------------------------------- requirements
def req_none():
    return []


def req_audit():
    return missing(["surrogates.gb", "surrogates.fasta"])


def req_phase0():
    return missing([P("data", "genbank", "AF180817.gb"),
                    P("data", "genbank", "AF180818.gb")])


def req_phase1c():
    m = missing([P("data", "phase1_fulltext_index.csv")])
    if not has_glob(P("data", "fulltext", "*.xml")):
        m.append("data/fulltext/*.xml (gitignored; rebuilt by phase1b)")
    return m


def req_phase1d():
    m = missing([P("data", "phase1_accession_hits.csv"),
                 P("data", "phase1_paper_screen.csv")])
    if not has_glob(P("data", "fulltext", "*.xml")):
        m.append("data/fulltext/*.xml (gitignored; rebuilt by phase1b)")
    return m


def vaccine_ref_accessions():
    path = os.path.join(ROOT, "corpus.csv")
    accs = set()
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r.get("use_type") == "VACCINE REFERENCE":
                    accs.add(r["accession"].split(".")[0])
    except OSError:
        pass
    return sorted(accs)


def req_phase2():
    m = missing(["corpus.csv"])
    for a in vaccine_ref_accessions():
        if not exists(P("data", "genbank", a + ".gb")):
            m.append(P("data", "genbank", a + ".gb"))
    return m


def req_phase2b():
    return missing([P("data", "huang2013_PMC3667780.xml")])


def req_phase4a():
    m = [P("data", "ncbi_virus", s + ".fasta") for s in SEROS]
    m = missing(m)
    m += missing([P("data", "genbank", a + ".gb")
                  for a in ("NC_001477", "NC_001474", "NC_001475", "NC_002640")])
    return m


def req_phase4b():
    m = missing([P("data", "extracted", f"{s}_{r}.fasta")
                 for s in SEROS for r in ("E", "prME")])
    absent_aln = [P("data", "aligned", f"{s}_{r}.aln.fasta")
                  for s in SEROS for r in ("E", "prME")
                  if not exists(P("data", "aligned", f"{s}_{r}.aln.fasta"))]
    if absent_aln and shutil.which("mafft") is None:
        m.append("MAFFT on PATH (needed because %d file(s) in data/aligned/ "
                 "are missing, e.g. %s)" % (len(absent_aln), absent_aln[0]))
    return m


def req_phase5():
    m = missing([P("data", "distances", "DENV2_E_to_references.csv")])
    m += missing([P("data", "genbank", a + ".gb")
                  for a in ("PV628776", "PV663128", "NC_001474")])
    return m


def req_tests():
    return missing([P("tests", "test_refsens.py")])


# ------------------------------------------------------------------ stage list
def _csvs(names, folder):
    return [P(folder, n) for n in names]


STAGES = [
    dict(id="audit", script="audit.py", args=[],
         desc="Week-1 audit of the 8 surrogate records (surrogates.gb)",
         outputs=["audit_report.md"], req=req_audit, net=None),
    dict(id="phase0a", script="phase0_af180818.py", args=[],
         desc="Phase 0, network-free: AF180818 metadata + sanity gate (stdout only)",
         outputs=[], req=lambda: missing(["surrogates.gb"]), net=None,
         legacy=True),
    dict(id="phase0", script="compare_denv1_refs.py", args=[],
         desc="Phase 0: AF180817 vs AF180818 difference counts",
         outputs=[P("data", "phase0_denv1_differences.csv")],
         req=req_phase0, net="if-missing"),
    dict(id="phase1a", script="phase1_pubmed_search.py", args=[],
         desc="Phase 1a: PubMed search, 2020-2026 (live query)",
         outputs=[P("data", "phase1_search_hits.csv")],
         req=req_none, net="always"),
    dict(id="phase1b", script="phase1_fetch_fulltext.py", args=[],
         desc="Phase 1b: PMC open-access full texts -> data/fulltext/ (gitignored)",
         outputs=[P("data", "phase1_fulltext_index.csv")],
         req=lambda: missing([P("data", "phase1_search_hits.csv")]), net="always"),
    dict(id="phase1c", script="phase1_screen_accessions.py", args=[],
         desc="Phase 1c: accession extraction + paper screening",
         outputs=[P("data", "phase1_accession_hits.csv"),
                  P("data", "phase1_paper_screen.csv")],
         req=req_phase1c, net=None),
    dict(id="phase1d", script="phase1_build_corpus.py", args=[],
         desc="Phase 1d: corpus.csv (use-type classification)",
         outputs=["corpus.csv", P("data", "phase1_corpus_notes.md")],
         req=req_phase1d, net=None),
    dict(id="phase2", script="phase2_provenance.py", args=[],
         desc="Phase 2: provenance.csv (verdict per reference accession)",
         outputs=["provenance.csv"], req=req_phase2, net="if-missing"),
    dict(id="phase2b", script="phase2_huang2013.py", args=[],
         desc="Phase 2b: what Huang et al. 2013 states about the donors",
         outputs=[P("data", "huang2013_report.md")],
         req=req_phase2b, net="if-missing"),
    dict(id="phase3", script="phase3_download.py", args=[],
         desc="Phase 3: 2,168 circulating genomes from NCBI Virus (~23 MB, network)",
         outputs=[P("data", "ncbi_virus", s + ".fasta") for s in SEROS]
         + [P("data", "ncbi_virus", "QUERY.txt")],
         req=req_none, net="always", feeds=["phase4a"]),
    dict(id="phase4a", script="phase4_extract.py", args=[],
         desc="Phase 4 steps 1-2: prM/E extraction + validation gate",
         outputs=[P("data", "extracted", f"{s}_{r}.fasta")
                  for s in SEROS for r in ("E", "prME")]
         + [P("data", "extracted", "extraction_report.csv")],
         req=req_phase4a, net=None),
    dict(id="phase4b", script="phase4_distances.py", args=[],
         desc="Phase 4 steps 3-6: alignment, distances, benchmark, epitope overlay",
         outputs=[P("data", "distances", "reference_summary.csv"),
                  P("data", "distances", "benchmark_summary.csv"),
                  P("data", "distances", "engineered_and_epitopes.csv")]
         + [P("data", "distances", f"{s}_{r}_to_references.csv")
            for s in SEROS for r in ("E", "prME")],
         req=req_phase4b, net=None),
    dict(id="phase5", script="phase5_validation.py", args=[],
         desc="Phase 5: negative control, published-number reproduction, decision rule",
         outputs=[P("data", "phase5_validation.md")],
         req=req_phase5, net="if-missing"),
    dict(id="phase6", script="phase6_genotypes.py", args=[],
         desc="Phase 6 (M8): label-based genotype benchmark, rule re-run",
         outputs=[P("data", "genotypes", n) for n in
                  ("panel.csv", "assignments.csv", "benchmark_named.csv",
                   "concordance.csv", "REPORT.md")],
         req=req_none, net="always", optional=True),
    dict(id="phase7", script="phase7_benchmark.py",
         args=["--boot", "2000", "--seed", "20260101"],
         desc="Phase 7: corrected RQ4 benchmark -- ladder, bootstrap CIs, "
              "equivalence test, group-count diagnostic",
         outputs=[P("data", "benchmark2", n) for n in
                  ("effect_sizes.csv", "benchmarks.csv", "decision_rule2.csv",
                   "groupcount_sweep.csv", "variance_decomp.csv",
                   "pair_distance_summary.csv", "REPORT.md")],
         req=lambda: missing([P("data", "aligned", "DENV1_E.aln.fasta"),
                              P("data", "genotypes", "assignments.csv")]),
         net=None),
    dict(id="phase8", script="phase8_construct_gap.py", args=[],
         desc="Phase 8: documented construct-vs-donor gap, verified in every "
              "deposit; provenance tiers",
         outputs=[P("data", "construct_gap.csv"),
                  P("data", "provenance_tiers.csv"),
                  P("data", "CONSTRUCT_GAP.md")],
         req=lambda: missing([P("data", "extracted", "DENV2_prME.fasta")]),
         net=None),
    dict(id="phase9", script="phase9_corpus_coverage.py", args=[],
         desc="Phase 9: harmonised PubMed/EuropePMC/Crossref search, "
              "full-text screen, capture-recapture coverage",
         outputs=[P("data", "coverage", n) for n in
                  ("harmonised_hits.csv", "source_overlap.csv",
                   "capture_recapture.csv", "class_counts.csv",
                   "screened_candidates.csv", "REPORT.md")],
         req=req_none, net="if-missing", optional=True),
    dict(id="phase10", script="phase10_passage_biology.py", args=[],
         desc="Phase 10: independent-deposit control, independent PDK passage "
              "series, per-position constraint",
         outputs=[P("data", "passage", n) for n in
                  ("extra_records.csv", "strain_identity_gate.csv",
                   "independent_deposit.csv", "passage_convergence.csv",
                   "position_constraint.csv", "REPORT.md")],
         req=req_none, net="if-missing", optional=True),
    dict(id="phase11", script="phase11_release.py", args=[],
         desc="Phase 11: reproducibility release (accession lists, manifest "
              "with SHA-256)",
         outputs=[P("release", n) for n in
                  ("ACCESSIONS_circulating.csv", "ACCESSIONS_references.csv",
                   "ACCESSIONS_all.txt", "CORPUS_papers.csv", "MANIFEST.csv",
                   "RELEASE.md")],
         req=lambda: missing(["provenance.csv"]), net=None),
    dict(id="figures2", script=P("report", "make_figures2.py"), args=[],
         desc="Figures new to report_content_2 (benchmark ladder, "
              "group-count artefact, provenance tiers, passage tests)",
         outputs=[P("report", "figures", f"fig_{n}.pdf") for n in
                  ("benchmark_ladder", "groupcount_artifact",
                   "provenance_tiers", "passage_tests")],
         req=lambda: missing([P("data", "benchmark2", "decision_rule2.csv")]),
         net=None, optional=True),
    dict(id="refsens", script="refsens.py",
         args=["--circulating", P("data", "extracted", "DENV2_E.fasta"),
               "--header-contains", "circulating",
               "--reference", P("data", "extracted", "DENV2_E.fasta"),
               "--reference-ids", "U87412", "--serotype", "DENV-2",
               "--region", "E"],
         desc="refsens.py reference-sensitivity tool: DENV-2 E parity demo (stdout only, ~30 s)",
         outputs=[], req=lambda: missing([P("data", "extracted", "DENV2_E.fasta")]),
         net=None, optional=True),
    dict(id="tests", script=None,
         args=["-m", "pytest", P("tests", "test_refsens.py"), "-q"],
         desc="pytest: tests/test_refsens.py (offline; ~30 s)",
         outputs=[], req=req_tests, net=None, optional=True),
]
BYID = {s["id"]: s for s in STAGES}
ORDER = [s["id"] for s in STAGES]


# --------------------------------------------------------------------- logic
def script_present(st):
    return st["script"] is None or os.path.isfile(os.path.join(ROOT, st["script"]))


def up_to_date(st):
    return bool(st["outputs"]) and not missing(st["outputs"])


def plan(st, opts):
    """Return (action, reason). action in RUN, SKIP, ABSENT, NOTNEEDED, BLOCKED."""
    if not script_present(st):
        return "ABSENT", "%s not present in this checkout" % st["script"]
    forced = opts.force
    if st.get("legacy") and not opts.only:
        return "SKIP", ("legacy week-1 script, stdout only (its text still says "
                        "AF180817 is absent); run it with --only %s" % st["id"])
    if up_to_date(st) and not forced:
        return "SKIP", "outputs present"
    if (not up_to_date(st)) and not forced:
        feeds = st.get("feeds")
        if feeds and all(up_to_date(BYID[f]) for f in feeds):
            return "NOTNEEDED", ("raw-data stage; downstream %s outputs are present"
                                 % ", ".join(feeds))
    miss = st["req"]()
    net = st.get("net")
    if net == "always":
        if not opts.allow_network:
            return "BLOCKED", "needs the network; re-run with --allow-network"
        return "RUN", "network allowed"
    if miss:
        if net == "if-missing":
            if not opts.allow_network:
                return "BLOCKED", ("missing %s; would download, re-run with "
                                   "--allow-network" % ", ".join(miss[:3]))
            return "RUN", "network allowed (will fetch %d missing input(s))" % len(miss)
        return "BLOCKED", "missing input: %s" % ", ".join(miss[:3])
    return "RUN", ("forced" if forced else "outputs missing" if st["outputs"]
                   else "no file outputs; always runs")


def banner(msg):
    print("=" * 78)
    print(msg)
    print("=" * 78, flush=True)


def run_stage(st):
    if st["script"]:
        cmd = [sys.executable, os.path.join(ROOT, st["script"])] + st["args"]
    else:
        cmd = [sys.executable] + st["args"]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    t0 = time.time()
    rc = subprocess.run(cmd, cwd=ROOT, env=env).returncode
    return rc, time.time() - t0


def select(opts):
    ids = ORDER
    if opts.only:
        want = [x.strip() for x in opts.only.split(",") if x.strip()]
        for w in want:
            if w not in BYID:
                sys.exit("unknown stage %r (see --list)" % w)
        return [i for i in ORDER if i in want]
    lo = ORDER.index(opts.from_) if opts.from_ else 0
    hi = ORDER.index(opts.to) if opts.to else len(ORDER) - 1
    if lo > hi:
        sys.exit("--from comes after --to")
    return ids[lo:hi + 1]


def do_list():
    banner("Pipeline stages (in run order)")
    print("%-8s %-26s %s" % ("STAGE", "SCRIPT", "WHAT IT MAKES"))
    for s in STAGES:
        flag = ""
        if s.get("net") == "always":
            flag = " [network]"
        elif s.get("net") == "if-missing":
            flag = " [network only if cache missing]"
        if s.get("optional"):
            flag += " [optional]"
        if s.get("legacy"):
            flag += " [legacy: only with --only]"
        script = s["script"] or "pytest"
        pres = "" if script_present(s) else "  (ABSENT in this checkout)"
        print("%-8s %-26s %s%s%s" % (s["id"], script, s["desc"], flag, pres))
        for o in s["outputs"][:3]:
            print("%-8s %-26s   -> %s" % ("", "", o.replace(os.sep, "/")))
        if len(s["outputs"]) > 3:
            print("%-8s %-26s   -> ... (%d files)" % ("", "", len(s["outputs"])))
    print("\nMAFFT is needed only to regenerate data/aligned/ (stage phase4b); "
          "committed alignments let you skip it.")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Ordered runner for the TAK-003 reference-sequence audit.")
    ap.add_argument("--list", action="store_true", help="list stages and exit")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would run/skip/block; run nothing")
    ap.add_argument("--from", dest="from_", metavar="STAGE", choices=ORDER)
    ap.add_argument("--to", metavar="STAGE", choices=ORDER)
    ap.add_argument("--only", metavar="STAGE[,STAGE]",
                    help="run just these stages")
    ap.add_argument("--force", action="store_true",
                    help="re-run even if outputs exist (overwrites committed "
                         "results; needs --from/--to/--only)")
    ap.add_argument("--allow-network", action="store_true",
                    help="permit stages that download from NCBI/PubMed")
    ap.add_argument("--keep-going", action="store_true",
                    help="continue after a FAILED stage")
    opts = ap.parse_args(argv)

    if opts.list:
        do_list()
        return 0
    if opts.force and not (opts.from_ or opts.to or opts.only):
        sys.exit("--force overwrites committed result files: name a window "
                 "with --from/--to or --only (see --list).")

    chosen = select(opts)
    mode = "DRY RUN" if opts.dry_run else "RUN"
    banner("%s: %d stage(s): %s -> %s   [python %s]" % (
        mode, len(chosen), chosen[0], chosen[-1], sys.version.split()[0]))
    if opts.force:
        print("WARNING: --force will overwrite committed outputs of the "
              "selected stages.")
    results = []
    failed = blocked = False
    for sid in chosen:
        st = BYID[sid]
        action, reason = plan(st, opts)
        label = "[%-7s]" % sid
        if action in ("SKIP", "NOTNEEDED", "ABSENT"):
            name = {"SKIP": "SKIPPED", "NOTNEEDED": "NOT NEEDED",
                    "ABSENT": "ABSENT"}[action]
            print("%s %-10s %s -- %s" % (label, name, st["desc"], reason))
            results.append((sid, name, reason, 0.0))
            continue
        if action == "BLOCKED":
            print("%s %-10s %s -- %s" % (label, "BLOCKED", st["desc"], reason))
            results.append((sid, "BLOCKED", reason, 0.0))
            if not st.get("optional"):
                blocked = True
            continue
        # action == RUN
        if opts.dry_run:
            print("%s %-10s %s -- %s" % (label, "WOULD RUN", st["desc"], reason))
            results.append((sid, "WOULD RUN", reason, 0.0))
            continue
        banner("%s RUNNING  %s" % (label, st["desc"]))
        rc, dt = run_stage(st)
        gone = missing(st["outputs"]) if st["outputs"] else []
        if rc != 0:
            print("%s FAILED (exit code %d) after %.1fs" % (label, rc, dt))
            results.append((sid, "FAILED", "exit code %d" % rc, dt))
            failed = True
            if not opts.keep_going:
                break
        elif gone:
            print("%s FAILED: exited 0 but outputs missing: %s" % (label, gone[:3]))
            results.append((sid, "FAILED", "outputs missing", dt))
            failed = True
            if not opts.keep_going:
                break
        else:
            print("%s OK (%.1fs)" % (label, dt))
            results.append((sid, "OK", "", dt))

    banner("SUMMARY")
    for sid, status, reason, dt in results:
        extra = (" (%.1fs)" % dt) if dt else ""
        print("  %-8s %-10s%s%s" % (sid, status, extra,
                                    ("  " + reason) if reason else ""))
    counts = {}
    for _, s, _, _ in results:
        counts[s] = counts.get(s, 0) + 1
    print("  " + ", ".join("%d %s" % (v, k) for k, v in counts.items()))
    if failed:
        print("RESULT: FAILED")
        return 1
    if blocked and not opts.dry_run:
        print("RESULT: BLOCKED (a needed stage could not run; see messages above)")
        return 2
    print("RESULT: OK" + (" (dry run; nothing was executed)" if opts.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
main.py -- One-command demo runner for the TAK-003 reference-sequence audit.

Usage:
    python main.py              # Run the full offline demo pipeline
    python main.py --dry-run    # Preview stages without running them
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))

DEMO_STAGES = (
    "audit,phase0,phase2,phase2b,phase4b,phase5,"
    "phase7,phase8,phase11,figures2,refsens,tests"
)


def pick_python() -> str:
    """Use the project's .venv interpreter automatically if present."""
    candidates = [
        os.path.join(ROOT, ".venv", "Scripts", "python.exe"),
        os.path.join(ROOT, ".venv", "bin", "python"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return sys.executable


def main() -> int:
    py = pick_python()
    cmd = [
        py,
        os.path.join(ROOT, "run_all.py"),
        "--only",
        DEMO_STAGES,
        "--force",
    ] + sys.argv[1:]

    print("=" * 78)
    print("TAK-003 SURROGATE SEQUENCE AUDIT -- LIVE DEMO")
    print("=" * 78)
    print(f"Python : {py}")
    print(f"Stages : {DEMO_STAGES}")
    print("Mode   : 100% offline (forced re-run on committed/cached data)")
    print("=" * 78, flush=True)

    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    t0 = time.time()
    rc = subprocess.run(cmd, cwd=ROOT, env=env).returncode
    elapsed = time.time() - t0

    print("\n" + "=" * 78)
    if rc == 0:
        print(f"DEMO COMPLETE in {elapsed:.1f}s -- ALL STAGES PASSED")
        print("Key outputs to show:")
        print("  - audit_report.md            (Week-1 surrogate audit)")
        print("  - provenance.csv             (Reference provenance verdicts)")
        print("  - data/CONSTRUCT_GAP.md      (Tier-0 vs Tier-1 construct gaps)")
        print("  - data/benchmark2/REPORT.md  (Benchmark ladder & bootstrap CIs)")
        print("  - report/figures/            (Generated figures)")
    else:
        print(f"DEMO FAILED (exit code {rc}) after {elapsed:.1f}s")
    print("=" * 78)
    return rc


if __name__ == "__main__":
    sys.exit(main())

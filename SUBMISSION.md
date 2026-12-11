# Stage 3 submission checklist (Final report + code + presentation)

Source: `Requirements/FP Desc CompBio.docx`. The deadline is **24 hours before the start of
Session 13**; the calendar date is not in the repository: **[FILL IN: date and time]**.
Mark off each box only when you have checked it yourself.

## 1. File name and upload

- [ ] One zip named `Stage-3_<Student_ID>_<Full_name>.zip`. Following the Stage-2 file name
      (`Stage-2_2802523111_William-Ekapanna-Rusmana.pptx`) this is
      `Stage-3_2802523111_William-Ekapanna-Rusmana.zip`. **Confirm with the course which
      member's ID and name the group file carries** (the second member's name and ID are not
      in the repository).
- [ ] Uploaded to the **Binus Maya LMS only**. No email, no other channel.

## 2. Exact contents of the zip

| item | where it comes from | status |
|---|---|---|
| PowerPoint (final presentation) | not in this repository; a Stage-2 deck exists, a Stage-3 deck does not | **OUTSTANDING** |
| Full codebase | `run_all.py`, `phase*.py`, `compare_denv1_refs.py`, `audit.py`, `refsens.py`, `tests/test_refsens.py`, `report/make_figures.py` | ready (M8/M9 files land from sibling milestones) |
| README with run instructions | `README.md` | ready |
| List of additional dependency packages | `requirements.txt` (pinned) plus the MAFFT note inside it and in the README | ready |
| Datasets, or links to them | `data/` (committed) and, for the gitignored raw data, `phase3_download.py` / `phase1_fetch_fulltext.py` (see README table) | ready; see section 4 |
| Final report as PDF | compile `report/report.tex` on Overleaf (upload `report/` including `figures/`, `refs.bib`) | **OUTSTANDING** |

Leave out of the zip: `.git/`, `dsaudit/`, `bench_results/`, `requirements-dsaudit.txt`,
`distributed_proj.md`, `tests/test_dsaudit.py` (a different course's project), the
third-party paper PDFs in the repository root, `data/fulltext/` (re-downloadable) and
`data/genotypes/cache/` (large, regenerable).

Size check (measured by the coordinator by building candidate zips, which supersedes my earlier
in-memory estimate of 1.7 MB):

| candidate | files | raw | zipped |
|---|---|---|---|
| everything git tracks or sees, minus gitignored | 203 | 48.47 MB | **20.87 MB (over the limit)** |
| same, minus the collected literature PDFs / PPTX / DOCX | 185 | 27.50 MB | **2.51 MB (under)** |

The deciding factor is about 21 MB of collected literature PDFs in the repository root (for
example `21-2491.pdf` 8.51 MB, `fmicb-16-1607085.pdf` 5.28 MB, `12985_2026_Article_3194.pdf`
4.53 MB). They are not code and not data the pipeline reads, and redistributing published PDFs is
a licensing problem regardless of size. **The zip must exclude them.** Also keep excluding
`data/genotypes/cache/` (about 95 MB, self-gitignored) and `data/fulltext/`.

## 3. The 10 MB rule

Once the literature PDFs are excluded the zip is about 2.51 MB, well under 10 MB, so **the
public-repository link fallback is not needed**. (It would also have been blocked: the remote
`WILLIAM-RUSMANA/dengueSurrogateSeq-private` is private.)

- [ ] Build the zip without the literature PDFs and the PPTX/DOCX from the repository root, and
      confirm its size is under 10 MB. The Stage-3 PowerPoint must also be under 10 MB.
- [ ] Only if either file exceeds 10 MB: upload a document with a link to a **public**
      repository instead (create one; the current remote is private).

## 4. The live-run risk and its mitigation

The course rule: failure to run the code during the presentation because of errors, broken
dependencies or incomplete datasets scores **0 for that criterion** (20 marks).

What can break, and the mitigation:

| risk | mitigation |
|---|---|
| dependency missing on the presenting machine | pre-install: `pip install -r requirements.txt`; check with `python run_all.py --dry-run` |
| network down or blocked | the demo path needs no network; `run_all.py` never downloads unless `--allow-network` |
| MAFFT missing | not needed: committed alignments are reused; do not demo `--force` on phase4b |
| raw FASTA absent | not needed: `data/extracted/` is committed; do not force phase4a |
| a long stage during the demo | default run skips up-to-date stages; the slowest default stages are `refsens` (~30 s) and `tests` (~30 s); use `--to phase5` to avoid them |
| different Python version | last run on 3.14.6; if the presenting machine differs, run the full demo once on it beforehand |
| `--force` overwrites committed results | it refuses to run without `--from/--to/--only`; avoid it live |

Rehearsal, on the presenting machine, from a fresh unzip of the real submission zip:

- [ ] `pip install -r requirements.txt`
- [ ] `python run_all.py --list`
- [ ] `python run_all.py --dry-run`
- [ ] `python run_all.py --to phase5` (all stages OK or SKIPPED, exit 0)
- [ ] `python run_all.py --only tests`
- [ ] `python report/make_figures.py`
- [ ] If any large optional input (`data/genotypes/cache/`, raw FASTA) is needed for a stage you plan
      to demo, confirm it is present locally (the course says datasets over 100 MB must be
      pre-downloaded).

## 5. Report checklist (20 marks)

- [ ] 4-6 pages, double column, IEEE format. The page count is **estimated** at about 5.6 (range
      5.1-6.2, so **there is a risk of exceeding 6**) in `report/report.tex`; **compile on Overleaf and read the real count.**
- [ ] Abstract is 100-150 words with no formulas or references (134 words by a script count).
- [ ] Sections: Abstract, Introduction, Methodology, Results, Discussion (with limitations),
      Conclusion (with future work), References.
- [ ] Every package, dataset and external fact is referenced (`report/refs.bib`, 52 entries).
- [ ] Every `[PENDING ...]` macro at the top of `report/report.tex` has been replaced (grep for
      `PENDING`), and the text around each still reads correctly.
- [ ] Second author name, both affiliations and the second student ID filled in.

## 6. What is still outstanding

1. The Stage-3 PowerPoint.
2. Compile the report to PDF on Overleaf (it was not compiled where it was written).
3. Second author name, student ID and both affiliations.
4. Deadline date and time.
5. A rehearsal run on the presenting machine (section 4).

### Closed since this file was first written

- **All 14 placeholders are filled.** `report/report.tex` and `report/report_preview.md`
  contain no `[PENDING …]` tags; verified by `grep`.
- **Zip versus public repository is decided: use the zip.** Measured, not estimated —
  20.87 MB zipped with the collected literature PDFs, 2.51 MB without them. Exclude them
  (see section 3) and the 10 MB rule is met, so no public repository is needed. That matters
  because the only remote is `dengueSurrogateSeq-private`, which could not have served as the
  public-link fallback anyway.
- **The decision-rule figure is rebuilt with `--with-named`.** `report/figures/fig_decision_rule.*`
  carries both the cluster-proxy and named-genotype series plus the 0.5 tabulation line.
- **The page estimate rose to ~5.6 pages (range 5.1–6.2) against a hard 6-page limit**, so the
  Overleaf compile in item 2 is a real check. If it runs over, cut Table III first, then the
  record-publications sentence in Methodology II-B.

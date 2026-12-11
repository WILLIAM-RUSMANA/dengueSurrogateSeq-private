# M9, M2 and M7 -- report

Every number below is reproducible from the project root:

```bash
python -m pytest tests -q                 # M9 parity tests (34 passed, 1 skipped)
python refsens.py --help                  # M9
python phase1_reclassify.py               # M2: the 77 UNCLEAR rows
python phase1_substitute_search.py        # M2: Scopus attempt + substitutes
python m7_iedb_overlay.py                 # M7: IEDB epitopes + overlay
python m7_passage_artifact.py             # M7: DENV-1 passage table + IEDB density
```

No existing file was modified. `corpus.csv` was not rewritten; nothing was
added to any corpus file.

---

## M9 -- `refsens.py` (reference-sensitivity CLI)

**Parity: exact.** DENV-2 / E / reference U87412, 618 circulating sequences
(`python refsens.py --circulating data/extracted/DENV2_E.fasta
--header-contains circulating --reference data/extracted/DENV2_E.fasta
--reference-ids U87412 --serotype DENV-2 --region E`):

| field | committed `reference_summary.csv` | refsens.py |
|---|---|---|
| n_circulating | 618 | 618 |
| mean | 0.060290 | 0.060290 |
| median | 0.063300 | 0.063300 |
| min | 0.041751 | 0.041751 |
| max | 0.353535 | 0.353535 |
| Q1 | 0.051178 | 0.051178 |
| Q3 | 0.067340 | 0.067340 |

All seven DENV-2 references also match their committed rows to six decimals,
and the per-sequence between-reference spread over all seven (median 0.042761,
max 0.065320) matches `benchmark_summary.csv`. These are asserted in
`tests/test_refsens.py`.

**Which filter gives 618.** `phase4_extract.process()` returns `e_pass`
(E of the anchor's length, starts with Met, no internal stop, <= 1% ambiguous
bases in E). `phase4_extract.main()` writes only `e_pass` records to
`data/extracted/*.fasta`, so the 625 records in `DENV2_E.fasta` are 7
references + 618 circulating that already passed. `refsens.py` applies the
same `e_pass` test to its own inputs, so feeding it raw genomes uses the same
filter; excluded sequences are listed, not dropped silently.

**Design.** The tool never selects a reference (stated in `--help`, in the
output header and as `reference_selected_by_tool: null` in `--json`). The
decision rule is quoted verbatim. "Comparable" was not quantified in the
project brief; the tool pre-declares median spread / benchmark IQR >= 0.5 in
its docstring (overridable with `--comparable-ratio`). With it, DENV-2 /
U87412 vs U87411 gives ratio 0.1667 -> rule does not fire, the same as
findings.md Phase 5.3.

**Limitation found while verifying "the alignments are gapless".** The claim
holds for DENV-2 and DENV-3 E (`compared_columns` 1485 / 1479 for every row)
but **not** for DENV-1 E (1481-1485) or DENV-4 E (1484-1485): a few sequences
are gapped in the committed MAFFT alignment. `refsens.py` is positionwise (no
MAFFT, no alignment), so on DENV-1 it differs slightly from the committed
numbers (AF180818 mean 0.082175 vs committed 0.082169; max 0.352189 vs
0.349966); medians and quartiles agree. This is documented in `--help`.
Sequences whose extracted region is not the anchor length make the tool exit
2 naming MAFFT as the prerequisite (tested).

---

## M2a -- the 77 `UNCLEAR` rows (`phase1_reclassify.py`)

**Full-text route.** `data/fulltext/` is absent locally. Classification works
from the `verbatim_sentence` already stored in `corpus.csv` (windows via the
imported `phase1_build_corpus._window`, `WINDOW = 100`). The single exception
is rule V3, which needs the paragraph; for that one paper (PMID 34489965,
PMC8417696) the PMC XML was re-fetched with the same efetch call as
`phase1_fetch_fulltext.py` (cached in the gitignored `data/fulltext/`).
Step 0 re-runs `classify()` on every row and aborts unless it still says
UNCLEAR.

| outcome | rows |
|---|---|
| PHYLOGENY TAXON | 39 |
| MAPPING REFERENCE | 6 |
| VACCINE REFERENCE | 3 |
| still UNCLEAR | 29 |
| **total** | **77** |

Reclassified 48 + still UNCLEAR 29 = 77. By rule: M1 mapping 6; P1 outgroup 1;
P2 clade/lineage wording 22; P3 "phylogen" section heading + relatedness
wording 16; V2 relative clause 1; V3 paragraph context 2. Rules are declared
in the script docstring before review. One rule (X, a block on P2/P3 when the
sentence says "with respect to", "recombination" or "parental") was **added
after the first run**, which had wrongly moved six rows (NC_001477 numbering
sentences, a recombination sentence); the docstring says so. Verbatim window,
rule and justification are stored per row in `data/corpus_unclear_review.csv`.

### New vaccine-reference accessions -- the key safety result

**No new TAK-003 vaccine-reference accession.** `is_new_tak003_accession` is
False on all 77 rows. The three new VACCINE REFERENCE rows:

| row | PMID | accession | vaccine (from the paper's own paragraph) | new accession? |
|---|---|---|---|---|
| 141 | 36962260 | AF349753 | Dengvaxia (relative clause: "incorporated in ... Dengvaxia vaccine") | no (already VR in this paper) |
| 158 | 34489965 | U18429.1 | TAK-003 ("TAK-003 is a tetravalent vaccine ... For DENV4, only the E protein-coding sequence (Accession number: U18429.1) was found") | no -- U18429 is already in the set; PMID 34489965 becomes a third paper using it |
| 156 | 34489965 | AY648961.1 | LAV-TDV (TV003 family), not TAK-003 | **yes, but not TAK-003** |

The TAK-003 set stays AF180818, U87412, U87411, KU725664, KU725665, U18429.
Phases 2 and 4 are unaffected. The one new accession, AY648961.1, is a
DENV-3 stand-in for a vaccine whose accession the authors did not obtain
("We did not obtain the accession number for DENV3 antigen, therefore, we used
the sequence obtained from the Sleman/78 DENV strain, accession number:
AY648961.1"). It is for the LAV-TDV formulation, so the findings.md statement
that no paper acknowledges a TAK-003 stand-in is unchanged. That LAV-TDV is
TV003 rests on the corpus tag (Phase 1), not on a sentence in the paper.

### The 29 that stay UNCLEAR, with reasons

| count | reason (what the text shows) |
|---|---|
| 5 | the paper's own isolate (PV628776.1 / PV663128.1, PMID 42135747), compared TO a vaccine or described alone; the vocabulary has no study-sequence type |
| 5 | no vaccine label, no mapping or tree wording in the stored sentence (EU920835/EU920848, LC436673/MN328061, MK894339.1 in Discussion) |
| 5 | parental strains of a recombination analysis (HM631851, KF955446, ON911333) |
| 4 | stored sentence is a fragment starting at the accession (split at "nos." / "Fig.") |
| 3 | non-vaccine "reference/standard strain" for substitution counting (KM204119, EU848545) |
| 2 | NC_001477 as nucleotide-numbering reference |
| 2 | nucleotide-position tokens (C10274, A10297), not accessions |
| 2 | `ID591353`: an IEDB epitope identifier in a figure legend, not a sequence accession |
| 1 | A63881: a reagent catalogue number |

---

## M2b -- Scopus and substitutes (`phase1_substitute_search.py`)

**Scopus: blocked, not searched.** Two attempts, no credentials exist:

| target | result |
|---|---|
| Elsevier Search API, `https://api.elsevier.com/content/search/scopus?query=TITLE-ABS-KEY(dengue AND (TAK-003 OR Qdenga OR DENVax) AND vaccine)&count=1` | HTTP 401; `X-ELS-Status: AUTHENTICATION_ERROR - Invalid API Key`; body `{"service-error":{"status":{"statusCode":"AUTHENTICATION_ERROR","statusText":"Invalid API Key"}}}` |
| Scopus web UI, `https://www.scopus.com/results/results.uri?src=s&s=...` | Cloudflare: HTTP 403 with a browser user agent (curl), HTTP 302 with the script's own user agent; no results page either way |

**Substitutes (a substitute for, not an equivalent of, Scopus).** The nine
queries are imported from `phase1_pubmed_search.py` (not retyped) and sent
verbatim; a 2020-2026 year filter is appended as in Phase 1. Europe PMC
supports the boolean syntax; Crossref and Semantic Scholar do not, so their
searches are free-text relevance rankings of the same strings.

| source | outcome |
|---|---|
| Europe PMC | all 9 queries ran. hitCount Q1 463, Q2 66, Q3 50, S1 463, S2 1242, S3 393, S4 328, S5 913, S6 603; first 300 per query read; 1,474 distinct records, 1,448 not among the 39 Phase 1 PMIDs. Q2 returns 66 here against PubMed Count = 0 for the same words. |
| Crossref | all 9 queries ran; top 100 per query (total-results 1,499 to 1,034,156, relevance-ranked, so these are not result sets); 613 distinct, 609 new. Most records have no abstract and were screened on title alone. |
| Semantic Scholar | **failed.** HTTP 429 "Too Many Requests ... apply for a key" on query Q1 after two back-offs (5 s, 10 s); the remaining queries were not run. 0 records. |

Pre-declared screen (docstring): dengue + a vaccine name + a comparison cue and
a sequence cue in title/abstract, then every sentence in the Europe PMC full
text (where a PMC id exists) that has a vaccine name, a comparison cue and a
sequence cue. 2,020 unique new records read; 114 passed the screen
(`data/substitute_search_candidates.csv`, with verbatim abstracts and
sentences). The screen only surfaces candidates; whether one meets the Phase 1
inclusion rule (the paper states it compared sequences it studied against at
least one named dengue vaccine) is a human reading, made here from the stored
abstract/full-text sentences. A paper whose abstract fails the screen and has
no open full text was not read.

**Result: two new papers meet the rule on the evidence read, neither is
TAK-003-specific, and neither is added to any corpus file.**

| PMID | DOI | what qualifies it (from its own text; verbatim in the CSV) |
|---|---|---|
| 38793612 | 10.3390/v16050730 (Viruses 2024) | aligns known T-cell epitopes with 107 Indian DENV polyprotein sequences and matches the conserved ones against six named vaccines, including DENVax (the TAK-003 construct family) and CYD-TDV (abstract and Methods/Discussion sentences) |
| 36068106 | 10.1016/j.vaccine.2022.08.055 (Vaccine 2022) | CYD14 trial: analyses prM/E amino-acid sequences of trial cases by their distance from the CYD-TDV vaccine inserts (abstract); CYD-TDV only |

Two more were seen and **not** counted because the evidence in hand does not
establish the rule: PMID 32542024 (10.1371/journal.pone.0234236, CYD-TDV
microneutralization; a full-text sentence describes vaccine-insert mismatches
but the abstract is about the assay, so whether the paper itself computes them
is unread) and the bioRxiv preprint 10.1101/2022.09.08.507083 (India
evolutionary dynamics; abstract says "divergence from the vaccine strains"
without naming one). Neither new qualifying paper supplies a TAK-003 accession
(no accession was extracted), so nothing here changes Phase 2 or 4.
Because Scopus was not run and Semantic Scholar failed, **the corpus remains
PubMed-only plus this partial substitute check; completeness is not shown.**

---

## M7 -- IEDB epitopes (`m7_iedb_overlay.py`, `m7_passage_artifact.py`)

IEDB **was reachable** (`https://query-api.iedb.org/epitope_search`, HTTP 200,
PostgREST, no credentials). 13,934 epitopes have a dengue source organism.
IEDB's `parent_source_antigen_names` maps 13,816 of them to "RNA-directed RNA
polymerase (UniProt:O09234)" whatever protein they lie in, so it cannot select
E; the pre-declared filter uses the curated source antigen (named
envelope / E protein, or a polyprotein span inside residues 280-775). That
leaves **2,895 E epitopes** (2,611 linear, 284 discontinuous).

`data/epitopes_iedb.csv` (7,886 epitope-by-serotype rows) carries, per row,
the IEDB epitope id, epitope text verbatim, IEDB's antigen accession and
start-end verbatim, assays, MHC, PubMed ids and reference titles. Positions
are E-protein numbering, obtained by placing the peptide in the TAK-003
reference E: exact 2,109 rows, approximate (unique best, <= 2 mismatches)
2,176, residue lists verified 225, numbering unverified 59, not placed 3,317
(no match within the pre-declared tolerance in that serotype's TAK-003 reference E). 2,734 of 2,895
distinct epitopes are placed in at least one serotype.

### The 10 corpus-derived positions

All 10 are covered by IEDB epitopes (13-34 per position), and the circulating
counts recomputed here equal the committed ones (e.g. DENV-1 E-52 513/770,
DENV-2 E-362 1/618). None of the 10 is "missing" from IEDB. **This
confirmation carries no information**, see next.

### IEDB coverage is saturated, so the overlay cannot discriminate

IEDB epitopes cover **495 / 495** DENV-1 E positions (DENV-2 495/495, DENV-3
493/493, DENV-4 495/495). Epitopes per DENV-1 position: min 5, median 21,
max 68. "Falls inside an IEDB epitope" is therefore true of every residue and
says nothing about whether a position is immunologically important.
Positions that differ between the TAK-003 reference and >= 1 circulating
sequence also saturate: 272 / 222 / 88 / 205 positions (DENV-1/2/3/4), of
which 268 / 217 / 88 / 204 are "new" relative to the 10. A new position
falling on a differing residue is thus the rule, not a finding.

### AF180818 vs AF180817 constraint

The five differing DENV-1 E positions (130, 203, 204, 225, 477) are each
covered by 10-17 IEDB DENV-1 epitopes, so the coverage-based overlap is not
empty. That is the saturation above: on epitope density they sit at the 8th,
21st, 28th, 21st and 3rd percentile of the 495 positions (rank = share of
positions with strictly fewer epitopes), i.e. below the median, not enriched.
**The IEDB overlay must not be read as showing that the substitution hits
important sites.** The result that stands is the original one: against the
corpus-reported DENV-1 epitope positions (52, 155, 161, 171) the overlap is
empty. Nothing here shows that epitope-level mismatch estimates in any study
are compromised (research_proposal.html section 8.4).

### Passage-artefact pattern at the five positions (`data/denv1_passage_artifact.csv`)

Circulating DENV-1 sequences (770), gap-stripped and translated from
`data/aligned/DENV1_E.aln.fasta`:

| position | AF180818 (used) | AF180817 (donor) | carrying 818's residue | carrying 817's | neither |
|---|---|---|---|---|---|
| E-130 | A | V | 0 | 769 | 1 |
| E-203 | K | E | 15 | 723 | 32 |
| E-204 | K | R | 768 | 2 | 0 |
| E-225 | L | S | 0 | 683 | 87 |
| E-477 | V | M | 1 | 769 | 0 |

At E-130, 203, 225 and 477 the record used as the TAK-003 DENV-1 reference
carries a residue that is essentially absent from these circulating
sequences, while the uncited donor carries the circulating consensus; E-204
runs the other way. AF180818 is the PDK-13 passage derivative (Phase 2), so
the pattern is what cell-culture adaptation would produce, and it is
consistent with the mean-distance gap in findings.md (0.08217 vs 0.07884).
Two cautions: "passage artefact" is an inference from the record's own
annotation, not shown here by passage-series data; and the circulating set is
SE-Asian genomes from 2015-2024. The consequence is limited to sequence
distance: a study using AF180818 carries about four amino-acid mismatches
that are not vaccine-versus-circulating divergence. It does not bear on any
effectiveness conclusion.

---

## Not done / limits

- Scopus itself was not searched; Semantic Scholar was rate-limited.
- Epitope placement is by peptide text, not IEDB's antigen numbering, and 3,317
  rows are not placed.
- No tier-B (stricter B-cell/positive/exact) IEDB overlay is committed.
- A paper whose abstract fails the substitute screen and which has no open
  full text is not read.

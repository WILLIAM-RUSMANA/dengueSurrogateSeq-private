# TAK-003 reference-sequence audit — findings

Every number below is reproducible from the saved scripts. Run order:

```bash
python3 compare_denv1_refs.py      # Phase 0
python3 phase1_pubmed_search.py    # Phase 1a
python3 phase1_fetch_fulltext.py   # Phase 1b
python3 phase1_screen_accessions.py# Phase 1c
python3 phase1_build_corpus.py     # Phase 1d -> corpus.csv
python3 phase2_provenance.py       # Phase 2  -> provenance.csv
python3 phase2_huang2013.py        # Phase 2b
python3 phase3_download.py         # Phase 3
python3 phase4_extract.py          # Phase 4 steps 1-2
python3 phase4_distances.py        # Phase 4 steps 3-6
python3 phase5_validation.py       # Phase 5
python3 phase6_genotype.py         # Phase 6 -> label-based genotype benchmark
```

Environment: Linux container, Python 3.13, biopython 1.88, pandas 3.0.5,
pdfplumber 0.11.10, MAFFT v7.526, scipy. Sequence and literature data from
NCBI Entrez / NCBI Virus / PubMed Central.

---

## Phase 0 — does the DENV-1 reference substitution have numerical consequences?

`AF180817` (strain 16007, the wild-type donor Huang cites) versus `AF180818`
(strain "16007 (PDK-13)", a passage derivative of that donor).

Both records are 10735 bp, share an identical CDS span (94–10273) and carry all
ten `mat_peptide` features at identical coordinates, so position *i* in one is
homologous to position *i* in the other and no alignment was needed. prM and E
were located from each record's own `mat_peptide` features: prM 436–934,
E 934–2419 (0-based half-open). Both E sequences translate to 495 aa with no
internal stop — the sanity gate passed.

| region | nt differences | aa differences |
|---|---|---|
| prM | **0** | **0** |
| E | **7** | **5** |
| rest of genome | **7** | **3** |
| total | 14 | 8 |

The five E amino-acid differences: **E-130 Val→Ala, E-203 Glu→Lys,
E-204 Arg→Lys, E-225 Ser→Leu, E-477 Met→Val**.

The three outside prM-E: NS3-182 Glu→Lys, NS3-510 Tyr→Phe, NS4A-144 Met→Val.
These lie in the region the real construct takes from the DENV-2 PDK-53
backbone, so they are not part of the vaccine's DENV-1-derived sequence.

**Answer: yes, but confined to E.** The substitution changes nothing in prM and
five residues in E.

---

## Phase 1 — corpus and accession classification

PubMed, 2020–2026. The brief's second query returns `Count = 0` exactly as
written (the quoted phrase "vaccine strain" co-occurring with "genetic
distance" and "circulating" matches no indexed record), so six supplementary
queries were added and are recorded verbatim in `phase1_pubmed_search.py`.

- 39 unique PMIDs; 33 full texts retrieved from the PMC open-access subset.
- **Scopus was not searched** — no access from this container. Recorded as a
  gap, not worked around.
- 12 papers met the inclusion rule (fixed before any distance was computed:
  the paper must state that it compared sequences it studied against at least
  one named dengue vaccine).
- `corpus.csv`: 162 rows, 108 distinct accessions.

| use-type | rows |
|---|---|
| VACCINE REFERENCE | 53 |
| PHYLOGENY TAXON | 28 |
| MAPPING REFERENCE | 4 |
| UNCLEAR | 77 |

Use-type is decided on a window around each accession, not on the whole
sentence, and the matched words are kept in `justification_quote`. This
matters: a sentence such as *"X, Y and Z were compared with the Qdenga vaccine
strain (U87411)"* contains a vaccine name, but only U87411 is the vaccine
reference. Seven accessions take more than one use-type across different
sentences, which is the multi-role case the brief anticipated.

### TAK-003 reference accessions actually in use

| serotype | accession | papers |
|---|---|---|
| DENV-1 | AF180818 | PMID 39700304, 42135747 |
| DENV-2 | U87412 | PMID 39700304, 42135747 |
| DENV-2 | U87411 | PMID 40266131 |
| DENV-2 | KU725664 | PMID 40913469 |
| DENV-3 | KU725665 | PMID 39700304, 42135747 |
| DENV-4 | U18429 | PMID 39700304, 42135747 |

`AF180817`, the wild-type DENV-1 donor, is used by **no paper in the corpus**.

### Does any paper acknowledge using a stand-in sequence?

**One does, and it declines to substitute.** Letizia et al. 2022, Burkina Faso
(PMID 35608626, EID): *"We were unable to obtain genome sequences of the
TAK-003 dengue vaccine (Takeda…)"* — and compared only against Dengvaxia and
TetraVax-DV-TV003.

**No paper that does use a TAK-003 stand-in acknowledges that it is one.** The
other grep hits for the brief's terms were all unrelated: patient vaccination
records being unavailable for ethical reasons (PMID 42135747), qPCR Ct values
used as a proxy for viral load and a PLOS editorial note about trademark
symbols (PMID 36962260), and commercial flavivirus VLP vaccines not existing
(PMID 38416210).

---

## Phase 2 — provenance

`provenance.csv`. Verdicts are assigned from each record's own text; a missing
qualifier is written `ABSENT`.

| accession | serotype | /strain | expected donor | verdict |
|---|---|---|---|---|
| AF180818 | DENV-1 | `16007 (PDK-13)` | 16007 | **ATTENUATED DERIVATIVE** |
| AF180817 | DENV-1 | `16007` | 16007 | CORRECT DONOR |
| U87412 | DENV-2 | `PDK-53` | PDK-53 | CORRECT DONOR |
| KU725664 | DENV-2 | `PDK53` | PDK-53 | CORRECT DONOR |
| U87411 | DENV-2 | `16681` | PDK-53 | **WRONG STRAIN** |
| KU725663 | DENV-2 | `16681` | PDK-53 | WRONG STRAIN (not cited as a reference) |
| KU725665 | DENV-3 | `16562` | 16562 | CORRECT DONOR |
| U18429 | DENV-4 | isolate `1036` | 1036 | CORRECT DONOR |

Two findings stand out.

1. **AF180818 is a passage derivative, not the donor.** Its `/strain` is
   `16007 (PDK-13)` and its `/note` reads *"derived from parental strain 16007
   by passage in primary dog kidney cell culture"*. Two corpus papers use it as
   the TAK-003 DENV-1 reference. The actual donor record, AF180817, differs
   from it by 5 E amino acids (Phase 0) and is cited by nobody.
2. **U87411 is the unattenuated parent.** PMID 40266131 calls it *"Qdenga
   vaccine strain (U87411)"* and reports 46 amino-acid substitutions against
   it, but the record states `/strain 16681`.

Attenuation was judged on named passage series (`PDK-nn`, `PGMK-nn`, `FRhL`)
only. A bare mention of passage is routine propagation and does not make a
record a derivative: AF180817's `/note` is *"mosquito-2/LLC-MK2-1 passaged
virus"*, which is amplification of the wild-type isolate.

Caveats recorded rather than resolved:
- **U87412's VV45R clone identity is unverifiable.** The record says `PDK-53`;
  the brief's donor is the clone-derived VV45R. No record states VV45R.
- **U18429 is 1637 bp**, covering mature M through E only. It cannot supply prM,
  so it contributes to E comparisons but not prM-E ones.
- Nine accessions used as references for *other* vaccines (CYD-TDV, TV003) are
  logged with verdict `NOT ASSESSED`; the brief documents donors for TAK-003
  only.

### Huang et al. 2013 (PLoS NTD 7(5):e2243, PMC3667780)

- **It names no GenBank accession for any of the four components.** Every
  accession used downstream as a TAK-003 reference was chosen by the citing
  authors, not supplied by the construction paper.
- Donors, verbatim: *"DENV-1 16007, DENV-2 16681, DENV-3 16562, and DENV-4 1034
  served as wild type (wt) DENV controls, and they were the parental genotype
  viruses for the DENVax viruses."* Progenitors: *"D2/1-V, D2 PDK-53-VV45R,
  D2/3-V, and D2/4-V"*.
- **`PDK-13` appears 0 times**, while `16007` appears 5 times as the DENV-1
  wild-type parent. The construction paper gives no support for using a PDK-13
  passage derivative as the DENV-1 reference.
- **The DENV-4 strain number is internally inconsistent**: `1034` once (Viruses
  and Cells), `1036` four times elsewhere, including a second parental-virus
  listing. The brief says 1036, the majority usage. Recorded **UNCERTAIN**.

---

## Phase 3 — circulating sequences

2,168 full-length genomes: Indonesia, Thailand, Vietnam, Philippines,
Malaysia; collection years 2015–2024. Query parameters in
`data/ncbi_virus/QUERY.txt`.

| serotype | sequences | FASTA |
|---|---|---|
| DENV-1 | 793 | 8.5 MB |
| DENV-2 | 682 | 7.3 MB |
| DENV-3 | 290 | 3.1 MB |
| DENV-4 | 403 | 4.3 MB |

FASTA and metadata record counts match exactly for all four.

Two documented deviations:

1. **"Complete genomes only" was applied by length (10,000–11,000 bp), not by
   NCBI's `Completeness_s` flag.** That flag is set on only 83 / 51 / 116 / 81
   records for DENV-1/2/3/4, against 793 / 682 / 290 / 403 genomes in the
   length band. The flag tracks whether the submitter declared the record
   complete or the CDS is annotated partial, not whether the genome is
   full-length; taking it literally would discard about 85% of usable genomes.
   `Completeness_s` is retained as a metadata column so the flag-based subset
   stays reproducible.
2. **FASTA came from Entrez efetch keyed on the metadata accession list**,
   because the NCBI Virus `vvsearch2` FASTA endpoint returns an empty body for
   this query under every `fl` variant tried.

---

## Phase 4 — pipeline

### Extraction

The downloaded genomes carry no usable prM/E annotation, and neither do five of
the reference records (U87411, U87412, KU725663, KU725664, KU725665 have zero
`mat_peptide` features). One uniform annotation-free method was therefore
applied to every sequence: find the polyprotein ORF, align its first ~850
residues to the serotype's RefSeq anchor polyprotein, project the anchor's own
prM and E boundaries through that alignment, and cut. Partial deposits (the
~1983 bp prM-E-only CYD-TDV records, the 1637 bp U18429, a 15 kb cDNA-clone
record) take a second route that aligns all six reading frames to the anchor's
prM-E slice; both routes are tried and the one yielding an E of the anchor's
length is kept, so no ORF-length cutoff decides the method.

Anchors, from each RefSeq's own `mat_peptide` features: NC_001477 (DENV-1),
NC_001474 (DENV-2), NC_001475 (DENV-3), NC_002640 (DENV-4).

### Validation gate

| serotype | n | brief's gate | + ambiguity filter |
|---|---|---|---|
| DENV-1 | 793 | 99.6% | 97.1% |
| DENV-2 | 682 | 98.5% | 90.6% |
| DENV-3 | 290 | 99.3% | 99.3% |
| DENV-4 | 403 | 97.8% | 95.8% |
| **total** | **2168** | **98.9% — PASS** | **95.1% — below 98%** |

The brief's gate (expected length, Met start, no internal stop) passes at
**98.9%**. Adding this pipeline's own filter — excluding sequences with more
than 1% ambiguous bases in E, since they make a per-site mismatch proportion
unreliable — drops the rate to 95.1%. That shortfall is a property of the
deposited sequences, not of the coordinates: 105 of the 106 failures involve
ambiguous bases. Extraction here is already alignment-based for every sequence
and applied uniformly with no per-record patching, so the brief's prescribed
remedy for a sub-98% rate was already in force.

### Distances to each reference (E, normalised Hamming)

DENV-1, 770 circulating sequences:

| reference | role | mean | median | min | max |
|---|---|---|---|---|---|
| AF180818 | TAK-003 as used | 0.08217 | 0.08148 | 0.06195 | 0.34997 |
| AF180817 | true donor, uncited | 0.07884 | 0.07811 | 0.05993 | 0.34997 |
| KX239894 | CYD-TDV | 0.05023 | 0.04377 | 0.03434 | 0.35131 |
| AY145123 | TV003 | 0.07141 | 0.07677 | 0.00269 | 0.36008 |

DENV-2, 618 circulating sequences:

| reference | role | mean | median |
|---|---|---|---|
| U87412 | TAK-003 as used (PDK-53) | 0.06029 | 0.06330 |
| KU725664 | cited as PDK53 | 0.06029 | 0.06330 |
| U87411 | cited as Qdenga; is 16681 | 0.05980 | 0.06263 |
| KU725663 | 16681 | 0.05980 | 0.06263 |
| NC_001474 | RefSeq (16681) | 0.05980 | 0.06263 |
| KX239895 | CYD-TDV | 0.06319 | 0.07037 |
| AY744149 | TV003 | 0.10478 | 0.10303 |

DENV-3 (288 sequences): KU725665 **0.06566**, AF349753 0.06745,
KX239896 0.07052, NC_001475 0.07385.
DENV-4 (386 sequences): U18429 **0.07434**, KX239897 0.07077,
AF326827 0.07792, NC_002640 0.07792.

Full tables per serotype and region in `data/distances/`.

### Engineered construct substitutions

| construct | position | brief: wt → engineered | observed in references |
|---|---|---|---|
| D2/3 | E-345 | His → Leu | **H in all four DENV-3 references** — none carries Leu |
| D2/4 | E-447 | Met → Leu | **M in all four DENV-4 references** — none carries Leu |
| D2/4 | C-100 | Arg → Ser | **R in all five DENV-2 references** — none carries Ser |
| D2/4 | E-364 | Ala → Val | A in U18429, but **V in KX239897, AF326827 and NC_002640** |

Three of the four behave as the brief predicts: the published reference
sequences carry the wild-type residue, so a study using them is comparing
against a sequence that lacks the construct's engineered change.

**E-364 is contrary to the background.** The brief lists E-364 Ala→Val as
"absent from any wild-type donor", but Val is present at E-364 in three DENV-4
references, including NC_002640, the DENV-4 RefSeq. Ala appears only in
U18429 (isolate 1036). On this evidence Val is an ordinary DENV-4 residue and
Ala is the variant specific to strain 1036, so E-364 Ala→Val cannot be treated
as construct-specific.

### Epitope overlay

E epitope positions were taken from the corpus papers themselves, each stored
with the PMID that states it (`data/distances/engineered_and_epitopes.csv`); no
epitope position is recalled from memory, and IEDB was not reachable, so this
is a corpus-derived list, not a comprehensive one.

Positions where circulating sequences differ from the TAK-003 reference:

| serotype | position (source) | reference residue | circulating differing |
|---|---|---|---|
| DENV-1 | E-52 (1F4, PMID 41762122) | N | 513 / 770 |
| DENV-1 | E-155 (HMAb 1F4, PMID 37933502) | T | 657 / 770 |
| DENV-1 | E-161 (HMAb 1F4, PMID 37933502) | T | 6 / 770 |
| DENV-1 | E-171 (PMID 42135747) | S | 658 / 770 |
| DENV-2 | E-71 (PMID 40266131) | E | 344 / 618 |
| DENV-2 | E-149 (PMID 40266131) | H | 345 / 618 |
| DENV-2 | E-226 (PMID 40266131) | T | 331 / 618 |
| DENV-2 | E-83 (PMID 42135747) | N | 283 / 618 |
| DENV-2 | E-362 (PMID 42135747) | D | 1 / 618 |
| DENV-4 | E-163 (5H2, PMID 42135747) | T | 4 / 386 |

**None of these mismatches is caused by the reference substitution.** The five
positions that differ between AF180818 and AF180817 are E-130, 203, 204, 225
and 477; the corpus-reported DENV-1 epitope positions are 52, 155, 161 and 171.
The overlap is empty. For DENV-2, PDK-53 and 16681 differ at one nucleotide in
E and at no amino acid, so the U87411-for-U87412 substitution cannot move any
epitope residue.

---

## Phase 5 — validation

### 1. Negative control

DENV-2 was expected to vary little between candidate references. It does.

Across the five DENV-2 records that are PDK-53 or its 16681 parent, mean
distance ranges over **0.00049** (0.73 nucleotides of 1485 columns). For the
three records actually cited as a TAK-003/Qdenga/PDK53 reference (U87412,
U87411, KU725664) the per-sequence between-reference spread has median and
maximum **0.00067 — exactly 1/1485, one nucleotide**.

The five records fall into exactly two distance classes: U87412 and KU725664
(both annotated PDK-53) are identical to each other, and U87411, KU725663 and
NC_001474 (all annotated 16681) are identical to each other.

Two independent internal consistency checks passed:
- DENV-1 maximum between-reference spread for AF180818 vs AF180817 is
  **0.00471 = 7/1485**, matching Phase 0's 7 nucleotide differences in E exactly.
- DENV-2 spread is 1/1485, matching the single E nucleotide difference between
  PDK-53 and 16681.

### 2. Reproducing a published number

Target — Sittikul et al. 2026 (PMID 42135747), which states its TAK-003 DENV-2
reference as U87412.1: *"The TAK-003 (Qdenga®) vaccine strain and DENV-2
wild-type strains had 100% nucleotide identity with the Thailand 2023 isolate
(PV628776.1) and 99.93% (1-bp difference) nucleotide identity with the ID0244
isolate (Thailand 2024) (PV663128.1)"*.

| isolate | paper's claim | found | identity | reproduced? |
|---|---|---|---|---|
| PV628776.1 | 100% | 0 differences / 1485 nt | 100.00% | **yes** |
| PV663128.1 | 99.93%, 1 bp | 1 difference / 1485 nt (position 359) | 99.93% | **yes** |

Reproduced exactly, to the nucleotide, using the paper's own reference and its
own isolates.

**The claim is reference-sensitive.** Repeating it against each DENV-2
candidate:

| reference | PV628776 diffs | PV663128 diffs |
|---|---|---|
| U87412 (PDK-53) | 0 | 1 |
| KU725664 (PDK53) | 0 | 1 |
| U87411 (16681) | 1 | 2 |
| KU725663 (16681) | 1 | 2 |
| NC_001474 (16681) | 1 | 2 |

Had this paper used U87411 — the record another corpus paper calls the "Qdenga
vaccine strain" — its headline "100% nucleotide identity" would have been
99.93%, and the 1-bp difference would have been 2 bp.

### 3. The decision rule

The rule was fixed in the brief before any distance was computed, and was not
adjusted afterwards:

> reference choice matters if the between-reference spread is comparable to or
> larger than the between-genotype IQR

| serotype | between-ref spread (TAK-003 candidates) | between-genotype IQR (real labels) | ratio | rule fires? |
|---|---|---|---|---|
| DENV-1 | 0.00337 | 0.00606 | 0.56 | **no** |
| DENV-2 | 0.00067 | 0.00404 | 0.17 | **no** |
| DENV-3 | — (one candidate only) | 0.00609 | n/a | not testable |
| DENV-4 | — (one candidate only) | 0.00404 | n/a | not testable |

**By the pre-fixed rule, reference choice among the TAK-003 candidate
accessions does not matter for DENV-1 or DENV-2**: the spread is 2× to 6×
smaller than the between-genotype benchmark. For DENV-1 the margin is about a
factor of two, not an order of magnitude. For DENV-3 and DENV-4 the rule is
not testable, because only one TAK-003 reference accession exists in the
literature for each.

This sits alongside the Phase 5.2 result, and the two are not in conflict. At
the scale of a distance *distribution* measured against genotype-scale
variation, swapping one TAK-003 candidate for another is a small effect. At the
scale of an exact published *count*, it changes the number — 0 becomes 1, 1
becomes 2, and a stated "100% identity" becomes 99.93%.

---

## Phase 6 — label-based genotype benchmark (replaces the cluster proxy)

Phase 4's benchmark used clusters derived from each serotype's own distance
matrix, because NCBI Virus genotype labels were unusable *within the Phase 3
country/date window*. Searching GenBank globally changes that: once labels
that merely restate the serotype are discarded, enough records carry a genuine
genotype designation in their own annotation to form reference panels.

Panels (cap 120 records per genotype, minimum 4 to form a panel):

| serotype | labelled records found | panel | genotypes | ambiguous assignments |
|---|---|---|---|---|
| DENV-1 | 1533 | 347 | 4 | 2 / 770 |
| DENV-2 | 1620 | 489 | 8 | 8 / 618 |
| DENV-3 | 294 | 232 | 3 | 0 / 288 |
| DENV-4 | 184 | 157 | 2 | 0 / 386 |

Each circulating sequence takes the genotype of its nearest panel member;
"ambiguous" means the margin to the nearest member of a *different* genotype
was under 0.005.

| serotype | cluster proxy IQR | real-label IQR | within-genotype median | agreement |
|---|---|---|---|---|
| DENV-1 | 0.05993 | **0.00606** | 0.01347 | proxy ~10x too high |
| DENV-2 | 0.00404 | **0.00404** | 0.01953 | identical |
| DENV-3 | 0.00609 | **0.00609** | 0.02772 | identical |
| DENV-4 | 0.00404 | **0.00404** | 0.02492 | identical |

The proxy was exactly right for three serotypes and wrong for DENV-1, where it
over-split into 13 clusters and inflated the IQR. The DENV-1 decision-rule
ratio therefore moves from 0.06 to **0.56**. The verdict does not change, but
the DENV-1 margin is roughly a factor of two rather than an order of
magnitude.

Two independent methods agreeing exactly on three of four serotypes is a
stronger sensitivity result than either alone.

Assigned genotype composition of the circulating set:

- DENV-1: I = 661, IV = 109
- DENV-2: Cosmopolitan = 298, Asian = 272, II = 46, Asian/American = 2
- DENV-3: I = 239, III = 47, II = 2
- DENV-4: I = 239, II = 147

---

## Null, uncertain, and contrary to the background

**Null results**

- No paper that uses a TAK-003 stand-in sequence acknowledges doing so. The
  one paper that raises the problem (Letizia 2022, Burkina Faso) responds by
  excluding TAK-003 rather than substituting.
- Huang et al. 2013 names no GenBank accession for any of the four components.
- prM is identical between AF180817 and AF180818: 0 nucleotide and 0
  amino-acid differences.
- No corpus-reported E epitope position is affected by either documented
  reference error. The AF180818/AF180817 differing positions do not intersect
  the reported DENV-1 epitope positions, and the PDK-53/16681 E difference is
  synonymous.
- The pre-fixed decision rule does not fire for DENV-1 or DENV-2.
- NCBI Virus genotype labels are effectively absent *within the Phase 3
  window*: `Genotype_s` carries the serotype digit, and a genotype is
  parseable from free-text `Note_s` for only 3% / 0% / 24% / 3% of
  DENV-1/2/3/4 records. Searching GenBank globally recovered enough labelled
  records to build panels (Phase 6), so this null applies to the sampled
  window, not to GenBank as a whole.

**Uncertain**

- **U87412's VV45R clone identity.** The record states `PDK-53`; no record
  anywhere states VV45R. Whether U87412 is the clone-derived VV45R the brief
  names cannot be settled from the deposits.
- **Huang 2013's DENV-4 strain number**: `1034` once, `1036` four times. Not
  resolved here.
- **DENV-2 genotype nomenclature is mixed.** Submitters label DENV-2 with both
  Roman numerals (II, III) and named clades (Cosmopolitan, Asian/American,
  American). These are two conventions for the same virus, so some DENV-2
  panel entries may be the same clade under two different labels, which would
  make a minority of "between-genotype" pairs actually within-genotype. That
  the DENV-2 IQR matches the independent cluster proxy exactly is reassuring
  but not conclusive.
- **Genotype assignment is nearest-panel-member, not phylogenetic.** It is a
  distance-based assignment against GenBank-declared labels, not a placement
  on a reference tree. 10 of 2062 assignments had a margin under 0.005.
- **AY656170**, cited as the TV003/Butantan DENV-3 reference, is not a viral
  genome: it is `Dengue virus type 3 vector p3(delta30), complete sequence`, a
  15,145 bp circular synthetic record with pBR322 and pGEM-3 backbone and the
  dengue insert split across two blocks. prM-E was not extractable from it and
  it is excluded. It is a TV003 reference, not a TAK-003 one.
- **Scopus was never searched** (no access), so the corpus is PubMed-only and
  may be incomplete.
- Velasco et al. 2024's own 127 study sequences are not listed in the
  retrievable full text, so that paper's reported counts (24/25/36/12 E
  positions with changes) could not be reproduced against its own sequence
  set. Sittikul 2026 was used for Phase 5.2 instead.
- 77 of 162 corpus rows are `UNCLEAR`. Two corpus papers compute a
  circulating-vs-TAK-003 comparison without naming the accession they used:
  PMID 40862147 states it computed *"amino acid-level differences through
  Hamming distance analysis"* against TAK-003, and PMID 37011104 puts its
  vaccine-strain accessions in a supplementary table not in the retrieved
  text. Those comparisons are not verifiable.

**Contrary to the background**

- **DENV-3 E is 493 aa, not 495.** The brief's validation gate specifies 495 aa
  for every extracted E. NC_001475's own annotation gives the DENV-3 envelope
  as 1479 nt / 493 aa; DENV-1, -2 and -4 are 1485 nt / 495 aa. The gate was
  applied per serotype against the anchor's own length. KU725665, KX239896,
  AF349753 and NC_001475 all give 493 aa.
- **E-364 Val is not construct-specific.** The brief lists D2/4 E-364 Ala→Val
  among substitutions "absent from any wild-type donor", but Val is the residue
  at E-364 in KX239897, AF326827 and NC_002640 (the DENV-4 RefSeq). Only
  U18429 (isolate 1036) carries Ala.
- **AF180818 is not the DENV-1 donor**, though the brief lists strain 16007 as
  that donor and two corpus papers use AF180818 for it. AF180818 is the PDK-13
  passage derivative; AF180817 is the 16007 record, and it is cited by no paper
  in the corpus.
- **NCBI's "complete genome" flag does not mean a complete genome** for this
  query, which forced the length-based operationalisation described in Phase 3.

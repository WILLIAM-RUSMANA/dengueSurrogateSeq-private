# TAK-003 DENV surrogate-sequence viability audit

Reproducible from `surrogates.gb` + `surrogates.fasta` by `audit.py`. No web lookups performed. Any field a GenBank record does not state is reported as `MISSING`, never inferred.

## 1. Per-record metadata (as annotated, verbatim)

| Accession | Length (bp) | /strain | /country | /collection_date | /note | First non-submission REFERENCE title |
|---|---|---|---|---|---|---|
| AF180818 | 10735 | 16007 (PDK-13) | MISSING | MISSING | derived from parental strain 16007 by passage in primary dog kidney cell culture | Chimeric dengue type 2 (vaccine strain PDK-53)/dengue type 1 virus as a potential candidate dengue type 1 virus vaccine |
| KU725663 | 10723 | 16681 | MISSING | MISSING | Mahidol strain | Molecular determinants of plaque size as an indicator of dengue virus attenuation |
| KU725665 | 10696 | 16562 | MISSING | MISSING | Mahidol strain | Molecular determinants of plaque size as an indicator of dengue virus attenuation |
| KX812530 | 10648 | Indonesia 1976 | Indonesia | 1976 | MISSING | High-dimensional CyTOF analysis of dengue virus-infected human DCs reveals distinct viral signatures |
| NC_001474 | 10723 | 16681 | Thailand | 1964 | MISSING | Construction of infectious cDNA clones for dengue 2 virus: strain 16681 and its attenuated vaccine derivative, strain PDK-53 |
| U18429 | 1637 | Indonesia 1976 / isolate 1036 | MISSING | MISSING | MISSING | Molecular evolution and phylogeny of dengue-4 viruses |
| U87411 | 10723 | 16681 | MISSING | MISSING | MISSING | Construction of infectious cDNA clones for dengue 2 virus: strain 16681 and its attenuated vaccine derivative, strain PDK-53 |
| U87412 | 10723 | PDK-53 | MISSING | MISSING | attenutated vaccine derivative of strain 16681 | Construction of infectious cDNA clones for dengue 2 virus: strain 16681 and its attenuated vaccine derivative, strain PDK-53 |

DEFINITION lines (verbatim):

- **AF180818**: Dengue virus type 1 strain 16007 (PDK-13) polyprotein precursor, mRNA, complete cds
- **KU725663**: Dengue virus type 2 strain 16681, complete genome
- **KU725665**: Dengue virus type 3 strain 16562, complete genome
- **KX812530**: Dengue virus strain Indonesia 1976 polyprotein gene, complete cds
- **NC_001474**: Dengue virus 2, complete genome
- **U18429**: Dengue virus type 4 Indonesia 1976 polyprotein gene, partial cds
- **U87411**: Dengue virus type 2 (strain 16681) polyprotein mRNA, complete cds
- **U87412**: Dengue virus type 2 polyprotein mRNA, complete cds

## 2. Claimed serotype/donor vs. actual annotated strain

| Accession | Claimed serotype | Expected donor | Actual /strain (+/isolate) | Verdict |
|---|---|---|---|---|
| AF180818 | DENV-1 | 16007 | 16007 (PDK-13) | **MATCH** |
| KU725663 | DENV-2 | PDK-53 | 16681 | **MISMATCH** |
| KU725665 | DENV-3 | 16562 | 16562 | **MATCH** |
| KX812530 | DENV-4 | 1036 | Indonesia 1976 | **UNVERIFIABLE** |
| NC_001474 | DENV-2 | PDK-53 | 16681 | **MISMATCH** |
| U18429 | DENV-4 | 1036 | Indonesia 1976 (isolate 1036) | **MATCH** |
| U87411 | DENV-2 | 16681 | 16681 | **MATCH** |
| U87412 | DENV-2 | PDK-53 | PDK-53 | **MATCH** |

Notes:
- U87411 is the deliberate 16681-parent control per the task brief, not a claimed vaccine-backbone surrogate; its row asks "does this record say 16681" (it does), not "does this record say PDK-53".
- KX812530 states strain `Indonesia 1976` and `serotype type 4` but no isolate number; the expected donor designation `1036` is not present anywhere in its annotation, so it is UNVERIFIABLE rather than MATCH/MISMATCH by the letter of what the record says.

## 3. prM / E coordinate derivation

Flavivirus polyprotein order is C–prM–E–NS1–NS2A–NS2B–NS3–NS4A–NS4B–NS5. Coordinates below are 1-based nucleotide positions, obtained as follows per record:

- **DENV-2 group** (U87412, KU725663, NC_001474, U87411): all four records are 10723 bp with an identical annotated CDS span 97-10272 (1-based), and genome-wide pairwise identity confirms they are positionally homologous (max divergence < 1%, see §4). Verified comparable: **True**. prM/E are therefore read directly at NC_001474's own native mat_peptide coordinates (prM (438, 936), E (936, 2421), 0-based half-open) for all four, with no alignment step needed.
- **DENV-4 E region**: U18429 natively annotates E at 0-based (152, 1637) within its own (partial) 1637 bp sequence. KX812530 has no mat_peptide breakdown. Local pairwise alignment of the two full nucleotide sequences gives one clean, gap-free block (KX812530 offset = 786), so U18429's E coordinates transfer to KX812530 as (938, 2423) (0-based).

**prM: ANNOTATION INSUFFICIENT for DENV-4.** U18429's own CDS and its `mat_peptide` for M are both explicitly flagged by GenBank as 5'-truncated (`<0` / `BeforePosition`) -- the record itself states it does not contain the C/prM or pr/M cleavage junction, only the tail of mature M through E. No other DENV-4 record in this dataset supplies that junction either. Per the task instruction, this is reported as insufficient rather than estimated from generic flavivirus domain lengths.

**prM/E: UNVERIFIABLE for DENV-3 (KU725665).** No record in this dataset -- for DENV-3 or transferable with confidence from it -- carries a native prM/E mat_peptide annotation, and KU725665 is the only DENV-3 candidate present (no second surrogate to cross-validate a transferred boundary against). Reported as insufficient rather than estimated from a cross-serotype generic layout.

| Record | Basis | prM (0-based) | E (0-based) |
|---|---|---|---|
| AF180818 | native mat_peptide annotation in the record itself | (436, 934) | (934, 2419) |
| U87412 | NC_001474's native mat_peptide coordinates, applied directly (verified same length + same CDS start/end + <1% genome-wide divergence) | (438, 936) | (936, 2421) |
| KU725663 | NC_001474's native mat_peptide coordinates, applied directly (verified same length + same CDS start/end + <1% genome-wide divergence) | (438, 936) | (936, 2421) |
| NC_001474 | NC_001474's native mat_peptide coordinates, applied directly (verified same length + same CDS start/end + <1% genome-wide divergence) | (438, 936) | (936, 2421) |
| U87411 | NC_001474's native mat_peptide coordinates, applied directly (verified same length + same CDS start/end + <1% genome-wide divergence) | (438, 936) | (936, 2421) |
| U18429 | native mat_peptide annotation (E only; see prM note below) | INSUFFICIENT | (152, 1637) |
| KX812530 | transferred from U18429 by gap-free local nucleotide alignment | INSUFFICIENT | (938, 2423) |

## 4. Within-serotype pairwise amino-acid Hamming distances

### DENV-2: U87412, KU725663, NC_001474, U87411

**prM:**

| Pair | aa diffs | Positions (1-based within region, ref→query) |
|---|---|---|
| U87412 vs KU725663 | 1 | 29:V→D |
| U87412 vs NC_001474 | 1 | 29:V→D |
| U87412 vs U87411 | 1 | 29:V→D |
| KU725663 vs NC_001474 | 0 | (none) |
| KU725663 vs U87411 | 0 | (none) |
| NC_001474 vs U87411 | 0 | (none) |

**E:**

| Pair | aa diffs | Positions (1-based within region, ref→query) |
|---|---|---|
| U87412 vs KU725663 | 0 | (none) |
| U87412 vs NC_001474 | 0 | (none) |
| U87412 vs U87411 | 0 | (none) |
| KU725663 vs NC_001474 | 0 | (none) |
| KU725663 vs U87411 | 0 | (none) |
| NC_001474 vs U87411 | 0 | (none) |

**prM+E:**

| Pair | aa diffs | Positions (1-based within region, ref→query) |
|---|---|---|
| U87412 vs KU725663 | 1 | 29:V→D |
| U87412 vs NC_001474 | 1 | 29:V→D |
| U87412 vs U87411 | 1 | 29:V→D |
| KU725663 vs NC_001474 | 0 | (none) |
| KU725663 vs U87411 | 0 | (none) |
| NC_001474 vs U87411 | 0 | (none) |

### DENV-4: KX812530, U18429 (E only -- prM ANNOTATION INSUFFICIENT, see §3)

| Pair | aa diffs (E, 495 aa) | Positions |
|---|---|---|
| KX812530 vs U18429 | 2 | 303:S→P, 429:F→L |

prM: not computed -- no DENV-4 record spans the C/prM-M cleavage junction (§3).

### DENV-1 (AF180818) and DENV-3 (KU725665): single candidate each

Only one claimed surrogate exists per serotype for DENV-1 and DENV-3, so no within-serotype pairwise comparison is possible (there is nothing to compare it against).

## 5. U87412 (PDK-53) vs KU725663 -- the Kinney 1997 9-nt / prM-29 claim

- U87412 vs KU725663 (genome-wide, direct positional, both 10723 bp): **10 nt differences**.
- U87412 vs U87411 (the actual Kinney 1997 paired clone -- the true PDK-53/16681 comparison the 9-nt claim refers to): **9 nt differences**.
- U87412 vs NC_001474 (RefSeq, also annotated strain 16681): **9 nt differences**.
- KU725663 vs U87411 (two independent "16681" deposits, 20 years apart): **1 nt difference(s)** -- pos 10403 (UTR): G→T.

Differences, U87412 vs U87411 (true Kinney pair), by region:

| nt pos (1-based) | U87411 (16681) | U87412 (PDK-53) | region |
|---|---|---|---|
| 57 | T | C | UTR |
| 524 | T | A | prM |
| 2055 | T | C | E |
| 2579 | A | G | NS1 |
| 4018 | T | C | NS2A |
| 5270 | T | A | NS3 |
| 5547 | C | T | NS3 |
| 6599 | C | G | NS4A |
| 8571 | T | C | NS5 |

prM residue 29 (1-based): U87411/16681 = **D**, U87412/PDK-53 = **V**.

**CONFIRMED** against the actual sequences: U87412 vs U87411 differ by exactly 9 nucleotides, one of which is the prM codon-29 Asp→Val change, matching Kinney 1997 exactly.

However, when the literature substitutes **KU725663** for the true comparator U87411 (as published vaccine-match papers do, citing it as "the" 16681/DENV-2 reference), the U87412-vs-KU725663 diff count is **10**, not 9 -- one extra nucleotide difference contributed by a UTR polymorphism unique to the KU725663 deposit (position 10403). This extra difference does not touch prM-29 or any other coding residue checked in §4 (E is identical across all four DENV-2 records), so the headline Kinney marker survives the KU725663 substitution intact -- but the substitution is still not nucleotide-identical to the sequence the claim was originally made against, and a paper relying on exact nucleotide identity (not just the prM-29 marker) would be measuring a slightly different sequence than Kinney 1997 used.

## 6. Decision

- Surrogates with /strain not matching the expected donor: KU725663, NC_001474.
- Maximum within-serotype E-protein aa distance observed: 2 aa (DENV-2 and DENV-4 both 0-2 aa; see §4).
- Donor strain with no public accession at all: False.

### Verdict: **VIABLE AT FULL SCOPE**

fired because /strain mismatch exists for KU725663, NC_001474: these records are annotated as strain 16681 (the unattenuated parent) despite being cited in the literature as TAK-003 DENV-2 (PDK-53) surrogates.

This verdict is driven entirely by the strain-identity criterion (§2), independent of the amino-acid distance results in §4–§5, which on their own would not have flagged a problem (E is identical or near-identical in every serotype where a comparison is possible). The viability issue is a strain-mislabeling in the surrogate pool, not a sequence-divergence issue.

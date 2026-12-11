# Corpus coverage under a harmonised search

## The query

Three concept blocks, the same for every source:

- organism: dengue
- vaccine: TAK-003, Qdenga, DENVax, CYD-TDV, Dengvaxia, TV003, Butantan-DV, vaccine strain, vaccine strains, vaccine virus
- comparison: identity, identities, divergence, mismatch, mismatches, genetic distance, amino acid substitution, amino acid substitutions, amino acid difference, amino acid differences, amino acid change, amino acid changes, sequence comparison, epitope, epitopes, homology

Date range 2020-2026. PubMed and Europe PMC take the blocks as Boolean. Crossref has no Boolean operator on bibliographic search, so it receives a weighted phrase bag; the three retrievals are therefore not strictly equivalent and the Crossref arm is the weakest. That is stated rather than smoothed over, because it inflates the apparent non-overlap.


## Yield

| source | reported total | retrieved | class A | class B | class C |
|---|---|---|---|---|---|
| PubMed | 256 | 256 | 3 | 67 | 186 |
| EuropePMC | 1474 | 791 | 4 | 408 | 379 |
| Crossref | 30831 (index matches, not a hit count) | 400 | 2 | 15 | 383 |
| **unified** | | **1288** | **4** | **416** | **868** |

Class A names a TAK-003 candidate accession in the abstract, class B passes the vaccine-and-comparison screen without one, class C fails the screen.

Of the screen-qualifying records, 401 are absent from the 39-PMID Stage-2 PubMed corpus.


## Source overlap

| pair | n(a) | n(b) | overlap | Jaccard | Chapman estimate | note |
|---|---|---|---|---|---|---|
| PubMed & EuropePMC | 256 | 791 | 116 | 0.1246 | 1738.7 |  |
| PubMed & Crossref | 256 | 400 | 34 | 0.0547 | 2943.5 |  |
| EuropePMC & Crossref | 791 | 400 | 27 | 0.0232 | 11341.6 |  |
| all three |  |  | 18 |  |  |  |

## Capture-recapture

| frame | observed | f1 | f2 | f3 | Chao lower bound | est. unseen | coverage (upper est.) |
|---|---|---|---|---|---|---|---|
| all retrieved records | 1288 | 1147 | 123 | 18 | 6636.0 | 5348.0 | 0.1941 |
| class A or B (screen-qualifying) | 420 | 351 | 59 | 10 | 1464.1 | 1044.1 | 0.2869 |
| class A (names a TAK-003 accession) | 4 | 0 | 3 | 1 | 4.0 | 0.0 | 1.0 |

Chao's estimator is a lower bound on richness under heterogeneous catchability, so the coverage figure is an upper estimate: the true coverage is at most this.


## What incomplete coverage can and cannot change

The findings split by what they depend on.

**Robust to the corpus gap.** Every provenance verdict is a property of a GenBank record, not of the literature: AF180818 is a PDK-13 passage derivative, U87411 is strain 16681, and the construction paper names no accession, whatever else was published. A new paper cannot change any of these. Nor can it change the distance, benchmark or construct-gap results, which use sequence data only.

**Sensitive to the corpus gap, in one direction.** The claim that NO paper declares its stand-in is a claim about all qualifying papers, so an unseen paper could falsify it. Only a class-A paper could: one that both qualifies and names a TAK-003 accession.
The harmonised search finds 4 class-A papers on a full-text screen, with a Chao lower bound of 4.0 and so about 0.0 unseen. The claim should therefore be read as holding over the papers examined, with that many plausible untested cases, not as a universal statement.

**Weakly sensitive.** The counts of accession rows and use-types scale with the corpus and are descriptive, not inferential; a larger corpus would move them without changing their direction.


### Class-A candidates for full-text review

| pmid | year | sources | journal | title |
|---|---|---|---|---|
| 40913469 | 2025 | Crossref+EuropePMC+PubMed | J Travel Med | Qdenga-induced dengue caused by minor DENV-2 subvariant(s) in the vaccine, wit |
| 39700304 | 2024 | EuropePMC+PubMed | PLoS Negl Trop Dis | Genetic diversity of dengue virus circulating in the Philippines (2014-2019) a |
| 40266131 | 2025 | EuropePMC+PubMed | Vaccines (Basel) | The Genetic Evolution of DENV2 in the French Territories of the Americas: A Re |
| 42135747 | 2026 | Crossref+EuropePMC | Virology journal | Dengue virus genetic diversity and lineage dynamics in Thailand: implications  |

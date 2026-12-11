# Silent Surrogates: Auditing Undeclared Reference-Sequence Substitution in TAK-003 Dengue Vaccine-Match Genomics

*Generated from `report/report.tex` by `report/build_pdf.py --md`; the .tex is authoritative. Citation numbers follow order of first appearance, as IEEEtran will number them.*

ABSTRACT

Studies that measure how far circulating dengue viruses have drifted from the TAK-003 (Qdenga) vaccine must compare against public GenBank records, because the manufacturer never deposited the construct sequences. We audited whether those records are the vaccine's documented donor viruses, and whether the choice changes results. We classified every accession in twelve vaccine-match papers by role, checked each reference against its own record, and measured envelope-gene distances from 2,168 Southeast Asian genomes to each candidate reference under a decision rule fixed in advance. Two references in use are not donors: one is a passage-attenuated derivative and one is the unattenuated parent. No paper declares a stand-in. Distance distributions are insensitive to the choice, yet a published identity figure reproduces exactly under its own reference and changes under another. Null and uncertain results are reported.

Index Terms— dengue, TAK-003, data provenance, reproducibility, GenBank, genetic distance

## Introduction

Dengue is endemic across the tropics and subtropics, and its burden is large [1]. TAK-003 (Qdenga) is a live-attenuated tetravalent vaccine whose efficacy and safety have been assessed in a phase 3 programme [2]. It is a chimera: the attenuated dengue-2 PDK-53 virus supplies the genetic backbone, and the pre-membrane (prM) and envelope (E) genes of serotypes 1, 3 and 4 are inserted into it [3], [4]. Because circulating viruses continue to diverge from those inserts, a steady stream of genomic papers asks how far locally circulating viruses have moved from the vaccine. Twelve such papers, published between 2020 and 2026, form the corpus audited here; three of them are examined individually in what follows [5], [6], [7], and the full list with per-accession classifications is in the accompanying repository.

Such a comparison needs the vaccine's own prM/E sequences, and these were never deposited. The manufacturing-seed characterisation names no GenBank accession for any component [4]. Authors therefore pick a public record and use it as the vaccine. The choice is a missing-dependency problem: an accession number carries no provenance semantics, so a substitution is invisible in the data format, and public sequence records are known to contain errors that propagate by citation [8]. FAIR principles ask that data be findable and reusable [9], and provenance models exist, but none records "this accession stands in for an unavailable artifact".

We call such a substitute, adopted without declaration, a silent surrogate, and ask six questions. (RQ1) Which accessions do published vaccine-match studies use for TAK-003, and in what role? (RQ2) Do they correspond to the documented donors? (RQ3) Does the choice change measured distances? (RQ4) Is that change large relative to natural between-genotype variation? (RQ5) Does the substitution touch antibody-epitope positions? (RQ6) Can a published count be reproduced from the paper's own inputs? We answer all six, including where the answer is no.

## Methodology

### Corpus and role classification

PubMed was searched through NCBI E-utilities [10] for 2020–2026; the second pre-specified query returns no records as written, so six supplementary queries were added and are stored verbatim in the code. This gave 39 unique PMIDs, of which 33 full texts were retrieved from the PubMed Central open-access subset. Scopus was not searched (no access). The inclusion rule was fixed before any distance was computed: a paper must state that it compared sequences it studied against at least one named dengue vaccine. Twelve papers qualified. Every accession-like string in their full texts was extracted with its verbatim sentence and assigned one use-type from a window around the accession (not the whole sentence): vaccine reference, phylogeny taxon, mapping reference, or unclear. The matched words are stored with each call.

### Provenance verification

For every accession classified as a TAK-003 reference, the GenBank record [11] was read for its own /strain, /isolate, /note and definition line, and compared with the donors documented in the construction literature: DENV-1 strain 16007, DENV-2 PDK-53, DENV-3 strain 16562 and DENV-4 strain 1036 [4]. A record is an attenuated derivative only if it names a passage series (PDK-n, PGMK-n, FRhL); a bare mention of passage is routine propagation. The construction paper was parsed from its PMC XML for accession strings and donor designations. Accessions used for other vaccines (CYD-TDV, TV003) were logged but not judged against TAK-003 donors. Each candidate and anchor record was also read together with the primary publication it cites; for the DENV-2 candidates U87411, U87412 and NC_001474 that publication is the cDNA-clone paper describing strain 16681 and its attenuated derivative PDK-53 [12], which is what allows the 16681 records to be distinguished from the PDK-53 records.

### Circulating-genome dataset

Genomes were retrieved from NCBI Virus [13] for DENV-1 to DENV-4 (taxa 11053, 11060, 11069, 11070), collected in Indonesia, Thailand, Vietnam, the Philippines or Malaysia in 2015–2024. "Complete" was applied as a length band of 10,000–11,000 bp rather than by NCBI's completeness flag, which is set on only 83, 51, 116 and 81 records for the four serotypes. Sequences came from Entrez efetch keyed on the metadata accession list. The result is 2,168 genomes: 793, 682, 290 and 403 for DENV-1 to DENV-4 (8.5, 7.3, 3.1 and 4.3 MB of FASTA). Reference records were RefSeq anchors [14] plus the candidate accessions of Table I and the CYD-TDV and TV003 records.

### Extraction, distances and software

The downloaded genomes carry no usable prM/E annotation, and five reference records have none either. One annotation-free method was therefore applied to every sequence: find the polyprotein open reading frame, align its first 850 residues to the serotype's RefSeq polyprotein (NC_001477, NC_001474, NC_001475, NC_002640), project the anchor's own prM and E boundaries through that alignment, and cut. Partial deposits take a six-frame route to the anchor's prM-E slice. The validation gate requires the E sequence to have the anchor's length, start with Met and contain no internal stop. Because the DENV-3 envelope is 493 aa (1,479 nt) in its RefSeq and not 495, the gate is applied per serotype. A stricter filter additionally drops sequences with more than 1% ambiguous bases in E.

Extracted prM-E and E regions (never whole genomes) were aligned per serotype with MAFFT v7.526 [15]. The metric is the normalised Hamming distance: the proportion of mismatching columns among columns where both sequences have a non-gap character. It was computed from every circulating sequence to every candidate reference. Analysis used Python with Biopython [16], NumPy [17], SciPy [18], pandas [19] and matplotlib [20]; code, pinned versions and a one-command runner are in the repository README. A small tool, refsens.py, applies the same distance computation and decision rule to user-supplied sequences and never selects a reference; it is checked against the committed distances by 7 automated tests.

### Decision rule and benchmark

Before any distance was computed, the following rule was fixed: reference choice matters if the between-reference spread is comparable to or larger than the between-genotype interquartile range (IQR). The spread is, per circulating sequence, the maximum minus the minimum of its distance over the TAK-003 candidate references, summarised by its median. A genotype is a recognised within-serotype lineage [21], but NCBI genotype labels proved unusable: the Genotype field holds the serotype digit, and a genotype is parseable from free text for only 3%, 0%, 24% and 3% of DENV-1 to DENV-4 records. As a proxy, average-linkage clusters were derived from each serotype's own distance matrix, cut at the antimode of its distance histogram, and the IQR of between-cluster pairwise distances was used. A label-based benchmark from GenBank-declared genotypes (a panel of 3736 reference sequences) was built as a replacement; the proxy is retained as a sensitivity analysis.

### Validation

Three checks were planned. (i) A negative control: DENV-2 candidates differ by little, so the spread should be near zero. (ii) Reproduction of a published number using that paper's own stated reference and isolates (Sec. III-E). (iii) Epitope overlay: E positions reported as epitopes in the corpus papers, each stored with the PMID that states it, were compared with the positions that differ between references; no position was taken from memory.

## Results

### Provenance of the references in use (RQ1, RQ2)

The corpus holds 162 accession rows over 108 distinct accessions: 53 vaccine-reference, 28 phylogeny-taxon, 4 mapping-reference and 77 unclear rows; seven accessions take more than one role. No paper using a TAK-003 stand-in acknowledges that it is one. One paper confronts the problem and declines to substitute: "We were unable to obtain genome sequences of the TAK-003 dengue vaccine", and compares only against the other two vaccines [7]. A review of the unclear rows (77 reviewed) moved 3 to the vaccine-reference class. Two corpus papers compute a TAK-003 comparison without naming the accession, so those comparisons are unverifiable.

Six accessions serve as TAK-003 references (Table I). AF180818, used for DENV-1 by two papers, is the PDK-13 passage derivative: its note reads "derived from parental strain 16007 by passage in primary dog kidney cell culture", matching the construction literature's derivative of 16007 [3]. The record of the actual donor, AF180817, is cited by no paper in the corpus. U87411, cited by another paper as the "Qdenga vaccine strain", states strain 16681, the unattenuated parent from which PDK-53 was derived [12]. The construction paper names zero accessions, never mentions PDK-13, and gives the DENV-4 strain as 1034 once and 1036 four times; this inconsistency is left unresolved.

> Provenance verdicts for TAK-003 reference accessions (source: provenance.csv). +Cited as a reference by no corpus paper. ++1,637 bp record covering mature M through E only.

| Accession | Serotype | Record's /strain | Documented donor | Verdict | Used by (PMID) |
|---|---|---|---|---|---|
| AF180818 | DENV-1 | 16007 (PDK-13) | 16007 | attenuated derivative | 39700304, 42135747 |
| AF180817 | DENV-1 | 16007 | 16007 | correct donor+ | none |
| U87412 | DENV-2 | PDK-53 | PDK-53 | correct donor | 39700304, 42135747 |
| KU725664 | DENV-2 | PDK53 | PDK-53 | correct donor | 40913469 |
| U87411 | DENV-2 | 16681 | PDK-53 | wrong strain | 40266131 |
| KU725663 | DENV-2 | 16681 | PDK-53 | wrong strain+ | none |
| KU725665 | DENV-3 | 16562 | 16562 | correct donor | 39700304, 42135747 |
| U18429 | DENV-4 | isolate 1036 | 1036 | correct donor++ | 39700304, 42135747 |

![fig_distance_distributions.png](figures/fig_distance_distributions.png)

> Distance from circulating sequences to each candidate reference (E region, normalised Hamming distance). Boxes show quartiles, whiskers the 1st–99th percentile, outliers are omitted (maxima reach 0.34–0.36 for DENV-1, -2 and -4). Blue: TAK-003 candidate as cited in the corpus. Source: data/distances/DENV*_E_to_references.csv.

### Isolating the DENV-1 substitution (RQ3)

AF180817 and AF180818 are both 10,735 bp, share the same coding span and carry identical mature-peptide coordinates, so positions are directly comparable without alignment. Both E sequences translate to 495 aa with no stop. prM is identical (0 nt, 0 aa). E differs at 7 nt and 5 aa: E-130 Val->Ala, E-203 Glu->Lys, E-204 Arg->Lys, E-225 Ser->Leu and E-477 Met->Val. The rest of the genome differs at 7 nt and 3 aa (NS3-182, NS3-510, NS4A-144), in the region the real construct takes from the DENV-2 backbone, so these do not belong to the vaccine's DENV-1-derived sequence (Fig. 2). The substitution has numerical consequences, but only in E.

![fig_phase0_breakdown.png](figures/fig_phase0_breakdown.png)

> Differences between the DENV-1 donor record AF180817 and the record used as TAK-003, AF180818, by region. Source: data/phase0_denv1_differences.csv.

### Distances to candidate references (RQ3)

Of 2,168 circulating genomes, 98.9% pass the pre-specified gate (DENV-1 99.6%, DENV-2 98.5%, DENV-3 99.3%, DENV-4 97.8%), but only 95.1% (2,062 sequences) also pass the ambiguity filter, which is below 98%. The shortfall is a property of the deposits: 105 of the 106 failures involve ambiguous bases, and extraction was already alignment-based and uniform, so no per-record patching was applied. Distances use the 2,062 sequences that pass the stricter filter (770, 618, 288 and 386).

Table II and Fig. 1 show the result. For DENV-1 the documented donor lies closer to circulating viruses than the record in use (mean 0.07884 versus 0.08217). For DENV-2, the two PDK-53 records are identical to each other, as are the three 16681 records, and the two classes differ by 0.00049 in mean distance. For DENV-3 and DENV-4 only one TAK-003 reference accession exists in the literature.

> Mean and median E-region distance from circulating sequences to TAK-003 candidate references (source: reference_summary.csv).

| Serotype | Reference | n | Mean | Median |
|---|---|---|---|---|
| DENV-1 | AF180818 (as used) | 770 | 0.08217 | 0.08148 |
| DENV-1 | AF180817 (donor) | 770 | 0.07884 | 0.07811 |
| DENV-2 | U87412 = KU725664 | 618 | 0.06029 | 0.06330 |
| DENV-2 | U87411 = KU725663 = NC_001474 | 618 | 0.05980 | 0.06263 |
| DENV-3 | KU725665 | 288 | 0.06566 | 0.06423 |
| DENV-4 | U18429 | 386 | 0.07434 | 0.07946 |

### The decision rule (RQ4)

The median between-reference spread is 0.00337 for DENV-1 (maximum 0.00471, i.e. 7/1485) and 0.00067 for DENV-2 (exactly one nucleotide, 1/1485). The proxy between-cluster IQR is 0.05993 for DENV-1 (13 clusters) and 0.00404 for DENV-2 (6 clusters). The ratios are 0.06 and 0.17; under the proxy benchmark the rule does not fire for either serotype (Fig. 3). For DENV-3 and DENV-4 it is not testable, since only one TAK-003 candidate exists (proxy IQR 0.00609 and 0.00404, 3 and 4 clusters). With the label-based benchmark the between-genotype IQR is 0.00606, 0.00337, 0.00609 and 0.00404 for DENV-1 to DENV-4, the ratios for DENV-1 and DENV-2 are 0.56 and 0.20, and the rule fires for DENV-1 but not for DENV-2; the proxy clusters agree with named genotypes as follows: adjusted Rand index 0.53, 0.97, 1.00 and 1.00 for DENV-1 to DENV-4, the DENV-1 disagreement arising because the 13 proxy clusters over-split genotype I.

That DENV-1 reversal is a property of the statistic, not evidence that reference choice became consequential, and we report it as such. Genotype divergence did not fall: the between-genotype median rose from 0.08620 to 0.09293. What fell is the dispersion, because the IQR of a between-group distance distribution scales with the number of groups. The circulating DENV-1 set contains only genotypes I and IV, so all 72,927 between-genotype pairs are one comparison (median 0.09293, SD 0.00559, 95% of pairs in [0.0781, 0.1003]), whereas the 13-cluster proxy mixed dozens of cluster-pair distances and so had a wide IQR by construction. Measured against the median instead of the IQR, the ratios are 0.0362 for DENV-1 (proxy 0.0391) and 0.0077 for DENV-2 (proxy 0.0077), and the rule does not fire for either serotype under any threshold above 0.04. Two further qualifications belong with the DENV-1 result: the comparability threshold of 0.5 is ours, introduced for tabulation and absent from the pre-registered rule, which said only "comparable to or larger than", and the DENV-1 ratio clears it by 0.056; and the DENV-2 named IQR moves between 0.00337 and 0.00404, shifting its ratio from 0.20 to 0.17, on the assignment status of two sequences out of 618. We therefore report the ratio rather than the binary outcome, and conclude that the choice among TAK-003 candidate accessions is small relative to genotype-scale variation under every operationalisation we tested except the group-count-sensitive IQR for DENV-1.

![fig_decision_rule.png](figures/fig_decision_rule.png)

> Decision-rule ratio per serotype under three benchmarks: the cluster proxy (blue), the label-based between-genotype IQR (orange), and the label-based between-genotype median (green). Only the orange DENV-1 bar approaches the threshold, and it does so because the IQR of a between-group distance distribution shrinks as the number of groups falls, here from 13 proxy clusters to 2 named genotypes; measured against divergence itself (green) the ratio is 0.036. The proxy median is omitted because it is indistinguishable from the green series (Sec. IV-D). The dotted line at 0.5 is the comparability threshold introduced for tabulation, not part of the pre-fixed rule. Sources: data/distances/benchmark_summary.csv, data/genotypes/decision_rule.csv.

### Reproducing a published count (RQ6)

Sittikul et al. state their TAK-003 DENV-2 reference as U87412.1 and report 100% nucleotide identity with isolate PV628776 and 99.93% (a 1-bp difference) with PV663128 [6]. Using that reference and those isolates, we find 0 of 1,485 nt different for PV628776 (100.00%) and 1 of 1,485 (position 359) for PV663128 (99.93%): both claims reproduce exactly. The claim is, however, reference-sensitive (Table III). Had U87411, which another corpus paper calls the vaccine strain, been used, "100% identity" would read 99.93% and the 1-bp difference would be 2 bp.

> Nucleotide differences (of 1,485) from DENV-2 candidate references to the two isolates of Sittikul et al. (source: data/phase5_validation.md).

| Reference (record's strain) | PV628776 | PV663128 |
|---|---|---|
| U87412 (PDK-53), KU725664 (PDK53) | 0 | 1 |
| U87411, KU725663, NC_001474 (16681) | 1 | 2 |

### Engineered substitutions and the epitope overlay (RQ5)

Four engineered substitutions in the DENV-3 and DENV-4 chimeras were listed in the project's background assumptions. Three hold: His at E-345 (D2/3), Met at E-447 (D2/4) and Arg at capsid-100 (D2/4) are the wild-type residues in every available reference, none carrying the engineered Leu, Leu or Ser. One does not: the background lists E-364 Ala->Val for D2/4 as absent from any wild-type donor, but Val occurs at E-364 in three DENV-4 references, including the RefSeq, and only U18429 (isolate 1036) carries Ala.

Ten E positions reported as epitopes by the corpus papers (DENV-1: 52, 155, 161, 171; DENV-2: 71, 83, 149, 226, 362; DENV-4: 163) were compared with circulating sequences; mismatch ranges from 1 of 618 to 658 of 770 sequences. None of these mismatches is caused by the reference substitution: the five DENV-1 positions that differ between AF180818 and AF180817 (130, 203, 204, 225, 477) do not intersect the reported DENV-1 epitope positions, and PDK-53 and 16681 differ at one E nucleotide and no E amino acid. The overlap is empty; against a broader IEDB-derived set [22] of all 495 positions the outcome is non-empty but uninformative: IEDB epitopes cover every E position (median 21 per position), and the five substituted positions rank between the 3rd and 28th percentile of epitope density, so they are if anything epitope-poor.

## Discussion

Two regimes. The audit separates two kinds of result. At the scale of a distance distribution, swapping one TAK-003 candidate for another is a small effect: 6 to 17 times smaller than the proxy benchmark, and 1.8 to 5 times smaller than the label-based IQR (ratios 0.56 and 0.20), with the DENV-1 ratio an IQR artifact as shown in Sec. III-D. At the scale of an exact published count, it changes the number. These are not in conflict, and reporting only the first would hide the second.

Contrary to the background. Four findings contradict the starting assumptions: the DENV-3 envelope is 493 aa, not 495; E-364 Val is not construct-specific; AF180818 is a PDK-13 passage derivative, not the donor; and NCBI's "complete genome" flag does not mean a complete genome.

Null results. No paper acknowledges a stand-in; the construction paper names no accession; prM is identical between the two DENV-1 records; no reported epitope position is affected; the pre-fixed rule does not fire under the proxy benchmark and fires for DENV-1 only under the group-count-sensitive label-based IQR (Sec. III-D); and NCBI genotype labels are effectively absent. These are findings, not omissions. If all CYD-TDV, TV003 and RefSeq records are included rather than only TAK-003 candidates, the median spread exceeds the proxy IQR for DENV-3 (0.01826 versus 0.00609) and DENV-4 (0.00673 versus 0.00404); these are different vaccines, not TAK-003 candidates, so the pre-fixed rule is not tested there.

Limitations. (1) The proxy benchmark rests, for DENV-1, on 13 clusters that over-split genotype I; the label-based benchmark replaces it, but the circulating DENV-1 set holds only genotypes I and IV, so its IQR is itself fragile. (2) The PDK-53 record U87412 may or may not be the clone-derived VV45R variant: no record states VV45R, so this cannot be settled from the deposits. (3) The construction paper gives the DENV-4 strain as 1034 once and 1036 four times. (4) Scopus could not be searched (no institutional access; the API returned an authentication error and the web interface blocked automated requests), so the corpus is PubMed-only. It is demonstrably incomplete rather than merely possibly so: substitute searches of Europe PMC and Crossref, run as a stand-in and not an equivalent, surfaced two further papers meeting the inclusion rule [23], [24]; neither supplies a TAK-003 accession, so the provenance results are unaffected. Six of the 39 papers had no retrievable full text. (5) AY656170, cited as a TV003 DENV-3 reference, is not a viral genome but a 15,145 bp synthetic vector record and was excluded; it concerns TV003, not TAK-003. (6) Velasco et al.'s own 127 study sequences are not listed in the retrievable text, so their reported counts could not be reproduced and Sittikul et al. was used instead. (7) 77 of 162 rows were unclear, and two papers compute a TAK-003 comparison without naming the accession. (8) The primary epitope list is corpus-derived and therefore indicative, not comprehensive; the IEDB export used to test it cannot substitute, because its coverage of every E position makes the overlap test uninformative (Sec. IV). (9) Distances are over E (and prM-E); the epitope overlay is E-only. (10) The reference donors are inferred from the construction literature, not from the real construct.

Passage artifact in the DENV-1 reference. At four of the five E positions where AF180818 and AF180817 differ, the record used as the TAK-003 DENV-1 reference carries a residue that is essentially absent from circulating virus, while the uncited donor carries the circulating consensus. Of 770 circulating sequences, 0 carry AF180818's residue at E-130 (Ala; 769 carry the donor's Val), 0 at E-225 (Leu; 683 carry Ser), 1 at E-477 (Val; 769 carry Met) and 15 at E-203 (Lys; 723 carry Glu). E-204 runs the other way: 768 carry Lys and 2 carry Arg. AF180818 is the PDK-13 dog-kidney passage derivative, so the parsimonious reading is cell-culture adaptation; sequencing differences between two deposits from the same submission are a less likely alternative. A study using AF180818 therefore inherits about four amino-acid mismatches against essentially every circulating sequence that reflect passage, not vaccine-versus-circulating divergence. This is consistent with the mean-distance gap in Table II (0.08217 versus 0.07884, about 4.9 nt over 1,485 columns). Source: data/denv1_passage_artifact.csv. We draw no conclusion about any study's effectiveness findings.

Why the broader epitope test is uninformative. IEDB covers all 495 DENV-1 E positions, with a median of 21 epitopes per position, so "falls inside an IEDB epitope" is true of every residue. The five substitution positions sit at the 8th, 21st, 28th, 21st and 3rd percentile of epitope density, below the median. The corpus-derived empty overlap therefore stands as stated, and the IEDB set is not used to extend it.

Claims not made. We do not claim that these studies' vaccine-effectiveness conclusions are wrong, nor that the substitution compromises epitope-level mismatch estimates; the overlap is empty. We claim that the references used do not match the documented donors, that this is undeclared in every paper that uses one, and that specific published counts change under an equally-cited alternative.

## Conclusion and Future Work

Published TAK-003 vaccine-match studies compare against GenBank records that are not the vaccine's documented donors, and none says so. The choice barely moves distance distributions at genotype scale, but it moves exact counts. We conclude that a stand-in should be declared, with its accession and its provenance verdict, and that exact identity counts should state the reference. Future work: (i) widen the circulating-genome set beyond Southeast Asia, so that the between-genotype benchmark rests on more than the two DENV-1 genotypes available here and its IQR stops being fragile, and settle on a benchmark statistic that does not scale with the number of groups; (ii) obtain the manufacturer's patent sequence listings to compare against the real construct rather than inferred donors, which would also verify the engineered-substitution list; (iii) close the corpus gap with Scopus and Web of Science exports and the unretrievable full texts; (iv) test the passage-artifact result directly against a passage series, which would distinguish cell-culture adaptation from deposit-level sequencing differences; and (v) generalise the role-classification and provenance-verification method into a provenance-linting tool for other vaccine-match literatures where the construct is proprietary. Code, data and pinned dependencies are provided in the accompanying repository.

IEEEtran

## References

[1] S. Bhatt, P. W. Gething, O. J. Brady, J. P. Messina, A. W. Farlow, C. L. Moyes, et al., "The global distribution and burden of dengue," Nature, vol. 496, no. 7446, pp. 504-507, 2013, doi: 10.1038/nature12060.  
[2] V. Tricou, D. Yu, H. Reynales, S. Biswal, X. Saez-Llorens, C. Sirivichayakul, et al., "Long-term efficacy and safety of a tetravalent dengue vaccine (TAK-003): 4.5-year results from a phase 3, randomised, double-blind, placebo-controlled trial," Lancet Glob Health, vol. 12, no. 2, pp. e257-e270, 2024, doi: 10.1016/S2214-109X(23)00522-3.  
[3] C. Y. Huang, S. Butrapet, D. J. Pierro, G. J. Chang, A. R. Hunt, N. Bhamarapravati, et al., "Chimeric dengue type 2 (vaccine strain PDK-53)/dengue type 1 virus as a potential candidate dengue type 1 virus vaccine," J Virol, vol. 74, no. 7, pp. 3020-8, 2000, doi: 10.1128/jvi.74.7.3020-3028.2000.  
[4] C. Y. Huang, R. M. Kinney, J. A. Livengood, B. Bolling, J. J. Arguello, B. E. Luy, et al., "Genetic and phenotypic characterization of manufacturing seeds for a tetravalent dengue vaccine (DENVax)," PLoS Negl Trop Dis, vol. 7, no. 5, pp. e2243, 2013, doi: 10.1371/journal.pntd.0002243.  
[5] J. M. Velasco, C. Klungthong, P. Chinnawirotpisan, P. C. Diones, M. T. Valderama, S. Leonardia, et al., "Genetic diversity of dengue virus circulating in the Philippines (2014-2019) and comparison with dengue vaccine strains," PLoS Negl Trop Dis, vol. 18, no. 12, pp. e0012697, 2024, doi: 10.1371/journal.pntd.0012697.  
[6] P. Sittikul, I. Wirasit, J. Rattanamahaphoom, P. Sriburin, W. Nuprasert, K. Taoma, et al., "Dengue virus genetic diversity and lineage dynamics in Thailand: implications for surveillance and vaccine implementation," Virol J, vol. 23, no. 1, pp. 199, 2026, doi: 10.1186/s12985-026-03194-2.  
[7] A. G. Letizia, C. B. Pratt, M. R. Wiley, A. T. Fox, M. Mosore, B. Agbodzi, et al., "Retrospective Genomic Characterization of a 2017 Dengue Virus Outbreak, Burkina Faso," Emerg Infect Dis, vol. 28, no. 6, pp. 1198-1210, 2022, doi: 10.3201/eid2806.212491.  
[8] M. I. Bidartondo, "Preserving Accuracy in GenBank," Science, vol. 319, no. 5870, pp. 1616-1616, 2008, doi: 10.1126/science.319.5870.1616a.  
[9] M. D. Wilkinson, M. Dumontier, I. J. Aalbersberg, G. Appleton, M. Axton, A. Baak, et al., "The FAIR Guiding Principles for scientific data management and stewardship," Scientific Data, vol. 3, no. 1, pp. 160018, 2016, doi: 10.1038/sdata.2016.18.  
[10] National Center for Biotechnology Information, "Entrez Programming Utilities Help," NCBI Bookshelf, Bethesda (MD), https://www.ncbi.nlm.nih.gov/books/NBK25501/.  
[11] E. W. Sayers, M. Cavanaugh, K. Clark, K. D. Pruitt, S. T. Sherry, L. Yankie, et al., "GenBank 2023 update," Nucleic Acids Research, vol. 51, no. D1, pp. D141-D144, 2023, doi: 10.1093/nar/gkac1012.  
[12] R. M. Kinney, S. Butrapet, G. J. Chang, K. R. Tsuchiya, J. T. Roehrig, N. Bhamarapravati, et al., "Construction of infectious cDNA clones for dengue 2 virus: strain 16681 and its attenuated vaccine derivative, strain PDK-53," Virology, vol. 230, no. 2, pp. 300-8, 1997, doi: 10.1006/viro.1997.8500.  
[13] E. L. Hatcher, S. A. Zhdanov, Y. Bao, O. Blinkova, E. P. Nawrocki, Y. Ostapchuck, et al., "Virus Variation Resource -- improved response to emergent viral outbreaks," Nucleic Acids Research, vol. 45, no. D1, pp. D482-D490, 2017, doi: 10.1093/nar/gkw1065.  
[14] N. A. O'Leary, M. W. Wright, J. R. Brister, S. Ciufo, D. Haddad, R. McVeigh, et al., "Reference sequence (RefSeq) database at NCBI: current status, taxonomic expansion, and functional annotation," Nucleic Acids Research, vol. 44, no. D1, pp. D733-D745, 2016, doi: 10.1093/nar/gkv1189.  
[15] K. Katoh and D. M. Standley, "MAFFT Multiple Sequence Alignment Software Version 7: Improvements in Performance and Usability," Molecular Biology and Evolution, vol. 30, no. 4, pp. 772-780, 2013, doi: 10.1093/molbev/mst010.  
[16] P. J. A. Cock, T. Antao, J. T. Chang, B. A. Chapman, C. J. Cox, A. Dalke, et al., "Biopython: freely available Python tools for computational molecular biology and bioinformatics," Bioinformatics, vol. 25, no. 11, pp. 1422-1423, 2009, doi: 10.1093/bioinformatics/btp163.  
[17] C. R. Harris, K. J. Millman, S. J. van der Walt, R. Gommers, P. Virtanen, D. Cournapeau, et al., "Array programming with NumPy," Nature, vol. 585, no. 7825, pp. 357-362, 2020, doi: 10.1038/s41586-020-2649-2.  
[18] P. Virtanen, R. Gommers, T. E. Oliphant, M. Haberland, T. Reddy, D. Cournapeau, et al., "SciPy 1.0: fundamental algorithms for scientific computing in Python," Nature Methods, vol. 17, no. 3, pp. 261-272, 2020, doi: 10.1038/s41592-019-0686-2.  
[19] W. McKinney, "Data Structures for Statistical Computing in Python," in Proceedings of the Python in Science Conference, pp. 56-61, 2010, doi: 10.25080/majora-92bf1922-00a.  
[20] J. D. Hunter, "Matplotlib: A 2D Graphics Environment," Computing in Science & Engineering, vol. 9, no. 3, pp. 90-95, 2007, doi: 10.1109/mcse.2007.55.  
[21] S. C. Weaver and N. Vasilakis, "Molecular evolution of dengue viruses: Contributions of phylogenetics to understanding the history and epidemiology of the preeminent arboviral disease," Infection, Genetics and Evolution, vol. 9, no. 4, pp. 523-540, 2009, doi: 10.1016/j.meegid.2009.02.003.  
[22] R. Vita, S. Mahajan, J. A. Overton, S. K. Dhanda, S. Martini, J. R. Cantrell, et al., "The Immune Epitope Database (IEDB): 2018 update," Nucleic Acids Research, vol. 47, no. D1, pp. D339-D343, 2019, doi: 10.1093/nar/gky1006.  
[23] Y. M. Chawla, P. Bajpai, K. Saini, E. S. Reddy, A. K. Patel, K. Murali-Krishna, et al., "Regional Variation of the CD4 and CD8 T Cell Epitopes Conserved in Circulating Dengue Viruses and Shared with Potential Vaccine Candidates," Viruses, vol. 16, no. 5, pp. 730, 2024, doi: 10.3390/v16050730.  
[24] L. Qi, Y. Sun, M. Juraska, Z. Moodie, C. A. Magaret, F. Heng, et al., "Neutralizing antibody correlates of sequence specific dengue disease in a tetravalent dengue vaccine efficacy trial in Asia," Vaccine, vol. 40, no. 41, pp. 5912-5923, 2022, doi: 10.1016/j.vaccine.2022.08.055.  

# Silent Surrogates: Auditing Undeclared Reference-Sequence Substitution in TAK-003 Dengue Vaccine-Match Genomics

*Generated from `report/report_2.tex` by `report/build_pdf.py --md`; the .tex is authoritative. Citation numbers follow order of first appearance, as IEEEtran will number them.*

ABSTRACT

Studies measuring how far circulating dengue viruses have drifted from the TAK-003 vaccine must compare against public GenBank records, because the manufacturer never deposited the construct. We audited which records are used, whether they are the documented donors, and whether the choice changes results. A harmonised three-database search returned 1,288 records, screened on full text; four name a TAK-003 accession, and a capture-recapture estimate indicates that set is saturated. Two references in use are not donors: one is a passage derivative, one the unattenuated parent. None of the papers declares a stand-in. The construction literature documents prM and E differences between the vaccine seeds and every donor, so no deposit is the vaccine. Reference choice is negligible against genotype-scale divergence but a quarter of within-genotype divergence, and it changes a published identity figure.

Index Terms— dengue, TAK-003, data provenance, reproducibility, GenBank, genetic distance

## Introduction

Dengue is endemic across the tropics and subtropics, and its burden is large [1]. TAK-003 (Qdenga) is a live-attenuated tetravalent vaccine whose efficacy and safety have been assessed in a phase 3 programme [2]. It is a chimera: the attenuated dengue-2 PDK-53 virus supplies the genetic backbone, and the pre-membrane (prM) and envelope (E) genes of serotypes 1, 3 and 4 are inserted into it [3], [4]. Because circulating viruses continue to diverge from those inserts, a steady stream of genomic papers asks how far locally circulating viruses have moved from the vaccine. Twelve such papers, published between 2020 and 2026, form the corpus audited here; three of them are examined individually in what follows [5], [6], [7].

Such a comparison needs the vaccine's own prM/E sequences, and these were never deposited. The manufacturing-seed characterisation names no GenBank accession for any component [4]. Authors therefore pick a public record and use it as the vaccine. The choice is a missing-dependency problem: an accession number carries no provenance semantics, so a substitution is invisible in the data format, and public sequence records are known to contain errors that propagate by citation [8]. FAIR principles ask that data be findable and reusable [9], and provenance models exist, but none records "this accession stands in for an unavailable artifact".

We call such a substitute, adopted without declaration, a silent surrogate, and ask six questions. (RQ1) Which accessions do published vaccine-match studies use for TAK-003, and in what role? (RQ2) Do they correspond to the documented donors? (RQ3) Does the choice change measured distances? (RQ4) Is that change large relative to natural variation? (RQ5) Does the substitution touch antibody-epitope positions? (RQ6) Can a published count be reproduced from the paper's own inputs? We answer all six, including where the answer is no.

This version differs from our earlier report in four ways, each changing a conclusion rather than its wording. The RQ4 statistic is replaced: the earlier denominator varied by a factor of up to 96 with an analyst's choice of group count and nothing else, and gives way to a ladder of group-count-invariant benchmarks with bootstrap intervals and an equivalence test. The provenance claim is sharpened, because the construct, the donor strains and the deposited stand-ins are three distinct objects and the construction literature documents prM/E differences between the first two. The search is harmonised across three databases, screened on full text, and its incompleteness estimated rather than conceded. Finally, the passage explanation for the DENV-1 substitutions is tested against independent deposits instead of merely preferred.

## Methodology

### Corpus, harmonised search and coverage

The audited corpus is the twelve papers meeting a rule fixed before any distance was computed: a paper must state that it compared sequences it studied against at least one named dengue vaccine. Every accession-like string in their full texts was extracted with its verbatim sentence and assigned one use-type from a window around the accession–-vaccine reference, phylogeny taxon, mapping reference, or unclear–-with the matched words stored for each call.

That corpus came from a PubMed-only search of unknown coverage. We therefore re-ran the search as three concept blocks–-organism, vaccine name, sequence-comparison term–-against PubMed [10], Europe PMC [25] and Crossref [26], reported as PRISMA asks [27]. Two tuning errors are recorded because each cost two orders of magnitude in yield: quoting a single word in PubMed forces exact-field matching and suppresses MeSH expansion, and a block of long quoted phrases matches only papers using that exact wording. The corrected blocks returned 256, 791 and 400 records, 1,288 after merging on PMID or normalised DOI. Crossref has no Boolean bibliographic operator, so its arm is a relevance-ranked phrase bag and the weakest of the three, which inflates apparent non-overlap.

Every record with a PMCID was screened on full text, not abstract: 855 full texts were retrieved, and a record was called class A only when a TAK-003 candidate accession appeared within 300 characters of a vaccine term, class B when it passed the vaccine-and-comparison screen without one, and class C otherwise. Treating each database as a capture occasion, coverage was estimated with Chao's lower bound on richness [28], which is valid under the heterogeneous catchability that indexing practice guarantees and bounds richness from below, so the resulting coverage figure is an upper estimate.

### Provenance verification and the three-tier model

For every accession classified as a TAK-003 reference, the GenBank record [11] was read for its own /strain, /isolate, /note and definition line and compared with the donors documented in the construction literature: DENV-1 strain 16007, DENV-2 PDK-53, DENV-3 strain 16562 and DENV-4 strain 1036 [4]. A record is an attenuated derivative only if it names a passage series (PDK-n, PGMK-n, FRhL); a bare mention of passage is routine propagation. Each candidate was also read with the primary publication it cites; for the DENV-2 candidates that publication is the cDNA-clone paper describing strain 16681 and its attenuated derivative PDK-53 [12], which is what allows the two classes to be distinguished.

These verdicts concern one link in a chain of three, and this version states the chain explicitly (Fig. 1). Tier 0 is the construct in the vial, the master virus seed, which was never deposited. Tier 1 is the set of documented donor strains, named in the construction literature, which gives no accession for any of them. Tier 2 is the deposited records authors substitute, linked to Tier 1 only by a free-text designation. Crucially, Tier 0 is documented to differ from Tier 1 inside prM/E: Table 3 of the manufacturing characterisation lists prM-K52E for the DENVax-2 seed and E-T223S for DENVax-3 [4]. We therefore checked, in the deposited sequences themselves, whether any candidate record carries the construct residue or the donor residue at each documented position, together with the chimera-design substitutions.

### Circulating-genome dataset

Genomes were retrieved from NCBI Virus [13] for DENV-1 to DENV-4, collected in Indonesia, Thailand, Vietnam, the Philippines or Malaysia in 2015–2024. "Complete" was applied as a length band of 10,000–11,000 bp rather than by NCBI's completeness flag, which is set on only 83, 51, 116 and 81 records for the four serotypes. The result is 2,168 genomes: 793, 682, 290 and 403 for DENV-1 to DENV-4. References were RefSeq anchors [14] plus the candidate accessions of Table I and the CYD-TDV and TV003 records.

### Extraction, distances and software

The downloaded genomes carry no usable prM/E annotation, and five reference records have none either. One annotation-free method was applied to every sequence: find the polyprotein open reading frame, align its first 850 residues to the serotype's RefSeq polyprotein, project the anchor's own prM and E boundaries through that alignment, and cut. The validation gate requires the E sequence to have the anchor's length, start with Met and contain no internal stop; because the DENV-3 envelope is 493 aa in its RefSeq and not 495, the gate is applied per serotype. A stricter filter additionally drops sequences with more than 1% ambiguous bases in E. Extracted prM-E and E regions (never whole genomes) were aligned per serotype with MAFFT v7.526 [15]. The metric is the normalised Hamming distance: the proportion of mismatching columns among columns where both sequences have a non-gap character. Analysis used Python with Biopython [16], NumPy [17], SciPy [18], pandas [19] and matplotlib [20].

### The corrected benchmark and decision rule

RQ4 asks whether reference choice is large relative to natural variation. Our earlier operationalisation divided the between-reference spread by the interquartile range of a between-group pairwise-distance distribution, where groups came from cutting the circulating set's own dendrogram. That denominator is not a property of the viruses. Cutting the same DENV-1 dendrogram at k=2…30 groups moves the resulting ratio over 0.054–0.999, a factor of 18.6, and the DENV-2 ratio by a factor of 96.2, with no change whatever in the sequences (Fig. 3). Replacing the IQR by a median does not fix it, because average linkage at small k splits off the single most divergent sequence rather than the genotypes.

The fix is to stop deriving groups from the data being measured. We report a ladder of five benchmarks, none of which can depend on a group count: B_geno, the median distance between two circulating viruses of different named genotypes, which is the rung matching RQ4 as pre-registered and is the primary; B_within, the median within a named genotype, the scale at which surveillance papers actually compare isolates; B_all, the median over all circulating pairs; B_hap, the same after collapsing identical E sequences to unique haplotypes, which removes outbreak-sampling redundancy; and B_sd, the standard deviation of the distances reference choice perturbs.

Three further changes follow. Every effect, benchmark and ratio carries a 95% percentile bootstrap interval over circulating sequences [29], 2,000 resamples at a fixed seed, so no single point estimate can flip a binary verdict. Significance is separated from magnitude: two references differ at fixed positions, so almost every sequence moves the same way and a paired test is guaranteed to reject. The primary inference is therefore an equivalence test [30], its margin fixed before the numbers were read at 0.10× the benchmark on each rung. A two-way decomposition over sequences and references reports the share of variance due to reference choice.

### Validation

Four checks were planned. (i) A negative control: DENV-2 candidates differ by little, so the spread should be near zero. (ii) Reproduction of a published number using that paper's own stated reference and isolates. (iii) An epitope overlay: E positions reported as epitopes in the corpus papers, each stored with the PMID stating it, compared with the positions that differ between references. (iv) New in this version, a strain-identity gate on every control record: a deposit qualifies as an independent deposit of a donor strain only if its E differs from the donor record by no more than 2% of residues. This is the paper's own thesis applied to its own controls, and it is not decorative: one candidate control failed it.

## Results

### Provenance of the references in use (RQ1, RQ2)

The corpus holds 162 accession rows over 108 distinct accessions: 53 vaccine-reference, 28 phylogeny-taxon, 4 mapping-reference and 77 unclear rows; seven accessions take more than one role. A review of all 77 unclear rows moved 3 to the vaccine-reference class. No paper using a TAK-003 stand-in acknowledges that it is one. One paper confronts the problem and declines to substitute: "We were unable to obtain genome sequences of the TAK-003 dengue vaccine", and compares only against the other two vaccines [7]. Two corpus papers compute a TAK-003 comparison without naming the accession, so those comparisons are unverifiable.

Six accessions serve as TAK-003 references (Table I). AF180818, used for DENV-1 by two papers, is the PDK-13 passage derivative: its note reads "derived from parental strain 16007 by passage in primary dog kidney cell culture", matching the construction literature's derivative of 16007 [3]. The record of the donor itself, AF180817, is cited by no paper in the corpus. U87411, cited by another paper as the "Qdenga vaccine strain", states strain 16681, the unattenuated parent from which PDK-53 was derived [12]. The construction paper names zero accessions, never mentions PDK-13, and gives the DENV-4 strain as 1034 once and 1036 four times; this inconsistency is left unresolved.

> Provenance verdicts for TAK-003 reference accessions (source: provenance.csv). +Cited as a reference by no corpus paper. ++1,637 bp record covering mature M through E only. Every verdict concerns the Tier-1/Tier-2 link only (Sec. II-B).

| Accession | Serotype | Record's /strain | Documented donor | Verdict | Used by (PMID) |
|---|---|---|---|---|---|
| AF180818 | DENV-1 | 16007 (PDK-13) | 16007 | attenuated derivative | 39700304, 42135747 |
| AF180817 | DENV-1 | 16007 | 16007 | matches donor+ | none |
| U87412 | DENV-2 | PDK-53 | PDK-53 | matches donor | 39700304, 42135747 |
| KU725664 | DENV-2 | PDK53 | PDK-53 | matches donor | 40913469 |
| U87411 | DENV-2 | 16681 | PDK-53 | parent, not donor | 40266131 |
| KU725663 | DENV-2 | 16681 | PDK-53 | parent, not donor+ | none |
| KU725665 | DENV-3 | 16562 | 16562 | matches donor | 39700304, 42135747 |
| U18429 | DENV-4 | isolate 1036 | 1036 | matches donor++ | 39700304, 42135747 |

![fig_provenance_tiers.png](figures/fig_provenance_tiers.png)

> The construct, the documented donors and the deposited stand-ins are three distinct objects. The construction literature documents prM/E differences between the first two, and every deposit was checked at each such position. Source: data/construct_gap.csv.

### No deposit is the vaccine (RQ2, continued)

The strongest verdict the deposits support is "matches the documented donor", and that is a statement about a strain designation. The construction literature itself puts a floor under the remaining gap. Table II lists every prM/E difference between the manufacturing seeds and their donors that a publication states, together with what each candidate record actually carries. At all eight record-position pairs the deposit carries the donor residue and none carries the construct residue. So the DENV-2 component of the vaccine differs from every DENV-2 candidate at prM-52, and the DENV-3 component differs from the only DENV-3 candidate at E-223 and at the engineered E-345. No distance reported in this work, or in any corpus paper, is a distance to TAK-003. This is a documented lower bound, not the size of the gap: the construct may differ at positions no publication states, and nothing available can exclude that.

> Documented construct-versus-donor differences in prM/E, checked in the deposits (source: data/construct_gap.csv). MVS rows are manufacturing-seed substitutions listed in [4]; design rows are chimera engineering.

| Serotype | Position | Kind | Donor -> construct | Deposits carry |
|---|---|---|---|---|
| DENV-2 | prM-52 | MVS | K -> E | K (5 of 5) |
| DENV-3 | E-223 | MVS | T -> S | T (1 of 1) |
| DENV-3 | E-345 | design | H -> L | H (1 of 1) |
| DENV-4 | E-447 | design | M -> L | M (1 of 1) |

### Isolating the DENV-1 substitution (RQ3)

AF180817 and AF180818 are both 10,735 bp with identical mature-peptide coordinates, so positions are comparable without alignment. prM is identical; E differs at 7 nt and 5 aa (E-130 Val->Ala, E-203 Glu->Lys, E-204 Arg->Lys, E-225 Ser->Leu, E-477 Met->Val). The rest of the genome differs at 7 nt and 3 aa, in the region the construct takes from the DENV-2 backbone, so those do not belong to the vaccine's DENV-1-derived sequence.

### Distances to candidate references (RQ3)

Of 2,168 genomes, 98.9% pass the pre-specified gate, but only 95.1% (2,062) also pass the ambiguity filter. The shortfall is a property of the deposits: 105 of the 106 failures involve ambiguous bases. Distances use the 2,062 sequences passing the stricter filter (770, 618, 288 and 386). Table III shows the result. For DENV-1 the documented donor lies closer to circulating viruses than the record in use (mean 0.07884 versus 0.08217). For DENV-2 the two PDK-53 records are identical to each other, as are the three 16681 records, and the classes differ by 0.00049 in mean distance. For DENV-3 and DENV-4 only one TAK-003 reference accession exists in the literature, so no effect is estimable there.

> Mean and median E-region distance from circulating sequences to TAK-003 candidate references (source: data/distances/reference_summary.csv).

| Serotype | Reference | n | Mean | Median |
|---|---|---|---|---|
| DENV-1 | AF180818 (as used) | 770 | 0.08217 | 0.08148 |
| DENV-1 | AF180817 (donor) | 770 | 0.07884 | 0.07811 |
| DENV-2 | U87412 = KU725664 | 618 | 0.06029 | 0.06330 |
| DENV-2 | U87411 = KU725663 | 618 | 0.05980 | 0.06263 |
| DENV-3 | KU725665 | 288 | 0.06566 | 0.06423 |
| DENV-4 | U18429 | 386 | 0.07434 | 0.07946 |

### The decision rule, corrected (RQ4)

The reference-choice effect is highly consistent and small. For DENV-1 the median between-reference spread is 0.003367 (95% CI 0.003367–0.003367; the interval is degenerate because the two references differ at a fixed set of columns), the paired Wilcoxon p is 4×10^-135, sign concordance is 0.999 and Cohen's d_z is 11.6. For DENV-2 the spread is 0.000673, exactly one nucleotide in 1,485. Those p-values are the expected artefact of a fixed offset applied to every sequence and carry no information about magnitude, which is why the verdict rests on the equivalence test.

Table IV and Fig. 2 give the answer, and it is scale-dependent. Against the primary benchmark, divergence between named genotypes, the ratio is 0.036 for DENV-1 and 0.008 for DENV-2 and the equivalence test passes for both: reference choice is negligible at genotype scale. Against within-genotype divergence it does not pass for DENV-1, where the ratio is 0.25 (95% CI 0.238–0.263); against haplotype-collapsed and all-pairs medians it is 0.109 and 0.167. DENV-2 passes on every rung. The two-way decomposition agrees: reference choice accounts for 1.4% of distance variance in DENV-1 and 0.02% in DENV-2, the rest being between-sequence.

The practical reading is that a study comparing circulating viruses against the vaccine at genotype scale is unaffected by which TAK-003 candidate it picks, while a study comparing closely related co-circulating viruses–-which is what surveillance papers do–-inherits a reference artefact a quarter the size of the signal it reports. Reporting only the first number would have hidden the second, which is what the single-denominator rule did.

> Reference-choice spread as a fraction of each benchmark, with 95% bootstrap CIs and the equivalence verdict at a 0.10× margin (decision_rule2.csv).

| Serotype | Benchmark | Ratio (95% CI) | Equivalent |
|---|---|---|---|
| DENV-1 | B_geno (primary) | 0.0362 (0.0360, 0.0365) | yes |
| DENV-1 | B_within | 0.2500 (0.2381, 0.2632) | no |
| DENV-1 | B_hap | 0.1087 (0.1042, 0.1163) | no |
| DENV-1 | B_all | 0.1667 (0.1163, 0.1923) | no |
| DENV-2 | B_geno (primary) | 0.0078 (0.0078, 0.0078) | yes |
| DENV-2 | B_within | 0.0294 (0.0270, 0.0323) | yes |
| DENV-2 | B_hap | 0.0100 (0.0085, 0.0127) | yes |
| DENV-2 | B_all | 0.0094 (0.0084, 0.0127) | yes |

![fig_benchmark_ladder.png](figures/fig_benchmark_ladder.png)

> Reference-choice spread against every rung of the ladder, with 95% bootstrap CIs; the dotted line is the equivalence margin. The DENV-1 B_sd whisker is clipped at the axis limit. Source: data/benchmark2/decision_rule2.csv.

![fig_groupcount_artifact.png](figures/fig_groupcount_artifact.png)

> Why the earlier denominator was replaced: cutting one dendrogram into k groups moves the ratio by up to two orders of magnitude while the sequences never change. Source: data/benchmark2/groupcount_sweep.csv.

### How incomplete the corpus is, and what that changes

The harmonised search retrieved 1,288 distinct records against the 39 PMIDs of the original PubMed-only search. Pairwise overlap is low–-116 records between PubMed and Europe PMC, 34 and 27 for the Crossref pairs, 18 in all three–-so the databases are far from interchangeable. Full-text screening put 4 records in class A, 416 in class B and 868 in class C.

Coverage splits sharply by frame. For all screen-qualifying records the Chao bound estimates about 1,464 against 420 observed, so coverage is at most 29%: the descriptive corpus counts are badly incomplete and should be read as such. For class A–-the only records that could overturn a provenance finding–-all 4 were retrieved by at least two databases independently, no record was found by a single database, and the Chao bound equals the observed count. That frame appears saturated, and the 4 are exactly the four papers the original PubMed-only corpus already contained. A thirty-three-fold larger search found no further paper naming a TAK-003 accession.

The findings depend on the corpus unevenly. Every provenance verdict is a property of a GenBank record and cannot be changed by any paper, and the distance, benchmark and construct-gap results use sequence data only. The one claim genuinely exposed is that no paper declares its stand-in, which a single unseen class-A paper would falsify–-and it is precisely that frame the estimate finds saturated.

### The passage explanation, tested (RQ3, continued)

At four of the five differing E positions, the record used as the TAK-003 DENV-1 reference carries a residue essentially absent from circulating virus, while the uncited donor carries the consensus: of 770 sequences, 0 carry AF180818's Ala at E-130, 0 its Leu at E-225, 1 its Val at E-477 and 15 its Lys at E-203. E-204 runs the other way, 768 carrying Lys. We previously called cell-culture adaptation the parsimonious reading, with sequencing differences between two deposits of one submission the less likely alternative, and could not separate them. Two tests now do.

First, an independent deposit. MW945844 is a separate submission of isolate 16007, and its E is identical to AF180817 over all 495 residues, so it passes the identity gate; it carries the donor residue at all five positions (Fig. 4). A second candidate, PZ454037, carries the isolate designation 16007 but differs from the donor at 14 of 495 residues and was excluded by the gate–-an identifier collision, and an instance of this paper's own thesis arising in its own controls. The submission-artefact explanation is therefore excluded: the five residues are specific to the PDK-13 derivative.

Second, convergence. GenBank holds an unrelated DENV-1 dog-kidney series, clone 45AZ5 and its PDK-27 derivative [31], [32]. Twenty-seven passages produced 5 E substitutions–-the same order as the 5 seen across 13 passages of 16007–-but at entirely different positions (E-44, E-156, E-264, E-366, E-475), with no position shared. Passage adaptation of E is therefore supported in magnitude and refuted in position: one cannot predict which residues a passage derivative will carry, which is an argument for checking the record rather than assuming it.

Structurally we claim little. Four of the five positions lie inside the soluble ectodomain fragment resolved in E structures [33], [34]; E-477 lies beyond it, in the stem-anchor region. None falls in the fusion peptide. Per-position Shannon entropy [35] across the circulating set is 0.014, 0.423, 0.026, 0.527 and 0.014 bits, so the two positions where the record in use is most anomalous are also among the least variable in nature. Only one substitution changes side-chain charge, E-203 Glu->Lys.

![fig_passage_tests.png](figures/fig_passage_tests.png)

> Left: which residue circulating DENV-1 carries at each differing position. Right: an independent deposit of strain 16007 agrees with the donor record at all five. Source: data/passage/.

### Reproducing a published count (RQ6)

Sittikul et al. state their TAK-003 DENV-2 reference as U87412.1 and report 100% nucleotide identity with isolate PV628776 and 99.93% with PV663128 [6]. Using that reference and those isolates, we find 0 of 1,485 nt different for PV628776 and 1 of 1,485 for PV663128: both claims reproduce exactly. The claim is, however, reference-sensitive. Had U87411, which another corpus paper calls the vaccine strain, been used, "100% identity" would read 99.93% and the 1-bp difference would be 2 bp. This is the regime in which reference choice changes a published number outright.

### Engineered substitutions and the epitope overlay (RQ5)

Four engineered substitutions were listed in the project's background. Three hold: His at E-345, Met at E-447 and Arg at capsid-100 are the wild-type residues in every available reference. One does not: the background lists E-364 Ala->Val as absent from any wild-type donor, but Val occurs at E-364 in three DENV-4 references including the RefSeq, and only U18429 carries Ala.

Ten E positions reported as epitopes by the corpus papers were compared with circulating sequences; mismatch ranges from 1 of 618 to 658 of 770 sequences. None is caused by the reference substitution: the five DENV-1 positions do not intersect the reported DENV-1 epitope positions, and the DENV-2 classes differ at no E amino acid. The overlap is empty, and the broader IEDB-derived set [22] cannot extend it: covering all 495 E positions with a median of 21 epitopes each, "falls inside an epitope" is true of every residue, and the five substituted positions rank between the 3rd and 28th percentile of epitope density–-if anything epitope-poor.

## Discussion

Two regimes, now quantified. At genotype scale, swapping one TAK-003 candidate for another is negligible and the equivalence test says so. Among co-circulating viruses of one genotype it is a quarter of the signal, and for an exact published count it changes the number. These are not in conflict; reporting only the first hides the other two, which a single-denominator rule cannot express.

What the provenance result is. The references used do not match the documented donors in two of six cases, this is undeclared in every paper that uses one, and–-independently of that–-no deposited record is the vaccine, because the construction literature documents prM/E differences between the seeds and every donor. The second point blunts a tempting fix: simply switching AF180818 for AF180817 would improve provenance without producing a vaccine sequence.

Contrary to the background. Four findings contradict the starting assumptions: the DENV-3 envelope is 493 aa, not 495; E-364 Val is not construct-specific; AF180818 is a PDK-13 passage derivative, not the donor; and NCBI's "complete genome" flag does not mean a complete genome.

Null and negative results. No paper acknowledges a stand-in; the construction paper names no accession; prM is identical between the two DENV-1 records; no reported epitope position is affected; NCBI genotype labels are effectively absent, parseable for 3%, 0%, 24% and 3% of records; and the independent passage series shares no position with the one under study. These are findings, not omissions.

Limitations. (1) The primary benchmark rests on named genotypes, and the circulating DENV-1 set holds only genotypes I and IV, so B_geno comes from one genotype pair. (2) The PDK-53 record U87412 may or may not be the clone-derived VV45R variant: no record states VV45R. (3) Scopus and Web of Science could not be searched, so the three-database estimate is itself a lower bound; 433 of 1,288 records had no PMCID and were screened on abstract only. (4) The documented construct gap rests on what one paper happens to tabulate. (5) Velasco et al.'s own study sequences are absent from the retrievable text, so Sittikul et al. was used for the reproduction. (6) Two papers compute a TAK-003 comparison without naming the accession. (7) Distances are over E and prM-E and the epitope overlay is E-only. (8) Entropy is computed on a regional, redundantly sampled set, which depresses it. (9) The donors are inferred from the construction literature, not from the construct.

Claims not made. We do not claim that these studies' vaccine-effectiveness conclusions are wrong, nor that the substitution compromises epitope-level mismatch estimates; the overlap is empty. No immunological measurement is made anywhere in this work: a position being conserved, or lying inside the ectodomain, is not evidence about antibody binding or neutralisation.

## Conclusion and Future Work

Published TAK-003 vaccine-match studies compare against GenBank records that are not the vaccine's documented donors, none says so, and no deposited record is the vaccine in any case. The choice barely moves distance distributions at genotype scale, moves them appreciably at within-genotype scale, and moves exact counts outright. We conclude that a stand-in should be declared with its accession and provenance verdict, that identity counts should state their reference, and that a reference-sensitivity statement belongs with any such count.

Future work: (i) widen the circulating set beyond Southeast Asia, so the between-genotype benchmark rests on more than two DENV-1 genotypes; (ii) obtain the manufacturer's patent sequence listings, the only way to close the Tier-0 gap rather than bound it; (iii) add Scopus and Web of Science and re-estimate coverage with four capture occasions; (iv) test passage adaptation across a full series rather than its endpoints; and (v) generalise the method into a provenance-linting tool for other literatures whose construct is proprietary.

All code, data, pinned dependencies, a one-command runner, complete accession lists and a SHA-256 manifest of every result file are in the accompanying repository; the benchmark stage reproduces its published intervals exactly from its recorded seed.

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
[25] S. Rosonovski, M. Levchenko, R. Bhatnagar, U. Chandrasekaran, L. Faulk, I. Hassan, et al., "Europe PMC in 2023," Nucleic Acids Research, vol. 52, no. D1, pp. D1668-D1676, 2024, doi: 10.1093/nar/gkad1085.  
[26] G. Hendricks, D. Tkaczyk, J. Lin, and P. Feeney, "Crossref: The sustainable source of community-owned scholarly metadata," Quantitative Science Studies, vol. 1, no. 1, pp. 414-427, 2020, doi: 10.1162/qss_a_00022.  
[27] M. J. Page, J. E. McKenzie, P. M. Bossuyt, I. Boutron, T. C. Hoffmann, C. D. Mulrow, et al., "The PRISMA 2020 statement: an updated guideline for reporting systematic reviews," BMJ, vol. 372, pp. n71, 2021, doi: 10.1136/bmj.n71.  
[28] A. Chao, "Estimating the population size for capture-recapture data with unequal catchability," Biometrics, vol. 43, no. 4, pp. 783-791, 1987, doi: 10.2307/2531532.  
[29] B. Efron and R. J. Tibshirani, "An Introduction to the Bootstrap," 1993, doi: 10.1201/9780429246593.  
[30] D. Lakens, "Equivalence Tests: A Practical Primer for t Tests, Correlations, and Meta-Analyses," Social Psychological and Personality Science, vol. 8, no. 4, pp. 355-362, 2017, doi: 10.1177/1948550617697177.  
[31] B. Puri, W. M. Nelson, E. A. Henchal, C. H. Hoke, K. H. Eckels, D. R. Dubois, et al., "Molecular analysis of dengue virus attenuation after serial passage in primary dog kidney cells," J Gen Virol, vol. 78, no. Pt 9, pp. 2287-2291, 1997, doi: 10.1099/0022-1317-78-9-2287.  
[32] K. T. McKee, W. H. Bancroft, K. H. Eckels, R. R. Redfield, P. L. Summers, and P. K. Russell, "Lack of attenuation of a candidate dengue 1 vaccine (45AZ5) in human volunteers," Am J Trop Med Hyg, vol. 36, no. 2, pp. 435-442, 1987, doi: 10.4269/ajtmh.1987.36.435.  
[33] V. Nayak, M. Dessau, K. Kucera, K. Anthony, M. Ledizet, and Y. Modis, "Crystal structure of dengue virus type 1 envelope protein in the postfusion conformation and its implications for membrane fusion," J Virol, vol. 83, no. 9, pp. 4338-4344, 2009, doi: 10.1128/JVI.02574-08.  
[34] Y. Modis, S. Ogata, D. Clements, and S. C. Harrison, "Structure of the dengue virus envelope protein after membrane fusion," Nature, vol. 427, no. 6972, pp. 313-319, 2004, doi: 10.1038/nature02165.  
[35] C. E. Shannon, "A Mathematical Theory of Communication," Bell System Technical Journal, vol. 27, no. 3, pp. 379-423, 1948, doi: 10.1002/j.1538-7305.1948.tb01338.x.  

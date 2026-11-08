# Phase 5 -- Validation

## 3. The decision rule (stated before the numbers below)

The rule was fixed in the project brief, before any distance was computed, and is reproduced here verbatim from it:

> reference choice matters if the between-reference spread is comparable to or larger than the between-genotype IQR

It was not adjusted after seeing results. Both quantities are taken from `data/distances/benchmark_summary.csv`, written by `phase4_distances.py` in a single run that computed both.

A caveat that belongs with the rule rather than with the results: the between-genotype IQR here is a BETWEEN-CLUSTER IQR. NCBI Virus genotype labels were not usable (its `Genotype_s` carries the serotype digit; a genotype is parseable from free-text `Note_s` for only 3%/0%/24%/3% of DENV-1/2/3/4 records), so clusters were derived from the distance matrix itself. The benchmark is therefore a data-derived proxy for genotype, not a label-based one.

| serotype | between-ref spread, TAK-003 candidates (median) | between-ref spread, all refs (median) | between-cluster IQR | TAK-003 spread / IQR | rule fires? |
|---|---|---|---|---|---|
| DENV-1 | 0.00337 | 0.03906 | 0.05993 | 0.06 | no |
| DENV-2 | 0.00067 | 0.04276 | 0.00404 | 0.17 | no |
| DENV-3 | - | 0.01826 | 0.00609 | only one TAK-003 candidate reference | only one TAK-003 candidate reference |
| DENV-4 | - | 0.00673 | 0.00404 | only one TAK-003 candidate reference | only one TAK-003 candidate reference |

## 1. Negative control -- DENV-2 between-reference spread

DENV-2 E, distance from 618 circulating sequences to each candidate reference:

| reference | role | mean | median | min | max |
|---|---|---|---|---|---|
| U87412 | TAK-003 DENV-2, as used by PMIDs 39700304 & 42135747 | 0.06029 | 0.06330 | 0.04175 | 0.35353 |
| U87411 | cited as 'Qdenga vaccine strain' by PMID 40266131; record states s | 0.05980 | 0.06263 | 0.04108 | 0.35421 |
| KU725663 | second '16681' deposit; not used as a vaccine reference | 0.05980 | 0.06263 | 0.04108 | 0.35421 |
| KU725664 | cited as PDK53 by PMID 40913469 | 0.06029 | 0.06330 | 0.04175 | 0.35353 |
| NC_001474 | DENV-2 RefSeq (extraction anchor) | 0.05980 | 0.06263 | 0.04108 | 0.35421 |
| KX239895 | CYD-TDV DENV-2 | 0.06319 | 0.07037 | 0.03569 | 0.35152 |
| AY744149 | TV003/Butantan DENV-2 | 0.10478 | 0.10303 | 0.09428 | 0.35825 |

Across the five DENV-2 records that are PDK-53 or its 16681 parent (U87412, U87411, KU725663, KU725664, NC_001474), the mean distance ranges over **0.00049** (0.73 nucleotides out of 1485 aligned columns).

The per-sequence between-reference spread for the three records actually cited as a TAK-003/Qdenga/PDK53 reference (U87412, U87411, KU725664) is a median and maximum of **0.00067**, which is exactly 1/1485 -- one nucleotide. The five records fall into exactly two distance classes: U87412 and KU725664 (both annotated PDK-53) are identical to each other, and U87411, KU725663 and NC_001474 (all annotated 16681) are identical to each other.

## 2. Reproducing a published number

Target: Sittikul et al. 2026 (PMID 42135747), which states its TAK-003 DENV-2 reference as U87412.1 and claims:

> The TAK-003 (Qdenga(R)) vaccine strain and DENV-2 wild-type strains had 100% nucleotide identity with the Thailand 2023 isolate (PV628776.1) and 99.93% (1-bp difference) nucleotide identity with the ID0244 isolate (Thailand 2024) (PV663128.1)

| isolate | paper's claim | compared nt | differences found | identity | differing positions | reproduced? |
|---|---|---|---|---|---|---|
| PV628776 (Thailand 2023 isolate) | 100% nucleotide identity | 1485 | 0 | 100.00% | none | YES |
| PV663128 (ID0244 isolate (Thailand 2024)) | 99.93% (1-bp difference) | 1485 | 1 | 99.93% | 359 | YES |

Whether the claim depends on which DENV-2 reference is used:

| reference | PV628776 diffs | PV663128 diffs |
|---|---|---|
| U87412 | 0 | 1 |
| U87411 | 1 | 2 |
| KU725663 | 1 | 2 |
| KU725664 | 0 | 1 |
| NC_001474 | 1 | 2 |

## 4. The engineered substitution outside E: D2/4 C-100 Arg->Ser

The D2/4 chimera carries the DENV-2 PDK-53 capsid, so C-100 is checked against the DENV-2 records, not the DENV-4 ones. Capsid coordinates come from NC_001474's own `mat_peptide` features.

| reference | anchored capsid C-100 | mature capsid C-100 | brief wild type | brief engineered |
|---|---|---|---|---|
| U87412 | R | R | R | S |
| U87411 | R | R | R | S |
| KU725663 | R | R | R | S |
| KU725664 | R | R | R | S |
| NC_001474 | R | R | R | S |

A residue equal to the brief's engineered value would mean the substitution is not construct-specific; a residue equal to the wild-type value is what a wild-type donor record should show.


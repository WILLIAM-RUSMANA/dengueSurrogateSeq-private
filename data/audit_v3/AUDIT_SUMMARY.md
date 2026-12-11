# Computational Biology Audit Summary (v3)

## 1. Serotype-Identity Quality Gate
- Strict-filter E sequences audited: 2062
- Excluded sequences: 7 (6 cross-serotype mislabels + 1 sylvatic DENV-2 KY923048.1)
- Verified epidemic sequences retained: 2055 (DENV-1: 768, DENV-2: 616, DENV-3: 288, DENV-4: 383)

## 2. DENV-1 Non-Synonymous Enrichment (AF180818 vs AF180817)
- ref_nt_diffs: 7
- ref_aa_diffs: 5
- ref_ns_frac: 0.7143
- within_mean_aa_diffs: 2.662
- within_mean_nt_diffs: 25.782
- within_aa_per_nt: 0.1032
- between_mean_aa_diffs: 15.818
- between_mean_nt_diffs: 137.054
- between_aa_per_nt: 0.1154
- circ_ns_poly_codons: 126
- circ_syn_only_poly_codons: 306
- fisher_p_greater: 0.02711

## 3. DENV-2 prM-29 Residue by Named Genotype (n=615 prM-E)
- Asian I | prM-29=D: 270
- Asian I | prM-29=X: 2
- Asian/American | prM-29=D: 1
- Cosmopolitan | prM-29=D: 8
- Cosmopolitan | prM-29=N: 334

## 4. Haplotype-Collapsed vs Full-Set DENV-1 Entropy
- E-130 (V->A): H_full=0.0144 bits, H_hap=0.0458 bits, IEDB=13 (7.7th pct)
- E-203 (E->K): H_full=0.3951 bits, H_hap=0.4118 bits, IEDB=16 (20.6th pct)
- E-204 (R->K): H_full=0.0261 bits, H_hap=0.0458 bits, IEDB=17 (27.9th pct)
- E-225 (S->L): H_full=0.502 bits, H_hap=0.4395 bits, IEDB=16 (20.6th pct)
- E-477 (M->V): H_full=0.0 bits, H_hap=0.0 bits, IEDB=10 (3.0th pct)

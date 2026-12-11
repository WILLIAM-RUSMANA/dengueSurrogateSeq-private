# Corrected statistical benchmark (phase 7)

Bootstrap resamples: 2000; seed: 20260101; equivalence margin: 0.10 x the benchmark on each rung, the fraction fixed before the numbers were read. Distance is the normalised Hamming distance over aligned E, counting columns non-gap in both sequences.


## Why the Stage-2 benchmark was replaced

The Stage-2 rule divided the between-reference spread by the IQR of a
between-group pairwise-distance distribution. That denominator depends
on how many groups the circulating set is cut into, which is an
analyst choice, not a property of the viruses. The sweep below
quantifies the dependence.

- **DENV-1**: cutting the same dendrogram at k = 2..30 groups moves the IQR-based ratio over 0.054-0.999 (a factor of 18.6) and the median-based ratio over 0.0095-0.0926 (a factor of 9.7), with no change whatever in the sequences.
- **DENV-2**: cutting the same dendrogram at k = 2..30 groups moves the IQR-based ratio over 0.003-0.250 (a factor of 96.2) and the median-based ratio over 0.0019-0.0079 (a factor of 4.2), with no change whatever in the sequences.

Both forms are unstable, so the fix is not to swap IQR for median on
dendrogram-derived groups: it is to stop deriving the groups from the
data being measured. Average linkage at small k splits off the single
most divergent sequence rather than the genotypes, which is why the
median-based ratio is also unstable at the low-k end. The ladder in
the next section therefore uses declared genotype labels or no groups
at all.


## Reference-choice effect

| serotype | classes | median spread (95% CI) | paired median effect (95% CI) | Wilcoxon p | sign concordance | Cohen d_z |
|---|---|---|---|---|---|---|
| DENV-1 | 2 | 0.003367 (0.003367, 0.003367) | 0.003367 (0.003367, 0.003367) | 3.558e-135 | 0.9987 | 11.565 |
| DENV-2 | 2 | 0.000673 (0.000673, 0.000673) | 0.000673 (0.000673, 0.000673) | 1.968e-73 | 0.8653 | 1.065 |
| DENV-3 | 1 |  (, ) |  (, ) |  |  |  |
| DENV-4 | 1 |  (, ) |  (, ) |  |  |  |

A tiny Wilcoxon p with near-unity sign concordance is expected and
uninformative: two references differ at fixed positions, so almost
every circulating sequence moves the same way. Consistency is not
magnitude, which is why the primary inference is an equivalence test.


## The benchmark ladder

| serotype | rung | primary | value (95% CI) | group-count invariant |
|---|---|---|---|---|
| DENV-1 | B_geno | yes | 0.092929 (0.092256, 0.093603) | yes |
| DENV-1 | B_within |  | 0.013468 (0.012795, 0.014141) | yes |
| DENV-1 | B_all |  | 0.020202 (0.017508, 0.028956) | yes |
| DENV-1 | B_hap |  | 0.030976 (0.028956, 0.032323) | yes |
| DENV-1 | B_sd |  | 0.0137 (0.00284, 0.021397) | yes |
| DENV-1 | legacy_between_genotype_IQR |  | 0.006061 | NO |
| DENV-2 | B_geno | yes | 0.086869 (0.086869, 0.086869) | yes |
| DENV-2 | B_within |  | 0.022896 (0.020875, 0.024916) | yes |
| DENV-2 | B_all |  | 0.07138 (0.053199, 0.080135) | yes |
| DENV-2 | B_hap |  | 0.06734 (0.053199, 0.078788) | yes |
| DENV-2 | B_sd |  | 0.015744 (0.008179, 0.024938) | yes |
| DENV-2 | legacy_between_genotype_IQR |  | 0.003367 | NO |
| DENV-3 | B_geno | yes | 0.088573 (0.087897, 0.089249) | yes |
| DENV-3 | B_within |  | 0.027721 (0.022989, 0.031102) | yes |
| DENV-3 | B_all |  | 0.054767 (0.039216, 0.057471) | yes |
| DENV-3 | B_hap |  | 0.054091 (0.037863, 0.056119) | yes |
| DENV-3 | B_sd |  | 0.005638 (0.005265, 0.006003) | yes |
| DENV-3 | legacy_between_genotype_IQR |  | 0.006085 | NO |
| DENV-4 | B_geno | yes | 0.093603 (0.093603, 0.093603) | yes |
| DENV-4 | B_within |  | 0.024916 (0.023569, 0.026263) | yes |
| DENV-4 | B_all |  | 0.054545 (0.051178, 0.076094) | yes |
| DENV-4 | B_hap |  | 0.055892 (0.052525, 0.076768) | yes |
| DENV-4 | B_sd |  | 0.027111 (0.013463, 0.038138) | yes |
| DENV-4 | legacy_between_genotype_IQR |  | 0.00404 | NO |

B_geno is the rung that matches RQ4 as pre-registered ("relative to natural between-genotype variation") and is the primary. The others are reported because the answer is scale-dependent, which is a result, not a hedge.


## Decision rule, restated as an equivalence test per rung

| serotype | rung | primary | spread | benchmark | ratio (95% CI) | margin | upper 95% on effect | equivalence | verdict |
|---|---|---|---|---|---|---|---|---|---|
| DENV-1 | B_geno | yes | 0.003367 | 0.092929 | 0.0362 (0.036, 0.0365) | 0.009293 | 0.003367 | yes | negligible at this scale |
| DENV-1 | B_within |  | 0.003367 | 0.013468 | 0.25 (0.2381, 0.2632) | 0.001347 | 0.003367 | no | not negligible at this scale |
| DENV-1 | B_all |  | 0.003367 | 0.020202 | 0.1667 (0.1163, 0.1923) | 0.00202 | 0.003367 | no | not negligible at this scale |
| DENV-1 | B_hap |  | 0.003367 | 0.030976 | 0.1087 (0.1042, 0.1163) | 0.003098 | 0.003367 | no | not negligible at this scale |
| DENV-1 | B_sd |  | 0.003367 | 0.0137 | 0.2458 (0.1574, 1.1855) | 0.00137 | 0.003367 | no | not negligible at this scale |
| DENV-2 | B_geno | yes | 0.000673 | 0.086869 | 0.0078 (0.0078, 0.0078) | 0.008687 | 0.000673 | yes | negligible at this scale |
| DENV-2 | B_within |  | 0.000673 | 0.022896 | 0.0294 (0.027, 0.0323) | 0.00229 | 0.000673 | yes | negligible at this scale |
| DENV-2 | B_all |  | 0.000673 | 0.07138 | 0.0094 (0.0084, 0.0127) | 0.007138 | 0.000673 | yes | negligible at this scale |
| DENV-2 | B_hap |  | 0.000673 | 0.06734 | 0.01 (0.0085, 0.0127) | 0.006734 | 0.000673 | yes | negligible at this scale |
| DENV-2 | B_sd |  | 0.000673 | 0.015744 | 0.0428 (0.027, 0.0823) | 0.001574 | 0.000673 | yes | negligible at this scale |
| DENV-3 | B_geno | yes |  | 0.088573 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-3 | B_within |  |  | 0.027721 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-3 | B_all |  |  | 0.054767 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-3 | B_hap |  |  | 0.054091 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-3 | B_sd |  |  | 0.005638 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-4 | B_geno | yes |  | 0.093603 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-4 | B_within |  |  | 0.024916 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-4 | B_all |  |  | 0.054545 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-4 | B_hap |  |  | 0.055892 |  |  |  |  | not estimable: one TAK-003 candidate reference |
| DENV-4 | B_sd |  |  | 0.027111 |  |  |  |  | not estimable: one TAK-003 candidate reference |

## Variance decomposition

| serotype | eta^2 reference | eta^2 sequence | note |
|---|---|---|---|
| DENV-1 | 0.014363 | 0.98553 |  |
| DENV-2 | 0.000242 | 0.999545 |  |
| DENV-3 | 0.0 | 1.0 | not estimable with one reference class |
| DENV-4 | 0.0 | 1.0 | not estimable with one reference class |

## Circulating pairwise distance distribution

| serotype | n | pairs | median | IQR | 5th-95th |
|---|---|---|---|---|---|
| DENV-1 | 770 | 296065 | 0.020202 | 0.053199 | 0.004714-0.09697 |
| DENV-2 | 618 | 190653 | 0.07138 | 0.063973 | 0.00202-0.090909 |
| DENV-3 | 288 | 41328 | 0.054767 | 0.063556 | 0.008114-0.091954 |
| DENV-4 | 386 | 74305 | 0.054545 | 0.070034 | 0.007407-0.097643 |

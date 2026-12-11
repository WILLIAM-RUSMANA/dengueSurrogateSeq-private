# The DENV-1 reference substitutions: what they are, and what they are not

## Records brought in for the tests

| accession | role | length | E aa | note |
|---|---|---|---|---|
| MW945844 | independent deposit of strain 16007 | 10179 | 495 | projected E 495 aa from a 3392 aa ORF (alignment score 814) |
| PZ454037 | further 16007 deposit (isolate 16007-0-1) | 10102 | 495 | projected E 495 aa from a 3367 aa ORF (alignment score 808) |
| U88535 | DENV-1 clone WestPac, parent of 45AZ5 | 10735 | 495 | projected E 495 aa from a 3392 aa ORF (alignment score 846) |
| U88536 | DENV-1 clone 45AZ5 | 10735 | 495 | projected E 495 aa from a 3392 aa ORF (alignment score 850) |
| U88537 | DENV-1 clone 45AZ5-PDK27, dog-kidney passage 27 | 10735 | 495 | projected E 495 aa from a 3392 aa ORF (alignment score 840) |

## Test 1 -- independent deposits of strain 16007

AF180817 and AF180818 share a submission, so those two records alone cannot separate passage change from a sequencing difference. An independent 16007 deposit can.

| record | position | donor | in use | independent deposit | verdict |
|---|---|---|---|---|---|
| MW945844 | E-130 | V | A | V | agrees with the DONOR record, so the AF180818 residue is specific to the PDK-13 derivative |
| MW945844 | E-203 | E | K | E | agrees with the DONOR record, so the AF180818 residue is specific to the PDK-13 derivative |
| MW945844 | E-204 | R | K | R | agrees with the DONOR record, so the AF180818 residue is specific to the PDK-13 derivative |
| MW945844 | E-225 | S | L | S | agrees with the DONOR record, so the AF180818 residue is specific to the PDK-13 derivative |
| MW945844 | E-477 | M | V | M | agrees with the DONOR record, so the AF180818 residue is specific to the PDK-13 derivative |

## Test 2 -- an independent dog-kidney passage series

Clone 45AZ5 and its PDK-27 derivative are a second, unrelated DENV-1 primary-dog-kidney series.

| comparison | position | parent | passaged | shared with 16007 pair | in sE |
|---|---|---|---|---|---|
| U88536 (45AZ5) vs U88537 (45AZ5-PDK27) | E-44 | E | K | no | yes |
| U88536 (45AZ5) vs U88537 (45AZ5-PDK27) | E-156 | T | I | no | yes |
| U88536 (45AZ5) vs U88537 (45AZ5-PDK27) | E-264 | L | S | no | yes |
| U88536 (45AZ5) vs U88537 (45AZ5-PDK27) | E-366 | N | D | no | yes |
| U88536 (45AZ5) vs U88537 (45AZ5-PDK27) | E-475 | L | F | no | no (stem-anchor region) |
| U88536 (45AZ5) vs U88535 (WestPac parent) | 2 E differences |  |  | context only: separates the 27 passages from the clone-selection step that preceded them |  |
| U88537 (45AZ5-PDK27) vs U88535 (WestPac) | 7 E differences |  |  | context only: separates the 27 passages from the clone-selection step that preceded them |  |
| SUMMARY | 5 E differences |  |  | no position is shared with the 16007 pair |  |

## Test 3 -- natural constraint, side chain and structural context

| position | substitution | side chain | charge | consensus (n) | with in-use residue | distinct aa | entropy (bits) | context |
|---|---|---|---|---|---|---|---|---|
| E-130 | V->A | hydrophobic -> hydrophobic | no | V (769/770) | 0 | 2 | 0.0143 | sE |
| E-203 | E->K | charged - -> charged + | yes: - -> + | E (723/769) | 15 | 6 | 0.4227 | sE |
| E-204 | R->K | charged + -> charged + | no | K (768/770) | 768 | 2 | 0.0261 | sE |
| E-225 | S->L | polar/small -> hydrophobic | no | S (683/770) | 0 | 3 | 0.5267 | sE |
| E-477 | M->V | hydrophobic -> hydrophobic | no | M (769/770) | 1 | 2 | 0.0143 | stem-anchor |

## Reading

**What the measurement supports.** A study using AF180818 compares circulating virus against a record that carries, at four of five differing E positions, a residue that is rare or absent in the circulating set. Those four mismatches are counted against nearly every sequence examined and are a property of the reference, not of the viruses being studied. One of the five, E-477, lies beyond sE in the stem-anchor region and so is outside the surface that soluble-ectodomain structures resolve.

**What it does not support.** Nothing here measures antibody binding or neutralisation, so no immunological consequence follows. Low entropy at a position is evidence of conservation in the sampled set, not of functional necessity; sampling is regional and redundant, which depresses entropy on its own. Being inside sE does not make a residue an epitope, and the corpus-derived epitope overlay found no overlap with these five positions at all. No claim is made that any published vaccine-effectiveness conclusion is affected.

**What remains open.** Whether these substitutions arose during dog-kidney passage is addressed by tests 1 and 2 rather than asserted, and the table above is the answer; where a test is negative or not performed, the alternative explanation stays live.


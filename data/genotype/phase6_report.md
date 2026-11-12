# Phase 6 -- label-based genotype benchmark

Replaces the Phase 4 cluster proxy. Every genotype label originates in a GenBank record's own annotation text; the parsed text is kept in `panel_<serotype>.csv`. Labels that merely restate the serotype are discarded, and sub-genotypes are normalised to parent level.

Panel cap: 120 records per genotype per serotype; a genotype needs at least 4 records to form a panel.

| serotype | panel | genotypes | assigned | between-genotype IQR (real) | cluster proxy IQR (Phase 4) | between-ref spread | ratio | decision rule |
|---|---|---|---|---|---|---|---|---|
| DENV-1 | 324 | 4 | 770 | 0.00606 | 0.05993 | 0.00337 | 0.556 | rule does not fire |
| DENV-2 | 482 | 6 | 618 | 0.00404 | 0.00404 | 0.00067 | 0.167 | rule does not fire |
| DENV-3 | 231 | 3 | 288 | 0.00609 | 0.00609 | - | - | not testable - one TAK-003 candidate reference only |
| DENV-4 | 157 | 2 | 386 | 0.00404 | 0.00404 | - | - | not testable - one TAK-003 candidate reference only |

## Assigned genotype composition

- **DENV-1**: I = 661, IV = 109
- **DENV-2**: Cosmopolitan = 298, Asian = 272, II = 46, Asian/American = 2
- **DENV-3**: I = 239, III = 47, II = 2
- **DENV-4**: I = 239, II = 147

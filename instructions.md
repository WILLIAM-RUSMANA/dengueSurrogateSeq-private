\# Task: Week 1 viability audit for a dengue vaccine-match study



\## Context

TAK-003 (Qdenga) = attenuated DENV-2 PDK-53 backbone (specifically the PDK53-V

variant), with prM and E genes replaced by those of wild-type donors:

&#x20; DENV-1 -> strain 16007  (Thailand, 1964)

&#x20; DENV-2 -> PDK-53, derived from 16681 (the parent, NOT the vaccine)

&#x20; DENV-3 -> strain 16562  (Philippines, 1964)

&#x20; DENV-4 -> strain 1036   (Indonesia, 1976)



Takeda's actual construct sequences are not public. Published vaccine-match

papers substitute surrogate GenBank accessions, inconsistently and without

flagging the substitution. I am testing whether those surrogates are the

correct donors and whether the choice changes conclusions.



\## Inputs

./surrogates.gb     GenBank flatfiles, 8 records

./surrogates.fasta  same 8 records, sequence only



Claimed in the literature as TAK-003 references:

&#x20; U87412     DENV-2   | KU725663  DENV-2   | NC\_001474 DENV-2

&#x20; AF180818   DENV-1   | KU725665  DENV-3

&#x20; U18429     DENV-4   | KX812530  DENV-4

&#x20; U87411     control (the 16681 parent)



\## Do this



1\. Parse surrogates.gb. For each accession extract: DEFINITION, /strain,

&#x20;  /country, /collection\_date, /note, sequence length, and REFERENCE title.

&#x20;  Use Biopython. Do not infer any field — report exactly what the file says,

&#x20;  and mark anything absent as MISSING.



2\. Build a table: accession | claimed serotype | actual /strain | expected

&#x20;  donor | MATCH / MISMATCH / UNVERIFIABLE.



3\. Extract prM and E coding regions per record. Derive coordinates from the

&#x20;  CDS feature and the known flavivirus polyprotein layout (C-prM-E-NS1...),

&#x20;  not from hardcoded numbers. State the coordinates you used and how you

&#x20;  got them. If a record's annotation is insufficient, say so rather than

&#x20;  guessing.



4\. Within each serotype, compute pairwise amino-acid Hamming distance between

&#x20;  all candidate surrogates, separately for prM, for E, and for prM+E.

&#x20;  Report counts and the substituted positions.



5\. Specifically report the U87412 vs KU725663 comparison. Published work

&#x20;  (Kinney 1997) says PDK-53 differs from 16681 by 9 nucleotides including

&#x20;  prM-29 Asp->Val. Confirm or refute against the actual sequences.



\## Decision criteria — apply these, do not soften them



VIABLE AT FULL SCOPE if any one holds:

&#x20; - any surrogate's /strain is not the expected donor

&#x20; - any serotype's surrogates differ by >2 aa over E

&#x20; - a donor strain has no public accession at all



VIABLE, REDUCED SCOPE:

&#x20; - strains all correct, but prM differences exist with E identical



NOT VIABLE:

&#x20; - all strains correct AND all within-serotype prM+E distances are 0-1 aa



\## Output

./audit\_report.md with the table, the distance matrices, the position-level

substitution lists, and one explicit verdict line naming which criterion fired.

./audit.py reproducing everything from the two input files.



Do not search the web. Do not pad a weak result into a positive verdict.

If the evidence says NOT VIABLE, say NOT VIABLE.


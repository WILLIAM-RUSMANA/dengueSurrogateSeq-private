# The construct is not any deposited record

Three objects, one of which is deposited:

- **Tier 0**, the TAK-003 / DENVax master virus seed: never deposited in GenBank.
- **Tier 1**, the documented donor strains 16007, PDK-53, 16562 and 1036: named in the construction literature, which gives no accession for any of them.
- **Tier 2**, the GenBank records authors substitute: linked to a Tier-1 strain only by the designation written in the record's own free-text fields.

Tier 0 is documented to differ from Tier 1 inside prM/E, so a record that matches its donor perfectly still does not carry the vaccine's sequence. The table below checks each documented difference in the deposited sequences.

| serotype | position | kind | donor | construct | record | residue | verdict |
|---|---|---|---|---|---|---|---|
| DENV-2 | prM-52 | MVS | K | E | U87412 | K | carries the DONOR residue |
| DENV-2 | prM-52 | MVS | K | E | KU725664 | K | carries the DONOR residue |
| DENV-2 | prM-52 | MVS | K | E | U87411 | K | carries the DONOR residue |
| DENV-2 | prM-52 | MVS | K | E | KU725663 | K | carries the DONOR residue |
| DENV-2 | prM-52 | MVS | K | E | NC_001474 | K | carries the DONOR residue |
| DENV-3 | E-223 | MVS | T | S | KU725665 | T | carries the DONOR residue |
| DENV-3 | E-345 | design | H | L | KU725665 | H | carries the DONOR residue |
| DENV-4 | E-447 | design | M | L | U18429 | M | carries the DONOR residue |

## What this does and does not establish

Establishes a documented LOWER BOUND on the Tier-0/Tier-1 gap: at least one prM/E amino acid for the DENV-2 component (prM-52) and at least two for the DENV-3 component (E-223 from the manufacturing seed, E-345 from the chimera design).

Does NOT establish the gap's size. The construct may differ from the donors at positions no publication states, and nothing here can exclude that. Only the manufacturer's own sequence, or a patent sequence listing, would close it.

Consequence for the audit's wording: "matches the documented donor" is the strongest verdict the deposits support, and it is a statement about a strain designation, not about the vaccine. No distance reported in this work, or in any corpus paper, is a distance to TAK-003.

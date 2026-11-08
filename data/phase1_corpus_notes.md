# Phase 1 -- per-paper notes

Corpus inclusion rule, fixed before any distance was computed: include a paper iff its full text states it compared sequences it studied against at least one named dengue vaccine, whether or not it names an accession.

## Velasco 2024 Philippines (PLoS NTD)

- PMID 39700304 | DOI 10.1371/journal.pntd.0012697 | 2024 | PLoS Negl Trop Dis
- Vaccines compared, per the paper: TAK-003/QDENGA + Dengvaxia
- Accession rows recorded: 28; distinct accessions: 12
- Required-term grep hits: `16007|PDK-13|PDK-53|16562|1036|16681|substitut`
- VACCINE REFERENCE accessions: AF180818, KU725665, KX239894, KX239895, KX239896, KX239897, U18429, U87412

## Sittikul 2026 Thailand (Virol J)

- PMID 42135747 | DOI 10.1186/s12985-026-03194-2 | 2026 | Virol J
- Vaccines compared, per the paper: TAK-003 + CYD-TDV + Butantan-DV
- Accession rows recorded: 49; distinct accessions: 35
- Required-term grep hits: `PDK-53|16681|substitut|unavailable`
- VACCINE REFERENCE accessions: AF180818.1, AF326827.1, AY145123.1, AY656170.1, AY744149.1, KU725665.1, KX239894.1, KX239895.1, KX239896.1, KX239897.1, U18429.1, U87412.1

## Ferdinand 2025 French Territories (Vaccines)

- PMID 40266131 | DOI 10.3390/vaccines13030264 | 2025 | Vaccines (Basel)
- Vaccines compared, per the paper: Qdenga + Dengvaxia CYD-2
- Accession rows recorded: 34; distinct accessions: 26
- Required-term grep hits: `16681|substitut`
- VACCINE REFERENCE accessions: KX239895, U87411

## Lin 2025 SE coastal China (Front Microbiol)

- PMID 40862147 | DOI 10.3389/fmicb.2025.1607085 | 2025 | Front Microbiol
- Vaccines compared, per the paper: TAK-003 + CYD-TDV
- Accession rows recorded: 7; distinct accessions: 4
- Required-term grep hits: `substitut`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Pandit 2023 India (PLoS Pathog)

- PMID 37011104 | DOI 10.1371/journal.ppat.1010862 | 2023 | PLoS Pathog
- Vaccines compared, per the paper: TAK-003 + CYD-TDV + TV003
- Accession rows recorded: 8; distinct accessions: 7
- Required-term grep hits: `substitut`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Letizia 2022 Burkina Faso (EID)

- PMID 35608626 | DOI 10.3201/eid2806.212491 | 2022 | Emerg Infect Dis
- Vaccines compared, per the paper: Dengvaxia + TV003 (TAK-003 explicitly not obtainable)
- Accession rows recorded: 4; distinct accessions: 3
- Required-term grep hits: `substitut|could not obtain`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Nemg Simo 2023 Cameroon (Emerg Microbes Infect)

- PMID 37933502 | DOI 10.1080/22221751.2023.2281352 | 2023 | Emerg Microbes Infect
- Vaccines compared, per the paper: Dengvaxia + TV003
- Accession rows recorded: 3; distinct accessions: 3
- Required-term grep hits: `substitut`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Dieng 2023 Senegal (Vaccines)

- PMID 37896941 | DOI 10.3390/vaccines11101537 | 2023 | Vaccines (Basel)
- Vaccines compared, per the paper: CYD-3 + TV003
- Accession rows recorded: 3; distinct accessions: 3
- Required-term grep hits: `substitut`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Konongoi 2022 Kenya (PLOS Glob Public Health)

- PMID 36962260 | DOI 10.1371/journal.pgph.0000122 | 2022 | PLOS Glob Public Health
- Vaccines compared, per the paper: Dengvaxia DENV-3
- Accession rows recorded: 13; distinct accessions: 7
- Required-term grep hits: `surrogate|substitut|unavailable`
- VACCINE REFERENCE accessions: AF349753

## Ningxia 2026 China (Genome Biol Evol)

- PMID 41762122 | DOI 10.1093/gbe/evag045 | 2026 | Genome Biol Evol
- Vaccines compared, per the paper: Dengvaxia
- Accession rows recorded: 7; distinct accessions: 6
- Required-term grep hits: `substitut`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Hsieh 2021 epitope comparison (Front Immunol)

- PMID 34489965 | DOI 10.3389/fimmu.2021.715136 | 2021 | Front Immunol
- Vaccines compared, per the paper: DENVax/PDK-53 + CYD-TDV + TV003
- Accession rows recorded: 5; distinct accessions: 4
- Required-term grep hits: `PDK-53|1036|16681`
- VACCINE REFERENCE accessions: NONE IDENTIFIED

## Pettersson 2025 Qdenga breakthrough (J Travel Med)

- PMID 40913469 | DOI 10.1093/jtm/taaf091 | 2025 | J Travel Med
- Vaccines compared, per the paper: Qdenga DENV-2 vs patient isolate
- Accession rows recorded: 1; distinct accessions: 1
- Required-term grep hits: `PDK-53|substitut`
- VACCINE REFERENCE accessions: KU725664

## Excluded after screening

- **Saudi Arabia (Int J Mol Sci)** (PMID 42450282): States the antigenic match to vaccine strains 'remains unknown'; computes no circulating-vs-vaccine distance.

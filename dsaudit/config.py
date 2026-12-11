"""Versions, paths and the curated audit constants.

The constants below are copied from the sequential pipeline (phase2_provenance.py
and phase4_distances.py) so that the distributed audit executes the *same*
scientific rules. `dsaudit verify` cross-checks the distributed output against
that pipeline's saved outputs, so a drift between the two shows up as a failure.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = REPO / "data"
GENBANK_DIR = DATA / "genbank"
EXTRACTED_DIR = DATA / "extracted"
CORPUS_CSV = REPO / "corpus.csv"
LEGACY_PROVENANCE_CSV = REPO / "provenance.csv"
LEGACY_DIST_DIR = DATA / "distances"

SEROTYPES = ["DENV-1", "DENV-2", "DENV-3", "DENV-4"]
REGION = "E"
ANCHORS = {
    "DENV-1": "NC_001477",
    "DENV-2": "NC_001474",
    "DENV-3": "NC_001475",
    "DENV-4": "NC_002640",
}


@dataclass(frozen=True)
class Versions:
    """Everything that, if changed, must invalidate cached and stored results."""

    pipeline: str = "dsaudit-0.1.0"
    parser: str = "gbparse-1"
    standard: str = "tak003-donors-v1"   # the curated donor table below
    aligner: str | None = None

    def as_dict(self):
        d = asdict(self)
        if d.get("aligner") is None:
            d.pop("aligner", None)
        return d

    def tag(self) -> str:
        base = f"{self.standard}|{self.pipeline}|{self.parser}"
        return f"{base}|{self.aligner}" if self.aligner else base


DEFAULT_VERSIONS = Versions()

# Documented TAK-003 donors (Huang et al. 2013; see findings.md, Phase 2).
DONORS = {
    "DENV-1": {"strain": "16007", "kind": "wild type"},
    "DENV-2": {"strain": "PDK-53", "kind": "attenuated (VV45R clone)"},
    "DENV-3": {"strain": "16562", "kind": "wild type"},
    "DENV-4": {"strain": "1036", "kind": "wild type"},
}

# Named attenuating passage series only (see phase2_provenance.py for why the
# bare word "passage" must not be used).
PASSAGE_RE = re.compile(r"PDK[-\s]?\d+|PGMK[-\s]?\d+|\bFRhL\b", re.I)
PROPAGATION_RE = re.compile(
    r"passag\w*|cell culture|LLC-MK2|C6/36|Vero|mosquito-\d+", re.I)

# Which vaccine each cited reference accession was used for (Phase 1).
VACCINE_OF = {
    "AF180818": "TAK-003", "U87412": "TAK-003", "U87411": "TAK-003",
    "KU725664": "TAK-003", "KU725665": "TAK-003", "U18429": "TAK-003",
    "KX239894": "CYD-TDV", "KX239895": "CYD-TDV", "KX239896": "CYD-TDV",
    "KX239897": "CYD-TDV", "AF349753": "CYD-TDV",
    "AY145123": "TV003/Butantan", "AY744149": "TV003/Butantan",
    "AY656170": "TV003/Butantan", "AF326827": "TV003/Butantan",
}

# Controls: fetched although no corpus paper cites them as a vaccine reference.
CONTROL_ACCESSIONS = {
    "AF180817": "not used as a vaccine reference by any corpus paper; "
                "fetched because Huang cites it as the DENV-1 donor",
    "KU725663": "not used as a vaccine reference by any corpus paper; "
                "fetched because it is the other KU7256xx DENV-2 deposit",
}

# TAK-003 candidate references per serotype (for the reference-sensitivity
# spread): the accessions the corpus cites as TAK-003, plus the documented donor.
TAK003_CANDIDATES = {
    "DENV-1": ["AF180818", "AF180817"],
    "DENV-2": ["U87412", "KU725664", "U87411"],
    "DENV-3": ["KU725665"],
    "DENV-4": ["U18429"],
}

# Engineered construct substitutions inside E (1-based, within E).
# C-100 (D2/4) is outside the E region and is not covered by this prototype.
ENGINEERED_E = [
    {"construct": "D2/3", "pos": 345, "wt": "H", "engineered": "L",
     "serotype": "DENV-3"},
    {"construct": "D2/4", "pos": 364, "wt": "A", "engineered": "V",
     "serotype": "DENV-4"},
    {"construct": "D2/4", "pos": 447, "wt": "M", "engineered": "L",
     "serotype": "DENV-4"},
]

# E epitope positions, each taken from a corpus paper's own text
# (serotype, 1-based E position, label, PMID).
EPITOPES = [
    ("DENV-1", 52, "1F4", "41762122"),
    ("DENV-1", 155, "1F4 (HMAb)", "37933502"),
    ("DENV-1", 161, "1F4 (HMAb)", "37933502"),
    ("DENV-1", 171, "vaccine-strain comparison", "42135747"),
    ("DENV-2", 71, "mAb-targeted epitope site", "40266131"),
    ("DENV-2", 149, "mAb-targeted epitope site", "40266131"),
    ("DENV-2", 226, "mAb-targeted epitope site", "40266131"),
    ("DENV-2", 83, "vaccine-strain comparison", "42135747"),
    ("DENV-2", 362, "vaccine-strain comparison", "42135747"),
    ("DENV-4", 163, "5H2", "42135747"),
]


def epitope_positions(serotype: str):
    return sorted({p for s, p, _, _ in EPITOPES if s == serotype})

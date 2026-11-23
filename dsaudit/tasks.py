"""Task manifest and task execution.

Three task kinds, all deterministic and independent of each other:

  provenance         one per accession-USE occurrence in the corpus (plus the
                     control accessions). An accession cited by several papers
                     yields several tasks - each paper-specific claim stays a
                     separate audit case even when its metadata is cache-shared.
  reference_profile  one per candidate reference: prepared E region, protein,
                     and the residue held at each engineered position.
  compare            a batch of circulating E regions of one serotype, each
                     compared with every candidate reference of that serotype.

Task ids and logical result keys are derived from the task's inputs plus the
pipeline/standard/parser versions, so re-delivery is idempotent and a version
change can never be mistaken for a repeat.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import time

from .cache import ALIAS_TTL_S, alias_key, meta_key, refbundle_key
from .config import (CONTROL_ACCESSIONS, CORPUS_CSV, EXTRACTED_DIR, REGION,
                     SEROTYPES, VACCINE_OF, Versions)
from .science import (compare_to_reference, engineered_profile,
                      normalise_record, provenance_verdict, split_version,
                      translate)
from .source import Fetched


def _h(*parts) -> str:
    return hashlib.sha1("\x1f".join(map(str, parts)).encode()).hexdigest()


# ------------------------------------------------------------------ dataset
class Dataset:
    """Circulating E regions and candidate references, from the extracted FASTA.

    The prototype consumes the Phase-4 extraction (annotation-free ORF
    projection) as its input; extraction and MAFFT are not distributed here.
    """

    def __init__(self, directory=EXTRACTED_DIR, scale: int = 1,
                 max_seqs: int | None = None):
        self.dir, self.scale, self.max_seqs = directory, scale, max_seqs
        self._cache: dict[str, tuple] = {}
        self._sha: dict[str, str] = {}

    def path(self, serotype):
        return os.path.join(self.dir, f"DENV{serotype[-1]}_{REGION}.fasta")

    def sha(self, serotype) -> str:
        """Content hash of the input FASTA (memoised per process)."""
        if serotype not in self._sha:
            with open(self.path(serotype), "rb") as fh:
                self._sha[serotype] = hashlib.sha256(fh.read()).hexdigest()[:16]
        return self._sha[serotype]

    def load(self, serotype):
        """-> (circulating {id: nt}, references {accession: nt}) in file order."""
        if serotype in self._cache:
            return self._cache[serotype]
        circ, refs = {}, {}
        name, desc, buf = None, "", []

        def flush():
            if name is None:
                return
            seq = "".join(buf).upper()
            (refs if "reference" in desc else circ)[name] = seq

        with open(self.path(serotype), encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line.startswith(">"):
                    flush()
                    head = line[1:].split(None, 1)
                    name, desc, buf = head[0], (head[1] if len(head) > 1
                                                else ""), []
                else:
                    buf.append(line)
            flush()
        if self.max_seqs:
            circ = dict(list(circ.items())[:self.max_seqs])
        self._cache[serotype] = (circ, refs)
        return circ, refs

    def seq_ids(self, serotype):
        """Base ids, replicated `scale` times (replicas are SYNTHETIC)."""
        circ, _ = self.load(serotype)
        ids = list(circ)
        out = list(ids)
        for r in range(1, self.scale):
            out += [f"{i}#r{r}" for i in ids]
        return out

    def seq(self, serotype, seq_id):
        circ, _ = self.load(serotype)
        return circ[seq_id.split("#r")[0]]


# ----------------------------------------------------------------- manifest
def build_manifest(versions: Versions, dataset: Dataset, batch_size: int,
                   kinds=("provenance", "reference_profile", "compare")):
    """Deterministic ordered task list."""
    tasks = []
    if "provenance" in kinds:
        with open(CORPUS_CSV, newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh)
                    if r["use_type"] == "VACCINE REFERENCE"]
        seen = set()
        for r in rows:
            occ = _h(r["pmid"], r["accession"], r["verbatim_sentence"])[:12]
            if occ in seen:
                continue
            seen.add(occ)
            base, _ = split_version(r["accession"])
            tasks.append(_task("provenance", versions, {
                "occurrence_id": occ, "pmid": r["pmid"],
                "accession_cited": r["accession"],
                "used_for": VACCINE_OF.get(base, "UNKNOWN"),
                "control_note": None}))
        for acc, note in CONTROL_ACCESSIONS.items():
            tasks.append(_task("provenance", versions, {
                "occurrence_id": f"control-{acc}", "pmid": "CONTROL",
                "accession_cited": acc,
                "used_for": "NOT USED AS A VACCINE REFERENCE",
                "control_note": note}))

    refs_by_sero = {}
    for s in SEROTYPES:
        _, refs = dataset.load(s)
        refs_by_sero[s] = sorted(refs)

    if "reference_profile" in kinds:
        for s in SEROTYPES:
            for acc in refs_by_sero[s]:
                tasks.append(_task("reference_profile", versions,
                                   {"serotype": s, "accession": acc,
                                    "dataset_sha": dataset.sha(s)}))
    if "compare" in kinds:
        for s in SEROTYPES:
            ids = dataset.seq_ids(s)
            for i in range(0, len(ids), batch_size):
                chunk = ids[i:i + batch_size]
                tasks.append(_task("compare", versions, {
                    "serotype": s, "seq_ids": chunk,
                    "refs": refs_by_sero[s],
                    "dataset_sha": dataset.sha(s)}))
    return tasks


def _task(kind, versions, payload):
    payload = dict(payload, versions=versions.as_dict())
    key = {k: v for k, v in payload.items()}
    return {"task_id": _h(kind, json.dumps(key, sort_keys=True))[:20],
            "kind": kind, "payload": payload}


# ------------------------------------------------------------------ context
class Ctx:
    """What a worker needs to run a task."""

    def __init__(self, source, cache, dataset, worker="w?",
                 inject_every: int = 0):
        self.source, self.cache, self.dataset = source, cache, dataset
        self.worker = worker
        self.inject_every = inject_every      # test hook: transient faults
        self.new_snapshots: list[dict] = []


def record_meta(ctx: Ctx, cited: str, v: Versions):
    """Versioned GenBank metadata, via cache then source.

    Returns (meta, cache_hit). An unversioned citation first resolves through
    the short-lived 'latest' alias; accession.version entries are immutable.
    """
    acc, ver = split_version(cited)
    if ver is None:
        a = ctx.cache.get(alias_key(acc), v)
        if a:
            ver = a["value"]["version"]
    if ver is not None:
        ent = ctx.cache.get(meta_key(f"{acc}.{ver}", v), v)
        if ent:
            return ent["value"], True
    f: Fetched = ctx.source.fetch(cited)
    meta = normalise_record(f.text)
    meta["source_sha256"] = f.sha256
    ctx.new_snapshots.append({
        "accession_version": f.accession_version, "sha256": f.sha256,
        "source_id": f.source_id, "retrieved_at": f.retrieved_at,
        "text": f.text})
    info = {"retrieved_at": f.retrieved_at, "source_id": f.source_id,
            "source_sha256": f.sha256, **v.as_dict()}
    ctx.cache.set(meta_key(f.accession_version, v), meta, info)
    if ver is None:
        ctx.cache.set(alias_key(acc),
                      {"version": f.accession_version.rsplit(".", 1)[1]},
                      info, ttl=ALIAS_TTL_S)
    return meta, False


def reference_bundle(ctx: Ctx, serotype: str, accession: str, v: Versions):
    """Prepared candidate reference (E nt, E protein, engineered residues)."""
    meta, _ = record_meta(ctx, accession, v)
    key = refbundle_key(meta["accession_version"], REGION, v)
    ent = ctx.cache.get(key, v)
    if ent:
        return ent["value"]
    _, refs = ctx.dataset.load(serotype)
    nt = refs[accession]
    aa = translate(nt)
    bundle = {"accession": accession,
              "accession_version": meta["accession_version"],
              "source_sha256": meta["source_sha256"],
              "region": REGION, "nt": nt, "aa": aa,
              "nt_sha256": hashlib.sha256(nt.encode()).hexdigest(),
              "engineered": engineered_profile(serotype, aa)}
    ctx.cache.set(key, bundle, {"built_at": time.time(),
                                "source_sha256": meta["source_sha256"],
                                **v.as_dict()})
    return bundle


# ---------------------------------------------------------------- execution
def execute(task: dict, ctx: Ctx, attempt: int = 1) -> list[dict]:
    """Run one task. Returns result rows {key, kind, data, trace}."""
    p = task["payload"] if isinstance(task["payload"], dict) \
        else json.loads(task["payload"])
    v = Versions(**p["versions"])
    kind = task["kind"]

    if ctx.inject_every and attempt == 1 and \
            int(task["task_id"][:6], 16) % ctx.inject_every == 0:
        from .source import TransientError
        raise TransientError("injected transient fault (first attempt)")

    if kind == "provenance":
        meta, hit = record_meta(ctx, p["accession_cited"], v)
        _, cited_ver = split_version(p["accession_cited"])
        verdict, basis = provenance_verdict(meta, p["used_for"],
                                            p["control_note"])
        data = {
            "occurrence_id": p["occurrence_id"], "pmid": p["pmid"],
            "accession_cited": p["accession_cited"],
            "accession_version": meta["accession_version"],
            "used_for": p["used_for"],
            "serotype_per_record": meta["serotype_per_record"],
            "definition": meta["definition"], "strain": meta["strain"],
            "isolate": meta["isolate"], "note": meta["note"],
            "length_bp": meta["length_bp"], "verdict": verdict,
            "verdict_basis": basis, "source_sha256": meta["source_sha256"],
        }
        key = f"prov|{p['occurrence_id']}|{v.tag()}"
        return [{"key": key, "kind": kind, "data": data,
                 "trace": {"cache_hit": hit, "worker": ctx.worker,
                           "task_id": task["task_id"]}}]

    if kind == "reference_profile":
        b = reference_bundle(ctx, p["serotype"], p["accession"], v)
        data = {"serotype": p["serotype"], "accession": p["accession"],
                "accession_version": b["accession_version"],
                "region": b["region"], "nt_len": len(b["nt"]),
                "aa_len": len(b["aa"]), "nt_sha256": b["nt_sha256"],
                "source_sha256": b["source_sha256"],
                "engineered": b["engineered"]}
        key = f"refprof|{p['accession']}|{v.tag()}"
        return [{"key": key, "kind": kind, "data": data,
                 "trace": {"worker": ctx.worker, "task_id": task["task_id"]}}]

    if kind == "compare":
        s = p["serotype"]
        if ctx.dataset.sha(s) != p["dataset_sha"]:
            from .source import PermanentError
            raise PermanentError(
                f"dataset for {s} changed since submission (stale task)")
        bundles = [reference_bundle(ctx, s, acc, v) for acc in p["refs"]]
        out = []
        for sid in p["seq_ids"]:
            q_nt = ctx.dataset.seq(s, sid)
            q_aa = translate(q_nt)
            for b in bundles:
                data = {"serotype": s, "seq_id": sid,
                        "reference": b["accession"],
                        "reference_version": b["accession_version"],
                        **compare_to_reference(s, q_nt, q_aa, b)}
                out.append({
                    "key": f"cmp|{sid}|{b['accession_version']}|{v.tag()}",
                    "kind": kind, "data": data,
                    "trace": {"worker": ctx.worker,
                              "task_id": task["task_id"]}})
        return out

    raise ValueError(f"unknown task kind {kind!r}")

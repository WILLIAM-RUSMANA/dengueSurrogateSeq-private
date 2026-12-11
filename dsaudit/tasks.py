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
import heapq
import json
import os
import re
import time

from . import cache as _cache_mod
from .cache import ALIAS_TTL_S, alias_key, meta_key, refbundle_key
from .config import (ANCHORS, CONTROL_ACCESSIONS, CORPUS_CSV, EXTRACTED_DIR,
                     REGION, SEROTYPES, VACCINE_OF, Versions)
from .science import (align_batch_keeplength, compare_to_reference,
                      detect_aligner, engineered_profile, normalise_record,
                      provenance_verdict, split_version, translate)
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


def _align_cache_key(seq_sha: str, ref_acc_ver: str, aligner_ver: str,
                     v: Versions) -> str:
    fn = getattr(_cache_mod, "align_key", None)
    if callable(fn):
        return fn(seq_sha, ref_acc_ver, aligner_ver, v)
    return (f"aln:{seq_sha}:{ref_acc_ver}:{aligner_ver}:"
            f"std={v.standard}:pipe={v.pipeline}:parser={v.parser}")


def _cache_get_or_load(cache, key: str, v: Versions, loader,
                       ttl: float | None = None):
    """Call cache.get_or_load(key, v, loader) tolerating both (value, hit) and entry shapes."""
    loaded = False

    def _wrapped():
        nonlocal loaded
        loaded = True
        return loader()

    if ttl is not None:
        try:
            res = cache.get_or_load(key, v, _wrapped, ttl=ttl)
        except TypeError:
            res = cache.get_or_load(key, v, _wrapped)
    else:
        res = cache.get_or_load(key, v, _wrapped)

    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], bool):
        first, hit = res
        if isinstance(first, dict) and {"key", "value", "meta"} <= set(first.keys()):
            return first["value"], hit
        return first, hit
    if isinstance(res, dict) and {"key", "value", "meta"} <= set(res.keys()):
        return res["value"], (not loaded)
    return res, (not loaded)


def build_dag_manifest(
    versions: Versions,
    dataset: Dataset,
    batch_size: int,
    mode: str = "dynamic",
    workers: int = 4,
    include_extract_align: bool = True,
    include_aggregate: bool = True,
    aligner: str = "auto",
    kinds: tuple = ("provenance", "reference_profile", "extract_align",
                    "compare", "aggregate"),
) -> list[dict]:
    """Build the v2 2-stage DAG manifest with dependencies, priorities, partitions, and locality keys.

    Stage 0 (priority=0, depends_on=[]):
      - provenance
      - reference_profile
      - extract_align (when include_extract_align and 'extract_align' in kinds)
    Stage 1 (priority=1, depends_on=[align_tid] if extract_align enabled else []):
      - compare (referencing align_task_id in payload when extract_align enabled)
    Stage 2 (priority=2, depends_on=[all stage 0+1 task_ids]):
      - aggregate (when include_aggregate and 'aggregate' in kinds)
    """
    if mode not in ("dynamic", "static", "static_rr", "sequential"):
        raise ValueError(f"unknown manifest mode {mode!r}")

    _, aligner_ver = detect_aligner(aligner)
    do_align = bool(include_extract_align and "extract_align" in kinds)
    do_agg = bool(include_aggregate and "aggregate" in kinds)

    tasks: list[dict] = []
    # Work units for static/static_rr partitioning: each unit is a list of tasks
    # that must share the same partition (so static workers finish their own DAG chains).
    units: list[list[dict]] = []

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
            t = _task("provenance", versions, {
                "occurrence_id": occ, "pmid": r["pmid"],
                "accession_cited": r["accession"],
                "used_for": VACCINE_OF.get(base, "UNKNOWN"),
                "control_note": None})
            t["depends_on"] = []
            t["priority"] = 0
            t["partition"] = None
            t["locality_key"] = f"acc:{base}"
            tasks.append(t)
            units.append([t])
        for acc, note in CONTROL_ACCESSIONS.items():
            base, _ = split_version(acc)
            t = _task("provenance", versions, {
                "occurrence_id": f"control-{acc}", "pmid": "CONTROL",
                "accession_cited": acc,
                "used_for": "NOT USED AS A VACCINE REFERENCE",
                "control_note": note})
            t["depends_on"] = []
            t["priority"] = 0
            t["partition"] = None
            t["locality_key"] = f"acc:{base}"
            tasks.append(t)
            units.append([t])

    refs_by_sero: dict[str, list[str]] = {}
    for s in SEROTYPES:
        _, refs = dataset.load(s)
        refs_by_sero[s] = sorted(refs)

    if "reference_profile" in kinds:
        for s in SEROTYPES:
            for acc in refs_by_sero[s]:
                t = _task("reference_profile", versions,
                          {"serotype": s, "accession": acc,
                           "dataset_sha": dataset.sha(s)})
                t["depends_on"] = []
                t["priority"] = 0
                t["partition"] = None
                t["locality_key"] = f"sero:{s}"
                tasks.append(t)
                units.append([t])

    # Build extract_align (stage 0) and compare (stage 1) batches
    align_by_batch: dict[tuple[str, int], dict] = {}
    compare_by_batch: dict[tuple[str, int], dict] = {}
    batch_order: list[tuple[str, int]] = []

    if do_align or "compare" in kinds:
        for s in SEROTYPES:
            ids = dataset.seq_ids(s)
            anchor = ANCHORS.get(s)
            if anchor not in refs_by_sero[s] and refs_by_sero[s]:
                anchor = refs_by_sero[s][0]
            for b_idx, i in enumerate(range(0, len(ids), batch_size)):
                chunk = ids[i:i + batch_size]
                key_b = (s, b_idx)
                batch_order.append(key_b)
                if do_align:
                    ta = _task("extract_align", versions, {
                        "serotype": s,
                        "seq_ids": chunk,
                        "refs": refs_by_sero[s],
                        "anchor": anchor,
                        "aligner": aligner,
                        "aligner_version": aligner_ver,
                        "dataset_sha": dataset.sha(s),
                    })
                    ta["depends_on"] = []
                    ta["priority"] = 0
                    ta["partition"] = None
                    ta["locality_key"] = f"sero:{s}"
                    align_by_batch[key_b] = ta
                if "compare" in kinds:
                    cmp_payload = {
                        "serotype": s,
                        "seq_ids": chunk,
                        "refs": refs_by_sero[s],
                        "dataset_sha": dataset.sha(s),
                    }
                    deps: list[str] = []
                    if do_align and key_b in align_by_batch:
                        align_tid = align_by_batch[key_b]["task_id"]
                        cmp_payload["align_task_id"] = align_tid
                        deps = [align_tid]
                    tc = _task("compare", versions, cmp_payload)
                    tc["depends_on"] = deps
                    tc["priority"] = 1
                    tc["partition"] = None
                    tc["locality_key"] = f"sero:{s}"
                    compare_by_batch[key_b] = tc

        # Stage 0 extract_align tasks first, then Stage 1 compare tasks
        for key_b in batch_order:
            if key_b in align_by_batch:
                tasks.append(align_by_batch[key_b])
        for key_b in batch_order:
            if key_b in compare_by_batch:
                tasks.append(compare_by_batch[key_b])
        for key_b in batch_order:
            unit = []
            if key_b in align_by_batch:
                unit.append(align_by_batch[key_b])
            if key_b in compare_by_batch:
                unit.append(compare_by_batch[key_b])
            if unit:
                units.append(unit)

    agg_task = None
    if do_agg:
        upstream_ids = [t["task_id"] for t in tasks]
        run_scope = f"scale={dataset.scale}:max={dataset.max_seqs}:b={batch_size}"
        agg_task = _task("aggregate", versions, {
            "run_scope": run_scope,
            "serotypes": list(SEROTYPES),
            "aligner_version": aligner_ver,
            "n_upstream_tasks": len(upstream_ids),
            "dataset_shas": {s: dataset.sha(s) for s in SEROTYPES},
        })
        agg_task["depends_on"] = upstream_ids
        agg_task["priority"] = 2
        agg_task["partition"] = None
        agg_task["locality_key"] = "global"
        tasks.append(agg_task)

    # Partitioning
    if mode in ("static", "static_rr"):
        w = max(1, int(workers))
        n_units = len(units)
        for idx, unit in enumerate(units):
            part = (idx * w // n_units) if mode == "static" else (idx % w)
            for t in unit:
                t["partition"] = part
        if agg_task is not None:
            agg_task["partition"] = 0

    return tasks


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
    use_sf = hasattr(ctx.cache, "get_or_load") and bool(getattr(ctx.cache, "enabled", False))

    def _fetch_from_source():
        f: Fetched = ctx.source.fetch(cited)
        meta = normalise_record(f.text)
        meta["source_sha256"] = f.sha256
        ctx.new_snapshots.append({
            "accession_version": f.accession_version, "sha256": f.sha256,
            "source_id": f.source_id, "retrieved_at": f.retrieved_at,
            "text": f.text})
        info = {"retrieved_at": f.retrieved_at, "source_id": f.source_id,
                "source_sha256": f.sha256, **v.as_dict()}
        return f, meta, info

    if use_sf:
        if ver is None:
            fetched_meta: list[dict] = []

            def _alias_loader():
                f, meta, info = _fetch_from_source()
                ctx.cache.set(meta_key(f.accession_version, v), meta, info)
                fetched_meta.append(meta)
                return {"version": f.accession_version.rsplit(".", 1)[1]}, info

            alias_val, _ = _cache_get_or_load(
                ctx.cache, alias_key(acc), v, _alias_loader, ttl=ALIAS_TTL_S)
            if fetched_meta:
                return fetched_meta[0], False
            ver = alias_val["version"]

        mkey = meta_key(f"{acc}.{ver}", v)

        def _meta_loader():
            _f, meta, info = _fetch_from_source()
            return meta, info

        return _cache_get_or_load(ctx.cache, mkey, v, _meta_loader)

    # Standard MemoryCache / NullCache path (100% v1 identical)
    if ver is None:
        a = ctx.cache.get(alias_key(acc), v)
        if a:
            ver = a["value"]["version"]
    if ver is not None:
        ent = ctx.cache.get(meta_key(f"{acc}.{ver}", v), v)
        if ent:
            return ent["value"], True
    f, meta, info = _fetch_from_source()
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

    def _build_bundle():
        _, refs = ctx.dataset.load(serotype)
        nt = refs[accession]
        aa = translate(nt)
        bundle = {"accession": accession,
                  "accession_version": meta["accession_version"],
                  "source_sha256": meta["source_sha256"],
                  "region": REGION, "nt": nt, "aa": aa,
                  "nt_sha256": hashlib.sha256(nt.encode()).hexdigest(),
                  "engineered": engineered_profile(serotype, aa)}
        info = {"built_at": time.time(),
                "source_sha256": meta["source_sha256"],
                **v.as_dict()}
        return bundle, info

    if hasattr(ctx.cache, "get_or_load") and bool(getattr(ctx.cache, "enabled", False)):
        bundle, _ = _cache_get_or_load(ctx.cache, key, v, _build_bundle)
        return bundle

    ent = ctx.cache.get(key, v)
    if ent:
        return ent["value"]
    bundle, info = _build_bundle()
    ctx.cache.set(key, bundle, info)
    return bundle


# ---------------------------------------------------------------- execution
def _resolve_aligned_seqs(p: dict, upstream_outputs: dict | None) -> dict[str, str] | None:
    if not upstream_outputs:
        return None
    align_tid = p.get("align_task_id")
    if align_tid and align_tid in upstream_outputs:
        val = upstream_outputs[align_tid]
        if isinstance(val, dict) and "aligned_seqs" in val:
            return val["aligned_seqs"]
    if "aligned_seqs" in upstream_outputs and isinstance(upstream_outputs["aligned_seqs"], dict):
        return upstream_outputs["aligned_seqs"]
    for val in upstream_outputs.values():
        if isinstance(val, dict) and "aligned_seqs" in val:
            return val["aligned_seqs"]
    return None


def execute_with_outputs(
    task: dict,
    ctx: Ctx,
    attempt: int = 1,
    upstream_outputs: dict | None = None,
) -> tuple[list[dict], dict | None]:
    """Run one task. Returns (result_rows, task_outputs_or_None)."""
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
        return ([{"key": key, "kind": kind, "data": data,
                  "trace": {"cache_hit": hit, "worker": ctx.worker,
                            "task_id": task["task_id"]}}],
                None)

    if kind == "reference_profile":
        b = reference_bundle(ctx, p["serotype"], p["accession"], v)
        data = {"serotype": p["serotype"], "accession": p["accession"],
                "accession_version": b["accession_version"],
                "region": b["region"], "nt_len": len(b["nt"]),
                "aa_len": len(b["aa"]), "nt_sha256": b["nt_sha256"],
                "source_sha256": b["source_sha256"],
                "engineered": b["engineered"]}
        key = f"refprof|{p['accession']}|{v.tag()}"
        return ([{"key": key, "kind": kind, "data": data,
                  "trace": {"worker": ctx.worker, "task_id": task["task_id"]}}],
                None)

    if kind == "extract_align":
        s = p["serotype"]
        if ctx.dataset.sha(s) != p["dataset_sha"]:
            from .source import PermanentError
            raise PermanentError(
                f"dataset for {s} changed since submission (stale task)")
        _, all_refs = ctx.dataset.load(s)
        ref_names = p.get("refs") or sorted(all_refs)
        ref_seqs = {acc: all_refs[acc] for acc in ref_names if acc in all_refs}
        anchor_acc = p.get("anchor") or ANCHORS.get(s)
        if anchor_acc not in ref_seqs:
            anchor_acc = sorted(ref_seqs)[0]
        anchor_meta, _ = record_meta(ctx, anchor_acc, v)
        ref_acc_ver = anchor_meta["accession_version"]

        aligner_pref = p.get("aligner", "auto")
        aligner_kind, detected_ver = detect_aligner(aligner_pref)
        aligner_ver = p.get("aligner_version") or detected_ver
        per_seq = bool(p.get("per_sequence", False))

        cache_enabled = bool(getattr(ctx.cache, "enabled", False))
        use_sf = hasattr(ctx.cache, "get_or_load") and cache_enabled

        aligned_seqs: dict[str, str] = {}
        misses: dict[str, str] = {}
        miss_keys: dict[str, tuple[str, str]] = {}

        for sid in p["seq_ids"]:
            raw_nt = ctx.dataset.seq(s, sid)
            seq_sha = hashlib.sha256(raw_nt.encode()).hexdigest()
            ckey = _align_cache_key(seq_sha, ref_acc_ver, aligner_ver, v)
            if use_sf and (aligner_kind == "biopython_pairwise" or per_seq):
                def _load_one(_sid=sid, _raw=raw_nt, _sha=seq_sha):
                    aln_one = align_batch_keeplength(
                        s, ref_seqs, {_sid: _raw},
                        aligner=aligner_pref, per_sequence=True)[_sid]
                    info = {"built_at": time.time(),
                            "seq_sha256": _sha,
                            "ref_acc_ver": ref_acc_ver,
                            "aligner_version": aligner_ver,
                            **v.as_dict()}
                    return aln_one, info

                aln_nt, _ = _cache_get_or_load(ctx.cache, ckey, v, _load_one)
                aligned_seqs[sid] = aln_nt
            elif cache_enabled:
                ent = ctx.cache.get(ckey, v)
                if ent:
                    aligned_seqs[sid] = ent["value"]
                else:
                    misses[sid] = raw_nt
                    miss_keys[sid] = (ckey, seq_sha)
            else:
                misses[sid] = raw_nt
                miss_keys[sid] = (ckey, seq_sha)

        if misses:
            computed = align_batch_keeplength(
                s, ref_seqs, misses,
                aligner=aligner_pref, per_sequence=per_seq)
            now_ts = time.time()
            for sid, aln_nt in computed.items():
                aligned_seqs[sid] = aln_nt
                if cache_enabled:
                    ckey, seq_sha = miss_keys[sid]
                    ctx.cache.set(ckey, aln_nt, {
                        "built_at": now_ts,
                        "seq_sha256": seq_sha,
                        "ref_acc_ver": ref_acc_ver,
                        "aligner_version": aligner_ver,
                        **v.as_dict(),
                    })

        out_rows = []
        for sid in p["seq_ids"]:
            aln_nt = aligned_seqs[sid]
            data = {
                "serotype": s,
                "seq_id": sid,
                "aligned_sha256": hashlib.sha256(aln_nt.encode()).hexdigest(),
                "aligned_len": len(aln_nt),
                "gap_count": aln_nt.count("-"),
                "aligner_version": aligner_ver,
            }
            out_rows.append({
                "key": f"aln|{sid}|{aligner_ver}|{v.tag()}",
                "kind": kind,
                "data": data,
                "trace": {"worker": ctx.worker, "task_id": task["task_id"]},
            })
        outputs = {
            "aligned_seqs": aligned_seqs,
            "aligner_version": aligner_ver,
        }
        return out_rows, outputs

    if kind == "compare":
        s = p["serotype"]
        if ctx.dataset.sha(s) != p["dataset_sha"]:
            from .source import PermanentError
            raise PermanentError(
                f"dataset for {s} changed since submission (stale task)")
        aligned_map = _resolve_aligned_seqs(p, upstream_outputs)
        # A compare that depends on an extract_align task must use its aligned
        # output. Falling back to the unaligned extracted sequence would write
        # different numbers under the same logical key (audit F2), so a missing
        # upstream output is a transient error: the task is NACKed and retried.
        if p.get("align_task_id"):
            missing = [sid for sid in p["seq_ids"]
                       if aligned_map is None or sid not in aligned_map]
            if missing:
                from .source import TransientError
                raise TransientError(
                    f"aligned input from {p['align_task_id']} missing for "
                    f"{len(missing)} sequence(s) (e.g. {missing[0]}); refusing "
                    f"to fall back to unaligned sequences")
        bundles = [reference_bundle(ctx, s, acc, v) for acc in p["refs"]]
        out = []
        for sid in p["seq_ids"]:
            if aligned_map is not None and sid in aligned_map:
                q_nt = aligned_map[sid]
                q_aa = translate(q_nt.replace("-", ""))
            else:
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
        return out, None

    if kind == "aggregate":
        data = {
            "run_scope": p["run_scope"],
            "n_upstream_tasks": p.get("n_upstream_tasks", 0),
            "serotypes": p.get("serotypes", list(SEROTYPES)),
            "aligner_version": p.get("aligner_version"),
            "versions": v.as_dict(),
        }
        key = f"agg|{p['run_scope']}|{v.tag()}"
        return ([{"key": key, "kind": kind, "data": data,
                  "trace": {"worker": ctx.worker, "task_id": task["task_id"]}}],
                None)

    raise ValueError(f"unknown task kind {kind!r}")


def execute(
    task: dict,
    ctx: Ctx,
    attempt: int = 1,
    upstream_outputs: dict | None = None,
) -> list[dict]:
    """Run one task. Returns result rows {key, kind, data, trace}."""
    rows, _ = execute_with_outputs(task, ctx, attempt=attempt,
                                   upstream_outputs=upstream_outputs)
    return rows


def run_sequential_v2(tasks: list[dict], ctx: Ctx) -> tuple[dict, list[dict]]:
    """Execute a DAG manifest in deterministic topological order sequentially.

    Passes upstream outputs (e.g. extract_align -> compare) and returns
    (results_dict, task_logs).
    """
    by_id: dict[str, dict] = {}
    order_idx: dict[str, int] = {}
    dependents: dict[str, list[str]] = {}
    indeg: dict[str, int] = {}

    for idx, t in enumerate(tasks):
        tid = t["task_id"]
        by_id[tid] = t
        order_idx[tid] = idx
        dependents[tid] = []
        indeg[tid] = 0

    for t in tasks:
        tid = t["task_id"]
        for dep in t.get("depends_on") or []:
            if dep not in by_id:
                raise ValueError(f"task {tid!r} depends on unknown task {dep!r}")
            dependents[dep].append(tid)
            indeg[tid] += 1

    ready: list[tuple[int, int, str]] = []
    for t in tasks:
        tid = t["task_id"]
        if indeg[tid] == 0:
            heapq.heappush(ready, (int(t.get("priority", 0)), order_idx[tid], tid))

    results: dict = {}
    task_logs: list[dict] = []
    outputs_by_id: dict[str, dict] = {}
    executed = 0

    while ready:
        _prio, _idx, tid = heapq.heappop(ready)
        t = by_id[tid]
        deps = t.get("depends_on") or []
        upstream = {d: outputs_by_id[d] for d in deps if d in outputs_by_id}

        st = ctx.cache.stats
        before = st.snapshot()
        req0 = ctx.source.requests
        ctx.new_snapshots = []
        t0 = time.time()
        rows, out = execute_with_outputs(
            t, ctx, attempt=1, upstream_outputs=upstream or None)
        t1 = time.time()
        after = st.snapshot()

        if out is not None:
            outputs_by_id[tid] = out
        for r in rows:
            results[r["key"]] = r["data"]
        task_logs.append({
            "task_id": tid,
            "kind": t["kind"],
            "attempt": 1,
            "started": t0,
            "finished": t1,
            "cache_hits": after[0] - before[0],
            "cache_misses": after[1] - before[1],
            "cache_stale": after[2] - before[2],
            "cache_s": after[4] - before[4],
            "upstream_requests": ctx.source.requests - req0,
        })
        executed += 1

        for nxt in dependents[tid]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                nt = by_id[nxt]
                heapq.heappush(ready, (int(nt.get("priority", 0)), order_idx[nxt], nxt))

    if executed != len(tasks):
        raise ValueError(f"cycle detected in DAG manifest ({executed}/{len(tasks)} executed)")

    return results, task_logs

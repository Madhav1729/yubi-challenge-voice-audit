"""Batch / micro-batch pipeline.

    main process : read line -> json parse -> canonicalise -> dedup by call_id -> shard by borrower_id
    workers      : schema-validate -> lender check -> order by time -> audit -> verdicts
    main process : merge, sort by call_id, write

Invariants owned by this module:
  * Completeness : every input line ends up as exactly one of {verdict, duplicate, quarantine}.
  * Exactly-once : a call_id yields at most one verdict; conflicting duplicates are quarantined
                   (all copies), so the outcome never depends on which copy arrived first.
  * Determinism  : output is sorted by call_id and per-borrower ordinals are computed from
                   (started_at, call_id) order, so results are identical for any worker count
                   or input order.
"""
from __future__ import annotations

import hashlib
import json
import time
import zlib
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import timezone
from pathlib import Path

from pydantic import ValidationError

from .engine import Auditor
from .models import CallRecord, QuarantineRecord, Verdict
from .policy import EffectivePolicy
from .state import DayKey, FrequencyStore

# (line_no, canonical_json, borrower_key)
RawItem = tuple[int, str, str]


@dataclass
class IngestResult:
    items: list[RawItem]
    quarantine: list[QuarantineRecord]
    lines_read: int = 0
    duplicates: int = 0
    ingest_s: float = 0.0


@dataclass
class AuditResult:
    verdicts: list[Verdict]
    quarantine: list[QuarantineRecord]
    lines_read: int
    duplicates: int
    latencies_ns: list[int] = field(default_factory=list)
    wall_s: float = 0.0
    ingest_s: float = 0.0
    audit_s: float = 0.0


def _short_error(e: ValidationError) -> str:
    errs = e.errors()
    first = errs[0]
    loc = ".".join(str(x) for x in first["loc"])
    more = f" (+{len(errs) - 1} more)" if len(errs) > 1 else ""
    return f"schema: {loc}: {first['msg']}{more}"


def ingest_lines(lines) -> IngestResult:
    """Cheap, serial stage: parse, canonicalise and deduplicate. Validation happens in workers."""
    t0 = time.perf_counter()
    by_id: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
    no_id: list[RawItem] = []
    quarantine: list[QuarantineRecord] = []
    n = 0
    for n, raw in enumerate(lines, start=1):
        raw = raw.strip()
        if not raw:  # blank lines are counted and quarantined for traceability
            quarantine.append(QuarantineRecord(line_no=n, call_id=None, reason="blank line"))
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as e:
            quarantine.append(QuarantineRecord(line_no=n, call_id=None, reason=f"invalid json: {e.msg}"))
            continue
        if not isinstance(obj, dict):
            quarantine.append(QuarantineRecord(line_no=n, call_id=None, reason="record is not a JSON object"))
            continue
        canon = json.dumps(obj, sort_keys=True, ensure_ascii=False)
        b = obj.get("borrower_id")
        bkey = b if isinstance(b, str) else ""
        cid = obj.get("call_id")
        if isinstance(cid, str):
            by_id[cid].append((n, canon, bkey, hashlib.blake2b(canon.encode(), digest_size=16).digest()))
        else:
            no_id.append((n, canon, bkey))  # will fail validation in a worker -> quarantined there

    items: list[RawItem] = list(no_id)
    dups = 0
    for cid, copies in by_id.items():
        if len({c[3] for c in copies}) == 1:
            n0, canon, bkey, _ = copies[0]
            items.append((n0, canon, bkey))
            dups += len(copies) - 1
        else:
            for line_no, *_ in copies:
                quarantine.append(QuarantineRecord(line_no=line_no, call_id=cid,
                                                   reason="conflicting duplicate call_id (contents differ)"))
    return IngestResult(items=items, quarantine=quarantine, lines_read=n, duplicates=dups,
                        ingest_s=time.perf_counter() - t0)


def shard_of(borrower_id: str, n_shards: int) -> int:
    # crc32, not hash(): Python's str hash is randomised per process.
    return zlib.crc32(borrower_id.encode()) % n_shards


def validate(item: RawItem, policies: dict[str, EffectivePolicy]) -> CallRecord | QuarantineRecord:
    line_no, canon, _ = item
    try:
        call = CallRecord.model_validate_json(canon)
    except ValidationError as e:
        try:
            cid = json.loads(canon).get("call_id")
        except ValueError:
            cid = None
        return QuarantineRecord(line_no=line_no, call_id=cid if isinstance(cid, str) else None,
                                reason=_short_error(e))
    if call.lender_id not in policies:
        return QuarantineRecord(line_no=line_no, call_id=call.call_id,
                                reason=f"no policy configured for lender {call.lender_id!r}")
    return call


_AUDITOR: Auditor | None = None
_STORE: FrequencyStore | None = None


def _init_worker(policies: dict[str, EffectivePolicy], state_path: str | None) -> None:
    global _AUDITOR, _STORE
    _AUDITOR = Auditor(policies)
    _STORE = FrequencyStore(state_path) if state_path else None


def audit_calls_in_shard(calls: list[CallRecord], auditor: Auditor, store: FrequencyStore | None = None):
    """Audit one shard. All calls of a borrower share a shard, so per-day ordinals are exact
    without cross-process coordination. With a store, ordinals continue from earlier batches.

    Returns (verdicts, latencies_ns, new_state_rows)."""
    ordered = sorted(calls, key=lambda c: (c.started_at.astimezone(timezone.utc), c.call_id))
    known: dict[DayKey, dict[str, int]] = {}
    verdicts, lat, new_rows = [], [], []
    for c in ordered:
        tz = timezone(auditor.policies[c.lender_id].tz)
        key = (c.lender_id, c.borrower_id, c.started_at.astimezone(tz).date().isoformat())
        if key not in known:
            known[key] = store.known(key) if store else {}
        seen = known[key]
        if c.call_id not in seen:
            seen[c.call_id] = len(seen) + 1
            new_rows.append((*key, c.call_id, seen[c.call_id]))
        t0 = time.perf_counter_ns()
        verdicts.append(auditor.audit(c, seen[c.call_id]))
        lat.append(time.perf_counter_ns() - t0)
    return verdicts, lat, new_rows


def process_shard(items: list[RawItem], auditor: Auditor | None = None, store: FrequencyStore | None = None):
    auditor = auditor or _AUDITOR
    store = store or _STORE
    assert auditor is not None
    calls, quarantine = [], []
    for it in items:
        r = validate(it, auditor.policies)
        (calls if isinstance(r, CallRecord) else quarantine).append(r)
    verdicts, lat, new_rows = audit_calls_in_shard(calls, auditor, store)
    return verdicts, quarantine, lat, new_rows


def audit_calls(ingested: IngestResult, policies: dict[str, EffectivePolicy], workers: int = 1,
                state_path: str | Path | None = None) -> AuditResult:
    t0 = time.perf_counter()
    store = FrequencyStore(state_path) if state_path else None
    # More shards than workers balances load; results do not depend on the shard count.
    n_shards = 1 if workers <= 1 else workers * 4
    shards: list[list[RawItem]] = [[] for _ in range(n_shards)]
    for it in ingested.items:
        shards[shard_of(it[2], n_shards)].append(it)

    if workers <= 1:
        results = [process_shard(shards[0], Auditor(policies), store)]
    else:
        init_args = (policies, str(state_path) if state_path else None)
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=init_args) as ex:
            results = list(ex.map(process_shard, shards))

    verdicts: list[Verdict] = []
    quarantine: list[QuarantineRecord] = list(ingested.quarantine)
    latencies: list[int] = []
    new_rows: list = []
    for v, q, lat, rows in results:
        verdicts.extend(v)
        quarantine.extend(q)
        latencies.extend(lat)
        new_rows.extend(rows)
    if store:
        store.record(new_rows)
    verdicts.sort(key=lambda v: v.call_id)
    quarantine.sort(key=lambda q: (q.line_no or 0, q.call_id or ""))
    audit_s = time.perf_counter() - t0
    return AuditResult(verdicts=verdicts, quarantine=quarantine, lines_read=ingested.lines_read,
                       duplicates=ingested.duplicates, latencies_ns=latencies,
                       wall_s=ingested.ingest_s + audit_s, ingest_s=ingested.ingest_s, audit_s=audit_s)


def run_lines(lines, policies: dict[str, EffectivePolicy], workers: int = 1,
              state_path: str | Path | None = None) -> AuditResult:
    return audit_calls(ingest_lines(lines), policies, workers, state_path)


def run_file(input_path: str | Path, policies: dict[str, EffectivePolicy], workers: int = 1,
             state_path: str | Path | None = None) -> AuditResult:
    t0 = time.perf_counter()
    with open(input_path, encoding="utf-8") as fh:
        res = run_lines(fh, policies, workers, state_path)
    res.wall_s = time.perf_counter() - t0
    return res


def write_outputs(res: AuditResult, out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "verdicts.jsonl").open("w", encoding="utf-8") as fh:
        for v in res.verdicts:
            fh.write(json.dumps(v.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n")
    with (out / "quarantine.jsonl").open("w", encoding="utf-8") as fh:
        for q in res.quarantine:
            fh.write(json.dumps(q.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n")

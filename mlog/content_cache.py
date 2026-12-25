"""Layered incremental analysis cache (in-memory LRU, hardened JSON, and optional SQLite)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import (
    IO,
    TYPE_CHECKING,
    Any,
    Callable,
    Literal,
    Optional,
    Union,
)

from . import mlog_registry as _mlog_reg
from .content import MINDUSTRY_VERSION, ContentDef, ContentType, content as _content_db
from .content_dataflow import (
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    ProvenanceKind,
)
from .mlog_registry import (
    ENUM_CLASS_TO_REGISTRY,
    REG_LOOKUP_TYPES,
)

if TYPE_CHECKING:
    from types import TracebackType

    from .content_analyzer import (
        ContentDependency,
        ContentDependencyReport,
        UnknownContentReference,
    )
    from .content_validator import (
        ContentDiagnostic,
        ContentValidationReport,
        DiagnosticSeverity,
    )

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows / exotic platforms
    _fcntl = None  # type: ignore[assignment]

try:
    import msvcrt as _msvcrt
except ImportError:  # pragma: no cover - POSIX
    _msvcrt = None  # type: ignore[assignment]


CACHE_SCHEMA_VERSION = 2
ANALYZER_CACHE_VERSION = "mlog-content-v1"
VALID_CACHE_BACKENDS = ("json", "sqlite")
LOCK_FILENAME = ".mlog_cache.lock"
SQLITE_FILENAME = "cache.sqlite3"

_PROVENANCE_BY_VALUE: dict[str, ProvenanceKind] = {e.value: e for e in ProvenanceKind}
_STATUS_BY_VALUE: dict[str, InferenceStatus] = {e.value: e for e in InferenceStatus}
_CONTENT_TYPE_BY_VALUE: dict[str, ContentType] = {e.value: e for e in ContentType}

_DIR_THREAD_LOCKS_GUARD = threading.Lock()
_DIR_THREAD_LOCKS: dict[str, threading.RLock] = {}
_LOCK_THREAD_LOCAL = threading.local()


def _get_dir_thread_lock(disk_root: Path) -> threading.RLock:
    key = os.path.abspath(str(disk_root))
    with _DIR_THREAD_LOCKS_GUARD:
        lock = _DIR_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DIR_THREAD_LOCKS[key] = lock
        return lock


class _CacheLockTimeoutError(OSError):
    """Raised internally when cross-process cache lock acquisition times out."""


def compute_registry_fingerprint() -> str:
    """Compute a deterministic SHA-256 fingerprint of Mindustry content & registries."""
    h = hashlib.sha256()
    h.update(MINDUSTRY_VERSION.encode("utf-8"))
    h.update(b"|")
    for ct in sorted(ContentType, key=lambda c: c.value):
        col = _content_db.collection(ct)
        for item in col.all(include_hidden=True):
            line = (
                f"{ct.value}:{item.name}:{item.mlog_token or ''}:"
                f"{item.logic_id if item.logic_id is not None else ''}:"
                f"{int(item.hidden)}:{','.join(item.planets)}\n"
            )
            h.update(line.encode("utf-8"))
    for cls_name in sorted(ENUM_CLASS_TO_REGISTRY.keys()):
        reg = ENUM_CLASS_TO_REGISTRY[cls_name]
        tokens = ",".join(e.mlog_token for e in reg.entries)
        h.update(f"enum:{cls_name}:{len(reg.entries)}:{tokens}\n".encode())
    for entry in REG_LOOKUP_TYPES.entries:
        h.update(f"lookup:{entry.mlog_token}\n".encode())
    builtins_count = len(getattr(_mlog_reg, "BUILTIN_CONSTANTS", ()))
    sense_count = len(getattr(_mlog_reg, "SENSEABLE_PROPERTIES", ()))
    sense_priv_count = len(getattr(_mlog_reg, "SENSEABLE_PROPERTIES_PRIVILEGED", ()))
    h.update(
        f"builtins:{builtins_count}:{sense_count}:{sense_priv_count}\n".encode()
    )
    return h.hexdigest()


def hash_source_content(text: str) -> str:
    """Compute SHA-256 hex digest of UTF-8 source text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CacheOptions:
    """Configuration for incremental analysis and validation caching."""

    enabled: bool = True
    persist: bool = False
    cache_dir: Optional[Union[str, Path]] = None
    max_entries: int = 2048
    max_disk_entries: int = 4096
    backend: str = "json"
    lock_timeout: float = 10.0

    def __post_init__(self) -> None:
        if self.backend not in VALID_CACHE_BACKENDS:
            raise ValueError(
                f"Invalid cache backend {self.backend!r}; expected one of {VALID_CACHE_BACKENDS}."
            )
        if self.lock_timeout < 0:
            raise ValueError("lock_timeout must be >= 0.")


@dataclass(frozen=True)
class CacheStats:
    """Statistics for an incremental project analysis or validation run."""

    enabled: bool
    hits: int = 0
    misses: int = 0
    validation_hits: int = 0
    validation_misses: int = 0
    added_files: tuple[str, ...] = ()
    modified_files: tuple[str, ...] = ()
    removed_files: tuple[str, ...] = ()
    unchanged_files: tuple[str, ...] = ()
    total_cached_entries: int = 0
    persisted: bool = False
    backend: str = "memory"
    corrupt_entries_ignored: int = 0
    disk_errors: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "enabled": self.enabled,
            "hits": self.hits,
            "misses": self.misses,
            "validation_hits": self.validation_hits,
            "validation_misses": self.validation_misses,
            "added_files": list(self.added_files),
            "modified_files": list(self.modified_files),
            "removed_files": list(self.removed_files),
            "unchanged_files": list(self.unchanged_files),
            "total_cached_entries": self.total_cached_entries,
            "persisted": self.persisted,
            "backend": self.backend,
            "corrupt_entries_ignored": self.corrupt_entries_ignored,
            "disk_errors": self.disk_errors,
        }


# ---------------------------------------------------------------------------
# Strict schema validation & lossless JSON serialization (no pickle!)
# ---------------------------------------------------------------------------


def _req_str(raw: dict[str, Any], key: str) -> str:
    val = raw.get(key)
    if not isinstance(val, str):
        raise ValueError(f"Expected string for {key!r}")  # noqa: TRY004 - cache corruption contract uses ValueError
    return val


def _opt_str(raw: dict[str, Any], key: str, default: Optional[str] = None) -> Optional[str]:
    if key not in raw or raw[key] is None:
        return default
    val = raw[key]
    if not isinstance(val, str):
        raise ValueError(f"Expected string or null for {key!r}")  # noqa: TRY004 - cache corruption contract uses ValueError
    return val


def _req_int(raw: dict[str, Any], key: str, *, non_negative: bool = False) -> int:
    val = raw.get(key)
    if type(val) is not int:
        raise ValueError(f"Expected int for {key!r}")
    if non_negative and val < 0:
        raise ValueError(f"Expected non-negative int for {key!r}")
    return val


def _opt_int(raw: dict[str, Any], key: str, default: Optional[int] = None) -> Optional[int]:
    if key not in raw or raw[key] is None:
        return default
    val = raw[key]
    if type(val) is not int:
        raise ValueError(f"Expected int or null for {key!r}")
    return val


def _req_bool(raw: dict[str, Any], key: str, default: bool = False) -> bool:
    if key not in raw:
        return default
    val = raw[key]
    if type(val) is not bool:
        raise ValueError(f"Expected bool for {key!r}")
    return val


def _req_dict(val: Any, ctx: str) -> dict[str, Any]:
    if not isinstance(val, dict):
        raise ValueError(f"Expected dict for {ctx}")  # noqa: TRY004 - cache corruption contract uses ValueError
    return val


def _req_list(val: Any, ctx: str) -> list[Any]:
    if not isinstance(val, list):
        raise ValueError(f"Expected list for {ctx}")  # noqa: TRY004 - cache corruption contract uses ValueError
    return val


def _serialize_loc(loc: ContentReferenceLocation) -> dict[str, Any]:
    return loc.to_dict()


def _deserialize_loc(
    raw: Any,
    loc_memo: Optional[dict[tuple[Any, ...], ContentReferenceLocation]] = None,
) -> ContentReferenceLocation:
    if not isinstance(raw, dict):
        raise ValueError("Expected dict for location")  # noqa: TRY004 - cache corruption contract uses ValueError
    fn = raw.get("filename")
    line = raw.get("line")
    col = raw.get("column", 0)
    addr = raw.get("address")
    op = raw.get("opcode")
    ctx = raw.get("context", "")
    eln = raw.get("end_line")
    ecol = raw.get("end_column")
    if (
        not isinstance(fn, str)
        or type(line) is not int
        or line < 0
        or type(col) is not int
        or (addr is not None and type(addr) is not int)
        or (op is not None and not isinstance(op, str))
        or (ctx is not None and not isinstance(ctx, str))
        or (eln is not None and type(eln) is not int)
        or (ecol is not None and type(ecol) is not int)
    ):
        raise ValueError("Invalid location fields")
    ctx_s = ctx if ctx is not None else ""
    if loc_memo is not None:
        lk = (fn, line, col, addr, op, ctx_s, eln, ecol)
        cached = loc_memo.get(lk)
        if cached is not None:
            return cached
        loc = ContentReferenceLocation(fn, line, col, addr, op, ctx_s, eln, ecol)
        loc_memo[lk] = loc
        return loc
    return ContentReferenceLocation(fn, line, col, addr, op, ctx_s, eln, ecol)


def _deserialize_loc_arr(
    arr: Any,
    filenames: list[str],
    loc_memo: dict[tuple[Any, ...], ContentReferenceLocation],
) -> ContentReferenceLocation:
    if not isinstance(arr, list):
        raise ValueError("Expected list for compact location")  # noqa: TRY004 - cache corruption contract uses ValueError
    n = len(arr)
    if n not in (3, 6, 8):
        raise ValueError("Invalid compact location length")
    fn_idx = arr[0]
    line = arr[1]
    col = arr[2]
    if (
        type(fn_idx) is not int
        or fn_idx < 0
        or fn_idx >= len(filenames)
        or type(line) is not int
        or line < 0
        or type(col) is not int
    ):
        raise ValueError("Invalid compact location header")
    if n == 3:
        addr = None
        op = None
        ctx = ""
        eln = None
        ecol = None
    else:
        addr = arr[3]
        op = arr[4]
        ctx = arr[5]
        if (
            (addr is not None and type(addr) is not int)
            or (op is not None and not isinstance(op, str))
            or not isinstance(ctx, str)
        ):
            raise ValueError("Invalid compact location span fields")
        if n == 6:
            eln = None
            ecol = None
        else:
            eln = arr[6]
            ecol = arr[7]
            if (eln is not None and type(eln) is not int) or (
                ecol is not None and type(ecol) is not int
            ):
                raise ValueError("Invalid compact location end span")
    lk = (fn_idx, line, col, addr, op, ctx, eln, ecol)
    cached = loc_memo.get(lk)
    if cached is not None:
        return cached
    loc = ContentReferenceLocation(filenames[fn_idx], line, col, addr, op, ctx, eln, ecol)
    loc_memo[lk] = loc
    return loc


def _serialize_cdef_ref(cdef: ContentDef) -> dict[str, str]:
    return {"category": cdef.content_type.value, "name": cdef.name}


def _deserialize_cdef_ref(
    raw: Any,
    memo: Optional[dict[tuple[str, str], ContentDef]] = None,
) -> ContentDef:
    d = _req_dict(raw, "content_ref")
    cat_s = _req_str(d, "category")
    name = _req_str(d, "name")
    key = (cat_s, name)
    if memo is not None and key in memo:
        return memo[key]
    cat = _CONTENT_TYPE_BY_VALUE.get(cat_s)
    if cat is None:
        raise ValueError(f"Unknown ContentType: {cat_s!r}")
    found = _content_db.collection(cat).get(name)
    if found is None:
        raise ValueError(f"Unknown cached ContentDef: {cat.value}:{name}")
    if memo is not None:
        memo[key] = found
    return found


def _serialize_step_table(
    steps: Any,
) -> tuple[list[dict[str, Any]], list[Optional[int]]]:
    """Deduplicate an ExplanationStep DAG into an indexed JSON node table."""
    table: list[dict[str, Any]] = []
    id_to_idx: dict[int, int] = {}

    def _intern(step: ExplanationStep) -> int:
        sid = id(step)
        existing = id_to_idx.get(sid)
        if existing is not None:
            return existing
        stack: list[tuple[ExplanationStep, bool]] = [(step, False)]
        while stack:
            cur, expanded = stack.pop()
            csid = id(cur)
            if csid in id_to_idx:
                continue
            if not expanded:
                stack.append((cur, True))
                for inp in cur.inputs:
                    if id(inp) not in id_to_idx:
                        stack.append((inp, False))
                for _cand, cstep in cur.candidate_sources:
                    if id(cstep) not in id_to_idx:
                        stack.append((cstep, False))
            else:
                input_ids = [id_to_idx[id(inp)] for inp in cur.inputs]
                cand_ids = [
                    [cand, id_to_idx[id(cstep)]]
                    for cand, cstep in cur.candidate_sources
                ]
                idx = len(table)
                id_to_idx[csid] = idx
                table.append(
                    {
                        "kind": cur.kind.value,
                        "location": _serialize_loc(cur.location),
                        "expression": cur.expression,
                        "detail": cur.detail,
                        "output": cur.output,
                        "reason_code": cur.reason_code,
                        "inputs": input_ids,
                        "candidate_sources": cand_ids,
                    }
                )
        return id_to_idx[sid]

    roots: list[Optional[int]] = [
        _intern(step) if step is not None else None for step in steps
    ]
    return table, roots


def _validate_step_table_dict_fast(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        raise ValueError("Expected list for step_table")  # noqa: TRY004 - cache corruption contract uses ValueError
    for idx, d in enumerate(rows):
        if not isinstance(d, dict):
            raise ValueError("Expected dict for step")  # noqa: TRY004 - cache corruption contract uses ValueError
        kind_s = d.get("kind")
        if not isinstance(kind_s, str) or kind_s not in _PROVENANCE_BY_VALUE:
            raise ValueError(f"Unknown ProvenanceKind: {kind_s!r}")
        if not isinstance(d.get("expression"), str) or not isinstance(d.get("detail"), str):
            raise ValueError("Invalid step expression/detail")  # noqa: TRY004 - cache corruption contract uses ValueError
        raw_inps = d.get("inputs")
        if raw_inps is not None:
            if not isinstance(raw_inps, list):
                raise ValueError("Expected list for step.inputs")
            for inp_idx in raw_inps:
                if type(inp_idx) is not int or inp_idx < 0 or inp_idx >= idx:
                    raise ValueError(f"Invalid step input index: {inp_idx!r}")
        raw_cands = d.get("candidate_sources")
        if raw_cands is not None:
            if not isinstance(raw_cands, list):
                raise ValueError("Expected list for step.candidate_sources")
            for pair in raw_cands:
                if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                    raise ValueError("Invalid candidate_sources entry")
                c_idx = pair[1]
                if type(c_idx) is not int or c_idx < 0 or c_idx >= idx:
                    raise ValueError(f"Invalid candidate step index: {c_idx!r}")
    return rows


class _LazyStepTable:
    """Thread-safe lazy DAG materializer with structural sharing & location interning."""

    __slots__ = ("_built", "_compact_rows", "_dict_rows", "_filenames", "_loc_memo", "_lock", "_prov_bytes")

    def __init__(
        self,
        *,
        prov_bytes: Optional[bytes] = None,
        dict_rows: Optional[list[dict[str, Any]]] = None,
        loc_memo: Optional[dict[tuple[Any, ...], ContentReferenceLocation]] = None,
    ) -> None:
        self._prov_bytes = prov_bytes
        self._compact_rows: Optional[list[list[Any]]] = None
        self._dict_rows = dict_rows
        self._filenames: Optional[list[str]] = None
        self._built: Optional[list[Optional[ExplanationStep]]] = (
            [None] * len(dict_rows) if dict_rows is not None else None
        )
        self._loc_memo: dict[tuple[Any, ...], ContentReferenceLocation] = (
            loc_memo if loc_memo is not None else {}
        )
        self._lock = threading.Lock()

    def _ensure_loaded_locked(self) -> int:
        if self._built is not None:
            return len(self._built)
        if self._prov_bytes is None:
            self._built = []
            return 0
        parsed = json.loads(self._prov_bytes)
        if not isinstance(parsed, dict):
            raise ValueError("Expected dict for compact provenance payload")  # noqa: TRY004 - cache corruption contract uses ValueError
        filenames = parsed.get("filenames")
        steps = parsed.get("steps")
        if not isinstance(filenames, list) or not all(isinstance(f, str) for f in filenames):
            raise ValueError("Invalid provenance filenames table")
        if not isinstance(steps, list):
            raise ValueError("Invalid provenance steps table")  # noqa: TRY004 - cache corruption contract uses ValueError
        for idx, row in enumerate(steps):
            if not isinstance(row, list) or len(row) != 8:
                raise ValueError("Invalid compact provenance row")
            if not isinstance(row[0], str) or row[0] not in _PROVENANCE_BY_VALUE:
                raise ValueError(f"Unknown ProvenanceKind: {row[0]!r}")
            if (
                not isinstance(row[2], str)
                or not isinstance(row[3], str)
                or not isinstance(row[4], str)
                or not isinstance(row[5], str)
                or not isinstance(row[6], list)
                or not isinstance(row[7], list)
            ):
                raise ValueError("Invalid compact provenance step fields")  # noqa: TRY004 - cache corruption contract uses ValueError
            for inp_idx in row[6]:
                if type(inp_idx) is not int or inp_idx < 0 or inp_idx >= idx:
                    raise ValueError(f"Invalid step input index: {inp_idx!r}")
            for pair in row[7]:
                if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                    raise ValueError("Invalid candidate_sources entry")
                c_idx = pair[1]
                if type(c_idx) is not int or c_idx < 0 or c_idx >= idx:
                    raise ValueError(f"Invalid candidate step index: {c_idx!r}")
        self._filenames = filenames
        self._compact_rows = steps
        self._built = [None] * len(steps)
        self._prov_bytes = None
        return len(steps)

    def _build_node_locked(self, idx: int) -> ExplanationStep:
        assert self._built is not None
        cached = self._built[idx]
        if cached is not None:
            return cached

        # Iterative post-order DFS avoids RecursionError on deep alias chains
        stack: list[tuple[int, bool]] = [(idx, False)]
        if self._compact_rows is not None:
            rows = self._compact_rows
            filenames = self._filenames
            assert filenames is not None
            while stack:
                cur, expanded = stack.pop()
                if self._built[cur] is not None:
                    continue
                row = rows[cur]
                if not expanded:
                    stack.append((cur, True))
                    for inp_idx in row[6]:
                        if self._built[inp_idx] is None:
                            stack.append((inp_idx, False))
                    for _cand, c_idx in row[7]:
                        if self._built[c_idx] is None:
                            stack.append((c_idx, False))
                else:
                    inps = tuple(self._built[i] for i in row[6])  # type: ignore[misc]
                    cands = tuple((p[0], self._built[p[1]]) for p in row[7])  # type: ignore[misc]
                    self._built[cur] = ExplanationStep(
                        kind=_PROVENANCE_BY_VALUE[row[0]],
                        location=_deserialize_loc_arr(row[1], filenames, self._loc_memo),
                        expression=row[2],
                        detail=row[3],
                        output=row[4],
                        reason_code=row[5],
                        inputs=inps,  # type: ignore[arg-type]
                        candidate_sources=cands,  # type: ignore[arg-type]
                    )
        else:
            drows = self._dict_rows
            assert drows is not None
            while stack:
                cur, expanded = stack.pop()
                if self._built[cur] is not None:
                    continue
                d = drows[cur]
                raw_inps = d.get("inputs") or ()
                raw_cands = d.get("candidate_sources") or ()
                if not expanded:
                    stack.append((cur, True))
                    for inp_idx in raw_inps:
                        if self._built[inp_idx] is None:
                            stack.append((inp_idx, False))
                    for pair in raw_cands:
                        c_idx = pair[1]
                        if self._built[c_idx] is None:
                            stack.append((c_idx, False))
                else:
                    inps = tuple(self._built[i] for i in raw_inps)  # type: ignore[misc]
                    cands = tuple((pair[0], self._built[pair[1]]) for pair in raw_cands)  # type: ignore[misc]
                    out_s = d.get("output", "")
                    rcode_s = d.get("reason_code", "")
                    if out_s is None:
                        out_s = ""
                    if rcode_s is None:
                        rcode_s = ""
                    if not isinstance(out_s, str) or not isinstance(rcode_s, str):
                        raise ValueError("Invalid step output/reason_code")
                    self._built[cur] = ExplanationStep(
                        kind=_PROVENANCE_BY_VALUE[d["kind"]],
                        location=_deserialize_loc(d.get("location"), self._loc_memo),
                        expression=d["expression"],
                        detail=d["detail"],
                        output=out_s,
                        reason_code=rcode_s,
                        inputs=inps,  # type: ignore[arg-type]
                        candidate_sources=cands,  # type: ignore[arg-type]
                    )
        res = self._built[idx]
        assert res is not None
        return res

    def get_step(self, idx: int) -> ExplanationStep:
        built_ref = self._built
        if built_ref is not None and 0 <= idx < len(built_ref):
            existing = built_ref[idx]
            if existing is not None:
                return existing
        with self._lock:
            n = self._ensure_loaded_locked()
            if idx < 0 or idx >= n:
                raise ValueError(f"Invalid provenance_idx: {idx!r}")
            return self._build_node_locked(idx)


def _deserialize_step_table(table: Any) -> list[ExplanationStep]:
    rows = _validate_step_table_dict_fast(table)
    if not rows:
        return []
    lazy = _LazyStepTable(dict_rows=rows)
    return [lazy.get_step(i) for i in range(len(rows))]


def serialize_dependency_report(rep: ContentDependencyReport) -> dict[str, Any]:
    """Serialize a ContentDependencyReport losslessly to JSON-compatible dict."""
    step_table, root_ids = _serialize_step_table(
        rec.provenance for rec in rep.inference_records
    )
    return {
        "source_kind": rep.source_kind,
        "mindustry_version": rep.mindustry_version,
        "dataflow_enabled": rep.dataflow_enabled,
        "dependencies": [
            {
                "content": _serialize_cdef_ref(dep.content),
                "locations": [_serialize_loc(loc) for loc in dep.locations],
                "count": dep.count,
            }
            for dep in rep.dependencies
        ],
        "unknown_references": [
            {
                "token": unk.token,
                "reason": unk.reason,
                "message": unk.message,
                "locations": [_serialize_loc(loc) for loc in unk.locations],
                "count": unk.count,
                "candidates": [_serialize_cdef_ref(c) for c in unk.candidates],
            }
            for unk in rep.unknown_references
        ],
        "step_table": step_table,
        "inference_records": [
            {
                "expression": rec.expression,
                "status": rec.status.value,
                "location": _serialize_loc(rec.location),
                "resolved": _serialize_cdef_ref(rec.resolved) if rec.resolved is not None else None,
                "candidates": [_serialize_cdef_ref(c) for c in rec.candidates],
                "allowed_types": (
                    [t.value for t in rec.allowed_types]
                    if rec.allowed_types is not None
                    else None
                ),
                "reason": rec.reason,
                "provenance_idx": root_ids[idx],
            }
            for idx, rec in enumerate(rep.inference_records)
        ],
    }


def deserialize_dependency_report(raw: dict[str, Any]) -> ContentDependencyReport:
    """Reconstruct a ContentDependencyReport from validated JSON cache data."""
    from .content_analyzer import (
        ContentDependency,
        ContentDependencyReport,
        UnknownContentReference,
    )

    d = _req_dict(raw, "dependency_report")
    cdef_memo: dict[tuple[str, str], ContentDef] = {}
    loc_memo: dict[tuple[Any, ...], ContentReferenceLocation] = {}

    deps: list[ContentDependency] = []
    for item in _req_list(d.get("dependencies"), "dependencies"):
        d_raw = _req_dict(item, "dependency")
        cdef = _deserialize_cdef_ref(d_raw.get("content"), cdef_memo)
        locs = tuple(
            _deserialize_loc(l, loc_memo)
            for l in _req_list(d_raw.get("locations"), "dependency.locations")
        )
        deps.append(
            ContentDependency(
                content=cdef,
                category=cdef.content_type,
                name=cdef.name,
                logic_id=cdef.logic_id,
                token=cdef.mlog_token,
                locations=locs,
                count=_req_int(d_raw, "count", non_negative=True),
            )
        )

    unks: list[UnknownContentReference] = []
    for item in _req_list(d.get("unknown_references"), "unknown_references"):
        u_raw = _req_dict(item, "unknown_reference")
        locs = tuple(
            _deserialize_loc(l, loc_memo)
            for l in _req_list(u_raw.get("locations"), "unknown.locations")
        )
        cands = tuple(
            _deserialize_cdef_ref(c, cdef_memo)
            for c in _req_list(u_raw.get("candidates", []), "unknown.candidates")
        )
        unks.append(
            UnknownContentReference(
                token=_req_str(u_raw, "token"),
                reason=_req_str(u_raw, "reason"),
                message=_req_str(u_raw, "message"),
                locations=locs,
                count=_req_int(u_raw, "count", non_negative=True),
                candidates=cands,
            )
        )

    raw_steps = d.get("step_table", [])
    validated_steps = _validate_step_table_dict_fast(raw_steps)
    lazy_steps = (
        _LazyStepTable(dict_rows=validated_steps, loc_memo=loc_memo)
        if validated_steps
        else None
    )
    n_steps = len(validated_steps)

    recs: list[ContentInferenceRecord] = []
    for item in _req_list(d.get("inference_records", []), "inference_records"):
        r_raw = _req_dict(item, "inference_record")
        status_s = _req_str(r_raw, "status")
        status = _STATUS_BY_VALUE.get(status_s)
        if status is None:
            raise ValueError(f"Unknown InferenceStatus: {status_s!r}")

        prov_idx = _opt_int(r_raw, "provenance_idx")
        if prov_idx is not None and (prov_idx < 0 or prov_idx >= n_steps):
            raise ValueError(f"Invalid provenance_idx: {prov_idx!r}")

        allowed_raw = r_raw.get("allowed_types")
        allowed_types: Optional[tuple[ContentType, ...]] = None
        if allowed_raw is not None:
            allowed_list = _req_list(allowed_raw, "allowed_types")
            parsed_allowed: list[ContentType] = []
            for t_val in allowed_list:
                if not isinstance(t_val, str) or t_val not in _CONTENT_TYPE_BY_VALUE:
                    raise ValueError(f"Unknown allowed ContentType: {t_val!r}")
                parsed_allowed.append(_CONTENT_TYPE_BY_VALUE[t_val])
            allowed_types = tuple(parsed_allowed)

        res_raw = r_raw.get("resolved")
        recs.append(
            ContentInferenceRecord(
                expression=_req_str(r_raw, "expression"),
                status=status,
                location=_deserialize_loc(r_raw.get("location"), loc_memo),
                resolved=(
                    _deserialize_cdef_ref(res_raw, cdef_memo)
                    if res_raw is not None
                    else None
                ),
                candidates=tuple(
                    _deserialize_cdef_ref(c, cdef_memo)
                    for c in _req_list(r_raw.get("candidates", []), "inference.candidates")
                ),
                allowed_types=allowed_types,
                reason=_opt_str(r_raw, "reason", "") or "",
                provenance=None,
                _lazy_provenance=(
                    (lazy_steps, prov_idx)
                    if prov_idx is not None and lazy_steps is not None
                    else None
                ),
            )
        )

    return ContentDependencyReport(
        source_kind=_req_str(d, "source_kind"),
        mindustry_version=_req_str(d, "mindustry_version"),
        dependencies=tuple(deps),
        unknown_references=tuple(unks),
        inference_records=tuple(recs),
        dataflow_enabled=_req_bool(d, "dataflow_enabled", False),
    )


def _encode_split_analysis_payload(rep: ContentDependencyReport) -> tuple[bytes, bytes]:
    """Encode analysis report into compact core JSON and separate provenance JSON."""
    filenames: list[str] = []
    fn_to_idx: dict[str, int] = {}

    def _fn_idx(fn: str) -> int:
        idx = fn_to_idx.get(fn)
        if idx is None:
            idx = len(filenames)
            fn_to_idx[fn] = idx
            filenames.append(fn)
        return idx

    def _loc_arr(loc: ContentReferenceLocation) -> list[Any]:
        fi = _fn_idx(loc.filename)
        if loc.end_line is None and loc.end_column is None:
            if loc.address is None and loc.opcode is None and not loc.context:
                return [fi, loc.line, loc.column]
            return [fi, loc.line, loc.column, loc.address, loc.opcode, loc.context]
        return [
            fi,
            loc.line,
            loc.column,
            loc.address,
            loc.opcode,
            loc.context,
            loc.end_line,
            loc.end_column,
        ]

    steps_table: list[list[Any]] = []
    id_to_idx: dict[int, int] = {}

    def _intern_step(step: ExplanationStep) -> int:
        sid = id(step)
        existing = id_to_idx.get(sid)
        if existing is not None:
            return existing
        # Iterative post-order interning avoids Python recursion limits on deep chains
        stack: list[tuple[ExplanationStep, bool]] = [(step, False)]
        while stack:
            cur, expanded = stack.pop()
            csid = id(cur)
            if csid in id_to_idx:
                continue
            if not expanded:
                stack.append((cur, True))
                for inp in cur.inputs:
                    if id(inp) not in id_to_idx:
                        stack.append((inp, False))
                for _cand, cstep in cur.candidate_sources:
                    if id(cstep) not in id_to_idx:
                        stack.append((cstep, False))
            else:
                inps = [id_to_idx[id(inp)] for inp in cur.inputs]
                cands = [[cand, id_to_idx[id(cstep)]] for cand, cstep in cur.candidate_sources]
                idx = len(steps_table)
                id_to_idx[csid] = idx
                steps_table.append(
                    [
                        cur.kind.value,
                        _loc_arr(cur.location),
                        cur.expression,
                        cur.detail,
                        cur.output,
                        cur.reason_code,
                        inps,
                        cands,
                    ]
                )
        return id_to_idx[sid]

    root_ids: list[Optional[int]] = [
        _intern_step(rec.provenance) if rec.provenance is not None else None
        for rec in rep.inference_records
    ]

    core_dict = {
        "filenames": filenames,
        "source_kind": rep.source_kind,
        "mindustry_version": rep.mindustry_version,
        "dataflow_enabled": rep.dataflow_enabled,
        "dependencies": [
            [
                dep.content.content_type.value,
                dep.content.name,
                [_loc_arr(loc) for loc in dep.locations],
                dep.count,
            ]
            for dep in rep.dependencies
        ],
        "unknown_references": [
            [
                unk.token,
                unk.reason,
                unk.message,
                [_loc_arr(loc) for loc in unk.locations],
                unk.count,
                [[c.content_type.value, c.name] for c in unk.candidates],
            ]
            for unk in rep.unknown_references
        ],
        "inference_records": [
            [
                rec.expression,
                rec.status.value,
                _loc_arr(rec.location),
                (
                    [rec.resolved.content_type.value, rec.resolved.name]
                    if rec.resolved is not None
                    else None
                ),
                [[c.content_type.value, c.name] for c in rec.candidates],
                (
                    [t.value for t in rec.allowed_types]
                    if rec.allowed_types is not None
                    else None
                ),
                rec.reason,
                root_ids[idx],
            ]
            for idx, rec in enumerate(rep.inference_records)
        ],
    }
    prov_dict = {"filenames": filenames, "steps": steps_table}
    return (
        json.dumps(core_dict, separators=(",", ":")).encode("utf-8"),
        json.dumps(prov_dict, separators=(",", ":")).encode("utf-8"),
    )


def _decode_split_analysis_payload(
    core_bytes: bytes,
    prov_bytes: bytes,
) -> ContentDependencyReport:
    """Decode compact core JSON immediately and defer provenance DAG materialization."""
    from .content_analyzer import (
        ContentDependency,
        ContentDependencyReport,
        UnknownContentReference,
    )

    raw = json.loads(core_bytes)
    if not isinstance(raw, dict):
        raise ValueError("Expected dict for compact core analysis report")  # noqa: TRY004 - cache corruption contract uses ValueError
    filenames = raw.get("filenames")
    if not isinstance(filenames, list) or not all(isinstance(f, str) for f in filenames):
        raise ValueError("Invalid core filenames table")
    source_kind = raw.get("source_kind")
    mindustry_version = raw.get("mindustry_version")
    dataflow_enabled = raw.get("dataflow_enabled")
    if (
        not isinstance(source_kind, str)
        or not isinstance(mindustry_version, str)
        or type(dataflow_enabled) is not bool
    ):
        raise ValueError("Invalid core report header")

    cdef_memo: dict[tuple[str, str], ContentDef] = {}
    loc_memo: dict[tuple[Any, ...], ContentReferenceLocation] = {}

    def _get_cdef(pair: Any) -> ContentDef:
        if (
            not isinstance(pair, list)
            or len(pair) < 2
            or not isinstance(pair[0], str)
            or not isinstance(pair[1], str)
        ):
            raise ValueError("Invalid compact ContentDef ref")
        k = (pair[0], pair[1])
        found = cdef_memo.get(k)
        if found is None:
            ct = _CONTENT_TYPE_BY_VALUE.get(k[0])
            if ct is None:
                raise ValueError(f"Unknown ContentType: {k[0]!r}")
            found = _content_db.collection(ct).get(k[1])
            if found is None:
                raise ValueError(f"Unknown cached ContentDef: {k[0]}:{k[1]}")
            cdef_memo[k] = found
        return found

    raw_deps = raw.get("dependencies")
    if not isinstance(raw_deps, list):
        raise ValueError("Expected list for dependencies")  # noqa: TRY004 - cache corruption contract uses ValueError
    deps: list[ContentDependency] = []
    for d in raw_deps:
        if not isinstance(d, list) or len(d) != 4 or not isinstance(d[2], list):
            raise ValueError("Invalid compact dependency")
        cnt = d[3]
        if type(cnt) is not int or cnt < 0:
            raise ValueError("Invalid compact dependency count")
        cdef = _get_cdef(d)
        deps.append(
            ContentDependency(
                content=cdef,
                category=cdef.content_type,
                name=cdef.name,
                logic_id=cdef.logic_id,
                token=cdef.mlog_token,
                locations=tuple(_deserialize_loc_arr(l, filenames, loc_memo) for l in d[2]),
                count=cnt,
            )
        )

    raw_unks = raw.get("unknown_references")
    if not isinstance(raw_unks, list):
        raise ValueError("Expected list for unknown_references")  # noqa: TRY004 - cache corruption contract uses ValueError
    unks: list[UnknownContentReference] = []
    for u in raw_unks:
        if (
            not isinstance(u, list)
            or len(u) != 6
            or not isinstance(u[0], str)
            or not isinstance(u[1], str)
            or not isinstance(u[2], str)
            or not isinstance(u[3], list)
            or type(u[4]) is not int
            or u[4] < 0
            or not isinstance(u[5], list)
        ):
            raise ValueError("Invalid compact unknown reference")
        unks.append(
            UnknownContentReference(
                token=u[0],
                reason=u[1],
                message=u[2],
                locations=tuple(_deserialize_loc_arr(l, filenames, loc_memo) for l in u[3]),
                count=u[4],
                candidates=tuple(_get_cdef(c) for c in u[5]),
            )
        )

    raw_recs = raw.get("inference_records")
    if not isinstance(raw_recs, list):
        raise ValueError("Expected list for inference_records")  # noqa: TRY004 - cache corruption contract uses ValueError
    lazy_steps = _LazyStepTable(prov_bytes=prov_bytes) if raw_recs else None
    recs: list[ContentInferenceRecord] = []
    for r in raw_recs:
        if (
            not isinstance(r, list)
            or len(r) != 8
            or not isinstance(r[0], str)
            or not isinstance(r[1], str)
            or not isinstance(r[4], list)
            or not isinstance(r[6], str)
        ):
            raise ValueError("Invalid compact inference record")
        status = _STATUS_BY_VALUE.get(r[1])
        if status is None:
            raise ValueError(f"Unknown InferenceStatus: {r[1]!r}")
        allowed_raw = r[5]
        allowed_types: Optional[tuple[ContentType, ...]] = None
        if allowed_raw is not None:
            if not isinstance(allowed_raw, list):
                raise ValueError("Invalid compact allowed_types")
            parsed_allowed: list[ContentType] = []
            for t_val in allowed_raw:
                if not isinstance(t_val, str) or t_val not in _CONTENT_TYPE_BY_VALUE:
                    raise ValueError(f"Unknown allowed ContentType: {t_val!r}")
                parsed_allowed.append(_CONTENT_TYPE_BY_VALUE[t_val])
            allowed_types = tuple(parsed_allowed)
        prov_idx = r[7]
        if prov_idx is not None and (type(prov_idx) is not int or prov_idx < 0):
            raise ValueError(f"Invalid compact provenance_idx: {prov_idx!r}")
        recs.append(
            ContentInferenceRecord(
                expression=r[0],
                status=status,
                location=_deserialize_loc_arr(r[2], filenames, loc_memo),
                resolved=_get_cdef(r[3]) if r[3] is not None else None,
                candidates=tuple(_get_cdef(c) for c in r[4]),
                allowed_types=allowed_types,
                reason=r[6],
                provenance=None,
                _lazy_provenance=(
                    (lazy_steps, prov_idx)
                    if prov_idx is not None and lazy_steps is not None
                    else None
                ),
            )
        )

    return ContentDependencyReport(
        source_kind=source_kind,
        mindustry_version=mindustry_version,
        dependencies=tuple(deps),
        unknown_references=tuple(unks),
        inference_records=tuple(recs),
        dataflow_enabled=dataflow_enabled,
    )


def _serialize_diagnostics_list(
    rep: ContentValidationReport,
) -> list[dict[str, Any]]:
    dep_recs = rep.dependency_report.inference_records
    rec_id_to_idx: dict[int, int] = {id(rec): idx for idx, rec in enumerate(dep_recs)}
    return [
        {
            "code": d.code,
            "severity": d.severity.value,
            "message": d.message,
            "file": d.file,
            "location": _serialize_loc(d.location) if d.location is not None else None,
            "related_contents": list(d.related_contents),
            "suggestion": d.suggestion,
            "inference_indices": [
                rec_id_to_idx[id(ir)]
                for ir in d.inference_records
                if id(ir) in rec_id_to_idx
            ],
        }
        for d in rep.diagnostics
    ]


def _deserialize_diagnostics_list(
    raw_diags: Any,
    dep_report: ContentDependencyReport,
) -> tuple[ContentDiagnostic, ...]:
    from .content_validator import ContentDiagnostic, DiagnosticSeverity

    sev_map: dict[str, DiagnosticSeverity] = {e.value: e for e in DiagnosticSeverity}
    dep_recs = dep_report.inference_records
    diags: list[ContentDiagnostic] = []
    for item in _req_list(raw_diags, "diagnostics"):
        d_raw = _req_dict(item, "diagnostic")
        sev_s = _req_str(d_raw, "severity")
        sev = sev_map.get(sev_s)
        if sev is None:
            raise ValueError(f"Unknown DiagnosticSeverity: {sev_s!r}")

        loc_raw = d_raw.get("location")
        raw_indices = _req_list(d_raw.get("inference_indices", []), "inference_indices")
        linked_list: list[ContentInferenceRecord] = []
        for i in raw_indices:
            if type(i) is not int or i < 0 or i >= len(dep_recs):
                raise ValueError(f"Invalid diagnostic inference index: {i!r}")
            linked_list.append(dep_recs[i])

        raw_related = _req_list(d_raw.get("related_contents", []), "related_contents")
        for rc in raw_related:
            if not isinstance(rc, str):
                raise ValueError("Expected string in related_contents")  # noqa: TRY004 - cache corruption contract uses ValueError

        diags.append(
            ContentDiagnostic(
                code=_req_str(d_raw, "code"),
                severity=sev,
                message=_req_str(d_raw, "message"),
                file=_req_str(d_raw, "file"),
                location=_deserialize_loc(loc_raw) if loc_raw is not None else None,
                related_contents=tuple(raw_related),
                suggestion=_opt_str(d_raw, "suggestion"),
                inference_records=tuple(linked_list),
            )
        )
    return tuple(diags)


def serialize_validation_report(rep: ContentValidationReport) -> dict[str, Any]:
    """Serialize a ContentValidationReport losslessly to JSON-compatible dict."""
    return {
        "source_kind": rep.source_kind,
        "mindustry_version": rep.mindustry_version,
        "filename": rep.filename,
        "dependency_report": serialize_dependency_report(rep.dependency_report),
        "diagnostics": _serialize_diagnostics_list(rep),
    }


def deserialize_validation_report(raw: dict[str, Any]) -> ContentValidationReport:
    """Reconstruct a ContentValidationReport from validated JSON cache data."""
    from .content_validator import ContentValidationReport

    d = _req_dict(raw, "validation_report")
    dep_report = deserialize_dependency_report(
        _req_dict(d.get("dependency_report"), "dependency_report")
    )
    diags = _deserialize_diagnostics_list(d.get("diagnostics"), dep_report)
    return ContentValidationReport(
        source_kind=_req_str(d, "source_kind"),
        mindustry_version=_req_str(d, "mindustry_version"),
        filename=_req_str(d, "filename"),
        dependency_report=dep_report,
        diagnostics=diags,
    )


def _serialize_validation_compact(
    rep: ContentValidationReport,
    analysis_digest: str,
) -> dict[str, Any]:
    """Serialize validation diagnostics referencing an already-cached analysis entry."""
    return {
        "source_kind": rep.source_kind,
        "mindustry_version": rep.mindustry_version,
        "filename": rep.filename,
        "analysis_digest": analysis_digest,
        "inference_count": len(rep.dependency_report.inference_records),
        "diagnostics": _serialize_diagnostics_list(rep),
    }


def _deserialize_validation_compact(
    raw: dict[str, Any],
    dep_report: ContentDependencyReport,
) -> ContentValidationReport:
    from .content_validator import ContentValidationReport

    d = _req_dict(raw, "compact_validation_report")
    inf_count = _req_int(d, "inference_count", non_negative=True)
    if len(dep_report.inference_records) != inf_count:
        raise ValueError("Validation entry inference_count mismatch")
    diags = _deserialize_diagnostics_list(d.get("diagnostics"), dep_report)
    return ContentValidationReport(
        source_kind=_req_str(d, "source_kind"),
        mindustry_version=_req_str(d, "mindustry_version"),
        filename=_req_str(d, "filename"),
        dependency_report=dep_report,
        diagnostics=diags,
    )


# ---------------------------------------------------------------------------
# Integrity checksums & single-pass JSON encoding
# ---------------------------------------------------------------------------


def _entry_checksum(
    kind: str,
    digest: str,
    file_key: str,
    data_bytes: bytes,
) -> str:
    h = hashlib.sha256()
    prefix = (
        f"{CACHE_SCHEMA_VERSION}|{ANALYZER_CACHE_VERSION}|{MINDUSTRY_VERSION}|"
        f"{kind}|{digest}|{file_key}|"
    )
    h.update(prefix.encode("utf-8"))
    h.update(data_bytes)
    return h.hexdigest()


def _snapshot_checksum(
    scope_key: str,
    registry_fingerprint: str,
    files_bytes: bytes,
) -> str:
    h = hashlib.sha256()
    prefix = (
        f"{CACHE_SCHEMA_VERSION}|{ANALYZER_CACHE_VERSION}|{MINDUSTRY_VERSION}|"
        f"{registry_fingerprint}|{scope_key}|"
    )
    h.update(prefix.encode("utf-8"))
    h.update(files_bytes)
    return h.hexdigest()


def _split_entry_checksum(
    kind: str,
    digest: str,
    file_key: str,
    core_bytes: bytes,
    prov_bytes: bytes,
) -> str:
    h = hashlib.sha256()
    prefix = (
        f"{CACHE_SCHEMA_VERSION}|{ANALYZER_CACHE_VERSION}|{MINDUSTRY_VERSION}|"
        f"{kind}|{digest}|{file_key}|split-v1|"
    )
    h.update(prefix.encode("utf-8"))
    h.update(core_bytes)
    h.update(b"|")
    h.update(prov_bytes)
    return h.hexdigest()


def _encode_json_entry(
    kind: str,
    digest: str,
    file_key: str,
    data_dict: dict[str, Any],
) -> bytes:
    data_json = json.dumps(data_dict, separators=(",", ":"))
    data_bytes = data_json.encode("utf-8")
    checksum = _entry_checksum(kind, digest, file_key, data_bytes)
    header = (
        f'{{"schema_version":{CACHE_SCHEMA_VERSION},'
        f'"analyzer_version":{json.dumps(ANALYZER_CACHE_VERSION)},'
        f'"mindustry_version":{json.dumps(MINDUSTRY_VERSION)},'
        f'"kind":{json.dumps(kind)},'
        f'"digest":{json.dumps(digest)},'
        f'"file_key":{json.dumps(file_key)},'
        f'"payload_sha256":"{checksum}",'
        f'"data":'
    ).encode()
    return header + data_bytes + b"}"


def _encode_split_json_entry(
    kind: str,
    digest: str,
    file_key: str,
    core_bytes: bytes,
    prov_bytes: bytes,
) -> bytes:
    checksum = _split_entry_checksum(kind, digest, file_key, core_bytes, prov_bytes)
    header = (
        f'{{"schema_version":{CACHE_SCHEMA_VERSION},'
        f'"analyzer_version":{json.dumps(ANALYZER_CACHE_VERSION)},'
        f'"mindustry_version":{json.dumps(MINDUSTRY_VERSION)},'
        f'"kind":{json.dumps(kind)},'
        f'"digest":{json.dumps(digest)},'
        f'"file_key":{json.dumps(file_key)},'
        f'"encoding":"split-v1",'
        f'"core_len":{len(core_bytes)},'
        f'"prov_len":{len(prov_bytes)},'
        f'"payload_sha256":"{checksum}",'
        f'"core":'
    ).encode()
    return header + core_bytes + b',"prov":' + prov_bytes + b"}"


_DecodedEnvelope = Union[
    tuple[Literal["data"], str, dict[str, Any]],
    tuple[Literal["split-v1"], str, bytes, bytes],
]


def _verify_and_extract_entry_envelope(
    raw_bytes: bytes,
    expected_kind: str,
    expected_digest: str,
) -> Optional[_DecodedEnvelope]:
    # Fast-path for split-v1: parse header only, verify SHA-256 over slices, defer prov JSON parse!
    core_marker = b',"core":'
    pos = raw_bytes.find(core_marker, 0, 1024)
    if pos == -1:
        pos = raw_bytes.find(core_marker)
    if pos != -1:
        try:
            header_obj = json.loads(raw_bytes[:pos] + b"}")
        except (ValueError, RecursionError):
            header_obj = None
        if isinstance(header_obj, dict) and header_obj.get("encoding") == "split-v1":
            if (
                header_obj.get("schema_version") != CACHE_SCHEMA_VERSION
                or header_obj.get("analyzer_version") != ANALYZER_CACHE_VERSION
                or header_obj.get("mindustry_version") != MINDUSTRY_VERSION
                or header_obj.get("kind") != expected_kind
                or header_obj.get("digest") != expected_digest
            ):
                return None
            file_key = header_obj.get("file_key")
            stored_sha = header_obj.get("payload_sha256")
            core_len = header_obj.get("core_len")
            prov_len = header_obj.get("prov_len")
            if (
                not isinstance(file_key, str)
                or not isinstance(stored_sha, str)
                or type(core_len) is not int
                or type(prov_len) is not int
                or core_len < 0
                or prov_len < 0
            ):
                return None
            core_start = pos + len(core_marker)
            core_end = core_start + core_len
            prov_marker = b',"prov":'
            prov_start = core_end + len(prov_marker)
            prov_end = prov_start + prov_len
            if (
                prov_end + 1 == len(raw_bytes)
                and raw_bytes[core_end:prov_start] == prov_marker
                and raw_bytes[-1:] == b"}"
            ):
                core_slice = raw_bytes[core_start:core_end]
                prov_slice = raw_bytes[prov_start:prov_end]
                if (
                    _split_entry_checksum(
                        expected_kind, expected_digest, file_key, core_slice, prov_slice
                    )
                    == stored_sha
                ):
                    return ("split-v1", file_key, core_slice, prov_slice)
                return None

    try:
        payload = json.loads(raw_bytes)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    if (
        payload.get("schema_version") != CACHE_SCHEMA_VERSION
        or payload.get("analyzer_version") != ANALYZER_CACHE_VERSION
        or payload.get("mindustry_version") != MINDUSTRY_VERSION
        or payload.get("kind") != expected_kind
        or payload.get("digest") != expected_digest
    ):
        return None
    file_key = payload.get("file_key")
    stored_sha = payload.get("payload_sha256")
    if not isinstance(file_key, str) or not isinstance(stored_sha, str):
        return None

    if payload.get("encoding") == "split-v1":
        core_obj = payload.get("core")
        prov_obj = payload.get("prov")
        if not isinstance(core_obj, dict) or not isinstance(prov_obj, dict):
            return None
        core_canon = json.dumps(core_obj, separators=(",", ":")).encode("utf-8")
        prov_canon = json.dumps(prov_obj, separators=(",", ":")).encode("utf-8")
        if (
            _split_entry_checksum(
                expected_kind, expected_digest, file_key, core_canon, prov_canon
            )
            == stored_sha
        ):
            return ("split-v1", file_key, core_canon, prov_canon)
        return None

    data = payload.get("data")
    if not isinstance(data, dict):
        return None

    # Fast-path zero-reencode checksum over exact serialized "data":... slice
    marker = b',"data":'
    dpos = raw_bytes.find(marker)
    if dpos != -1 and raw_bytes.endswith(b"}"):
        data_slice = raw_bytes[dpos + len(marker) : -1]
        if _entry_checksum(expected_kind, expected_digest, file_key, data_slice) == stored_sha:
            return ("data", file_key, data)

    # Fallback if JSON was externally reformatted without altering data
    canonical = json.dumps(data, separators=(",", ":")).encode("utf-8")
    if _entry_checksum(expected_kind, expected_digest, file_key, canonical) == stored_sha:
        return ("data", file_key, data)
    return None


# ---------------------------------------------------------------------------
# Atomic writes, managed path guards & cross-process file locking
# ---------------------------------------------------------------------------


def _is_hex_stem(stem: str, length: int) -> bool:
    if len(stem) != length:
        return False
    for ch in stem:
        if ch not in "0123456789abcdef":
            return False
    return True


def _is_managed_tmp_file(name: str) -> bool:
    return name.startswith(".") and ".tmp." in name


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(
        prefix=f".{target.name}.tmp.{os.getpid()}.",
        suffix=".part",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_str)
    try:
        try:
            view = memoryview(data)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise OSError("Short write to temp cache file")
                written += n
        finally:
            os.close(fd)
        for attempt in range(4):
            try:
                os.replace(tmp_path, target)
                break
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.005 * (attempt + 1))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _cleanup_managed_tmp_files(directory: Path) -> None:
    if not directory.is_dir():
        return
    try:
        for child in directory.iterdir():
            if child.is_file() and _is_managed_tmp_file(child.name):
                try:
                    child.unlink()
                except OSError:
                    pass
    except OSError:
        pass


class _CrossProcessLock:
    """Best-effort portable cross-process file lock (flock on POSIX, msvcrt on Windows)."""

    def __init__(self, disk_root: Path, *, exclusive: bool, timeout: float) -> None:
        self.disk_root = disk_root
        self._abs_key = os.path.abspath(str(disk_root))
        self.exclusive = exclusive
        self.timeout = timeout
        self._dir_lock = _get_dir_thread_lock(disk_root)
        self._fp: Optional[Any] = None
        self.locked = False
        self.locking_supported = (_fcntl is not None) or (_msvcrt is not None)
        self._reentrant = False

    def __enter__(self) -> _CrossProcessLock:
        held: Optional[dict[str, tuple[int, bool]]] = getattr(
            _LOCK_THREAD_LOCAL, "held", None
        )
        if held is None:
            held = {}
            _LOCK_THREAD_LOCAL.held = held

        self._dir_lock.acquire()
        if self._abs_key in held:
            depth, is_excl = held[self._abs_key]
            if self.exclusive and not is_excl:
                self._dir_lock.release()
                raise RuntimeError("Cannot upgrade shared cache lock to exclusive in same thread")
            self._reentrant = True
            held[self._abs_key] = (depth + 1, is_excl)
            self.locked = True
            return self

        try:
            self._acquire_os_lock()
        except Exception:
            self._dir_lock.release()
            raise
        held[self._abs_key] = (1, self.exclusive)
        return self

    def __exit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[TracebackType],
    ) -> None:
        held: Optional[dict[str, tuple[int, bool]]] = getattr(_LOCK_THREAD_LOCAL, "held", None)
        try:
            if self._reentrant:
                if held is not None and self._abs_key in held:
                    depth, is_excl = held[self._abs_key]
                    if depth <= 1:
                        held.pop(self._abs_key, None)
                    else:
                        held[self._abs_key] = (depth - 1, is_excl)
            else:
                if held is not None:
                    held.pop(self._abs_key, None)
                self._release_os_lock()
        finally:
            self._dir_lock.release()

    def _acquire_os_lock(self) -> None:
        if not self.locking_supported:
            return
        lock_path = os.path.join(self._abs_key, LOCK_FILENAME)
        fp: Optional[IO[bytes]] = None
        if self.exclusive:
            os.makedirs(self._abs_key, exist_ok=True)
            fp = open(lock_path, "a+b")  # noqa: SIM115 - OS lock fd must stay open until _release_os_lock
        else:
            try:
                fp = open(lock_path, "r+b" if _msvcrt is not None else "rb")  # noqa: SIM115 - OS lock fd must stay open until _release_os_lock
            except FileNotFoundError:
                if not os.path.isdir(self._abs_key):
                    return
                try:
                    fp = open(lock_path, "a+b")  # noqa: SIM115 - OS lock fd must stay open until _release_os_lock
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                        return
                    raise
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                    if _fcntl is not None:
                        try:
                            fp = open(lock_path, "rb")  # noqa: SIM115 - OS lock fd must stay open until _release_os_lock
                        except OSError:
                            return
                    else:
                        return
                else:
                    raise

        self._fp = fp
        fd = fp.fileno()
        deadline = time.monotonic() + max(0.0, self.timeout)
        delay = 0.001

        if _fcntl is not None:
            mode = (_fcntl.LOCK_EX if self.exclusive else _fcntl.LOCK_SH) | _fcntl.LOCK_NB
            while True:
                try:
                    _fcntl.flock(fd, mode)
                    self.locked = True
                    return
                except OSError as exc:
                    if exc.errno in (errno.ENOSYS, errno.ENOLCK, errno.EOPNOTSUPP):
                        self.locking_supported = False
                        self._close_fp()
                        return
                    if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EINTR):
                        self._close_fp()
                        raise
                    if time.monotonic() >= deadline:
                        self._close_fp()
                        raise _CacheLockTimeoutError(
                            f"Timed out waiting for cache lock at {lock_path}"
                        )
                    time.sleep(min(delay, max(0.001, deadline - time.monotonic())))
                    delay = min(0.02, delay * 1.5)

        elif _msvcrt is not None:  # pragma: no cover - Windows only
            if self.exclusive:
                fp.seek(0, os.SEEK_END)
                if fp.tell() == 0:
                    fp.write(b"\0")
                    fp.flush()
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                    self.locked = True
                    return
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                        self._close_fp()
                        raise
                    if time.monotonic() >= deadline:
                        self._close_fp()
                        raise _CacheLockTimeoutError(
                            f"Timed out waiting for cache lock at {lock_path}"
                        )
                    time.sleep(min(delay, max(0.001, deadline - time.monotonic())))
                    delay = min(0.02, delay * 1.5)

    def _close_fp(self) -> None:
        if self._fp is not None:
            try:
                self._fp.close()
            except OSError:
                pass
            self._fp = None

    def _release_os_lock(self) -> None:
        if self._fp is None:
            return
        try:
            if self.locked:
                fd = self._fp.fileno()
                if _fcntl is not None:
                    try:
                        _fcntl.flock(fd, _fcntl.LOCK_UN)
                    except OSError:
                        pass
                elif _msvcrt is not None:  # pragma: no cover - Windows only
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                self.locked = False
        finally:
            self._close_fp()


# ---------------------------------------------------------------------------
# Disk backends: Hardened JSON (default) and optional SQLite WAL
# ---------------------------------------------------------------------------


class _JsonDiskBackend:
    """Atomic, checksum-verified, cross-process locked JSON file backend."""

    def __init__(self, max_disk_entries: int) -> None:
        self.max_disk_entries = max(1, max_disk_entries)

    @staticmethod
    def _entries_dir(disk_root: Path) -> Path:
        return disk_root / "entries"

    @staticmethod
    def _snapshots_dir(disk_root: Path) -> Path:
        return disk_root / "snapshots"

    @staticmethod
    def _entry_path(disk_root: Path, digest: str) -> Path:
        return disk_root / "entries" / f"{digest}.json"

    @staticmethod
    def _snapshot_path(disk_root: Path, scope_key: str) -> Path:
        scope_hash = hashlib.sha256(scope_key.encode("utf-8")).hexdigest()[:24]
        return disk_root / "snapshots" / f"{scope_hash}.json"

    @staticmethod
    def _index_path(disk_root: Path) -> Path:
        return disk_root / "index.json"

    def read_entry_raw(
        self,
        disk_root: Path,
        kind: str,
        digest: str,
    ) -> tuple[Optional[_DecodedEnvelope], bool]:
        """Return (decoded_envelope, was_corrupt)."""
        epath_str = os.path.join(str(disk_root), "entries", f"{digest}.json")
        try:
            with open(epath_str, "rb") as f:
                raw_bytes = f.read()
        except FileNotFoundError:
            return None, False
        except OSError:
            return None, False
        verified = _verify_and_extract_entry_envelope(raw_bytes, kind, digest)
        if verified is None:
            return None, True
        return verified, False

    def _load_or_rebuild_index_locked(self, disk_root: Path) -> dict[str, dict[str, Any]]:
        entries_dir = self._entries_dir(disk_root)
        idx_path = self._index_path(disk_root)
        entries: dict[str, dict[str, Any]] = {}
        needs_rebuild = True

        if idx_path.exists():
            try:
                loaded = json.loads(idx_path.read_bytes())
                if (
                    isinstance(loaded, dict)
                    and loaded.get("schema_version") == CACHE_SCHEMA_VERSION
                    and isinstance(loaded.get("entries"), dict)
                ):
                    raw_entries = loaded["entries"]
                    for dig, meta in raw_entries.items():
                        if (
                            isinstance(dig, str)
                            and _is_hex_stem(dig, 64)
                            and isinstance(meta, dict)
                            and isinstance(meta.get("file_key"), str)
                            and self._entry_path(disk_root, dig).is_file()
                        ):
                            entries[dig] = {"file_key": meta["file_key"]}
                    needs_rebuild = False
            except Exception:  # noqa: BLE001 - corrupt index triggers full directory rebuild
                needs_rebuild = True

        if needs_rebuild and entries_dir.is_dir():
            _cleanup_managed_tmp_files(entries_dir)
            discovered: list[tuple[int, str, str]] = []
            for child in entries_dir.iterdir():
                if not (child.is_file() and child.suffix == ".json" and _is_hex_stem(child.stem, 64)):
                    continue
                try:
                    raw_bytes = child.read_bytes()
                    header = json.loads(raw_bytes)
                    if (
                        isinstance(header, dict)
                        and header.get("schema_version") == CACHE_SCHEMA_VERSION
                        and header.get("digest") == child.stem
                        and isinstance(header.get("kind"), str)
                        and isinstance(header.get("file_key"), str)
                        and _verify_and_extract_entry_envelope(
                            raw_bytes, header["kind"], child.stem
                        )
                        is not None
                    ):
                        mtime_ns = child.stat().st_mtime_ns
                        discovered.append((mtime_ns, child.stem, header["file_key"]))
                    else:
                        child.unlink()
                except Exception:  # noqa: BLE001 - remove unreadable or corrupt entry during rebuild
                    try:
                        child.unlink()
                    except OSError:
                        pass
            discovered.sort(key=lambda t: t[0])
            for _mt, dig, fkey in discovered:
                entries[dig] = {"file_key": fkey}

        return entries

    def write_batch_locked(
        self,
        disk_root: Path,
        pending_entries: list[tuple[str, str, str, bytes]],
        pending_snapshots: list[tuple[str, str, dict[str, str]]],
    ) -> None:
        _cleanup_managed_tmp_files(disk_root)
        entries_dir = self._entries_dir(disk_root)
        snapshots_dir = self._snapshots_dir(disk_root)
        if entries_dir.is_dir():
            _cleanup_managed_tmp_files(entries_dir)
        if snapshots_dir.is_dir():
            _cleanup_managed_tmp_files(snapshots_dir)

        if pending_entries:
            entries_dir.mkdir(parents=True, exist_ok=True)
            index_entries = self._load_or_rebuild_index_locked(disk_root)

            # Deduplicate keeping last write order, and cap to max_disk_entries
            ordered_pending: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
            for _kind, digest, file_key, encoded in pending_entries:
                ordered_pending[digest] = (file_key, encoded)
                ordered_pending.move_to_end(digest)
            while len(ordered_pending) > self.max_disk_entries:
                ordered_pending.popitem(last=False)

            for digest, (file_key, encoded) in ordered_pending.items():
                epath = self._entry_path(disk_root, digest)
                _atomic_write_bytes(epath, encoded)
                index_entries.pop(digest, None)
                index_entries[digest] = {"file_key": file_key}

            while len(index_entries) > self.max_disk_entries:
                oldest_digest = next(iter(index_entries))
                index_entries.pop(oldest_digest, None)
                victim = self._entry_path(disk_root, oldest_digest)
                if victim.exists():
                    try:
                        victim.unlink()
                    except OSError:
                        pass

            idx_bytes = json.dumps(
                {"schema_version": CACHE_SCHEMA_VERSION, "entries": index_entries},
                separators=(",", ":"),
            ).encode("utf-8")
            _atomic_write_bytes(self._index_path(disk_root), idx_bytes)

        for scope_key, reg_fp, files_map in pending_snapshots:
            self.write_snapshot_locked(disk_root, scope_key, reg_fp, files_map)

    def read_snapshot(
        self,
        disk_root: Path,
        scope_key: str,
        registry_fingerprint: str,
    ) -> tuple[Optional[dict[str, str]], bool]:
        spath = self._snapshot_path(disk_root, scope_key)
        try:
            raw_bytes = spath.read_bytes()
        except FileNotFoundError:
            return None, False
        except OSError:
            return None, False
        try:
            data = json.loads(raw_bytes)
        except (ValueError, RecursionError):
            return None, True
        if not isinstance(data, dict):
            return None, True
        if (
            data.get("schema_version") != CACHE_SCHEMA_VERSION
            or data.get("analyzer_version") != ANALYZER_CACHE_VERSION
            or data.get("mindustry_version") != MINDUSTRY_VERSION
            or data.get("registry_fingerprint") != registry_fingerprint
            or data.get("scope") != scope_key
        ):
            return None, False
        files_obj = data.get("files")
        stored_sha = data.get("payload_sha256")
        if not isinstance(files_obj, dict) or not isinstance(stored_sha, str):
            return None, True
        for k, v in files_obj.items():
            if not isinstance(k, str) or not isinstance(v, str):
                return None, True
        canonical_files = json.dumps(files_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
        if _snapshot_checksum(scope_key, registry_fingerprint, canonical_files) != stored_sha:
            return None, True
        return dict(files_obj), False

    def write_snapshot_locked(
        self,
        disk_root: Path,
        scope_key: str,
        registry_fingerprint: str,
        files_map: dict[str, str],
    ) -> None:
        spath = self._snapshot_path(disk_root, scope_key)
        canonical_files = json.dumps(files_map, separators=(",", ":"), sort_keys=True).encode("utf-8")
        checksum = _snapshot_checksum(scope_key, registry_fingerprint, canonical_files)
        payload = json.dumps(
            {
                "schema_version": CACHE_SCHEMA_VERSION,
                "analyzer_version": ANALYZER_CACHE_VERSION,
                "mindustry_version": MINDUSTRY_VERSION,
                "registry_fingerprint": registry_fingerprint,
                "scope": scope_key,
                "payload_sha256": checksum,
                "files": files_map,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        _atomic_write_bytes(spath, payload)

    def invalidate_locked(self, disk_root: Path, target_key: str) -> int:
        idx_path = self._index_path(disk_root)
        if not idx_path.exists() and not self._entries_dir(disk_root).is_dir():
            return 0
        entries = self._load_or_rebuild_index_locked(disk_root)
        victims = [
            d
            for d, meta in entries.items()
            if meta.get("file_key") == target_key
            or str(meta.get("file_key", "")).endswith("/" + target_key)
        ]
        removed = 0
        for d in victims:
            epath = self._entry_path(disk_root, d)
            try:
                if epath.exists():
                    epath.unlink()
                entries.pop(d, None)
                removed += 1
            except OSError:
                pass
        if victims:
            idx_bytes = json.dumps(
                {"schema_version": CACHE_SCHEMA_VERSION, "entries": entries},
                separators=(",", ":"),
            ).encode("utf-8")
            _atomic_write_bytes(idx_path, idx_bytes)
        return removed

    def clear_locked(self, disk_root: Path) -> None:
        if not disk_root.exists():
            return
        _cleanup_managed_tmp_files(disk_root)
        entries_dir = self._entries_dir(disk_root)
        if entries_dir.is_dir():
            _cleanup_managed_tmp_files(entries_dir)
            for f in entries_dir.iterdir():
                if f.is_file() and f.suffix == ".json" and _is_hex_stem(f.stem, 64):
                    try:
                        f.unlink()
                    except OSError:
                        pass
        snapshots_dir = self._snapshots_dir(disk_root)
        if snapshots_dir.is_dir():
            _cleanup_managed_tmp_files(snapshots_dir)
            for f in snapshots_dir.iterdir():
                if f.is_file() and f.suffix == ".json" and _is_hex_stem(f.stem, 24):
                    try:
                        f.unlink()
                    except OSError:
                        pass
        idx_path = self._index_path(disk_root)
        if idx_path.exists():
            try:
                idx_path.unlink()
            except OSError:
                pass


class _SqliteDiskBackend:
    """Opt-in SQLite WAL cache backend for multi-process concurrency and large projects."""

    def __init__(self, max_disk_entries: int, lock_timeout: float) -> None:
        self.max_disk_entries = max(1, max_disk_entries)
        self.lock_timeout = lock_timeout

    @staticmethod
    def _db_path(disk_root: Path) -> Path:
        return disk_root / SQLITE_FILENAME

    def _connect_ro(self, db_path: Path) -> Optional[sqlite3.Connection]:
        if not db_path.is_file():
            return None
        timeout = max(0.1, self.lock_timeout)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=timeout)
            # Trigger WAL/shm check immediately so read-only directories fall back cleanly.
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            return conn
        except sqlite3.OperationalError:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                conn = None
            try:
                conn = sqlite3.connect(
                    f"file:{db_path}?mode=ro&immutable=1", uri=True, timeout=timeout
                )
                conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                return conn
            except sqlite3.Error:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                return None
        except sqlite3.Error:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            return None

    def _connect_rw(self, disk_root: Path) -> sqlite3.Connection:
        disk_root.mkdir(parents=True, exist_ok=True)
        db_path = self._db_path(disk_root)
        timeout = max(0.1, self.lock_timeout)
        conn = sqlite3.connect(str(db_path), timeout=timeout, isolation_level=None)
        try:
            conn.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            self._ensure_schema(conn)
            return conn
        except Exception:
            conn.close()
            raise

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            existing_ver = row[0] if row is not None else None
            if existing_ver != str(CACHE_SCHEMA_VERSION):
                conn.execute("DROP TABLE IF EXISTS entries")
                conn.execute("DROP TABLE IF EXISTS snapshots")
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                    (str(CACHE_SCHEMA_VERSION),),
                )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    digest TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    file_key TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    data TEXT NOT NULL,
                    last_used INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entries_file_key ON entries(file_key)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_entries_last_used ON entries(last_used)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    scope_hash TEXT PRIMARY KEY,
                    payload_sha256 TEXT NOT NULL,
                    data TEXT NOT NULL
                )
                """
            )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def _reset_corrupt_db(self, disk_root: Path) -> None:
        db_path = self._db_path(disk_root)
        for suffix in ("", "-wal", "-shm", "-journal"):
            p = Path(f"{db_path}{suffix}")
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass

    def read_entry_raw(
        self,
        disk_root: Path,
        kind: str,
        digest: str,
        *,
        conn: Optional[sqlite3.Connection] = None,
    ) -> tuple[Optional[_DecodedEnvelope], bool]:
        own_conn = conn is None
        db_conn = conn if conn is not None else self._connect_ro(self._db_path(disk_root))
        if db_conn is None:
            return None, False
        try:
            row = db_conn.execute(
                "SELECT kind, file_key, payload_sha256, data FROM entries WHERE digest = ?",
                (digest,),
            ).fetchone()
            if row is None:
                return None, False
            row_kind, file_key, stored_sha, data_str = row
            if (
                row_kind != kind
                or not isinstance(file_key, str)
                or not isinstance(stored_sha, str)
                or not isinstance(data_str, str)
            ):
                return None, True
            if "\n" in data_str:
                core_str, _, prov_str = data_str.partition("\n")
                core_bytes = core_str.encode("utf-8")
                prov_bytes = prov_str.encode("utf-8")
                if (
                    _split_entry_checksum(kind, digest, file_key, core_bytes, prov_bytes)
                    != stored_sha
                ):
                    return None, True
                return ("split-v1", file_key, core_bytes, prov_bytes), False
            if _entry_checksum(kind, digest, file_key, data_str.encode("utf-8")) != stored_sha:
                return None, True
            parsed = json.loads(data_str)
            if not isinstance(parsed, dict):
                return None, True
            return ("data", file_key, parsed), False
        except sqlite3.DatabaseError:
            return None, True
        except Exception:  # noqa: BLE001 - treat corrupt sqlite cache row as cache miss
            return None, True
        finally:
            if own_conn:
                try:
                    db_conn.close()
                except sqlite3.Error:
                    pass

    def write_batch_locked(
        self,
        disk_root: Path,
        pending_entries: list[tuple[str, str, str, str, str]],
        pending_snapshots: list[tuple[str, str, dict[str, str]]],
    ) -> None:
        if not pending_entries and not pending_snapshots:
            return
        for attempt in range(2):
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self._connect_rw(disk_root)
                conn.execute("BEGIN IMMEDIATE")
                if pending_entries:
                    now_ns = time.time_ns()
                    rows = [
                        (digest, kind, file_key, sha, data_str, now_ns + idx)
                        for idx, (kind, digest, file_key, sha, data_str) in enumerate(
                            pending_entries[-self.max_disk_entries :]
                        )
                    ]
                    conn.executemany(
                        "INSERT OR REPLACE INTO entries (digest, kind, file_key, payload_sha256, data, last_used) VALUES (?, ?, ?, ?, ?, ?)",
                        rows,
                    )
                    count_row = conn.execute("SELECT COUNT(*) FROM entries").fetchone()
                    total = int(count_row[0]) if count_row is not None else 0
                    excess = total - self.max_disk_entries
                    if excess > 0:
                        conn.execute(
                            "DELETE FROM entries WHERE digest IN (SELECT digest FROM entries ORDER BY last_used ASC LIMIT ?)",
                            (excess,),
                        )
                for scope_key, reg_fp, files_map in pending_snapshots:
                    scope_hash = hashlib.sha256(scope_key.encode("utf-8")).hexdigest()[:24]
                    canonical_files = json.dumps(
                        files_map, separators=(",", ":"), sort_keys=True
                    ).encode("utf-8")
                    snap_sha = _snapshot_checksum(scope_key, reg_fp, canonical_files)
                    snap_json = json.dumps(
                        {
                            "schema_version": CACHE_SCHEMA_VERSION,
                            "analyzer_version": ANALYZER_CACHE_VERSION,
                            "mindustry_version": MINDUSTRY_VERSION,
                            "registry_fingerprint": reg_fp,
                            "scope": scope_key,
                            "files": files_map,
                        },
                        separators=(",", ":"),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO snapshots (scope_hash, payload_sha256, data) VALUES (?, ?, ?)",
                        (scope_hash, snap_sha, snap_json),
                    )
                conn.execute("COMMIT")
                return
            except sqlite3.DatabaseError as exc:
                if conn is not None:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                # OperationalError (readonly/locked/disk full) -> propagate to outer OSError handler;
                # Corrupt DB file -> wipe managed db files and retry once.
                if isinstance(exc, sqlite3.OperationalError) or attempt == 1:
                    raise
                self._reset_corrupt_db(disk_root)
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    def read_snapshot(
        self,
        disk_root: Path,
        scope_key: str,
        registry_fingerprint: str,
    ) -> tuple[Optional[dict[str, str]], bool]:
        conn = self._connect_ro(self._db_path(disk_root))
        if conn is None:
            return None, False
        scope_hash = hashlib.sha256(scope_key.encode("utf-8")).hexdigest()[:24]
        try:
            row = conn.execute(
                "SELECT payload_sha256, data FROM snapshots WHERE scope_hash = ?",
                (scope_hash,),
            ).fetchone()
            if row is None:
                return None, False
            stored_sha, data_str = row
            if not isinstance(stored_sha, str) or not isinstance(data_str, str):
                return None, True
            data = json.loads(data_str)
            if not isinstance(data, dict):
                return None, True
            if (
                data.get("schema_version") != CACHE_SCHEMA_VERSION
                or data.get("analyzer_version") != ANALYZER_CACHE_VERSION
                or data.get("mindustry_version") != MINDUSTRY_VERSION
                or data.get("registry_fingerprint") != registry_fingerprint
                or data.get("scope") != scope_key
            ):
                return None, False
            files_obj = data.get("files")
            if not isinstance(files_obj, dict):
                return None, True
            for k, v in files_obj.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    return None, True
            canonical_files = json.dumps(
                files_obj, separators=(",", ":"), sort_keys=True
            ).encode("utf-8")
            if _snapshot_checksum(scope_key, registry_fingerprint, canonical_files) != stored_sha:
                return None, True
            return dict(files_obj), False
        except sqlite3.DatabaseError:
            return None, True
        except Exception:  # noqa: BLE001 - treat corrupt sqlite snapshot as cache miss
            return None, True
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    def invalidate_locked(self, disk_root: Path, target_key: str) -> int:
        if not self._db_path(disk_root).is_file():
            return 0
        conn = self._connect_rw(disk_root)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "DELETE FROM entries WHERE file_key = ? OR file_key LIKE ?",
                (target_key, f"%/{target_key}"),
            )
            removed = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            conn.execute("COMMIT")
            return removed
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def clear_locked(self, disk_root: Path) -> None:
        db_path = self._db_path(disk_root)
        if not db_path.exists():
            return
        try:
            conn = self._connect_rw(disk_root)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM entries")
                conn.execute("DELETE FROM snapshots")
                conn.execute("COMMIT")
            finally:
                conn.close()
        except sqlite3.DatabaseError:
            self._reset_corrupt_db(disk_root)


# ---------------------------------------------------------------------------
# AnalysisCache (in-memory LRU + hardened persistent backend)
# ---------------------------------------------------------------------------


class AnalysisCache:
    """Two-tier (in-memory LRU + persistent JSON or opt-in SQLite) incremental cache."""

    def __init__(
        self,
        options: Optional[CacheOptions] = None,
        *,
        persist: Optional[bool] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        max_entries: Optional[int] = None,
        max_disk_entries: Optional[int] = None,
        backend: Optional[str] = None,
        lock_timeout: Optional[float] = None,
        registry_fingerprint_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        base = options or CacheOptions()
        self.options = CacheOptions(
            enabled=base.enabled,
            persist=base.persist if persist is None else persist,
            cache_dir=base.cache_dir if cache_dir is None else cache_dir,
            max_entries=base.max_entries if max_entries is None else max_entries,
            max_disk_entries=(
                base.max_disk_entries if max_disk_entries is None else max_disk_entries
            ),
            backend=base.backend if backend is None else backend,
            lock_timeout=base.lock_timeout if lock_timeout is None else lock_timeout,
        )
        self._registry_fp_fn = registry_fingerprint_fn or compute_registry_fingerprint
        self._lock = threading.RLock()
        self._analysis_mem: OrderedDict[str, tuple[str, ContentDependencyReport]] = (
            OrderedDict()
        )
        self._validation_mem: OrderedDict[str, tuple[str, ContentValidationReport]] = (
            OrderedDict()
        )
        self._module_static_mem: OrderedDict[tuple[str, str, str], Any] = OrderedDict()
        self._snapshots: dict[str, dict[str, str]] = {}
        self.last_stats: Optional[CacheStats] = None

        self._json_backend = _JsonDiskBackend(self.options.max_disk_entries)
        self._sqlite_backend = _SqliteDiskBackend(
            self.options.max_disk_entries, self.options.lock_timeout
        )

        # Batch buffering state (guarded by self._lock)
        self._batch_depth = 0
        self._batch_root: Optional[Path] = None
        self._pending_json_entries: list[tuple[str, str, str, bytes]] = []
        self._pending_sqlite_entries: list[tuple[str, str, str, str, str]] = []
        self._pending_snapshots: list[tuple[str, str, dict[str, str]]] = []
        self._sqlite_read_conn: Optional[sqlite3.Connection] = None
        self._sqlite_read_root: Optional[Path] = None

        # Observability counters for graceful degradation
        self._corrupt_ignored = 0
        self._disk_errors = 0
        self.locking_supported: bool = (_fcntl is not None) or (_msvcrt is not None)

    def current_registry_fingerprint(self) -> str:
        return self._registry_fp_fn()

    @property
    def active_backend_name(self) -> str:
        if not self.options.persist:
            return "memory"
        return self.options.backend

    @property
    def corrupt_entries_ignored(self) -> int:
        with self._lock:
            return self._corrupt_ignored

    @property
    def disk_errors(self) -> int:
        with self._lock:
            return self._disk_errors

    def reset_run_counters(self) -> None:
        with self._lock:
            self._corrupt_ignored = 0
            self._disk_errors = 0

    def build_key(
        self,
        *,
        kind: str,
        file_key: str,
        content_hash: str,
        extension: str,
        mode: str,
        dataflow: bool,
        explain: bool,
        registry_fingerprint: str,
        interprocedural: bool = False,
        dependency_fingerprint: str = "",
    ) -> str:
        ip_suffix = ""
        if interprocedural:
            ip_suffix = f"|1|{dependency_fingerprint}" if dependency_fingerprint else "|1"
        raw = (
            f"{CACHE_SCHEMA_VERSION}|{ANALYZER_CACHE_VERSION}|{MINDUSTRY_VERSION}|"
            f"{registry_fingerprint}|{kind}|{file_key}|{extension.lower()}|"
            f"{mode}|{int(dataflow)}|{int(explain)}|{content_hash}{ip_suffix}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _disk_root(self, default_root: Optional[Path] = None) -> Optional[Path]:
        if not self.options.persist:
            return None
        if self.options.cache_dir is not None:
            return Path(self.options.cache_dir)
        if default_root is not None:
            return default_root / ".mlog_cache"
        return Path(".mlog_cache")

    def _close_sqlite_read_conn(self) -> None:
        if self._sqlite_read_conn is not None:
            try:
                self._sqlite_read_conn.close()
            except sqlite3.Error:
                pass
            self._sqlite_read_conn = None
            self._sqlite_read_root = None

    def _get_sqlite_read_conn(self, disk_root: Path) -> Optional[sqlite3.Connection]:
        if self._batch_depth > 0:
            if self._sqlite_read_conn is not None and self._sqlite_read_root == disk_root:
                return self._sqlite_read_conn
            self._close_sqlite_read_conn()
            conn = self._sqlite_backend._connect_ro(
                self._sqlite_backend._db_path(disk_root)
            )
            if conn is not None:
                self._sqlite_read_conn = conn
                self._sqlite_read_root = disk_root
            return conn
        return None

    @contextmanager
    def batch(self, *, default_root: Optional[Path] = None) -> Iterator[None]:
        """Batch disk writes and snapshot updates into a single cross-process transaction."""
        with self._lock:
            self._batch_depth += 1
            if default_root is not None and self._batch_root is None:
                self._batch_root = default_root
        try:
            yield
        except Exception:
            with self._lock:
                self._batch_depth = max(0, self._batch_depth - 1)
                if self._batch_depth == 0:
                    self._pending_json_entries.clear()
                    self._pending_sqlite_entries.clear()
                    self._pending_snapshots.clear()
                    self._batch_root = None
                    self._close_sqlite_read_conn()
            raise
        else:
            with self._lock:
                self._batch_depth = max(0, self._batch_depth - 1)
                if self._batch_depth == 0:
                    flush_root = self._batch_root if self._batch_root is not None else default_root
                    self._batch_root = None
                    self._close_sqlite_read_conn()
                    self._flush_pending_locked(default_root=flush_root)

    def _flush_pending_locked(self, *, default_root: Optional[Path] = None) -> None:
        json_entries = self._pending_json_entries
        sqlite_entries = self._pending_sqlite_entries
        snapshots = self._pending_snapshots
        self._pending_json_entries = []
        self._pending_sqlite_entries = []
        self._pending_snapshots = []

        disk_root = self._disk_root(default_root)
        if disk_root is None:
            return
        if not json_entries and not sqlite_entries and not snapshots:
            return
        try:
            with _CrossProcessLock(
                disk_root, exclusive=True, timeout=self.options.lock_timeout
            ) as lock:
                self.locking_supported = lock.locking_supported
                if self.options.backend == "sqlite":
                    self._sqlite_backend.write_batch_locked(
                        disk_root, sqlite_entries, snapshots
                    )
                else:
                    self._json_backend.write_batch_locked(
                        disk_root, json_entries, snapshots
                    )
        except (OSError, sqlite3.Error):
            self._disk_errors += 1

    def get_snapshot(
        self,
        scope_key: str,
        *,
        default_root: Optional[Path] = None,
        registry_fingerprint: Optional[str] = None,
    ) -> dict[str, str]:
        with self._lock:
            if scope_key in self._snapshots:
                return dict(self._snapshots[scope_key])
            disk_root = self._disk_root(default_root)
            if disk_root is None or not disk_root.exists():
                return {}
            reg_fp = (
                registry_fingerprint
                if registry_fingerprint is not None
                else self.current_registry_fingerprint()
            )
            try:
                with _CrossProcessLock(
                    disk_root, exclusive=False, timeout=self.options.lock_timeout
                ) as lock:
                    self.locking_supported = lock.locking_supported
                    if self.options.backend == "sqlite":
                        snap, corrupt = self._sqlite_backend.read_snapshot(
                            disk_root, scope_key, reg_fp
                        )
                    else:
                        snap, corrupt = self._json_backend.read_snapshot(
                            disk_root, scope_key, reg_fp
                        )
                    if corrupt:
                        self._corrupt_ignored += 1
                    if snap is not None:
                        self._snapshots[scope_key] = snap
                        return dict(snap)
            except (OSError, sqlite3.Error):
                self._disk_errors += 1
            return {}

    def save_snapshot(
        self,
        scope_key: str,
        files_map: dict[str, str],
        *,
        default_root: Optional[Path] = None,
        registry_fingerprint: Optional[str] = None,
    ) -> None:
        with self._lock:
            snap_copy = dict(files_map)
            self._snapshots[scope_key] = snap_copy
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return
            reg_fp = (
                registry_fingerprint
                if registry_fingerprint is not None
                else self.current_registry_fingerprint()
            )
            if self._batch_depth > 0:
                if self._batch_root is None and default_root is not None:
                    self._batch_root = default_root
                self._pending_snapshots.append((scope_key, reg_fp, snap_copy))
                return
            try:
                with _CrossProcessLock(
                    disk_root, exclusive=True, timeout=self.options.lock_timeout
                ) as lock:
                    self.locking_supported = lock.locking_supported
                    if self.options.backend == "sqlite":
                        self._sqlite_backend.write_batch_locked(
                            disk_root, [], [(scope_key, reg_fp, snap_copy)]
                        )
                    else:
                        self._json_backend.write_snapshot_locked(
                            disk_root, scope_key, reg_fp, snap_copy
                        )
            except (OSError, sqlite3.Error):
                self._disk_errors += 1

    def _read_disk_entry_locked(
        self,
        disk_root: Path,
        kind: str,
        digest: str,
    ) -> Optional[_DecodedEnvelope]:
        try:
            with _CrossProcessLock(
                disk_root, exclusive=False, timeout=self.options.lock_timeout
            ) as lock:
                self.locking_supported = lock.locking_supported
                if self.options.backend == "sqlite":
                    conn = self._get_sqlite_read_conn(disk_root)
                    res, corrupt = self._sqlite_backend.read_entry_raw(
                        disk_root, kind, digest, conn=conn
                    )
                else:
                    res, corrupt = self._json_backend.read_entry_raw(
                        disk_root, kind, digest
                    )
                if corrupt:
                    self._corrupt_ignored += 1
                return res
        except (OSError, sqlite3.Error):
            self._disk_errors += 1
            return None

    def get_analysis(
        self,
        digest: str,
        *,
        default_root: Optional[Path] = None,
    ) -> Optional[ContentDependencyReport]:
        if not self.options.enabled:
            return None
        with self._lock:
            if digest in self._analysis_mem:
                self._analysis_mem.move_to_end(digest)
                return self._analysis_mem[digest][1]

            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return None
            loaded = self._read_disk_entry_locked(disk_root, "analysis", digest)
            if loaded is None:
                return None
            try:
                if loaded[0] == "split-v1":
                    _, file_key, core_bytes, prov_bytes = loaded
                    rep = _decode_split_analysis_payload(core_bytes, prov_bytes)
                else:
                    _, file_key, data = loaded
                    rep = deserialize_dependency_report(data)
            except Exception:  # noqa: BLE001 - ignore corrupt cache payload and increment corrupt_ignored
                self._corrupt_ignored += 1
                return None
            self._put_mem_analysis(digest, file_key, rep)
            return rep

    def put_analysis(
        self,
        digest: str,
        file_key: str,
        report: ContentDependencyReport,
        *,
        default_root: Optional[Path] = None,
    ) -> None:
        if not self.options.enabled:
            return
        with self._lock:
            self._put_mem_analysis(digest, file_key, report)
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return
            core_bytes, prov_bytes = _encode_split_analysis_payload(report)
            if self.options.backend == "sqlite":
                data_str = (core_bytes + b"\n" + prov_bytes).decode("utf-8")
                sha = _split_entry_checksum(
                    "analysis", digest, file_key, core_bytes, prov_bytes
                )
                if self._batch_depth > 0:
                    if self._batch_root is None and default_root is not None:
                        self._batch_root = default_root
                    self._pending_sqlite_entries.append(
                        ("analysis", digest, file_key, sha, data_str)
                    )
                    return
                try:
                    with _CrossProcessLock(
                        disk_root, exclusive=True, timeout=self.options.lock_timeout
                    ) as lock:
                        self.locking_supported = lock.locking_supported
                        self._sqlite_backend.write_batch_locked(
                            disk_root, [("analysis", digest, file_key, sha, data_str)], []
                        )
                except (OSError, sqlite3.Error):
                    self._disk_errors += 1
            else:
                encoded = _encode_split_json_entry(
                    "analysis", digest, file_key, core_bytes, prov_bytes
                )
                if self._batch_depth > 0:
                    if self._batch_root is None and default_root is not None:
                        self._batch_root = default_root
                    self._pending_json_entries.append(
                        ("analysis", digest, file_key, encoded)
                    )
                    return
                try:
                    with _CrossProcessLock(
                        disk_root, exclusive=True, timeout=self.options.lock_timeout
                    ) as lock:
                        self.locking_supported = lock.locking_supported
                        self._json_backend.write_batch_locked(
                            disk_root, [("analysis", digest, file_key, encoded)], []
                        )
                except (OSError, sqlite3.Error):
                    self._disk_errors += 1

    def _put_mem_analysis(
        self,
        digest: str,
        file_key: str,
        report: ContentDependencyReport,
    ) -> None:
        self._analysis_mem[digest] = (file_key, report)
        self._analysis_mem.move_to_end(digest)
        while len(self._analysis_mem) > max(1, self.options.max_entries):
            self._analysis_mem.popitem(last=False)

    def get_validation(
        self,
        digest: str,
        *,
        default_root: Optional[Path] = None,
        dependency_report: Optional[ContentDependencyReport] = None,
        analysis_digest: Optional[str] = None,
    ) -> Optional[ContentValidationReport]:
        if not self.options.enabled:
            return None
        with self._lock:
            if digest in self._validation_mem:
                self._validation_mem.move_to_end(digest)
                return self._validation_mem[digest][1]

            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return None
            loaded = self._read_disk_entry_locked(disk_root, "validation", digest)
            if loaded is None or loaded[0] != "data":
                return None
            _, file_key, data = loaded
            try:
                if "analysis_digest" in data:
                    ref_digest = _req_str(data, "analysis_digest")
                    if (
                        dependency_report is not None
                        and analysis_digest is not None
                        and ref_digest == analysis_digest
                    ):
                        dep_rep: Optional[ContentDependencyReport] = dependency_report
                    else:
                        dep_rep = self.get_analysis(ref_digest, default_root=default_root)
                    if dep_rep is None:
                        return None
                    rep = _deserialize_validation_compact(data, dep_rep)
                else:
                    rep = deserialize_validation_report(data)
            except Exception:  # noqa: BLE001 - ignore corrupt cache payload and increment corrupt_ignored
                self._corrupt_ignored += 1
                return None
            self._put_mem_validation(digest, file_key, rep)
            return rep

    def put_validation(
        self,
        digest: str,
        file_key: str,
        report: ContentValidationReport,
        *,
        default_root: Optional[Path] = None,
        analysis_digest: Optional[str] = None,
    ) -> None:
        if not self.options.enabled:
            return
        with self._lock:
            self._put_mem_validation(digest, file_key, report)
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return
            if analysis_digest is not None:
                data_dict = _serialize_validation_compact(report, analysis_digest)
            else:
                data_dict = serialize_validation_report(report)

            if self.options.backend == "sqlite":
                data_str = json.dumps(data_dict, separators=(",", ":"))
                sha = _entry_checksum(
                    "validation", digest, file_key, data_str.encode("utf-8")
                )
                if self._batch_depth > 0:
                    if self._batch_root is None and default_root is not None:
                        self._batch_root = default_root
                    self._pending_sqlite_entries.append(
                        ("validation", digest, file_key, sha, data_str)
                    )
                    return
                try:
                    with _CrossProcessLock(
                        disk_root, exclusive=True, timeout=self.options.lock_timeout
                    ) as lock:
                        self.locking_supported = lock.locking_supported
                        self._sqlite_backend.write_batch_locked(
                            disk_root, [("validation", digest, file_key, sha, data_str)], []
                        )
                except (OSError, sqlite3.Error):
                    self._disk_errors += 1
            else:
                encoded = _encode_json_entry("validation", digest, file_key, data_dict)
                if self._batch_depth > 0:
                    if self._batch_root is None and default_root is not None:
                        self._batch_root = default_root
                    self._pending_json_entries.append(
                        ("validation", digest, file_key, encoded)
                    )
                    return
                try:
                    with _CrossProcessLock(
                        disk_root, exclusive=True, timeout=self.options.lock_timeout
                    ) as lock:
                        self.locking_supported = lock.locking_supported
                        self._json_backend.write_batch_locked(
                            disk_root, [("validation", digest, file_key, encoded)], []
                        )
                except (OSError, sqlite3.Error):
                    self._disk_errors += 1

    def _put_mem_validation(
        self,
        digest: str,
        file_key: str,
        report: ContentValidationReport,
    ) -> None:
        self._validation_mem[digest] = (file_key, report)
        self._validation_mem.move_to_end(digest)
        while len(self._validation_mem) > max(1, self.options.max_entries):
            self._validation_mem.popitem(last=False)

    def get_module_static(
        self,
        rel_path: str,
        mod_rel: str,
        content_hash: str,
    ) -> Optional[Any]:
        """Return cached AST-free local static module summary if enabled."""
        if not self.options.enabled:
            return None
        key = (rel_path, mod_rel, content_hash)
        with self._lock:
            val = self._module_static_mem.get(key)
            if val is not None:
                self._module_static_mem.move_to_end(key)
            return val

    def put_module_static(
        self,
        rel_path: str,
        mod_rel: str,
        content_hash: str,
        data: Any,
    ) -> None:
        """Store an AST-free local static module summary in bounded LRU."""
        if not self.options.enabled:
            return
        key = (rel_path, mod_rel, content_hash)
        cap = max(256, self.options.max_entries)
        with self._lock:
            self._module_static_mem[key] = data
            self._module_static_mem.move_to_end(key)
            while len(self._module_static_mem) > cap:
                self._module_static_mem.popitem(last=False)

    def invalidate(
        self,
        path: Union[str, Path],
        *,
        default_root: Optional[Path] = None,
    ) -> int:
        """Invalidate cached entries associated with *path*; return number removed."""
        target_key = Path(path).as_posix()
        removed = 0
        with self._lock:
            for cache_dict in (self._analysis_mem, self._validation_mem):
                keys_to_del = [
                    k
                    for k, (fkey, _rep) in cache_dict.items()
                    if fkey == target_key or fkey.endswith("/" + target_key)
                ]
                for k in keys_to_del:
                    cache_dict.pop(k, None)
                    removed += 1

            static_keys_to_del = [
                sk
                for sk in self._module_static_mem
                if sk[0] == target_key or sk[0].endswith("/" + target_key)
            ]
            for sk in static_keys_to_del:
                self._module_static_mem.pop(sk, None)

            self._pending_json_entries = [
                e
                for e in self._pending_json_entries
                if not (e[2] == target_key or e[2].endswith("/" + target_key))
            ]
            self._pending_sqlite_entries = [
                e
                for e in self._pending_sqlite_entries
                if not (e[2] == target_key or e[2].endswith("/" + target_key))
            ]

            disk_root = self._disk_root(default_root)
            if disk_root is not None and disk_root.exists():
                self._close_sqlite_read_conn()
                try:
                    with _CrossProcessLock(
                        disk_root, exclusive=True, timeout=self.options.lock_timeout
                    ) as lock:
                        self.locking_supported = lock.locking_supported
                        if self.options.backend == "sqlite":
                            removed += self._sqlite_backend.invalidate_locked(
                                disk_root, target_key
                            )
                        else:
                            removed += self._json_backend.invalidate_locked(
                                disk_root, target_key
                            )
                except (OSError, sqlite3.Error):
                    self._disk_errors += 1
        return removed

    def clear(self, *, default_root: Optional[Path] = None) -> None:
        """Clear all in-memory and managed persistent cache entries."""
        with self._lock:
            self._analysis_mem.clear()
            self._validation_mem.clear()
            self._module_static_mem.clear()
            self._snapshots.clear()
            self._pending_json_entries.clear()
            self._pending_sqlite_entries.clear()
            self._pending_snapshots.clear()
            self.last_stats = None
            self._close_sqlite_read_conn()

            disk_root = self._disk_root(default_root)
            if disk_root is None or not disk_root.exists():
                return
            try:
                with _CrossProcessLock(
                    disk_root, exclusive=True, timeout=self.options.lock_timeout
                ) as lock:
                    self.locking_supported = lock.locking_supported
                    # Clear both managed layouts safely while keeping lockfile intact
                    self._json_backend.clear_locked(disk_root)
                    self._sqlite_backend.clear_locked(disk_root)
            except (OSError, sqlite3.Error):
                self._disk_errors += 1

    @property
    def total_mem_entries(self) -> int:
        with self._lock:
            return len(self._analysis_mem) + len(self._validation_mem)


def resolve_cache_arg(
    cache: Optional[Union[bool, AnalysisCache, CacheOptions]],
) -> Optional[AnalysisCache]:
    """Coerce a *cache* argument into an active AnalysisCache, or None if disabled."""
    if cache is None or cache is False:
        return None
    if cache is True:
        return AnalysisCache(CacheOptions(enabled=True, persist=False))
    if isinstance(cache, CacheOptions):
        return AnalysisCache(cache) if cache.enabled else None
    if isinstance(cache, AnalysisCache):
        return cache if cache.options.enabled else None
    raise TypeError(
        f"Invalid cache argument {cache!r}; expected bool, CacheOptions, or AnalysisCache."
    )


def classify_snapshot_changes(
    prev_files: dict[str, str],
    curr_files: dict[str, str],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Classify added, modified, removed, and unchanged files between snapshots."""
    prev_set = set(prev_files.keys())
    curr_set = set(curr_files.keys())
    added = tuple(sorted(curr_set - prev_set))
    removed = tuple(sorted(prev_set - curr_set))
    modified = tuple(
        sorted(p for p in (curr_set & prev_set) if prev_files[p] != curr_files[p])
    )
    unchanged = tuple(
        sorted(p for p in (curr_set & prev_set) if prev_files[p] == curr_files[p])
    )
    return added, modified, removed, unchanged


__all__ = [
    "ANALYZER_CACHE_VERSION",
    "CACHE_SCHEMA_VERSION",
    "VALID_CACHE_BACKENDS",
    "AnalysisCache",
    "CacheOptions",
    "CacheStats",
    "classify_snapshot_changes",
    "compute_registry_fingerprint",
    "deserialize_dependency_report",
    "deserialize_validation_report",
    "hash_source_content",
    "resolve_cache_arg",
    "serialize_dependency_report",
    "serialize_validation_report",
]

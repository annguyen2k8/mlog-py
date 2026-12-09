"""Layered incremental analysis cache (in-memory & atomic JSON persistent)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from .content import ContentDef, ContentType, MINDUSTRY_VERSION, content as _content_db
from .content_dataflow import (
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    ProvenanceKind,
)
from .mlog_registry import ENUM_CLASS_TO_REGISTRY, REG_LOOKUP_TYPES

if TYPE_CHECKING:
    from .content_analyzer import (
        ContentDependency,
        ContentDependencyReport,
        UnknownContentReference,
    )
    from .content_validator import ContentDiagnostic, ContentValidationReport

CACHE_SCHEMA_VERSION = 1
ANALYZER_CACHE_VERSION = "mlog-content-v1"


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
        h.update(f"enum:{cls_name}:{len(reg.entries)}\n".encode("utf-8"))
    for entry in REG_LOOKUP_TYPES.entries:
        h.update(f"lookup:{entry.mlog_token}\n".encode("utf-8"))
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


@dataclass(frozen=True)
class CacheStats:
    """Statistics for an incremental project analysis or validation run."""

    enabled: bool
    hits: int = 0
    misses: int = 0
    validation_hits: int = 0
    validation_misses: int = 0
    added_files: Tuple[str, ...] = ()
    modified_files: Tuple[str, ...] = ()
    removed_files: Tuple[str, ...] = ()
    unchanged_files: Tuple[str, ...] = ()
    total_cached_entries: int = 0
    persisted: bool = False

    def to_dict(self) -> Dict[str, Any]:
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
        }


# ---------------------------------------------------------------------------
# Safe lossless JSON serialization (no pickle!)
# ---------------------------------------------------------------------------


def _serialize_loc(loc: ContentReferenceLocation) -> Dict[str, Any]:
    return loc.to_dict()


def _deserialize_loc(raw: Dict[str, Any]) -> ContentReferenceLocation:
    return ContentReferenceLocation(
        filename=str(raw["filename"]),
        line=int(raw["line"]),
        column=int(raw.get("column", 0)),
        address=int(raw["address"]) if raw.get("address") is not None else None,
        opcode=str(raw["opcode"]) if raw.get("opcode") is not None else None,
        context=str(raw.get("context", "")),
        end_line=int(raw["end_line"]) if raw.get("end_line") is not None else None,
        end_column=int(raw["end_column"]) if raw.get("end_column") is not None else None,
    )


def _serialize_cdef_ref(cdef: ContentDef) -> Dict[str, str]:
    return {"category": cdef.content_type.value, "name": cdef.name}


def _deserialize_cdef_ref(raw: Dict[str, Any]) -> ContentDef:
    cat = ContentType(str(raw["category"]))
    name = str(raw["name"])
    found = _content_db.collection(cat).get(name)
    if found is None:
        raise ValueError(f"Unknown cached ContentDef: {cat.value}:{name}")
    return found


def _serialize_step_table(
    steps: Iterable[Optional[ExplanationStep]],
) -> Tuple[List[Dict[str, Any]], List[Optional[int]]]:
    """Deduplicate an ExplanationStep DAG into an indexed JSON node table."""
    table: List[Dict[str, Any]] = []
    id_to_idx: Dict[int, int] = {}

    def _intern(step: ExplanationStep) -> int:
        sid = id(step)
        if sid in id_to_idx:
            return id_to_idx[sid]
        input_ids = [_intern(inp) for inp in step.inputs]
        cand_ids = [[cand, _intern(cstep)] for cand, cstep in step.candidate_sources]
        idx = len(table)
        id_to_idx[sid] = idx
        table.append(
            {
                "kind": step.kind.value,
                "location": _serialize_loc(step.location),
                "expression": step.expression,
                "detail": step.detail,
                "output": step.output,
                "reason_code": step.reason_code,
                "inputs": input_ids,
                "candidate_sources": cand_ids,
            }
        )
        return idx

    roots: List[Optional[int]] = [
        _intern(step) if step is not None else None for step in steps
    ]
    return table, roots


def _deserialize_step_table(
    table: List[Dict[str, Any]],
) -> List[ExplanationStep]:
    built: List[ExplanationStep] = []
    for raw in table:
        inps = tuple(built[int(i)] for i in raw.get("inputs", ()))
        cands = tuple(
            (str(pair[0]), built[int(pair[1])])
            for pair in raw.get("candidate_sources", ())
        )
        built.append(
            ExplanationStep(
                kind=ProvenanceKind(str(raw["kind"])),
                location=_deserialize_loc(raw["location"]),
                expression=str(raw["expression"]),
                detail=str(raw["detail"]),
                output=str(raw.get("output", "")),
                reason_code=str(raw.get("reason_code", "")),
                inputs=inps,
                candidate_sources=cands,
            )
        )
    return built


def serialize_dependency_report(rep: "ContentDependencyReport") -> Dict[str, Any]:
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


def deserialize_dependency_report(raw: Dict[str, Any]) -> "ContentDependencyReport":
    """Reconstruct a ContentDependencyReport from validated JSON cache data."""
    from .content_analyzer import (
        ContentDependency,
        ContentDependencyReport,
        UnknownContentReference,
    )

    deps: List[ContentDependency] = []
    for d_raw in raw["dependencies"]:
        cdef = _deserialize_cdef_ref(d_raw["content"])
        locs = tuple(_deserialize_loc(l) for l in d_raw["locations"])
        deps.append(
            ContentDependency(
                content=cdef,
                category=cdef.content_type,
                name=cdef.name,
                logic_id=cdef.logic_id,
                token=cdef.mlog_token,
                locations=locs,
                count=int(d_raw["count"]),
            )
        )

    unks: List[UnknownContentReference] = []
    for u_raw in raw["unknown_references"]:
        locs = tuple(_deserialize_loc(l) for l in u_raw["locations"])
        cands = tuple(_deserialize_cdef_ref(c) for c in u_raw.get("candidates", ()))
        unks.append(
            UnknownContentReference(
                token=str(u_raw["token"]),
                reason=str(u_raw["reason"]),
                message=str(u_raw["message"]),
                locations=locs,
                count=int(u_raw["count"]),
                candidates=cands,
            )
        )

    steps = _deserialize_step_table(raw.get("step_table", []))
    recs: List[ContentInferenceRecord] = []
    for r_raw in raw.get("inference_records", ()):
        prov_idx = r_raw.get("provenance_idx")
        allowed_raw = r_raw.get("allowed_types")
        recs.append(
            ContentInferenceRecord(
                expression=str(r_raw["expression"]),
                status=InferenceStatus(str(r_raw["status"])),
                location=_deserialize_loc(r_raw["location"]),
                resolved=_deserialize_cdef_ref(r_raw["resolved"]) if r_raw.get("resolved") is not None else None,
                candidates=tuple(_deserialize_cdef_ref(c) for c in r_raw.get("candidates", ())),
                allowed_types=(
                    tuple(ContentType(str(t)) for t in allowed_raw)
                    if allowed_raw is not None
                    else None
                ),
                reason=str(r_raw.get("reason", "")),
                provenance=steps[int(prov_idx)] if prov_idx is not None else None,
            )
        )

    return ContentDependencyReport(
        source_kind=str(raw["source_kind"]),
        mindustry_version=str(raw["mindustry_version"]),
        dependencies=tuple(deps),
        unknown_references=tuple(unks),
        inference_records=tuple(recs),
        dataflow_enabled=bool(raw.get("dataflow_enabled", False)),
    )


def serialize_validation_report(rep: "ContentValidationReport") -> Dict[str, Any]:
    """Serialize a ContentValidationReport losslessly to JSON-compatible dict."""
    dep_recs = rep.dependency_report.inference_records
    rec_id_to_idx: Dict[int, int] = {id(rec): idx for idx, rec in enumerate(dep_recs)}
    return {
        "source_kind": rep.source_kind,
        "mindustry_version": rep.mindustry_version,
        "filename": rep.filename,
        "dependency_report": serialize_dependency_report(rep.dependency_report),
        "diagnostics": [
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
        ],
    }


def deserialize_validation_report(raw: Dict[str, Any]) -> "ContentValidationReport":
    """Reconstruct a ContentValidationReport from validated JSON cache data."""
    from .content_validator import (
        ContentDiagnostic,
        ContentValidationReport,
        DiagnosticSeverity,
    )

    dep_report = deserialize_dependency_report(raw["dependency_report"])
    dep_recs = dep_report.inference_records
    diags: List[ContentDiagnostic] = []
    for d_raw in raw["diagnostics"]:
        loc_raw = d_raw.get("location")
        linked = tuple(
            dep_recs[int(i)]
            for i in d_raw.get("inference_indices", ())
            if 0 <= int(i) < len(dep_recs)
        )
        diags.append(
            ContentDiagnostic(
                code=str(d_raw["code"]),
                severity=DiagnosticSeverity(str(d_raw["severity"])),
                message=str(d_raw["message"]),
                file=str(d_raw["file"]),
                location=_deserialize_loc(loc_raw) if loc_raw is not None else None,
                related_contents=tuple(str(x) for x in d_raw.get("related_contents", ())),
                suggestion=str(d_raw["suggestion"]) if d_raw.get("suggestion") is not None else None,
                inference_records=linked,
            )
        )

    return ContentValidationReport(
        source_kind=str(raw["source_kind"]),
        mindustry_version=str(raw["mindustry_version"]),
        filename=str(raw["filename"]),
        dependency_report=dep_report,
        diagnostics=tuple(diags),
    )


# ---------------------------------------------------------------------------
# AnalysisCache (in-memory LRU + optional atomic JSON persistent store)
# ---------------------------------------------------------------------------


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{target.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    tmp_path = target.parent / tmp_name
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"))
            f.flush()
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


class AnalysisCache:
    """Two-tier (in-memory + optional atomic JSON disk) incremental cache."""

    def __init__(
        self,
        options: Optional[CacheOptions] = None,
        *,
        persist: Optional[bool] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        max_entries: Optional[int] = None,
        max_disk_entries: Optional[int] = None,
        registry_fingerprint_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        base = options or CacheOptions()
        self.options = CacheOptions(
            enabled=base.enabled,
            persist=base.persist if persist is None else persist,
            cache_dir=base.cache_dir if cache_dir is None else cache_dir,
            max_entries=base.max_entries if max_entries is None else max_entries,
            max_disk_entries=base.max_disk_entries if max_disk_entries is None else max_disk_entries,
        )
        self._registry_fp_fn = registry_fingerprint_fn or compute_registry_fingerprint
        self._lock = threading.RLock()
        self._analysis_mem: "OrderedDict[str, Tuple[str, ContentDependencyReport]]" = OrderedDict()
        self._validation_mem: "OrderedDict[str, Tuple[str, ContentValidationReport]]" = OrderedDict()
        self._snapshots: Dict[str, Dict[str, str]] = {}
        self.last_stats: Optional[CacheStats] = None

    def current_registry_fingerprint(self) -> str:
        return self._registry_fp_fn()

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
    ) -> str:
        raw = (
            f"{CACHE_SCHEMA_VERSION}|{ANALYZER_CACHE_VERSION}|{MINDUSTRY_VERSION}|"
            f"{registry_fingerprint}|{kind}|{file_key}|{extension.lower()}|"
            f"{mode}|{int(dataflow)}|{int(explain)}|{content_hash}"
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

    def _entry_path(self, disk_root: Path, digest: str) -> Path:
        return disk_root / "entries" / f"{digest}.json"

    def _snapshot_path(self, disk_root: Path, scope_key: str) -> Path:
        scope_hash = hashlib.sha256(scope_key.encode("utf-8")).hexdigest()[:24]
        return disk_root / "snapshots" / f"{scope_hash}.json"

    def _index_path(self, disk_root: Path) -> Path:
        return disk_root / "index.json"

    def _touch_disk_index(self, disk_root: Path, digest: str, file_key: str) -> None:
        idx_path = self._index_path(disk_root)
        entries: Dict[str, Dict[str, Any]] = {}
        if idx_path.exists():
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("schema_version") == CACHE_SCHEMA_VERSION:
                    raw_entries = loaded.get("entries", {})
                    if isinstance(raw_entries, dict):
                        entries = raw_entries
            except Exception:
                entries = {}

        # Remove then re-insert for LRU order (Python 3.7+ preserves insertion order)
        entries.pop(digest, None)
        entries[digest] = {"file_key": file_key}

        while len(entries) > max(1, self.options.max_disk_entries):
            oldest_digest = next(iter(entries))
            entries.pop(oldest_digest, None)
            victim = self._entry_path(disk_root, oldest_digest)
            if victim.exists():
                try:
                    victim.unlink()
                except OSError:
                    pass

        try:
            _atomic_write_json(
                idx_path,
                {"schema_version": CACHE_SCHEMA_VERSION, "entries": entries},
            )
        except OSError:
            pass

    def get_snapshot(
        self,
        scope_key: str,
        *,
        default_root: Optional[Path] = None,
    ) -> Dict[str, str]:
        with self._lock:
            if scope_key in self._snapshots:
                return dict(self._snapshots[scope_key])
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return {}
            spath = self._snapshot_path(disk_root, scope_key)
            if not spath.exists():
                return {}
            try:
                data = json.loads(spath.read_text(encoding="utf-8"))
                if (
                    isinstance(data, dict)
                    and data.get("schema_version") == CACHE_SCHEMA_VERSION
                    and data.get("registry_fingerprint") == self.current_registry_fingerprint()
                    and isinstance(data.get("files"), dict)
                ):
                    snap = {str(k): str(v) for k, v in data["files"].items()}
                    self._snapshots[scope_key] = snap
                    return dict(snap)
            except Exception:
                return {}
            return {}

    def save_snapshot(
        self,
        scope_key: str,
        files_map: Dict[str, str],
        *,
        default_root: Optional[Path] = None,
    ) -> None:
        with self._lock:
            self._snapshots[scope_key] = dict(files_map)
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return
            spath = self._snapshot_path(disk_root, scope_key)
            try:
                _atomic_write_json(
                    spath,
                    {
                        "schema_version": CACHE_SCHEMA_VERSION,
                        "registry_fingerprint": self.current_registry_fingerprint(),
                        "scope": scope_key,
                        "files": files_map,
                    },
                )
            except OSError:
                pass

    def get_analysis(
        self,
        digest: str,
        *,
        default_root: Optional[Path] = None,
    ) -> Optional["ContentDependencyReport"]:
        if not self.options.enabled:
            return None
        with self._lock:
            if digest in self._analysis_mem:
                self._analysis_mem.move_to_end(digest)
                return self._analysis_mem[digest][1]

            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return None
            epath = self._entry_path(disk_root, digest)
            if not epath.exists():
                return None
            try:
                payload = json.loads(epath.read_text(encoding="utf-8"))
                if (
                    not isinstance(payload, dict)
                    or payload.get("schema_version") != CACHE_SCHEMA_VERSION
                    or payload.get("kind") != "analysis"
                    or payload.get("digest") != digest
                ):
                    return None
                rep = deserialize_dependency_report(payload["data"])
                file_key = str(payload.get("file_key", ""))
                self._put_mem_analysis(digest, file_key, rep)
                return rep
            except Exception:
                return None

    def put_analysis(
        self,
        digest: str,
        file_key: str,
        report: "ContentDependencyReport",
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
            epath = self._entry_path(disk_root, digest)
            try:
                _atomic_write_json(
                    epath,
                    {
                        "schema_version": CACHE_SCHEMA_VERSION,
                        "kind": "analysis",
                        "digest": digest,
                        "file_key": file_key,
                        "data": serialize_dependency_report(report),
                    },
                )
                self._touch_disk_index(disk_root, digest, file_key)
            except OSError:
                pass

    def _put_mem_analysis(
        self,
        digest: str,
        file_key: str,
        report: "ContentDependencyReport",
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
    ) -> Optional["ContentValidationReport"]:
        if not self.options.enabled:
            return None
        with self._lock:
            if digest in self._validation_mem:
                self._validation_mem.move_to_end(digest)
                return self._validation_mem[digest][1]

            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return None
            epath = self._entry_path(disk_root, digest)
            if not epath.exists():
                return None
            try:
                payload = json.loads(epath.read_text(encoding="utf-8"))
                if (
                    not isinstance(payload, dict)
                    or payload.get("schema_version") != CACHE_SCHEMA_VERSION
                    or payload.get("kind") != "validation"
                    or payload.get("digest") != digest
                ):
                    return None
                rep = deserialize_validation_report(payload["data"])
                file_key = str(payload.get("file_key", ""))
                self._put_mem_validation(digest, file_key, rep)
                return rep
            except Exception:
                return None

    def put_validation(
        self,
        digest: str,
        file_key: str,
        report: "ContentValidationReport",
        *,
        default_root: Optional[Path] = None,
    ) -> None:
        if not self.options.enabled:
            return
        with self._lock:
            self._put_mem_validation(digest, file_key, report)
            disk_root = self._disk_root(default_root)
            if disk_root is None:
                return
            epath = self._entry_path(disk_root, digest)
            try:
                _atomic_write_json(
                    epath,
                    {
                        "schema_version": CACHE_SCHEMA_VERSION,
                        "kind": "validation",
                        "digest": digest,
                        "file_key": file_key,
                        "data": serialize_validation_report(report),
                    },
                )
                self._touch_disk_index(disk_root, digest, file_key)
            except OSError:
                pass

    def _put_mem_validation(
        self,
        digest: str,
        file_key: str,
        report: "ContentValidationReport",
    ) -> None:
        self._validation_mem[digest] = (file_key, report)
        self._validation_mem.move_to_end(digest)
        while len(self._validation_mem) > max(1, self.options.max_entries):
            self._validation_mem.popitem(last=False)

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
                    k for k, (fkey, _rep) in cache_dict.items()
                    if fkey == target_key or fkey.endswith("/" + target_key)
                ]
                for k in keys_to_del:
                    cache_dict.pop(k, None)
                    removed += 1

            disk_root = self._disk_root(default_root)
            if disk_root is not None:
                idx_path = self._index_path(disk_root)
                if idx_path.exists():
                    try:
                        loaded = json.loads(idx_path.read_text(encoding="utf-8"))
                        entries = loaded.get("entries", {}) if isinstance(loaded, dict) else {}
                        if isinstance(entries, dict):
                            victims = [
                                d for d, meta in entries.items()
                                if isinstance(meta, dict) and (
                                    meta.get("file_key") == target_key
                                    or str(meta.get("file_key", "")).endswith("/" + target_key)
                                )
                            ]
                            for d in victims:
                                entries.pop(d, None)
                                epath = self._entry_path(disk_root, d)
                                if epath.exists():
                                    epath.unlink()
                                removed += 1
                            if victims:
                                _atomic_write_json(
                                    idx_path,
                                    {"schema_version": CACHE_SCHEMA_VERSION, "entries": entries},
                                )
                    except Exception:
                        pass
        return removed

    def clear(self, *, default_root: Optional[Path] = None) -> None:
        """Clear all in-memory and managed persistent cache entries."""
        with self._lock:
            self._analysis_mem.clear()
            self._validation_mem.clear()
            self._snapshots.clear()
            self.last_stats = None

            disk_root = self._disk_root(default_root)
            if disk_root is None or not disk_root.exists():
                return
            for sub in ("entries", "snapshots"):
                sub_dir = disk_root / sub
                if sub_dir.is_dir():
                    for f in sub_dir.iterdir():
                        if f.is_file() and f.suffix == ".json":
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
    raise TypeError(f"Invalid cache argument {cache!r}; expected bool, CacheOptions, or AnalysisCache.")


def classify_snapshot_changes(
    prev_files: Dict[str, str],
    curr_files: Dict[str, str],
) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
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
    "AnalysisCache",
    "CACHE_SCHEMA_VERSION",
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

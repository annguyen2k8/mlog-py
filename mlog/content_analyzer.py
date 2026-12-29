"""Static Content Dependency Analyzer for Mindustry Logic (Python DSL and .mlog)."""

from __future__ import annotations

import ast
import json
import os
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

from .content import MINDUSTRY_VERSION, ContentDef, ContentType
from .content_cache import (
    AnalysisCache,
    CacheOptions,
    CacheStats,
    classify_snapshot_changes,
    hash_source_content,
    resolve_cache_arg,
)
from .content_dataflow import (
    AnalysisOptions,
    CallEdge,
    CallGraph,
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    InterproceduralStats,
    ProvenanceKind,
    _attach_module_tree,
    _extract_local_module_static,
    analyze_mlog_with_dataflow,
    analyze_python_project_interprocedural,
    analyze_python_with_dataflow,
    build_call_graph,
    build_project_call_graph,
    compute_project_dependency_fingerprints,
    get_interprocedural_active_modules,
    resolve_project_modules,
)
from .content_explain import (
    AnalysisTrace,
    InferenceExplanation,
    build_analysis_trace,
    explain_inference,
)
from .decompiler.content_resolver import (
    _get_token_index,
    allowed_content_types_for_arg,
    allowed_content_types_for_call_arg,
)
from .decompiler.errors import MlogParseError
from .decompiler.parser import parse_mlog
from .errors import CompileError
from .mlog_registry import (
    BUILTIN_CONSTANTS,
    BUILTIN_VARIABLES_DATA,
    ENUM_CLASS_TO_REGISTRY,
    REG_ALIGN,
    SENSEABLE_PROPERTIES,
    SENSEABLE_PROPERTIES_PRIVILEGED,
)
from .parser import CONTENT_COLLECTION_NAMES, resolve_content_attr_chain

_CONTENT_ENUM_CLASSES: set[str] = {
    "Items",
    "Liquids",
    "Units",
    "Teams",
    "StatusEffects",
    "Weathers",
}

_NON_CONTENT_BUILTIN_TOKENS: Optional[set[str]] = None


def _get_non_content_builtin_tokens() -> set[str]:
    """Return cached set of built-in Mindustry '@' tokens that are not content."""
    global _NON_CONTENT_BUILTIN_TOKENS
    if _NON_CONTENT_BUILTIN_TOKENS is None:
        tokens: set[str] = set()
        for c in BUILTIN_CONSTANTS:
            if c.startswith("@"):
                tokens.add(c)
        for v in BUILTIN_VARIABLES_DATA.values():
            if v.token.startswith("@"):
                tokens.add(v.token)
        for p in SENSEABLE_PROPERTIES + SENSEABLE_PROPERTIES_PRIVILEGED:
            tokens.add(f"@{p}")
        for entry in REG_ALIGN.entries:
            tokens.add(entry.mlog_token)
        _NON_CONTENT_BUILTIN_TOKENS = tokens
    return _NON_CONTENT_BUILTIN_TOKENS


@dataclass(frozen=True)
class ContentDependency:
    """Aggregated dependency entry for a resolved Mindustry ContentDef."""

    content: ContentDef
    category: ContentType
    name: str
    logic_id: Optional[int]
    token: Optional[str]
    locations: tuple[ContentReferenceLocation, ...]
    count: int

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "category": self.category.value,
            "name": self.name,
            "localized_name": self.content.localized_name,
            "logic_id": self.logic_id,
            "token": self.token,
            "count": self.count,
            "locations": [loc.to_dict() for loc in self.locations],
        }


@dataclass(frozen=True)
class UnknownContentReference:
    """Diagnostic entry for an unresolved, ambiguous, or incompatible content reference."""

    token: str
    reason: str
    message: str
    locations: tuple[ContentReferenceLocation, ...]
    count: int
    candidates: tuple[ContentDef, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "token": self.token,
            "reason": self.reason,
            "message": self.message,
            "count": self.count,
            "candidates": [
                {"category": c.content_type.value, "name": c.name, "token": c.mlog_token}
                for c in self.candidates
            ],
            "locations": [loc.to_dict() for loc in self.locations],
        }


@dataclass(frozen=True)
class ContentDependencyReport:
    """Structured report of Mindustry content dependencies and diagnostics."""

    source_kind: str
    mindustry_version: str
    dependencies: tuple[ContentDependency, ...]
    unknown_references: tuple[UnknownContentReference, ...]
    inference_records: tuple[ContentInferenceRecord, ...] = ()
    dataflow_enabled: bool = False
    interprocedural_stats: Optional[InterproceduralStats] = None

    def by_category(self, category: Union[ContentType, str]) -> tuple[ContentDependency, ...]:
        """Return dependencies belonging to *category*."""
        cat = category if isinstance(category, ContentType) else ContentType(category)
        return tuple(dep for dep in self.dependencies if dep.category == cat)

    @property
    def items(self) -> tuple[ContentDependency, ...]:
        """Resolved item dependencies."""
        return self.by_category(ContentType.ITEM)

    @property
    def blocks(self) -> tuple[ContentDependency, ...]:
        """Resolved block dependencies."""
        return self.by_category(ContentType.BLOCK)

    @property
    def units(self) -> tuple[ContentDependency, ...]:
        """Resolved unit dependencies."""
        return self.by_category(ContentType.UNIT)

    @property
    def liquids(self) -> tuple[ContentDependency, ...]:
        """Resolved liquid dependencies."""
        return self.by_category(ContentType.LIQUID)

    @property
    def status_effects(self) -> tuple[ContentDependency, ...]:
        """Resolved status effect dependencies."""
        return self.by_category(ContentType.STATUS_EFFECT)

    @property
    def teams(self) -> tuple[ContentDependency, ...]:
        """Resolved team dependencies."""
        return self.by_category(ContentType.TEAM)

    @property
    def weathers(self) -> tuple[ContentDependency, ...]:
        """Resolved weather dependencies."""
        return self.by_category(ContentType.WEATHER)

    @property
    def total_dependencies(self) -> int:
        """Number of unique resolved content definitions."""
        return len(self.dependencies)

    @property
    def total_references(self) -> int:
        """Total number of resolved content reference occurrences."""
        return sum(dep.count for dep in self.dependencies)

    @property
    def total_unknown(self) -> int:
        """Number of unique unresolved or incompatible content references."""
        return len(self.unknown_references)

    @property
    def resolved_inferences(self) -> tuple[ContentInferenceRecord, ...]:
        """Dataflow inference records that resolved to a single ContentDef."""
        return tuple(r for r in self.inference_records if r.status == InferenceStatus.RESOLVED)

    @property
    def unresolved_references(self) -> tuple[ContentInferenceRecord, ...]:
        """Dataflow inference records that could not be statically resolved."""
        return tuple(r for r in self.inference_records if r.status == InferenceStatus.UNRESOLVED)

    @property
    def ambiguous_references(self) -> tuple[ContentInferenceRecord, ...]:
        """Dataflow inference records with multiple statically known candidates."""
        return tuple(r for r in self.inference_records if r.status == InferenceStatus.AMBIGUOUS)

    @property
    def total_unresolved(self) -> int:
        """Number of unresolved dataflow reference occurrences."""
        return len(self.unresolved_references)

    @property
    def total_ambiguous(self) -> int:
        """Number of ambiguous dataflow reference occurrences."""
        return len(self.ambiguous_references)

    @property
    def summary(self) -> dict[str, Any]:
        """Summary counts across categories and diagnostics."""
        by_cat: dict[str, int] = {}
        for dep in self.dependencies:
            key = dep.category.value
            by_cat[key] = by_cat.get(key, 0) + 1
        return {
            "source_kind": self.source_kind,
            "mindustry_version": self.mindustry_version,
            "dataflow_enabled": self.dataflow_enabled,
            "total_dependencies": self.total_dependencies,
            "total_references": self.total_references,
            "total_unknown": self.total_unknown,
            "total_unresolved": self.total_unresolved,
            "total_ambiguous": self.total_ambiguous,
            "by_category": by_cat,
        }

    def trace(self) -> AnalysisTrace:
        """Build an :class:`AnalysisTrace` from existing inference records without re-parsing."""
        return build_analysis_trace(self)

    def explain(self, record: ContentInferenceRecord) -> InferenceExplanation:
        """Explain a single :class:`ContentInferenceRecord`."""
        return explain_inference(record)

    def to_dict(self, *, include_explanations: bool = False) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation of the full report."""
        payload: dict[str, Any] = {
            "summary": self.summary,
            "dependencies": [dep.to_dict() for dep in self.dependencies],
            "unknown_references": [unk.to_dict() for unk in self.unknown_references],
        }
        if self.dataflow_enabled or self.inference_records:
            payload["inference_records"] = [rec.to_dict() for rec in self.inference_records]
            payload["unresolved_references"] = [rec.to_dict() for rec in self.unresolved_references]
            payload["ambiguous_references"] = [rec.to_dict() for rec in self.ambiguous_references]
        if include_explanations:
            payload["explanations"] = self.trace().to_dict()["inference_explanations"]
        return payload

    def to_json(self, indent: Optional[int] = 2, *, include_explanations: bool = False) -> str:
        """Serialize the report to a JSON string."""
        return json.dumps(self.to_dict(include_explanations=include_explanations), indent=indent)

    def to_markdown(self, *, include_explanations: bool = False) -> str:
        """Format the report as a human-readable Markdown document."""
        lines: list[str] = [
            f"# Content Dependency Report ({self.mindustry_version})",
            "",
            f"- **Source kind**: `{self.source_kind}`",
            f"- **Unique dependencies**: {self.total_dependencies}",
            f"- **Total references**: {self.total_references}",
            f"- **Unknown/incompatible references**: {self.total_unknown}",
            "",
        ]
        if self.dependencies:
            lines.extend(
                [
                    "## Dependencies",
                    "",
                    "| Category | Name | Token | Logic ID | Count | Lines |",
                    "| --- | --- | --- | --- | --- | --- |",
                ]
            )
            for dep in self.dependencies:
                tok = f"`{dep.token}`" if dep.token else "-"
                lid = str(dep.logic_id) if dep.logic_id is not None else "-"
                loc_lines = ", ".join(str(loc.line) for loc in dep.locations)
                lines.append(
                    f"| `{dep.category.value}` | `{dep.name}` | {tok} | {lid} | {dep.count} | {loc_lines} |"
                )
            lines.append("")

        if self.unknown_references:
            lines.extend(
                [
                    "## Unknown / Incompatible References",
                    "",
                    "| Token | Reason | Count | Details |",
                    "| --- | --- | --- | --- |",
                ]
            )
            for unk in self.unknown_references:
                lines.append(
                    f"| `{unk.token}` | `{unk.reason}` | {unk.count} | {unk.message} |"
                )
            lines.append("")

        if self.ambiguous_references:
            lines.extend(
                [
                    "## Ambiguous Content References",
                    "",
                    "| Expression | Line | Candidates | Reason |",
                    "| --- | --- | --- | --- |",
                ]
            )
            for rec in self.ambiguous_references:
                cands = ", ".join(c.mlog_token or c.name for c in rec.candidates)
                lines.append(
                    f"| `{rec.expression}` | {rec.location.line} | {cands} | `{rec.reason}` |"
                )
            lines.append("")

        if self.unresolved_references:
            lines.extend(
                [
                    "## Unresolved Dynamic References",
                    "",
                    "| Expression | Line | Reason |",
                    "| --- | --- | --- |",
                ]
            )
            for rec in self.unresolved_references:
                lines.append(
                    f"| `{rec.expression}` | {rec.location.line} | `{rec.reason}` |"
                )
            lines.append("")

        if include_explanations:
            lines.append(self.trace().to_markdown())

        return "\n".join(lines)


class _ReportAccumulator:
    """Collects and deduplicates content and unknown references."""

    def __init__(self) -> None:
        self._deps: dict[tuple[ContentType, str], tuple[ContentDef, list[ContentReferenceLocation]]] = {}
        self._unknowns: dict[
            tuple[str, str],
            tuple[str, str, tuple[ContentDef, ...], list[ContentReferenceLocation]],
        ] = {}
        self._inferences: list[ContentInferenceRecord] = []
        self.interprocedural_stats: Optional[InterproceduralStats] = None

    def add_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        key = (cdef.content_type, cdef.name)
        if key not in self._deps:
            self._deps[key] = (cdef, [])
        self._deps[key][1].append(loc)

    def add_unknown(
        self,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: tuple[ContentDef, ...] = (),
    ) -> None:
        key = (token, reason)
        if key not in self._unknowns:
            self._unknowns[key] = (token, message, candidates, [])
        self._unknowns[key][3].append(loc)

    def add_inference(self, record: ContentInferenceRecord) -> None:
        self._inferences.append(record)

    @staticmethod
    def _loc_sort_key(loc: ContentReferenceLocation) -> tuple[Any, ...]:
        return (
            loc.filename,
            loc.line,
            loc.column,
            loc.address if loc.address is not None else -1,
            loc.opcode or "",
        )

    def build(
        self,
        source_kind: str,
        *,
        dataflow_enabled: bool = False,
    ) -> ContentDependencyReport:
        deps = tuple(
            ContentDependency(
                content=cdef,
                category=cdef.content_type,
                name=cdef.name,
                logic_id=cdef.logic_id,
                token=cdef.mlog_token,
                locations=tuple(sorted(locs, key=self._loc_sort_key)),
                count=len(locs),
            )
            for (_ct, _name), (cdef, locs) in sorted(
                self._deps.items(),
                key=lambda item: (item[0][0].value, item[0][1]),
            )
        )
        unks = tuple(
            UnknownContentReference(
                token=tok,
                reason=reason,
                message=msg,
                locations=tuple(sorted(locs, key=self._loc_sort_key)),
                count=len(locs),
                candidates=cands,
            )
            for (tok, reason), (tok, msg, cands, locs) in sorted(
                self._unknowns.items(),
                key=lambda item: (item[0][1], item[0][0]),
            )
        )
        sorted_inferences = tuple(
            sorted(
                self._inferences,
                key=lambda r: (
                    *self._loc_sort_key(r.location),
                    r.expression,
                    r.status.value,
                    r.reason,
                    r.resolved.name if r.resolved is not None else "",
                ),
            )
        )
        return ContentDependencyReport(
            source_kind=source_kind,
            mindustry_version=MINDUSTRY_VERSION,
            dependencies=deps,
            unknown_references=unks,
            inference_records=sorted_inferences,
            dataflow_enabled=dataflow_enabled,
            interprocedural_stats=self.interprocedural_stats,
        )


def _classify_at_token(
    acc: _ReportAccumulator,
    token: str,
    allowed: Optional[tuple[ContentType, ...]],
    loc: ContentReferenceLocation,
) -> None:
    """Resolve an ``@...`` token and record it in *acc* (or skip if built-in)."""
    if token in _get_non_content_builtin_tokens():
        return
    if allowed is not None and len(allowed) == 0:
        return

    all_matches = _get_token_index().get(token, ())
    if not all_matches:
        acc.add_unknown(
            token=token,
            reason="unknown_token",
            message=f"Token '{token}' is not a known Mindustry {MINDUSTRY_VERSION} content token (may be modded or unsupported).",
            loc=loc,
        )
        return

    filtered = (
        tuple(m for m in all_matches if m.content_type in allowed)
        if allowed is not None
        else all_matches
    )
    if len(filtered) == 0:
        expected = ", ".join(t.value for t in (allowed or ()))
        actual = ", ".join(m.content_type.value for m in all_matches)
        acc.add_unknown(
            token=token,
            reason="category_mismatch",
            message=f"Token '{token}' has content type '{actual}', expected {expected}.",
            loc=loc,
            candidates=all_matches,
        )
        return

    if len(filtered) > 1:
        acc.add_unknown(
            token=token,
            reason="ambiguous_token",
            message=f"Token '{token}' matches multiple content definitions.",
            loc=loc,
            candidates=filtered,
        )
        return

    acc.add_content(filtered[0], loc)


def _analyze_mlog(source: str, filename: str) -> ContentDependencyReport:
    """Analyze compiled ``.mlog`` text using ``parse_mlog`` and token metadata."""
    acc = _ReportAccumulator()
    instructions = parse_mlog(source, filename=filename)
    for instr in instructions:
        for idx, arg in enumerate(instr.args):
            if not arg.startswith("@"):
                continue
            allowed = allowed_content_types_for_arg(instr.opcode, idx, instr.args)
            if allowed is not None and len(allowed) == 0:
                continue
            loc = ContentReferenceLocation(
                filename=filename,
                line=instr.loc.line,
                column=0,
                address=instr.address,
                opcode=instr.opcode,
                context=instr.raw_text,
            )
            _classify_at_token(acc, arg, allowed, loc)
    return acc.build(source_kind="mlog")


class _PythonContentVisitor(ast.NodeVisitor):
    """AST visitor extracting static content references from Python DSL source."""

    def __init__(self, filename: str, acc: _ReportAccumulator) -> None:
        self.filename = filename
        self.acc = acc
        self.content_aliases: set[str] = set()
        self.collection_aliases: dict[str, str] = {}

    def _scan_imports(self, tree: ast.Module) -> None:
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.name in ("mlog.content", "src.mlog.content"):
                        self.content_aliases.add(alias.asname or "content")
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.module in ("mlog.content", "src.mlog.content", "content"):
                    for alias in stmt.names:
                        imported = alias.name
                        target = alias.asname or alias.name
                        if imported == "content":
                            self.content_aliases.add(target)
                        elif imported in CONTENT_COLLECTION_NAMES:
                            self.collection_aliases[target] = imported
                        elif imported == "*":
                            self.content_aliases.add("content")
                            for cname in CONTENT_COLLECTION_NAMES:
                                self.collection_aliases[cname] = cname
                elif stmt.module in ("mlog", "src.mlog"):
                    for alias in stmt.names:
                        if alias.name == "*":
                            self.content_aliases.add("content")
                        elif alias.name == "content":
                            self.content_aliases.add(alias.asname or "content")

    def _call_name(self, func: ast.AST) -> Optional[str]:
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            return f"{func.value.id}.{func.attr}"
        return None

    def _record_content_attr(
        self,
        node: ast.Attribute,
        allowed: Optional[tuple[ContentType, ...]] = None,
        opcode: Optional[str] = None,
    ) -> bool:
        """Try resolving *node* as ``mlog.content`` chain; return True if handled."""
        loc = ContentReferenceLocation(
            filename=self.filename,
            line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0),
            opcode=opcode,
        )
        try:
            resolved = resolve_content_attr_chain(
                node,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
            )
        except CompileError as exc:
            self.acc.add_unknown(
                token=ast.unparse(node),
                reason="unknown_token",
                message=str(exc),
                loc=loc,
            )
            return True

        if resolved is None:
            return False

        kind, _coll, cdef, _prop = resolved
        if kind in ("def", "prop") and cdef is not None:
            if allowed is not None and cdef.content_type not in allowed:
                expected = ", ".join(t.value for t in allowed)
                self.acc.add_unknown(
                    token=cdef.mlog_token or cdef.name,
                    reason="category_mismatch",
                    message=(
                        f"Content '{cdef.name}' ({cdef.content_type.value}) is incompatible "
                        f"with '{opcode or 'call'}': expected {expected}."
                    ),
                    loc=loc,
                    candidates=(cdef,),
                )
            else:
                self.acc.add_content(cdef, loc)
        return True

    def _record_registry_enum(
        self,
        node: ast.Attribute,
        allowed: Optional[tuple[ContentType, ...]] = None,
        opcode: Optional[str] = None,
    ) -> bool:
        if not isinstance(node.value, ast.Name):
            return False
        cls_name = node.value.id
        if cls_name not in _CONTENT_ENUM_CLASSES:
            return False
        reg = ENUM_CLASS_TO_REGISTRY.get(cls_name)
        if reg is None:
            return False
        entry = reg.by_source_name.get(node.attr.upper())
        loc = ContentReferenceLocation(
            filename=self.filename,
            line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0),
            opcode=opcode,
        )
        if entry is None:
            self.acc.add_unknown(
                token=f"{cls_name}.{node.attr}",
                reason="unknown_token",
                message=f"Unknown {cls_name} member '{node.attr}'.",
                loc=loc,
            )
            return True
        _classify_at_token(acc=self.acc, token=entry.mlog_token, allowed=allowed, loc=loc)
        return True

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if self._record_content_attr(node):
            return
        if self._record_registry_enum(node):
            return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func_name = self._call_name(node.func)
        if func_name is None:
            self.generic_visit(node)
            return

        total = len(node.args)
        for idx, arg in enumerate(node.args):
            allowed = allowed_content_types_for_call_arg(func_name, idx, total)
            if isinstance(arg, ast.Attribute):
                if self._record_content_attr(arg, allowed=allowed, opcode=func_name):
                    continue
                if self._record_registry_enum(arg, allowed=allowed, opcode=func_name):
                    continue
            elif (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.startswith("@")
                and func_name not in ("print", "format", "printchar", "select")
                and allowed is not None
                and len(allowed) > 0
            ):
                loc = ContentReferenceLocation(
                    filename=self.filename,
                    line=getattr(arg, "lineno", 1),
                    column=getattr(arg, "col_offset", 0),
                    opcode=func_name,
                )
                _classify_at_token(self.acc, arg.value, allowed, loc)
                continue
            self.visit(arg)

        for kw in node.keywords:
            self.visit(kw.value)


def _analyze_python(source: str, filename: str) -> ContentDependencyReport:
    """Analyze Python DSL source code for Mindustry content dependencies."""
    tree = ast.parse(source, filename=filename)
    acc = _ReportAccumulator()
    visitor = _PythonContentVisitor(filename=filename, acc=acc)
    visitor._scan_imports(tree)
    visitor.visit(tree)
    return acc.build(source_kind="python")


def _detect_source_kind(source: str, filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".mlog"):
        return "mlog"
    if lower.endswith(".py"):
        return "python"
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "mlog"
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AugAssign, ast.FunctionDef, ast.If, ast.While, ast.For)):
            return "python"
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            return "python"
    return "mlog"


def analyze_content(
    source: str,
    *,
    mode: str = "auto",
    filename: str = "<stdin>",
    dataflow: bool = False,
    options: Optional[AnalysisOptions] = None,
    interprocedural: bool = False,
) -> ContentDependencyReport:
    """Analyze a Python DSL or compiled ``.mlog`` program for Mindustry content dependencies.

    Args:
        source: Python DSL source string or compiled ``.mlog`` text.
        mode: ``"auto"`` (default), ``"python"``, or ``"mlog"``.
        filename: Optional source filename used in locations and auto-detection.
        dataflow: When True, enable flow-sensitive content inference (direct
            assignments, alias chains, static collections, and literal lookups).
        options: Optional :class:`AnalysisOptions` overriding *dataflow*.
        interprocedural: When True, enable intra-module call-graph and function
            summary dataflow analysis across helper function boundaries.

    Returns:
        A typed :class:`ContentDependencyReport` with resolved dependencies,
        category accessors, statistics, and unknown/incompatible diagnostics.
    """
    if mode not in ("auto", "python", "mlog"):
        raise ValueError(f"Unsupported analysis mode {mode!r}; expected 'auto', 'python', or 'mlog'.")
    effective_interproc = options.interprocedural if options is not None else interprocedural
    effective_dataflow = (
        (options.dataflow or options.explain or options.interprocedural)
        if options is not None
        else (dataflow or interprocedural)
    )
    resolved_mode = _detect_source_kind(source, filename) if mode == "auto" else mode
    if not effective_dataflow:
        if resolved_mode == "python":
            return _analyze_python(source, filename=filename)
        return _analyze_mlog(source, filename=filename)

    acc = _ReportAccumulator()
    if resolved_mode == "python":
        tree = ast.parse(source, filename=filename)
        analyze_python_with_dataflow(
            tree,
            filename,
            acc,
            token_index_fn=_get_token_index,
            non_content_tokens=_get_non_content_builtin_tokens(),
            interprocedural=effective_interproc,
        )
    else:
        analyze_mlog_with_dataflow(
            source,
            filename,
            acc,
            token_index_fn=_get_token_index,
            non_content_tokens=_get_non_content_builtin_tokens(),
        )
    return acc.build(source_kind=resolved_mode, dataflow_enabled=True)


_PARSE_ERRORS: tuple[type[Exception], ...] = (
    SyntaxError,
    UnicodeDecodeError,
    ValueError,
    RecursionError,
    MlogParseError,
)


DEFAULT_EXCLUDE_DIRS: tuple[str, ...] = (
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".mlog_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "build",
    "dist",
    ".eggs",
)


@dataclass(frozen=True)
class SkippedFile:
    """Diagnostic entry for a file skipped during project-wide analysis."""

    path: str
    reason: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "path": self.path,
            "reason": self.reason,
            "message": self.message,
        }


@dataclass(frozen=True)
class ProjectContentDependency:
    """Project-wide aggregated dependency entry for a resolved ContentDef."""

    content: ContentDef
    category: ContentType
    name: str
    logic_id: Optional[int]
    token: Optional[str]
    files: tuple[str, ...]
    file_count: int
    total_count: int
    locations: tuple[ContentReferenceLocation, ...]

    @property
    def is_shared(self) -> bool:
        """True if this content is referenced by more than one file."""
        return self.file_count > 1

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "category": self.category.value,
            "name": self.name,
            "localized_name": self.content.localized_name,
            "logic_id": self.logic_id,
            "token": self.token,
            "file_count": self.file_count,
            "total_count": self.total_count,
            "is_shared": self.is_shared,
            "files": list(self.files),
            "locations": [loc.to_dict() for loc in self.locations],
        }


@dataclass(frozen=True)
class ProjectDependencyGraph:
    """Typed graph of file-to-content, file-to-unknown, and category-to-content edges."""

    file_to_content: dict[str, tuple[ContentDef, ...]]
    file_to_unknown: dict[str, tuple[UnknownContentReference, ...]]
    category_to_content: dict[ContentType, tuple[ContentDef, ...]]
    content_to_files: dict[tuple[ContentType, str], tuple[str, ...]]

    def files_for(
        self,
        item: Union[ContentDef, str],
        category: Optional[Union[ContentType, str]] = None,
    ) -> tuple[str, ...]:
        """Return sorted file paths that reference *item* (ContentDef, name, or '@token')."""
        if isinstance(item, ContentDef):
            return self.content_to_files.get((item.content_type, item.name), ())

        cat_filter: Optional[ContentType] = None
        if category is not None:
            cat_filter = category if isinstance(category, ContentType) else ContentType(category)

        matched: list[str] = []
        seen: set[str] = set()
        for (ct, name), files in self.content_to_files.items():
            if cat_filter is not None and ct != cat_filter:
                continue
            if name == item or f"@{name}" == item:
                for f in files:
                    if f not in seen:
                        seen.add(f)
                        matched.append(f)
        if not matched and item.startswith("@"):
            for cdef in _get_token_index().get(item, ()):
                if cat_filter is not None and cdef.content_type != cat_filter:
                    continue
                for f in self.content_to_files.get((cdef.content_type, cdef.name), ()):
                    if f not in seen:
                        seen.add(f)
                        matched.append(f)
        return tuple(sorted(matched))

    def contents_for_file(self, path: Union[str, Path]) -> tuple[ContentDef, ...]:
        """Return content definitions referenced by *path*."""
        return self.file_to_content.get(str(path), ())

    def unknowns_for_file(self, path: Union[str, Path]) -> tuple[UnknownContentReference, ...]:
        """Return unknown/incompatible references in *path*."""
        return self.file_to_unknown.get(str(path), ())

    def contents_in_category(self, category: Union[ContentType, str]) -> tuple[ContentDef, ...]:
        """Return all content definitions referenced in *category*."""
        cat = category if isinstance(category, ContentType) else ContentType(category)
        return self.category_to_content.get(cat, ())

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "file_to_content": {
                path: [
                    {"category": c.content_type.value, "name": c.name, "token": c.mlog_token}
                    for c in defs
                ]
                for path, defs in sorted(self.file_to_content.items())
            },
            "file_to_unknown": {
                path: [u.to_dict() for u in unks]
                for path, unks in sorted(self.file_to_unknown.items())
            },
            "category_to_content": {
                ct.value: [c.name for c in defs]
                for ct, defs in sorted(self.category_to_content.items(), key=lambda kv: kv[0].value)
            },
            "content_to_files": {
                f"{ct.value}:{name}": list(files)
                for (ct, name), files in sorted(
                    self.content_to_files.items(),
                    key=lambda kv: (kv[0][0].value, kv[0][1]),
                )
            },
        }


@dataclass(frozen=True)
class ProjectContentReport:
    """Aggregated project-wide Mindustry content dependency report."""

    root: str
    mindustry_version: str
    files: tuple[str, ...]
    file_reports: dict[str, ContentDependencyReport]
    dependencies: tuple[ProjectContentDependency, ...]
    unknown_by_file: dict[str, tuple[UnknownContentReference, ...]]
    skipped_files: tuple[SkippedFile, ...]
    graph: ProjectDependencyGraph
    cache_stats: Optional[CacheStats] = None
    call_graph: Optional[CallGraph] = None
    interprocedural_stats: Optional[InterproceduralStats] = None

    def by_category(self, category: Union[ContentType, str]) -> tuple[ProjectContentDependency, ...]:
        """Return project dependencies belonging to *category*."""
        cat = category if isinstance(category, ContentType) else ContentType(category)
        return tuple(dep for dep in self.dependencies if dep.category == cat)

    @property
    def items(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated item dependencies."""
        return self.by_category(ContentType.ITEM)

    @property
    def blocks(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated block dependencies."""
        return self.by_category(ContentType.BLOCK)

    @property
    def units(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated unit dependencies."""
        return self.by_category(ContentType.UNIT)

    @property
    def liquids(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated liquid dependencies."""
        return self.by_category(ContentType.LIQUID)

    @property
    def status_effects(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated status effect dependencies."""
        return self.by_category(ContentType.STATUS_EFFECT)

    @property
    def teams(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated team dependencies."""
        return self.by_category(ContentType.TEAM)

    @property
    def weathers(self) -> tuple[ProjectContentDependency, ...]:
        """Aggregated weather dependencies."""
        return self.by_category(ContentType.WEATHER)

    @property
    def shared_dependencies(self) -> tuple[ProjectContentDependency, ...]:
        """Dependencies referenced by more than one file."""
        return tuple(dep for dep in self.dependencies if dep.is_shared)

    def files_using(
        self,
        item: Union[ContentDef, str],
        category: Optional[Union[ContentType, str]] = None,
    ) -> tuple[str, ...]:
        """Return sorted file paths that reference *item*."""
        return self.graph.files_for(item, category=category)

    @property
    def total_files(self) -> int:
        """Number of successfully analyzed files."""
        return len(self.files)

    @property
    def total_dependencies(self) -> int:
        """Number of unique resolved content definitions across the project."""
        return len(self.dependencies)

    @property
    def total_references(self) -> int:
        """Total number of resolved content reference occurrences."""
        return sum(dep.total_count for dep in self.dependencies)

    @property
    def total_shared_dependencies(self) -> int:
        """Number of content definitions shared across multiple files."""
        return len(self.shared_dependencies)

    @property
    def total_unknown(self) -> int:
        """Total number of unknown/incompatible reference entries across files."""
        return sum(len(unks) for unks in self.unknown_by_file.values())

    @property
    def total_skipped(self) -> int:
        """Number of unreadable or unsupported files skipped during analysis."""
        return len(self.skipped_files)

    @property
    def summary(self) -> dict[str, Any]:
        """Summary counts across files, categories, shared content, and diagnostics."""
        by_cat: dict[str, int] = {}
        for dep in self.dependencies:
            key = dep.category.value
            by_cat[key] = by_cat.get(key, 0) + 1
        return {
            "root": self.root,
            "mindustry_version": self.mindustry_version,
            "total_files": self.total_files,
            "total_dependencies": self.total_dependencies,
            "total_references": self.total_references,
            "total_shared_dependencies": self.total_shared_dependencies,
            "total_unknown": self.total_unknown,
            "total_skipped": self.total_skipped,
            "by_category": by_cat,
        }

    def trace(self) -> AnalysisTrace:
        """Build an :class:`AnalysisTrace` across all analyzed project files."""
        return build_analysis_trace(self)

    def to_dict(
        self,
        *,
        include_explanations: bool = False,
        include_cache_stats: bool = False,
    ) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation of the project report."""
        payload: dict[str, Any] = {
            "summary": self.summary,
            "dependencies": [dep.to_dict() for dep in self.dependencies],
            "shared_dependencies": [dep.name for dep in self.shared_dependencies],
            "file_reports": {path: rep.to_dict() for path, rep in sorted(self.file_reports.items())},
            "unknown_by_file": {
                path: [u.to_dict() for u in unks]
                for path, unks in sorted(self.unknown_by_file.items())
            },
            "skipped_files": [sf.to_dict() for sf in self.skipped_files],
            "graph": self.graph.to_dict(),
        }
        if include_explanations:
            payload["explanations"] = self.trace().to_dict()["inference_explanations"]
        if include_cache_stats and self.cache_stats is not None:
            payload["cache_stats"] = self.cache_stats.to_dict()
        return payload

    def to_json(
        self,
        indent: Optional[int] = 2,
        *,
        include_explanations: bool = False,
        include_cache_stats: bool = False,
    ) -> str:
        """Serialize the project report to a JSON string."""
        return json.dumps(
            self.to_dict(
                include_explanations=include_explanations,
                include_cache_stats=include_cache_stats,
            ),
            indent=indent,
        )

    def to_markdown(self, *, include_explanations: bool = False) -> str:
        """Format the project report as a human-readable Markdown document."""
        lines: list[str] = [
            f"# Project Content Dependency Report ({self.mindustry_version})",
            "",
            f"- **Root**: `{self.root}`",
            f"- **Files analyzed**: {self.total_files}",
            f"- **Unique dependencies**: {self.total_dependencies}",
            f"- **Shared dependencies (>1 file)**: {self.total_shared_dependencies}",
            f"- **Total references**: {self.total_references}",
            f"- **Unknown/incompatible entries**: {self.total_unknown}",
            f"- **Skipped files**: {self.total_skipped}",
            "",
        ]
        if self.dependencies:
            lines.extend(
                [
                    "## Dependencies",
                    "",
                    "| Category | Name | Token | Logic ID | Files | Total Refs | Shared |",
                    "| --- | --- | --- | --- | --- | --- | --- |",
                ]
            )
            for dep in self.dependencies:
                tok = f"`{dep.token}`" if dep.token else "-"
                lid = str(dep.logic_id) if dep.logic_id is not None else "-"
                shared = "yes" if dep.is_shared else "no"
                lines.append(
                    f"| `{dep.category.value}` | `{dep.name}` | {tok} | {lid} | {dep.file_count} | {dep.total_count} | {shared} |"
                )
            lines.append("")

        if self.unknown_by_file:
            lines.extend(
                [
                    "## Unknown / Incompatible References by File",
                    "",
                    "| File | Token | Reason | Count | Details |",
                    "| --- | --- | --- | --- | --- |",
                ]
            )
            for path, unks in sorted(self.unknown_by_file.items()):
                for unk in unks:
                    lines.append(
                        f"| `{path}` | `{unk.token}` | `{unk.reason}` | {unk.count} | {unk.message} |"
                    )
            lines.append("")

        if self.skipped_files:
            lines.extend(
                [
                    "## Skipped Files",
                    "",
                    "| File | Reason | Message |",
                    "| --- | --- | --- |",
                ]
            )
            for sf in self.skipped_files:
                lines.append(f"| `{sf.path}` | `{sf.reason}` | {sf.message} |")
            lines.append("")

        if include_explanations:
            lines.append(self.trace().to_markdown())

        return "\n".join(lines)


def _is_excluded_dir(name: str, exclude_set: set[str]) -> bool:
    return name in exclude_set or name.endswith(".egg-info")


def _discover_project_files(
    target: Union[str, Path, Iterable[Union[str, Path]]],
    *,
    recursive: bool,
    exclude_dirs: set[str],
    extensions: tuple[str, ...],
) -> tuple[str, list[Path], list[SkippedFile]]:
    """Resolve target directory or file collection into sorted candidate Paths."""
    skipped: list[SkippedFile] = []
    norm_exts = tuple(ext.lower() for ext in extensions)

    if isinstance(target, (str, Path)):
        root_path = Path(target)
        if not root_path.exists():
            raise FileNotFoundError(f"Analysis target does not exist: '{root_path}'")
        if root_path.is_file():
            if root_path.suffix.lower() not in norm_exts:
                skipped.append(
                    SkippedFile(
                        path=str(root_path),
                        reason="unsupported_extension",
                        message=f"Unsupported file extension '{root_path.suffix}' (expected {', '.join(norm_exts)}).",
                    )
                )
                return str(root_path), [], skipped
            return str(root_path), [root_path], skipped

        discovered: list[Path] = []
        if recursive:
            for dirpath, dirnames, filenames in os.walk(root_path):
                dirnames[:] = sorted(
                    d for d in dirnames if not _is_excluded_dir(d, exclude_dirs)
                )
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    if fpath.suffix.lower() in norm_exts:
                        discovered.append(fpath)
        else:
            for entry in sorted(root_path.iterdir(), key=lambda p: p.name):
                if entry.is_file() and entry.suffix.lower() in norm_exts:
                    discovered.append(entry)
        return str(root_path), discovered, skipped

    # Explicit collection of file paths
    discovered = []
    for raw in target:
        fpath = Path(raw)
        if not fpath.exists():
            skipped.append(
                SkippedFile(
                    path=str(fpath),
                    reason="not_found",
                    message=f"File does not exist: '{fpath}'.",
                )
            )
            continue
        if not fpath.is_file():
            skipped.append(
                SkippedFile(
                    path=str(fpath),
                    reason="not_a_file",
                    message=f"Expected a file path, got directory: '{fpath}'.",
                )
            )
            continue
        if fpath.suffix.lower() not in norm_exts:
            skipped.append(
                SkippedFile(
                    path=str(fpath),
                    reason="unsupported_extension",
                    message=f"Unsupported file extension '{fpath.suffix}' (expected {', '.join(norm_exts)}).",
                )
            )
            continue
        discovered.append(fpath)
    return "<collection>", sorted(set(discovered), key=lambda p: str(p)), skipped


def _analyze_project_internal(
    target: Union[str, Path, Iterable[Union[str, Path]]],
    *,
    recursive: bool = True,
    exclude_dirs: Optional[Iterable[str]] = None,
    extensions: tuple[str, ...] = (".py", ".mlog"),
    dataflow: bool = False,
    options: Optional[AnalysisOptions] = None,
    cache: Optional[Union[bool, AnalysisCache, CacheOptions]] = None,
    interprocedural: bool = False,
) -> tuple[ProjectContentReport, dict[str, tuple[str, str, str, str]], Optional[Path], Optional[AnalysisCache]]:
    effective_interproc = options.interprocedural if options is not None else interprocedural
    effective_dataflow = (
        (options.dataflow or options.explain or options.interprocedural)
        if options is not None
        else (dataflow or interprocedural)
    )
    effective_explain = options.explain if options is not None else False
    cache_obj = resolve_cache_arg(cache)
    exclude_set = set(DEFAULT_EXCLUDE_DIRS) if exclude_dirs is None else set(exclude_dirs)
    root_label, candidate_files, skipped = _discover_project_files(
        target,
        recursive=recursive,
        exclude_dirs=exclude_set,
        extensions=extensions,
    )

    root_path = Path(root_label) if root_label != "<collection>" and Path(root_label).is_dir() else None
    default_cache_root: Optional[Path] = root_path
    if default_cache_root is None and isinstance(target, (str, Path)) and Path(target).is_file():
        default_cache_root = Path(target).parent
    if default_cache_root is None:
        default_cache_root = Path.cwd()

    reg_fp = cache_obj.current_registry_fingerprint() if cache_obj is not None else ""
    scope_key = (
        f"{root_label}|{int(recursive)}|{','.join(sorted(exclude_set))}|"
        f"{','.join(extensions)}|{int(effective_dataflow)}|{int(effective_explain)}|{int(effective_interproc)}"
    )

    file_reports: dict[str, ContentDependencyReport] = {}
    file_meta: dict[str, tuple[str, str, str, str]] = {}
    curr_hashes: dict[str, str] = {}
    analyzed_files: list[str] = []
    unknown_by_file: dict[str, tuple[UnknownContentReference, ...]] = {}

    agg_deps: dict[tuple[ContentType, str], tuple[ContentDef, list[str], list[ContentReferenceLocation]]] = {}
    file_to_content: dict[str, tuple[ContentDef, ...]] = {}
    file_to_unknown: dict[str, tuple[UnknownContentReference, ...]] = {}
    cat_buckets: dict[ContentType, dict[str, ContentDef]] = {}
    content_to_files: dict[tuple[ContentType, str], list[str]] = {}

    cache_hits = 0
    cache_misses = 0
    project_call_graph: Optional[CallGraph] = None
    project_ip_stats: Optional[InterproceduralStats] = None

    if cache_obj is not None and cache_obj._batch_depth == 0:
        cache_obj.reset_run_counters()

    root_prefix = (root_path.as_posix().rstrip("/") + "/") if root_path is not None else ""

    batch_ctx = (
        cache_obj.batch(default_root=default_cache_root)
        if cache_obj is not None
        else nullcontext()
    )
    with batch_ctx:
        if effective_interproc:
            raw_loaded: list[tuple[Path, str, str, str, str]] = []
            loaded_entries: list[tuple[Path, str, str, str, str]] = []
            parsed_py_trees: dict[str, ast.Module] = {}
            static_inputs: dict[str, Any] = {}
            hashes_by_rel: dict[str, str] = {}
            py_texts: dict[str, str] = {}
            py_abs_paths: list[Path] = []
            py_rel_to_path: dict[str, Path] = {}

            for fpath in candidate_files:
                if root_path is not None:
                    fp_posix = fpath.as_posix()
                    display_path = (
                        fp_posix[len(root_prefix):]
                        if fp_posix.startswith(root_prefix)
                        else fpath.relative_to(root_path).as_posix()
                    )
                else:
                    display_path = fpath.as_posix()
                try:
                    text = fpath.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    skipped.append(
                        SkippedFile(
                            path=display_path,
                            reason="unreadable",
                            message=str(exc),
                        )
                    )
                    continue
                mode = "mlog" if fpath.suffix.lower() == ".mlog" else "python"
                content_hash = hash_source_content(text)
                if mode == "python":
                    hashes_by_rel[display_path] = content_hash
                    py_texts[display_path] = text
                    py_abs_paths.append(fpath)
                    py_rel_to_path[display_path] = fpath
                raw_loaded.append((fpath, display_path, text, mode, content_hash))

            mod_path_aliases: Optional[dict[str, str]] = None
            if root_path is None and py_abs_paths:
                try:
                    if len(py_abs_paths) == 1:
                        common_parent = py_abs_paths[0].resolve().parent
                    else:
                        common_parent = Path(
                            os.path.commonpath([str(p.resolve()) for p in py_abs_paths])
                        )
                        if common_parent.is_file():
                            common_parent = common_parent.parent
                    mod_path_aliases = {
                        rel: p.resolve().relative_to(common_parent).as_posix()
                        for rel, p in py_rel_to_path.items()
                    }
                except ValueError:
                    mod_path_aliases = None

            for fpath, display_path, text, mode, content_hash in raw_loaded:
                if mode == "python":
                    mod_rel = (
                        mod_path_aliases.get(display_path, display_path)
                        if mod_path_aliases
                        else display_path
                    )
                    cached_static = (
                        cache_obj.get_module_static(display_path, mod_rel, content_hash)
                        if cache_obj is not None
                        else None
                    )
                    if cached_static is not None:
                        static_inputs[display_path] = cached_static
                    else:
                        try:
                            tree = ast.parse(text, filename=display_path)
                        except (SyntaxError, ValueError, RecursionError) as exc:
                            skipped.append(
                                SkippedFile(
                                    path=display_path,
                                    reason="parse_error",
                                    message=str(exc),
                                )
                            )
                            hashes_by_rel.pop(display_path, None)
                            py_texts.pop(display_path, None)
                            continue
                        parsed_py_trees[display_path] = tree
                        sdata = _extract_local_module_static(display_path, mod_rel, tree)
                        static_inputs[display_path] = sdata
                        if cache_obj is not None:
                            cache_obj.put_module_static(display_path, mod_rel, content_hash, sdata)
                loaded_entries.append((fpath, display_path, text, mode, content_hash))

            resolution = (
                resolve_project_modules(static_inputs, module_path_aliases=mod_path_aliases)
                if static_inputs
                else None
            )
            if resolution is not None:
                project_call_graph = resolution.call_graph
                dep_fps = compute_project_dependency_fingerprints(resolution, hashes_by_rel)
            else:
                dep_fps = {}

            acc_by_rel: dict[str, _ReportAccumulator] = {}
            pending_put_keys: dict[str, tuple[str, str]] = {}
            missed_mod_ids: set[str] = set()
            py_meta_tmp: dict[str, tuple[str, str, str, str]] = {}

            for fpath, display_path, text, mode, content_hash in loaded_entries:
                ckey = ""
                rep = None
                if mode == "python":
                    dep_fp = dep_fps.get(display_path, (content_hash, set()))[0]
                    if cache_obj is not None:
                        ckey = cache_obj.build_key(
                            kind="analysis",
                            file_key=display_path,
                            content_hash=content_hash,
                            extension=fpath.suffix,
                            mode=mode,
                            dataflow=effective_dataflow,
                            explain=effective_explain,
                            registry_fingerprint=reg_fp,
                            interprocedural=True,
                            dependency_fingerprint=dep_fp,
                        )
                        rep = cache_obj.get_analysis(ckey, default_root=default_cache_root)
                        if rep is not None:
                            cache_hits += 1
                            file_reports[display_path] = rep
                        else:
                            cache_misses += 1
                            acc_by_rel[display_path] = _ReportAccumulator()
                            pending_put_keys[display_path] = (ckey, content_hash)
                            if resolution is not None and display_path in resolution.mod_by_rel_path:
                                missed_mod_ids.add(resolution.mod_by_rel_path[display_path])
                    else:
                        acc_by_rel[display_path] = _ReportAccumulator()
                        if resolution is not None and display_path in resolution.mod_by_rel_path:
                            missed_mod_ids.add(resolution.mod_by_rel_path[display_path])
                    py_meta_tmp[display_path] = (text, content_hash, fpath.suffix, ckey)
                else:
                    if cache_obj is not None:
                        ckey = cache_obj.build_key(
                            kind="analysis",
                            file_key=display_path,
                            content_hash=content_hash,
                            extension=fpath.suffix,
                            mode=mode,
                            dataflow=effective_dataflow,
                            explain=effective_explain,
                            registry_fingerprint=reg_fp,
                            interprocedural=True,
                        )
                        rep = cache_obj.get_analysis(ckey, default_root=default_cache_root)
                        if rep is not None:
                            cache_hits += 1
                        else:
                            try:
                                rep = analyze_content(
                                    text,
                                    mode=mode,
                                    filename=display_path,
                                    dataflow=effective_dataflow,
                                    options=options,
                                    interprocedural=True,
                                )
                            except _PARSE_ERRORS as exc:
                                skipped.append(
                                    SkippedFile(
                                        path=display_path,
                                        reason="parse_error",
                                        message=str(exc),
                                    )
                                )
                                continue
                            except Exception as exc:  # noqa: BLE001 - isolate unexpected per-file analyzer failure without mislabeling as parse_error
                                skipped.append(
                                    SkippedFile(
                                        path=display_path,
                                        reason="analysis_error",
                                        message=f"{type(exc).__name__}: {exc}",
                                    )
                                )
                                continue
                            cache_misses += 1
                            cache_obj.put_analysis(ckey, display_path, rep, default_root=default_cache_root)
                    else:
                        try:
                            rep = analyze_content(
                                text,
                                mode=mode,
                                filename=display_path,
                                dataflow=effective_dataflow,
                                options=options,
                                interprocedural=True,
                            )
                        except _PARSE_ERRORS as exc:
                            skipped.append(
                                SkippedFile(
                                    path=display_path,
                                    reason="parse_error",
                                    message=str(exc),
                                )
                            )
                            continue
                        except Exception as exc:  # noqa: BLE001 - isolate unexpected per-file analyzer failure without mislabeling as parse_error
                            skipped.append(
                                SkippedFile(
                                    path=display_path,
                                    reason="analysis_error",
                                    message=f"{type(exc).__name__}: {exc}",
                                )
                            )
                            continue
                    file_reports[display_path] = rep
                    py_meta_tmp[display_path] = (text, content_hash, fpath.suffix, ckey)

            if resolution is not None:
                if missed_mod_ids:
                    _walk_mods, active_mods = get_interprocedural_active_modules(
                        resolution, missed_mod_ids
                    )
                    for mid in active_mods:
                        minfo = resolution.modules_by_id[mid]
                        if minfo.tree is None:
                            mtree = parsed_py_trees.get(minfo.rel_path)
                            if mtree is None:
                                mtree = ast.parse(py_texts[minfo.rel_path], filename=minfo.rel_path)
                                parsed_py_trees[minfo.rel_path] = mtree
                            _attach_module_tree(minfo, mtree)
                    project_ip_stats = analyze_python_project_interprocedural(
                        resolution,
                        acc_by_rel,
                        target_modules=missed_mod_ids,
                        token_index_fn=_get_token_index,
                        non_content_tokens=_get_non_content_builtin_tokens(),
                    )
                    for display_path, acc in acc_by_rel.items():
                        built_rep = acc.build(source_kind="python", dataflow_enabled=True)
                        file_reports[display_path] = built_rep
                        if cache_obj is not None and display_path in pending_put_keys:
                            ckey_p, _ch = pending_put_keys[display_path]
                            cache_obj.put_analysis(ckey_p, display_path, built_rep, default_root=default_cache_root)
                else:
                    cg = resolution.call_graph
                    node_names: set[str] = set(cg.functions) | set(cg.modules)
                    for edge in cg.edges:
                        node_names.add(edge.caller)
                        node_names.add(edge.callee)
                    res_e = sum(1 for e in cg.edges if e.resolved)
                    cross_e = sum(
                        1
                        for e in cg.edges
                        if e.resolved and e.callee_module is not None and e.callee_module != e.caller_module
                    )
                    project_ip_stats = InterproceduralStats(
                        function_count=len(cg.functions),
                        summary_count=0,
                        call_graph_nodes=len(node_names),
                        call_graph_edges=len(cg.edges),
                        resolved_edges=res_e,
                        unresolved_edges=len(cg.edges) - res_e,
                        recursive_functions=len(cg.recursive_functions),
                        scc_count=len(cg.sccs),
                        total_iterations=0,
                        module_count=len(resolution.modules_by_id),
                        import_edges=len(cg.import_edges),
                        cross_module_edges=cross_e,
                    )

            for _fp, display_path, _txt, _mode, content_hash in loaded_entries:
                if display_path not in file_reports:
                    continue
                rep = file_reports[display_path]
                if cache_obj is not None:
                    curr_hashes[display_path] = content_hash
                file_meta[display_path] = py_meta_tmp[display_path]
                analyzed_files.append(display_path)
                file_to_content[display_path] = tuple(dep.content for dep in rep.dependencies)
                file_to_unknown[display_path] = rep.unknown_references
                if rep.unknown_references:
                    unknown_by_file[display_path] = rep.unknown_references
                for dep in rep.dependencies:
                    key = (dep.category, dep.name)
                    if key not in agg_deps:
                        agg_deps[key] = (dep.content, [], [])
                    agg_deps[key][1].append(display_path)
                    agg_deps[key][2].extend(dep.locations)
                    cat_buckets.setdefault(dep.category, {})[dep.name] = dep.content
                    content_to_files.setdefault(key, []).append(display_path)
        else:
            for fpath in candidate_files:
                if root_path is not None:
                    fp_posix = fpath.as_posix()
                    display_path = (
                        fp_posix[len(root_prefix):]
                        if fp_posix.startswith(root_prefix)
                        else fpath.relative_to(root_path).as_posix()
                    )
                else:
                    display_path = fpath.as_posix()
                try:
                    text = fpath.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    skipped.append(
                        SkippedFile(
                            path=display_path,
                            reason="unreadable",
                            message=str(exc),
                        )
                    )
                    continue

                mode = "mlog" if fpath.suffix.lower() == ".mlog" else "python"
                content_hash = hash_source_content(text) if cache_obj is not None else ""
                ckey = ""

                rep = None
                if cache_obj is not None:
                    ckey = cache_obj.build_key(
                        kind="analysis",
                        file_key=display_path,
                        content_hash=content_hash,
                        extension=fpath.suffix,
                        mode=mode,
                        dataflow=effective_dataflow,
                        explain=effective_explain,
                        registry_fingerprint=reg_fp,
                        interprocedural=effective_interproc,
                    )
                    rep = cache_obj.get_analysis(ckey, default_root=default_cache_root)
                    if rep is not None:
                        cache_hits += 1
                    else:
                        try:
                            rep = analyze_content(
                                text,
                                mode=mode,
                                filename=display_path,
                                dataflow=effective_dataflow,
                                options=options,
                                interprocedural=effective_interproc,
                            )
                        except _PARSE_ERRORS as exc:
                            skipped.append(
                                SkippedFile(
                                    path=display_path,
                                    reason="parse_error",
                                    message=str(exc),
                                )
                            )
                            continue
                        except Exception as exc:  # noqa: BLE001 - isolate unexpected per-file analyzer failure without mislabeling as parse_error
                            skipped.append(
                                SkippedFile(
                                    path=display_path,
                                    reason="analysis_error",
                                    message=f"{type(exc).__name__}: {exc}",
                                )
                            )
                            continue
                        cache_misses += 1
                        cache_obj.put_analysis(ckey, display_path, rep, default_root=default_cache_root)
                else:
                    try:
                        rep = analyze_content(
                            text,
                            mode=mode,
                            filename=display_path,
                            dataflow=effective_dataflow,
                            options=options,
                            interprocedural=effective_interproc,
                        )
                    except _PARSE_ERRORS as exc:
                        skipped.append(
                            SkippedFile(
                                path=display_path,
                                reason="parse_error",
                                message=str(exc),
                            )
                        )
                        continue
                    except Exception as exc:  # noqa: BLE001 - isolate unexpected per-file analyzer failure without mislabeling as parse_error
                        skipped.append(
                            SkippedFile(
                                path=display_path,
                                reason="analysis_error",
                                message=f"{type(exc).__name__}: {exc}",
                            )
                        )
                        continue

                if cache_obj is not None:
                    curr_hashes[display_path] = content_hash
                file_meta[display_path] = (text, content_hash, fpath.suffix, ckey)
                analyzed_files.append(display_path)
                file_reports[display_path] = rep
                file_to_content[display_path] = tuple(dep.content for dep in rep.dependencies)
                file_to_unknown[display_path] = rep.unknown_references
                if rep.unknown_references:
                    unknown_by_file[display_path] = rep.unknown_references

                for dep in rep.dependencies:
                    key = (dep.category, dep.name)
                    if key not in agg_deps:
                        agg_deps[key] = (dep.content, [], [])
                    agg_deps[key][1].append(display_path)
                    agg_deps[key][2].extend(dep.locations)
                    cat_buckets.setdefault(dep.category, {})[dep.name] = dep.content
                    content_to_files.setdefault(key, []).append(display_path)

        prev_snapshot: dict[str, str] = {}
        if cache_obj is not None:
            prev_snapshot = cache_obj.get_snapshot(
                scope_key,
                default_root=default_cache_root,
                registry_fingerprint=reg_fp,
            )
            cache_obj.save_snapshot(
                scope_key,
                curr_hashes,
                default_root=default_cache_root,
                registry_fingerprint=reg_fp,
            )

    project_deps = tuple(
        ProjectContentDependency(
            content=cdef,
            category=cdef.content_type,
            name=cdef.name,
            logic_id=cdef.logic_id,
            token=cdef.mlog_token,
            files=tuple(sorted(set(f_list))),
            file_count=len(set(f_list)),
            total_count=len(locs),
            locations=tuple(locs),
        )
        for (_ct, _name), (cdef, f_list, locs) in sorted(
            agg_deps.items(),
            key=lambda item: (item[0][0].value, item[0][1]),
        )
    )

    graph = ProjectDependencyGraph(
        file_to_content=file_to_content,
        file_to_unknown=file_to_unknown,
        category_to_content={
            ct: tuple(cdefs[name] for name in sorted(cdefs.keys()))
            for ct, cdefs in cat_buckets.items()
        },
        content_to_files={
            key: tuple(sorted(set(f_list)))
            for key, f_list in content_to_files.items()
        },
    )

    stats: Optional[CacheStats] = None
    if cache_obj is not None:
        added, modified, removed, unchanged = classify_snapshot_changes(prev_snapshot, curr_hashes)
        stats = CacheStats(
            enabled=True,
            hits=cache_hits,
            misses=cache_misses,
            added_files=added,
            modified_files=modified,
            removed_files=removed,
            unchanged_files=unchanged,
            total_cached_entries=cache_obj.total_mem_entries,
            persisted=cache_obj.options.persist,
            backend=cache_obj.active_backend_name,
            corrupt_entries_ignored=cache_obj.corrupt_entries_ignored,
            disk_errors=cache_obj.disk_errors,
        )
        cache_obj.last_stats = stats

    report = ProjectContentReport(
        root=root_label,
        mindustry_version=MINDUSTRY_VERSION,
        files=tuple(analyzed_files),
        file_reports=file_reports,
        dependencies=project_deps,
        unknown_by_file=unknown_by_file,
        skipped_files=tuple(skipped),
        graph=graph,
        cache_stats=stats,
        call_graph=project_call_graph,
        interprocedural_stats=project_ip_stats,
    )
    return report, file_meta, default_cache_root, cache_obj


def analyze_project(
    target: Union[str, Path, Iterable[Union[str, Path]]],
    *,
    recursive: bool = True,
    exclude_dirs: Optional[Iterable[str]] = None,
    extensions: tuple[str, ...] = (".py", ".mlog"),
    dataflow: bool = False,
    options: Optional[AnalysisOptions] = None,
    cache: Optional[Union[bool, AnalysisCache, CacheOptions]] = None,
    interprocedural: bool = False,
) -> ProjectContentReport:
    """Analyze a project directory or collection of Python DSL / ``.mlog`` files."""
    report, _meta, _croot, _cobj = _analyze_project_internal(
        target,
        recursive=recursive,
        exclude_dirs=exclude_dirs,
        extensions=extensions,
        dataflow=dataflow,
        options=options,
        cache=cache,
        interprocedural=interprocedural,
    )
    return report


__all__ = [
    "DEFAULT_EXCLUDE_DIRS",
    "AnalysisOptions",
    "CallEdge",
    "CallGraph",
    "ContentDependency",
    "ContentDependencyReport",
    "ContentInferenceRecord",
    "ContentReferenceLocation",
    "ExplanationStep",
    "InferenceStatus",
    "InterproceduralStats",
    "ProjectContentDependency",
    "ProjectContentReport",
    "ProjectDependencyGraph",
    "ProvenanceKind",
    "SkippedFile",
    "UnknownContentReference",
    "analyze_content",
    "analyze_project",
    "build_call_graph",
    "build_project_call_graph",
]

"""Static Content Intelligence and Validation layer for Mindustry Logic (Python DSL and .mlog)."""

from __future__ import annotations

import ast
import difflib
import json
from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Optional, Union

from .content import (
    MINDUSTRY_VERSION,
    BlockDef,
    ContentDef,
    ContentType,
    SectorDef,
    StatusEffectDef,
    content as _content_db,
)
from .content_analyzer import (
    AnalysisOptions,
    ContentDependencyReport,
    ContentReferenceLocation,
    ProjectContentReport,
    UnknownContentReference,
    _analyze_project_internal,
    _detect_source_kind,
    _get_non_content_builtin_tokens,
    _get_token_index,
    analyze_content,
)
from .content_cache import (
    AnalysisCache,
    CacheOptions,
    CacheStats,
    resolve_cache_arg,
)
from .content_dataflow import (
    UNKNOWN_VAL,
    AbstractVal,
    ContentInferenceRecord,
    InferenceStatus,
    _collect_match_pattern_names,
    _ContentVal,
    _is_irrefutable_match_case,
    _ScalarVal,
    assign_target,
    collect_assigned_and_mutated_names,
    eval_python_expr,
    join_envs,
    resolve_at_token_value,
    resolve_lookup_by_id,
    scan_python_content_imports,
)
from .content_explain import (
    AnalysisTrace,
    DiagnosticExplanation,
    _match_inferences_for_diagnostic,
    build_analysis_trace,
    explain_diagnostic,
)
from .decompiler.parser import parse_mlog
from .decompiler.semantics import get_instruction_dest_vars
from .errors import CompileError
from .mlog_registry import ENUM_CLASS_TO_REGISTRY, REG_LOOKUP_TYPES
from .parser import CONTENT_COLLECTION_NAMES, resolve_content_attr_chain


class DiagnosticSeverity(str, Enum):
    """Severity levels for static content validation diagnostics."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


_SEVERITY_ORDER: dict[DiagnosticSeverity, int] = {
    DiagnosticSeverity.ERROR: 0,
    DiagnosticSeverity.WARNING: 1,
    DiagnosticSeverity.INFO: 2,
}

_CONTENT_ENUM_CLASSES: set[str] = {
    "Items",
    "Liquids",
    "Units",
    "Teams",
    "StatusEffects",
    "Weathers",
}


def _coerce_severity(value: Union[DiagnosticSeverity, str]) -> DiagnosticSeverity:
    if isinstance(value, DiagnosticSeverity):
        return value
    return DiagnosticSeverity(value.lower())


@dataclass(frozen=True)
class ContentDiagnostic:
    """Structured diagnostic emitted by static content validation."""

    code: str
    severity: DiagnosticSeverity
    message: str
    file: str = "<stdin>"
    location: Optional[ContentReferenceLocation] = None
    related_contents: tuple[str, ...] = ()
    suggestion: Optional[str] = None
    inference_records: tuple[ContentInferenceRecord, ...] = ()

    @property
    def line(self) -> Optional[int]:
        """1-based source line number if a location is attached."""
        return self.location.line if self.location is not None else None

    @property
    def column(self) -> Optional[int]:
        """0-based source column offset if a location is attached."""
        return self.location.column if self.location is not None else None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "code": self.code,
            "severity": self.severity.value,
            "message": self.message,
            "file": self.file,
            "location": self.location.to_dict() if self.location is not None else None,
            "related_contents": list(self.related_contents),
            "suggestion": self.suggestion,
        }


def _sort_diagnostics(diags: Iterable[ContentDiagnostic]) -> tuple[ContentDiagnostic, ...]:
    return tuple(
        sorted(
            diags,
            key=lambda d: (
                _SEVERITY_ORDER[d.severity],
                d.file,
                d.location.line if d.location is not None else 0,
                d.location.column if d.location is not None else 0,
                d.code,
                d.message,
            ),
        )
    )


def _filter_diagnostics(
    diagnostics: Sequence[ContentDiagnostic],
    *,
    severity: Optional[Union[DiagnosticSeverity, str]] = None,
    min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
    code: Optional[str] = None,
    file: Optional[str] = None,
) -> tuple[ContentDiagnostic, ...]:
    sev_exact = _coerce_severity(severity) if severity is not None else None
    sev_min = _coerce_severity(min_severity) if min_severity is not None else None
    result: list[ContentDiagnostic] = []
    for d in diagnostics:
        if sev_exact is not None and d.severity != sev_exact:
            continue
        if sev_min is not None and _SEVERITY_ORDER[d.severity] > _SEVERITY_ORDER[sev_min]:
            continue
        if code is not None and d.code != code:
            continue
        if file is not None and d.file != file:
            continue
        result.append(d)
    return tuple(result)


@dataclass(frozen=True)
class ContentValidationReport:
    """Single-file static content validation report."""

    source_kind: str
    mindustry_version: str
    filename: str
    dependency_report: ContentDependencyReport
    diagnostics: tuple[ContentDiagnostic, ...]

    def filter(
        self,
        *,
        severity: Optional[Union[DiagnosticSeverity, str]] = None,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
    ) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics matching the given severity and/or code filters."""
        return _filter_diagnostics(
            self.diagnostics,
            severity=severity,
            min_severity=min_severity,
            code=code,
        )

    def by_severity(self, severity: Union[DiagnosticSeverity, str]) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics with the specified exact *severity*."""
        return self.filter(severity=severity)

    def by_code(self, code: str) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics with the specified diagnostic *code*."""
        return self.filter(code=code)

    @property
    def errors(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``error`` severity."""
        return self.by_severity(DiagnosticSeverity.ERROR)

    @property
    def warnings(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``warning`` severity."""
        return self.by_severity(DiagnosticSeverity.WARNING)

    @property
    def infos(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``info`` severity."""
        return self.by_severity(DiagnosticSeverity.INFO)

    @property
    def has_errors(self) -> bool:
        """True if at least one ``error`` diagnostic was reported."""
        return len(self.errors) > 0

    @property
    def is_valid(self) -> bool:
        """True if no ``error`` diagnostics were reported."""
        return not self.has_errors

    @property
    def summary(self) -> dict[str, Any]:
        """Summary counts by severity and diagnostic code."""
        by_code: dict[str, int] = {}
        for d in self.diagnostics:
            by_code[d.code] = by_code.get(d.code, 0) + 1
        return {
            "filename": self.filename,
            "source_kind": self.source_kind,
            "mindustry_version": self.mindustry_version,
            "is_valid": self.is_valid,
            "total_diagnostics": len(self.diagnostics),
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "info": len(self.infos),
            "by_code": by_code,
        }

    def explain_diagnostic(self, diagnostic: ContentDiagnostic) -> DiagnosticExplanation:
        """Return a structured provenance explanation for *diagnostic*."""
        return explain_diagnostic(diagnostic, self)

    def trace(self) -> AnalysisTrace:
        """Build an :class:`AnalysisTrace` from this report without re-parsing."""
        return build_analysis_trace(self)

    def to_dict(
        self,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
    ) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        filtered = self.filter(min_severity=min_severity, code=code)
        payload: dict[str, Any] = {
            "summary": self.summary,
            "diagnostics": [d.to_dict() for d in filtered],
            "dependency_summary": self.dependency_report.summary,
        }
        if include_explanations:
            payload["explanations"] = [
                explain_diagnostic(d, self).to_dict() for d in filtered
            ]
        return payload

    def to_json(
        self,
        indent: Optional[int] = 2,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
    ) -> str:
        """Serialize the validation report to a JSON string."""
        return json.dumps(
            self.to_dict(
                min_severity=min_severity,
                code=code,
                include_explanations=include_explanations,
            ),
            indent=indent,
        )

    def to_markdown(
        self,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
    ) -> str:
        """Format the validation report as a human-readable Markdown document."""
        filtered = self.filter(min_severity=min_severity, code=code)
        lines: list[str] = [
            f"# Content Validation Report ({self.mindustry_version})",
            "",
            f"- **File**: `{self.filename}` (`{self.source_kind}`)",
            f"- **Valid (no errors)**: {'yes' if self.is_valid else 'no'}",
            f"- **Errors**: {len(self.errors)} | **Warnings**: {len(self.warnings)} | **Info**: {len(self.infos)}",
            "",
        ]
        if not filtered:
            lines.append("No diagnostics matched the active filter.")
            lines.append("")
            if include_explanations and self.dependency_report.inference_records:
                lines.append(self.trace().to_markdown())
            return "\n".join(lines)

        _append_markdown_diagnostic_sections(lines, filtered)
        if include_explanations:
            lines.append(
                AnalysisTrace(
                    diagnostic_explanations=tuple(
                        explain_diagnostic(d, self) for d in filtered
                    )
                ).to_markdown()
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class ProjectValidationReport:
    """Project-wide static content validation report."""

    root: str
    mindustry_version: str
    project_report: ProjectContentReport
    file_reports: dict[str, ContentValidationReport]
    diagnostics: tuple[ContentDiagnostic, ...]
    cache_stats: Optional[CacheStats] = None

    def filter(
        self,
        *,
        severity: Optional[Union[DiagnosticSeverity, str]] = None,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        file: Optional[str] = None,
    ) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics matching the given severity, code, and/or file filters."""
        return _filter_diagnostics(
            self.diagnostics,
            severity=severity,
            min_severity=min_severity,
            code=code,
            file=file,
        )

    def by_severity(self, severity: Union[DiagnosticSeverity, str]) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics with the specified exact *severity*."""
        return self.filter(severity=severity)

    def by_code(self, code: str) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics with the specified diagnostic *code*."""
        return self.filter(code=code)

    def for_file(self, path: Union[str, Path]) -> tuple[ContentDiagnostic, ...]:
        """Return diagnostics belonging to *path*."""
        return self.filter(file=str(path))

    @property
    def errors(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``error`` severity."""
        return self.by_severity(DiagnosticSeverity.ERROR)

    @property
    def warnings(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``warning`` severity."""
        return self.by_severity(DiagnosticSeverity.WARNING)

    @property
    def infos(self) -> tuple[ContentDiagnostic, ...]:
        """Diagnostics with ``info`` severity."""
        return self.by_severity(DiagnosticSeverity.INFO)

    @property
    def has_errors(self) -> bool:
        """True if at least one ``error`` diagnostic was reported."""
        return len(self.errors) > 0

    @property
    def is_valid(self) -> bool:
        """True if no ``error`` diagnostics were reported."""
        return not self.has_errors

    @property
    def summary(self) -> dict[str, Any]:
        """Summary counts across files, severities, and diagnostic codes."""
        by_code: dict[str, int] = {}
        for d in self.diagnostics:
            by_code[d.code] = by_code.get(d.code, 0) + 1
        return {
            "root": self.root,
            "mindustry_version": self.mindustry_version,
            "total_files": self.project_report.total_files,
            "total_skipped": self.project_report.total_skipped,
            "is_valid": self.is_valid,
            "total_diagnostics": len(self.diagnostics),
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "info": len(self.infos),
            "by_code": by_code,
        }

    def explain_diagnostic(self, diagnostic: ContentDiagnostic) -> DiagnosticExplanation:
        """Return a structured provenance explanation for *diagnostic*."""
        return explain_diagnostic(diagnostic, self)

    def trace(self) -> AnalysisTrace:
        """Build an :class:`AnalysisTrace` from this project report without re-parsing."""
        return build_analysis_trace(self)

    def to_dict(
        self,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
        include_cache_stats: bool = False,
    ) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        filtered = self.filter(min_severity=min_severity, code=code)
        payload: dict[str, Any] = {
            "summary": self.summary,
            "diagnostics": [d.to_dict() for d in filtered],
            "project_summary": self.project_report.summary,
        }
        if include_explanations:
            payload["explanations"] = [
                explain_diagnostic(d, self).to_dict() for d in filtered
            ]
        if include_cache_stats and self.cache_stats is not None:
            payload["cache_stats"] = self.cache_stats.to_dict()
        return payload

    def to_json(
        self,
        indent: Optional[int] = 2,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
        include_cache_stats: bool = False,
    ) -> str:
        """Serialize the project validation report to a JSON string."""
        return json.dumps(
            self.to_dict(
                min_severity=min_severity,
                code=code,
                include_explanations=include_explanations,
                include_cache_stats=include_cache_stats,
            ),
            indent=indent,
        )

    def to_markdown(
        self,
        *,
        min_severity: Optional[Union[DiagnosticSeverity, str]] = None,
        code: Optional[str] = None,
        include_explanations: bool = False,
    ) -> str:
        """Format the project validation report as a human-readable Markdown document."""
        filtered = self.filter(min_severity=min_severity, code=code)
        lines: list[str] = [
            f"# Project Content Validation Report ({self.mindustry_version})",
            "",
            f"- **Root**: `{self.root}`",
            f"- **Files analyzed**: {self.project_report.total_files}",
            f"- **Skipped files**: {self.project_report.total_skipped}",
            f"- **Valid (no errors)**: {'yes' if self.is_valid else 'no'}",
            f"- **Errors**: {len(self.errors)} | **Warnings**: {len(self.warnings)} | **Info**: {len(self.infos)}",
            "",
        ]
        if not filtered:
            lines.append("No diagnostics matched the active filter.")
            lines.append("")
            if include_explanations:
                trace = self.trace()
                if trace.inference_explanations:
                    lines.append(trace.to_markdown())
            return "\n".join(lines)

        _append_markdown_diagnostic_sections(lines, filtered)
        if include_explanations:
            lines.append(
                AnalysisTrace(
                    diagnostic_explanations=tuple(
                        explain_diagnostic(d, self) for d in filtered
                    )
                ).to_markdown()
            )
        return "\n".join(lines)


def _append_markdown_diagnostic_sections(
    lines: list[str],
    diagnostics: Sequence[ContentDiagnostic],
) -> None:
    sections = (
        ("Errors", DiagnosticSeverity.ERROR),
        ("Warnings", DiagnosticSeverity.WARNING),
        ("Informational", DiagnosticSeverity.INFO),
    )
    for title, sev in sections:
        group = [d for d in diagnostics if d.severity == sev]
        if not group:
            continue
        lines.extend(
            [
                f"## {title} ({len(group)})",
                "",
                "| Code | File | Line | Message | Related | Suggestion |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for d in group:
            line_str = str(d.line) if d.line is not None else "-"
            related = ", ".join(f"`{r}`" for r in d.related_contents) if d.related_contents else "-"
            sugg = d.suggestion or "-"
            lines.append(
                f"| `{d.code}` | `{d.file}` | {line_str} | {d.message} | {related} | {sugg} |"
            )
        lines.append("")


def _suggest_token(token: str) -> Optional[str]:
    if not token.startswith("@"):
        return None
    all_tokens = set(_get_token_index().keys()) | _get_non_content_builtin_tokens()
    matches = difflib.get_close_matches(token, sorted(all_tokens), n=1, cutoff=0.6)
    if matches:
        return f"Did you mean '{matches[0]}'? Otherwise, verify this modded token is loaded at runtime."
    return f"Token '{token}' is not in vanilla Mindustry {MINDUSTRY_VERSION}; verify it is provided by a mod."


def _classify_unknown_reference(unk: UnknownContentReference, filename: str) -> list[ContentDiagnostic]:
    """Convert an analyzer UnknownContentReference into typed ContentDiagnostic(s)."""
    results: list[ContentDiagnostic] = []
    locs: tuple[Optional[ContentReferenceLocation], ...] = (
        unk.locations if unk.locations else (None,)
    )
    for loc in locs:
        file_name = loc.filename if loc is not None else filename
        if unk.reason == "category_mismatch":
            candidate_labels = tuple(
                c.mlog_token or c.name for c in unk.candidates
            ) or (unk.token,)
            results.append(
                ContentDiagnostic(
                    code="MLOG-C001",
                    severity=DiagnosticSeverity.ERROR,
                    message=unk.message,
                    file=file_name,
                    location=loc,
                    related_contents=candidate_labels,
                    suggestion="Use a content reference matching the required category for this operation.",
                )
            )
        elif unk.reason == "ambiguous_token":
            candidate_labels = tuple(
                f"{c.content_type.value}:{c.name}" for c in unk.candidates
            )
            results.append(
                ContentDiagnostic(
                    code="MLOG-C004",
                    severity=DiagnosticSeverity.ERROR,
                    message=unk.message,
                    file=file_name,
                    location=loc,
                    related_contents=candidate_labels or (unk.token,),
                    suggestion="Disambiguate the token using an explicit mlog.content.<category>.<name> reference.",
                )
            )
        elif unk.reason == "unknown_token":
            msg = unk.message
            if "unknown content collection" in msg:
                results.append(
                    ContentDiagnostic(
                        code="MLOG-C002",
                        severity=DiagnosticSeverity.ERROR,
                        message=msg,
                        file=file_name,
                        location=loc,
                        related_contents=(unk.token,),
                        suggestion=f"Use a valid content collection: {', '.join(CONTENT_COLLECTION_NAMES)}.",
                    )
                )
            elif not unk.token.startswith("@"):
                results.append(
                    ContentDiagnostic(
                        code="MLOG-C003",
                        severity=DiagnosticSeverity.ERROR,
                        message=msg,
                        file=file_name,
                        location=loc,
                        related_contents=(unk.token,),
                        suggestion=f"Use a content definition available in Mindustry {MINDUSTRY_VERSION}.",
                    )
                )
            else:
                results.append(
                    ContentDiagnostic(
                        code="MLOG-C010",
                        severity=DiagnosticSeverity.WARNING,
                        message=msg,
                        file=file_name,
                        location=loc,
                        related_contents=(unk.token,),
                        suggestion=_suggest_token(unk.token),
                    )
                )
    return results


@dataclass
class _UsageContext:
    """Operation-specific usages extracted without executing user code."""

    applied_statuses: list[tuple[StatusEffectDef, ContentReferenceLocation]]
    built_blocks: list[tuple[BlockDef, ContentReferenceLocation]]
    invalid_lookup_categories: list[tuple[str, ContentReferenceLocation]]


def _resolve_python_content_or_enum(
    node: ast.AST,
    content_aliases: set[str],
    collection_aliases: dict[str, str],
    filename: str,
) -> Optional[ContentDef]:
    if isinstance(node, ast.Attribute):
        try:
            resolved = resolve_content_attr_chain(
                node, content_aliases, collection_aliases, filename
            )
        except CompileError:
            resolved = None
        if resolved is not None and resolved[0] in ("def", "prop"):
            return resolved[2]
        if isinstance(node.value, ast.Name) and node.value.id in _CONTENT_ENUM_CLASSES:
            reg = ENUM_CLASS_TO_REGISTRY.get(node.value.id)
            if reg is not None:
                entry = reg.by_source_name.get(node.attr.upper())
                if entry is not None:
                    matches = _get_token_index().get(entry.mlog_token, ())
                    if len(matches) == 1:
                        return matches[0]
    elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("@"):
        matches = _get_token_index().get(node.value, ())
        if len(matches) == 1:
            return matches[0]
    return None


def _collect_python_usage_context(
    source: str,
    filename: str,
    *,
    dataflow: bool = False,
) -> _UsageContext:
    ctx = _UsageContext(applied_statuses=[], built_blocks=[], invalid_lookup_categories=[])
    tree = ast.parse(source, filename=filename)
    content_aliases, collection_aliases = scan_python_content_imports(tree)

    if not dataflow:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func_name: Optional[str] = None
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                func_name = f"{node.func.value.id}.{node.func.attr}"

            if func_name == "status.apply" and len(node.args) >= 2:
                cdef = _resolve_python_content_or_enum(
                    node.args[1], content_aliases, collection_aliases, filename
                )
                if isinstance(cdef, StatusEffectDef):
                    ctx.applied_statuses.append(
                        (
                            cdef,
                            ContentReferenceLocation(
                                filename=filename,
                                line=getattr(node.args[1], "lineno", 1),
                                column=getattr(node.args[1], "col_offset", 0),
                                opcode="status.apply",
                            ),
                        )
                    )
            elif func_name == "ucontrol.build" and len(node.args) >= 3:
                cdef = _resolve_python_content_or_enum(
                    node.args[2], content_aliases, collection_aliases, filename
                )
                if isinstance(cdef, BlockDef):
                    ctx.built_blocks.append(
                        (
                            cdef,
                            ContentReferenceLocation(
                                filename=filename,
                                line=getattr(node.args[2], "lineno", 1),
                                column=getattr(node.args[2], "col_offset", 0),
                                opcode="ucontrol.build",
                            ),
                        )
                    )
        return ctx

    def _scan_expr(node: ast.AST, env: dict[str, AbstractVal]) -> None:
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            fname: Optional[str] = None
            if isinstance(sub.func, ast.Name):
                fname = sub.func.id
            elif isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name):
                fname = f"{sub.func.value.id}.{sub.func.attr}"

            if fname == "status.apply" and len(sub.args) >= 2:
                val = eval_python_expr(
                    sub.args[1], env, content_aliases, collection_aliases, filename, _get_token_index
                )
                if isinstance(val, _ContentVal) and isinstance(val.cdef, StatusEffectDef):
                    ctx.applied_statuses.append(
                        (
                            val.cdef,
                            ContentReferenceLocation(
                                filename=filename,
                                line=getattr(sub.args[1], "lineno", 1),
                                column=getattr(sub.args[1], "col_offset", 0),
                                opcode="status.apply",
                            ),
                        )
                    )
            elif fname == "ucontrol.build" and len(sub.args) >= 3:
                val = eval_python_expr(
                    sub.args[2], env, content_aliases, collection_aliases, filename, _get_token_index
                )
                if isinstance(val, _ContentVal) and isinstance(val.cdef, BlockDef):
                    ctx.built_blocks.append(
                        (
                            val.cdef,
                            ContentReferenceLocation(
                                filename=filename,
                                line=getattr(sub.args[2], "lineno", 1),
                                column=getattr(sub.args[2], "col_offset", 0),
                                opcode="ucontrol.build",
                            ),
                        )
                    )

    def _walk_stmts(stmts: Sequence[ast.stmt], env: dict[str, AbstractVal]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef):
                _walk_stmts(stmt.body, {})
            elif isinstance(stmt, ast.Assign):
                _scan_expr(stmt.value, env)
                rhs_val = eval_python_expr(
                    stmt.value, env, content_aliases, collection_aliases, filename, _get_token_index
                )
                for target in stmt.targets:
                    assign_target(target, rhs_val, env)
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _scan_expr(stmt.value, env)
                    rhs_val = eval_python_expr(
                        stmt.value, env, content_aliases, collection_aliases, filename, _get_token_index
                    )
                    assign_target(stmt.target, rhs_val, env)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env)
            elif isinstance(stmt, ast.AugAssign):
                _scan_expr(stmt.value, env)
                assign_target(stmt.target, UNKNOWN_VAL, env)
            elif isinstance(stmt, ast.Delete):
                for target in stmt.targets:
                    assign_target(target, UNKNOWN_VAL, env)
            elif isinstance(stmt, ast.If):
                _scan_expr(stmt.test, env)
                then_env = dict(env)
                else_env = dict(env)
                _walk_stmts(stmt.body, then_env)
                _walk_stmts(stmt.orelse, else_env)
                merged = join_envs(then_env, else_env)
                env.clear()
                env.update(merged)
            elif isinstance(stmt, (ast.While, ast.For, ast.AsyncFor)):
                killed = collect_assigned_and_mutated_names(stmt.body)
                for name in killed:
                    env.pop(name, None)
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    _scan_expr(stmt.iter, env)
                    assign_target(stmt.target, UNKNOWN_VAL, env)
                else:
                    _scan_expr(stmt.test, env)
                _walk_stmts(stmt.body, dict(env))
                for name in killed:
                    env.pop(name, None)
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    assign_target(stmt.target, UNKNOWN_VAL, env)
                if stmt.orelse:
                    _walk_stmts(stmt.orelse, env)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    _scan_expr(item.context_expr, env)
                    if item.optional_vars is not None:
                        assign_target(item.optional_vars, UNKNOWN_VAL, env)
                _walk_stmts(stmt.body, env)
            elif type(stmt).__name__ == "Match":
                match_stmt: Any = stmt
                _scan_expr(match_stmt.subject, env)
                pre_env = dict(env)
                branch_envs: list[dict[str, AbstractVal]] = []
                for case in match_stmt.cases:
                    c_env = dict(pre_env)
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    for pname in pat_names:
                        c_env[pname] = UNKNOWN_VAL
                    if case.guard is not None:
                        _scan_expr(case.guard, c_env)
                    _walk_stmts(case.body, c_env)
                    branch_envs.append(c_env)
                if not any(_is_irrefutable_match_case(c) for c in match_stmt.cases):
                    branch_envs.append(pre_env)
                if branch_envs:
                    cur = branch_envs[0]
                    for b in branch_envs[1:]:
                        cur = join_envs(cur, b)
                    env.clear()
                    env.update(cur)
            elif isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt_v: Any = stmt
                pre_env = dict(env)
                try_written = collect_assigned_and_mutated_names(try_stmt_v.body)
                try_env = dict(pre_env)
                _walk_stmts(try_stmt_v.body, try_env)
                if try_stmt_v.orelse:
                    _walk_stmts(try_stmt_v.orelse, try_env)
                cur = try_env
                for h in try_stmt_v.handlers:
                    h_env = dict(pre_env)
                    for wn in try_written:
                        h_env.pop(wn, None)
                    if h.name:
                        h_env.pop(h.name, None)
                    _walk_stmts(h.body, h_env)
                    cur = join_envs(cur, h_env)
                env.clear()
                env.update(cur)
                if try_stmt_v.finalbody:
                    _walk_stmts(try_stmt_v.finalbody, env)
            elif isinstance(stmt, ast.Return) and stmt.value is not None:  # noqa: SIM114 - keep separate so mypy narrows Return.value to AST
                _scan_expr(stmt.value, env)
            elif isinstance(stmt, ast.Expr):
                _scan_expr(stmt.value, env)

    _walk_stmts(tree.body, {})
    return ctx


def _collect_mlog_usage_context(
    source: str,
    filename: str,
    *,
    dataflow: bool = False,
) -> _UsageContext:
    ctx = _UsageContext(applied_statuses=[], built_blocks=[], invalid_lookup_categories=[])
    instructions = parse_mlog(source, filename=filename)
    valid_lookup_types = {e.mlog_token for e in REG_LOOKUP_TYPES.entries}

    loop_kills: dict[int, set[str]] = {}
    if dataflow and instructions:
        written_at = {instr.address: set(get_instruction_dest_vars(instr)) for instr in instructions}
        for instr in instructions:
            if instr.opcode == "jump" and instr.args:
                try:
                    target = int(instr.args[0])
                except ValueError:
                    target = -1
                if 0 <= target <= instr.address:
                    killed = loop_kills.setdefault(target, set())
                    for addr in range(target, instr.address + 1):
                        killed.update(written_at.get(addr, ()))

    env: dict[str, AbstractVal] = {}
    pending_joins: dict[int, list[dict[str, AbstractVal]]] = {}
    fallthrough_active = True

    for instr in instructions:
        if dataflow:
            incoming = pending_joins.pop(instr.address, None)
            if incoming is not None:
                if not fallthrough_active:
                    merged_env = dict(incoming[0])
                    for branch_env in incoming[1:]:
                        merged_env = join_envs(merged_env, branch_env)
                    env = merged_env
                else:
                    for branch_env in incoming:
                        env = join_envs(env, branch_env)
                fallthrough_active = True
            elif not fallthrough_active:
                env = {}
                fallthrough_active = True
            for var_name in loop_kills.get(instr.address, ()):
                env.pop(var_name, None)

        loc = ContentReferenceLocation(
            filename=filename,
            line=instr.loc.line,
            column=0,
            address=instr.address,
            opcode=instr.opcode,
            context=instr.raw_text,
        )
        if instr.opcode == "lookup" and len(instr.args) >= 1:
            cat_arg = instr.args[0]
            if cat_arg not in valid_lookup_types:
                ctx.invalid_lookup_categories.append((cat_arg, loc))
            if dataflow and len(instr.args) >= 3 and cat_arg in valid_lookup_types:
                dest, idx_arg = instr.args[1], instr.args[2]
                idx_val: Optional[int] = None
                try:
                    idx_val = int(idx_arg)
                except ValueError:
                    iv = env.get(idx_arg)
                    if isinstance(iv, _ScalarVal) and isinstance(iv.value, int) and not isinstance(iv.value, bool):
                        idx_val = iv.value
                if idx_val is not None:
                    found = resolve_lookup_by_id(cat_arg, idx_val)
                    if found is not None:
                        env[dest] = _ContentVal(found)
                    else:
                        env.pop(dest, None)
                else:
                    env.pop(dest, None)
            continue

        if instr.opcode == "status" and len(instr.args) >= 3:
            # Mindustry 'status false <unit> <effect> <duration>' applies the effect
            if instr.args[0].lower() == "false":
                eff_arg = instr.args[2]
                if eff_arg.startswith("@"):
                    matches = _get_token_index().get(eff_arg, ())
                    for m in matches:
                        if isinstance(m, StatusEffectDef):
                            ctx.applied_statuses.append((m, loc))
                            break
                elif dataflow:
                    val = env.get(eff_arg)
                    if isinstance(val, _ContentVal) and isinstance(val.cdef, StatusEffectDef):
                        ctx.applied_statuses.append((val.cdef, loc))
        elif instr.opcode == "ucontrol" and len(instr.args) >= 4:
            if instr.args[0] == "build":
                blk_arg = instr.args[3]
                if blk_arg.startswith("@"):
                    matches = _get_token_index().get(blk_arg, ())
                    for m in matches:
                        if isinstance(m, BlockDef):
                            ctx.built_blocks.append((m, loc))
                            break
                elif dataflow:
                    val = env.get(blk_arg)
                    if isinstance(val, _ContentVal) and isinstance(val.cdef, BlockDef):
                        ctx.built_blocks.append((val.cdef, loc))
        elif dataflow and instr.opcode == "set" and len(instr.args) >= 2:
            dest, src_arg = instr.args[0], instr.args[1]
            if src_arg.startswith("@"):
                env[dest] = resolve_at_token_value(src_arg, _get_token_index)
            else:
                try:
                    env[dest] = _ScalarVal(int(src_arg))
                except ValueError:
                    if src_arg in env:
                        env[dest] = env[src_arg]
                    else:
                        env.pop(dest, None)
        elif dataflow:
            for dest_var in get_instruction_dest_vars(instr):
                env.pop(dest_var, None)

        if dataflow and instr.opcode == "jump" and instr.args:
            try:
                target = int(instr.args[0])
            except ValueError:
                target = -1
            if target > instr.address:
                pending_joins.setdefault(target, []).append(dict(env))
            if len(instr.args) > 1 and instr.args[1] == "always":
                fallthrough_active = False
    return ctx


def _planet_exclusivity_check(
    defs: Sequence[ContentDef],
    first_loc_by_key: dict[tuple[ContentType, str], ContentReferenceLocation],
    filename: str,
) -> Optional[ContentDiagnostic]:
    """Warn if resolved definitions require mutually exclusive Mindustry planets."""
    planet_sets: list[tuple[ContentDef, set[str]]] = []
    for cdef in defs:
        if isinstance(cdef, SectorDef):
            planet = _content_db.planet_of_sector(cdef)
            if planet is not None:
                planet_sets.append((cdef, {planet.name}))
        elif cdef.planets:
            planet_sets.append((cdef, set(cdef.planets)))

    if len(planet_sets) < 2:
        return None

    common = set(planet_sets[0][1])
    for _, pset in planet_sets[1:]:
        common &= pset
    if common:
        return None

    by_planet: dict[str, list[str]] = {}
    for cdef, pset in planet_sets:
        if len(pset) == 1:
            pname = next(iter(pset))
            by_planet.setdefault(pname, []).append(cdef.mlog_token or cdef.name)

    if len(by_planet) < 2:
        return None

    summary_parts = [
        f"{pname} ({', '.join(sorted(set(names))[:3])})"
        for pname, names in sorted(by_planet.items())
    ]
    related = tuple(
        sorted({name for names in by_planet.values() for name in names})[:6]
    )
    first_def = planet_sets[0][0]
    loc = first_loc_by_key.get((first_def.content_type, first_def.name))
    return ContentDiagnostic(
        code="MLOG-C013",
        severity=DiagnosticSeverity.WARNING,
        message=(
            "References mix content exclusive to different planets: "
            + " vs ".join(summary_parts)
            + "."
        ),
        file=filename,
        location=loc,
        related_contents=related,
        suggestion="Verify this script targets a mixed-tech or sandbox map; otherwise align content to a single planet.",
    )


def _relationship_diagnostics_for_report(
    dep_report: ContentDependencyReport,
    usage: _UsageContext,
    filename: str,
) -> list[ContentDiagnostic]:
    """Emit operation-aware and relationship-aware diagnostics from Content API metadata."""
    diags: list[ContentDiagnostic] = []
    deps_by_key: dict[tuple[ContentType, str], ContentDef] = {
        (d.category, d.name): d.content for d in dep_report.dependencies
    }
    first_loc_by_key: dict[tuple[ContentType, str], ContentReferenceLocation] = {
        (d.category, d.name): d.locations[0]
        for d in dep_report.dependencies
        if d.locations
    }

    # 1. Invalid lookup category in .mlog
    valid_lookup = sorted(e.mlog_token for e in REG_LOOKUP_TYPES.entries)
    for bad_cat, loc in usage.invalid_lookup_categories:
        matches = difflib.get_close_matches(bad_cat, valid_lookup, n=1)
        hint = f" Did you mean '{matches[0]}'?" if matches else ""
        diags.append(
            ContentDiagnostic(
                code="MLOG-C002",
                severity=DiagnosticSeverity.ERROR,
                message=f"Invalid lookup content category '{bad_cat}'.{hint}",
                file=filename,
                location=loc,
                related_contents=(bad_cat,),
                suggestion=f"Use one of: {', '.join(valid_lookup)}.",
            )
        )

    # 2. ucontrol.build targeting non-buildable / environment / privileged blocks
    for blk, loc in usage.built_blocks:
        if blk.privileged or not blk.is_buildable:
            reason = "privileged (world-processor only)" if blk.privileged else "non-buildable/environment"
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C011",
                    severity=DiagnosticSeverity.WARNING,
                    message=f"ucontrol.build targets {reason} block '{blk.name}'.",
                    file=filename,
                    location=loc,
                    related_contents=(blk.mlog_token or blk.name,),
                    suggestion="Use a standard buildable block or 'setblock' in a World Processor.",
                )
            )

    # 3. Opposite status effects both applied in the same file
    applied_by_name: dict[str, tuple[StatusEffectDef, ContentReferenceLocation]] = {}
    for st, loc in usage.applied_statuses:
        applied_by_name.setdefault(st.name, (st, loc))

    seen_opp_pairs: set[tuple[str, str]] = set()
    for st_name, (st_def, loc) in applied_by_name.items():
        for opp in _content_db.status_opposites(st_def):
            if opp.name in applied_by_name:
                pair = (min(st_name, opp.name), max(st_name, opp.name))
                if pair in seen_opp_pairs:
                    continue
                seen_opp_pairs.add(pair)
                diags.append(
                    ContentDiagnostic(
                        code="MLOG-C012",
                        severity=DiagnosticSeverity.WARNING,
                        message=(
                            f"Opposite status effects '{pair[0]}' and '{pair[1]}' are both applied; "
                            "they cancel each other in Mindustry."
                        ),
                        file=filename,
                        location=loc,
                        related_contents=(f"@{pair[0]}", f"@{pair[1]}"),
                        suggestion="Ensure these opposite effects are applied under mutually exclusive conditions or remove one.",
                    )
                )

    # 4. Planet exclusivity check (Serpulo vs Erekir)
    planet_diag = _planet_exclusivity_check(
        tuple(deps_by_key.values()), first_loc_by_key, filename
    )
    if planet_diag is not None:
        diags.append(planet_diag)

    # 5. Privileged block reference info (when not already flagged by ucontrol.build)
    built_block_names = {b.name for b, _ in usage.built_blocks}
    for dep in dep_report.blocks:
        blk_def = dep.content
        if isinstance(blk_def, BlockDef) and blk_def.privileged and blk_def.name not in built_block_names:
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C024",
                    severity=DiagnosticSeverity.INFO,
                    message=f"Block '{blk_def.name}' is privileged and only available in World Processor / map-editor contexts.",
                    file=filename,
                    location=dep.locations[0] if dep.locations else None,
                    related_contents=(blk_def.mlog_token or blk_def.name,),
                )
            )

    # 6. Relationship-aware informational observations
    # 6a. Status affinities
    status_deps = {d.name: d for d in dep_report.status_effects}
    seen_aff_pairs: set[tuple[str, str]] = set()
    for st_name, st_dep in status_deps.items():
        st_content = st_dep.content
        if isinstance(st_content, StatusEffectDef):
            for aff in _content_db.status_affinities(st_content):
                if aff.name in status_deps:
                    pair = (min(st_name, aff.name), max(st_name, aff.name))
                    if pair not in seen_aff_pairs:
                        seen_aff_pairs.add(pair)
                        diags.append(
                            ContentDiagnostic(
                                code="MLOG-C020",
                                severity=DiagnosticSeverity.INFO,
                                message=f"Status effects '{pair[0]}' and '{pair[1]}' have a reactive affinity in Mindustry.",
                                file=filename,
                                location=st_dep.locations[0] if st_dep.locations else None,
                                related_contents=(f"@{pair[0]}", f"@{pair[1]}"),
                            )
                        )

    # 6b. Liquid/Weather -> Status links
    for liq_dep in dep_report.liquids:
        liq_status = _content_db.status_for_liquid(liq_dep.name)
        if liq_status is not None and liq_status.name in status_deps:
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C021",
                    severity=DiagnosticSeverity.INFO,
                    message=f"Liquid '{liq_dep.name}' applies status effect '{liq_status.name}', both referenced in this file.",
                    file=filename,
                    location=liq_dep.locations[0] if liq_dep.locations else None,
                    related_contents=(liq_dep.token or liq_dep.name, liq_status.mlog_token or liq_status.name),
                )
            )

    for w_dep in dep_report.weathers:
        weather_status = _content_db.status_for_weather(w_dep.name)
        if weather_status is not None and weather_status.name in status_deps:
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C021",
                    severity=DiagnosticSeverity.INFO,
                    message=f"Weather '{w_dep.name}' applies status effect '{weather_status.name}', both referenced in this file.",
                    file=filename,
                    location=w_dep.locations[0] if w_dep.locations else None,
                    related_contents=(w_dep.token or w_dep.name, weather_status.mlog_token or weather_status.name),
                )
            )

    # 6c. Block construction requirements satisfied by referenced items
    item_names = {d.name for d in dep_report.items}
    for blk_dep in dep_report.blocks:
        req_blk = blk_dep.content
        if isinstance(req_blk, BlockDef) and req_blk.requirements:
            matched_items = [
                req_item.mlog_token or req_item.name
                for req_item, _amt in _content_db.requirements_for(req_blk)
                if req_item.name in item_names
            ]
            if matched_items:
                diags.append(
                    ContentDiagnostic(
                        code="MLOG-C022",
                        severity=DiagnosticSeverity.INFO,
                        message=(
                            f"Block '{req_blk.name}' shares referenced construction requirement items: "
                            + ", ".join(matched_items)
                            + "."
                        ),
                        file=filename,
                        location=blk_dep.locations[0] if blk_dep.locations else None,
                        related_contents=(req_blk.mlog_token or req_blk.name, *matched_items),
                    )
                )

    # 6d. Tech-tree parent/child links among referenced content
    referenced_names = {d.name for d in dep_report.dependencies}
    seen_tech_edges: set[tuple[str, str]] = set()
    for dep in dep_report.dependencies:
        parent = _content_db.tech_parent(dep.content)
        if parent is not None and parent.name in referenced_names:
            edge = (parent.name, dep.name)
            if edge not in seen_tech_edges:
                seen_tech_edges.add(edge)
                diags.append(
                    ContentDiagnostic(
                        code="MLOG-C023",
                        severity=DiagnosticSeverity.INFO,
                        message=f"Tech tree relationship: '{parent.name}' unlocks '{dep.name}'.",
                        file=filename,
                        location=dep.locations[0] if dep.locations else None,
                        related_contents=(
                            parent.mlog_token or parent.name,
                            dep.token or dep.name,
                        ),
                    )
                )

    # 6e. Ambiguous dataflow references (from branching / iteration merges)
    for rec in dep_report.ambiguous_references:
        cand_labels = tuple(c.mlog_token or c.name for c in rec.candidates)
        incompatible = (
            [c for c in rec.candidates if c.content_type not in rec.allowed_types]
            if rec.allowed_types is not None
            else []
        )
        if incompatible:
            expected = (
                ", ".join(t.value for t in rec.allowed_types)
                if rec.allowed_types
                else "a non-content runtime value"
            )
            bad_names = ", ".join(c.mlog_token or c.name for c in incompatible)
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C016",
                    severity=DiagnosticSeverity.WARNING,
                    message=(
                        f"Ambiguous reference '{rec.expression}' may resolve to incompatible content "
                        f"({bad_names}); expected {expected}."
                    ),
                    file=filename,
                    location=rec.location,
                    related_contents=cand_labels,
                    suggestion="Ensure every branch assigns a content type compatible with this operation.",
                    inference_records=(rec,),
                )
            )
        else:
            diags.append(
                ContentDiagnostic(
                    code="MLOG-C025",
                    severity=DiagnosticSeverity.INFO,
                    message=(
                        f"Ambiguous reference '{rec.expression}' resolves across control-flow branches to: "
                        + ", ".join(cand_labels)
                        + "."
                    ),
                    file=filename,
                    location=rec.location,
                    related_contents=cand_labels,
                    inference_records=(rec,),
                )
            )

    return diags


def _attach_inference_records(
    diags: Sequence[ContentDiagnostic],
    records: Sequence[ContentInferenceRecord],
) -> list[ContentDiagnostic]:
    if not records:
        return list(diags)
    attached: list[ContentDiagnostic] = []
    for d in diags:
        if d.inference_records:
            attached.append(d)
            continue
        matched = _match_inferences_for_diagnostic(d, records)
        if matched:
            attached.append(
                ContentDiagnostic(
                    code=d.code,
                    severity=d.severity,
                    message=d.message,
                    file=d.file,
                    location=d.location,
                    related_contents=d.related_contents,
                    suggestion=d.suggestion,
                    inference_records=matched,
                )
            )
        else:
            attached.append(d)
    return attached


def _validate_from_dependency_report(
    source: str,
    dep_report: ContentDependencyReport,
    *,
    resolved_mode: str,
    filename: str,
    dataflow: bool,
) -> ContentValidationReport:
    diags: list[ContentDiagnostic] = []
    for unk in dep_report.unknown_references:
        diags.extend(_classify_unknown_reference(unk, filename))

    if resolved_mode == "python":
        usage = _collect_python_usage_context(source, filename, dataflow=dataflow)
        if dataflow:
            seen_statuses = {(c.name, loc.line, loc.column) for c, loc in usage.applied_statuses}
            seen_blocks = {(b.name, loc.line, loc.column) for b, loc in usage.built_blocks}
            for rec in dep_report.inference_records:
                if rec.status != InferenceStatus.RESOLVED or rec.resolved is None:
                    continue
                if rec.location.opcode == "status.apply" and isinstance(rec.resolved, StatusEffectDef):
                    skey = (rec.resolved.name, rec.location.line, rec.location.column)
                    if skey not in seen_statuses:
                        seen_statuses.add(skey)
                        usage.applied_statuses.append((rec.resolved, rec.location))
                elif rec.location.opcode == "ucontrol.build" and isinstance(rec.resolved, BlockDef):
                    bkey = (rec.resolved.name, rec.location.line, rec.location.column)
                    if bkey not in seen_blocks:
                        seen_blocks.add(bkey)
                        usage.built_blocks.append((rec.resolved, rec.location))
    else:
        usage = _collect_mlog_usage_context(source, filename, dataflow=dataflow)

    diags.extend(_relationship_diagnostics_for_report(dep_report, usage, filename))
    linked_diags = _attach_inference_records(diags, dep_report.inference_records)

    return ContentValidationReport(
        source_kind=dep_report.source_kind,
        mindustry_version=dep_report.mindustry_version,
        filename=filename,
        dependency_report=dep_report,
        diagnostics=_sort_diagnostics(linked_diags),
    )


def validate_content(
    source: str,
    *,
    mode: str = "auto",
    filename: str = "<stdin>",
    dataflow: bool = False,
    options: Optional[AnalysisOptions] = None,
    interprocedural: bool = False,
) -> ContentValidationReport:
    """Validate a Python DSL or compiled ``.mlog`` program against Mindustry v160.7 rules.

    Reuses :func:`analyze_content` and the Mindustry Content API without
    executing user Python source.
    """
    if mode not in ("auto", "python", "mlog"):
        raise ValueError(f"Unsupported validation mode {mode!r}; expected 'auto', 'python', or 'mlog'.")

    effective_interproc = options.interprocedural if options is not None else interprocedural
    effective_dataflow = (
        (options.dataflow or options.explain or options.interprocedural)
        if options is not None
        else (dataflow or interprocedural)
    )
    resolved_mode = _detect_source_kind(source, filename) if mode == "auto" else mode
    dep_report = analyze_content(
        source,
        mode=resolved_mode,
        filename=filename,
        dataflow=effective_dataflow,
        options=options,
        interprocedural=effective_interproc,
    )
    return _validate_from_dependency_report(
        source,
        dep_report,
        resolved_mode=resolved_mode,
        filename=filename,
        dataflow=effective_dataflow,
    )


def validate_project(
    target: Union[str, Path, Iterable[Union[str, Path]]],
    *,
    recursive: bool = True,
    exclude_dirs: Optional[Iterable[str]] = None,
    extensions: tuple[str, ...] = (".py", ".mlog"),
    dataflow: bool = False,
    options: Optional[AnalysisOptions] = None,
    cache: Optional[Union[bool, AnalysisCache, CacheOptions]] = None,
    interprocedural: bool = False,
) -> ProjectValidationReport:
    """Validate all Python DSL and ``.mlog`` files in a project or file collection.

    Reuses :func:`analyze_project` and aggregates per-file and cross-file
    content diagnostics, optionally utilizing incremental :class:`AnalysisCache`.
    """
    effective_interproc = options.interprocedural if options is not None else interprocedural
    effective_dataflow = (
        (options.dataflow or options.explain or options.interprocedural)
        if options is not None
        else (dataflow or interprocedural)
    )
    effective_explain = options.explain if options is not None else False
    resolved_cache = resolve_cache_arg(cache)
    if resolved_cache is not None:
        resolved_cache.reset_run_counters()

    outer_ctx = resolved_cache.batch() if resolved_cache is not None else nullcontext()
    with outer_ctx:
        project_report, file_meta, default_cache_root, cache_obj = _analyze_project_internal(
            target,
            recursive=recursive,
            exclude_dirs=exclude_dirs,
            extensions=extensions,
            dataflow=effective_dataflow,
            options=options,
            cache=resolved_cache,
            interprocedural=effective_interproc,
        )

        file_reports: dict[str, ContentValidationReport] = {}
        all_diags: list[ContentDiagnostic] = []
        val_hits = 0
        val_misses = 0
        reg_fp = cache_obj.current_registry_fingerprint() if cache_obj is not None else ""

        for rel_path, dep_rep in sorted(project_report.file_reports.items()):
            text, content_hash, suffix, ckey = file_meta[rel_path]
            val_rep: Optional[ContentValidationReport] = None
            if cache_obj is not None:
                vkey = cache_obj.build_key(
                    kind="validation",
                    file_key=rel_path,
                    content_hash=content_hash,
                    extension=suffix,
                    mode=dep_rep.source_kind,
                    dataflow=effective_dataflow,
                    explain=effective_explain,
                    registry_fingerprint=reg_fp,
                    interprocedural=effective_interproc,
                    dependency_fingerprint=ckey if effective_interproc else "",
                )
                val_rep = cache_obj.get_validation(
                    vkey,
                    default_root=default_cache_root,
                    dependency_report=dep_rep,
                    analysis_digest=ckey,
                )
                if val_rep is not None:
                    val_hits += 1
                else:
                    val_rep = _validate_from_dependency_report(
                        text,
                        dep_rep,
                        resolved_mode=dep_rep.source_kind,
                        filename=rel_path,
                        dataflow=effective_dataflow,
                    )
                    val_misses += 1
                    cache_obj.put_validation(
                        vkey,
                        rel_path,
                        val_rep,
                        default_root=default_cache_root,
                        analysis_digest=ckey,
                    )
            else:
                val_rep = _validate_from_dependency_report(
                    text,
                    dep_rep,
                    resolved_mode=dep_rep.source_kind,
                    filename=rel_path,
                    dataflow=effective_dataflow,
                )
            file_reports[rel_path] = val_rep
            all_diags.extend(val_rep.diagnostics)

    for sf in project_report.skipped_files:
        sev = (
            DiagnosticSeverity.INFO
            if sf.reason == "unsupported_extension"
            else DiagnosticSeverity.ERROR
        )
        all_diags.append(
            ContentDiagnostic(
                code="MLOG-C005",
                severity=sev,
                message=f"Skipped file ({sf.reason}): {sf.message}",
                file=sf.path,
                location=None,
            )
        )

    # Project-level planet exclusivity check when multiple files exist
    if len(project_report.files) > 1:
        proj_defs = [d.content for d in project_report.dependencies]
        first_locs = {
            (d.category, d.name): d.locations[0]
            for d in project_report.dependencies
            if d.locations
        }
        proj_planet_diag = _planet_exclusivity_check(
            proj_defs, first_locs, project_report.root
        )
        if proj_planet_diag is not None and not any(
            d.code == "MLOG-C013" for d in all_diags
        ):
            # Avoid duplicate warning if already reported on a single file
            all_diags.append(
                ContentDiagnostic(
                    code="MLOG-C015",
                    severity=DiagnosticSeverity.WARNING,
                    message=proj_planet_diag.message,
                    file=project_report.root,
                    location=proj_planet_diag.location,
                    related_contents=proj_planet_diag.related_contents,
                    suggestion=proj_planet_diag.suggestion,
                )
            )

    combined_stats: Optional[CacheStats] = None
    if cache_obj is not None and project_report.cache_stats is not None:
        a_stats = project_report.cache_stats
        combined_stats = CacheStats(
            enabled=True,
            hits=a_stats.hits,
            misses=a_stats.misses,
            validation_hits=val_hits,
            validation_misses=val_misses,
            added_files=a_stats.added_files,
            modified_files=a_stats.modified_files,
            removed_files=a_stats.removed_files,
            unchanged_files=a_stats.unchanged_files,
            total_cached_entries=cache_obj.total_mem_entries,
            persisted=cache_obj.options.persist,
            backend=cache_obj.active_backend_name,
            corrupt_entries_ignored=cache_obj.corrupt_entries_ignored,
            disk_errors=cache_obj.disk_errors,
        )
        cache_obj.last_stats = combined_stats

    return ProjectValidationReport(
        root=project_report.root,
        mindustry_version=project_report.mindustry_version,
        project_report=project_report,
        file_reports=file_reports,
        diagnostics=_sort_diagnostics(all_diags),
        cache_stats=combined_stats,
    )


__all__ = [
    "ContentDiagnostic",
    "ContentValidationReport",
    "DiagnosticSeverity",
    "ProjectValidationReport",
    "validate_content",
    "validate_project",
]

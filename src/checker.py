"""Unified project and file checker for ``mlog check``.

Combines:
1. Python DSL compilation & ``.mlog`` syntax validation.
2. Static Mindustry content validation (``validate_content`` / ``validate_project``).
3. Mindustry processor resource budget checks (1,000 instructions, 500 jumps,
   64-byte UTF-8 hardware link names).

Supports human-readable ``text``, structured ``json``, and SARIF 2.1.0
(``sarif``) output formats along with ``--strict`` mode and persistent caching.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .comments import transform_comments_to_print
from .compiler import Compiler
from .constants import DefineValue
from .content import MINDUSTRY_VERSION
from .content_analyzer import (
    DEFAULT_EXCLUDE_DIRS,
    AnalysisOptions,
    _detect_source_kind,
    _discover_project_files,
)
from .content_cache import (
    AnalysisCache,
    CacheOptions,
    CacheStats,
    hash_source_content,
    resolve_cache_arg,
)
from .content_validator import (
    ContentDiagnostic,
    ContentValidationReport,
    DiagnosticSeverity,
    ProjectValidationReport,
    validate_content,
    validate_project,
)
from .decompiler.errors import MlogParseError
from .emitter import Emitter
from .errors import CompileError
from .ir import IRNode, IRRaw
from .optimizer import IROptimizerPipeline, PassThroughOptimizer
from .parser import parse_and_validate
from .validator import (
    _LINK_OPERAND_INDICES,
    MAX_INSTRUCTIONS,
    MAX_JUMPS,
    MAX_LINE_TOKENS,
    MAX_LINK_NAME_UTF8_BYTES,
    OPCODE_ARG_COUNTS,
    VALID_CONDITION_OPS,
    ValidationError,
    tokenize_mlog_line,
)

SARIF_SCHEMA_URI = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
CHECK_CACHE_SCHEMA_VERSION = 1
CHECK_CACHE_FILENAME = "check_compile_cache.json"

_SEVERITY_ORDER: dict[DiagnosticSeverity, int] = {
    DiagnosticSeverity.ERROR: 0,
    DiagnosticSeverity.WARNING: 1,
    DiagnosticSeverity.INFO: 2,
}

_RULE_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "MLOG-E001": ("CompileError", "Python DSL source failed to compile to Mindustry Logic."),
    "MLOG-E002": ("MlogSyntaxError", "MLog instruction failed vanilla Mindustry syntax validation."),
    "MLOG-E003": ("FileReadError", "Source file could not be read as UTF-8 text."),
    "MLOG-B001": ("InstructionBudgetExceeded", "Program exceeds the Mindustry processor instruction limit."),
    "MLOG-B002": ("JumpBudgetExceeded", "Program exceeds the Mindustry processor jump instruction limit."),
    "MLOG-B003": (
        "LinkNameByteLimitExceeded",
        "Hardware link name exceeds Mindustry's 64-byte UTF-8 binary serialization limit.",
    ),
    "MLOG-C001": ("ContentCategoryMismatch", "Content reference category does not match operation requirement."),
    "MLOG-C002": ("UnknownContentCollection", "Unknown mlog.content collection referenced."),
    "MLOG-C003": ("UnknownContentDefinition", "Content definition does not exist in target Mindustry version."),
    "MLOG-C004": ("AmbiguousContentToken", "Ambiguous '@' content token matches multiple categories."),
    "MLOG-C005": ("SkippedFile", "File was skipped during static content analysis."),
    "MLOG-C010": ("UnknownModdedToken", "Unknown '@' token not found in vanilla Mindustry content registry."),
    "MLOG-C011": ("UnbuildableBlock", "Block cannot be constructed by units via ucontrol.build."),
    "MLOG-C012": ("PermanentStatusWarning", "Status effect usage warning."),
    "MLOG-C013": ("CrossPlanetContentMix", "File mixes content exclusive to incompatible planets."),
    "MLOG-C014": ("InvalidLookupCategory", "Invalid content category used with lookup."),
    "MLOG-C015": ("ProjectCrossPlanetMix", "Project mixes content exclusive to incompatible planets."),
}


def _package_version() -> str:
    try:
        from . import __version__

        return __version__
    except Exception:  # noqa: BLE001
        return "0.13.0"


@dataclass(frozen=True)
class CheckOptions:
    """Configuration options for :func:`check_source` and :func:`check_project`."""

    strict: bool = False
    optimize: bool = False
    allow_functions: bool = True
    fold_constants: bool = True
    comments_to_print: bool = False
    defines: dict[str, DefineValue] | None = None
    dataflow: bool = False
    interprocedural: bool = False
    max_instructions: int = MAX_INSTRUCTIONS
    max_jumps: int = MAX_JUMPS
    max_link_bytes: int = MAX_LINK_NAME_UTF8_BYTES

    def __post_init__(self) -> None:
        if self.max_instructions < 1:
            raise ValueError(f"max_instructions must be >= 1, got {self.max_instructions}")
        if self.max_jumps < 0:
            raise ValueError(f"max_jumps must be >= 0, got {self.max_jumps}")
        if self.max_link_bytes < 1:
            raise ValueError(f"max_link_bytes must be >= 1, got {self.max_link_bytes}")

    def cache_fingerprint(self) -> str:
        """Compute deterministic SHA-256 fingerprint of check/compiler options."""
        defines_items = (
            sorted((k, repr(v)) for k, v in self.defines.items())
            if self.defines
            else []
        )
        payload = json.dumps(
            {
                "schema": CHECK_CACHE_SCHEMA_VERSION,
                "version": _package_version(),
                "mindustry_version": MINDUSTRY_VERSION,
                "optimize": self.optimize,
                "allow_functions": self.allow_functions,
                "fold_constants": self.fold_constants,
                "comments_to_print": self.comments_to_print,
                "defines": defines_items,
                "max_instructions": self.max_instructions,
                "max_jumps": self.max_jumps,
                "max_link_bytes": self.max_link_bytes,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CheckDiagnostic:
    """Unified diagnostic from compilation, syntax, budget, or content checks."""

    code: str
    severity: DiagnosticSeverity
    category: str  # "compile", "syntax", "budget", "content", "io"
    message: str
    file: str = "<stdin>"
    line: int | None = None  # 1-based
    column: int | None = None  # 1-based
    end_line: int | None = None  # 1-based
    end_column: int | None = None  # 1-based
    suggestion: str | None = None
    related_contents: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "category": self.category,
            "message": self.message,
            "file": self.file,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
            "suggestion": self.suggestion,
            "related_contents": list(self.related_contents),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CheckDiagnostic:
        return cls(
            code=str(raw["code"]),
            severity=DiagnosticSeverity(str(raw["severity"])),
            category=str(raw["category"]),
            message=str(raw["message"]),
            file=str(raw.get("file", "<stdin>")),
            line=raw.get("line"),
            column=raw.get("column"),
            end_line=raw.get("end_line"),
            end_column=raw.get("end_column"),
            suggestion=raw.get("suggestion"),
            related_contents=tuple(raw.get("related_contents") or ()),
        )


@dataclass(frozen=True)
class FileBudgetStats:
    """Mindustry processor resource budget metrics for a single checked file."""

    file: str
    source_kind: str
    compiled: bool
    instructions: int | None
    max_instructions: int
    jumps: int | None
    max_jumps: int
    max_link_name_bytes: int
    link_name_limit: int
    long_links: tuple[tuple[str, int], ...] = ()
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "source_kind": self.source_kind,
            "compiled": self.compiled,
            "instructions": self.instructions,
            "max_instructions": self.max_instructions,
            "jumps": self.jumps,
            "max_jumps": self.max_jumps,
            "max_link_name_bytes": self.max_link_name_bytes,
            "link_name_limit": self.link_name_limit,
            "long_links": [
                {"name": name, "utf8_bytes": nbytes} for name, nbytes in self.long_links
            ],
            "cached": self.cached,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, cached: bool = True) -> FileBudgetStats:
        long_links_raw = raw.get("long_links") or []
        long_links = tuple(
            (str(item["name"]), int(item["utf8_bytes"])) for item in long_links_raw
        )
        return cls(
            file=str(raw["file"]),
            source_kind=str(raw["source_kind"]),
            compiled=bool(raw["compiled"]),
            instructions=raw.get("instructions"),
            max_instructions=int(raw["max_instructions"]),
            jumps=raw.get("jumps"),
            max_jumps=int(raw["max_jumps"]),
            max_link_name_bytes=int(raw.get("max_link_name_bytes", 0)),
            link_name_limit=int(raw["link_name_limit"]),
            long_links=long_links,
            cached=cached,
        )


@dataclass(frozen=True)
class CheckCacheStats:
    """Cache statistics for unified ``mlog check`` runs."""

    compile_hits: int = 0
    compile_misses: int = 0
    content_cache_stats: CacheStats | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "compile_hits": self.compile_hits,
            "compile_misses": self.compile_misses,
            "content_cache": (
                self.content_cache_stats.to_dict()
                if self.content_cache_stats is not None
                else None
            ),
        }


@dataclass(frozen=True)
class CheckReport:
    """Unified report returned by :func:`check_source` and :func:`check_project`."""

    root: str
    mindustry_version: str
    strict: bool
    files: tuple[str, ...]
    budgets: tuple[FileBudgetStats, ...]
    diagnostics: tuple[CheckDiagnostic, ...]
    validation_report: ProjectValidationReport | ContentValidationReport | None = None
    cache_stats: CheckCacheStats | None = None
    options: CheckOptions = field(default_factory=CheckOptions)

    @property
    def errors(self) -> tuple[CheckDiagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == DiagnosticSeverity.ERROR)

    @property
    def warnings(self) -> tuple[CheckDiagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == DiagnosticSeverity.WARNING)

    @property
    def infos(self) -> tuple[CheckDiagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == DiagnosticSeverity.INFO)

    @property
    def passed(self) -> bool:
        if self.errors:
            return False
        return not (self.strict and self.warnings)

    @property
    def exit_code(self) -> int:
        return 0 if self.passed else 2

    @property
    def summary(self) -> dict[str, Any]:
        by_code: dict[str, int] = {}
        for d in self.diagnostics:
            by_code[d.code] = by_code.get(d.code, 0) + 1
        return {
            "root": self.root,
            "files_checked": len(self.files),
            "files_compiled": sum(1 for b in self.budgets if b.compiled),
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "info": len(self.infos),
            "total_diagnostics": len(self.diagnostics),
            "by_code": by_code,
        }

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "tool": "mlog-py",
            "version": _package_version(),
            "mindustry_version": self.mindustry_version,
            "strict": self.strict,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "summary": self.summary,
            "budgets": [b.to_dict() for b in self.budgets],
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }
        if self.cache_stats is not None:
            payload["cache_stats"] = self.cache_stats.to_dict()
        return payload

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_text(self) -> str:
        lines: list[str] = []
        for d in self.diagnostics:
            loc_str = d.file
            if d.line is not None:
                loc_str = f"{loc_str}:{d.line}"
                if d.column is not None:
                    loc_str = f"{loc_str}:{d.column}"
            lines.append(f"{loc_str}: {d.severity.value}[{d.code}]: {d.message}")
            if d.suggestion:
                lines.append(f"  help: {d.suggestion}")

        if self.budgets:
            if lines:
                lines.append("")
            lines.append("Resource budgets:")
            for b in self.budgets:
                if b.compiled and b.instructions is not None and b.jumps is not None:
                    status = "ok"
                    if b.instructions > b.max_instructions or b.jumps > b.max_jumps:
                        status = "OVER BUDGET"
                    elif b.long_links:
                        status = "LINK WARNING"
                    cache_tag = " [cached]" if b.cached else ""
                    lines.append(
                        f"  {b.file}: {b.instructions}/{b.max_instructions} instructions, "
                        f"{b.jumps}/{b.max_jumps} jumps, "
                        f"max link {b.max_link_name_bytes}/{b.link_name_limit}B ({status}){cache_tag}"
                    )
                else:
                    lines.append(f"  {b.file}: not compiled (see errors above)")

        if lines:
            lines.append("")
        verdict = "PASS" if self.passed else "FAIL"
        mode_note = " (strict)" if self.strict else ""
        lines.append(
            f"mlog check {verdict}{mode_note}: {len(self.files)} file(s) checked, "
            f"{len(self.errors)} error(s), {len(self.warnings)} warning(s), "
            f"{len(self.infos)} info(s)."
        )
        return "\n".join(lines)

    def to_sarif_dict(self) -> dict[str, Any]:
        """Build a SARIF 2.1.0 compliant dictionary for GitHub Code Scanning & CI."""
        rule_ids = sorted({d.code for d in self.diagnostics})
        rules: list[dict[str, Any]] = []
        for rid in rule_ids:
            name, desc = _RULE_DESCRIPTIONS.get(
                rid,
                (rid, f"mlog-py diagnostic {rid}."),
            )
            default_level = "error"
            for d in self.diagnostics:
                if d.code == rid:
                    default_level = _sarif_level(d.severity)
                    break
            rules.append(
                {
                    "id": rid,
                    "name": name,
                    "shortDescription": {"text": desc},
                    "defaultConfiguration": {"level": default_level},
                }
            )

        results: list[dict[str, Any]] = []
        for d in self.diagnostics:
            msg_text = d.message
            if d.suggestion:
                msg_text = f"{msg_text} ({d.suggestion})"
            uri = d.file.replace("\\", "/")
            phys_loc: dict[str, Any] = {
                "artifactLocation": {"uri": uri},
            }
            if d.line is not None and d.line >= 1:
                region: dict[str, Any] = {"startLine": d.line}
                if d.column is not None and d.column >= 1:
                    region["startColumn"] = d.column
                if d.end_line is not None and d.end_line >= d.line:
                    region["endLine"] = d.end_line
                if d.end_column is not None and d.end_column >= 1:
                    region["endColumn"] = d.end_column
                phys_loc["region"] = region

            result_entry: dict[str, Any] = {
                "ruleId": d.code,
                "level": _sarif_level(d.severity),
                "message": {"text": msg_text},
                "locations": [{"physicalLocation": phys_loc}],
                "properties": {
                    "category": d.category,
                    "strict": self.strict,
                },
            }
            results.append(result_entry)

        return {
            "$schema": SARIF_SCHEMA_URI,
            "version": SARIF_VERSION,
            "runs": [
                {
                    "tool": {
                        "driver": {
                            "name": "mlog-py",
                            "version": _package_version(),
                            "informationUri": "https://github.com/annguyen2k8/mlog-py",
                            "rules": rules,
                        }
                    },
                    "invocations": [
                        {
                            "executionSuccessful": True,
                            "exitCode": self.exit_code,
                        }
                    ],
                    "results": results,
                }
            ],
        }

    def to_sarif(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_sarif_dict(), indent=indent)


def _sarif_level(severity: DiagnosticSeverity) -> str:
    if severity == DiagnosticSeverity.ERROR:
        return "error"
    if severity == DiagnosticSeverity.WARNING:
        return "warning"
    return "note"


def _sort_check_diagnostics(
    diagnostics: Iterable[CheckDiagnostic],
) -> tuple[CheckDiagnostic, ...]:
    return tuple(
        sorted(
            diagnostics,
            key=lambda d: (
                _SEVERITY_ORDER[d.severity],
                d.file,
                d.line if d.line is not None else 0,
                d.column if d.column is not None else 0,
                d.code,
                d.message,
            ),
        )
    )


def _is_named_link_token(token: str) -> bool:
    if (
        not token
        or token.startswith(("@", '"'))
        or token in ("null", "true", "false")
    ):
        return False
    return not token.lstrip("-").replace(".", "", 1).isdigit()


def _extract_ir_link_locations(
    ir: Sequence[IRNode],
) -> dict[str, tuple[int | None, int | None]]:
    """Map hardware link token names to their first Python source (line, col)."""
    locs: dict[str, tuple[int | None, int | None]] = {}
    for node in ir:
        if type(node) is not IRRaw:
            continue
        arg_idx = _LINK_OPERAND_INDICES.get(node.opcode)
        if arg_idx is None or arg_idx >= len(node.args):
            continue
        token = node.args[arg_idx]
        if not _is_named_link_token(token) or token in locs:
            continue
        if node.loc is not None:
            locs[token] = (node.loc.line, node.loc.col)
        else:
            locs[token] = (None, None)
    return locs


def _inspect_mlog_text(
    mlog_text: str,
    *,
    filename: str,
    source_kind: str,
    options: CheckOptions,
    ir: Sequence[IRNode] | None = None,
) -> tuple[FileBudgetStats, list[CheckDiagnostic]]:
    """Validate MLog syntax and check processor resource budgets."""
    diagnostics: list[CheckDiagnostic] = []
    ir_link_locs = _extract_ir_link_locations(ir) if ir is not None else {}

    instr_count = 0
    jump_count = 0
    max_link_bytes = 0
    long_links: list[tuple[str, int]] = []
    seen_long_links: set[str] = set()
    first_over_instr_line: int | None = None
    first_over_jump_line: int | None = None

    for line_idx, raw_line in enumerate(mlog_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        try:
            tokens = tokenize_mlog_line(stripped)
        except ValidationError as exc:
            diagnostics.append(
                CheckDiagnostic(
                    code="MLOG-E002",
                    severity=DiagnosticSeverity.ERROR,
                    category="syntax",
                    message=exc.message,
                    file=filename,
                    line=line_idx if source_kind == "mlog" else None,
                    column=1 if source_kind == "mlog" else None,
                )
            )
            continue

        if not tokens:
            continue

        instr_count += 1
        if instr_count == options.max_instructions + 1:
            first_over_instr_line = line_idx

        if len(tokens) > MAX_LINE_TOKENS:
            diagnostics.append(
                CheckDiagnostic(
                    code="MLOG-E002",
                    severity=DiagnosticSeverity.ERROR,
                    category="syntax",
                    message=f"Line contains {len(tokens)} tokens; max allowed is {MAX_LINE_TOKENS}",
                    file=filename,
                    line=line_idx if source_kind == "mlog" else None,
                    column=1 if source_kind == "mlog" else None,
                )
            )
            continue

        opcode = tokens[0]
        args = tokens[1:]

        if opcode == "jump":
            jump_count += 1
            if jump_count == options.max_jumps + 1:
                first_over_jump_line = line_idx

        expected = OPCODE_ARG_COUNTS.get(opcode)
        if expected is None:
            diagnostics.append(
                CheckDiagnostic(
                    code="MLOG-E002",
                    severity=DiagnosticSeverity.ERROR,
                    category="syntax",
                    message=f"Unknown or unsupported mlog opcode '{opcode}'",
                    file=filename,
                    line=line_idx if source_kind == "mlog" else None,
                    column=1 if source_kind == "mlog" else None,
                )
            )
            continue

        if len(args) != expected:
            diagnostics.append(
                CheckDiagnostic(
                    code="MLOG-E002",
                    severity=DiagnosticSeverity.ERROR,
                    category="syntax",
                    message=f"Opcode '{opcode}' expects {expected} arguments, got {len(args)}",
                    file=filename,
                    line=line_idx if source_kind == "mlog" else None,
                    column=1 if source_kind == "mlog" else None,
                )
            )
            continue

        if opcode == "jump":
            dest_str, cond = args[0], args[1]
            try:
                dest = int(dest_str)
                if dest < 0:
                    raise ValueError
            except ValueError:
                diagnostics.append(
                    CheckDiagnostic(
                        code="MLOG-E002",
                        severity=DiagnosticSeverity.ERROR,
                        category="syntax",
                        message=f"Jump address must be a non-negative integer, got '{dest_str}'",
                        file=filename,
                        line=line_idx if source_kind == "mlog" else None,
                        column=1 if source_kind == "mlog" else None,
                    )
                )
            if cond not in VALID_CONDITION_OPS:
                diagnostics.append(
                    CheckDiagnostic(
                        code="MLOG-E002",
                        severity=DiagnosticSeverity.ERROR,
                        category="syntax",
                        message=(
                            f"Invalid jump condition '{cond}'. "
                            f"Expected one of {sorted(VALID_CONDITION_OPS)}"
                        ),
                        file=filename,
                        line=line_idx if source_kind == "mlog" else None,
                        column=1 if source_kind == "mlog" else None,
                    )
                )
        elif opcode == "select":
            cond = args[1]
            if cond not in VALID_CONDITION_OPS:
                diagnostics.append(
                    CheckDiagnostic(
                        code="MLOG-E002",
                        severity=DiagnosticSeverity.ERROR,
                        category="syntax",
                        message=(
                            f"Invalid select condition '{cond}'. "
                            f"Expected one of {sorted(VALID_CONDITION_OPS)}"
                        ),
                        file=filename,
                        line=line_idx if source_kind == "mlog" else None,
                        column=1 if source_kind == "mlog" else None,
                    )
                )

        link_idx = _LINK_OPERAND_INDICES.get(opcode)
        if link_idx is not None and link_idx < len(args):
            tok = args[link_idx]
            if _is_named_link_token(tok):
                byte_len = len(tok.encode("utf-8"))
                max_link_bytes = max(max_link_bytes, byte_len)
                if byte_len > options.max_link_bytes and tok not in seen_long_links:
                    seen_long_links.add(tok)
                    long_links.append((tok, byte_len))
                    diag_line: int | None
                    diag_col: int | None
                    if source_kind == "mlog":
                        diag_line = line_idx
                        diag_col = 1
                    else:
                        diag_line, diag_col = ir_link_locs.get(tok, (None, None))
                    diagnostics.append(
                        CheckDiagnostic(
                            code="MLOG-B003",
                            severity=DiagnosticSeverity.WARNING,
                            category="budget",
                            message=(
                                f"Hardware link name '{tok}' is {byte_len} UTF-8 bytes "
                                f"(exceeds Mindustry LogicBlock limit of {options.max_link_bytes} bytes)."
                            ),
                            file=filename,
                            line=diag_line,
                            column=diag_col,
                            suggestion=(
                                f"Shorten link name '{tok}' to at most {options.max_link_bytes} UTF-8 bytes."
                            ),
                        )
                    )

    if instr_count > options.max_instructions:
        diagnostics.append(
            CheckDiagnostic(
                code="MLOG-B001",
                severity=DiagnosticSeverity.ERROR,
                category="budget",
                message=(
                    f"Program emits {instr_count} instructions, exceeding Mindustry processor "
                    f"limit of {options.max_instructions}."
                ),
                file=filename,
                line=first_over_instr_line if source_kind == "mlog" else 1,
                column=1,
                suggestion=(
                    "Enable -O/--optimize, reduce loop unrolling, or split logic across multiple processors."
                ),
            )
        )

    if jump_count > options.max_jumps:
        diagnostics.append(
            CheckDiagnostic(
                code="MLOG-B002",
                severity=DiagnosticSeverity.ERROR,
                category="budget",
                message=(
                    f"Program emits {jump_count} jump instructions, exceeding Mindustry processor "
                    f"limit of {options.max_jumps}."
                ),
                file=filename,
                line=first_over_jump_line if source_kind == "mlog" else 1,
                column=1,
                suggestion=(
                    "Enable -O/--optimize or simplify branching to reduce jump instructions."
                ),
            )
        )

    budget = FileBudgetStats(
        file=filename,
        source_kind=source_kind,
        compiled=not any(d.code in ("MLOG-E001", "MLOG-E002") for d in diagnostics),
        instructions=instr_count,
        max_instructions=options.max_instructions,
        jumps=jump_count,
        max_jumps=options.max_jumps,
        max_link_name_bytes=max_link_bytes,
        link_name_limit=options.max_link_bytes,
        long_links=tuple(long_links),
        cached=False,
    )
    return budget, diagnostics


def _check_single_compile_and_budget(
    source: str,
    *,
    filename: str,
    source_kind: str,
    options: CheckOptions,
) -> tuple[FileBudgetStats, list[CheckDiagnostic]]:
    """Compile (if Python) and run syntax + processor budget checks on one source."""
    if source_kind == "mlog":
        return _inspect_mlog_text(
            source,
            filename=filename,
            source_kind="mlog",
            options=options,
            ir=None,
        )

    # Python DSL compilation
    try:
        processed_source, is_comments_to_print = transform_comments_to_print(
            source, comments_to_print=options.comments_to_print
        )
        tree = parse_and_validate(
            processed_source, filename, allow_functions=options.allow_functions
        )
        compiler = Compiler(
            filename,
            allow_functions=options.allow_functions,
            fold_constants=options.fold_constants,
            comments_to_print=is_comments_to_print,
            defines=options.defines,
        )
        ir = compiler.compile(tree)
        optimizer = IROptimizerPipeline() if options.optimize else PassThroughOptimizer()
        ir = optimizer.optimize(ir)
        emitter = Emitter(ir)
        mlog_text, _label_table = emitter.emit(enforce_limits=False)
    except CompileError as exc:
        budget = FileBudgetStats(
            file=filename,
            source_kind="python",
            compiled=False,
            instructions=None,
            max_instructions=options.max_instructions,
            jumps=None,
            max_jumps=options.max_jumps,
            max_link_name_bytes=0,
            link_name_limit=options.max_link_bytes,
            long_links=(),
            cached=False,
        )
        diag = CheckDiagnostic(
            code="MLOG-E001",
            severity=DiagnosticSeverity.ERROR,
            category="compile",
            message=exc.message,
            file=filename,
            line=exc.loc.line,
            column=exc.loc.col,
            end_line=exc.loc.end_line,
            end_column=exc.loc.end_col,
        )
        return budget, [diag]

    return _inspect_mlog_text(
        mlog_text,
        filename=filename,
        source_kind="python",
        options=options,
        ir=ir,
    )


def _content_diag_to_check_diag(d: ContentDiagnostic) -> CheckDiagnostic:
    line = d.line
    # ContentReferenceLocation.column is 0-based (AST col_offset); normalize to 1-based.
    col = (d.column + 1) if d.column is not None else None
    return CheckDiagnostic(
        code=d.code,
        severity=d.severity,
        category="content",
        message=d.message,
        file=d.file,
        line=line,
        column=col,
        suggestion=d.suggestion,
        related_contents=d.related_contents,
    )


def _load_compile_cache(cache_file: Path) -> dict[str, Any]:
    if not cache_file.is_file():
        return {}
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema") != CHECK_CACHE_SCHEMA_VERSION:
        return {}
    entries = data.get("entries")
    return entries if isinstance(entries, dict) else {}


def _save_compile_cache(cache_file: Path, entries: dict[str, Any]) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema": CHECK_CACHE_SCHEMA_VERSION, "entries": entries}
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        tmp.replace(cache_file)
    except OSError:
        pass


def clear_check_cache(
    cache_dir: str | Path | None = None,
    *,
    default_root: Path | None = None,
) -> None:
    """Remove the persisted compile/budget check cache file if present."""
    root = Path(cache_dir) if cache_dir is not None else (default_root or Path.cwd()) / ".mlog_cache"
    cache_file = root / CHECK_CACHE_FILENAME
    try:
        if cache_file.is_file():
            cache_file.unlink()
    except OSError:
        pass


def check_source(
    source: str,
    *,
    mode: str = "auto",
    filename: str = "<stdin>",
    options: CheckOptions | None = None,
) -> CheckReport:
    """Run unified compilation, budget, and content checks on an in-memory source string."""
    opts = options or CheckOptions()
    if mode not in ("auto", "python", "mlog"):
        raise ValueError(f"Unsupported check mode {mode!r}; expected 'auto', 'python', or 'mlog'.")

    resolved_mode = _detect_source_kind(source, filename) if mode == "auto" else mode
    budget, compile_diags = _check_single_compile_and_budget(
        source,
        filename=filename,
        source_kind=resolved_mode,
        options=opts,
    )

    all_diags: list[CheckDiagnostic] = list(compile_diags)
    val_report: ContentValidationReport | None = None
    compile_or_parse_failed = any(
        d.code in ("MLOG-E001", "MLOG-E002", "MLOG-B001", "MLOG-B002")
        for d in compile_diags
    )

    try:
        val_report = validate_content(
            source,
            mode=resolved_mode,
            filename=filename,
            options=AnalysisOptions(
                dataflow=opts.dataflow or opts.interprocedural,
                interprocedural=opts.interprocedural,
            ),
        )
        for cd in val_report.diagnostics:
            if compile_or_parse_failed and cd.code == "MLOG-C005":
                continue
            all_diags.append(_content_diag_to_check_diag(cd))
    except (SyntaxError, CompileError, MlogParseError):
        # Syntax/parse/budget error is already reported above.
        if not compile_or_parse_failed:
            raise

    return CheckReport(
        root=filename,
        mindustry_version=MINDUSTRY_VERSION,
        strict=opts.strict,
        files=(filename,),
        budgets=(budget,),
        diagnostics=_sort_check_diagnostics(all_diags),
        validation_report=val_report,
        cache_stats=None,
        options=opts,
    )


def check_project(
    target: str | Path | Iterable[str | Path],
    *,
    recursive: bool = True,
    exclude_dirs: Iterable[str] | None = None,
    extensions: tuple[str, ...] = (".py", ".mlog"),
    options: CheckOptions | None = None,
    cache: bool | AnalysisCache | CacheOptions | None = None,
) -> CheckReport:
    """Run unified compilation, budget, and content checks across a file or directory."""
    opts = options or CheckOptions()
    exclude_set = set(DEFAULT_EXCLUDE_DIRS) if exclude_dirs is None else set(exclude_dirs)
    root_label, candidate_files, _skipped = _discover_project_files(
        target,
        recursive=recursive,
        exclude_dirs=exclude_set,
        extensions=extensions,
    )

    root_path = (
        Path(root_label)
        if root_label != "<collection>" and Path(root_label).is_dir()
        else None
    )
    root_prefix = (root_path.as_posix().rstrip("/") + "/") if root_path is not None else ""

    default_cache_root: Path = root_path if root_path is not None else (
        Path(target).parent
        if isinstance(target, (str, Path)) and Path(target).is_file()
        else Path.cwd()
    )

    cache_obj = resolve_cache_arg(cache)
    compile_cache_file: Path | None = None
    compile_cache_entries: dict[str, Any] = {}
    compile_cache_dirty = False
    compile_hits = 0
    compile_misses = 0
    opts_fp = opts.cache_fingerprint()

    if cache_obj is not None:
        disk_root = cache_obj._disk_root(default_root=default_cache_root)
        if disk_root is not None:
            compile_cache_file = disk_root / CHECK_CACHE_FILENAME
            compile_cache_entries = _load_compile_cache(compile_cache_file)

    val_report = validate_project(
        target,
        recursive=recursive,
        exclude_dirs=exclude_dirs,
        extensions=extensions,
        options=AnalysisOptions(
            dataflow=opts.dataflow or opts.interprocedural,
            interprocedural=opts.interprocedural,
        ),
        cache=cache_obj,
    )

    checked_files: list[str] = []
    budgets: list[FileBudgetStats] = []
    all_diags: list[CheckDiagnostic] = []
    files_with_compile_or_io_error: set[str] = set()

    ordered_candidates: list[tuple[str, Path]] = []
    for fpath in candidate_files:
        if root_path is not None:
            fp_posix = fpath.as_posix()
            display_path = (
                fp_posix[len(root_prefix) :]
                if fp_posix.startswith(root_prefix)
                else fpath.relative_to(root_path).as_posix()
            )
        else:
            display_path = fpath.as_posix()
        ordered_candidates.append((display_path, fpath))
    ordered_candidates.sort(key=lambda pair: pair[0])

    for display_path, fpath in ordered_candidates:
        checked_files.append(display_path)
        source_kind = "mlog" if fpath.suffix.lower() == ".mlog" else "python"

        try:
            text = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            files_with_compile_or_io_error.add(display_path)
            budgets.append(
                FileBudgetStats(
                    file=display_path,
                    source_kind=source_kind,
                    compiled=False,
                    instructions=None,
                    max_instructions=opts.max_instructions,
                    jumps=None,
                    max_jumps=opts.max_jumps,
                    max_link_name_bytes=0,
                    link_name_limit=opts.max_link_bytes,
                    long_links=(),
                    cached=False,
                )
            )
            all_diags.append(
                CheckDiagnostic(
                    code="MLOG-E003",
                    severity=DiagnosticSeverity.ERROR,
                    category="io",
                    message=f"Could not read file: {exc}",
                    file=display_path,
                )
            )
            continue

        entry_key: str | None = None
        if cache_obj is not None:
            content_hash = hash_source_content(text)
            entry_key = hashlib.sha256(
                f"{display_path}|{source_kind}|{content_hash}|{opts_fp}".encode()
            ).hexdigest()

        cached_hit = False
        if entry_key is not None and entry_key in compile_cache_entries:
            raw_entry = compile_cache_entries[entry_key]
            if isinstance(raw_entry, dict) and "budget" in raw_entry and "diagnostics" in raw_entry:
                try:
                    budget = FileBudgetStats.from_dict(raw_entry["budget"], cached=True)
                    file_diags = [
                        CheckDiagnostic.from_dict(item)
                        for item in raw_entry["diagnostics"]
                    ]
                    cached_hit = True
                    compile_hits += 1
                except (KeyError, TypeError, ValueError):
                    cached_hit = False

        if not cached_hit:
            budget, file_diags = _check_single_compile_and_budget(
                text,
                filename=display_path,
                source_kind=source_kind,
                options=opts,
            )
            if cache_obj is not None and entry_key is not None:
                compile_misses += 1
                compile_cache_entries[entry_key] = {
                    "budget": budget.to_dict(),
                    "diagnostics": [d.to_dict() for d in file_diags],
                }
                compile_cache_dirty = True

        if any(
            d.code in ("MLOG-E001", "MLOG-E002", "MLOG-B001", "MLOG-B002")
            for d in file_diags
        ):
            files_with_compile_or_io_error.add(display_path)

        budgets.append(budget)
        all_diags.extend(file_diags)

    if compile_cache_dirty and compile_cache_file is not None:
        _save_compile_cache(compile_cache_file, compile_cache_entries)

    for cd in val_report.diagnostics:
        if cd.code == "MLOG-C005" and cd.file in files_with_compile_or_io_error:
            continue
        all_diags.append(_content_diag_to_check_diag(cd))

    check_cache_stats: CheckCacheStats | None = None
    if cache_obj is not None:
        check_cache_stats = CheckCacheStats(
            compile_hits=compile_hits,
            compile_misses=compile_misses,
            content_cache_stats=val_report.cache_stats,
        )

    return CheckReport(
        root=root_label,
        mindustry_version=MINDUSTRY_VERSION,
        strict=opts.strict,
        files=tuple(checked_files),
        budgets=tuple(budgets),
        diagnostics=_sort_check_diagnostics(all_diags),
        validation_report=val_report,
        cache_stats=check_cache_stats,
        options=opts,
    )


__all__ = [
    "SARIF_SCHEMA_URI",
    "SARIF_VERSION",
    "CheckCacheStats",
    "CheckDiagnostic",
    "CheckOptions",
    "CheckReport",
    "FileBudgetStats",
    "check_project",
    "check_source",
    "clear_check_cache",
]

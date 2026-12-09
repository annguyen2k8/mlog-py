"""Static Content Dependency Analyzer for Mindustry Logic (Python DSL and .mlog)."""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from .content import ContentDef, ContentType, MINDUSTRY_VERSION
from .decompiler.content_resolver import (
    _get_token_index,
    allowed_content_types_for_arg,
    allowed_content_types_for_call_arg,
)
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

_CONTENT_ENUM_CLASSES: Set[str] = {
    "Items",
    "Liquids",
    "Units",
    "Teams",
    "StatusEffects",
    "Weathers",
}

_NON_CONTENT_BUILTIN_TOKENS: Optional[Set[str]] = None


def _get_non_content_builtin_tokens() -> Set[str]:
    """Return cached set of built-in Mindustry '@' tokens that are not content."""
    global _NON_CONTENT_BUILTIN_TOKENS
    if _NON_CONTENT_BUILTIN_TOKENS is None:
        tokens: Set[str] = set()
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
class ContentReferenceLocation:
    """Source location where a content reference occurs."""

    filename: str
    line: int
    column: int = 0
    address: Optional[int] = None
    opcode: Optional[str] = None
    context: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "filename": self.filename,
            "line": self.line,
            "column": self.column,
            "address": self.address,
            "opcode": self.opcode,
            "context": self.context,
        }


@dataclass(frozen=True)
class ContentDependency:
    """Aggregated dependency entry for a resolved Mindustry ContentDef."""

    content: ContentDef
    category: ContentType
    name: str
    logic_id: Optional[int]
    token: Optional[str]
    locations: Tuple[ContentReferenceLocation, ...]
    count: int

    def to_dict(self) -> Dict[str, Any]:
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
    locations: Tuple[ContentReferenceLocation, ...]
    count: int
    candidates: Tuple[ContentDef, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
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
    dependencies: Tuple[ContentDependency, ...]
    unknown_references: Tuple[UnknownContentReference, ...]

    def by_category(self, category: Union[ContentType, str]) -> Tuple[ContentDependency, ...]:
        """Return dependencies belonging to *category*."""
        cat = category if isinstance(category, ContentType) else ContentType(category)
        return tuple(dep for dep in self.dependencies if dep.category == cat)

    @property
    def items(self) -> Tuple[ContentDependency, ...]:
        """Resolved item dependencies."""
        return self.by_category(ContentType.ITEM)

    @property
    def blocks(self) -> Tuple[ContentDependency, ...]:
        """Resolved block dependencies."""
        return self.by_category(ContentType.BLOCK)

    @property
    def units(self) -> Tuple[ContentDependency, ...]:
        """Resolved unit dependencies."""
        return self.by_category(ContentType.UNIT)

    @property
    def liquids(self) -> Tuple[ContentDependency, ...]:
        """Resolved liquid dependencies."""
        return self.by_category(ContentType.LIQUID)

    @property
    def status_effects(self) -> Tuple[ContentDependency, ...]:
        """Resolved status effect dependencies."""
        return self.by_category(ContentType.STATUS_EFFECT)

    @property
    def teams(self) -> Tuple[ContentDependency, ...]:
        """Resolved team dependencies."""
        return self.by_category(ContentType.TEAM)

    @property
    def weathers(self) -> Tuple[ContentDependency, ...]:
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
    def summary(self) -> Dict[str, Any]:
        """Summary counts across categories and diagnostics."""
        by_cat: Dict[str, int] = {}
        for dep in self.dependencies:
            key = dep.category.value
            by_cat[key] = by_cat.get(key, 0) + 1
        return {
            "source_kind": self.source_kind,
            "mindustry_version": self.mindustry_version,
            "total_dependencies": self.total_dependencies,
            "total_references": self.total_references,
            "total_unknown": self.total_unknown,
            "by_category": by_cat,
        }

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation of the full report."""
        return {
            "summary": self.summary,
            "dependencies": [dep.to_dict() for dep in self.dependencies],
            "unknown_references": [unk.to_dict() for unk in self.unknown_references],
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        """Serialize the report to a JSON string."""
        return json.dumps(self.to_dict(), indent=indent)

    def to_markdown(self) -> str:
        """Format the report as a human-readable Markdown document."""
        lines: List[str] = [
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

        return "\n".join(lines)


class _ReportAccumulator:
    """Collects and deduplicates content and unknown references."""

    def __init__(self) -> None:
        self._deps: Dict[Tuple[ContentType, str], Tuple[ContentDef, List[ContentReferenceLocation]]] = {}
        self._unknowns: Dict[
            Tuple[str, str],
            Tuple[str, str, Tuple[ContentDef, ...], List[ContentReferenceLocation]],
        ] = {}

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
        candidates: Tuple[ContentDef, ...] = (),
    ) -> None:
        key = (token, reason)
        if key not in self._unknowns:
            self._unknowns[key] = (token, message, candidates, [])
        self._unknowns[key][3].append(loc)

    def build(self, source_kind: str) -> ContentDependencyReport:
        deps = tuple(
            ContentDependency(
                content=cdef,
                category=cdef.content_type,
                name=cdef.name,
                logic_id=cdef.logic_id,
                token=cdef.mlog_token,
                locations=tuple(locs),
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
                locations=tuple(locs),
                count=len(locs),
                candidates=cands,
            )
            for (tok, reason), (tok, msg, cands, locs) in sorted(
                self._unknowns.items(),
                key=lambda item: (item[0][1], item[0][0]),
            )
        )
        return ContentDependencyReport(
            source_kind=source_kind,
            mindustry_version=MINDUSTRY_VERSION,
            dependencies=deps,
            unknown_references=unks,
        )


def _classify_at_token(
    acc: _ReportAccumulator,
    token: str,
    allowed: Optional[Tuple[ContentType, ...]],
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
        self.content_aliases: Set[str] = set()
        self.collection_aliases: Dict[str, str] = {}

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
        allowed: Optional[Tuple[ContentType, ...]] = None,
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
                token=ast.unparse(node) if hasattr(ast, "unparse") else node.attr,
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
        allowed: Optional[Tuple[ContentType, ...]] = None,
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
) -> ContentDependencyReport:
    """Analyze a Python DSL or compiled ``.mlog`` program for Mindustry content dependencies.

    Args:
        source: Python DSL source string or compiled ``.mlog`` text.
        mode: ``"auto"`` (default), ``"python"``, or ``"mlog"``.
        filename: Optional source filename used in locations and auto-detection.

    Returns:
        A typed :class:`ContentDependencyReport` with resolved dependencies,
        category accessors, statistics, and unknown/incompatible diagnostics.
    """
    if mode not in ("auto", "python", "mlog"):
        raise ValueError(f"Unsupported analysis mode {mode!r}; expected 'auto', 'python', or 'mlog'.")
    resolved_mode = _detect_source_kind(source, filename) if mode == "auto" else mode
    if resolved_mode == "python":
        return _analyze_python(source, filename=filename)
    return _analyze_mlog(source, filename=filename)


__all__ = [
    "ContentDependency",
    "ContentDependencyReport",
    "ContentReferenceLocation",
    "UnknownContentReference",
    "analyze_content",
]

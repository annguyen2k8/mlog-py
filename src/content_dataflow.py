"""Flow-sensitive static dataflow engine and causal provenance DAG for Mindustry content.

This module performs pure-AST / pure-IR static analysis without executing,
evaluating, or importing analyzed Python code. It tracks direct content
assignments, alias chains, reassignments respecting lexical order and scope,
static literal tuples/lists/dicts, deterministic integer/string lookups, and
lightweight immutable provenance steps explaining every resolved, unresolved,
or ambiguous outcome.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

from .content import ContentDef, ContentType, TeamDef, content as _content_db
from .decompiler.content_resolver import (
    _get_token_index,
    allowed_content_types_for_arg,
    allowed_content_types_for_call_arg,
)
from .decompiler.parser import parse_mlog
from .decompiler.semantics import get_instruction_dest_vars
from .errors import CompileError
from .mlog_registry import ENUM_CLASS_TO_REGISTRY
from .parser import CONTENT_COLLECTION_NAMES, resolve_content_attr_chain

_CONTENT_ENUM_CLASSES: Set[str] = {
    "Items",
    "Liquids",
    "Units",
    "Teams",
    "StatusEffects",
    "Weathers",
}

_LOOKUP_METHODS: Set[str] = {"item", "block", "unit", "liquid", "team"}

_MUTATING_METHODS: Set[str] = {
    "append",
    "extend",
    "insert",
    "pop",
    "remove",
    "clear",
    "update",
    "setdefault",
    "sort",
    "reverse",
}


@dataclass(frozen=True)
class ContentReferenceLocation:
    """Source location and optional span where a content reference occurs."""

    filename: str
    line: int
    column: int = 0
    address: Optional[int] = None
    opcode: Optional[str] = None
    context: str = ""
    end_line: Optional[int] = None
    end_column: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        payload: Dict[str, Any] = {
            "filename": self.filename,
            "line": self.line,
            "column": self.column,
            "address": self.address,
            "opcode": self.opcode,
            "context": self.context,
        }
        if self.end_line is not None:
            payload["end_line"] = self.end_line
        if self.end_column is not None:
            payload["end_column"] = self.end_column
        return payload


@dataclass(frozen=True)
class AnalysisOptions:
    """Configuration options for static content dependency analysis and validation."""

    dataflow: bool = False
    explain: bool = False


class InferenceStatus(str, Enum):
    """Confidence classification for static content dataflow inference."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


class ProvenanceKind(str, Enum):
    """Operation kind for each causal step in an analysis explanation."""

    DIRECT_REFERENCE = "direct_reference"
    ENUM_REFERENCE = "enum_reference"
    TOKEN_LITERAL = "token_literal"
    SCALAR_LITERAL = "scalar_literal"
    ASSIGNMENT = "assignment"
    ALIAS = "alias"
    LOOKUP = "lookup"
    INDEXING = "indexing"
    UNPACKING = "unpacking"
    CONTAINER_LITERAL = "container_literal"
    ARGUMENT_PROPAGATION = "argument_propagation"
    BRANCH_JOIN = "branch_join"
    LOOP_ITERATION = "loop_iteration"
    CALL_ARGUMENT = "call_argument"
    DYNAMIC_EXPRESSION = "dynamic_expression"
    MUTATION_KILL = "mutation_kill"
    LOOP_KILL = "loop_kill"
    UNINITIALIZED = "uninitialized"
    MLOG_SET = "mlog_set"
    MLOG_LOOKUP = "mlog_lookup"
    MLOG_JUMP_MERGE = "mlog_jump_merge"
    MLOG_REGISTER_KILL = "mlog_register_kill"


@dataclass(frozen=True)
class ExplanationStep:
    """Immutable provenance node forming a shared causal DAG without copying chains."""

    kind: ProvenanceKind
    location: ContentReferenceLocation
    expression: str
    detail: str
    output: str = ""
    reason_code: str = ""
    inputs: Tuple["ExplanationStep", ...] = ()
    candidate_sources: Tuple[Tuple[str, "ExplanationStep"], ...] = ()

    def to_dict(self, *, include_inputs: bool = False) -> Dict[str, Any]:
        """Return a JSON-serializable representation of this provenance step."""
        payload: Dict[str, Any] = {
            "kind": self.kind.value,
            "location": self.location.to_dict(),
            "expression": self.expression,
            "detail": self.detail,
            "output": self.output,
            "reason_code": self.reason_code,
        }
        if include_inputs and self.inputs:
            payload["inputs"] = [inp.to_dict(include_inputs=True) for inp in self.inputs]
        if self.candidate_sources:
            payload["candidate_sources"] = [
                {
                    "candidate": cand,
                    "source_location": src.location.to_dict(),
                    "source_kind": src.kind.value,
                    "source_expression": src.expression,
                    "source_detail": src.detail,
                }
                for cand, src in self.candidate_sources
            ]
        return payload


class _LazyProvenanceDescr:
    """Non-data descriptor that lazily materializes ContentInferenceRecord.provenance."""

    def __get__(
        self,
        instance: Optional["ContentInferenceRecord"],
        owner: Any = None,
    ) -> Optional[ExplanationStep]:
        if instance is None:
            return None
        lazy_ref = instance._lazy_provenance
        if lazy_ref is not None:
            resolver, idx = lazy_ref
            step = resolver.get_step(idx)
            # Store materialized step before clearing _lazy_provenance so concurrent readers
            # never observe a None window between the two writes.
            object.__setattr__(instance, "provenance", step)
            object.__setattr__(instance, "_lazy_provenance", None)
            return step
        return instance.__dict__.get("provenance")


@dataclass(frozen=True)
class ContentInferenceRecord:
    """Dataflow inference outcome for a variable, lookup, or call argument."""

    expression: str
    status: InferenceStatus
    location: ContentReferenceLocation
    resolved: Optional[ContentDef] = None
    candidates: Tuple[ContentDef, ...] = ()
    allowed_types: Optional[Tuple[ContentType, ...]] = None
    reason: str = ""
    provenance: Optional[ExplanationStep] = None
    _lazy_provenance: Optional[Tuple[Any, int]] = field(
        default=None, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self._lazy_provenance is not None and self.provenance is None:
            try:
                object.__delattr__(self, "provenance")
            except AttributeError:
                pass

    def to_dict(self, *, include_provenance: bool = False) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        payload: Dict[str, Any] = {
            "expression": self.expression,
            "status": self.status.value,
            "location": self.location.to_dict(),
            "resolved": (
                {
                    "category": self.resolved.content_type.value,
                    "name": self.resolved.name,
                    "token": self.resolved.mlog_token,
                }
                if self.resolved is not None
                else None
            ),
            "candidates": [
                {
                    "category": c.content_type.value,
                    "name": c.name,
                    "token": c.mlog_token,
                }
                for c in self.candidates
            ],
            "allowed_types": (
                [t.value for t in self.allowed_types]
                if self.allowed_types is not None
                else None
            ),
            "reason": self.reason,
        }
        if include_provenance and self.provenance is not None:
            payload["provenance"] = self.provenance.to_dict(include_inputs=True)
        return payload


setattr(ContentInferenceRecord, "provenance", _LazyProvenanceDescr())


# ---------------------------------------------------------------------------
# Abstract value lattice with lightweight provenance DAG pointers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _UnknownVal:
    """Top/unknown lattice element (cannot be statically determined)."""

    reason: str = "unknown"
    prov: Optional[ExplanationStep] = None


UNKNOWN_VAL = _UnknownVal()


@dataclass(frozen=True)
class _ContentVal:
    """Single statically proven ContentDef."""

    cdef: ContentDef
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _AmbiguousVal:
    """Multiple statically known ContentDef candidates from control-flow merge."""

    candidates: Tuple[ContentDef, ...]
    prov: Optional[ExplanationStep] = None
    candidate_provs: Tuple[Tuple[ContentDef, ExplanationStep], ...] = ()


@dataclass(frozen=True)
class _ScalarVal:
    """Compile-time scalar constant (int, str, or bool)."""

    value: Union[int, str, bool]
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _SequenceVal:
    """Immutable snapshot of a static tuple/list literal."""

    items: Tuple["AbstractVal", ...]
    kind: str  # "tuple" or "list"
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _DictVal:
    """Immutable snapshot of a static dict literal with scalar keys."""

    entries: Tuple[Tuple[Union[int, str, bool], "AbstractVal"], ...]
    prov: Optional[ExplanationStep] = None


AbstractVal = Union[
    _UnknownVal,
    _ContentVal,
    _AmbiguousVal,
    _ScalarVal,
    _SequenceVal,
    _DictVal,
]

TokenIndexFn = Callable[[], Dict[str, Tuple[ContentDef, ...]]]


def extract_prov(val: AbstractVal) -> Optional[ExplanationStep]:
    """Return the provenance step attached to an AbstractVal, if any."""
    return val.prov


def _format_cdef(cdef: ContentDef) -> str:
    tok = f" ({cdef.mlog_token})" if cdef.mlog_token else ""
    return f"{cdef.content_type.value}:{cdef.name}{tok}"


def _with_prov(val: AbstractVal, prov: Optional[ExplanationStep]) -> AbstractVal:
    if prov is None:
        return val
    if isinstance(val, _ContentVal):
        return _ContentVal(val.cdef, prov=prov)
    if isinstance(val, _AmbiguousVal):
        return _AmbiguousVal(val.candidates, prov=prov, candidate_provs=val.candidate_provs)
    if isinstance(val, _ScalarVal):
        return _ScalarVal(val.value, prov=prov)
    if isinstance(val, _SequenceVal):
        return _SequenceVal(val.items, val.kind, prov=prov)
    if isinstance(val, _DictVal):
        return _DictVal(val.entries, prov=prov)
    return _UnknownVal(val.reason, prov=prov)


def _same_semantic_value(v1: AbstractVal, v2: AbstractVal) -> bool:
    """Compare two AbstractVals ignoring provenance metadata."""
    if type(v1) is not type(v2):
        return False
    if isinstance(v1, _ContentVal) and isinstance(v2, _ContentVal):
        return v1.cdef == v2.cdef
    if isinstance(v1, _AmbiguousVal) and isinstance(v2, _AmbiguousVal):
        return v1.candidates == v2.candidates
    if isinstance(v1, _ScalarVal) and isinstance(v2, _ScalarVal):
        return type(v1.value) is type(v2.value) and v1.value == v2.value
    if isinstance(v1, _SequenceVal) and isinstance(v2, _SequenceVal):
        return (
            v1.kind == v2.kind
            and len(v1.items) == len(v2.items)
            and all(_same_semantic_value(a, b) for a, b in zip(v1.items, v2.items))
        )
    if isinstance(v1, _DictVal) and isinstance(v2, _DictVal):
        if len(v1.entries) != len(v2.entries):
            return False
        return all(
            type(k1) is type(k2) and k1 == k2 and _same_semantic_value(val1, val2)
            for (k1, val1), (k2, val2) in zip(v1.entries, v2.entries)
        )
    if isinstance(v1, _UnknownVal) and isinstance(v2, _UnknownVal):
        return v1.reason == v2.reason
    return False


def _dedup_defs(defs: Iterable[ContentDef]) -> Tuple[ContentDef, ...]:
    by_key: Dict[Tuple[ContentType, str], ContentDef] = {}
    for d in defs:
        by_key[(d.content_type, d.name)] = d
    return tuple(
        by_key[k]
        for k in sorted(by_key.keys(), key=lambda item: (item[0].value, item[1]))
    )


def _collect_candidate_provs(
    val: AbstractVal,
) -> Tuple[Tuple[ContentDef, ExplanationStep], ...]:
    if isinstance(val, _ContentVal) and val.prov is not None:
        return ((val.cdef, val.prov),)
    if isinstance(val, _AmbiguousVal):
        if val.candidate_provs:
            return val.candidate_provs
        if val.prov is not None:
            return tuple((c, val.prov) for c in val.candidates)
    return ()


def join_values(
    v1: AbstractVal,
    v2: AbstractVal,
    *,
    join_loc: Optional[ContentReferenceLocation] = None,
    var_name: str = "",
    join_kind: ProvenanceKind = ProvenanceKind.BRANCH_JOIN,
) -> AbstractVal:
    """Join two abstract values at a control-flow merge point, retaining provenance."""
    p1 = extract_prov(v1)
    p2 = extract_prov(v2)
    inputs = tuple(p for p in (p1, p2) if p is not None)

    if _same_semantic_value(v1, v2):
        if isinstance(v1, _UnknownVal):
            if join_loc is not None and inputs:
                return _UnknownVal(
                    reason=v1.reason,
                    prov=ExplanationStep(
                        kind=join_kind,
                        location=join_loc,
                        expression=var_name or "<merge>",
                        detail=f"Both control-flow branches leave '{var_name or 'value'}' unresolved.",
                        output="unresolved",
                        reason_code=v1.reason,
                        inputs=inputs,
                    ),
                )
            return v1
        if join_loc is not None and p1 != p2 and len(inputs) == 2:
            out_desc = _format_cdef(v1.cdef) if isinstance(v1, _ContentVal) else str(v1)
            return _with_prov(
                v1,
                ExplanationStep(
                    kind=join_kind,
                    location=join_loc,
                    expression=var_name or "<merge>",
                    detail=f"Both branches converge on the same value ({out_desc}).",
                    output=out_desc,
                    reason_code="convergent_branches",
                    inputs=inputs,
                ),
            )
        return v1

    if isinstance(v1, _UnknownVal) or isinstance(v2, _UnknownVal):
        if join_loc is not None and inputs:
            return _UnknownVal(
                reason="partial_branch",
                prov=ExplanationStep(
                    kind=join_kind,
                    location=join_loc,
                    expression=var_name or "<merge>",
                    detail=(
                        f"Control-flow branches disagree on '{var_name or 'value'}': "
                        "at least one path does not guarantee a known value."
                    ),
                    output="unresolved",
                    reason_code="partial_branch",
                    inputs=inputs,
                ),
            )
        return UNKNOWN_VAL

    defs1: Optional[Tuple[ContentDef, ...]] = None
    defs2: Optional[Tuple[ContentDef, ...]] = None
    if isinstance(v1, _ContentVal):
        defs1 = (v1.cdef,)
    elif isinstance(v1, _AmbiguousVal):
        defs1 = v1.candidates
    if isinstance(v2, _ContentVal):
        defs2 = (v2.cdef,)
    elif isinstance(v2, _AmbiguousVal):
        defs2 = v2.candidates

    if defs1 is not None and defs2 is not None:
        merged = _dedup_defs((*defs1, *defs2))
        if len(merged) == 1:
            prov = (
                ExplanationStep(
                    kind=join_kind,
                    location=join_loc,
                    expression=var_name or "<merge>",
                    detail=f"Branches resolve to {_format_cdef(merged[0])}.",
                    output=_format_cdef(merged[0]),
                    reason_code="convergent_branches",
                    inputs=inputs,
                )
                if join_loc is not None and inputs
                else p1
            )
            return _ContentVal(merged[0], prov=prov)

        cand_map: Dict[Tuple[ContentType, str], Tuple[ContentDef, ExplanationStep]] = {}
        for c, cp in (*_collect_candidate_provs(v1), *_collect_candidate_provs(v2)):
            cand_map.setdefault((c.content_type, c.name), (c, cp))
        cand_provs = tuple(
            cand_map[k]
            for k in sorted(cand_map.keys(), key=lambda item: (item[0].value, item[1]))
        )
        cand_sources = tuple((_format_cdef(c), cp) for c, cp in cand_provs)
        out_desc = ", ".join(_format_cdef(c) for c in merged)
        prov = (
            ExplanationStep(
                kind=join_kind,
                location=join_loc,
                expression=var_name or "<merge>",
                detail=f"Control-flow branches merge multiple candidates for '{var_name or 'value'}': {out_desc}.",
                output=f"ambiguous({out_desc})",
                reason_code="branch_merge",
                inputs=inputs,
                candidate_sources=cand_sources,
            )
            if join_loc is not None
            else p1
        )
        return _AmbiguousVal(merged, prov=prov, candidate_provs=cand_provs)

    if join_loc is not None and inputs:
        return _UnknownVal(
            reason="divergent_branches",
            prov=ExplanationStep(
                kind=join_kind,
                location=join_loc,
                expression=var_name or "<merge>",
                detail=f"Control-flow branches produce incompatible non-content values for '{var_name or 'value'}'.",
                output="unresolved",
                reason_code="divergent_branches",
                inputs=inputs,
            ),
        )
    return UNKNOWN_VAL


def join_envs(
    env1: Dict[str, AbstractVal],
    env2: Dict[str, AbstractVal],
    *,
    join_loc: Optional[ContentReferenceLocation] = None,
    join_kind: ProvenanceKind = ProvenanceKind.BRANCH_JOIN,
) -> Dict[str, AbstractVal]:
    """Pointwise join of two variable environments."""
    all_keys = sorted(set(env1.keys()) | set(env2.keys()))
    merged: Dict[str, AbstractVal] = {}
    for k in all_keys:
        if k in env1:
            v1 = env1[k]
        elif join_loc is not None:
            v1 = _UnknownVal(
                reason="unassigned_on_branch",
                prov=ExplanationStep(
                    kind=ProvenanceKind.UNINITIALIZED,
                    location=join_loc,
                    expression=k,
                    detail=f"Variable '{k}' is not assigned on the first branch.",
                    output="unresolved",
                    reason_code="unassigned_on_branch",
                ),
            )
        else:
            v1 = UNKNOWN_VAL

        if k in env2:
            v2 = env2[k]
        elif join_loc is not None:
            v2 = _UnknownVal(
                reason="unassigned_on_branch",
                prov=ExplanationStep(
                    kind=ProvenanceKind.UNINITIALIZED,
                    location=join_loc,
                    expression=k,
                    detail=f"Variable '{k}' is not assigned on the alternative branch.",
                    output="unresolved",
                    reason_code="unassigned_on_branch",
                ),
            )
        else:
            v2 = UNKNOWN_VAL

        val = join_values(v1, v2, join_loc=join_loc, var_name=k, join_kind=join_kind)
        if not isinstance(val, _UnknownVal) or val.prov is not None:
            merged[k] = val
    return merged


def resolve_lookup_by_id(category: str, index_value: int) -> Optional[ContentDef]:
    """Deterministically resolve Mindustry ``lookup <category> <id>`` if in vanilla v160.7."""
    if isinstance(index_value, bool):
        return None
    if category in ("item", "block", "unit", "liquid"):
        return _content_db.by_logic_id(category, index_value)
    if category == "team":
        for team in _content_db.teams.all(include_hidden=True):
            if isinstance(team, TeamDef) and team.team_id == index_value:
                return team
        return None
    return None


def resolve_at_token_value(
    token: str,
    token_index_fn: TokenIndexFn = _get_token_index,
    *,
    loc: Optional[ContentReferenceLocation] = None,
) -> AbstractVal:
    """Resolve an ``@...`` token string into a ContentVal, AmbiguousVal, or ScalarVal."""
    if not token.startswith("@"):
        prov = (
            ExplanationStep(
                kind=ProvenanceKind.SCALAR_LITERAL,
                location=loc,
                expression=repr(token),
                detail=f"Literal string {token!r}.",
                output=repr(token),
                reason_code="scalar_literal",
            )
            if loc is not None
            else None
        )
        return _ScalarVal(token, prov=prov)
    matches = token_index_fn().get(token, ())
    if len(matches) == 1:
        prov = (
            ExplanationStep(
                kind=ProvenanceKind.TOKEN_LITERAL,
                location=loc,
                expression=token,
                detail=f"Resolved vanilla token '{token}' to {_format_cdef(matches[0])}.",
                output=_format_cdef(matches[0]),
                reason_code="token_literal",
            )
            if loc is not None
            else None
        )
        return _ContentVal(matches[0], prov=prov)
    if len(matches) > 1:
        deduped = _dedup_defs(matches)
        prov = (
            ExplanationStep(
                kind=ProvenanceKind.TOKEN_LITERAL,
                location=loc,
                expression=token,
                detail=f"Token '{token}' matches multiple definitions.",
                output=", ".join(_format_cdef(m) for m in deduped),
                reason_code="ambiguous_token",
            )
            if loc is not None
            else None
        )
        return _AmbiguousVal(deduped, prov=prov)
    prov = (
        ExplanationStep(
            kind=ProvenanceKind.TOKEN_LITERAL,
            location=loc,
            expression=token,
            detail=f"Token '{token}' is not in vanilla Mindustry content registry (may be modded).",
            output=token,
            reason_code="unknown_token",
        )
        if loc is not None
        else None
    )
    return _ScalarVal(token, prov=prov)


def scan_python_content_imports(
    tree: ast.Module,
) -> Tuple[Set[str], Dict[str, str]]:
    """Collect ``mlog.content`` module and collection aliases from top-level imports."""
    content_aliases: Set[str] = set()
    collection_aliases: Dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name in ("mlog.content", "src.mlog.content"):
                    content_aliases.add(alias.asname or "content")
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.module in ("mlog.content", "src.mlog.content", "content"):
                for alias in stmt.names:
                    imported = alias.name
                    target = alias.asname or alias.name
                    if imported == "content":
                        content_aliases.add(target)
                    elif imported in CONTENT_COLLECTION_NAMES:
                        collection_aliases[target] = imported
                    elif imported == "*":
                        content_aliases.add("content")
                        for cname in CONTENT_COLLECTION_NAMES:
                            collection_aliases[cname] = cname
            elif stmt.module in ("mlog", "src.mlog"):
                for alias in stmt.names:
                    if alias.name == "*":
                        content_aliases.add("content")
                    elif alias.name == "content":
                        content_aliases.add(alias.asname or "content")
    return content_aliases, collection_aliases


def _resolve_content_db_call(
    node: ast.Call,
    env: Dict[str, AbstractVal],
    content_aliases: Set[str],
    collection_aliases: Dict[str, str],
    filename: str,
    token_index_fn: TokenIndexFn,
) -> Optional[AbstractVal]:
    """Resolve deterministic ``content.get(...)``, ``content.by_token(...)``, etc. if static."""
    if not isinstance(node.func, ast.Attribute) or len(node.args) != 1 or node.keywords:
        return None
    method = node.func.attr
    if method not in ("get", "require", "by_token", "by_logic_id"):
        return None

    parts: List[str] = []
    cur: ast.AST = node.func.value
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    parts.reverse()

    rest: Optional[List[str]] = None
    if len(parts) >= 3 and parts[0] == "src" and parts[1] == "mlog" and parts[2] == "content":
        rest = parts[3:]
    elif len(parts) >= 2 and parts[0] == "mlog" and parts[1] == "content":
        rest = parts[2:]
    elif parts[0] in content_aliases:
        rest = parts[1:]
    elif parts[0] in collection_aliases:
        rest = [collection_aliases[parts[0]], *parts[1:]]
    else:
        return None

    loc = _node_loc(filename, node, opcode=".".join(parts[-2:] + [method]))
    expr_str = _unparse_expr(node)
    arg_val = eval_python_expr(
        node.args[0], env, content_aliases, collection_aliases, filename, token_index_fn
    )
    arg_prov = extract_prov(arg_val)
    inputs = (arg_prov,) if arg_prov is not None else ()
    if not isinstance(arg_val, _ScalarVal):
        return _UnknownVal(
            reason="dynamic_lookup_arg",
            prov=ExplanationStep(
                kind=ProvenanceKind.LOOKUP,
                location=loc,
                expression=expr_str,
                detail=f"Lookup argument '{_unparse_expr(node.args[0])}' is not a static literal.",
                output="unresolved",
                reason_code="dynamic_lookup_arg",
                inputs=inputs,
            ),
        )

    found: Optional[ContentDef] = None
    reason_not_found = "lookup_not_found"
    handled = False

    if len(rest) == 0:
        if method in ("get", "require") and isinstance(arg_val.value, str):
            found = _content_db.get(arg_val.value)
            handled = True
        elif method == "by_token" and isinstance(arg_val.value, str):
            found = _content_db.by_token(arg_val.value)
            handled = True
    elif len(rest) == 1 and rest[0] in CONTENT_COLLECTION_NAMES:
        col = _content_db.collection(rest[0])
        if method in ("get", "require") and isinstance(arg_val.value, str):
            found = col.get(arg_val.value)
            handled = True
        elif method == "by_token" and isinstance(arg_val.value, str):
            found = col.by_token(arg_val.value)
            handled = True
        elif method == "by_logic_id" and isinstance(arg_val.value, int) and not isinstance(arg_val.value, bool):
            found = col.by_logic_id(arg_val.value)
            reason_not_found = "lookup_out_of_range"
            handled = True

    if not handled:
        return None
    if found is not None:
        return _ContentVal(
            found,
            prov=ExplanationStep(
                kind=ProvenanceKind.LOOKUP,
                location=loc,
                expression=expr_str,
                detail=f"Registry lookup '{expr_str}' resolved to {_format_cdef(found)}.",
                output=_format_cdef(found),
                reason_code="literal_registry_lookup",
                inputs=inputs,
            ),
        )
    return _UnknownVal(
        reason=reason_not_found,
        prov=ExplanationStep(
            kind=ProvenanceKind.LOOKUP,
            location=loc,
            expression=expr_str,
            detail=f"Registry lookup '{expr_str}' found no vanilla Mindustry entry for {arg_val.value!r}.",
            output="unresolved",
            reason_code=reason_not_found,
            inputs=inputs,
        ),
    )


def eval_python_expr(
    node: ast.AST,
    env: Dict[str, AbstractVal],
    content_aliases: Set[str],
    collection_aliases: Dict[str, str],
    filename: str = "<stdin>",
    token_index_fn: TokenIndexFn = _get_token_index,
) -> AbstractVal:
    """Safely evaluate a static Python DSL expression into an AbstractVal with provenance."""
    loc = _node_loc(filename, node)
    expr_str = _unparse_expr(node)

    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        return _UnknownVal(
            reason="uninitialized",
            prov=ExplanationStep(
                kind=ProvenanceKind.UNINITIALIZED,
                location=loc,
                expression=node.id,
                detail=f"Variable '{node.id}' has no static assignment in scope at this point.",
                output="unresolved",
                reason_code="uninitialized",
            ),
        )

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (bool, int, str)):
            return _ScalarVal(
                node.value,
                prov=ExplanationStep(
                    kind=ProvenanceKind.SCALAR_LITERAL,
                    location=loc,
                    expression=expr_str,
                    detail=f"Constant literal {node.value!r}.",
                    output=repr(node.value),
                    reason_code="scalar_literal",
                ),
            )
        return _UnknownVal(
            reason="unsupported_constant",
            prov=ExplanationStep(
                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                location=loc,
                expression=expr_str,
                detail=f"Constant '{expr_str}' is not an int, bool, or str.",
                output="unresolved",
                reason_code="unsupported_constant",
            ),
        )

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        inner = eval_python_expr(
            node.operand, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        if isinstance(inner, _ScalarVal) and isinstance(inner.value, int) and not isinstance(inner.value, bool):
            val_int = -inner.value if isinstance(node.op, ast.USub) else inner.value
            inp = (inner.prov,) if inner.prov is not None else ()
            return _ScalarVal(
                val_int,
                prov=ExplanationStep(
                    kind=ProvenanceKind.SCALAR_LITERAL,
                    location=loc,
                    expression=expr_str,
                    detail=f"Unary literal integer {val_int}.",
                    output=repr(val_int),
                    reason_code="scalar_literal",
                    inputs=inp,
                ),
            )
        return _UnknownVal(
            reason="dynamic_expression",
            prov=ExplanationStep(
                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                location=loc,
                expression=expr_str,
                detail=f"Expression '{expr_str}' cannot be resolved to a static content value.",
                output="unresolved",
                reason_code="dynamic_expression",
            ),
        )

    if isinstance(node, ast.Attribute):
        try:
            resolved = resolve_content_attr_chain(
                node, content_aliases, collection_aliases, filename
            )
        except CompileError:
            resolved = None
        if resolved is not None:
            kind, _coll, cdef, prop_name = resolved
            if kind == "def" and cdef is not None:
                return _ContentVal(
                    cdef,
                    prov=ExplanationStep(
                        kind=ProvenanceKind.DIRECT_REFERENCE,
                        location=loc,
                        expression=expr_str,
                        detail=f"Direct Mindustry content reference '{expr_str}' -> {_format_cdef(cdef)}.",
                        output=_format_cdef(cdef),
                        reason_code="direct_content_attr",
                    ),
                )
            if kind == "prop" and cdef is not None and prop_name is not None:
                val = getattr(cdef, prop_name, None)
                if isinstance(val, (bool, int, str)):
                    return _ScalarVal(
                        val,
                        prov=ExplanationStep(
                            kind=ProvenanceKind.DIRECT_REFERENCE,
                            location=loc,
                            expression=expr_str,
                            detail=f"Content scalar property '{expr_str}' == {val!r}.",
                            output=repr(val),
                            reason_code="content_scalar_property",
                        ),
                    )
                return UNKNOWN_VAL
            return UNKNOWN_VAL

        if isinstance(node.value, ast.Name) and node.value.id in _CONTENT_ENUM_CLASSES:
            reg = ENUM_CLASS_TO_REGISTRY.get(node.value.id)
            if reg is not None:
                entry = reg.by_source_name.get(node.attr.upper())
                if entry is not None:
                    res = resolve_at_token_value(entry.mlog_token, token_index_fn)
                    if isinstance(res, _ContentVal):
                        return _ContentVal(
                            res.cdef,
                            prov=ExplanationStep(
                                kind=ProvenanceKind.ENUM_REFERENCE,
                                location=loc,
                                expression=expr_str,
                                detail=f"Enum reference '{expr_str}' resolves to {_format_cdef(res.cdef)}.",
                                output=_format_cdef(res.cdef),
                                reason_code="direct_enum_member",
                            ),
                        )
                    return res
        return _UnknownVal(
            reason="dynamic_attribute",
            prov=ExplanationStep(
                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                location=loc,
                expression=expr_str,
                detail=f"Attribute expression '{expr_str}' is not a static content reference.",
                output="unresolved",
                reason_code="dynamic_attribute",
            ),
        )

    if isinstance(node, ast.Tuple):
        items = tuple(
            eval_python_expr(
                elt, env, content_aliases, collection_aliases, filename, token_index_fn
            )
            for elt in node.elts
        )
        inputs = tuple(p for item in items if (p := extract_prov(item)) is not None)
        return _SequenceVal(
            items,
            "tuple",
            prov=ExplanationStep(
                kind=ProvenanceKind.CONTAINER_LITERAL,
                location=loc,
                expression=expr_str,
                detail=f"Static tuple literal of length {len(items)}.",
                output=f"tuple[{len(items)}]",
                reason_code="static_tuple",
                inputs=inputs,
            ),
        )

    if isinstance(node, ast.List):
        items = tuple(
            eval_python_expr(
                elt, env, content_aliases, collection_aliases, filename, token_index_fn
            )
            for elt in node.elts
        )
        inputs = tuple(p for item in items if (p := extract_prov(item)) is not None)
        return _SequenceVal(
            items,
            "list",
            prov=ExplanationStep(
                kind=ProvenanceKind.CONTAINER_LITERAL,
                location=loc,
                expression=expr_str,
                detail=f"Static list literal of length {len(items)}.",
                output=f"list[{len(items)}]",
                reason_code="static_list",
                inputs=inputs,
            ),
        )

    if isinstance(node, ast.Dict):
        entries: List[Tuple[Union[int, str, bool], AbstractVal]] = []
        dict_inputs: List[ExplanationStep] = []
        for k_node, v_node in zip(node.keys, node.values):
            if k_node is None:
                return UNKNOWN_VAL
            k_val = eval_python_expr(
                k_node, env, content_aliases, collection_aliases, filename, token_index_fn
            )
            if not isinstance(k_val, _ScalarVal):
                return UNKNOWN_VAL
            v_val = eval_python_expr(
                v_node, env, content_aliases, collection_aliases, filename, token_index_fn
            )
            vp = extract_prov(v_val)
            if vp is not None:
                dict_inputs.append(vp)
            entries.append((k_val.value, v_val))
        return _DictVal(
            tuple(entries),
            prov=ExplanationStep(
                kind=ProvenanceKind.CONTAINER_LITERAL,
                location=loc,
                expression=expr_str,
                detail=f"Static dict literal with {len(entries)} entries.",
                output=f"dict[{len(entries)}]",
                reason_code="static_dict",
                inputs=tuple(dict_inputs),
            ),
        )

    if isinstance(node, ast.Subscript):
        container = eval_python_expr(
            node.value, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        index_val = eval_python_expr(
            node.slice, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        c_prov = extract_prov(container)
        i_prov = extract_prov(index_val)
        sub_inputs = tuple(p for p in (c_prov, i_prov) if p is not None)

        if isinstance(container, _SequenceVal) and isinstance(index_val, _ScalarVal):
            if isinstance(index_val.value, int) and not isinstance(index_val.value, bool):
                idx = index_val.value
                if -len(container.items) <= idx < len(container.items):
                    elem = container.items[idx]
                    e_prov = extract_prov(elem)
                    all_inps = tuple(p for p in (e_prov, c_prov, i_prov) if p is not None)
                    step = ExplanationStep(
                        kind=ProvenanceKind.INDEXING,
                        location=loc,
                        expression=expr_str,
                        detail=f"Static {container.kind} index [{idx}] on '{_unparse_expr(node.value)}'.",
                        output=_format_cdef(elem.cdef) if isinstance(elem, _ContentVal) else expr_str,
                        reason_code="static_sequence_index",
                        inputs=all_inps,
                    )
                    return _with_prov(elem, step)
            return _UnknownVal(
                reason="index_out_of_range",
                prov=ExplanationStep(
                    kind=ProvenanceKind.INDEXING,
                    location=loc,
                    expression=expr_str,
                    detail=f"Sequence index '{expr_str}' is out of range or non-integer.",
                    output="unresolved",
                    reason_code="index_out_of_range",
                    inputs=sub_inputs,
                ),
            )
        if isinstance(container, _DictVal) and isinstance(index_val, _ScalarVal):
            for k, v in container.entries:
                if k == index_val.value and type(k) is type(index_val.value):
                    v_prov = extract_prov(v)
                    all_inps = tuple(p for p in (v_prov, c_prov, i_prov) if p is not None)
                    step = ExplanationStep(
                        kind=ProvenanceKind.INDEXING,
                        location=loc,
                        expression=expr_str,
                        detail=f"Static dict lookup [{index_val.value!r}] on '{_unparse_expr(node.value)}'.",
                        output=_format_cdef(v.cdef) if isinstance(v, _ContentVal) else expr_str,
                        reason_code="static_dict_index",
                        inputs=all_inps,
                    )
                    return _with_prov(v, step)
            return _UnknownVal(
                reason="dict_key_missing",
                prov=ExplanationStep(
                    kind=ProvenanceKind.INDEXING,
                    location=loc,
                    expression=expr_str,
                    detail=f"Static dict key {index_val.value!r} not present.",
                    output="unresolved",
                    reason_code="dict_key_missing",
                    inputs=sub_inputs,
                ),
            )
        reason = container.reason if isinstance(container, _UnknownVal) else "dynamic_subscript"
        return _UnknownVal(
            reason=reason,
            prov=ExplanationStep(
                kind=ProvenanceKind.INDEXING,
                location=loc,
                expression=expr_str,
                detail=f"Subscript '{expr_str}' cannot be resolved because container or key is unresolved ({reason}).",
                output="unresolved",
                reason_code=reason,
                inputs=sub_inputs,
            ),
        )

    if isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "lookup"
            and node.func.attr in _LOOKUP_METHODS
            and len(node.args) == 1
            and not node.keywords
        ):
            idx_val = eval_python_expr(
                node.args[0], env, content_aliases, collection_aliases, filename, token_index_fn
            )
            idx_prov = extract_prov(idx_val)
            inputs = (idx_prov,) if idx_prov is not None else ()
            if isinstance(idx_val, _ScalarVal) and isinstance(idx_val.value, int) and not isinstance(idx_val.value, bool):
                found = resolve_lookup_by_id(node.func.attr, idx_val.value)
                if found is not None:
                    return _ContentVal(
                        found,
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOKUP,
                            location=loc,
                            expression=expr_str,
                            detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' mapped to {_format_cdef(found)}.",
                            output=_format_cdef(found),
                            reason_code="literal_integer_lookup",
                            inputs=inputs,
                        ),
                    )
                return _UnknownVal(
                    reason="lookup_out_of_range",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.LOOKUP,
                        location=loc,
                        expression=expr_str,
                        detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' is outside vanilla Mindustry IDs.",
                        output="unresolved",
                        reason_code="lookup_out_of_range",
                        inputs=inputs,
                    ),
                )
            return _UnknownVal(
                reason="dynamic_lookup_index",
                prov=ExplanationStep(
                    kind=ProvenanceKind.LOOKUP,
                    location=loc,
                    expression=expr_str,
                    detail=f"Lookup index '{_unparse_expr(node.args[0])}' is dynamic/unresolved.",
                    output="unresolved",
                    reason_code="dynamic_lookup_index",
                    inputs=inputs,
                ),
            )

        db_val = _resolve_content_db_call(
            node, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        if db_val is not None:
            return db_val
        return _UnknownVal(
            reason="dynamic_call",
            prov=ExplanationStep(
                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                location=loc,
                expression=expr_str,
                detail=f"Runtime call '{expr_str}' produces a dynamic value.",
                output="unresolved",
                reason_code="dynamic_call",
            ),
        )

    return _UnknownVal(
        reason="dynamic_expression",
        prov=ExplanationStep(
            kind=ProvenanceKind.DYNAMIC_EXPRESSION,
            location=loc,
            expression=expr_str,
            detail=f"Dynamic expression '{expr_str}' cannot be evaluated statically.",
            output="unresolved",
            reason_code="dynamic_expression",
        ),
    )


def _subscript_root_name(node: ast.AST) -> Optional[str]:
    cur = node
    while isinstance(cur, ast.Subscript):
        cur = cur.value
    if isinstance(cur, ast.Name):
        return cur.id
    return None


def collect_assigned_and_mutated_names(stmts: Iterable[ast.stmt]) -> Set[str]:
    """Collect all variable names assigned, augmented, deleted, or mutated in *stmts*."""
    names: Set[str] = set()

    def _collect_target(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                _collect_target(elt)
        elif isinstance(target, ast.Starred):
            _collect_target(target.value)
        elif isinstance(target, ast.Subscript):
            root = _subscript_root_name(target.value)
            if root is not None:
                names.add(root)

    for stmt in stmts:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    _collect_target(t)
            elif isinstance(node, ast.AugAssign):
                _collect_target(node.target)
            elif isinstance(node, ast.AnnAssign):
                _collect_target(node.target)
            elif isinstance(node, ast.For):
                _collect_target(node.target)
            elif isinstance(node, ast.Delete):
                for t in node.targets:
                    _collect_target(t)
            elif isinstance(node, ast.Global):
                names.update(node.names)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.attr in _MUTATING_METHODS:
                    names.add(node.func.value.id)
    return names


def _val_output_summary(val: AbstractVal) -> str:
    if isinstance(val, _ContentVal):
        return _format_cdef(val.cdef)
    if isinstance(val, _AmbiguousVal):
        return "ambiguous(" + ", ".join(_format_cdef(c) for c in val.candidates) + ")"
    if isinstance(val, _ScalarVal):
        return repr(val.value)
    if isinstance(val, _SequenceVal):
        return f"{val.kind}[{len(val.items)}]"
    if isinstance(val, _DictVal):
        return f"dict[{len(val.entries)}]"
    return f"unresolved({val.reason})"


def assign_target(
    target: ast.AST,
    value: AbstractVal,
    env: Dict[str, AbstractVal],
    *,
    rhs_node: Optional[ast.AST] = None,
    stmt_loc: Optional[ContentReferenceLocation] = None,
) -> None:
    """Update *env* for an assignment target, recording assignment/alias/unpacking provenance."""
    if isinstance(target, ast.Name):
        rhs_prov = extract_prov(value)
        if stmt_loc is not None:
            is_alias = isinstance(rhs_node, ast.Name)
            kind = ProvenanceKind.ALIAS if is_alias else ProvenanceKind.ASSIGNMENT
            if isinstance(value, _UnknownVal):
                # Preserve dynamic/kill cause as an input step when overwriting a variable
                detail = (
                    f"Variable '{target.id}' assigned dynamic/unresolved expression '{_unparse_expr(rhs_node)}'."
                    if rhs_node is not None
                    else f"Variable '{target.id}' cleared or overwritten with unresolved value."
                )
                step = ExplanationStep(
                    kind=kind if rhs_node is not None else ProvenanceKind.DYNAMIC_EXPRESSION,
                    location=stmt_loc,
                    expression=f"{target.id} = {_unparse_expr(rhs_node)}" if rhs_node is not None else target.id,
                    detail=detail,
                    output="unresolved",
                    reason_code=value.reason,
                    inputs=(rhs_prov,) if rhs_prov is not None else (),
                )
                env[target.id] = _UnknownVal(reason=value.reason, prov=step)
            else:
                rhs_text = _unparse_expr(rhs_node) if rhs_node is not None else _val_output_summary(value)
                detail = (
                    f"Alias '{target.id} = {rhs_text}' propagates value {_val_output_summary(value)}."
                    if is_alias
                    else f"Assigned '{target.id} = {rhs_text}' -> {_val_output_summary(value)}."
                )
                step = ExplanationStep(
                    kind=kind,
                    location=stmt_loc,
                    expression=f"{target.id} = {rhs_text}",
                    detail=detail,
                    output=_val_output_summary(value),
                    reason_code="alias" if is_alias else "assignment",
                    inputs=(rhs_prov,) if rhs_prov is not None else (),
                )
                env[target.id] = _with_prov(value, step)
        else:
            if isinstance(value, _UnknownVal):
                if value.prov is not None:
                    env[target.id] = value
                else:
                    env.pop(target.id, None)
            else:
                env[target.id] = value
        return

    if isinstance(target, (ast.Tuple, ast.List)):
        seq_prov = extract_prov(value)
        if isinstance(value, _SequenceVal) and len(value.items) == len(target.elts):
            for idx, (sub_t, sub_v) in enumerate(zip(target.elts, value.items)):
                if stmt_loc is not None and isinstance(sub_t, ast.Name):
                    elem_prov = extract_prov(sub_v)
                    inputs = tuple(p for p in (elem_prov, seq_prov) if p is not None)
                    unpack_step = ExplanationStep(
                        kind=ProvenanceKind.UNPACKING,
                        location=stmt_loc,
                        expression=f"{sub_t.id} (index {idx} of {_unparse_expr(target)})",
                        detail=f"Unpacked element {idx} into '{sub_t.id}' -> {_val_output_summary(sub_v)}.",
                        output=_val_output_summary(sub_v),
                        reason_code="tuple_unpacking",
                        inputs=inputs,
                    )
                    env[sub_t.id] = _with_prov(sub_v, unpack_step)
                else:
                    assign_target(sub_t, sub_v, env, stmt_loc=stmt_loc)
        else:
            for sub_t in target.elts:
                assign_target(sub_t, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
        return

    if isinstance(target, ast.Starred):
        assign_target(target.value, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
        return

    if isinstance(target, ast.Subscript):
        root = _subscript_root_name(target.value)
        if root is not None:
            if stmt_loc is not None:
                prev = env.get(root)
                prev_prov = extract_prov(prev) if prev is not None else None
                kill_step = ExplanationStep(
                    kind=ProvenanceKind.MUTATION_KILL,
                    location=stmt_loc,
                    expression=_unparse_expr(target),
                    detail=f"Container '{root}' mutated via subscript assignment '{_unparse_expr(target)} = ...'.",
                    output="unresolved",
                    reason_code="mutation_kill",
                    inputs=(prev_prov,) if prev_prov is not None else (),
                )
                env[root] = _UnknownVal(reason="mutation_kill", prov=kill_step)
            else:
                env.pop(root, None)


def _node_loc(
    filename: str,
    node: ast.AST,
    opcode: Optional[str] = None,
) -> ContentReferenceLocation:
    return ContentReferenceLocation(
        filename=filename,
        line=getattr(node, "lineno", 1),
        column=getattr(node, "col_offset", 0),
        opcode=opcode,
        end_line=getattr(node, "end_lineno", None),
        end_column=getattr(node, "end_col_offset", None),
    )


def _unparse_expr(node: ast.AST) -> str:
    return ast.unparse(node) if hasattr(ast, "unparse") else type(node).__name__


def _call_name(func: ast.AST) -> Optional[str]:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return None


class _PythonDataflowWalker:
    """Flow-sensitive AST walker integrating direct references and provenance DAG."""

    def __init__(
        self,
        *,
        filename: str,
        content_aliases: Set[str],
        collection_aliases: Dict[str, str],
        acc: Any,
        token_index_fn: TokenIndexFn,
        non_content_tokens: Set[str],
    ) -> None:
        self.filename = filename
        self.content_aliases = content_aliases
        self.collection_aliases = collection_aliases
        self.acc = acc
        self.token_index_fn = token_index_fn
        self.non_content_tokens = non_content_tokens
        self.functions: Dict[str, ast.FunctionDef] = {}
        self.called_functions: Set[str] = set()
        self.active_functions: Set[str] = set()

    def _record_at_token(
        self,
        token: str,
        allowed: Optional[Tuple[ContentType, ...]],
        loc: ContentReferenceLocation,
    ) -> None:
        if token in self.non_content_tokens:
            return
        if allowed is not None and len(allowed) == 0:
            return
        all_matches = self.token_index_fn().get(token, ())
        if not all_matches:
            self.acc.add_unknown(
                token=token,
                reason="unknown_token",
                message=f"Token '{token}' is not a known Mindustry content token (may be modded or unsupported).",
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
            self.acc.add_unknown(
                token=token,
                reason="category_mismatch",
                message=f"Token '{token}' has content type '{actual}', expected {expected}.",
                loc=loc,
                candidates=all_matches,
            )
            return
        if len(filtered) > 1:
            self.acc.add_unknown(
                token=token,
                reason="ambiguous_token",
                message=f"Token '{token}' matches multiple content definitions.",
                loc=loc,
                candidates=filtered,
            )
            return
        self.acc.add_content(filtered[0], loc)

    def _record_direct_attr(
        self,
        node: ast.Attribute,
        allowed: Optional[Tuple[ContentType, ...]],
        opcode: Optional[str],
    ) -> bool:
        loc = _node_loc(self.filename, node, opcode=opcode)
        expr_text = _unparse_expr(node)
        try:
            resolved = resolve_content_attr_chain(
                node,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
            )
        except CompileError as exc:
            self.acc.add_unknown(
                token=expr_text,
                reason="unknown_token",
                message=str(exc),
                loc=loc,
            )
            return True

        if resolved is not None:
            kind, _coll, cdef, _prop = resolved
            if kind in ("def", "prop") and cdef is not None:
                direct_step = ExplanationStep(
                    kind=ProvenanceKind.DIRECT_REFERENCE,
                    location=loc,
                    expression=expr_text,
                    detail=f"Direct Mindustry content reference '{expr_text}' -> {_format_cdef(cdef)}.",
                    output=_format_cdef(cdef),
                    reason_code="direct_content_attr",
                )
                if allowed is not None and cdef.content_type not in allowed:
                    expected = (
                        ", ".join(t.value for t in allowed)
                        if allowed
                        else "a non-content runtime value"
                    )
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
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=cdef,
                            candidates=(cdef,),
                            allowed_types=allowed,
                            reason="direct_content_attr",
                            provenance=direct_step,
                        )
                    )
            return True

        if isinstance(node.value, ast.Name) and node.value.id in _CONTENT_ENUM_CLASSES:
            reg = ENUM_CLASS_TO_REGISTRY.get(node.value.id)
            if reg is None:
                return False
            entry = reg.by_source_name.get(node.attr.upper())
            if entry is None:
                self.acc.add_unknown(
                    token=f"{node.value.id}.{node.attr}",
                    reason="unknown_token",
                    message=f"Unknown {node.value.id} member '{node.attr}'.",
                    loc=loc,
                )
                return True
            self._record_at_token(entry.mlog_token, allowed, loc)
            matches = self.token_index_fn().get(entry.mlog_token, ())
            if len(matches) == 1 and (allowed is None or matches[0].content_type in allowed):
                enum_step = ExplanationStep(
                    kind=ProvenanceKind.ENUM_REFERENCE,
                    location=loc,
                    expression=expr_text,
                    detail=f"Enum reference '{expr_text}' resolves to {_format_cdef(matches[0])}.",
                    output=_format_cdef(matches[0]),
                    reason_code="direct_enum_member",
                )
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=matches[0],
                        candidates=(matches[0],),
                        allowed_types=allowed,
                        reason="direct_enum_member",
                        provenance=enum_step,
                    )
                )
            return True

        return False

    def _apply_resolved_value_at_arg(
        self,
        arg: ast.AST,
        val: AbstractVal,
        allowed: Optional[Tuple[ContentType, ...]],
        opcode: str,
        *,
        skip_add_content_on_match: bool = False,
    ) -> None:
        loc = _node_loc(self.filename, arg, opcode=opcode)
        expr_text = _unparse_expr(arg)
        val_prov = extract_prov(val)
        inputs = (val_prov,) if val_prov is not None else ()

        if isinstance(val, _ContentVal):
            cdef = val.cdef
            call_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=f"Passed '{expr_text}' (resolved to {_format_cdef(cdef)}) into '{opcode}'.",
                output=_format_cdef(cdef),
                reason_code="dataflow_resolved",
                inputs=inputs,
            )
            if allowed is not None and cdef.content_type not in allowed:
                expected = (
                    ", ".join(t.value for t in allowed)
                    if allowed
                    else "a non-content runtime value"
                )
                self.acc.add_unknown(
                    token=cdef.mlog_token or cdef.name,
                    reason="category_mismatch",
                    message=(
                        f"Content '{cdef.name}' ({cdef.content_type.value}) is incompatible "
                        f"with '{opcode}': expected {expected}."
                    ),
                    loc=loc,
                    candidates=(cdef,),
                )
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=cdef,
                        candidates=(cdef,),
                        allowed_types=allowed,
                        reason="category_mismatch",
                        provenance=call_step,
                    )
                )
            elif not skip_add_content_on_match:
                self.acc.add_content(cdef, loc)
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=cdef,
                        candidates=(cdef,),
                        allowed_types=allowed,
                        reason="dataflow_resolved",
                        provenance=call_step,
                    )
                )
            return

        if isinstance(val, _AmbiguousVal):
            cand_sources = (
                tuple((_format_cdef(c), cp) for c, cp in val.candidate_provs)
                if val.candidate_provs
                else (val_prov.candidate_sources if val_prov is not None else ())
            )
            amb_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=(
                    f"Argument '{expr_text}' to '{opcode}' is ambiguous across branches: "
                    + ", ".join(_format_cdef(c) for c in val.candidates)
                    + "."
                ),
                output=_val_output_summary(val),
                reason_code="branching_or_iteration_merge",
                inputs=inputs,
                candidate_sources=cand_sources,
            )
            self.acc.add_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.AMBIGUOUS,
                    location=loc,
                    candidates=val.candidates,
                    allowed_types=allowed,
                    reason="branching_or_iteration_merge",
                    provenance=amb_step,
                )
            )
            return

        if isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
            if opcode not in ("print", "format", "printchar", "select") and allowed is not None and len(allowed) > 0:
                self._record_at_token(val.value, allowed, loc)
                token_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=f"{opcode}(..., {expr_text}, ...)",
                    detail=f"Argument '{expr_text}' propagates token literal '{val.value}' into '{opcode}'.",
                    output=val.value,
                    reason_code="token_literal_propagation",
                    inputs=inputs,
                )
                matches = self.token_index_fn().get(val.value, ())
                if len(matches) == 1:
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=matches[0],
                            candidates=(matches[0],),
                            allowed_types=allowed,
                            reason="token_literal_propagation",
                            provenance=token_step,
                        )
                    )
                elif not matches:
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            allowed_types=allowed,
                            reason="unknown_token",
                            provenance=token_step,
                        )
                    )
            return

        if allowed is not None and len(allowed) > 0 and opcode not in ("print", "format", "printchar", "select"):
            reason = val.reason if isinstance(val, _UnknownVal) else "non_content_scalar"
            unres_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=f"Argument '{expr_text}' to '{opcode}' could not be resolved ({reason}).",
                output="unresolved",
                reason_code=reason,
                inputs=inputs,
            )
            self.acc.add_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.UNRESOLVED,
                    location=loc,
                    allowed_types=allowed,
                    reason=reason,
                    provenance=unres_step,
                )
            )

    def _visit_expr_for_side_effects(
        self,
        node: ast.AST,
        env: Dict[str, AbstractVal],
    ) -> None:
        """Scan an expression for direct references, nested calls, and mutating calls."""
        if isinstance(node, ast.Attribute):
            if self._record_direct_attr(node, allowed=None, opcode=None):
                return
            self._visit_expr_for_side_effects(node.value, env)
            return

        if isinstance(node, ast.Call):
            self._handle_call(node, env)
            return

        for child in ast.iter_child_nodes(node):
            self._visit_expr_for_side_effects(child, env)

    def _handle_call(
        self,
        node: ast.Call,
        env: Dict[str, AbstractVal],
    ) -> None:
        func_name = _call_name(node.func)
        if func_name is None:
            for child in ast.iter_child_nodes(node):
                self._visit_expr_for_side_effects(child, env)
            return

        # Track container mutation methods (e.g. lst.append(...), lst.clear())
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.attr in _MUTATING_METHODS
        ):
            target_var = node.func.value.id
            prev = env.get(target_var)
            prev_prov = extract_prov(prev) if prev is not None else None
            mut_loc = _node_loc(self.filename, node, opcode=func_name)
            kill_step = ExplanationStep(
                kind=ProvenanceKind.MUTATION_KILL,
                location=mut_loc,
                expression=_unparse_expr(node),
                detail=f"Container '{target_var}' mutated by '.{node.func.attr}(...)', invalidating static element knowledge.",
                output="unresolved",
                reason_code="mutation_kill",
                inputs=(prev_prov,) if prev_prov is not None else (),
            )
            env[target_var] = _UnknownVal(reason="mutation_kill", prov=kill_step)

        # Resolve deterministic lookup.<cat>(...)
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "lookup"
            and node.func.attr in _LOOKUP_METHODS
        ):
            loc = _node_loc(self.filename, node, opcode=func_name)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

            if len(node.args) in (1, 2) and not node.keywords:
                idx_val = eval_python_expr(
                    node.args[0], env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                )
                idx_prov = extract_prov(idx_val)
                inputs = (idx_prov,) if idx_prov is not None else ()
                expr_text = _unparse_expr(node)
                if isinstance(idx_val, _ScalarVal) and isinstance(idx_val.value, int) and not isinstance(idx_val.value, bool):
                    found = resolve_lookup_by_id(node.func.attr, idx_val.value)
                    if found is not None:
                        step = ExplanationStep(
                            kind=ProvenanceKind.LOOKUP,
                            location=loc,
                            expression=expr_text,
                            detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' mapped to {_format_cdef(found)}.",
                            output=_format_cdef(found),
                            reason_code="literal_integer_lookup",
                            inputs=inputs,
                        )
                        self.acc.add_content(found, loc)
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=expr_text,
                                status=InferenceStatus.RESOLVED,
                                location=loc,
                                resolved=found,
                                candidates=(found,),
                                reason="literal_integer_lookup",
                                provenance=step,
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env[node.args[1].id] = _ContentVal(found, prov=step)
                    else:
                        step = ExplanationStep(
                            kind=ProvenanceKind.LOOKUP,
                            location=loc,
                            expression=expr_text,
                            detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' is outside vanilla Mindustry IDs.",
                            output="unresolved",
                            reason_code="lookup_out_of_range",
                            inputs=inputs,
                        )
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=expr_text,
                                status=InferenceStatus.UNRESOLVED,
                                location=loc,
                                reason="lookup_out_of_range",
                                provenance=step,
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env[node.args[1].id] = _UnknownVal(reason="lookup_out_of_range", prov=step)
                else:
                    step = ExplanationStep(
                        kind=ProvenanceKind.LOOKUP,
                        location=loc,
                        expression=expr_text,
                        detail=f"Lookup index '{_unparse_expr(node.args[0])}' is dynamic/unresolved.",
                        output="unresolved",
                        reason_code="dynamic_lookup_index",
                        inputs=inputs,
                    )
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="dynamic_lookup_index",
                            provenance=step,
                        )
                    )
                    if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                        env[node.args[1].id] = _UnknownVal(reason="dynamic_lookup_index", prov=step)
            return

        db_val = _resolve_content_db_call(
            node, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
        )
        if db_val is not None:
            loc = _node_loc(self.filename, node, opcode=func_name)
            expr_text = _unparse_expr(node)
            if isinstance(db_val, _ContentVal):
                self.acc.add_content(db_val.cdef, loc)
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=db_val.cdef,
                        candidates=(db_val.cdef,),
                        reason="literal_registry_lookup",
                        provenance=db_val.prov,
                    )
                )
            elif isinstance(db_val, _UnknownVal):
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason=db_val.reason,
                        provenance=db_val.prov,
                    )
                )
            return

        # User-defined helper function call in the same module
        if func_name in self.functions and func_name not in self.active_functions:
            fn_def = self.functions[func_name]
            self.called_functions.add(func_name)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

            call_loc = _node_loc(self.filename, node, opcode=func_name)
            fn_env = dict(env)
            local_assigned = collect_assigned_and_mutated_names(fn_def.body)
            for lname in local_assigned:
                fn_env.pop(lname, None)
            param_names = [a.arg for a in fn_def.args.args]
            for pname in param_names:
                fn_env.pop(pname, None)
            for idx, pname in enumerate(param_names):
                if idx < len(node.args):
                    arg_val = eval_python_expr(
                        node.args[idx], env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    arg_prov = extract_prov(arg_val)
                    prop_step = ExplanationStep(
                        kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                        location=call_loc,
                        expression=f"{func_name}({pname}={_unparse_expr(node.args[idx])})",
                        detail=(
                            f"Propagated argument {idx} ('{_unparse_expr(node.args[idx])}') "
                            f"to parameter '{pname}' of '{func_name}'."
                        ),
                        output=_val_output_summary(arg_val),
                        reason_code="argument_propagation",
                        inputs=(arg_prov,) if arg_prov is not None else (),
                    )
                    fn_env[pname] = _with_prov(arg_val, prop_step)
            for kw in node.keywords:
                if kw.arg is not None and kw.arg in param_names:
                    kw_val = eval_python_expr(
                        kw.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    kw_prov = extract_prov(kw_val)
                    prop_step = ExplanationStep(
                        kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                        location=call_loc,
                        expression=f"{func_name}({kw.arg}={_unparse_expr(kw.value)})",
                        detail=f"Propagated keyword argument '{kw.arg}' to '{func_name}'.",
                        output=_val_output_summary(kw_val),
                        reason_code="argument_propagation",
                        inputs=(kw_prov,) if kw_prov is not None else (),
                    )
                    fn_env[kw.arg] = _with_prov(kw_val, prop_step)

            self.active_functions.add(func_name)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(func_name)

            # Kill module variables declared global inside the function
            for inner in ast.walk(fn_def):
                if isinstance(inner, ast.Global):
                    for gname in inner.names:
                        env[gname] = _UnknownVal(
                            reason="global_mutation",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.MUTATION_KILL,
                                location=call_loc,
                                expression=gname,
                                detail=f"Global variable '{gname}' may be modified by '{func_name}()'.",
                                output="unresolved",
                                reason_code="global_mutation",
                            ),
                        )
            return

        total = len(node.args)
        for idx, arg in enumerate(node.args):
            allowed = allowed_content_types_for_call_arg(func_name, idx, total)
            if isinstance(arg, ast.Attribute):
                if self._record_direct_attr(arg, allowed=allowed, opcode=func_name):
                    continue
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.startswith("@")
                and func_name not in ("print", "format", "printchar", "select")
                and allowed is not None
                and len(allowed) > 0
            ):
                loc = _node_loc(self.filename, arg, opcode=func_name)
                self._record_at_token(arg.value, allowed, loc)
                continue

            # For nested calls/subscripts/names, first visit nested side effects
            self._visit_expr_for_side_effects(arg, env)
            if allowed is not None and not isinstance(arg, ast.Constant):
                val = eval_python_expr(
                    arg, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                )
                is_direct_lookup = isinstance(arg, ast.Call) and (
                    (
                        isinstance(arg.func, ast.Attribute)
                        and isinstance(arg.func.value, ast.Name)
                        and arg.func.value.id == "lookup"
                    )
                    or _resolve_content_db_call(
                        arg, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    ) is not None
                )
                self._apply_resolved_value_at_arg(
                    arg, val, allowed, func_name, skip_add_content_on_match=is_direct_lookup
                )

        for kw in node.keywords:
            self._visit_expr_for_side_effects(kw.value, env)

    def walk_stmts(
        self,
        stmts: Sequence[ast.stmt],
        env: Dict[str, AbstractVal],
    ) -> None:
        """Walk statements sequentially, updating *env* and provenance in lexical order."""
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef):
                self.functions[stmt.name] = stmt
                continue

            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue

            if isinstance(stmt, ast.Assign):
                self._visit_expr_for_side_effects(stmt.value, env)
                rhs_val = eval_python_expr(
                    stmt.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                )
                stmt_loc = _node_loc(self.filename, stmt)
                for target in stmt.targets:
                    assign_target(target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                continue

            if isinstance(stmt, ast.AnnAssign):
                stmt_loc = _node_loc(self.filename, stmt)
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = eval_python_expr(
                        stmt.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    assign_target(stmt.target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
                continue

            if isinstance(stmt, ast.AugAssign):
                self._visit_expr_for_side_effects(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                t_name = _unparse_expr(stmt.target)
                prev = env.get(t_name)
                prev_prov = extract_prov(prev) if prev is not None else None
                aug_val = _UnknownVal(
                    reason="augmented_assignment",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                        location=stmt_loc,
                        expression=_unparse_expr(stmt),
                        detail=f"Augmented assignment on '{t_name}' produces a dynamic runtime value.",
                        output="unresolved",
                        reason_code="augmented_assignment",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    ),
                )
                assign_target(stmt.target, aug_val, env)
                continue

            if isinstance(stmt, ast.Delete):
                stmt_loc = _node_loc(self.filename, stmt)
                for target in stmt.targets:
                    del_val = _UnknownVal(
                        reason="deleted",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=stmt_loc,
                            expression=f"del {_unparse_expr(target)}",
                            detail=f"Variable '{_unparse_expr(target)}' deleted at line {stmt_loc.line}.",
                            output="unresolved",
                            reason_code="deleted",
                        ),
                    )
                    assign_target(target, del_val, env)
                continue

            if isinstance(stmt, ast.If):
                self._visit_expr_for_side_effects(stmt.test, env)
                then_env = dict(env)
                else_env = dict(env)
                self.walk_stmts(stmt.body, then_env)
                self.walk_stmts(stmt.orelse, else_env)
                merged = join_envs(then_env, else_env, join_loc=_node_loc(self.filename, stmt))
                env.clear()
                env.update(merged)
                continue

            if isinstance(stmt, ast.While):
                loop_loc = _node_loc(self.filename, stmt)
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    prev = env.get(name)
                    prev_prov = extract_prov(prev) if prev is not None else None
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is assigned or mutated inside 'while' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                            inputs=(prev_prov,) if prev_prov is not None else (),
                        ),
                    )
                self._visit_expr_for_side_effects(stmt.test, env)
                loop_env = dict(env)
                self.walk_stmts(stmt.body, loop_env)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is modified inside 'while' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if stmt.orelse:
                    self.walk_stmts(stmt.orelse, env)
                continue

            if isinstance(stmt, ast.For):
                loop_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(stmt.iter, env)
                iter_val = eval_python_expr(
                    stmt.iter, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                )
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is assigned or mutated inside 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                assign_target(stmt.target, UNKNOWN_VAL, env)

                loop_env = dict(env)
                if isinstance(stmt.target, ast.Name) and stmt.target.id not in loop_written:
                    if isinstance(iter_val, _SequenceVal) and iter_val.items:
                        joined_item = iter_val.items[0]
                        for item in iter_val.items[1:]:
                            joined_item = join_values(
                                joined_item,
                                item,
                                join_loc=loop_loc,
                                var_name=stmt.target.id,
                                join_kind=ProvenanceKind.LOOP_ITERATION,
                            )
                        if not isinstance(joined_item, _UnknownVal):
                            loop_env[stmt.target.id] = joined_item

                self.walk_stmts(stmt.body, loop_env)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' may vary across iterations of 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if isinstance(stmt.target, ast.Name):
                    env[stmt.target.id] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=stmt.target.id,
                            detail=f"Loop variable '{stmt.target.id}' is killed after 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if stmt.orelse:
                    self.walk_stmts(stmt.orelse, env)
                continue

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    self.walk_stmts([child], env)
                else:
                    self._visit_expr_for_side_effects(child, env)

    def analyze_uncalled_functions(self) -> None:
        """Analyze any FunctionDef never invoked at module level with unknown params."""
        for fname, fn_def in self.functions.items():
            if fname in self.called_functions:
                continue
            fn_env: Dict[str, AbstractVal] = {}
            self.active_functions.add(fname)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(fname)


def analyze_python_with_dataflow(
    tree: ast.Module,
    filename: str,
    acc: Any,
    *,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: Set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """Run flow-sensitive Python DSL content analysis with provenance DAG into *acc*."""
    content_aliases, collection_aliases = scan_python_content_imports(tree)
    walker = _PythonDataflowWalker(
        filename=filename,
        content_aliases=content_aliases,
        collection_aliases=collection_aliases,
        acc=acc,
        token_index_fn=token_index_fn,
        non_content_tokens=set(non_content_tokens),
    )
    env: Dict[str, AbstractVal] = {}
    walker.walk_stmts(tree.body, env)
    walker.analyze_uncalled_functions()


def _parse_int_literal(token: str) -> Optional[int]:
    if not token:
        return None
    if token.startswith(("0x", "-0x", "+0x", "0X", "-0X", "+0X")):
        return None
    try:
        return int(token)
    except ValueError:
        return None


def analyze_mlog_with_dataflow(
    source: str,
    filename: str,
    acc: Any,
    *,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: Set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """Run flow-sensitive `.mlog` content analysis with jump/loop awareness and provenance."""
    instructions = parse_mlog(source, filename=filename)
    if not instructions:
        return

    written_at: Dict[int, Set[str]] = {}
    for instr in instructions:
        written_at[instr.address] = set(get_instruction_dest_vars(instr))

    loop_kills: Dict[int, Tuple[Set[str], ContentReferenceLocation]] = {}
    for instr in instructions:
        if instr.opcode == "jump" and instr.args:
            try:
                target = int(instr.args[0])
            except ValueError:
                target = -1
            if 0 <= target <= instr.address:
                killed_set, _ = loop_kills.get(
                    target,
                    (
                        set(),
                        ContentReferenceLocation(
                            filename=filename,
                            line=instr.loc.line,
                            column=0,
                            address=instr.address,
                            opcode=instr.opcode,
                            context=instr.raw_text,
                        ),
                    ),
                )
                for addr in range(target, instr.address + 1):
                    killed_set.update(written_at.get(addr, ()))
                loop_kills[target] = (
                    killed_set,
                    ContentReferenceLocation(
                        filename=filename,
                        line=instr.loc.line,
                        column=0,
                        address=instr.address,
                        opcode=instr.opcode,
                        context=instr.raw_text,
                    ),
                )

    def _classify_token(
        token: str,
        allowed: Optional[Tuple[ContentType, ...]],
        loc: ContentReferenceLocation,
    ) -> None:
        if token in non_content_tokens:
            return
        if allowed is not None and len(allowed) == 0:
            return
        all_matches = token_index_fn().get(token, ())
        if not all_matches:
            acc.add_unknown(
                token=token,
                reason="unknown_token",
                message=f"Token '{token}' is not a known Mindustry content token (may be modded or unsupported).",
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

    def _eval_mlog_arg(
        arg: str,
        cur_env: Dict[str, AbstractVal],
        loc: ContentReferenceLocation,
    ) -> AbstractVal:
        if arg.startswith("@"):
            if arg in non_content_tokens:
                return UNKNOWN_VAL
            return resolve_at_token_value(arg, token_index_fn, loc=loc)
        int_val = _parse_int_literal(arg)
        if int_val is not None:
            return _ScalarVal(
                int_val,
                prov=ExplanationStep(
                    kind=ProvenanceKind.SCALAR_LITERAL,
                    location=loc,
                    expression=arg,
                    detail=f"Integer literal {int_val}.",
                    output=str(int_val),
                    reason_code="scalar_literal",
                ),
            )
        if len(arg) >= 2 and arg.startswith('"') and arg.endswith('"'):
            return _ScalarVal(arg[1:-1])
        return cur_env.get(arg, UNKNOWN_VAL)

    env: Dict[str, AbstractVal] = {}
    pending_joins: Dict[int, List[Dict[str, AbstractVal]]] = {}
    fallthrough_active = True

    for instr in instructions:
        addr = instr.address
        loc = ContentReferenceLocation(
            filename=filename,
            line=instr.loc.line,
            column=0,
            address=addr,
            opcode=instr.opcode,
            context=instr.raw_text,
        )

        incoming = pending_joins.pop(addr, None)
        if incoming is not None:
            if not fallthrough_active:
                merged_env = dict(incoming[0])
                for branch_env in incoming[1:]:
                    merged_env = join_envs(
                        merged_env,
                        branch_env,
                        join_loc=loc,
                        join_kind=ProvenanceKind.MLOG_JUMP_MERGE,
                    )
                env = merged_env
            else:
                for branch_env in incoming:
                    env = join_envs(
                        env,
                        branch_env,
                        join_loc=loc,
                        join_kind=ProvenanceKind.MLOG_JUMP_MERGE,
                    )
            fallthrough_active = True
        elif not fallthrough_active:
            env = {}
            fallthrough_active = True

        if addr in loop_kills:
            killed_vars, back_loc = loop_kills[addr]
            for var_name in killed_vars:
                prev = env.get(var_name)
                prev_prov = extract_prov(prev) if prev is not None else None
                env[var_name] = _UnknownVal(
                    reason="mlog_loop_kill",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.LOOP_KILL,
                        location=back_loc,
                        expression=var_name,
                        detail=f"Register '{var_name}' is modified inside jump loop targeting address {addr}.",
                        output="unresolved",
                        reason_code="mlog_loop_kill",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    ),
                )

        # Check content-typed input arguments (both literal @tokens and dataflow variables)
        for idx, arg in enumerate(instr.args):
            allowed = allowed_content_types_for_arg(instr.opcode, idx, instr.args)
            if allowed is None or len(allowed) == 0:
                continue
            if arg.startswith("@"):
                _classify_token(arg, allowed, loc)
                continue
            if _parse_int_literal(arg) is not None or (arg.startswith('"') and arg.endswith('"')):
                continue
            val = env.get(arg, UNKNOWN_VAL)
            val_prov = extract_prov(val)
            inputs = (val_prov,) if val_prov is not None else ()
            if isinstance(val, _ContentVal):
                call_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Instruction '{instr.opcode}' uses register '{arg}' -> {_format_cdef(val.cdef)}.",
                    output=_format_cdef(val.cdef),
                    reason_code="mlog_dataflow_resolved",
                    inputs=inputs,
                )
                if val.cdef.content_type not in allowed:
                    expected = (
                        ", ".join(t.value for t in allowed)
                        if allowed
                        else "a non-content runtime value"
                    )
                    acc.add_unknown(
                        token=val.cdef.mlog_token or val.cdef.name,
                        reason="category_mismatch",
                        message=f"Variable '{arg}' holds '{val.cdef.content_type.value}' ({val.cdef.name}), expected {expected}.",
                        loc=loc,
                        candidates=(val.cdef,),
                    )
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=arg,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=val.cdef,
                            candidates=(val.cdef,),
                            allowed_types=allowed,
                            reason="category_mismatch",
                            provenance=call_step,
                        )
                    )
                else:
                    acc.add_content(val.cdef, loc)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=arg,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=val.cdef,
                            candidates=(val.cdef,),
                            allowed_types=allowed,
                            reason="mlog_dataflow_resolved",
                            provenance=call_step,
                        )
                    )
            elif isinstance(val, _AmbiguousVal):
                cand_sources = (
                    tuple((_format_cdef(c), cp) for c, cp in val.candidate_provs)
                    if val.candidate_provs
                    else (val_prov.candidate_sources if val_prov is not None else ())
                )
                amb_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=instr.raw_text,
                    detail=(
                        f"Register '{arg}' at '{instr.opcode}' is ambiguous across jump branches: "
                        + ", ".join(_format_cdef(c) for c in val.candidates)
                        + "."
                    ),
                    output=_val_output_summary(val),
                    reason_code="mlog_branch_merge",
                    inputs=inputs,
                    candidate_sources=cand_sources,
                )
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.AMBIGUOUS,
                        location=loc,
                        candidates=val.candidates,
                        allowed_types=allowed,
                        reason="mlog_branch_merge",
                        provenance=amb_step,
                    )
                )
            elif isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
                if instr.opcode not in ("set", "select", "jump", "print", "printchar", "format"):
                    _classify_token(val.value, allowed, loc)
            elif instr.opcode not in ("set", "select", "jump", "print", "printchar", "format", "setprop", "sensor"):
                reason = val.reason if isinstance(val, _UnknownVal) else "mlog_unresolved_variable"
                unres_step = (
                    val_prov
                    if val_prov is not None
                    else ExplanationStep(
                        kind=ProvenanceKind.UNINITIALIZED,
                        location=loc,
                        expression=arg,
                        detail=f"Register '{arg}' has no static content assignment before '{instr.opcode}'.",
                        output="unresolved",
                        reason_code="mlog_unresolved_variable",
                    )
                )
                if val_prov is not None:
                    unres_step = ExplanationStep(
                        kind=ProvenanceKind.CALL_ARGUMENT,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"Register '{arg}' at '{instr.opcode}' is unresolved ({reason}).",
                        output="unresolved",
                        reason_code=reason,
                        inputs=(val_prov,),
                    )
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        allowed_types=allowed,
                        reason=reason,
                        provenance=unres_step,
                    )
                )

        # Update variable environment for instructions that write registers
        if instr.opcode == "set" and len(instr.args) >= 2:
            dest, src_arg = instr.args[0], instr.args[1]
            new_val = _eval_mlog_arg(src_arg, env, loc)
            src_prov = extract_prov(new_val)
            is_alias = src_arg in env and not src_arg.startswith("@") and _parse_int_literal(src_arg) is None
            set_kind = ProvenanceKind.ALIAS if is_alias else ProvenanceKind.MLOG_SET
            if isinstance(new_val, _UnknownVal):
                kill_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_REGISTER_KILL,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Register '{dest}' set from unresolved source '{src_arg}'.",
                    output="unresolved",
                    reason_code="mlog_unresolved_set",
                    inputs=(src_prov,) if src_prov is not None else (),
                )
                env[dest] = _UnknownVal(reason="mlog_unresolved_set", prov=kill_step)
            else:
                set_step = ExplanationStep(
                    kind=set_kind,
                    location=loc,
                    expression=instr.raw_text,
                    detail=(
                        f"Register alias '{dest} <- {src_arg}' ({_val_output_summary(new_val)})."
                        if is_alias
                        else f"Set register '{dest}' to {_val_output_summary(new_val)}."
                    ),
                    output=_val_output_summary(new_val),
                    reason_code="mlog_alias" if is_alias else "mlog_set",
                    inputs=(src_prov,) if src_prov is not None else (),
                )
                env[dest] = _with_prov(new_val, set_step)
        elif instr.opcode == "lookup" and len(instr.args) >= 3:
            cat_arg, dest, idx_arg = instr.args[0], instr.args[1], instr.args[2]
            idx_val = _eval_mlog_arg(idx_arg, env, loc)
            idx_prov = extract_prov(idx_val)
            inputs = (idx_prov,) if idx_prov is not None else ()
            if (
                cat_arg in _LOOKUP_METHODS
                and isinstance(idx_val, _ScalarVal)
                and isinstance(idx_val.value, int)
                and not isinstance(idx_val.value, bool)
            ):
                found = resolve_lookup_by_id(cat_arg, idx_val.value)
                if found is not None:
                    lk_step = ExplanationStep(
                        kind=ProvenanceKind.MLOG_LOOKUP,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"mlog lookup '{cat_arg} {idx_val.value}' resolved to {_format_cdef(found)}.",
                        output=_format_cdef(found),
                        reason_code="mlog_literal_lookup",
                        inputs=inputs,
                    )
                    env[dest] = _ContentVal(found, prov=lk_step)
                    acc.add_content(found, loc)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=found,
                            candidates=(found,),
                            reason="mlog_literal_lookup",
                            provenance=lk_step,
                        )
                    )
                else:
                    lk_step = ExplanationStep(
                        kind=ProvenanceKind.MLOG_LOOKUP,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"mlog lookup '{cat_arg} {idx_val.value}' is outside vanilla Mindustry IDs.",
                        output="unresolved",
                        reason_code="lookup_out_of_range",
                        inputs=inputs,
                    )
                    env[dest] = _UnknownVal(reason="lookup_out_of_range", prov=lk_step)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="lookup_out_of_range",
                            provenance=lk_step,
                        )
                    )
            else:
                lk_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_LOOKUP,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"mlog lookup index '{idx_arg}' is dynamic/unresolved.",
                    output="unresolved",
                    reason_code="dynamic_lookup_index",
                    inputs=inputs,
                )
                env[dest] = _UnknownVal(reason="dynamic_lookup_index", prov=lk_step)
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=instr.raw_text,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason="dynamic_lookup_index",
                        provenance=lk_step,
                    )
                )
        else:
            for dest_var in written_at.get(addr, ()):
                prev = env.get(dest_var)
                prev_prov = extract_prov(prev) if prev is not None else None
                kill_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_REGISTER_KILL,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Register '{dest_var}' overwritten by '{instr.opcode}' instruction.",
                    output="unresolved",
                    reason_code="mlog_register_kill",
                    inputs=(prev_prov,) if prev_prov is not None else (),
                )
                env[dest_var] = _UnknownVal(reason="mlog_register_kill", prov=kill_step)

        # Propagate forward jump edges
        if instr.opcode == "jump" and instr.args:
            try:
                target = int(instr.args[0])
            except ValueError:
                target = -1
            if target > addr:
                pending_joins.setdefault(target, []).append(dict(env))
            cond = instr.args[1] if len(instr.args) > 1 else ""
            if cond == "always":
                fallthrough_active = False


__all__ = [
    "AbstractVal",
    "AnalysisOptions",
    "ContentInferenceRecord",
    "ContentReferenceLocation",
    "ExplanationStep",
    "InferenceStatus",
    "ProvenanceKind",
    "UNKNOWN_VAL",
    "_AmbiguousVal",
    "_ContentVal",
    "_DictVal",
    "_ScalarVal",
    "_SequenceVal",
    "_UnknownVal",
    "analyze_mlog_with_dataflow",
    "analyze_python_with_dataflow",
    "assign_target",
    "collect_assigned_and_mutated_names",
    "eval_python_expr",
    "extract_prov",
    "join_envs",
    "join_values",
    "resolve_at_token_value",
    "resolve_lookup_by_id",
    "scan_python_content_imports",
]

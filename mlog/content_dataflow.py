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
import hashlib
import importlib.machinery
import os
import posixpath
import sys
import sysconfig
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
    Callable,
    Optional,
    Union,
)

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

_CONTENT_ENUM_CLASSES: set[str] = {
    "Items",
    "Liquids",
    "Units",
    "Teams",
    "StatusEffects",
    "Weathers",
}

_LOOKUP_METHODS: set[str] = {"item", "block", "unit", "liquid", "team"}

_MUTATING_METHODS: set[str] = {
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

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        payload: dict[str, Any] = {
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
    interprocedural: bool = False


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
    IMPORT_BINDING = "import_binding"
    ARGUMENT_PROPAGATION = "argument_propagation"
    FUNCTION_RETURN = "function_return"
    CALL_RETURN = "call_return"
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
    inputs: tuple[ExplanationStep, ...] = ()
    candidate_sources: tuple[tuple[str, ExplanationStep], ...] = ()

    def to_dict(self, *, include_inputs: bool = False) -> dict[str, Any]:
        """Return a JSON-serializable representation of this provenance step."""
        payload: dict[str, Any] = {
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
        instance: Optional[ContentInferenceRecord],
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
    candidates: tuple[ContentDef, ...] = ()
    allowed_types: Optional[tuple[ContentType, ...]] = None
    reason: str = ""
    provenance: Optional[ExplanationStep] = None
    _lazy_provenance: Optional[tuple[Any, int]] = field(
        default=None, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self._lazy_provenance is not None and self.provenance is None:
            try:
                object.__delattr__(self, "provenance")
            except AttributeError:
                pass

    def to_dict(self, *, include_provenance: bool = False) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        payload: dict[str, Any] = {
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


setattr(ContentInferenceRecord, "provenance", _LazyProvenanceDescr())  # noqa: B010 - descriptor install avoids mypy [assignment] on Optional[ExplanationStep] dataclass field


@dataclass(frozen=True)
class CallEdge:
    """Directed call or import edge in an intra-module or cross-module static graph."""

    caller: str
    callee: str
    line: int
    resolved: bool
    caller_module: str = "<module>"
    callee_module: Optional[str] = None
    kind: str = "call"
    reason: str = ""


@dataclass(frozen=True)
class CallGraph:
    """Static intra-module or cross-module call graph with Tarjan SCC decomposition."""

    functions: tuple[str, ...]
    edges: tuple[CallEdge, ...]
    sccs: tuple[tuple[str, ...], ...]
    recursive_functions: tuple[str, ...]
    modules: tuple[str, ...] = ()
    import_edges: tuple[CallEdge, ...] = ()


@dataclass(frozen=True)
class InterproceduralStats:
    """Observability metrics for interprocedural summary & call-graph analysis."""

    function_count: int = 0
    summary_count: int = 0
    call_graph_nodes: int = 0
    call_graph_edges: int = 0
    resolved_edges: int = 0
    unresolved_edges: int = 0
    recursive_functions: int = 0
    scc_count: int = 0
    total_iterations: int = 0
    module_count: int = 0
    import_edges: int = 0
    cross_module_edges: int = 0


# ---------------------------------------------------------------------------
# Abstract value lattice with lightweight provenance DAG pointers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _BottomVal:
    """Bottom lattice element used to initialize recursive SCC fixpoints."""

    prov: Optional[ExplanationStep] = None


BOTTOM_VAL = _BottomVal()


@dataclass(frozen=True)
class _ParamVal:
    """Symbolic formal parameter placeholder inside a function summary."""

    param_idx: int
    param_name: str
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _SummaryBranchVal:
    """Conditional join over parameter-dependent and/or concrete branches."""

    options: tuple[AbstractVal, ...]
    join_loc: Optional[ContentReferenceLocation] = None
    var_name: str = ""
    prov: Optional[ExplanationStep] = None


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

    candidates: tuple[ContentDef, ...]
    prov: Optional[ExplanationStep] = None
    candidate_provs: tuple[tuple[ContentDef, ExplanationStep], ...] = ()


@dataclass(frozen=True)
class _ScalarVal:
    """Compile-time scalar constant (int, str, or bool)."""

    value: Union[int, str, bool]
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _SequenceVal:
    """Immutable snapshot of a static tuple/list literal."""

    items: tuple[AbstractVal, ...]
    kind: str  # "tuple" or "list"
    prov: Optional[ExplanationStep] = None


@dataclass(frozen=True)
class _DictVal:
    """Immutable snapshot of a static dict literal with scalar keys."""

    entries: tuple[tuple[Union[int, str, bool], AbstractVal], ...]
    prov: Optional[ExplanationStep] = None


AbstractVal = Union[
    _UnknownVal,
    _ContentVal,
    _AmbiguousVal,
    _ScalarVal,
    _SequenceVal,
    _DictVal,
    _BottomVal,
    _ParamVal,
    _SummaryBranchVal,
]

TokenIndexFn = Callable[[], dict[str, tuple[ContentDef, ...]]]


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
    if isinstance(val, _BottomVal):
        return _BottomVal(prov=prov)
    if isinstance(val, _ParamVal):
        return _ParamVal(val.param_idx, val.param_name, prov=prov)
    if isinstance(val, _SummaryBranchVal):
        return _SummaryBranchVal(val.options, join_loc=val.join_loc, var_name=val.var_name, prov=prov)
    return _UnknownVal(val.reason, prov=prov)


def _abstract_val_sort_key(val: AbstractVal) -> tuple[Any, ...]:
    """Deterministic structural sort key for AbstractVal (ignoring provenance)."""
    if isinstance(val, _BottomVal):
        return (0,)
    if isinstance(val, _UnknownVal):
        return (1, val.reason)
    if isinstance(val, _ParamVal):
        return (2, val.param_idx)
    if isinstance(val, _ContentVal):
        return (3, val.cdef.content_type.value, val.cdef.name)
    if isinstance(val, _AmbiguousVal):
        return (4, tuple((c.content_type.value, c.name) for c in val.candidates))
    if isinstance(val, _ScalarVal):
        return (5, type(val.value).__qualname__, repr(val.value))
    if isinstance(val, _SequenceVal):
        return (6, val.kind, tuple(_abstract_val_sort_key(x) for x in val.items))
    if isinstance(val, _DictVal):
        return (7, tuple((type(k).__qualname__, repr(k), _abstract_val_sort_key(v)) for k, v in val.entries))
    if isinstance(val, _SummaryBranchVal):
        return (8, tuple(_abstract_val_sort_key(o) for o in val.options))
    return (9,)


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
    if isinstance(v1, _BottomVal) and isinstance(v2, _BottomVal):
        return True
    if isinstance(v1, _ParamVal) and isinstance(v2, _ParamVal):
        return v1.param_idx == v2.param_idx
    if isinstance(v1, _SummaryBranchVal) and isinstance(v2, _SummaryBranchVal):
        return len(v1.options) == len(v2.options) and all(
            _same_semantic_value(a, b) for a, b in zip(v1.options, v2.options)
        )
    if isinstance(v1, _UnknownVal) and isinstance(v2, _UnknownVal):
        return v1.reason == v2.reason
    return False


def _depends_on_params(val: AbstractVal) -> bool:
    if isinstance(val, (_ParamVal, _SummaryBranchVal, _BottomVal)):
        return True
    if isinstance(val, _SequenceVal):
        return any(_depends_on_params(item) for item in val.items)
    if isinstance(val, _DictVal):
        return any(_depends_on_params(v) for _k, v in val.entries)
    return False


def _dedup_defs(defs: Iterable[ContentDef]) -> tuple[ContentDef, ...]:
    by_key: dict[tuple[ContentType, str], ContentDef] = {}
    for d in defs:
        by_key[(d.content_type, d.name)] = d
    return tuple(
        by_key[k]
        for k in sorted(by_key.keys(), key=lambda item: (item[0].value, item[1]))
    )


def _collect_candidate_provs(
    val: AbstractVal,
) -> tuple[tuple[ContentDef, ExplanationStep], ...]:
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
    if isinstance(v1, _BottomVal):
        return v2
    if isinstance(v2, _BottomVal):
        return v1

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

    if isinstance(v1, (_ParamVal, _SummaryBranchVal)) or isinstance(
        v2, (_ParamVal, _SummaryBranchVal)
    ):
        opts: list[AbstractVal] = []
        for item in (v1, v2):
            if isinstance(item, _SummaryBranchVal):
                opts.extend(item.options)
            else:
                opts.append(item)
        deduped_opts: list[AbstractVal] = []
        for cand in opts:
            if isinstance(cand, _BottomVal):
                continue
            if not any(_same_semantic_value(cand, prev) for prev in deduped_opts):
                deduped_opts.append(cand)
        deduped_opts.sort(key=_abstract_val_sort_key)
        if not deduped_opts:
            return BOTTOM_VAL
        if len(deduped_opts) == 1:
            return deduped_opts[0]
        if len(deduped_opts) > 16:
            return UNKNOWN_VAL
        step = (
            ExplanationStep(
                kind=join_kind,
                location=join_loc,
                expression=var_name or "<merge>",
                detail=f"Summary branches merge {len(deduped_opts)} parameter-dependent outcomes.",
                output=f"summary_merge[{len(deduped_opts)}]",
                reason_code="summary_branch_merge",
                inputs=inputs,
            )
            if join_loc is not None and inputs
            else p1
        )
        return _SummaryBranchVal(
            tuple(deduped_opts),
            join_loc=join_loc,
            var_name=var_name,
            prov=step,
        )

    defs1: Optional[tuple[ContentDef, ...]] = None
    defs2: Optional[tuple[ContentDef, ...]] = None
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

        cand_map: dict[tuple[ContentType, str], tuple[ContentDef, ExplanationStep]] = {}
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
    env1: dict[str, AbstractVal],
    env2: dict[str, AbstractVal],
    *,
    join_loc: Optional[ContentReferenceLocation] = None,
    join_kind: ProvenanceKind = ProvenanceKind.BRANCH_JOIN,
) -> dict[str, AbstractVal]:
    """Pointwise join of two variable environments."""
    all_keys = sorted(set(env1.keys()) | set(env2.keys()))
    merged: dict[str, AbstractVal] = {}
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
) -> tuple[set[str], dict[str, str]]:
    """Collect ``mlog.content`` module and collection aliases from top-level imports."""
    content_aliases: set[str] = set()
    collection_aliases: dict[str, str] = {}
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
    env: dict[str, AbstractVal],
    content_aliases: set[str],
    collection_aliases: dict[str, str],
    filename: str,
    token_index_fn: TokenIndexFn,
    call_resolver: Optional[Callable[[ast.Call, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
    name_resolver: Optional[Callable[[str, ast.Name, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
    attr_resolver: Optional[Callable[[ast.Attribute, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
) -> Optional[AbstractVal]:
    """Resolve deterministic ``content.get(...)``, ``content.by_token(...)``, etc. if static."""
    if not isinstance(node.func, ast.Attribute) or len(node.args) != 1 or node.keywords:
        return None
    method = node.func.attr
    if method not in ("get", "require", "by_token", "by_logic_id"):
        return None

    parts: list[str] = []
    cur: ast.AST = node.func.value
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    parts.reverse()

    rest: Optional[list[str]] = None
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
        node.args[0],
        env,
        content_aliases,
        collection_aliases,
        filename,
        token_index_fn,
        call_resolver=call_resolver,
        name_resolver=name_resolver,
        attr_resolver=attr_resolver,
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


def _fast_expr_str(node: ast.AST) -> str:
    """Fast expression formatter avoiding ast.unparse for common Names, Constants, and Attr chains."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, (bool, int)):
            return repr(v)
        if isinstance(v, str) and "'" not in v and "\\" not in v and "\n" not in v and "\r" not in v:
            return f"'{v}'"
        return ast.unparse(node)
    if isinstance(node, ast.Attribute):
        parts = _extract_attr_chain(node)
        if parts is not None:
            return ".".join(parts)
    return _unparse_expr(node)


def eval_python_expr(
    node: ast.AST,
    env: dict[str, AbstractVal],
    content_aliases: set[str],
    collection_aliases: dict[str, str],
    filename: str = "<stdin>",
    token_index_fn: TokenIndexFn = _get_token_index,
    call_resolver: Optional[Callable[[ast.Call, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
    name_resolver: Optional[Callable[[str, ast.Name, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
    attr_resolver: Optional[Callable[[ast.Attribute, dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
) -> AbstractVal:
    """Safely evaluate a static Python DSL expression into an AbstractVal with provenance."""
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if name_resolver is not None:
            resolved_name = name_resolver(node.id, node, env)
            if resolved_name is not None:
                return resolved_name
        loc = _node_loc(filename, node)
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

    loc = _node_loc(filename, node)

    if isinstance(node, ast.Constant):
        expr_str = _fast_expr_str(node)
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
            node.operand,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        expr_str = _fast_expr_str(node)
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

    if isinstance(node, ast.IfExp):
        b_val = eval_python_expr(
            node.body,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        o_val = eval_python_expr(
            node.orelse,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        return join_values(b_val, o_val, join_loc=loc, var_name=_fast_expr_str(node))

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
                expr_str = _fast_expr_str(node)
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
                    expr_str = _fast_expr_str(node)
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
                        expr_str = _fast_expr_str(node)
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
        if attr_resolver is not None:
            resolved_attr = attr_resolver(node, env)
            if resolved_attr is not None:
                return resolved_attr
        expr_str = _fast_expr_str(node)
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
                elt,
                env,
                content_aliases,
                collection_aliases,
                filename,
                token_index_fn,
                call_resolver=call_resolver,
                name_resolver=name_resolver,
                attr_resolver=attr_resolver,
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
                expression=_fast_expr_str(node),
                detail=f"Static tuple literal of length {len(items)}.",
                output=f"tuple[{len(items)}]",
                reason_code="static_tuple",
                inputs=inputs,
            ),
        )

    if isinstance(node, ast.List):
        items = tuple(
            eval_python_expr(
                elt,
                env,
                content_aliases,
                collection_aliases,
                filename,
                token_index_fn,
                call_resolver=call_resolver,
                name_resolver=name_resolver,
                attr_resolver=attr_resolver,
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
                expression=_fast_expr_str(node),
                detail=f"Static list literal of length {len(items)}.",
                output=f"list[{len(items)}]",
                reason_code="static_list",
                inputs=inputs,
            ),
        )

    if isinstance(node, ast.Dict):
        entries: list[tuple[Union[int, str, bool], AbstractVal]] = []
        dict_inputs: list[ExplanationStep] = []
        for k_node, v_node in zip(node.keys, node.values):
            if k_node is None:
                return UNKNOWN_VAL
            k_val = eval_python_expr(
                k_node,
                env,
                content_aliases,
                collection_aliases,
                filename,
                token_index_fn,
                call_resolver=call_resolver,
                name_resolver=name_resolver,
                attr_resolver=attr_resolver,
            )
            if not isinstance(k_val, _ScalarVal):
                return UNKNOWN_VAL
            v_val = eval_python_expr(
                v_node,
                env,
                content_aliases,
                collection_aliases,
                filename,
                token_index_fn,
                call_resolver=call_resolver,
                name_resolver=name_resolver,
                attr_resolver=attr_resolver,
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
                expression=_fast_expr_str(node),
                detail=f"Static dict literal with {len(entries)} entries.",
                output=f"dict[{len(entries)}]",
                reason_code="static_dict",
                inputs=tuple(dict_inputs),
            ),
        )

    if isinstance(node, ast.Subscript):
        container = eval_python_expr(
            node.value,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        index_val = eval_python_expr(
            node.slice,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        c_prov = extract_prov(container)
        i_prov = extract_prov(index_val)
        sub_inputs = tuple(p for p in (c_prov, i_prov) if p is not None)
        expr_str = _fast_expr_str(node)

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
                        detail=f"Static {container.kind} index [{idx}] on '{_fast_expr_str(node.value)}'.",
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
                        detail=f"Static dict lookup [{index_val.value!r}] on '{_fast_expr_str(node.value)}'.",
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
                node.args[0],
                env,
                content_aliases,
                collection_aliases,
                filename,
                token_index_fn,
                call_resolver=call_resolver,
                name_resolver=name_resolver,
                attr_resolver=attr_resolver,
            )
            idx_prov = extract_prov(idx_val)
            inputs = (idx_prov,) if idx_prov is not None else ()
            expr_str = _fast_expr_str(node)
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
                    detail=f"Lookup index '{_fast_expr_str(node.args[0])}' is dynamic/unresolved.",
                    output="unresolved",
                    reason_code="dynamic_lookup_index",
                    inputs=inputs,
                ),
            )

        db_val = _resolve_content_db_call(
            node,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
            name_resolver=name_resolver,
            attr_resolver=attr_resolver,
        )
        if db_val is not None:
            return db_val
        if call_resolver is not None:
            resolved_call = call_resolver(node, env)
            if resolved_call is not None:
                return resolved_call
        expr_str = _fast_expr_str(node)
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

    expr_str = _fast_expr_str(node)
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


_AST_MATCH_TYPES: tuple[type, ...] = (ast.Match,) if hasattr(ast, "Match") else ()
_AST_MATCH_BINDING_TYPES: tuple[type, ...] = tuple(
    t for t in (
        getattr(ast, "MatchAs", None),
        getattr(ast, "MatchStar", None),
        getattr(ast, "MatchMapping", None),
    )
    if t is not None
)


def _collect_match_pattern_names(pattern: ast.AST, names: set[str]) -> None:
    """Collect variable names bound by a structural ``match`` pattern."""
    stack: list[ast.AST] = [pattern]
    while stack:
        cur: Any = stack.pop()
        cname = type(cur).__name__
        if cname == "MatchAs":
            if cur.name:
                names.add(cur.name)
            if cur.pattern is not None:
                stack.append(cur.pattern)
        elif cname == "MatchStar":
            if cur.name:
                names.add(cur.name)
        elif cname == "MatchMapping":
            if cur.rest:
                names.add(cur.rest)
            stack.extend(cur.patterns)
        elif cname in ("MatchSequence", "MatchOr"):
            stack.extend(cur.patterns)
        elif cname == "MatchClass":
            stack.extend(cur.patterns)
            stack.extend(cur.kwd_patterns)


def _is_irrefutable_match_case(case: Any) -> bool:
    """Return True if *case* matches any subject unconditionally."""
    if case.guard is not None:
        return False

    def _irrefutable_pat(pat: Any) -> bool:
        pname = type(pat).__name__
        if pname == "MatchAs":
            return pat.pattern is None or _irrefutable_pat(pat.pattern)
        if pname == "MatchOr":
            return any(_irrefutable_pat(p) for p in pat.patterns)
        return False

    return _irrefutable_pat(case.pattern)


def collect_assigned_and_mutated_names(stmts: Iterable[ast.stmt]) -> set[str]:
    """Collect all variable names assigned, augmented, deleted, or mutated in *stmts*."""
    names: set[str] = set()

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
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.For, ast.AsyncFor)):
                _collect_target(node.target)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        _collect_target(item.optional_vars)
            elif isinstance(node, ast.NamedExpr):
                names.add(node.target.id)
            elif isinstance(node, ast.ExceptHandler) and node.name:  # noqa: SIM114 - keep separate so mypy narrows ExceptHandler.name to str
                names.add(node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name != "*":
                        names.add(alias.asname or alias.name)
            elif isinstance(node, ast.Delete):
                for t in node.targets:
                    _collect_target(t)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                names.update(node.names)
            elif _AST_MATCH_BINDING_TYPES and isinstance(node, _AST_MATCH_BINDING_TYPES):
                _collect_match_pattern_names(node, names)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.attr in _MUTATING_METHODS
            ):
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
    if isinstance(val, _ParamVal):
        return f"param:{val.param_name}"
    if isinstance(val, _SummaryBranchVal):
        return f"summary_branch[{len(val.options)}]"
    if isinstance(val, _BottomVal):
        return "bottom"
    return f"unresolved({val.reason})"


def assign_target(
    target: ast.AST,
    value: AbstractVal,
    env: dict[str, AbstractVal],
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


def _extract_attr_chain(node: ast.AST) -> Optional[list[str]]:
    """Return dotted identifier parts ``[root, attr1, ...]`` or None if non-name root."""
    parts: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    parts.reverse()
    return parts


_MAX_SCC_ITERATIONS = 8


@dataclass(frozen=True)
class _ParamSink:
    """Content-typed call sink inside a function depending on parameters."""

    opcode: str
    arg_expr: str
    arg_val: AbstractVal
    allowed: Optional[tuple[ContentType, ...]]
    loc: ContentReferenceLocation
    is_direct_lookup: bool = False


@dataclass(frozen=True)
class _FunctionSummary:
    """Reusable summary of a module-level function's content & return behavior."""

    name: str
    param_names: tuple[str, ...]
    default_vals: tuple[Optional[AbstractVal], ...]
    has_vararg: bool
    has_kwarg: bool
    global_writes: tuple[str, ...]
    is_recursive: bool
    return_val: AbstractVal
    param_sinks: tuple[_ParamSink, ...]
    static_content_refs: tuple[tuple[ContentDef, ContentReferenceLocation], ...]
    static_unknowns: tuple[
        tuple[str, str, str, ContentReferenceLocation, tuple[ContentDef, ...]], ...
    ]
    static_inferences: tuple[ContentInferenceRecord, ...]
    iteration_count: int = 1


class _SummaryCollectorAcc:
    """Local accumulator used while computing a function summary."""

    def __init__(self) -> None:
        self.content_refs: list[tuple[ContentDef, ContentReferenceLocation]] = []
        self.unknowns: list[
            tuple[str, str, str, ContentReferenceLocation, tuple[ContentDef, ...]]
        ] = []
        self.inferences: list[ContentInferenceRecord] = []

    def add_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        self.content_refs.append((cdef, loc))

    def add_unknown(
        self,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: tuple[ContentDef, ...] = (),
    ) -> None:
        self.unknowns.append((token, reason, message, loc, candidates))

    def add_inference(self, record: ContentInferenceRecord) -> None:
        self.inferences.append(record)


def _tarjan_sccs(
    nodes: Sequence[str],
    adj: dict[str, set[str]],
) -> tuple[tuple[tuple[str, ...], ...], set[str]]:
    """Return SCCs in bottom-up topological order and set of recursive function names."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[tuple[str, ...]] = []
    recursive: set[str] = set()

    def _strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)

        for w in sorted(adj.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            comp_tuple = tuple(sorted(comp))
            sccs.append(comp_tuple)
            if len(comp_tuple) > 1 or (v in adj.get(v, ())):
                recursive.update(comp_tuple)

    for n in nodes:
        if n not in indices:
            _strongconnect(n)

    return tuple(sccs), recursive


def _collect_direct_calls_in_stmts(
    stmts: Sequence[ast.stmt],
    *,
    skip_nested_defs: bool = True,
) -> list[ast.Call]:
    calls: list[ast.Call] = []

    def _walk_node(node: ast.AST) -> None:
        if skip_nested_defs and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            calls.append(node)
        for child in ast.iter_child_nodes(node):
            _walk_node(child)

    for stmt in stmts:
        _walk_node(stmt)
    return calls


def build_call_graph(source_or_tree: Union[str, ast.Module]) -> CallGraph:
    """Build an intra-module static CallGraph with Tarjan SCC decomposition."""
    tree = (
        ast.parse(source_or_tree)
        if isinstance(source_or_tree, str)
        else source_or_tree
    )
    fn_counts: dict[str, int] = {}
    fn_defs: dict[str, ast.FunctionDef] = {}
    rebound_names: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            fn_counts[stmt.name] = fn_counts.get(stmt.name, 0) + 1
            fn_defs[stmt.name] = stmt
        else:
            rebound_names.update(collect_assigned_and_mutated_names([stmt]))

    unique_fns: dict[str, ast.FunctionDef] = {
        name: fdef
        for name, fdef in fn_defs.items()
        if fn_counts[name] == 1 and name not in rebound_names
    }
    fn_order = tuple(unique_fns.keys())
    adj: dict[str, set[str]] = {name: set() for name in fn_order}
    edges: list[CallEdge] = []

    def _scan_scope(caller_name: str, stmts: Sequence[ast.stmt], shadowed: set[str]) -> None:
        for call in _collect_direct_calls_in_stmts(stmts, skip_nested_defs=True):
            line = getattr(call, "lineno", 1)
            cname = _call_name(call.func)
            if (
                isinstance(call.func, ast.Name)
                and cname is not None
                and cname in unique_fns
                and cname not in shadowed
            ):
                adj.setdefault(caller_name, set()).add(cname)
                edges.append(CallEdge(caller=caller_name, callee=cname, line=line, resolved=True))
            elif cname is not None:
                # Exclude known Mindustry intrinsics/lookup/mutating methods from unresolved user-call edges
                if (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and (
                        call.func.value.id == "lookup"
                        or call.func.attr in _MUTATING_METHODS
                        or allowed_content_types_for_call_arg(cname, 0, len(call.args)) is not None
                    )
                ):
                    continue
                if allowed_content_types_for_call_arg(cname, 0, len(call.args)) is not None:
                    continue
                if cname in ("print", "format", "printchar", "select"):
                    continue
                edges.append(CallEdge(caller=caller_name, callee=cname, line=line, resolved=False))
            else:
                edges.append(CallEdge(caller=caller_name, callee="<dynamic>", line=line, resolved=False))

    mod_shadowed: set[str] = set()
    _scan_scope("<module>", tree.body, mod_shadowed)
    for fname, fdef in unique_fns.items():
        param_and_local = {a.arg for a in fdef.args.args} | collect_assigned_and_mutated_names(fdef.body)
        _scan_scope(fname, fdef.body, param_and_local)

    sccs, recursive = _tarjan_sccs(fn_order, adj)
    return CallGraph(
        functions=fn_order,
        edges=tuple(edges),
        sccs=sccs,
        recursive_functions=tuple(sorted(recursive)),
    )


# ---------------------------------------------------------------------------
# Static Cross-Module Resolver & Unified Project Call Graph
# ---------------------------------------------------------------------------

_STDLIB_EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {"site-packages", "dist-packages", "lib-dynload", "__pycache__"}
)


def _discover_stdlib_modules_from_filesystem() -> frozenset[str]:
    """Discover stdlib top-level modules without ``sys.stdlib_module_names``.

    Scans only ``sys.builtin_module_names``, ``sysconfig`` stdlib/platstdlib
    directories, their ``lib-dynload`` subdirectories, and ``DLLs`` (Windows)
    without importing or executing code and while excluding ``site-packages``,
    ``dist-packages``, ``purelib``, and ``platlib`` (including symlink aliases).
    """
    names: set[str] = set(sys.builtin_module_names)
    ext_suffixes: tuple[str, ...] = tuple(
        sorted(importlib.machinery.EXTENSION_SUFFIXES, key=len, reverse=True)
    )
    excluded_paths: set[str] = set()
    for key in ("purelib", "platlib"):
        lib_path = sysconfig.get_path(key)
        if lib_path:
            excluded_paths.add(os.path.normcase(os.path.realpath(lib_path)))

    stdlib_dirs: list[str] = []
    seen_stdlib: set[str] = set()
    for key in ("stdlib", "platstdlib"):
        path = sysconfig.get_path(key)
        if not path:
            continue
        norm = os.path.normcase(os.path.realpath(path))
        if norm not in seen_stdlib and norm not in excluded_paths:
            seen_stdlib.add(norm)
            stdlib_dirs.append(path)

    ext_dirs: list[str] = []
    seen_ext: set[str] = set()
    for std_dir in stdlib_dirs:
        dynload = os.path.join(std_dir, "lib-dynload")
        norm = os.path.normcase(os.path.realpath(dynload))
        if norm not in seen_ext:
            seen_ext.add(norm)
            ext_dirs.append(dynload)
    for base in (sys.prefix, getattr(sys, "base_prefix", sys.prefix)):
        if not base:
            continue
        dlls = os.path.join(base, "DLLs")
        norm = os.path.normcase(os.path.realpath(dlls))
        if norm not in seen_ext:
            seen_ext.add(norm)
            ext_dirs.append(dlls)

    for std_dir in stdlib_dirs:
        try:
            with os.scandir(std_dir) as entries:
                for entry in entries:
                    try:
                        ename = entry.name
                        if ename in _STDLIB_EXCLUDED_DIR_NAMES:
                            continue
                        if os.path.normcase(os.path.realpath(entry.path)) in excluded_paths:
                            continue
                        if entry.is_file():
                            if ename.endswith((".py", ".pyc")):
                                stem = ename.rsplit(".", 1)[0]
                                if stem.isidentifier():
                                    names.add(stem)
                        elif (
                            entry.is_dir()
                            and ename.isidentifier()
                            and (
                                os.path.isfile(os.path.join(entry.path, "__init__.py"))
                                or os.path.isfile(os.path.join(entry.path, "__init__.pyc"))
                            )
                        ):
                            names.add(ename)
                    except OSError:
                        continue
        except OSError:
            continue

    for ext_dir in ext_dirs:
        try:
            with os.scandir(ext_dir) as entries:
                for entry in entries:
                    try:
                        if not entry.is_file():
                            continue
                        ename = entry.name
                        for suf in ext_suffixes:
                            if ename.endswith(suf):
                                stem = ename[: -len(suf)]
                                if stem.isidentifier():
                                    names.add(stem)
                                break
                    except OSError:
                        continue
        except OSError:
            continue

    return frozenset(names)


def _discover_stdlib_modules() -> frozenset[str]:
    """Return top-level standard library module names for the active Python runtime."""
    native = getattr(sys, "stdlib_module_names", None)
    if native is not None:
        return frozenset(native)
    return _discover_stdlib_modules_from_filesystem()


_STDLIB_MODULES: frozenset[str] = _discover_stdlib_modules()


@dataclass(frozen=True)
class _ResolvedBinding:
    """Resolved static import binding inside a module or function scope."""

    kind: str  # "function", "constant", "module", "unresolved"
    local_name: str
    target_module: str
    target_symbol: Optional[str] = None
    import_loc: Optional[ContentReferenceLocation] = None
    import_expr: str = ""
    reason: str = ""


@dataclass(frozen=True)
class _ConditionalBinding:
    """Merged conditional binding with multiple static target candidates."""

    local_name: str
    bindings: tuple[_ResolvedBinding, ...]


_CONDITIONAL_UNBOUND = object()


@dataclass(frozen=True)
class _RawImportRecord:
    """AST-free representation of a static import statement."""

    stmt_key: tuple[int, int]
    is_from: bool
    module: Optional[str]
    level: int
    names: tuple[tuple[str, Optional[str]], ...]
    line: int
    col: int
    end_line: Optional[int]
    end_col: Optional[int]
    scope_fn: Optional[str]
    unconditional: bool
    is_type_checking: bool
    expr_text: str


@dataclass(frozen=True)
class _RawCallRecord:
    """AST-free representation of a static call expression."""

    parts: Optional[tuple[str, ...]]
    call_name: Optional[str]
    n_args: int
    is_lookup_attr: bool
    is_mutating_attr: bool
    is_dynamic_import: bool
    line: int


@dataclass(frozen=True)
class _ImportOp:
    import_idx: int


@dataclass(frozen=True)
class _AssignOp:
    names: tuple[str, ...]


@dataclass(frozen=True)
class _CallOp:
    call: _RawCallRecord


@dataclass(frozen=True)
class _IfOp:
    then_ops: tuple[Any, ...]
    else_ops: tuple[Any, ...]


@dataclass(frozen=True)
class _BranchOp:
    sub_ops: tuple[tuple[Any, ...], ...]


@dataclass(frozen=True)
class _LocalModuleStaticData:
    """AST-free purely local static summary of a single Python file."""

    rel_path: str
    module_id: str
    is_package: bool
    pkg_parts: tuple[str, ...]
    fn_names: tuple[str, ...]
    const_candidates: tuple[str, ...]
    rebound_names: tuple[str, ...]
    static_all: Optional[tuple[str, ...]]
    type_checking_names: tuple[str, ...]
    raw_imports: tuple[_RawImportRecord, ...]
    top_ops: tuple[Any, ...]
    fn_ops: tuple[tuple[str, tuple[Any, ...]], ...]
    fn_assigned: tuple[tuple[str, tuple[str, ...]], ...]
    fn_globals: tuple[tuple[str, tuple[str, ...]], ...]
    fn_local_import_names: tuple[tuple[str, tuple[str, ...]], ...]
    fn_params: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class _ModuleStaticInfo:
    """Static module inventory built strictly from AST and project paths."""

    module_id: str
    rel_path: str
    tree: Optional[ast.Module]
    is_package: bool
    pkg_parts: tuple[str, ...]
    unique_fns: dict[str, ast.FunctionDef]
    const_candidates: set[str]
    rebound_names: set[str]
    name_bindings: dict[str, _ResolvedBinding]
    prefix_bindings: dict[tuple[str, ...], _ResolvedBinding]
    import_edges: list[CallEdge]
    local_import_scopes: dict[str, tuple[dict[str, _ResolvedBinding], dict[tuple[str, ...], _ResolvedBinding]]]
    fn_names: frozenset[str] = frozenset()
    static_all: Optional[tuple[str, ...]] = None
    type_checking_names: frozenset[str] = frozenset()
    stmt_imports: dict[tuple[int, int], list[_ResolvedBinding]] = field(default_factory=dict)
    stmt_prefix_imports: dict[tuple[int, int], dict[tuple[str, ...], _ResolvedBinding]] = field(default_factory=dict)
    stmt_unbound_names: dict[tuple[int, int], set[str]] = field(default_factory=dict)
    fn_assigned_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_globals_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_local_import_names_map: dict[str, frozenset[str]] = field(default_factory=dict)
    fn_params_map: dict[str, frozenset[str]] = field(default_factory=dict)
    static_data: Optional[_LocalModuleStaticData] = None


@dataclass
class _ProjectModuleResolution:
    """Resolved module table, import bindings, and cross-module call graph."""

    modules_by_id: dict[str, _ModuleStaticInfo]
    mod_by_rel_path: dict[str, str]
    ambiguous_modules: set[str]
    call_graph: CallGraph
    fn_key_to_loc: dict[str, tuple[str, str]]  # canonical_fn_id -> (module_id, fn_name)
    resolved_import_deps: dict[str, set[str]]  # caller_mod_id -> set of imported/called project mod_ids
    missing_import_specs: dict[str, tuple[tuple[str, str], ...]]  # caller_mod_id -> sorted (target, reason)
    incoming_callers: dict[str, set[str]]  # callee_mod_id -> set of caller_mod_ids
    call_edges_by_caller: dict[str, tuple[str, ...]] = field(default_factory=dict)
    modules_with_sinks: frozenset[str] = frozenset()


def _attach_module_tree(info: _ModuleStaticInfo, tree: ast.Module) -> None:
    """Attach an AST module to *info* and index its unique top-level functions."""
    info.tree = tree
    if info.fn_names:
        fns: dict[str, ast.FunctionDef] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name in info.fn_names:
                fns[stmt.name] = stmt
        info.unique_fns = fns


def _rel_path_to_module_id(rel_path: str) -> tuple[str, bool, tuple[str, ...]]:
    clean = rel_path.replace("\\", "/")
    if ".." in clean:
        clean = posixpath.normpath(clean)
    parts = [p for p in clean.split("/") if p and p != "."]
    if not parts:
        return ("<module>", False, ())
    if parts[-1] == "__init__.py" and len(parts) > 1:
        mod_parts = tuple(parts[:-1])
        return (".".join(mod_parts), True, mod_parts)
    parts[-1] = parts[-1].removesuffix(".py")
    if not parts[-1]:
        return ("<module>", False, ())
    if parts[-1] == "__init__" and len(parts) > 1:
        mod_parts = tuple(parts[:-1])
        return (".".join(mod_parts), True, mod_parts)
    return (".".join(parts), False, tuple(parts[:-1]))


def _classify_import_target(
    caller_info: _ModuleStaticInfo,
    mod_name: Optional[str],
    level: int,
    modules_by_id: Mapping[str, _ModuleStaticInfo],
    ambiguous_modules: set[str],
    namespace_pkgs: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    """Return ``(resolved_mod_name, status)`` without executing code or accessing sys.path outside project."""
    if level > 0:
        up = level - 1
        if up >= len(caller_info.pkg_parts):
            raw = ("." * level) + (mod_name or "")
            return (raw, "out_of_project")
        base = caller_info.pkg_parts[: len(caller_info.pkg_parts) - up]
        tail = tuple(mod_name.split(".")) if mod_name else ()
        full = ".".join((*base, *tail))
        if not full:
            return ("." * level, "out_of_project")
        if full in ambiguous_modules:
            return (full, "ambiguous_module")
        if full in modules_by_id:
            return (full, "resolved")
        if full in namespace_pkgs:
            return (full, "namespace_package")
        return (full, "missing_module")

    target = mod_name or ""
    if target in ("mlog", "src.mlog") or target.startswith(("mlog.", "src.mlog.")):
        return (target, "framework_mlog")
    if target in ambiguous_modules:
        return (target, "ambiguous_module")
    if target in modules_by_id:
        return (target, "resolved")
    if target in namespace_pkgs:
        return (target, "namespace_package")
    top = target.split(".")[0] if target else ""
    if top in _STDLIB_MODULES:
        return (target, "external_module")
    return (target, "missing_or_external_module")


def _format_import_stmt(stmt: Union[ast.Import, ast.ImportFrom]) -> str:
    names = ", ".join(f"{a.name} as {a.asname}" if a.asname else a.name for a in stmt.names)
    if isinstance(stmt, ast.Import):
        return f"import {names}"
    return f"from {'.' * stmt.level}{stmt.module or ''} import {names}"


def _classify_if_test(
    test: ast.expr,
    type_checking_names: frozenset[str],
) -> Optional[bool]:
    if isinstance(test, ast.Constant) and isinstance(test.value, bool):
        return test.value
    if isinstance(test, ast.Name) and test.id in type_checking_names:
        return False
    if (
        isinstance(test, ast.Attribute)
        and isinstance(test.value, ast.Name)
        and test.value.id in ("typing", "typing_extensions")
        and test.attr == "TYPE_CHECKING"
    ):
        return False
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = _classify_if_test(test.operand, type_checking_names)
        return (not inner) if inner is not None else None
    return None


def _extract_static_all_list(val: ast.expr) -> Optional[tuple[str, ...]]:
    if not isinstance(val, (ast.List, ast.Tuple)):
        return None
    items: list[str] = []
    for elt in val.elts:
        if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
            return None
        items.append(elt.value)
    return tuple(dict.fromkeys(items))


def _collect_target_names_fast(target: ast.AST, out: set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _collect_target_names_fast(elt, out)
    elif isinstance(target, ast.Starred):
        _collect_target_names_fast(target.value, out)
    elif isinstance(target, ast.Subscript):
        root = _subscript_root_name(target.value)
        if root is not None:
            out.add(root)


def _extract_local_module_static(
    rel_path: str,
    mod_rel: str,
    tree: ast.Module,
) -> _LocalModuleStaticData:
    """Single-pass AST extraction of local symbols, static ``__all__``, imports, and calls."""
    mod_id, is_pkg, pkg_parts = _rel_path_to_module_id(mod_rel)

    fn_counts: dict[str, int] = {}
    assign_counts: dict[str, int] = {}
    all_assign_expr: Optional[ast.expr] = None
    non_simple_writes: set[str] = set()
    global_writes: set[str] = set()
    import_name_counts: dict[str, int] = {}
    tc_candidates: set[str] = set()

    def _collect_writes_and_globals(node: ast.AST, *, globals_out: Optional[set[str]], writes_out: Optional[set[str]]) -> None:
        stack: list[ast.AST] = [node]
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.Name, ast.Constant, ast.Load, ast.Store, ast.Del)):
                continue
            if isinstance(cur, ast.Global) and globals_out is not None:
                globals_out.update(cur.names)
            elif writes_out is not None:
                if isinstance(cur, ast.Assign):
                    for t in cur.targets:
                        _collect_target_names_fast(t, writes_out)
                elif isinstance(cur, (ast.AnnAssign, ast.AugAssign)):
                    _collect_target_names_fast(cur.target, writes_out)
                elif isinstance(cur, ast.Delete):
                    for t in cur.targets:
                        _collect_target_names_fast(t, writes_out)
                elif isinstance(cur, (ast.For, ast.AsyncFor)):
                    _collect_target_names_fast(cur.target, writes_out)
                elif isinstance(cur, (ast.With, ast.AsyncWith)):
                    for item in cur.items:
                        if item.optional_vars is not None:
                            _collect_target_names_fast(item.optional_vars, writes_out)
                elif isinstance(cur, ast.NamedExpr):
                    writes_out.add(cur.target.id)
                elif isinstance(cur, ast.ExceptHandler) and cur.name:  # noqa: SIM114 - keep separate so mypy narrows ExceptHandler.name to str
                    writes_out.add(cur.name)
                elif isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    writes_out.add(cur.name)
                elif isinstance(cur, ast.Import):
                    for alias in cur.names:
                        writes_out.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(cur, ast.ImportFrom):
                    if cur.module not in ("mlog", "mlog.content", "src.mlog", "src.mlog.content"):
                        for alias in cur.names:
                            if alias.name != "*":
                                writes_out.add(alias.asname or alias.name)
                elif _AST_MATCH_BINDING_TYPES and isinstance(cur, _AST_MATCH_BINDING_TYPES):
                    _collect_match_pattern_names(cur, writes_out)
                elif isinstance(cur, ast.Nonlocal):
                    writes_out.update(cur.names)
                elif (
                    isinstance(cur, ast.Call)
                    and isinstance(cur.func, ast.Attribute)
                    and isinstance(cur.func.value, ast.Name)
                    and cur.func.attr in _MUTATING_METHODS
                ):
                    writes_out.add(cur.func.value.id)
            stack.extend(ast.iter_child_nodes(cur))

    top_fn_defs: list[ast.FunctionDef] = []
    def _scan_top_stmts(stmts: Sequence[ast.stmt], *, top_level: bool) -> None:
        nonlocal all_assign_expr
        for stmt in stmts:
            if top_level and isinstance(stmt, ast.FunctionDef):
                fn_counts[stmt.name] = fn_counts.get(stmt.name, 0) + 1
                top_fn_defs.append(stmt)
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    lname = alias.asname or alias.name.split(".")[0]
                    import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.level == 0 and stmt.module in ("typing", "typing_extensions"):
                    for alias in stmt.names:
                        lname = alias.asname or alias.name
                        import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
                        if alias.name == "TYPE_CHECKING":
                            tc_candidates.add(lname)
                elif stmt.module not in ("mlog", "mlog.content", "src.mlog", "src.mlog.content", "content"):
                    for alias in stmt.names:
                        if alias.name != "*":
                            lname = alias.asname or alias.name
                            import_name_counts[lname] = import_name_counts.get(lname, 0) + 1
            elif top_level and isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                if tname == "__all__":
                    all_assign_expr = stmt.value
                _collect_writes_and_globals(stmt.value, globals_out=None, writes_out=non_simple_writes)
            elif top_level and isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                tname = stmt.target.id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                if tname == "__all__":
                    all_assign_expr = stmt.value
                _collect_writes_and_globals(stmt.value, globals_out=None, writes_out=non_simple_writes)
            elif isinstance(stmt, ast.If):
                static_cond = _classify_if_test(stmt.test, frozenset(tc_candidates))
                if static_cond is True:
                    _scan_top_stmts(stmt.body, top_level=False)
                elif static_cond is False:
                    _scan_top_stmts(stmt.orelse, top_level=False)
                else:
                    _collect_writes_and_globals(stmt, globals_out=None, writes_out=non_simple_writes)
            else:
                _collect_writes_and_globals(stmt, globals_out=None, writes_out=non_simple_writes)

    _scan_top_stmts(tree.body, top_level=True)

    raw_imports: list[_RawImportRecord] = []

    def _collect_expr_calls(
        expr: Optional[ast.AST],
        ops_out: list[Any],
        assigned_out: Optional[set[str]] = None,
    ) -> None:
        if expr is None or isinstance(expr, (ast.Name, ast.Constant)):
            return
        # Pre-order DFS collecting ast.Call nodes while skipping nested defs
        stack: list[ast.AST] = [expr]
        calls: list[ast.Call] = []
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.Name, ast.Constant, ast.Load, ast.Store, ast.Del, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(cur, ast.Call):
                calls.append(cur)
            elif assigned_out is not None and isinstance(cur, ast.NamedExpr):
                assigned_out.add(cur.target.id)
            children = list(ast.iter_child_nodes(cur))
            if children:
                stack.extend(reversed(children))
        for call in calls:
            parts_list = _extract_attr_chain(call.func)
            cname = _call_name(call.func)
            is_lookup = (
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "lookup"
            )
            is_mut = (
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.attr in _MUTATING_METHODS
            )
            if is_mut and assigned_out is not None and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                assigned_out.add(call.func.value.id)
            is_dyn_imp = cname in ("__import__", "importlib.import_module", "import_module")
            ops_out.append(
                _CallOp(
                    _RawCallRecord(
                        parts=tuple(parts_list) if parts_list is not None else None,
                        call_name=cname,
                        n_args=len(call.args),
                        is_lookup_attr=is_lookup,
                        is_mutating_attr=is_mut,
                        is_dynamic_import=is_dyn_imp,
                        line=getattr(call, "lineno", 1),
                    )
                )
            )

    def _scan_stmt_list(
        stmts: Sequence[ast.stmt],
        *,
        scope_fn: Optional[str],
        unconditional: bool,
        fn_assigned_out: Optional[set[str]],
        fn_globals_out: Optional[set[str]],
        fn_import_names_out: Optional[set[str]],
    ) -> tuple[Any, ...]:
        ops: list[Any] = []
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef):
                if scope_fn is not None:
                    if fn_assigned_out is not None:
                        fn_assigned_out.add(stmt.name)
                    ops.append(_AssignOp((stmt.name,)))
                continue
            if isinstance(stmt, (ast.AsyncFunctionDef, ast.ClassDef)):
                if fn_assigned_out is not None:
                    fn_assigned_out.add(stmt.name)
                ops.append(_AssignOp((stmt.name,)))
                continue
            if isinstance(stmt, ast.Global):
                if fn_globals_out is not None:
                    fn_globals_out.update(stmt.names)
                continue
            if isinstance(stmt, ast.Import):
                names_t = tuple((a.name, a.asname) for a in stmt.names)
                if fn_import_names_out is not None:
                    for a in stmt.names:
                        if a.name != "*":
                            fn_import_names_out.add(a.asname or a.name.split(".")[0])
                idx = len(raw_imports)
                raw_imports.append(
                    _RawImportRecord(
                        stmt_key=(getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0)),
                        is_from=False,
                        module=None,
                        level=0,
                        names=names_t,
                        line=getattr(stmt, "lineno", 1),
                        col=getattr(stmt, "col_offset", 0),
                        end_line=getattr(stmt, "end_lineno", None),
                        end_col=getattr(stmt, "end_col_offset", None),
                        scope_fn=scope_fn,
                        unconditional=unconditional,
                        is_type_checking=False,
                        expr_text=_format_import_stmt(stmt),
                    )
                )
                ops.append(_ImportOp(idx))
                continue
            if isinstance(stmt, ast.ImportFrom):
                names_t = tuple((a.name, a.asname) for a in stmt.names)
                if fn_import_names_out is not None:
                    for a in stmt.names:
                        if a.name != "*":
                            fn_import_names_out.add(a.asname or a.name)
                idx = len(raw_imports)
                raw_imports.append(
                    _RawImportRecord(
                        stmt_key=(getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0)),
                        is_from=True,
                        module=stmt.module,
                        level=stmt.level,
                        names=names_t,
                        line=getattr(stmt, "lineno", 1),
                        col=getattr(stmt, "col_offset", 0),
                        end_line=getattr(stmt, "end_lineno", None),
                        end_col=getattr(stmt, "end_col_offset", None),
                        scope_fn=scope_fn,
                        unconditional=unconditional,
                        is_type_checking=False,
                        expr_text=_format_import_stmt(stmt),
                    )
                )
                ops.append(_ImportOp(idx))
                continue
            if isinstance(stmt, ast.If):
                _collect_expr_calls(stmt.test, ops, fn_assigned_out)
                static_cond = _classify_if_test(stmt.test, type_checking_names)
                if static_cond is True:
                    ops.extend(
                        _scan_stmt_list(
                            stmt.body,
                            scope_fn=scope_fn,
                            unconditional=unconditional,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                elif static_cond is False:
                    # Record dead-branch imports inside `if TYPE_CHECKING:` for CallGraph visibility only
                    for dead_s in stmt.body:
                        if isinstance(dead_s, ast.Import):
                            raw_imports.append(
                                _RawImportRecord(
                                    stmt_key=(getattr(dead_s, "lineno", 0), getattr(dead_s, "col_offset", 0)),
                                    is_from=False,
                                    module=None,
                                    level=0,
                                    names=tuple((a.name, a.asname) for a in dead_s.names),
                                    line=getattr(dead_s, "lineno", 1),
                                    col=getattr(dead_s, "col_offset", 0),
                                    end_line=getattr(dead_s, "end_lineno", None),
                                    end_col=getattr(dead_s, "end_col_offset", None),
                                    scope_fn=scope_fn,
                                    unconditional=False,
                                    is_type_checking=True,
                                    expr_text=_format_import_stmt(dead_s),
                                )
                            )
                        elif isinstance(dead_s, ast.ImportFrom):
                            raw_imports.append(
                                _RawImportRecord(
                                    stmt_key=(getattr(dead_s, "lineno", 0), getattr(dead_s, "col_offset", 0)),
                                    is_from=True,
                                    module=dead_s.module,
                                    level=dead_s.level,
                                    names=tuple((a.name, a.asname) for a in dead_s.names),
                                    line=getattr(dead_s, "lineno", 1),
                                    col=getattr(dead_s, "col_offset", 0),
                                    end_line=getattr(dead_s, "end_lineno", None),
                                    end_col=getattr(dead_s, "end_col_offset", None),
                                    scope_fn=scope_fn,
                                    unconditional=False,
                                    is_type_checking=True,
                                    expr_text=_format_import_stmt(dead_s),
                                )
                            )
                    ops.extend(
                        _scan_stmt_list(
                            stmt.orelse,
                            scope_fn=scope_fn,
                            unconditional=unconditional,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                else:
                    then_ops = _scan_stmt_list(
                        stmt.body,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                    else_ops = _scan_stmt_list(
                        stmt.orelse,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                    ops.append(_IfOp(then_ops, else_ops))
                continue
            if isinstance(stmt, ast.Assign):
                _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn: set[str] = set()
                for t in stmt.targets:
                    _collect_target_names_fast(t, wn)
                _collect_writes_and_globals(stmt.value, globals_out=fn_globals_out, writes_out=wn if fn_assigned_out is not None else None)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.AugAssign):
                _collect_expr_calls(stmt.value, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, ast.Delete):
                wn = set()
                for t in stmt.targets:
                    _collect_target_names_fast(t, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                _collect_expr_calls(stmt.iter, ops, fn_assigned_out)
                wn = set()
                _collect_target_names_fast(stmt.target, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                o_ops = _scan_stmt_list(
                    stmt.orelse,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops, o_ops) if o_ops else (b_ops,)))
                continue
            if isinstance(stmt, ast.While):
                _collect_expr_calls(stmt.test, ops, fn_assigned_out)
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                o_ops = _scan_stmt_list(
                    stmt.orelse,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops, o_ops) if o_ops else (b_ops,)))
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                wn = set()
                for item in stmt.items:
                    _collect_expr_calls(item.context_expr, ops, fn_assigned_out)
                    if item.optional_vars is not None:
                        _collect_target_names_fast(item.optional_vars, wn)
                if fn_assigned_out is not None:
                    fn_assigned_out.update(wn)
                if wn:
                    ops.append(_AssignOp(tuple(sorted(wn))))
                b_ops = _scan_stmt_list(
                    stmt.body,
                    scope_fn=scope_fn,
                    unconditional=False,
                    fn_assigned_out=fn_assigned_out,
                    fn_globals_out=fn_globals_out,
                    fn_import_names_out=fn_import_names_out,
                )
                ops.append(_BranchOp((b_ops,)))
                continue
            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_s: Any = stmt
                _collect_expr_calls(match_stmt_s.subject, ops, fn_assigned_out)
                match_suites: list[tuple[Any, ...]] = []
                for case in match_stmt_s.cases:
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    if pat_names:
                        if fn_assigned_out is not None:
                            fn_assigned_out.update(pat_names)
                        ops.append(_AssignOp(tuple(sorted(pat_names))))
                    if case.guard is not None:
                        _collect_expr_calls(case.guard, ops, fn_assigned_out)
                    match_suites.append(
                        _scan_stmt_list(
                            case.body,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                ops.append(_BranchOp(tuple(match_suites)))
                continue
            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt: Any = stmt
                sub_suites: list[tuple[Any, ...]] = [
                    _scan_stmt_list(
                        try_stmt.body,
                        scope_fn=scope_fn,
                        unconditional=False,
                        fn_assigned_out=fn_assigned_out,
                        fn_globals_out=fn_globals_out,
                        fn_import_names_out=fn_import_names_out,
                    )
                ]
                for h in try_stmt.handlers:
                    if h.name:
                        if fn_assigned_out is not None:
                            fn_assigned_out.add(h.name)
                        ops.append(_AssignOp((h.name,)))
                    sub_suites.append(
                        _scan_stmt_list(
                            h.body,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                if try_stmt.orelse:
                    sub_suites.append(
                        _scan_stmt_list(
                            try_stmt.orelse,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                if try_stmt.finalbody:
                    sub_suites.append(
                        _scan_stmt_list(
                            try_stmt.finalbody,
                            scope_fn=scope_fn,
                            unconditional=False,
                            fn_assigned_out=fn_assigned_out,
                            fn_globals_out=fn_globals_out,
                            fn_import_names_out=fn_import_names_out,
                        )
                    )
                ops.append(_BranchOp(tuple(sub_suites)))
                continue

            # Leaf statements (Expr, Return, Raise, Assert, etc.)
            _collect_expr_calls(stmt, ops, fn_assigned_out)
            if fn_assigned_out is not None or fn_globals_out is not None:
                _collect_writes_and_globals(stmt, globals_out=fn_globals_out, writes_out=fn_assigned_out)

        return tuple(ops)

    type_checking_names: frozenset[str] = frozenset(
        n for n in tc_candidates if n not in assign_counts and n not in non_simple_writes and n not in fn_counts
    )

    fn_ops_list: list[tuple[str, tuple[Any, ...]]] = []
    fn_assigned_list: list[tuple[str, tuple[str, ...]]] = []
    fn_globals_list: list[tuple[str, tuple[str, ...]]] = []
    fn_imp_list: list[tuple[str, tuple[str, ...]]] = []
    fn_params_list: list[tuple[str, tuple[str, ...]]] = []

    for stmt in top_fn_defs:
        if fn_counts.get(stmt.name, 0) != 1:
            _collect_writes_and_globals(stmt, globals_out=global_writes, writes_out=None)
            continue
        f_assigned: set[str] = set()
        f_globals: set[str] = set()
        f_imps: set[str] = set()
        f_ops = _scan_stmt_list(
            stmt.body,
            scope_fn=stmt.name,
            unconditional=True,
            fn_assigned_out=f_assigned,
            fn_globals_out=f_globals,
            fn_import_names_out=f_imps,
        )
        global_writes.update(f_globals)
        f_pnames: list[str] = [a.arg for a in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs)]
        if stmt.args.vararg is not None:
            f_pnames.append(stmt.args.vararg.arg)
        if stmt.args.kwarg is not None:
            f_pnames.append(stmt.args.kwarg.arg)
        fn_ops_list.append((stmt.name, f_ops))
        fn_assigned_list.append((stmt.name, tuple(sorted(f_assigned))))
        fn_globals_list.append((stmt.name, tuple(sorted(f_globals))))
        fn_imp_list.append((stmt.name, tuple(sorted(f_imps))))
        fn_params_list.append((stmt.name, tuple(sorted(f_pnames))))

    rebound_names: set[str] = set(non_simple_writes) | global_writes
    for name, cnt in assign_counts.items():
        if cnt > 1 or name in fn_counts or name in import_name_counts:
            rebound_names.add(name)
    for name, cnt in import_name_counts.items():
        if cnt > 1 or name in fn_counts or name in assign_counts:
            rebound_names.add(name)
    for name, cnt in fn_counts.items():
        if cnt > 1:
            rebound_names.add(name)

    unique_fn_names = {
        name for name, cnt in fn_counts.items() if cnt == 1 and name not in rebound_names
    }
    const_candidates = {
        name
        for name, cnt in assign_counts.items()
        if cnt == 1 and name != "__all__" and name not in rebound_names and name not in unique_fn_names
    }
    static_all: Optional[tuple[str, ...]] = None
    if (
        all_assign_expr is not None
        and assign_counts.get("__all__", 0) == 1
        and "__all__" not in non_simple_writes
        and "__all__" not in global_writes
        and "__all__" not in fn_counts
        and "__all__" not in import_name_counts
    ):
        static_all = _extract_static_all_list(all_assign_expr)

    # Keep raw_imports indices stable for _ImportOp references; Pass 1 skips non-unique scope_fns
    fn_ops_list = [x for x in fn_ops_list if x[0] in unique_fn_names]
    fn_assigned_list = [x for x in fn_assigned_list if x[0] in unique_fn_names]
    fn_globals_list = [x for x in fn_globals_list if x[0] in unique_fn_names]
    fn_imp_list = [x for x in fn_imp_list if x[0] in unique_fn_names]
    fn_params_list = [x for x in fn_params_list if x[0] in unique_fn_names]

    top_ops = _scan_stmt_list(
        tree.body,
        scope_fn=None,
        unconditional=True,
        fn_assigned_out=None,
        fn_globals_out=None,
        fn_import_names_out=None,
    )

    return _LocalModuleStaticData(
        rel_path=rel_path,
        module_id=mod_id,
        is_package=is_pkg,
        pkg_parts=pkg_parts,
        fn_names=tuple(sorted(unique_fn_names)),
        const_candidates=tuple(sorted(const_candidates)),
        rebound_names=tuple(sorted(rebound_names)),
        static_all=static_all,
        type_checking_names=tuple(sorted(type_checking_names)),
        raw_imports=tuple(raw_imports),
        top_ops=top_ops,
        fn_ops=tuple(fn_ops_list),
        fn_assigned=tuple(fn_assigned_list),
        fn_globals=tuple(fn_globals_list),
        fn_local_import_names=tuple(fn_imp_list),
        fn_params=tuple(fn_params_list),
    )


def _extract_module_static_info(
    rel_path: str,
    mod_id: str,
    is_pkg: bool,
    pkg_parts: tuple[str, ...],
    tree: ast.Module,
) -> _ModuleStaticInfo:
    sdata = _extract_local_module_static(rel_path, rel_path, tree)
    info = _ModuleStaticInfo(
        module_id=mod_id,
        rel_path=rel_path,
        tree=tree,
        is_package=is_pkg,
        pkg_parts=pkg_parts,
        unique_fns={},
        const_candidates=set(sdata.const_candidates),
        rebound_names=set(sdata.rebound_names),
        name_bindings={},
        prefix_bindings={},
        import_edges=[],
        local_import_scopes={},
        fn_names=frozenset(sdata.fn_names),
        static_all=sdata.static_all,
        type_checking_names=frozenset(sdata.type_checking_names),
        fn_assigned_map={fn: frozenset(ns) for fn, ns in sdata.fn_assigned},
        fn_globals_map={fn: frozenset(ns) for fn, ns in sdata.fn_globals},
        fn_local_import_names_map={fn: frozenset(ns) for fn, ns in sdata.fn_local_import_names},
        fn_params_map={fn: frozenset(ns) for fn, ns in sdata.fn_params},
        static_data=sdata,
    )
    _attach_module_tree(info, tree)
    return info


def resolve_project_modules(
    files_by_rel: Mapping[str, Union[ast.Module, _LocalModuleStaticData]],
    *,
    module_path_aliases: Optional[Mapping[str, str]] = None,
) -> _ProjectModuleResolution:
    """Resolve intra-project static imports and build the unified cross-module CallGraph."""
    raw_entries: list[tuple[str, str, bool, tuple[str, ...], Optional[ast.Module], _LocalModuleStaticData]] = []
    mod_id_counts: dict[str, int] = {}
    for rel_path in sorted(files_by_rel.keys()):
        mod_rel = module_path_aliases.get(rel_path, rel_path) if module_path_aliases else rel_path
        item = files_by_rel[rel_path]
        if isinstance(item, _LocalModuleStaticData):
            sdata = item
            tree: Optional[ast.Module] = None
            mod_id, is_pkg, pkg_parts = sdata.module_id, sdata.is_package, sdata.pkg_parts
        else:
            tree = item
            sdata = _extract_local_module_static(rel_path, mod_rel, tree)
            mod_id, is_pkg, pkg_parts = sdata.module_id, sdata.is_package, sdata.pkg_parts
        mod_id_counts[mod_id] = mod_id_counts.get(mod_id, 0) + 1
        raw_entries.append((rel_path, mod_id, is_pkg, pkg_parts, tree, sdata))

    ambiguous_modules: set[str] = {mid for mid, cnt in mod_id_counts.items() if cnt > 1}
    modules_by_id: dict[str, _ModuleStaticInfo] = {}
    mod_by_rel_path: dict[str, str] = {}
    namespace_pkgs_set: set[str] = set()

    for rel_path, mod_id, is_pkg, pkg_parts, tree, sdata in raw_entries:
        if mod_id in ambiguous_modules:
            # Disambiguate colliding paths safely using synthetic file-scoped ID so analysis stays valid
            unique_mid = f"<collision:{rel_path}>"
        else:
            unique_mid = mod_id
            for i in range(1, len(pkg_parts) + 1):
                prefix_pkg = ".".join(pkg_parts[:i])
                namespace_pkgs_set.add(prefix_pkg)
        info = _ModuleStaticInfo(
            module_id=unique_mid,
            rel_path=rel_path,
            tree=tree,
            is_package=is_pkg,
            pkg_parts=pkg_parts,
            unique_fns={},
            const_candidates=set(sdata.const_candidates),
            rebound_names=set(sdata.rebound_names),
            name_bindings={},
            prefix_bindings={},
            import_edges=[],
            local_import_scopes={},
            fn_names=frozenset(sdata.fn_names),
            static_all=sdata.static_all,
            type_checking_names=frozenset(sdata.type_checking_names),
            fn_assigned_map={fn: frozenset(ns) for fn, ns in sdata.fn_assigned},
            fn_globals_map={fn: frozenset(ns) for fn, ns in sdata.fn_globals},
            fn_local_import_names_map={fn: frozenset(ns) for fn, ns in sdata.fn_local_import_names},
            fn_params_map={fn: frozenset(ns) for fn, ns in sdata.fn_params},
            static_data=sdata,
        )
        if tree is not None:
            _attach_module_tree(info, tree)
        modules_by_id[unique_mid] = info
        mod_by_rel_path[rel_path] = unique_mid

    namespace_pkgs: frozenset[str] = frozenset(
        p for p in namespace_pkgs_set if p not in modules_by_id and p not in ambiguous_modules
    )

    # Pass 1: Process Import & ImportFrom module/package bindings & queue symbol resolution
    # Queue tuples: (import_idx, rec, target_mod, sym_name, local_name, is_wildcard_all)
    pending_from_by_mod: dict[
        str,
        list[tuple[int, _RawImportRecord, str, str, str, bool]],
    ] = {mid: [] for mid in modules_by_id}
    raw_reexport_index: dict[str, dict[str, tuple[str, _RawImportRecord, str]]] = {
        mid: {} for mid in modules_by_id
    }
    wildcard_reexport_sources: dict[str, list[tuple[str, _RawImportRecord]]] = {
        mid: [] for mid in modules_by_id
    }
    wildcard_conflicts: dict[str, set[str]] = {mid: set() for mid in modules_by_id}

    for mid, info in modules_by_id.items():
        mod_sdata = info.static_data
        assert mod_sdata is not None
        local_wild_seen: dict[str, str] = {}

        for imp_idx, rec in enumerate(mod_sdata.raw_imports):
            if rec.scope_fn is not None and rec.scope_fn not in info.fn_names:
                continue
            caller_label = f"{mid}:{rec.scope_fn}" if rec.scope_fn else mid
            loc = ContentReferenceLocation(
                filename=info.rel_path,
                line=rec.line,
                column=rec.col,
                opcode="import",
                end_line=rec.end_line,
                end_column=rec.end_col,
            )
            if rec.is_type_checking:
                for aname, _asname in rec.names:
                    tgt = f"{'.' * rec.level}{rec.module or ''}.{aname}" if rec.is_from else aname
                    info.import_edges.append(
                        CallEdge(
                            caller=caller_label,
                            callee=tgt,
                            line=rec.line,
                            resolved=False,
                            caller_module=mid,
                            callee_module=None,
                            kind="import",
                            reason="type_checking_import",
                        )
                    )
                continue

            stmt_bindings = info.stmt_imports.setdefault(rec.stmt_key, [])
            stmt_prefixes = info.stmt_prefix_imports.setdefault(rec.stmt_key, {})
            stmt_unbounds = info.stmt_unbound_names.setdefault(rec.stmt_key, set())
            is_top_uncond = rec.scope_fn is None and rec.unconditional

            if rec.scope_fn is not None and rec.unconditional:
                l_names, l_prefixes = info.local_import_scopes.setdefault(rec.scope_fn, ({}, {}))
            else:
                l_names, l_prefixes = None, None

            if not rec.is_from:
                for aname, asname in rec.names:
                    tmod, status = _classify_import_target(
                        info, aname, 0, modules_by_id, ambiguous_modules, namespace_pkgs
                    )
                    if status == "framework_mlog":
                        continue
                    if status == "resolved":
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_label,
                                callee=tmod,
                                line=rec.line,
                                resolved=True,
                                caller_module=mid,
                                callee_module=tmod,
                                kind="import",
                            )
                        )
                        if asname is not None or "." not in tmod:
                            lname = asname or tmod
                            b = _ResolvedBinding(
                                kind="module",
                                local_name=lname,
                                target_module=tmod,
                                import_loc=loc,
                                import_expr=rec.expr_text,
                            )
                            stmt_bindings.append(b)
                            if is_top_uncond:
                                info.name_bindings[lname] = b
                            elif l_names is not None:
                                l_names[lname] = b
                        else:
                            parts = tuple(tmod.split("."))
                            # Register full dotted prefix and intermediate packages if present
                            for end_i in range(2, len(parts) + 1):
                                sub_p = parts[:end_i]
                                sub_mod = ".".join(sub_p)
                                if sub_mod in ambiguous_modules:
                                    info.import_edges.append(
                                        CallEdge(
                                            caller=caller_label,
                                            callee=sub_mod,
                                            line=rec.line,
                                            resolved=False,
                                            caller_module=mid,
                                            callee_module=None,
                                            kind="import",
                                            reason="ambiguous_module",
                                        )
                                    )
                                    continue
                                if sub_mod in modules_by_id:
                                    pb = _ResolvedBinding(
                                        kind="module",
                                        local_name=parts[0],
                                        target_module=sub_mod,
                                        import_loc=loc,
                                        import_expr=rec.expr_text,
                                    )
                                    stmt_prefixes[sub_p] = pb
                                    if is_top_uncond:
                                        info.prefix_bindings[sub_p] = pb
                                    elif l_prefixes is not None:
                                        l_prefixes[sub_p] = pb
                                    if sub_mod != tmod:
                                        info.import_edges.append(
                                            CallEdge(
                                                caller=caller_label,
                                                callee=sub_mod,
                                                line=rec.line,
                                                resolved=True,
                                                caller_module=mid,
                                                callee_module=sub_mod,
                                                kind="import",
                                            )
                                        )
                            if parts[0] in modules_by_id:
                                rb_root = _ResolvedBinding(
                                    kind="module",
                                    local_name=parts[0],
                                    target_module=parts[0],
                                    import_loc=loc,
                                    import_expr=rec.expr_text,
                                )
                                stmt_bindings.append(rb_root)
                                if is_top_uncond and parts[0] not in info.name_bindings:
                                    info.name_bindings[parts[0]] = rb_root
                                elif l_names is not None and parts[0] not in l_names:
                                    l_names[parts[0]] = rb_root
                    else:
                        lname = asname or aname.split(".")[0]
                        stmt_unbounds.add(lname)
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_label,
                                callee=tmod,
                                line=rec.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="import",
                                reason=status,
                            )
                        )
            else:
                tmod, status = _classify_import_target(
                    info, rec.module, rec.level, modules_by_id, ambiguous_modules, namespace_pkgs
                )
                if status == "framework_mlog" or (
                    status != "resolved" and rec.level == 0 and rec.module == "content"
                ):
                    continue
                if status == "namespace_package" or (
                    status != "resolved"
                    and rec.level > 0
                    and not rec.module
                    and (rec.level - 1) < len(info.pkg_parts)
                ):
                    if status == "namespace_package":
                        base_parts = tuple(tmod.split("."))
                    else:
                        base_parts = info.pkg_parts[: len(info.pkg_parts) - (rec.level - 1)]
                    if base_parts:
                        for aname, asname in rec.names:
                            if aname == "*":
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=f"{'.'.join(base_parts)}.*",
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="wildcard_import",
                                    )
                                )
                                continue
                            cand = ".".join((*base_parts, aname))
                            lname = asname or aname
                            if cand in ambiguous_modules:
                                stmt_unbounds.add(lname)
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="ambiguous_module",
                                    )
                                )
                            elif cand in modules_by_id:
                                b = _ResolvedBinding(
                                    kind="module",
                                    local_name=lname,
                                    target_module=cand,
                                    import_loc=loc,
                                    import_expr=rec.expr_text,
                                )
                                stmt_bindings.append(b)
                                if is_top_uncond:
                                    info.name_bindings[lname] = b
                                elif l_names is not None:
                                    l_names[lname] = b
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=True,
                                        caller_module=mid,
                                        callee_module=cand,
                                        kind="import",
                                    )
                                )
                            else:
                                stmt_unbounds.add(lname)
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=cand,
                                        line=rec.line,
                                        resolved=False,
                                        caller_module=mid,
                                        callee_module=None,
                                        kind="import",
                                        reason="missing_module",
                                    )
                                )
                        continue
                if status != "resolved":
                    for aname, asname in rec.names:
                        if aname != "*":
                            stmt_unbounds.add(asname or aname)
                    info.import_edges.append(
                        CallEdge(
                            caller=caller_label,
                            callee=tmod,
                            line=rec.line,
                            resolved=False,
                            caller_module=mid,
                            callee_module=None,
                            kind="import",
                            reason=status,
                        )
                    )
                    continue

                for aname, asname in rec.names:
                    if aname == "*":
                        tinfo = modules_by_id[tmod]
                        if tinfo.static_all is None:
                            info.import_edges.append(
                                CallEdge(
                                    caller=caller_label,
                                    callee=f"{tmod}.*",
                                    line=rec.line,
                                    resolved=False,
                                    caller_module=mid,
                                    callee_module=tmod,
                                    kind="import",
                                    reason="wildcard_import",
                                )
                            )
                        else:
                            if is_top_uncond:
                                wildcard_reexport_sources[mid].append((tmod, rec))
                            if not tinfo.static_all:
                                info.import_edges.append(
                                    CallEdge(
                                        caller=caller_label,
                                        callee=f"{tmod}.*",
                                        line=rec.line,
                                        resolved=True,
                                        caller_module=mid,
                                        callee_module=tmod,
                                        kind="import",
                                    )
                                )
                            else:
                                for wsym in tinfo.static_all:
                                    if is_top_uncond:
                                        prev_src = local_wild_seen.get(wsym)
                                        if prev_src is not None and prev_src != tmod:
                                            wildcard_conflicts[mid].add(wsym)
                                        else:
                                            local_wild_seen[wsym] = tmod
                                        if wsym in info.const_candidates or wsym in info.fn_names:
                                            wildcard_conflicts[mid].add(wsym)
                                    pending_from_by_mod[mid].append((imp_idx, rec, tmod, wsym, wsym, True))
                        continue
                    lname = asname or aname
                    if is_top_uncond:
                        raw_reexport_index[mid][lname] = (tmod, rec, aname)
                    pending_from_by_mod[mid].append((imp_idx, rec, tmod, aname, lname, False))

    for mid, conflicts in wildcard_conflicts.items():
        if conflicts:
            modules_by_id[mid].rebound_names.update(conflicts)

    def _resolve_member(
        mod_id: str,
        member: str,
        visited: set[tuple[str, str]],
        origin_loc: ContentReferenceLocation,
        origin_expr: str,
        *,
        allow_pkg_submodule: bool = True,
    ) -> Optional[_ResolvedBinding]:
        if (mod_id, member) in visited or mod_id not in modules_by_id:
            return None
        visited.add((mod_id, member))
        target_info = modules_by_id[mod_id]
        if member in target_info.fn_names and member not in target_info.rebound_names:
            return _ResolvedBinding(
                kind="function",
                local_name=member,
                target_module=mod_id,
                target_symbol=member,
                import_loc=origin_loc,
                import_expr=origin_expr,
            )
        if member in target_info.const_candidates and member not in target_info.rebound_names:
            return _ResolvedBinding(
                kind="constant",
                local_name=member,
                target_module=mod_id,
                target_symbol=member,
                import_loc=origin_loc,
                import_expr=origin_expr,
            )
        if member in target_info.name_bindings and member not in target_info.rebound_names:
            nb = target_info.name_bindings[member]
            if nb.kind == "module":
                return _ResolvedBinding(
                    kind="module",
                    local_name=member,
                    target_module=nb.target_module,
                    import_loc=origin_loc,
                    import_expr=origin_expr,
                )
        reexp = raw_reexport_index.get(mod_id, {}).get(member)
        if reexp is not None and member not in target_info.rebound_names:
            sub_mod, _sub_rec, sub_sym = reexp
            return _resolve_member(
                sub_mod,
                sub_sym,
                visited,
                origin_loc,
                origin_expr,
                allow_pkg_submodule=True,
            )
        if member not in target_info.rebound_names:
            for src_mod, _wrec in reversed(wildcard_reexport_sources.get(mod_id, ())):
                src_info = modules_by_id.get(src_mod)
                if src_info is not None and src_info.static_all is not None and member in src_info.static_all:
                    return _resolve_member(
                        src_mod,
                        member,
                        visited,
                        origin_loc,
                        origin_expr,
                        allow_pkg_submodule=False,
                    )
        if allow_pkg_submodule and target_info.is_package:
            sub_id = f"{mod_id}.{member}"
            if sub_id in modules_by_id:
                return _ResolvedBinding(
                    kind="module",
                    local_name=member,
                    target_module=sub_id,
                    import_loc=origin_loc,
                    import_expr=origin_expr,
                )
        return None

    # Pass 2: Materialize resolved from-import & static-__all__ wildcard symbols
    for mid, items in pending_from_by_mod.items():
        caller_info = modules_by_id[mid]
        for _imp_idx, rec, tmod, sym, lname, is_wild in items:
            loc = ContentReferenceLocation(
                filename=caller_info.rel_path,
                line=rec.line,
                column=rec.col,
                opcode="import",
                end_line=rec.end_line,
                end_column=rec.end_col,
            )
            caller_lbl = f"{mid}:{rec.scope_fn}" if rec.scope_fn else mid
            resolved_b = _resolve_member(
                tmod,
                sym,
                set(),
                loc,
                rec.expr_text,
                allow_pkg_submodule=not is_wild,
            )
            is_top_uncond = rec.scope_fn is None and rec.unconditional
            if resolved_b is not None:
                bound = _ResolvedBinding(
                    kind=resolved_b.kind,
                    local_name=lname,
                    target_module=resolved_b.target_module,
                    target_symbol=resolved_b.target_symbol,
                    import_loc=loc,
                    import_expr=rec.expr_text,
                )
                caller_info.stmt_imports.setdefault(rec.stmt_key, []).append(bound)
                if is_top_uncond:
                    caller_info.name_bindings[lname] = bound
                elif rec.scope_fn is not None and rec.unconditional:
                    l_names, _ = caller_info.local_import_scopes.setdefault(rec.scope_fn, ({}, {}))
                    l_names[lname] = bound
                caller_info.import_edges.append(
                    CallEdge(
                        caller=caller_lbl,
                        callee=f"{resolved_b.target_module}:{resolved_b.target_symbol}"
                        if resolved_b.target_symbol
                        else resolved_b.target_module,
                        line=rec.line,
                        resolved=True,
                        caller_module=mid,
                        callee_module=resolved_b.target_module,
                        kind="import",
                    )
                )
            else:
                caller_info.stmt_unbound_names.setdefault(rec.stmt_key, set()).add(lname)
                reason = (
                    "rebound_symbol"
                    if sym in modules_by_id[tmod].rebound_names
                    else "missing_symbol"
                )
                caller_info.import_edges.append(
                    CallEdge(
                        caller=caller_lbl,
                        callee=f"{tmod}.{sym}",
                        line=rec.line,
                        resolved=False,
                        caller_module=mid,
                        callee_module=tmod,
                        kind="import",
                        reason=reason,
                    )
                )

    # Helper for resolving module/member chains against active scope bindings
    def _resolve_chain_candidates(
        caller_info: _ModuleStaticInfo,
        parts: tuple[str, ...],
        active_names: Mapping[str, Any],
        active_prefixes: Mapping[tuple[str, ...], Any],
        shadowed: set[str],
    ) -> tuple[list[_ResolvedBinding], str]:
        if not parts or parts[0] in shadowed:
            return ([], "shadowed")
        root = parts[0]
        if len(parts) == 1:
            slot = active_names.get(root)
            if slot is _CONDITIONAL_UNBOUND:
                return ([], "conditional_import")
            if isinstance(slot, _ConditionalBinding):
                fn_cands = [b for b in slot.bindings if b.kind == "function" and b.target_symbol is not None]
                return (fn_cands, "" if fn_cands else "non_callable_import")
            if isinstance(slot, _ResolvedBinding):
                if slot.kind == "function" and slot.target_symbol is not None:
                    return ([slot], "")
                return ([], "non_callable_import")
            if root in caller_info.fn_names and root not in caller_info.rebound_names:
                return (
                    [
                        _ResolvedBinding(
                            kind="function",
                            local_name=root,
                            target_module=caller_info.module_id,
                            target_symbol=root,
                        )
                    ],
                    "",
                )
            return ([], "unresolved_call")

        prefix_tuple = parts[:-1]
        sym_name = parts[-1]
        p_slot = active_prefixes.get(prefix_tuple)
        if p_slot is _CONDITIONAL_UNBOUND:
            return ([], "conditional_import")
        if isinstance(p_slot, (_ResolvedBinding, _ConditionalBinding)):
            p_cands = p_slot.bindings if isinstance(p_slot, _ConditionalBinding) else (p_slot,)
            out_b: list[_ResolvedBinding] = []
            for pb in p_cands:
                res = _resolve_member(
                    pb.target_module,
                    sym_name,
                    set(),
                    pb.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    pb.import_expr,
                    allow_pkg_submodule=False,
                )
                if res is not None and res.kind == "function":
                    out_b.append(res)
            return (out_b, "" if out_b else "missing_symbol")

        root_slot = active_names.get(root)
        if root_slot is _CONDITIONAL_UNBOUND:
            return ([], "conditional_import")
        if not isinstance(root_slot, (_ResolvedBinding, _ConditionalBinding)):
            return ([], "unresolved_call")
        root_cands = root_slot.bindings if isinstance(root_slot, _ConditionalBinding) else (root_slot,)
        out_fin: list[_ResolvedBinding] = []
        for cur_b in root_cands:
            if cur_b.kind != "module":
                continue
            cur_mod = cur_b.target_module
            ok_chain = True
            for seg in parts[1:-1]:
                step_res = _resolve_member(
                    cur_mod,
                    seg,
                    set(),
                    cur_b.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    cur_b.import_expr,
                    allow_pkg_submodule=False,
                )
                if step_res is None or step_res.kind != "module":
                    ok_chain = False
                    break
                cur_mod = step_res.target_module
            if ok_chain:
                fin = _resolve_member(
                    cur_mod,
                    sym_name,
                    set(),
                    cur_b.import_loc or ContentReferenceLocation(caller_info.rel_path, 1),
                    cur_b.import_expr,
                    allow_pkg_submodule=False,
                )
                if fin is not None and fin.kind == "function":
                    out_fin.append(fin)
        return (out_fin, "" if out_fin else "missing_symbol")

    # Pass 3: Build canonical cross-module function graph + Tarjan SCCs
    fn_order: list[str] = []
    fn_key_to_loc: dict[str, tuple[str, str]] = {}
    for mid, info in modules_by_id.items():
        for fname in sorted(info.fn_names):
            ckey = f"{mid}:{fname}"
            fn_order.append(ckey)
            fn_key_to_loc[ckey] = (mid, fname)

    adj: dict[str, set[str]] = {ckey: set() for ckey in fn_order}
    call_edges: list[CallEdge] = []
    import_edges: list[CallEdge] = []
    resolved_import_deps: dict[str, set[str]] = {mid: set() for mid in modules_by_id}
    missing_specs: dict[str, list[tuple[str, str]]] = {mid: [] for mid in modules_by_id}
    incoming_callers: dict[str, set[str]] = {mid: set() for mid in modules_by_id}
    modules_with_sinks: set[str] = set()

    def _merge_binding_maps(
        m1: dict[str, Any],
        s1: set[str],
        m2: dict[str, Any],
        s2: set[str],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for k in m1.keys() | m2.keys():
            if k in s1 or k in s2 or k not in m1 or k not in m2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = m1[k], m2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_target: dict[tuple[str, str, Optional[str]], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_target.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_target.values())
            if len(uniq) == 1:
                merged[k] = uniq[0]
            else:
                merged[k] = _ConditionalBinding(local_name=uniq[0].local_name, bindings=uniq)
        return merged

    def _merge_prefix_maps(
        p1: dict[tuple[str, ...], Any],
        s1: set[str],
        p2: dict[tuple[str, ...], Any],
        s2: set[str],
    ) -> dict[tuple[str, ...], Any]:
        merged: dict[tuple[str, ...], Any] = {}
        for k in p1.keys() | p2.keys():
            if k[0] in s1 or k[0] in s2 or k not in p1 or k not in p2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = p1[k], p2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_target: dict[tuple[str, str, Optional[str]], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_target.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_target.values())
            merged[k] = uniq[0] if len(uniq) == 1 else _ConditionalBinding(local_name=k[0], bindings=uniq)
        return merged

    for mid, info in modules_by_id.items():
        mod_sdata3 = info.static_data
        assert mod_sdata3 is not None
        for ie in info.import_edges:
            import_edges.append(ie)
            if ie.resolved and ie.callee_module and ie.callee_module in modules_by_id:
                if ie.callee_module != mid:
                    resolved_import_deps[mid].add(ie.callee_module)
            elif not ie.resolved:
                missing_specs[mid].append((ie.callee, ie.reason or "unresolved_import"))

        def _eval_scope_ops(
            ops: tuple[Any, ...],
            caller_key: str,
            active_names: dict[str, Any],
            active_prefixes: dict[tuple[str, ...], Any],
            shadowed: set[str],
            *,
            mid: str = mid,
            info: _ModuleStaticInfo = info,
            mod_sdata3: _LocalModuleStaticData = mod_sdata3,
        ) -> None:
            for op in ops:
                if isinstance(op, _ImportOp):
                    rec = mod_sdata3.raw_imports[op.import_idx]
                    for b in info.stmt_imports.get(rec.stmt_key, ()):
                        active_names[b.local_name] = b
                        shadowed.discard(b.local_name)
                    for ptup, pb in info.stmt_prefix_imports.get(rec.stmt_key, {}).items():
                        active_prefixes[ptup] = pb
                        shadowed.discard(ptup[0])
                    for uname in info.stmt_unbound_names.get(rec.stmt_key, ()):
                        active_names.pop(uname, None)
                        shadowed.add(uname)
                elif isinstance(op, _AssignOp):
                    for wn in op.names:
                        shadowed.add(wn)
                        active_names.pop(wn, None)
                elif isinstance(op, _CallOp):
                    call = op.call
                    if call.is_dynamic_import and call.call_name is not None:
                        info.import_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee=call.call_name,
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="import",
                                reason="dynamic_import",
                            )
                        )
                        import_edges.append(info.import_edges[-1])
                        missing_specs[mid].append((call.call_name, "dynamic_import"))
                    if call.parts is not None:
                        rbs, _reason = _resolve_chain_candidates(
                            info, call.parts, active_names, active_prefixes, shadowed
                        )
                        if rbs:
                            for rb in rbs:
                                if rb.target_symbol is not None:
                                    callee_key = f"{rb.target_module}:{rb.target_symbol}"
                                    if callee_key in fn_key_to_loc:
                                        adj.setdefault(caller_key, set()).add(callee_key)
                                        call_edges.append(
                                            CallEdge(
                                                caller=caller_key,
                                                callee=callee_key,
                                                line=call.line,
                                                resolved=True,
                                                caller_module=mid,
                                                callee_module=rb.target_module,
                                                kind="call",
                                            )
                                        )
                                        if rb.target_module != mid:
                                            resolved_import_deps[mid].add(rb.target_module)
                                            incoming_callers[rb.target_module].add(mid)
                            continue
                    if call.call_name is not None:
                        if caller_key != mid and (
                            call.is_lookup_attr
                            or call.call_name.endswith(
                                (".get", ".require", ".by_token", ".by_logic_id")
                            )
                            or (
                                not call.is_mutating_attr
                                and any(
                                    allowed_content_types_for_call_arg(call.call_name, ia, call.n_args) is not None
                                    for ia in range(min(call.n_args, 8))
                                )
                            )
                        ):
                            modules_with_sinks.add(mid)
                        if call.is_lookup_attr or call.is_mutating_attr:
                            continue
                        if call.call_name in ("print", "format", "printchar", "select", "__import__", "importlib.import_module"):
                            continue
                        if allowed_content_types_for_call_arg(call.call_name, 0, call.n_args) is not None:
                            continue
                        call_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee=call.call_name,
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="call",
                                reason=(
                                    "shadowed"
                                    if call.parts and call.parts[0] in shadowed
                                    else (
                                        "conditional_import"
                                        if call.parts and active_names.get(call.parts[0]) is _CONDITIONAL_UNBOUND
                                        else "unresolved_call"
                                    )
                                ),
                            )
                        )
                    else:
                        if caller_key != mid:
                            modules_with_sinks.add(mid)
                        call_edges.append(
                            CallEdge(
                                caller=caller_key,
                                callee="<dynamic>",
                                line=call.line,
                                resolved=False,
                                caller_module=mid,
                                callee_module=None,
                                kind="call",
                                reason="dynamic_call",
                            )
                        )
                elif isinstance(op, _IfOp):
                    t_names = dict(active_names)
                    t_prefs = dict(active_prefixes)
                    t_shad = set(shadowed)
                    _eval_scope_ops(op.then_ops, caller_key, t_names, t_prefs, t_shad)

                    e_names = dict(active_names)
                    e_prefs = dict(active_prefixes)
                    e_shad = set(shadowed)
                    _eval_scope_ops(op.else_ops, caller_key, e_names, e_prefs, e_shad)

                    merged_names = _merge_binding_maps(t_names, t_shad, e_names, e_shad)
                    merged_prefs = _merge_prefix_maps(t_prefs, t_shad, e_prefs, e_shad)
                    active_names.clear()
                    active_names.update(merged_names)
                    active_prefixes.clear()
                    active_prefixes.update(merged_prefs)
                    shadowed.clear()
                    shadowed.update(
                        (t_shad | e_shad) - {k for k, v in merged_names.items() if v is not _CONDITIONAL_UNBOUND}
                    )
                elif isinstance(op, _BranchOp):
                    orig_names = dict(active_names)
                    orig_prefs = dict(active_prefixes)
                    orig_shad = set(shadowed)
                    all_branch_names: list[tuple[dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                    for sub in op.sub_ops:
                        b_names = dict(orig_names)
                        b_prefs = dict(orig_prefs)
                        b_shad = set(orig_shad)
                        _eval_scope_ops(sub, caller_key, b_names, b_prefs, b_shad)
                        all_branch_names.append((b_names, b_prefs, b_shad))
                    for b_names, b_prefs, b_shad in all_branch_names:
                        shadowed.update(b_shad)
                        for k in b_names:
                            if k not in orig_names:
                                active_names[k] = _CONDITIONAL_UNBOUND
                    for k in list(active_names.keys()):
                        if k in shadowed:
                            active_names.pop(k, None)

        top_active: dict[str, Any] = {}
        top_prefs: dict[tuple[str, ...], Any] = {}
        top_shad: set[str] = set()
        _eval_scope_ops(mod_sdata3.top_ops, mid, top_active, top_prefs, top_shad)

        fn_ops_dict = dict(mod_sdata3.fn_ops)
        for fname in sorted(info.fn_names):
            f_assigned = info.fn_assigned_map.get(fname, frozenset())
            f_imp_names = info.fn_local_import_names_map.get(fname, frozenset())
            f_params = info.fn_params_map.get(fname, frozenset())
            f_shad: set[str] = set(info.rebound_names) | set(f_assigned) | set(f_params)
            f_active: dict[str, Any] = {
                k: v
                for k, v in info.name_bindings.items()
                if k not in info.rebound_names and k not in f_shad and k not in f_imp_names
            }
            f_prefs: dict[tuple[str, ...], Any] = {
                k: v
                for k, v in info.prefix_bindings.items()
                if k[0] not in info.rebound_names and k[0] not in f_shad and k[0] not in f_imp_names
            }
            _eval_scope_ops(fn_ops_dict.get(fname, ()), f"{mid}:{fname}", f_active, f_prefs, f_shad)

    call_edges_by_caller_mut: dict[str, list[str]] = {}
    for edge in call_edges:
        if edge.resolved and edge.kind == "call":
            call_edges_by_caller_mut.setdefault(edge.caller, []).append(edge.callee)

    sccs, recursive = _tarjan_sccs(fn_order, adj)
    cg = CallGraph(
        functions=tuple(fn_order),
        edges=tuple(call_edges),
        sccs=sccs,
        recursive_functions=tuple(sorted(recursive)),
        modules=tuple(modules_by_id.keys()),
        import_edges=tuple(import_edges),
    )
    return _ProjectModuleResolution(
        modules_by_id=modules_by_id,
        mod_by_rel_path=mod_by_rel_path,
        ambiguous_modules=ambiguous_modules,
        call_graph=cg,
        fn_key_to_loc=fn_key_to_loc,
        resolved_import_deps=resolved_import_deps,
        missing_import_specs={
            mid: tuple(sorted(set(specs))) for mid, specs in missing_specs.items()
        },
        incoming_callers=incoming_callers,
        call_edges_by_caller={k: tuple(v) for k, v in call_edges_by_caller_mut.items()},
        modules_with_sinks=frozenset(modules_with_sinks),
    )


def build_project_call_graph(
    files_by_rel: Mapping[str, Union[str, ast.Module]],
    *,
    module_path_aliases: Optional[Mapping[str, str]] = None,
) -> CallGraph:
    """Build a unified cross-module static CallGraph for a Python project."""
    parsed: dict[str, ast.Module] = {}
    for rel_path, src_or_tree in files_by_rel.items():
        parsed[rel_path] = (
            ast.parse(src_or_tree, filename=rel_path)
            if isinstance(src_or_tree, str)
            else src_or_tree
        )
    return resolve_project_modules(parsed, module_path_aliases=module_path_aliases).call_graph


def _bind_param_prov(
    step: Optional[ExplanationStep],
    arg_provs: Sequence[Optional[ExplanationStep]],
    concrete_output: Optional[str] = None,
) -> Optional[ExplanationStep]:
    """Rewrite ``__param__:i`` placeholders inside a summary provenance DAG."""
    if step is None:
        return None
    memo: dict[int, Optional[ExplanationStep]] = {}
    stack: list[tuple[ExplanationStep, bool]] = [(step, False)]

    while stack:
        cur, expanded = stack.pop()
        csid = id(cur)
        if csid in memo:
            continue
        if cur.reason_code.startswith("__param__:"):
            idx_s = cur.reason_code.split(":", 1)[1]
            try:
                pidx = int(idx_s)
            except ValueError:
                memo[csid] = cur
                continue
            memo[csid] = arg_provs[pidx] if 0 <= pidx < len(arg_provs) else cur
            continue
        if not expanded:
            stack.append((cur, True))
            for inp in cur.inputs:
                if id(inp) not in memo:
                    stack.append((inp, False))
            for _cand, cstep in cur.candidate_sources:
                if id(cstep) not in memo:
                    stack.append((cstep, False))
        else:
            new_inps_list: list[ExplanationStep] = []
            changed = False
            for inp in cur.inputs:
                mapped = memo.get(id(inp))
                if mapped is not inp:
                    changed = True
                if mapped is not None:
                    new_inps_list.append(mapped)
            new_cands_list: list[tuple[str, ExplanationStep]] = []
            for cand_lbl, cstep in cur.candidate_sources:
                mapped_c = memo.get(id(cstep))
                if mapped_c is not cstep:
                    changed = True
                if mapped_c is not None:
                    new_cands_list.append((cand_lbl, mapped_c))
            if not changed:
                memo[csid] = cur
            else:
                out_str = cur.output
                if concrete_output is not None and cur.output.startswith("param:"):
                    out_str = concrete_output
                memo[csid] = ExplanationStep(
                    kind=cur.kind,
                    location=cur.location,
                    expression=cur.expression,
                    detail=cur.detail,
                    output=out_str,
                    reason_code=cur.reason_code,
                    inputs=tuple(new_inps_list),
                    candidate_sources=tuple(new_cands_list),
                )
    return memo.get(id(step), step)


class _PythonDataflowWalker:
    """Flow-sensitive AST walker integrating direct references and provenance DAG."""

    def __init__(
        self,
        *,
        filename: str,
        content_aliases: set[str],
        collection_aliases: dict[str, str],
        acc: Any,
        token_index_fn: TokenIndexFn,
        non_content_tokens: set[str],
        interprocedural: bool = False,
        module_id: str = "",
        module_info: Optional[_ModuleStaticInfo] = None,
        project_res: Optional[_ProjectModuleResolution] = None,
        shared_summaries: Optional[dict[str, _FunctionSummary]] = None,
        shared_walkers: Optional[dict[str, _PythonDataflowWalker]] = None,
        shared_module_consts: Optional[dict[str, dict[str, AbstractVal]]] = None,
        shared_called: Optional[set[str]] = None,
        shared_emitted_functions: Optional[set[str]] = None,
        shared_emitted_sinks: Optional[set[tuple[Any, ...]]] = None,
        accs_by_file: Optional[dict[str, Any]] = None,
    ) -> None:
        self.filename = filename
        self.content_aliases = content_aliases
        self.collection_aliases = collection_aliases
        self.acc = acc
        self.token_index_fn = token_index_fn
        self.non_content_tokens = non_content_tokens
        self.interprocedural = interprocedural
        self.module_id = module_id
        self.module_info = module_info
        self.project_res = project_res
        self.shared_walkers = shared_walkers
        self.shared_module_consts = shared_module_consts
        self._accs_by_file = accs_by_file

        self.functions: dict[str, ast.FunctionDef] = {}
        self.called_functions: set[str] = shared_called if shared_called is not None else set()
        self.active_functions: set[str] = set()

        # Interprocedural call graph & summary state
        self.call_graph: Optional[CallGraph] = project_res.call_graph if project_res is not None else None
        self.summaries: dict[str, _FunctionSummary] = (
            shared_summaries if shared_summaries is not None else {}
        )
        self._emitted_functions: set[str] = (
            shared_emitted_functions if shared_emitted_functions is not None else set()
        )
        self._emitted_sinks: set[tuple[Any, ...]] = (
            shared_emitted_sinks if shared_emitted_sinks is not None else set()
        )
        self._summarizing_fn: Optional[str] = None
        self._summary_param_sinks: list[_ParamSink] = []
        self._local_shadow_names: set[str] = set()
        self._dynamic_shadowed: set[str] = set()
        self._active_local_imports: Optional[
            tuple[dict[str, _ResolvedBinding], dict[tuple[str, ...], _ResolvedBinding]]
        ] = None
        self._flow_imports: dict[str, Any] = {}
        self._flow_prefixes: dict[tuple[str, ...], Any] = {}
        self._last_call_vals: dict[int, AbstractVal] = {}
        self._immutable_module_consts: dict[str, AbstractVal] = {}
        self._interproc_stats: Optional[InterproceduralStats] = None
        self._visited_closures: set[tuple[int, int]] = set()
        self._in_module_top_level: bool = False

    def _fn_key(self, mod_id: str, fname: str) -> str:
        return f"{mod_id}:{fname}" if self.module_id else fname

    def _target_acc_for(self, loc: ContentReferenceLocation) -> Optional[Any]:
        if self._summarizing_fn is not None or self._accs_by_file is None:
            return self.acc
        return self._accs_by_file.get(loc.filename)

    def _emit_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        acc = self._target_acc_for(loc)
        if acc is not None:
            acc.add_content(cdef, loc)

    def _emit_unknown(
        self,
        *,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: tuple[ContentDef, ...] = (),
    ) -> None:
        acc = self._target_acc_for(loc)
        if acc is not None:
            acc.add_unknown(
                token=token,
                reason=reason,
                message=message,
                loc=loc,
                candidates=candidates,
            )

    def _emit_inference(self, record: ContentInferenceRecord) -> None:
        acc = self._target_acc_for(record.location)
        if acc is not None:
            acc.add_inference(record)

    def _eval_expr(
        self,
        node: ast.AST,
        env: dict[str, AbstractVal],
    ) -> AbstractVal:
        use_ip = self.interprocedural
        use_xm = use_ip and self.project_res is not None
        return eval_python_expr(
            node,
            env,
            self.content_aliases,
            self.collection_aliases,
            self.filename,
            self.token_index_fn,
            call_resolver=self._call_resolver if use_ip else None,
            name_resolver=self._name_resolver if use_xm else None,
            attr_resolver=self._attr_resolver if use_xm else None,
        )

    def _resolve_import_member(
        self,
        mod_id: str,
        member: str,
    ) -> Optional[_ResolvedBinding]:
        if self.project_res is None:
            return None
        visited: set[tuple[str, str]] = set()
        cur_mod = mod_id
        cur_sym = member
        while True:
            if (cur_mod, cur_sym) in visited:
                return None
            visited.add((cur_mod, cur_sym))
            info = self.project_res.modules_by_id.get(cur_mod)
            if info is None:
                return None
            if cur_sym in info.fn_names and cur_sym not in info.rebound_names:
                return _ResolvedBinding(
                    kind="function",
                    local_name=cur_sym,
                    target_module=cur_mod,
                    target_symbol=cur_sym,
                )
            if cur_sym in info.const_candidates and cur_sym not in info.rebound_names:
                return _ResolvedBinding(
                    kind="constant",
                    local_name=cur_sym,
                    target_module=cur_mod,
                    target_symbol=cur_sym,
                )
            if cur_sym in info.name_bindings and cur_sym not in info.rebound_names:
                b = info.name_bindings[cur_sym]
                if b.kind == "module":
                    return b
                if b.target_symbol is not None:
                    cur_mod = b.target_module
                    cur_sym = b.target_symbol
                    continue
            return None

    def _resolve_chain_in_scope(
        self,
        parts: list[str],
    ) -> Optional[Union[_ResolvedBinding, _ConditionalBinding]]:
        if not parts or self.module_info is None or self.project_res is None:
            return None
        root = parts[0]
        if root in self._local_shadow_names or root in self._dynamic_shadowed:
            return None
        in_fn = self._summarizing_fn is not None

        def _lookup_name_slot(name: str) -> Any:
            if name in self._flow_imports:
                return self._flow_imports[name]
            l_names = self._active_local_imports[0] if self._active_local_imports is not None else None
            if l_names and name in l_names:
                return l_names[name]
            if not self._in_module_top_level and (
                name in self.module_info.name_bindings  # type: ignore[union-attr]
                and (not in_fn or name not in self.module_info.rebound_names)  # type: ignore[union-attr]
            ):
                return self.module_info.name_bindings[name]  # type: ignore[union-attr]
            return None

        def _lookup_prefix_slot(ptup: tuple[str, ...]) -> Any:
            if ptup in self._flow_prefixes:
                return self._flow_prefixes[ptup]
            l_prefixes = self._active_local_imports[1] if self._active_local_imports is not None else None
            if l_prefixes and ptup in l_prefixes:
                return l_prefixes[ptup]
            if (
                not self._in_module_top_level
                and ptup in self.module_info.prefix_bindings  # type: ignore[union-attr]
                and not (in_fn and ptup[0] in self.module_info.rebound_names)  # type: ignore[union-attr]
            ):
                return self.module_info.prefix_bindings[ptup]  # type: ignore[union-attr]
            return None

        if len(parts) == 1:
            slot = _lookup_name_slot(root)
            if slot is _CONDITIONAL_UNBOUND:
                return None
            if isinstance(slot, (_ResolvedBinding, _ConditionalBinding)):
                return slot
            if f"{self.module_id}:{root}" in self.summaries:
                return _ResolvedBinding(
                    kind="function",
                    local_name=root,
                    target_module=self.module_id,
                    target_symbol=root,
                )
            return None

        # Multi-part attribute chain (`pkg.sub.attr` or `mod.attr`)
        prefix_tuple = tuple(parts[:-1])
        sym_name = parts[-1]
        p_slot = _lookup_prefix_slot(prefix_tuple)
        if p_slot is _CONDITIONAL_UNBOUND:
            return None
        if isinstance(p_slot, (_ResolvedBinding, _ConditionalBinding)):
            p_cands = p_slot.bindings if isinstance(p_slot, _ConditionalBinding) else (p_slot,)
            res_list: list[_ResolvedBinding] = []
            for pb in p_cands:
                resolved = self._resolve_import_member(pb.target_module, sym_name)
                if resolved is not None and resolved.kind != "module":
                    res_list.append(
                        _ResolvedBinding(
                            kind=resolved.kind,
                            local_name=sym_name,
                            target_module=resolved.target_module,
                            target_symbol=resolved.target_symbol,
                            import_loc=pb.import_loc,
                            import_expr=pb.import_expr,
                        )
                    )
            if not res_list:
                return None
            return res_list[0] if len(res_list) == 1 else _ConditionalBinding(sym_name, tuple(res_list))

        root_slot = _lookup_name_slot(root)
        if root_slot is _CONDITIONAL_UNBOUND or not isinstance(root_slot, (_ResolvedBinding, _ConditionalBinding)):
            return None
        root_cands = root_slot.bindings if isinstance(root_slot, _ConditionalBinding) else (root_slot,)
        fin_list: list[_ResolvedBinding] = []
        for cur_b in root_cands:
            if cur_b.kind != "module":
                continue
            cur_mod = cur_b.target_module
            ok_chain = True
            for seg in parts[1:-1]:
                nxt = self._resolve_import_member(cur_mod, seg)
                if nxt is None or nxt.kind != "module":
                    ok_chain = False
                    break
                cur_mod = nxt.target_module
            if ok_chain:
                fin = self._resolve_import_member(cur_mod, sym_name)
                if fin is not None and fin.kind != "module":
                    fin_list.append(
                        _ResolvedBinding(
                            kind=fin.kind,
                            local_name=sym_name,
                            target_module=fin.target_module,
                            target_symbol=fin.target_symbol,
                            import_loc=cur_b.import_loc,
                            import_expr=cur_b.import_expr,
                        )
                    )
        if not fin_list:
            return None
        return fin_list[0] if len(fin_list) == 1 else _ConditionalBinding(sym_name, tuple(fin_list))

    def _eval_const_binding(
        self,
        b: _ResolvedBinding,
        node: ast.AST,
        expr_label: str,
        detail_fmt: str,
    ) -> Optional[AbstractVal]:
        if self.shared_module_consts is None or b.kind != "constant" or b.target_symbol is None:
            return None
        cval = self.shared_module_consts.get(b.target_module, {}).get(b.target_symbol)
        if cval is None:
            return None
        prev_p = extract_prov(cval)
        step = ExplanationStep(
            kind=ProvenanceKind.IMPORT_BINDING,
            location=b.import_loc or _node_loc(self.filename, node, opcode="import"),
            expression=b.import_expr or expr_label,
            detail=detail_fmt.format(target=f"{b.target_module}.{b.target_symbol}"),
            output=_val_output_summary(cval),
            reason_code="import_binding",
            inputs=(prev_p,) if prev_p is not None else (),
        )
        return _with_prov(cval, step)

    def _name_resolver(
        self,
        name: str,
        node: ast.Name,
        env: dict[str, AbstractVal],
    ) -> Optional[AbstractVal]:
        if self.shared_module_consts is None:
            return None
        resolved = self._resolve_chain_in_scope([name])
        if resolved is None:
            return None
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        vals: list[AbstractVal] = []
        for b in cands:
            v = self._eval_const_binding(
                b, node, name, f"Imported constant '{name}' resolved from '{{target}}'."
            )
            if v is not None:
                vals.append(v)
        if not vals:
            return None
        out_v = vals[0]
        if len(vals) > 1:
            loc = _node_loc(self.filename, node)
            for nxt in vals[1:]:
                out_v = join_values(out_v, nxt, join_loc=loc, var_name=name)
        return out_v

    def _attr_resolver(
        self,
        node: ast.Attribute,
        env: dict[str, AbstractVal],
    ) -> Optional[AbstractVal]:
        if self.shared_module_consts is None:
            return None
        parts = _extract_attr_chain(node)
        if parts is None or len(parts) < 2 or parts[0] in env:
            return None
        resolved = self._resolve_chain_in_scope(parts)
        if resolved is None:
            return None
        expr_label = ".".join(parts)
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        vals: list[AbstractVal] = []
        for b in cands:
            v = self._eval_const_binding(
                b, node, expr_label, f"Accessed imported constant '{expr_label}' from '{{target}}'."
            )
            if v is not None:
                vals.append(v)
        if not vals:
            return None
        out_v = vals[0]
        if len(vals) > 1:
            loc = _node_loc(self.filename, node)
            for nxt in vals[1:]:
                out_v = join_values(out_v, nxt, join_loc=loc, var_name=expr_label)
        return out_v

    def _resolve_call_targets(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> list[tuple[str, Optional[_ResolvedBinding]]]:
        if not self.interprocedural:
            return []
        if self.module_id == "":
            func_name = _call_name(node.func)
            if (
                isinstance(node.func, ast.Name)
                and func_name is not None
                and func_name in self.summaries
                and func_name not in self._local_shadow_names
            ):
                return [(func_name, None)]
            return []
        parts = _extract_attr_chain(node.func)
        if parts is None:
            return []
        if parts[0] in self._local_shadow_names or parts[0] in self._dynamic_shadowed:
            return []
        resolved = self._resolve_chain_in_scope(parts)
        if resolved is None:
            return []
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        targets: list[tuple[str, Optional[_ResolvedBinding]]] = []
        for b in cands:
            if b.kind != "function" or b.target_symbol is None:
                continue
            ckey = f"{b.target_module}:{b.target_symbol}"
            if ckey not in self.summaries:
                continue
            imp_b = b if b.target_module != self.module_id or b.import_loc is not None else None
            targets.append((ckey, imp_b))
        return targets

    def _resolve_call_target(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> Optional[tuple[str, Optional[_ResolvedBinding]]]:
        targets = self._resolve_call_targets(node, env)
        return targets[0] if len(targets) == 1 else None

    def _call_resolver(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> Optional[AbstractVal]:
        cached = self._last_call_vals.pop(id(node), None)
        if cached is not None:
            return cached
        targets = self._resolve_call_targets(node, env)
        if not targets:
            return None
        if len(targets) == 1:
            ckey, imp_b = targets[0]
            return self._resolve_interprocedural_call(
                node, env, canonical_key=ckey, import_binding=imp_b, eval_only=True
            )
        loc = _node_loc(self.filename, node)
        joined = self._resolve_interprocedural_call(
            node, env, canonical_key=targets[0][0], import_binding=targets[0][1], eval_only=True
        )
        for ckey, imp_b in targets[1:]:
            nxt = self._resolve_interprocedural_call(
                node, env, canonical_key=ckey, import_binding=imp_b, eval_only=True
            )
            joined = join_values(joined, nxt, join_loc=loc, var_name=_fast_expr_str(node))
        return joined

    def _record_at_token(
        self,
        token: str,
        allowed: Optional[tuple[ContentType, ...]],
        loc: ContentReferenceLocation,
    ) -> None:
        if token in self.non_content_tokens:
            return
        if allowed is not None and len(allowed) == 0:
            return
        all_matches = self.token_index_fn().get(token, ())
        if not all_matches:
            self._emit_unknown(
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
            self._emit_unknown(
                token=token,
                reason="category_mismatch",
                message=f"Token '{token}' has content type '{actual}', expected {expected}.",
                loc=loc,
                candidates=all_matches,
            )
            return
        if len(filtered) > 1:
            self._emit_unknown(
                token=token,
                reason="ambiguous_token",
                message=f"Token '{token}' matches multiple content definitions.",
                loc=loc,
                candidates=filtered,
            )
            return
        self._emit_content(filtered[0], loc)

    def _record_direct_attr(
        self,
        node: ast.Attribute,
        allowed: Optional[tuple[ContentType, ...]],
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
        allowed: Optional[tuple[ContentType, ...]],
        opcode: str,
        *,
        skip_add_content_on_match: bool = False,
    ) -> None:
        loc = _node_loc(self.filename, arg, opcode=opcode)
        expr_text = _unparse_expr(arg)
        self._apply_resolved_value_at_loc(
            loc,
            expr_text,
            val,
            allowed,
            opcode,
            skip_add_content_on_match=skip_add_content_on_match,
        )

    def _apply_resolved_value_at_loc(
        self,
        loc: ContentReferenceLocation,
        expr_text: str,
        val: AbstractVal,
        allowed: Optional[tuple[ContentType, ...]],
        opcode: str,
        *,
        skip_add_content_on_match: bool = False,
    ) -> None:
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
                self._emit_unknown(
                    token=cdef.mlog_token or cdef.name,
                    reason="category_mismatch",
                    message=(
                        f"Content '{cdef.name}' ({cdef.content_type.value}) is incompatible "
                        f"with '{opcode}': expected {expected}."
                    ),
                    loc=loc,
                    candidates=(cdef,),
                )
                self._emit_inference(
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
                self._emit_content(cdef, loc)
                self._emit_inference(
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
            self._emit_inference(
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
                    self._emit_inference(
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
                    self._emit_inference(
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
            self._emit_inference(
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
        env: dict[str, AbstractVal],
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

        if isinstance(node, ast.NamedExpr):
            self._visit_expr_for_side_effects(node.value, env)
            rhs_val = self._eval_expr(node.value, env)
            stmt_loc = _node_loc(self.filename, node)
            assign_target(node.target, rhs_val, env, rhs_node=node.value, stmt_loc=stmt_loc)
            if self._in_module_top_level or self.module_info is not None:
                self._flow_imports.pop(node.target.id, None)
                if self._in_module_top_level:
                    self._dynamic_shadowed.add(node.target.id)
            return

        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            comp_env = dict(env)
            for gen in node.generators:
                self._visit_expr_for_side_effects(gen.iter, comp_env)
                assign_target(gen.target, UNKNOWN_VAL, comp_env)
                for if_clause in gen.ifs:
                    self._visit_expr_for_side_effects(if_clause, comp_env)
            if isinstance(node, ast.DictComp):
                self._visit_expr_for_side_effects(node.key, comp_env)
                self._visit_expr_for_side_effects(node.value, comp_env)
            else:
                self._visit_expr_for_side_effects(node.elt, comp_env)
            # Propagate any walrus (:=) bindings out of the comprehension conservatively
            comp_loc = _node_loc(self.filename, node)
            for sub in ast.walk(node):
                if isinstance(sub, ast.NamedExpr):
                    walrus_kill = _UnknownVal(
                        reason="comprehension_walrus",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=comp_loc,
                            expression=sub.target.id,
                            detail=f"Variable '{sub.target.id}' assigned via walrus operator inside comprehension.",
                            output="unresolved",
                            reason_code="comprehension_walrus",
                        ),
                    )
                    env[sub.target.id] = walrus_kill
                    self._flow_imports.pop(sub.target.id, None)
                    if self._in_module_top_level:
                        self._dynamic_shadowed.add(sub.target.id)
            return

        for child in ast.iter_child_nodes(node):
            self._visit_expr_for_side_effects(child, env)

    def _handle_call(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> None:
        # Interprocedural summary-based dispatch (intra-module or cross-module)
        call_targets = self._resolve_call_targets(node, env)
        if call_targets:
            if len(call_targets) == 1:
                ckey, imp_b = call_targets[0]
                self._resolve_interprocedural_call(
                    node, env, canonical_key=ckey, import_binding=imp_b, eval_only=False
                )
            else:
                loc = _node_loc(self.filename, node)
                joined = self._resolve_interprocedural_call(
                    node, env, canonical_key=call_targets[0][0], import_binding=call_targets[0][1], eval_only=False
                )
                for ckey, imp_b in call_targets[1:]:
                    nxt = self._resolve_interprocedural_call(
                        node, env, canonical_key=ckey, import_binding=imp_b, eval_only=False
                    )
                    joined = join_values(joined, nxt, join_loc=loc, var_name=_fast_expr_str(node))
                self._last_call_vals[id(node)] = joined
            return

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
                idx_val = self._eval_expr(node.args[0], env)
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
            node,
            env,
            self.content_aliases,
            self.collection_aliases,
            self.filename,
            self.token_index_fn,
            call_resolver=self._call_resolver if self.interprocedural else None,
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

        # User-defined helper function call in the same module (intraprocedural mode)
        if not self.interprocedural and func_name in self.functions and func_name not in self.active_functions:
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
            if isinstance(arg, ast.Attribute) and self._record_direct_attr(
                arg, allowed=allowed, opcode=func_name
            ):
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
                val = self._eval_expr(arg, env)
                is_direct_lookup = isinstance(arg, ast.Call) and (
                    (
                        isinstance(arg.func, ast.Attribute)
                        and isinstance(arg.func.value, ast.Name)
                        and arg.func.value.id == "lookup"
                    )
                    or _resolve_content_db_call(
                        arg,
                        env,
                        self.content_aliases,
                        self.collection_aliases,
                        self.filename,
                        self.token_index_fn,
                        call_resolver=self._call_resolver if self.interprocedural else None,
                    )
                    is not None
                )
                if self._summarizing_fn is not None and _depends_on_params(val):
                    loc = _node_loc(self.filename, arg, opcode=func_name)
                    sig = _ParamSink(
                        opcode=func_name,
                        arg_expr=_unparse_expr(arg),
                        arg_val=val,
                        allowed=allowed,
                        loc=loc,
                        is_direct_lookup=is_direct_lookup,
                    )
                    if not any(
                        prev.opcode == sig.opcode
                        and prev.loc == sig.loc
                        and _same_semantic_value(prev.arg_val, sig.arg_val)
                        for prev in self._summary_param_sinks
                    ):
                        self._summary_param_sinks.append(sig)
                elif not isinstance(val, _BottomVal):
                    self._apply_resolved_value_at_arg(
                        arg, val, allowed, func_name, skip_add_content_on_match=is_direct_lookup
                    )

        for kw in node.keywords:
            self._visit_expr_for_side_effects(kw.value, env)

    def _kill_nonlocals_in_nested(self, fn_node: ast.AST, env: dict[str, AbstractVal]) -> None:
        """Conservatively kill outer variables declared ``nonlocal`` inside a nested function."""
        fn_loc = _node_loc(self.filename, fn_node)
        for inner in ast.walk(fn_node):
            if isinstance(inner, ast.Nonlocal):
                for nname in inner.names:
                    prev = env.get(nname)
                    prev_prov = extract_prov(prev) if prev is not None else None
                    env[nname] = _UnknownVal(
                        reason="nonlocal_mutation",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=fn_loc,
                            expression=nname,
                            detail=f"Variable '{nname}' may be modified via 'nonlocal' in nested function.",
                            output="unresolved",
                            reason_code="nonlocal_mutation",
                            inputs=(prev_prov,) if prev_prov is not None else (),
                        ),
                    )

    @staticmethod
    def _merge_two_flow_maps(
        m1: dict[str, Any],
        s1: set[str],
        m2: dict[str, Any],
        s2: set[str],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for k in m1.keys() | m2.keys():
            if k in s1 or k in s2 or k not in m1 or k not in m2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = m1[k], m2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_tgt: dict[tuple[str, str, Optional[str]], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_tgt.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_tgt.values())
            merged[k] = uniq[0] if len(uniq) == 1 else _ConditionalBinding(uniq[0].local_name, uniq)
        return merged

    @staticmethod
    def _merge_two_prefix_maps(
        p1: dict[tuple[str, ...], Any],
        s1: set[str],
        p2: dict[tuple[str, ...], Any],
        s2: set[str],
    ) -> dict[tuple[str, ...], Any]:
        merged: dict[tuple[str, ...], Any] = {}
        for kp in p1.keys() | p2.keys():
            if kp[0] in s1 or kp[0] in s2 or kp not in p1 or kp not in p2:
                merged[kp] = _CONDITIONAL_UNBOUND
                continue
            v1p, v2p = p1[kp], p2[kp]
            if v1p is _CONDITIONAL_UNBOUND or v2p is _CONDITIONAL_UNBOUND:
                merged[kp] = _CONDITIONAL_UNBOUND
                continue
            c1p = v1p.bindings if isinstance(v1p, _ConditionalBinding) else (v1p,)
            c2p = v2p.bindings if isinstance(v2p, _ConditionalBinding) else (v2p,)
            by_tgt_p: dict[tuple[str, str, Optional[str]], _ResolvedBinding] = {}
            for bp in (*c1p, *c2p):
                by_tgt_p.setdefault((bp.kind, bp.target_module, bp.target_symbol), bp)
            uniq_p = tuple(by_tgt_p.values())
            merged[kp] = uniq_p[0] if len(uniq_p) == 1 else _ConditionalBinding(kp[0], uniq_p)
        return merged

    def _apply_merged_branches(
        self,
        branches: Sequence[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]],
        env: dict[str, AbstractVal],
        join_loc: ContentReferenceLocation,
    ) -> bool:
        """Merge falling-through control-flow branch states into *env* and flow imports."""
        if not branches:
            return False
        cur_env, cur_imp, cur_pref, cur_shad = branches[0]
        for b_env, b_imp, b_pref, b_shad in branches[1:]:
            cur_env = join_envs(cur_env, b_env, join_loc=join_loc)
            merged_imp = self._merge_two_flow_maps(cur_imp, cur_shad, b_imp, b_shad)
            merged_pref = self._merge_two_prefix_maps(cur_pref, cur_shad, b_pref, b_shad)
            cur_shad = (cur_shad | b_shad) - {
                k for k, v in merged_imp.items() if v is not _CONDITIONAL_UNBOUND
            }
            cur_imp = merged_imp
            cur_pref = merged_pref
        env.clear()
        env.update(cur_env)
        self._flow_imports = cur_imp
        self._flow_prefixes = cur_pref
        self._dynamic_shadowed = cur_shad
        return True

    def walk_stmts(
        self,
        stmts: Sequence[ast.stmt],
        env: dict[str, AbstractVal],
    ) -> None:
        """Walk statements sequentially, updating *env* and provenance in lexical order."""
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not self.active_functions and isinstance(stmt, ast.FunctionDef):
                    self.functions[stmt.name] = stmt
                else:
                    self._kill_nonlocals_in_nested(stmt, env)
                    self.walk_stmts(stmt.body, {})
                continue

            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                if self.module_info is not None:
                    skey = (getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0))
                    for b in self.module_info.stmt_imports.get(skey, ()):
                        self._flow_imports[b.local_name] = b
                        self._dynamic_shadowed.discard(b.local_name)
                        env.pop(b.local_name, None)
                    for ptup, pb in self.module_info.stmt_prefix_imports.get(skey, {}).items():
                        self._flow_prefixes[ptup] = pb
                        self._dynamic_shadowed.discard(ptup[0])
                    for uname in self.module_info.stmt_unbound_names.get(skey, ()):
                        self._flow_imports.pop(uname, None)
                        self._dynamic_shadowed.add(uname)
                        env.pop(uname, None)
                continue

            if isinstance(stmt, ast.Assign):
                self._visit_expr_for_side_effects(stmt.value, env)
                rhs_val = self._eval_expr(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                for target in stmt.targets:
                    assign_target(target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                continue

            if isinstance(stmt, ast.AnnAssign):
                stmt_loc = _node_loc(self.filename, stmt)
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = self._eval_expr(stmt.value, env)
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

            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                loop_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(stmt.iter, env)
                iter_val = self._eval_expr(stmt.iter, env)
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
                if (
                    isinstance(stmt.target, ast.Name)
                    and stmt.target.id not in loop_written
                    and isinstance(iter_val, _SequenceVal)
                    and iter_val.items
                ):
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

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                with_loc = _node_loc(self.filename, stmt)
                for witem in stmt.items:
                    self._visit_expr_for_side_effects(witem.context_expr, env)
                    if witem.optional_vars is not None:
                        assign_target(witem.optional_vars, UNKNOWN_VAL, env, stmt_loc=with_loc)
                self.walk_stmts(stmt.body, env)
                continue

            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_w: Any = stmt
                match_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(match_stmt_w.subject, env)
                pre_env = dict(env)
                branch_envs: list[dict[str, AbstractVal]] = []
                for case in match_stmt_w.cases:
                    c_env = dict(pre_env)
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    for pname in pat_names:
                        c_env[pname] = _UnknownVal(
                            reason="match_pattern_binding",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.ASSIGNMENT,
                                location=match_loc,
                                expression=pname,
                                detail=f"Variable '{pname}' bound by 'match' pattern at line {match_loc.line}.",
                                output="unresolved",
                                reason_code="match_pattern_binding",
                            ),
                        )
                    if case.guard is not None:
                        self._visit_expr_for_side_effects(case.guard, c_env)
                    self.walk_stmts(case.body, c_env)
                    branch_envs.append(c_env)
                if not any(_is_irrefutable_match_case(c) for c in match_stmt_w.cases):
                    branch_envs.append(pre_env)
                if branch_envs:
                    cur_env = branch_envs[0]
                    for b_env in branch_envs[1:]:
                        cur_env = join_envs(cur_env, b_env, join_loc=match_loc)
                    env.clear()
                    env.update(cur_env)
                continue

            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt_w: Any = stmt
                try_loc = _node_loc(self.filename, stmt)
                pre_env = dict(env)
                try_written = collect_assigned_and_mutated_names(try_stmt_w.body)
                try_env = dict(pre_env)
                self.walk_stmts(try_stmt_w.body, try_env)
                if try_stmt_w.orelse:
                    self.walk_stmts(try_stmt_w.orelse, try_env)
                branch_envs = [try_env]
                for h in try_stmt_w.handlers:
                    h_env = dict(pre_env)
                    for wname in try_written:
                        prev = h_env.get(wname)
                        prev_prov = extract_prov(prev) if prev is not None else None
                        h_env[wname] = _UnknownVal(
                            reason="try_except_kill",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                                location=try_loc,
                                expression=wname,
                                detail=f"Variable '{wname}' may or may not have been modified before exception at line {try_loc.line}.",
                                output="unresolved",
                                reason_code="try_except_kill",
                                inputs=(prev_prov,) if prev_prov is not None else (),
                            ),
                        )
                    if h.name:
                        h_env[h.name] = UNKNOWN_VAL
                    self.walk_stmts(h.body, h_env)
                    branch_envs.append(h_env)
                cur_env = branch_envs[0]
                for b_env in branch_envs[1:]:
                    cur_env = join_envs(cur_env, b_env, join_loc=try_loc)
                env.clear()
                env.update(cur_env)
                if try_stmt_w.finalbody:
                    self.walk_stmts(try_stmt_w.finalbody, env)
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
            fn_env: dict[str, AbstractVal] = {}
            self.active_functions.add(fname)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(fname)

    # ------------------------------------------------------------------
    # Interprocedural call-graph & summary-based dataflow engine
    # ------------------------------------------------------------------

    def _collect_immutable_module_consts(self, tree: ast.Module) -> None:
        """Collect module-level constants safely readable by intra-module functions."""
        if self.module_info is not None:
            if not self.module_info.const_candidates:
                self._immutable_module_consts = {}
                if self.shared_module_consts is not None and self.module_id:
                    self.shared_module_consts[self.module_id] = {}
                return
            candidates = self.module_info.const_candidates
            const_env: dict[str, AbstractVal] = {}
            consts: dict[str, AbstractVal] = {}
            for stmt in tree.body:
                target_name: Optional[str] = None
                val_node: Optional[ast.expr] = None
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                    target_name = stmt.targets[0].id
                    val_node = stmt.value
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                    target_name = stmt.target.id
                    val_node = stmt.value
                if target_name is None or val_node is None or target_name not in candidates:
                    continue
                val = eval_python_expr(
                    val_node,
                    const_env,
                    self.content_aliases,
                    self.collection_aliases,
                    self.filename,
                    self.token_index_fn,
                    name_resolver=self._name_resolver if self.project_res is not None else None,
                    attr_resolver=self._attr_resolver if self.project_res is not None else None,
                )
                if isinstance(val, (_ContentVal, _ScalarVal, _SequenceVal, _DictVal)):
                    stmt_loc = _node_loc(self.filename, stmt)
                    prev_prov = extract_prov(val)
                    rhs_text = _fast_expr_str(val_node)
                    step = ExplanationStep(
                        kind=ProvenanceKind.ASSIGNMENT,
                        location=stmt_loc,
                        expression=f"{target_name} = {rhs_text}",
                        detail=f"Module constant '{target_name} = {rhs_text}' -> {_val_output_summary(val)}.",
                        output=_val_output_summary(val),
                        reason_code="module_constant",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    )
                    wrapped = _with_prov(val, step)
                    const_env[target_name] = wrapped
                    consts[target_name] = wrapped
            self._immutable_module_consts = consts
            if self.shared_module_consts is not None and self.module_id:
                self.shared_module_consts[self.module_id] = consts
            return

        assign_counts: dict[str, int] = {}
        non_simple_writes: set[str] = set()
        fn_names: set[str] = set()

        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef):
                fn_names.add(stmt.name)
                for inner in ast.walk(stmt):
                    if isinstance(inner, ast.Global):
                        non_simple_writes.update(inner.names)
                continue
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                # rhs may still mutate another container via method call
                for inner in ast.walk(stmt.value):
                    if (
                        isinstance(inner, ast.Call)
                        and isinstance(inner.func, ast.Attribute)
                        and isinstance(inner.func.value, ast.Name)
                        and inner.func.attr in _MUTATING_METHODS
                    ):
                        non_simple_writes.add(inner.func.value.id)
                continue
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                tname = stmt.target.id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                continue
            non_simple_writes.update(collect_assigned_and_mutated_names([stmt]))

        const_env = {}
        consts = {}
        for stmt in tree.body:
            target_name = None
            val_node = None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target_name = stmt.targets[0].id
                val_node = stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                target_name = stmt.target.id
                val_node = stmt.value
            if target_name is None or val_node is None:
                continue
            if (
                assign_counts.get(target_name, 0) != 1
                or target_name in non_simple_writes
                or target_name in fn_names
            ):
                continue
            val = eval_python_expr(
                val_node,
                const_env,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
                self.token_index_fn,
                name_resolver=self._name_resolver if self.project_res is not None else None,
                attr_resolver=self._attr_resolver if self.project_res is not None else None,
            )
            if isinstance(val, (_ContentVal, _ScalarVal, _SequenceVal, _DictVal)):
                stmt_loc = _node_loc(self.filename, stmt)
                prev_prov = extract_prov(val)
                rhs_text = _fast_expr_str(val_node)
                step = ExplanationStep(
                    kind=ProvenanceKind.ASSIGNMENT,
                    location=stmt_loc,
                    expression=f"{target_name} = {rhs_text}",
                    detail=f"Module constant '{target_name} = {rhs_text}' -> {_val_output_summary(val)}.",
                    output=_val_output_summary(val),
                    reason_code="module_constant",
                    inputs=(prev_prov,) if prev_prov is not None else (),
                )
                wrapped = _with_prov(val, step)
                const_env[target_name] = wrapped
                consts[target_name] = wrapped
        self._immutable_module_consts = consts
        if self.shared_module_consts is not None and self.module_id:
            self.shared_module_consts[self.module_id] = consts

    @staticmethod
    def _contains_bottom(val: AbstractVal) -> bool:
        if isinstance(val, _BottomVal):
            return True
        if isinstance(val, _SummaryBranchVal):
            return any(_PythonDataflowWalker._contains_bottom(o) for o in val.options)
        if isinstance(val, _SequenceVal):
            return any(_PythonDataflowWalker._contains_bottom(i) for i in val.items)
        if isinstance(val, _DictVal):
            return any(_PythonDataflowWalker._contains_bottom(v) for _k, v in val.entries)
        return False

    @staticmethod
    def _widen_bottom(val: AbstractVal, reason: str) -> AbstractVal:
        if isinstance(val, _BottomVal):
            return _UnknownVal(reason=reason, prov=val.prov)
        if isinstance(val, _SummaryBranchVal):
            new_opts = tuple(_PythonDataflowWalker._widen_bottom(o, reason) for o in val.options)
            if any(isinstance(o, _UnknownVal) for o in new_opts):
                return _UnknownVal(reason=reason, prov=val.prov)
            return _SummaryBranchVal(new_opts, join_loc=val.join_loc, var_name=val.var_name, prov=val.prov)
        if isinstance(val, _SequenceVal):
            return _SequenceVal(
                tuple(_PythonDataflowWalker._widen_bottom(i, reason) for i in val.items),
                val.kind,
                prov=val.prov,
            )
        if isinstance(val, _DictVal):
            return _DictVal(
                tuple((k, _PythonDataflowWalker._widen_bottom(v, reason)) for k, v in val.entries),
                prov=val.prov,
            )
        return val

    def _instantiate_val(
        self,
        val: AbstractVal,
        arg_vals: Sequence[AbstractVal],
        arg_provs: Sequence[Optional[ExplanationStep]],
        call_loc: ContentReferenceLocation,
        callee_name: str,
        *,
        _depth: int = 0,
    ) -> AbstractVal:
        if _depth > 32:
            return _UnknownVal(reason="recursion_depth_limit")
        if isinstance(val, _BottomVal):
            return val
        if isinstance(val, _ParamVal):
            pidx = val.param_idx
            concrete = arg_vals[pidx] if 0 <= pidx < len(arg_vals) else UNKNOWN_VAL
            rewired = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(concrete),
            )
            if rewired is not None:
                return _with_prov(concrete, rewired)
            return concrete
        if isinstance(val, _SummaryBranchVal):
            inst_opts = [
                self._instantiate_val(
                    opt,
                    arg_vals,
                    arg_provs,
                    call_loc,
                    callee_name,
                    _depth=_depth + 1,
                )
                for opt in val.options
            ]
            joined = inst_opts[0]
            for nxt in inst_opts[1:]:
                joined = join_values(
                    joined,
                    nxt,
                    join_loc=val.join_loc or call_loc,
                    var_name=val.var_name or f"{callee_name}()",
                )
            if isinstance(joined, _BottomVal):
                return joined
            rewired_branch = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(joined),
            )
            if (
                rewired_branch is not None
                and rewired_branch.kind == ProvenanceKind.FUNCTION_RETURN
            ):
                joined_prov = extract_prov(joined)
                return _with_prov(
                    joined,
                    ExplanationStep(
                        kind=ProvenanceKind.FUNCTION_RETURN,
                        location=rewired_branch.location,
                        expression=rewired_branch.expression,
                        detail=rewired_branch.detail,
                        output=_val_output_summary(joined),
                        reason_code=rewired_branch.reason_code,
                        inputs=(joined_prov,) if joined_prov is not None else (),
                    ),
                )
            return joined
        if isinstance(val, _SequenceVal):
            items = tuple(
                self._instantiate_val(i, arg_vals, arg_provs, call_loc, callee_name, _depth=_depth + 1)
                for i in val.items
            )
            rewired_seq = _bind_param_prov(val.prov, arg_provs)
            return _SequenceVal(items, val.kind, prov=rewired_seq)
        if isinstance(val, _DictVal):
            entries = tuple(
                (k, self._instantiate_val(v, arg_vals, arg_provs, call_loc, callee_name, _depth=_depth + 1))
                for k, v in val.entries
            )
            rewired_dict = _bind_param_prov(val.prov, arg_provs)
            return _DictVal(entries, prov=rewired_dict)
        if val.prov is not None:
            rewired_leaf = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(val),
            )
            if rewired_leaf is not None and rewired_leaf is not val.prov:
                return _with_prov(val, rewired_leaf)
        return val

    def _bind_call_args(
        self,
        summary: _FunctionSummary,
        node: ast.Call,
        env: dict[str, AbstractVal],
        call_loc: ContentReferenceLocation,
        *,
        import_binding: Optional[_ResolvedBinding] = None,
    ) -> tuple[list[AbstractVal], list[Optional[ExplanationStep]]]:
        n_params = len(summary.param_names)
        bound: list[Optional[AbstractVal]] = [None] * n_params
        has_unpacking = any(isinstance(a, ast.Starred) for a in node.args) or any(
            kw.arg is None for kw in node.keywords
        )

        def _with_import_step(
            raw_prov: Optional[ExplanationStep],
            target_label: str,
            out_desc: str,
        ) -> tuple[ExplanationStep, ...]:
            if import_binding is None:
                return (raw_prov,) if raw_prov is not None else ()
            imp_step = ExplanationStep(
                kind=ProvenanceKind.IMPORT_BINDING,
                location=import_binding.import_loc or call_loc,
                expression=import_binding.import_expr or f"{import_binding.target_module}.{target_label}",
                detail=(
                    f"Resolved '{_unparse_expr(node.func)}' via import to "
                    f"'{import_binding.target_module}:{import_binding.target_symbol or target_label}'."
                ),
                output=out_desc,
                reason_code="import_binding",
                inputs=(raw_prov,) if raw_prov is not None else (),
            )
            return (imp_step,)

        if has_unpacking:
            arg_vals: list[AbstractVal] = []
            arg_provs: list[Optional[ExplanationStep]] = []
            for pname in summary.param_names:
                step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}(*{pname})",
                    detail=f"Unpacked arguments (*args/**kwargs) leave '{pname}' of '{summary.name}' unresolved.",
                    output="unresolved",
                    reason_code="dynamic_call_unpacking",
                    inputs=_with_import_step(None, summary.name, "unresolved"),
                )
                arg_vals.append(_UnknownVal(reason="dynamic_call_unpacking", prov=step))
                arg_provs.append(step)
            return arg_vals, arg_provs

        for idx, arg in enumerate(node.args):
            if idx >= n_params:
                break
            pname = summary.param_names[idx]
            av = self._eval_expr(arg, env)
            av_prov = extract_prov(av)
            out_sum = _val_output_summary(av)
            prop_step = ExplanationStep(
                kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                location=call_loc,
                expression=f"{summary.name}({pname}={_unparse_expr(arg)})",
                detail=(
                    f"Propagated argument {idx} ('{_unparse_expr(arg)}') "
                    f"to parameter '{pname}' of '{summary.name}'."
                ),
                output=out_sum,
                reason_code="argument_propagation",
                inputs=_with_import_step(av_prov, summary.name, out_sum),
            )
            wrapped = _with_prov(av, prop_step)
            bound[idx] = wrapped

        param_index_by_name = {pname: idx for idx, pname in enumerate(summary.param_names)}
        for kw in node.keywords:
            if kw.arg is not None and kw.arg in param_index_by_name:
                idx = param_index_by_name[kw.arg]
                av = self._eval_expr(kw.value, env)
                av_prov = extract_prov(av)
                out_sum = _val_output_summary(av)
                prop_step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}({kw.arg}={_unparse_expr(kw.value)})",
                    detail=f"Propagated keyword argument '{kw.arg}' to '{summary.name}'.",
                    output=out_sum,
                    reason_code="argument_propagation",
                    inputs=_with_import_step(av_prov, summary.name, out_sum),
                )
                bound[idx] = _with_prov(av, prop_step)

        out_vals: list[AbstractVal] = []
        out_provs: list[Optional[ExplanationStep]] = []
        for idx in range(n_params):
            val = bound[idx]
            if val is None:
                default_v = summary.default_vals[idx] if idx < len(summary.default_vals) else None
                if default_v is not None:
                    val = default_v
                else:
                    pname = summary.param_names[idx]
                    val = _UnknownVal(
                        reason="missing_argument",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                            location=call_loc,
                            expression=f"{summary.name}({pname}=<missing>)",
                            detail=f"Parameter '{pname}' not provided at call to '{summary.name}'.",
                            output="unresolved",
                            reason_code="missing_argument",
                        ),
                    )
            out_vals.append(val)
            out_provs.append(extract_prov(val))
        return out_vals, out_provs

    def _emit_function_statics_once(self, canonical_key: str) -> None:
        if canonical_key in self._emitted_functions:
            return
        summary = self.summaries.get(canonical_key)
        if summary is None:
            return
        self._emitted_functions.add(canonical_key)
        for cdef, loc in summary.static_content_refs:
            self._emit_content(cdef, loc)
        for token, reason, message, loc, cands in summary.static_unknowns:
            self._emit_unknown(
                token=token, reason=reason, message=message, loc=loc, candidates=cands
            )
        for rec in summary.static_inferences:
            self._emit_inference(rec)
        if self.project_res is not None:
            for callee_key in self.project_res.call_edges_by_caller.get(canonical_key, ()):
                if callee_key not in self._emitted_functions:
                    self._emit_function_statics_once(callee_key)
        elif self.call_graph is not None:
            for edge in self.call_graph.edges:
                if (
                    edge.caller == canonical_key
                    and edge.resolved
                    and edge.kind == "call"
                    and edge.callee not in self._emitted_functions
                ):
                    self._emit_function_statics_once(edge.callee)

    def _resolve_interprocedural_call(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
        *,
        canonical_key: Optional[str] = None,
        import_binding: Optional[_ResolvedBinding] = None,
        eval_only: bool = False,
    ) -> AbstractVal:
        func_name = _call_name(node.func) or _unparse_expr(node.func)
        ckey = canonical_key or func_name
        if ckey not in self.summaries:
            return UNKNOWN_VAL
        summary = self.summaries[ckey]
        callee_mod = import_binding.target_module if import_binding is not None else self.module_id
        call_loc = _node_loc(self.filename, node, opcode=func_name)

        if not eval_only:
            self.called_functions.add(ckey)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

        arg_vals, arg_provs = self._bind_call_args(
            summary,
            node,
            env,
            call_loc,
            import_binding=import_binding,
        )
        inst_ret = self._instantiate_val(
            summary.return_val,
            arg_vals,
            arg_provs,
            call_loc,
            summary.name,
        )
        if isinstance(inst_ret, _BottomVal):
            ret_val: AbstractVal = inst_ret
        else:
            ret_prov = extract_prov(inst_ret)
            ret_inputs: tuple[ExplanationStep, ...] = (ret_prov,) if ret_prov is not None else ()
            if import_binding is not None:
                imp_ret_step = ExplanationStep(
                    kind=ProvenanceKind.IMPORT_BINDING,
                    location=import_binding.import_loc or call_loc,
                    expression=import_binding.import_expr or func_name,
                    detail=(
                        f"Resolved '{func_name}()' via import from "
                        f"'{callee_mod}:{summary.name}'."
                    ),
                    output=_val_output_summary(inst_ret),
                    reason_code="import_binding",
                    inputs=ret_inputs,
                )
                ret_inputs = (imp_ret_step,)
            call_expr_str = _unparse_expr(node)
            ret_call_step = ExplanationStep(
                kind=ProvenanceKind.CALL_RETURN,
                location=call_loc,
                expression=call_expr_str,
                detail=f"Call '{call_expr_str}' returned {_val_output_summary(inst_ret)} from '{summary.name}()'.",
                output=_val_output_summary(inst_ret),
                reason_code="interprocedural_call_return",
                inputs=ret_inputs,
            )
            ret_val = _with_prov(inst_ret, ret_call_step)

        if not eval_only:
            if self._summarizing_fn is None:
                self._emit_function_statics_once(ckey)
            for sink in summary.param_sinks:
                inst_sink_val = self._instantiate_val(
                    sink.arg_val,
                    arg_vals,
                    arg_provs,
                    call_loc,
                    summary.name,
                )
                if isinstance(inst_sink_val, _BottomVal):
                    continue
                if self._summarizing_fn is not None and _depends_on_params(inst_sink_val):
                    nested_sink = _ParamSink(
                        opcode=sink.opcode,
                        arg_expr=sink.arg_expr,
                        arg_val=inst_sink_val,
                        allowed=sink.allowed,
                        loc=sink.loc,
                        is_direct_lookup=sink.is_direct_lookup,
                    )
                    if not any(
                        prev.opcode == nested_sink.opcode
                        and prev.loc == nested_sink.loc
                        and _same_semantic_value(prev.arg_val, nested_sink.arg_val)
                        for prev in self._summary_param_sinks
                    ):
                        self._summary_param_sinks.append(nested_sink)
                elif self._summarizing_fn is not None:
                    self._apply_resolved_value_at_loc(
                        sink.loc,
                        sink.arg_expr,
                        inst_sink_val,
                        sink.allowed,
                        sink.opcode,
                        skip_add_content_on_match=sink.is_direct_lookup,
                    )
                else:
                    sink_key = (
                        sink.opcode,
                        sink.loc.filename,
                        sink.loc.line,
                        sink.loc.column,
                        call_loc.filename,
                        call_loc.line,
                        call_loc.column,
                        _val_output_summary(inst_sink_val),
                    )
                    if sink_key not in self._emitted_sinks:
                        self._emitted_sinks.add(sink_key)
                        self._apply_resolved_value_at_loc(
                            sink.loc,
                            sink.arg_expr,
                            inst_sink_val,
                            sink.allowed,
                            sink.opcode,
                            skip_add_content_on_match=sink.is_direct_lookup,
                        )

            if callee_mod == self.module_id:
                for gname in summary.global_writes:
                    env[gname] = _UnknownVal(
                        reason="global_mutation",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=call_loc,
                            expression=gname,
                            detail=f"Global variable '{gname}' may be modified by '{summary.name}()'.",
                            output="unresolved",
                            reason_code="global_mutation",
                        ),
                    )
            self._last_call_vals[id(node)] = ret_val
        return ret_val

    def _walk_stmts_flow(
        self,
        stmts: Sequence[ast.stmt],
        env: dict[str, AbstractVal],
        return_vals: Optional[list[AbstractVal]] = None,
        *,
        is_module_top: bool = False,
    ) -> bool:
        """Walk statements with early-return control flow; return True if control falls through."""
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if is_module_top and isinstance(stmt, ast.FunctionDef):
                    continue
                # Nested closure/local function: shadows outer names and is scanned once conservatively
                self._kill_nonlocals_in_nested(stmt, env)
                self._local_shadow_names.add(stmt.name)
                ckey = (getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0))
                if ckey not in self._visited_closures:
                    self._visited_closures.add(ckey)
                    saved_sum_fn = self._summarizing_fn
                    saved_shadows = set(self._local_shadow_names)
                    try:
                        self._summarizing_fn = None
                        closure_params = {
                            a.arg for a in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs)
                        }
                        self._local_shadow_names = saved_shadows | closure_params | collect_assigned_and_mutated_names(stmt.body)
                        closure_env: dict[str, AbstractVal] = {}
                        self._walk_stmts_flow(stmt.body, closure_env, None, is_module_top=False)
                    finally:
                        self._summarizing_fn = saved_sum_fn
                        self._local_shadow_names = saved_shadows
                continue

            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                if self.module_info is not None:
                    skey = (getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0))
                    for b in self.module_info.stmt_imports.get(skey, ()):
                        self._flow_imports[b.local_name] = b
                        self._dynamic_shadowed.discard(b.local_name)
                        env.pop(b.local_name, None)
                    for ptup, pb in self.module_info.stmt_prefix_imports.get(skey, {}).items():
                        self._flow_prefixes[ptup] = pb
                        self._dynamic_shadowed.discard(ptup[0])
                    for uname in self.module_info.stmt_unbound_names.get(skey, ()):
                        self._flow_imports.pop(uname, None)
                        self._dynamic_shadowed.add(uname)
                        env.pop(uname, None)
                continue

            if isinstance(stmt, ast.Return):
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                if return_vals is not None:
                    loc = _node_loc(self.filename, stmt, opcode="return")
                    if stmt.value is not None:
                        rv = self._eval_expr(stmt.value, env)
                        if isinstance(rv, _BottomVal):
                            return_vals.append(rv)
                        else:
                            rv_prov = extract_prov(rv)
                            ret_step = ExplanationStep(
                                kind=ProvenanceKind.FUNCTION_RETURN,
                                location=loc,
                                expression=f"return {_unparse_expr(stmt.value)}",
                                detail=f"Function '{self._summarizing_fn}' returns {_val_output_summary(rv)}.",
                                output=_val_output_summary(rv),
                                reason_code="function_return",
                                inputs=(rv_prov,) if rv_prov is not None else (),
                            )
                            return_vals.append(_with_prov(rv, ret_step))
                    else:
                        return_vals.append(
                            _UnknownVal(
                                reason="none_return",
                                prov=ExplanationStep(
                                    kind=ProvenanceKind.FUNCTION_RETURN,
                                    location=loc,
                                    expression="return",
                                    detail=f"Function '{self._summarizing_fn}' returns None.",
                                    output="unresolved",
                                    reason_code="none_return",
                                ),
                            )
                        )
                return False

            if isinstance(stmt, ast.Raise):
                for child in ast.iter_child_nodes(stmt):
                    self._visit_expr_for_side_effects(child, env)
                return False

            if isinstance(stmt, ast.Assign):
                self._visit_expr_for_side_effects(stmt.value, env)
                rhs_val = self._eval_expr(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                wn: set[str] = set()
                for target in stmt.targets:
                    assign_target(target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                    if is_module_top or self.module_info is not None:
                        _collect_target_names_fast(target, wn)
                for name_w in wn:
                    self._flow_imports.pop(name_w, None)
                    if is_module_top:
                        self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.AnnAssign):
                stmt_loc = _node_loc(self.filename, stmt)
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = self._eval_expr(stmt.value, env)
                    assign_target(stmt.target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
                if is_module_top or self.module_info is not None:
                    wn = set()
                    _collect_target_names_fast(stmt.target, wn)
                    for name_w in wn:
                        self._flow_imports.pop(name_w, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(name_w)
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
                if is_module_top or self.module_info is not None:
                    wn = set()
                    _collect_target_names_fast(stmt.target, wn)
                    for name_w in wn:
                        self._flow_imports.pop(name_w, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.Delete):
                stmt_loc = _node_loc(self.filename, stmt)
                wn = set()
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
                    if is_module_top or self.module_info is not None:
                        _collect_target_names_fast(target, wn)
                for name_w in wn:
                    self._flow_imports.pop(name_w, None)
                    if is_module_top:
                        self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.If):
                self._visit_expr_for_side_effects(stmt.test, env)
                static_cond = (
                    _classify_if_test(stmt.test, self.module_info.type_checking_names)
                    if self.module_info is not None
                    else None
                )
                if static_cond is True:
                    if not self._walk_stmts_flow(stmt.body, env, return_vals, is_module_top=is_module_top):
                        return False
                    continue
                if static_cond is False:
                    if not self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=is_module_top):
                        return False
                    continue

                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)

                then_env = dict(env)
                then_falls = self._walk_stmts_flow(
                    stmt.body, then_env, return_vals, is_module_top=is_module_top
                )
                then_imp = dict(self._flow_imports)
                then_pref = dict(self._flow_prefixes)
                then_shad = set(self._dynamic_shadowed)

                self._flow_imports = dict(saved_flow_imp)
                self._flow_prefixes = dict(saved_flow_pref)
                self._dynamic_shadowed = set(saved_dyn_shad)
                else_env = dict(env)
                else_falls = self._walk_stmts_flow(
                    stmt.orelse, else_env, return_vals, is_module_top=is_module_top
                )
                else_imp = dict(self._flow_imports)
                else_pref = dict(self._flow_prefixes)
                else_shad = set(self._dynamic_shadowed)

                falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                if then_falls:
                    falling.append((then_env, then_imp, then_pref, then_shad))
                if else_falls:
                    falling.append((else_env, else_imp, else_pref, else_shad))
                if not self._apply_merged_branches(falling, env, _node_loc(self.filename, stmt)):
                    return False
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
                self._walk_stmts_flow(stmt.body, loop_env, return_vals, is_module_top=False)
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
                    self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=False)
                continue

            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                loop_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(stmt.iter, env)
                iter_val = self._eval_expr(stmt.iter, env)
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
                if (
                    isinstance(stmt.target, ast.Name)
                    and stmt.target.id not in loop_written
                    and isinstance(iter_val, _SequenceVal)
                    and iter_val.items
                ):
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
                self._walk_stmts_flow(stmt.body, loop_env, return_vals, is_module_top=False)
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
                    self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=False)
                continue

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                with_loc = _node_loc(self.filename, stmt)
                for witem in stmt.items:
                    self._visit_expr_for_side_effects(witem.context_expr, env)
                    if witem.optional_vars is not None:
                        assign_target(witem.optional_vars, UNKNOWN_VAL, env, stmt_loc=with_loc)
                        if is_module_top or self.module_info is not None:
                            wn = set()
                            _collect_target_names_fast(witem.optional_vars, wn)
                            for name_w in wn:
                                self._flow_imports.pop(name_w, None)
                                if is_module_top:
                                    self._dynamic_shadowed.add(name_w)
                if not self._walk_stmts_flow(stmt.body, env, return_vals, is_module_top=is_module_top):
                    return False
                continue

            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_f: Any = stmt
                match_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(match_stmt_f.subject, env)
                pre_env = dict(env)
                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)
                match_falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                for case in match_stmt_f.cases:
                    self._flow_imports = dict(saved_flow_imp)
                    self._flow_prefixes = dict(saved_flow_pref)
                    self._dynamic_shadowed = set(saved_dyn_shad)
                    c_env = dict(pre_env)
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    for pname in pat_names:
                        c_env[pname] = _UnknownVal(
                            reason="match_pattern_binding",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.ASSIGNMENT,
                                location=match_loc,
                                expression=pname,
                                detail=f"Variable '{pname}' bound by 'match' pattern at line {match_loc.line}.",
                                output="unresolved",
                                reason_code="match_pattern_binding",
                            ),
                        )
                        self._flow_imports.pop(pname, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(pname)
                    if case.guard is not None:
                        self._visit_expr_for_side_effects(case.guard, c_env)
                    if self._walk_stmts_flow(case.body, c_env, return_vals, is_module_top=is_module_top):
                        match_falling.append(
                            (c_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                        )
                if not any(_is_irrefutable_match_case(c) for c in match_stmt_f.cases):
                    match_falling.append((pre_env, saved_flow_imp, saved_flow_pref, saved_dyn_shad))
                if not self._apply_merged_branches(match_falling, env, match_loc):
                    return False
                continue

            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt_f: Any = stmt
                try_loc = _node_loc(self.filename, stmt)
                pre_env = dict(env)
                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)
                try_written = collect_assigned_and_mutated_names(try_stmt_f.body)

                try_env = dict(pre_env)
                try_falls = self._walk_stmts_flow(
                    try_stmt_f.body, try_env, return_vals, is_module_top=is_module_top
                )
                if try_falls and try_stmt_f.orelse:
                    try_falls = self._walk_stmts_flow(
                        try_stmt_f.orelse, try_env, return_vals, is_module_top=is_module_top
                    )
                try_falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                if try_falls:
                    try_falling.append(
                        (try_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                    )

                for h in try_stmt_f.handlers:
                    self._flow_imports = dict(saved_flow_imp)
                    self._flow_prefixes = dict(saved_flow_pref)
                    self._dynamic_shadowed = set(saved_dyn_shad)
                    h_env = dict(pre_env)
                    for wname in try_written:
                        prev = h_env.get(wname)
                        prev_prov = extract_prov(prev) if prev is not None else None
                        h_env[wname] = _UnknownVal(
                            reason="try_except_kill",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                                location=try_loc,
                                expression=wname,
                                detail=f"Variable '{wname}' may or may not have been modified before exception at line {try_loc.line}.",
                                output="unresolved",
                                reason_code="try_except_kill",
                                inputs=(prev_prov,) if prev_prov is not None else (),
                            ),
                        )
                        self._flow_imports.pop(wname, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(wname)
                    if h.name:
                        h_env[h.name] = UNKNOWN_VAL
                        self._flow_imports.pop(h.name, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(h.name)
                    if self._walk_stmts_flow(h.body, h_env, return_vals, is_module_top=is_module_top):
                        try_falling.append(
                            (h_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                        )

                merged_falls = self._apply_merged_branches(try_falling, env, try_loc)
                if try_stmt_f.finalbody:
                    if merged_falls:
                        if not self._walk_stmts_flow(try_stmt_f.finalbody, env, return_vals, is_module_top=is_module_top):
                            return False
                    else:
                        fin_env = dict(pre_env)
                        all_written = try_written | collect_assigned_and_mutated_names(
                            [s for h in try_stmt_f.handlers for s in h.body]
                        )
                        for wname in all_written:
                            fin_env[wname] = UNKNOWN_VAL
                            self._flow_imports.pop(wname, None)
                        self._walk_stmts_flow(try_stmt_f.finalbody, fin_env, return_vals, is_module_top=is_module_top)
                        return False
                elif not merged_falls:
                    return False
                continue

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    if not self._walk_stmts_flow([child], env, return_vals, is_module_top=is_module_top):
                        return False
                else:
                    self._visit_expr_for_side_effects(child, env)
        return True

    def _summarize_single_function(
        self,
        fname: str,
        fn_def: ast.FunctionDef,
        *,
        is_recursive: bool,
        iteration: int = 1,
    ) -> _FunctionSummary:
        param_nodes = [*fn_def.args.posonlyargs, *fn_def.args.args]
        param_names = tuple(a.arg for a in param_nodes)
        if self.module_info is not None and fname in self.module_info.fn_assigned_map:
            global_writes: set[str] = set(self.module_info.fn_globals_map.get(fname, frozenset()))
            local_assigned: set[str] = set(self.module_info.fn_assigned_map[fname]) | global_writes
            fn_imp_names: frozenset[str] = self.module_info.fn_local_import_names_map.get(fname, frozenset())
        else:
            local_assigned = collect_assigned_and_mutated_names(fn_def.body)
            fn_imp_names = frozenset()
            global_writes = set()
            for inner in ast.walk(fn_def):
                if isinstance(inner, ast.Global):
                    global_writes.update(inner.names)

        # Evaluate defaults with immutable module constants (never exposing caller dynamic vars)
        n_defaults = len(fn_def.args.defaults)
        default_vals: list[Optional[AbstractVal]] = [None] * len(param_names)
        if n_defaults > 0:
            offset = len(param_names) - n_defaults
            for i, d_node in enumerate(fn_def.args.defaults):
                default_vals[offset + i] = self._eval_expr(d_node, self._immutable_module_consts)

        fn_loc = _node_loc(self.filename, fn_def, opcode=fname)
        fn_env: dict[str, AbstractVal] = {
            k: v
            for k, v in self._immutable_module_consts.items()
            if k not in param_names and k not in local_assigned and k not in fn_imp_names
        }
        for idx, pname in enumerate(param_names):
            fn_env[pname] = _ParamVal(
                param_idx=idx,
                param_name=pname,
                prov=ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=fn_loc,
                    expression=pname,
                    detail=f"Formal parameter '{pname}' of '{fname}'.",
                    output=f"param:{pname}",
                    reason_code=f"__param__:{idx}",
                ),
            )
        if fn_def.args.vararg is not None:
            fn_env[fn_def.args.vararg.arg] = UNKNOWN_VAL
        if fn_def.args.kwarg is not None:
            fn_env[fn_def.args.kwarg.arg] = UNKNOWN_VAL
        for kwarg_node in fn_def.args.kwonlyargs:
            fn_env[kwarg_node.arg] = UNKNOWN_VAL

        collector = _SummaryCollectorAcc()
        saved_acc = self.acc
        saved_sum_fn = self._summarizing_fn
        saved_param_sinks = self._summary_param_sinks
        saved_shadows = self._local_shadow_names
        saved_local_imports = self._active_local_imports
        saved_dyn_shadows = self._dynamic_shadowed
        saved_flow_imp = self._flow_imports
        saved_flow_pref = self._flow_prefixes
        return_vals: list[AbstractVal] = []

        try:
            self.acc = collector
            self._summarizing_fn = fname
            self._summary_param_sinks = []
            self._dynamic_shadowed = set()
            self._active_local_imports = (
                self.module_info.local_import_scopes.get(fname)
                if self.module_info is not None
                else None
            )
            self._local_shadow_names = set(param_names) | local_assigned | {
                a.arg for a in fn_def.args.kwonlyargs
            }
            if fn_def.args.vararg is not None:
                self._local_shadow_names.add(fn_def.args.vararg.arg)
            if fn_def.args.kwarg is not None:
                self._local_shadow_names.add(fn_def.args.kwarg.arg)
            if self.module_info is not None:
                self._flow_imports = {
                    k: v
                    for k, v in self.module_info.name_bindings.items()
                    if k not in self.module_info.rebound_names
                    and k not in self._local_shadow_names
                    and k not in fn_imp_names
                }
                self._flow_prefixes = {
                    k: v
                    for k, v in self.module_info.prefix_bindings.items()
                    if k[0] not in self.module_info.rebound_names
                    and k[0] not in self._local_shadow_names
                    and k[0] not in fn_imp_names
                }
            else:
                self._flow_imports = {}
                self._flow_prefixes = {}

            has_fallthrough = self._walk_stmts_flow(
                fn_def.body,
                fn_env,
                return_vals,
                is_module_top=False,
            )

            if return_vals:
                ret_val = return_vals[0]
                for nxt in return_vals[1:]:
                    ret_val = join_values(
                        ret_val,
                        nxt,
                        join_loc=fn_loc,
                        var_name=f"{fname}()",
                    )
                if has_fallthrough:
                    ret_val = join_values(
                        ret_val,
                        _UnknownVal(
                            reason="implicit_none_return",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.FUNCTION_RETURN,
                                location=fn_loc,
                                expression=f"def {fname}(...)",
                                detail=f"Control flow in '{fname}' can fall through without returning a value.",
                                output="unresolved",
                                reason_code="implicit_none_return",
                            ),
                        ),
                        join_loc=fn_loc,
                        var_name=f"{fname}()",
                    )
            else:
                ret_val = _UnknownVal(
                    reason="no_return",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.FUNCTION_RETURN,
                        location=fn_loc,
                        expression=f"def {fname}(...)",
                        detail=f"Function '{fname}' does not return a content value.",
                        output="unresolved",
                        reason_code="no_return",
                    ),
                )

            return _FunctionSummary(
                name=fname,
                param_names=param_names,
                default_vals=tuple(default_vals),
                has_vararg=fn_def.args.vararg is not None,
                has_kwarg=fn_def.args.kwarg is not None,
                global_writes=tuple(sorted(global_writes)),
                is_recursive=is_recursive,
                return_val=ret_val,
                param_sinks=tuple(self._summary_param_sinks),
                static_content_refs=tuple(collector.content_refs),
                static_unknowns=tuple(collector.unknowns),
                static_inferences=tuple(collector.inferences),
                iteration_count=iteration,
            )
        finally:
            self.acc = saved_acc
            self._summarizing_fn = saved_sum_fn
            self._summary_param_sinks = saved_param_sinks
            self._local_shadow_names = saved_shadows
            self._active_local_imports = saved_local_imports
            self._dynamic_shadowed = saved_dyn_shadows
            self._flow_imports = saved_flow_imp
            self._flow_prefixes = saved_flow_pref

    def _summarize_scc(
        self,
        scc: tuple[str, ...],
        recursive_set: set[str],
    ) -> int:
        is_rec_scc = len(scc) > 1 or any(fname in recursive_set for fname in scc)
        for fname in scc:
            fn_def = self.functions[fname]
            param_names = tuple(a.arg for a in (*fn_def.args.posonlyargs, *fn_def.args.args))
            self.summaries[fname] = _FunctionSummary(
                name=fname,
                param_names=param_names,
                default_vals=(None,) * len(param_names),
                has_vararg=fn_def.args.vararg is not None,
                has_kwarg=fn_def.args.kwarg is not None,
                global_writes=(),
                is_recursive=is_rec_scc,
                return_val=BOTTOM_VAL,
                param_sinks=(),
                static_content_refs=(),
                static_unknowns=(),
                static_inferences=(),
                iteration_count=0,
            )

        max_iters = _MAX_SCC_ITERATIONS if is_rec_scc else 1
        iters_done = 0
        converged = not is_rec_scc

        for it in range(1, max_iters + 1):
            iters_done = it
            changed = False
            for fname in scc:
                prev = self.summaries[fname]
                new_sum = self._summarize_single_function(
                    fname,
                    self.functions[fname],
                    is_recursive=is_rec_scc,
                    iteration=it,
                )
                self.summaries[fname] = new_sum
                if is_rec_scc and (
                    not _same_semantic_value(prev.return_val, new_sum.return_val)
                    or len(prev.param_sinks) != len(new_sum.param_sinks)
                    or any(
                        ps.opcode != ns.opcode
                        or ps.loc != ns.loc
                        or not _same_semantic_value(ps.arg_val, ns.arg_val)
                        for ps, ns in zip(prev.param_sinks, new_sum.param_sinks)
                    )
                ):
                    changed = True
            if is_rec_scc and not changed:
                converged = True
                break

        if is_rec_scc:
            widen_reason = "non_terminating_recursion" if converged else "recursion_iteration_limit"
            for fname in scc:
                cur = self.summaries[fname]
                widen_ret = (
                    self._widen_bottom(cur.return_val, widen_reason)
                    if (not converged or self._contains_bottom(cur.return_val))
                    else cur.return_val
                )
                if not converged and _depends_on_params(widen_ret):
                    widen_ret = _UnknownVal(reason=widen_reason, prov=extract_prov(widen_ret))
                widen_sinks: list[_ParamSink] = []
                for s in cur.param_sinks:
                    sval = (
                        self._widen_bottom(s.arg_val, widen_reason)
                        if (not converged or self._contains_bottom(s.arg_val))
                        else s.arg_val
                    )
                    if not converged and _depends_on_params(sval):
                        sval = _UnknownVal(reason=widen_reason, prov=extract_prov(sval))
                    widen_sinks.append(
                        _ParamSink(
                            opcode=s.opcode,
                            arg_expr=s.arg_expr,
                            arg_val=sval,
                            allowed=s.allowed,
                            loc=s.loc,
                            is_direct_lookup=s.is_direct_lookup,
                        )
                    )
                self.summaries[fname] = _FunctionSummary(
                    name=cur.name,
                    param_names=cur.param_names,
                    default_vals=cur.default_vals,
                    has_vararg=cur.has_vararg,
                    has_kwarg=cur.has_kwarg,
                    global_writes=cur.global_writes,
                    is_recursive=cur.is_recursive,
                    return_val=widen_ret,
                    param_sinks=tuple(widen_sinks),
                    static_content_refs=cur.static_content_refs,
                    static_unknowns=cur.static_unknowns,
                    static_inferences=cur.static_inferences,
                    iteration_count=iters_done,
                )
        return iters_done

    def run_interprocedural(self, tree: ast.Module) -> InterproceduralStats:
        """Build call graph, compute bottom-up SCC summaries, and analyze module."""
        cg = build_call_graph(tree)
        self.call_graph = cg

        fn_defs: dict[str, ast.FunctionDef] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name in cg.functions:
                fn_defs[stmt.name] = stmt
        self.functions = fn_defs

        self._collect_immutable_module_consts(tree)

        recursive_set = set(cg.recursive_functions)
        total_iterations = 0
        for scc in cg.sccs:
            if all(fname in fn_defs for fname in scc):
                total_iterations += self._summarize_scc(scc, recursive_set)

        env: dict[str, AbstractVal] = {}
        self._walk_stmts_flow(tree.body, env, return_vals=None, is_module_top=True)

        # Emit static refs and parameter-sink diagnostics for uncalled module functions
        for fname in cg.functions:
            self._emit_function_statics_once(fname)
            if fname not in self.called_functions:
                summary = self.summaries[fname]
                fn_loc = _node_loc(self.filename, fn_defs[fname], opcode=fname)
                uncalled_args: list[AbstractVal] = []
                uncalled_provs: list[Optional[ExplanationStep]] = []
                for idx, pname in enumerate(summary.param_names):
                    default_v = summary.default_vals[idx] if idx < len(summary.default_vals) else None
                    if default_v is not None:
                        uncalled_args.append(default_v)
                        uncalled_provs.append(extract_prov(default_v))
                    else:
                        u_step = ExplanationStep(
                            kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                            location=fn_loc,
                            expression=pname,
                            detail=f"Uncalled function '{fname}' parameter '{pname}' has no known caller argument.",
                            output="unresolved",
                            reason_code="uninitialized",
                        )
                        uncalled_args.append(_UnknownVal(reason="uninitialized", prov=u_step))
                        uncalled_provs.append(u_step)
                for sink in summary.param_sinks:
                    inst_v = self._instantiate_val(
                        sink.arg_val,
                        uncalled_args,
                        uncalled_provs,
                        fn_loc,
                        fname,
                    )
                    if not isinstance(inst_v, _BottomVal) and sink.allowed is not None:
                        self._apply_resolved_value_at_loc(
                            sink.loc,
                            sink.arg_expr,
                            inst_v,
                            sink.allowed,
                            sink.opcode,
                            skip_add_content_on_match=sink.is_direct_lookup,
                        )

        node_names: set[str] = set(cg.functions)
        for edge in cg.edges:
            node_names.add(edge.caller)
            node_names.add(edge.callee)
        resolved_edges = sum(1 for e in cg.edges if e.resolved)
        stats = InterproceduralStats(
            function_count=len(cg.functions),
            summary_count=len(self.summaries),
            call_graph_nodes=len(node_names),
            call_graph_edges=len(cg.edges),
            resolved_edges=resolved_edges,
            unresolved_edges=len(cg.edges) - resolved_edges,
            recursive_functions=len(cg.recursive_functions),
            scc_count=len(cg.sccs),
            total_iterations=total_iterations,
        )
        self._interproc_stats = stats
        if hasattr(self.acc, "interprocedural_stats"):
            self.acc.interprocedural_stats = stats
        return stats


def analyze_python_with_dataflow(
    tree: ast.Module,
    filename: str,
    acc: Any,
    *,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
    interprocedural: bool = False,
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
        interprocedural=interprocedural,
    )
    if interprocedural:
        walker.run_interprocedural(tree)
    else:
        env: dict[str, AbstractVal] = {}
        walker.walk_stmts(tree.body, env)
        walker.analyze_uncalled_functions()


def compute_project_dependency_fingerprints(
    resolution: _ProjectModuleResolution,
    hashes_by_rel: Mapping[str, str],
) -> dict[str, tuple[str, set[str]]]:
    """Compute dependency-aware cache fingerprints per file from resolved & unresolved edges.

    Each file's fingerprint depends ONLY on:
    - Its own content hash and unresolved/missing/external import specs.
    - All modules transitively reachable via its forward imports/calls.
    - All transitive caller modules whose call chains can reach this module
      (plus their forward transitive closures, which can feed cross-module sinks).
    - Exact dependency graph edges & unresolved specs within that affecting subgraph.
    Unrelated modules keep completely disjoint fingerprints and hit cache.
    """
    forward_cache: dict[str, set[str]] = {}
    caller_cache: dict[str, set[str]] = {}

    def _forward(start_mod: str) -> set[str]:
        if start_mod in forward_cache:
            return forward_cache[start_mod]
        visited: set[str] = {start_mod}
        queue: list[str] = [start_mod]
        while queue:
            cur = queue.pop()
            for nxt in resolution.resolved_import_deps.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        forward_cache[start_mod] = visited
        return visited

    def _caller_closure(start_mod: str) -> set[str]:
        if start_mod in caller_cache:
            return caller_cache[start_mod]
        visited: set[str] = set()
        queue: list[str] = list(resolution.incoming_callers.get(start_mod, ()))
        while queue:
            cur = queue.pop()
            if cur not in visited:
                visited.add(cur)
                for nxt in resolution.incoming_callers.get(cur, ()):
                    if nxt not in visited:
                        queue.append(nxt)
        caller_cache[start_mod] = visited
        return visited

    # Precompute static per-module metadata chunks once for O(1) lookup per fingerprint
    dm_meta: dict[str, str] = {}
    dm_deps: dict[str, str] = {}
    dm_callers_list: dict[str, tuple[str, ...]] = {}
    dm_unres: dict[str, tuple[str, ...]] = {}
    for dm, dinfo in resolution.modules_by_id.items():
        drel = dinfo.rel_path
        dm_meta[dm] = f"M:{dm}:{drel}:{hashes_by_rel.get(drel, '')}"
        deps = resolution.resolved_import_deps.get(dm)
        dm_deps[dm] = f"D:{dm}:{','.join(sorted(deps))}" if deps else ""
        callers = resolution.incoming_callers.get(dm)
        dm_callers_list[dm] = tuple(sorted(callers)) if callers else ()
        specs = resolution.missing_import_specs.get(dm)
        dm_unres[dm] = tuple(f"U:{dm}:{ts}:{rs}" for ts, rs in specs) if specs else ()

    out: dict[str, tuple[str, set[str]]] = {}
    sinks_set = resolution.modules_with_sinks
    for mid, info in resolution.modules_by_id.items():
        if mid in sinks_set:
            affecting: set[str] = set(_forward(mid))
            for caller_mod in _caller_closure(mid):
                affecting.update(_forward(caller_mod))
        else:
            affecting = _forward(mid)
        parts: list[str] = []
        affecting_rels: set[str] = set()
        for dm in sorted(affecting):
            dm_info = resolution.modules_by_id.get(dm)
            if dm_info is None:
                continue
            affecting_rels.add(dm_info.rel_path)
            parts.append(dm_meta[dm])
            d_str = dm_deps[dm]
            if d_str:
                parts.append(d_str)
            c_tup = dm_callers_list[dm]
            if c_tup:
                c_filt = [c for c in c_tup if c in affecting]
                if c_filt:
                    parts.append(f"C:{dm}:{','.join(c_filt)}")
            u_tup = dm_unres[dm]
            if u_tup:
                parts.extend(u_tup)
        digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
        out[info.rel_path] = (digest, affecting_rels)
    return out


def get_interprocedural_active_modules(
    resolution: _ProjectModuleResolution,
    target_modules: Optional[set[str]] = None,
) -> tuple[set[str], set[str]]:
    """Return ``(walk_mods, active_mods)`` for dirty/target modules via transitive closures."""
    all_mods = set(resolution.modules_by_id.keys())
    target_mods = set(target_modules) if target_modules is not None else set(all_mods)

    walk_mods: set[str] = set(target_mods)
    w_queue: list[str] = [m for m in target_mods if m in resolution.modules_with_sinks]
    while w_queue:
        cur = w_queue.pop()
        for caller_m in resolution.incoming_callers.get(cur, ()):
            if caller_m in all_mods and caller_m not in walk_mods:
                walk_mods.add(caller_m)
                w_queue.append(caller_m)

    active_mods: set[str] = set(walk_mods)
    queue: list[str] = list(active_mods)
    while queue:
        cur = queue.pop()
        for nxt in resolution.resolved_import_deps.get(cur, ()):
            if nxt in all_mods and nxt not in active_mods:
                active_mods.add(nxt)
                queue.append(nxt)
    return walk_mods, active_mods


def analyze_python_project_interprocedural(
    resolution: _ProjectModuleResolution,
    acc_by_rel: Mapping[str, Any],
    *,
    target_modules: Optional[set[str]] = None,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
) -> InterproceduralStats:
    """Run cross-module SCC-based interprocedural analysis over resolved project ASTs."""
    non_content = set(non_content_tokens)
    target_mods = (
        set(target_modules)
        if target_modules is not None
        else set(resolution.modules_by_id.keys())
    )
    walk_mods, active_mods = get_interprocedural_active_modules(resolution, target_mods)

    shared_summaries: dict[str, _FunctionSummary] = {}
    shared_walkers: dict[str, _PythonDataflowWalker] = {}
    shared_module_consts: dict[str, dict[str, AbstractVal]] = {}
    shared_called: set[str] = set()
    shared_emitted_functions: set[str] = set()
    shared_emitted_sinks: set[tuple[Any, ...]] = set()
    accs_by_file: dict[str, Any] = {
        resolution.modules_by_id[m].rel_path: acc_by_rel[resolution.modules_by_id[m].rel_path]
        for m in target_mods
        if m in resolution.modules_by_id and resolution.modules_by_id[m].rel_path in acc_by_rel
    }

    for mid in sorted(active_mods):
        info = resolution.modules_by_id[mid]
        assert info.tree is not None, f"AST tree not attached for active module {mid}"
        content_aliases, collection_aliases = scan_python_content_imports(info.tree)
        mod_acc = accs_by_file.get(info.rel_path) or _SummaryCollectorAcc()
        walker = _PythonDataflowWalker(
            filename=info.rel_path,
            content_aliases=content_aliases,
            collection_aliases=collection_aliases,
            acc=mod_acc,
            token_index_fn=token_index_fn,
            non_content_tokens=non_content,
            interprocedural=True,
            module_id=mid,
            module_info=info,
            project_res=resolution,
            shared_summaries=shared_summaries,
            shared_walkers=shared_walkers,
            shared_module_consts=shared_module_consts,
            shared_called=shared_called,
            shared_emitted_functions=shared_emitted_functions,
            shared_emitted_sinks=shared_emitted_sinks,
            accs_by_file=accs_by_file,
        )
        walker.functions = dict(info.unique_fns)
        walker._flow_imports = {
            k: v
            for k, v in info.name_bindings.items()
            if k not in info.rebound_names
        }
        walker._flow_prefixes = {
            k: v
            for k, v in info.prefix_bindings.items()
            if k[0] not in info.rebound_names
        }
        shared_walkers[mid] = walker

    # Resolve immutable module constants bottom-up in topological dependency order
    topo_consts: list[str] = []
    seen_t: set[str] = set()

    def _visit_const_mod(m: str) -> None:
        if m in seen_t or m not in active_mods:
            return
        seen_t.add(m)
        for dep_m in sorted(resolution.resolved_import_deps.get(m, ())):
            _visit_const_mod(dep_m)
        if resolution.modules_by_id[m].const_candidates:
            topo_consts.append(m)

    for m in sorted(active_mods):
        _visit_const_mod(m)

    if topo_consts:
        max_const_passes = max(3, len(topo_consts) + 1)
        changed_mods: set[str] = set(topo_consts)
        for p_idx in range(max_const_passes):
            next_changed: set[str] = set()
            for mid in topo_consts:
                if p_idx > 0 and not any(
                    d in changed_mods for d in resolution.resolved_import_deps.get(mid, ())
                ):
                    continue
                info = resolution.modules_by_id[mid]
                assert info.tree is not None
                prev_vals = {
                    k: _val_output_summary(v)
                    for k, v in shared_module_consts.get(mid, {}).items()
                }
                shared_walkers[mid]._collect_immutable_module_consts(info.tree)
                new_vals = {
                    k: _val_output_summary(v)
                    for k, v in shared_module_consts.get(mid, {}).items()
                }
                if new_vals != prev_vals:
                    next_changed.add(mid)
            if not next_changed:
                break
            changed_mods = next_changed

    # Bottom-up SCC summarization across modules
    cg = resolution.call_graph
    recursive_set = set(cg.recursive_functions)
    total_iterations = 0
    for scc in cg.sccs:
        scc_mods = [
            resolution.fn_key_to_loc[ckey]
            for ckey in scc
            if ckey in resolution.fn_key_to_loc
        ]
        if not scc_mods or not any(m in active_mods for m, _fn in scc_mods):
            continue
        is_rec_scc = len(scc) > 1 or any(ckey in recursive_set for ckey in scc)
        for ckey in scc:
            mod_id, fname = resolution.fn_key_to_loc[ckey]
            fn_def = resolution.modules_by_id[mod_id].unique_fns[fname]
            param_names = tuple(a.arg for a in (*fn_def.args.posonlyargs, *fn_def.args.args))
            shared_summaries[ckey] = _FunctionSummary(
                name=fname,
                param_names=param_names,
                default_vals=(None,) * len(param_names),
                has_vararg=fn_def.args.vararg is not None,
                has_kwarg=fn_def.args.kwarg is not None,
                global_writes=(),
                is_recursive=is_rec_scc,
                return_val=BOTTOM_VAL,
                param_sinks=(),
                static_content_refs=(),
                static_unknowns=(),
                static_inferences=(),
                iteration_count=0,
            )

        max_iters = _MAX_SCC_ITERATIONS if is_rec_scc else 1
        iters_done = 0
        converged = not is_rec_scc
        for it in range(1, max_iters + 1):
            iters_done = it
            changed = False
            for ckey in scc:
                mod_id, fname = resolution.fn_key_to_loc[ckey]
                prev = shared_summaries[ckey]
                fn_def = resolution.modules_by_id[mod_id].unique_fns[fname]
                new_sum = shared_walkers[mod_id]._summarize_single_function(
                    fname,
                    fn_def,
                    is_recursive=is_rec_scc,
                    iteration=it,
                )
                shared_summaries[ckey] = new_sum
                if is_rec_scc and (
                    not _same_semantic_value(prev.return_val, new_sum.return_val)
                    or len(prev.param_sinks) != len(new_sum.param_sinks)
                    or any(
                        ps.opcode != ns.opcode
                        or ps.loc != ns.loc
                        or not _same_semantic_value(ps.arg_val, ns.arg_val)
                        for ps, ns in zip(prev.param_sinks, new_sum.param_sinks)
                    )
                ):
                    changed = True
            if is_rec_scc and not changed:
                converged = True
                break
        total_iterations += iters_done

        if is_rec_scc:
            widen_reason = "non_terminating_recursion" if converged else "recursion_iteration_limit"
            for ckey in scc:
                cur_sum = shared_summaries[ckey]
                widen_ret = (
                    _PythonDataflowWalker._widen_bottom(cur_sum.return_val, widen_reason)
                    if (not converged or _PythonDataflowWalker._contains_bottom(cur_sum.return_val))
                    else cur_sum.return_val
                )
                if not converged and _depends_on_params(widen_ret):
                    widen_ret = _UnknownVal(reason=widen_reason, prov=extract_prov(widen_ret))
                widen_sinks: list[_ParamSink] = []
                for s in cur_sum.param_sinks:
                    sval = (
                        _PythonDataflowWalker._widen_bottom(s.arg_val, widen_reason)
                        if (not converged or _PythonDataflowWalker._contains_bottom(s.arg_val))
                        else s.arg_val
                    )
                    if not converged and _depends_on_params(sval):
                        sval = _UnknownVal(reason=widen_reason, prov=extract_prov(sval))
                    widen_sinks.append(
                        _ParamSink(
                            opcode=s.opcode,
                            arg_expr=s.arg_expr,
                            arg_val=sval,
                            allowed=s.allowed,
                            loc=s.loc,
                            is_direct_lookup=s.is_direct_lookup,
                        )
                    )
                shared_summaries[ckey] = _FunctionSummary(
                    name=cur_sum.name,
                    param_names=cur_sum.param_names,
                    default_vals=cur_sum.default_vals,
                    has_vararg=cur_sum.has_vararg,
                    has_kwarg=cur_sum.has_kwarg,
                    global_writes=cur_sum.global_writes,
                    is_recursive=cur_sum.is_recursive,
                    return_val=widen_ret,
                    param_sinks=tuple(widen_sinks),
                    static_content_refs=cur_sum.static_content_refs,
                    static_unknowns=cur_sum.static_unknowns,
                    static_inferences=cur_sum.static_inferences,
                    iteration_count=iters_done,
                )

    # Walk module top-level bodies (targets + callers of targets)
    for mid in sorted(walk_mods):
        walker = shared_walkers[mid]
        info = resolution.modules_by_id[mid]
        assert info.tree is not None
        walker._dynamic_shadowed = set()
        walker._flow_imports = {}
        walker._flow_prefixes = {}
        walker._in_module_top_level = True
        try:
            env: dict[str, AbstractVal] = {}
            walker._walk_stmts_flow(info.tree.body, env, return_vals=None, is_module_top=True)
        finally:
            walker._in_module_top_level = False

    # Emit static refs & uncalled-function sink diagnostics for target modules
    for ckey, (mid, fname) in resolution.fn_key_to_loc.items():
        if mid not in walk_mods or mid not in shared_walkers:
            continue
        walker = shared_walkers[mid]
        walker._emit_function_statics_once(ckey)
        if mid in target_mods and ckey not in shared_called:
            summary = shared_summaries[ckey]
            fn_def = resolution.modules_by_id[mid].unique_fns[fname]
            fn_loc = _node_loc(walker.filename, fn_def, opcode=fname)
            uncalled_args: list[AbstractVal] = []
            uncalled_provs: list[Optional[ExplanationStep]] = []
            for idx, pname in enumerate(summary.param_names):
                default_v = summary.default_vals[idx] if idx < len(summary.default_vals) else None
                if default_v is not None:
                    uncalled_args.append(default_v)
                    uncalled_provs.append(extract_prov(default_v))
                else:
                    u_step = ExplanationStep(
                        kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                        location=fn_loc,
                        expression=pname,
                        detail=f"Uncalled function '{fname}' parameter '{pname}' has no known caller argument.",
                        output="unresolved",
                        reason_code="uninitialized",
                    )
                    uncalled_args.append(_UnknownVal(reason="uninitialized", prov=u_step))
                    uncalled_provs.append(u_step)
            for sink in summary.param_sinks:
                inst_v = walker._instantiate_val(
                    sink.arg_val,
                    uncalled_args,
                    uncalled_provs,
                    fn_loc,
                    fname,
                )
                if not isinstance(inst_v, _BottomVal) and sink.allowed is not None:
                    walker._apply_resolved_value_at_loc(
                        sink.loc,
                        sink.arg_expr,
                        inst_v,
                        sink.allowed,
                        sink.opcode,
                        skip_add_content_on_match=sink.is_direct_lookup,
                    )

    node_names: set[str] = set(cg.functions) | set(cg.modules)
    for edge in cg.edges:
        node_names.add(edge.caller)
        node_names.add(edge.callee)
    resolved_edges = sum(1 for e in cg.edges if e.resolved)
    cross_edges = sum(
        1
        for e in cg.edges
        if e.resolved and e.callee_module is not None and e.callee_module != e.caller_module
    )
    stats = InterproceduralStats(
        function_count=len(cg.functions),
        summary_count=len(shared_summaries),
        call_graph_nodes=len(node_names),
        call_graph_edges=len(cg.edges),
        resolved_edges=resolved_edges,
        unresolved_edges=len(cg.edges) - resolved_edges,
        recursive_functions=len(cg.recursive_functions),
        scc_count=len(cg.sccs),
        total_iterations=total_iterations,
        module_count=len(resolution.modules_by_id),
        import_edges=len(cg.import_edges),
        cross_module_edges=cross_edges,
    )
    for acc in accs_by_file.values():
        if hasattr(acc, "interprocedural_stats"):
            acc.interprocedural_stats = stats
    return stats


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
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """Run flow-sensitive `.mlog` content analysis with jump/loop awareness and provenance."""
    instructions = parse_mlog(source, filename=filename)
    if not instructions:
        return

    written_at: dict[int, set[str]] = {}
    for instr in instructions:
        written_at[instr.address] = set(get_instruction_dest_vars(instr))

    loop_kills: dict[int, tuple[set[str], ContentReferenceLocation]] = {}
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
        allowed: Optional[tuple[ContentType, ...]],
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
        cur_env: dict[str, AbstractVal],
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

    env: dict[str, AbstractVal] = {}
    pending_joins: dict[int, list[dict[str, AbstractVal]]] = {}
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
    "UNKNOWN_VAL",
    "AbstractVal",
    "AnalysisOptions",
    "CallEdge",
    "CallGraph",
    "ContentInferenceRecord",
    "ContentReferenceLocation",
    "ExplanationStep",
    "InferenceStatus",
    "InterproceduralStats",
    "ProvenanceKind",
    "_AmbiguousVal",
    "_BottomVal",
    "_ContentVal",
    "_DictVal",
    "_ParamVal",
    "_ScalarVal",
    "_SequenceVal",
    "_SummaryBranchVal",
    "_UnknownVal",
    "analyze_mlog_with_dataflow",
    "analyze_python_project_interprocedural",
    "analyze_python_with_dataflow",
    "assign_target",
    "build_call_graph",
    "build_project_call_graph",
    "collect_assigned_and_mutated_names",
    "compute_project_dependency_fingerprints",
    "eval_python_expr",
    "extract_prov",
    "join_envs",
    "join_values",
    "resolve_at_token_value",
    "resolve_lookup_by_id",
    "resolve_project_modules",
    "scan_python_content_imports",
]

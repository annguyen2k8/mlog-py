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


@dataclass(frozen=True)
class CallEdge:
    """Directed edge in a module-level static call graph."""

    caller: str
    callee: str
    line: int
    resolved: bool


@dataclass(frozen=True)
class CallGraph:
    """Static intra-module call graph with Tarjan SCC decomposition."""

    functions: Tuple[str, ...]
    edges: Tuple[CallEdge, ...]
    sccs: Tuple[Tuple[str, ...], ...]
    recursive_functions: Tuple[str, ...]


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

    options: Tuple["AbstractVal", ...]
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
    _BottomVal,
    _ParamVal,
    _SummaryBranchVal,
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
    if isinstance(val, _BottomVal):
        return _BottomVal(prov=prov)
    if isinstance(val, _ParamVal):
        return _ParamVal(val.param_idx, val.param_name, prov=prov)
    if isinstance(val, _SummaryBranchVal):
        return _SummaryBranchVal(val.options, join_loc=val.join_loc, var_name=val.var_name, prov=prov)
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
        opts: List[AbstractVal] = []
        for item in (v1, v2):
            if isinstance(item, _SummaryBranchVal):
                opts.extend(item.options)
            else:
                opts.append(item)
        deduped_opts: List[AbstractVal] = []
        for cand in opts:
            if not any(_same_semantic_value(cand, prev) for prev in deduped_opts):
                deduped_opts.append(cand)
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
    call_resolver: Optional[Callable[[ast.Call, Dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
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
        node.args[0],
        env,
        content_aliases,
        collection_aliases,
        filename,
        token_index_fn,
        call_resolver=call_resolver,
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
    call_resolver: Optional[Callable[[ast.Call, Dict[str, AbstractVal]], Optional[AbstractVal]]] = None,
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
            node.operand,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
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

    if isinstance(node, ast.IfExp):
        b_val = eval_python_expr(
            node.body,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
        )
        o_val = eval_python_expr(
            node.orelse,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
        )
        return join_values(b_val, o_val, join_loc=loc, var_name=expr_str)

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
                elt, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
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
                elt, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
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
                k_node, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
            )
            if not isinstance(k_val, _ScalarVal):
                return UNKNOWN_VAL
            v_val = eval_python_expr(
                v_node, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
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
            node.value, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
        )
        index_val = eval_python_expr(
            node.slice, env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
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
                node.args[0], env, content_aliases, collection_aliases, filename, token_index_fn, call_resolver=call_resolver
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
            node,
            env,
            content_aliases,
            collection_aliases,
            filename,
            token_index_fn,
            call_resolver=call_resolver,
        )
        if db_val is not None:
            return db_val
        if call_resolver is not None:
            resolved_call = call_resolver(node, env)
            if resolved_call is not None:
                return resolved_call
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


_MAX_SCC_ITERATIONS = 8


@dataclass(frozen=True)
class _ParamSink:
    """Content-typed call sink inside a function depending on parameters."""

    opcode: str
    arg_expr: str
    arg_val: AbstractVal
    allowed: Optional[Tuple[ContentType, ...]]
    loc: ContentReferenceLocation
    is_direct_lookup: bool = False


@dataclass(frozen=True)
class _FunctionSummary:
    """Reusable summary of a module-level function's content & return behavior."""

    name: str
    param_names: Tuple[str, ...]
    default_vals: Tuple[Optional[AbstractVal], ...]
    has_vararg: bool
    has_kwarg: bool
    global_writes: Tuple[str, ...]
    is_recursive: bool
    return_val: AbstractVal
    param_sinks: Tuple[_ParamSink, ...]
    static_content_refs: Tuple[Tuple[ContentDef, ContentReferenceLocation], ...]
    static_unknowns: Tuple[
        Tuple[str, str, str, ContentReferenceLocation, Tuple[ContentDef, ...]], ...
    ]
    static_inferences: Tuple[ContentInferenceRecord, ...]
    iteration_count: int = 1


class _SummaryCollectorAcc:
    """Local accumulator used while computing a function summary."""

    def __init__(self) -> None:
        self.content_refs: List[Tuple[ContentDef, ContentReferenceLocation]] = []
        self.unknowns: List[
            Tuple[str, str, str, ContentReferenceLocation, Tuple[ContentDef, ...]]
        ] = []
        self.inferences: List[ContentInferenceRecord] = []

    def add_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        self.content_refs.append((cdef, loc))

    def add_unknown(
        self,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: Tuple[ContentDef, ...] = (),
    ) -> None:
        self.unknowns.append((token, reason, message, loc, candidates))

    def add_inference(self, record: ContentInferenceRecord) -> None:
        self.inferences.append(record)


def _tarjan_sccs(
    nodes: Sequence[str],
    adj: Dict[str, Set[str]],
) -> Tuple[Tuple[Tuple[str, ...], ...], Set[str]]:
    """Return SCCs in bottom-up topological order and set of recursive function names."""
    index_counter = 0
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    stack: List[str] = []
    on_stack: Set[str] = set()
    sccs: List[Tuple[str, ...]] = []
    recursive: Set[str] = set()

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
                if lowlink[w] < lowlink[v]:
                    lowlink[v] = lowlink[w]
            elif w in on_stack:
                if indices[w] < lowlink[v]:
                    lowlink[v] = indices[w]

        if lowlink[v] == indices[v]:
            comp: List[str] = []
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
) -> List[ast.Call]:
    calls: List[ast.Call] = []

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
    fn_counts: Dict[str, int] = {}
    fn_defs: Dict[str, ast.FunctionDef] = {}
    rebound_names: Set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            fn_counts[stmt.name] = fn_counts.get(stmt.name, 0) + 1
            fn_defs[stmt.name] = stmt
        else:
            rebound_names.update(collect_assigned_and_mutated_names([stmt]))

    unique_fns: Dict[str, ast.FunctionDef] = {
        name: fdef
        for name, fdef in fn_defs.items()
        if fn_counts[name] == 1 and name not in rebound_names
    }
    fn_order = tuple(unique_fns.keys())
    adj: Dict[str, Set[str]] = {name: set() for name in fn_order}
    edges: List[CallEdge] = []

    def _scan_scope(caller_name: str, stmts: Sequence[ast.stmt], shadowed: Set[str]) -> None:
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

    mod_shadowed: Set[str] = set()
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


def _bind_param_prov(
    step: Optional[ExplanationStep],
    arg_provs: Sequence[Optional[ExplanationStep]],
    concrete_output: Optional[str] = None,
) -> Optional[ExplanationStep]:
    """Rewrite ``__param__:i`` placeholders inside a summary provenance DAG."""
    if step is None:
        return None
    memo: Dict[int, Optional[ExplanationStep]] = {}
    stack: List[Tuple[ExplanationStep, bool]] = [(step, False)]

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
            new_inps_list: List[ExplanationStep] = []
            changed = False
            for inp in cur.inputs:
                mapped = memo.get(id(inp))
                if mapped is not inp:
                    changed = True
                if mapped is not None:
                    new_inps_list.append(mapped)
            new_cands_list: List[Tuple[str, ExplanationStep]] = []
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
        content_aliases: Set[str],
        collection_aliases: Dict[str, str],
        acc: Any,
        token_index_fn: TokenIndexFn,
        non_content_tokens: Set[str],
        interprocedural: bool = False,
    ) -> None:
        self.filename = filename
        self.content_aliases = content_aliases
        self.collection_aliases = collection_aliases
        self.acc = acc
        self.token_index_fn = token_index_fn
        self.non_content_tokens = non_content_tokens
        self.interprocedural = interprocedural
        self.functions: Dict[str, ast.FunctionDef] = {}
        self.called_functions: Set[str] = set()
        self.active_functions: Set[str] = set()

        # Interprocedural call graph & summary state
        self.call_graph: Optional[CallGraph] = None
        self.summaries: Dict[str, _FunctionSummary] = {}
        self._emitted_functions: Set[str] = set()
        self._emitted_sinks: Set[Tuple[Any, ...]] = set()
        self._summarizing_fn: Optional[str] = None
        self._summary_param_sinks: List[_ParamSink] = []
        self._local_shadow_names: Set[str] = set()
        self._last_call_vals: Dict[int, AbstractVal] = {}
        self._immutable_module_consts: Dict[str, AbstractVal] = {}
        self._interproc_stats: Optional[InterproceduralStats] = None
        self._visited_closures: Set[Tuple[int, int]] = set()
        self._in_module_top_level: bool = False

    def _eval_expr(
        self,
        node: ast.AST,
        env: Dict[str, AbstractVal],
    ) -> AbstractVal:
        return eval_python_expr(
            node,
            env,
            self.content_aliases,
            self.collection_aliases,
            self.filename,
            self.token_index_fn,
            call_resolver=self._call_resolver if self.interprocedural else None,
        )

    def _call_resolver(
        self,
        node: ast.Call,
        env: Dict[str, AbstractVal],
    ) -> Optional[AbstractVal]:
        cached = self._last_call_vals.pop(id(node), None)
        if cached is not None:
            return cached
        func_name = _call_name(node.func)
        if (
            isinstance(node.func, ast.Name)
            and func_name is not None
            and func_name in self.summaries
            and func_name not in self._local_shadow_names
        ):
            return self._resolve_interprocedural_call(node, env, eval_only=True)
        return None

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
        allowed: Optional[Tuple[ContentType, ...]],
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

        # Interprocedural summary-based dispatch for resolved module calls
        if (
            self.interprocedural
            and isinstance(node.func, ast.Name)
            and func_name in self.summaries
            and func_name not in self._local_shadow_names
        ):
            self._resolve_interprocedural_call(node, env, eval_only=False)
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

            if isinstance(stmt, ast.For):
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

    # ------------------------------------------------------------------
    # Interprocedural call-graph & summary-based dataflow engine
    # ------------------------------------------------------------------

    def _collect_immutable_module_consts(self, tree: ast.Module) -> None:
        """Collect module-level constants safely readable by intra-module functions."""
        assign_counts: Dict[str, int] = {}
        non_simple_writes: Set[str] = set()
        fn_names: Set[str] = set()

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

        const_env: Dict[str, AbstractVal] = {}
        consts: Dict[str, AbstractVal] = {}
        for stmt in tree.body:
            target_name: Optional[str] = None
            val_node: Optional[ast.expr] = None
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
            )
            if isinstance(val, (_ContentVal, _ScalarVal, _SequenceVal, _DictVal)):
                stmt_loc = _node_loc(self.filename, stmt)
                prev_prov = extract_prov(val)
                rhs_text = _unparse_expr(val_node)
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
        env: Dict[str, AbstractVal],
        call_loc: ContentReferenceLocation,
    ) -> Tuple[List[AbstractVal], List[Optional[ExplanationStep]]]:
        n_params = len(summary.param_names)
        bound: List[Optional[AbstractVal]] = [None] * n_params
        has_unpacking = any(isinstance(a, ast.Starred) for a in node.args) or any(
            kw.arg is None for kw in node.keywords
        )

        if has_unpacking:
            arg_vals: List[AbstractVal] = []
            arg_provs: List[Optional[ExplanationStep]] = []
            for pname in summary.param_names:
                step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}(*{pname})",
                    detail=f"Unpacked arguments (*args/**kwargs) leave '{pname}' of '{summary.name}' unresolved.",
                    output="unresolved",
                    reason_code="dynamic_call_unpacking",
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
            prop_step = ExplanationStep(
                kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                location=call_loc,
                expression=f"{summary.name}({pname}={_unparse_expr(arg)})",
                detail=(
                    f"Propagated argument {idx} ('{_unparse_expr(arg)}') "
                    f"to parameter '{pname}' of '{summary.name}'."
                ),
                output=_val_output_summary(av),
                reason_code="argument_propagation",
                inputs=(av_prov,) if av_prov is not None else (),
            )
            wrapped = _with_prov(av, prop_step)
            bound[idx] = wrapped

        param_index_by_name = {pname: idx for idx, pname in enumerate(summary.param_names)}
        for kw in node.keywords:
            if kw.arg is not None and kw.arg in param_index_by_name:
                idx = param_index_by_name[kw.arg]
                av = self._eval_expr(kw.value, env)
                av_prov = extract_prov(av)
                prop_step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}({kw.arg}={_unparse_expr(kw.value)})",
                    detail=f"Propagated keyword argument '{kw.arg}' to '{summary.name}'.",
                    output=_val_output_summary(av),
                    reason_code="argument_propagation",
                    inputs=(av_prov,) if av_prov is not None else (),
                )
                bound[idx] = _with_prov(av, prop_step)

        out_vals: List[AbstractVal] = []
        out_provs: List[Optional[ExplanationStep]] = []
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

    def _emit_function_statics_once(self, fname: str) -> None:
        if fname in self._emitted_functions:
            return
        summary = self.summaries.get(fname)
        if summary is None:
            return
        self._emitted_functions.add(fname)
        for cdef, loc in summary.static_content_refs:
            self.acc.add_content(cdef, loc)
        for token, reason, message, loc, cands in summary.static_unknowns:
            self.acc.add_unknown(token=token, reason=reason, message=message, loc=loc, candidates=cands)
        for rec in summary.static_inferences:
            self.acc.add_inference(rec)
        if self.call_graph is not None:
            for edge in self.call_graph.edges:
                if edge.caller == fname and edge.resolved and edge.callee not in self._emitted_functions:
                    self._emit_function_statics_once(edge.callee)

    def _resolve_interprocedural_call(
        self,
        node: ast.Call,
        env: Dict[str, AbstractVal],
        *,
        eval_only: bool = False,
    ) -> AbstractVal:
        func_name = _call_name(node.func)
        if func_name is None or func_name not in self.summaries:
            return UNKNOWN_VAL
        summary = self.summaries[func_name]
        call_loc = _node_loc(self.filename, node, opcode=func_name)

        if not eval_only:
            self.called_functions.add(func_name)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

        arg_vals, arg_provs = self._bind_call_args(summary, node, env, call_loc)
        inst_ret = self._instantiate_val(
            summary.return_val,
            arg_vals,
            arg_provs,
            call_loc,
            func_name,
        )
        if isinstance(inst_ret, _BottomVal):
            ret_val: AbstractVal = inst_ret
        else:
            ret_prov = extract_prov(inst_ret)
            ret_call_step = ExplanationStep(
                kind=ProvenanceKind.CALL_RETURN,
                location=call_loc,
                expression=_unparse_expr(node),
                detail=f"Call '{_unparse_expr(node)}' returned {_val_output_summary(inst_ret)} from '{func_name}()'.",
                output=_val_output_summary(inst_ret),
                reason_code="interprocedural_call_return",
                inputs=(ret_prov,) if ret_prov is not None else (),
            )
            ret_val = _with_prov(inst_ret, ret_call_step)

        if not eval_only:
            if self._summarizing_fn is None:
                self._emit_function_statics_once(func_name)
            for sink in summary.param_sinks:
                inst_sink_val = self._instantiate_val(
                    sink.arg_val,
                    arg_vals,
                    arg_provs,
                    call_loc,
                    func_name,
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
                        sink.loc.line,
                        sink.loc.column,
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

            for gname in summary.global_writes:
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
            self._last_call_vals[id(node)] = ret_val
        return ret_val

    def _walk_stmts_flow(
        self,
        stmts: Sequence[ast.stmt],
        env: Dict[str, AbstractVal],
        return_vals: Optional[List[AbstractVal]] = None,
        *,
        is_module_top: bool = False,
    ) -> bool:
        """Walk statements with early-return control flow; return True if control falls through."""
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef):
                if is_module_top:
                    continue
                # Nested closure/local function: shadows outer names and is scanned once conservatively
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
                        closure_env: Dict[str, AbstractVal] = {}
                        self._walk_stmts_flow(stmt.body, closure_env, None, is_module_top=False)
                    finally:
                        self._summarizing_fn = saved_sum_fn
                        self._local_shadow_names = saved_shadows
                continue

            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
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
                then_falls = self._walk_stmts_flow(stmt.body, then_env, return_vals, is_module_top=False)
                else_falls = self._walk_stmts_flow(stmt.orelse, else_env, return_vals, is_module_top=False)
                if then_falls and else_falls:
                    merged = join_envs(then_env, else_env, join_loc=_node_loc(self.filename, stmt))
                    env.clear()
                    env.update(merged)
                    continue
                if then_falls:
                    env.clear()
                    env.update(then_env)
                    continue
                if else_falls:
                    env.clear()
                    env.update(else_env)
                    continue
                return False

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

            if isinstance(stmt, ast.For):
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

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    if not self._walk_stmts_flow([child], env, return_vals, is_module_top=False):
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
        local_assigned = collect_assigned_and_mutated_names(fn_def.body)

        # Evaluate defaults with immutable module constants (never exposing caller dynamic vars)
        n_defaults = len(fn_def.args.defaults)
        default_vals: List[Optional[AbstractVal]] = [None] * len(param_names)
        if n_defaults > 0:
            offset = len(param_names) - n_defaults
            for i, d_node in enumerate(fn_def.args.defaults):
                default_vals[offset + i] = self._eval_expr(d_node, self._immutable_module_consts)

        fn_loc = _node_loc(self.filename, fn_def, opcode=fname)
        fn_env: Dict[str, AbstractVal] = {
            k: v
            for k, v in self._immutable_module_consts.items()
            if k not in param_names and k not in local_assigned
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

        global_writes: Set[str] = set()
        for inner in ast.walk(fn_def):
            if isinstance(inner, ast.Global):
                global_writes.update(inner.names)

        collector = _SummaryCollectorAcc()
        saved_acc = self.acc
        saved_sum_fn = self._summarizing_fn
        saved_param_sinks = self._summary_param_sinks
        saved_shadows = self._local_shadow_names
        return_vals: List[AbstractVal] = []

        try:
            self.acc = collector
            self._summarizing_fn = fname
            self._summary_param_sinks = []
            self._local_shadow_names = set(param_names) | local_assigned | {
                a.arg for a in fn_def.args.kwonlyargs
            }
            if fn_def.args.vararg is not None:
                self._local_shadow_names.add(fn_def.args.vararg.arg)
            if fn_def.args.kwarg is not None:
                self._local_shadow_names.add(fn_def.args.kwarg.arg)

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

    def _summarize_scc(
        self,
        scc: Tuple[str, ...],
        recursive_set: Set[str],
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
                if is_rec_scc:
                    if not _same_semantic_value(prev.return_val, new_sum.return_val):
                        changed = True
                    elif len(prev.param_sinks) != len(new_sum.param_sinks) or any(
                        ps.opcode != ns.opcode
                        or ps.loc != ns.loc
                        or not _same_semantic_value(ps.arg_val, ns.arg_val)
                        for ps, ns in zip(prev.param_sinks, new_sum.param_sinks)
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
                widen_sinks: List[_ParamSink] = []
                for s in cur.param_sinks:
                    sval = (
                        self._widen_bottom(s.arg_val, widen_reason)
                        if (not converged or self._contains_bottom(s.arg_val))
                        else s.arg_val
                    )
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

        fn_defs: Dict[str, ast.FunctionDef] = {}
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

        env: Dict[str, AbstractVal] = {}
        self._walk_stmts_flow(tree.body, env, return_vals=None, is_module_top=True)

        # Emit static refs and parameter-sink diagnostics for uncalled module functions
        for fname in cg.functions:
            self._emit_function_statics_once(fname)
            if fname not in self.called_functions:
                summary = self.summaries[fname]
                fn_loc = _node_loc(self.filename, fn_defs[fname], opcode=fname)
                uncalled_args: List[AbstractVal] = []
                uncalled_provs: List[Optional[ExplanationStep]] = []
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

        node_names: Set[str] = set(cg.functions)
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
    non_content_tokens: Set[str] = frozenset(),  # type: ignore[assignment]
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
    "CallEdge",
    "CallGraph",
    "ContentInferenceRecord",
    "ContentReferenceLocation",
    "ExplanationStep",
    "InferenceStatus",
    "InterproceduralStats",
    "ProvenanceKind",
    "UNKNOWN_VAL",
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
    "analyze_python_with_dataflow",
    "assign_target",
    "build_call_graph",
    "collect_assigned_and_mutated_names",
    "eval_python_expr",
    "extract_prov",
    "join_envs",
    "join_values",
    "resolve_at_token_value",
    "resolve_lookup_by_id",
    "scan_python_content_imports",
]

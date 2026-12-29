"""Abstract value lattice, data models, and causal provenance helpers."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .content import ContentDef, ContentType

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
    address: int | None = None
    opcode: str | None = None
    context: str = ""
    end_line: int | None = None
    end_column: int | None = None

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
        instance: ContentInferenceRecord | None,
        owner: Any = None,
    ) -> ExplanationStep | None:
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
    resolved: ContentDef | None = None
    candidates: tuple[ContentDef, ...] = ()
    allowed_types: tuple[ContentType, ...] | None = None
    reason: str = ""
    provenance: ExplanationStep | None = None
    _lazy_provenance: tuple[Any, int] | None = field(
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
    callee_module: str | None = None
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

    prov: ExplanationStep | None = None


BOTTOM_VAL = _BottomVal()


@dataclass(frozen=True)
class _ParamVal:
    """Symbolic formal parameter placeholder inside a function summary."""

    param_idx: int
    param_name: str
    prov: ExplanationStep | None = None


@dataclass(frozen=True)
class _SummaryBranchVal:
    """Conditional join over parameter-dependent and/or concrete branches."""

    options: tuple[AbstractVal, ...]
    join_loc: ContentReferenceLocation | None = None
    var_name: str = ""
    prov: ExplanationStep | None = None


@dataclass(frozen=True)
class _UnknownVal:
    """Top/unknown lattice element (cannot be statically determined)."""

    reason: str = "unknown"
    prov: ExplanationStep | None = None


UNKNOWN_VAL = _UnknownVal()


@dataclass(frozen=True)
class _ContentVal:
    """Single statically proven ContentDef."""

    cdef: ContentDef
    prov: ExplanationStep | None = None


@dataclass(frozen=True)
class _AmbiguousVal:
    """Multiple statically known ContentDef candidates from control-flow merge."""

    candidates: tuple[ContentDef, ...]
    prov: ExplanationStep | None = None
    candidate_provs: tuple[tuple[ContentDef, ExplanationStep], ...] = ()


@dataclass(frozen=True)
class _ScalarVal:
    """Compile-time scalar constant (int, str, or bool)."""

    value: int | str | bool
    prov: ExplanationStep | None = None


@dataclass(frozen=True)
class _SequenceVal:
    """Immutable snapshot of a static tuple/list literal."""

    items: tuple[AbstractVal, ...]
    kind: str  # "tuple" or "list"
    prov: ExplanationStep | None = None


@dataclass(frozen=True)
class _DictVal:
    """Immutable snapshot of a static dict literal with scalar keys."""

    entries: tuple[tuple[int | str | bool, AbstractVal], ...]
    prov: ExplanationStep | None = None


AbstractVal = (
    _UnknownVal
    | _ContentVal
    | _AmbiguousVal
    | _ScalarVal
    | _SequenceVal
    | _DictVal
    | _BottomVal
    | _ParamVal
    | _SummaryBranchVal
)

TokenIndexFn = Callable[[], dict[str, tuple[ContentDef, ...]]]


def extract_prov(val: AbstractVal) -> ExplanationStep | None:
    """Return the provenance step attached to an AbstractVal, if any."""
    return val.prov


def _format_cdef(cdef: ContentDef) -> str:
    tok = f" ({cdef.mlog_token})" if cdef.mlog_token else ""
    return f"{cdef.content_type.value}:{cdef.name}{tok}"


def _with_prov(val: AbstractVal, prov: ExplanationStep | None) -> AbstractVal:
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
    join_loc: ContentReferenceLocation | None = None,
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

    defs1: tuple[ContentDef, ...] | None = None
    defs2: tuple[ContentDef, ...] | None = None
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
    join_loc: ContentReferenceLocation | None = None,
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


def _bind_param_prov(
    step: ExplanationStep | None,
    arg_provs: Sequence[ExplanationStep | None],
    concrete_output: str | None = None,
) -> ExplanationStep | None:
    """Rewrite ``__param__:i`` placeholders inside a summary provenance DAG."""
    if step is None:
        return None
    memo: dict[int, ExplanationStep | None] = {}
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

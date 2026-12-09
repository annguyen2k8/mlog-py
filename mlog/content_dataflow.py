"""Flow-sensitive static dataflow engine for Mindustry content inference.

This module performs pure-AST / pure-IR static analysis without executing,
evaluating, or importing analyzed Python code. It tracks direct content
assignments, alias chains, reassignments respecting lexical order and scope,
static literal tuples/lists/dicts, and deterministic integer/string lookups.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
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
class AnalysisOptions:
    """Configuration options for static content dependency analysis and validation."""

    dataflow: bool = False


class InferenceStatus(str, Enum):
    """Confidence classification for static content dataflow inference."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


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

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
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


# ---------------------------------------------------------------------------
# Abstract value lattice
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _UnknownVal:
    """Top/unknown lattice element (cannot be statically determined)."""

    reason: str = "unknown"


UNKNOWN_VAL = _UnknownVal()


@dataclass(frozen=True)
class _ContentVal:
    """Single statically proven ContentDef."""

    cdef: ContentDef


@dataclass(frozen=True)
class _AmbiguousVal:
    """Multiple statically known ContentDef candidates from control-flow merge."""

    candidates: Tuple[ContentDef, ...]


@dataclass(frozen=True)
class _ScalarVal:
    """Compile-time scalar constant (int, str, or bool)."""

    value: Union[int, str, bool]


@dataclass(frozen=True)
class _SequenceVal:
    """Immutable snapshot of a static tuple/list literal."""

    items: Tuple["AbstractVal", ...]
    kind: str  # "tuple" or "list"


@dataclass(frozen=True)
class _DictVal:
    """Immutable snapshot of a static dict literal with scalar keys."""

    entries: Tuple[Tuple[Union[int, str, bool], "AbstractVal"], ...]


AbstractVal = Union[
    _UnknownVal,
    _ContentVal,
    _AmbiguousVal,
    _ScalarVal,
    _SequenceVal,
    _DictVal,
]

TokenIndexFn = Callable[[], Dict[str, Tuple[ContentDef, ...]]]


def _dedup_defs(defs: Iterable[ContentDef]) -> Tuple[ContentDef, ...]:
    by_key: Dict[Tuple[ContentType, str], ContentDef] = {}
    for d in defs:
        by_key[(d.content_type, d.name)] = d
    return tuple(
        by_key[k]
        for k in sorted(by_key.keys(), key=lambda item: (item[0].value, item[1]))
    )


def join_values(v1: AbstractVal, v2: AbstractVal) -> AbstractVal:
    """Join two abstract values at a control-flow merge point."""
    if v1 == v2:
        return v1
    if isinstance(v1, _UnknownVal) or isinstance(v2, _UnknownVal):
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
            return _ContentVal(merged[0])
        return _AmbiguousVal(merged)

    return UNKNOWN_VAL


def join_envs(
    env1: Dict[str, AbstractVal],
    env2: Dict[str, AbstractVal],
) -> Dict[str, AbstractVal]:
    """Pointwise join of two variable environments."""
    all_keys = set(env1.keys()) | set(env2.keys())
    merged: Dict[str, AbstractVal] = {}
    for k in all_keys:
        val = join_values(env1.get(k, UNKNOWN_VAL), env2.get(k, UNKNOWN_VAL))
        if not isinstance(val, _UnknownVal):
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
) -> AbstractVal:
    """Resolve an ``@...`` token string into a ContentVal, AmbiguousVal, or ScalarVal."""
    if not token.startswith("@"):
        return _ScalarVal(token)
    matches = token_index_fn().get(token, ())
    if len(matches) == 1:
        return _ContentVal(matches[0])
    if len(matches) > 1:
        return _AmbiguousVal(_dedup_defs(matches))
    return _ScalarVal(token)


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

    arg_val = eval_python_expr(
        node.args[0], env, content_aliases, collection_aliases, filename, token_index_fn
    )
    if not isinstance(arg_val, _ScalarVal):
        return _UnknownVal(reason="dynamic_lookup_arg")

    if len(rest) == 0:
        if method in ("get", "require") and isinstance(arg_val.value, str):
            found = _content_db.get(arg_val.value)
            return _ContentVal(found) if found is not None else _UnknownVal(reason="lookup_not_found")
        if method == "by_token" and isinstance(arg_val.value, str):
            found = _content_db.by_token(arg_val.value)
            return _ContentVal(found) if found is not None else _UnknownVal(reason="lookup_not_found")
        return None

    if len(rest) == 1 and rest[0] in CONTENT_COLLECTION_NAMES:
        col = _content_db.collection(rest[0])
        if method in ("get", "require") and isinstance(arg_val.value, str):
            found = col.get(arg_val.value)
            return _ContentVal(found) if found is not None else _UnknownVal(reason="lookup_not_found")
        if method == "by_token" and isinstance(arg_val.value, str):
            found = col.by_token(arg_val.value)
            return _ContentVal(found) if found is not None else _UnknownVal(reason="lookup_not_found")
        if method == "by_logic_id" and isinstance(arg_val.value, int) and not isinstance(arg_val.value, bool):
            found = col.by_logic_id(arg_val.value)
            return _ContentVal(found) if found is not None else _UnknownVal(reason="lookup_out_of_range")

    return None


def eval_python_expr(
    node: ast.AST,
    env: Dict[str, AbstractVal],
    content_aliases: Set[str],
    collection_aliases: Dict[str, str],
    filename: str = "<stdin>",
    token_index_fn: TokenIndexFn = _get_token_index,
) -> AbstractVal:
    """Safely evaluate a static Python DSL expression into an AbstractVal."""
    if isinstance(node, ast.Name):
        return env.get(node.id, UNKNOWN_VAL)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (bool, int, str)):
            return _ScalarVal(node.value)
        return UNKNOWN_VAL

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        inner = eval_python_expr(
            node.operand, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        if isinstance(inner, _ScalarVal) and isinstance(inner.value, int) and not isinstance(inner.value, bool):
            return _ScalarVal(-inner.value if isinstance(node.op, ast.USub) else inner.value)
        return UNKNOWN_VAL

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
                return _ContentVal(cdef)
            if kind == "prop" and cdef is not None and prop_name is not None:
                val = getattr(cdef, prop_name, None)
                if isinstance(val, (bool, int, str)):
                    return _ScalarVal(val)
                return UNKNOWN_VAL
            return UNKNOWN_VAL

        if isinstance(node.value, ast.Name) and node.value.id in _CONTENT_ENUM_CLASSES:
            reg = ENUM_CLASS_TO_REGISTRY.get(node.value.id)
            if reg is not None:
                entry = reg.by_source_name.get(node.attr.upper())
                if entry is not None:
                    return resolve_at_token_value(entry.mlog_token, token_index_fn)
        return UNKNOWN_VAL

    if isinstance(node, ast.Tuple):
        return _SequenceVal(
            tuple(
                eval_python_expr(
                    elt, env, content_aliases, collection_aliases, filename, token_index_fn
                )
                for elt in node.elts
            ),
            "tuple",
        )

    if isinstance(node, ast.List):
        return _SequenceVal(
            tuple(
                eval_python_expr(
                    elt, env, content_aliases, collection_aliases, filename, token_index_fn
                )
                for elt in node.elts
            ),
            "list",
        )

    if isinstance(node, ast.Dict):
        entries: List[Tuple[Union[int, str, bool], AbstractVal]] = []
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
            entries.append((k_val.value, v_val))
        return _DictVal(tuple(entries))

    if isinstance(node, ast.Subscript):
        container = eval_python_expr(
            node.value, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        index_val = eval_python_expr(
            node.slice, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        if isinstance(container, _SequenceVal) and isinstance(index_val, _ScalarVal):
            if isinstance(index_val.value, int) and not isinstance(index_val.value, bool):
                idx = index_val.value
                if -len(container.items) <= idx < len(container.items):
                    return container.items[idx]
            return UNKNOWN_VAL
        if isinstance(container, _DictVal) and isinstance(index_val, _ScalarVal):
            for k, v in container.entries:
                if k == index_val.value and type(k) is type(index_val.value):
                    return v
            return UNKNOWN_VAL
        return UNKNOWN_VAL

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
            if isinstance(idx_val, _ScalarVal) and isinstance(idx_val.value, int) and not isinstance(idx_val.value, bool):
                found = resolve_lookup_by_id(node.func.attr, idx_val.value)
                if found is not None:
                    return _ContentVal(found)
                return _UnknownVal(reason="lookup_out_of_range")
            return _UnknownVal(reason="dynamic_lookup_index")

        db_val = _resolve_content_db_call(
            node, env, content_aliases, collection_aliases, filename, token_index_fn
        )
        if db_val is not None:
            return db_val
        return UNKNOWN_VAL

    return UNKNOWN_VAL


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


def assign_target(
    target: ast.AST,
    value: AbstractVal,
    env: Dict[str, AbstractVal],
) -> None:
    """Update *env* for an assignment target, respecting tuple/list unpacking and mutation."""
    if isinstance(target, ast.Name):
        if isinstance(value, _UnknownVal):
            env.pop(target.id, None)
        else:
            env[target.id] = value
        return

    if isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, _SequenceVal) and len(value.items) == len(target.elts):
            for sub_t, sub_v in zip(target.elts, value.items):
                assign_target(sub_t, sub_v, env)
        else:
            for sub_t in target.elts:
                assign_target(sub_t, UNKNOWN_VAL, env)
        return

    if isinstance(target, ast.Starred):
        assign_target(target.value, UNKNOWN_VAL, env)
        return

    if isinstance(target, ast.Subscript):
        root = _subscript_root_name(target.value)
        if root is not None:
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
    """Flow-sensitive AST walker integrating direct references and dataflow inference."""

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
        try:
            resolved = resolve_content_attr_chain(
                node,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
            )
        except CompileError as exc:
            self.acc.add_unknown(
                token=_unparse_expr(node),
                reason="unknown_token",
                message=str(exc),
                loc=loc,
            )
            return True

        if resolved is not None:
            kind, _coll, cdef, _prop = resolved
            if kind in ("def", "prop") and cdef is not None:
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
                            expression=_unparse_expr(node),
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=cdef,
                            candidates=(cdef,),
                            allowed_types=allowed,
                            reason="direct_content_attr",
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
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=_unparse_expr(node),
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=matches[0],
                        candidates=(matches[0],),
                        allowed_types=allowed,
                        reason="direct_enum_member",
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
        if isinstance(val, _ContentVal):
            cdef = val.cdef
            if allowed is not None and cdef.content_type not in allowed:
                expected = ", ".join(t.value for t in allowed)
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
                    )
                )
            return

        if isinstance(val, _AmbiguousVal):
            self.acc.add_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.AMBIGUOUS,
                    location=loc,
                    candidates=val.candidates,
                    allowed_types=allowed,
                    reason="branching_or_iteration_merge",
                )
            )
            return

        if isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
            if opcode not in ("print", "format", "printchar", "select") and allowed is not None and len(allowed) > 0:
                self._record_at_token(val.value, allowed, loc)
            return

        # Only record UNRESOLVED when the argument position expects a specific content type
        if allowed is not None and len(allowed) > 0 and opcode not in ("print", "format", "printchar", "select"):
            reason = val.reason if isinstance(val, _UnknownVal) else "non_content_scalar"
            self.acc.add_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.UNRESOLVED,
                    location=loc,
                    allowed_types=allowed,
                    reason=reason,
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
            env.pop(node.func.value.id, None)

        # Resolve deterministic lookup.<cat>(...) or content.get(...)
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
                if isinstance(idx_val, _ScalarVal) and isinstance(idx_val.value, int) and not isinstance(idx_val.value, bool):
                    found = resolve_lookup_by_id(node.func.attr, idx_val.value)
                    if found is not None:
                        self.acc.add_content(found, loc)
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=_unparse_expr(node),
                                status=InferenceStatus.RESOLVED,
                                location=loc,
                                resolved=found,
                                candidates=(found,),
                                reason="literal_integer_lookup",
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env[node.args[1].id] = _ContentVal(found)
                    else:
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=_unparse_expr(node),
                                status=InferenceStatus.UNRESOLVED,
                                location=loc,
                                reason="lookup_out_of_range",
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env.pop(node.args[1].id, None)
                else:
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=_unparse_expr(node),
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="dynamic_lookup_index",
                        )
                    )
                    if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                        env.pop(node.args[1].id, None)
            return

        db_val = _resolve_content_db_call(
            node, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
        )
        if db_val is not None:
            loc = _node_loc(self.filename, node, opcode=func_name)
            if isinstance(db_val, _ContentVal):
                self.acc.add_content(db_val.cdef, loc)
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=_unparse_expr(node),
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=db_val.cdef,
                        candidates=(db_val.cdef,),
                        reason="literal_registry_lookup",
                    )
                )
            elif isinstance(db_val, _UnknownVal):
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=_unparse_expr(node),
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason=db_val.reason,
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

            fn_env = dict(env)
            local_assigned = collect_assigned_and_mutated_names(fn_def.body)
            for lname in local_assigned:
                fn_env.pop(lname, None)
            param_names = [a.arg for a in fn_def.args.args]
            for pname in param_names:
                fn_env.pop(pname, None)
            for idx, pname in enumerate(param_names):
                if idx < len(node.args):
                    fn_env[pname] = eval_python_expr(
                        node.args[idx], env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
            for kw in node.keywords:
                if kw.arg is not None and kw.arg in param_names:
                    fn_env[kw.arg] = eval_python_expr(
                        kw.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )

            self.active_functions.add(func_name)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(func_name)

            # Kill module variables declared global inside the function
            for inner in ast.walk(fn_def):
                if isinstance(inner, ast.Global):
                    for gname in inner.names:
                        env.pop(gname, None)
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
        """Walk statements sequentially, updating *env* in lexical execution order."""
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
                for target in stmt.targets:
                    assign_target(target, rhs_val, env)
                continue

            if isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = eval_python_expr(
                        stmt.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    assign_target(stmt.target, rhs_val, env)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env)
                continue

            if isinstance(stmt, ast.AugAssign):
                self._visit_expr_for_side_effects(stmt.value, env)
                assign_target(stmt.target, UNKNOWN_VAL, env)
                continue

            if isinstance(stmt, ast.Delete):
                for target in stmt.targets:
                    assign_target(target, UNKNOWN_VAL, env)
                continue

            if isinstance(stmt, ast.If):
                self._visit_expr_for_side_effects(stmt.test, env)
                then_env = dict(env)
                else_env = dict(env)
                self.walk_stmts(stmt.body, then_env)
                self.walk_stmts(stmt.orelse, else_env)
                merged = join_envs(then_env, else_env)
                env.clear()
                env.update(merged)
                continue

            if isinstance(stmt, ast.While):
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    env.pop(name, None)
                self._visit_expr_for_side_effects(stmt.test, env)
                loop_env = dict(env)
                self.walk_stmts(stmt.body, loop_env)
                for name in loop_written:
                    env.pop(name, None)
                if stmt.orelse:
                    self.walk_stmts(stmt.orelse, env)
                continue

            if isinstance(stmt, ast.For):
                self._visit_expr_for_side_effects(stmt.iter, env)
                iter_val = eval_python_expr(
                    stmt.iter, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                )
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    env.pop(name, None)
                assign_target(stmt.target, UNKNOWN_VAL, env)

                loop_env = dict(env)
                if isinstance(stmt.target, ast.Name) and stmt.target.id not in loop_written:
                    if isinstance(iter_val, _SequenceVal) and iter_val.items:
                        joined_item = iter_val.items[0]
                        for item in iter_val.items[1:]:
                            joined_item = join_values(joined_item, item)
                        if not isinstance(joined_item, _UnknownVal):
                            loop_env[stmt.target.id] = joined_item

                self.walk_stmts(stmt.body, loop_env)
                for name in loop_written:
                    env.pop(name, None)
                assign_target(stmt.target, UNKNOWN_VAL, env)
                if stmt.orelse:
                    self.walk_stmts(stmt.orelse, env)
                continue

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            # Generic fallback for Return, Try, With, etc.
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
    """Run flow-sensitive Python DSL content analysis into *acc*."""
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
    """Run flow-sensitive `.mlog` content analysis with jump/loop awareness into *acc*."""
    instructions = parse_mlog(source, filename=filename)
    if not instructions:
        return

    # Pass 1: collect written vars per address and identify back-edge loop kills
    written_at: Dict[int, Set[str]] = {}
    for instr in instructions:
        written_at[instr.address] = set(get_instruction_dest_vars(instr))

    loop_kills: Dict[int, Set[str]] = {}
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

    def _eval_mlog_arg(arg: str, cur_env: Dict[str, AbstractVal]) -> AbstractVal:
        if arg.startswith("@"):
            if arg in non_content_tokens:
                return UNKNOWN_VAL
            return resolve_at_token_value(arg, token_index_fn)
        int_val = _parse_int_literal(arg)
        if int_val is not None:
            return _ScalarVal(int_val)
        if len(arg) >= 2 and arg.startswith('"') and arg.endswith('"'):
            return _ScalarVal(arg[1:-1])
        return cur_env.get(arg, UNKNOWN_VAL)

    env: Dict[str, AbstractVal] = {}
    pending_joins: Dict[int, List[Dict[str, AbstractVal]]] = {}
    fallthrough_active = True

    for instr in instructions:
        addr = instr.address
        incoming = pending_joins.pop(addr, None)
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
            # Unreachable after unconditional jump until next jump label
            env = {}
            fallthrough_active = True

        if addr in loop_kills:
            for var_name in loop_kills[addr]:
                env.pop(var_name, None)

        loc = ContentReferenceLocation(
            filename=filename,
            line=instr.loc.line,
            column=0,
            address=addr,
            opcode=instr.opcode,
            context=instr.raw_text,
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
            if isinstance(val, _ContentVal):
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
                        )
                    )
            elif isinstance(val, _AmbiguousVal):
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.AMBIGUOUS,
                        location=loc,
                        candidates=val.candidates,
                        allowed_types=allowed,
                        reason="mlog_branch_merge",
                    )
                )
            elif isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
                if instr.opcode not in ("set", "select", "jump", "print", "printchar", "format"):
                    _classify_token(val.value, allowed, loc)
            elif instr.opcode not in ("set", "select", "jump", "print", "printchar", "format", "setprop", "sensor"):
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        allowed_types=allowed,
                        reason="mlog_unresolved_variable",
                    )
                )

        # Update variable environment for instructions that write registers
        if instr.opcode == "set" and len(instr.args) >= 2:
            dest, src_arg = instr.args[0], instr.args[1]
            new_val = _eval_mlog_arg(src_arg, env)
            if isinstance(new_val, _UnknownVal):
                env.pop(dest, None)
            else:
                env[dest] = new_val
        elif instr.opcode == "lookup" and len(instr.args) >= 3:
            cat_arg, dest, idx_arg = instr.args[0], instr.args[1], instr.args[2]
            idx_val = _eval_mlog_arg(idx_arg, env)
            if (
                cat_arg in _LOOKUP_METHODS
                and isinstance(idx_val, _ScalarVal)
                and isinstance(idx_val.value, int)
                and not isinstance(idx_val.value, bool)
            ):
                found = resolve_lookup_by_id(cat_arg, idx_val.value)
                if found is not None:
                    env[dest] = _ContentVal(found)
                    acc.add_content(found, loc)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=found,
                            candidates=(found,),
                            reason="mlog_literal_lookup",
                        )
                    )
                else:
                    env.pop(dest, None)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="lookup_out_of_range",
                        )
                    )
            else:
                env.pop(dest, None)
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=instr.raw_text,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason="dynamic_lookup_index",
                    )
                )
        else:
            for dest_var in written_at.get(addr, ()):
                env.pop(dest_var, None)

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
    "InferenceStatus",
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
    "join_envs",
    "join_values",
    "resolve_at_token_value",
    "resolve_lookup_by_id",
    "scan_python_content_imports",
]

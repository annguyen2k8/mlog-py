"""Static Python AST expression evaluation, lookup resolution, and target assignment."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable
from typing import Any

from ._content_dataflow_lattice import (
    _CONTENT_ENUM_CLASSES,
    _LOOKUP_METHODS,
    _MUTATING_METHODS,
    UNKNOWN_VAL,
    AbstractVal,
    ContentReferenceLocation,
    ExplanationStep,
    ProvenanceKind,
    TokenIndexFn,
    _AmbiguousVal,
    _BottomVal,
    _ContentVal,
    _dedup_defs,
    _DictVal,
    _format_cdef,
    _ParamVal,
    _ScalarVal,
    _SequenceVal,
    _SummaryBranchVal,
    _UnknownVal,
    _with_prov,
    extract_prov,
    join_values,
)
from .content import ContentDef, TeamDef, content as _content_db
from .decompiler.content_resolver import _get_token_index
from .errors import CompileError
from .mlog_registry import ENUM_CLASS_TO_REGISTRY
from .parser import CONTENT_COLLECTION_NAMES, resolve_content_attr_chain


def resolve_lookup_by_id(category: str, index_value: int) -> ContentDef | None:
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
    loc: ContentReferenceLocation | None = None,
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
    call_resolver: Callable[[ast.Call, dict[str, AbstractVal]], AbstractVal | None] | None = None,
    name_resolver: Callable[[str, ast.Name, dict[str, AbstractVal]], AbstractVal | None] | None = None,
    attr_resolver: Callable[[ast.Attribute, dict[str, AbstractVal]], AbstractVal | None] | None = None,
) -> AbstractVal | None:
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

    rest: list[str] | None = None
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

    found: ContentDef | None = None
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
    call_resolver: Callable[[ast.Call, dict[str, AbstractVal]], AbstractVal | None] | None = None,
    name_resolver: Callable[[str, ast.Name, dict[str, AbstractVal]], AbstractVal | None] | None = None,
    attr_resolver: Callable[[ast.Attribute, dict[str, AbstractVal]], AbstractVal | None] | None = None,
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
        entries: list[tuple[int | str | bool, AbstractVal]] = []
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


def _subscript_root_name(node: ast.AST) -> str | None:
    cur = node
    while isinstance(cur, ast.Subscript):
        cur = cur.value
    if isinstance(cur, ast.Name):
        return cur.id
    return None


_AST_MATCH_TYPES: tuple[type, ...] = (ast.Match,)
_AST_MATCH_BINDING_TYPES: tuple[type, ...] = (
    ast.MatchAs,
    ast.MatchStar,
    ast.MatchMapping,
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
    rhs_node: ast.AST | None = None,
    stmt_loc: ContentReferenceLocation | None = None,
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
    opcode: str | None = None,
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
    return ast.unparse(node)


def _call_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return None


def _extract_attr_chain(node: ast.AST) -> list[str] | None:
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

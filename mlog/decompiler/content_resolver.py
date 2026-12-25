"""Content-aware token resolution for the mlog decompiler."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Optional

from ..content import ContentDef, ContentType, content, normalize_content_attr

_CONTENT_AWARE_RENDER: ContextVar[bool] = ContextVar("_CONTENT_AWARE_RENDER", default=False)

_CONTENT_COLLECTION_NAMES: tuple[str, ...] = (
    "items",
    "liquids",
    "blocks",
    "units",
    "status_effects",
    "weathers",
    "teams",
)

_TOKEN_INDEX: Optional[dict[str, tuple[ContentDef, ...]]] = None


def is_content_aware_render() -> bool:
    """Return True when the current decompiler render pass is content-aware."""
    return _CONTENT_AWARE_RENDER.get()


@contextmanager
def content_aware_render_context(enabled: bool) -> Iterator[None]:
    """Temporarily enable or disable content-aware token rendering."""
    token = _CONTENT_AWARE_RENDER.set(enabled)
    try:
        yield
    finally:
        _CONTENT_AWARE_RENDER.reset(token)


def _expr_reads_var(expr: object, var_name: str) -> bool:
    """Return True if an Expression IR node reads *var_name*."""
    if expr is None:
        return False
    cls_name = expr.__class__.__name__
    if cls_name == "VariableExpr":
        name = getattr(expr, "name", "")
        return name == var_name or name.startswith(f"{var_name}.")
    if cls_name == "CallExpr":
        if getattr(expr, "func", "") == var_name:
            return True
        return any(_expr_reads_var(arg, var_name) for arg in getattr(expr, "args", ()))
    if cls_name == "BinaryExpr":
        return _expr_reads_var(getattr(expr, "left", None), var_name) or _expr_reads_var(
            getattr(expr, "right", None), var_name
        )
    if cls_name == "UnaryExpr":
        return _expr_reads_var(getattr(expr, "operand", None), var_name)
    if cls_name == "UnknownExpr":
        return getattr(expr, "raw_text", "") == var_name
    if cls_name == "FormattedStringExpr":
        return any(
            hasattr(part, "to_python") and _expr_reads_var(part, var_name)
            for part in getattr(expr, "parts", ())
        )
    if cls_name == "IfExpExpr":
        return (
            _expr_reads_var(getattr(expr, "test", None), var_name)
            or _expr_reads_var(getattr(expr, "body", None), var_name)
            or _expr_reads_var(getattr(expr, "orelse", None), var_name)
        )
    return False


def _nodes_define_content(nodes: object) -> bool:
    """Return True if *nodes* bind ``content`` in the current lexical scope."""
    if not nodes:
        return False
    from .semantics import get_instruction_dest_vars

    for node in nodes:  # type: ignore[attr-defined]
        cls_name = node.__class__.__name__
        if cls_name == "FunctionDef" or hasattr(node, "param_names"):
            if getattr(node, "name", None) == "content":
                return True
            continue
        if getattr(node, "target", None) == "content":
            return True
        if cls_name == "InstructionNode":
            instr = getattr(node, "instruction", None)
            if instr is not None and "content" in get_instruction_dest_vars(instr):
                return True
        elif cls_name == "UnstructuredNode":
            for instr in getattr(node, "instructions", ()) or ():
                if instr is not None and "content" in get_instruction_dest_vars(instr):
                    return True
        elif cls_name == "IfNode":
            if _nodes_define_content(getattr(node, "then_body", None)) or _nodes_define_content(
                getattr(node, "else_body", None)
            ):
                return True
        elif cls_name == "WhileNode":
            if _nodes_define_content(getattr(node, "body", None)):
                return True
        else:
            if _nodes_define_content(getattr(node, "body", None)):
                return True
            if _nodes_define_content(getattr(node, "then_body", None)):
                return True
            if _nodes_define_content(getattr(node, "else_body", None)):
                return True
    return False


def _nodes_read_content(nodes: object) -> bool:
    """Return True if *nodes* read ``content`` in the current lexical scope."""
    if not nodes:
        return False
    from .semantics import get_instruction_read_vars

    for node in nodes:  # type: ignore[attr-defined]
        cls_name = node.__class__.__name__
        if cls_name == "FunctionDef" or hasattr(node, "param_names"):
            continue
        if cls_name == "AssignNode":
            if _expr_reads_var(getattr(node, "value", None), "content"):
                return True
        elif cls_name == "ExprStmtNode":
            if _expr_reads_var(getattr(node, "expr", None), "content"):
                return True
        elif cls_name == "CallNode":
            if getattr(node, "func_name", None) == "content":
                return True
            if any(_expr_reads_var(a, "content") for a in (getattr(node, "args", ()) or ())):
                return True
        elif cls_name == "ReturnNode":
            if _expr_reads_var(getattr(node, "value", None), "content"):
                return True
        elif cls_name == "IfNode":
            if _expr_reads_var(getattr(node, "condition_expr", None), "content"):
                return True
            if _nodes_read_content(getattr(node, "then_body", None)) or _nodes_read_content(
                getattr(node, "else_body", None)
            ):
                return True
        elif cls_name == "WhileNode":
            if _expr_reads_var(getattr(node, "condition_expr", None), "content"):
                return True
            if _nodes_read_content(getattr(node, "body", None)):
                return True
        elif cls_name == "InstructionNode":
            instr = getattr(node, "instruction", None)
            if instr is not None and "content" in get_instruction_read_vars(
                instr, getattr(node, "defined_variables", None)
            ):
                return True
        elif cls_name == "UnstructuredNode":
            dvars = getattr(node, "defined_variables", None)
            for instr in getattr(node, "instructions", ()) or ():
                if instr is not None and "content" in get_instruction_read_vars(instr, dvars):
                    return True
    return False


def _any_function_defines_content(functions: object) -> bool:
    for func in (functions or ()):  # type: ignore[attr-defined]
        if getattr(func, "name", None) == "content":
            return True
        if _nodes_define_content(getattr(func, "body", None)):
            return True
    return False


def is_content_shadowed(program: object) -> bool:
    """Return True if *program* (or a FunctionDef scope) shadows ``content``.

    - For a ``FunctionDef``, checks whether ``content`` is shadowed by the
      function's name, parameters, or local bindings in its own body.
    - For a ``FunctionProgram`` or ``StructuredProgram``, checks module-scope
      bindings (``defined_variables``, top-level ``def content``, and
      module-level statements), without letting a function's private parameter
      or local variable suppress ``content_aware`` in module scope or
      unrelated functions. Conservatively treats module scope as shadowed if a
      function writes ``content`` and module scope reads ``content`` as a
      variable.
    """
    if program is None:
        return False

    if hasattr(program, "param_names"):
        if getattr(program, "name", None) == "content":
            return True
        if "content" in (getattr(program, "param_names", ()) or ()):
            return True
        return _nodes_define_content(getattr(program, "body", None))

    defined = getattr(program, "defined_variables", None)
    if defined and "content" in defined:
        return True

    functions = getattr(program, "functions", None)
    if functions:
        for func in functions:
            if getattr(func, "name", None) == "content":
                return True

    if hasattr(program, "global_statements"):
        global_stmts = getattr(program, "global_statements", None)
        if _nodes_define_content(global_stmts):
            return True
        if functions and _any_function_defines_content(functions):
            if _nodes_read_content(global_stmts):
                return True
            for func in functions:
                if not is_content_shadowed(func) and _nodes_read_content(getattr(func, "body", None)):
                    return True
        return False

    return _nodes_define_content(getattr(program, "body", None))


def _get_token_index() -> dict[str, tuple[ContentDef, ...]]:
    """Build and cache a mapping from mlog token to all matching ContentDefs."""
    global _TOKEN_INDEX
    if _TOKEN_INDEX is None:
        buckets: dict[str, list] = {}
        for cname in _CONTENT_COLLECTION_NAMES:
            coll = getattr(content, cname)
            for cdef in coll.all(include_hidden=True):
                if cdef.mlog_token:
                    buckets.setdefault(cdef.mlog_token, []).append(cdef)
        _TOKEN_INDEX = {tok: tuple(defs) for tok, defs in buckets.items()}
    return _TOKEN_INDEX


def _canonical_content_path(cdef: ContentDef) -> Optional[str]:
    """Compute and verify the canonical ``content.*`` attribute path for *cdef*."""
    attr = normalize_content_attr(cdef.name)
    ct = cdef.content_type
    candidates: tuple[tuple[str, ...], ...]

    if ct == ContentType.ITEM:
        candidates = (("items", attr),)
    elif ct == ContentType.LIQUID:
        candidates = (("liquids", attr),)
    elif ct == ContentType.STATUS_EFFECT:
        candidates = (("status_effects", attr),)
    elif ct == ContentType.WEATHER:
        candidates = (("weathers", attr),)
    elif ct == ContentType.TEAM:
        candidates = (("teams", attr),)
    elif ct == ContentType.BLOCK:
        cat = cdef.category.value  # type: ignore[attr-defined]
        if not cdef.hidden or cat == "environment":
            candidates = (("blocks", cat, attr), ("blocks", attr))
        else:
            candidates = (("blocks", attr),)
    elif ct == ContentType.UNIT:
        if not getattr(cdef, "is_internal", False):
            cat = cdef.category.value  # type: ignore[attr-defined]
            candidates = (("units", cat, attr), ("units", attr))
        else:
            candidates = (("units", attr),)
    else:
        return None

    for chain in candidates:
        cur: object = content
        for part in chain:
            cur = getattr(cur, part, None)
            if cur is None:
                break
        if cur is cdef:
            return "content." + ".".join(chain)
    return None


def resolve_content_token_expr(
    token: str,
    *,
    allowed_types: Optional[tuple[ContentType, ...]] = None,
) -> Optional[str]:
    """Resolve a bare ``@`` mlog token to a ``content.*`` expression if unambiguous.

    Returns ``None`` for unknown tokens, ambiguous tokens (multiple matches),
    or tokens whose ``ContentType`` is not in *allowed_types*.
    """
    if not token.startswith("@"):
        return None
    if allowed_types is not None and len(allowed_types) == 0:
        return None

    matches = _get_token_index().get(token, ())
    if allowed_types is not None:
        matches = tuple(m for m in matches if m.content_type in allowed_types)

    if len(matches) != 1:
        return None

    return _canonical_content_path(matches[0])


def resolve_registry_var_to_content_expr(name: str) -> Optional[str]:
    """Convert a legacy registry expression like ``Items.copper`` to ``content.items.copper``."""
    if "." not in name:
        return None
    cls_name, member = name.split(".", 1)
    if cls_name == "Items":
        tok = f"@{member.replace('_', '-')}"
        return resolve_content_token_expr(tok, allowed_types=(ContentType.ITEM,))
    if cls_name == "Liquids":
        tok = f"@{member.replace('_', '-')}"
        return resolve_content_token_expr(tok, allowed_types=(ContentType.LIQUID,))
    if cls_name == "Units":
        tok = f"@{member.replace('_', '-')}"
        return resolve_content_token_expr(tok, allowed_types=(ContentType.UNIT,))
    return None


_VALUE_CONTEXT_TYPES: tuple[ContentType, ...] = (
    ContentType.ITEM,
    ContentType.LIQUID,
    ContentType.BLOCK,
    ContentType.UNIT,
    ContentType.STATUS_EFFECT,
    ContentType.WEATHER,
    ContentType.TEAM,
)

_SENSOR_TYPES: tuple[ContentType, ...] = (
    ContentType.ITEM,
    ContentType.LIQUID,
    ContentType.STATUS_EFFECT,
)

_CONFIG_TYPES: tuple[ContentType, ...] = (
    ContentType.ITEM,
    ContentType.LIQUID,
    ContentType.BLOCK,
    ContentType.UNIT,
)


def allowed_content_types_for_arg(
    opcode: str,
    arg_idx: int,
    args: Optional[tuple[str, ...]] = None,
) -> Optional[tuple[ContentType, ...]]:
    """Return allowed ContentTypes for an mlog instruction argument, or () if none."""
    if opcode == "sensor":
        return _SENSOR_TYPES if arg_idx == 2 else ()
    if opcode == "ubind":
        return (ContentType.UNIT,) if arg_idx == 0 else ()
    if opcode == "ucontrol":
        sub = args[0] if args else ""
        if sub == "itemTake" and arg_idx == 2:
            return (ContentType.ITEM,)
        if sub == "build":
            if arg_idx == 3:
                return (ContentType.BLOCK,)
            if arg_idx == 5:
                return _CONFIG_TYPES
        return ()
    if opcode == "ulocate":
        sub = args[0] if args else ""
        if sub == "ore" and arg_idx == 3:
            return (ContentType.ITEM,)
        return ()
    if opcode == "setblock":
        if arg_idx == 1:
            return (ContentType.BLOCK,)
        if arg_idx == 4:
            return (ContentType.TEAM,)
        return ()
    if opcode == "spawn":
        if arg_idx == 0:
            return (ContentType.UNIT,)
        if arg_idx == 4:
            return (ContentType.TEAM,)
        return ()
    if opcode == "bullet":
        if arg_idx == 1:
            return (ContentType.UNIT, ContentType.BLOCK)
        if arg_idx == 2:
            return (ContentType.ITEM,)
        if arg_idx == 6:
            return (ContentType.TEAM,)
        return ()
    if opcode == "status":
        return (ContentType.STATUS_EFFECT,) if arg_idx == 1 else ()
    if opcode == "explosion":
        return (ContentType.TEAM,) if arg_idx == 0 else ()
    if opcode == "fetch":
        sub = args[0] if args else ""
        if arg_idx == 2:
            return (ContentType.TEAM,)
        if arg_idx == 4:
            if sub in ("unit", "unitCount"):
                return (ContentType.UNIT,)
            if sub in ("build", "buildCount"):
                return (ContentType.BLOCK,)
        return ()
    if opcode == "query":
        return (ContentType.TEAM,) if arg_idx == 2 else ()
    if opcode == "weathersense":
        return (ContentType.WEATHER,) if arg_idx == 1 else ()
    if opcode == "weatherset":
        return (ContentType.WEATHER,) if arg_idx == 0 else ()
    if opcode == "setprop":
        if arg_idx == 0:
            return _SENSOR_TYPES
        if arg_idx == 2:
            return _VALUE_CONTEXT_TYPES
        return ()
    if opcode == "setrule":
        if arg_idx == 1:
            return (ContentType.BLOCK, ContentType.UNIT)
        if arg_idx == 2:
            return (ContentType.TEAM,)
        return ()
    if opcode == "control":
        sub = args[0] if args else ""
        if sub == "config" and arg_idx == 2:
            return _CONFIG_TYPES
        return ()
    if opcode in ("set", "select", "jump", "print", "printchar", "format"):
        return _VALUE_CONTEXT_TYPES
    return ()


def allowed_content_types_for_call_arg(
    func_name: str,
    arg_idx: int,
    total_args: int,
) -> Optional[tuple[ContentType, ...]]:
    """Return allowed ContentTypes for a Python CallExpr argument, or () if none."""
    if func_name == "raw":
        return ()
    if func_name == "sensor":
        return _SENSOR_TYPES if arg_idx == total_args - 1 else ()
    if func_name == "ubind":
        return (ContentType.UNIT,) if arg_idx == 0 else ()
    if func_name == "ulocate.ore":
        return (ContentType.ITEM,) if arg_idx == 0 else ()
    if func_name in ("ucontrol.item_take", "ucontrol.itemTake"):
        return (ContentType.ITEM,) if arg_idx == 1 else ()
    if func_name == "ucontrol.build":
        if arg_idx == 2:
            return (ContentType.BLOCK,)
        if arg_idx == 4:
            return _CONFIG_TYPES
        return ()
    if func_name == "control.config":
        return _CONFIG_TYPES if arg_idx == 1 else ()
    if func_name == "setblock":
        if arg_idx == 1:
            return (ContentType.BLOCK,)
        if arg_idx == 4:
            return (ContentType.TEAM,)
        return ()
    if func_name == "spawn":
        if arg_idx == 0:
            return (ContentType.UNIT,)
        if arg_idx == 4:
            return (ContentType.TEAM,)
        return ()
    if func_name in ("status.apply", "status.clear", "status"):
        return (ContentType.STATUS_EFFECT,) if arg_idx == 1 else ()
    if func_name == "explosion":
        return (ContentType.TEAM,) if arg_idx == 0 else ()
    if func_name in ("fetch.unit", "fetch.unit_count", "fetch.unitCount"):
        if arg_idx == 0:
            return (ContentType.TEAM,)
        if (func_name == "fetch.unit" and arg_idx == 2) or (func_name != "fetch.unit" and arg_idx == 1):
            return (ContentType.UNIT,)
        return ()
    if func_name in ("fetch.build", "fetch.build_count", "fetch.buildCount"):
        if arg_idx == 0:
            return (ContentType.TEAM,)
        if (func_name == "fetch.build" and arg_idx == 2) or (func_name != "fetch.build" and arg_idx == 1):
            return (ContentType.BLOCK,)
        return ()
    if func_name in ("fetch.player", "fetch.player_count", "fetch.playerCount", "fetch.core", "fetch.core_count", "fetch.coreCount"):
        return (ContentType.TEAM,) if arg_idx == 0 else ()
    if func_name in ("query.circle", "query.rect"):
        return (ContentType.TEAM,) if arg_idx == 1 else ()
    if func_name in ("weathersense", "weatherset"):
        return (ContentType.WEATHER,) if arg_idx == 0 or (func_name == "weathersense" and arg_idx == total_args - 1) else ()
    if func_name in ("select", "print", "printchar", "format"):
        return _VALUE_CONTEXT_TYPES
    return None

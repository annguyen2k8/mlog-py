"""Internal compiler helpers for parsing and validating typed Array / LocalArray / BlockArray operations."""

import ast
from typing import TYPE_CHECKING, Any

from ._compiler_constfold import _get_literal_int, _is_literal_float
from .arrays import (
    BLOCK_ARRAY_DTYPES,
    BLOCK_ARRAY_LOGIC_ID_LOOKUP,
    DTYPE_DISPLAY_NAME,
    IN_GAME_TYPE_TOKEN_NAMES,
    LOCAL_ARRAY_DTYPES,
    format_block_array_dtype_error,
    format_local_array_dtype_error,
    normalize_dtype_name,
)
from .content import ContentDef, ContentType, content as _content_db
from .errors import SourceLocation
from .mlog_registry import ENUM_CLASS_TO_REGISTRY
from .parser import resolve_content_attr_chain

if TYPE_CHECKING:
    from ._compiler_intrinsics import _CompilerIntrinsicsMixin
    from .compiler import Compiler

_CONTENT_TYPE_TO_DTYPE: dict[ContentType, str] = {
    ContentType.ITEM: "item",
    ContentType.LIQUID: "liquid",
    ContentType.BLOCK: "block",
    ContentType.UNIT: "unit_type",
    ContentType.STATUS_EFFECT: "status_effect",
    ContentType.TEAM: "team",
    ContentType.WEATHER: "weather",
}

_REGISTRY_ENUM_TO_DTYPE_AND_COLL: dict[str, tuple[str, str]] = {
    "Items": ("item", "items"),
    "Liquids": ("liquid", "liquids"),
    "Units": ("unit_type", "units"),
    "StatusEffects": ("status_effect", "status_effects"),
    "Teams": ("team", "teams"),
    "Weathers": ("weather", "weathers"),
}

_LOOKUP_METHOD_TO_DTYPE: dict[str, str] = {
    "item": "item",
    "liquid": "liquid",
    "block": "block",
    "unit": "unit_type",
    "team": "team",
}

_FETCH_METHOD_TO_DTYPE: dict[str, str] = {
    "unit": "unit",
    "build": "building",
    "core": "building",
}


def _extract_dtype_ast(node: ast.AST) -> tuple[str | None, str | None]:
    """Extract ``(canonical_dtype, raw_name)`` from a dtype AST node, or ``(None, None)`` if non-type AST."""
    if isinstance(node, ast.Name):
        raw = node.id
        return normalize_dtype_name(raw), raw
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id in ("mlog", "src.mlog") and node.attr in IN_GAME_TYPE_TOKEN_NAMES:
            raw = node.attr
            return normalize_dtype_name(raw), raw
        return None, node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        raw = node.value
        return normalize_dtype_name(raw), raw
    return None, None


def _parse_array_call(compiler: "Compiler", call: ast.Call, loc: SourceLocation) -> tuple[str, int, str]:
    """Parse and validate arguments to block-backed Array(block, size, dtype=...)."""
    return _parse_block_array_call(compiler, call, loc, caller_name="Array")


def _is_local_array_constructor(func_node: ast.AST) -> bool:
    """Check if an AST node represents a LocalArray constructor call."""
    if isinstance(func_node, ast.Subscript):
        func_node = func_node.value
    if isinstance(func_node, ast.Name) and func_node.id == "LocalArray":
        return True
    return isinstance(func_node, ast.Attribute) and func_node.attr == "LocalArray"


def _parse_local_array_call(
    compiler: "Compiler", call: ast.Call, loc: SourceLocation, caller_name: str = "LocalArray"
) -> tuple[int, str, ast.AST | None]:
    """Parse and validate arguments to LocalArray(size, default=..., dtype=...)."""
    size_node = None
    default_node = None
    dtype_node = None

    # Check for generic subscript dtype, e.g. LocalArray[Item](...)
    generic_dtype_canon: str | None = None
    generic_dtype_raw: str | None = None
    generic_slice_node: ast.AST | None = None
    if isinstance(call.func, ast.Subscript):
        generic_slice_node = call.func.slice
        generic_dtype_canon, generic_dtype_raw = _extract_dtype_ast(generic_slice_node)
        if generic_dtype_raw is None:
            compiler.error(
                f"{caller_name} dtype must be a supported type name or string (e.g. float, Item, Unit)",
                generic_slice_node,
            )

    for kw in call.keywords:
        if kw.arg == "size":
            size_node = kw.value
        elif kw.arg == "default":
            default_node = kw.value
        elif kw.arg == "dtype":
            dtype_node = kw.value
        else:
            compiler.error(f"unexpected keyword argument '{kw.arg}' in {caller_name}()", kw)

    pos_args = list(call.args)
    if len(pos_args) > 3:
        compiler.error(
            f"{caller_name}() takes at most 3 arguments, got {len(call.args) + len(call.keywords)}",
            call,
        )

    kw_names = {kw.arg for kw in call.keywords if kw.arg}
    if len(pos_args) >= 1:
        if "size" in kw_names:
            compiler.error(
                f"duplicate argument 'size' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        size_node = pos_args[0]
    if len(pos_args) >= 2:
        if "default" in kw_names:
            compiler.error(
                f"duplicate argument 'default' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        default_node = pos_args[1]
    if len(pos_args) >= 3:
        if "dtype" in kw_names:
            compiler.error(
                f"duplicate argument 'dtype' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        dtype_node = pos_args[2]

    if size_node is None:
        compiler.error(f"missing required argument 'size' in {caller_name}()", call)

    size_val = _get_literal_int(size_node)
    if size_val is None:
        compiler.error(f"{caller_name} size must be a positive integer literal", size_node)
    if size_val <= 0:
        compiler.error(f"{caller_name} size must be a positive integer (> 0), got {size_val}", size_node)
    if size_val > 64:
        compiler.error(f"{caller_name} size {size_val} exceeds maximum register capacity (64)", size_node)

    dtype_str = "int"
    if dtype_node is not None:
        canon, raw = _extract_dtype_ast(dtype_node)
        if raw is None:
            compiler.error(
                f"{caller_name} dtype must be a supported type name or string (e.g. dtype=float, dtype=Item)",
                dtype_node,
            )
        if canon is None or canon not in LOCAL_ARRAY_DTYPES:
            compiler.error(format_local_array_dtype_error(caller_name, raw), dtype_node)
        dtype_str = canon
    elif generic_slice_node is not None:
        if generic_dtype_canon is None or generic_dtype_canon not in LOCAL_ARRAY_DTYPES:
            compiler.error(
                format_local_array_dtype_error(caller_name, generic_dtype_raw),
                generic_slice_node,
            )
        dtype_str = generic_dtype_canon

    return size_val, dtype_str, default_node


def _is_block_array_constructor(func_node: ast.AST) -> bool:
    """Check if an AST node represents a BlockArray constructor call."""
    if isinstance(func_node, ast.Subscript):
        func_node = func_node.value
    if isinstance(func_node, ast.Name) and func_node.id == "BlockArray":
        return True
    return isinstance(func_node, ast.Attribute) and func_node.attr == "BlockArray"


def _parse_block_array_call(
    compiler: "Compiler", call: ast.Call, loc: SourceLocation, caller_name: str = "BlockArray"
) -> tuple[str, int, str]:
    """Parse and validate arguments to BlockArray(block, size, dtype=...)."""
    block_node = None
    size_node = None
    dtype_node = None

    # Check for generic subscript dtype, e.g. BlockArray[Item](...)
    generic_dtype_canon: str | None = None
    generic_dtype_raw: str | None = None
    generic_slice_node: ast.AST | None = None
    if isinstance(call.func, ast.Subscript):
        generic_slice_node = call.func.slice
        generic_dtype_canon, generic_dtype_raw = _extract_dtype_ast(generic_slice_node)
        if generic_dtype_raw is None:
            compiler.error(
                f"{caller_name} dtype must be a supported type name or string (e.g. float, Item, Color)",
                generic_slice_node,
            )

    for kw in call.keywords:
        if kw.arg == "block":
            block_node = kw.value
        elif kw.arg == "size":
            size_node = kw.value
        elif kw.arg == "dtype":
            dtype_node = kw.value
        else:
            compiler.error(f"unexpected keyword argument '{kw.arg}' in {caller_name}()", kw)

    pos_args = list(call.args)
    if len(pos_args) > 3:
        compiler.error(
            f"{caller_name}() takes at most 3 arguments, got {len(call.args) + len(call.keywords)}",
            call,
        )

    kw_names = {kw.arg for kw in call.keywords if kw.arg}
    if len(pos_args) >= 1:
        if "block" in kw_names:
            compiler.error(
                f"duplicate argument 'block' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        block_node = pos_args[0]
    if len(pos_args) >= 2:
        if "size" in kw_names:
            compiler.error(
                f"duplicate argument 'size' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        size_node = pos_args[1]
    if len(pos_args) >= 3:
        if "dtype" in kw_names:
            compiler.error(
                f"duplicate argument 'dtype' in {caller_name}() (passed as both positional and keyword argument)",
                call,
            )
        dtype_node = pos_args[2]

    if block_node is None:
        compiler.error(f"missing required argument 'block' in {caller_name}()", call)
    if size_node is None:
        compiler.error(f"missing required argument 'size' in {caller_name}()", call)

    if not (isinstance(block_node, ast.Constant) and isinstance(block_node.value, str)):
        compiler.error(f"{caller_name} memory block must be a string literal (e.g. 'cell1', 'bank1')", block_node)
    block_name = block_node.value

    size_val = _get_literal_int(size_node)
    if size_val is None:
        compiler.error(f"{caller_name} size must be a positive integer literal", size_node)
    if size_val <= 0:
        compiler.error(f"{caller_name} size must be a positive integer (> 0), got {size_val}", size_node)

    dtype_str = "int"
    if dtype_node is not None:
        canon, raw = _extract_dtype_ast(dtype_node)
        if raw is None:
            compiler.error(
                f"{caller_name} dtype must be a supported type name or string (e.g. dtype=float, dtype=Item)",
                dtype_node,
            )
        if canon is None or canon not in BLOCK_ARRAY_DTYPES:
            compiler.error(format_block_array_dtype_error(caller_name, raw, canon), dtype_node)
        dtype_str = canon
    elif generic_slice_node is not None:
        if generic_dtype_canon is None or generic_dtype_canon not in BLOCK_ARRAY_DTYPES:
            compiler.error(
                format_block_array_dtype_error(caller_name, generic_dtype_raw, generic_dtype_canon),
                generic_slice_node,
            )
        dtype_str = generic_dtype_canon

    return block_name, size_val, dtype_str


def _parse_beta_array_call(
    compiler: "Compiler", call: ast.Call, loc: SourceLocation
) -> tuple[str, Any]:
    """Parse and validate arguments to unified Array(...), dispatching to either LocalArray or BlockArray."""
    valid_kwargs = {"block", "size", "dtype", "default"}
    for kw in call.keywords:
        if kw.arg not in valid_kwargs:
            compiler.error(f"unexpected keyword argument '{kw.arg}' in Array()", kw)

    pos_args = list(call.args)
    if len(pos_args) > 3:
        compiler.error(
            f"Array() takes at most 3 arguments, got {len(call.args) + len(call.keywords)}",
            call,
        )

    # Determine backend: "block" vs "local"
    is_block = False
    if len(pos_args) >= 1:
        first_arg = pos_args[0]
        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, bool):
            compiler.error(f"Array size must be a positive integer literal, got {first_arg.value!r}", first_arg)
        elif isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
            is_block = True
        elif _get_literal_int(first_arg) is not None or (
            isinstance(first_arg, ast.UnaryOp) and isinstance(first_arg.op, ast.USub)
        ):
            is_block = False
        else:
            compiler.error("Array() first argument must be a string (block name) or integer (size)", first_arg)
    else:
        if any(kw.arg == "block" for kw in call.keywords):
            is_block = True
        elif any(kw.arg in ("size", "default") for kw in call.keywords):
            is_block = False
        else:
            compiler.error("missing required argument 'size' in Array()", call)

    if is_block:
        for kw in call.keywords:
            if kw.arg == "default":
                compiler.error(
                    "argument 'default' is only supported for in-register LocalArray, not BlockArray; use .fill() for BlockArray",
                    kw,
                )
        block_name, size_val, dtype_val = _parse_block_array_call(compiler, call, loc, caller_name="Array")
        return ("block", (block_name, size_val, dtype_val))
    else:
        for kw in call.keywords:
            if kw.arg == "block":
                compiler.error(
                    "Array() received unexpected 'block' argument when size is passed as first positional argument",
                    kw,
                )
        size_val, dtype_val, default_node = _parse_local_array_call(compiler, call, loc, caller_name="Array")
        return ("local", (size_val, dtype_val, default_node))


# ---------------------------------------------------------------------------
# Compile-Time Element Type Classification & Hardware-Honest Validation
# ---------------------------------------------------------------------------


def _classify_array_value(
    compiler: "Compiler | _CompilerIntrinsicsMixin",
    node: ast.AST,
) -> tuple[str | None, ContentDef | None]:
    """Classify the static element kind of ``node`` when provable at compile time.

    Returns ``(kind, content_def)`` where ``kind`` is a canonical dtype string
    (or ``"null"``) if statically known, or ``None`` for opaque runtime expressions.
    """
    if isinstance(node, ast.Constant):
        v = node.value
        if v is None:
            return ("null", None)
        if isinstance(v, bool):
            return ("bool", None)
        if isinstance(v, int):
            return ("int", None)
        if isinstance(v, float):
            return ("float", None)
        if isinstance(v, str):
            return ("str", None)
        return (None, None)

    if _get_literal_int(node) is not None:
        return ("int", None)
    if _is_literal_float(node):
        return ("float", None)

    if isinstance(node, ast.Name):
        if node.id == "null":
            return ("null", None)
        return (None, None)

    if isinstance(node, ast.Attribute):
        # 1. mlog.content attribute chain (items.copper, content.units.dagger, ...)
        resolved = resolve_content_attr_chain(
            node,
            compiler.content_module_aliases,
            compiler.content_collection_aliases,
            compiler.filename,
        )
        if resolved is not None:
            rkind, _coll, cdef, prop_name = resolved
            if rkind == "def" and cdef is not None:
                mapped = _CONTENT_TYPE_TO_DTYPE.get(cdef.content_type, str(cdef.content_type.value))
                return (mapped, cdef)
            if rkind == "prop" and cdef is not None and prop_name is not None:
                pval = getattr(cdef, prop_name)
                if pval is None:
                    return ("null", None)
                if isinstance(pval, bool):
                    return ("bool", None)
                if isinstance(pval, int):
                    return ("int", None)
                if isinstance(pval, float):
                    return ("float", None)
                if isinstance(pval, str):
                    return ("str", None)
            return (None, None)

        if isinstance(node.value, ast.Name):
            ns = node.value.id
            # 2. Vars.* built-in entities
            if ns == "Vars":
                if node.attr == "unit":
                    return ("unit", None)
                if node.attr == "this":
                    return ("building", None)
                return (None, None)
            # 3. Legacy registry enums (Items.COPPER, Units.DAGGER, ...)
            if ns in _REGISTRY_ENUM_TO_DTYPE_AND_COLL:
                dt, coll_name = _REGISTRY_ENUM_TO_DTYPE_AND_COLL[ns]
                reg = ENUM_CLASS_TO_REGISTRY.get(ns)
                cdef = None
                if reg is not None:
                    entry = reg.by_source_name.get(node.attr.upper())
                    if entry is not None:
                        coll = getattr(_content_db, coll_name, None)
                        if coll is not None:
                            cdef = coll.by_token(entry.mlog_token)
                return (dt, cdef)
            # 4. User-defined IntEnum members
            if compiler.constant_registry.has_namespace(ns):
                return ("int", None)
        return (None, None)

    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        arr_name = node.value.id
        const_elem = compiler._resolve_const_tuple_subscript(node)
        if const_elem is not None:
            return _classify_array_value(compiler, const_elem)
        larr = compiler.allocator.get_local_array(arr_name)
        if larr is not None:
            return (None if larr.dtype == "any" else larr.dtype, None)
        barr = compiler.allocator.get_array(arr_name)
        if barr is not None:
            return (None if barr.dtype == "any" else barr.dtype, None)
        return (None, None)

    if isinstance(node, ast.Call):
        fn = node.func
        if isinstance(fn, ast.Name):
            fid = fn.id
            if fid == "packcolor":
                return ("color", None)
            if fid == "getlink":
                return ("building", None)
            if fid in ("radar", "uradar"):
                return ("unit", None)
            if (
                fid == "raw"
                and len(node.args) == 1
                and not node.keywords
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                tok = node.args[0].value
                if tok == "@unit":
                    return ("unit", None)
                if tok == "@this":
                    return ("building", None)
                cdef = _content_db.by_token(tok)
                if cdef is not None:
                    mapped = _CONTENT_TYPE_TO_DTYPE.get(cdef.content_type, str(cdef.content_type.value))
                    return (mapped, cdef)
        elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            ns = fn.value.id
            if ns == "lookup" and fn.attr in _LOOKUP_METHOD_TO_DTYPE:
                return (_LOOKUP_METHOD_TO_DTYPE[fn.attr], None)
            if ns == "fetch" and fn.attr in _FETCH_METHOD_TO_DTYPE:
                return (_FETCH_METHOD_TO_DTYPE[fn.attr], None)

    return (None, None)


def _describe_value_kind(kind: str) -> str:
    """Format a human-readable description for a classified value kind."""
    descriptions = {
        "int": "integer literal",
        "float": "float literal",
        "bool": "boolean literal",
        "str": "string literal",
        "null": "null",
    }
    if kind in descriptions:
        return descriptions[kind]
    return f"value of type '{DTYPE_DISPLAY_NAME.get(kind, kind)}'"


def _validate_array_value(
    compiler: "Compiler | _CompilerIntrinsicsMixin",
    arr_type_name: str,
    dtype: str,
    value_node: ast.AST,
    *,
    is_block_array: bool,
) -> int | None:
    """Validate ``value_node`` against array ``dtype`` at compile time.

    Returns a static integer ``logic_id`` when ``is_block_array`` is True,
    ``dtype`` is a ``logic_id``-backed content type, and ``value_node`` is a
    known static content reference; otherwise returns ``None``.
    """
    if dtype == "any":
        return None

    val_kind, cdef = _classify_array_value(compiler, value_node)
    if val_kind is None:
        return None

    if dtype == "int":
        if val_kind == "int":
            return None
        if val_kind in ("float", "str", "bool"):
            compiler.error(
                f"{arr_type_name} only stores integers; {_describe_value_kind(val_kind)} is not supported",
                value_node,
            )
        compiler.error(
            f"{arr_type_name} only stores integers; {_describe_value_kind(val_kind)} is not supported",
            value_node,
        )

    if dtype == "float":
        if val_kind in ("float", "int"):
            return None
        compiler.error(
            f"{arr_type_name} of type 'float' only stores numbers; {_describe_value_kind(val_kind)} is not supported",
            value_node,
        )

    if dtype == "bool":
        if val_kind == "bool":
            return None
        compiler.error(
            f"{arr_type_name} of type 'bool' only stores booleans; {_describe_value_kind(val_kind)} is not supported",
            value_node,
        )

    if dtype == "str":
        if val_kind in ("str", "null"):
            return None
        compiler.error(
            f"{arr_type_name} of type 'str' only stores strings; {_describe_value_kind(val_kind)} is not supported",
            value_node,
        )

    if dtype == "color":
        if val_kind in ("color", "int", "float"):
            return None
        compiler.error(
            f"{arr_type_name} of type 'color' only stores packed RGBA colors (e.g. packcolor(...)); "
            f"{_describe_value_kind(val_kind)} is not supported",
            value_node,
        )

    # In-game content & runtime entity types
    if val_kind == "null":
        if not is_block_array:
            return None
        compiler.error(
            f"{arr_type_name} of type '{dtype}' stores numeric logic_id values and cannot store null; "
            f"use LocalArray[{DTYPE_DISPLAY_NAME.get(dtype, dtype)}] to store nullable references",
            value_node,
        )

    if val_kind != dtype:
        hint = ""
        if dtype == "unit" and val_kind == "unit_type":
            hint = " (use UnitType for unit type references)"
        elif dtype == "building" and val_kind == "block":
            hint = " (use Block for block type references)"
        elif dtype == "unit_type" and val_kind == "unit":
            hint = " (use Unit for live unit handles)"
        elif dtype == "block" and val_kind == "building":
            hint = " (use Building for live building handles)"
        compiler.error(
            f"{arr_type_name} of type '{dtype}' cannot store {_describe_value_kind(val_kind)}{hint}",
            value_node,
        )

    # For logic_id-backed BlockArray, check static content logic_id availability
    if is_block_array and dtype in BLOCK_ARRAY_LOGIC_ID_LOOKUP and cdef is not None:
        if cdef.logic_id is None:
            disp = DTYPE_DISPLAY_NAME.get(dtype, dtype)
            compiler.error(
                f"cannot store '{cdef.name}' in {arr_type_name} of type '{dtype}': "
                f"content has no Mindustry logic_id (use LocalArray[{disp}] instead)",
                value_node,
            )
        return cdef.logic_id

    return None

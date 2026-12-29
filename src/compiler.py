"""Compiler: lowers validated Python AST to intermediate representation (IR)."""

import ast
import difflib
import math
import re
from collections.abc import Callable
from typing import Any, Optional, Union

from .allocator import MemoryBlockAllocator
from .constants import NamedConstantRegistry
from .content import ContentDef, ContentType
from .errors import CompileError, SourceLocation
from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet
from .mlog_registry import (
    BUILTIN_VARIABLES_DATA,
    ENUM_CLASS_TO_REGISTRY,
    REG_ALIGN,
    REG_CONDITIONS,
    REG_CONTROL_PROPERTIES,
    REG_CUTSCENE_ACTIONS,
    REG_DRAW_TYPES,
    REG_FETCH_TYPES,
    REG_LOGIC_FX,
    REG_LOGIC_OPS,
    REG_LOGIC_RULES,
    REG_LOOKUP_TYPES,
    REG_MARKER_CONTROLS,
    REG_MARKER_TYPES,
    REG_MESSAGE_TYPES,
    REG_QUERY_SHAPES,
    REG_QUERY_TYPES,
    REG_RADAR_SORTS,
    REG_RADAR_TARGETS,
    REG_SENSOR_PROPERTIES,
    REG_STATUS_EFFECTS,
    REG_TEAMS,
    REG_TILE_LAYERS,
    REG_UNIT_CONTROL,
    REG_UNIT_TYPES,
    REG_WEATHERS,
    BaseRegistry,
)
from .parser import (
    get_loc,
    parse_and_validate,
    resolve_content_attr_chain,
    scan_module_imports,
)

BIN_OP_MAP = {
    ast.Add: "add",
    ast.Sub: "sub",
    ast.Mult: "mul",
    ast.Div: "div",
    ast.FloorDiv: "idiv",
    ast.Mod: "emod",
    ast.Pow: "pow",
    ast.LShift: "shl",
    ast.RShift: "shr",
    ast.BitOr: "or",
    ast.BitAnd: "and",
    ast.BitXor: "xor",
}

AUG_ASSIGN_OPS = {
    ast.Add: ("add", "+="),
    ast.Sub: ("sub", "-="),
    ast.Mult: ("mul", "*="),
    ast.Div: ("div", "/="),
    ast.FloorDiv: ("idiv", "//="),
    ast.Mod: ("emod", "%="),
    ast.Pow: ("pow", "**="),
    ast.LShift: ("shl", "<<="),
    ast.RShift: ("shr", ">>="),
    ast.BitOr: ("or", "|="),
    ast.BitAnd: ("and", "&="),
    ast.BitXor: ("xor", "^="),
}

BITWISE_BIN_OPS = frozenset((ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift))
# Precomputed immutable temporary register names to avoid per-temp f-string allocations.
_TMP_NAMES: tuple[str, ...] = tuple(f"__tmp{i}" for i in range(512))
_STR_NEEDS_ESCAPE_SEARCH = re.compile(r'[\r\n\\"]').search
_BASE_ARRAY_CTOR_NAMES = frozenset({"Array", "LocalArray", "BlockArray"})

MIN_INT64 = -9223372036854775808
MAX_INT64 = 9223372036854775807
# IEEE-754 double safe integer limits (Mindustry runtime uses double for all numbers)
MAX_SAFE_INT = (1 << 53) - 1  # 9007199254740991
MIN_SAFE_INT = -MAX_SAFE_INT   # -9007199254740991


def _extract_const_val(node: ast.AST) -> tuple[bool, object]:
    """Extract constant literal value from an AST node if it is a pure constant literal.
    Supports ast.Constant, as well as literal signed numbers (ast.UnaryOp with USub/UAdd).
    """
    t = type(node)
    if t is ast.Constant:
        val = node.value  # type: ignore[attr-defined]
        if isinstance(val, (int, float, str)) or val is None:
            return True, val
        return False, None
    if t is ast.UnaryOp:
        op_t = type(node.op)  # type: ignore[attr-defined]
        operand = node.operand  # type: ignore[attr-defined]
        if type(operand) is ast.Constant:
            val = operand.value
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                if op_t is ast.USub:
                    return True, -val
                if op_t is ast.UAdd:
                    return True, val
    return False, None


_INVALID_CONST_UNARY = object()


def _extract_validation_const(node: ast.AST) -> tuple[bool, object]:
    """Extract any compile-time constant literal or pure unary constant expression.

    Superset of ``_extract_const_val`` used by intrinsic argument validators so
    ``bytes``, ``complex``, ``Ellipsis``, and unary operations applied to pure
    constants (e.g. ``+True``, ``-True``, ``~True``, ``not True``, ``-1j``,
    ``+'@rain'``) cannot slip past Group B validation as unvalidated operands.
    """
    is_const, val = _extract_const_val(node)
    if is_const:
        return True, val
    t = type(node)
    if t is ast.Constant:
        return True, node.value  # type: ignore[attr-defined]
    if t is ast.UnaryOp:
        op_t = type(node.op)  # type: ignore[attr-defined]
        ok, inner = _extract_validation_const(node.operand)  # type: ignore[attr-defined]
        if ok:
            if inner is not _INVALID_CONST_UNARY:
                if op_t is ast.UAdd and isinstance(inner, (int, float, complex)):
                    return True, +inner
                if op_t is ast.USub and isinstance(inner, (int, float, complex)):
                    return True, -inner
                if op_t is ast.Invert and isinstance(inner, int):
                    return True, ~int(inner)
                if op_t is ast.Not:
                    return True, (not inner)
            return True, _INVALID_CONST_UNARY
    return False, None


def _constant_truthiness(node: ast.AST) -> Optional[bool]:
    """Return compile-time Mindustry truthiness (True/False) if provably pure, else None.

    Mindustry treats all string values (including "") as truthy ("" != 0),
    so strings always return None here to defer to runtime evaluation and
    avoid applying Python string truthiness rules. Non-finite floats (NaN/Inf)
    also return None because Mindustry does not support non-finite literals.
    """
    ok, val = _extract_const_val(node)
    if ok:
        vt = type(val)
        if vt is bool:
            return val is True
        if vt is int:
            return val != 0
        if vt is float:
            if math.isnan(val) or math.isinf(val):
                return None
            return val != 0.0
        if val is None:
            return False
        # Strings (including "") are truthy in Mindustry; defer to runtime.
        return None

    nt = type(node)
    if nt is ast.UnaryOp and type(node.op) is ast.Not:
        inner = _constant_truthiness(node.operand)
        return None if inner is None else (not inner)

    if nt is ast.BoolOp:
        op_t = type(node.op)
        if op_t is ast.And:
            for val_node in node.values:
                t = _constant_truthiness(val_node)
                if t is False:
                    return False
                if t is None:
                    return None
            return True
        elif op_t is ast.Or:
            for val_node in node.values:
                t = _constant_truthiness(val_node)
                if t is True:
                    return True
                if t is None:
                    return None
            return False

    return None


def _is_constant_true(node: ast.AST) -> bool:
    """Check if node is guaranteed to be a pure compile-time constant true expression without side effects."""
    return _constant_truthiness(node) is True



def _is_literal_float(node: ast.AST) -> bool:
    """Check if node is an explicit float literal."""
    t = type(node)
    if t is ast.Constant:
        return type(node.value) is float
    if t is ast.UnaryOp:
        op_t = type(node.op)
        if op_t is ast.USub or op_t is ast.UAdd:
            operand = node.operand
            return type(operand) is ast.Constant and type(operand.value) is float
    return False


def _get_literal_int(node: ast.AST) -> Optional[int]:
    """Extract integer value if node is a literal integer or negated literal integer."""
    t = type(node)
    if t is ast.Constant:
        val = node.value
        return val if type(val) is int else None
    if t is ast.UnaryOp:
        op_t = type(node.op)
        operand = node.operand
        if type(operand) is ast.Constant:
            val = operand.value
            if type(val) is int:
                if op_t is ast.USub:
                    return -val
                if op_t is ast.UAdd:
                    return val
    return None


def _for_range_guaranteed_nonempty(
    static_start: Optional[int],
    static_stop: Optional[int],
    static_step: Optional[int],
) -> bool:
    """Return True iff ``range(start, stop, step)`` is proven to run at least once.

    Uses IEEE-754 double comparison semantics matching Mindustry v160.7 ``ConditionOp``.
    """
    if static_start is None or static_stop is None or static_step is None:
        return False
    if static_step == 0:
        return False
    f_start = float(static_start)
    f_stop = float(static_stop)
    if static_step > 0:
        return f_start < f_stop
    return f_start > f_stop


# Maximum extra static instructions allowed when duplicating a pure ``while``
# condition for guarded loop rotation. Simple comparisons and truthiness checks
# have cost 0 (zero static bloat because the unconditional back-jump is removed).
_MAX_ROTATE_COND_EXTRA_INSTRS = 2

CMP_OP_MAP = {
    ast.Eq: "equal",
    ast.NotEq: "notEqual",
    ast.Lt: "lessThan",
    ast.LtE: "lessThanEq",
    ast.Gt: "greaterThan",
    ast.GtE: "greaterThanEq",
    ast.Is: "strictEqual",
    ast.IsNot: "notEqual",
}

CMP_OP_INVERSE_MAP = {
    ast.Eq: "notEqual",
    ast.NotEq: "equal",
    ast.Lt: "greaterThanEq",
    ast.LtE: "greaterThan",
    ast.Gt: "lessThanEq",
    ast.GtE: "lessThan",
    ast.Is: "notEqual",
    ast.IsNot: "strictEqual",
}

OP_METHOD_NAME_MAP = {
    "abs": "abs",
    "sign": "sign",
    "log": "log",
    "log10": "log10",
    "log_10": "log10",
    "floor": "floor",
    "ceil": "ceil",
    "round": "round",
    "sqrt": "sqrt",
    "rand": "rand",
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "asin": "asin",
    "acos": "acos",
    "atan": "atan",
    "add": "add",
    "sub": "sub",
    "mul": "mul",
    "div": "div",
    "idiv": "idiv",
    "mod": "mod",
    "emod": "emod",
    "pow": "pow",
    "equal": "equal",
    "not_equal": "notEqual",
    "notEqual": "notEqual",
    "land": "land",
    "less_than": "lessThan",
    "lessThan": "lessThan",
    "less_than_eq": "lessThanEq",
    "lessThanEq": "lessThanEq",
    "greater_than": "greaterThan",
    "greaterThan": "greaterThan",
    "greater_than_eq": "greaterThanEq",
    "greaterThanEq": "greaterThanEq",
    "strict_equal": "strictEqual",
    "strictEqual": "strictEqual",
    "shl": "shl",
    "shr": "shr",
    "ushr": "ushr",
    "xor": "xor",
    "max": "max",
    "min": "min",
    "angle": "angle",
    "angle_diff": "angleDiff",
    "angleDiff": "angleDiff",
    "len": "len",
    "length": "len",
    "noise": "noise",
    "logn": "logn",
}



def _is_pure_expression(node: ast.AST) -> bool:
    """Return True if node is guaranteed to be pure (no side effects, no potential runtime errors like division by zero)."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return True
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, (ast.UAdd, ast.USub, ast.Not, ast.Invert)):
            return _is_pure_expression(node.operand)
        return False
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if isinstance(node.right, ast.Constant) and isinstance(node.right.value, (int, float)) and node.right.value != 0:
                return _is_pure_expression(node.left)
            return False
        return _is_pure_expression(node.left) and _is_pure_expression(node.right)
    if isinstance(node, ast.Compare):
        if len(node.ops) == 1 and len(node.comparators) == 1:
            return _is_pure_expression(node.left) and _is_pure_expression(node.comparators[0])
        return False
    if isinstance(node, ast.IfExp):
        return _is_pure_expression(node.test) and _is_pure_expression(node.body) and _is_pure_expression(node.orelse)
    return False


def _can_use_select(node: ast.IfExp) -> bool:
    """Check if Python ternary can safely lower to Mindustry select opcode preserving semantics."""
    return (
        _is_pure_expression(node.test)
        and _is_pure_expression(node.body)
        and _is_pure_expression(node.orelse)
    )


class RawValue:
    """Wrapper indicating an explicitly unvalidated raw token from raw()."""

    def __init__(self, val: str):
        self.val = val

    def __str__(self) -> str:
        return self.val


def _parse_array_call(compiler: "Compiler", call: ast.Call, loc: SourceLocation) -> tuple[str, int, str]:
    """Parse and validate arguments to Array(block, size, dtype=...) or Array(block, size=..., dtype=...)."""
    block_node = None
    size_node = None
    dtype_node = None

    for kw in call.keywords:
        if kw.arg == "size":
            size_node = kw.value
        elif kw.arg == "block":
            block_node = kw.value
        elif kw.arg == "dtype":
            dtype_node = kw.value
        else:
            compiler.error(f"unexpected keyword argument '{kw.arg}' in Array()", kw)

    pos_args = list(call.args)
    if len(pos_args) > 3:
        compiler.error(f"Array() takes at most 3 arguments, got {len(call.args) + len(call.keywords)}", call)

    # Positional mapping: pos 0 -> block, pos 1 -> size, pos 2 -> dtype
    kw_names = {kw.arg for kw in call.keywords if kw.arg}
    if len(pos_args) >= 1:
        if "block" in kw_names:
            compiler.error("duplicate argument 'block' in Array() (passed as both positional and keyword argument)", call)
        block_node = pos_args[0]
    if len(pos_args) >= 2:
        if "size" in kw_names:
            compiler.error("duplicate argument 'size' in Array() (passed as both positional and keyword argument)", call)
        size_node = pos_args[1]
    if len(pos_args) >= 3:
        if "dtype" in kw_names:
            compiler.error("duplicate argument 'dtype' in Array() (passed as both positional and keyword argument)", call)
        dtype_node = pos_args[2]

    if block_node is None:
        compiler.error("missing required argument 'block' in Array()", call)
    if size_node is None:
        compiler.error("missing required argument 'size' in Array()", call)

    if not (isinstance(block_node, ast.Constant) and isinstance(block_node.value, str)):
        compiler.error("Array memory block must be a string literal (e.g. 'cell1', 'bank1')", block_node)
    block_name = block_node.value

    size_val = _get_literal_int(size_node)
    if size_val is None:
        compiler.error("Array size must be a positive integer literal", size_node)
    if size_val <= 0:
        compiler.error(f"Array size must be a positive integer (> 0), got {size_val}", size_node)

    dtype_str = "int"
    if dtype_node is not None:
        if isinstance(dtype_node, ast.Name):
            dtype_str = dtype_node.id
        elif isinstance(dtype_node, ast.Constant) and isinstance(dtype_node.value, str):
            dtype_str = dtype_node.value.lower()
        else:
            compiler.error("Array dtype must be int, float, or bool (e.g. dtype=float)", dtype_node)

        if dtype_str not in ("int", "float", "bool"):
            compiler.error(f"unsupported Array dtype '{dtype_str}': expected int, float, or bool", dtype_node)

    return block_name, size_val, dtype_str


def _is_local_array_constructor(func_node: ast.AST) -> bool:
    """Check if an AST node represents a LocalArray constructor call."""
    if isinstance(func_node, ast.Subscript):
        func_node = func_node.value
    if isinstance(func_node, ast.Name) and func_node.id == "LocalArray":
        return True
    return isinstance(func_node, ast.Attribute) and func_node.attr == "LocalArray"


def _parse_local_array_call(
    compiler: "Compiler", call: ast.Call, loc: SourceLocation, caller_name: str = "LocalArray"
) -> tuple[int, str, Optional[ast.AST]]:
    """Parse and validate arguments to LocalArray(size, default=..., dtype=...)."""
    size_node = None
    default_node = None
    dtype_node = None

    # Check for generic subscript dtype, e.g. LocalArray[float](...)
    generic_dtype = None
    if isinstance(call.func, ast.Subscript):
        slice_node = call.func.slice
        if isinstance(slice_node, ast.Name):
            generic_dtype = slice_node.id.lower()
        elif isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            generic_dtype = slice_node.value.lower()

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
            compiler.error(f"duplicate argument 'size' in {caller_name}() (passed as both positional and keyword argument)", call)
        size_node = pos_args[0]
    if len(pos_args) >= 2:
        if "default" in kw_names:
            compiler.error(f"duplicate argument 'default' in {caller_name}() (passed as both positional and keyword argument)", call)
        default_node = pos_args[1]
    if len(pos_args) >= 3:
        if "dtype" in kw_names:
            compiler.error(f"duplicate argument 'dtype' in {caller_name}() (passed as both positional and keyword argument)", call)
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
        if isinstance(dtype_node, ast.Name):
            dtype_str = dtype_node.id.lower()
        elif isinstance(dtype_node, ast.Constant) and isinstance(dtype_node.value, str):
            dtype_str = dtype_node.value.lower()
        else:
            compiler.error(f"{caller_name} dtype must be int, float, bool, str, or any (e.g. dtype=float)", dtype_node)
    elif generic_dtype is not None:
        dtype_str = generic_dtype

    if dtype_str not in ("int", "float", "bool", "str", "any"):
        compiler.error(f"unsupported {caller_name} dtype '{dtype_str}': expected int, float, bool, str, or any", dtype_node or call)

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

    # Check for generic subscript dtype, e.g. BlockArray[float](...)
    generic_dtype = None
    if isinstance(call.func, ast.Subscript):
        slice_node = call.func.slice
        if isinstance(slice_node, ast.Name):
            generic_dtype = slice_node.id.lower()
        elif isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            generic_dtype = slice_node.value.lower()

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
            compiler.error(f"duplicate argument 'block' in {caller_name}() (passed as both positional and keyword argument)", call)
        block_node = pos_args[0]
    if len(pos_args) >= 2:
        if "size" in kw_names:
            compiler.error(f"duplicate argument 'size' in {caller_name}() (passed as both positional and keyword argument)", call)
        size_node = pos_args[1]
    if len(pos_args) >= 3:
        if "dtype" in kw_names:
            compiler.error(f"duplicate argument 'dtype' in {caller_name}() (passed as both positional and keyword argument)", call)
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
        if isinstance(dtype_node, ast.Name):
            dtype_str = dtype_node.id.lower()
        elif isinstance(dtype_node, ast.Constant) and isinstance(dtype_node.value, str):
            dtype_str = dtype_node.value.lower()
        else:
            compiler.error(f"{caller_name} dtype must be int, float, bool, str, unit, block, or any (e.g. dtype=float)", dtype_node)
    elif generic_dtype is not None:
        dtype_str = generic_dtype

    valid_dtypes = ("int", "float", "bool", "str", "unit", "block", "any")
    if dtype_str not in valid_dtypes:
        compiler.error(
            f"unsupported {caller_name} dtype '{dtype_str}': expected one of {', '.join(valid_dtypes)}",
            dtype_node or call,
        )

    return block_name, size_val, dtype_str


def _parse_beta_array_call(
    compiler: "Compiler", call: ast.Call, loc: SourceLocation
) -> tuple[str, Any]:
    """Parse and validate arguments to beta.Array(...), dispatching to either LocalArray or BlockArray."""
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


_CF_SKIP_STMT_TYPES = frozenset({
    ast.Pass,
    ast.Break,
    ast.Continue,
    ast.Import,
    ast.ImportFrom,
    ast.ClassDef,
})


def _make_const_node(value: object, src_node: ast.AST) -> ast.Constant:
    """Create an ast.Constant copying source coordinates without ast.copy_location overhead."""
    new_node = ast.Constant(value=value)
    try:
        new_node.lineno = src_node.lineno  # type: ignore[attr-defined]
        new_node.col_offset = src_node.col_offset  # type: ignore[attr-defined]
        new_node.end_lineno = src_node.end_lineno  # type: ignore[attr-defined]
        new_node.end_col_offset = src_node.end_col_offset  # type: ignore[attr-defined]
    except AttributeError:
        ast.copy_location(new_node, src_node)
    return new_node


class ConstantFolder(ast.NodeTransformer):
    """AST transformer that safely folds pure compile-time constant expressions.

    Strictly preserves Python and Mindustry runtime semantics:
    - Arithmetic operations (+, -, *, /, //, %, **) on numbers and + on strings
    - Bitwise operations (&, |, ^, <<, >>) within IEEE-754 safe integer bounds
    - Unary operations (+, -, not)
    - Comparison operations (==, !=, <, <=, >, >=, is, is not) between literals
    - Boolean operations (and, or)
    - Preserves exact source location on folded nodes
    - Skips folding when operations may divide by zero or exceed IEEE-754 safe integer
      boundaries [-9007199254740991, 9007199254740991].
    - Raises CompileError when modulo by literal zero occurs.
    - Preserves -2**63 (-9223372036854775808), dynamic unary minus (-x), and bitwise not (~x) for native instruction lowering.
    - Preserves intrinsic min() and max() function calls for runtime op dispatch.
    - Never modifies control flow or performs dead code elimination.
    """

    def __init__(self, filename: str = "<stdin>", constant_registry: Optional[NamedConstantRegistry] = None):
        super().__init__()
        self.filename = filename
        self.constant_registry = constant_registry

    def _fold_stmts(self, stmts: list[ast.stmt]) -> None:
        for i, stmt in enumerate(stmts):
            folded = self._fold_stmt(stmt)
            if folded is not stmt:
                stmts[i] = folded  # type: ignore[assignment]

    def _fold_stmt(self, stmt: ast.stmt) -> ast.stmt:
        t = type(stmt)
        if t in _CF_SKIP_STMT_TYPES:
            return stmt
        if t is ast.Assign:
            stmt.value = self._fold_expr(stmt.value)  # type: ignore[attr-defined]
            for tgt in stmt.targets:  # type: ignore[attr-defined]
                if type(tgt) is ast.Subscript:
                    tgt.slice = self._fold_expr(tgt.slice)
            return stmt
        if t is ast.AugAssign:
            stmt.value = self._fold_expr(stmt.value)  # type: ignore[attr-defined]
            tgt = stmt.target  # type: ignore[attr-defined]
            if type(tgt) is ast.Subscript:
                tgt.slice = self._fold_expr(tgt.slice)
            return stmt
        if t is ast.Expr:
            stmt.value = self._fold_expr(stmt.value)  # type: ignore[attr-defined]
            return stmt
        if t is ast.If:
            stmt.test = self._fold_expr(stmt.test)  # type: ignore[attr-defined]
            self._fold_stmts(stmt.body)  # type: ignore[attr-defined]
            self._fold_stmts(stmt.orelse)  # type: ignore[attr-defined]
            return stmt
        if t is ast.While:
            stmt.test = self._fold_expr(stmt.test)  # type: ignore[attr-defined]
            self._fold_stmts(stmt.body)  # type: ignore[attr-defined]
            self._fold_stmts(stmt.orelse)  # type: ignore[attr-defined]
            return stmt
        if t is ast.For:
            stmt.iter = self._fold_expr(stmt.iter)  # type: ignore[attr-defined]
            tgt = stmt.target  # type: ignore[attr-defined]
            if type(tgt) is ast.Subscript:
                tgt.slice = self._fold_expr(tgt.slice)
            self._fold_stmts(stmt.body)  # type: ignore[attr-defined]
            self._fold_stmts(stmt.orelse)  # type: ignore[attr-defined]
            return stmt
        if t is ast.Return:
            if stmt.value is not None:  # type: ignore[attr-defined]
                stmt.value = self._fold_expr(stmt.value)  # type: ignore[attr-defined]
            return stmt
        if t is ast.FunctionDef:
            self._fold_stmts(stmt.body)  # type: ignore[attr-defined]
            return stmt
        return self.generic_visit(stmt)  # type: ignore[return-value]

    def _fold_expr(self, node: ast.expr) -> ast.expr:
        t = type(node)
        if t is ast.Constant or t is ast.Name:
            return node
        if t is ast.BinOp:
            node.left = self._fold_expr(node.left)  # type: ignore[attr-defined]
            node.right = self._fold_expr(node.right)  # type: ignore[attr-defined]
            return self._fold_binop(node)  # type: ignore[arg-type]
        if t is ast.UnaryOp:
            node.operand = self._fold_expr(node.operand)  # type: ignore[attr-defined]
            return self._fold_unaryop(node)  # type: ignore[arg-type]
        if t is ast.Compare:
            node.left = self._fold_expr(node.left)  # type: ignore[attr-defined]
            comps = node.comparators  # type: ignore[attr-defined]
            for i, c in enumerate(comps):
                comps[i] = self._fold_expr(c)
            return self._fold_compare(node)  # type: ignore[arg-type]
        if t is ast.BoolOp:
            vals = node.values  # type: ignore[attr-defined]
            for i, v in enumerate(vals):
                vals[i] = self._fold_expr(v)
            return self._fold_boolop(node)  # type: ignore[arg-type]
        if t is ast.IfExp:
            node.test = self._fold_expr(node.test)  # type: ignore[attr-defined]
            node.body = self._fold_expr(node.body)  # type: ignore[attr-defined]
            node.orelse = self._fold_expr(node.orelse)  # type: ignore[attr-defined]
            return self._fold_ifexp(node)  # type: ignore[arg-type]
        if t is ast.Attribute:
            if type(node.value) is not ast.Name:  # type: ignore[attr-defined]
                node.value = self._fold_expr(node.value)  # type: ignore[attr-defined]
            return self._fold_attribute(node)  # type: ignore[arg-type]
        if t is ast.Call:
            if type(node.func) is not ast.Name:  # type: ignore[attr-defined]
                node.func = self._fold_expr(node.func)  # type: ignore[attr-defined]
            args = node.args  # type: ignore[attr-defined]
            for i, a in enumerate(args):
                args[i] = self._fold_expr(a)
            for kw in node.keywords:  # type: ignore[attr-defined]
                kw.value = self._fold_expr(kw.value)
            return node
        if t is ast.Subscript:
            if type(node.value) is not ast.Name:  # type: ignore[attr-defined]
                node.value = self._fold_expr(node.value)  # type: ignore[attr-defined]
            node.slice = self._fold_expr(node.slice)  # type: ignore[attr-defined]
            return node
        if t is ast.JoinedStr:
            vals = node.values  # type: ignore[attr-defined]
            for i, v in enumerate(vals):
                vals[i] = self._fold_expr(v)
            return node
        if t is ast.FormattedValue:
            node.value = self._fold_expr(node.value)  # type: ignore[attr-defined]
            if node.format_spec is not None:  # type: ignore[attr-defined]
                node.format_spec = self._fold_expr(node.format_spec)  # type: ignore[attr-defined]
            return node
        return self.visit(node)

    def visit_Module(self, node: ast.Module):
        self._fold_stmts(node.body)
        return node

    def _fold_attribute(self, node: ast.Attribute) -> ast.expr:
        if (
            type(node.value) is ast.Name
            and self.constant_registry is not None
            and self.constant_registry.has_namespace(node.value.id)
        ):
                val = self.constant_registry.get_value(node.value.id, node.attr)
                if val is not None:
                    return _make_const_node(val, node)
        return node

    def visit_Attribute(self, node: ast.Attribute):
        if type(node.value) is not ast.Name:
            node.value = self._fold_expr(node.value)
        return self._fold_attribute(node)

    def _fold_unaryop(self, node: ast.UnaryOp) -> ast.expr:
        op_t = type(node.op)
        if op_t is ast.UAdd:
            if type(node.operand) is ast.Constant:
                val = node.operand.value
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    return _make_const_node(val, node)
        elif op_t is ast.USub:
            if type(node.operand) is ast.Constant:
                val = node.operand.value
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    if isinstance(val, int):
                        # Keep -2**63 (-9223372036854775808) for `op shl dest 1 63` lowering
                        # because Arc's parser fails on the token -9223372036854775808.
                        # Also defer out-of-range literals so format_constant raises CompileError.
                        if val != -MIN_INT64 and MIN_INT64 < -val <= MAX_INT64:
                            return _make_const_node(-val, node)
                    elif not (math.isnan(val) or math.isinf(val)):
                        return _make_const_node(-val, node)
        elif op_t is ast.Not:
            ok, val = _extract_const_val(node.operand)
            # Mindustry strings are non-null objects and always truthy when compared with 0.
            # Only fold 'not' on finite numeric, boolean, and None literals to prevent truthiness divergence.
            if ok:
                if isinstance(val, bool) or val is None:
                    return _make_const_node(not val, node)
                if isinstance(val, int):
                    return _make_const_node(not val, node)
                if isinstance(val, float) and not (math.isnan(val) or math.isinf(val)):
                    return _make_const_node(not val, node)
        return node

    def visit_UnaryOp(self, node: ast.UnaryOp):
        node.operand = self._fold_expr(node.operand)
        return self._fold_unaryop(node)

    def _fold_binop(self, node: ast.BinOp) -> ast.expr:
        ok1, v1 = _extract_const_val(node.left)
        ok2, v2 = _extract_const_val(node.right)
        if not (ok1 and ok2):
            return node

        # Ensure safe integer ranges (IEEE-754 double precision in Mindustry runtime)
        if (
            isinstance(v1, int)
            and not isinstance(v1, bool)
            and (v1 < MIN_SAFE_INT or v1 > MAX_SAFE_INT)
        ):
            return node
        if (
            isinstance(v2, int)
            and not isinstance(v2, bool)
            and (v2 < MIN_SAFE_INT or v2 > MAX_SAFE_INT)
        ):
            return node

        res = None
        op_t = type(node.op)

        # Arithmetic & String
        if op_t is ast.Add:
            if isinstance(v1, (int, float)) and isinstance(v2, (int, float)) and not isinstance(v1, bool) and not isinstance(v2, bool):  # noqa: SIM114 - keep separate to preserve correlated mypy narrowing on v1 + v2
                res = v1 + v2
            elif isinstance(v1, str) and isinstance(v2, str):
                res = v1 + v2
        elif op_t is ast.Sub:
            if isinstance(v1, (int, float)) and isinstance(v2, (int, float)) and not isinstance(v1, bool) and not isinstance(v2, bool):
                res = v1 - v2
        elif op_t is ast.Mult:
            if isinstance(v1, (int, float)) and isinstance(v2, (int, float)) and not isinstance(v1, bool) and not isinstance(v2, bool):
                res = v1 * v2
        elif op_t is ast.Div:
            if (
                isinstance(v1, (int, float))
                and isinstance(v2, (int, float))
                and not isinstance(v1, bool)
                and not isinstance(v2, bool)
                and v2 != 0
            ):
                res = float(v1) / float(v2)
        elif op_t is ast.FloorDiv:
            if (
                isinstance(v1, (int, float))
                and isinstance(v2, (int, float))
                and not isinstance(v1, bool)
                and not isinstance(v2, bool)
                and v2 != 0
            ):
                res = v1 // v2
                if isinstance(v1, int) and isinstance(v2, int):
                    res = int(res)
                else:
                    res = float(res)
        elif op_t is ast.Mod:
            if isinstance(v1, (int, float)) and isinstance(v2, (int, float)) and not isinstance(v1, bool) and not isinstance(v2, bool):
                if v2 == 0:
                    raise CompileError("modulo by zero", get_loc(node, self.filename))
                if (isinstance(v1, float) and (math.isnan(v1) or math.isinf(v1))) or (isinstance(v2, float) and (math.isnan(v2) or math.isinf(v2))):
                    return node
                try:
                    if isinstance(v1, int) and isinstance(v2, int):
                        res = int(v1 % v2)
                    else:
                        py_mod = v1 % v2
                        rem1 = math.fmod(v1, v2)
                        sum_val = rem1 + v2
                        engine_mod = math.fmod(sum_val, v2)
                        if (
                            not math.isnan(py_mod)
                            and not math.isnan(engine_mod)
                            and not math.isinf(py_mod)
                            and not math.isinf(engine_mod)
                            and py_mod == engine_mod
                            and math.copysign(1.0, py_mod) == math.copysign(1.0, engine_mod)
                        ):
                            res = float(py_mod)
                        else:
                            return node
                except ZeroDivisionError:
                    raise CompileError("modulo by zero", get_loc(node, self.filename))
                except ValueError:
                    return node
        elif op_t is ast.Pow:
            if (
                isinstance(v1, (int, float))
                and isinstance(v2, (int, float))
                and not isinstance(v1, bool)
                and not isinstance(v2, bool)
                and not (v1 == 0 and v2 <= 0)
                and not (v1 < 0 and not isinstance(v2, int))
                and abs(v2) <= 100
            ):
                try:
                    calc = v1 ** v2
                    if not isinstance(calc, complex):
                        if isinstance(v1, int) and isinstance(v2, int) and v2 >= 0:
                            res = int(calc)
                        else:
                            res = float(calc)
                except (OverflowError, ZeroDivisionError, ValueError):  # skip folding on numeric error
                    pass
        elif op_t is ast.BitAnd:
            if isinstance(v1, int) and isinstance(v2, int):
                res = v1 & v2
                if isinstance(v1, bool) and isinstance(v2, bool):
                    res = bool(res)
        elif op_t is ast.BitOr:
            if isinstance(v1, int) and isinstance(v2, int):
                res = v1 | v2
                if isinstance(v1, bool) and isinstance(v2, bool):
                    res = bool(res)
        elif op_t is ast.BitXor:
            if isinstance(v1, int) and isinstance(v2, int):
                res = v1 ^ v2
                if isinstance(v1, bool) and isinstance(v2, bool):
                    res = bool(res)
        elif op_t is ast.LShift:
            if (
                isinstance(v1, int)
                and isinstance(v2, int)
                and not isinstance(v1, bool)
                and not isinstance(v2, bool)
                and 0 <= v2 < 64
            ):
                res = v1 << v2
        elif (
            op_t is ast.RShift
            and isinstance(v1, int)
            and isinstance(v2, int)
            and not isinstance(v1, bool)
            and not isinstance(v2, bool)
            and 0 <= v2 < 64
        ):
            res = v1 >> v2

        if res is not None:
            if (
                isinstance(res, int)
                and not isinstance(res, bool)
                and (res < MIN_SAFE_INT or res > MAX_SAFE_INT)
            ):
                return node
            if isinstance(res, float) and (math.isnan(res) or math.isinf(res)):
                return node
            return _make_const_node(res, node)
        return node

    def visit_BinOp(self, node: ast.BinOp):
        node.left = self._fold_expr(node.left)
        node.right = self._fold_expr(node.right)
        return self._fold_binop(node)

    def _fold_compare(self, node: ast.Compare) -> ast.expr:
        if len(node.ops) == 1 and len(node.comparators) == 1:
            ok1, v1 = _extract_const_val(node.left)
            ok2, v2 = _extract_const_val(node.comparators[0])
            if ok1 and ok2:
                if isinstance(v1, int) and not isinstance(v1, bool) and (v1 < MIN_SAFE_INT or v1 > MAX_SAFE_INT):
                    return node
                if isinstance(v2, int) and not isinstance(v2, bool) and (v2 < MIN_SAFE_INT or v2 > MAX_SAFE_INT):
                    return node
                op_t = type(node.ops[0])
                res = None
                types_ok = (
                    (isinstance(v1, (int, float)) and isinstance(v2, (int, float)))
                    or (isinstance(v1, str) and isinstance(v2, str))
                    or (isinstance(v1, bool) and isinstance(v2, bool))
                    or ((v1 is None or v2 is None) and (op_t is ast.Is or op_t is ast.IsNot))
                )
                if types_ok:
                    if op_t is ast.Eq: res = (v1 == v2)
                    elif op_t is ast.NotEq: res = (v1 != v2)
                    elif op_t is ast.Lt: res = (v1 < v2)
                    elif op_t is ast.LtE: res = (v1 <= v2)
                    elif op_t is ast.Gt: res = (v1 > v2)
                    elif op_t is ast.GtE: res = (v1 >= v2)
                    elif op_t is ast.Is: res = (v1 is v2)
                    elif op_t is ast.IsNot: res = (v1 is not v2)
                if res is not None:
                    return _make_const_node(bool(res), node)
        return node

    def visit_Compare(self, node: ast.Compare):
        node.left = self._fold_expr(node.left)
        for i, c in enumerate(node.comparators):
            node.comparators[i] = self._fold_expr(c)
        return self._fold_compare(node)

    def _fold_boolop(self, node: ast.BoolOp) -> ast.expr:
        vals: list[object] = []
        for v in node.values:
            ok, val = _extract_const_val(v)
            if not ok:
                return node
            # Mindustry strings are non-null objects and always truthy when compared with 0 ("" != 0 is true).
            # Also skip non-finite floats (NaN/Inf).
            if isinstance(val, str) or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
                return node
            vals.append(val)
        op_t = type(node.op)
        if op_t is ast.And:
            res = vals[0]
            for v in vals[1:]:
                if not res:
                    break
                res = v
            return _make_const_node(res, node)
        if op_t is ast.Or:
            res = vals[0]
            for v in vals[1:]:
                if res:
                    break
                res = v
            return _make_const_node(res, node)
        return node

    def visit_BoolOp(self, node: ast.BoolOp):
        for i, v in enumerate(node.values):
            node.values[i] = self._fold_expr(v)
        return self._fold_boolop(node)

    def _fold_ifexp(self, node: ast.IfExp) -> ast.expr:
        ok, test_val = _extract_const_val(node.test)
        if ok and (
            isinstance(test_val, (int, bool))
            or (isinstance(test_val, float) and not (math.isnan(test_val) or math.isinf(test_val)))
            or test_val is None
        ):
            target = node.body if test_val else node.orelse
            try:
                target.lineno = node.lineno  # type: ignore[attr-defined]
                target.col_offset = node.col_offset  # type: ignore[attr-defined]
                target.end_lineno = node.end_lineno  # type: ignore[attr-defined]
                target.end_col_offset = node.end_col_offset  # type: ignore[attr-defined]
            except AttributeError:
                ast.copy_location(target, node)
            return target
        return node

    def visit_IfExp(self, node: ast.IfExp):
        node.test = self._fold_expr(node.test)
        node.body = self._fold_expr(node.body)
        node.orelse = self._fold_expr(node.orelse)
        return self._fold_ifexp(node)


def fold_constants(
    tree: ast.AST,
    filename: str = "<stdin>",
    constant_registry: Optional[NamedConstantRegistry] = None,
) -> ast.AST:
    """Fold pure compile-time constant expressions in an AST."""
    return ConstantFolder(filename, constant_registry=constant_registry).visit(tree)


class Compiler:
    """Lowers a validated Python AST into a list of IR instructions."""

    def __init__(
        self,
        filename: str = "<stdin>",
        allow_functions: bool = False,
        fold_constants: bool = True,
        comments_to_print: bool = False,
    ):
        self.filename = filename
        self.allow_functions = allow_functions
        self.fold_constants = fold_constants
        self.comments_to_print = comments_to_print
        self.instructions: list[IRNode] = []

        self._temp_counter = 0
        self._label_counter = 0
        self._loop_stack: list[tuple[str, str]] = []  # (start_label, end_label)
        self.functions: dict = {}  # name -> ast.FunctionDef
        self._current_function: Optional[str] = None
        self._current_param_names: set[str] = set()
        self.allocator = MemoryBlockAllocator()
        self._pre_allocated_arrays: set[str] = set()
        self.constant_registry = NamedConstantRegistry()
        self.beta_array_symbols: set[str] = set()
        self.beta_local_array_symbols: set[str] = set()
        self.beta_block_array_symbols: set[str] = set()
        self.legacy_array_symbols: set[str] = set()
        self.beta_module_aliases: set[str] = {"beta"}
        self.content_module_aliases: set[str] = set()
        self.content_collection_aliases: dict = {}

    def _array_constructor_kind(self, func_node: ast.AST) -> Optional[str]:
        """Return 'beta', 'legacy', 'local', 'block', or None if func_node is not an Array constructor."""
        if type(func_node) is ast.Subscript:
            func_node = func_node.value
        t = type(func_node)
        if t is ast.Name:
            fid = func_node.id
            if (
                fid not in _BASE_ARRAY_CTOR_NAMES
                and fid not in self.beta_array_symbols
                and fid not in self.beta_local_array_symbols
                and fid not in self.beta_block_array_symbols
                and fid not in self.legacy_array_symbols
            ):
                return None
            if fid in self.beta_array_symbols:
                return "beta"
            if fid in self.legacy_array_symbols or (
                fid == "Array" and fid not in self.beta_array_symbols
            ):
                return "legacy"
            if fid == "LocalArray" or fid in self.beta_local_array_symbols:
                return "local"
            if fid == "BlockArray" or fid in self.beta_block_array_symbols:
                return "block"
            return None
        if t is ast.Attribute:
            attr = func_node.attr
            if attr not in _BASE_ARRAY_CTOR_NAMES:
                return None
            val = func_node.value
            vt = type(val)
            if attr == "Array":
                if vt is ast.Name:
                    vid = val.id
                    if vid in self.beta_module_aliases or vid == "beta":
                        return "beta"
                    if vid in ("mlog", "src.mlog"):
                        return "legacy"
                elif vt is ast.Attribute and val.attr == "beta":
                    return "beta"
                return None
            if attr == "LocalArray":
                return "local"
            if attr == "BlockArray":
                return "block"
        return None

    def _is_beta_array_constructor(self, func_node: ast.AST) -> bool:
        """Check if an AST node represents a beta.Array constructor call."""
        return self._array_constructor_kind(func_node) == "beta"

    def _is_legacy_array_constructor(self, func_node: ast.AST) -> bool:
        """Check if an AST node represents a legacy from mlog import Array constructor call."""
        return self._array_constructor_kind(func_node) == "legacy"

    def _is_local_array_constructor(self, func_node: ast.AST) -> bool:
        """Check if an AST node represents a LocalArray constructor call."""
        return self._array_constructor_kind(func_node) == "local"

    def _is_block_array_constructor(self, func_node: ast.AST) -> bool:
        """Check if an AST node represents a BlockArray constructor call."""
        return self._array_constructor_kind(func_node) == "block"

    def _expr_may_read_var(self, expr: ast.AST, var_name: str) -> bool:
        """Return True if ``expr`` may read ``var_name`` (directly, via LocalArray, or via a call)."""
        t = type(expr)
        if t is ast.Constant:
            return False
        if t is ast.Name:
            return expr.id == var_name or self.format_name(expr.id, expr) == var_name
        has_local_arrays = bool(self.allocator.local_arrays)
        allow_funcs = self.allow_functions
        functions = self.functions
        stack: list[ast.AST] = [expr]
        while stack:
            node = stack.pop()
            nt = type(node)
            if nt is ast.Constant:
                continue
            if nt is ast.Name:
                nid = node.id
                if nid == var_name or self.format_name(nid, node) == var_name:
                    return True
                continue
            if nt is ast.BinOp:
                stack.append(node.right)
                stack.append(node.left)
                continue
            if nt is ast.UnaryOp:
                stack.append(node.operand)
                continue
            if nt is ast.Attribute:
                stack.append(node.value)
                continue
            if nt is ast.Compare:
                stack.extend(node.comparators)
                stack.append(node.left)
                continue
            if nt is ast.BoolOp:
                stack.extend(node.values)
                continue
            if nt is ast.IfExp:
                stack.append(node.orelse)
                stack.append(node.body)
                stack.append(node.test)
                continue
            if nt is ast.Subscript:
                val = node.value
                if has_local_arrays and type(val) is ast.Name:
                    larr_name = val.id
                    if self.allocator.get_local_array(larr_name) is not None:
                        lit_idx = _get_literal_int(node.slice)
                        if lit_idx is not None:
                            if f"{larr_name}_{lit_idx}" == var_name:
                                return True
                        elif var_name.startswith(f"{larr_name}_"):
                            return True
                stack.append(node.slice)
                stack.append(val)
                continue
            if nt is ast.Call:
                fn_node = node.func
                if type(fn_node) is ast.Name:
                    fn_id = fn_node.id
                    if fn_id == "raw":
                        return True
                    if allow_funcs and fn_id in functions:
                        return True
                for kw in node.keywords:
                    stack.append(kw.value)
                stack.extend(node.args)
                stack.append(fn_node)
                continue
            if nt is ast.JoinedStr:
                stack.extend(node.values)
                continue
            if nt is ast.FormattedValue:
                if node.format_spec is not None:
                    stack.append(node.format_spec)
                stack.append(node.value)
                continue
            stack.extend(ast.iter_child_nodes(node))
        return False

    def new_temp(self, loc: Optional[SourceLocation] = None) -> str:
        """Allocate a new deterministic temporary variable name."""
        idx = self._temp_counter
        self._temp_counter = idx + 1
        if idx < 512:
            return _TMP_NAMES[idx]
        return f"__tmp{idx}"

    def new_label(self, prefix: str = "L") -> str:
        """Allocate a new deterministic internal label name."""
        name = f"__{prefix}_{self._label_counter}"
        self._label_counter += 1
        return name

    def loc(self, node: ast.AST) -> SourceLocation:
        """Get source location for an AST node."""
        try:
            end_col = node.end_col_offset
            return SourceLocation(
                filename=self.filename,
                line=node.lineno,
                col=node.col_offset + 1,
                end_line=node.end_lineno,
                end_col=end_col + 1 if end_col is not None else None,
            )
        except AttributeError:
            return get_loc(node, self.filename)

    def error(self, msg: str, node: ast.AST):
        """Raise a CompileError at the AST node's source location."""
        raise CompileError(msg, self.loc(node))

    def validate_no_keywords(self, call: ast.Call, intrinsic_name: str) -> None:
        """Reject keyword arguments for intrinsics that do not accept them."""
        if call.keywords:
            first_kw = call.keywords[0]
            kw_name = first_kw.arg or "**kwargs"
            self.error(
                f"'{intrinsic_name}' does not accept keyword arguments, got unexpected keyword '{kw_name}'",
                first_kw,
            )

    def format_name(self, name: str, node: ast.AST) -> str:
        """Format an identifier name."""
        if name.startswith("__tmp"):
            self.error(
                f"variable name '{name}' is reserved for compiler temporaries",
                node,
            )
        local_arrays = self.allocator.local_arrays
        if local_arrays:
            for larr_name, larr in local_arrays.items():
                if name.startswith(f"{larr_name}_"):
                    suffix = name[len(larr_name) + 1:]
                    if suffix.isdigit() and 0 <= int(suffix) < larr.size:
                        self.error(
                            f"variable name '{name}' conflicts with element register of LocalArray '{larr_name}'",
                            node,
                        )
        return name

    def format_constant(
        self,
        val: object,
        loc: Optional[SourceLocation],
        is_negated: bool = False,
        error_node: Optional[ast.AST] = None,
    ) -> str:
        """Format a constant literal for mlog."""
        t = type(val)
        if t is int:
            max_limit = -MIN_INT64 if is_negated else MAX_INT64
            if val < MIN_INT64 or val > max_limit:
                err_loc = loc if loc is not None else (self.loc(error_node) if error_node is not None else SourceLocation(self.filename))
                raise CompileError(
                    f"integer literal {val} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                    err_loc,
                )
            return str(val)
        elif t is str:
            if _STR_NEEDS_ESCAPE_SEARCH(val) is None:
                return f'"{val}"'
            escaped = (
                val.replace("\r\n", "\n")
                .replace("\r", "\n")
                .replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
            )
            return f'"{escaped}"'
        elif t is float:
            return str(val)
        elif t is bool:
            return "true" if val else "false"
        elif val is None:
            return "null"
        elif val is Ellipsis:
            err_loc = loc if loc is not None else (self.loc(error_node) if error_node is not None else SourceLocation(self.filename))
            raise CompileError(
                "Ellipsis (...) is only supported as a placeholder statement, not as an expression value",
                err_loc,
            )
        elif isinstance(val, bool):
            return "true" if val else "false"
        elif isinstance(val, int):
            max_limit = -MIN_INT64 if is_negated else MAX_INT64
            if val < MIN_INT64 or val > max_limit:
                err_loc = loc if loc is not None else (self.loc(error_node) if error_node is not None else SourceLocation(self.filename))
                raise CompileError(
                    f"integer literal {val} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                    err_loc,
                )
            return str(val)
        elif isinstance(val, float):
            return str(val)
        elif isinstance(val, str):
            if _STR_NEEDS_ESCAPE_SEARCH(val) is None:
                return f'"{val}"'
            escaped = (
                val.replace("\r\n", "\n")
                .replace("\r", "\n")
                .replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("\n", "\\n")
            )
            return f'"{escaped}"'
        else:
            err_loc = loc if loc is not None else (self.loc(error_node) if error_node is not None else SourceLocation(self.filename))
            raise CompileError(f"unsupported constant value: {val!r}", err_loc)

    def compile_expr(
        self, expr: ast.expr, target_dest: Optional[str] = None, is_statement: bool = False
    ) -> str:
        """Compile an expression, optionally writing result directly to target_dest.
        Returns the variable name or literal string holding the result.
        """
        t = type(expr)

        if t is ast.Name:
            expr_id = expr.id
            if expr_id in self.allocator.arrays:
                self.error(f"cannot use Array '{expr_id}' directly in an expression; use element indexing '{expr_id}[i]'", expr)
            name_str = self.format_name(expr_id, expr)
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_=name_str, loc=self.loc(expr)))
                return target_dest
            return name_str

        elif t is ast.Constant:
            if target_dest is not None:
                loc = self.loc(expr)
                val_str = self.format_constant(expr.value, loc)
                self.instructions.append(IRSet(to=target_dest, from_=val_str, loc=loc))
                return target_dest
            return self.format_constant(expr.value, None, error_node=expr)

        elif t is ast.BinOp:
            op_cls = type(expr.op)
            op_name = BIN_OP_MAP.get(op_cls)
            if op_name is None:
                self.error(f"unsupported binary operator: {op_cls.__name__}", expr)

            # Semantic hardening: bitwise operator checks on literal operands
            if op_cls in BITWISE_BIN_OPS:
                if _is_literal_float(expr.left) or _is_literal_float(expr.right):
                    self.error(
                        f"unsupported operand type for bitwise operator {op_cls.__name__}: float literal",
                        expr,
                    )
                if op_cls is ast.LShift or op_cls is ast.RShift:
                    shift_val = _get_literal_int(expr.right)
                    if shift_val is not None:
                        if shift_val < 0:
                            self.error("negative shift count is not supported", expr)
                        elif shift_val >= 64:
                            self.error(
                                f"shift count {shift_val} >= 64 exceeds 64-bit integer width",
                                expr,
                            )

            # Compile left and right operands to temporary or literal values
            arrays = self.allocator.arrays
            local_arrays = self.allocator.local_arrays
            no_arrays = not arrays and not local_arrays

            left_node = expr.left
            lt = type(left_node)
            if lt is ast.Name and no_arrays and not left_node.id.startswith("__tmp"):
                left_val = left_node.id
            elif lt is ast.Constant and type(left_node.value) is int and MIN_INT64 <= left_node.value <= MAX_INT64:
                left_val = str(left_node.value)
            else:
                left_val = self.compile_expr(left_node)

            right_node = expr.right
            rt = type(right_node)
            if rt is ast.Name and no_arrays and not right_node.id.startswith("__tmp"):
                right_val = right_node.id
            elif rt is ast.Constant and type(right_node.value) is int and MIN_INT64 <= right_node.value <= MAX_INT64:
                right_val = str(right_node.value)
            else:
                right_val = self.compile_expr(right_node)

            loc = self.loc(expr)
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            self.instructions.append(
                IROp(op=op_name, dest=dest, a=left_val, b=right_val, loc=loc)
            )
            return dest

        elif t is ast.UnaryOp:
            op_t = type(expr.op)
            if op_t is ast.USub:
                operand = expr.operand
                if type(operand) is ast.Constant:
                    val = operand.value
                    # -2**63 (-9223372036854775808): Arc/Mindustry parser fails on token
                    # "9223372036854775808" / "-9223372036854775808".
                    # Lowering -2**63 to `op shl dest 1 63` produces exact Long.MIN_VALUE
                    # in Mindustry runtime without relying on the problematic token.
                    if type(val) is int and val == -MIN_INT64:
                        loc = self.loc(expr)
                        dest = target_dest if target_dest is not None else self.new_temp(loc)
                        self.instructions.append(
                            IROp(op="shl", dest=dest, a="1", b="63", loc=loc)
                        )
                        return dest
                    vt = type(val)
                    if (
                        vt is int or (vt is float and not (math.isnan(val) or math.isinf(val)))
                    ):
                        self.format_constant(val, None, is_negated=True, error_node=operand)
                        if target_dest is not None:
                            loc = self.loc(expr)
                            neg_str = self.format_constant(-val, loc)
                            self.instructions.append(IRSet(to=target_dest, from_=neg_str, loc=loc))
                            return target_dest
                        return self.format_constant(-val, None, error_node=expr)
                    val_str = self.format_constant(val, None, is_negated=True, error_node=operand)
                else:
                    val_str = self.compile_expr(operand)
                loc = self.loc(expr)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IROp(op="sub", dest=dest, a="0", b=val_str, loc=loc)
                )
                return dest
            elif op_t is ast.UAdd:
                return self.compile_expr(expr.operand, target_dest=target_dest)
            elif op_t is ast.Invert:
                if _is_literal_float(expr.operand):
                    self.error(
                        "unsupported operand type for bitwise Invert (~): float literal",
                        expr,
                    )
                val = self.compile_expr(expr.operand)
                loc = self.loc(expr)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IROp(op="not", dest=dest, a=val, b="0", loc=loc)
                )
                return dest
            elif op_t is ast.Not:
                val = self.compile_expr(expr.operand)
                loc = self.loc(expr)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IROp(op="equal", dest=dest, a=val, b="0", loc=loc)
                )
                return dest
            else:
                self.error(f"unsupported unary operator: {op_t.__name__}", expr)

        elif isinstance(expr, ast.Compare):
            if len(expr.ops) != len(expr.comparators) or not expr.ops:
                self.error("malformed comparison expression", expr)
            loc = self.loc(expr)
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            if len(expr.ops) > 1:
                false_lbl = self.new_label("cmp_chain_false")
                end_lbl = self.new_label("cmp_chain_end")
                self._compile_chained_compare_condition(
                    expr, true_label=None, false_label=false_lbl
                )
                self.instructions.append(IRSet(to=dest, from_="1", loc=loc))
                self.instructions.append(
                    IRJump(target=end_lbl, cond="always", a="0", b="0", loc=loc)
                )
                self.instructions.append(IRLabel(name=false_lbl, loc=loc))
                self.instructions.append(IRSet(to=dest, from_="0", loc=loc))
                self.instructions.append(IRLabel(name=end_lbl, loc=loc))
                return dest

            cmp_cls = type(expr.ops[0])
            left_val = self._compile_compare_operand(expr.left)
            right_val = self._compile_compare_operand(expr.comparators[0])

            if cmp_cls is ast.IsNot:
                # Mindustry lacks op strictNotEqual. Emitting op notEqual causes engine bugs when
                # comparing number with null (e.g. 0 not null -> 0 in JVM).
                # To guarantee 100% sound semantics: op strictEqual temp left right followed by op equal dest temp 0.
                tmp = self.new_temp(loc)
                self.instructions.append(
                    IROp(op="strictEqual", dest=tmp, a=left_val, b=right_val, loc=loc)
                )
                self.instructions.append(
                    IROp(op="equal", dest=dest, a=tmp, b="0", loc=loc)
                )
                return dest

            op_name = CMP_OP_MAP.get(cmp_cls)
            if op_name is None:
                self.error(
                    f"unsupported comparison operator: {cmp_cls.__name__}", expr
                )
            self.instructions.append(
                IROp(op=op_name, dest=dest, a=left_val, b=right_val, loc=loc)
            )
            return dest

        elif t is ast.BoolOp:
            # Use temporary accumulator to avoid prematurely overwriting target_dest
            # if subsequent expressions read the target variable (CRIT-02).
            loc = self.loc(expr)
            can_use_target_directly = (
                target_dest is not None
                and not target_dest.startswith("@")
                and not any(
                    self._expr_may_read_var(v, target_dest) for v in expr.values[1:]
                )
            )
            accum = target_dest if can_use_target_directly else self.new_temp(loc)
            end_lbl = self.new_label("boolop_end")
            op_t = type(expr.op)
            jump_cond = "equal" if op_t is ast.And else ("notEqual" if op_t is ast.Or else None)
            if jump_cond is not None:
                last_idx = len(expr.values) - 1
                for i, val in enumerate(expr.values):
                    v = self.compile_expr(val, target_dest=accum)
                    if v != accum:
                        self.instructions.append(IRSet(to=accum, from_=v, loc=loc))
                    if i < last_idx:
                        self.instructions.append(
                            IRJump(target=end_lbl, cond=jump_cond, a=accum, b="0", loc=loc)
                        )
            self.instructions.append(IRLabel(name=end_lbl, loc=loc))
            if target_dest is not None:
                if target_dest != accum:
                    self.instructions.append(IRSet(to=target_dest, from_=accum, loc=loc))
                return target_dest
            return accum

        elif t is ast.Call:
            fn_node = expr.func
            if type(fn_node) is ast.Name:
                fn_id = fn_node.id
                if self._current_param_names and fn_id in self._current_param_names:
                    self.error(
                        f"cannot call parameter '{fn_id}' as a function inside '{self._current_function}'",
                        expr,
                    )
                if not (self.allow_functions and fn_id in self.functions):
                    if fn_id == "raw":
                        return self.compile_raw_value(expr, target_dest=target_dest)
                    if fn_id == "len":
                        if len(expr.args) == 1 and type(expr.args[0]) is ast.Name:
                            arg_name = expr.args[0].id
                            if arg_name in self.allocator.arrays:
                                arr = self.allocator.arrays[arg_name]
                                size_str = str(arr.size)
                                if target_dest is not None:
                                    self.instructions.append(IRSet(to=target_dest, from_=size_str, loc=self.loc(expr)))
                                    return target_dest
                                return size_str
                            elif arg_name in self.allocator.local_arrays:
                                larr = self.allocator.local_arrays[arg_name]
                                size_str = str(larr.size)
                                if target_dest is not None:
                                    self.instructions.append(IRSet(to=target_dest, from_=size_str, loc=self.loc(expr)))
                                    return target_dest
                                return size_str
                        self.error("len() is only supported on Array objects", expr)
            return self.compile_call(
                expr, target_dest=target_dest, is_statement=is_statement
            )

        elif t is ast.Subscript:
            if not isinstance(expr.value, ast.Name):
                self.error("subscript indexing is only supported on simple array names", expr.value)
            arr_name = expr.value.id

            local_arr = self.allocator.get_local_array(arr_name)
            if local_arr is not None:
                if _is_literal_float(expr.slice):
                    self.error("array index must be an integer, got float literal", expr.slice)
                if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, str):
                    self.error("array index must be an integer, got string literal", expr.slice)
                if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, bool):
                    self.error("array index must be an integer, got boolean literal", expr.slice)

                literal_idx = _get_literal_int(expr.slice)
                if literal_idx is None:
                    self.error(
                        "LocalArray only supports compile-time static indexing; dynamic index is not supported (use BlockArray for dynamic indexing)",
                        expr.slice,
                    )

                if literal_idx < 0 or literal_idx >= local_arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {local_arr.size}) for LocalArray '{arr_name}'",
                        expr.slice,
                    )

                reg_name = f"{arr_name}_{literal_idx}"
                if target_dest is not None:
                    if target_dest != reg_name:
                        self.instructions.append(IRSet(to=target_dest, from_=reg_name, loc=self.loc(expr)))
                    return target_dest
                return reg_name

            arr = self.allocator.get_array(arr_name)
            if arr is None:
                self.error(f"'{arr_name}' is not an Array", expr.value)

            if _is_literal_float(expr.slice):
                self.error("array index must be an integer, got float literal", expr.slice)
            if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, str):
                self.error("array index must be an integer, got string literal", expr.slice)
            if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, bool):
                self.error("array index must be an integer, got boolean literal", expr.slice)

            literal_idx = _get_literal_int(expr.slice)
            arr_type_name = "BlockArray" if arr.is_block_array else "Array"
            loc = self.loc(expr)
            if literal_idx is not None:
                if literal_idx < 0 or literal_idx >= arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {arr.size}) for {arr_type_name} '{arr_name}'",
                        expr.slice,
                    )
                abs_addr = str(arr.base_offset + literal_idx)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, arr.block, abs_addr], loc=loc)
                )
                return dest
            else:
                idx_expr = self.compile_expr(expr.slice)
                if arr.base_offset == 0:
                    addr = idx_expr
                else:
                    addr = self.new_temp(loc)
                    self.instructions.append(
                        IROp(op="add", dest=addr, a=idx_expr, b=str(arr.base_offset), loc=loc)
                    )
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, arr.block, addr], loc=loc)
                )
                return dest

        elif t is ast.Attribute:
            val_str = self.compile_attribute(expr)
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_=val_str, loc=self.loc(expr)))
                return target_dest
            return val_str

        elif t is ast.IfExp:
            return self.compile_if_exp(expr, target_dest=target_dest)

        elif t is ast.JoinedStr:
            self.error("f-strings cannot be assigned to variables (Mindustry Logic only supports string formatting via the print buffer)", expr)

        self.error(f"unsupported expression type: {t.__name__}", expr)

    def compile_if_exp(self, node: ast.IfExp, target_dest: Optional[str] = None) -> str:
        """Compile a Python ternary expression (a if cond else b).

        If condition and both branches are pure expressions without side effects,
        lower directly to Mindustry 'select' opcode (select dest op comp0 comp1 a b).
        If any expression may have side effects or runtime risks (calls, variable division, subscripts),
        lower using branching jumps with strict short-circuiting.
        """
        loc = self.loc(node)
        dest = target_dest if target_dest is not None else self.new_temp(loc)

        if _can_use_select(node):
            if isinstance(node.test, ast.Compare) and len(node.test.ops) == 1 and len(node.test.comparators) == 1:
                cmp_cls = type(node.test.ops[0])
                if cmp_cls is ast.IsNot:
                    comp0 = self.compile_expr(node.test.left)
                    comp1 = self.compile_expr(node.test.comparators[0])
                    a_val = self.compile_expr(node.body)
                    b_val = self.compile_expr(node.orelse)
                    # Mindustry lacks strictNotEqual opcode. Inverting strictEqual (comp0 === comp1 ? b : a)
                    # perfectly models 'comp0 is not comp1' without falling into Mindustry's '0 not null' bug.
                    self.instructions.append(
                        IRRaw(opcode="select", args=[dest, "strictEqual", comp0, comp1, b_val, a_val], loc=loc)
                    )
                    return dest
                elif cmp_cls in CMP_OP_MAP:
                    cond_op = CMP_OP_MAP[cmp_cls]
                    comp0 = self.compile_expr(node.test.left)
                    comp1 = self.compile_expr(node.test.comparators[0])
                    a_val = self.compile_expr(node.body)
                    b_val = self.compile_expr(node.orelse)
                    self.instructions.append(
                        IRRaw(opcode="select", args=[dest, cond_op, comp0, comp1, a_val, b_val], loc=loc)
                    )
                    return dest

            if isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not):
                comp0 = self.compile_expr(node.test.operand)
                a_val = self.compile_expr(node.body)
                b_val = self.compile_expr(node.orelse)
                self.instructions.append(
                    IRRaw(opcode="select", args=[dest, "equal", comp0, "0", a_val, b_val], loc=loc)
                )
                return dest

            cond_val = self.compile_expr(node.test)
            a_val = self.compile_expr(node.body)
            b_val = self.compile_expr(node.orelse)
            self.instructions.append(
                IRRaw(opcode="select", args=[dest, "notEqual", cond_val, "0", a_val, b_val], loc=loc)
            )
            return dest

        # Branching ternary with strict short-circuiting
        else_lbl = self.new_label("tern_else")
        end_lbl = self.new_label("tern_end")

        self.compile_condition(node.test, true_label=None, false_label=else_lbl)

        body_val = self.compile_expr(node.body, target_dest=dest)
        if body_val != dest:
            self.instructions.append(IRSet(to=dest, from_=body_val, loc=loc))
        self.instructions.append(
            IRJump(target=end_lbl, cond="always", a="0", b="0", loc=loc)
        )

        self.instructions.append(IRLabel(name=else_lbl, loc=loc))
        orelse_val = self.compile_expr(node.orelse, target_dest=dest)
        if orelse_val != dest:
            self.instructions.append(IRSet(to=dest, from_=orelse_val, loc=loc))
        self.instructions.append(IRLabel(name=end_lbl, loc=loc))

        return dest

    def _resolve_content_def(self, node: ast.AST) -> Optional[ContentDef]:
        """Resolve an AST node to a static ContentDef if it is a content reference."""
        if not isinstance(node, ast.Attribute):
            return None
        resolved = resolve_content_attr_chain(
            node,
            self.content_module_aliases,
            self.content_collection_aliases,
            self.filename,
        )
        if resolved is None:
            return None
        kind, collection_name, cdef, _prop = resolved
        if kind == "collection":
            self.error(
                f"content collection '{collection_name}' cannot be used as a value; access a specific member",
                node,
            )
        if kind == "def":
            return cdef
        return None

    def _format_content_token(
        self,
        cdef: ContentDef,
        loc: SourceLocation,
        *,
        allowed_types: tuple[ContentType, ...],
        context: str,
    ) -> str:
        """Validate a ContentDef's category and return its mlog token."""
        if cdef.content_type not in allowed_types:
            expected = ", ".join(t.value for t in allowed_types)
            raise CompileError(
                f"incompatible content type '{cdef.content_type.value}' ({cdef.name}) for {context}: expected {expected}",
                loc,
            )
        if cdef.mlog_token is None:
            raise CompileError(
                f"content '{cdef.name}' ({cdef.content_type.value}) has no mlog_token and cannot be used in {context}",
                loc,
            )
        return cdef.mlog_token

    def _format_content_or_arg(
        self,
        node: ast.expr,
        *,
        allowed_types: tuple[ContentType, ...],
        context: str,
        is_ident: bool = True,
    ) -> Union[str, RawValue]:
        """Resolve a ContentDef argument with type checking or fall back to format_intrinsic_arg."""
        cdef = self._resolve_content_def(node)
        if cdef is not None:
            return self._format_content_token(
                cdef,
                self.loc(node),
                allowed_types=allowed_types,
                context=context,
            )
        return self.format_intrinsic_arg(node, is_ident=is_ident)

    def compile_attribute(self, node: ast.Attribute) -> str:
        """Compile a DSL Enum, user-defined IntEnum, Vars, or mlog.content attribute access."""
        resolved = resolve_content_attr_chain(
            node,
            self.content_module_aliases,
            self.content_collection_aliases,
            self.filename,
        )
        if resolved is not None:
            kind, collection_name, cdef, prop_name = resolved
            if kind == "collection":
                self.error(
                    f"content collection '{collection_name}' cannot be used as a value; access a specific member",
                    node,
                )
            assert cdef is not None
            if kind == "def":
                if cdef.mlog_token is None:
                    self.error(
                        f"content '{cdef.name}' ({cdef.content_type.value}) has no mlog_token and cannot be used as a runtime mlog value",
                        node,
                    )
                return cdef.mlog_token
            assert prop_name is not None
            val = getattr(cdef, prop_name)
            if prop_name == "mlog_token":
                return "null" if val is None else str(val)
            return self.format_constant(val, self.loc(node))
        if isinstance(node.value, ast.Name):
            cls_name = node.value.id
            if node.attr == "size":
                if cls_name in self.allocator.local_arrays:
                    return str(self.allocator.local_arrays[cls_name].size)
                if cls_name in self.allocator.arrays:
                    return str(self.allocator.arrays[cls_name].size)
                self.error(f"'{cls_name}' is not an Array or LocalArray", node)
            if node.attr == "capacity":
                if cls_name in self.allocator.local_arrays:
                    return str(self.allocator.local_arrays[cls_name].size)
                if cls_name in self.allocator.arrays:
                    return str(self.allocator.arrays[cls_name].capacity)
                self.error(f"'{cls_name}' is not an Array or LocalArray", node)
            if node.attr == "block":
                if cls_name in self.allocator.arrays:
                    return self.allocator.arrays[cls_name].block
                self.error(f"'{cls_name}' is not an Array backed by a block", node)
            if node.attr == "dtype":
                if cls_name in self.allocator.local_arrays:
                    return f'"{self.allocator.local_arrays[cls_name].dtype}"'
                if cls_name in self.allocator.arrays:
                    return f'"{self.allocator.arrays[cls_name].dtype}"'
                self.error(f"'{cls_name}' is not an Array or LocalArray", node)
            if cls_name == "Vars":
                token = BUILTIN_VARIABLES_DATA.get(node.attr)
                if token is None:
                    self.error(f"unknown Mindustry built-in variable: 'Vars.{node.attr}'", node)
                return token.token
            if cls_name in ENUM_CLASS_TO_REGISTRY:
                reg = ENUM_CLASS_TO_REGISTRY[cls_name]
                entry = reg.by_source_name.get(node.attr.upper())
                if entry is None:
                    matches = difflib.get_close_matches(node.attr.upper(), list(reg.by_source_name.keys()), n=1)
                    hint = f". Did you mean '{cls_name}.{matches[0]}'?" if matches else ""
                    self.error(f"unknown {cls_name} attribute '{node.attr}'{hint}", node)
                return entry.mlog_token
            if self.constant_registry.has_namespace(cls_name):
                val = self.constant_registry.get_value(cls_name, node.attr)
                if val is not None:
                    return str(val)
                ns_members = list(self.constant_registry._namespaces.get(cls_name, {}).keys())
                matches = difflib.get_close_matches(node.attr, ns_members, n=1)
                hint = f". Did you mean '{matches[0]}'?" if matches else ""
                self.error(f"enum '{cls_name}' has no member '{node.attr}'{hint}", node)
        self.error(f"unsupported attribute access '{node.attr}'", node)

    def validate_arg(
        self,
        val: Union[str, RawValue],
        registry: BaseRegistry,
        loc: SourceLocation,
    ) -> str:
        """Validate an intrinsic argument against a registry unless wrapped in raw()."""
        if isinstance(val, RawValue):
            return str(val)
        return registry.validate(str(val), loc)

    def _format_attr_chain(self, node: ast.Attribute) -> str:
        """Format a dotted ast.Attribute chain for diagnostics."""
        parts: list[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        parts.reverse()
        return ".".join(parts)

    def _validate_static_enum_arg(
        self,
        node: ast.expr,
        *,
        func_name: str,
        arg_name: str,
        enum_name: str,
        registry: BaseRegistry,
    ) -> str:
        """Validate a compile-time static enum/mode argument (e.g. message type, cutscene action).

        Mindustry parses these operands as assembly-time static tokens (via enum valueOf()
        or static registry/map lookup), so only the matching DSL enum, a valid string
        literal (including constant-folded string expressions), or an explicit raw(...)
        bypass is accepted.
        """
        loc = self.loc(node)
        valid_tokens = sorted({e.mlog_token for e in registry.entries})
        valid_list = ", ".join(valid_tokens)

        # Explicit raw(...) escape hatch (unless shadowed by a parameter or user function).
        # Note: module-level/local ``raw = ...`` assignments intentionally do NOT disable
        # the ``raw(...)`` escape hatch (consistent with format_intrinsic_arg/compile_call
        # and required for decompiler unpromoted global ``raw`` register round-tripping).
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "raw"
        ):
            if self._current_param_names and "raw" in self._current_param_names:
                self.error(
                    f"cannot call parameter 'raw' as a function inside '{self._current_function}'",
                    node,
                )
            if not (self.allow_functions and "raw" in self.functions):
                return self.compile_raw_value(node)

        # Attribute access: only the matching DSL enum (e.g. MessageType.*, CutsceneAction.*)
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == enum_name:
                return self.compile_attribute(node)
            attr_repr = self._format_attr_chain(node)
            raise CompileError(
                f"invalid {registry.name} '{attr_repr}' for {func_name}(): "
                f"expected {enum_name} enum or string literal "
                f"(valid {registry.name}s: {valid_list})",
                loc,
            )

        # Compile-time constant literal (including constant-folded strings, bytes, complex,
        # Ellipsis, and unary expressions over pure constants)
        is_const, const_val = _extract_validation_const(node)
        if is_const:
            if type(const_val) is str:
                canon = registry.get_token(const_val)
                if canon is not None:
                    return canon
                matches = difflib.get_close_matches(const_val, valid_tokens, n=1)
                if not matches:
                    lower_map = {t.lower(): t for t in valid_tokens}
                    lower_matches = difflib.get_close_matches(
                        const_val.lower(), list(lower_map.keys()), n=1
                    )
                    if lower_matches:
                        matches = [lower_map[lower_matches[0]]]
                hint = f". Did you mean '{matches[0]}'?" if matches else ""
                raise CompileError(
                    f"unknown {registry.name} '{const_val}'{hint} "
                    f"(valid {registry.name}s: {valid_list})",
                    loc,
                )
            if const_val is _INVALID_CONST_UNARY:
                expr_desc = f"constant unary expression ({ast.unparse(node)})"
            else:
                expr_desc = f"{type(const_val).__name__} ({const_val!r})"
            raise CompileError(
                f"invalid {registry.name} for {func_name}(): "
                f"expected {enum_name} enum or string literal, got {expr_desc} "
                f"(valid {registry.name}s: {valid_list})",
                loc,
            )

        # Runtime variable (ast.Name)
        if isinstance(node, ast.Name):
            raise CompileError(
                f"{func_name}() {arg_name} must be a compile-time {enum_name} enum or string literal, "
                f"not variable '{node.id}' (Mindustry requires a static {registry.name}; "
                f"valid {registry.name}s: {valid_list}; use raw(...) to bypass)",
                loc,
            )

        # Any other non-constant / dynamic expression
        raise CompileError(
            f"{func_name}() {arg_name} must be a compile-time {enum_name} enum or string literal, "
            f"not a dynamic expression (Mindustry requires a static {registry.name}; "
            f"valid {registry.name}s: {valid_list}; use raw(...) to bypass)",
            loc,
        )

    def _validate_content_or_var_arg(
        self,
        node: ast.expr,
        *,
        func_name: str,
        enum_name: str,
        registry: BaseRegistry,
        allowed_content_types: tuple[ContentType, ...],
        context: str,
    ) -> str:
        """Validate a content/enum operand that also accepts runtime variables/expressions.

        Mindustry resolves these operands via builder.var(...) at runtime (e.g. status,
        weathersense, weatherset). Matching DSL enums, static mlog.content references,
        valid string literals (including constant-folded strings), explicit raw(...)
        bypasses, runtime variables (ast.Name), and dynamic runtime expressions are
        permitted; invalid string literals, non-string constants, and mismatched
        enums/attributes are rejected at compile time.
        """
        loc = self.loc(node)

        # Explicit raw(...) escape hatch (unless shadowed by a parameter or user function).
        # Module-level/local ``raw = ...`` assignments intentionally do NOT disable
        # ``raw(...)`` (consistent with format_intrinsic_arg/compile_call and required
        # by decompiler unpromoted global ``raw`` register round-tripping).
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "raw"
        ):
            if self._current_param_names and "raw" in self._current_param_names:
                self.error(
                    f"cannot call parameter 'raw' as a function inside '{self._current_function}'",
                    node,
                )
            if not (self.allow_functions and "raw" in self.functions):
                return self.compile_raw_value(node)

        # Static mlog.content reference (with strict category check)
        cdef = self._resolve_content_def(node)
        if cdef is not None:
            return self._format_content_token(
                cdef,
                loc,
                allowed_types=allowed_content_types,
                context=context,
            )

        valid_tokens = sorted({e.mlog_token for e in registry.entries})
        valid_list = ", ".join(valid_tokens)

        # Attribute access: allow matching DSL enum; reject mismatched enums / Vars / IntEnum
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == enum_name:
                return self.compile_attribute(node)
            attr_repr = self._format_attr_chain(node)
            raise CompileError(
                f"invalid {registry.name} '{attr_repr}' for {func_name}(): "
                f"expected {enum_name} enum, string literal, or runtime variable "
                f"(valid {registry.name}s: {valid_list})",
                loc,
            )

        # Compile-time constant literal (including constant-folded strings, bytes, complex,
        # Ellipsis, and unary expressions over pure constants)
        is_const, const_val = _extract_validation_const(node)
        if is_const:
            if type(const_val) is str:
                canon = registry.get_token(const_val)
                if canon is not None:
                    return canon
                matches = difflib.get_close_matches(const_val, valid_tokens, n=1)
                if not matches:
                    lower_map = {t.lower(): t for t in valid_tokens}
                    lower_matches = difflib.get_close_matches(
                        const_val.lower(), list(lower_map.keys()), n=1
                    )
                    if lower_matches:
                        matches = [lower_map[lower_matches[0]]]
                if not matches:
                    src_map = {e.source_name.lower(): e.mlog_token for e in registry.entries}
                    src_matches = difflib.get_close_matches(
                        const_val.lower().replace("-", "_"), list(src_map.keys()), n=1
                    )
                    if src_matches:
                        matches = [src_map[src_matches[0]]]
                hint = f". Did you mean '{matches[0]}'?" if matches else ""
                raise CompileError(
                    f"unknown {registry.name} '{const_val}'{hint} "
                    f"(valid {registry.name}s: {valid_list})",
                    loc,
                )
            if const_val is _INVALID_CONST_UNARY:
                expr_desc = f"constant unary expression ({ast.unparse(node)})"
            else:
                expr_desc = f"{type(const_val).__name__} ({const_val!r})"
            raise CompileError(
                f"invalid {registry.name} for {func_name}(): "
                f"expected {enum_name} enum, string literal, or runtime variable, "
                f"got {expr_desc} "
                f"(valid {registry.name}s: {valid_list})",
                loc,
            )

        # Runtime variable (ast.Name) — e.g. eff, w, null
        if isinstance(node, ast.Name):
            return self.format_name(node.id, node)

        # Dynamic runtime expression (e.g. w + 0, conditional expr, function call, read(...))
        val = self.format_intrinsic_arg(node, is_ident=True)
        return str(val)

    def format_intrinsic_arg(
        self,
        arg: ast.expr,
        is_ident: bool = False,
        is_string_literal: bool = False,
    ) -> Union[str, RawValue]:
        """Format an argument to a compiler intrinsic."""
        t = type(arg)
        if t is ast.Constant:
            val = arg.value
            vt = type(val)
            if vt is int or vt is float:
                return str(val)
            if vt is str:
                if is_ident and not is_string_literal:
                    return val
                if _STR_NEEDS_ESCAPE_SEARCH(val) is None:
                    return f'"{val}"'
                escaped = (
                    val.replace("\r\n", "\n")
                    .replace("\r", "\n")
                    .replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("\n", "\\n")
                )
                return f'"{escaped}"'
            if vt is bool:
                return "true" if val else "false"
            if val is None:
                return "null"
            if val is Ellipsis:
                self.error(
                    "Ellipsis (...) is only supported as a placeholder statement, not as an expression value",
                    arg,
                )
            return str(val)
        if t is ast.Name:
            return self.format_name(arg.id, arg)
        if t is ast.Attribute:
            return self.compile_attribute(arg)
        # Explicit raw() escape hatch (unless shadowed by a parameter or user function)
        if t is ast.Call and type(arg.func) is ast.Name and arg.func.id == "raw":
            if self._current_param_names and "raw" in self._current_param_names:
                self.error(
                    f"cannot call parameter 'raw' as a function inside '{self._current_function}'",
                    arg,
                )
            if not (self.allow_functions and "raw" in self.functions):
                if len(arg.args) != 1:
                    self.error("raw() takes exactly 1 argument", arg)
                raw_str = self.format_intrinsic_arg(arg.args[0], is_ident=True)
                return RawValue(str(raw_str))

        is_const, const_val = _extract_const_val(arg)
        if is_const and isinstance(const_val, (int, float)) and not isinstance(const_val, bool):
            return str(const_val)

        return self.compile_expr(arg)

    def format_team_operand(self, node: ast.AST) -> str:
        """Format and validate a team operand, preserving user identifiers (ast.Name)."""
        cdef = self._resolve_content_def(node)
        if cdef is not None:
            return self._format_content_token(
                cdef,
                self.loc(node),
                allowed_types=(ContentType.TEAM,),
                context="team",
            )
        if isinstance(node, ast.Constant):
            if node.value in (None, "null", "None"):
                return "null"
            if isinstance(node.value, str):
                return self.validate_arg(node.value, REG_TEAMS, self.loc(node))
            return str(node.value)
        if isinstance(node, ast.Name):
            if node.id in ("null", "None"):
                return "null"
            return self.format_name(node.id, node)
        team_val = self.format_intrinsic_arg(node, is_ident=True)
        if isinstance(team_val, RawValue):
            return str(team_val)
        if isinstance(team_val, str) and team_val.startswith("@"):
            return self.validate_arg(team_val, REG_TEAMS, self.loc(node))
        return str(team_val)

    def format_unit_type_operand(self, node: ast.AST) -> str:
        """Format and validate a unit type operand, allowing runtime variables (ast.Name)."""
        cdef = self._resolve_content_def(node)
        if cdef is not None:
            return self._format_content_token(
                cdef,
                self.loc(node),
                allowed_types=(ContentType.UNIT,),
                context="unit type",
            )
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return self.validate_arg(node.value, REG_UNIT_TYPES, self.loc(node))
            return str(node.value)
        if isinstance(node, ast.Name):
            return self.format_name(node.id, node)
        type_val = self.format_intrinsic_arg(node, is_ident=True)
        if isinstance(type_val, RawValue):
            return str(type_val)
        if isinstance(type_val, str) and type_val.startswith("@"):
            return self.validate_arg(type_val, REG_UNIT_TYPES, self.loc(node))
        return str(type_val)

    def validate_control_at_token(self, value: str, node: ast.AST) -> None:
        """Validate a bare ``@`` token used as a control operand.

        A bare mlog token cannot contain whitespace, quote characters, or the
        comment delimiters ``#`` and ``;``. Rejecting those here keeps invalid
        tokens from reaching the emitted instruction and producing a confusing
        downstream validation error.
        """
        if len(value) < 2 or any(ch.isspace() or ch in "\"'#;" for ch in value):
            self.error(
                f"invalid control '@' token {value!r}: expected '@' followed by characters other than whitespace, quotes, '#', or ';'",
                node,
            )

    def format_control_target(self, arg: ast.expr) -> str:
        """Format a control target, validating string literals that begin with ``@``."""
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("@"):
            self.validate_control_at_token(arg.value, arg)
        return str(self.format_intrinsic_arg(arg, is_ident=True))

    def format_control_value(self, arg: ast.expr) -> str:
        """Format a ``control`` parameter operand.

        Control parameters are normally numeric, but ``shootp`` and ``config`` accept
        object operands, and any operand may be a special constant such as ``@copper``
        or ``@unit``. String literals beginning with ``@`` are therefore emitted as
        bare mlog tokens; all other string literals stay quoted so they cannot be
        mistaken for variable names.
        """
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            value = arg.value
            if value.startswith("@"):
                self.validate_control_at_token(value, arg)
                return value
            return str(self.format_intrinsic_arg(arg, is_ident=False))
        return str(self.format_intrinsic_arg(arg, is_ident=True))

    def compile_raw_value(self, call: ast.Call, target_dest: Optional[str] = None) -> str:
        """Compile raw("<token>") used as a standalone value expression.

        ``raw()`` is the explicit escape hatch for emitting a bare mlog operand token
        that has no registry representation. As an assignment target it must produce a
        single ``set`` instruction; nesting it inside arithmetic is rejected because a
        Mindustry instruction operand cannot hold a compound expression.
        """
        if not isinstance(call, ast.Call):
            self.error("raw() expects exactly 1 string argument", call)
        if len(call.args) != 1 or call.keywords:
            self.error("raw() expects exactly 1 string argument and no keyword arguments", call)
        arg = call.args[0]
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            self.error("raw() expects a string literal, e.g. raw(\"@copper\")", arg)
        token = str(self.format_intrinsic_arg(arg, is_ident=True))
        if target_dest is not None:
            self.instructions.append(IRSet(to=target_dest, from_=token, loc=self.loc(call)))
            return target_dest
        return token

    def compile_call(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
        _check_array_ctor: bool = True,
    ) -> str:
        """Compile a compiler intrinsic function call."""
        func_node = call.func
        if _check_array_ctor:
            ctor_kind = self._array_constructor_kind(func_node)
            if ctor_kind is not None:
                if ctor_kind == "local":
                    self.error("LocalArray declaration must be assigned to a variable, e.g. 'a = LocalArray(...)'", call)
                if ctor_kind == "block":
                    self.error("BlockArray declaration must be assigned to a variable, e.g. 'a = BlockArray(...)'", call)
                self.error("Array declaration must be assigned to a variable, e.g. 'a = Array(...)'", call)
        ft = type(func_node)
        if ft is ast.Attribute:
            if func_node.attr == "fill":
                if type(func_node.value) is not ast.Name:
                    self.error("fill() must be called on a simple array variable", call)
                arr_name = func_node.value.id
                if len(call.args) != 1 or call.keywords:
                    self.error("fill() takes exactly 1 argument", call)
                fill_arg = call.args[0]
                loc = self.loc(call)
                larr = self.allocator.get_local_array(arr_name)
                if larr is not None:
                    val = self.compile_expr(fill_arg)
                    for i in range(larr.size):
                        self.instructions.append(IRSet(to=f"{arr_name}_{i}", from_=val, loc=loc))
                    return "0"
                arr = self.allocator.get_array(arr_name)
                if arr is not None:
                    val = self.compile_expr(fill_arg)
                    if arr.size <= 4:
                        for i in range(arr.size):
                            phys_addr = str(arr.base_offset + i)
                            self.instructions.append(IRRaw(opcode="write", args=[val, arr.block, phys_addr], loc=loc))
                    else:
                        idx_var = self.new_temp(loc)
                        loop_lbl = self.new_label("fill_loop")
                        start_addr = str(arr.base_offset)
                        end_addr = str(arr.base_offset + arr.size)
                        self.instructions.append(IRSet(to=idx_var, from_=start_addr, loc=loc))
                        self.instructions.append(IRLabel(name=loop_lbl, loc=loc))
                        self.instructions.append(IRRaw(opcode="write", args=[val, arr.block, idx_var], loc=loc))
                        self.instructions.append(IROp(op="add", dest=idx_var, a=idx_var, b="1", loc=loc))
                        self.instructions.append(IRJump(target=loop_lbl, cond="lessThan", a=idx_var, b=end_addr, loc=loc))
                    return "0"
                self.error(f"'{arr_name}' is not an Array or LocalArray", call)
            if type(func_node.value) is ast.Name:
                ns_name = func_node.value.id
                ns_handler = _NAMESPACE_METHOD_MAP.get(ns_name)
                if ns_handler is not None:
                    if self._current_param_names and ns_name in self._current_param_names:
                        self.error(
                            f"cannot access namespace method '{ns_name}.{func_node.attr}()' on function parameter '{ns_name}'",
                            call,
                        )
                    if self.allow_functions and ns_name in self.functions:
                        self.error(
                            f"cannot access namespace method '{ns_name}.{func_node.attr}()' because '{ns_name}' is shadowed by a user-defined function",
                            call,
                        )
                    return ns_handler(self, call, target_dest=target_dest, is_statement=is_statement)
            self.error(
                f"unsupported method call on '{func_node.value.id if isinstance(func_node.value, ast.Name) else 'object'}'",
                call,
            )

        if ft is not ast.Name:
            self.error("unsupported function call expression", call)

        loc = self.loc(call)
        func_name = func_node.id
        args = call.args

        if self._current_param_names and func_name in self._current_param_names:
            self.error(
                f"cannot call parameter '{func_name}' as a function inside '{self._current_function}'",
                call,
            )

        if self.allow_functions and func_name in self.functions:
            if call.keywords:
                self.error(
                    f"keyword arguments are not supported in call to function '{func_name}'",
                    call.keywords[0],
                )
            fn_def = self.functions[func_name]
            param_names = [arg.arg for arg in fn_def.args.args]
            if len(args) != len(param_names):
                self.error(
                    f"function '{func_name}' takes {len(param_names)} arguments but {len(args)} were given",
                    call,
                )
            deferred_param_sets: list[tuple[str, str]] = []
            for idx, (param_name, arg_expr) in enumerate(zip(param_names, args)):
                aliased_by_later = any(
                    self._expr_may_read_var(later_arg, param_name)
                    for later_arg in args[idx + 1 :]
                )
                if aliased_by_later:
                    tmp_arg = self.new_temp(loc)
                    val = self.compile_expr(arg_expr, target_dest=tmp_arg)
                    if val != tmp_arg:
                        self.instructions.append(IRSet(to=tmp_arg, from_=val, loc=loc))
                    deferred_param_sets.append((param_name, tmp_arg))
                elif isinstance(arg_expr, ast.Name) and arg_expr.id == param_name:
                    # Skip self-assignment (set p p); still validate name
                    self.format_name(arg_expr.id, arg_expr)
                else:
                    arg_val = self.compile_expr(arg_expr, target_dest=param_name)
                    if arg_val != param_name:
                        self.instructions.append(IRSet(to=param_name, from_=arg_val, loc=loc))
            for param_name, tmp_arg in deferred_param_sets:
                self.instructions.append(IRSet(to=param_name, from_=tmp_arg, loc=loc))

            ret_site_lbl = self.new_label(f"ret_{func_name}")
            ret_var = f"__ret_{func_name}"
            self.instructions.append(IRSet(to=ret_var, from_=ret_site_lbl, loc=loc))
            self.instructions.append(
                IRJump(target=f"__fn_{func_name}", cond="always", a="0", b="0", loc=loc)
            )
            self.instructions.append(IRLabel(name=ret_site_lbl, loc=loc))

            retval_var = f"__retval_{func_name}"
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_=retval_var, loc=loc))
                return target_dest
            if not is_statement:
                # The call protocol always stores its result in __retval_<fn>.
                # Capture it into a fresh temporary so the call can participate in
                # expressions and return statements instead of degrading to 0.
                dest = self.new_temp(loc)
                self.instructions.append(IRSet(to=dest, from_=retval_var, loc=loc))
                return dest
            return "0"

        if func_name == "set":
            self.validate_no_keywords(call, func_name)
            if len(args) != 2:
                self.error("invalid arguments for set: expected set(to, from)", call)
            to_str = str(self.format_intrinsic_arg(args[0], is_ident=True))
            from_str = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(IRSet(to=to_str, from_=from_str, loc=loc))
            if target_dest is not None and target_dest != to_str:
                self.instructions.append(
                    IRSet(to=target_dest, from_=to_str, loc=loc)
                )
            return to_str

        elif func_name == "op":
            self.validate_no_keywords(call, func_name)
            if not args:
                self.error(
                    "invalid arguments for op: expected op(op_name, dest, a, [b]) or dest = op(op_name, a, [b])",
                    call,
                )

            op_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            op_name = self.validate_arg(op_arg, REG_LOGIC_OPS, self.loc(args[0]))
            is_unary = REG_LOGIC_OPS.is_unary(op_name)

            if len(args) == 4:
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                a = str(self.format_intrinsic_arg(args[2], is_ident=False))
                b = str(self.format_intrinsic_arg(args[3], is_ident=False)) if not is_unary else "0"
                self.instructions.append(
                    IROp(op=op_name, dest=dest, a=a, b=b, loc=loc)
                )
                return dest
            elif len(args) == 3:
                if is_unary:
                    dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                    a = str(self.format_intrinsic_arg(args[2], is_ident=False))
                    self.instructions.append(
                        IROp(op=op_name, dest=dest, a=a, b="0", loc=loc)
                    )
                    return dest
                else:
                    dest = target_dest if target_dest is not None else self.new_temp(loc)
                    a = str(self.format_intrinsic_arg(args[1], is_ident=False))
                    b = str(self.format_intrinsic_arg(args[2], is_ident=False))
                    self.instructions.append(
                        IROp(op=op_name, dest=dest, a=a, b=b, loc=loc)
                    )
                    return dest
            elif len(args) == 2:
                if is_unary:
                    dest = target_dest if target_dest is not None else self.new_temp(loc)
                    a = str(self.format_intrinsic_arg(args[1], is_ident=False))
                    self.instructions.append(
                        IROp(op=op_name, dest=dest, a=a, b="0", loc=loc)
                    )
                    return dest
                else:
                    self.error(
                        f"binary operation '{op_name}' requires 2 operands, got 1",
                        call,
                    )
            else:
                self.error(
                    "invalid arguments for op: expected op(op_name, dest, a, [b]) or dest = op(op_name, a, [b])",
                    call,
                )

        elif func_name in ("min", "max"):
            self.validate_no_keywords(call, func_name)
            if len(args) != 2:
                self.error(
                    f"{func_name}() takes exactly 2 arguments ({len(args)} given)",
                    call,
                )
            a_val = str(self.compile_expr(args[0]))
            b_val = str(self.compile_expr(args[1]))
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            self.instructions.append(
                IROp(op=func_name, dest=dest, a=a_val, b=b_val, loc=loc)
            )
            return dest

        elif func_name == "jump":
            self.validate_no_keywords(call, func_name)
            if len(args) < 1 or len(args) > 4:
                self.error("invalid arguments for jump: expected jump(target, [cond], [a], [b])", call)
            target = str(self.format_intrinsic_arg(args[0], is_ident=True))
            if len(args) > 1:
                cond_arg = self.format_intrinsic_arg(args[1], is_ident=True)
                cond = self.validate_arg(cond_arg, REG_CONDITIONS, self.loc(args[1]))
            else:
                cond = "always"
            a = (
                str(self.format_intrinsic_arg(args[2], is_ident=False))
                if len(args) > 2
                else "0"
            )
            b = (
                str(self.format_intrinsic_arg(args[3], is_ident=False))
                if len(args) > 3
                else "0"
            )
            self.instructions.append(
                IRJump(target=target, cond=cond, a=a, b=b, loc=loc)
            )
            return "0"

        elif func_name == "read":
            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if any(k not in ("dest", "out") for k in kw_map):
                first_bad = next(k for k in kw_map if k not in ("dest", "out"))
                self.error(f"unexpected keyword argument '{first_bad}' in read()", call)
            if "dest" in kw_map and "out" in kw_map:
                self.error("cannot pass both 'dest' and 'out' to read()", call)
            kw_dest_node = kw_map.get("dest") or kw_map.get("out")

            if len(args) == 3:
                if kw_dest_node is not None:
                    self.error("duplicate argument 'dest' for read() (passed as both positional and keyword argument)", call)
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                cell = str(self.format_intrinsic_arg(args[1], is_ident=True))
                addr = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, cell, addr], loc=loc)
                )
                return dest
            elif len(args) == 2:
                if kw_dest_node is not None:
                    dest = str(self.format_intrinsic_arg(kw_dest_node, is_ident=True))
                elif target_dest is not None or not is_statement:
                    dest = target_dest if target_dest is not None else self.new_temp(loc)
                else:
                    self.error(
                        "invalid arguments for read: expected read(dest, cell, address) or dest = read(cell, address)",
                        call,
                    )
                cell = str(self.format_intrinsic_arg(args[0], is_ident=True))
                addr = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, cell, addr], loc=loc)
                )
                if target_dest is not None and dest != target_dest:
                    self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                    return target_dest
                return dest
            else:
                self.error(
                    "invalid arguments for read: expected read(dest, cell, address) or dest = read(cell, address)",
                    call,
                )

        elif func_name == "write":
            self.validate_no_keywords(call, func_name)
            if len(args) != 3:
                self.error("invalid arguments for write: expected write(input, cell, address)", call)
            val = str(self.format_intrinsic_arg(args[0], is_ident=False))
            cell = str(self.format_intrinsic_arg(args[1], is_ident=True))
            addr = str(self.format_intrinsic_arg(args[2], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="write", args=[val, cell, addr], loc=loc)
            )
            return "0"

        elif func_name == "draw":
            self.validate_no_keywords(call, func_name)
            if len(args) < 1 or len(args) > 7:
                self.error(
                    "invalid arguments for draw: expected draw(type, [x], [y], [p1], [p2], [p3], [p4])",
                    call,
                )
            type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            type_str = self.validate_arg(type_arg, REG_DRAW_TYPES, self.loc(args[0]))
            param_strs = [type_str]
            for i in range(1, 7):
                if i < len(args):
                    if type_str == "print" and i == 3:
                        align_val = self.format_intrinsic_arg(args[i], is_ident=False)
                        raw_str = str(align_val)
                        if raw_str in REG_ALIGN.by_token or raw_str in REG_ALIGN.by_source_name:
                            param_strs.append(REG_ALIGN.get_token(raw_str))
                        elif raw_str.startswith('"') and raw_str.endswith('"'):
                            unquoted = raw_str[1:-1]
                            if unquoted in REG_ALIGN.by_token or unquoted in REG_ALIGN.by_source_name:
                                param_strs.append(REG_ALIGN.get_token(unquoted))
                            else:
                                param_strs.append(raw_str)
                        else:
                            param_strs.append(raw_str)
                    else:
                        param_strs.append(
                            str(self.format_intrinsic_arg(args[i], is_ident=False))
                        )
                else:
                    param_strs.append("0")
            self.instructions.append(
                IRRaw(opcode="draw", args=param_strs, loc=loc)
            )
            return "0"

        elif func_name == "drawflush":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for drawflush: expected drawflush(display)", call)
            target = str(self.format_intrinsic_arg(args[0], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="drawflush", args=[target], loc=loc)
            )
            return "0"

        elif func_name == "print":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for print: expected print(value)", call)
            arg0 = args[0]
            if isinstance(arg0, ast.JoinedStr):
                return self.compile_fstring_print(arg0, loc)
            val = str(self.format_intrinsic_arg(
                arg0, is_ident=False, is_string_literal=True
            ))
            self.instructions.append(
                IRRaw(opcode="print", args=[val], loc=loc)
            )
            return "0"

        elif func_name == "printchar":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for printchar: expected printchar(value)", call)
            arg0 = args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.startswith("@"):
                val = arg0.value
            else:
                val = str(self.format_intrinsic_arg(arg0, is_ident=False))
            self.instructions.append(
                IRRaw(opcode="printchar", args=[val], loc=loc)
            )
            return "0"

        elif func_name == "format":
            self.validate_no_keywords(call, func_name)
            if len(args) < 1:
                self.error("invalid arguments for format: expected at least 1 value, e.g. format(val) or format(v1, v2, ...)", call)
            for arg in args:
                val = str(self.format_intrinsic_arg(
                    arg, is_ident=False, is_string_literal=True
                ))
                self.instructions.append(
                    IRRaw(opcode="format", args=[val], loc=loc)
                )
            return "0"

        elif func_name == "printflush":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for printflush: expected printflush(message)", call)
            target = str(self.format_intrinsic_arg(args[0], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="printflush", args=[target], loc=loc)
            )
            return "0"

        elif func_name == "sensor":
            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if any(k not in ("dest", "out") for k in kw_map):
                first_bad = next(k for k in kw_map if k not in ("dest", "out"))
                self.error(f"unexpected keyword argument '{first_bad}' in sensor()", call)
            if "dest" in kw_map and "out" in kw_map:
                self.error("cannot pass both 'dest' and 'out' to sensor()", call)
            kw_dest_node = kw_map.get("dest") or kw_map.get("out")

            if len(args) == 3:
                if kw_dest_node is not None:
                    self.error("duplicate argument 'dest' for sensor() (passed as both positional and keyword argument)", call)
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                block = str(self.format_intrinsic_arg(args[1], is_ident=True))
                prop_arg = self._format_content_or_arg(
                    args[2],
                    allowed_types=(ContentType.ITEM, ContentType.LIQUID, ContentType.STATUS_EFFECT),
                    context="sensor property",
                )
                prop = self.validate_arg(prop_arg, REG_SENSOR_PROPERTIES, self.loc(args[2]))
                self.instructions.append(
                    IRRaw(opcode="sensor", args=[dest, block, prop], loc=loc)
                )
                return dest
            elif len(args) == 2:
                if kw_dest_node is not None:
                    dest = str(self.format_intrinsic_arg(kw_dest_node, is_ident=True))
                elif target_dest is not None or not is_statement:
                    dest = target_dest if target_dest is not None else self.new_temp(loc)
                else:
                    self.error(
                        "invalid arguments for sensor: expected sensor(dest, block, prop) or dest = sensor(block, prop)",
                        call,
                    )
                block = str(self.format_intrinsic_arg(args[0], is_ident=True))
                prop_arg = self._format_content_or_arg(
                    args[1],
                    allowed_types=(ContentType.ITEM, ContentType.LIQUID, ContentType.STATUS_EFFECT),
                    context="sensor property",
                )
                prop = self.validate_arg(prop_arg, REG_SENSOR_PROPERTIES, self.loc(args[1]))
                self.instructions.append(
                    IRRaw(opcode="sensor", args=[dest, block, prop], loc=loc)
                )
                if target_dest is not None and dest != target_dest:
                    self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                    return target_dest
                return dest
            else:
                self.error(
                    "invalid arguments for sensor: expected sensor(dest, block, prop) or dest = sensor(block, prop)",
                    call,
                )

        elif func_name == "control":
            self.validate_no_keywords(call, func_name)
            if len(args) < 2 or len(args) > 6:
                self.error(
                    "invalid arguments for control: expected control(type, target, [p1], [p2], [p3], [p4])",
                    call,
                )
            type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            type_str = self.validate_arg(type_arg, REG_CONTROL_PROPERTIES, self.loc(args[0]))
            target = self.format_control_target(args[1])
            param_strs = [type_str, target]
            for i in range(2, 6):
                if i < len(args):
                    if type_str == "config" and i == 2:
                        cdef = self._resolve_content_def(args[i])
                        if cdef is not None:
                            param_strs.append(
                                self._format_content_token(
                                    cdef,
                                    self.loc(args[i]),
                                    allowed_types=(
                                        ContentType.ITEM,
                                        ContentType.LIQUID,
                                        ContentType.BLOCK,
                                        ContentType.UNIT,
                                    ),
                                    context="control config",
                                )
                            )
                            continue
                    param_strs.append(self.format_control_value(args[i]))
                else:
                    param_strs.append("0")
            self.instructions.append(
                IRRaw(opcode="control", args=param_strs, loc=loc)
            )
            return "0"

        elif func_name == "ubind":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for ubind: expected ubind(unit_type)", call)
            cdef = self._resolve_content_def(args[0])
            if cdef is not None:
                unit_str = self._format_content_token(
                    cdef,
                    self.loc(args[0]),
                    allowed_types=(ContentType.UNIT,),
                    context="ubind",
                )
            else:
                unit_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                arg0 = args[0]
                if (
                    isinstance(arg0, ast.Constant)
                    or (
                        isinstance(arg0, ast.Attribute)
                        and isinstance(arg0.value, ast.Name)
                        and arg0.value.id == "Units"
                    )
                    or (
                        isinstance(unit_arg, str)
                        and (
                            unit_arg.startswith("@")
                            or unit_arg in REG_UNIT_TYPES.by_token
                            or unit_arg.upper().replace("-", "_") in REG_UNIT_TYPES.by_source_name
                        )
                    )
                ):
                    unit_str = self.validate_arg(unit_arg, REG_UNIT_TYPES, self.loc(args[0]))
                else:
                    unit_str = str(unit_arg)
            self.instructions.append(
                IRRaw(opcode="ubind", args=[unit_str], loc=loc)
            )
            return "0"


        elif func_name == "ucontrol":
            self.validate_no_keywords(call, func_name)
            if len(args) < 1 or len(args) > 6:
                self.error(
                    "invalid arguments for ucontrol: expected ucontrol(action, [p1], [p2], [p3], [p4], [p5])",
                    call,
                )
            type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            type_str = self.validate_arg(type_arg, REG_UNIT_CONTROL, self.loc(args[0]))
            param_strs = [type_str]
            for i in range(1, 6):
                if i < len(args):
                    if type_str == "itemTake" and i == 2:
                        param_strs.append(
                            str(
                                self._format_content_or_arg(
                                    args[i],
                                    allowed_types=(ContentType.ITEM,),
                                    context="ucontrol itemTake item",
                                    is_ident=True,
                                )
                            )
                        )
                    elif type_str == "build" and i == 3:
                        param_strs.append(
                            str(
                                self._format_content_or_arg(
                                    args[i],
                                    allowed_types=(ContentType.BLOCK,),
                                    context="ucontrol build block",
                                    is_ident=True,
                                )
                            )
                        )
                    elif type_str == "build" and i == 5:
                        param_strs.append(
                            str(
                                self._format_content_or_arg(
                                    args[i],
                                    allowed_types=(
                                        ContentType.ITEM,
                                        ContentType.LIQUID,
                                        ContentType.BLOCK,
                                        ContentType.UNIT,
                                    ),
                                    context="ucontrol build config",
                                    is_ident=False,
                                )
                            )
                        )
                    else:
                        param_strs.append(
                            str(self.format_intrinsic_arg(args[i], is_ident=False))
                        )
                else:
                    param_strs.append("0")
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=param_strs, loc=loc)
            )
            return "0"

        elif func_name == "radar":
            self.validate_no_keywords(call, func_name)
            if len(args) == 6 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                t1 = self.validate_arg(self.format_intrinsic_arg(args[0], is_ident=True), REG_RADAR_TARGETS, self.loc(args[0]))
                t2 = self.validate_arg(self.format_intrinsic_arg(args[1], is_ident=True), REG_RADAR_TARGETS, self.loc(args[1]))
                t3 = self.validate_arg(self.format_intrinsic_arg(args[2], is_ident=True), REG_RADAR_TARGETS, self.loc(args[2]))
                sort = self.validate_arg(self.format_intrinsic_arg(args[3], is_ident=True), REG_RADAR_SORTS, self.loc(args[3]))
                turret = str(self.format_intrinsic_arg(args[4], is_ident=True))
                sort_order = str(self.format_intrinsic_arg(args[5], is_ident=False))
                self.instructions.append(
                    IRRaw(
                        opcode="radar",
                        args=[t1, t2, t3, sort, turret, sort_order, dest],
                        loc=loc,
                    )
                )
                return dest
            elif len(args) == 7:
                t1 = self.validate_arg(self.format_intrinsic_arg(args[0], is_ident=True), REG_RADAR_TARGETS, self.loc(args[0]))
                t2 = self.validate_arg(self.format_intrinsic_arg(args[1], is_ident=True), REG_RADAR_TARGETS, self.loc(args[1]))
                t3 = self.validate_arg(self.format_intrinsic_arg(args[2], is_ident=True), REG_RADAR_TARGETS, self.loc(args[2]))
                sort = self.validate_arg(self.format_intrinsic_arg(args[3], is_ident=True), REG_RADAR_SORTS, self.loc(args[3]))
                turret = str(self.format_intrinsic_arg(args[4], is_ident=True))
                sort_order = str(self.format_intrinsic_arg(args[5], is_ident=False))
                out = str(self.format_intrinsic_arg(args[6], is_ident=True))
                self.instructions.append(
                    IRRaw(
                        opcode="radar",
                        args=[t1, t2, t3, sort, turret, sort_order, out],
                        loc=loc,
                    )
                )
                return out
            else:
                self.error(
                    "invalid arguments for radar: expected radar(target1, target2, target3, sort, turret, sort_order, output) or output = radar(target1, target2, target3, sort, turret, sort_order)",
                    call,
                )

        elif func_name == "uradar":
            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if any(k not in ("dest", "out") for k in kw_map):
                first_bad = next(k for k in kw_map if k not in ("dest", "out"))
                self.error(f"unexpected keyword argument '{first_bad}' in uradar()", call)
            if "dest" in kw_map and "out" in kw_map:
                self.error("cannot pass both 'dest' and 'out' to uradar()", call)
            kw_dest_node = kw_map.get("dest") or kw_map.get("out")

            if 0 <= len(args) <= 5 and (target_dest is not None or not is_statement or kw_dest_node is not None):
                if kw_dest_node is not None:
                    dest = str(self.format_intrinsic_arg(kw_dest_node, is_ident=True))
                elif target_dest is not None:
                    dest = target_dest
                else:
                    dest = self.new_temp(loc)
                t1 = self.validate_arg(self.format_intrinsic_arg(args[0], is_ident=True), REG_RADAR_TARGETS, self.loc(args[0])) if len(args) >= 1 else "enemy"
                t2 = self.validate_arg(self.format_intrinsic_arg(args[1], is_ident=True), REG_RADAR_TARGETS, self.loc(args[1])) if len(args) >= 2 else "any"
                t3 = self.validate_arg(self.format_intrinsic_arg(args[2], is_ident=True), REG_RADAR_TARGETS, self.loc(args[2])) if len(args) >= 3 else "any"
                sort = self.validate_arg(self.format_intrinsic_arg(args[3], is_ident=True), REG_RADAR_SORTS, self.loc(args[3])) if len(args) >= 4 else "distance"
                sort_order = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "1"
                self.instructions.append(
                    IRRaw(
                        opcode="uradar",
                        args=[t1, t2, t3, sort, "0", sort_order, dest],
                        loc=loc,
                    )
                )
                if target_dest is not None and dest != target_dest:
                    self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                    return target_dest
                return dest
            elif len(args) == 6:
                if kw_dest_node is not None:
                    self.error("duplicate argument 'out' for uradar() (passed as both positional and keyword argument)", call)
                t1 = self.validate_arg(self.format_intrinsic_arg(args[0], is_ident=True), REG_RADAR_TARGETS, self.loc(args[0]))
                t2 = self.validate_arg(self.format_intrinsic_arg(args[1], is_ident=True), REG_RADAR_TARGETS, self.loc(args[1]))
                t3 = self.validate_arg(self.format_intrinsic_arg(args[2], is_ident=True), REG_RADAR_TARGETS, self.loc(args[2]))
                sort = self.validate_arg(self.format_intrinsic_arg(args[3], is_ident=True), REG_RADAR_SORTS, self.loc(args[3]))
                sort_order = str(self.format_intrinsic_arg(args[4], is_ident=False))
                out = str(self.format_intrinsic_arg(args[5], is_ident=True))
                self.instructions.append(
                    IRRaw(
                        opcode="uradar",
                        args=[t1, t2, t3, sort, "0", sort_order, out],
                        loc=loc,
                    )
                )
                return out
            elif len(args) == 7:
                if kw_dest_node is not None:
                    self.error("duplicate argument 'out' for uradar() (passed as both positional and keyword argument)", call)
                t1 = self.validate_arg(self.format_intrinsic_arg(args[0], is_ident=True), REG_RADAR_TARGETS, self.loc(args[0]))
                t2 = self.validate_arg(self.format_intrinsic_arg(args[1], is_ident=True), REG_RADAR_TARGETS, self.loc(args[1]))
                t3 = self.validate_arg(self.format_intrinsic_arg(args[2], is_ident=True), REG_RADAR_TARGETS, self.loc(args[2]))
                sort = self.validate_arg(self.format_intrinsic_arg(args[3], is_ident=True), REG_RADAR_SORTS, self.loc(args[3]))
                params = [
                    t1, t2, t3, sort,
                    str(self.format_intrinsic_arg(args[4], is_ident=False)),
                    str(self.format_intrinsic_arg(args[5], is_ident=False)),
                    str(self.format_intrinsic_arg(args[6], is_ident=True)),
                ]
                self.instructions.append(
                    IRRaw(opcode="uradar", args=params, loc=loc)
                )
                return params[-1]
            else:
                self.error(
                    "invalid arguments for uradar: expected uradar([target1, target2, target3, sort, sort_order]) (expression form: 0-5 args) or uradar(target1, target2, target3, sort, sort_order, output) (statement form)",
                    call,
                )

        elif func_name == "lookup":
            self.validate_no_keywords(call, func_name)
            if len(args) == 3:
                type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                type_str = self.validate_arg(type_arg, REG_LOOKUP_TYPES, self.loc(args[0]))
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                idx = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="lookup", args=[type_str, dest, idx], loc=loc)
                )
                return dest
            elif len(args) == 2 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                type_str = self.validate_arg(type_arg, REG_LOOKUP_TYPES, self.loc(args[0]))
                idx = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="lookup", args=[type_str, dest, idx], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for lookup: expected lookup(type, dest, index) or dest = lookup(type, index)",
                    call,
                )

        elif func_name == "packcolor":
            self.validate_no_keywords(call, func_name)
            if len(args) == 5:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                r = str(self.format_intrinsic_arg(args[1], is_ident=False))
                g = str(self.format_intrinsic_arg(args[2], is_ident=False))
                b = str(self.format_intrinsic_arg(args[3], is_ident=False))
                a = str(self.format_intrinsic_arg(args[4], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="packcolor", args=[dest, r, g, b, a], loc=loc)
                )
                return dest
            elif len(args) == 4 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                r = str(self.format_intrinsic_arg(args[0], is_ident=False))
                g = str(self.format_intrinsic_arg(args[1], is_ident=False))
                b = str(self.format_intrinsic_arg(args[2], is_ident=False))
                a = str(self.format_intrinsic_arg(args[3], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="packcolor", args=[dest, r, g, b, a], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for packcolor: expected packcolor(dest, r, g, b, a) or dest = packcolor(r, g, b, a)",
                    call,
                )

        elif func_name == "unpackcolor":
            self.validate_no_keywords(call, func_name)
            if len(args) != 5:
                self.error(
                    "invalid arguments for unpackcolor: expected unpackcolor(r, g, b, a, value) or r, g, b, a = unpackcolor(value)",
                    call,
                )
            r = str(self.format_intrinsic_arg(args[0], is_ident=True))
            g = str(self.format_intrinsic_arg(args[1], is_ident=True))
            b = str(self.format_intrinsic_arg(args[2], is_ident=True))
            a = str(self.format_intrinsic_arg(args[3], is_ident=True))
            val = str(self.format_intrinsic_arg(args[4], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="unpackcolor", args=[r, g, b, a, val], loc=loc)
            )
            return "0"

        elif func_name == "getlink":
            self.validate_no_keywords(call, func_name)
            if len(args) == 2:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                idx = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getlink", args=[dest, idx], loc=loc)
                )
                return dest
            elif len(args) == 1 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                idx = str(self.format_intrinsic_arg(args[0], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getlink", args=[dest, idx], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for getlink: expected getlink(dest, index) or dest = getlink(index)",
                    call,
                )

        elif func_name == "select":
            self.validate_no_keywords(call, func_name)
            if len(args) == 6:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                cond_arg = self.format_intrinsic_arg(args[1], is_ident=True)
                cond = self.validate_arg(cond_arg, REG_CONDITIONS, self.loc(args[1]))
                comp0 = str(self.format_intrinsic_arg(args[2], is_ident=False))
                comp1 = str(self.format_intrinsic_arg(args[3], is_ident=False))
                a = str(self.format_intrinsic_arg(args[4], is_ident=False))
                b = str(self.format_intrinsic_arg(args[5], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="select", args=[dest, cond, comp0, comp1, a, b], loc=loc)
                )
                return dest
            elif len(args) == 5 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                cond_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                cond = self.validate_arg(cond_arg, REG_CONDITIONS, self.loc(args[0]))
                comp0 = str(self.format_intrinsic_arg(args[1], is_ident=False))
                comp1 = str(self.format_intrinsic_arg(args[2], is_ident=False))
                a = str(self.format_intrinsic_arg(args[3], is_ident=False))
                b = str(self.format_intrinsic_arg(args[4], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="select", args=[dest, cond, comp0, comp1, a, b], loc=loc)
                )
                return dest
            elif len(args) == 4:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                cond = str(self.format_intrinsic_arg(args[1], is_ident=False))
                a = str(self.format_intrinsic_arg(args[2], is_ident=False))
                b = str(self.format_intrinsic_arg(args[3], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="select", args=[dest, "notEqual", cond, "0", a, b], loc=loc)
                )
                return dest
            elif len(args) == 3 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                cond = str(self.format_intrinsic_arg(args[0], is_ident=False))
                a = str(self.format_intrinsic_arg(args[1], is_ident=False))
                b = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="select", args=[dest, "notEqual", cond, "0", a, b], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for select: expected select([dest], [cond_op, comp0, comp1], a, b)",
                    call,
                )

        elif func_name == "ulocate":
            self.validate_no_keywords(call, func_name)
            if len(args) != 8:
                self.error(
                    "invalid arguments for ulocate: expected ulocate(locate, flag, enemy, ore, outX, outY, outFound, outBuild)",
                    call,
                )
            locate_arg = str(self.format_intrinsic_arg(args[0], is_ident=True))
            params = []
            for idx_arg, a in enumerate(args):
                if idx_arg == 3 and locate_arg == "ore":
                    params.append(
                        str(
                            self._format_content_or_arg(
                                a,
                                allowed_types=(ContentType.ITEM,),
                                context="ulocate ore",
                            )
                        )
                    )
                else:
                    params.append(str(self.format_intrinsic_arg(a, is_ident=True)))
            self.instructions.append(
                IRRaw(opcode="ulocate", args=params, loc=loc)
            )
            return "0"

        elif func_name == "wait":
            self.validate_no_keywords(call, func_name)
            if len(args) > 1:
                self.error("invalid arguments for wait: expected wait([seconds])", call)
            sec = (
                str(self.format_intrinsic_arg(args[0], is_ident=False))
                if args
                else "0.5"
            )
            self.instructions.append(
                IRRaw(opcode="wait", args=[sec], loc=loc)
            )
            return "0"

        elif func_name == "setrate":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for setrate: expected setrate(ipt)", call)
            ipt = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="setrate", args=[ipt], loc=loc)
            )
            return "0"

        elif func_name == "noop":
            self.validate_no_keywords(call, func_name)
            if len(args) != 0:
                self.error("invalid arguments for noop: expected noop()", call)
            self.instructions.append(IRRaw(opcode="noop", args=[], loc=loc))
            return "0"

        elif func_name == "stop":
            self.validate_no_keywords(call, func_name)
            if len(args) != 0:
                self.error("invalid arguments for stop: expected stop()", call)
            self.instructions.append(IRRaw(opcode="stop", args=[], loc=loc))
            return "0"

        elif func_name == "end":
            self.validate_no_keywords(call, func_name)
            if len(args) != 0:
                self.error("invalid arguments for end: expected end()", call)
            self.instructions.append(IRRaw(opcode="end", args=[], loc=loc))
            return "0"

        elif func_name == "query":
            self.validate_no_keywords(call, func_name)
            if len(args) != 7:
                self.error(
                    "invalid arguments for query: expected query(shape, type, team, x, y, w, h)",
                    call,
                )
            shape_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            shape = self.validate_arg(shape_arg, REG_QUERY_SHAPES, self.loc(args[0]))
            type_arg = self.format_intrinsic_arg(args[1], is_ident=True)
            type_str = self.validate_arg(type_arg, REG_QUERY_TYPES, self.loc(args[1]))
            team = str(self.format_intrinsic_arg(args[2], is_ident=True))
            x = str(self.format_intrinsic_arg(args[3], is_ident=False))
            y = str(self.format_intrinsic_arg(args[4], is_ident=False))
            w = str(self.format_intrinsic_arg(args[5], is_ident=False))
            h = str(self.format_intrinsic_arg(args[6], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="query", args=[shape, type_str, team, x, y, w, h], loc=loc)
            )
            return "0"

        elif func_name == "getblock":
            self.validate_no_keywords(call, func_name)
            if len(args) == 4:
                layer_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                layer = self.validate_arg(layer_arg, REG_TILE_LAYERS, self.loc(args[0]))
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                x = str(self.format_intrinsic_arg(args[2], is_ident=False))
                y = str(self.format_intrinsic_arg(args[3], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getblock", args=[layer, dest, x, y], loc=loc)
                )
                return dest
            elif len(args) == 3 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                layer_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                layer = self.validate_arg(layer_arg, REG_TILE_LAYERS, self.loc(args[0]))
                x = str(self.format_intrinsic_arg(args[1], is_ident=False))
                y = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getblock", args=[layer, dest, x, y], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for getblock: expected getblock(layer, result, x, y) or result = getblock(layer, x, y)",
                    call,
                )

        elif func_name == "setblock":
            self.validate_no_keywords(call, func_name)
            if len(args) < 4 or len(args) > 6:
                self.error(
                    "invalid arguments for setblock: expected setblock(layer, block, x, y, [team, rotation])",
                    call,
                )
            layer_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            layer = self.validate_arg(layer_arg, REG_TILE_LAYERS, self.loc(args[0]))
            block = str(
                self._format_content_or_arg(
                    args[1],
                    allowed_types=(ContentType.BLOCK,),
                    context="setblock block",
                )
            )
            x = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y = str(self.format_intrinsic_arg(args[3], is_ident=False))
            team = self.format_team_operand(args[4]) if len(args) >= 5 else "@derelict"
            rotation = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) == 6 else "0"
            self.instructions.append(
                IRRaw(opcode="setblock", args=[layer, block, x, y, team, rotation], loc=loc)
            )
            return "0"

        elif func_name == "spawn":
            self.validate_no_keywords(call, func_name)
            # Statement form: spawn(type, x, y, rotation, team, result, [effect=0]) (6 or 7 args)
            # Assignment form: result = spawn(type, x, y, rotation, team, [effect=0]) (5 or 6 args)
            if is_statement and target_dest is None and len(args) in (6, 7):
                type_ = self.format_unit_type_operand(args[0])
                x = str(self.format_intrinsic_arg(args[1], is_ident=False))
                y = str(self.format_intrinsic_arg(args[2], is_ident=False))
                rotation = str(self.format_intrinsic_arg(args[3], is_ident=False))
                team = self.format_team_operand(args[4])
                dest = str(self.format_intrinsic_arg(args[5], is_ident=True))
                effect = str(self.format_intrinsic_arg(args[6], is_ident=False)) if len(args) == 7 else "0"
                if effect in ("True", "true"):
                    effect = "1"
                elif effect in ("False", "false"):
                    effect = "0"
                self.instructions.append(
                    IRRaw(opcode="spawn", args=[type_, x, y, rotation, team, dest, effect], loc=loc)
                )
                return dest
            elif (target_dest is not None or not is_statement) and len(args) in (5, 6):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                type_ = self.format_unit_type_operand(args[0])
                x = str(self.format_intrinsic_arg(args[1], is_ident=False))
                y = str(self.format_intrinsic_arg(args[2], is_ident=False))
                rotation = str(self.format_intrinsic_arg(args[3], is_ident=False))
                team = self.format_team_operand(args[4])
                effect = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) == 6 else "0"
                if effect in ("True", "true"):
                    effect = "1"
                elif effect in ("False", "false"):
                    effect = "0"
                self.instructions.append(
                    IRRaw(opcode="spawn", args=[type_, x, y, rotation, team, dest, effect], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for spawn: expected spawn(type, x, y, rotation, team, [result], [effect])",
                    call,
                )

        elif func_name == "bullet":
            self.validate_no_keywords(call, func_name)
            # Statement form: bullet(result, from_, index, x, y, rotation, team, [owner, damage, velocityScl, lifeScl, aimX, aimY]) (7 to 13 args)
            # Assignment form: result = bullet(from_, index, x, y, rotation, team, [owner, damage, velocityScl, lifeScl, aimX, aimY]) (6 to 12 args)
            if 7 <= len(args) <= 13 and is_statement and (target_dest is None):
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                from_ = str(
                    self._format_content_or_arg(
                        args[1],
                        allowed_types=(ContentType.UNIT, ContentType.BLOCK),
                        context="bullet source",
                    )
                )
                index = str(
                    self._format_content_or_arg(
                        args[2],
                        allowed_types=(ContentType.ITEM,),
                        context="bullet ammo/index",
                    )
                )
                x = str(self.format_intrinsic_arg(args[3], is_ident=False))
                y = str(self.format_intrinsic_arg(args[4], is_ident=False))
                rotation = str(self.format_intrinsic_arg(args[5], is_ident=False))
                team = self.format_team_operand(args[6])
                owner = str(self.format_intrinsic_arg(args[7], is_ident=True)) if len(args) >= 8 else "null"
                damage = str(self.format_intrinsic_arg(args[8], is_ident=False)) if len(args) >= 9 else "-1"
                vel = str(self.format_intrinsic_arg(args[9], is_ident=False)) if len(args) >= 10 else "1"
                life = str(self.format_intrinsic_arg(args[10], is_ident=False)) if len(args) >= 11 else "1"
                aim_x = str(self.format_intrinsic_arg(args[11], is_ident=False)) if len(args) >= 12 else "-1"
                aim_y = str(self.format_intrinsic_arg(args[12], is_ident=False)) if len(args) >= 13 else "-1"
                self.instructions.append(
                    IRRaw(
                        opcode="bullet",
                        args=[dest, from_, index, x, y, rotation, team, owner, damage, vel, life, aim_x, aim_y],
                        loc=loc,
                    )
                )
                return dest
            elif 6 <= len(args) <= 12 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                from_ = str(
                    self._format_content_or_arg(
                        args[0],
                        allowed_types=(ContentType.UNIT, ContentType.BLOCK),
                        context="bullet source",
                    )
                )
                index = str(
                    self._format_content_or_arg(
                        args[1],
                        allowed_types=(ContentType.ITEM,),
                        context="bullet ammo/index",
                    )
                )
                x = str(self.format_intrinsic_arg(args[2], is_ident=False))
                y = str(self.format_intrinsic_arg(args[3], is_ident=False))
                rotation = str(self.format_intrinsic_arg(args[4], is_ident=False))
                team = self.format_team_operand(args[5])
                owner = str(self.format_intrinsic_arg(args[6], is_ident=True)) if len(args) >= 7 else "null"
                damage = str(self.format_intrinsic_arg(args[7], is_ident=False)) if len(args) >= 8 else "-1"
                vel = str(self.format_intrinsic_arg(args[8], is_ident=False)) if len(args) >= 9 else "1"
                life = str(self.format_intrinsic_arg(args[9], is_ident=False)) if len(args) >= 10 else "1"
                aim_x = str(self.format_intrinsic_arg(args[10], is_ident=False)) if len(args) >= 11 else "-1"
                aim_y = str(self.format_intrinsic_arg(args[11], is_ident=False)) if len(args) >= 12 else "-1"
                self.instructions.append(
                    IRRaw(
                        opcode="bullet",
                        args=[dest, from_, index, x, y, rotation, team, owner, damage, vel, life, aim_x, aim_y],
                        loc=loc,
                    )
                )
                return dest
            else:
                self.error(
                    "invalid arguments for bullet: expected bullet(from, index, x, y, rotation, team, ...) or result = bullet(...)",
                    call,
                )

        elif func_name == "status":
            self.validate_no_keywords(call, func_name)
            # status(clear, effect, unit, [duration=0]) (3 or 4 args)
            if len(args) not in (3, 4):
                self.error(
                    "invalid arguments for status: expected status(clear, effect, unit, [duration])",
                    call,
                )
            clear_arg = str(self.format_intrinsic_arg(args[0], is_ident=False))
            # The engine parses token 1 with java.lang.Boolean.valueOf(), so only
            # the literals "true"/"false" are meaningful here ("1" and "0" are false).
            if clear_arg in ("True", "true", "1"):
                clear_val = "true"
            elif clear_arg in ("False", "false", "0"):
                clear_val = "false"
            else:
                clear_val = clear_arg
            effect = self._validate_content_or_var_arg(
                args[1],
                func_name="status",
                enum_name="StatusEffects",
                registry=REG_STATUS_EFFECTS,
                allowed_content_types=(ContentType.STATUS_EFFECT,),
                context="status effect",
            )
            unit = str(self.format_intrinsic_arg(args[2], is_ident=True))
            duration = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) == 4 else "0"
            self.instructions.append(
                IRRaw(opcode="status", args=[clear_val, effect, unit, duration], loc=loc)
            )
            return "0"

        elif func_name == "explosion":
            self.validate_no_keywords(call, func_name)
            # explosion(team, x, y, radius, damage, [air=1, ground=1, pierce=0, effect=1]) (5 to 9 args)
            if not (5 <= len(args) <= 9):
                self.error(
                    "invalid arguments for explosion: expected explosion(team, x, y, radius, damage, [air, ground, pierce, effect])",
                    call,
                )
            team = self.format_team_operand(args[0])
            x = str(self.format_intrinsic_arg(args[1], is_ident=False))
            y = str(self.format_intrinsic_arg(args[2], is_ident=False))
            radius = str(self.format_intrinsic_arg(args[3], is_ident=False))
            damage = str(self.format_intrinsic_arg(args[4], is_ident=False))
            air = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) >= 6 else "1"
            ground = str(self.format_intrinsic_arg(args[6], is_ident=False)) if len(args) >= 7 else "1"
            pierce = str(self.format_intrinsic_arg(args[7], is_ident=False)) if len(args) >= 8 else "0"
            effect = str(self.format_intrinsic_arg(args[8], is_ident=False)) if len(args) >= 9 else "1"
            air_val = "1" if air in ("True", "true", "1") else ("0" if air in ("False", "false", "0") else air)
            ground_val = "1" if ground in ("True", "true", "1") else ("0" if ground in ("False", "false", "0") else ground)
            pierce_val = "1" if pierce in ("True", "true", "1") else ("0" if pierce in ("False", "false", "0") else pierce)
            effect_val = "1" if effect in ("True", "true", "1") else ("0" if effect in ("False", "false", "0") else effect)
            self.instructions.append(
                IRRaw(
                    opcode="explosion",
                    args=[team, x, y, radius, damage, air_val, ground_val, pierce_val, effect_val],
                    loc=loc,
                )
            )
            return "0"

        elif func_name == "getflag":
            self.validate_no_keywords(call, func_name)
            # Statement form: getflag(result, flag) (2 args)
            # Expression form: result = getflag(flag) (1 arg)
            if len(args) == 2 and is_statement and (target_dest is None):
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                flag = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getflag", args=[dest, flag], loc=loc)
                )
                return dest
            elif len(args) == 1 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                flag = str(self.format_intrinsic_arg(args[0], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="getflag", args=[dest, flag], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for getflag: expected getflag(result, flag) or result = getflag(flag)",
                    call,
                )

        elif func_name == "setflag":
            self.validate_no_keywords(call, func_name)
            if len(args) != 2:
                self.error("invalid arguments for setflag: expected setflag(flag, value)", call)
            flag = str(self.format_intrinsic_arg(args[0], is_ident=False))
            val_raw = str(self.format_intrinsic_arg(args[1], is_ident=False))
            val = "1" if val_raw in ("True", "true", "1") else ("0" if val_raw in ("False", "false", "0") else val_raw)
            self.instructions.append(
                IRRaw(opcode="setflag", args=[flag, val], loc=loc)
            )
            return "0"

        elif func_name == "setprop":
            self.validate_no_keywords(call, func_name)
            if len(args) != 3:
                self.error("invalid arguments for setprop: expected setprop(type, of, value)", call)
            type_arg = self._format_content_or_arg(
                args[0],
                allowed_types=(ContentType.ITEM, ContentType.LIQUID, ContentType.STATUS_EFFECT),
                context="setprop property",
            )
            if isinstance(type_arg, str) and (type_arg.startswith("@") or type_arg.upper() in REG_SENSOR_PROPERTIES.by_source_name):
                type_ = self.validate_arg(type_arg, REG_SENSOR_PROPERTIES, self.loc(args[0]))
            else:
                type_ = str(type_arg)
            of = str(self.format_intrinsic_arg(args[1], is_ident=True))
            val = str(self.format_intrinsic_arg(args[2], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="setprop", args=[type_, of, val], loc=loc)
            )
            return "0"

        elif func_name == "fetch":
            self.validate_no_keywords(call, func_name)
            # Statement form: fetch(type, result, team, [index=0], [extra=0]) (3 to 5 args)
            # Expression form: result = fetch(type, team, [index=0], [extra=0]) (2 to 4 args)
            if 3 <= len(args) <= 5 and is_statement and (target_dest is None):
                type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                type_ = self.validate_arg(type_arg, REG_FETCH_TYPES, self.loc(args[0]))
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                team = self.format_team_operand(args[2])
                index = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
                if len(args) >= 5:
                    if type_ in ("unit", "unitCount"):
                        extra = str(
                            self._format_content_or_arg(
                                args[4],
                                allowed_types=(ContentType.UNIT,),
                                context="fetch unit type",
                            )
                        )
                    elif type_ in ("build", "buildCount"):
                        extra = str(
                            self._format_content_or_arg(
                                args[4],
                                allowed_types=(ContentType.BLOCK,),
                                context="fetch build block",
                            )
                        )
                    else:
                        extra = str(self.format_intrinsic_arg(args[4], is_ident=True))
                else:
                    extra = "0"
                self.instructions.append(
                    IRRaw(opcode="fetch", args=[type_, dest, team, index, extra], loc=loc)
                )
                return dest
            elif 2 <= len(args) <= 4 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                type_arg = self.format_intrinsic_arg(args[0], is_ident=True)
                type_ = self.validate_arg(type_arg, REG_FETCH_TYPES, self.loc(args[0]))
                team = self.format_team_operand(args[1])
                index = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "0"
                if len(args) >= 4:
                    if type_ in ("unit", "unitCount"):
                        extra = str(
                            self._format_content_or_arg(
                                args[3],
                                allowed_types=(ContentType.UNIT,),
                                context="fetch unit type",
                            )
                        )
                    elif type_ in ("build", "buildCount"):
                        extra = str(
                            self._format_content_or_arg(
                                args[3],
                                allowed_types=(ContentType.BLOCK,),
                                context="fetch build block",
                            )
                        )
                    else:
                        extra = str(self.format_intrinsic_arg(args[3], is_ident=True))
                else:
                    extra = "0"
                self.instructions.append(
                    IRRaw(opcode="fetch", args=[type_, dest, team, index, extra], loc=loc)
                )
                return dest
            else:
                self.error(
                    "invalid arguments for fetch: expected fetch(type, result, team, [index], [extra]) or result = fetch(type, team, [index], [extra])",
                    call,
                )

        elif func_name == "sync":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for sync: expected sync(variable)", call)
            var_name = str(self.format_intrinsic_arg(args[0], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="sync", args=[var_name], loc=loc)
            )
            return "0"

        elif func_name == "setrule":
            self.validate_no_keywords(call, func_name)
            if not (2 <= len(args) <= 6):
                self.error(
                    "invalid arguments for setrule: expected setrule(rule, value, [p1, p2, p3, p4])",
                    call,
                )
            rule_arg = self.format_intrinsic_arg(args[0], is_ident=True)
            rule = self.validate_arg(rule_arg, REG_LOGIC_RULES, self.loc(args[0]))
            val = str(self.format_intrinsic_arg(args[1], is_ident=False))
            p1 = (
                str(
                    self._format_content_or_arg(
                        args[2],
                        allowed_types=(ContentType.TEAM,),
                        context="setrule team",
                    )
                )
                if len(args) >= 3
                else "0"
            )
            p2 = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
            p3 = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "0"
            p4 = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) >= 6 else "0"
            self.instructions.append(
                IRRaw(opcode="setrule", args=[rule, val, p1, p2, p3, p4], loc=loc)
            )
            return "0"

        elif func_name == "weathersense":
            self.validate_no_keywords(call, func_name)
            # Statement form: weathersense(to, weather) (2 args)
            # Expression form: to = weathersense(weather) (1 arg)
            if target_dest is not None and len(args) == 1:
                dest = target_dest
                weather_node = args[0]
            elif len(args) == 2:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                weather_node = args[1]
            elif target_dest is None and len(args) == 1:
                dest = self.new_temp()
                weather_node = args[0]
            else:
                self.error(
                    "invalid arguments for weathersense: expected weathersense(weather) or weathersense(to, weather)",
                    call,
                )
            weather = self._validate_content_or_var_arg(
                weather_node,
                func_name="weathersense",
                enum_name="Weathers",
                registry=REG_WEATHERS,
                allowed_content_types=(ContentType.WEATHER,),
                context="weathersense weather",
            )
            self.instructions.append(
                IRRaw(opcode="weathersense", args=[dest, weather], loc=loc)
            )
            return dest

        elif func_name == "weatherset":
            self.validate_no_keywords(call, func_name)
            # weatherset(weather, [state=1]) (1 or 2 args)
            if not (1 <= len(args) <= 2):
                self.error(
                    "invalid arguments for weatherset: expected weatherset(weather, [state=1])",
                    call,
                )
            weather = self._validate_content_or_var_arg(
                args[0],
                func_name="weatherset",
                enum_name="Weathers",
                registry=REG_WEATHERS,
                allowed_content_types=(ContentType.WEATHER,),
                context="weatherset weather",
            )
            state = str(self.format_intrinsic_arg(args[1], is_ident=False)) if len(args) == 2 else "1"
            if state in ("True", "true"):
                state = "1"
            elif state in ("False", "false"):
                state = "0"
            self.instructions.append(
                IRRaw(opcode="weatherset", args=[weather, state], loc=loc)
            )
            return "0"

        elif func_name == "spawnwave":
            self.validate_no_keywords(call, func_name)
            # spawnwave(x, y, [natural=0]) (2 or 3 args)
            if not (2 <= len(args) <= 3):
                self.error(
                    "invalid arguments for spawnwave: expected spawnwave(x, y, [natural=0])",
                    call,
                )
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            natural = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) == 3 else "0"
            if natural in ("True", "true"):
                natural = "1"
            elif natural in ("False", "false"):
                natural = "0"
            self.instructions.append(
                IRRaw(opcode="spawnwave", args=[x, y, natural], loc=loc)
            )
            return "0"

        elif func_name == "effect":
            self.validate_no_keywords(call, func_name)
            # effect(type, x, y, [sizerot=0, color=0, data=0]) (3 to 6 args)
            if not (3 <= len(args) <= 6):
                self.error(
                    "invalid arguments for effect: expected effect(type, x, y, [sizerot=0, color=0, data=0])",
                    call,
                )
            type_ = self._validate_static_enum_arg(
                args[0],
                func_name="effect",
                arg_name="type",
                enum_name="Fx",
                registry=REG_LOGIC_FX,
            )
            x = str(self.format_intrinsic_arg(args[1], is_ident=False))
            y = str(self.format_intrinsic_arg(args[2], is_ident=False))
            sizerot = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
            color = str(self.format_intrinsic_arg(args[4], is_ident=True)) if len(args) >= 5 else "0"
            data = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) >= 6 else "0"
            self.instructions.append(
                IRRaw(opcode="effect", args=[type_, x, y, sizerot, color, data], loc=loc)
            )
            return "0"

        elif func_name == "message":
            # Statement form: message(type, [duration=3], [out_success="@wait"])
            # Expression form: result = message(type, [duration=3])
            kwargs = {kw.arg: kw.value for kw in call.keywords} if call.keywords else {}
            for k in kwargs:
                if k not in ("type", "duration", "out_success", "outSuccess"):
                    self.error(f"unexpected keyword argument '{k}' for message", call)

            if "out_success" in kwargs and "outSuccess" in kwargs:
                self.error("duplicate argument for message: cannot pass both 'out_success' and 'outSuccess'", call)

            if len(args) > 3:
                self.error("too many arguments for message: expected message(type, [duration=3], [out_success='@wait'])", call)

            # extract type
            if len(args) >= 1:
                if "type" in kwargs:
                    self.error("duplicate argument 'type' for message (passed as both positional and keyword argument)", call)
                type_node = args[0]
            elif "type" in kwargs:
                type_node = kwargs["type"]
            else:
                self.error("missing required argument 'type' for message", call)

            type_ = self._validate_static_enum_arg(
                type_node,
                func_name="message",
                arg_name="type",
                enum_name="MessageType",
                registry=REG_MESSAGE_TYPES,
            )

            # extract duration
            if len(args) >= 2:
                if "duration" in kwargs:
                    self.error("duplicate argument 'duration' for message (passed as both positional and keyword argument)", call)
                duration = str(self.format_intrinsic_arg(args[1], is_ident=False))
            elif "duration" in kwargs:
                duration = str(self.format_intrinsic_arg(kwargs["duration"], is_ident=False))
            else:
                duration = "3"

            # extract out_success
            if len(args) >= 3:
                if "out_success" in kwargs:
                    self.error("duplicate argument 'out_success' for message (passed as both positional and keyword argument)", call)
                if "outSuccess" in kwargs:
                    self.error("duplicate argument 'outSuccess' for message (passed as both positional and keyword argument)", call)
                out_success = str(self.format_intrinsic_arg(args[2], is_ident=True))
                dest = out_success
            elif "out_success" in kwargs:
                out_success = str(self.format_intrinsic_arg(kwargs["out_success"], is_ident=True))
                dest = out_success
            elif "outSuccess" in kwargs:
                out_success = str(self.format_intrinsic_arg(kwargs["outSuccess"], is_ident=True))
                dest = out_success
            elif target_dest is not None or not is_statement:
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                out_success = dest
            else:
                dest = "0"
                out_success = "@wait"


            self.instructions.append(
                IRRaw(opcode="message", args=[type_, duration, out_success], loc=loc)
            )
            return dest if (target_dest is not None or not is_statement) else "0"

        elif func_name == "cutscene":
            self.validate_no_keywords(call, func_name)
            # cutscene(action, [p1=0, p2=0, p3=0, p4=0]) (1 to 5 args)
            if not (1 <= len(args) <= 5):
                self.error("invalid arguments for cutscene: expected cutscene(action, [p1, p2, p3, p4])", call)
            action = self._validate_static_enum_arg(
                args[0],
                func_name="cutscene",
                arg_name="action",
                enum_name="CutsceneAction",
                registry=REG_CUTSCENE_ACTIONS,
            )

            if action in ("active", "getHud"):
                if target_dest is not None or not is_statement:
                    dest = target_dest if target_dest is not None else self.new_temp(loc)
                    p1 = dest
                elif len(args) >= 2:
                    p1 = str(self.format_intrinsic_arg(args[1], is_ident=True))
                    dest = p1
                else:
                    self.error(f"cutscene('{action}') requires a destination variable or assignment (e.g. res = cutscene('{action}'))", call)
                p2 = "0"
                p3 = "0"
                p4 = "0"
                self.instructions.append(
                    IRRaw(opcode="cutscene", args=[action, p1, p2, p3, p4], loc=loc)
                )
                return dest

            p1 = str(self.format_intrinsic_arg(args[1], is_ident=False)) if len(args) >= 2 else "0"
            if action == "setHud":
                if p1 in ("True", "true"):
                    p1 = "1"
                elif p1 in ("False", "false"):
                    p1 = "0"
            p2 = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "0"
            p3 = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
            p4 = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "0"

            self.instructions.append(
                IRRaw(opcode="cutscene", args=[action, p1, p2, p3, p4], loc=loc)
            )
            return "0"

        elif func_name == "playsound":
            self.validate_no_keywords(call, func_name)
            # playsound(positional, id, [volume=1, pitch=1, pan=0, x=0, y=0, limit=True])
            if not (2 <= len(args) <= 8):
                self.error("invalid arguments for playsound: expected playsound(positional, id, [volume, pitch, pan, x, y, limit])", call)
            pos_arg = str(self.format_intrinsic_arg(args[0], is_ident=False))
            pos = "true" if pos_arg in ("True", "true", "1") else "false"
            id_ = str(self.format_intrinsic_arg(args[1], is_ident=True))
            volume = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "1"
            pitch = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "1"
            pan = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "0"
            x = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) >= 6 else ("@thisx" if pos == "true" else "0")
            y = str(self.format_intrinsic_arg(args[6], is_ident=False)) if len(args) >= 7 else ("@thisy" if pos == "true" else "0")
            limit_arg = str(self.format_intrinsic_arg(args[7], is_ident=False)) if len(args) >= 8 else "true"
            limit = "true" if limit_arg in ("True", "true", "1") else ("false" if limit_arg in ("False", "false", "0") else limit_arg)
            self.instructions.append(
                IRRaw(opcode="playsound", args=[pos, id_, volume, pitch, pan, x, y, limit], loc=loc)
            )
            return "0"

        elif func_name == "playmusic":
            self.validate_no_keywords(call, func_name)
            # playmusic(name, [interrupt=True])
            if not (1 <= len(args) <= 2):
                self.error("invalid arguments for playmusic: expected playmusic(name, [interrupt=True])", call)
            name = str(self.format_intrinsic_arg(args[0], is_ident=False))
            intr_arg = str(self.format_intrinsic_arg(args[1], is_ident=False)) if len(args) >= 2 else "true"
            intr = "true" if intr_arg in ("True", "true", "1") else ("false" if intr_arg in ("False", "false", "0") else intr_arg)
            self.instructions.append(
                IRRaw(opcode="playmusic", args=[name, intr], loc=loc)
            )
            return "0"

        elif func_name == "makemarker":
            self.validate_no_keywords(call, func_name)
            # makemarker(type, id, x, y, [replace=True])
            if not (4 <= len(args) <= 5):
                self.error("invalid arguments for makemarker: expected makemarker(type, id, x, y, [replace=True])", call)
            type_ = self._validate_static_enum_arg(
                args[0],
                func_name="makemarker",
                arg_name="type",
                enum_name="MarkerType",
                registry=REG_MARKER_TYPES,
            )
            id_ = str(self.format_intrinsic_arg(args[1], is_ident=True))
            x = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y = str(self.format_intrinsic_arg(args[3], is_ident=False))
            replace_arg = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "true"
            replace = "true" if replace_arg in ("True", "true", "1") else ("false" if replace_arg in ("False", "false", "0") else replace_arg)
            self.instructions.append(
                IRRaw(opcode="makemarker", args=[type_, id_, x, y, replace], loc=loc)
            )
            return "0"

        elif func_name == "setmarker":
            self.validate_no_keywords(call, func_name)
            # setmarker(type, id, [p1=0, p2=0, p3=0])
            if not (2 <= len(args) <= 5):
                self.error("invalid arguments for setmarker: expected setmarker(type, id, [p1, p2, p3])", call)
            type_ = self._validate_static_enum_arg(
                args[0],
                func_name="setmarker",
                arg_name="type",
                enum_name="MarkerControl",
                registry=REG_MARKER_CONTROLS,
            )
            id_ = str(self.format_intrinsic_arg(args[1], is_ident=True))
            p1 = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "0"
            if p1 in ("True", "true"):
                p1 = "1"
            elif p1 in ("False", "false"):
                p1 = "0"
            p2 = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
            if p2 in ("True", "true"):
                p2 = "1"
            elif p2 in ("False", "false"):
                p2 = "0"
            p3 = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "0"
            if p3 in ("True", "true"):
                p3 = "1"
            elif p3 in ("False", "false"):
                p3 = "0"
            self.instructions.append(
                IRRaw(opcode="setmarker", args=[type_, id_, p1, p2, p3], loc=loc)
            )
            return "0"

        elif func_name == "localeprint":
            self.validate_no_keywords(call, func_name)
            if len(args) != 1:
                self.error("invalid arguments for localeprint: expected localeprint(value)", call)
            val = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="localeprint", args=[val], loc=loc)
            )
            return "0"

        elif func_name == "clientdata":
            self.validate_no_keywords(call, func_name)
            # clientdata(channel, value, [reliable=False])
            if not (2 <= len(args) <= 3):
                self.error("invalid arguments for clientdata: expected clientdata(channel, value, [reliable=False])", call)
            chan = str(self.format_intrinsic_arg(args[0], is_ident=False))
            val = str(self.format_intrinsic_arg(args[1], is_ident=False))
            rel_arg = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "0"
            rel = "1" if rel_arg in ("True", "true", "1") else "0"
            self.instructions.append(
                IRRaw(opcode="clientdata", args=[chan, val, rel], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def compile_draw_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile draw.<method>(...) call into Mindustry 'draw' or 'drawflush' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        # Mindustry v160.7 Draw sub-commands mapping
        if method_name == "clear":
            # draw.clear(r=0, g=0, b=0)
            # Mindustry v160.7 draw clear only takes (r, g, b). Alpha operand is rejected (MED-01).
            kw_map = {}
            for kw in call.keywords:
                if kw.arg in ("r", "g", "b"):
                    kw_map[kw.arg] = kw.value
                else:
                    self.error(f"invalid arguments for draw.clear: unexpected keyword argument '{kw.arg}'", kw)

            if len(args) > 3:
                self.error("invalid arguments for draw.clear: expected draw.clear([r=0, g=0, b=0]) (at most 3 arguments, alpha is not supported in Mindustry v160.7)", call)

            param_names = ("r", "g", "b")
            resolved_args = {}
            for i, arg in enumerate(args):
                p_name = param_names[i]
                if p_name in kw_map:
                    self.error(f"invalid arguments for draw.clear: duplicate argument '{p_name}'", call)
                resolved_args[p_name] = arg

            for p_name, val in kw_map.items():
                resolved_args[p_name] = val

            r_node = resolved_args.get("r")
            g_node = resolved_args.get("g")
            b_node = resolved_args.get("b")

            r = str(self.format_intrinsic_arg(r_node, is_ident=False)) if r_node is not None else "0"
            g = str(self.format_intrinsic_arg(g_node, is_ident=False)) if g_node is not None else "0"
            b = str(self.format_intrinsic_arg(b_node, is_ident=False)) if b_node is not None else "0"

            self.instructions.append(
                IRRaw(opcode="draw", args=["clear", r, g, b, "0", "0", "0"], loc=loc)
            )
            return "0"


        elif method_name == "color":
            # color(r, g, b, a=255)
            a_arg = None
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "a":
                    a_arg = kw.value
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' in draw.color", kw)
            if len(pos_args) == 4 and a_arg is None:
                a_arg = pos_args[3]
                pos_args = pos_args[:3]
            elif len(pos_args) == 3:
                pass
            else:
                self.error("invalid arguments for draw.color: expected draw.color(r, g, b, [a=255])", call)
            r = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
            g = str(self.format_intrinsic_arg(pos_args[1], is_ident=False))
            b = str(self.format_intrinsic_arg(pos_args[2], is_ident=False))
            a = str(self.format_intrinsic_arg(a_arg, is_ident=False)) if a_arg is not None else "255"
            self.instructions.append(
                IRRaw(opcode="draw", args=["color", r, g, b, a, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "col":
            if len(args) != 1 or call.keywords:
                self.error("invalid arguments for draw.col: expected draw.col(color)", call)
            color = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["col", color, "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "stroke":
            if len(args) != 1 or call.keywords:
                self.error("invalid arguments for draw.stroke: expected draw.stroke(width)", call)
            width = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["stroke", width, "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "line":
            if len(args) != 4 or call.keywords:
                self.error("invalid arguments for draw.line: expected draw.line(x1, y1, x2, y2)", call)
            x1 = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y1 = str(self.format_intrinsic_arg(args[1], is_ident=False))
            x2 = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y2 = str(self.format_intrinsic_arg(args[3], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["line", x1, y1, x2, y2, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "rect":
            if len(args) != 4 or call.keywords:
                self.error("invalid arguments for draw.rect: expected draw.rect(x, y, width, height)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            w = str(self.format_intrinsic_arg(args[2], is_ident=False))
            h = str(self.format_intrinsic_arg(args[3], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["rect", x, y, w, h, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("line_rect", "lineRect"):
            if len(args) != 4 or call.keywords:
                self.error(f"invalid arguments for draw.{method_name}: expected draw.{method_name}(x, y, width, height)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            w = str(self.format_intrinsic_arg(args[2], is_ident=False))
            h = str(self.format_intrinsic_arg(args[3], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["lineRect", x, y, w, h, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "poly":
            rot_arg = None
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "rotation":
                    rot_arg = kw.value
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' in draw.poly", kw)
            if len(pos_args) == 5 and rot_arg is None:
                rot_arg = pos_args[4]
                pos_args = pos_args[:4]
            elif len(pos_args) == 4:
                pass
            else:
                self.error("invalid arguments for draw.poly: expected draw.poly(x, y, sides, radius, [rotation=0])", call)
            x = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(pos_args[1], is_ident=False))
            sides = str(self.format_intrinsic_arg(pos_args[2], is_ident=False))
            radius = str(self.format_intrinsic_arg(pos_args[3], is_ident=False))
            rot = str(self.format_intrinsic_arg(rot_arg, is_ident=False)) if rot_arg is not None else "0"
            self.instructions.append(
                IRRaw(opcode="draw", args=["poly", x, y, sides, radius, rot, "0"], loc=loc)
            )
            return "0"

        elif method_name in ("line_poly", "linePoly"):
            rot_arg = None
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "rotation":
                    rot_arg = kw.value
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' in draw.{method_name}", kw)
            if len(pos_args) == 5 and rot_arg is None:
                rot_arg = pos_args[4]
                pos_args = pos_args[:4]
            elif len(pos_args) == 4:
                pass
            else:
                self.error(f"invalid arguments for draw.{method_name}: expected draw.{method_name}(x, y, sides, radius, [rotation=0])", call)
            x = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(pos_args[1], is_ident=False))
            sides = str(self.format_intrinsic_arg(pos_args[2], is_ident=False))
            radius = str(self.format_intrinsic_arg(pos_args[3], is_ident=False))
            rot = str(self.format_intrinsic_arg(rot_arg, is_ident=False)) if rot_arg is not None else "0"
            self.instructions.append(
                IRRaw(opcode="draw", args=["linePoly", x, y, sides, radius, rot, "0"], loc=loc)
            )
            return "0"

        elif method_name == "triangle":
            if len(args) != 6 or call.keywords:
                self.error("invalid arguments for draw.triangle: expected draw.triangle(x1, y1, x2, y2, x3, y3)", call)
            x1 = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y1 = str(self.format_intrinsic_arg(args[1], is_ident=False))
            x2 = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y2 = str(self.format_intrinsic_arg(args[3], is_ident=False))
            x3 = str(self.format_intrinsic_arg(args[4], is_ident=False))
            y3 = str(self.format_intrinsic_arg(args[5], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["triangle", x1, y1, x2, y2, x3, y3], loc=loc)
            )
            return "0"

        elif method_name == "image":
            size_arg = None
            rot_arg = None
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "size":
                    size_arg = kw.value
                elif kw.arg == "rotation":
                    rot_arg = kw.value
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' in draw.image", kw)
            if len(pos_args) == 5 and size_arg is None and rot_arg is None:
                size_arg = pos_args[3]
                rot_arg = pos_args[4]
                pos_args = pos_args[:3]
            elif len(pos_args) == 4 and size_arg is None:
                size_arg = pos_args[3]
                pos_args = pos_args[:3]
            elif len(pos_args) == 3:
                pass
            else:
                self.error("invalid arguments for draw.image: expected draw.image(x, y, image, [size=32], [rotation=0])", call)
            x = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(pos_args[1], is_ident=False))
            img = str(self.format_intrinsic_arg(pos_args[2], is_ident=True))
            size = str(self.format_intrinsic_arg(size_arg, is_ident=False)) if size_arg is not None else "32"
            rot = str(self.format_intrinsic_arg(rot_arg, is_ident=False)) if rot_arg is not None else "0"
            self.instructions.append(
                IRRaw(opcode="draw", args=["image", x, y, img, size, rot, "0"], loc=loc)
            )
            return "0"

        elif method_name == "print":
            align_arg = None
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "align":
                    align_arg = kw.value
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' in draw.print", kw)
            if len(pos_args) == 3 and align_arg is None:
                align_arg = pos_args[2]
                pos_args = pos_args[:2]
            elif len(pos_args) == 2:
                pass
            else:
                self.error("invalid arguments for draw.print: expected draw.print(x, y, [align=0])", call)
            x = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(pos_args[1], is_ident=False))
            if align_arg is not None:
                align_val = self.format_intrinsic_arg(align_arg, is_ident=False)
                raw_str = str(align_val)
                if raw_str in REG_ALIGN.by_token or raw_str in REG_ALIGN.by_source_name:
                    align = REG_ALIGN.get_token(raw_str)
                elif raw_str.startswith('"') and raw_str.endswith('"'):
                    unquoted = raw_str[1:-1]
                    if unquoted in REG_ALIGN.by_token or unquoted in REG_ALIGN.by_source_name:
                        align = REG_ALIGN.get_token(unquoted)
                    else:
                        self.error(f"unknown align '{unquoted}'", align_arg)
                elif raw_str.isdigit() or (raw_str.startswith("-") and raw_str[1:].isdigit()) or raw_str.isidentifier():
                    align = raw_str
                else:
                    self.error(f"invalid align argument '{raw_str}'", align_arg)
            else:
                align = "0"
            self.instructions.append(
                IRRaw(opcode="draw", args=["print", x, y, align, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "translate":
            if len(args) != 2 or call.keywords:
                self.error("invalid arguments for draw.translate: expected draw.translate(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["translate", x, y, "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "scale":
            if len(args) != 2 or call.keywords:
                self.error("invalid arguments for draw.scale: expected draw.scale(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["scale", x, y, "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "rotate":
            if len(args) != 1 or call.keywords:
                self.error("invalid arguments for draw.rotate: expected draw.rotate(degrees)", call)
            deg = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="draw", args=["rotate", "0", "0", deg, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "reset":
            if len(args) != 0 or call.keywords:
                self.error("invalid arguments for draw.reset: expected draw.reset()", call)
            self.instructions.append(
                IRRaw(opcode="draw", args=["reset", "0", "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "flush":
            if len(args) != 1 or call.keywords:
                self.error("invalid arguments for draw.flush: expected draw.flush(display)", call)
            target = str(self.format_intrinsic_arg(args[0], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="drawflush", args=[target], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown draw method: 'draw.{method_name}'", call)

    def compile_control_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile control.<method>(...) into a Mindustry v160.7 'control' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "control"

        if method_name == "enabled":
            if len(args) != 2 or call.keywords:
                self.error(
                    f"invalid arguments for {ns}.enabled: expected {ns}.enabled(target, value)",
                    call,
                )
            target = self.format_control_target(args[0])
            value = self.format_control_value(args[1])
            params = ["enabled", target, value, "0", "0", "0"]

        elif method_name == "shoot":
            if len(args) != 4 or call.keywords:
                self.error(
                    f"invalid arguments for {ns}.shoot: expected {ns}.shoot(target, x, y, shoot)",
                    call,
                )
            target = self.format_control_target(args[0])
            x = self.format_control_value(args[1])
            y = self.format_control_value(args[2])
            shoot = self.format_control_value(args[3])
            params = ["shoot", target, x, y, shoot, "0"]

        elif method_name == "shootp":
            if len(args) != 3 or call.keywords:
                self.error(
                    f"invalid arguments for {ns}.shootp: expected {ns}.shootp(target, unit, shoot)",
                    call,
                )
            target = self.format_control_target(args[0])
            unit = self.format_control_value(args[1])
            shoot = self.format_control_value(args[2])
            params = ["shootp", target, unit, shoot, "0", "0"]

        elif method_name == "config":
            if len(args) != 2 or call.keywords:
                self.error(
                    f"invalid arguments for {ns}.config: expected {ns}.config(target, value)",
                    call,
                )
            target = self.format_control_target(args[0])
            cdef = self._resolve_content_def(args[1])
            if cdef is not None:
                value = self._format_content_token(
                    cdef,
                    self.loc(args[1]),
                    allowed_types=(
                        ContentType.ITEM,
                        ContentType.LIQUID,
                        ContentType.BLOCK,
                        ContentType.UNIT,
                    ),
                    context=f"{ns}.config",
                )
            else:
                value = self.format_control_value(args[1])
            params = ["config", target, value, "0", "0", "0"]

        elif method_name == "color":
            if len(args) != 2 or call.keywords:
                self.error(
                    f"invalid arguments for {ns}.color: expected {ns}.color(target, value)",
                    call,
                )
            target = self.format_control_target(args[0])
            value = self.format_control_value(args[1])
            params = ["color", target, value, "0", "0", "0"]

        else:
            self.error(f"unknown control method: '{ns}.{method_name}'", call)

        self.instructions.append(IRRaw(opcode="control", args=params, loc=loc))
        return "0"

    def compile_ucontrol_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile ucontrol.<method>(...) call into Mindustry 'ucontrol' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "ucontrol"

        # Mindustry v160.7 UnitControl mapping
        if method_name in ("idle", "stop"):
            if len(args) != 0 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}()", call)
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=[method_name, "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "move":
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.move: expected {ns}.move(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["move", x, y, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "approach":
            if len(args) != 3 or call.keywords:
                self.error(f"invalid arguments for {ns}.approach: expected {ns}.approach(x, y, radius)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            r = str(self.format_intrinsic_arg(args[2], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["approach", x, y, r, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "pathfind":
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.pathfind: expected {ns}.pathfind(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["pathfind", x, y, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("auto_pathfind", "autoPathfind"):
            if len(args) != 0 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}()", call)
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["autoPathfind", "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "boost":
            if len(args) != 1 or call.keywords:
                self.error(f"invalid arguments for {ns}.boost: expected {ns}.boost(enable)", call)
            enable = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["boost", enable, "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "target":
            if len(args) != 3 or call.keywords:
                self.error(f"invalid arguments for {ns}.target: expected {ns}.target(x, y, shoot)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            shoot = str(self.format_intrinsic_arg(args[2], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["target", x, y, shoot, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "targetp":
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.targetp: expected {ns}.targetp(unit, shoot)", call)
            unit = str(self.format_intrinsic_arg(args[0], is_ident=True))
            shoot = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["targetp", unit, shoot, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("item_drop", "itemDrop"):
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(to, amount)", call)
            to = str(self.format_intrinsic_arg(args[0], is_ident=True))
            amount = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["itemDrop", to, amount, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("item_take", "itemTake"):
            if len(args) != 3 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(from_, item, amount)", call)
            from_ = str(self.format_intrinsic_arg(args[0], is_ident=True))
            item = str(
                self._format_content_or_arg(
                    args[1],
                    allowed_types=(ContentType.ITEM,),
                    context=f"{ns}.{method_name} item",
                )
            )
            amount = str(self.format_intrinsic_arg(args[2], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["itemTake", from_, item, amount, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("pay_drop", "payDrop"):
            if len(args) != 0 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}()", call)
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["payDrop", "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("pay_take", "payTake"):
            if len(args) != 1 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(take_units)", call)
            take_units = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["payTake", take_units, "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("pay_enter", "payEnter"):
            if len(args) != 0 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}()", call)
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["payEnter", "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "mine":
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.mine: expected {ns}.mine(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["mine", x, y, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "flag":
            if len(args) != 1 or call.keywords:
                self.error(f"invalid arguments for {ns}.flag: expected {ns}.flag(value)", call)
            val = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["flag", val, "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "build":
            if len(args) != 5 or call.keywords:
                self.error(f"invalid arguments for {ns}.build: expected {ns}.build(x, y, block, rotation, config)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            block = str(
                self._format_content_or_arg(
                    args[2],
                    allowed_types=(ContentType.BLOCK,),
                    context=f"{ns}.build block",
                )
            )
            rot = str(self.format_intrinsic_arg(args[3], is_ident=False))
            config = str(
                self._format_content_or_arg(
                    args[4],
                    allowed_types=(ContentType.ITEM, ContentType.LIQUID, ContentType.BLOCK, ContentType.UNIT),
                    context=f"{ns}.build config",
                    is_ident=False,
                )
            )
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["build", x, y, block, rot, config], loc=loc)
            )
            return "0"

        elif method_name == "deconstruct":
            if len(args) != 2 or call.keywords:
                self.error(f"invalid arguments for {ns}.deconstruct: expected {ns}.deconstruct(x, y)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["deconstruct", x, y, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("get_block", "getBlock"):
            if len(args) != 5 or call.keywords:
                self.error(f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(x, y, out_type, out_building, out_floor)", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            out_t = str(self.format_intrinsic_arg(args[2], is_ident=True))
            out_b = str(self.format_intrinsic_arg(args[3], is_ident=True))
            out_f = str(self.format_intrinsic_arg(args[4], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["getBlock", x, y, out_t, out_b, out_f], loc=loc)
            )
            return "0"

        elif method_name == "within":
            if call.keywords:
                self.error(f"invalid arguments for {ns}.within: does not accept keyword arguments", call)
            if len(args) == 3 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                x = str(self.format_intrinsic_arg(args[0], is_ident=False))
                y = str(self.format_intrinsic_arg(args[1], is_ident=False))
                r = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IRRaw(opcode="ucontrol", args=["within", x, y, r, dest, "0"], loc=loc)
                )
                return dest
            elif len(args) == 4:
                x = str(self.format_intrinsic_arg(args[0], is_ident=False))
                y = str(self.format_intrinsic_arg(args[1], is_ident=False))
                r = str(self.format_intrinsic_arg(args[2], is_ident=False))
                out_res = str(self.format_intrinsic_arg(args[3], is_ident=True))
                self.instructions.append(
                    IRRaw(opcode="ucontrol", args=["within", x, y, r, out_res, "0"], loc=loc)
                )
                if target_dest is not None and target_dest != out_res:
                    self.instructions.append(IRSet(to=target_dest, from_=out_res, loc=loc))
                    return target_dest
                return out_res
            else:
                self.error(
                    f"invalid arguments for {ns}.within: expected {ns}.within(x, y, radius, out_result) or result = {ns}.within(x, y, radius)",
                    call,
                )

        elif method_name == "unbind":
            if len(args) != 0 or call.keywords:
                self.error(f"invalid arguments for {ns}.unbind: expected {ns}.unbind()", call)
            self.instructions.append(
                IRRaw(opcode="ucontrol", args=["unbind", "0", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown ucontrol method: '{ns}.{method_name}'", call)

    def compile_ulocate_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile ulocate.<method>(...) call into Mindustry 'ulocate' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "ulocate"

        # Mindustry v160.7 UnitLocate mapping
        if method_name == "ore":
            if len(args) == 1 and not call.keywords:
                self.error(f"invalid arguments for {ns}.ore: for statement calls expected {ns}.ore(ore, out_x, out_y, out_found, [out_build]); for tuple unpacking use: out_x, out_y, out_found = {ns}.ore(ore)", call)
            elif len(args) == 4 and not call.keywords:
                ore = str(
                    self._format_content_or_arg(
                        args[0],
                        allowed_types=(ContentType.ITEM,),
                        context=f"{ns}.ore",
                    )
                )
                out_x = str(self.format_intrinsic_arg(args[1], is_ident=True))
                out_y = str(self.format_intrinsic_arg(args[2], is_ident=True))
                out_found = str(self.format_intrinsic_arg(args[3], is_ident=True))
                out_build = self.new_temp(loc)
            elif len(args) == 5 and not call.keywords:
                ore = str(
                    self._format_content_or_arg(
                        args[0],
                        allowed_types=(ContentType.ITEM,),
                        context=f"{ns}.ore",
                    )
                )
                out_x = str(self.format_intrinsic_arg(args[1], is_ident=True))
                out_y = str(self.format_intrinsic_arg(args[2], is_ident=True))
                out_found = str(self.format_intrinsic_arg(args[3], is_ident=True))
                out_build = str(self.format_intrinsic_arg(args[4], is_ident=True))
            else:
                self.error(f"invalid arguments for {ns}.ore: expected {ns}.ore(ore, out_x, out_y, out_found, [out_build]) or tuple unpacking", call)
            self.instructions.append(
                IRRaw(opcode="ulocate", args=["ore", "core", "true", ore, out_x, out_y, out_found, out_build], loc=loc)
            )
            return "0"

        elif method_name == "building":
            if len(args) == 2 and not call.keywords:
                self.error(f"invalid arguments for {ns}.building: for statement calls expected {ns}.building(group, enemy, out_x, out_y, out_found, out_building); for tuple unpacking use: core_x, core_y, found, building = {ns}.building(group, enemy)", call)
            elif len(args) != 6 or call.keywords:
                self.error(f"invalid arguments for {ns}.building: expected {ns}.building(group, enemy, out_x, out_y, out_found, out_building) or tuple unpacking", call)
            group = str(self.format_intrinsic_arg(args[0], is_ident=True))
            enemy = str(self.format_intrinsic_arg(args[1], is_ident=False))
            out_x = str(self.format_intrinsic_arg(args[2], is_ident=True))
            out_y = str(self.format_intrinsic_arg(args[3], is_ident=True))
            out_found = str(self.format_intrinsic_arg(args[4], is_ident=True))
            out_build = str(self.format_intrinsic_arg(args[5], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="ulocate", args=["building", group, enemy, "@copper", out_x, out_y, out_found, out_build], loc=loc)
            )
            return "0"

        elif method_name == "spawn":
            enemy = "true"
            pos_args = list(args)
            for kw in call.keywords:
                if kw.arg == "enemy":
                    enemy = str(self.format_intrinsic_arg(kw.value, is_ident=False))
                else:
                    self.error(f"unexpected keyword argument '{kw.arg}' for {ns}.spawn", call)

            if len(pos_args) == 0 and not call.keywords:
                self.error(f"invalid arguments for {ns}.spawn: for statement calls expected {ns}.spawn(out_x, out_y, out_found, [out_build]); for tuple unpacking use: out_x, out_y, out_found, out_build = {ns}.spawn([enemy])", call)
            elif len(pos_args) == 3:
                out_x = str(self.format_intrinsic_arg(pos_args[0], is_ident=True))
                out_y = str(self.format_intrinsic_arg(pos_args[1], is_ident=True))
                out_found = str(self.format_intrinsic_arg(pos_args[2], is_ident=True))
                out_build = self.new_temp(loc)
            elif len(pos_args) == 4:
                if not call.keywords and isinstance(pos_args[0], ast.Constant) and isinstance(pos_args[0].value, bool):
                    enemy = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
                    out_x = str(self.format_intrinsic_arg(pos_args[1], is_ident=True))
                    out_y = str(self.format_intrinsic_arg(pos_args[2], is_ident=True))
                    out_found = str(self.format_intrinsic_arg(pos_args[3], is_ident=True))
                    out_build = self.new_temp(loc)
                else:
                    out_x = str(self.format_intrinsic_arg(pos_args[0], is_ident=True))
                    out_y = str(self.format_intrinsic_arg(pos_args[1], is_ident=True))
                    out_found = str(self.format_intrinsic_arg(pos_args[2], is_ident=True))
                    out_build = str(self.format_intrinsic_arg(pos_args[3], is_ident=True))
            elif len(pos_args) == 5:
                enemy = str(self.format_intrinsic_arg(pos_args[0], is_ident=False))
                out_x = str(self.format_intrinsic_arg(pos_args[1], is_ident=True))
                out_y = str(self.format_intrinsic_arg(pos_args[2], is_ident=True))
                out_found = str(self.format_intrinsic_arg(pos_args[3], is_ident=True))
                out_build = str(self.format_intrinsic_arg(pos_args[4], is_ident=True))
            else:
                self.error(f"invalid arguments for {ns}.spawn: expected {ns}.spawn([enemy,] out_x, out_y, out_found, [out_build]) or tuple unpacking", call)
            self.instructions.append(
                IRRaw(opcode="ulocate", args=["spawn", "core", enemy, "@copper", out_x, out_y, out_found, out_build], loc=loc)
            )
            return "0"

        elif method_name == "damaged":
            if len(args) == 0 and not call.keywords:
                self.error(f"invalid arguments for {ns}.damaged: for statement calls expected {ns}.damaged(out_x, out_y, out_found, out_building); for tuple unpacking use: out_x, out_y, out_found, out_build = {ns}.damaged()", call)
            elif len(args) != 4 or call.keywords:
                self.error(f"invalid arguments for {ns}.damaged: expected {ns}.damaged(out_x, out_y, out_found, out_building) or tuple unpacking", call)
            out_x = str(self.format_intrinsic_arg(args[0], is_ident=True))
            out_y = str(self.format_intrinsic_arg(args[1], is_ident=True))
            out_found = str(self.format_intrinsic_arg(args[2], is_ident=True))
            out_build = str(self.format_intrinsic_arg(args[3], is_ident=True))
            self.instructions.append(
                IRRaw(opcode="ulocate", args=["damaged", "core", "true", "@copper", out_x, out_y, out_found, out_build], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown ulocate method: '{ns}.{method_name}'", call)

    def compile_op_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile op.<method>(...) call into Mindustry 'op' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        if call.keywords:
            self.error(f"keyword arguments are not supported in op.{method_name}()", call)

        op_name = OP_METHOD_NAME_MAP.get(method_name)
        if op_name is None:
            self.error(f"unknown op method: 'op.{method_name}'", call)

        is_unary = REG_LOGIC_OPS.is_unary(op_name)

        if is_unary:
            if len(args) == 2:
                # Statement form: op.<method>(dest, a)
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                a = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IROp(op=op_name, dest=dest, a=a, b="0", loc=loc)
                )
                if target_dest is not None and target_dest != dest:
                    self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                    return target_dest
                return dest
            elif len(args) == 1:
                # Expression form: dest = op.<method>(a)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                a = str(self.format_intrinsic_arg(args[0], is_ident=False))
                self.instructions.append(
                    IROp(op=op_name, dest=dest, a=a, b="0", loc=loc)
                )
                return dest
            elif len(args) == 0:
                self.error(
                    f"unary operation 'op.{method_name}' requires 1 operand (expression form: op.{method_name}(a)) or 2 arguments (statement form: op.{method_name}(dest, a)), got 0",
                    call,
                )
            else:
                self.error(
                    f"unary operation 'op.{method_name}' takes at most 2 arguments (dest, a), got {len(args)}",
                    call,
                )
        else:
            # Binary operation
            if len(args) == 3:
                # Statement form: op.<method>(dest, a, b)
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
                a = str(self.format_intrinsic_arg(args[1], is_ident=False))
                b = str(self.format_intrinsic_arg(args[2], is_ident=False))
                self.instructions.append(
                    IROp(op=op_name, dest=dest, a=a, b=b, loc=loc)
                )
                if target_dest is not None and target_dest != dest:
                    self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                    return target_dest
                return dest
            elif len(args) == 2:
                # Expression form: dest = op.<method>(a, b)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                a = str(self.format_intrinsic_arg(args[0], is_ident=False))
                b = str(self.format_intrinsic_arg(args[1], is_ident=False))
                self.instructions.append(
                    IROp(op=op_name, dest=dest, a=a, b=b, loc=loc)
                )
                return dest
            elif len(args) < 2:
                self.error(
                    f"binary operation 'op.{method_name}' requires 2 operands (expression form: op.{method_name}(a, b)) or 3 arguments (statement form: op.{method_name}(dest, a, b)), got {len(args)}",
                    call,
                )
            else:
                self.error(
                    f"binary operation 'op.{method_name}' takes at most 3 arguments (dest, a, b), got {len(args)}",
                    call,
                )

    def compile_cutscene_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile cutscene.<method>(...) call into Mindustry 'cutscene' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        if method_name == "active":
            if call.keywords:
                self.error("cutscene.active does not support keyword arguments", call)
            if target_dest is not None or not is_statement:
                dest = target_dest if target_dest is not None else self.new_temp(loc)
            elif len(args) == 1:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
            else:
                self.error("cutscene.active requires a destination variable or assignment (e.g. res = cutscene.active())", call)
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["active", dest, "0", "0", "0"], loc=loc)
            )
            return dest

        elif method_name in ("get_hud", "getHud"):
            if call.keywords:
                self.error(f"cutscene.{method_name} does not support keyword arguments", call)
            if target_dest is not None or not is_statement:
                dest = target_dest if target_dest is not None else self.new_temp(loc)
            elif len(args) == 1:
                dest = str(self.format_intrinsic_arg(args[0], is_ident=True))
            else:
                self.error(f"cutscene.{method_name} requires a destination variable or assignment (e.g. res = cutscene.{method_name}())", call)
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["getHud", dest, "0", "0", "0"], loc=loc)
            )
            return dest

        elif method_name == "pan":
            if not (2 <= len(args) <= 3) or call.keywords:
                self.error("invalid arguments for cutscene.pan: expected cutscene.pan(x, y, [speed=0.06])", call)
            x = str(self.format_intrinsic_arg(args[0], is_ident=False))
            y = str(self.format_intrinsic_arg(args[1], is_ident=False))
            speed = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) == 3 else "0.06"
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["pan", x, y, speed, "0"], loc=loc)
            )
            return "0"

        elif method_name == "zoom":
            if len(args) != 1 or call.keywords:
                self.error("invalid arguments for cutscene.zoom: expected cutscene.zoom(level)", call)
            level = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["zoom", level, "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "stop":
            if len(args) != 0 or call.keywords:
                self.error("invalid arguments for cutscene.stop: expected cutscene.stop()", call)
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["stop", "0", "0", "0", "0"], loc=loc)
            )
            return "0"

        elif method_name == "shake":
            if len(args) != 2 or call.keywords:
                self.error("invalid arguments for cutscene.shake: expected cutscene.shake(amount, duration)", call)
            amount = str(self.format_intrinsic_arg(args[0], is_ident=False))
            duration = str(self.format_intrinsic_arg(args[1], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["shake", amount, duration, "0", "0"], loc=loc)
            )
            return "0"

        elif method_name in ("set_hud", "setHud"):
            if len(args) != 1 or call.keywords:
                self.error(f"invalid arguments for cutscene.{method_name}: expected cutscene.{method_name}(shown)", call)
            shown_arg = str(self.format_intrinsic_arg(args[0], is_ident=False))
            if shown_arg in ("True", "true"):
                shown = "1"
            elif shown_arg in ("False", "false"):
                shown = "0"
            else:
                shown = shown_arg
            self.instructions.append(
                IRRaw(opcode="cutscene", args=["setHud", shown, "0", "0", "0"], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown cutscene method: 'cutscene.{method_name}'", call)

    def compile_sound_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        if call.keywords:
            self.error(f"sound.{method_name} does not accept keyword arguments", call.keywords[0])

        if method_name == "play":
            # sound.play(id, [volume=1, pitch=1, pan=0, limit=True])
            if not (1 <= len(args) <= 5):
                self.error("invalid arguments for sound.play: expected sound.play(id, [volume=1, pitch=1, pan=0, limit=True])", call)
            id_ = str(self.format_intrinsic_arg(args[0], is_ident=True))
            volume = str(self.format_intrinsic_arg(args[1], is_ident=False)) if len(args) >= 2 else "1"
            pitch = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) >= 3 else "1"
            pan = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "0"
            limit_arg = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "true"
            limit = "true" if limit_arg in ("True", "true", "1") else ("false" if limit_arg in ("False", "false", "0") else limit_arg)
            self.instructions.append(
                IRRaw(opcode="playsound", args=["false", id_, volume, pitch, pan, "0", "0", limit], loc=loc)
            )
            return "0"

        elif method_name in ("play_at", "playAt"):
            # sound.play_at(id, x, y, [volume=1, pitch=1, limit=True])
            if not (3 <= len(args) <= 6):
                self.error(f"invalid arguments for sound.{method_name}: expected sound.{method_name}(id, x, y, [volume=1, pitch=1, limit=True])", call)
            id_ = str(self.format_intrinsic_arg(args[0], is_ident=True))
            x = str(self.format_intrinsic_arg(args[1], is_ident=False))
            y = str(self.format_intrinsic_arg(args[2], is_ident=False))
            volume = str(self.format_intrinsic_arg(args[3], is_ident=False)) if len(args) >= 4 else "1"
            pitch = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "1"
            limit_arg = str(self.format_intrinsic_arg(args[5], is_ident=False)) if len(args) >= 6 else "true"
            limit = "true" if limit_arg in ("True", "true", "1") else ("false" if limit_arg in ("False", "false", "0") else limit_arg)
            self.instructions.append(
                IRRaw(opcode="playsound", args=["true", id_, volume, pitch, "0", x, y, limit], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown sound method: 'sound.{method_name}'", call)

    def compile_music_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        if call.keywords:
            self.error(f"music.{method_name} does not accept keyword arguments", call.keywords[0])

        if method_name == "play":
            # music.play(name, [interrupt=True])
            if not (1 <= len(args) <= 2):
                self.error("invalid arguments for music.play: expected music.play(name, [interrupt=True])", call)
            name = str(self.format_intrinsic_arg(args[0], is_ident=False))
            intr_arg = str(self.format_intrinsic_arg(args[1], is_ident=False)) if len(args) >= 2 else "true"
            intr = "true" if intr_arg in ("True", "true", "1") else ("false" if intr_arg in ("False", "false", "0") else intr_arg)
            self.instructions.append(
                IRRaw(opcode="playmusic", args=[name, intr], loc=loc)
            )
            return "0"

        elif method_name == "stop":
            # music.stop() -> playmusic null false
            if len(args) != 0:
                self.error("invalid arguments for music.stop: expected music.stop()", call)
            self.instructions.append(
                IRRaw(opcode="playmusic", args=["null", "false"], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown music method: 'music.{method_name}'", call)

    def compile_marker_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args

        if method_name == "make":
            # marker.make(type, id, x, y, [replace=True])
            if call.keywords:
                self.error("marker.make does not support keyword arguments", call.keywords[0])
            if not (4 <= len(args) <= 5):
                self.error("invalid arguments for marker.make: expected marker.make(type, id, x, y, [replace=True])", call)
            type_ = self._validate_static_enum_arg(
                args[0],
                func_name="marker.make",
                arg_name="type",
                enum_name="MarkerType",
                registry=REG_MARKER_TYPES,
            )
            id_ = str(self.format_intrinsic_arg(args[1], is_ident=True))
            x = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y = str(self.format_intrinsic_arg(args[3], is_ident=False))
            replace_arg = str(self.format_intrinsic_arg(args[4], is_ident=False)) if len(args) >= 5 else "true"
            replace = "true" if replace_arg in ("True", "true", "1") else ("false" if replace_arg in ("False", "false", "0") else replace_arg)
            self.instructions.append(
                IRRaw(opcode="makemarker", args=[type_, id_, x, y, replace], loc=loc)
            )
            return "0"

        if method_name == "texture":
            # marker.texture(id, name, [print_flush=False])
            # Engine order is: setmarker texture <id> <printFlush> <name> <p3>
            # where printFlush (p1) is a boolean and name is read from p2.
            if call.keywords:
                self.error("marker.texture does not support keyword arguments", call.keywords[0])
            if not (2 <= len(args) <= 3):
                self.error(
                    "invalid arguments for marker.texture: expected marker.texture(id, name, [print_flush=False])",
                    call,
                )
            id_ = str(self.format_intrinsic_arg(args[0], is_ident=True))
            name = str(self.format_intrinsic_arg(args[1], is_ident=False))
            flush_arg = str(self.format_intrinsic_arg(args[2], is_ident=False)) if len(args) == 3 else "False"
            print_flush = "1" if flush_arg in ("True", "true") else ("0" if flush_arg in ("False", "false") else flush_arg)
            self.instructions.append(
                IRRaw(opcode="setmarker", args=["texture", id_, print_flush, name, "0"], loc=loc)
            )
            return "0"

        ctrl_map = {
            "remove": ("remove", 0),
            "world": ("world", 1),
            "minimap": ("minimap", 1),
            "light": ("light", 1),
            "autoscale": ("autoscale", 1),
            "pos": ("pos", 2),
            "end_pos": ("endPos", 2),
            "endPos": ("endPos", 2),
            "draw_layer": ("drawLayer", 1),
            "drawLayer": ("drawLayer", 1),
            "color": ("color", 1),
            "radius": ("radius", 1),
            "stroke": ("stroke", 1),
            "outline": ("outline", 1),
            "rotation": ("rotation", 1),
            "shape": ("shape", 3),
            "arc": ("arc", 2),
            "flush_text": ("flushText", 1),
            "flushText": ("flushText", 1),
            "font_size": ("fontSize", 1),
            "fontSize": ("fontSize", 1),
            "text_height": ("textHeight", 1),
            "textHeight": ("textHeight", 1),
            "text_align": ("textAlign", 1),
            "textAlign": ("textAlign", 1),
            "line_align": ("lineAlign", 1),
            "lineAlign": ("lineAlign", 1),
            "label_flags": ("labelFlags", 2),
            "labelFlags": ("labelFlags", 2),
            "texture_size": ("textureSize", 2),
            "textureSize": ("textureSize", 2),
            "posi": ("posi", 3),
            "uvi": ("uvi", 3),
            "colori": ("colori", 2),
        }

        if method_name in ctrl_map:
            if call.keywords:
                self.error(f"marker.{method_name} does not support keyword arguments", call.keywords[0])
            ctrl_type, expected_params = ctrl_map[method_name]
            if len(args) < 1:
                self.error(f"marker.{method_name} requires at least an id argument", call)
            p_args = args[1:]
            if len(p_args) != expected_params:
                self.error(
                    f"invalid arguments for marker.{method_name}: expected {expected_params + 1} argument{'s' if expected_params != 0 else ''} (id, {expected_params} parameter{'s' if expected_params != 1 else ''}), got {len(args)}",
                    call,
                )
            id_ = str(self.format_intrinsic_arg(args[0], is_ident=True))
            p1 = "0"
            p2 = "0"
            p3 = "0"
            if len(p_args) >= 1:
                p1_val = str(self.format_intrinsic_arg(p_args[0], is_ident=False))
                p1 = "1" if p1_val in ("True", "true") else ("0" if p1_val in ("False", "false") else p1_val)
            if len(p_args) >= 2:
                p2_val = str(self.format_intrinsic_arg(p_args[1], is_ident=False))
                p2 = "1" if p2_val in ("True", "true") else ("0" if p2_val in ("False", "false") else p2_val)
            if len(p_args) >= 3:
                p3_val = str(self.format_intrinsic_arg(p_args[2], is_ident=False))
                p3 = "1" if p3_val in ("True", "true") else ("0" if p3_val in ("False", "false") else p3_val)
            self.instructions.append(
                IRRaw(opcode="setmarker", args=[ctrl_type, id_, p1, p2, p3], loc=loc)
            )
            return "0"

        self.error(f"unknown marker method: 'marker.{method_name}'", call)

    def compile_status_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile status.<method>(...) call into Mindustry 'status' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "status"

        if method_name == "apply":
            # status.apply(unit, effect, [duration=0]) (2 or 3 args, supports keyword arguments)
            unit_node = None
            effect_node = None
            duration_node = None

            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if any(k not in ("unit", "effect", "duration") for k in kw_map):
                self.error(
                    f"invalid keyword arguments for {ns}.apply: expected {ns}.apply(unit, effect, [duration=0])",
                    call,
                )

            if len(args) == 0 and kw_map:
                unit_node = kw_map.get("unit")
                effect_node = kw_map.get("effect")
                duration_node = kw_map.get("duration")
            elif len(args) == 1:
                if "unit" in kw_map:
                    self.error(f"duplicate argument 'unit' for {ns}.apply (passed as both positional and keyword argument)", call)
                unit_node = args[0]
                effect_node = kw_map.get("effect")
                duration_node = kw_map.get("duration")
            elif len(args) == 2:
                if "unit" in kw_map:
                    self.error(f"duplicate argument 'unit' for {ns}.apply (passed as both positional and keyword argument)", call)
                if "effect" in kw_map:
                    self.error(f"duplicate argument 'effect' for {ns}.apply (passed as both positional and keyword argument)", call)
                unit_node = args[0]
                effect_node = args[1]
                duration_node = kw_map.get("duration")
            elif len(args) == 3:
                if "unit" in kw_map:
                    self.error(f"duplicate argument 'unit' for {ns}.apply (passed as both positional and keyword argument)", call)
                if "effect" in kw_map:
                    self.error(f"duplicate argument 'effect' for {ns}.apply (passed as both positional and keyword argument)", call)
                if "duration" in kw_map:
                    self.error(f"duplicate argument 'duration' for {ns}.apply (passed as both positional and keyword argument)", call)
                unit_node = args[0]
                effect_node = args[1]
                duration_node = args[2]

            if unit_node is None or effect_node is None:
                self.error(
                    f"invalid arguments for {ns}.apply: expected {ns}.apply(unit, effect, [duration=0])",
                    call,
                )
                return "0"

            unit = str(self.format_intrinsic_arg(unit_node, is_ident=True))
            effect = self._validate_content_or_var_arg(
                effect_node,
                func_name=f"{ns}.apply",
                enum_name="StatusEffects",
                registry=REG_STATUS_EFFECTS,
                allowed_content_types=(ContentType.STATUS_EFFECT,),
                context=f"{ns}.apply effect",
            )
            duration = str(self.format_intrinsic_arg(duration_node, is_ident=False)) if duration_node is not None else "0"

            self.instructions.append(
                IRRaw(opcode="status", args=["false", effect, unit, duration], loc=loc)
            )
            return "0"

        elif method_name == "clear":
            # status.clear(unit, effect) (2 args, supports keyword arguments)
            unit_node = None
            effect_node = None

            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if any(k not in ("unit", "effect") for k in kw_map):
                self.error(
                    f"invalid keyword arguments for {ns}.clear: expected {ns}.clear(unit, effect)",
                    call,
                )

            if len(args) == 0 and kw_map:
                unit_node = kw_map.get("unit")
                effect_node = kw_map.get("effect")
            elif len(args) == 1:
                if "unit" in kw_map:
                    self.error(f"duplicate argument 'unit' for {ns}.clear (passed as both positional and keyword argument)", call)
                unit_node = args[0]
                effect_node = kw_map.get("effect")
            elif len(args) == 2:
                if "unit" in kw_map:
                    self.error(f"duplicate argument 'unit' for {ns}.clear (passed as both positional and keyword argument)", call)
                if "effect" in kw_map:
                    self.error(f"duplicate argument 'effect' for {ns}.clear (passed as both positional and keyword argument)", call)
                unit_node = args[0]
                effect_node = args[1]

            if unit_node is None or effect_node is None:
                self.error(
                    f"invalid arguments for {ns}.clear: expected {ns}.clear(unit, effect)",
                    call,
                )
                return "0"

            unit = str(self.format_intrinsic_arg(unit_node, is_ident=True))
            effect = self._validate_content_or_var_arg(
                effect_node,
                func_name=f"{ns}.clear",
                enum_name="StatusEffects",
                registry=REG_STATUS_EFFECTS,
                allowed_content_types=(ContentType.STATUS_EFFECT,),
                context=f"{ns}.clear effect",
            )

            self.instructions.append(
                IRRaw(opcode="status", args=["true", effect, unit, "0"], loc=loc)
            )
            return "0"

        else:
            self.error(f"unknown status method: '{ns}.{method_name}'", call)

    def compile_fetch_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile fetch.<method>(...) call into Mindustry 'fetch' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "fetch"

        if call.keywords:
            self.error(f"keyword arguments are not supported in {ns}.{method_name}()", call)

        def _format_team(node: ast.AST) -> str:
            return self.format_team_operand(node)

        # 1. unit: fetch unit <dest> <team> <index> <type|0>
        if method_name == "unit":
            # Expression: res = fetch.unit(team, index, [type=0]) (2 or 3 args)
            # Statement: fetch.unit(team, index, [type=0], dest) (3 or 4 args)
            if len(args) in (2, 3) and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                extra = str(self._format_content_or_arg(args[2], allowed_types=(ContentType.UNIT,), context=f"{ns}.unit type")) if len(args) >= 3 else "0"
            elif len(args) in (3, 4) and is_statement and target_dest is None:
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                if len(args) == 3:
                    dest = str(self.format_intrinsic_arg(args[2], is_ident=True))
                    extra = "0"
                else:
                    extra = str(self._format_content_or_arg(args[2], allowed_types=(ContentType.UNIT,), context=f"{ns}.unit type"))
                    dest = str(self.format_intrinsic_arg(args[3], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.unit: expected {ns}.unit(team, index, [type=0])",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["unit", dest, team, index, extra], loc=loc))
            return dest

        # 2. unit_count / unitCount: fetch unitCount <dest> <team> 0 <type|0>
        elif method_name in ("unit_count", "unitCount"):
            # Expression: res = fetch.unit_count(team, [type=0]) (1 or 2 args)
            # Statement: fetch.unit_count(team, [type=0], dest) (2 or 3 args)
            if len(args) in (1, 2) and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                extra = str(self._format_content_or_arg(args[1], allowed_types=(ContentType.UNIT,), context=f"{ns}.{method_name} type")) if len(args) >= 2 else "0"
            elif len(args) in (2, 3) and is_statement and target_dest is None:
                team = _format_team(args[0])
                if len(args) == 2:
                    dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
                    extra = "0"
                else:
                    extra = str(self._format_content_or_arg(args[1], allowed_types=(ContentType.UNIT,), context=f"{ns}.{method_name} type"))
                    dest = str(self.format_intrinsic_arg(args[2], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(team, [type=0])",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["unitCount", dest, team, "0", extra], loc=loc))
            return dest

        # 3. player: fetch player <dest> <team> <index> 0
        elif method_name == "player":
            # Expression: res = fetch.player(team, index) (2 args)
            # Statement: fetch.player(team, index, dest) (3 args)
            if len(args) == 2 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
            elif len(args) == 3 and is_statement and target_dest is None:
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                dest = str(self.format_intrinsic_arg(args[2], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.player: expected {ns}.player(team, index)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["player", dest, team, index, "0"], loc=loc))
            return dest

        # 4. player_count / playerCount: fetch playerCount <dest> <team> 0 0
        elif method_name in ("player_count", "playerCount"):
            # Expression: res = fetch.player_count(team) (1 arg)
            # Statement: fetch.player_count(team, dest) (2 args)
            if len(args) == 1 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
            elif len(args) == 2 and is_statement and target_dest is None:
                team = _format_team(args[0])
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(team)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["playerCount", dest, team, "0", "0"], loc=loc))
            return dest

        # 5. core: fetch core <dest> <team> <index> 0
        elif method_name == "core":
            # Expression: res = fetch.core(team, index) (2 args)
            # Statement: fetch.core(team, index, dest) (3 args)
            if len(args) == 2 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
            elif len(args) == 3 and is_statement and target_dest is None:
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                dest = str(self.format_intrinsic_arg(args[2], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.core: expected {ns}.core(team, index)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["core", dest, team, index, "0"], loc=loc))
            return dest

        # 6. core_count / coreCount: fetch coreCount <dest> <team> 0 0
        elif method_name in ("core_count", "coreCount"):
            # Expression: res = fetch.core_count(team) (1 arg)
            # Statement: fetch.core_count(team, dest) (2 args)
            if len(args) == 1 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
            elif len(args) == 2 and is_statement and target_dest is None:
                team = _format_team(args[0])
                dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(team)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["coreCount", dest, team, "0", "0"], loc=loc))
            return dest

        # 7. build: fetch build <dest> <team> <index> <block>
        elif method_name == "build":
            # Expression: res = fetch.build(team, index, block) (3 args)
            # Statement: fetch.build(team, index, block, dest) (4 args)
            if len(args) == 3 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                block = str(self._format_content_or_arg(args[2], allowed_types=(ContentType.BLOCK,), context=f"{ns}.build block"))
            elif len(args) == 4 and is_statement and target_dest is None:
                team = _format_team(args[0])
                index = str(self.format_intrinsic_arg(args[1], is_ident=False))
                block = str(self._format_content_or_arg(args[2], allowed_types=(ContentType.BLOCK,), context=f"{ns}.build block"))
                dest = str(self.format_intrinsic_arg(args[3], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.build: expected {ns}.build(team, index, block)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["build", dest, team, index, block], loc=loc))
            return dest

        # 8. build_count / buildCount: fetch buildCount <dest> <team> 0 <block>
        elif method_name in ("build_count", "buildCount"):
            # Expression: res = fetch.build_count(team, block) (2 args)
            # Statement: fetch.build_count(team, block, dest) (3 args)
            if len(args) == 2 and (target_dest is not None or not is_statement):
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                team = _format_team(args[0])
                block = str(self._format_content_or_arg(args[1], allowed_types=(ContentType.BLOCK,), context=f"{ns}.{method_name} block"))
            elif len(args) == 3 and is_statement and target_dest is None:
                team = _format_team(args[0])
                block = str(self._format_content_or_arg(args[1], allowed_types=(ContentType.BLOCK,), context=f"{ns}.{method_name} block"))
                dest = str(self.format_intrinsic_arg(args[2], is_ident=True))
            else:
                self.error(
                    f"invalid arguments for {ns}.{method_name}: expected {ns}.{method_name}(team, block)",
                    call,
                )
            self.instructions.append(IRRaw(opcode="fetch", args=["buildCount", dest, team, "0", block], loc=loc))
            return dest

        else:
            self.error(f"unknown fetch method: '{ns}.{method_name}'", call)

    def compile_lookup_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile lookup.<method>(...) call into Mindustry 'lookup' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "lookup"

        if method_name not in ("item", "block", "unit", "liquid", "team"):
            self.error(f"unknown lookup method: '{ns}.{method_name}'", call)

        if call.keywords:
            self.error(f"keyword arguments are not supported in {ns}.{method_name}()", call)

        type_str = method_name

        if len(args) == 1 and (target_dest is not None or not is_statement):
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            idx = str(self.format_intrinsic_arg(args[0], is_ident=False))
        elif len(args) == 2 and is_statement and target_dest is None:
            idx = str(self.format_intrinsic_arg(args[0], is_ident=False))
            dest = str(self.format_intrinsic_arg(args[1], is_ident=True))
        else:
            self.error(
                f"invalid arguments for {ns}.{method_name}: expected dest = {ns}.{method_name}(index) or {ns}.{method_name}(index, dest)",
                call,
            )

        self.instructions.append(
            IRRaw(opcode="lookup", args=[type_str, dest, idx], loc=loc)
        )
        return dest

    def compile_query_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile query.<method>(...) call into Mindustry 'query' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "query"

        if method_name not in ("circle", "rect"):
            self.error(f"unknown query method: '{ns}.{method_name}'", call)

        if call.keywords:
            self.error(f"keyword arguments are not supported in {ns}.{method_name}()", call)

        def _format_type(node: ast.AST) -> str:
            type_arg = self.format_intrinsic_arg(node, is_ident=True)
            return self.validate_arg(type_arg, REG_QUERY_TYPES, self.loc(node))

        def _format_team(node: ast.AST) -> str:
            return self.format_team_operand(node)

        if method_name == "circle":
            # query.circle(type, team, x, y, radius) -> query circle <type> <team> <x> <y> <radius> 0
            if len(args) != 5:
                self.error(
                    f"invalid arguments for {ns}.circle: expected {ns}.circle(type, team, x, y, radius)",
                    call,
                )
            type_str = _format_type(args[0])
            team_str = _format_team(args[1])
            x = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y = str(self.format_intrinsic_arg(args[3], is_ident=False))
            radius = str(self.format_intrinsic_arg(args[4], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="query", args=["circle", type_str, team_str, x, y, radius, "0"], loc=loc)
            )
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_="0", loc=loc))
                return target_dest
            return "0"

        elif method_name == "rect":
            # query.rect(type, team, x, y, width, height) -> query rect <type> <team> <x> <y> <width> <height>
            if len(args) != 6:
                self.error(
                    f"invalid arguments for {ns}.rect: expected {ns}.rect(type, team, x, y, width, height)",
                    call,
                )
            type_str = _format_type(args[0])
            team_str = _format_team(args[1])
            x = str(self.format_intrinsic_arg(args[2], is_ident=False))
            y = str(self.format_intrinsic_arg(args[3], is_ident=False))
            w = str(self.format_intrinsic_arg(args[4], is_ident=False))
            h = str(self.format_intrinsic_arg(args[5], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="query", args=["rect", type_str, team_str, x, y, w, h], loc=loc)
            )
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_="0", loc=loc))
                return target_dest
            return "0"

    def compile_message_method(
        self,
        call: ast.Call,
        target_dest: Optional[str] = None,
        is_statement: bool = False,
    ) -> str:
        """Compile message.<method>(...) call into Mindustry 'message' instruction."""
        loc = self.loc(call)
        assert isinstance(call.func, ast.Attribute)
        method_name = call.func.attr
        args = call.args
        ns = call.func.value.id if isinstance(call.func.value, ast.Name) else "message"

        MESSAGE_METHODS = {"announce", "notify", "toast"}
        if method_name not in MESSAGE_METHODS:
            matches = difflib.get_close_matches(method_name, MESSAGE_METHODS, n=1)
            hint = f". Did you mean '{ns}.{matches[0]}'?" if matches else f" (valid methods: {', '.join(sorted(MESSAGE_METHODS))})"
            self.error(f"unknown message method: '{ns}.{method_name}'{hint}", call)

        type_ = method_name

        kwargs = {kw.arg: kw.value for kw in call.keywords} if call.keywords else {}
        for k in kwargs:
            if k not in ("duration", "out_success", "outSuccess"):
                self.error(f"unexpected keyword argument '{k}' for {ns}.{method_name}", call)

        if "out_success" in kwargs and "outSuccess" in kwargs:
            self.error(f"duplicate argument for {ns}.{method_name}: cannot pass both 'out_success' and 'outSuccess'", call)

        if len(args) > 2:
            self.error(f"too many positional arguments for {ns}.{method_name}: expected at most 2 (duration, out_success)", call)

        # duration
        if len(args) >= 1:
            if "duration" in kwargs:
                self.error(f"duplicate argument 'duration' for {ns}.{method_name} (passed as both positional and keyword argument)", call)
            duration = str(self.format_intrinsic_arg(args[0], is_ident=False))
        elif "duration" in kwargs:
            duration = str(self.format_intrinsic_arg(kwargs["duration"], is_ident=False))
        else:
            duration = "3"

        # out_success
        if len(args) >= 2:
            if "out_success" in kwargs:
                self.error(f"duplicate argument 'out_success' for {ns}.{method_name} (passed as both positional and keyword argument)", call)
            if "outSuccess" in kwargs:
                self.error(f"duplicate argument 'outSuccess' for {ns}.{method_name} (passed as both positional and keyword argument)", call)
            out_success = str(self.format_intrinsic_arg(args[1], is_ident=True))
            dest = out_success
        elif "out_success" in kwargs:
            out_success = str(self.format_intrinsic_arg(kwargs["out_success"], is_ident=True))
            dest = out_success
        elif "outSuccess" in kwargs:
            out_success = str(self.format_intrinsic_arg(kwargs["outSuccess"], is_ident=True))
            dest = out_success
        elif target_dest is not None or not is_statement:
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            out_success = dest
        else:
            dest = "0"
            out_success = "@wait"

        self.instructions.append(
            IRRaw(opcode="message", args=[type_, duration, out_success], loc=loc)
        )
        if target_dest is not None and dest != target_dest:
            self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
            return target_dest
        return dest if (target_dest is not None or not is_statement) else "0"


    def compile_fstring_print(self, node: ast.JoinedStr, loc: SourceLocation) -> str:
        """Compile a print(f"...") f-string call into MLog print and format opcodes."""
        formatted_values = [v for v in node.values if isinstance(v, ast.FormattedValue)]
        if len(formatted_values) > 10:
            self.error(
                "f-string supports at most 10 expressions (Mindustry format opcode supports placeholders {0} through {9})",
                node,
            )

        # 1. Left-to-right evaluation order of formatted expressions
        def _may_have_side_effects(expr_node: ast.AST) -> bool:
            for child in ast.walk(expr_node):
                if isinstance(child, ast.Call):
                    return True
            return False

        evaluated_args = []
        for idx, fv in enumerate(formatted_values):
            val = self.compile_expr(fv.value)
            val_loc = self.loc(fv.value)
            has_later_side_effects = any(
                _may_have_side_effects(later_fv.value)
                for later_fv in formatted_values[idx + 1:]
            )
            if has_later_side_effects and not isinstance(fv.value, ast.Constant):
                dest = self.new_temp(val_loc)
                self.instructions.append(IRSet(to=dest, from_=val, loc=val_loc))
                val = dest
            evaluated_args.append((val, val_loc))

        # 2. Build template string
        template_parts = []
        placeholder_idx = 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                template_parts.append(str(part.value))
            elif isinstance(part, ast.FormattedValue):
                template_parts.append(f"{{{placeholder_idx}}}")
                placeholder_idx += 1
            else:
                self.error(f"unsupported f-string component: {type(part).__name__}", part)

        template_str = "".join(template_parts)
        template_mlog = self.format_constant(template_str, loc)

        # 3. Emit print "template"
        self.instructions.append(IRRaw(opcode="print", args=[template_mlog], loc=loc))

        # 4. Emit format for each evaluated argument in order
        for val, val_loc in evaluated_args:
            self.instructions.append(IRRaw(opcode="format", args=[val], loc=val_loc))

        return "0"

    def compile_unpacking_assignment(self, node: ast.Assign, target: Union[ast.Tuple, ast.List]) -> None:
        loc = self.loc(node)
        call = node.value
        assert isinstance(call, ast.Call)

        target_names = [self.format_name(elt.id, elt) for elt in target.elts]

        if isinstance(call.func, ast.Name) and call.func.id in ("unpackcolor", "ulocate"):
            fn_id = call.func.id
            if self._current_param_names and fn_id in self._current_param_names:
                self.error(
                    f"cannot call parameter '{fn_id}' as a function inside '{self._current_function}'",
                    call,
                )
            if self.allow_functions and fn_id in self.functions:
                self.error(
                    f"tuple unpacking is not supported for user-defined function '{fn_id}()'",
                    call,
                )

        if isinstance(call.func, ast.Name) and call.func.id == "unpackcolor":
            args = call.args
            if call.keywords:
                self.error("unpackcolor does not support keyword arguments", call)
            if len(args) != 1:
                self.error(
                    f"invalid arguments for unpackcolor unpacking: expected unpackcolor(value), got {len(args)} arguments",
                    call,
                )
            if len(target_names) != 4:
                self.error(
                    f"unpackcolor unpacking expects exactly 4 target variables (out_r, out_g, out_b, out_a), got {len(target_names)}",
                    target,
                )
            value = str(self.format_intrinsic_arg(args[0], is_ident=False))
            self.instructions.append(
                IRRaw(opcode="unpackcolor", args=list(target_names) + [value], loc=loc)
            )
            return

        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == "ucontrol":
            method_name = call.func.attr
            if method_name in ("get_block", "getBlock"):
                if call.keywords:
                    self.error(f"ucontrol.{method_name} unpacking does not support keyword arguments", call)
                if len(call.args) != 2:
                    self.error(f"invalid arguments for ucontrol.{method_name} unpacking: expected ucontrol.{method_name}(x, y)", call)
                if len(target_names) != 3:
                    self.error(f"ucontrol.{method_name} unpacking expects exactly 3 target variables (out_type, out_building, out_floor), got {len(target_names)}", target)
                x = str(self.format_intrinsic_arg(call.args[0], is_ident=False))
                y = str(self.format_intrinsic_arg(call.args[1], is_ident=False))
                out_type, out_building, out_floor = target_names
                self.instructions.append(
                    IRRaw(opcode="ucontrol", args=["getBlock", x, y, out_type, out_building, out_floor], loc=loc)
                )
                return
            else:
                self.error(f"tuple unpacking is not supported for 'ucontrol.{method_name}'", call)

        elif isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == "ulocate":
            method_name = call.func.attr
            args = call.args

            if method_name == "building":
                kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
                if any(k not in ("group", "enemy") for k in kw_map):
                    self.error("invalid keyword arguments for ulocate.building unpacking: expected group, enemy", call)

                group_node = None
                enemy_node = None
                if len(args) == 0:
                    group_node = kw_map.get("group")
                    enemy_node = kw_map.get("enemy")
                elif len(args) == 1:
                    if "group" in kw_map:
                        self.error("duplicate argument 'group' for ulocate.building (passed as both positional and keyword argument)", call)
                    group_node = args[0]
                    enemy_node = kw_map.get("enemy")
                elif len(args) == 2:
                    if "group" in kw_map:
                        self.error("duplicate argument 'group' for ulocate.building (passed as both positional and keyword argument)", call)
                    if "enemy" in kw_map:
                        self.error("duplicate argument 'enemy' for ulocate.building (passed as both positional and keyword argument)", call)
                    group_node = args[0]
                    enemy_node = args[1]
                else:
                    self.error("too many arguments for ulocate.building unpacking: expected ulocate.building(group, enemy)", call)

                if group_node is None or enemy_node is None:
                    self.error("invalid arguments for ulocate.building unpacking: expected ulocate.building(group, enemy)", call)

                if len(target_names) not in (3, 4):
                    self.error(f"ulocate.building unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {len(target_names)}", target)
                group = str(self.format_intrinsic_arg(group_node, is_ident=True))
                enemy = str(self.format_intrinsic_arg(enemy_node, is_ident=False))
                out_x = target_names[0]
                out_y = target_names[1]
                out_found = target_names[2]
                out_build = target_names[3] if len(target_names) == 4 else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["building", group, enemy, "@copper", out_x, out_y, out_found, out_build], loc=loc)
                )
                return

            elif method_name == "ore":
                kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
                if any(k not in ("ore",) for k in kw_map):
                    self.error("invalid keyword arguments for ulocate.ore unpacking: expected ore", call)

                ore_node = None
                if len(args) == 0:
                    ore_node = kw_map.get("ore")
                elif len(args) == 1:
                    if "ore" in kw_map:
                        self.error("duplicate argument 'ore' for ulocate.ore (passed as both positional and keyword argument)", call)
                    ore_node = args[0]
                else:
                    self.error("too many arguments for ulocate.ore unpacking: expected ulocate.ore(ore)", call)

                if ore_node is None:
                    self.error("invalid arguments for ulocate.ore unpacking: expected ulocate.ore(ore)", call)

                if len(target_names) not in (3, 4):
                    self.error(f"ulocate.ore unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {len(target_names)}", target)
                ore = str(
                    self._format_content_or_arg(
                        ore_node,
                        allowed_types=(ContentType.ITEM,),
                        context="ulocate.ore",
                    )
                )
                out_x = target_names[0]
                out_y = target_names[1]
                out_found = target_names[2]
                out_build = target_names[3] if len(target_names) == 4 else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["ore", "core", "true", ore, out_x, out_y, out_found, out_build], loc=loc)
                )
                return

            elif method_name == "spawn":
                enemy = "true"
                if len(args) != 0 or any(kw.arg != "enemy" for kw in call.keywords):
                    self.error("invalid arguments for ulocate.spawn unpacking: expected ulocate.spawn()", call)
                for kw in call.keywords:
                    if kw.arg == "enemy":
                        enemy = str(self.format_intrinsic_arg(kw.value, is_ident=False))
                if len(target_names) not in (3, 4):
                    self.error(f"ulocate.spawn unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {len(target_names)}", target)
                out_x = target_names[0]
                out_y = target_names[1]
                out_found = target_names[2]
                out_build = target_names[3] if len(target_names) == 4 else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["spawn", "core", enemy, "@copper", out_x, out_y, out_found, out_build], loc=loc)
                )
                return

            elif method_name == "damaged":
                if len(args) != 0 or call.keywords:
                    self.error("invalid arguments for ulocate.damaged unpacking: expected ulocate.damaged()", call)
                if len(target_names) not in (3, 4):
                    self.error(f"ulocate.damaged unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {len(target_names)}", target)
                out_x = target_names[0]
                out_y = target_names[1]
                out_found = target_names[2]
                out_build = target_names[3] if len(target_names) == 4 else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["damaged", "core", "true", "@copper", out_x, out_y, out_found, out_build], loc=loc)
                )
                return
            else:
                self.error(f"unknown ulocate method: 'ulocate.{method_name}'", call)

        elif isinstance(call.func, ast.Name) and call.func.id == "ulocate":
            if not call.args:
                self.error("ulocate requires at least locate type argument", call)
            loc_type = str(self.format_intrinsic_arg(call.args[0], is_ident=True))
            if loc_type == "building":
                if len(call.args) != 3:
                    self.error("invalid arguments for ulocate('building', group, enemy)", call)
                if len(target_names) != 4:
                    self.error(f"ulocate('building', ...) unpacking expects exactly 4 target variables, got {len(target_names)}", target)
                group = str(self.format_intrinsic_arg(call.args[1], is_ident=True))
                enemy = str(self.format_intrinsic_arg(call.args[2], is_ident=False))
                out_x, out_y, out_found, out_build = target_names
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["building", group, enemy, "@copper", out_x, out_y, out_found, out_build], loc=loc)
                )
                return
            elif loc_type == "ore":
                if len(call.args) != 2:
                    self.error("invalid arguments for ulocate('ore', ore)", call)
                if len(target_names) != 3:
                    self.error(f"ulocate('ore', ...) unpacking expects exactly 3 target variables, got {len(target_names)}", target)
                ore = str(self.format_intrinsic_arg(call.args[1], is_ident=True))
                out_x, out_y, out_found = target_names
                self.instructions.append(
                    IRRaw(opcode="ulocate", args=["ore", "core", "true", ore, out_x, out_y, out_found, "building"], loc=loc)
                )
                return
            else:
                self.error(f"unsupported ulocate type for unpacking: '{loc_type}'", call)
        else:
            self.error("tuple unpacking is only supported for 'ulocate', 'unpackcolor', and 'ucontrol.get_block' operations", call)

    def compile_assignment(self, node: ast.Assign):
        """Compile an assignment statement: target = value"""
        target = node.targets[0]
        tt = type(target)

        # Case 0: Tuple / List unpacking: core_x, core_y, found_core, core_build = ulocate.building(...)
        if tt is ast.Tuple or tt is ast.List:
            self.compile_unpacking_assignment(node, target)
            return

        # Case 1: Array element assignment: a[i] = value
        if tt is ast.Subscript:
            loc = self.loc(node)
            if not isinstance(target.value, ast.Name):
                self.error("subscript assignment is only supported on simple array names", target.value)
            arr_name = target.value.id

            local_arr = self.allocator.get_local_array(arr_name)
            if local_arr is not None:
                # Check index literal type
                if _is_literal_float(target.slice):
                    self.error("array index must be an integer, got float literal", target.slice)
                if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str):
                    self.error("array index must be an integer, got string literal", target.slice)
                if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, bool):
                    self.error("array index must be an integer, got boolean literal", target.slice)

                literal_idx = _get_literal_int(target.slice)
                if literal_idx is None:
                    self.error(
                        "LocalArray only supports compile-time static indexing; dynamic index is not supported (use BlockArray for dynamic indexing)",
                        target.slice,
                    )

                if literal_idx < 0 or literal_idx >= local_arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {local_arr.size}) for LocalArray '{arr_name}'",
                        target.slice,
                    )

                # Type checking on assigned value based on array dtype
                if local_arr.dtype == "int":
                    if _is_literal_float(node.value):
                        self.error("LocalArray only stores integers; float literal is not supported", node.value)
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        self.error("LocalArray only stores integers; string literal is not supported", node.value)
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                        self.error("LocalArray only stores integers; boolean literal is not supported", node.value)
                elif local_arr.dtype == "float":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        self.error("LocalArray of type 'float' only stores numbers; string literal is not supported", node.value)
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                        self.error("LocalArray of type 'float' only stores numbers; boolean literal is not supported", node.value)
                elif local_arr.dtype == "bool":
                    if _get_literal_int(node.value) is not None:
                        self.error("LocalArray of type 'bool' only stores booleans; integer literal is not supported", node.value)
                    if _is_literal_float(node.value):
                        self.error("LocalArray of type 'bool' only stores booleans; float literal is not supported", node.value)
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        self.error("LocalArray of type 'bool' only stores booleans; string literal is not supported", node.value)

                reg_name = f"{arr_name}_{literal_idx}"
                self.compile_expr(node.value, target_dest=reg_name)
                return

            arr = self.allocator.get_array(arr_name)
            if arr is None:
                self.error(f"'{arr_name}' is not an Array", target.value)

            arr_type_name = "BlockArray" if arr.is_block_array else "Array"
            # Type checking on assigned value based on array dtype
            if arr.dtype == "int":
                if _is_literal_float(node.value):
                    self.error(f"{arr_type_name} only stores integers; float literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} only stores integers; string literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    self.error(f"{arr_type_name} only stores integers; boolean literal is not supported", node.value)
            elif arr.dtype == "float":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} of type 'float' only stores numbers; string literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    self.error(f"{arr_type_name} of type 'float' only stores numbers; boolean literal is not supported", node.value)
            elif arr.dtype == "bool":
                if _get_literal_int(node.value) is not None:
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; integer literal is not supported", node.value)
                if _is_literal_float(node.value):
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; float literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; string literal is not supported", node.value)
            elif arr.dtype == "str":
                if _is_literal_float(node.value) or _get_literal_int(node.value) is not None:
                    self.error(f"{arr_type_name} of type 'str' only stores strings; numeric literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    self.error(f"{arr_type_name} of type 'str' only stores strings; boolean literal is not supported", node.value)

            target_tmp = self.new_temp(loc) if isinstance(node.value, ast.Call) else None
            val = self.compile_expr(node.value, target_dest=target_tmp)

            if arr.dtype == "bool" and not (
                (isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool))
                or isinstance(node.value, ast.Compare)
                or (isinstance(node.value, ast.UnaryOp) and isinstance(node.value.op, ast.Not))
            ):
                # Normalize dynamic expressions to boolean (0 or 1) unless syntactically known to be boolean
                bool_norm = self.new_temp(loc)
                self.instructions.append(
                    IROp(op="notEqual", dest=bool_norm, a=val, b="0", loc=loc)
                )
                val = bool_norm

            # Check index type
            if _is_literal_float(target.slice):
                self.error("array index must be an integer, got float literal", target.slice)
            if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str):
                self.error("array index must be an integer, got string literal", target.slice)
            if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, bool):
                self.error("array index must be an integer, got boolean literal", target.slice)

            literal_idx = _get_literal_int(target.slice)
            if literal_idx is not None:
                if literal_idx < 0 or literal_idx >= arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {arr.size}) for {arr_type_name} '{arr_name}'",
                        target.slice,
                    )
                abs_addr = str(arr.base_offset + literal_idx)
                self.instructions.append(
                    IRRaw(opcode="write", args=[val, arr.block, abs_addr], loc=loc)
                )
            else:
                idx_expr = self.compile_expr(target.slice)
                if arr.base_offset == 0:
                    addr = idx_expr
                else:
                    addr = self.new_temp(loc)
                    self.instructions.append(
                        IROp(op="add", dest=addr, a=idx_expr, b=str(arr.base_offset), loc=loc)
                    )
                self.instructions.append(
                    IRRaw(opcode="write", args=[val, arr.block, addr], loc=loc)
                )
            return

        # Case 2: Target is Vars attribute: Vars.counter = value
        if tt is ast.Attribute and type(target.value) is ast.Name and target.value.id == "Vars":
            token = BUILTIN_VARIABLES_DATA.get(target.attr)
            if token is None:
                self.error(f"unknown Mindustry built-in variable: 'Vars.{target.attr}'", target)
            if token.readonly:
                self.error(f"cannot assign to read-only built-in variable 'Vars.{target.attr}' ('{token.token}')", target)
            self.compile_expr(node.value, target_dest=token.token)
            return

        if tt is ast.Attribute and type(target.value) is ast.Name and self.constant_registry.has_namespace(target.value.id):
            self.error(f"cannot assign to enum member '{target.value.id}.{target.attr}'", target)

        # Case 3: Target is a simple Name
        assert tt is ast.Name
        target_name = target.id
        val_node = node.value
        vt = type(val_node)

        # Check if value is an Array / LocalArray / BlockArray declaration
        if vt is ast.Call:
            ctor_kind = self._array_constructor_kind(val_node.func)
            if ctor_kind is not None:
                loc = self.loc(node)
                if ctor_kind == "beta":
                    if self._current_function is not None:
                        self.error("Array declaration is not allowed inside functions; declare arrays at the module level", node)
                    if self._loop_stack:
                        self.error("Array declaration is not allowed inside loops; declare arrays at the module level", node)

                    backend, params = _parse_beta_array_call(self, val_node, loc)
                    if backend == "local":
                        size_val, dtype_val, default_node = params
                        if target_name not in self._pre_allocated_arrays:
                            self.allocator.allocate_local(name=target_name, size=size_val, dtype=dtype_val, default=default_node, loc=loc)
                        else:
                            sym = self.allocator.get_local_array(target_name)
                            default_node = sym.default if sym else None
                            size_val = sym.size if sym else 0

                        if default_node is not None:
                            for i in range(size_val):
                                reg = f"{target_name}_{i}"
                                self.compile_expr(default_node, target_dest=reg)
                    else:
                        if target_name not in self._pre_allocated_arrays:
                            block_name, size_val, dtype_val = params
                            self.allocator.allocate_block(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                    return

                if ctor_kind == "local":
                    if self._current_function is not None:
                        self.error("LocalArray declaration is not allowed inside functions; declare arrays at the module level", node)
                    if self._loop_stack:
                        self.error("LocalArray declaration is not allowed inside loops; declare arrays at the module level", node)

                    if target_name not in self._pre_allocated_arrays:
                        size_val, dtype_val, default_node = _parse_local_array_call(self, val_node, loc)
                        self.allocator.allocate_local(name=target_name, size=size_val, dtype=dtype_val, default=default_node, loc=loc)
                    else:
                        sym = self.allocator.get_local_array(target_name)
                        default_node = sym.default if sym else None
                        size_val = sym.size if sym else 0

                    # If default value was specified, initialize each element
                    if default_node is not None:
                        for i in range(size_val):
                            reg = f"{target_name}_{i}"
                            self.compile_expr(default_node, target_dest=reg)
                    return

                if ctor_kind == "block":
                    if self._current_function is not None:
                        self.error("BlockArray declaration is not allowed inside functions; declare arrays at the module level", node)
                    if self._loop_stack:
                        self.error("BlockArray declaration is not allowed inside loops; declare arrays at the module level", node)
                    if target_name in self._pre_allocated_arrays:
                        return
                    block_name, size_val, dtype_val = _parse_block_array_call(self, val_node, loc)
                    self.allocator.allocate_block(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                    return

                # ctor_kind == "legacy"
                if self._current_function is not None:
                    self.error("Array declaration is not allowed inside functions; declare arrays at the module level", node)
                if self._loop_stack:
                    self.error("Array declaration is not allowed inside loops; declare arrays at the module level", node)
                if target_name in self._pre_allocated_arrays:
                    return
                block_name, size_val, dtype_val = _parse_array_call(self, val_node, loc)
                self.allocator.allocate(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                return

        # Cannot reassign an existing Array or LocalArray variable
        if target_name in self.allocator.arrays or target_name in self.allocator.local_arrays:
            self.error(f"cannot reassign Array variable '{target_name}'", target)

        # Cannot assign an Array, BlockArray, or LocalArray directly to another variable
        if vt is ast.Name:
            if val_node.id in self.allocator.arrays:
                arr_sym = self.allocator.arrays[val_node.id]
                arr_type = "BlockArray" if arr_sym.is_block_array else "Array"
                self.error(
                    f"cannot assign {arr_type} '{val_node.id}' directly to a variable; use element indexing '{val_node.id}[i]'",
                    val_node,
                )
            if val_node.id in self.allocator.local_arrays:
                self.error(
                    f"cannot assign LocalArray '{val_node.id}' directly to a variable; use element indexing '{val_node.id}[i]'",
                    val_node,
                )

        formatted_target = self.format_name(target_name, target)
        if vt is ast.Call:
            fn_node = val_node.func
            if type(fn_node) is ast.Name:
                fn_id = fn_node.id
                if self._current_param_names and fn_id in self._current_param_names:
                    self.error(
                        f"cannot call parameter '{fn_id}' as a function inside '{self._current_function}'",
                        val_node,
                    )
                if self.allow_functions and fn_id in self.functions:
                    self.compile_call(val_node, target_dest=formatted_target, _check_array_ctor=False)
                    return
                if fn_id == "raw":
                    self.compile_raw_value(val_node, target_dest=formatted_target)
                    return
                if fn_id != "len":
                    self.compile_call(val_node, target_dest=formatted_target, _check_array_ctor=False)
                    return
            elif type(fn_node) is ast.Attribute:
                self.compile_call(val_node, target_dest=formatted_target, _check_array_ctor=False)
                return
        self.compile_expr(val_node, target_dest=formatted_target)

    def compile_aug_assign(self, node: ast.AugAssign):
        """Compile an augmented assignment statement: target op= value"""
        loc = self.loc(node)
        target = node.target
        op_cls = type(node.op)

        if op_cls not in AUG_ASSIGN_OPS:
            op_sym = "@=" if op_cls is ast.MatMult else f"{op_cls.__name__}="
            self.error(f"unsupported augmented assignment operator: '{op_sym}'", node)
        mlog_op, op_sym = AUG_ASSIGN_OPS[op_cls]

        # Case 1: Array element augmented assignment: arr[i] op= value
        if isinstance(target, ast.Subscript):
            if not isinstance(target.value, ast.Name):
                self.error("subscript augmented assignment is only supported on simple array names", target.value)
            arr_name = target.value.id

            local_arr = self.allocator.get_local_array(arr_name)
            if local_arr is not None:
                if _is_literal_float(target.slice):
                    self.error("array index must be an integer, got float literal", target.slice)
                if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str):
                    self.error("array index must be an integer, got string literal", target.slice)
                if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, bool):
                    self.error("array index must be an integer, got boolean literal", target.slice)

                literal_idx = _get_literal_int(target.slice)
                if literal_idx is None:
                    self.error(
                        "LocalArray only supports compile-time static indexing; dynamic index is not supported (use BlockArray for dynamic indexing)",
                        target.slice,
                    )

                if literal_idx < 0 or literal_idx >= local_arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {local_arr.size}) for LocalArray '{arr_name}'",
                        target.slice,
                    )

                reg_name = f"{arr_name}_{literal_idx}"
                rhs_val = self.compile_expr(node.value)
                self.instructions.append(
                    IROp(op=mlog_op, dest=reg_name, a=reg_name, b=rhs_val, loc=loc)
                )
                return

            arr = self.allocator.get_array(arr_name)
            if arr is None:
                self.error(f"'{arr_name}' is not an Array", target.value)

            # Check index type
            if _is_literal_float(target.slice):
                self.error("array index must be an integer, got float literal", target.slice)
            if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str):
                self.error("array index must be an integer, got string literal", target.slice)
            if isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, bool):
                self.error("array index must be an integer, got boolean literal", target.slice)

            arr_type_name = "BlockArray" if arr.is_block_array else "Array"
            literal_idx = _get_literal_int(target.slice)
            if literal_idx is not None and (literal_idx < 0 or literal_idx >= arr.size):
                self.error(
                    f"array index out of bounds: index {literal_idx} is outside valid range [0, {arr.size}) for {arr_type_name} '{arr_name}'",
                    target.slice,
                )

            # Type checking and semantic validation based on array dtype and operator
            if arr.dtype == "int":
                if _is_literal_float(node.value):
                    self.error(f"{arr_type_name} only stores integers; float literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} only stores integers; string literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    self.error(f"{arr_type_name} only stores integers; boolean literal is not supported", node.value)
                if op_cls in (ast.LShift, ast.RShift):
                    shift_val = _get_literal_int(node.value)
                    if shift_val is not None:
                        if shift_val < 0:
                            self.error("negative shift count is not supported", node.value)
                        elif shift_val >= 64:
                            self.error(
                                f"shift count {shift_val} >= 64 exceeds 64-bit integer width",
                                node.value,
                            )
            elif arr.dtype == "float":
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} of type 'float' only stores numbers; string literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    self.error(f"{arr_type_name} of type 'float' only stores numbers; boolean literal is not supported", node.value)
                if op_cls in BITWISE_BIN_OPS:
                    self.error(f"unsupported operand type for bitwise operator {op_cls.__name__}: float Array", node)
                if _is_literal_float(node.value) and op_cls in BITWISE_BIN_OPS:
                    self.error(f"unsupported operand type for bitwise operator {op_cls.__name__}: float literal", node.value)
            elif arr.dtype == "bool":
                if op_cls not in (ast.BitAnd, ast.BitOr, ast.BitXor):
                    self.error(
                        f"unsupported augmented assignment operator '{op_sym}' for {arr_type_name} of type 'bool'; only '&=', '|=', '^=' are supported",
                        node,
                    )
                if _get_literal_int(node.value) is not None:
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; integer literal is not supported", node.value)
                if _is_literal_float(node.value):
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; float literal is not supported", node.value)
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    self.error(f"{arr_type_name} of type 'bool' only stores booleans; string literal is not supported", node.value)
            elif arr.dtype == "str":
                if op_cls is not ast.Add:
                    self.error(f"{arr_type_name} of type 'str' only supports '+=' string concatenation", node)
                if _is_literal_float(node.value) or _get_literal_int(node.value) is not None or (isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool)):
                    self.error(f"{arr_type_name} of type 'str' can only concatenate string literals", node.value)

            # Compute address / offset EXACTLY ONCE
            if literal_idx is not None:
                addr = str(arr.base_offset + literal_idx)
            else:
                idx_expr = self.compile_expr(target.slice)
                if arr.base_offset == 0:
                    addr = idx_expr
                else:
                    addr = self.new_temp(loc)
                    self.instructions.append(
                        IROp(op="add", dest=addr, a=idx_expr, b=str(arr.base_offset), loc=loc)
                    )

            # Read current value from array at addr
            cur_val = self.new_temp(loc)
            self.instructions.append(
                IRRaw(opcode="read", args=[cur_val, arr.block, addr], loc=loc)
            )

            # Evaluate RHS value
            target_tmp = self.new_temp(loc) if isinstance(node.value, ast.Call) else None
            val = self.compile_expr(node.value, target_dest=target_tmp)

            if arr.dtype == "bool" and not (
                (isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool))
                or isinstance(node.value, ast.Compare)
                or (isinstance(node.value, ast.UnaryOp) and isinstance(node.value.op, ast.Not))
            ):
                bool_norm = self.new_temp(loc)
                self.instructions.append(
                    IROp(op="notEqual", dest=bool_norm, a=val, b="0", loc=loc)
                )
                val = bool_norm

            # Compute new value
            res = self.new_temp(loc)
            self.instructions.append(
                IROp(op=mlog_op, dest=res, a=cur_val, b=val, loc=loc)
            )

            # Write updated value back to array at addr
            self.instructions.append(
                IRRaw(opcode="write", args=[res, arr.block, addr], loc=loc)
            )
            return

        # Case 2: Target is Vars attribute: Vars.counter op= value
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "Vars":
            token = BUILTIN_VARIABLES_DATA.get(target.attr)
            if token is None:
                self.error(f"unknown Mindustry built-in variable: 'Vars.{target.attr}'", target)
            if token.readonly:
                self.error(f"cannot assign to read-only built-in variable 'Vars.{target.attr}' ('{token.token}')", target)
            val = self.compile_expr(node.value)
            self.instructions.append(
                IROp(op=mlog_op, dest=token.token, a=token.token, b=val, loc=loc)
            )
            return

        # Case 3: Simple variable target: x op= value
        if not isinstance(target, ast.Name):
            self.error("augmented assignment target must be a simple variable name or array index (unpacking not supported)", target)

        target_name = target.id
        if target_name in self.allocator.arrays:
            self.error(f"cannot perform augmented assignment on Array variable '{target_name}'", target)

        # Bitwise operator checks on literal operands
        if op_cls in BITWISE_BIN_OPS:
            if _is_literal_float(node.value):
                self.error(
                    f"unsupported operand type for bitwise operator {op_cls.__name__}: float literal",
                    node.value,
                )
            if op_cls in (ast.LShift, ast.RShift):
                shift_val = _get_literal_int(node.value)
                if shift_val is not None:
                    if shift_val < 0:
                        self.error("negative shift count is not supported", node.value)
                    elif shift_val >= 64:
                        self.error(
                            f"shift count {shift_val} >= 64 exceeds 64-bit integer width",
                            node.value,
                        )

        formatted_target = self.format_name(target_name, target)
        val = self.compile_expr(node.value)
        self.instructions.append(
            IROp(op=mlog_op, dest=formatted_target, a=formatted_target, b=val, loc=loc)
        )

    def _expr_may_mutate(self, expr: ast.expr) -> bool:
        """Return True if evaluating expr may mutate variables or built-in state."""
        stack: list[ast.AST] = [expr]
        while stack:
            node = stack.pop()
            if type(node) is ast.Call:
                return True
            stack.extend(ast.iter_child_nodes(node))
        return False

    def _compile_compare_operand(self, node: ast.expr) -> str:
        """Compile one comparison operand, using the direct variable/int fast path when safe."""
        no_arrays = not self.allocator.arrays and not self.allocator.local_arrays
        if isinstance(node, ast.Name) and no_arrays and not node.id.startswith("__tmp"):
            return node.id
        if isinstance(node, ast.Constant) and type(node.value) is int and MIN_INT64 <= node.value <= MAX_INT64:
            return str(node.value)
        return self.compile_expr(node)

    def _emit_compare_jump(
        self,
        cmp_cls: type[ast.cmpop],
        left_val: str,
        right_val: str,
        true_label: Optional[str],
        false_label: Optional[str],
        loc: SourceLocation,
        *,
        error_node: ast.AST,
    ) -> None:
        """Emit branch(es) for one comparison link while preserving strict Is/IsNot semantics."""
        fwd_cond = CMP_OP_MAP.get(cmp_cls)
        if fwd_cond is None:
            self.error(
                f"unsupported comparison operator: {cmp_cls.__name__}", error_node
            )
            return
        inv_cond = CMP_OP_INVERSE_MAP[cmp_cls]

        if cmp_cls is ast.IsNot:
            # 'left is not right' is TRUE when left !== right, and FALSE when left === right.
            if false_label is not None and true_label is None:
                # Jump to false_label when condition is FALSE (i.e. left === right).
                self.instructions.append(
                    IRJump(
                        target=false_label,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
            elif true_label is not None and false_label is None:
                # Jump to true_label when condition is TRUE (i.e. left !== right).
                # Mindustry lacks strictNotEqual condition. Invert via skip jump.
                skip_lbl = self.new_label("is_not_skip")
                self.instructions.append(
                    IRJump(
                        target=skip_lbl,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
                self.instructions.append(
                    IRJump(
                        target=true_label,
                        cond="always",
                        a="0",
                        b="0",
                        loc=loc,
                    )
                )
                self.instructions.append(IRLabel(name=skip_lbl, loc=loc))
            elif true_label is not None and false_label is not None:
                self.instructions.append(
                    IRJump(
                        target=false_label,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
                self.instructions.append(
                    IRJump(
                        target=true_label,
                        cond="always",
                        a="0",
                        b="0",
                        loc=loc,
                    )
                )
            return

        if cmp_cls is ast.Is:
            # 'left is right' is TRUE when left === right, and FALSE when left !== right.
            if true_label is not None and false_label is None:
                # Jump to true_label when condition is TRUE (i.e. left === right).
                self.instructions.append(
                    IRJump(
                        target=true_label,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
            elif false_label is not None and true_label is None:
                # Jump to false_label when condition is FALSE (i.e. left !== right).
                # Mindustry lacks strictNotEqual condition. Invert via skip jump:
                # If left === right, skip the jump to false_label!
                skip_lbl = self.new_label("is_skip")
                self.instructions.append(
                    IRJump(
                        target=skip_lbl,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
                self.instructions.append(
                    IRJump(
                        target=false_label,
                        cond="always",
                        a="0",
                        b="0",
                        loc=loc,
                    )
                )
                self.instructions.append(IRLabel(name=skip_lbl, loc=loc))
            elif true_label is not None and false_label is not None:
                self.instructions.append(
                    IRJump(
                        target=true_label,
                        cond="strictEqual",
                        a=left_val,
                        b=right_val,
                        loc=loc,
                    )
                )
                self.instructions.append(
                    IRJump(
                        target=false_label,
                        cond="always",
                        a="0",
                        b="0",
                        loc=loc,
                    )
                )
            return

        if false_label is not None and true_label is None:
            # Jump to false_label if condition is FALSE (using inverse operator)
            self.instructions.append(
                IRJump(
                    target=false_label,
                    cond=inv_cond,
                    a=left_val,
                    b=right_val,
                    loc=loc,
                )
            )
        elif true_label is not None and false_label is None:
            # Jump to true_label if condition is TRUE (using forward operator)
            self.instructions.append(
                IRJump(
                    target=true_label,
                    cond=fwd_cond,
                    a=left_val,
                    b=right_val,
                    loc=loc,
                )
            )
        elif true_label is not None and false_label is not None:
            self.instructions.append(
                IRJump(
                    target=true_label,
                    cond=fwd_cond,
                    a=left_val,
                    b=right_val,
                    loc=loc,
                )
            )
            self.instructions.append(
                IRJump(
                    target=false_label,
                    cond="always",
                    a="0",
                    b="0",
                    loc=loc,
                )
            )

    def _compile_chained_compare_condition(
        self,
        node: ast.Compare,
        true_label: Optional[str] = None,
        false_label: Optional[str] = None,
    ) -> None:
        """Lower a chained comparison (e0 op0 e1 op1 ... en) with exact Python semantics.

        Evaluates operands strictly left-to-right, evaluates each operand at most once
        (short-circuiting on the first false link), and snapshots mutable operands into
        a fresh temporary before evaluating any later operand that may mutate state.
        """
        ops = node.ops
        comparators = node.comparators
        if len(ops) != len(comparators) or not ops:
            self.error("malformed comparison expression", node)
        for op in ops:
            op_cls = type(op)
            if CMP_OP_MAP.get(op_cls) is None:
                self.error(f"unsupported comparison operator: {op_cls.__name__}", node)

        loc = self.loc(node)
        need_false_label = false_label is None
        f_lbl = (
            false_label if not need_false_label else self.new_label("cmp_chain_false")
        )
        last_idx = len(ops) - 1

        left_node: ast.expr = node.left
        left_val = self._compile_compare_operand(left_node)

        for i, (op, right_node) in enumerate(zip(ops, comparators)):
            if (
                not left_val.startswith("__tmp")
                and type(left_node) is not ast.Constant
                and (left_val.startswith("@") or self._expr_may_mutate(right_node))
            ):
                snap = self.new_temp(loc)
                self.instructions.append(IRSet(to=snap, from_=left_val, loc=loc))
                left_val = snap

            right_val = self._compile_compare_operand(right_node)
            if (
                i < last_idx
                and type(right_node) is not ast.Constant
                and right_val.startswith("@")
            ):
                snap = self.new_temp(loc)
                self.instructions.append(IRSet(to=snap, from_=right_val, loc=loc))
                right_val = snap
            cmp_cls = type(op)

            if i < last_idx:
                self._emit_compare_jump(
                    cmp_cls,
                    left_val,
                    right_val,
                    true_label=None,
                    false_label=f_lbl,
                    loc=loc,
                    error_node=node,
                )
            else:
                last_false = f_lbl if not need_false_label else None
                self._emit_compare_jump(
                    cmp_cls,
                    left_val,
                    right_val,
                    true_label=true_label,
                    false_label=last_false,
                    loc=loc,
                    error_node=node,
                )

            left_node = right_node
            left_val = right_val

        if need_false_label:
            self.instructions.append(IRLabel(name=f_lbl, loc=loc))

    def compile_condition(
        self,
        test: ast.expr,
        true_label: Optional[str] = None,
        false_label: Optional[str] = None,
    ):
        """Compile a boolean condition for control flow with strict short-circuiting."""
        tt = type(test)
        # 1. 'not' expression
        if tt is ast.UnaryOp and type(test.op) is ast.Not:
            self.compile_condition(
                test.operand, true_label=false_label, false_label=true_label
            )
            return

        # 2. 'and' / 'or' expression: short-circuit
        if tt is ast.BoolOp:
            op_t = type(test.op)
            if op_t is ast.And:
                need_false_label = false_label is None
                f_lbl = (
                    false_label if not need_false_label else self.new_label("and_false")
                )
                last_idx = len(test.values) - 1
                for i, val in enumerate(test.values):
                    if i < last_idx:
                        self.compile_condition(val, true_label=None, false_label=f_lbl)
                    else:
                        last_false = f_lbl if not need_false_label else None
                        self.compile_condition(
                            val, true_label=true_label, false_label=last_false
                        )
                if need_false_label:
                    self.instructions.append(IRLabel(name=f_lbl, loc=self.loc(test)))
                return
            if op_t is ast.Or:
                need_true_label = true_label is None
                t_lbl = true_label if not need_true_label else self.new_label("or_true")
                last_idx = len(test.values) - 1
                for i, val in enumerate(test.values):
                    if i < last_idx:
                        self.compile_condition(val, true_label=t_lbl, false_label=None)
                    else:
                        last_true = t_lbl if not need_true_label else None
                        self.compile_condition(
                            val, true_label=last_true, false_label=false_label
                        )
                if need_true_label:
                    self.instructions.append(IRLabel(name=t_lbl, loc=self.loc(test)))
                return

        loc = self.loc(test)

        # 4. Comparison expression (e.g. a == b, a < b, a < b < c)
        if tt is ast.Compare:
            if len(test.ops) != len(test.comparators) or not test.ops:
                self.error("malformed comparison expression", test)
            if len(test.ops) > 1:
                self._compile_chained_compare_condition(
                    test, true_label=true_label, false_label=false_label
                )
                return
            cmp_cls = type(test.ops[0])
            left_val = self._compile_compare_operand(test.left)
            right_val = self._compile_compare_operand(test.comparators[0])
            self._emit_compare_jump(
                cmp_cls,
                left_val,
                right_val,
                true_label=true_label,
                false_label=false_label,
                loc=loc,
                error_node=test,
            )
            return

        # 5. General truthiness expression (e.g. if x:)
        val = self.compile_expr(test)
        if false_label is not None and true_label is None:
            # If val == 0 / false, jump to false_label
            self.instructions.append(
                IRJump(target=false_label, cond="equal", a=val, b="0", loc=loc)
            )
        elif true_label is not None and false_label is None:
            # If val != 0 / false, jump to true_label
            self.instructions.append(
                IRJump(target=true_label, cond="notEqual", a=val, b="0", loc=loc)
            )
        elif true_label is not None and false_label is not None:
            self.instructions.append(
                IRJump(target=true_label, cond="notEqual", a=val, b="0", loc=loc)
            )
            self.instructions.append(
                IRJump(target=false_label, cond="always", a="0", b="0", loc=loc)
            )

    def _ir_range_always_terminates(self, start_idx: int, end_idx: int) -> bool:
        """Return True iff control flow entering instructions[start_idx] never falls through past end_idx.

        Performs CFG reachability over instructions[start_idx:end_idx] so nested
        conditionals, loops, internal labels, function-call return sites, and
        terminators (break, continue, return, stop, end) are analyzed accurately.
        """
        if start_idx >= end_idx:
            return False

        instructions = self.instructions
        # Fast-path: every non-terminator instruction falls through to idx + 1, so a range
        # without any unconditional terminator can never avoid reaching end_idx.
        has_terminator = False
        for abs_idx in range(start_idx, end_idx):
            instr = instructions[abs_idx]
            it = type(instr)
            if (
                (it is IRJump and instr.cond == "always")
                or (it is IRRaw and instr.opcode in ("stop", "end"))
                or (it is IRSet and instr.to == "@counter")
            ):
                has_terminator = True
                break
        if not has_terminator:
            return False

        n = end_idx - start_idx
        local_labels = {
            instructions[start_idx + idx].name: idx
            for idx in range(n)
            if type(instructions[start_idx + idx]) is IRLabel
        }

        visited: set[int] = set()
        worklist: list[int] = [0]
        while worklist:
            idx = worklist.pop()
            if idx == n:
                return False
            if idx in visited or idx < 0 or idx > n:
                continue
            visited.add(idx)

            instr = instructions[start_idx + idx]
            it = type(instr)
            if it is IRLabel:
                worklist.append(idx + 1)
            elif it is IRJump:
                if instr.target in local_labels:
                    worklist.append(local_labels[instr.target])
                if instr.cond != "always":
                    worklist.append(idx + 1)
                elif instr.target.lstrip("-").isdigit():
                    # Preserve downstream jumps after raw numeric jump(...) calls
                    # whose target addresses may depend on static layout.
                    return False
            elif (it is IRRaw and instr.opcode in ("stop", "end")) or (
                it is IRSet and instr.to == "@counter"
            ):
                continue
            else:
                if it is IRSet and instr.from_ in local_labels:
                    # User function call stores return-site label before jumping to __fn_*.
                    worklist.append(local_labels[instr.from_])
                worklist.append(idx + 1)

        return True

    def compile_if(self, node: ast.If):
        """Compile an if / elif / else statement."""
        if self.fold_constants:
            const_cond = _constant_truthiness(node.test)
            if const_cond is True:
                for stmt in node.body:
                    self.compile_stmt(stmt)
                return
            if const_cond is False:
                for stmt in node.orelse:
                    self.compile_stmt(stmt)
                return

        loc = self.loc(node)
        has_else = bool(node.orelse)
        else_label = (
            self.new_label("if_else") if has_else else self.new_label("if_end")
        )
        end_label = self.new_label("if_end") if has_else else else_label

        # Compile condition: jump to else_label when condition is false
        self.compile_condition(node.test, true_label=None, false_label=else_label)

        # Compile body
        body_start_idx = len(self.instructions)
        for stmt in node.body:
            self.compile_stmt(stmt)
        body_end_idx = len(self.instructions)

        if has_else:
            # Skip the else branch upon completing body unless body always terminates
            if not self._ir_range_always_terminates(body_start_idx, body_end_idx):
                self.instructions.append(
                    IRJump(target=end_label, cond="always", a="0", b="0", loc=loc)
                )
            self.instructions.append(IRLabel(name=else_label, loc=loc))
            for stmt in node.orelse:
                self.compile_stmt(stmt)
            self.instructions.append(IRLabel(name=end_label, loc=loc))
        else:
            self.instructions.append(IRLabel(name=else_label, loc=loc))

    def _pure_expr_cost(self, node: ast.expr) -> Optional[int]:
        """Estimate instruction count of a pure, side-effect-free expression.

        Returns ``None`` if the expression may have side effects, performs I/O,
        indexes memory/arrays, calls a function, or branches.
        """
        if isinstance(node, ast.Constant):
            return 0
        if isinstance(node, ast.Name):
            return 0
        if isinstance(node, ast.UnaryOp):
            if (
                isinstance(node.op, (ast.USub, ast.UAdd))
                and isinstance(node.operand, ast.Constant)
                and isinstance(node.operand.value, (int, float))
                and not isinstance(node.operand.value, bool)
            ):
                return 0
            if isinstance(node.op, (ast.USub, ast.UAdd, ast.Invert)):
                sub = self._pure_expr_cost(node.operand)
                return None if sub is None else 1 + sub
            return None
        if isinstance(node, ast.BinOp):
            left = self._pure_expr_cost(node.left)
            if left is None:
                return None
            right = self._pure_expr_cost(node.right)
            if right is None:
                return None
            return 1 + left + right
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name):
                base = node.value.id
                if base == "Vars" and node.attr in BUILTIN_VARIABLES_DATA:
                    return 0
                if self.constant_registry.has_namespace(base):
                    return 0
                if base in self.content_collection_aliases:
                    return 0
            if (
                isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id in self.content_module_aliases
            ):
                return 0
            return None
        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "raw"
                and not (self.allow_functions and "raw" in self.functions)
                and "raw" not in self._current_param_names
                and len(node.args) == 1
                and not node.keywords
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                return 0
            return None
        return None

    def _condition_rotation_cost(
        self, test: ast.expr, negated: bool = False
    ) -> Optional[int]:
        """Return extra static instruction cost of rotating ``while <test>:``, or ``None``.

        Returns ``None`` when rotation would duplicate side-effecting / call
        expressions or would not save a jump per iteration (e.g. ``a is not b``).
        """
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self._condition_rotation_cost(test.operand, negated=not negated)

        if isinstance(test, ast.BoolOp) and isinstance(test.op, (ast.And, ast.Or)):
            total = len(test.values) - 1
            is_and = isinstance(test.op, ast.And)
            for idx, val in enumerate(test.values):
                is_last = idx == len(test.values) - 1
                if is_and and not negated:
                    child_neg = not is_last
                elif (not is_and) and negated:
                    child_neg = is_last
                else:
                    child_neg = negated
                sub = self._condition_rotation_cost(val, negated=child_neg)
                if sub is None:
                    return None
                total += sub
            return total

        if isinstance(test, ast.Compare):
            if len(test.ops) != 1 or len(test.comparators) != 1:
                return None
            cmp_cls = type(test.ops[0])
            if cmp_cls not in CMP_OP_MAP:
                return None
            # Mindustry lacks strictNotEqual: only rotate strict equality when
            # the bottom latch needs a single strictEqual jump (saving 1 jump/iter).
            if cmp_cls is ast.Is and negated:
                return None
            if cmp_cls is ast.IsNot and not negated:
                return None
            left = self._pure_expr_cost(test.left)
            if left is None:
                return None
            right = self._pure_expr_cost(test.comparators[0])
            if right is None:
                return None
            return left + right

        return self._pure_expr_cost(test)

    def _compile_loop(
        self,
        *,
        loc: SourceLocation,
        prefix: str,
        body: list[ast.stmt],
        orelse: list[ast.stmt],
        emit_guard: Optional[Callable[[str, str], None]] = None,
        emit_latch_update: Optional[Callable[[], None]] = None,
        emit_latch_branch: Optional[Callable[[str, str], None]] = None,
        rotate: bool = False,
        guaranteed_entry: bool = False,
    ) -> None:
        """Shared loop code-generation engine for ``while`` and ``for`` loops.

        Supports three provably sound lowering layouts:
        1. Infinite / constant-true loop (no condition check):
           ``start: BODY; [UPDATE]; jump start always 0 0``
        2. Rotated post-test loop (``rotate=True``):
           - Unguarded when ``guaranteed_entry=True``:
             ``body: BODY; latch: [UPDATE]; <cond jump to body>``
           - Guarded when ``guaranteed_entry=False``:
             ``<guard to orelse if not cond>; body: BODY; latch: [UPDATE]; <cond jump to body>``
        3. Pre-test fallback loop (``rotate=False``, ``emit_guard`` provided):
           ``start: <guard to orelse if not cond>; BODY; [latch: UPDATE]; jump start always 0 0``

        In all layouts:
        - ``continue`` jumps to the loop latch (executing ``emit_latch_update`` if
          present and then re-checking the loop condition).
        - ``break`` jumps to ``end_label`` (skipping ``orelse``).
        - Normal loop exhaustion reaches ``orelse`` before ``end_label``.
        """
        end_label = self.new_label(f"{prefix}_end")
        orelse_label = self.new_label(f"{prefix}_orelse") if orelse else end_label

        if rotate:
            assert emit_latch_branch is not None
            body_label = self.new_label(f"{prefix}_body")
            latch_label = self.new_label(f"{prefix}_latch")

            if not guaranteed_entry and emit_guard is not None:
                emit_guard(body_label, orelse_label)

            self.instructions.append(IRLabel(name=body_label, loc=loc))
            self._loop_stack.append((latch_label, end_label))
            for stmt in body:
                self.compile_stmt(stmt)
            self.instructions.append(IRLabel(name=latch_label, loc=loc))
            if emit_latch_update is not None:
                emit_latch_update()
            emit_latch_branch(body_label, orelse_label)
            self._loop_stack.pop()
        else:
            start_label = self.new_label(f"{prefix}_start")
            latch_label = (
                self.new_label(f"{prefix}_latch")
                if emit_latch_update is not None
                else start_label
            )

            self.instructions.append(IRLabel(name=start_label, loc=loc))
            self._loop_stack.append((latch_label, end_label))
            if emit_guard is not None:
                body_label = self.new_label(f"{prefix}_body")
                emit_guard(body_label, orelse_label)
                self.instructions.append(IRLabel(name=body_label, loc=loc))
            body_start_idx = len(self.instructions)
            for stmt in body:
                self.compile_stmt(stmt)
            body_end_idx = len(self.instructions)
            if emit_latch_update is not None:
                self.instructions.append(IRLabel(name=latch_label, loc=loc))
                emit_latch_update()
            if emit_latch_update is not None or not self._ir_range_always_terminates(body_start_idx, body_end_idx):
                self.instructions.append(
                    IRJump(target=start_label, cond="always", a="0", b="0", loc=loc)
                )
            self._loop_stack.pop()

        if orelse:
            self.instructions.append(IRLabel(name=orelse_label, loc=loc))
            for stmt in orelse:
                self.compile_stmt(stmt)

        self.instructions.append(IRLabel(name=end_label, loc=loc))

    def compile_while(self, node: ast.While):
        """Compile a while loop, rotating pure conditions into a post-test loop."""
        const_cond = _constant_truthiness(node.test) if self.fold_constants else None
        # Constant-false loop: skip loop body and compile only else clause (if any).
        if const_cond is False:
            for stmt in node.orelse:
                self.compile_stmt(stmt)
            return

        loc = self.loc(node)
        # Constant-true loop: emit minimal loop with no redundant condition guard.
        if const_cond is True or (not self.fold_constants and _is_constant_true(node.test)):
            self._compile_loop(
                loc=loc,
                prefix="while",
                body=node.body,
                orelse=node.orelse,
                rotate=False,
            )
            return

        rot_cost = self._condition_rotation_cost(node.test)
        use_rotation = rot_cost is not None and rot_cost <= _MAX_ROTATE_COND_EXTRA_INSTRS

        def emit_guard(_body_lbl: str, orelse_lbl: str) -> None:
            self.compile_condition(node.test, true_label=None, false_label=orelse_lbl)

        def emit_latch_branch(body_lbl: str, _orelse_lbl: str) -> None:
            self.compile_condition(node.test, true_label=body_lbl, false_label=None)

        self._compile_loop(
            loc=loc,
            prefix="while",
            body=node.body,
            orelse=node.orelse,
            emit_guard=emit_guard,
            emit_latch_branch=emit_latch_branch if use_rotation else None,
            rotate=use_rotation,
            guaranteed_entry=False,
        )

    def compile_for(self, node: ast.For):
        """Compile a for loop (e.g. for i in range(...): ...).

        Supports range(stop), range(start, stop), range(start, stop, step).
        Step can be positive, negative, or a dynamic expression.
        Uses pure post-test codegen when static bounds guarantee >= 1 iteration,
        and guarded post-test rotation otherwise to eliminate the unconditional
        backward jump. Continue statements target the latch so the step update
        always runs before the next condition check.
        """
        loc = self.loc(node)
        target_name = self.format_name(node.target.id, node.target)

        # Parse range arguments
        args = node.iter.args
        if len(args) == 1:
            start_expr = ast.Constant(value=0)
            stop_expr = args[0]
            step_expr = ast.Constant(value=1)
        elif len(args) == 2:
            start_expr = args[0]
            stop_expr = args[1]
            step_expr = ast.Constant(value=1)
        else:
            start_expr = args[0]
            stop_expr = args[1]
            step_expr = args[2]

        # 1. Initialize loop variable: target = start (executes exactly once)
        start_val = self.compile_expr(start_expr)
        self.instructions.append(IRSet(to=target_name, from_=start_val, loc=loc))

        # Evaluate stop and step values once into registers/temporaries
        stop_val = self.compile_expr(stop_expr)
        step_val = self.compile_expr(step_expr)

        # Determine compile-time bounds/step where available
        static_start = _get_literal_int(start_expr)
        static_stop = _get_literal_int(stop_expr)
        static_step = _get_literal_int(step_expr)
        if static_step == 0:
            self.error("range() step argument must not be zero", step_expr)

        def emit_latch_update() -> None:
            self.instructions.append(
                IROp(op="add", dest=target_name, a=target_name, b=step_val, loc=loc)
            )

        if static_step is not None:
            exit_cond = "greaterThanEq" if static_step > 0 else "lessThanEq"
            continue_cond = "lessThan" if static_step > 0 else "greaterThan"
            guaranteed_entry = _for_range_guaranteed_nonempty(
                static_start, static_stop, static_step
            )

            def emit_guard(_body_lbl: str, orelse_lbl: str) -> None:
                self.instructions.append(
                    IRJump(
                        target=orelse_lbl,
                        cond=exit_cond,
                        a=target_name,
                        b=stop_val,
                        loc=loc,
                    )
                )

            def emit_latch_branch(body_lbl: str, _orelse_lbl: str) -> None:
                self.instructions.append(
                    IRJump(
                        target=body_lbl,
                        cond=continue_cond,
                        a=target_name,
                        b=stop_val,
                        loc=loc,
                    )
                )

            self._compile_loop(
                loc=loc,
                prefix="for",
                body=node.body,
                orelse=node.orelse,
                emit_guard=None if guaranteed_entry else emit_guard,
                emit_latch_update=emit_latch_update,
                emit_latch_branch=emit_latch_branch,
                rotate=True,
                guaranteed_entry=guaranteed_entry,
            )
            return

        # Dynamic step: guarded post-test rotation halves per-iteration jump overhead
        def emit_dynamic_guard(body_lbl: str, orelse_lbl: str) -> None:
            neg_step_lbl = self.new_label("for_entry_neg")
            self.instructions.append(
                IRJump(target=neg_step_lbl, cond="lessThanEq", a=step_val, b="0", loc=loc)
            )
            # Positive step: exit if target >= stop, else enter body
            self.instructions.append(
                IRJump(target=orelse_lbl, cond="greaterThanEq", a=target_name, b=stop_val, loc=loc)
            )
            self.instructions.append(
                IRJump(target=body_lbl, cond="always", a="0", b="0", loc=loc)
            )
            # Negative (or zero) step: exit if target <= stop
            self.instructions.append(IRLabel(name=neg_step_lbl, loc=loc))
            self.instructions.append(
                IRJump(target=orelse_lbl, cond="lessThanEq", a=target_name, b=stop_val, loc=loc)
            )

        def emit_dynamic_latch(body_lbl: str, orelse_lbl: str) -> None:
            neg_step_lbl = self.new_label("for_latch_neg")
            self.instructions.append(
                IRJump(target=neg_step_lbl, cond="lessThanEq", a=step_val, b="0", loc=loc)
            )
            # Positive step: repeat if target < stop, else exit
            self.instructions.append(
                IRJump(target=body_lbl, cond="lessThan", a=target_name, b=stop_val, loc=loc)
            )
            self.instructions.append(
                IRJump(target=orelse_lbl, cond="always", a="0", b="0", loc=loc)
            )
            # Negative (or zero) step: repeat if target > stop, else fall through to orelse
            self.instructions.append(IRLabel(name=neg_step_lbl, loc=loc))
            self.instructions.append(
                IRJump(target=body_lbl, cond="greaterThan", a=target_name, b=stop_val, loc=loc)
            )

        self._compile_loop(
            loc=loc,
            prefix="for",
            body=node.body,
            orelse=node.orelse,
            emit_guard=emit_dynamic_guard,
            emit_latch_update=emit_latch_update,
            emit_latch_branch=emit_dynamic_latch,
            rotate=True,
            guaranteed_entry=False,
        )

    def compile_break(self, node: ast.Break):
        """Compile a break statement."""
        loc = self.loc(node)
        if not self._loop_stack:
            self.error("'break' outside of loop", node)
        _, for_or_while_end = self._loop_stack[-1]
        self.instructions.append(
            IRJump(target=for_or_while_end, cond="always", a="0", b="0", loc=loc)
        )

    def compile_continue(self, node: ast.Continue):
        """Compile a continue statement."""
        loc = self.loc(node)
        if not self._loop_stack:
            self.error("'continue' outside of loop", node)
        latch_or_start, _ = self._loop_stack[-1]
        self.instructions.append(
            IRJump(target=latch_or_start, cond="always", a="0", b="0", loc=loc)
        )

    def compile_function_def(self, node: ast.FunctionDef):
        """Compile a user function definition."""
        fn_name = node.name
        self._current_function = fn_name
        self._current_param_names = {arg.arg for arg in node.args.args}
        fn_lbl = f"__fn_{fn_name}"
        self.instructions.append(IRLabel(name=fn_lbl, loc=self.loc(node)))

        has_explicit_return = False
        try:
            for stmt in node.body:
                if isinstance(stmt, ast.Return):
                    has_explicit_return = True
                self.compile_stmt(stmt)

            # If last statement was not an explicit return, emit fallback return
            if not has_explicit_return:
                ret_var = f"__ret_{fn_name}"
                self.instructions.append(
                    IRSet(to="@counter", from_=ret_var, loc=self.loc(node))
                )
        finally:
            self._current_function = None
            self._current_param_names = set()

    def compile_return(self, node: ast.Return):
        """Compile a return statement inside a function."""
        loc = self.loc(node)
        if self._current_function is None:
            self.error("'return' outside of function", node)
        fn_name = self._current_function
        if node.value is not None:
            retval_var = f"__retval_{fn_name}"
            ret_val = self.compile_expr(node.value, target_dest=retval_var)
            if ret_val != retval_var:
                self.instructions.append(IRSet(to=retval_var, from_=ret_val, loc=loc))
        ret_var = f"__ret_{fn_name}"
        self.instructions.append(IRSet(to="@counter", from_=ret_var, loc=loc))

    def compile_stmt(self, stmt: ast.stmt):
        """Compile a single statement."""
        st = type(stmt)
        if st is ast.Assign:
            self.compile_assignment(stmt)
        elif st is ast.AugAssign:
            self.compile_aug_assign(stmt)
        elif st is ast.If:
            self.compile_if(stmt)
        elif st is ast.While:
            self.compile_while(stmt)
        elif st is ast.For:
            self.compile_for(stmt)
        elif st is ast.Break:
            self.compile_break(stmt)
        elif st is ast.Continue:
            self.compile_continue(stmt)
        elif st is ast.Expr:
            stmt_val = stmt.value
            vt = type(stmt_val)
            if vt is ast.Constant:
                cval = stmt_val.value
                if cval is Ellipsis:
                    return
                if type(cval) is str:
                    if self.comments_to_print:
                        chunks = [cval[k : k + 400] for k in range(0, max(1, len(cval)), 400)] if cval else [""]
                        for chunk in chunks:
                            self.compile_expr(
                                ast.Call(
                                    func=ast.Name(id="print", ctx=ast.Load()),
                                    args=[ast.Constant(value=chunk)],
                                    keywords=[],
                                ),
                                is_statement=True,
                            )
                    return
            if vt is ast.Call:
                ctor_kind = self._array_constructor_kind(stmt_val.func)
                if ctor_kind is not None:
                    if ctor_kind == "local":
                        self.error("LocalArray declaration must be assigned to a variable, e.g. 'a = LocalArray(...)'", stmt)
                    if ctor_kind == "block":
                        self.error("BlockArray declaration must be assigned to a variable, e.g. 'a = BlockArray(...)'", stmt)
                    self.error("Array declaration must be assigned to a variable, e.g. 'a = Array(...)'", stmt)
                fn_node = stmt_val.func
                if type(fn_node) is ast.Name:
                    fn_id = fn_node.id
                    if self._current_param_names and fn_id in self._current_param_names:
                        self.error(
                            f"cannot call parameter '{fn_id}' as a function inside '{self._current_function}'",
                            stmt_val,
                        )
                    if self.allow_functions and fn_id in self.functions:
                        self.compile_call(stmt_val, target_dest=None, is_statement=True, _check_array_ctor=False)
                        return
                    if fn_id == "raw":
                        self.compile_raw_value(stmt_val, target_dest=None)
                        return
                    if fn_id != "len":
                        self.compile_call(stmt_val, target_dest=None, is_statement=True, _check_array_ctor=False)
                        return
                elif type(fn_node) is ast.Attribute:
                    self.compile_call(stmt_val, target_dest=None, is_statement=True, _check_array_ctor=False)
                    return
            self.compile_expr(stmt_val, is_statement=True)

        elif st is ast.Pass or st is ast.Import or st is ast.ImportFrom or st is ast.ClassDef:
            pass
        elif st is ast.FunctionDef:
            if not self.allow_functions:
                self.error("function definitions are not supported", stmt)
            if self._current_function is not None or self.functions.get(stmt.name) is not stmt:
                self.error(
                    "nested or conditional function definitions are not supported; define functions at module level",
                    stmt,
                )
            self.compile_function_def(stmt)
        elif st is ast.Return:
            if not self.allow_functions:
                self.error("return statements are not supported", stmt)
            self.compile_return(stmt)
        else:
            self.error(
                f"statement type '{st.__name__}' not supported in this phase",
                stmt,
            )

    def _collect_function_call_sites(
        self, fn: ast.FunctionDef
    ) -> "list[ast.Call]":
        """Return call sites inside ``fn`` that target another user function."""
        calls: list[ast.Call] = []
        functions = self.functions
        stack: list[ast.AST] = list(reversed(fn.body))
        while stack:
            node = stack.pop()
            nt = type(node)
            if nt is ast.Constant or nt is ast.Name or nt is ast.Pass or nt is ast.Break or nt is ast.Continue:
                continue
            if nt is ast.Call:
                fn_node = node.func
                if type(fn_node) is ast.Name and fn_node.id in functions:
                    calls.append(node)
                else:
                    stack.append(fn_node)
                for kw in node.keywords:
                    stack.append(kw.value)
                stack.extend(node.args)
                continue
            if nt is ast.Assign:
                stack.append(node.value)
                for tgt in node.targets:
                    if type(tgt) is not ast.Name:
                        stack.append(tgt)
                continue
            if nt is ast.AugAssign:
                stack.append(node.value)
                if type(node.target) is not ast.Name:
                    stack.append(node.target)
                continue
            if nt is ast.Expr:
                stack.append(node.value)
                continue
            if nt is ast.Return:
                if node.value is not None:
                    stack.append(node.value)
                continue
            if nt is ast.BinOp:
                stack.append(node.right)
                stack.append(node.left)
                continue
            if nt is ast.UnaryOp:
                stack.append(node.operand)
                continue
            if nt is ast.Compare:
                stack.extend(node.comparators)
                stack.append(node.left)
                continue
            if nt is ast.BoolOp:
                stack.extend(node.values)
                continue
            if nt is ast.IfExp:
                stack.append(node.orelse)
                stack.append(node.body)
                stack.append(node.test)
                continue
            if nt is ast.If:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.test)
                continue
            if nt is ast.While:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.test)
                continue
            if nt is ast.For:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.iter)
                if type(node.target) is not ast.Name:
                    stack.append(node.target)
                continue
            if nt is ast.Attribute:
                stack.append(node.value)
                continue
            if nt is ast.Subscript:
                stack.append(node.slice)
                stack.append(node.value)
                continue
            if nt is ast.JoinedStr:
                stack.extend(node.values)
                continue
            if nt is ast.FormattedValue:
                if node.format_spec is not None:
                    stack.append(node.format_spec)
                stack.append(node.value)
                continue
            if nt is ast.Tuple or nt is ast.List:
                stack.extend(node.elts)
                continue
            if nt is ast.Import or nt is ast.ImportFrom or nt is ast.ClassDef:
                continue
            stack.extend(ast.iter_child_nodes(node))
        return calls

    def _reject_recursive_functions(self, functions: "list[ast.FunctionDef]") -> None:
        """Reject direct and indirect recursion with a diagnostic cycle path.

        mlog has a single scalar return-address register per function
        (``__ret_<name>``), so a recursive invocation would overwrite the
        caller's return address and loop forever. Until a software stack is
        implemented, recursion must fail at compile time instead of producing
        silently broken bytecode.
        """
        call_graph = {
            fn.name: self._collect_function_call_sites(fn) for fn in functions
        }
        white, gray, black = 0, 1, 2
        state = {name: white for name in call_graph}
        path: list[str] = []

        def visit(name: str) -> None:
            state[name] = gray
            path.append(name)
            for call in call_graph[name]:
                callee = call.func.id
                if state[callee] == gray:
                    cycle_start = path.index(callee)
                    cycle = path[cycle_start:] + [callee]
                    self.error(
                        "recursive user function call is not supported: "
                        + " -> ".join(cycle)
                        + " (mlog has no call stack; recursion would overwrite the "
                        "return address)",
                        call,
                    )
                if state[callee] == white:
                    visit(callee)
            path.pop()
            state[name] = black

        for name in call_graph:
            if state[name] == white:
                visit(name)

    def compile(self, tree: ast.Module) -> list[IRNode]:
        """Compile an AST module into a list of IR nodes."""
        self.instructions.clear()
        self._temp_counter = 0
        self._label_counter = 0
        self._loop_stack.clear()
        self.functions.clear()
        self._current_function = None
        self._current_param_names.clear()
        self.allocator = MemoryBlockAllocator()
        self._pre_allocated_arrays.clear()

        validated_meta = getattr(tree, "_validated_module_meta", None)
        if validated_meta is not None:
            # Reuse ASTValidator's already-validated IntEnum registry and module import maps
            self.constant_registry = NamedConstantRegistry()
            self.constant_registry._namespaces = {
                k: dict(v) for k, v in validated_meta.constant_registry._namespaces.items()
            }
            self.constant_registry._locations = dict(validated_meta.constant_registry._locations)
            self.beta_array_symbols = set(validated_meta.beta_array_symbols)
            self.beta_local_array_symbols = set(validated_meta.beta_local_array_symbols)
            self.beta_block_array_symbols = set(validated_meta.beta_block_array_symbols)
            self.legacy_array_symbols = set(validated_meta.legacy_array_symbols)
            self.beta_module_aliases = set(validated_meta.beta_module_aliases)
            self.content_module_aliases = set(validated_meta.content_module_aliases)
            self.content_collection_aliases = dict(validated_meta.content_collection_aliases)
        else:
            from .constants import extract_int_enums
            extract_int_enums(tree, self.filename, registry=self.constant_registry)
            self.beta_array_symbols.clear()
            self.beta_local_array_symbols.clear()
            self.beta_block_array_symbols.clear()
            self.legacy_array_symbols.clear()
            self.beta_module_aliases = {"beta"}
            self.content_module_aliases = set()
            self.content_collection_aliases = {}
            scan_module_imports(
                tree.body,
                beta_array_symbols=self.beta_array_symbols,
                beta_local_array_symbols=self.beta_local_array_symbols,
                beta_block_array_symbols=self.beta_block_array_symbols,
                legacy_array_symbols=self.legacy_array_symbols,
                beta_module_aliases=self.beta_module_aliases,
                content_module_aliases=self.content_module_aliases,
                content_collection_aliases=self.content_collection_aliases,
            )

        if self.fold_constants:
            tree = fold_constants(tree, self.filename, constant_registry=self.constant_registry)

        # Pre-register top-level Array declarations so they are visible to functions and global statements
        for stmt in tree.body:
            if type(stmt) is ast.Assign and len(stmt.targets) == 1 and type(stmt.targets[0]) is ast.Name:
                val = stmt.value
                if type(val) is ast.Call:
                    ctor_kind = self._array_constructor_kind(val.func)
                    if ctor_kind is not None:
                        target_name = stmt.targets[0].id
                        loc = self.loc(stmt)
                        if ctor_kind == "beta":
                            backend, params = _parse_beta_array_call(self, val, loc)
                            if backend == "local":
                                size_val, dtype_val, default_node = params
                                self.allocator.allocate_local(name=target_name, size=size_val, dtype=dtype_val, default=default_node, loc=loc)
                            else:
                                block_name, size_val, dtype_val = params
                                self.allocator.allocate_block(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                        elif ctor_kind == "legacy":
                            block_name, size_val, dtype_val = _parse_array_call(self, val, loc)
                            self.allocator.allocate(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                        elif ctor_kind == "local":
                            size_val, dtype_val, default_node = _parse_local_array_call(self, val, loc)
                            self.allocator.allocate_local(name=target_name, size=size_val, dtype=dtype_val, default=default_node, loc=loc)
                        else:
                            block_name, size_val, dtype_val = _parse_block_array_call(self, val, loc)
                            self.allocator.allocate_block(name=target_name, block=block_name, size=size_val, dtype=dtype_val, loc=loc)
                        self._pre_allocated_arrays.add(target_name)

        if self.allow_functions:
            functions = [s for s in tree.body if isinstance(s, ast.FunctionDef)]
            for fn in functions:
                self.functions[fn.name] = fn
            self._reject_recursive_functions(functions)
            global_stmts = [s for s in tree.body if not isinstance(s, ast.FunctionDef)]

            if functions and global_stmts:
                main_lbl = self.new_label("main")
                self.instructions.append(
                    IRJump(target=main_lbl, cond="always", a="0", b="0", loc=self.loc(tree))
                )
                for fn in functions:
                    self.compile_function_def(fn)
                self.instructions.append(IRLabel(name=main_lbl, loc=self.loc(tree)))
                for stmt in global_stmts:
                    self.compile_stmt(stmt)
                return self.instructions

        for stmt in tree.body:
            self.compile_stmt(stmt)
        return self.instructions


_NAMESPACE_METHOD_MAP = {
    "draw": Compiler.compile_draw_method,
    "control": Compiler.compile_control_method,
    "ucontrol": Compiler.compile_ucontrol_method,
    "ulocate": Compiler.compile_ulocate_method,
    "op": Compiler.compile_op_method,
    "cutscene": Compiler.compile_cutscene_method,
    "sound": Compiler.compile_sound_method,
    "music": Compiler.compile_music_method,
    "marker": Compiler.compile_marker_method,
    "status": Compiler.compile_status_method,
    "fetch": Compiler.compile_fetch_method,
    "lookup": Compiler.compile_lookup_method,
    "query": Compiler.compile_query_method,
    "message": Compiler.compile_message_method,
}



def compile_source_to_ir(
    source: str,
    filename: str = "<stdin>",
    allow_functions: bool = False,
    fold_constants: bool = True,
) -> list[IRNode]:
    """Parse, validate, and compile Python source code into IR."""
    tree = parse_and_validate(source, filename, allow_functions=allow_functions)
    compiler = Compiler(filename, allow_functions=allow_functions, fold_constants=fold_constants)
    return compiler.compile(tree)


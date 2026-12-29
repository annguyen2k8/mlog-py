"""Internal compiler helpers for parsing Array / LocalArray / BlockArray constructors."""

import ast
from typing import TYPE_CHECKING, Any, Optional

from ._compiler_constfold import _get_literal_int
from .errors import SourceLocation

if TYPE_CHECKING:
    from .compiler import Compiler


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

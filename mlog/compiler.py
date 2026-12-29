"""Compiler: lowers validated Python AST to intermediate representation (IR)."""

import ast
import difflib
import math
from collections.abc import Callable
from typing import NoReturn

from ._compiler_arrays import (
    _is_block_array_constructor,
    _is_local_array_constructor,
    _parse_array_call,
    _parse_beta_array_call,
    _parse_block_array_call,
    _parse_local_array_call,
)
from ._compiler_constfold import (
    _BASE_ARRAY_CTOR_NAMES,
    _CF_SKIP_STMT_TYPES,
    _INVALID_CONST_UNARY,
    _MAX_ROTATE_COND_EXTRA_INSTRS,
    _STR_NEEDS_ESCAPE_SEARCH,
    _TMP_NAMES,
    AUG_ASSIGN_OPS,
    BIN_OP_MAP,
    BITWISE_BIN_OPS,
    CMP_OP_INVERSE_MAP,
    CMP_OP_MAP,
    MAX_INT64,
    MAX_SAFE_INT,
    MIN_INT64,
    MIN_SAFE_INT,
    OP_METHOD_NAME_MAP,
    ConstantFolder,
    RawValue,
    _can_use_select,
    _constant_truthiness,
    _extract_const_val,
    _extract_validation_const,
    _for_range_guaranteed_nonempty,
    _get_literal_int,
    _is_constant_true,
    _is_literal_float,
    _is_pure_expression,
    _make_const_node,
    fold_constants,
)
from ._compiler_intrinsics import _CompilerIntrinsicsMixin
from ._compiler_namespaces import _NAMESPACE_METHOD_MAP, _CompilerNamespacesMixin
from .allocator import MemoryBlockAllocator
from .constants import NamedConstantRegistry
from .content import ContentDef, ContentType
from .errors import CompileError, SourceLocation
from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet
from .mlog_registry import (
    BUILTIN_VARIABLES_DATA,
    ENUM_CLASS_TO_REGISTRY,
)
from .parser import (
    get_loc,
    parse_and_validate,
    resolve_content_attr_chain,
    scan_module_imports,
)

__all__ = [
    "AUG_ASSIGN_OPS",
    "BIN_OP_MAP",
    "BITWISE_BIN_OPS",
    "CMP_OP_INVERSE_MAP",
    "CMP_OP_MAP",
    "MAX_INT64",
    "MAX_SAFE_INT",
    "MIN_INT64",
    "MIN_SAFE_INT",
    "OP_METHOD_NAME_MAP",
    "_CF_SKIP_STMT_TYPES",
    "_INVALID_CONST_UNARY",
    "_NAMESPACE_METHOD_MAP",
    "Compiler",
    "ConstantFolder",
    "RawValue",
    "_can_use_select",
    "_constant_truthiness",
    "_extract_const_val",
    "_extract_validation_const",
    "_for_range_guaranteed_nonempty",
    "_get_literal_int",
    "_is_block_array_constructor",
    "_is_constant_true",
    "_is_literal_float",
    "_is_local_array_constructor",
    "_is_pure_expression",
    "_make_const_node",
    "_parse_array_call",
    "_parse_beta_array_call",
    "_parse_block_array_call",
    "_parse_local_array_call",
    "compile_source_to_ir",
    "fold_constants",
]


class Compiler(_CompilerIntrinsicsMixin, _CompilerNamespacesMixin):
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
        self._current_function: str | None = None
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

    def _array_constructor_kind(self, func_node: ast.AST) -> str | None:
        """Return 'beta', 'legacy', 'local', 'block', or None if func_node is not an Array constructor."""
        if type(func_node) is ast.Subscript:
            func_node = func_node.value
        if type(func_node) is ast.Name:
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
        if type(func_node) is ast.Attribute:
            attr = func_node.attr
            if attr not in _BASE_ARRAY_CTOR_NAMES:
                return None
            val = func_node.value
            if attr == "Array":
                if type(val) is ast.Name:
                    vid = val.id
                    if vid in self.beta_module_aliases or vid == "beta":
                        return "beta"
                    if vid in ("mlog", "src.mlog"):
                        return "legacy"
                elif type(val) is ast.Attribute and val.attr == "beta":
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
        if type(expr) is ast.Constant:
            return False
        if type(expr) is ast.Name:
            return expr.id == var_name or self.format_name(expr.id, expr) == var_name
        has_local_arrays = bool(self.allocator.local_arrays)
        allow_funcs = self.allow_functions
        functions = self.functions
        stack: list[ast.AST] = [expr]
        while stack:
            node = stack.pop()
            if type(node) is ast.Constant:
                continue
            if type(node) is ast.Name:
                nid = node.id
                if nid == var_name or self.format_name(nid, node) == var_name:
                    return True
                continue
            if type(node) is ast.BinOp:
                stack.append(node.right)
                stack.append(node.left)
                continue
            if type(node) is ast.UnaryOp:
                stack.append(node.operand)
                continue
            if type(node) is ast.Attribute:
                stack.append(node.value)
                continue
            if type(node) is ast.Compare:
                stack.extend(node.comparators)
                stack.append(node.left)
                continue
            if type(node) is ast.BoolOp:
                stack.extend(node.values)
                continue
            if type(node) is ast.IfExp:
                stack.append(node.orelse)
                stack.append(node.body)
                stack.append(node.test)
                continue
            if type(node) is ast.Subscript:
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
            if type(node) is ast.Call:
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
            if type(node) is ast.JoinedStr:
                stack.extend(node.values)
                continue
            if type(node) is ast.FormattedValue:
                if node.format_spec is not None:
                    stack.append(node.format_spec)
                stack.append(node.value)
                continue
            stack.extend(ast.iter_child_nodes(node))
        return False

    def new_temp(self, loc: SourceLocation | None = None) -> str:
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
        if isinstance(node, (ast.expr, ast.stmt)):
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
                pass
        return get_loc(node, self.filename)

    def error(self, msg: str, node: ast.AST) -> NoReturn:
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
        loc: SourceLocation | None,
        is_negated: bool = False,
        error_node: ast.AST | None = None,
    ) -> str:
        """Format a constant literal for mlog."""
        if type(val) is int:
            max_limit = -MIN_INT64 if is_negated else MAX_INT64
            if val < MIN_INT64 or val > max_limit:
                err_loc = loc if loc is not None else (self.loc(error_node) if error_node is not None else SourceLocation(self.filename))
                raise CompileError(
                    f"integer literal {val} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                    err_loc,
                )
            return str(val)
        elif type(val) is str:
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
        elif type(val) is float:
            return str(val)
        elif type(val) is bool:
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
        self, expr: ast.expr, target_dest: str | None = None, is_statement: bool = False
    ) -> str:
        """Compile an expression, optionally writing result directly to target_dest.
        Returns the variable name or literal string holding the result.
        """
        if type(expr) is ast.Name:
            expr_id = expr.id
            if expr_id in self.allocator.arrays:
                self.error(f"cannot use Array '{expr_id}' directly in an expression; use element indexing '{expr_id}[i]'", expr)
            name_str = self.format_name(expr_id, expr)
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_=name_str, loc=self.loc(expr)))
                return target_dest
            return name_str

        elif type(expr) is ast.Constant:
            if target_dest is not None:
                loc = self.loc(expr)
                val_str = self.format_constant(expr.value, loc)
                self.instructions.append(IRSet(to=target_dest, from_=val_str, loc=loc))
                return target_dest
            return self.format_constant(expr.value, None, error_node=expr)

        elif type(expr) is ast.BinOp:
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
            if type(left_node) is ast.Name and no_arrays and not left_node.id.startswith("__tmp"):
                left_val = left_node.id
            elif type(left_node) is ast.Constant and type(left_node.value) is int and MIN_INT64 <= left_node.value <= MAX_INT64:
                left_val = str(left_node.value)
            else:
                left_val = self.compile_expr(left_node)

            right_node = expr.right
            if type(right_node) is ast.Name and no_arrays and not right_node.id.startswith("__tmp"):
                right_val = right_node.id
            elif type(right_node) is ast.Constant and type(right_node.value) is int and MIN_INT64 <= right_node.value <= MAX_INT64:
                right_val = str(right_node.value)
            else:
                right_val = self.compile_expr(right_node)

            loc = self.loc(expr)
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            self.instructions.append(
                IROp(op=op_name, dest=dest, a=left_val, b=right_val, loc=loc)
            )
            return dest

        elif type(expr) is ast.UnaryOp:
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
                    if (
                        type(val) is int or (type(val) is float and not (math.isnan(val) or math.isinf(val)))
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

        elif type(expr) is ast.BoolOp:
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
            accum = (
                target_dest
                if (target_dest is not None and can_use_target_directly)
                else self.new_temp(loc)
            )
            end_lbl = self.new_label("boolop_end")
            bool_op_t = type(expr.op)
            jump_cond = "equal" if bool_op_t is ast.And else ("notEqual" if bool_op_t is ast.Or else None)
            if jump_cond is not None:
                last_idx = len(expr.values) - 1
                for i, sub_expr in enumerate(expr.values):
                    v = self.compile_expr(sub_expr, target_dest=accum)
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

        elif type(expr) is ast.Call:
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

        elif type(expr) is ast.Subscript:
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

            block_arr = self.allocator.get_array(arr_name)
            if block_arr is None:
                self.error(f"'{arr_name}' is not an Array", expr.value)

            if _is_literal_float(expr.slice):
                self.error("array index must be an integer, got float literal", expr.slice)
            if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, str):
                self.error("array index must be an integer, got string literal", expr.slice)
            if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, bool):
                self.error("array index must be an integer, got boolean literal", expr.slice)

            literal_idx = _get_literal_int(expr.slice)
            arr_type_name = "BlockArray" if block_arr.is_block_array else "Array"
            loc = self.loc(expr)
            if literal_idx is not None:
                if literal_idx < 0 or literal_idx >= block_arr.size:
                    self.error(
                        f"array index out of bounds: index {literal_idx} is outside valid range [0, {block_arr.size}) for {arr_type_name} '{arr_name}'",
                        expr.slice,
                    )
                abs_addr = str(block_arr.base_offset + literal_idx)
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, block_arr.block, abs_addr], loc=loc)
                )
                return dest
            else:
                idx_expr = self.compile_expr(expr.slice)
                if block_arr.base_offset == 0:
                    addr = idx_expr
                else:
                    addr = self.new_temp(loc)
                    self.instructions.append(
                        IROp(op="add", dest=addr, a=idx_expr, b=str(block_arr.base_offset), loc=loc)
                    )
                dest = target_dest if target_dest is not None else self.new_temp(loc)
                self.instructions.append(
                    IRRaw(opcode="read", args=[dest, block_arr.block, addr], loc=loc)
                )
                return dest

        elif type(expr) is ast.Attribute:
            val_str = self.compile_attribute(expr)
            if target_dest is not None:
                self.instructions.append(IRSet(to=target_dest, from_=val_str, loc=self.loc(expr)))
                return target_dest
            return val_str

        elif type(expr) is ast.IfExp:
            return self.compile_if_exp(expr, target_dest=target_dest)

        elif type(expr) is ast.JoinedStr:
            self.error("f-strings cannot be assigned to variables (Mindustry Logic only supports string formatting via the print buffer)", expr)

        self.error(f"unsupported expression type: {type(expr).__name__}", expr)

    def compile_if_exp(self, node: ast.IfExp, target_dest: str | None = None) -> str:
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

    def _resolve_content_def(self, node: ast.AST) -> ContentDef | None:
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
    ) -> str | RawValue:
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

    def compile_unpacking_assignment(self, node: ast.Assign, target: ast.Tuple | ast.List) -> None:
        loc = self.loc(node)
        call = node.value
        assert isinstance(call, ast.Call)

        target_names: list[str] = []
        for elt in target.elts:
            assert isinstance(elt, ast.Name)
            target_names.append(self.format_name(elt.id, elt))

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

        # Case 0: Tuple / List unpacking: core_x, core_y, found_core, core_build = ulocate.building(...)
        if type(target) is ast.Tuple or type(target) is ast.List:
            self.compile_unpacking_assignment(node, target)
            return

        # Case 1: Array element assignment: a[i] = value
        if type(target) is ast.Subscript:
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
        if type(target) is ast.Attribute and type(target.value) is ast.Name and target.value.id == "Vars":
            token = BUILTIN_VARIABLES_DATA.get(target.attr)
            if token is None:
                self.error(f"unknown Mindustry built-in variable: 'Vars.{target.attr}'", target)
            if token.readonly:
                self.error(f"cannot assign to read-only built-in variable 'Vars.{target.attr}' ('{token.token}')", target)
            self.compile_expr(node.value, target_dest=token.token)
            return

        if type(target) is ast.Attribute and type(target.value) is ast.Name and self.constant_registry.has_namespace(target.value.id):
            self.error(f"cannot assign to enum member '{target.value.id}.{target.attr}'", target)

        # Case 3: Target is a simple Name
        assert type(target) is ast.Name
        target_name = target.id
        val_node = node.value

        # Check if value is an Array / LocalArray / BlockArray declaration
        if type(val_node) is ast.Call:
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
        if type(val_node) is ast.Name:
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
        if type(val_node) is ast.Call:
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
        true_label: str | None,
        false_label: str | None,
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
        true_label: str | None = None,
        false_label: str | None = None,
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
            false_label if false_label is not None else self.new_label("cmp_chain_false")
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
        true_label: str | None = None,
        false_label: str | None = None,
    ):
        """Compile a boolean condition for control flow with strict short-circuiting."""
        # 1. 'not' expression
        if type(test) is ast.UnaryOp and type(test.op) is ast.Not:
            self.compile_condition(
                test.operand, true_label=false_label, false_label=true_label
            )
            return

        # 2. 'and' / 'or' expression: short-circuit
        if type(test) is ast.BoolOp:
            op_t = type(test.op)
            if op_t is ast.And:
                need_false_label = false_label is None
                f_lbl = (
                    false_label if false_label is not None else self.new_label("and_false")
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
                t_lbl = true_label if true_label is not None else self.new_label("or_true")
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
        if type(test) is ast.Compare:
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
        test_val = self.compile_expr(test)
        if false_label is not None and true_label is None:
            # If val == 0 / false, jump to false_label
            self.instructions.append(
                IRJump(target=false_label, cond="equal", a=test_val, b="0", loc=loc)
            )
        elif true_label is not None and false_label is None:
            # If val != 0 / false, jump to true_label
            self.instructions.append(
                IRJump(target=true_label, cond="notEqual", a=test_val, b="0", loc=loc)
            )
        elif true_label is not None and false_label is not None:
            self.instructions.append(
                IRJump(target=true_label, cond="notEqual", a=test_val, b="0", loc=loc)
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
            if (
                (type(instr) is IRJump and instr.cond == "always")
                or (type(instr) is IRRaw and instr.opcode in ("stop", "end"))
                or (type(instr) is IRSet and instr.to == "@counter")
            ):
                has_terminator = True
                break
        if not has_terminator:
            return False

        n = end_idx - start_idx
        local_labels: dict[str, int] = {}
        for idx in range(n):
            lbl_instr = instructions[start_idx + idx]
            if type(lbl_instr) is IRLabel:
                local_labels[lbl_instr.name] = idx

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
            if type(instr) is IRLabel:
                worklist.append(idx + 1)
            elif type(instr) is IRJump:
                if instr.target in local_labels:
                    worklist.append(local_labels[instr.target])
                if instr.cond != "always":
                    worklist.append(idx + 1)
                elif instr.target.lstrip("-").isdigit():
                    # Preserve downstream jumps after raw numeric jump(...) calls
                    # whose target addresses may depend on static layout.
                    return False
            elif (type(instr) is IRRaw and instr.opcode in ("stop", "end")) or (
                type(instr) is IRSet and instr.to == "@counter"
            ):
                continue
            else:
                if type(instr) is IRSet and instr.from_ in local_labels:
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

    def _pure_expr_cost(self, node: ast.expr) -> int | None:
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
    ) -> int | None:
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
        emit_guard: Callable[[str, str], None] | None = None,
        emit_latch_update: Callable[[], None] | None = None,
        emit_latch_branch: Callable[[str, str], None] | None = None,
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
        assert isinstance(node.target, ast.Name)
        target_name = self.format_name(node.target.id, node.target)

        # Parse range arguments
        assert isinstance(node.iter, ast.Call)
        args = node.iter.args
        start_expr: ast.expr
        stop_expr: ast.expr
        step_expr: ast.expr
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

        fn_body_start = len(self.instructions)
        try:
            for stmt in node.body:
                self.compile_stmt(stmt)

            # Emit fallback return only when control flow can fall off the end
            # of the function body (omit dead trailing return when exhaustive).
            if not self._ir_range_always_terminates(fn_body_start, len(self.instructions)):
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
        if type(stmt) is ast.Assign:
            self.compile_assignment(stmt)
        elif type(stmt) is ast.AugAssign:
            self.compile_aug_assign(stmt)
        elif type(stmt) is ast.If:
            self.compile_if(stmt)
        elif type(stmt) is ast.While:
            self.compile_while(stmt)
        elif type(stmt) is ast.For:
            self.compile_for(stmt)
        elif type(stmt) is ast.Break:
            self.compile_break(stmt)
        elif type(stmt) is ast.Continue:
            self.compile_continue(stmt)
        elif type(stmt) is ast.Expr:
            stmt_val = stmt.value
            if type(stmt_val) is ast.Constant:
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
            if type(stmt_val) is ast.Call:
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

        elif type(stmt) is ast.Pass or type(stmt) is ast.Import or type(stmt) is ast.ImportFrom or type(stmt) is ast.ClassDef:
            pass
        elif type(stmt) is ast.FunctionDef:
            if not self.allow_functions:
                self.error("function definitions are not supported", stmt)
            if self._current_function is not None or self.functions.get(stmt.name) is not stmt:
                self.error(
                    "nested or conditional function definitions are not supported; define functions at module level",
                    stmt,
                )
            self.compile_function_def(stmt)
        elif type(stmt) is ast.Return:
            if not self.allow_functions:
                self.error("return statements are not supported", stmt)
            self.compile_return(stmt)
        else:
            self.error(
                f"statement type '{type(stmt).__name__}' not supported in this phase",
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
            if type(node) is ast.Constant or type(node) is ast.Name or type(node) is ast.Pass or type(node) is ast.Break or type(node) is ast.Continue:
                continue
            if type(node) is ast.Call:
                fn_node = node.func
                if type(fn_node) is ast.Name and fn_node.id in functions:
                    calls.append(node)
                else:
                    stack.append(fn_node)
                for kw in node.keywords:
                    stack.append(kw.value)
                stack.extend(node.args)
                continue
            if type(node) is ast.Assign:
                stack.append(node.value)
                for tgt in node.targets:
                    if type(tgt) is not ast.Name:
                        stack.append(tgt)
                continue
            if type(node) is ast.AugAssign:
                stack.append(node.value)
                if type(node.target) is not ast.Name:
                    stack.append(node.target)
                continue
            if type(node) is ast.Expr:
                stack.append(node.value)
                continue
            if type(node) is ast.Return:
                if node.value is not None:
                    stack.append(node.value)
                continue
            if type(node) is ast.BinOp:
                stack.append(node.right)
                stack.append(node.left)
                continue
            if type(node) is ast.UnaryOp:
                stack.append(node.operand)
                continue
            if type(node) is ast.Compare:
                stack.extend(node.comparators)
                stack.append(node.left)
                continue
            if type(node) is ast.BoolOp:
                stack.extend(node.values)
                continue
            if type(node) is ast.IfExp:
                stack.append(node.orelse)
                stack.append(node.body)
                stack.append(node.test)
                continue
            if type(node) is ast.If:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.test)
                continue
            if type(node) is ast.While:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.test)
                continue
            if type(node) is ast.For:
                stack.extend(reversed(node.orelse))
                stack.extend(reversed(node.body))
                stack.append(node.iter)
                if type(node.target) is not ast.Name:
                    stack.append(node.target)
                continue
            if type(node) is ast.Attribute:
                stack.append(node.value)
                continue
            if type(node) is ast.Subscript:
                stack.append(node.slice)
                stack.append(node.value)
                continue
            if type(node) is ast.JoinedStr:
                stack.extend(node.values)
                continue
            if type(node) is ast.FormattedValue:
                if node.format_spec is not None:
                    stack.append(node.format_spec)
                stack.append(node.value)
                continue
            if type(node) is ast.Tuple or type(node) is ast.List:
                stack.extend(node.elts)
                continue
            if type(node) is ast.Import or type(node) is ast.ImportFrom or type(node) is ast.ClassDef:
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
                assert isinstance(call.func, ast.Name)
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
            folded = fold_constants(tree, self.filename, constant_registry=self.constant_registry)
            assert isinstance(folded, ast.Module)
            tree = folded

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


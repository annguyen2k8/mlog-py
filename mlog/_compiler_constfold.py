"""Internal compiler constants, AST literal helpers, and ConstantFolder."""

import ast
import math
import re
from typing import Any

from .constants import DefineValue, NamedConstantRegistry
from .errors import CompileError
from .parser import MATH_CONSTANTS, get_loc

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


def _constant_truthiness(node: ast.AST) -> bool | None:
    """Return compile-time Mindustry truthiness (True/False) if provably pure, else None.

    Mindustry treats all string values (including "") as truthy ("" != 0),
    so strings always return None here to defer to runtime evaluation and
    avoid applying Python string truthiness rules. Non-finite floats (NaN/Inf)
    also return None because Mindustry does not support non-finite literals.
    """
    ok, val = _extract_const_val(node)
    if ok:
        if type(val) is bool:
            return val is True
        if type(val) is int:
            return val != 0
        if isinstance(val, float):
            if math.isnan(val) or math.isinf(val):
                return None
            return val != 0.0
        if val is None:
            return False
        # Strings (including "") are truthy in Mindustry; defer to runtime.
        return None

    if type(node) is ast.UnaryOp and type(node.op) is ast.Not:
        inner = _constant_truthiness(node.operand)
        return None if inner is None else (not inner)

    if type(node) is ast.BoolOp:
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
    if type(node) is ast.Constant:
        return type(node.value) is float
    if type(node) is ast.UnaryOp:
        op_t = type(node.op)
        if op_t is ast.USub or op_t is ast.UAdd:
            operand = node.operand
            return type(operand) is ast.Constant and type(operand.value) is float
    return False


def _get_literal_int(node: ast.AST) -> int | None:
    """Extract integer value if node is a literal integer or negated literal integer."""
    if type(node) is ast.Constant:
        val = node.value
        return val if type(val) is int else None
    if type(node) is ast.UnaryOp:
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
    static_start: int | None,
    static_stop: int | None,
    static_step: int | None,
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


_CF_SKIP_STMT_TYPES = frozenset({
    ast.Pass,
    ast.Break,
    ast.Continue,
    ast.Import,
    ast.ImportFrom,
    ast.ClassDef,
})


def _make_const_node(value: Any, src_node: ast.AST) -> ast.Constant:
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

    def __init__(
        self,
        filename: str = "<stdin>",
        constant_registry: NamedConstantRegistry | None = None,
        defines: dict[str, DefineValue] | None = None,
        math_module_aliases: set[str] | None = None,
        math_const_aliases: dict[str, str] | None = None,
    ):
        super().__init__()
        self.filename = filename
        self.constant_registry = constant_registry
        self.defines: dict[str, DefineValue] = dict(defines) if defines else {}
        self.math_module_aliases: set[str] = set(math_module_aliases) if math_module_aliases else set()
        self.math_const_aliases: dict[str, str] = dict(math_const_aliases) if math_const_aliases else {}
        self._shadowed_names: set[str] = set()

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
            prev_shadowed = self._shadowed_names
            param_names = {arg.arg for arg in stmt.args.args}  # type: ignore[attr-defined]
            self._shadowed_names = prev_shadowed | param_names
            try:
                self._fold_stmts(stmt.body)  # type: ignore[attr-defined]
            finally:
                self._shadowed_names = prev_shadowed
            return stmt
        return self.generic_visit(stmt)  # type: ignore[return-value]

    def _fold_expr(self, node: ast.expr) -> ast.expr:
        t = type(node)
        if t is ast.Constant:
            return node
        if t is ast.Name:
            nid = node.id  # type: ignore[attr-defined]
            if nid not in self._shadowed_names:
                if self.defines and nid in self.defines:
                    return _make_const_node(self.defines[nid], node)
                if self.math_const_aliases and nid in self.math_const_aliases:
                    return _make_const_node(MATH_CONSTANTS[self.math_const_aliases[nid]], node)
            return node
        if t is ast.Tuple:
            elts = node.elts  # type: ignore[attr-defined]
            for i, elt in enumerate(elts):
                elts[i] = self._fold_expr(elt)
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
            if (
                type(node.func) is ast.Name  # type: ignore[attr-defined]
                and node.func.id == "abs"  # type: ignore[attr-defined]
                and len(args) == 1
                and not node.keywords  # type: ignore[attr-defined]
            ):
                ok_abs, abs_v = _extract_const_val(args[0])
                if ok_abs and isinstance(abs_v, (int, float)) and not isinstance(abs_v, bool):
                    if isinstance(abs_v, int) and abs_v != MIN_INT64 and MIN_SAFE_INT <= abs_v <= MAX_SAFE_INT:
                        return _make_const_node(abs(abs_v), node)
                    if isinstance(abs_v, float) and not (math.isnan(abs_v) or math.isinf(abs_v)):
                        return _make_const_node(abs(abs_v), node)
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
        if type(node.value) is ast.Name:
            ns = node.value.id
            if (
                self.constant_registry is not None
                and self.constant_registry.has_namespace(ns)
            ):
                val = self.constant_registry.get_value(ns, node.attr)
                if val is not None:
                    const_node = _make_const_node(val, node)
                    if self.constant_registry.is_intflag(ns):
                        const_node._from_intflag = True  # type: ignore[attr-defined]
                    return const_node
            if self.math_module_aliases and ns in self.math_module_aliases and node.attr in MATH_CONSTANTS:
                return _make_const_node(MATH_CONSTANTS[node.attr], node)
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
        elif op_t is ast.Invert:
            if (
                type(node.operand) is ast.Constant
                and type(node.operand.value) is int
                and getattr(node.operand, "_from_intflag", False)
            ):
                inv_val = ~node.operand.value
                if MIN_SAFE_INT <= inv_val <= MAX_SAFE_INT:
                    const_node = _make_const_node(inv_val, node)
                    const_node._from_intflag = True  # type: ignore[attr-defined]
                    return const_node
        elif op_t is ast.Not:
            ok, not_val = _extract_const_val(node.operand)
            # Mindustry strings are non-null objects and always truthy when compared with 0.
            # Only fold 'not' on finite numeric, boolean, and None literals to prevent truthiness divergence.
            if ok:
                if isinstance(not_val, bool) or not_val is None:
                    return _make_const_node(not not_val, node)
                if isinstance(not_val, int):
                    return _make_const_node(not not_val, node)
                if isinstance(not_val, float) and not (math.isnan(not_val) or math.isinf(not_val)):
                    return _make_const_node(not not_val, node)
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

        res: int | float | str | None = None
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
            const_node = _make_const_node(res, node)
            if (
                op_t in (ast.BitOr, ast.BitAnd, ast.BitXor)
                and (
                    getattr(node.left, "_from_intflag", False)
                    or getattr(node.right, "_from_intflag", False)
                )
            ):
                const_node._from_intflag = True  # type: ignore[attr-defined]
            return const_node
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
                    lhs: Any = v1
                    rhs: Any = v2
                    if op_t is ast.Eq: res = (lhs == rhs)
                    elif op_t is ast.NotEq: res = (lhs != rhs)
                    elif op_t is ast.Lt: res = (lhs < rhs)
                    elif op_t is ast.LtE: res = (lhs <= rhs)
                    elif op_t is ast.Gt: res = (lhs > rhs)
                    elif op_t is ast.GtE: res = (lhs >= rhs)
                    elif op_t is ast.Is: res = (lhs is rhs)
                    elif op_t is ast.IsNot: res = (lhs is not rhs)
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
            for val_item in vals[1:]:
                if not res:
                    break
                res = val_item
            return _make_const_node(res, node)
        if op_t is ast.Or:
            res = vals[0]
            for val_item in vals[1:]:
                if res:
                    break
                res = val_item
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
    constant_registry: NamedConstantRegistry | None = None,
    defines: dict[str, DefineValue] | None = None,
    math_module_aliases: set[str] | None = None,
    math_const_aliases: dict[str, str] | None = None,
) -> ast.AST:
    """Fold pure compile-time constant expressions in an AST."""
    return ConstantFolder(
        filename,
        constant_registry=constant_registry,
        defines=defines,
        math_module_aliases=math_module_aliases,
        math_const_aliases=math_const_aliases,
    ).visit(tree)

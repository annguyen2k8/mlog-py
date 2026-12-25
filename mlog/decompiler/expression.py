"""Expression Intermediate Representation (IR) for Mindustry Logic decompiler.

Represents expressions (Constant, Variable, Unary, Binary, Call, Unknown) with
exact operator precedence and minimal parenthesization rules.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

# Operator Precedence Hierarchy (higher number = tighter binding)
PREC_ATOMIC = 100       # Literals, Variables
PREC_CALL = 90          # Call expressions: f(x)
PREC_UNARY = 80         # Unary ops: -, ~, not
PREC_EXPONENT = 70      # Exponent: **
PREC_MULTIPLICATIVE = 60 # *, /, //, %
PREC_ADDITIVE = 50      # +, -
PREC_SHIFT = 45         # <<, >>
PREC_BIT_AND = 40       # &
PREC_BIT_XOR = 35       # ^
PREC_BIT_OR = 30        # |
PREC_COMPARISON = 25    # ==, !=, <, <=, >, >=, is
PREC_LOGICAL_NOT = 20   # not
PREC_LOGICAL_AND = 15   # and
PREC_LOGICAL_OR = 10    # or
PREC_TERNARY = 5        # a if cond else b
PREC_MIN = 0            # Unknown / lowest

BINARY_OP_PRECEDENCE = {
    "**": PREC_EXPONENT,
    "*": PREC_MULTIPLICATIVE,
    "/": PREC_MULTIPLICATIVE,
    "//": PREC_MULTIPLICATIVE,
    "%": PREC_MULTIPLICATIVE,
    "+": PREC_ADDITIVE,
    "-": PREC_ADDITIVE,
    "<<": PREC_SHIFT,
    ">>": PREC_SHIFT,
    "&": PREC_BIT_AND,
    "^": PREC_BIT_XOR,
    "|": PREC_BIT_OR,
    "==": PREC_COMPARISON,
    "!=": PREC_COMPARISON,
    "<": PREC_COMPARISON,
    "<=": PREC_COMPARISON,
    ">": PREC_COMPARISON,
    ">=": PREC_COMPARISON,
    "is": PREC_COMPARISON,
    "is not": PREC_COMPARISON,
    "and": PREC_LOGICAL_AND,
    "or": PREC_LOGICAL_OR,
}

MLOG_TO_PY_BINARY_OPS = {
    "add": "+",
    "sub": "-",
    "mul": "*",
    "div": "/",
    "idiv": "//",
    "emod": "%",
    "pow": "**",
    "shl": "<<",
    "shr": ">>",
    "or": "|",
    "and": "&",
    "xor": "^",
    "equal": "==",
    "notEqual": "!=",
    "lessThan": "<",
    "lessThanEq": "<=",
    "greaterThan": ">",
    "greaterThanEq": ">=",
    "strictEqual": "is",

}


def unescape_mlog_string(token: str) -> str:
    """Unescape an MLOG string literal token (strips outer quotes if present)."""
    inner = (
        token[1:-1]
        if (len(token) >= 2 and token.startswith('"') and token.endswith('"'))
        else token
    )
    if "\\" not in inner:
        return inner
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == '"':
                out.append('"')
                i += 2
                continue
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


class Expr(ABC):
    """Base class for all expression nodes."""

    @property
    @abstractmethod
    def precedence(self) -> int:
        """Operator precedence level."""

    @property
    @abstractmethod
    def is_constant(self) -> bool:
        """True if the expression is a compile-time constant."""

    @property
    @abstractmethod
    def variables_used(self) -> set[str]:
        """Set of variable names referenced in this expression."""

    @property
    def has_side_effects(self) -> bool:
        """True if evaluating this expression may cause side effects."""
        return False

    @abstractmethod
    def to_python(self) -> str:
        """Render the expression as valid Python source code."""

    def __str__(self) -> str:
        return self.to_python()


@dataclass(frozen=True)
class ConstantExpr(Expr):
    """Represents a literal constant (int, float, str, bool, None)."""
    value: Any
    raw_str: str = ""

    @property
    def precedence(self) -> int:
        return PREC_ATOMIC

    @property
    def is_constant(self) -> bool:
        return True

    @property
    def variables_used(self) -> set[str]:
        return set()

    def to_python(self) -> str:
        if isinstance(self.value, bool):
            return "True" if self.value else "False"
        if self.value is None:
            return "None"
        if isinstance(self.value, (int, float)):
            return str(self.value)
        if isinstance(self.value, str):
            # A quoted string literal beginning with '@' is a string object; keep
            # it as a Python string. A bare '@' token is a Mindustry register or
            # property and must be emitted through raw() so it stays a bare operand.
            is_quoted_literal = self.raw_str.startswith('"') and self.raw_str.endswith('"')
            if self.value.startswith("@") and not is_quoted_literal:
                from .content_resolver import (
                    is_content_aware_render,
                    resolve_content_token_expr,
                )

                if is_content_aware_render():
                    resolved = resolve_content_token_expr(self.value)
                    if resolved is not None:
                        return resolved
                return f'raw("{self.value}")'
            if self.value.startswith("@"):
                return repr(self.value)
            # Normal string literal with canonical double quotes
            escaped = self.value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            return f'"{escaped}"'
        return str(self.value)


@dataclass(frozen=True)
class VariableExpr(Expr):
    """Represents a variable identifier."""
    name: str

    @property
    def precedence(self) -> int:
        return PREC_ATOMIC

    @property
    def is_constant(self) -> bool:
        return False

    @property
    def variables_used(self) -> set[str]:
        return {self.name}

    def to_python(self) -> str:
        from .content_resolver import (
            is_content_aware_render,
            resolve_registry_var_to_content_expr,
        )

        if is_content_aware_render():
            resolved = resolve_registry_var_to_content_expr(self.name)
            if resolved is not None:
                return resolved
        return self.name


@dataclass(frozen=True)
class UnaryExpr(Expr):
    """Represents a unary operation (e.g., -x, ~x, not x)."""
    op: str
    operand: Expr

    @property
    def precedence(self) -> int:
        if self.op == "not":
            return PREC_LOGICAL_NOT
        return PREC_UNARY

    @property
    def is_constant(self) -> bool:
        return self.operand.is_constant

    @property
    def variables_used(self) -> set[str]:
        return self.operand.variables_used

    @property
    def has_side_effects(self) -> bool:
        return self.operand.has_side_effects

    def to_python(self) -> str:
        inner = self.operand.to_python()
        if self.operand.precedence < self.precedence:
            inner = f"({inner})"
        if self.op.isalpha():
            return f"{self.op} {inner}"
        return f"{self.op}{inner}"


_COMPARISON_OPS = frozenset({"==", "!=", "<", "<=", ">", ">=", "is", "is not"})


@dataclass(frozen=True)
class BinaryExpr(Expr):
    """Represents a binary operation (e.g., a + b, x * y, a == b)."""
    op: str
    left: Expr
    right: Expr

    @property
    def precedence(self) -> int:
        return BINARY_OP_PRECEDENCE.get(self.op, PREC_MIN)

    @property
    def is_constant(self) -> bool:
        return self.left.is_constant and self.right.is_constant

    @property
    def variables_used(self) -> set[str]:
        return self.left.variables_used | self.right.variables_used

    @property
    def has_side_effects(self) -> bool:
        return self.left.has_side_effects or self.right.has_side_effects

    def to_python(self) -> str:
        # Left operand: parenthesize if strictly lower precedence, if '**' over
        # unary op (in Python -x ** 2 means -(x ** 2)), or if nested inside a
        # comparison (Python chains unparenthesized comparisons).
        left_str = self.left.to_python()
        is_neg_const_left = (
            isinstance(self.left, ConstantExpr)
            and isinstance(self.left.value, (int, float))
            and not isinstance(self.left.value, bool)
            and (self.left.value < 0 or self.left.raw_str.startswith("-"))
        )
        if (
            self.left.precedence < self.precedence
            or (self.op == "**" and (self.left.precedence == self.precedence or isinstance(self.left, UnaryExpr) or is_neg_const_left))
            or (self.op in _COMPARISON_OPS and self.left.precedence <= self.precedence)
        ):
            left_str = f"({left_str})"

        # Right operand: parenthesize if lower precedence, or equal precedence
        # for non-associative ops and chained comparison operators.
        right_str = self.right.to_python()
        if self.right.precedence < self.precedence or (
            self.right.precedence == self.precedence
            and (
                self.op in ("-", "/", "//", "%", "**", "<<", ">>")
                or self.op in _COMPARISON_OPS
            )
        ):
            right_str = f"({right_str})"

        return f"{left_str} {self.op} {right_str}"


@dataclass(frozen=True)
class CallExpr(Expr):
    """Represents a function or intrinsic invocation (e.g. op('max', a, b), wait(0.5))."""
    func: str
    args: list[Expr] = field(default_factory=list)

    @property
    def precedence(self) -> int:
        return PREC_CALL

    @property
    def is_constant(self) -> bool:
        return False

    @property
    def variables_used(self) -> set[str]:
        vars_set = set()
        for a in self.args:
            vars_set.update(a.variables_used)
        return vars_set

    @property
    def has_side_effects(self) -> bool:
        # Pure arithmetic calls have no side effects, other calls might
        if self.func in ("min", "max", "packcolor"):
            return False
        if self.func == "op" and len(self.args) >= 1:
            first = self.args[0]
            if isinstance(first, ConstantExpr) and first.value in ("max", "min", "abs", "floor", "ceil", "round", "sqrt", "mod", "emod"):
                return False
        return True

    def to_python(self) -> str:
        from .content_resolver import (
            allowed_content_types_for_call_arg,
            is_content_aware_render,
            resolve_content_token_expr,
        )

        if not is_content_aware_render():
            args_str = ", ".join(a.to_python() for a in self.args)
            return f"{self.func}({args_str})"

        rendered_args = []
        total = len(self.args)
        for idx, arg in enumerate(self.args):
            if isinstance(arg, ConstantExpr) and isinstance(arg.value, str):
                is_quoted = arg.raw_str.startswith('"') and arg.raw_str.endswith('"')
                if arg.value.startswith("@") and not is_quoted:
                    allowed = allowed_content_types_for_call_arg(self.func, idx, total)
                    resolved = resolve_content_token_expr(arg.value, allowed_types=allowed)
                    if resolved is not None:
                        rendered_args.append(resolved)
                        continue
            rendered_args.append(arg.to_python())
        return f"{self.func}({', '.join(rendered_args)})"


@dataclass(frozen=True)
class FormattedStringExpr(Expr):
    """Represents a Python f-string literal expression, e.g. f'Count: {x}'."""
    parts: list[Any]  # List of str (literal text) or Expr (formatted expression)

    @property
    def precedence(self) -> int:
        return PREC_ATOMIC

    @property
    def is_constant(self) -> bool:
        return False

    @property
    def variables_used(self) -> set[str]:
        vars_set: set[str] = set()
        for p in self.parts:
            if isinstance(p, Expr):
                vars_set.update(p.variables_used)
        return vars_set

    @property
    def has_side_effects(self) -> bool:
        for p in self.parts:
            if isinstance(p, Expr) and p.has_side_effects:
                return True
        return False

    def to_python(self) -> str:
        inner_parts = []
        for p in self.parts:
            if isinstance(p, str):
                escaped = p.replace("{", "{{").replace("}", "}}")
                escaped = (
                    escaped.replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("\n", "\\n")
                )
                inner_parts.append(escaped)
            elif isinstance(p, Expr):
                inner_parts.append(f"{{{p.to_python()}}}")
            else:
                inner_parts.append(str(p))
        return f'f"{"".join(inner_parts)}"'


@dataclass(frozen=True)
class IfExpExpr(Expr):
    """Represents a Python ternary expression: body if test else orelse."""
    test: Expr
    body: Expr
    orelse: Expr

    @property
    def precedence(self) -> int:
        return PREC_TERNARY

    @property
    def is_constant(self) -> bool:
        return self.test.is_constant and self.body.is_constant and self.orelse.is_constant

    @property
    def variables_used(self) -> set[str]:
        return self.test.variables_used | self.body.variables_used | self.orelse.variables_used

    @property
    def has_side_effects(self) -> bool:
        return self.test.has_side_effects or self.body.has_side_effects or self.orelse.has_side_effects

    def to_python(self) -> str:
        body_str = self.body.to_python()
        if self.body.precedence <= self.precedence:
            body_str = f"({body_str})"

        test_str = self.test.to_python()
        if self.test.precedence <= self.precedence:
            test_str = f"({test_str})"

        orelse_str = self.orelse.to_python()
        if self.orelse.precedence < self.precedence:
            orelse_str = f"({orelse_str})"

        return f"{body_str} if {test_str} else {orelse_str}"


@dataclass(frozen=True)
class UnknownExpr(Expr):
    """Fallback representation for unparsed or unrecognized expressions."""
    raw_text: str

    @property
    def precedence(self) -> int:
        return PREC_MIN

    @property
    def is_constant(self) -> bool:
        return False

    @property
    def variables_used(self) -> set[str]:
        return set()

    def to_python(self) -> str:
        return self.raw_text


def parse_operand_to_expr(token: str) -> Expr:
    """Parse a single mlog token string into a ConstantExpr or VariableExpr."""
    if token == "true":
        return ConstantExpr(value=True, raw_str=token)
    if token == "false":
        return ConstantExpr(value=False, raw_str=token)
    if token == "null":
        return ConstantExpr(value=None, raw_str=token)

    # String literal in quotes
    if token.startswith('"') and token.endswith('"'):
        return ConstantExpr(value=unescape_mlog_string(token), raw_str=token)

    from .semantics import parse_mlog_float, parse_mlog_int

    # Integer (within signed 64-bit Mindustry/compiler literal bounds)
    int_val = parse_mlog_int(token)
    if int_val is not None:
        return ConstantExpr(value=int_val, raw_str=token)
    if token.isdigit() or (token.startswith("-") and token[1:].isdigit()):
        return CallExpr("raw", [ConstantExpr(value=token, raw_str=f'"{token}"')])

    # Finite floating point (rejects Python-only 'inf', 'nan', '1_000', '1e999')
    float_val = parse_mlog_float(token)
    if float_val is not None:
        return ConstantExpr(value=float_val, raw_str=token)

    # Mindustry builtin constant token like @unit, @time
    if token.startswith("@"):
        return ConstantExpr(value=token, raw_str=token)

    import keyword
    if keyword.iskeyword(token) or token in ("None", "True", "False") or not token.isidentifier():
        return CallExpr("raw", [ConstantExpr(value=token, raw_str=f'"{token}"')])

    # Valid identifier
    return VariableExpr(name=token)

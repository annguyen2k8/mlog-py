"""Named constants, IntEnum/IntFlag registry, and -D compile-time defines for mlog-py.

Provides a clean, independent symbol table for compile-time named constants,
resolving user-defined IntEnums, IntFlags (including auto() powers of two), and
CLI/API -D KEY=VAL flags into literal values with zero runtime overhead.
"""

from __future__ import annotations

import ast
import keyword
import math
from typing import Any

from .errors import CompileError, SourceLocation
from .parser import get_loc

MIN_INT64 = -9223372036854775808
MAX_INT64 = 9223372036854775807

DefineValue = int | float | bool | str | None


class NamedConstantRegistry:
    """Independent symbol registry for compile-time named constants and namespaces.

    Stores constant namespaces (such as IntEnum and IntFlag classes) and resolves
    member names to static scalar values during AST validation and compilation.
    """

    def __init__(self) -> None:
        # namespace_name -> {member_name: value}
        self._namespaces: dict[str, dict[str, int]] = {}
        # namespace_name -> SourceLocation
        self._locations: dict[str, SourceLocation] = {}
        # namespace names declared via IntFlag (eligible for compile-time ~ folding)
        self._intflag_namespaces: set[str] = set()

    def register_namespace(
        self,
        name: str,
        members: dict[str, int],
        loc: SourceLocation | None = None,
        *,
        is_flag: bool = False,
    ) -> None:
        """Register a new named constant namespace with its members."""
        self._namespaces[name] = dict(members)
        if loc is not None:
            self._locations[name] = loc
        if is_flag:
            self._intflag_namespaces.add(name)
        else:
            self._intflag_namespaces.discard(name)

    def has_namespace(self, name: str) -> bool:
        """Check if a namespace is registered."""
        return name in self._namespaces

    def is_intflag(self, name: str) -> bool:
        """Return True if ``name`` was declared as an ``IntFlag`` namespace."""
        return name in self._intflag_namespaces

    def has_member(self, namespace: str, member: str) -> bool:
        """Check if a namespace contains a specific member."""
        ns = self._namespaces.get(namespace)
        return ns is not None and member in ns

    def get_value(self, namespace: str, member: str) -> int | None:
        """Get the integer value for a namespace member, or None if not found."""
        ns = self._namespaces.get(namespace)
        if ns is None:
            return None
        return ns.get(member)

    def get_members(self, namespace: str) -> dict[str, int]:
        """Get all members of a namespace."""
        return dict(self._namespaces.get(namespace, {}))

    @property
    def namespaces(self) -> set[str]:
        """Get the set of all registered namespace names."""
        return set(self._namespaces.keys())

    def get_location(self, namespace: str) -> SourceLocation | None:
        """Get the source location where the namespace was defined."""
        return self._locations.get(namespace)


def _is_auto_call(node: ast.AST) -> bool:
    """Return True if ``node`` is a call to ``auto(...)`` or ``enum.auto(...)``."""
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if isinstance(fn, ast.Name) and fn.id == "auto":
        return True
    return (
        isinstance(fn, ast.Attribute)
        and isinstance(fn.value, ast.Name)
        and fn.value.id == "enum"
        and fn.attr == "auto"
    )


def _next_auto_value(
    known_members: dict[str, int],
    *,
    is_flag: bool,
    loc: SourceLocation,
) -> int:
    """Compute the next ``auto()`` integer value matching Python stdlib IntEnum / IntFlag."""
    if is_flag:
        high_bit = max((v.bit_length() for v in known_members.values() if v > 0), default=0)
        if high_bit >= 63:
            raise CompileError(
                f"IntFlag auto() bit shift (1 << {high_bit}) exceeds signed 64-bit integer range",
                loc,
            )
        return 1 << high_bit
    next_val = (max(known_members.values()) + 1) if known_members else 1
    if next_val < MIN_INT64 or next_val > MAX_INT64:
        raise CompileError(
            f"IntEnum auto() value {next_val} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
            loc,
        )
    return next_val


def eval_const_int_expr(
    node: ast.AST,
    known_members: dict[str, int],
    filename: str,
    *,
    is_flag: bool = False,
    registry: NamedConstantRegistry | None = None,
) -> int:
    """Evaluate an AST expression as a compile-time static integer constant.

    Supports:
    - Literal integers (excluding booleans)
    - ``auto()`` / ``enum.auto()`` (powers of two for IntFlag, sequential for IntEnum)
    - Unary operators (+, -, ~)
    - Binary bitwise, arithmetic, and power operators with bounds checking
    - References to previously defined members in the same enum or earlier enums

    Raises:
        CompileError: If the expression is dynamic, non-integer, divides by zero,
                     or exceeds 64-bit integer limits.
    """
    loc = get_loc(node, filename)
    kind_label = "IntFlag" if is_flag else "IntEnum"

    if _is_auto_call(node):
        assert isinstance(node, ast.Call)
        if node.args or node.keywords:
            raise CompileError(f"auto() takes no arguments in {kind_label} member definition", loc)
        return _next_auto_value(known_members, is_flag=is_flag, loc=loc)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            raise CompileError(
                f"{kind_label} member value must be an integer, got bool ('{node.value}')",
                loc,
            )
        if isinstance(node.value, int):
            val = node.value
            if val < MIN_INT64 or val > MAX_INT64:
                raise CompileError(
                    f"integer literal {val} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                    loc,
                )
            return val
        raise CompileError(
            f"{kind_label} member value must be an integer, got {type(node.value).__name__}",
            loc,
        )

    if isinstance(node, ast.UnaryOp):
        operand_val = eval_const_int_expr(
            node.operand, known_members, filename, is_flag=is_flag, registry=registry
        )
        if isinstance(node.op, ast.UAdd):
            res = operand_val
        elif isinstance(node.op, ast.USub):
            res = -operand_val
        elif isinstance(node.op, ast.Invert):
            res = ~operand_val
        else:
            raise CompileError(
                f"unsupported unary operator '{type(node.op).__name__}' in {kind_label} member definition",
                loc,
            )
        if res < MIN_INT64 or res > MAX_INT64:
            raise CompileError(
                f"integer value {res} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                loc,
            )
        return res

    if isinstance(node, ast.BinOp):
        left_val = eval_const_int_expr(
            node.left, known_members, filename, is_flag=is_flag, registry=registry
        )
        right_val = eval_const_int_expr(
            node.right, known_members, filename, is_flag=is_flag, registry=registry
        )

        if isinstance(node.op, ast.Add):
            res = left_val + right_val
        elif isinstance(node.op, ast.Sub):
            res = left_val - right_val
        elif isinstance(node.op, ast.Mult):
            res = left_val * right_val
        elif isinstance(node.op, ast.FloorDiv):
            if right_val == 0:
                raise CompileError(f"division by zero in {kind_label} member definition", loc)
            res = left_val // right_val
        elif isinstance(node.op, ast.Mod):
            if right_val == 0:
                raise CompileError(f"modulo by zero in {kind_label} member definition", loc)
            res = left_val % right_val
        elif isinstance(node.op, ast.Pow):
            if right_val < 0 or right_val > 62:
                raise CompileError(
                    f"exponent {right_val} outside safe integer range [0, 62] in {kind_label} member definition",
                    loc,
                )
            res = left_val ** right_val
        elif isinstance(node.op, ast.LShift):
            if right_val < 0 or right_val > 63:
                raise CompileError(
                    f"shift count {right_val} outside safe range [0, 63] in {kind_label} member definition",
                    loc,
                )
            res = left_val << right_val
        elif isinstance(node.op, ast.RShift):
            if right_val < 0 or right_val > 63:
                raise CompileError(
                    f"shift count {right_val} outside safe range [0, 63] in {kind_label} member definition",
                    loc,
                )
            res = left_val >> right_val
        elif isinstance(node.op, ast.BitOr):
            res = left_val | right_val
        elif isinstance(node.op, ast.BitAnd):
            res = left_val & right_val
        elif isinstance(node.op, ast.BitXor):
            res = left_val ^ right_val
        else:
            raise CompileError(
                f"unsupported binary operator '{type(node.op).__name__}' in {kind_label} member definition",
                loc,
            )

        if res < MIN_INT64 or res > MAX_INT64:
            raise CompileError(
                f"integer value {res} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]",
                loc,
            )
        return res

    if isinstance(node, ast.Name):
        if node.id in known_members:
            return known_members[node.id]
        raise CompileError(
            f"unknown identifier '{node.id}' in {kind_label} member definition (only earlier members of the same enum can be referenced)",
            loc,
        )

    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and registry is not None
        and registry.has_namespace(node.value.id)
    ):
        ext_val = registry.get_value(node.value.id, node.attr)
        if ext_val is not None:
            return ext_val
        raise CompileError(
            f"enum '{node.value.id}' has no member '{node.attr}'",
            loc,
        )

    raise CompileError(
        f"{kind_label} member value must be a static integer expression, got {type(node).__name__}",
        loc,
    )


def extract_int_enums(
    tree: ast.Module,
    filename: str,
    registry: NamedConstantRegistry | None = None,
) -> NamedConstantRegistry:
    """Scan top-level ClassDefs in an AST Module and register valid IntEnum and IntFlag definitions."""
    if registry is None:
        registry = NamedConstantRegistry()

    from .mlog_registry import ENUM_CLASS_TO_REGISTRY

    for stmt in tree.body:
        if not isinstance(stmt, ast.ClassDef):
            continue

        loc = get_loc(stmt, filename)

        # 1. Base class validation: must inherit from IntEnum, IntFlag, enum.IntEnum, or enum.IntFlag
        if not stmt.bases:
            raise CompileError(
                f"unsupported Python feature: class definition (class '{stmt.name}' must inherit from 'IntEnum' or 'IntFlag')",
                loc,
            )
        if len(stmt.bases) != 1:
            raise CompileError(
                f"multiple inheritance is not supported: enum '{stmt.name}' must inherit only from 'IntEnum' or 'IntFlag'",
                loc,
            )

        base = stmt.bases[0]
        base_name: str | None = None
        if isinstance(base, ast.Name) and base.id in ("IntEnum", "IntFlag"):
            base_name = base.id
        elif (
            isinstance(base, ast.Attribute)
            and isinstance(base.value, ast.Name)
            and base.value.id == "enum"
            and base.attr in ("IntEnum", "IntFlag")
        ):
            base_name = base.attr

        if base_name is None:
            base_repr = (
                base.id
                if isinstance(base, ast.Name)
                else (
                    f"{base.value.id}.{base.attr}"
                    if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name)
                    else type(base).__name__
                )
            )
            raise CompileError(
                f"unsupported Python feature: class definition (unsupported base class '{base_repr}' for enum '{stmt.name}': only 'IntEnum' and 'IntFlag' are supported)",
                loc,
            )

        is_flag = base_name == "IntFlag"
        kind_label = "IntFlag" if is_flag else "IntEnum"

        # 2. Decorators and keywords
        if stmt.decorator_list:
            raise CompileError(
                f"decorators are not supported on {kind_label} classes ('{stmt.name}')",
                loc,
            )
        if stmt.keywords:
            raise CompileError(
                f"keyword arguments are not supported in class definitions ('{stmt.name}')",
                loc,
            )

        # 3. Name collision checks
        if registry.has_namespace(stmt.name):
            raise CompileError(
                f"duplicate definition of enum '{stmt.name}'",
                loc,
            )
        if stmt.name in ENUM_CLASS_TO_REGISTRY or stmt.name in ("Vars", "draw", "ucontrol", "ulocate", "op", "math"):
            raise CompileError(
                f"enum name '{stmt.name}' conflicts with built-in Mindustry DSL name",
                loc,
            )

        # 4. Member validation
        members: dict[str, int] = {}
        for item in stmt.body:
            if isinstance(item, ast.Pass):
                continue
            if isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                # Docstring
                continue
            if isinstance(item, ast.FunctionDef):
                raise CompileError(
                    f"methods are not supported in {kind_label} '{stmt.name}'",
                    get_loc(item, filename),
                )
            if isinstance(item, ast.Assign):
                if len(item.targets) != 1 or not isinstance(item.targets[0], ast.Name):
                    raise CompileError(
                        f"enum member assignment in '{stmt.name}' must be a simple identifier",
                        get_loc(item, filename),
                    )
                member_name = item.targets[0].id
                if member_name in members:
                    raise CompileError(
                        f"duplicate member '{member_name}' in {kind_label} '{stmt.name}'",
                        get_loc(item.targets[0], filename),
                    )
                val = eval_const_int_expr(
                    item.value,
                    members,
                    filename,
                    is_flag=is_flag,
                    registry=registry,
                )
                members[member_name] = val
                continue

            raise CompileError(
                f"unsupported statement '{type(item).__name__}' in {kind_label} '{stmt.name}': only member assignments are supported",
                get_loc(item, filename),
            )

        registry.register_namespace(stmt.name, members, loc, is_flag=is_flag)

    return registry


def parse_define_arg(spec: str) -> tuple[str, DefineValue]:
    """Parse a CLI ``-D KEY=VAL`` / ``-D KEY`` flag into ``(key, value)``.

    Value parsing rules:
    - Bare ``KEY`` -> ``(KEY, True)``
    - ``true`` / ``True`` -> ``True``; ``false`` / ``False`` -> ``False``
    - ``none`` / ``None`` / ``null`` -> ``None``
    - Quoted string literal (``"..."`` or ``'...'``) -> unquoted ``str``
    - Integer (decimal, ``0x...``, ``0b...``, ``0o...``, optional leading ``+/-``) -> ``int``
    - Finite floating-point number -> ``float``
    - Any other non-empty token -> ``str``
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("define specification must be a non-empty string 'KEY=VAL' or 'KEY'")

    if "=" not in spec:
        key = spec.strip()
        _validate_define_key(key)
        return key, True

    key_part, val_part = spec.split("=", 1)
    key = key_part.strip()
    _validate_define_key(key)
    raw = val_part.strip()

    lowered = raw.lower()
    if lowered == "true":
        return key, True
    if lowered == "false":
        return key, False
    if lowered in ("none", "null"):
        return key, None

    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        try:
            lit = ast.literal_eval(raw)
            if isinstance(lit, str):
                return key, lit
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"invalid quoted string value for -D {key}: {raw!r}") from exc

    # Integer (base 0 supports 0x, 0b, 0o and decimal with optional sign)
    try:
        ival = int(raw, 0)
    except ValueError:
        ival = None
    if ival is not None:
        if ival < MIN_INT64 or ival > MAX_INT64:
            raise ValueError(
                f"integer value {ival} for -D {key} exceeds signed 64-bit integer range [{MIN_INT64}, {MAX_INT64}]"
            )
        return key, ival

    # Float
    try:
        fval = float(raw)
    except ValueError:
        fval = None
    if fval is not None:
        if math.isnan(fval) or math.isinf(fval):
            raise ValueError(f"non-finite float value {raw!r} is not supported for -D {key}")
        return key, fval

    return key, raw


def _validate_define_key(key: str) -> None:
    if not key or not key.isidentifier() or keyword.iskeyword(key):
        raise ValueError(f"invalid define identifier {key!r}: must be a valid non-keyword Python identifier")


def validate_defines(
    defines: dict[str, Any] | None,
    filename: str = "<stdin>",
) -> dict[str, DefineValue]:
    """Validate and copy a ``defines`` dict passed to ``compile_py`` / ``Compiler``."""
    if not defines:
        return {}
    if not isinstance(defines, dict):
        raise CompileError(
            f"defines must be a dict mapping identifier names to constant values, got {type(defines).__name__}",
            SourceLocation(filename=filename, line=1, col=1),
        )
    out: dict[str, DefineValue] = {}
    for key, val in defines.items():
        if not isinstance(key, str) or not key.isidentifier() or keyword.iskeyword(key):
            raise CompileError(
                f"invalid compile-time define key {key!r}: must be a valid non-keyword Python identifier",
                SourceLocation(filename=filename, line=1, col=1),
            )
        if isinstance(val, bool) or val is None or isinstance(val, str):
            out[key] = val
        elif isinstance(val, int):
            if val < MIN_INT64 or val > MAX_INT64:
                raise CompileError(
                    f"define '{key}' integer value {val} exceeds signed 64-bit integer range",
                    SourceLocation(filename=filename, line=1, col=1),
                )
            out[key] = val
        elif isinstance(val, float):
            if math.isnan(val) or math.isinf(val):
                raise CompileError(
                    f"define '{key}' float value must be finite, got {val!r}",
                    SourceLocation(filename=filename, line=1, col=1),
                )
            out[key] = val
        else:
            raise CompileError(
                f"define '{key}' must be int, float, bool, str, or None, got {type(val).__name__}",
                SourceLocation(filename=filename, line=1, col=1),
            )
    return out

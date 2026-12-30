"""Python AST parser and validator for the controlled Mindustry Logic subset."""

import ast
import difflib
import math
import re
from dataclasses import dataclass, field
from typing import NoReturn

from .arrays import IN_GAME_TYPE_TOKEN_NAMES
from .content import ContentDef, content as _mlog_content
from .errors import CompileError, SourceLocation
from .metadata import ALLOWED_INTRINSICS, MLOG_EXPORTS
from .mlog_registry import BUILTIN_VARIABLES_DATA, ENUM_CLASS_TO_REGISTRY

# Verified Python math.* subset lowered directly to native Mindustry op instructions (M5).
# Note: Mindustry trig ops (sin, cos, angle) operate in DEGREES natively.
MATH_FUNC_ARITIES: dict[str, tuple[int, ...]] = {
    "floor": (1,),
    "ceil": (1,),
    "sqrt": (1,),
    "sin": (1,),
    "cos": (1,),
    "atan2": (2,),
    "hypot": (2,),
    "log": (1, 2),
    "log10": (1,),
}

MATH_SUPPORTED_FUNCS: frozenset[str] = frozenset(MATH_FUNC_ARITIES.keys())

MATH_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}

CONTENT_COLLECTION_NAMES: tuple[str, ...] = (
    "items",
    "liquids",
    "blocks",
    "units",
    "status_effects",
    "weathers",
    "teams",
    "sectors",
    "planets",
    "unit_commands",
    "unit_stances",
)

CONTENT_MODULE_EXPORTS: set[str] = {
    "content",
    *CONTENT_COLLECTION_NAMES,
    "ContentType",
    "BlockCategory",
    "UnitCategory",
}


def resolve_content_attr_chain(
    node: ast.Attribute,
    content_aliases: set[str],
    collection_aliases: dict[str, str],
    filename: str = "<stdin>",
) -> tuple[str, str, ContentDef | None, str | None] | None:
    """Resolve a static ``mlog.content`` attribute chain.

    Returns ``(kind, collection_name, content_def, prop_name)`` where ``kind``
    is ``"collection"``, ``"def"``, or ``"prop"``, or ``None`` if *node* does
    not start with a known content root. Raises ``CompileError`` on invalid
    collection, member, or property names.
    """
    parts = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    parts.reverse()

    rest: list | None = None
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

    if not rest:
        return None

    loc = get_loc(node, filename)
    collection_name = rest[0]
    if collection_name not in CONTENT_COLLECTION_NAMES:
        matches = difflib.get_close_matches(collection_name, CONTENT_COLLECTION_NAMES, n=1)
        hint = f". Did you mean '{matches[0]}'?" if matches else ""
        raise CompileError(f"unknown content collection '{collection_name}'{hint}", loc)

    if len(rest) == 1:
        return ("collection", collection_name, None, None)

    coll = getattr(_mlog_content, collection_name)
    _BLOCK_SUBCATS = {
        "turret", "production", "distribution", "liquid", "power",
        "defense", "crafting", "units", "effect", "utility", "logic", "environment",
    }
    _UNIT_SUBCATS = {"ground", "air", "naval", "internal"}

    idx = 1
    subcoll = coll
    sub_label = collection_name
    if (
        (collection_name == "blocks" and rest[1] in _BLOCK_SUBCATS)
        or (collection_name == "units" and rest[1] in _UNIT_SUBCATS)
    ):
        subcoll = getattr(coll, rest[1])
        sub_label = f"{collection_name}.{rest[1]}"
        if len(rest) == 2:
            return ("collection", sub_label, None, None)
        idx = 2

    member_name = rest[idx]
    cdef = subcoll._by_attr.get(member_name) or subcoll._by_name.get(member_name)
    if cdef is None:
        candidates = list(subcoll._by_attr.keys())
        matches = difflib.get_close_matches(member_name, candidates, n=1)
        hint = f". Did you mean '{sub_label}.{matches[0]}'?" if matches else ""
        raise CompileError(f"unknown {sub_label} content '{member_name}'{hint}", loc)

    if len(rest) == idx + 1:
        return ("def", collection_name, cdef, None)

    if len(rest) == idx + 2:
        prop_name = rest[idx + 1]
        if prop_name.startswith("_") or not hasattr(cdef, prop_name):
            raise CompileError(
                f"unknown property '{prop_name}' on {cdef.content_type.value} '{cdef.name}'",
                loc,
            )
        val = getattr(cdef, prop_name)
        if val is not None and not isinstance(val, (str, int, float, bool)):
            raise CompileError(
                f"property '{prop_name}' on {cdef.content_type.value} '{cdef.name}' is not a compile-time scalar constant",
                loc,
            )
        return ("prop", collection_name, cdef, prop_name)

    raise CompileError("unsupported nested attribute access on content definition", loc)


# Mapping of ast node types to human-readable names for error reporting
UNSUPPORTED_NAMES = {
    ast.FunctionDef: "function definition",
    ast.AsyncFunctionDef: "async function definition",
    ast.ClassDef: "class definition",
    ast.Return: "return statement",
    ast.Delete: "del statement",
    ast.AnnAssign: "annotated assignment",
    ast.AsyncFor: "async for loop",
    ast.With: "with statement",
    ast.AsyncWith: "async with statement",
    ast.Raise: "raise statement",
    ast.Try: "try/except statement",
    ast.Assert: "assert statement",
    ast.Global: "global statement",
    ast.Nonlocal: "nonlocal statement",

    ast.Yield: "yield expression",
    ast.YieldFrom: "yield from expression",
    ast.Lambda: "lambda expression",
    ast.NamedExpr: "walrus operator (:=)",
    ast.Dict: "dict literal",
    ast.Set: "set literal",
    ast.List: "list literal",
    ast.Tuple: "tuple literal",
    ast.ListComp: "list comprehension",
    ast.SetComp: "set comprehension",
    ast.DictComp: "dict comprehension",
    ast.GeneratorExp: "generator expression",
    ast.Await: "await expression",
    ast.Starred: "starred expression (*args)",
    ast.Slice: "slice",
    ast.Match: "match statement",
    ast.TryStar: "try/except* statement",
}

UNSUPPORTED_HINTS = {
    ast.List: " (Mindustry processors have no heap; use Array('cell1', size, dtype=...) for hardware memory cells/banks instead)",
    ast.Dict: " (Mindustry processors have no heap memory or dynamic object collections)",
    ast.Set: " (Mindustry processors have no heap memory or dynamic collections)",
    ast.Lambda: " (use named function definitions 'def func(...):' instead)",
}

_ALLOWED_NODE_TYPES: frozenset[type] = frozenset({
    ast.Module,
    ast.Assign,
    ast.AugAssign,
    ast.Expr,
    ast.If,
    ast.While,
    ast.For,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.Import,
    ast.ImportFrom,
    ast.alias,
    ast.ClassDef,
    # Expressions
    ast.Constant,
    ast.Name,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.BoolOp,
    ast.Call,
    ast.Attribute,
    ast.Subscript,
    ast.IfExp,
    ast.JoinedStr,
    ast.FormattedValue,
    # Operators
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
    ast.Pow, ast.LShift, ast.RShift, ast.BitOr, ast.BitAnd, ast.BitXor,
    ast.USub, ast.UAdd, ast.Invert, ast.Not,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    ast.Is, ast.IsNot,
    ast.And, ast.Or,
    # Contexts
    ast.Load, ast.Store,
})

_ALLOWED_NODE_TYPES_WITH_FUNCS: frozenset[type] = _ALLOWED_NODE_TYPES | frozenset({
    ast.FunctionDef,
    ast.Return,
    ast.arguments,
    ast.arg,
})

_LEAF_NODE_TYPES: frozenset[type] = frozenset({
    ast.Break, ast.Continue, ast.Pass, ast.alias,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
    ast.Pow, ast.LShift, ast.RShift, ast.BitOr, ast.BitAnd, ast.BitXor,
    ast.USub, ast.UAdd, ast.Invert, ast.Not,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    ast.Is, ast.IsNot, ast.And, ast.Or,
    ast.Load, ast.Store,
})

_ALLOWED_AUGASSIGN_OPS: frozenset[type] = frozenset({
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
    ast.Pow, ast.LShift, ast.RShift, ast.BitOr, ast.BitAnd, ast.BitXor,
})
_ALLOWED_UNARYOP_TYPES: frozenset[type] = frozenset({
    ast.USub, ast.UAdd, ast.Invert, ast.Not,
})
_ALLOWED_CMPOP_TYPES: frozenset[type] = frozenset({
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Is, ast.IsNot,
})
_ALLOWED_BOOLOP_TYPES: frozenset[type] = frozenset({ast.And, ast.Or})
_ALLOWED_CTX_TYPES: frozenset[type] = frozenset({ast.Load, ast.Store})
_EXPR_DISPATCH_TYPES: frozenset[type] = frozenset({
    ast.Name, ast.Constant, ast.BinOp, ast.Compare, ast.Call, ast.Attribute,
    ast.BoolOp, ast.UnaryOp, ast.Subscript, ast.IfExp, ast.JoinedStr, ast.FormattedValue,
})
_STMT_DISPATCH_TYPES: frozenset[type] = frozenset({
    ast.Assign, ast.If, ast.Expr, ast.AugAssign, ast.While, ast.For,
    ast.Return, ast.Break, ast.Continue, ast.Pass,
    ast.FunctionDef, ast.Import, ast.ImportFrom, ast.ClassDef,
})

_BETA_EXPORTS: frozenset[str] = frozenset({"LocalArray", "BlockArray", "Array"})
_ARRAY_MEMBER_ATTRS: frozenset[str] = frozenset({"size", "capacity", "block", "fill", "dtype"})
_DRAW_METHODS: frozenset[str] = frozenset({
    "clear", "color", "col", "stroke", "line", "rect",
    "line_rect", "lineRect", "poly", "line_poly", "linePoly",
    "triangle", "image", "print", "translate", "scale", "rotate", "reset", "flush",
})
_CONTROL_METHODS: frozenset[str] = frozenset({"enabled", "shoot", "shootp", "config", "color"})
_UCONTROL_METHODS: frozenset[str] = frozenset({
    "idle", "stop", "move", "approach", "pathfind", "auto_pathfind", "autoPathfind",
    "boost", "target", "targetp", "item_drop", "itemDrop", "item_take", "itemTake",
    "pay_drop", "payDrop", "pay_take", "payTake", "pay_enter", "payEnter",
    "mine", "flag", "build", "deconstruct", "get_block", "getBlock", "within", "unbind",
})
_ULOCATE_METHODS: frozenset[str] = frozenset({"ore", "building", "spawn", "damaged"})
_OP_METHODS: frozenset[str] = frozenset({
    "abs", "sign", "log", "log10", "log_10", "floor", "ceil",
    "round", "sqrt", "rand", "sin", "cos", "tan", "asin", "acos", "atan",
    "add", "sub", "mul", "div", "idiv", "mod", "emod", "pow",
    "equal", "not_equal", "notEqual", "land", "less_than", "lessThan",
    "less_than_eq", "lessThanEq", "greater_than", "greaterThan",
    "greater_than_eq", "greaterThanEq", "strict_equal", "strictEqual",
    "shl", "shr", "ushr", "xor",
    "max", "min", "angle", "angle_diff", "angleDiff", "len", "length",
    "noise", "logn",
})
_CUTSCENE_METHODS: frozenset[str] = frozenset({
    "active", "pan", "zoom", "stop", "shake", "get_hud", "getHud", "set_hud", "setHud",
})
_SOUND_METHODS: frozenset[str] = frozenset({"play", "play_at", "playAt"})
_MUSIC_METHODS: frozenset[str] = frozenset({"play", "stop"})
_MARKER_METHODS: frozenset[str] = frozenset({
    "make", "remove", "world", "minimap", "light", "autoscale",
    "pos", "end_pos", "endPos", "draw_layer", "drawLayer", "color",
    "radius", "stroke", "outline", "rotation", "shape", "arc",
    "flush_text", "flushText", "font_size", "fontSize",
    "text_height", "textHeight", "text_align", "textAlign",
    "line_align", "lineAlign", "label_flags", "labelFlags",
    "texture", "texture_size", "textureSize", "posi", "uvi", "colori",
})
_STATUS_METHODS: frozenset[str] = frozenset({"apply", "clear"})
_FETCH_METHODS: frozenset[str] = frozenset({
    "unit", "unit_count", "unitCount",
    "player", "player_count", "playerCount",
    "core", "core_count", "coreCount",
    "build", "build_count", "buildCount",
})
_LOOKUP_METHODS: frozenset[str] = frozenset({"item", "block", "unit", "liquid", "team"})
_QUERY_METHODS: frozenset[str] = frozenset({"circle", "rect"})
_MESSAGE_METHODS: frozenset[str] = frozenset({"announce", "notify", "toast"})

_CALLABLE_NAMESPACES: frozenset[str] = frozenset({
    "draw", "control", "ucontrol", "ulocate", "op",
    "cutscene", "sound", "music", "marker", "status", "fetch", "lookup", "query", "message",
})
_NAMESPACE_METHOD_SETS: dict[str, tuple[frozenset[str], str, bool]] = {
    "draw": (_DRAW_METHODS, "draw", True),
    "control": (_CONTROL_METHODS, "control", True),
    "ucontrol": (_UCONTROL_METHODS, "ucontrol", True),
    "ulocate": (_ULOCATE_METHODS, "ulocate", True),
    "op": (_OP_METHODS, "op", False),
    "cutscene": (_CUTSCENE_METHODS, "cutscene", True),
    "sound": (_SOUND_METHODS, "sound", True),
    "music": (_MUSIC_METHODS, "music", True),
    "marker": (_MARKER_METHODS, "marker", True),
    "status": (_STATUS_METHODS, "status", True),
    "fetch": (_FETCH_METHODS, "fetch", True),
    "lookup": (_LOOKUP_METHODS, "lookup", True),
    "query": (_QUERY_METHODS, "query", True),
    "message": (_MESSAGE_METHODS, "message", True),
}
_INTRINSICS_WITH_KEYWORDS: frozenset[str] = frozenset({"message", "read", "sensor", "uradar"})
_SUPPORTED_ATTR_NAMESPACES: frozenset[str] = frozenset({
    "Vars", "draw", "control", "ucontrol", "ulocate",
    "cutscene", "sound", "music", "marker", "op", "status", "fetch", "lookup", "query", "message",
}) | frozenset(ENUM_CLASS_TO_REGISTRY.keys())
_FSTRING_PLACEHOLDER_RE = re.compile(r"\{[0-9]\}")


@dataclass
class ValidatedModuleMetadata:
    """Module-level constant and import alias metadata extracted during AST validation."""
    constant_registry: object
    beta_array_symbols: set[str] = field(default_factory=set)
    beta_local_array_symbols: set[str] = field(default_factory=set)
    beta_block_array_symbols: set[str] = field(default_factory=set)
    legacy_array_symbols: set[str] = field(default_factory=set)
    beta_module_aliases: set[str] = field(default_factory=lambda: {"beta"})
    content_module_aliases: set[str] = field(default_factory=set)
    content_collection_aliases: dict[str, str] = field(default_factory=dict)
    math_module_aliases: set[str] = field(default_factory=set)
    math_func_aliases: dict[str, str] = field(default_factory=dict)
    math_const_aliases: dict[str, str] = field(default_factory=dict)


def scan_module_imports(
    body: list,
    *,
    beta_array_symbols: set[str],
    beta_local_array_symbols: set[str],
    beta_block_array_symbols: set[str],
    legacy_array_symbols: set[str],
    beta_module_aliases: set[str],
    content_module_aliases: set[str],
    content_collection_aliases: dict[str, str],
    math_module_aliases: set[str] | None = None,
    math_func_aliases: dict[str, str] | None = None,
    math_const_aliases: dict[str, str] | None = None,
    module_classes: set[ast.ClassDef] | None = None,
    module_functions: set[ast.FunctionDef] | None = None,
    defined_functions: set[str] | None = None,
) -> None:
    """Scan top-level module statements for Array/content/math imports and optional class/func definitions."""
    for stmt in body:
        stmt_type = type(stmt)
        if stmt_type is ast.ClassDef:
            if module_classes is not None:
                module_classes.add(stmt)
        elif stmt_type is ast.FunctionDef:
            if module_functions is not None:
                module_functions.add(stmt)
            if defined_functions is not None:
                defined_functions.add(stmt.name)
        elif stmt_type is ast.Import:
            for alias in stmt.names:
                if alias.name in ("mlog.beta", "src.mlog.beta"):
                    beta_module_aliases.add(alias.asname or "beta")
                elif alias.name in ("mlog.content", "src.mlog.content"):
                    content_module_aliases.add(alias.asname or "content")
                elif alias.name == "math" and math_module_aliases is not None:
                    math_module_aliases.add(alias.asname or "math")
        elif stmt_type is ast.ImportFrom:
            if stmt.module == "math":
                for alias in stmt.names:
                    imported = alias.name
                    target = alias.asname or alias.name
                    if imported == "*":
                        if math_func_aliases is not None:
                            for fname in MATH_SUPPORTED_FUNCS:
                                math_func_aliases[fname] = fname
                        if math_const_aliases is not None:
                            for cname in MATH_CONSTANTS:
                                math_const_aliases[cname] = cname
                    elif imported in MATH_SUPPORTED_FUNCS and math_func_aliases is not None:
                        math_func_aliases[target] = imported
                    elif imported in MATH_CONSTANTS and math_const_aliases is not None:
                        math_const_aliases[target] = imported
            elif stmt.module in ("mlog.content", "src.mlog.content", "content"):
                for alias in stmt.names:
                    imported = alias.name
                    target = alias.asname or alias.name
                    if imported == "content":
                        content_module_aliases.add(target)
                    elif imported in CONTENT_COLLECTION_NAMES:
                        content_collection_aliases[target] = imported
                    elif imported == "*":
                        content_module_aliases.add("content")
                        for cname in CONTENT_COLLECTION_NAMES:
                            content_collection_aliases[cname] = cname
            elif stmt.module in ("mlog.beta", "src.mlog.beta", "beta"):
                for alias in stmt.names:
                    imported = alias.name
                    target = alias.asname or alias.name
                    if imported == "Array":
                        beta_array_symbols.add(target)
                        legacy_array_symbols.discard(target)
                    elif imported == "LocalArray":
                        beta_local_array_symbols.add(target)
                    elif imported == "BlockArray":
                        beta_block_array_symbols.add(target)
                    elif imported == "*":
                        beta_array_symbols.add("Array")
                        legacy_array_symbols.discard("Array")
                        beta_local_array_symbols.add("LocalArray")
                        beta_block_array_symbols.add("BlockArray")
            elif stmt.module in ("mlog", "src.mlog"):
                for alias in stmt.names:
                    imported = alias.name
                    target = alias.asname or alias.name
                    if imported == "Array":
                        beta_array_symbols.add(target)
                        legacy_array_symbols.discard(target)
                    elif imported == "LocalArray":
                        beta_local_array_symbols.add(target)
                    elif imported == "BlockArray":
                        beta_block_array_symbols.add(target)
                    elif imported == "*":
                        beta_array_symbols.add("Array")
                        legacy_array_symbols.discard("Array")
                        beta_local_array_symbols.add("LocalArray")
                        beta_block_array_symbols.add("BlockArray")
                        content_module_aliases.add("content")
                    elif imported == "content":
                        content_module_aliases.add(target)


def get_loc(node: ast.AST, filename: str) -> SourceLocation:
    """Extract SourceLocation from an AST node."""
    if isinstance(node, (ast.expr, ast.stmt)):
        try:
            end_col = node.end_col_offset
            return SourceLocation(
                filename=filename,
                line=node.lineno,
                col=node.col_offset + 1,
                end_line=node.end_lineno,
                end_col=end_col + 1 if end_col is not None else None,
            )
        except AttributeError:
            pass
    line = getattr(node, "lineno", 1)
    col = getattr(node, "col_offset", 0) + 1
    end_line = getattr(node, "end_lineno", None)
    end_col = getattr(node, "end_col_offset", None)
    if end_col is not None:
        end_col += 1
    return SourceLocation(
        filename=filename,
        line=line,
        col=col,
        end_line=end_line,
        end_col=end_col,
    )


class ASTValidator(ast.NodeVisitor):
    """Validates that a Python AST contains only the allowed subset for mlog."""

    def __init__(self, filename: str, allow_functions: bool = False):
        self.filename = filename
        self.allow_functions = allow_functions
        self.defined_functions: set[str] = set()
        from .constants import NamedConstantRegistry
        self.constant_registry = NamedConstantRegistry()
        self._constant_namespaces = self.constant_registry._namespaces
        self._module_classes: set[ast.ClassDef] = set()
        self._module_functions: set[ast.FunctionDef] | None = None
        self._current_function_name: str | None = None
        self._current_param_names: set[str] = set()
        self.beta_array_symbols: set[str] = set()
        self.beta_local_array_symbols: set[str] = set()
        self.beta_block_array_symbols: set[str] = set()
        self.legacy_array_symbols: set[str] = set()
        self.beta_module_aliases: set[str] = {"beta"}
        self.content_module_aliases: set[str] = set()
        self.content_collection_aliases: dict[str, str] = {}
        self.math_module_aliases: set[str] = set()
        self.math_func_aliases: dict[str, str] = {}
        self.math_const_aliases: dict[str, str] = {}

    def error(self, msg: str, node: ast.AST) -> NoReturn:
        loc = get_loc(node, self.filename)
        raise CompileError(msg, loc)

    def visit_Module(self, node: ast.Module):
        from .constants import extract_int_enums
        self._module_functions = set() if self.allow_functions else None
        scan_module_imports(
            node.body,
            beta_array_symbols=self.beta_array_symbols,
            beta_local_array_symbols=self.beta_local_array_symbols,
            beta_block_array_symbols=self.beta_block_array_symbols,
            legacy_array_symbols=self.legacy_array_symbols,
            beta_module_aliases=self.beta_module_aliases,
            content_module_aliases=self.content_module_aliases,
            content_collection_aliases=self.content_collection_aliases,
            math_module_aliases=self.math_module_aliases,
            math_func_aliases=self.math_func_aliases,
            math_const_aliases=self.math_const_aliases,
            module_classes=self._module_classes,
            module_functions=self._module_functions,
            defined_functions=self.defined_functions if self.allow_functions else None,
        )
        extract_int_enums(node, self.filename, registry=self.constant_registry)
        self._constant_namespaces = self.constant_registry._namespaces
        if getattr(node, "type_ignores", None):
            for ti in node.type_ignores:
                self._reject_unsupported(ti)
        self._validate_stmts(node.body)

    def _reject_unsupported(self, node: ast.AST):
        node_type = type(node)
        if node_type in UNSUPPORTED_NAMES:
            name = UNSUPPORTED_NAMES[node_type]
            hint = UNSUPPORTED_HINTS.get(node_type, "")
            self.error(f"unsupported Python feature: {name}{hint}", node)
        self.error(f"unsupported Python feature: {node_type.__name__}", node)

    def _validate_arguments(self, args: ast.arguments) -> None:
        if args.vararg is not None:
            self.error("*args is not supported in function definitions", args)
        if args.kwarg is not None:
            self.error("**kwargs is not supported in function definitions", args)
        if args.defaults or args.kw_defaults:
            self.error("default argument values are not supported", args)
        if args.posonlyargs or args.kwonlyargs:
            self.error("positional-only/keyword-only arguments are not supported", args)
        for arg in args.args:
            if arg.annotation is not None:
                self._validate_expr(arg.annotation)

    def _validate_stmts(self, stmts: list) -> None:
        validate_stmt = self._validate_stmt
        for stmt in stmts:
            validate_stmt(stmt)

    def _validate_stmt(self, node: ast.AST) -> None:
        if type(node) is ast.Assign:
            self.visit_Assign(node)
        elif type(node) is ast.If:
            self._validate_expr(node.test)
            self._validate_stmts(node.body)
            if node.orelse:
                self._validate_stmts(node.orelse)
        elif type(node) is ast.Expr:
            self.visit_Expr(node)
        elif type(node) is ast.AugAssign:
            self.visit_AugAssign(node)
        elif type(node) is ast.While:
            self._validate_expr(node.test)
            self._validate_stmts(node.body)
            if node.orelse:
                self._validate_stmts(node.orelse)
        elif type(node) is ast.For:
            self.visit_For(node)
        elif type(node) is ast.Return:
            self.visit_Return(node)
        elif type(node) is ast.Break or type(node) is ast.Continue or type(node) is ast.Pass:
            return
        elif type(node) is ast.FunctionDef:
            self.visit_FunctionDef(node)
        elif type(node) is ast.Import:
            self.visit_Import(node)
        elif type(node) is ast.ImportFrom:
            self.visit_ImportFrom(node)
        elif type(node) is ast.ClassDef:
            self.visit_ClassDef(node)
        else:
            self._reject_unsupported(node)

    def _validate_expr(self, node: ast.AST) -> None:
        if type(node) is ast.Name:
            if self._constant_namespaces and node.id in self._constant_namespaces:
                self.error(f"enum '{node.id}' cannot be used as a standalone value", node)
            if type(node.ctx) not in _ALLOWED_CTX_TYPES:
                self._reject_unsupported(node.ctx)
        elif type(node) is ast.Constant:
            if node.value is Ellipsis:
                self.error(
                    "Ellipsis (...) is only supported as a placeholder statement, not as an expression value",
                    node,
                )
        elif type(node) is ast.BinOp:
            left = node.left
            right = node.right
            if type(left) is ast.JoinedStr or type(right) is ast.JoinedStr:
                self.error("f-strings do not support binary operations (Mindustry Logic only supports string formatting via the print buffer)", node)
            if type(node.op) not in _ALLOWED_AUGASSIGN_OPS:
                self._reject_unsupported(node.op)
            self._validate_expr(left)
            self._validate_expr(right)
        elif type(node) is ast.Compare:
            left = node.left
            comparators = node.comparators
            if type(left) is ast.JoinedStr:
                self.error("f-strings cannot be compared (Mindustry Logic only supports string formatting via the print buffer)", node)
            for c in comparators:
                if type(c) is ast.JoinedStr:
                    self.error("f-strings cannot be compared (Mindustry Logic only supports string formatting via the print buffer)", node)
            for op in node.ops:
                if type(op) not in _ALLOWED_CMPOP_TYPES:
                    self._reject_unsupported(op)
            self._validate_expr(left)
            for c in comparators:
                self._validate_expr(c)
        elif type(node) is ast.Call:
            self.visit_Call(node)
        elif type(node) is ast.Attribute:
            self.visit_Attribute(node)
        elif type(node) is ast.BoolOp:
            if type(node.op) not in _ALLOWED_BOOLOP_TYPES:
                self._reject_unsupported(node.op)
            for v in node.values:
                self._validate_expr(v)
        elif type(node) is ast.UnaryOp:
            if type(node.op) not in _ALLOWED_UNARYOP_TYPES:
                self._reject_unsupported(node.op)
            self._validate_expr(node.operand)
        elif type(node) is ast.Subscript:
            self.visit_Subscript(node)
        elif type(node) is ast.IfExp:
            self._validate_expr(node.test)
            self._validate_expr(node.body)
            self._validate_expr(node.orelse)
        elif type(node) is ast.JoinedStr:
            self.visit_JoinedStr(node)
        elif type(node) is ast.FormattedValue:
            self.visit_FormattedValue(node)
        else:
            self._reject_unsupported(node)

    def visit(self, node: ast.AST):
        if type(node) is ast.Module:
            return self.visit_Module(node)
        t = type(node)
        if t in _EXPR_DISPATCH_TYPES:
            return self._validate_expr(node)
        if t in _STMT_DISPATCH_TYPES:
            return self._validate_stmt(node)
        if t in _LEAF_NODE_TYPES:
            return None
        if self.allow_functions:
            if type(node) is ast.arguments:
                return self._validate_arguments(node)
            if type(node) is ast.arg:
                if node.annotation is not None:
                    self._validate_expr(node.annotation)
                return None
        return self._reject_unsupported(node)

    def visit_ClassDef(self, node: ast.ClassDef):
        if node not in self._module_classes:
            self.error("IntEnum class definitions are only allowed at module level", node)
        # ClassDef has already been validated and registered by extract_int_enums at module level

    def visit_FunctionDef(self, node: ast.FunctionDef):
        if not self.allow_functions:
            self.error("unsupported Python feature: function definition", node)
        if self._current_function_name is not None or (
            self._module_functions is not None and node not in self._module_functions
        ):
            self.error(
                "nested or conditional function definitions are not supported; define functions at module level",
                node,
            )
        self.defined_functions.add(node.name)
        args = node.args
        if args.vararg is not None:
            self.error("*args is not supported in function definitions", node)
        if args.kwarg is not None:
            self.error("**kwargs is not supported in function definitions", node)
        if args.defaults or args.kw_defaults:
            self.error("default argument values are not supported", node)
        if args.posonlyargs or args.kwonlyargs:
            self.error("positional-only/keyword-only arguments are not supported", node)
        for arg in args.args:
            if arg.annotation is not None:
                self._validate_expr(arg.annotation)
        if node.decorator_list:
            for dec in node.decorator_list:
                self._validate_expr(dec)
        if node.returns is not None:
            self._validate_expr(node.returns)
        type_params = getattr(node, "type_params", None)
        if type_params:
            for tp in type_params:
                self._reject_unsupported(tp)
        prev_fn = self._current_function_name
        prev_params = self._current_param_names
        self._current_function_name = node.name
        self._current_param_names = {a.arg for a in args.args}
        try:
            self._validate_stmts(node.body)
        finally:
            self._current_function_name = prev_fn
            self._current_param_names = prev_params

    def visit_Return(self, node: ast.Return):
        if not self.allow_functions:
            self.error("unsupported Python feature: return statement", node)
        val = node.value
        if val is not None:
            if type(val) is ast.JoinedStr:
                self.error("f-strings cannot be returned from functions (Mindustry Logic only supports string formatting via the print buffer)", val)
            self._validate_expr(val)

    def generic_visit(self, node: ast.AST):
        # Check against explicitly known unsupported nodes
        node_type = type(node)
        if node_type in UNSUPPORTED_NAMES:
            if (
                self.allow_functions
                and (node_type is ast.FunctionDef or node_type is ast.Return)
            ) or node_type is ast.ClassDef:
                pass
            else:
                name = UNSUPPORTED_NAMES[node_type]
                hint = UNSUPPORTED_HINTS.get(node_type, "")
                self.error(f"unsupported Python feature: {name}{hint}", node)

        # Disallow any node that is not in the O(1) type whitelist
        allowed_types = _ALLOWED_NODE_TYPES_WITH_FUNCS if self.allow_functions else _ALLOWED_NODE_TYPES
        if node_type not in allowed_types:
            self.error(
                f"unsupported Python feature: {node_type.__name__}", node
            )

        if node_type not in _LEAF_NODE_TYPES:
            super().generic_visit(node)

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            if alias.name == "enum":
                if alias.asname is not None and alias.asname != alias.name:
                    self.error(f"import aliasing ('as {alias.asname}') is not supported", node)
                continue
            if alias.name == "math":
                continue
            if alias.name in ("mlog.beta", "src.mlog.beta"):
                if alias.asname is not None and alias.asname not in ("beta", alias.name):
                    self.error(f"import aliasing ('as {alias.asname}') is not supported; use 'as beta' or direct import", node)
                continue
            if alias.name in ("mlog.content", "src.mlog.content"):
                if alias.asname is not None and alias.asname not in ("content", alias.name):
                    self.error(f"import aliasing ('as {alias.asname}') is not supported; use 'as content' or direct import", node)
                continue
            if alias.name not in ("mlog", "src.mlog", "mlog_registry", "src.mlog_registry"):
                self.error("unsupported Python feature: import statement", node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.module == "enum":
            for alias in node.names:
                if alias.name not in ("IntEnum", "IntFlag", "auto", "*"):
                    self.error(
                        f"cannot import name '{alias.name}' from 'enum': only 'IntEnum', 'IntFlag', and 'auto' are supported",
                        node,
                    )
                if alias.asname is not None and alias.asname != alias.name:
                    self.error(f"import aliasing ('as {alias.asname}') is not supported", node)
            return

        if node.module == "math":
            allowed_math = MATH_SUPPORTED_FUNCS | set(MATH_CONSTANTS.keys())
            for alias in node.names:
                if alias.name == "*":
                    continue
                if alias.name not in allowed_math:
                    self.error(
                        f"cannot import name '{alias.name}' from 'math': supported functions are {', '.join(sorted(MATH_SUPPORTED_FUNCS))}",
                        node,
                    )
            return

        if node.module == "typing":
            for alias in node.names:
                if alias.name != "Any":
                    self.error(f"cannot import name '{alias.name}' from 'typing': only 'Any' is supported", node)
                if alias.asname is not None and alias.asname != alias.name:
                    self.error(f"import aliasing ('as {alias.asname}') is not supported", node)
            return

        if node.module in ("mlog.content", "src.mlog.content", "content"):
            for alias in node.names:
                if alias.name == "*":
                    continue
                if alias.asname is not None and alias.asname != alias.name:
                    self.error(f"import aliasing ('as {alias.asname}') is not supported", node)
                if alias.name not in CONTENT_MODULE_EXPORTS:
                    matches = difflib.get_close_matches(alias.name, list(CONTENT_MODULE_EXPORTS), n=1)
                    hint = f". Did you mean '{matches[0]}'?" if matches else ""
                    self.error(f"cannot import name '{alias.name}' from '{node.module}'{hint}", node)
            return

        if node.module in ("mlog.beta", "src.mlog.beta", "beta"):
            for alias in node.names:
                if alias.name == "*":
                    continue
                if alias.name not in _BETA_EXPORTS:
                    self.error(f"cannot import name '{alias.name}' from '{node.module}'", node)
            return

        if node.module not in ("mlog", "src.mlog", "mlog_registry", "src.mlog_registry"):
            self.error("unsupported Python feature: from ... import statement", node)

        for alias in node.names:
            if alias.name == "*":
                continue
            if (
                alias.asname is not None
                and alias.asname != alias.name
                and alias.name not in ("Array", "LocalArray", "BlockArray")
            ):
                self.error(f"import aliasing ('as {alias.asname}') is not supported", node)
            if node.module in ("mlog", "src.mlog"):
                if alias.name not in MLOG_EXPORTS:
                    matches = difflib.get_close_matches(alias.name, MLOG_EXPORTS, n=1)
                    hint = f". Did you mean '{matches[0]}'?" if matches else ""
                    self.error(f"cannot import name '{alias.name}' from '{node.module}'{hint}", node)
            elif node.module in ("mlog_registry", "src.mlog_registry"):
                from .mlog_registry import ENUM_CLASS_TO_REGISTRY
                if alias.name not in ENUM_CLASS_TO_REGISTRY and not alias.name.startswith("REG_"):
                    self.error(f"cannot import name '{alias.name}' from '{node.module}'", node)

    def visit_Attribute(self, node: ast.Attribute):
        if resolve_content_attr_chain(
            node,
            self.content_module_aliases,
            self.content_collection_aliases,
            self.filename,
        ) is not None:
            return
        if (
            isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id in ("mlog", "src.mlog")
            and node.value.attr == "beta"
        ):
            if node.attr not in _BETA_EXPORTS:
                self.error(f"unknown beta feature: 'mlog.beta.{node.attr}'", node)
            return
        if isinstance(node.value, ast.Name):
            ns_name = node.value.id
            if ns_name in self.beta_module_aliases or ns_name == "beta":
                if node.attr not in _BETA_EXPORTS:
                    self.error(f"unknown beta feature: 'beta.{node.attr}'", node)
                return
            if ns_name in self.math_module_aliases:
                if node.attr not in MATH_SUPPORTED_FUNCS and node.attr not in MATH_CONSTANTS:
                    matches = difflib.get_close_matches(node.attr, sorted(MATH_SUPPORTED_FUNCS | set(MATH_CONSTANTS.keys())), n=1)
                    hint = f". Did you mean 'math.{matches[0]}'?" if matches else ""
                    self.error(
                        f"unsupported math attribute '{ns_name}.{node.attr}'{hint}: "
                        f"supported functions are {', '.join(sorted(MATH_SUPPORTED_FUNCS))}",
                        node,
                    )
                return
            if ns_name in ("mlog", "src.mlog") and (
                node.attr in ("beta", "Array", "LocalArray", "BlockArray")
                or node.attr in IN_GAME_TYPE_TOKEN_NAMES
            ):
                return
            if node.attr in _ARRAY_MEMBER_ATTRS:
                return
            if ns_name == "Vars":
                if node.attr not in BUILTIN_VARIABLES_DATA:
                    matches = difflib.get_close_matches(node.attr, BUILTIN_VARIABLES_DATA, n=1)
                    hint = f". Did you mean 'Vars.{matches[0]}'?" if matches else ""
                    self.error(f"unknown Mindustry built-in variable: 'Vars.{node.attr}'{hint}", node)
                return
            ns_entry = _NAMESPACE_METHOD_SETS.get(ns_name)
            if ns_entry is not None:
                if self._current_param_names and ns_name in self._current_param_names:
                    self.error(
                        f"cannot access namespace method '{ns_name}.{node.attr}()' on function parameter '{ns_name}'",
                        node,
                    )
                if self.allow_functions and ns_name in self.defined_functions:
                    self.error(
                        f"cannot access namespace method '{ns_name}.{node.attr}()' because '{ns_name}' is shadowed by a user-defined function",
                        node,
                    )
                valid_methods, label, include_valid_list = ns_entry
                if node.attr not in valid_methods:
                    matches = difflib.get_close_matches(node.attr, valid_methods, n=1)
                    if matches:
                        hint = f". Did you mean '{label}.{matches[0]}'?"
                    elif include_valid_list:
                        hint = f" (valid methods: {', '.join(sorted(valid_methods))})"
                    else:
                        hint = ""
                    err_prefix = f"{label}.{node.attr}" if label in ("draw", "control", "cutscene", "sound", "music", "marker", "op", "status", "fetch", "lookup", "query", "message") else f"{ns_name}.{node.attr}"
                    self.error(f"unknown {label} method: '{err_prefix}'{hint}", node)
                return
            if ns_name in ENUM_CLASS_TO_REGISTRY:
                return
            if self.constant_registry.has_namespace(ns_name):
                if not self.constant_registry.has_member(ns_name, node.attr):
                    ns_members = list(self.constant_registry._namespaces.get(ns_name, {}).keys())
                    matches = difflib.get_close_matches(node.attr, ns_members, n=1)
                    hint = f". Did you mean '{matches[0]}'?" if matches else ""
                    self.error(f"enum '{ns_name}' has no member '{node.attr}'{hint}", node)
                return
        close = difflib.get_close_matches(node.value.id, _SUPPORTED_ATTR_NAMESPACES, n=1) if isinstance(node.value, ast.Name) else []
        hint = f". Did you mean '{close[0]}'?" if close else ""
        self.error(
            f"attribute access is only supported on DSL enum types ({', '.join(sorted(ENUM_CLASS_TO_REGISTRY.keys()))}), user-defined IntEnums, 'Vars', 'draw', 'control', 'ucontrol', 'ulocate', 'cutscene', 'sound', 'music', 'marker', 'op', 'status', 'fetch', 'lookup', 'query', and 'message'{hint}",
            node,
        )

    def visit_Name(self, node: ast.Name):
        if self._constant_namespaces and node.id in self._constant_namespaces:
            self.error(f"enum '{node.id}' cannot be used as a standalone value", node)
        if type(node.ctx) not in _ALLOWED_CTX_TYPES:
            self._reject_unsupported(node.ctx)

    def _check_single_target_ulocate_call(self, node: ast.Assign, target: ast.Name) -> None:
        call = node.value
        if not isinstance(call, ast.Call):
            return
        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id == "ulocate":
            m = call.func.attr
            if m == "building" and len(call.args) == 2:
                self.error("ulocate.building produces 4 outputs and must be unpacked into a tuple: core_x, core_y, found, building = ulocate.building(group, enemy)", node)
            elif m == "ore" and len(call.args) == 1:
                self.error("ulocate.ore produces 3 outputs and must be unpacked into a tuple: ore_x, ore_y, found = ulocate.ore(ore)", node)
            elif m == "spawn" and (len(call.args) == 0 or (len(call.args) == 1 and not call.keywords) or (len(call.args) == 0 and any(kw.arg == "enemy" for kw in call.keywords))):
                self.error("ulocate.spawn produces 4 outputs and must be unpacked into a tuple: spawn_x, spawn_y, found, building = ulocate.spawn([enemy])", node)
            elif m == "damaged" and len(call.args) == 0:
                self.error("ulocate.damaged produces 4 outputs and must be unpacked into a tuple: dmg_x, dmg_y, found, building = ulocate.damaged()", node)

    def _validate_unpacking_assign(self, node: ast.Assign, target: ast.Tuple | ast.List) -> None:
        if not target.elts:
            self.error("cannot unpack into an empty tuple", target)
        seen_names = set()
        for elt in target.elts:
            if not isinstance(elt, ast.Name):
                self.error("unpacking target elements must be simple variable names", elt)
            if elt.id == "Vars":
                self.error("cannot unpack into 'Vars'", elt)
            if elt.id in seen_names:
                self.error(f"duplicate variable name '{elt.id}' in tuple unpacking targets", elt)
            seen_names.add(elt.id)

        call = node.value
        if not isinstance(call, ast.Call):
            self.error("assignment target must be a simple variable name: tuple unpacking is only supported for 'ulocate' operations (e.g., core_x, core_y, found, building = ulocate.building(...)) and 'unpackcolor' (e.g., r, g, b, a = unpackcolor(color))", node.value)

        is_ulocate_method = (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "ulocate"
        )
        is_ulocate_call = (
            isinstance(call.func, ast.Name)
            and call.func.id == "ulocate"
        )
        is_unpackcolor_call = (
            isinstance(call.func, ast.Name)
            and call.func.id == "unpackcolor"
        )

        if isinstance(call.func, ast.Name) and (is_ulocate_call or is_unpackcolor_call):
            fn_id = call.func.id
            if self._current_param_names and fn_id in self._current_param_names:
                self.error(
                    f"cannot call parameter '{fn_id}' as a function inside '{self._current_function_name}'",
                    call,
                )
            if self.allow_functions and fn_id in self.defined_functions:
                self.error(
                    f"tuple unpacking is not supported for user-defined function '{fn_id}()'",
                    call,
                )

        if is_unpackcolor_call:
            if call.keywords:
                self.error("unpackcolor does not support keyword arguments", call)
            if len(call.args) != 1:
                self.error(
                    f"invalid arguments for unpackcolor unpacking: expected unpackcolor(value), got {len(call.args)} arguments",
                    call,
                )
            target_count = len(target.elts)
            if target_count != 4:
                self.error(
                    f"unpackcolor unpacking expects exactly 4 target variables (out_r, out_g, out_b, out_a), got {target_count}",
                    target,
                )
            return

        is_ucontrol_get_block = (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "ucontrol"
            and call.func.attr in ("get_block", "getBlock")
        )

        if is_ucontrol_get_block:
            if call.keywords:
                self.error("ucontrol.get_block unpacking does not support keyword arguments", call)
            if len(call.args) != 2:
                self.error(
                    f"invalid arguments for ucontrol.get_block unpacking: expected ucontrol.get_block(x, y), got {len(call.args)} arguments",
                    call,
                )
            target_count = len(target.elts)
            if target_count != 3:
                self.error(
                    f"cannot unpack {target_count} variables from ucontrol.get_block: expected exactly 3 (type, building, floor)",
                    target,
                )
            return

        if not (is_ulocate_method or is_ulocate_call):
            self.error("assignment target must be a simple variable name: tuple unpacking is only supported for 'ulocate' operations (e.g., core_x, core_y, found, building = ulocate.building(...)), 'ucontrol.get_block' (e.g., type, building, floor = ucontrol.get_block(x, y)), and 'unpackcolor' (e.g., r, g, b, a = unpackcolor(color))", node.value)

        target_count = len(target.elts)
        if is_ulocate_method and isinstance(call.func, ast.Attribute):
            method_name = call.func.attr
            kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            if method_name == "building":
                if any(k not in ("group", "enemy") for k in kw_map):
                    self.error("invalid arguments for ulocate.building unpacking: expected ulocate.building(group, enemy)", call)
                if len(call.args) >= 1 and "group" in kw_map:
                    self.error("duplicate argument 'group' for ulocate.building unpacking (passed as both positional and keyword argument)", call)
                if len(call.args) >= 2 and "enemy" in kw_map:
                    self.error("duplicate argument 'enemy' for ulocate.building unpacking (passed as both positional and keyword argument)", call)
                if len(call.args) + len(kw_map) != 2:
                    self.error("invalid arguments for ulocate.building unpacking: expected ulocate.building(group, enemy)", call)
                if target_count not in (3, 4):
                    self.error(f"ulocate.building unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {target_count}", target)
            elif method_name == "ore":
                if any(k not in ("ore",) for k in kw_map):
                    self.error("invalid arguments for ulocate.ore unpacking: expected ulocate.ore(ore)", call)
                if len(call.args) >= 1 and "ore" in kw_map:
                    self.error("duplicate argument 'ore' for ulocate.ore unpacking (passed as both positional and keyword argument)", call)
                if len(call.args) + len(kw_map) != 1:
                    self.error("invalid arguments for ulocate.ore unpacking: expected ulocate.ore(ore)", call)
                if target_count not in (3, 4):
                    self.error(f"ulocate.ore unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {target_count}", target)
            elif method_name == "spawn":
                if len(call.args) != 0 or any(k != "enemy" for k in kw_map):
                    self.error("invalid arguments for ulocate.spawn unpacking: expected ulocate.spawn()", call)
                if target_count not in (3, 4):
                    self.error(f"ulocate.spawn unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {target_count}", target)
            elif method_name == "damaged":
                if len(call.args) != 0 or call.keywords:
                    self.error("invalid arguments for ulocate.damaged unpacking: expected ulocate.damaged()", call)
                if target_count not in (3, 4):
                    self.error(f"ulocate.damaged unpacking expects 3 or 4 target variables (out_x, out_y, out_found[, out_building]), got {target_count}", target)
            else:
                self.error(f"unknown ulocate method: 'ulocate.{method_name}'", call)

    def visit_Assign(self, node: ast.Assign):
        if len(node.targets) != 1:
            self.error("multiple/chained assignment targets are not supported", node)
        target = node.targets[0]
        if isinstance(target, ast.Subscript):
            self.visit_Subscript(target)
        elif isinstance(target, ast.Name):
            self._check_single_target_ulocate_call(node, target)
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "Vars":
            token = BUILTIN_VARIABLES_DATA.get(target.attr)
            if token is None:
                self.error(f"unknown Mindustry built-in variable: 'Vars.{target.attr}'", target)
            if token.readonly:
                self.error(f"cannot assign to read-only built-in variable 'Vars.{target.attr}' ('{token.token}')", target)
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and self.constant_registry.has_namespace(target.value.id):
            self.error(f"cannot assign to enum member '{target.value.id}.{target.attr}'", target)
        elif isinstance(target, (ast.Tuple, ast.List)):
            self._validate_unpacking_assign(node, target)
        else:
            self.error("assignment target must be a simple variable name, array index, or ulocate unpacking tuple", target)
        if isinstance(node.value, ast.JoinedStr):
            self.error("f-strings cannot be assigned to variables (Mindustry Logic only supports string formatting via the print buffer)", node.value)
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Tuple):
            for elt in node.value.elts:
                self._validate_expr(elt)
            return
        self._validate_expr(node.value)

    def visit_AugAssign(self, node: ast.AugAssign):
        if isinstance(node.target, ast.Subscript):
            self.visit_Subscript(node.target)
        elif isinstance(node.target, ast.Name):
            pass
        elif isinstance(node.target, ast.Attribute) and isinstance(node.target.value, ast.Name) and node.target.value.id == "Vars":
            token = BUILTIN_VARIABLES_DATA.get(node.target.attr)
            if token is None:
                self.error(f"unknown Mindustry built-in variable: 'Vars.{node.target.attr}'", node.target)
            if token.readonly:
                self.error(f"cannot assign to read-only built-in variable 'Vars.{node.target.attr}' ('{token.token}')", node.target)
        elif isinstance(node.target, ast.Attribute) and isinstance(node.target.value, ast.Name) and self.constant_registry.has_namespace(node.target.value.id):
            self.error(f"cannot assign to enum member '{node.target.value.id}.{node.target.attr}'", node.target)
        else:
            self.error(
                "augmented assignment target must be a simple variable name or array index (unpacking not supported)",
                node.target,
            )
        op_cls = type(node.op)
        if op_cls not in _ALLOWED_AUGASSIGN_OPS:
            op_name = "@=" if op_cls is ast.MatMult else f"{op_cls.__name__}="
            self.error(f"unsupported augmented assignment operator: '{op_name}'", node)
        if isinstance(node.value, ast.JoinedStr):
            self.error("f-strings cannot be assigned to variables (Mindustry Logic only supports string formatting via the print buffer)", node.value)
        self._validate_expr(node.value)

    def visit_Subscript(self, node: ast.Subscript):
        if not isinstance(node.value, ast.Name):
            self.error("subscript indexing is only supported on simple array names (e.g. a[i])", node)
        if isinstance(node.slice, ast.Slice):
            self.error("slicing is not supported on arrays", node)
        self._validate_expr(node.slice)

    def visit_For(self, node: ast.For):
        if not isinstance(node.target, ast.Name):
            self.error("for loop target must be a simple variable name", node.target)
        if isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Name) and node.iter.func.id == "range":
            if len(node.iter.args) not in (1, 2, 3):
                self.error("range() expects 1 to 3 arguments in for loop", node.iter)
            if node.iter.keywords:
                self.error("range() does not support keyword arguments", node.iter)
            for arg in node.iter.args:
                self._validate_expr(arg)
        elif isinstance(node.iter, ast.Name):
            self.visit_Name(node.iter)
        elif isinstance(node.iter, ast.Tuple):
            for elt in node.iter.elts:
                self._validate_expr(elt)
        else:
            self.error("for loop only supports 'range(...)' or a constant tuple as iterator", node.iter)
        self._validate_stmts(node.body)
        if node.orelse:
            self._validate_stmts(node.orelse)

    def visit_Call(self, node: ast.Call):
        func_node = node.func
        if isinstance(func_node, ast.Subscript):
            func_node = func_node.value
        is_local_array = (
            (isinstance(func_node, ast.Name) and (func_node.id == "LocalArray" or func_node.id in self.beta_local_array_symbols))
            or (isinstance(func_node, ast.Attribute) and func_node.attr == "LocalArray")
        )
        if is_local_array:
            for kw in node.keywords:
                if kw.arg not in ("size", "default", "dtype"):
                    self.error(f"unexpected keyword argument '{kw.arg}' in LocalArray()", kw)
            for arg in node.args:
                self._validate_expr(arg)
            for kw in node.keywords:
                self._validate_expr(kw.value)
            return

        is_block_array = (
            (isinstance(func_node, ast.Name) and (func_node.id == "BlockArray" or func_node.id in self.beta_block_array_symbols))
            or (isinstance(func_node, ast.Attribute) and func_node.attr == "BlockArray")
        )
        if is_block_array:
            for kw in node.keywords:
                if kw.arg not in ("block", "size", "dtype"):
                    self.error(f"unexpected keyword argument '{kw.arg}' in BlockArray()", kw)
            for arg in node.args:
                self._validate_expr(arg)
            for kw in node.keywords:
                self._validate_expr(kw.value)
            return

        is_unified_array = (
            (isinstance(func_node, ast.Name) and (func_node.id in self.beta_array_symbols or func_node.id in self.legacy_array_symbols or func_node.id == "Array"))
            or (
                isinstance(func_node, ast.Attribute)
                and func_node.attr == "Array"
                and isinstance(func_node.value, ast.Name)
                and (func_node.value.id in self.beta_module_aliases or func_node.value.id in ("beta", "mlog", "src.mlog"))
            )
            or (
                isinstance(func_node, ast.Attribute)
                and func_node.attr == "Array"
                and isinstance(func_node.value, ast.Attribute)
                and func_node.value.attr == "beta"
            )
        )
        if is_unified_array:
            for kw in node.keywords:
                if kw.arg not in ("block", "size", "dtype", "default"):
                    self.error(f"unexpected keyword argument '{kw.arg}' in Array()", kw)
            for arg in node.args:
                self._validate_expr(arg)
            for kw in node.keywords:
                self._validate_expr(kw.value)
            return

        if isinstance(node.func, ast.Attribute) and node.func.attr == "fill" and isinstance(node.func.value, ast.Name):
            if len(node.args) != 1 or node.keywords:
                self.error("fill() takes exactly 1 positional argument", node)
            self.visit_Name(node.func.value)
            self._validate_expr(node.args[0])
            return

        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            if node.func.value.id in self.math_module_aliases:
                self.visit_Attribute(node.func)
                m_fn = node.func.attr
                if m_fn not in MATH_FUNC_ARITIES:
                    self.error(f"math.{m_fn} is a constant, not a callable function", node)
                if node.keywords:
                    self.error(f"keyword arguments are not supported in math.{m_fn}()", node.keywords[0])
                allowed_arities = MATH_FUNC_ARITIES[m_fn]
                if len(node.args) not in allowed_arities:
                    expected = " or ".join(str(a) for a in allowed_arities)
                    self.error(f"math.{m_fn}() expects {expected} argument(s), got {len(node.args)}", node)
                for arg in node.args:
                    if isinstance(arg, ast.JoinedStr):
                        self.error(f"f-strings are not supported in 'math.{m_fn}()'; use print(f\"...\") instead", arg)
                    self._validate_expr(arg)
                return
            if node.func.value.id in _CALLABLE_NAMESPACES:
                self.visit_Attribute(node.func)
                for arg in node.args:
                    if isinstance(arg, ast.JoinedStr):
                        self.error(f"f-strings are not supported in '{node.func.value.id}.{node.func.attr}()'; use print(f\"...\") instead", arg)
                    self._validate_expr(arg)
                for kw in node.keywords:
                    if isinstance(kw.value, ast.JoinedStr):
                        self.error(f"f-strings are not supported in '{node.func.value.id}.{node.func.attr}()'; use print(f\"...\") instead", kw.value)
                    self._validate_expr(kw.value)
                return
            else:
                matches = difflib.get_close_matches(node.func.value.id, _CALLABLE_NAMESPACES, n=1)
                hint = f". Did you mean '{matches[0]}.{node.func.attr}()'?" if matches else ""
                self.error(f"unknown namespace or function call: '{node.func.value.id}.{node.func.attr}()'{hint}", node)

        if not isinstance(node.func, ast.Name):
            self.error("only compiler intrinsic calls are supported", node)
        func_name = node.func.id
        if self._current_param_names and func_name in self._current_param_names:
            self.error(
                f"cannot call parameter '{func_name}' as a function inside '{self._current_function_name}'",
                node,
            )
        if self.allow_functions and func_name in self.defined_functions:
            if node.keywords:
                self.error(
                    f"keyword arguments are not supported in call to function '{func_name}'",
                    node.keywords[0],
                )
            for arg in node.args:
                if isinstance(arg, ast.JoinedStr):
                    self.error(f"f-strings are not supported in '{func_name}()'; use print(f\"...\") instead", arg)
                self._validate_expr(arg)
            return
        if func_name == "Array":
            for kw in node.keywords:
                if kw.arg not in ("size", "block", "dtype"):
                    self.error(f"unexpected keyword argument '{kw.arg}' in Array()", kw)
            for arg in node.args:
                self._validate_expr(arg)
            for kw in node.keywords:
                self._validate_expr(kw.value)
            return
        if func_name == "len":
            if len(node.args) != 1 or node.keywords:
                self.error("len() expects exactly 1 argument and no keyword arguments", node)
            self._validate_expr(node.args[0])
            return
        if func_name == "abs":
            if len(node.args) != 1 or node.keywords:
                self.error("abs() expects exactly 1 argument and no keyword arguments", node)
            if isinstance(node.args[0], ast.JoinedStr):
                self.error('f-strings are not supported in \'abs()\'; use print(f"...") instead', node.args[0])
            self._validate_expr(node.args[0])
            return
        if func_name == "static_assert":
            if len(node.args) not in (1, 2):
                if not (len(node.args) == 1 and len(node.keywords) == 1 and node.keywords[0].arg == "msg"):
                    self.error("static_assert() expects 1 or 2 arguments: static_assert(cond[, msg])", node)
            elif node.keywords and not (len(node.args) == 1 and len(node.keywords) == 1 and node.keywords[0].arg == "msg"):
                self.error("static_assert() only accepts optional keyword argument 'msg'", node.keywords[0])
            for arg in node.args:
                self._validate_expr(arg)
            for kw in node.keywords:
                self._validate_expr(kw.value)
            return
        if func_name in self.math_func_aliases:
            m_fn = self.math_func_aliases[func_name]
            if node.keywords:
                self.error(f"keyword arguments are not supported in {func_name}()", node.keywords[0])
            allowed_arities = MATH_FUNC_ARITIES[m_fn]
            if len(node.args) not in allowed_arities:
                expected = " or ".join(str(a) for a in allowed_arities)
                self.error(f"{func_name}() expects {expected} argument(s), got {len(node.args)}", node)
            for arg in node.args:
                if isinstance(arg, ast.JoinedStr):
                    self.error(f"f-strings are not supported in '{func_name}()'; use print(f\"...\") instead", arg)
                self._validate_expr(arg)
            return
        if func_name not in ALLOWED_INTRINSICS:
            if self.allow_functions and func_name in self.defined_functions:
                pass
            else:
                candidates = list(ALLOWED_INTRINSICS)
                if self.allow_functions and self.defined_functions:
                    candidates.extend(self.defined_functions)
                matches = difflib.get_close_matches(func_name, candidates, n=1)
                hint = f". Did you mean '{matches[0]}'?" if matches else ""
                self.error(
                    f"unsupported function call: '{func_name}'{hint}. "
                    f"Allowed intrinsics: {', '.join(sorted(ALLOWED_INTRINSICS))}",
                    node,
                )
        for kw in node.keywords:
            if kw.arg is None:
                self.error("keyword unpacking (**kwargs) is not supported in intrinsics", kw)
        if node.keywords and func_name not in _INTRINSICS_WITH_KEYWORDS:
            self.error("keyword arguments are not supported in intrinsics", node)
        if func_name != "print":
            for arg in node.args:
                if isinstance(arg, ast.JoinedStr):
                    self.error(f"f-strings are not supported in '{func_name}()'; use print(f\"...\") instead", arg)
        for arg in node.args:
            self._validate_expr(arg)
        for kw in node.keywords:
            if isinstance(kw.value, ast.JoinedStr):
                self.error(f"f-strings are not supported in '{func_name}()'; use print(f\"...\") instead", kw.value)
            self._validate_expr(kw.value)

    def visit_Expr(self, node: ast.Expr):
        val = node.value
        if type(val) is ast.JoinedStr:
            self.error("f-strings cannot be used as standalone statements; use print(f\"...\") instead", val)
        if type(val) is ast.Constant and val.value is Ellipsis:
            # Standalone placeholder statement '...' is allowed
            return
        self._validate_expr(val)

    def visit_Constant(self, node: ast.Constant):
        if node.value is Ellipsis:
            self.error(
                "Ellipsis (...) is only supported as a placeholder statement, not as an expression value",
                node,
            )

    def visit_BinOp(self, node: ast.BinOp):
        left = node.left
        right = node.right
        if type(left) is ast.JoinedStr or type(right) is ast.JoinedStr:
            self.error("f-strings do not support binary operations (Mindustry Logic only supports string formatting via the print buffer)", node)
        if type(node.op) not in _ALLOWED_AUGASSIGN_OPS:
            self._reject_unsupported(node.op)
        self._validate_expr(left)
        self._validate_expr(right)

    def visit_Compare(self, node: ast.Compare):
        left = node.left
        comparators = node.comparators
        if type(left) is ast.JoinedStr:
            self.error("f-strings cannot be compared (Mindustry Logic only supports string formatting via the print buffer)", node)
        for c in comparators:
            if type(c) is ast.JoinedStr:
                self.error("f-strings cannot be compared (Mindustry Logic only supports string formatting via the print buffer)", node)
        for op in node.ops:
            if type(op) not in _ALLOWED_CMPOP_TYPES:
                self._reject_unsupported(op)
        self._validate_expr(left)
        for c in comparators:
            self._validate_expr(c)

    def visit_JoinedStr(self, node: ast.JoinedStr):
        formatted_count = sum(1 for v in node.values if isinstance(v, ast.FormattedValue))
        if formatted_count > 10:
            self.error(
                "f-string supports at most 10 expressions (Mindustry format opcode supports placeholders {0} through {9})",
                node,
            )
        if formatted_count > 0:
            for part in node.values:
                if (
                    isinstance(part, ast.Constant)
                    and isinstance(part.value, str)
                    and _FSTRING_PLACEHOLDER_RE.search(part.value)
                ):
                    self.error(
                        "literal '{...}' matching placeholder syntax '{0}'-'{9}' is not supported inside f-strings in Mindustry Logic",
                        part,
                    )
        for v in node.values:
            self._validate_expr(v)

    def visit_FormattedValue(self, node: ast.FormattedValue):
        if node.format_spec is not None:
            self.error(
                "f-string format specifiers (e.g. ':.2f') are not supported in Mindustry Logic",
                node,
            )
        if node.conversion != -1:
            self.error(
                "f-string conversions (!s, !r, !a) are not supported in Mindustry Logic",
                node,
            )
        self._validate_expr(node.value)


def parse_and_validate(
    source: str,
    filename: str = "<stdin>",
    allow_functions: bool = False,
) -> ast.Module:
    """Parse Python source code and validate that it conforms to the mlog subset."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as e:
        loc = SourceLocation(
            filename=filename,
            line=e.lineno or 1,
            col=(e.offset or 0),
        )
        raise CompileError(f"syntax error: {e.msg}", loc)

    validator = ASTValidator(filename, allow_functions=allow_functions)
    validator.visit(tree)
    setattr(tree, "constant_registry", validator.constant_registry)  # noqa: B010 - dynamic attribute on ast.Module
    setattr(  # noqa: B010 - dynamic attribute on ast.Module
        tree,
        "_validated_module_meta",
        ValidatedModuleMetadata(
            constant_registry=validator.constant_registry,
            beta_array_symbols=validator.beta_array_symbols,
            beta_local_array_symbols=validator.beta_local_array_symbols,
            beta_block_array_symbols=validator.beta_block_array_symbols,
            legacy_array_symbols=validator.legacy_array_symbols,
            beta_module_aliases=validator.beta_module_aliases,
            content_module_aliases=validator.content_module_aliases,
            content_collection_aliases=validator.content_collection_aliases,
            math_module_aliases=validator.math_module_aliases,
            math_func_aliases=validator.math_func_aliases,
            math_const_aliases=validator.math_const_aliases,
        ),
    )
    return tree

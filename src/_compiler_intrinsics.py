"""Internal compiler mixin for intrinsic validation, formatting, and call lowering."""

import ast
import difflib
from typing import TYPE_CHECKING, Any, NoReturn

from ._compiler_arrays import _validate_array_value
from ._compiler_constfold import (
    _INVALID_CONST_UNARY,
    _STR_NEEDS_ESCAPE_SEARCH,
    RawValue,
    _extract_const_val,
    _extract_validation_const,
)
from ._compiler_namespaces import _NAMESPACE_METHOD_MAP
from .content import ContentType
from .errors import CompileError, SourceLocation
from .ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from .mlog_registry import (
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

_CORE_INTRINSIC_NAMES = frozenset({
    "set",
    "op",
    "min",
    "max",
    "jump",
    "read",
    "write",
    "draw",
    "drawflush",
    "print",
    "printchar",
    "format",
    "printflush",
    "sensor",
    "control",
})

_UNIT_RADAR_INTRINSIC_NAMES = frozenset({
    "ubind",
    "ucontrol",
    "radar",
    "uradar",
    "lookup",
    "packcolor",
    "unpackcolor",
})

_LINK_TIMING_INTRINSIC_NAMES = frozenset({
    "getlink",
    "select",
    "ulocate",
    "wait",
    "setrate",
    "noop",
    "stop",
    "end",
    "query",
})

_WORLD_COMBAT_INTRINSIC_NAMES = frozenset({
    "getblock",
    "setblock",
    "spawn",
    "bullet",
    "status",
    "explosion",
})

_WORLD_RULES_INTRINSIC_NAMES = frozenset({
    "getflag",
    "setflag",
    "setprop",
    "fetch",
    "sync",
    "setrule",
})

_WORLD_MEDIA_INTRINSIC_NAMES = frozenset({
    "weathersense",
    "weatherset",
    "spawnwave",
    "effect",
    "message",
    "cutscene",
    "playsound",
    "playmusic",
    "makemarker",
    "setmarker",
    "localeprint",
    "clientdata",
})


class _CompilerIntrinsicsMixin:
    """Mixin implementing intrinsic validation, operand formatting, and call lowering."""

    if TYPE_CHECKING:
        def error(self, msg: str, node: ast.AST) -> NoReturn: ...
        def __getattr__(self, name: str) -> Any: ...

    def validate_arg(
        self,
        val: str | RawValue,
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
    ) -> str | RawValue:
        """Format an argument to a compiler intrinsic."""
        if type(arg) is ast.Subscript:
            const_elem = self._resolve_const_tuple_subscript(arg)
            if const_elem is not None:
                return self.format_intrinsic_arg(
                    const_elem, is_ident=is_ident, is_string_literal=is_string_literal
                )
        if type(arg) is ast.Constant:
            val = arg.value
            if type(val) is int or type(val) is float:
                return str(val)
            if type(val) is str:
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
            if type(val) is bool:
                return "true" if val else "false"
            if val is None:
                return "null"
            if val is Ellipsis:
                self.error(
                    "Ellipsis (...) is only supported as a placeholder statement, not as an expression value",
                    arg,
                )
            return str(val)
        if type(arg) is ast.Name:
            return self.format_name(arg.id, arg)
        if type(arg) is ast.Attribute:
            return self.compile_attribute(arg)
        # Explicit raw() escape hatch (unless shadowed by a parameter or user function)
        if type(arg) is ast.Call and type(arg.func) is ast.Name and arg.func.id == "raw":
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
        assert isinstance(node, ast.expr)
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
        assert isinstance(node, ast.expr)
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

    def compile_raw_value(self, call: ast.Call, target_dest: str | None = None) -> str:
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

    def _compile_math_call(
        self,
        call: ast.Call,
        math_fn: str,
        loc: SourceLocation,
        *,
        target_dest: str | None = None,
    ) -> str:
        """Lower a verified Python ``math.*`` call directly to a native Mindustry ``op`` instruction.

        Mindustry native degree convention:
        - ``math.sin(deg)`` -> ``op sin dest deg`` (degrees)
        - ``math.cos(deg)`` -> ``op cos dest deg`` (degrees)
        - ``math.atan2(y, x)`` -> ``op angle dest x y`` (swapped to Mindustry ``(dx, dy)``, returns degrees ``[0, 360)``)
        - ``math.hypot(x, y)`` -> ``op len dest x y``
        - ``math.floor(x)`` / ``ceil(x)`` / ``sqrt(x)`` / ``log(x)`` / ``log10(x)`` -> 1-arg ``op``
        - ``math.log(x, base)`` -> ``op logn dest x base``
        """
        if call.keywords:
            self.error(f"keyword arguments are not supported in math.{math_fn}()", call.keywords[0])
        args = call.args
        dest = target_dest if target_dest is not None else self.new_temp(loc)

        unary_ops = {
            "floor": "floor",
            "ceil": "ceil",
            "sqrt": "sqrt",
            "sin": "sin",
            "cos": "cos",
            "log10": "log10",
        }
        if math_fn in unary_ops:
            if len(args) != 1:
                self.error(f"math.{math_fn}() expects 1 argument, got {len(args)}", call)
            a = self.compile_expr(args[0])
            self.instructions.append(IROp(op=unary_ops[math_fn], dest=dest, a=a, b="0", loc=loc))
            return dest

        if math_fn == "log":
            if len(args) == 1:
                a = self.compile_expr(args[0])
                self.instructions.append(IROp(op="log", dest=dest, a=a, b="0", loc=loc))
                return dest
            if len(args) == 2:
                a = self.compile_expr(args[0])
                b = self.compile_expr(args[1])
                self.instructions.append(IROp(op="logn", dest=dest, a=a, b=b, loc=loc))
                return dest
            self.error(f"math.log() expects 1 or 2 arguments, got {len(args)}", call)

        if math_fn == "hypot":
            if len(args) != 2:
                self.error(f"math.hypot() expects 2 arguments, got {len(args)}", call)
            x_val = self.compile_expr(args[0])
            y_val = self.compile_expr(args[1])
            self.instructions.append(IROp(op="len", dest=dest, a=x_val, b=y_val, loc=loc))
            return dest

        if math_fn == "atan2":
            if len(args) != 2:
                self.error(f"math.atan2() expects 2 arguments (y, x), got {len(args)}", call)
            # Evaluate in Python left-to-right order (y, then x), then emit Mindustry `op angle dest dx dy`.
            y_val = self.compile_expr(args[0])
            x_val = self.compile_expr(args[1])
            self.instructions.append(IROp(op="angle", dest=dest, a=x_val, b=y_val, loc=loc))
            return dest

        self.error(f"unsupported math function: 'math.{math_fn}'", call)

    def compile_call(
        self,
        call: ast.Call,
        target_dest: str | None = None,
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
        if type(func_node) is ast.Attribute:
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
                    _validate_array_value(
                        self,
                        "LocalArray",
                        larr.dtype,
                        fill_arg,
                        is_block_array=False,
                    )
                    val = self.compile_expr(fill_arg)
                    for i in range(larr.size):
                        self.instructions.append(IRSet(to=f"{arr_name}_{i}", from_=val, loc=loc))
                    return "0"
                arr = self.allocator.get_array(arr_name)
                if arr is not None:
                    from .arrays import BLOCK_ARRAY_LOGIC_ID_LOOKUP

                    arr_type_name = "BlockArray" if arr.is_block_array else "Array"
                    static_logic_id = _validate_array_value(
                        self,
                        arr_type_name,
                        arr.dtype,
                        fill_arg,
                        is_block_array=True,
                    )
                    if arr.dtype in BLOCK_ARRAY_LOGIC_ID_LOOKUP:
                        if static_logic_id is not None:
                            val = str(static_logic_id)
                        else:
                            raw_val = self.compile_expr(fill_arg)
                            val = self.new_temp(loc)
                            self.instructions.append(
                                IRRaw(opcode="sensor", args=[val, raw_val, "@id"], loc=loc)
                            )
                    else:
                        val = self.compile_expr(fill_arg)
                        if arr.dtype == "bool" and not (
                            (isinstance(fill_arg, ast.Constant) and isinstance(fill_arg.value, bool))
                            or isinstance(fill_arg, ast.Compare)
                            or (isinstance(fill_arg, ast.UnaryOp) and isinstance(fill_arg.op, ast.Not))
                        ):
                            bool_norm = self.new_temp(loc)
                            self.instructions.append(
                                IROp(op="notEqual", dest=bool_norm, a=val, b="0", loc=loc)
                            )
                            val = bool_norm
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
                if ns_name in self.math_module_aliases:
                    return self._compile_math_call(
                        call, func_node.attr, self.loc(call), target_dest=target_dest
                    )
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

        if type(func_node) is not ast.Name:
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


        if func_name == "abs":
            self.validate_no_keywords(call, "abs")
            if len(args) != 1:
                self.error(f"abs() expects 1 argument, got {len(args)}", call)
            a = self.compile_expr(args[0])
            dest = target_dest if target_dest is not None else self.new_temp(loc)
            self.instructions.append(IROp(op="abs", dest=dest, a=a, b="0", loc=loc))
            return dest

        if func_name == "static_assert":
            if not is_statement or target_dest is not None:
                self.error(
                    "static_assert() is a compile-time statement and does not return a value",
                    call,
                )
            self._compile_static_assert(call)
            return "0"

        if func_name in self.math_func_aliases:
            return self._compile_math_call(
                call, self.math_func_aliases[func_name], loc, target_dest=target_dest
            )

        if func_name in _CORE_INTRINSIC_NAMES:
            return self._compile_core_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        if func_name in _UNIT_RADAR_INTRINSIC_NAMES:
            return self._compile_unit_radar_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        if func_name in _LINK_TIMING_INTRINSIC_NAMES:
            return self._compile_link_timing_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        if func_name in _WORLD_COMBAT_INTRINSIC_NAMES:
            return self._compile_world_combat_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        if func_name in _WORLD_RULES_INTRINSIC_NAMES:
            return self._compile_world_rules_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        if func_name in _WORLD_MEDIA_INTRINSIC_NAMES:
            return self._compile_world_media_intrinsic(
                call, func_name, args, loc, target_dest=target_dest, is_statement=is_statement
            )
        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_core_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower core arithmetic, memory, drawing, printing, sensor, and control intrinsics."""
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
                            param_strs.append(REG_ALIGN.get_token(raw_str) or raw_str)
                        elif raw_str.startswith('"') and raw_str.endswith('"'):
                            unquoted = raw_str[1:-1]
                            if unquoted in REG_ALIGN.by_token or unquoted in REG_ALIGN.by_source_name:
                                param_strs.append(REG_ALIGN.get_token(unquoted) or raw_str)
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

        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_unit_radar_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower unit binding, control, radar, lookup, and color intrinsics."""
        if func_name == "ubind":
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


        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_link_timing_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower link, select, ulocate, timing, control-flow, and query intrinsics."""
        if func_name == "getlink":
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
            for idx_arg, arg_node in enumerate(args):
                if idx_arg == 3 and locate_arg == "ore":
                    params.append(
                        str(
                            self._format_content_or_arg(
                                arg_node,
                                allowed_types=(ContentType.ITEM,),
                                context="ulocate ore",
                            )
                        )
                    )
                else:
                    params.append(str(self.format_intrinsic_arg(arg_node, is_ident=True)))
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

        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_world_combat_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower World Processor block, spawn, bullet, status, and explosion intrinsics."""
        if func_name == "getblock":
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


        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_world_rules_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower World Processor flag, property, fetch, sync, and rule intrinsics."""
        if func_name == "getflag":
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

        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

    def _compile_world_media_intrinsic(
        self,
        call: ast.Call,
        func_name: str,
        args: list[ast.expr],
        loc: SourceLocation,
        target_dest: str | None = None,
        is_statement: bool = False,
    ) -> str:
        """Lower World Processor weather, effect, message, cutscene, audio, and marker intrinsics."""
        if func_name == "weathersense":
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
            if target_dest is not None and dest != target_dest:
                self.instructions.append(IRSet(to=target_dest, from_=dest, loc=loc))
                return target_dest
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

        self.error(f"unknown compiler intrinsic: '{func_name}'", call)

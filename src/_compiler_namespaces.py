"""Internal compiler mixin for namespace method lowering (draw, control, ucontrol, etc.)."""

import ast
import difflib
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NoReturn

from ._compiler_constfold import OP_METHOD_NAME_MAP
from .content import ContentType
from .ir import IROp, IRRaw, IRSet
from .mlog_registry import (
    REG_ALIGN,
    REG_LOGIC_OPS,
    REG_MARKER_TYPES,
    REG_QUERY_TYPES,
    REG_STATUS_EFFECTS,
)


class _CompilerNamespacesMixin:
    """Mixin implementing namespace method compilers on Compiler."""

    if TYPE_CHECKING:
        def error(self, msg: str, node: ast.AST) -> NoReturn: ...
        def __getattr__(self, name: str) -> Any: ...

    def compile_draw_method(
        self,
        call: ast.Call,
        target_dest: str | None = None,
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
                    align = REG_ALIGN.get_token(raw_str) or raw_str
                elif raw_str.startswith('"') and raw_str.endswith('"'):
                    unquoted = raw_str[1:-1]
                    if unquoted in REG_ALIGN.by_token or unquoted in REG_ALIGN.by_source_name:
                        align = REG_ALIGN.get_token(unquoted) or unquoted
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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
        target_dest: str | None = None,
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

        else:  # method_name == "rect"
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
        target_dest: str | None = None,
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


_NAMESPACE_METHOD_MAP: dict[str, Callable[..., str]] = {
    "draw": _CompilerNamespacesMixin.compile_draw_method,
    "control": _CompilerNamespacesMixin.compile_control_method,
    "ucontrol": _CompilerNamespacesMixin.compile_ucontrol_method,
    "ulocate": _CompilerNamespacesMixin.compile_ulocate_method,
    "op": _CompilerNamespacesMixin.compile_op_method,
    "cutscene": _CompilerNamespacesMixin.compile_cutscene_method,
    "sound": _CompilerNamespacesMixin.compile_sound_method,
    "music": _CompilerNamespacesMixin.compile_music_method,
    "marker": _CompilerNamespacesMixin.compile_marker_method,
    "status": _CompilerNamespacesMixin.compile_status_method,
    "fetch": _CompilerNamespacesMixin.compile_fetch_method,
    "lookup": _CompilerNamespacesMixin.compile_lookup_method,
    "query": _CompilerNamespacesMixin.compile_query_method,
    "message": _CompilerNamespacesMixin.compile_message_method,
}

"""Lightweight mlog syntax validator based on Mindustry Logic specifications.

Validates that emitted mlog lines conform to vanilla Mindustry processor grammar,
opcode signatures, valid numeric addresses in jumps, and line length limits.
"""

import re
from collections.abc import Sequence

from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet

_UNSAFE_TOKEN_SEARCH = re.compile(r'[\s"#;]').search


def _is_simple_token(tok: str) -> bool:
    """Return True if tok is non-empty and contains no whitespace, quotes, '#', or ';'."""
    return bool(tok) and _UNSAFE_TOKEN_SEARCH(tok) is None


class ValidationError(Exception):
    """Raised when emitted mlog text fails vanilla syntax validation."""

    def __init__(self, message: str, line_num: int, line: str):
        self.message = message
        self.line_num = line_num
        self.line = line
        super().__init__(f"Line {line_num}: {message} -> '{line}'")


# Expected argument counts for standard vanilla mlog opcodes
OPCODE_ARG_COUNTS = {
    "noop": 0,
    "read": 3,
    "write": 3,
    "draw": 7,
    "drawflush": 1,
    "print": 1,
    "printchar": 1,
    "format": 1,
    "printflush": 1,
    "getlink": 2,
    "control": 6,
    "radar": 7,
    "sensor": 3,
    "set": 2,
    "setrate": 1,
    "select": 6,
    "op": 4,
    "lookup": 3,
    "packcolor": 5,
    "unpackcolor": 5,
    "wait": 1,
    "stop": 0,
    "end": 0,
    "jump": 4,
    "ubind": 1,
    "ucontrol": 6,
    "uradar": 7,
    "ulocate": 8,
    # Tier 4: World Processor opcodes (Group A, Group B, Group C, Group D & Group E)
    "query": 7,
    "getblock": 4,
    "setblock": 6,
    "spawn": 7,
    "bullet": 13,
    "status": 4,
    "explosion": 9,
    "getflag": 2,
    "setflag": 2,
    "setprop": 3,
    "fetch": 5,
    "sync": 1,
    "setrule": 6,
    "weathersense": 2,
    "weatherset": 2,
    "spawnwave": 3,
    "effect": 6,
    "message": 3,
    "cutscene": 5,
    "playsound": 8,
    "playmusic": 2,
    "makemarker": 5,
    "setmarker": 5,
    "localeprint": 1,
    "clientdata": 3,
}

VALID_CONDITION_OPS = {
    "equal", "notEqual", "lessThan", "lessThanEq",
    "greaterThan", "greaterThanEq", "strictEqual", "always",
}

MAX_INSTRUCTIONS = 1000
MAX_JUMPS = 500
MAX_LINE_TOKENS = 16


def tokenize_mlog_line(line: str) -> list[str]:
    """Tokenize a single mlog line honoring string literals with escape sequences."""
    tokens: list[str] = []
    i = 0
    n = len(line)

    while i < n:
        # Skip leading spaces/tabs
        while i < n and line[i] in (" ", "\t"):
            i += 1
        if i >= n:
            break

        # Comments
        if line[i] == "#":
            break

        # String literal
        if line[i] == '"':
            start = i
            i += 1
            closed = False
            while i < n:
                if line[i] == "\\":
                    i += 2  # skip escape
                    continue
                if line[i] == '"':
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValidationError("Unterminated string literal", 0, line)
            tokens.append(line[start:i])
        else:
            if line[i] == ";":
                raise ValidationError(
                    "Semicolon ';' statement separators are not supported; place each instruction on its own line",
                    0,
                    line,
                )
            start = i
            while i < n and line[i] not in (" ", "\t", "#", ";"):
                i += 1
            tokens.append(line[start:i])

    return tokens


class MlogValidator:
    """Validates mlog source text against Mindustry vanilla logic rules."""

    @classmethod
    def _validate_tokens(
        cls,
        tokens: list[str],
        line_idx: int,
        raw_line: str,
        jump_count: int,
    ) -> int:
        if len(tokens) > MAX_LINE_TOKENS:
            raise ValidationError(
                f"Line contains {len(tokens)} tokens; max allowed is {MAX_LINE_TOKENS}",
                line_idx,
                raw_line,
            )

        opcode = tokens[0]
        args = tokens[1:]

        if opcode == "jump":
            jump_count += 1
            if jump_count > MAX_JUMPS:
                raise ValidationError(
                    f"Jump count {jump_count} exceeds max processor limit {MAX_JUMPS}",
                    line_idx,
                    raw_line,
                )

        if opcode not in OPCODE_ARG_COUNTS:
            raise ValidationError(
                f"Unknown or unsupported mlog opcode '{opcode}'",
                line_idx,
                raw_line,
            )

        expected_count = OPCODE_ARG_COUNTS[opcode]
        if len(args) != expected_count:
            raise ValidationError(
                f"Opcode '{opcode}' expects {expected_count} arguments, got {len(args)}",
                line_idx,
                raw_line,
            )

        # Specific validation for jump instructions
        if opcode == "jump":
            dest_str, cond = args[0], args[1]
            try:
                dest = int(dest_str)
                if dest < 0:
                    raise ValueError
            except ValueError:
                raise ValidationError(
                    f"Jump address must be a non-negative integer, got '{dest_str}'",
                    line_idx,
                    raw_line,
                )
            if cond not in VALID_CONDITION_OPS:
                raise ValidationError(
                    f"Invalid jump condition '{cond}'. Expected one of {sorted(VALID_CONDITION_OPS)}",
                    line_idx,
                    raw_line,
                )

        # Specific validation for select instructions
        if opcode == "select":
            cond = args[1]
            if cond not in VALID_CONDITION_OPS:
                raise ValidationError(
                    f"Invalid select condition '{cond}'. Expected one of {sorted(VALID_CONDITION_OPS)}",
                    line_idx,
                    raw_line,
                )

        return jump_count

    @classmethod
    def validate(cls, mlog_text: str):
        lines = mlog_text.strip().splitlines()
        if len(lines) > MAX_INSTRUCTIONS:
            raise ValidationError(
                f"Instruction count {len(lines)} exceeds max processor limit {MAX_INSTRUCTIONS}",
                len(lines),
                "",
            )

        jump_count = 0
        for line_idx, raw_line in enumerate(lines, start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            tokens = tokenize_mlog_line(line)
            if not tokens:
                continue

            jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)

    @classmethod
    def validate_ir(
        cls,
        ir: Sequence[IRNode],
        label_table: dict[str, int] | None = None,
    ) -> None:
        """Validate compiler IR directly without re-tokenizing simple instruction lines.

        Any instruction containing quotes, whitespace, comments, semicolons, or
        empty tokens falls back to ``tokenize_mlog_line`` / ``validate`` so raw
        escapes and malformed operands receive identical validation errors.
        """
        if label_table is None:
            label_table = {}
            address = 0
            for node in ir:
                if type(node) is IRLabel:
                    label_table[node.name] = address
                elif (
                    type(node) is IRSet
                    or type(node) is IROp
                    or type(node) is IRRaw
                    or type(node) is IRJump
                ):
                    address += 1
                elif isinstance(node, IRLabel):
                    label_table[node.name] = address
                else:
                    address += 1

        if len(ir) > MAX_INSTRUCTIONS:
            line_count = 0
            for node in ir:
                if type(node) is IRLabel:
                    continue
                if (
                    type(node) is IRSet
                    or type(node) is IROp
                    or type(node) is IRRaw
                    or type(node) is IRJump
                    or not isinstance(node, IRLabel)
                ):
                    line_count += 1
            if line_count > MAX_INSTRUCTIONS:
                raise ValidationError(
                    f"Instruction count {line_count} exceeds max processor limit {MAX_INSTRUCTIONS}",
                    line_count,
                    "",
                )

        unsafe_search = _UNSAFE_TOKEN_SEARCH
        safe_tokens: set[str] = set()
        safe_add = safe_tokens.add

        def _tok_safe(tok: str) -> bool:
            if not tok:
                return False
            if tok in safe_tokens:
                return True
            if unsafe_search(tok) is None:
                safe_add(tok)
                return True
            return False

        jump_count = 0
        line_idx = 0
        for node in ir:
            if type(node) is IRLabel:
                continue

            line_idx += 1

            if type(node) is IRSet:
                to_val = node.to
                if node.from_ in label_table:
                    if (to_val in safe_tokens) or _tok_safe(to_val):
                        continue
                    from_val = str(label_table[node.from_])
                else:
                    from_val = node.from_
                    if (
                        (to_val in safe_tokens or _tok_safe(to_val))
                        and (from_val in safe_tokens or _tok_safe(from_val))
                    ):
                        continue
                raw_line = f"set {to_val} {from_val}"
                if "\n" in raw_line or "\r" in raw_line:
                    return cls.validate(cls._emit_ir_text(ir, label_table))
                tokens = tokenize_mlog_line(raw_line.strip())
                if tokens:
                    jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)
                continue

            if type(node) is IROp:
                op_v, dest_v, a_v, b_v = node.op, node.dest, node.a, node.b
                if (
                    (op_v in safe_tokens or _tok_safe(op_v))
                    and (dest_v in safe_tokens or _tok_safe(dest_v))
                    and (a_v in safe_tokens or _tok_safe(a_v))
                    and (b_v in safe_tokens or _tok_safe(b_v))
                ):
                    continue
                raw_line = node.emit_vanilla()
                if "\n" in raw_line or "\r" in raw_line:
                    return cls.validate(cls._emit_ir_text(ir, label_table))
                tokens = tokenize_mlog_line(raw_line.strip())
                if tokens:
                    jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)
                continue

            if type(node) is IRJump:
                target_str = node.target
                if target_str in label_table:
                    resolved_dest = label_table[target_str]
                    dest_str = str(resolved_dest)
                    dest_ok = True
                else:
                    resolved_dest = None
                    dest_str = target_str
                    dest_ok = target_str in safe_tokens or _tok_safe(target_str)

                cond_v, a_v, b_v = node.cond, node.a, node.b
                if (
                    dest_ok
                    and (cond_v in safe_tokens or _tok_safe(cond_v))
                    and (a_v in safe_tokens or _tok_safe(a_v))
                    and (b_v in safe_tokens or _tok_safe(b_v))
                ):
                    jump_count += 1
                    if jump_count > MAX_JUMPS:
                        raw_line = (
                            node.emit_with_address(resolved_dest)
                            if resolved_dest is not None
                            else f"jump {target_str} {cond_v} {a_v} {b_v}"
                        )
                        raise ValidationError(
                            f"Jump count {jump_count} exceeds max processor limit {MAX_JUMPS}",
                            line_idx,
                            raw_line,
                        )
                    try:
                        dest = resolved_dest if resolved_dest is not None else int(dest_str)
                        if dest < 0:
                            raise ValueError
                    except ValueError:
                        raw_line = (
                            node.emit_with_address(resolved_dest)
                            if resolved_dest is not None
                            else f"jump {target_str} {cond_v} {a_v} {b_v}"
                        )
                        raise ValidationError(
                            f"Jump address must be a non-negative integer, got '{dest_str}'",
                            line_idx,
                            raw_line,
                        )
                    if cond_v not in VALID_CONDITION_OPS:
                        raw_line = node.emit_with_address(dest)
                        raise ValidationError(
                            f"Invalid jump condition '{cond_v}'. Expected one of {sorted(VALID_CONDITION_OPS)}",
                            line_idx,
                            raw_line,
                        )
                    continue

                raw_line = (
                    node.emit_with_address(resolved_dest)
                    if resolved_dest is not None
                    else f"jump {target_str} {cond_v} {a_v} {b_v}"
                )
                if "\n" in raw_line or "\r" in raw_line:
                    return cls.validate(cls._emit_ir_text(ir, label_table))
                tokens = tokenize_mlog_line(raw_line.strip())
                if tokens:
                    jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)
                continue

            if type(node) is IRRaw:
                opcode = node.opcode
                args = node.args
                args_safe = opcode in safe_tokens or _tok_safe(opcode)
                if args_safe:
                    for a in args:
                        if a not in safe_tokens and not _tok_safe(a):
                            args_safe = False
                            break
                if args_safe:
                    n_tokens = 1 + len(args)
                    if n_tokens > MAX_LINE_TOKENS:
                        raise ValidationError(
                            f"Line contains {n_tokens} tokens; max allowed is {MAX_LINE_TOKENS}",
                            line_idx,
                            node.emit_vanilla(),
                        )
                    if opcode == "jump":
                        jump_count += 1
                        if jump_count > MAX_JUMPS:
                            raise ValidationError(
                                f"Jump count {jump_count} exceeds max processor limit {MAX_JUMPS}",
                                line_idx,
                                node.emit_vanilla(),
                            )
                    expected_count = OPCODE_ARG_COUNTS.get(opcode)
                    if expected_count is None:
                        raise ValidationError(
                            f"Unknown or unsupported mlog opcode '{opcode}'",
                            line_idx,
                            node.emit_vanilla(),
                        )
                    if len(args) != expected_count:
                        raise ValidationError(
                            f"Opcode '{opcode}' expects {expected_count} arguments, got {len(args)}",
                            line_idx,
                            node.emit_vanilla(),
                        )
                    if opcode == "jump":
                        dest_str, cond = args[0], args[1]
                        try:
                            dest = int(dest_str)
                            if dest < 0:
                                raise ValueError
                        except ValueError:
                            raise ValidationError(
                                f"Jump address must be a non-negative integer, got '{dest_str}'",
                                line_idx,
                                node.emit_vanilla(),
                            )
                        if cond not in VALID_CONDITION_OPS:
                            raise ValidationError(
                                f"Invalid jump condition '{cond}'. Expected one of {sorted(VALID_CONDITION_OPS)}",
                                line_idx,
                                node.emit_vanilla(),
                            )
                    elif opcode == "select":
                        cond = args[1]
                        if cond not in VALID_CONDITION_OPS:
                            raise ValidationError(
                                f"Invalid select condition '{cond}'. Expected one of {sorted(VALID_CONDITION_OPS)}",
                                line_idx,
                                node.emit_vanilla(),
                            )
                    continue

                raw_line = node.emit_vanilla()
                if "\n" in raw_line or "\r" in raw_line:
                    return cls.validate(cls._emit_ir_text(ir, label_table))
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                tokens = tokenize_mlog_line(stripped)
                if tokens:
                    jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)
                continue

            # Custom IRNode subclass fallback
            if isinstance(node, IRLabel):
                line_idx -= 1
                continue
            if isinstance(node, IRJump):
                addr = label_table.get(node.target, node.target)
                raw_line = (
                    node.emit_with_address(addr)
                    if isinstance(addr, int)
                    else f"jump {addr} {node.cond} {node.a} {node.b}"
                )
            elif isinstance(node, IRSet):
                fv = str(label_table[node.from_]) if node.from_ in label_table else node.from_
                raw_line = f"set {node.to} {fv}"
            else:
                raw_line = node.emit_vanilla()
            if "\n" in raw_line or "\r" in raw_line:
                return cls.validate(cls._emit_ir_text(ir, label_table))
            stripped = raw_line.strip()
            if stripped and not stripped.startswith("#"):
                tokens = tokenize_mlog_line(stripped)
                if tokens:
                    jump_count = cls._validate_tokens(tokens, line_idx, raw_line, jump_count)

    @staticmethod
    def _emit_ir_text(ir: Sequence[IRNode], label_table: dict[str, int]) -> str:
        lines: list[str] = []
        for node in ir:
            if type(node) is IRLabel:
                continue
            if type(node) is IRJump:
                addr = label_table[node.target] if node.target in label_table else int(node.target)
                lines.append(node.emit_with_address(addr))
            elif type(node) is IRSet:
                fv = str(label_table[node.from_]) if node.from_ in label_table else node.from_
                lines.append(f"set {node.to} {fv}")
            elif type(node) is IROp or type(node) is IRRaw:
                lines.append(node.emit_vanilla())
            elif isinstance(node, IRLabel):
                continue
            elif isinstance(node, IRJump):
                addr = label_table[node.target] if node.target in label_table else int(node.target)
                lines.append(node.emit_with_address(addr))
            elif isinstance(node, IRSet):
                fv = str(label_table[node.from_]) if node.from_ in label_table else node.from_
                lines.append(f"set {node.to} {fv}")
            else:
                lines.append(node.emit_vanilla())
        return "\n".join(lines)


MAX_LINK_NAME_UTF8_BYTES = 64

# Map of MLog opcodes to argument indices holding a hardware link/building target.
_LINK_OPERAND_INDICES: dict[str, int] = {
    "read": 1,
    "write": 1,
    "drawflush": 0,
    "printflush": 0,
    "control": 1,
    "sensor": 1,
    "radar": 4,
}


def check_link_name_warnings(ir: Sequence[IRNode]) -> list[str]:
    """Return non-fatal warnings for named hardware links exceeding 64 UTF-8 bytes.

    Mindustry v160.9+ enforces ``maxLinkNameLength = 64`` UTF-8 bytes in binary
    compressed ``LogicBlock`` link serialization (ADR-006), silently dropping
    longer names when pasted into schematics/processors even though plain-text
    ``LAssembler.read`` accepts them.
    """
    warnings: list[str] = []
    seen: set[str] = set()
    for node in ir:
        if type(node) is not IRRaw:
            continue
        arg_idx = _LINK_OPERAND_INDICES.get(node.opcode)
        if arg_idx is None or arg_idx >= len(node.args):
            continue
        token = node.args[arg_idx]
        if (
            not token
            or token in seen
            or token.startswith(("@", '"'))
            or token in ("null", "true", "false")
            or token.lstrip("-").replace(".", "", 1).isdigit()
        ):
            continue
        byte_len = len(token.encode("utf-8"))
        if byte_len > MAX_LINK_NAME_UTF8_BYTES:
            seen.add(token)
            warnings.append(
                f"link name '{token}' is {byte_len} UTF-8 bytes "
                f"(exceeds Mindustry v160.9+ LogicBlock binary limit of "
                f"{MAX_LINK_NAME_UTF8_BYTES} bytes)"
            )
    return warnings

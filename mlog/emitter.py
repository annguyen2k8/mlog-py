"""Two-pass label resolution and vanilla mlog emitter.

Pass 1: Computes instruction offsets and records label positions.
Pass 2: Resolves label references in jumps to numeric instruction indices.
"""


from .errors import CompileError
from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet

# Mindustry processor limits (from Mindustry source specifications)
MAX_INSTRUCTIONS = 1000
MAX_JUMPS = 500


class Emitter:
    """Emits vanilla mlog from IR with 2-pass label resolution."""

    def __init__(self, ir_instructions: list[IRNode]):
        self.ir_instructions = ir_instructions
        self.label_table: dict[str, int] = {}
        self.emitted_lines: list[str] = []

    def pass1_build_labels(self) -> dict[str, int]:
        """Pass 1: Build the label table and verify no duplicate labels."""
        self.label_table.clear()
        address = 0
        for instr in self.ir_instructions:
            if type(instr) is IRLabel:
                if instr.name in self.label_table:
                    raise CompileError(
                        f"Duplicate label: '{instr.name}'", instr.loc
                    )
                self.label_table[instr.name] = address
            elif (
                type(instr) is IRSet
                or type(instr) is IROp
                or type(instr) is IRRaw
                or type(instr) is IRJump
            ):
                address += 1
            elif isinstance(instr, IRLabel):
                if instr.name in self.label_table:
                    raise CompileError(
                        f"Duplicate label: '{instr.name}'", instr.loc
                    )
                self.label_table[instr.name] = address
            else:
                address += 1
        return self.label_table

    def pass2_emit(self, *, enforce_limits: bool = True) -> list[str]:
        """Pass 2: Resolve labels and emit canonical vanilla mlog lines."""
        self.emitted_lines.clear()
        emitted = self.emitted_lines
        emit_append = emitted.append
        labels = self.label_table
        jump_count = 0
        for instr in self.ir_instructions:
            if type(instr) is IRLabel:
                # Labels are not emitted in vanilla mlog
                continue
            elif type(instr) is IRJump:
                jump_count += 1
                target = instr.target
                if target in labels:
                    numeric_address = labels[target]
                elif target.isdigit() or (
                    target.startswith("-") and target[1:].isdigit()
                ):
                    numeric_address = int(target)
                else:
                    raise CompileError(
                        f"Undefined jump label: '{target}'", instr.loc
                    )
                emit_append(f"jump {numeric_address} {instr.cond} {instr.a} {instr.b}")

            elif type(instr) is IRSet:
                from_val = instr.from_
                if from_val in labels:
                    from_val = str(labels[from_val])
                emit_append(f"set {instr.to} {from_val}")

            elif type(instr) is IROp or type(instr) is IRRaw:
                emit_append(instr.emit_vanilla())

            elif isinstance(instr, IRLabel):
                continue

            elif isinstance(instr, IRJump):
                jump_count += 1
                target = instr.target
                if target in labels:
                    numeric_address = labels[target]
                elif target.isdigit() or (
                    target.startswith("-") and target[1:].isdigit()
                ):
                    numeric_address = int(target)
                else:
                    raise CompileError(
                        f"Undefined jump label: '{target}'", instr.loc
                    )
                emit_append(instr.emit_with_address(numeric_address))

            elif isinstance(instr, IRSet):
                from_val = instr.from_
                if from_val in labels:
                    from_val = str(labels[from_val])
                emit_append(f"set {instr.to} {from_val}")

            else:
                emit_append(instr.emit_vanilla())

        # Enforce Mindustry processor limits
        if enforce_limits:
            if len(self.emitted_lines) > MAX_INSTRUCTIONS:
                raise CompileError(
                    f"generated program contains {len(self.emitted_lines)} instructions; Mindustry limit is {MAX_INSTRUCTIONS}"
                )
            if jump_count > MAX_JUMPS:
                raise CompileError(
                    f"generated program contains {jump_count} jump instructions; Mindustry limit is {MAX_JUMPS}"
                )

        return self.emitted_lines


    def emit(self, *, enforce_limits: bool = True) -> tuple[str, dict[str, int]]:
        """Run both passes and return (mlog_text, label_table)."""
        self.pass1_build_labels()
        lines = self.pass2_emit(enforce_limits=enforce_limits)
        mlog_text = "\n".join(lines)
        if mlog_text:
            mlog_text += "\n"
        return mlog_text, self.label_table

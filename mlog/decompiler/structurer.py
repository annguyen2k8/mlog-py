"""Structured Control Flow Recovery Engine for Mindustry Logic (mlog).

Recovers high-level structured control flow (if, if/else, elif, while, break, continue)
from ControlFlowGraph without guessing. Fallbacks to UnstructuredNode on irreducible CFG
or unstructured jump patterns to guarantee semantic correctness.
"""

from collections.abc import Sequence
from typing import Any

from ._structurer_analysis import LoopInfo, _LoopLatchPlan, _StructurerAnalysisMixin
from ._structurer_regions import _VALID_CUTSCENE_ACTIONS, _StructurerRegionsMixin
from .cfg import BasicBlock, ControlFlowGraph, build_cfg
from .dataflow import DataflowTransformer
from .semantics import collect_program_defined_variables
from .structured_ir import StructuredNode, StructuredProgram, UnstructuredNode

__all__ = [
    "_VALID_CUTSCENE_ACTIONS",
    "CFGStructurer",
    "LoopInfo",
    "_LoopLatchPlan",
    "decompile_to_structured",
    "recover_expressions",
    "structure_cfg",
]


class CFGStructurer(_StructurerAnalysisMixin, _StructurerRegionsMixin):
    """Decompiles a ControlFlowGraph into a StructuredProgram."""

    def __init__(
        self,
        cfg: ControlFlowGraph,
        *,
        entry_address: int = 0,
        stop_address: int | None = None,
        excluded_ranges: Sequence[tuple[int, int]] = (),
        call_map: dict[int, tuple[Any, Any]] | None = None,
        absorbed_addresses: set[int] | None = None,
        return_addresses: set[int] | None = None,
        retval_var: str | None = None,
        is_function_body: bool = False,
    ):
        self.cfg = cfg
        self.blocks = sorted(cfg.blocks, key=lambda b: b.start_address)
        self.block_by_address: dict[int, BasicBlock] = {b.start_address: b for b in self.blocks}
        self.instructions = cfg.instructions
        self.n_instructions = len(cfg.instructions)
        self.defined_variables = collect_program_defined_variables(self.instructions)

        # Optional sub-region / function-aware hooks (default: whole program)
        self._entry_address = entry_address
        self._stop_address = self.n_instructions if stop_address is None else min(stop_address, self.n_instructions)
        self._excluded_ranges: tuple[tuple[int, int], ...] = tuple(excluded_ranges)
        self._call_map: dict[int, tuple[Any, Any]] = call_map or {}
        self._absorbed_addresses: set[int] = absorbed_addresses or set()
        self._return_addresses: set[int] = return_addresses or set()
        self._retval_var: str | None = retval_var
        self._is_function_body: bool = is_function_body

        # Analysis caches
        self.dom: dict[int, set[int]] = {}
        self.idom: dict[int, int] = {}
        self.loops: list[LoopInfo] = []
        self.loop_by_header: dict[int, LoopInfo] = {}
        self._rotated_continue_target: dict[int, int] = {}
        self._loop_latch_plans: dict[int, _LoopLatchPlan] = {}
        self._allow_epilogue_continue: bool = True
        self._used_epilogue_duplication: bool = False
        self._address_shift_positions: list[int] = []
        self.is_reducible = True
        self.unstructured_reasons: list[str] = []

        self._analyze()

    def structure(self, recover_expressions: bool = False) -> StructuredProgram:
        """Structure the entire CFG into a StructuredProgram."""
        if not self.blocks:
            return StructuredProgram(body=[], is_fully_structured=True, defined_variables=self.defined_variables)

        if not self.is_reducible:
            # Irreducible CFG: Do not guess! Emit fallback unstructured program
            region_instrs = self._region_instructions()
            return StructuredProgram(
                body=[
                    UnstructuredNode(
                        reason="; ".join(self.unstructured_reasons),
                        instructions=region_instrs,
                        defined_variables=self.defined_variables,
                    )
                ],
                is_fully_structured=False,
                unstructured_reasons=self.unstructured_reasons,
                instruction_by_address={i.address: i for i in region_instrs},
                defined_variables=self.defined_variables,
            )

        try:
            self._allow_epilogue_continue = True
            self._used_epilogue_duplication = False
            self._address_shift_positions = []
            body = self._structure_range(
                start_address=self._entry_address,
                stop_address=self._stop_address,
                loop_stack=[],
            )
            has_unstructured = self._has_unstructured_nodes(body)
            # Duplicating a loop epilogue or bottom exit-check expands a 1-slot
            # jump into multiple instructions. If any UnstructuredNode with raw
            # numeric jump targets remains in the region, re-structure without
            # epilogue duplication so absolute jump addresses never shift.
            if has_unstructured and self._used_epilogue_duplication:
                self._rotated_continue_target.clear()
                self._loop_latch_plans.clear()
                self._allow_epilogue_continue = False
                self._used_epilogue_duplication = False
                self._address_shift_positions = []
                body = self._structure_range(
                    start_address=self._entry_address,
                    stop_address=self._stop_address,
                    loop_stack=[],
                )
                has_unstructured = self._has_unstructured_nodes(body)
            if (has_unstructured or self._has_non_return_counter_write()) and self._has_unsafe_address_shift(body):
                region_instrs = self._region_instructions()
                inner_reasons = self._collect_unstructured_reasons(body)
                detail = f" ({'; '.join(inner_reasons)})" if inner_reasons else ""
                reason = f"Structured control flow shifts raw jump addresses in unstructured region{detail}"
                return StructuredProgram(
                    body=[
                        UnstructuredNode(
                            reason=reason,
                            instructions=region_instrs,
                            defined_variables=self.defined_variables,
                        )
                    ],
                    is_fully_structured=False,
                    unstructured_reasons=[reason],
                    instruction_by_address={i.address: i for i in region_instrs},
                    defined_variables=self.defined_variables,
                )
            region_instrs = self._region_instructions()
            all_reasons = list(
                dict.fromkeys([*self.unstructured_reasons, *self._collect_unstructured_reasons(body)])
            )
            prog = StructuredProgram(
                body=body,
                is_fully_structured=not has_unstructured,
                unstructured_reasons=all_reasons,
                instruction_by_address={i.address: i for i in region_instrs},
                defined_variables=self.defined_variables,
            )
            # Phase 3: Dataflow and Expression Recovery
            if recover_expressions and prog.is_fully_structured:
                prog = DataflowTransformer().transform_program(prog)
            return prog
        except Exception as e:  # noqa: BLE001 - zero-guessing fallback boundary preserves raw instructions
            # Fallback gracefully on any structuring ambiguity
            reason = f"Structuring fallback: {e!s}"
            region_instrs = self._region_instructions()
            return StructuredProgram(
                body=[
                    UnstructuredNode(
                        reason=reason,
                        instructions=region_instrs,
                        defined_variables=self.defined_variables,
                    )
                ],
                is_fully_structured=False,
                unstructured_reasons=[reason],
                instruction_by_address={i.address: i for i in region_instrs},
                defined_variables=self.defined_variables,
            )


    def _structure_range(
        self,
        start_address: int,
        stop_address: int,
        loop_stack: list[LoopInfo],
        deferred_else_target: int | None = None,
    ) -> list[StructuredNode]:
        """Structure instructions in [start_address, stop_address).

        ``deferred_else_target`` is the else-entry address of the enclosing
        ``if`` when this range is its then-body. A conditional jump that exits
        this range to exactly that address is the short-circuit false edge and
        must not be represented as a one-sided ``if``.
        """
        nodes: list[StructuredNode] = []
        curr_addr = start_address

        while curr_addr < stop_address:
            # Skip excluded function ranges when structuring global code
            if self._excluded_ranges and not self._is_function_body:
                skipped = False
                for f_start, f_end in self._excluded_ranges:
                    if f_start <= curr_addr <= f_end:
                        curr_addr = f_end + 1
                        skipped = True
                        break
                if skipped:
                    continue

            # Boundary check
            if curr_addr >= self.n_instructions:
                break

            instr = self.instructions[curr_addr]

            # Pattern A0: Guarded Rotated While Loop (jump EXIT !C; BODY; jump BODY C)
            rotated_match = self._match_guarded_rotated_loop(instr, stop_address, loop_stack)
            if rotated_match is not None:
                curr_addr = self._structure_rotated_loop(
                    curr_addr, stop_address, loop_stack, instr, rotated_match, nodes
                )
                continue

            # Pattern A: Natural Loop Header
            next_addr = self._structure_loop_header(curr_addr, stop_address, loop_stack, nodes)
            if next_addr is not None:
                curr_addr = next_addr
                continue

            # Pattern A1: Call Sites, Absorbed Call Setup, and Function Returns
            next_addr = self._structure_call_or_return(curr_addr, instr, nodes)
            if next_addr is not None:
                curr_addr = next_addr
                continue

            # Pattern B: Break & Continue (Unconditional)
            next_addr = self._structure_unconditional_jump(
                curr_addr, stop_address, loop_stack, instr, nodes
            )
            if next_addr is not None:
                curr_addr = next_addr
                continue

            # Pattern C: Conditional Branch (If / If-Else / Elif) & Conditional Break/Continue
            next_addr = self._structure_conditional_jump(
                curr_addr, stop_address, loop_stack, deferred_else_target, instr, nodes
            )
            if next_addr is not None:
                curr_addr = next_addr
                continue

            # Pattern D: Linear Instruction (set, op, wait, stop, end, etc.)
            nodes.append(self._make_instruction_node(instr))
            curr_addr += 1

        return nodes


def structure_cfg(cfg: ControlFlowGraph, recover_expressions: bool = False) -> StructuredProgram:
    """Structure a ControlFlowGraph into a StructuredProgram."""
    return CFGStructurer(cfg).structure(recover_expressions=recover_expressions)


def decompile_to_structured(
    mlog_text: str,
    filename: str = "<stdin>",
    recover_expressions: bool = False,
) -> StructuredProgram:
    """Convenience pipeline: parse mlog -> build CFG -> structure control flow."""
    cfg = build_cfg(mlog_text, filename=filename)
    return structure_cfg(cfg, recover_expressions=recover_expressions)


def recover_expressions(program: StructuredProgram) -> StructuredProgram:
    """Run Phase 3 dataflow analysis and expression recovery on a StructuredProgram."""
    return DataflowTransformer().transform_program(program)

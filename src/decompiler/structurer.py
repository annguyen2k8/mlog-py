"""Structured Control Flow Recovery Engine for Mindustry Logic (mlog).

Recovers high-level structured control flow (if, if/else, elif, while, break, continue)
from ControlFlowGraph without guessing. Fallbacks to UnstructuredNode on irreducible CFG
or unstructured jump patterns to guarantee semantic correctness.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Optional

from ..mlog_registry import REG_CUTSCENE_ACTIONS
from .cfg import BasicBlock, CFGEdge, ControlFlowGraph, build_cfg
from .dataflow import (
    DataflowTransformer,
    condition_to_expr,
    is_compiler_temporary,
    substitute_variable,
)
from .expression import (
    MLOG_TO_PY_BINARY_OPS,
    BinaryExpr,
    CallExpr,
    ConstantExpr,
    Expr,
    UnaryExpr,
    parse_operand_to_expr,
)
from .function_ir import CallNode, ReturnNode
from .instruction import MlogInstruction
from .semantics import (
    UNARY_LOGIC_OPS,
    collect_program_defined_variables,
    get_instruction_dest_vars,
    get_instruction_read_vars,
)
from .structured_ir import (
    AssignNode,
    BreakNode,
    ContinueNode,
    IfNode,
    InstructionNode,
    PassNode,
    StructuredNode,
    StructuredProgram,
    UnstructuredNode,
    WhileNode,
    condition_to_python,
)

_VALID_CUTSCENE_ACTIONS = frozenset(e.mlog_token for e in REG_CUTSCENE_ACTIONS.entries)


@dataclass
class LoopInfo:
    """Metadata describing a detected natural loop."""
    id: int
    header: BasicBlock
    latches: list[BasicBlock]
    blocks: set[BasicBlock]
    exit_blocks: list[BasicBlock]
    primary_exit: Optional[BasicBlock]
    header_address: int
    exit_address: int
    max_body_address: int


@dataclass(frozen=True)
class _LoopLatchPlan:
    """Verified continue/latch semantics for a single-latch loop."""
    latch_address: int
    epilogue_start: Optional[int] = None
    epilogue_instrs: tuple[MlogInstruction, ...] = ()
    needs_latch_exit_check: bool = False
    latch_instr: Optional[MlogInstruction] = None


class CFGStructurer:
    """Decompiles a ControlFlowGraph into a StructuredProgram."""

    def __init__(
        self,
        cfg: ControlFlowGraph,
        *,
        entry_address: int = 0,
        stop_address: Optional[int] = None,
        excluded_ranges: Sequence[tuple[int, int]] = (),
        call_map: Optional[dict[int, tuple[Any, Any]]] = None,
        absorbed_addresses: Optional[set[int]] = None,
        return_addresses: Optional[set[int]] = None,
        retval_var: Optional[str] = None,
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
        self._retval_var: Optional[str] = retval_var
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

    def _is_excluded(self, addr: int) -> bool:
        """Return True if addr lies inside an excluded function range."""
        for f_start, f_end in self._excluded_ranges:
            if f_start <= addr <= f_end:
                return True
        return False

    def _region_instructions(self) -> list[MlogInstruction]:
        """Return instructions belonging to this structurer's active region."""
        if (
            self._entry_address == 0
            and self._stop_address == self.n_instructions
            and not self._excluded_ranges
        ):
            return self.instructions
        return [
            instr
            for instr in self.instructions[self._entry_address : self._stop_address]
            if not self._is_excluded(instr.address)
        ]

    # -----------------------------------------------------------------------
    # Step 1: Dominators & Reducibility Analysis
    # -----------------------------------------------------------------------

    def _analyze(self):
        """Perform dominance and natural loop analysis."""
        if not self.blocks:
            return

        self._compute_dominators()
        self._detect_loops()
        self._check_reducibility()

    def _compute_dominators(self):
        """Compute dominator sets and immediate dominators using iterative dataflow on reachable blocks."""
        unreachable = set(self.cfg.get_unreachable_blocks())
        reachable = [b for b in self.blocks if b not in unreachable]
        if not reachable:
            return

        entry_id = reachable[0].id
        all_reachable_ids = {b.id for b in reachable}

        self.dom = {b.id: set(all_reachable_ids) for b in reachable}
        self.dom[entry_id] = {entry_id}

        changed = True
        while changed:
            changed = False
            for b in reachable:
                if b.id == entry_id:
                    continue
                # Only consider predecessors that are reachable
                preds = [p for p in b.predecessors if p.id in self.dom and p not in unreachable]
                if not preds:
                    new_dom = {b.id}
                else:
                    new_dom = {b.id} | set.intersection(*(self.dom[p.id] for p in preds))
                if new_dom != self.dom[b.id]:
                    self.dom[b.id] = new_dom
                    changed = True

        # Immediate dominators
        for b in reachable:
            if b.id == entry_id:
                continue
            strict_doms = self.dom[b.id] - {b.id}
            if strict_doms:
                # The idom is the strict dominator with maximum dominator set size
                self.idom[b.id] = max(strict_doms, key=lambda d: len(self.dom[d]))

    def _detect_loops(self):
        """Identify all natural loops from back-edges on reachable blocks."""
        unreachable = set(self.cfg.get_unreachable_blocks())
        back_edges: list[CFGEdge] = []
        for edge in self.cfg.edges:
            # Skip edges originating from or targeting dead code
            if edge.source in unreachable or edge.target in unreachable:
                continue

            # An edge is a natural back-edge if the target dominates the source
            if edge.target.id in self.dom.get(edge.source.id, set()):
                back_edges.append(edge)
            elif edge.target.start_address <= edge.source.start_address:
                # Backward jump where target does NOT dominate source -> Irreducible CFG!
                self.is_reducible = False
                self.unstructured_reasons.append(
                    f"Irreducible backward jump from block {edge.source.start_address} "
                    f"to {edge.target.start_address} (target does not dominate source)"
                )

        # Group back-edges by loop header
        loops_by_header_id: dict[int, list[BasicBlock]] = {}
        for edge in back_edges:
            loops_by_header_id.setdefault(edge.target.id, []).append(edge.source)

        for loop_counter, (header_id, latches) in enumerate(loops_by_header_id.items()):
            header_block = self.cfg.block_by_id[header_id]
            # Construct loop body using reverse CFG walk from latches
            loop_nodes: set[BasicBlock] = {header_block}
            stack = list(latches)
            while stack:
                curr = stack.pop()
                if curr not in loop_nodes:
                    loop_nodes.add(curr)
                    for pred in curr.predecessors:
                        if pred not in loop_nodes:
                            stack.append(pred)

            # Identify exit blocks
            exit_blocks: list[BasicBlock] = []
            for b in loop_nodes:
                for succ in b.successors:
                    if succ not in loop_nodes and succ not in exit_blocks:
                        exit_blocks.append(succ)

            # Determine primary exit and exit address
            primary_exit: Optional[BasicBlock] = None
            last_h = header_block.last_instruction
            if last_h and last_h.is_conditional_jump and last_h.jump_target is not None:
                target_b = self.block_by_address.get(last_h.jump_target)
                if target_b and target_b not in loop_nodes:
                    primary_exit = target_b

            max_body_addr = max(b.end_address for b in loop_nodes)
            if not primary_exit:
                # If header jump targets >= n_instructions, it is an exit to program end
                if (
                    last_h
                    and last_h.is_conditional_jump
                    and last_h.jump_target is not None
                    and last_h.jump_target >= self.n_instructions
                ):
                    exit_addr = last_h.jump_target
                else:
                    # Natural exit is block immediately following max body address (skipping excluded ranges)
                    next_addr = max_body_addr + 1
                    while next_addr < self._stop_address and self._is_excluded(next_addr):
                        for f_start, f_end in self._excluded_ranges:
                            if f_start <= next_addr <= f_end:
                                next_addr = f_end + 1
                                break
                    primary_exit = self.block_by_address.get(next_addr)
                    exit_addr = primary_exit.start_address if primary_exit else next_addr
            else:
                exit_addr = primary_exit.start_address

            loop_info = LoopInfo(
                id=loop_counter,
                header=header_block,
                latches=latches,
                blocks=loop_nodes,
                exit_blocks=exit_blocks,
                primary_exit=primary_exit,
                header_address=header_block.start_address,
                exit_address=exit_addr,
                max_body_address=max_body_addr,
            )
            self.loops.append(loop_info)
            self.loop_by_header[header_block.start_address] = loop_info

        # Sort loops by start address, and for identical start, larger body first (outer before inner)
        self.loops.sort(key=lambda l: (l.header_address, -l.max_body_address))

    def _check_reducibility(self):
        """Check for overlapping non-nested loops or multiple entries."""
        for i, l1 in enumerate(self.loops):
            for l2 in self.loops[i + 1 :]:
                if (l1.blocks & l2.blocks) and not (
                    l2.blocks.issubset(l1.blocks) or l1.blocks.issubset(l2.blocks)
                ):
                    # Overlapping loops: one must be a strict subset of the other
                    self.is_reducible = False
                    self.unstructured_reasons.append(
                        f"Irreducible interleaved loops between header {l1.header_address} "
                        f"and header {l2.header_address}"
                    )

    # -----------------------------------------------------------------------
    # Step 2: Recursive Structuring
    # -----------------------------------------------------------------------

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

    def _make_instruction_node(self, instr: MlogInstruction) -> StructuredNode:
        """Wrap an instruction as InstructionNode, or UnstructuredNode if semantics are invalid."""
        if instr.opcode == "cutscene" and (
            len(instr.args) != 5 or instr.args[0] not in _VALID_CUTSCENE_ACTIONS
        ):
            if not instr.args:
                reason = "Invalid cutscene instruction"
            elif instr.args[0] not in _VALID_CUTSCENE_ACTIONS:
                reason = f"Invalid cutscene action {instr.args[0]!r}"
            else:
                reason = f"Invalid cutscene arity {len(instr.args)} for action {instr.args[0]!r}"
            return UnstructuredNode(
                reason=reason,
                instructions=[instr],
                defined_variables=self.defined_variables,
            )
        return InstructionNode(instruction=instr, defined_variables=self.defined_variables)

    def _has_unstructured_nodes(self, nodes: list[StructuredNode]) -> bool:
        """Return True if any node in the AST is an UnstructuredNode."""
        for n in nodes:
            if isinstance(n, UnstructuredNode):
                return True
            if isinstance(n, IfNode):
                if self._has_unstructured_nodes(n.then_body) or self._has_unstructured_nodes(n.else_body):
                    return True
            elif isinstance(n, WhileNode) and self._has_unstructured_nodes(n.body):
                return True
        return False

    def _collect_unstructured_jump_refs(self, nodes: list[StructuredNode]) -> tuple[int, bool]:
        """Return (max_in_bounds_ref_addr, has_eof_jump) for raw jumps in UnstructuredNodes."""
        max_ref = -1
        has_eof = False

        def walk(ns: list[StructuredNode]) -> None:
            nonlocal max_ref, has_eof
            for n in ns:
                if isinstance(n, UnstructuredNode):
                    for instr in n.instructions:
                        if instr.is_jump and instr.jump_target is not None:
                            max_ref = max(max_ref, instr.address)
                            if instr.jump_target >= self.n_instructions:
                                has_eof = True
                            else:
                                max_ref = max(max_ref, instr.jump_target)
                elif isinstance(n, IfNode):
                    walk(n.then_body)
                    walk(n.else_body)
                elif isinstance(n, WhileNode):
                    walk(n.body)

        walk(nodes)
        return max_ref, has_eof

    def _collect_unstructured_reasons(self, nodes: list[StructuredNode]) -> list[str]:
        """Collect distinct UnstructuredNode reasons from *nodes* in order."""
        reasons: list[str] = []

        def walk(ns: list[StructuredNode]) -> None:
            for n in ns:
                if isinstance(n, UnstructuredNode):
                    if n.reason and n.reason not in reasons:
                        reasons.append(n.reason)
                elif isinstance(n, IfNode):
                    walk(n.then_body)
                    walk(n.else_body)
                elif isinstance(n, WhileNode):
                    walk(n.body)

        walk(nodes)
        return reasons

    def _has_non_return_counter_write(self) -> bool:
        """Return True if the region writes ``@counter`` outside function returns."""
        for instr in self._region_instructions():
            if instr.address in self._return_addresses:
                continue
            if "@counter" in get_instruction_dest_vars(instr):
                return True
        return False

    def _has_unsafe_address_shift(self, nodes: list[StructuredNode]) -> bool:
        """Return True if address-shifting structures threaten raw jump targets."""
        if not self._address_shift_positions:
            return False
        if self._has_non_return_counter_write():
            return True
        max_ref, has_eof = self._collect_unstructured_jump_refs(nodes)
        if max_ref < 0 and not has_eof:
            return False
        if has_eof:
            return True
        return any(pos < max_ref for pos in self._address_shift_positions)

    def _find_loop_max_gap_exit(
        self,
        loop: LoopInfo,
        loop_stack: list[LoopInfo],
    ) -> int:
        """Return the maximum in-bounds exit address targeted by jumps inside ``loop``."""
        outer_targets: set[int] = set()
        for outer_loop in loop_stack:
            outer_targets.add(outer_loop.header_address)
            outer_targets.add(outer_loop.exit_address)
            outer_rot = self._rotated_continue_target.get(outer_loop.id)
            if outer_rot is not None:
                outer_targets.add(outer_rot)
            outer_plan = self._loop_latch_plans.get(outer_loop.id)
            if outer_plan is not None:
                outer_targets.add(outer_plan.latch_address)
                if outer_plan.epilogue_start is not None:
                    outer_targets.add(outer_plan.epilogue_start)

        max_gap_exit = loop.exit_address
        for b in loop.blocks:
            for bi in b.instructions:
                if (
                    bi.address not in self._call_map
                    and bi.address not in self._return_addresses
                    and bi.is_jump
                    and bi.jump_target is not None
                    and loop.max_body_address + 1 < bi.jump_target < self.n_instructions
                    and bi.jump_target not in outer_targets
                ):
                    max_gap_exit = max(max_gap_exit, bi.jump_target)
        return max_gap_exit

    _INVERSE_JUMP_CONDS: ClassVar[dict[str, str]] = {
        "equal": "notEqual",
        "notEqual": "equal",
        "lessThan": "greaterThanEq",
        "greaterThanEq": "lessThan",
        "lessThanEq": "greaterThan",
        "greaterThan": "lessThanEq",
    }

    def _match_guarded_rotated_loop(
        self,
        guard_instr: MlogInstruction,
        stop_address: int,
        loop_stack: list[LoopInfo],
    ) -> Optional[tuple]:
        """Prove whether ``guard_instr`` is the entry guard of a rotated ``while`` loop.

        Matches the exact compiler-emitted guarded post-test pattern:
            G: jump EXIT (not C)
            H: BODY ...
            L: jump H C
            EXIT (= L + 1)

        Returns ``(loop, latch_instr)`` only when semantic equivalence to
        ``while C: BODY`` is mathematically proven (single conditional latch at
        ``L`` with exact inverse condition and identical operands, matching exit
        address with no skipped gap, and no internal jump bypassing ``L`` to
        jump directly to ``H``).
        """
        if not guard_instr.is_conditional_jump or guard_instr.jump_target is None:
            return None
        guard_cond = guard_instr.jump_condition or ""
        inv_cond = self._INVERSE_JUMP_CONDS.get(guard_cond)
        if inv_cond is None or len(guard_instr.args) < 4:
            return None

        fallthrough = guard_instr.address + 1
        if fallthrough >= stop_address or fallthrough not in self.loop_by_header:
            return None
        if any(l.header_address == fallthrough for l in loop_stack):
            return None

        loop = self.loop_by_header[fallthrough]
        if loop.max_body_address >= stop_address:
            return None
        if loop.exit_address > loop.max_body_address + 1:
            return None

        # Must be a bottom-tested loop with a single conditional latch at max_body_address
        if len(loop.latches) != 1:
            return None
        latch_instr = loop.latches[0].last_instruction
        if (
            latch_instr is None
            or latch_instr.address != loop.max_body_address
            or not latch_instr.is_conditional_jump
            or latch_instr.jump_target != loop.header_address
            or len(latch_instr.args) < 4
        ):
            return None

        # Header must not have its own exit jump (unless header == latch, i.e., empty body)
        header_instr = loop.header.last_instruction
        if (
            header_instr is not None
            and header_instr.address != latch_instr.address
            and header_instr.is_conditional_jump
            and (
                header_instr.jump_target == loop.exit_address
                or (
                    header_instr.jump_target is not None
                    and header_instr.jump_target >= self.n_instructions
                    and loop.exit_address >= self.n_instructions
                )
            )
        ):
            return None

        # Entry guard exit must match loop fallthrough exit (latch + 1)
        expected_exit = latch_instr.address + 1
        guard_target = guard_instr.jump_target
        exit_matches = (
            (guard_target == expected_exit and loop.exit_address == expected_exit)
            or (
                guard_target >= self.n_instructions
                and loop.exit_address >= self.n_instructions
                and expected_exit >= self.n_instructions
            )
        )
        if not exit_matches:
            return None

        # Exact inverse condition with identical operands
        if (
            latch_instr.jump_condition != inv_cond
            or guard_instr.args[2] != latch_instr.args[2]
            or guard_instr.args[3] != latch_instr.args[3]
        ):
            return None

        # Ensure no instruction in [H, L) jumps directly to H (bypassing latch check)
        for addr in range(fallthrough, latch_instr.address):
            if addr in self._call_map or addr in self._return_addresses:
                continue
            body_instr = self.instructions[addr]
            if body_instr.is_jump and body_instr.jump_target == loop.header_address:
                return None

        return loop, latch_instr

    @staticmethod
    def _is_loop_latch_target(loop: LoopInfo, target: int) -> bool:
        """Return True if ``target`` is a latch that unconditionally restarts the loop.

        Jumping to an unconditional ``jump header`` latch is semantically identical
        to a Python ``continue``: it skips the rest of the body and re-enters the
        loop at the header. A conditional latch cannot be treated this way because
        ``continue`` would bypass its condition check.
        """
        for latch in loop.latches:
            last = latch.last_instruction
            if last is None or last.address != target:
                continue
            if last.is_unconditional_jump and last.jump_target == loop.header_address:
                return True
        return False

    def _build_loop_latch_plan(
        self,
        loop: LoopInfo,
        latch_instr: Optional[MlogInstruction],
        *,
        needs_latch_exit_check: bool,
    ) -> Optional[_LoopLatchPlan]:
        """Build a verified latch/epilogue plan for single-latch loops.

        When a single-latch loop ends with a straight-line epilogue ``[U, L)``
        (such as ``op add i i step`` in ``for i in range(...)``) immediately
        before the loop back-edge ``L``, jumping to ``U`` is equivalent to
        executing ``[U, L)`` (plus the bottom exit check for unguarded
        bottom-tested ``while True`` loops) followed by ``continue``.
        """
        if not self._allow_epilogue_continue:
            return None
        if len(loop.latches) != 1 or loop.exit_address > loop.max_body_address + 1:
            return None
        latch_block = loop.latches[0]
        if (
            latch_instr is None
            or latch_instr.address != loop.max_body_address
            or not latch_instr.is_jump
            or latch_instr.jump_target != loop.header_address
        ):
            return None

        epilogue_start: Optional[int] = None
        epilogue_instrs: tuple[MlogInstruction, ...] = ()
        if (
            latch_block.start_address > loop.header_address
            and latch_block.start_address < latch_instr.address
        ):
            candidate_instrs = latch_block.instructions[:-1]
            if candidate_instrs and all(
                not ei.is_jump
                and not ei.is_terminal
                and ei.opcode not in ("end", "stop")
                and ei.address not in self._call_map
                and ei.address not in self._absorbed_addresses
                and ei.address not in self._return_addresses
                for ei in candidate_instrs
            ):
                epilogue_start = latch_block.start_address
                epilogue_instrs = tuple(candidate_instrs)

        return _LoopLatchPlan(
            latch_address=latch_instr.address,
            epilogue_start=epilogue_start,
            epilogue_instrs=epilogue_instrs,
            needs_latch_exit_check=needs_latch_exit_check,
            latch_instr=latch_instr if needs_latch_exit_check else None,
        )

    def _emit_continue_with_plan(
        self,
        loop: LoopInfo,
        jump_addr: int,
        *,
        include_epilogue: bool,
    ) -> list[StructuredNode]:
        """Emit a safe ``continue`` sequence for ``loop``, including epilogue/exit check if required."""
        emitted: list[StructuredNode] = []
        plan = self._loop_latch_plans.get(loop.id)
        if include_epilogue and plan is not None:
            for ei in plan.epilogue_instrs:
                emitted.append(self._make_instruction_node(ei))
                self._used_epilogue_duplication = True
        if plan is not None and plan.needs_latch_exit_check and plan.latch_instr is not None:
            self._used_epilogue_duplication = True
            li = plan.latch_instr
            exit_cond_str = condition_to_python(
                li.jump_condition or "always",
                li.args[2] if len(li.args) > 2 else "0",
                li.args[3] if len(li.args) > 3 else "0",
                invert=True,
            )
            exit_cond_expr = condition_to_expr(
                li.jump_condition or "always",
                li.args[2] if len(li.args) > 2 else "0",
                li.args[3] if len(li.args) > 3 else "0",
                invert=True,
            )
            emitted.append(
                IfNode(
                    condition_str=exit_cond_str,
                    then_body=[BreakNode(loop_id=loop.id, source_addresses=[li.address])],
                    else_body=[],
                    condition_expr=exit_cond_expr,
                    source_addresses=[li.address],
                )
            )
        emitted.append(ContinueNode(loop_id=loop.id, source_addresses=[jump_addr]))
        return emitted

    def _combine_and_expr(self, exprs: list[Optional[Expr]]) -> Optional[Expr]:
        """Combine condition expressions with logical ``and`` when all are known."""
        if not exprs or any(e is None for e in exprs):
            return None
        combined = exprs[0]
        for expr in exprs[1:]:
            combined = BinaryExpr("and", combined, expr)
        return combined

    def _contains_deferred_else(
        self,
        nodes: list[StructuredNode],
        target: int,
    ) -> bool:
        """Return True if a deferred conditional for ``target`` remains in ``nodes``."""
        for node in nodes:
            if isinstance(node, IfNode):
                if node.deferred_else_target == target:
                    return True
                if self._contains_deferred_else(node.then_body, target):
                    return True
                if self._contains_deferred_else(node.else_body, target):
                    return True
            elif isinstance(node, WhileNode) and self._contains_deferred_else(node.body, target):
                return True
        return False

    def _flatten_deferred_chain(
        self,
        node: IfNode,
        target: int,
    ) -> Optional[tuple]:
        """Flatten an exact chain of deferred conditionals into one condition.

        Returns ``(condition_texts, condition_exprs, final_then_body, addresses)``
        when ``node`` is a chain of conditionals whose false edges all target
        ``target``. Returns ``None`` when other statements interleave with the
        chain, because merging the conditions would change when those statements
        execute.
        """
        condition_texts: list[str] = []
        condition_exprs: list[Optional[Expr]] = []
        addresses: list[int] = []
        current = node

        while True:
            if (
                not isinstance(current, IfNode)
                or current.deferred_else_target != target
                or current.else_body
            ):
                return None
            condition_texts.append(current.condition_text)
            condition_exprs.append(current.condition_expr)
            addresses.extend(current.source_addresses)

            if (
                len(current.then_body) == 1
                and isinstance(current.then_body[0], IfNode)
                and current.then_body[0].deferred_else_target == target
            ):
                current = current.then_body[0]
                continue
            break

        if self._contains_deferred_else(current.then_body, target):
            return None
        return condition_texts, condition_exprs, current.then_body, addresses

    def _materialize_deferred(
        self,
        nodes: list[StructuredNode],
        target: int,
    ) -> list[StructuredNode]:
        """Replace deferred conditionals with raw jumps plus their structured bodies.

        A one-sided ``if`` would drop the false edge to the enclosing else entry.
        Emitting the exact conditional jump and then the statements that follow it
        preserves the original instruction addresses and control flow.
        """
        result: list[StructuredNode] = []
        for node in nodes:
            if isinstance(node, IfNode) and node.deferred_else_target == target:
                instr = None
                if node.source_addresses:
                    instr = self.instructions[node.source_addresses[0]]
                if instr is not None:
                    result.append(
                        UnstructuredNode(
                            reason=(
                                "Deferred conditional jump to enclosing else entry "
                                f"at address {target}"
                            ),
                            instructions=[instr],
                            defined_variables=self.defined_variables,
                        )
                    )
                result.extend(self._materialize_deferred(node.then_body, target))
            else:
                if isinstance(node, IfNode):
                    node.then_body = self._materialize_deferred(node.then_body, target)
                    node.else_body = self._materialize_deferred(node.else_body, target)
                elif isinstance(node, WhileNode):
                    node.body = self._materialize_deferred(node.body, target)
                result.append(node)
        return result

    def _structure_range(
        self,
        start_address: int,
        stop_address: int,
        loop_stack: list[LoopInfo],
        deferred_else_target: Optional[int] = None,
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

            # ---------------------------------------------------------------
            # Pattern A0: Guarded Rotated While Loop (jump EXIT !C; BODY; jump BODY C)
            # ---------------------------------------------------------------
            rotated_match = self._match_guarded_rotated_loop(instr, stop_address, loop_stack)
            if rotated_match is not None:
                loop, latch_instr = rotated_match
                max_gap_exit = self._find_loop_max_gap_exit(loop, loop_stack)
                if max_gap_exit > loop.max_body_address + 1:
                    raw_stop = min(max_gap_exit, stop_address, self.n_instructions)
                    gap_instructions = [
                        gi
                        for gi in self.instructions[curr_addr:raw_stop]
                        if not self._is_excluded(gi.address)
                    ]
                    nodes.append(
                        UnstructuredNode(
                            reason=(
                                "Loop exit at address "
                                f"{max_gap_exit} skips instructions "
                                f"[{loop.max_body_address + 1}, {max_gap_exit})"
                            ),
                            instructions=gap_instructions,
                            defined_variables=self.defined_variables,
                        )
                    )
                    curr_addr = raw_stop
                    continue
                cond_str = condition_to_python(
                    latch_instr.jump_condition or "always",
                    latch_instr.args[2],
                    latch_instr.args[3],
                    invert=False,
                )
                cond_expr = condition_to_expr(
                    latch_instr.jump_condition or "always",
                    latch_instr.args[2],
                    latch_instr.args[3],
                    invert=False,
                )
                if cond_str in ("True", "False") or (cond_expr is not None and cond_expr.is_constant):
                    self._address_shift_positions.append(curr_addr)
                self._rotated_continue_target[loop.id] = latch_instr.address
                latch_plan = self._build_loop_latch_plan(
                    loop,
                    latch_instr,
                    needs_latch_exit_check=False,
                )
                if latch_plan is not None:
                    self._loop_latch_plans[loop.id] = latch_plan
                try:
                    body_nodes = self._structure_range(
                        start_address=loop.header_address,
                        stop_address=latch_instr.address,
                        loop_stack=loop_stack + [loop],
                    )
                finally:
                    self._rotated_continue_target.pop(loop.id, None)
                    self._loop_latch_plans.pop(loop.id, None)

                if not body_nodes:
                    body_nodes = [PassNode()]

                nodes.append(
                    WhileNode(
                        condition_str=cond_str,
                        body=body_nodes,
                        loop_id=loop.id,
                        condition_expr=cond_expr,
                        source_addresses=sorted({instr.address, latch_instr.address}),
                    )
                )
                curr_addr = max(loop.max_body_address + 1, curr_addr + 1)
                continue

            # ---------------------------------------------------------------
            # Pattern A: Loop Header
            # ---------------------------------------------------------------
            if curr_addr in self.loop_by_header and not any(l.header_address == curr_addr for l in loop_stack):
                loop = self.loop_by_header[curr_addr]
                # Header condition
                header_instr = loop.header.last_instruction
                has_exit_jump = (
                    header_instr
                    and header_instr.is_conditional_jump
                    and (
                        header_instr.jump_target == loop.exit_address
                        or (
                            header_instr.jump_target is not None
                            and header_instr.jump_target >= self.n_instructions
                            and loop.exit_address >= self.n_instructions
                        )
                    )
                )

                # Body range: from body_start up to loop.max_body_address + 1
                # The final instruction of the loop is the latch back-edge jump (jump header always)
                # It is excluded from the body statements.
                latch_block = max(loop.latches, key=lambda b: b.end_address)
                body_stop = latch_block.end_address  # excludes latch jump at latch_block.end_address

                # A loop exit can skip instructions between the last body
                # instruction and the recorded exit address. Resuming at
                # max_body_address + 1 would execute that gap, which is
                # unreachable in the original program. Preserve the entire
                # range as raw instructions and resume exactly at the exit.
                max_gap_exit = self._find_loop_max_gap_exit(loop, loop_stack)

                if max_gap_exit > loop.max_body_address + 1:
                    raw_stop = min(max_gap_exit, stop_address, self.n_instructions)
                    gap_instructions = [
                        gi
                        for gi in self.instructions[curr_addr:raw_stop]
                        if not self._is_excluded(gi.address)
                    ]
                    reason_addr = max_gap_exit
                    nodes.append(
                        UnstructuredNode(
                            reason=(
                                "Loop exit at address "
                                f"{reason_addr} skips instructions "
                                f"[{loop.max_body_address + 1}, {reason_addr})"
                            ),
                            instructions=gap_instructions,
                            defined_variables=self.defined_variables,
                        )
                    )
                    curr_addr = raw_stop
                    continue

                header_has_special = any(
                    p.address in self._call_map
                    or p.address in self._absorbed_addresses
                    or p.address in self._return_addresses
                    for p in loop.header.instructions[:-1]
                )

                if has_exit_jump and not header_has_special:
                    # Inverted condition: loop executes while NOT (jump_to_exit)
                    cond_str = condition_to_python(
                        header_instr.jump_condition or "always",
                        header_instr.args[2] if len(header_instr.args) > 2 else "0",
                        header_instr.args[3] if len(header_instr.args) > 3 else "0",
                        invert=True,
                    )
                    cond_expr = condition_to_expr(
                        header_instr.jump_condition or "always",
                        header_instr.args[2] if len(header_instr.args) > 2 else "0",
                        header_instr.args[3] if len(header_instr.args) > 3 else "0",
                        invert=True,
                    )
                    # Check for pre-jump instructions inside loop header (e.g. temp calculations for condition)
                    pre_instrs = loop.header.instructions[:-1]
                    unhandled_pre_nodes = []

                    # Check variables read in the loop body outside the header
                    body_reads = set()
                    for b in loop.blocks:
                        for bi in b.instructions:
                            if bi.address != header_instr.address and bi.address not in [p.address for p in pre_instrs]:
                                body_reads.update(get_instruction_read_vars(bi, self.defined_variables))

                    later_pre_writes: set[str] = set()
                    for p_instr in reversed(pre_instrs):
                        inlined = False
                        p_reads = set(get_instruction_read_vars(p_instr, self.defined_variables))
                        has_intervening_write = bool(p_reads & later_pre_writes)
                        if p_instr.opcode == "op" and len(p_instr.args) >= 3:
                            dest = p_instr.args[1]
                            op_name = p_instr.args[0]
                            if (
                                not has_intervening_write
                                and op_name != "rand"
                                and dest in cond_expr.variables_used
                                and is_compiler_temporary(dest)
                                and dest not in body_reads
                                and dest not in later_pre_writes
                            ):
                                a_expr = parse_operand_to_expr(p_instr.args[2])
                                b_expr = parse_operand_to_expr(p_instr.args[3]) if len(p_instr.args) > 3 else ConstantExpr(0)
                                if op_name in MLOG_TO_PY_BINARY_OPS:
                                    py_op = MLOG_TO_PY_BINARY_OPS[op_name]
                                    sub_expr = BinaryExpr(py_op, a_expr, b_expr)
                                    cond_expr = substitute_variable(cond_expr, dest, sub_expr)
                                    cond_str = cond_expr.to_python()
                                    inlined = True
                                elif op_name in ("min", "max"):
                                    sub_expr = CallExpr(op_name, [a_expr, b_expr])
                                    cond_expr = substitute_variable(cond_expr, dest, sub_expr)
                                    cond_str = cond_expr.to_python()
                                    inlined = True
                                elif op_name == "not":
                                    sub_expr = UnaryExpr("~", a_expr)
                                    cond_expr = substitute_variable(cond_expr, dest, sub_expr)
                                    cond_str = cond_expr.to_python()
                                    inlined = True
                                else:
                                    call_args = [ConstantExpr(op_name), a_expr]
                                    if len(p_instr.args) > 3 and op_name not in UNARY_LOGIC_OPS:
                                        call_args.append(b_expr)
                                    sub_expr = CallExpr("op", call_args)
                                    cond_expr = substitute_variable(cond_expr, dest, sub_expr)
                                    cond_str = cond_expr.to_python()
                                    inlined = True
                        elif p_instr.opcode == "set" and len(p_instr.args) == 2:
                            dest = p_instr.args[0]
                            if (
                                not has_intervening_write
                                and dest in cond_expr.variables_used
                                and is_compiler_temporary(dest)
                                and dest not in body_reads
                                and dest not in later_pre_writes
                            ):
                                src_expr = parse_operand_to_expr(p_instr.args[1])
                                cond_expr = substitute_variable(cond_expr, dest, src_expr)
                                cond_str = cond_expr.to_python()
                                inlined = True
                        later_pre_writes.update(get_instruction_dest_vars(p_instr))
                        if not inlined:
                            unhandled_pre_nodes.insert(0, self._make_instruction_node(p_instr))

                    body_start = loop.header.end_address + 1
                    latch_instr_a = getattr(latch_block, "last_instruction", None)
                    is_cond_latch = bool(
                        latch_instr_a
                        and latch_instr_a.is_conditional_jump
                        and latch_instr_a.jump_target == loop.header_address
                        and (not header_instr or latch_instr_a.address != header_instr.address)
                    )
                    latch_plan_a = self._build_loop_latch_plan(
                        loop,
                        latch_instr_a,
                        needs_latch_exit_check=is_cond_latch,
                    )
                    if latch_plan_a is not None:
                        self._loop_latch_plans[loop.id] = latch_plan_a

                    if (
                        len(pre_instrs) > len(unhandled_pre_nodes)
                        or unhandled_pre_nodes
                        or is_cond_latch
                        or cond_str in ("True", "False")
                        or (cond_expr is not None and cond_expr.is_constant)
                    ):
                        self._address_shift_positions.append(curr_addr)

                    try:
                        if not unhandled_pre_nodes:
                            # Clean top-tested while loop: while not (exit_cond):
                            body_nodes = self._structure_range(
                                start_address=body_start,
                                stop_address=body_stop,
                                loop_stack=loop_stack + [loop],
                            )
                        else:
                            # Pre-instructions run before condition check on each iteration.
                            # Emit all pre-instructions in original order followed by break on
                            # the original exit condition so partially inlined temporaries are
                            # never dropped; Phase 3 DataflowTransformer inlines safe temps.
                            cond_str = "True"
                            cond_expr = ConstantExpr(True)
                            all_pre_nodes = [
                                self._make_instruction_node(p_instr)
                                for p_instr in pre_instrs
                            ]
                            exit_cond_str = condition_to_python(
                                header_instr.jump_condition or "always",
                                header_instr.args[2] if len(header_instr.args) > 2 else "0",
                                header_instr.args[3] if len(header_instr.args) > 3 else "0",
                                invert=False,
                            )
                            exit_cond_expr = condition_to_expr(
                                header_instr.jump_condition or "always",
                                header_instr.args[2] if len(header_instr.args) > 2 else "0",
                                header_instr.args[3] if len(header_instr.args) > 3 else "0",
                                invert=False,
                            )
                            break_node = IfNode(
                                condition_str=exit_cond_str,
                                then_body=[BreakNode(loop_id=loop.id, source_addresses=[header_instr.address])],
                                else_body=[],
                                condition_expr=exit_cond_expr,
                                source_addresses=[header_instr.address],
                            )
                            rest_body = self._structure_range(
                                start_address=body_start,
                                stop_address=body_stop,
                                loop_stack=loop_stack + [loop],
                            )
                            body_nodes = all_pre_nodes + [break_node] + rest_body
                    finally:
                        self._loop_latch_plans.pop(loop.id, None)
                else:
                    # Infinite loop (while True:) or bottom-tested loop with condition at latch
                    cond_str = "True"
                    cond_expr = ConstantExpr(True)
                    body_start = curr_addr
                    latch_instr_a = getattr(latch_block, "last_instruction", None)
                    is_bottom_cond = bool(
                        latch_instr_a
                        and latch_instr_a.is_conditional_jump
                        and latch_instr_a.jump_target == loop.header_address
                    )
                    if is_bottom_cond or has_exit_jump:
                        self._address_shift_positions.append(curr_addr)
                    latch_plan_a = self._build_loop_latch_plan(
                        loop,
                        latch_instr_a,
                        needs_latch_exit_check=is_bottom_cond,
                    )
                    if latch_plan_a is not None:
                        self._loop_latch_plans[loop.id] = latch_plan_a
                    try:
                        body_nodes = self._structure_range(
                            start_address=body_start,
                            stop_address=body_stop,
                            loop_stack=loop_stack + [loop],
                        )
                    finally:
                        self._loop_latch_plans.pop(loop.id, None)

                # Bottom-tested loop (do-while) support:
                # If loop has no header exit jump and its latch is conditional (jump header cond),
                # the loop repeats while latch condition is TRUE.
                # When latch condition is FALSE, loop exits (falls through to loop.exit_address).
                # In Python while True:, this is represented as: if not (latch_cond): break
                latch_instr = getattr(latch_block, "last_instruction", None)
                if (
                    latch_instr
                    and latch_instr.is_conditional_jump
                    and latch_instr.jump_target == loop.header_address
                    and (not has_exit_jump or not header_instr or latch_instr.address != header_instr.address)
                ):
                    cond_str_break = condition_to_python(
                        latch_instr.jump_condition or "always",
                        latch_instr.args[2] if len(latch_instr.args) > 2 else "0",
                        latch_instr.args[3] if len(latch_instr.args) > 3 else "0",
                        invert=True,
                    )
                    cond_expr_break = condition_to_expr(
                        latch_instr.jump_condition or "always",
                        latch_instr.args[2] if len(latch_instr.args) > 2 else "0",
                        latch_instr.args[3] if len(latch_instr.args) > 3 else "0",
                        invert=True,
                    )
                    break_if = IfNode(
                        condition_str=cond_str_break,
                        then_body=[BreakNode(loop_id=loop.id, source_addresses=[latch_instr.address])],
                        else_body=[],
                        condition_expr=cond_expr_break,
                        source_addresses=[latch_instr.address],
                    )
                    body_nodes.append(break_if)

                if not body_nodes:
                    body_nodes = [PassNode()]

                while_addrs: list[int] = []
                if has_exit_jump and header_instr:
                    while_addrs.append(header_instr.address)
                if hasattr(latch_block, "last_instruction") and latch_block.last_instruction:
                    while_addrs.append(latch_block.last_instruction.address)

                nodes.append(
                    WhileNode(
                        condition_str=cond_str,
                        body=body_nodes,
                        loop_id=loop.id,
                        condition_expr=cond_expr,
                        source_addresses=sorted(set(while_addrs)),
                    )
                )

                # Advance pointer to loop exit
                curr_addr = max(loop.max_body_address + 1, curr_addr + 1)
                continue

            # ---------------------------------------------------------------
            # Pattern A1: Call Sites, Absorbed Call Setup, and Function Returns
            # ---------------------------------------------------------------
            if curr_addr in self._call_map:
                cand, cs = self._call_map[curr_addr]
                args = [
                    parse_operand_to_expr(cs.arg_values.get(p, p))
                    for p in cand.parameters
                ]
                call_addrs = sorted(
                    set(cs.parameter_set_addresses)
                    | {cs.call_jump_address}
                    | ({cs.return_site_address} if cs.target_var else set())
                )
                nodes.append(
                    CallNode(
                        func_name=cand.name,
                        args=args,
                        target=cs.target_var,
                        source_addresses=call_addrs,
                    )
                )
                if cs.target_var and cs.return_site_address > curr_addr:
                    curr_addr = cs.return_site_address + 1
                else:
                    curr_addr += 1
                continue

            if curr_addr in self._absorbed_addresses:
                curr_addr += 1
                continue

            if self._is_function_body:
                is_ret = (
                    curr_addr in self._return_addresses
                    or (
                        instr.opcode == "set"
                        and len(instr.args) >= 2
                        and instr.args[0] == "@counter"
                    )
                )
                if is_ret:
                    ret_val_expr: Optional[Expr] = None
                    ret_addrs = [curr_addr]
                    if nodes and isinstance(nodes[-1], AssignNode):
                        last_assign = nodes[-1]
                        if self._retval_var and last_assign.target == self._retval_var:
                            ret_val_expr = last_assign.value
                            ret_addrs = sorted(set(ret_addrs) | set(last_assign.source_addresses))
                            nodes.pop()
                    elif nodes and isinstance(nodes[-1], InstructionNode):
                        last_instr = nodes[-1].instruction
                        if (
                            last_instr.opcode == "set"
                            and len(last_instr.args) >= 2
                            and self._retval_var
                            and last_instr.args[0] == self._retval_var
                        ):
                            ret_val_expr = parse_operand_to_expr(last_instr.args[1])
                            ret_addrs = sorted(set(ret_addrs) | {last_instr.address})
                            nodes.pop()

                    if nodes and isinstance(nodes[-1], ReturnNode) and ret_val_expr is None:
                        nodes[-1].source_addresses = sorted(set(nodes[-1].source_addresses) | set(ret_addrs))
                    else:
                        nodes.append(ReturnNode(value=ret_val_expr, source_addresses=ret_addrs))
                    curr_addr += 1
                    continue

            # ---------------------------------------------------------------
            # Pattern B: Break & Continue (Unconditional)
            # ---------------------------------------------------------------
            if instr.is_unconditional_jump and instr.jump_target is not None:
                target = instr.jump_target

                if loop_stack:
                    innermost_loop = loop_stack[-1]
                    rotated_continue = self._rotated_continue_target.get(innermost_loop.id)
                    latch_plan = self._loop_latch_plans.get(innermost_loop.id)
                    # Continue: targets innermost loop header, an unconditional latch,
                    # or the conditional latch of a proven guarded rotated while loop
                    is_direct_continue = (
                        (rotated_continue is not None and target == rotated_continue)
                        or (
                            rotated_continue is None
                            and (
                                target == innermost_loop.header_address
                                or self._is_loop_latch_target(innermost_loop, target)
                                or (
                                    latch_plan is not None
                                    and latch_plan.needs_latch_exit_check
                                    and target == latch_plan.latch_address
                                )
                            )
                        )
                    )
                    if is_direct_continue:
                        nodes.extend(
                            self._emit_continue_with_plan(
                                innermost_loop,
                                instr.address,
                                include_epilogue=False,
                            )
                        )
                        curr_addr += 1
                        continue

                    if (
                        latch_plan is not None
                        and latch_plan.epilogue_start is not None
                        and target == latch_plan.epilogue_start
                    ):
                        if target == stop_address and curr_addr == stop_address - 1:
                            self._address_shift_positions.append(curr_addr)
                            curr_addr += 1
                            continue
                        nodes.extend(
                            self._emit_continue_with_plan(
                                innermost_loop,
                                instr.address,
                                include_epilogue=True,
                            )
                        )
                        curr_addr += 1
                        continue

                    # Break: targets innermost loop exit or program end
                    if target == innermost_loop.exit_address or (
                        target >= self.n_instructions and innermost_loop.exit_address >= self.n_instructions
                    ):
                        nodes.append(BreakNode(loop_id=innermost_loop.id, source_addresses=[instr.address]))
                        curr_addr += 1
                        continue

                    # Target outer loop? Multi-level break/continue not supported in Python
                    is_outer_uncond = False
                    for outer_loop in loop_stack[:-1]:
                        outer_plan = self._loop_latch_plans.get(outer_loop.id)
                        outer_rotated = self._rotated_continue_target.get(outer_loop.id)
                        if (
                            target in (outer_loop.header_address, outer_loop.exit_address)
                            or (outer_rotated is not None and target == outer_rotated)
                            or (outer_plan is not None and target in (outer_plan.latch_address, outer_plan.epilogue_start))
                            or (target >= self.n_instructions and outer_loop.exit_address >= self.n_instructions)
                        ):
                            nodes.append(
                                UnstructuredNode(
                                    reason=f"Multi-level jump to outer loop at address {target}",
                                    instructions=[instr],
                                    defined_variables=self.defined_variables,
                                )
                            )
                            curr_addr += 1
                            is_outer_uncond = True
                            break
                    if is_outer_uncond:
                        continue

                # A jump past the final instruction is a program terminator.
                # Dropping it would make the following (unreachable) instructions
                # execute sequentially in the generated Python.
                if target >= self.n_instructions:
                    end_instr = MlogInstruction(
                        address=instr.address,
                        opcode="end",
                        args=(),
                        loc=instr.loc,
                        raw_text="end",
                    )
                    nodes.append(
                        InstructionNode(
                            instruction=end_instr,
                            defined_variables=self.defined_variables,
                        )
                    )
                    curr_addr += 1
                    continue

                # A jump to the exclusive end of this range is only a structured
                # fallthrough when it is the last instruction in the range. If
                # instructions remain between the jump and the range end, they are
                # unreachable and must stay behind a preserved jump.
                if target == stop_address and curr_addr == stop_address - 1:
                    self._address_shift_positions.append(curr_addr)
                    curr_addr += 1
                    continue

                # Any other forward jump crossing the enclosing scope boundary is
                # not a safe merge/break/continue equivalent. Preserve it verbatim
                # instead of silently dropping it or executing unreachable code.
                nodes.append(
                    UnstructuredNode(
                        reason=f"Unstructured unconditional jump to address {target}",
                        instructions=[instr],
                        defined_variables=self.defined_variables,
                    )
                )
                curr_addr += 1
                continue

            # ---------------------------------------------------------------
            # Pattern C: Conditional Branch (If / If-Else / Elif) & Conditional Break/Continue
            # ---------------------------------------------------------------
            if instr.is_conditional_jump and instr.jump_target is not None:
                jump_target = instr.jump_target
                fallthrough = curr_addr + 1

                # Check if this conditional jump is a loop continue or break statement
                if loop_stack:
                    innermost_loop = loop_stack[-1]
                    rotated_continue = self._rotated_continue_target.get(innermost_loop.id)
                    latch_plan = self._loop_latch_plans.get(innermost_loop.id)
                    is_direct_cond_continue = (
                        (rotated_continue is not None and jump_target == rotated_continue and jump_target > stop_address)
                        or (rotated_continue is None and jump_target == innermost_loop.header_address)
                        or (
                            latch_plan is not None
                            and latch_plan.needs_latch_exit_check
                            and jump_target == latch_plan.latch_address
                            and jump_target > stop_address
                        )
                    )
                    is_epilogue_cond_continue = (
                        latch_plan is not None
                        and latch_plan.epilogue_start is not None
                        and jump_target == latch_plan.epilogue_start
                        and jump_target > stop_address
                    )
                    if is_direct_cond_continue or is_epilogue_cond_continue:
                        # Conditional continue: if condition: [epilogue;] [if not C: break;] continue
                        cond_str = condition_to_python(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        cond_expr = condition_to_expr(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        self._address_shift_positions.append(curr_addr)
                        nodes.append(
                            IfNode(
                                condition_str=cond_str,
                                then_body=self._emit_continue_with_plan(
                                    innermost_loop,
                                    instr.address,
                                    include_epilogue=is_epilogue_cond_continue,
                                ),
                                else_body=[],
                                condition_expr=cond_expr,
                                source_addresses=[instr.address],
                            )
                        )
                        curr_addr += 1
                        continue

                    if jump_target == innermost_loop.exit_address or (
                        jump_target >= self.n_instructions and innermost_loop.exit_address >= self.n_instructions
                    ):
                        # Conditional break: if condition: break
                        cond_str = condition_to_python(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        cond_expr = condition_to_expr(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        self._address_shift_positions.append(curr_addr)
                        nodes.append(
                            IfNode(
                                condition_str=cond_str,
                                then_body=[BreakNode(loop_id=innermost_loop.id, source_addresses=[instr.address])],
                                else_body=[],
                                condition_expr=cond_expr,
                                source_addresses=[instr.address],
                            )
                        )
                        curr_addr += 1
                        continue

                    # Check outer loop targets
                    is_outer_jump = False
                    for outer_loop in loop_stack[:-1]:
                        outer_plan = self._loop_latch_plans.get(outer_loop.id)
                        outer_rotated = self._rotated_continue_target.get(outer_loop.id)
                        if (
                            jump_target in (outer_loop.header_address, outer_loop.exit_address)
                            or (outer_rotated is not None and jump_target == outer_rotated)
                            or (outer_plan is not None and jump_target in (outer_plan.latch_address, outer_plan.epilogue_start))
                            or (jump_target >= self.n_instructions and outer_loop.exit_address >= self.n_instructions)
                        ):
                            nodes.append(
                                UnstructuredNode(
                                    reason=f"Multi-level conditional jump to outer loop at address {jump_target}",
                                    instructions=[instr],
                                    defined_variables=self.defined_variables,
                                )
                            )
                            curr_addr += 1
                            is_outer_jump = True
                            break
                    if is_outer_jump:
                        continue

                # Backward jump not handled as a loop -> Unstructured
                if jump_target <= curr_addr:
                    nodes.append(
                        UnstructuredNode(
                            reason=f"Unstructured backward conditional jump to address {jump_target}",
                            instructions=[instr],
                            defined_variables=self.defined_variables,
                        )
                    )
                    curr_addr += 1
                    continue

                # If jump_target is outside the current scope boundary [start_address, stop_address):
                if jump_target > stop_address:
                    if jump_target >= self.n_instructions and not loop_stack:
                        # Top-level jump to end of program: if cond: end()
                        cond_str = condition_to_python(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        cond_expr = condition_to_expr(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=False,
                        )
                        end_instr = MlogInstruction(
                            address=instr.address,
                            opcode="end",
                            args=(),
                            loc=instr.loc,
                            raw_text="end",
                        )
                        self._address_shift_positions.append(curr_addr)
                        nodes.append(
                            IfNode(
                                condition_str=cond_str,
                                then_body=[InstructionNode(end_instr, defined_variables=self.defined_variables)],
                                else_body=[],
                                condition_expr=cond_expr,
                                source_addresses=[instr.address],
                            )
                        )
                        curr_addr += 1
                        continue

                    is_enclosing_else = (
                        deferred_else_target is not None
                        and jump_target == deferred_else_target
                        and stop_address + 1 == deferred_else_target
                    )
                    if is_enclosing_else and jump_target < self.n_instructions:
                        cond_str = condition_to_python(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=True,
                        )
                        cond_expr = condition_to_expr(
                            instr.jump_condition or "always",
                            instr.args[2] if len(instr.args) > 2 else "0",
                            instr.args[3] if len(instr.args) > 3 else "0",
                            invert=True,
                        )
                        sub_then = self._structure_range(
                            start_address=fallthrough,
                            stop_address=stop_address,
                            loop_stack=loop_stack,
                            deferred_else_target=deferred_else_target,
                        )
                        if not sub_then:
                            sub_then = [PassNode()]
                        nodes.append(
                            IfNode(
                                condition_str=cond_str,
                                then_body=sub_then,
                                else_body=[],
                                condition_expr=cond_expr,
                                source_addresses=[instr.address],
                                deferred_else_target=deferred_else_target,
                            )
                        )
                        curr_addr = stop_address
                        continue

                    # Cannot safely structure forward jump exceeding enclosing scope boundary without duplicating blocks
                    nodes.append(
                        UnstructuredNode(
                            reason=f"Conditional jump to address {jump_target} outside enclosing scope (stop_address={stop_address})",
                            instructions=[instr],
                            defined_variables=self.defined_variables,
                        )
                    )
                    curr_addr += 1
                    continue

                # C.1: Empty Branch (jump_target == fallthrough)
                if jump_target == fallthrough:
                    cond_str = condition_to_python(
                        instr.jump_condition or "always",
                        instr.args[2] if len(instr.args) > 2 else "0",
                        instr.args[3] if len(instr.args) > 3 else "0",
                        invert=True,
                    )
                    cond_expr = condition_to_expr(
                        instr.jump_condition or "always",
                        instr.args[2] if len(instr.args) > 2 else "0",
                        instr.args[3] if len(instr.args) > 3 else "0",
                        invert=True,
                    )
                    if cond_str in ("True", "False") or (cond_expr is not None and cond_expr.is_constant):
                        self._address_shift_positions.append(curr_addr)
                    nodes.append(IfNode(condition_str=cond_str, then_body=[PassNode()], else_body=[], condition_expr=cond_expr, source_addresses=[instr.address]))
                    curr_addr = jump_target
                    continue

                # C.2: Normal forward branching (fallthrough is then, jump_target is else or merge)
                cond_str = condition_to_python(
                    instr.jump_condition or "always",
                    instr.args[2] if len(instr.args) > 2 else "0",
                    instr.args[3] if len(instr.args) > 3 else "0",
                    invert=True,
                )
                cond_expr = condition_to_expr(
                    instr.jump_condition or "always",
                    instr.args[2] if len(instr.args) > 2 else "0",
                    instr.args[3] if len(instr.args) > 3 else "0",
                    invert=True,
                )

                # Check if 'then' branch ends with an unconditional jump skipping an 'else' branch:
                # Pattern: [fallthrough .. jump_target - 2], at jump_target - 1: jump M always (M > jump_target)
                last_then_instr = self.instructions[jump_target - 1]
                has_else = (
                    (jump_target - 1) not in self._call_map
                    and (jump_target - 1) not in self._return_addresses
                    and last_then_instr.is_unconditional_jump
                    and last_then_instr.jump_target is not None
                    and last_then_instr.jump_target > jump_target
                    and last_then_instr.jump_target <= stop_address
                )
                if has_else and loop_stack:
                    innermost = loop_stack[-1]
                    # If the jump at jump_target - 1 targets innermost loop exit, header,
                    # or rotated loop continue latch, it represents a break / continue
                    # statement inside the then-body, not an unconditional jump skipping
                    # an else branch — unless the instruction immediately before it is
                    # already an unconditional jump (in which case jump_target - 1 is
                    # the compiler's skip-else merge jump targeting the loop latch).
                    rotated_continue = self._rotated_continue_target.get(innermost.id)
                    if last_then_instr.jump_target in (innermost.exit_address, innermost.header_address):
                        has_else = False
                    elif (
                        rotated_continue is not None
                        and last_then_instr.jump_target == rotated_continue
                    ):
                        prev_is_uncond = (
                            jump_target - 2 >= fallthrough
                            and self.instructions[jump_target - 2].is_unconditional_jump
                        )
                        if not prev_is_uncond:
                            has_else = False

                if has_else:
                    merge_addr = last_then_instr.jump_target
                    then_stop = jump_target - 1  # exclude the skip-else jump

                    then_body = self._structure_range(
                        start_address=fallthrough,
                        stop_address=then_stop,
                        loop_stack=loop_stack,
                        deferred_else_target=jump_target,
                    )
                    if not then_body:
                        then_body = [PassNode()]

                    extra_addrs: list[int] = []
                    if len(then_body) == 1 and isinstance(then_body[0], IfNode):
                        flattened = self._flatten_deferred_chain(then_body[0], jump_target)
                        if flattened is not None:
                            inner_texts, inner_exprs, final_then, extra_addrs = flattened
                            cond_str = " and ".join(
                                f"({text})" for text in [cond_str] + inner_texts
                            )
                            cond_expr = self._combine_and_expr([cond_expr] + inner_exprs)
                            then_body = final_then

                    if self._contains_deferred_else(then_body, jump_target):
                        # When last_then_instr targets a valid loop break/continue
                        # target (e.g. a nested `continue` jumping to the loop
                        # epilogue after earlier statements in `then`), it is not a
                        # skip-else jump: fall back to the single-branch `if` form
                        # so `last_then_instr` structures cleanly as `continue`/`break`.
                        is_loop_target = False
                        if loop_stack:
                            innermost = loop_stack[-1]
                            inner_plan = self._loop_latch_plans.get(innermost.id)
                            inner_rot = self._rotated_continue_target.get(innermost.id)
                            if (
                                merge_addr in (innermost.exit_address, innermost.header_address)
                                or (inner_rot is not None and merge_addr == inner_rot)
                                or (inner_plan is not None and merge_addr in (inner_plan.latch_address, inner_plan.epilogue_start))
                            ):
                                is_loop_target = True
                        if is_loop_target:
                            has_else = False
                        else:
                            then_body = self._materialize_deferred(then_body, jump_target)

                if has_else:
                    else_body = self._structure_range(
                        start_address=jump_target,
                        stop_address=merge_addr,
                        loop_stack=loop_stack,
                    )
                    if not else_body:
                        else_body = [PassNode()]

                    # Check if else_body starts with an IfNode that shares merge_addr -> mark as elif
                    if len(else_body) == 1 and isinstance(else_body[0], IfNode):
                        else_body[0].is_elif = True

                    if cond_str in ("True", "False") or (cond_expr is not None and cond_expr.is_constant):
                        self._address_shift_positions.append(curr_addr)

                    nodes.append(
                        IfNode(
                            condition_str=cond_str,
                            then_body=then_body,
                            else_body=else_body,
                            condition_expr=cond_expr,
                            source_addresses=sorted(
                                set([instr.address, last_then_instr.address] + extra_addrs)
                            ),
                        )
                    )
                    curr_addr = merge_addr
                    continue

                if not has_else:
                    # Simple if without else: merge point is jump_target
                    then_body = self._structure_range(
                        start_address=fallthrough,
                        stop_address=jump_target,
                        loop_stack=loop_stack,
                    )
                    if not then_body:
                        then_body = [PassNode()]

                    if cond_str in ("True", "False") or (cond_expr is not None and cond_expr.is_constant):
                        self._address_shift_positions.append(curr_addr)

                    nodes.append(
                        IfNode(
                            condition_str=cond_str,
                            then_body=then_body,
                            else_body=[],
                            condition_expr=cond_expr,
                            source_addresses=[instr.address],
                        )
                    )
                    curr_addr = jump_target
                    continue


            # ---------------------------------------------------------------
            # Pattern D: Linear Instruction (set, op, wait, stop, end, etc.)
            # ---------------------------------------------------------------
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

"""Dominator, natural loop discovery, reducibility, and latch-plan helpers for CFGStructurer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

from .cfg import BasicBlock, CFGEdge, ControlFlowGraph
from .dataflow import condition_to_expr
from .instruction import MlogInstruction
from .structured_ir import (
    BreakNode,
    ContinueNode,
    IfNode,
    StructuredNode,
    condition_to_python,
)


@dataclass
class LoopInfo:
    """Metadata describing a detected natural loop."""
    id: int
    header: BasicBlock
    latches: list[BasicBlock]
    blocks: set[BasicBlock]
    exit_blocks: list[BasicBlock]
    primary_exit: BasicBlock | None
    header_address: int
    exit_address: int
    max_body_address: int


@dataclass(frozen=True)
class _LoopLatchPlan:
    """Verified continue/latch semantics for a single-latch loop."""
    latch_address: int
    epilogue_start: int | None = None
    epilogue_instrs: tuple[MlogInstruction, ...] = ()
    needs_latch_exit_check: bool = False
    latch_instr: MlogInstruction | None = None


class _StructurerAnalysisMixin:
    """Dominator analysis, natural loop detection, reducibility, and latch planning."""

    if TYPE_CHECKING:
        cfg: ControlFlowGraph
        blocks: list[BasicBlock]
        block_by_address: dict[int, BasicBlock]
        instructions: list[MlogInstruction]
        n_instructions: int
        _entry_address: int
        _stop_address: int
        _excluded_ranges: tuple[tuple[int, int], ...]
        _call_map: dict[int, tuple[Any, Any]]
        _absorbed_addresses: set[int]
        _return_addresses: set[int]
        dom: dict[int, set[int]]
        idom: dict[int, int]
        loops: list[LoopInfo]
        loop_by_header: dict[int, LoopInfo]
        _rotated_continue_target: dict[int, int]
        _loop_latch_plans: dict[int, _LoopLatchPlan]
        _allow_epilogue_continue: bool
        _used_epilogue_duplication: bool
        is_reducible: bool
        unstructured_reasons: list[str]

        def _make_instruction_node(self, instr: MlogInstruction) -> StructuredNode: ...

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
            primary_exit: BasicBlock | None = None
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
    ) -> tuple | None:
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
        latch_instr: MlogInstruction | None,
        *,
        needs_latch_exit_check: bool,
    ) -> _LoopLatchPlan | None:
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

        epilogue_start: int | None = None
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

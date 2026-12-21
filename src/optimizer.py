"""Optimizer interface and passes for Mindustry Logic IR.

Provides modular, conservative IR peephole and CFG optimization passes:
- C1: FallthroughJumpEliminationPass
- C2: JumpThreadingPass (added in Stage C2)
- C3: SelfCopyEliminationPass, SingleUseTempPropagationPass (added in Stage C3)
- C4: TempRegisterReusePass with CFG & liveness analysis (added in Stage C4)
- Pipeline: IROptimizerPipeline
"""

from dataclasses import dataclass, field
import math
from typing import Dict, List, Optional, Set, Tuple

from .compiler import ConstantFolder, fold_constants
from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet
from .mlog_registry import UNARY_LOGIC_OPS
from .validator import OPCODE_ARG_COUNTS

__all__ = [
    "IROptimizer",
    "PassThroughOptimizer",
    "FallthroughJumpEliminationPass",
    "JumpThreadingPass",
    "SelfCopyEliminationPass",
    "SingleUseTempPropagationPass",
    "IRBasicBlock",
    "IRCFG",
    "LivenessResult",
    "build_ir_cfg",
    "analyze_liveness",
    "TempRegisterReusePass",
    "IROptimizerPipeline",
    "ConstantFolder",
    "fold_constants",
]


def _is_numeric_target(target: str) -> bool:
    """Return True if a jump target token is a numeric instruction address."""
    if not target:
        return False
    return target.isdigit() or (target.startswith("-") and target[1:].isdigit())


def _collect_label_names(instructions: List[IRNode]) -> Tuple[Set[str], bool]:
    """Return (label_names, has_duplicates) for all IRLabel nodes."""
    names: Set[str] = set()
    for instr in instructions:
        if isinstance(instr, IRLabel):
            if instr.name in names:
                return names, True
            names.add(instr.name)
    return names, False


def _check_safe_layout(instructions: List[IRNode]) -> Tuple[bool, Set[str]]:
    """Return (is_unsafe, label_names) for IR layout-dependency checks.

    Conservatively marks IR unsafe when:
    - Duplicate IRLabel definitions exist.
    - Any IRJump uses a numeric target address.
    - Any instruction reads or modifies '@counter' outside the compiler's
      structured '__ret_<fn>' call/return protocol.
    """
    label_names, has_dups = _collect_label_names(instructions)
    if has_dups:
        return True, label_names

    ret_vars_written_labels_only: Dict[str, bool] = {}
    ret_vars_read_in_counter: Set[str] = set()
    other_var_uses: Set[str] = set()

    for instr in instructions:
        if isinstance(instr, IRJump):
            if _is_numeric_target(instr.target):
                return True, label_names
            if instr.cond != "always":
                if instr.a == "@counter" or instr.b == "@counter":
                    return True, label_names
                other_var_uses.add(instr.a)
                other_var_uses.add(instr.b)
        elif isinstance(instr, IROp):
            if instr.dest == "@counter" or instr.a == "@counter":
                return True, label_names
            if instr.op not in UNARY_LOGIC_OPS and instr.b == "@counter":
                return True, label_names
            other_var_uses.add(instr.dest)
            other_var_uses.add(instr.a)
            if instr.op not in UNARY_LOGIC_OPS:
                other_var_uses.add(instr.b)
        elif isinstance(instr, IRRaw):
            if "@counter" in instr.args:
                return True, label_names
            for arg in instr.args:
                other_var_uses.add(arg)
        elif isinstance(instr, IRSet):
            if instr.from_ == "@counter":
                return True, label_names
            if instr.to == "@counter":
                if not instr.from_.startswith("__ret_"):
                    return True, label_names
                ret_vars_read_in_counter.add(instr.from_)
            elif instr.to.startswith("__ret_"):
                if instr.from_ not in label_names:
                    return True, label_names
                ret_vars_written_labels_only.setdefault(instr.to, True)
            else:
                other_var_uses.add(instr.to)
                other_var_uses.add(instr.from_)

    for rv in ret_vars_read_in_counter:
        if rv in other_var_uses:
            return True, label_names
        if rv in ret_vars_written_labels_only and not ret_vars_written_labels_only[rv]:
            return True, label_names

    for rv in ret_vars_written_labels_only:
        if rv in other_var_uses:
            return True, label_names

    return False, label_names


def _has_unsafe_layout_dependencies(instructions: List[IRNode]) -> bool:
    """Return True if IR uses address-sensitive constructs outside compiler call protocol."""
    is_unsafe, _ = _check_safe_layout(instructions)
    return is_unsafe


def _is_compiler_temp(name: str) -> bool:
    """Return True if token is a compiler-generated temporary (__tmpN)."""
    return len(name) > 5 and name.startswith("__tmp") and name[5:].isdigit()


def _is_literal_or_constant_token(token: str, label_names: Set[str]) -> bool:
    """Return True if token is a literal, built-in constant, or label (not a mutable var)."""
    if not token:
        return True
    if token in label_names or token in ("true", "false", "null"):
        return True
    c0 = token[0]
    if c0 == '"':
        return len(token) >= 2 and token[-1] == '"'
    if c0 == "%":
        return True
    # Finite float literals never begin with '_', '@', or an alphabetic character.
    if c0 == "_" or c0 == "@" or c0.isalpha():
        return False
    if token.isdigit() or (c0 == "-" and token[1:].isdigit()):
        return True
    try:
        val = float(token)
        if math.isfinite(val):
            return True
    except ValueError:
        pass
    return False


# Single-destination IRRaw opcodes (opcode -> dest arg index) derived from metadata/validator specs.
_SINGLE_DEST_RAW_OPCODES: Dict[str, int] = {
    "read": 0,
    "sensor": 0,
    "select": 0,
    "getlink": 0,
    "packcolor": 0,
    "weathersense": 0,
    "getflag": 0,
    "bullet": 0,
    "lookup": 1,
    "getblock": 1,
    "fetch": 1,
    "spawn": 5,
    "radar": 6,
}

# Keyword / enum argument indices on known IRRaw opcodes that must never be substituted as operands.
_RAW_KEYWORD_INDICES: Dict[str, Set[int]] = {
    "control": {0},
    "draw": {0},
    "select": {1},
    "lookup": {0},
    "ulocate": {0},
    "ucontrol": {0},
    "radar": {0, 1, 2, 3, 5},
    "uradar": {0, 1, 2, 3},
    "query": {0, 1},
    "getblock": {0},
    "setblock": {0},
    "spawn": {0},
    "status": {0, 1},
    "setprop": {0},
    "fetch": {0},
    "setrule": {0},
    "weathersense": {0},
    "weatherset": {0},
    "effect": {0},
    "message": {0},
    "cutscene": {0},
    "makemarker": {0},
    "setmarker": {0},
    "ubind": {0},
}

# Block/device reference indices on known IRRaw opcodes.
_RAW_BLOCK_INDICES: Dict[str, Set[int]] = {
    "read": {1},
    "write": {1},
    "sensor": {1},
    "control": {1},
    "drawflush": {0},
    "printflush": {0},
    "radar": {4},
}


def _classify_ir_raw(instr: IRRaw) -> Tuple[List[int], Set[int], bool]:
    """Classify an IRRaw instruction using SSOT opcode arity and role tables.

    Returns (def_arg_indices, non_substitutable_read_indices, is_known_safe).
    If is_known_safe is False, the instruction acts as an opaque barrier.
    """
    op = instr.opcode
    args = instr.args
    expected_arity = OPCODE_ARG_COUNTS.get(op)
    if expected_arity is None or len(args) != expected_arity:
        return [], set(), False

    if op == "sync":
        # sync transmits a live variable externally; treat as conservative barrier.
        return [], set(), False

    def_indices: List[int] = []
    if op in _SINGLE_DEST_RAW_OPCODES:
        def_indices = [_SINGLE_DEST_RAW_OPCODES[op]]
    elif op == "uradar":
        def_indices = [6]
    elif op == "unpackcolor":
        def_indices = [0, 1, 2, 3]
    elif op == "ulocate":
        def_indices = [4, 5, 6, 7]
    elif op == "ucontrol":
        act = args[0] if args else ""
        if act == "getBlock":
            def_indices = [3, 4, 5]
        elif act == "within":
            def_indices = [4]
    elif op == "message":
        if len(args) >= 3 and args[2] != "@wait":
            def_indices = [2]
    elif op == "cutscene":
        if args and args[0] in ("active", "getHud"):
            def_indices = [1]

    non_sub = set(def_indices) | _RAW_KEYWORD_INDICES.get(op, set()) | _RAW_BLOCK_INDICES.get(op, set())
    if op == "ucontrol" and args and args[0] in ("itemDrop", "itemTake"):
        non_sub.add(1)
    if op == "ucontrol" and args and args[0] == "build":
        non_sub.add(3)

    return def_indices, non_sub, True


def _get_ir_defs_uses(
    instr: IRNode, label_names: Set[str]
) -> Tuple[List[str], List[str], bool]:
    """Return (defs, uses, is_opaque_barrier) for an IRNode."""
    if isinstance(instr, IRLabel):
        return [], [], False

    if isinstance(instr, IRSet):
        defs = [instr.to] if not _is_literal_or_constant_token(instr.to, label_names) else []
        uses = (
            [instr.from_]
            if not _is_literal_or_constant_token(instr.from_, label_names)
            else []
        )
        return defs, uses, False

    if isinstance(instr, IROp):
        defs = [instr.dest] if not _is_literal_or_constant_token(instr.dest, label_names) else []
        uses: List[str] = []
        if not _is_literal_or_constant_token(instr.a, label_names):
            uses.append(instr.a)
        if instr.op not in UNARY_LOGIC_OPS and not _is_literal_or_constant_token(instr.b, label_names):
            uses.append(instr.b)
        return defs, uses, False

    if isinstance(instr, IRJump):
        uses = []
        if instr.cond != "always":
            if not _is_literal_or_constant_token(instr.a, label_names):
                uses.append(instr.a)
            if not _is_literal_or_constant_token(instr.b, label_names):
                uses.append(instr.b)
        return [], uses, False

    if isinstance(instr, IRRaw):
        def_indices, _, is_known = _classify_ir_raw(instr)
        if not is_known:
            # Unknown raw instruction: treat all variable tokens as potential defs/uses + barrier
            tokens = [
                a for a in instr.args if not _is_literal_or_constant_token(a, label_names)
            ]
            return tokens, tokens, True
        def_set = set(def_indices)
        kw_set = _RAW_KEYWORD_INDICES.get(instr.opcode, set())
        defs = [
            instr.args[idx]
            for idx in def_indices
            if idx < len(instr.args)
            and not _is_literal_or_constant_token(instr.args[idx], label_names)
        ]
        uses = [
            arg
            for idx, arg in enumerate(instr.args)
            if idx not in def_set
            and idx not in kw_set
            and not _is_literal_or_constant_token(arg, label_names)
        ]
        return defs, uses, False

    return [], [], True


def _collect_referenced_labels(instructions: List[IRNode], label_names: Set[str]) -> Set[str]:
    """Return all label names referenced by IRJump targets or IRSet label assignments."""
    refs: Set[str] = set()
    for instr in instructions:
        if isinstance(instr, IRJump) and instr.target in label_names:
            refs.add(instr.target)
        elif isinstance(instr, IRSet) and instr.from_ in label_names:
            refs.add(instr.from_)
    return refs


def _compute_basic_block_ids(instructions: List[IRNode], label_names: Set[str]) -> List[int]:
    """Assign each instruction index a basic-block ID for local scope analysis.

    Unreferenced IRLabels do not split straight-line blocks; referenced labels,
    function entry labels (__fn_*), jumps, terminators, and unknown raw barriers do.
    """
    ref_labels = _collect_referenced_labels(instructions, label_names)
    n = len(instructions)
    bb_ids = [0] * n
    curr_bb = 0
    for idx, instr in enumerate(instructions):
        if isinstance(instr, IRLabel):
            if instr.name in ref_labels or instr.name.startswith("__fn_"):
                curr_bb += 1
            bb_ids[idx] = curr_bb
            continue
        bb_ids[idx] = curr_bb
        ends_block = False
        if isinstance(instr, IRJump):
            ends_block = True
        elif isinstance(instr, IRSet) and instr.to == "@counter":
            ends_block = True
        elif isinstance(instr, IRRaw):
            _, _, is_known = _classify_ir_raw(instr)
            if not is_known or instr.opcode in ("stop", "end"):
                ends_block = True
        if ends_block:
            curr_bb += 1
    return bb_ids


class IROptimizer:
    """Base interface for IR optimization passes."""

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        """Perform optimization and return transformed IR instructions."""
        raise NotImplementedError


class PassThroughOptimizer(IROptimizer):
    """Null optimizer for Phase 1 (preserves exact instructions)."""

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        return list(instructions)


class FallthroughJumpEliminationPass(IROptimizer):
    """C1: Eliminate unconditional jumps whose target is the next executable instruction.

    Preserves:
    - All conditional jumps (cond != 'always').
    - All IRLabel nodes (including labels referenced by IRSet).
    - Programs with numeric jump targets or non-protocol '@counter' accesses.
    """

    def _optimize_impl(self, ir: List[IRNode]) -> Tuple[List[IRNode], bool]:
        if not any(isinstance(x, IRJump) and x.cond == "always" for x in ir):
            return ir, False

        any_changed = False
        # Iterate until no more fallthrough unconditional jumps can be removed
        # (removing one jump can expose an immediately preceding jump to the same label).
        changed = True
        while changed:
            changed = False
            kept: List[IRNode] = []
            n = len(ir)
            for i, instr in enumerate(ir):
                if isinstance(instr, IRJump) and instr.cond == "always":
                    # Scan forward across consecutive IRLabels to see if target
                    # resolves to the exact address immediately following this jump.
                    is_fallthrough = False
                    j = i + 1
                    while j < n and isinstance(ir[j], IRLabel):
                        if ir[j].name == instr.target:
                            is_fallthrough = True
                            break
                        j += 1
                    if is_fallthrough:
                        changed = True
                        any_changed = True
                        continue
                kept.append(instr)
            ir = kept
        return ir, any_changed

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir or _has_unsafe_layout_dependencies(ir):
            return ir
        out, _ = self._optimize_impl(ir)
        return out


class JumpThreadingPass(IROptimizer):
    """C2: Conservative jump threading across pure unconditional jump chains.

    Transforms `jump L1 <cond>` -> `jump L2 <cond>` when L1's first executable
    instruction is `jump L2 always 0 0` (and no non-label instructions intervene).
    Handles unconditional jumps first, detects cycles without oscillating, and
    never crosses function entry labels, conditional jumps, or raw instructions.
    """

    def _optimize_impl(self, ir: List[IRNode]) -> Tuple[List[IRNode], bool]:
        # Map each IRLabel name to the index of the first non-label instruction at or after it,
        # and collect jump indices in the same pass.
        first_exec_idx: Dict[str, Optional[int]] = {}
        pending_labels: List[str] = []
        uncond_jumps: List[int] = []
        cond_jumps: List[int] = []
        for idx, instr in enumerate(ir):
            if isinstance(instr, IRLabel):
                pending_labels.append(instr.name)
            else:
                if pending_labels:
                    for lbl in pending_labels:
                        first_exec_idx[lbl] = idx
                    pending_labels.clear()
                if isinstance(instr, IRJump):
                    if instr.cond == "always":
                        uncond_jumps.append(idx)
                    else:
                        cond_jumps.append(idx)
        for lbl in pending_labels:
            first_exec_idx[lbl] = None

        if not uncond_jumps and not cond_jumps:
            return ir, False

        def resolve_chain(start_target: str) -> str:
            if start_target not in first_exec_idx:
                return start_target
            visited: Set[str] = {start_target}
            curr = start_target
            while True:
                if curr.startswith("__fn_"):
                    return curr
                exec_idx = first_exec_idx.get(curr)
                if exec_idx is None:
                    return curr
                target_instr = result[exec_idx]
                if not (isinstance(target_instr, IRJump) and target_instr.cond == "always"):
                    return curr
                nxt = target_instr.target
                if nxt not in first_exec_idx:
                    return curr
                if nxt in visited:
                    # Pure unconditional jump cycle: preserve start_target so
                    # repeated invocations remain strictly idempotent.
                    return start_target
                visited.add(nxt)
                curr = nxt

        result: List[IRNode] = list(ir)
        changed = False
        # Pass 1: thread unconditional jumps first.
        for idx in uncond_jumps:
            instr = result[idx]
            new_target = resolve_chain(instr.target)
            if new_target != instr.target:
                result[idx] = IRJump(
                    target=new_target,
                    cond=instr.cond,
                    a=instr.a,
                    b=instr.b,
                    loc=instr.loc,
                )
                changed = True

        # Pass 2: thread conditional jumps targeting unconditional jump chains.
        for idx in cond_jumps:
            instr = result[idx]
            new_target = resolve_chain(instr.target)
            if new_target != instr.target:
                result[idx] = IRJump(
                    target=new_target,
                    cond=instr.cond,
                    a=instr.a,
                    b=instr.b,
                    loc=instr.loc,
                )
                changed = True

        return (result, True) if changed else (ir, False)

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir or _has_unsafe_layout_dependencies(ir):
            return ir
        out, _ = self._optimize_impl(ir)
        return out


class SelfCopyEliminationPass(IROptimizer):
    """C3 (Part 1): Eliminate redundant self-assignments (`set x x`).

    Never removes assignments to special `@` registers (such as `@counter`),
    raw instructions, literals, or labels.
    """

    def _optimize_impl(
        self, ir: List[IRNode], label_names: Set[str]
    ) -> Tuple[List[IRNode], bool]:
        kept: List[IRNode] = []
        changed = False
        for instr in ir:
            if (
                isinstance(instr, IRSet)
                and instr.to == instr.from_
                and instr.to.isidentifier()
                and not instr.to.startswith("@")
                and instr.to not in ("true", "false", "null")
                and instr.to not in label_names
            ):
                changed = True
                continue
            kept.append(instr)
        return (kept, True) if changed else (ir, False)

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


class SingleUseTempPropagationPass(IROptimizer):
    """C3 (Part 2): Propagate single-use compiler temporaries (`__tmpN`) within a basic block.

    Supports three sound intra-block rewrites when a temporary has globally 1 def
    and <= 1 use (or 0 uses for dead pure temporaries):
    1. Dead pure temp elimination (`IRSet` / pure `IROp` with 0 uses).
    2. Forward copy propagation (`set __tmpK val; ... use(__tmpK)` -> `use(val)`).
    3. Direct-destination folding (`producer(__tmpK); ... set x __tmpK` -> `producer(x)`).

    Preserves side-effecting producers, evaluation order, special `@` registers,
    function call/return boundaries, branch/loop boundaries, and opaque IRRaw barriers.
    """

    def _optimize_impl(
        self, ir_in: List[IRNode], label_names: Set[str]
    ) -> Tuple[List[IRNode], bool]:
        n = len(ir_in)
        if n == 0:
            return ir_in, False

        # Basic block boundaries are invariant under Rules 1-3 (labels, jumps,
        # @counter writes, and opaque barriers are never inserted or removed).
        bb_ids = _compute_basic_block_ids(ir_in, label_names)
        ir: List[Optional[IRNode]] = list(ir_in)

        def_sites: Dict[str, List[int]] = {}
        use_sites: Dict[str, List[int]] = {}
        untouchable_temps: Set[str] = set()
        instr_defs: List[List[str]] = []
        instr_uses: List[List[str]] = []
        instr_barriers: List[bool] = []

        for idx, instr in enumerate(ir_in):
            defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
            instr_defs.append(defs)
            instr_uses.append(uses)
            instr_barriers.append(is_barrier)
            if is_barrier:
                for tok in defs:
                    if _is_compiler_temp(tok):
                        untouchable_temps.add(tok)
                for tok in uses:
                    if _is_compiler_temp(tok):
                        untouchable_temps.add(tok)
            for d in defs:
                if _is_compiler_temp(d):
                    def_sites.setdefault(d, []).append(idx)
            for u in uses:
                if _is_compiler_temp(u):
                    use_sites.setdefault(u, []).append(idx)

        if not def_sites:
            return ir_in, False

        any_changed = False
        sweep_changed = True
        while sweep_changed:
            sweep_changed = False
            for i in range(n):
                while ir[i] is not None:
                    instr = ir[i]
                    defs_i = instr_defs[i]
                    if len(defs_i) != 1:
                        break
                    tmp = defs_i[0]
                    if not _is_compiler_temp(tmp) or tmp in untouchable_temps:
                        break
                    d_sites = def_sites.get(tmp)
                    if not d_sites or len(d_sites) != 1:
                        break

                    uses_of_tmp = use_sites.get(tmp, ())

                    # 1. Dead pure temporary elimination
                    if len(uses_of_tmp) == 0:
                        is_pure_producer = False
                        if isinstance(instr, IRSet) and not instr.to.startswith("@"):
                            is_pure_producer = True
                        elif (
                            isinstance(instr, IROp)
                            and instr.op != "rand"
                            and not instr.dest.startswith("@")
                        ):
                            is_pure_producer = True
                        if is_pure_producer:
                            for u in instr_uses[i]:
                                if _is_compiler_temp(u):
                                    u_list = use_sites.get(u)
                                    if u_list and i in u_list:
                                        u_list.remove(i)
                            def_sites[tmp] = []
                            instr_defs[i] = []
                            instr_uses[i] = []
                            instr_barriers[i] = False
                            ir[i] = None
                            sweep_changed = True
                            any_changed = True
                        break

                    if len(uses_of_tmp) != 1:
                        break
                    j = uses_of_tmp[0]
                    if j <= i or bb_ids[j] != bb_ids[i]:
                        break

                    # Ensure no barrier exists between i and j
                    if any(instr_barriers[k] for k in range(i + 1, j)):
                        break

                    # 2. Forward copy propagation: set tmp val; ... use(tmp)
                    if isinstance(instr, IRSet):
                        val = instr.from_
                        # Never propagate special @ registers (@time, @counter, @unit, ...) or labels
                        if val.startswith("@") or val in label_names:
                            break
                        val_is_var = not _is_literal_or_constant_token(val, label_names)
                        if val_is_var and any(val in instr_defs[k] for k in range(i + 1, j)):
                            break

                        consumer = ir[j]
                        new_consumer: Optional[IRNode] = None
                        if isinstance(consumer, IRSet) and consumer.from_ == tmp:
                            new_consumer = IRSet(to=consumer.to, from_=val, loc=consumer.loc)
                        elif isinstance(consumer, IROp):
                            a_new = val if consumer.a == tmp else consumer.a
                            b_new = (
                                val
                                if (consumer.op not in UNARY_LOGIC_OPS and consumer.b == tmp)
                                else consumer.b
                            )
                            if a_new != consumer.a or b_new != consumer.b:
                                new_consumer = IROp(
                                    op=consumer.op,
                                    dest=consumer.dest,
                                    a=a_new,
                                    b=b_new,
                                    loc=consumer.loc,
                                )
                        elif isinstance(consumer, IRJump) and consumer.cond != "always":
                            a_new = val if consumer.a == tmp else consumer.a
                            b_new = val if consumer.b == tmp else consumer.b
                            if a_new != consumer.a or b_new != consumer.b:
                                new_consumer = IRJump(
                                    target=consumer.target,
                                    cond=consumer.cond,
                                    a=a_new,
                                    b=b_new,
                                    loc=consumer.loc,
                                )
                        elif isinstance(consumer, IRRaw):
                            _, non_sub, is_known = _classify_ir_raw(consumer)
                            if is_known:
                                new_args = list(consumer.args)
                                replaced = False
                                for arg_idx, arg_val in enumerate(new_args):
                                    if arg_val == tmp and arg_idx not in non_sub:
                                        new_args[arg_idx] = val
                                        replaced = True
                                if replaced:
                                    new_consumer = IRRaw(
                                        opcode=consumer.opcode,
                                        args=new_args,
                                        loc=consumer.loc,
                                    )

                        if new_consumer is not None:
                            ir[j] = new_consumer
                            new_uses_j: List[str] = []
                            for u in instr_uses[j]:
                                if u == tmp:
                                    if val_is_var:
                                        new_uses_j.append(val)
                                else:
                                    new_uses_j.append(u)
                            instr_uses[j] = new_uses_j
                            if val_is_var and _is_compiler_temp(val):
                                val_u = use_sites.get(val)
                                if val_u is not None and i in val_u:
                                    val_u[val_u.index(i)] = j
                            def_sites[tmp] = []
                            use_sites[tmp] = []
                            instr_defs[i] = []
                            instr_uses[i] = []
                            instr_barriers[i] = False
                            ir[i] = None
                            sweep_changed = True
                            any_changed = True
                            break

                    # 3. Direct-destination folding: producer(dest=tmp); ... set x tmp
                    consumer = ir[j]
                    if not isinstance(consumer, IRSet) or consumer.from_ != tmp:
                        break
                    x = consumer.to
                    if (
                        not x.isidentifier()
                        or x.startswith("@")
                        or x in ("true", "false", "null")
                        or x in label_names
                        or x.startswith("__ret_")
                    ):
                        break
                    # Ensure x is not read or written by any intervening instruction in (i, j)
                    if any(
                        x in instr_defs[k] or x in instr_uses[k] for k in range(i + 1, j)
                    ):
                        break

                    new_producer: Optional[IRNode] = None
                    if isinstance(instr, IROp) and instr.dest == tmp:
                        new_producer = IROp(
                            op=instr.op,
                            dest=x,
                            a=instr.a,
                            b=instr.b,
                            loc=instr.loc,
                        )
                    elif isinstance(instr, IRRaw):
                        def_indices, _, is_known = _classify_ir_raw(instr)
                        if is_known and instr.opcode in _SINGLE_DEST_RAW_OPCODES and len(def_indices) == 1:
                            d_idx = def_indices[0]
                            if instr.args[d_idx] == tmp:
                                new_args = list(instr.args)
                                new_args[d_idx] = x
                                new_producer = IRRaw(
                                    opcode=instr.opcode,
                                    args=new_args,
                                    loc=instr.loc,
                                )

                    if new_producer is not None:
                        ir[i] = new_producer
                        instr_defs[i] = [x]
                        def_sites[tmp] = []
                        use_sites[tmp] = []
                        instr_defs[j] = []
                        instr_uses[j] = []
                        instr_barriers[j] = False
                        ir[j] = None
                        sweep_changed = True
                        any_changed = True
                        if _is_compiler_temp(x):
                            def_sites.setdefault(x, []).append(i)
                            continue
                    break

        if not any_changed:
            return ir_in, False
        return [node for node in ir if node is not None], True

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


@dataclass
class IRBasicBlock:
    """Basic block over symbolic IR instructions for CFG and liveness analysis."""

    block_id: int
    start_idx: int
    end_idx: int
    instr_indices: List[int] = field(default_factory=list)
    succs: List[int] = field(default_factory=list)
    preds: List[int] = field(default_factory=list)
    use_set: Set[str] = field(default_factory=set)
    def_set: Set[str] = field(default_factory=set)
    live_in: Set[str] = field(default_factory=set)
    live_out: Set[str] = field(default_factory=set)


@dataclass
class IRCFG:
    """Control Flow Graph constructed over symbolic IR."""

    blocks: List[IRBasicBlock]
    idx_to_block: Dict[int, int]
    label_to_block: Dict[str, int]


@dataclass
class LivenessResult:
    """Liveness and interference analysis result for compiler temporaries (__tmpN)."""

    cfg: IRCFG
    interference: Dict[str, Set[str]]
    pinned_temps: Set[str]
    all_temps: List[str]


def build_ir_cfg(
    instructions: List[IRNode], label_names: Optional[Set[str]] = None
) -> IRCFG:
    """Construct basic blocks and directed CFG edges over symbolic IR.

    Models:
    - Sequential fallthrough edges
    - Conditional and unconditional IRJump edges
    - Compiler call/return edges (IRSet(__ret_<fn>, lbl) -> IRSet(@counter, __ret_<fn>))
    - Processor stop (halt) and end (restart at entry 0) edges
    """
    n = len(instructions)
    if n == 0:
        return IRCFG(blocks=[], idx_to_block={}, label_to_block={})

    label_to_idx: Dict[str, int] = {
        instr.name: i for i, instr in enumerate(instructions) if isinstance(instr, IRLabel)
    }

    # Map __ret_<fn> -> set of return-site label instruction indices
    ret_sites: Dict[str, Set[int]] = {}
    for instr in instructions:
        if (
            isinstance(instr, IRSet)
            and instr.to.startswith("__ret_")
            and instr.from_ in label_to_idx
        ):
            ret_sites.setdefault(instr.to, set()).add(label_to_idx[instr.from_])

    # Identify basic block leaders
    leaders: Set[int] = {0}
    for i, instr in enumerate(instructions):
        if isinstance(instr, IRLabel):
            leaders.add(i)
        elif isinstance(instr, IRJump):
            if i + 1 < n:
                leaders.add(i + 1)
        elif isinstance(instr, IRSet) and instr.to == "@counter":
            if i + 1 < n:
                leaders.add(i + 1)
        elif isinstance(instr, IRRaw) and instr.opcode in ("stop", "end"):
            if i + 1 < n:
                leaders.add(i + 1)

    sorted_leaders = sorted(leaders)
    blocks: List[IRBasicBlock] = []
    idx_to_block: Dict[int, int] = {}

    for b_id, start in enumerate(sorted_leaders):
        end = (sorted_leaders[b_id + 1] - 1) if (b_id + 1 < len(sorted_leaders)) else (n - 1)
        indices = list(range(start, end + 1))
        blk = IRBasicBlock(block_id=b_id, start_idx=start, end_idx=end, instr_indices=indices)
        blocks.append(blk)
        for idx in indices:
            idx_to_block[idx] = b_id

    label_to_block: Dict[str, int] = {
        lbl: idx_to_block[idx] for lbl, idx in label_to_idx.items()
    }

    def _add_edge(src_id: int, dst_id: int) -> None:
        if dst_id not in blocks[src_id].succs:
            blocks[src_id].succs.append(dst_id)
        if src_id not in blocks[dst_id].preds:
            blocks[dst_id].preds.append(src_id)

    for blk in blocks:
        last = instructions[blk.end_idx]
        if isinstance(last, IRJump):
            if last.target in label_to_block:
                _add_edge(blk.block_id, label_to_block[last.target])
            if last.cond != "always" and blk.end_idx + 1 < n:
                _add_edge(blk.block_id, idx_to_block[blk.end_idx + 1])
        elif isinstance(last, IRSet) and last.to == "@counter":
            for r_idx in sorted(ret_sites.get(last.from_, ())):
                _add_edge(blk.block_id, idx_to_block[r_idx])
        elif isinstance(last, IRRaw) and last.opcode == "stop":
            pass
        elif isinstance(last, IRRaw) and last.opcode == "end":
            # end restarts processor execution at instruction 0
            _add_edge(blk.block_id, 0)
        else:
            if blk.end_idx + 1 < n:
                _add_edge(blk.block_id, idx_to_block[blk.end_idx + 1])

    return IRCFG(blocks=blocks, idx_to_block=idx_to_block, label_to_block=label_to_block)


def analyze_liveness(
    instructions: List[IRNode], label_names: Optional[Set[str]] = None
) -> LivenessResult:
    """Compute backward liveness and interference graph for compiler temporaries (__tmpN)."""
    if label_names is None:
        label_names, _ = _collect_label_names(instructions)
    cfg = build_ir_cfg(instructions, label_names=label_names)
    if not instructions:
        return LivenessResult(cfg=cfg, interference={}, pinned_temps=set(), all_temps=[])

    instr_t_info: List[Tuple[List[str], List[str], bool]] = []
    all_temps: List[str] = []
    seen_temps: Set[str] = set()

    for instr in instructions:
        defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
        t_defs = [d for d in defs if _is_compiler_temp(d)]
        t_uses = [u for u in uses if _is_compiler_temp(u)]
        instr_t_info.append((t_defs, t_uses, is_barrier))
        for tok in t_uses:
            if tok not in seen_temps:
                seen_temps.add(tok)
                all_temps.append(tok)
        for tok in t_defs:
            if tok not in seen_temps:
                seen_temps.add(tok)
                all_temps.append(tok)

    # Compute per-block upward-exposed use_set and def_set (restricted to __tmpN)
    for blk in cfg.blocks:
        for idx in blk.instr_indices:
            t_defs, t_uses, _ = instr_t_info[idx]
            for u in t_uses:
                if u not in blk.def_set:
                    blk.use_set.add(u)
            for d in t_defs:
                blk.def_set.add(d)

    # Backward dataflow fixed-point iteration
    changed = True
    while changed:
        changed = False
        for blk in reversed(cfg.blocks):
            new_out: Set[str] = set()
            for succ_id in blk.succs:
                new_out |= cfg.blocks[succ_id].live_in
            new_in = blk.use_set | (new_out - blk.def_set)
            if new_out != blk.live_out or new_in != blk.live_in:
                blk.live_out = new_out
                blk.live_in = new_in
                changed = True

    interference: Dict[str, Set[str]] = {t: set() for t in all_temps}
    pinned: Set[str] = set()

    # Any temporary live-in at program entry may be read before definition -> pin it
    if cfg.blocks:
        pinned.update(cfg.blocks[0].live_in)

    def _add_interference(a: str, b: str) -> None:
        if a != b:
            interference.setdefault(a, set()).add(b)
            interference.setdefault(b, set()).add(a)

    # Intra-block backward sweep to build exact interference edges
    for blk in cfg.blocks:
        live = set(blk.live_out)
        for idx in reversed(blk.instr_indices):
            t_defs, t_uses, is_barrier = instr_t_info[idx]

            if is_barrier:
                pinned.update(live)
                pinned.update(t_defs)
                pinned.update(t_uses)

            for d in t_defs:
                for v in live:
                    _add_interference(d, v)
                for d2 in t_defs:
                    _add_interference(d, d2)
                if len(t_defs) > 1:
                    for u in t_uses:
                        _add_interference(d, u)

            for d in t_defs:
                live.discard(d)
            for u in t_uses:
                live.add(u)

    return LivenessResult(
        cfg=cfg,
        interference=interference,
        pinned_temps=pinned,
        all_temps=all_temps,
    )


def _rewrite_ir_temps(
    instructions: List[IRNode], mapping: Dict[str, str], label_names: Set[str]
) -> List[IRNode]:
    """Rewrite compiler temporary register names in IR nodes according to mapping."""
    if not mapping:
        return list(instructions)

    out: List[IRNode] = []
    for instr in instructions:
        if isinstance(instr, IRSet):
            new_to = mapping.get(instr.to, instr.to)
            new_from = (
                instr.from_
                if instr.from_ in label_names
                else mapping.get(instr.from_, instr.from_)
            )
            if new_to != instr.to or new_from != instr.from_:
                out.append(IRSet(to=new_to, from_=new_from, loc=instr.loc))
            else:
                out.append(instr)
        elif isinstance(instr, IROp):
            new_dest = mapping.get(instr.dest, instr.dest)
            new_a = mapping.get(instr.a, instr.a)
            new_b = (
                instr.b
                if instr.op in UNARY_LOGIC_OPS
                else mapping.get(instr.b, instr.b)
            )
            if new_dest != instr.dest or new_a != instr.a or new_b != instr.b:
                out.append(
                    IROp(op=instr.op, dest=new_dest, a=new_a, b=new_b, loc=instr.loc)
                )
            else:
                out.append(instr)
        elif isinstance(instr, IRJump):
            if instr.cond == "always":
                out.append(instr)
            else:
                new_a = mapping.get(instr.a, instr.a)
                new_b = mapping.get(instr.b, instr.b)
                if new_a != instr.a or new_b != instr.b:
                    out.append(
                        IRJump(
                            target=instr.target,
                            cond=instr.cond,
                            a=new_a,
                            b=new_b,
                            loc=instr.loc,
                        )
                    )
                else:
                    out.append(instr)
        elif isinstance(instr, IRRaw):
            _, _, is_known = _classify_ir_raw(instr)
            if not is_known:
                out.append(instr)
                continue
            kw_set = _RAW_KEYWORD_INDICES.get(instr.opcode, set())
            new_args = list(instr.args)
            changed = False
            for idx, arg in enumerate(new_args):
                if idx not in kw_set and arg in mapping:
                    new_args[idx] = mapping[arg]
                    changed = True
            if changed:
                out.append(IRRaw(opcode=instr.opcode, args=new_args, loc=instr.loc))
            else:
                out.append(instr)
        else:
            out.append(instr)
    return out


class TempRegisterReusePass(IROptimizer):
    """C4: Liveness-scoped compiler temporary (__tmpN) register reuse via graph coloring.

    Only reuses __tmpN registers when non-overlapping live ranges are proven across
    the full IR CFG (including branches, loop back-edges, and function call/return paths).
    Never reuses registers across opaque raw MLOG barriers or unsafe @counter/numeric jumps.
    """

    def _optimize_impl(
        self, ir: List[IRNode], label_names: Set[str]
    ) -> Tuple[List[IRNode], bool]:
        has_any_temp = False
        for instr in ir:
            if isinstance(instr, IRSet):
                if _is_compiler_temp(instr.to) or _is_compiler_temp(instr.from_):
                    has_any_temp = True
                    break
            elif isinstance(instr, IROp):
                if _is_compiler_temp(instr.dest) or _is_compiler_temp(instr.a) or (
                    instr.op not in UNARY_LOGIC_OPS and _is_compiler_temp(instr.b)
                ):
                    has_any_temp = True
                    break
            elif isinstance(instr, IRJump):
                if instr.cond != "always" and (
                    _is_compiler_temp(instr.a) or _is_compiler_temp(instr.b)
                ):
                    has_any_temp = True
                    break
            elif isinstance(instr, IRRaw):
                if any(_is_compiler_temp(a) for a in instr.args):
                    has_any_temp = True
                    break
        if not has_any_temp:
            return ir, False

        liveness = analyze_liveness(ir, label_names=label_names)
        if not liveness.all_temps:
            return ir, False

        reserved_colors: Set[int] = {
            int(t[5:]) for t in liveness.pinned_temps if _is_compiler_temp(t)
        }
        assigned_color: Dict[str, int] = {}

        for tmp in liveness.all_temps:
            if tmp in liveness.pinned_temps:
                continue
            forbidden = set(reserved_colors)
            for nbr in liveness.interference.get(tmp, ()):
                if nbr in assigned_color:
                    forbidden.add(assigned_color[nbr])
            color = 0
            while color in forbidden:
                color += 1
            assigned_color[tmp] = color

        mapping: Dict[str, str] = {
            tmp: f"__tmp{color}"
            for tmp, color in assigned_color.items()
            if f"__tmp{color}" != tmp
        }
        if not mapping:
            return ir, False

        return _rewrite_ir_temps(ir, mapping, label_names), True

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


class IROptimizerPipeline(IROptimizer):
    """Deterministic IR optimization pipeline.

    Phase 1 (bounded fixed-point):
      1. SelfCopyEliminationPass
      2. SingleUseTempPropagationPass
      3. SelfCopyEliminationPass (skipped when pass 2 made no changes)
      4. JumpThreadingPass
      5. FallthroughJumpEliminationPass
    Phase 2 (post-peephole, single pass):
      6. TempRegisterReusePass
    """

    def __init__(self, passes: Optional[List[IROptimizer]] = None, max_iterations: int = 8):
        self._custom_passes = passes is not None
        self.passes: List[IROptimizer] = (
            list(passes)
            if passes is not None
            else [
                SelfCopyEliminationPass(),
                SingleUseTempPropagationPass(),
                SelfCopyEliminationPass(),
                JumpThreadingPass(),
                FallthroughJumpEliminationPass(),
            ]
        )
        self.register_reuse_pass = TempRegisterReusePass()
        self.max_iterations = max_iterations

    def optimize(self, instructions: List[IRNode]) -> List[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir

        if self._custom_passes:
            for _ in range(self.max_iterations):
                prev = list(ir)
                for p in self.passes:
                    ir = p.optimize(ir)
                if ir == prev:
                    break
            return ir

        self_copy1 = self.passes[0]
        single_use = self.passes[1]
        self_copy2 = self.passes[2]
        jump_thread = self.passes[3]
        fallthrough = self.passes[4]

        for _ in range(self.max_iterations):
            ir, _ = self_copy1._optimize_impl(ir, label_names)
            ir, c2 = single_use._optimize_impl(ir, label_names)
            c2b = False
            if c2:
                ir, c2b = self_copy2._optimize_impl(ir, label_names)
            ir, c3 = jump_thread._optimize_impl(ir)
            ir, c4 = fallthrough._optimize_impl(ir)
            # SingleUseTempPropagationPass already reaches its own fixed point;
            # if nothing after it mutates IR, the full Phase 1 pipeline has converged.
            if not (c2b or c3 or c4):
                break

        ir, _ = self.register_reuse_pass._optimize_impl(ir, label_names)
        return ir

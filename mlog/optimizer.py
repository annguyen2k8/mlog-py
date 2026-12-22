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
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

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
        if type(instr) is IRLabel:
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
    label_names: Set[str] = set()
    for instr in instructions:
        if type(instr) is IRLabel:
            if instr.name in label_names:
                return True, label_names
            label_names.add(instr.name)

    ret_vars_written_labels_only: Dict[str, bool] = {}
    ret_vars_read_in_counter: Set[str] = set()
    other_var_uses: Set[str] = set()

    for instr in instructions:
        it = type(instr)
        if it is IRJump:
            if _is_numeric_target(instr.target):
                return True, label_names
            if instr.cond != "always":
                if instr.a == "@counter" or instr.b == "@counter":
                    return True, label_names
                other_var_uses.add(instr.a)
                other_var_uses.add(instr.b)
        elif it is IROp:
            if instr.dest == "@counter" or instr.a == "@counter":
                return True, label_names
            is_unary = instr.op in UNARY_LOGIC_OPS
            if not is_unary and instr.b == "@counter":
                return True, label_names
            other_var_uses.add(instr.dest)
            other_var_uses.add(instr.a)
            if not is_unary:
                other_var_uses.add(instr.b)
        elif it is IRRaw:
            if "@counter" in instr.args:
                return True, label_names
            for arg in instr.args:
                other_var_uses.add(arg)
        elif it is IRSet:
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


_TMP_NAMES: Tuple[str, ...] = tuple(f"__tmp{i}" for i in range(512))
_KNOWN_TMP_NAMES: FrozenSet[str] = frozenset(_TMP_NAMES)
_CONST_KEYWORDS: FrozenSet[str] = frozenset(("true", "false", "null"))
_EMPTY_TUPLE: Tuple[str, ...] = ()
_EMPTY_SET: FrozenSet[int] = frozenset()


def _is_compiler_temp(name: str) -> bool:
    """Return True if token is a compiler-generated temporary (__tmpN)."""
    if name in _KNOWN_TMP_NAMES:
        return True
    return len(name) > 5 and name.startswith("__tmp") and name[5:].isdigit()


def _is_literal_or_constant_token(token: str, label_names: Set[str]) -> bool:
    """Return True if token is a literal, built-in constant, or label (not a mutable var)."""
    if not token:
        return True
    if token in label_names or token in _CONST_KEYWORDS:
        return True
    c0 = token[0]
    if c0 == '"':
        return len(token) >= 2 and token[-1] == '"'
    if c0 == "%":
        return True
    # Finite float literals never begin with '_', '@', or an alphabetic character.
    if c0 == "_" or c0 == "@" or ("a" <= c0 <= "z") or ("A" <= c0 <= "Z"):
        return False
    if "0" <= c0 <= "9" and token.isdigit():
        return True
    if c0 == "-" and len(token) > 1 and token[1:].isdigit():
        return True
    if c0.isalpha():
        return False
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

    non_sub = set(def_indices) | _RAW_KEYWORD_INDICES.get(op, _EMPTY_SET) | _RAW_BLOCK_INDICES.get(op, _EMPTY_SET)
    if op == "ucontrol" and args and args[0] in ("itemDrop", "itemTake"):
        non_sub.add(1)
    if op == "ucontrol" and args and args[0] == "build":
        non_sub.add(3)

    return def_indices, non_sub, True


def _get_ir_defs_uses(
    instr: IRNode, label_names: Set[str]
) -> Tuple[List[str], List[str], bool]:
    """Return (defs, uses, is_opaque_barrier) for an IRNode."""
    it = type(instr)
    if it is IRLabel:
        return [], [], False

    if it is IRSet:
        defs = [instr.to] if not _is_literal_or_constant_token(instr.to, label_names) else []
        uses = (
            [instr.from_]
            if not _is_literal_or_constant_token(instr.from_, label_names)
            else []
        )
        return defs, uses, False

    if it is IROp:
        defs = [instr.dest] if not _is_literal_or_constant_token(instr.dest, label_names) else []
        uses: List[str] = []
        if not _is_literal_or_constant_token(instr.a, label_names):
            uses.append(instr.a)
        if instr.op not in UNARY_LOGIC_OPS and not _is_literal_or_constant_token(instr.b, label_names):
            uses.append(instr.b)
        return defs, uses, False

    if it is IRJump:
        uses = []
        if instr.cond != "always":
            if not _is_literal_or_constant_token(instr.a, label_names):
                uses.append(instr.a)
            if not _is_literal_or_constant_token(instr.b, label_names):
                uses.append(instr.b)
        return [], uses, False

    if it is IRRaw:
        def_indices, _, is_known = _classify_ir_raw(instr)
        if not is_known:
            # Unknown raw instruction: treat all variable tokens as potential defs/uses + barrier
            tokens = [
                a for a in instr.args if not _is_literal_or_constant_token(a, label_names)
            ]
            return tokens, tokens, True
        def_set = set(def_indices)
        kw_set = _RAW_KEYWORD_INDICES.get(instr.opcode, _EMPTY_SET)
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
        it = type(instr)
        if it is IRJump and instr.target in label_names:
            refs.add(instr.target)
        elif it is IRSet and instr.from_ in label_names:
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
        it = type(instr)
        if it is IRLabel:
            if instr.name in ref_labels or instr.name.startswith("__fn_"):
                curr_bb += 1
            bb_ids[idx] = curr_bb
            continue
        bb_ids[idx] = curr_bb
        ends_block = False
        if it is IRJump:
            ends_block = True
        elif it is IRSet and instr.to == "@counter":
            ends_block = True
        elif it is IRRaw:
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
        has_always_jump = False
        for x in ir:
            if type(x) is IRJump and x.cond == "always":
                has_always_jump = True
                break
        if not has_always_jump:
            return ir, False

        any_changed = False
        # Iterate until no more fallthrough unconditional jumps can be removed
        # (removing one jump can expose an immediately preceding jump to the same label).
        changed = True
        while changed:
            changed = False
            kept: Optional[List[IRNode]] = None
            n = len(ir)
            for i, instr in enumerate(ir):
                if type(instr) is IRJump and instr.cond == "always":
                    # Scan forward across consecutive IRLabels to see if target
                    # resolves to the exact address immediately following this jump.
                    is_fallthrough = False
                    j = i + 1
                    while j < n and type(ir[j]) is IRLabel:
                        if ir[j].name == instr.target:
                            is_fallthrough = True
                            break
                        j += 1
                    if is_fallthrough:
                        if not changed:
                            kept = ir[:i]
                            changed = True
                            any_changed = True
                        continue
                if kept is not None:
                    kept.append(instr)
            if kept is not None:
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
            it = type(instr)
            if it is IRLabel:
                pending_labels.append(instr.name)
            else:
                if pending_labels:
                    for lbl in pending_labels:
                        first_exec_idx[lbl] = idx
                    pending_labels.clear()
                if it is IRJump:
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
                if not (type(target_instr) is IRJump and target_instr.cond == "always"):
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
        kept: Optional[List[IRNode]] = None
        for idx, instr in enumerate(ir):
            if (
                type(instr) is IRSet
                and instr.to == instr.from_
                and instr.to.isidentifier()
                and not instr.to.startswith("@")
                and instr.to not in _CONST_KEYWORDS
                and instr.to not in label_names
            ):
                if kept is None:
                    kept = ir[:idx]
                continue
            if kept is not None:
                kept.append(instr)
        return (kept, True) if kept is not None else (ir, False)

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

        def_sites: Dict[str, List[int]] = {}
        use_sites: Dict[str, List[int]] = {}
        untouchable_temps: Set[str] = set()
        instr_defs: List[Tuple[str, ...] | List[str]] = [() for _ in range(n)]
        instr_uses: List[Tuple[str, ...] | List[str]] = [() for _ in range(n)]
        instr_barriers: List[bool] = [False] * n
        const_cache: Dict[str, bool] = {}

        def _is_const(tok: str) -> bool:
            cached = const_cache.get(tok)
            if cached is None:
                cached = _is_literal_or_constant_token(tok, label_names)
                const_cache[tok] = cached
            return cached

        for idx, instr in enumerate(ir_in):
            it = type(instr)
            if it is IRLabel:
                continue
            if it is IRSet:
                to_tok = instr.to
                from_tok = instr.from_
                if not _is_const(to_tok):
                    instr_defs[idx] = (to_tok,)
                    if _is_compiler_temp(to_tok):
                        def_sites.setdefault(to_tok, []).append(idx)
                if not _is_const(from_tok):
                    instr_uses[idx] = (from_tok,)
                    if _is_compiler_temp(from_tok):
                        use_sites.setdefault(from_tok, []).append(idx)
            elif it is IROp:
                dest_tok = instr.dest
                a_tok = instr.a
                if not _is_const(dest_tok):
                    instr_defs[idx] = (dest_tok,)
                    if _is_compiler_temp(dest_tok):
                        def_sites.setdefault(dest_tok, []).append(idx)
                u_a = not _is_const(a_tok)
                u_b = instr.op not in UNARY_LOGIC_OPS and not _is_const(instr.b)
                if u_a and u_b:
                    b_tok = instr.b
                    instr_uses[idx] = (a_tok, b_tok)
                    if _is_compiler_temp(a_tok):
                        use_sites.setdefault(a_tok, []).append(idx)
                    if _is_compiler_temp(b_tok):
                        use_sites.setdefault(b_tok, []).append(idx)
                elif u_a:
                    instr_uses[idx] = (a_tok,)
                    if _is_compiler_temp(a_tok):
                        use_sites.setdefault(a_tok, []).append(idx)
                elif u_b:
                    b_tok = instr.b
                    instr_uses[idx] = (b_tok,)
                    if _is_compiler_temp(b_tok):
                        use_sites.setdefault(b_tok, []).append(idx)
            elif it is IRJump:
                if instr.cond != "always":
                    a_tok = instr.a
                    b_tok = instr.b
                    u_a = not _is_const(a_tok)
                    u_b = not _is_const(b_tok)
                    if u_a and u_b:
                        instr_uses[idx] = (a_tok, b_tok)
                        if _is_compiler_temp(a_tok):
                            use_sites.setdefault(a_tok, []).append(idx)
                        if _is_compiler_temp(b_tok):
                            use_sites.setdefault(b_tok, []).append(idx)
                    elif u_a:
                        instr_uses[idx] = (a_tok,)
                        if _is_compiler_temp(a_tok):
                            use_sites.setdefault(a_tok, []).append(idx)
                    elif u_b:
                        instr_uses[idx] = (b_tok,)
                        if _is_compiler_temp(b_tok):
                            use_sites.setdefault(b_tok, []).append(idx)
            else:
                defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
                if defs:
                    instr_defs[idx] = defs
                if uses:
                    instr_uses[idx] = uses
                instr_barriers[idx] = is_barrier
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

        # Defer basic-block analysis and list copy until a candidate actually needs them.
        bb_ids: Optional[List[int]] = None
        ir: Optional[List[Optional[IRNode]]] = None
        any_changed = False
        sweep_changed = True
        while sweep_changed:
            sweep_changed = False
            for i in range(n):
                while True:
                    instr = ir_in[i] if ir is None else ir[i]
                    if instr is None:
                        break
                    defs_i = instr_defs[i]
                    if len(defs_i) != 1:
                        break
                    tmp = defs_i[0]
                    if not _is_compiler_temp(tmp) or tmp in untouchable_temps:
                        break
                    d_sites = def_sites.get(tmp)
                    if not d_sites or len(d_sites) != 1:
                        break

                    uses_of_tmp = use_sites.get(tmp, _EMPTY_TUPLE)
                    it = type(instr)

                    # 1. Dead pure temporary elimination
                    if len(uses_of_tmp) == 0:
                        is_pure_producer = False
                        if it is IRSet and not instr.to.startswith("@"):
                            is_pure_producer = True
                        elif (
                            it is IROp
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
                            if ir is None:
                                ir = list(ir_in)
                            def_sites[tmp] = []
                            instr_defs[i] = _EMPTY_TUPLE
                            instr_uses[i] = _EMPTY_TUPLE
                            instr_barriers[i] = False
                            ir[i] = None
                            sweep_changed = True
                            any_changed = True
                        break

                    if len(uses_of_tmp) != 1:
                        break
                    j = uses_of_tmp[0]
                    if j <= i:
                        break

                    consumer = ir_in[j] if ir is None else ir[j]
                    # Quick structural reject before computing bb_ids:
                    # Rule 2 requires producer IRSet; Rule 3 requires consumer IRSet(from_=tmp).
                    if it is not IRSet and not (type(consumer) is IRSet and consumer.from_ == tmp):
                        break

                    if bb_ids is None:
                        bb_ids = _compute_basic_block_ids(ir_in, label_names)
                    if bb_ids[j] != bb_ids[i]:
                        break

                    # Ensure no barrier exists between i and j
                    has_barrier = False
                    for k in range(i + 1, j):
                        if instr_barriers[k]:
                            has_barrier = True
                            break
                    if has_barrier:
                        break

                    # 2. Forward copy propagation: set tmp val; ... use(tmp)
                    if it is IRSet:
                        val = instr.from_
                        # Never propagate special @ registers (@time, @counter, @unit, ...) or labels
                        if val.startswith("@") or val in label_names:
                            break
                        val_is_var = not _is_const(val)
                        if val_is_var:
                            val_redefined = False
                            for k in range(i + 1, j):
                                if val in instr_defs[k]:
                                    val_redefined = True
                                    break
                            if val_redefined:
                                break

                        ct = type(consumer)
                        new_consumer: Optional[IRNode] = None
                        if ct is IRSet and consumer.from_ == tmp:
                            new_consumer = IRSet(to=consumer.to, from_=val, loc=consumer.loc)
                        elif ct is IROp:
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
                        elif ct is IRJump and consumer.cond != "always":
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
                        elif ct is IRRaw:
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
                            if ir is None:
                                ir = list(ir_in)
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
                            instr_defs[i] = _EMPTY_TUPLE
                            instr_uses[i] = _EMPTY_TUPLE
                            instr_barriers[i] = False
                            ir[i] = None
                            sweep_changed = True
                            any_changed = True
                            break

                    # 3. Direct-destination folding: producer(dest=tmp); ... set x tmp
                    if type(consumer) is not IRSet or consumer.from_ != tmp:
                        break
                    x = consumer.to
                    if (
                        not x.isidentifier()
                        or x.startswith("@")
                        or x in _CONST_KEYWORDS
                        or x in label_names
                        or x.startswith("__ret_")
                    ):
                        break
                    # Ensure x is not read or written by any intervening instruction in (i, j)
                    x_aliased = False
                    for k in range(i + 1, j):
                        if x in instr_defs[k] or x in instr_uses[k]:
                            x_aliased = True
                            break
                    if x_aliased:
                        break

                    new_producer: Optional[IRNode] = None
                    if it is IROp and instr.dest == tmp:
                        new_producer = IROp(
                            op=instr.op,
                            dest=x,
                            a=instr.a,
                            b=instr.b,
                            loc=instr.loc,
                        )
                    elif it is IRRaw:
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
                        if ir is None:
                            ir = list(ir_in)
                        ir[i] = new_producer
                        instr_defs[i] = (x,)
                        def_sites[tmp] = []
                        use_sites[tmp] = []
                        instr_defs[j] = _EMPTY_TUPLE
                        instr_uses[j] = _EMPTY_TUPLE
                        instr_barriers[j] = False
                        ir[j] = None
                        sweep_changed = True
                        any_changed = True
                        if _is_compiler_temp(x):
                            def_sites.setdefault(x, []).append(i)
                            continue
                    break

        if not any_changed or ir is None:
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

    label_to_idx: Dict[str, int] = {}
    ret_site_pairs: List[Tuple[str, str]] = []
    leaders: Set[int] = {0}

    for i, instr in enumerate(instructions):
        it = type(instr)
        if it is IRLabel:
            label_to_idx[instr.name] = i
            leaders.add(i)
        elif it is IRJump:
            if i + 1 < n:
                leaders.add(i + 1)
        elif it is IRSet:
            if instr.to == "@counter":
                if i + 1 < n:
                    leaders.add(i + 1)
            elif instr.to.startswith("__ret_"):
                ret_site_pairs.append((instr.to, instr.from_))
        elif it is IRRaw and instr.opcode in ("stop", "end"):
            if i + 1 < n:
                leaders.add(i + 1)

    # Map __ret_<fn> -> set of return-site label instruction indices
    ret_sites: Dict[str, Set[int]] = {}
    for ret_var, target_lbl in ret_site_pairs:
        lbl_idx = label_to_idx.get(target_lbl)
        if lbl_idx is not None:
            ret_sites.setdefault(ret_var, set()).add(lbl_idx)

    sorted_leaders = sorted(leaders)
    num_blocks = len(sorted_leaders)
    blocks: List[IRBasicBlock] = []
    idx_to_block: Dict[int, int] = {}

    for b_id, start in enumerate(sorted_leaders):
        end = (sorted_leaders[b_id + 1] - 1) if (b_id + 1 < num_blocks) else (n - 1)
        indices = list(range(start, end + 1))
        blk = IRBasicBlock(block_id=b_id, start_idx=start, end_idx=end, instr_indices=indices)
        blocks.append(blk)
        for idx in indices:
            idx_to_block[idx] = b_id

    label_to_block: Dict[str, int] = {
        lbl: idx_to_block[idx] for lbl, idx in label_to_idx.items()
    }

    for blk in blocks:
        b_id = blk.block_id
        last = instructions[blk.end_idx]
        lt = type(last)
        if lt is IRJump:
            if last.target in label_to_block:
                dst_id = label_to_block[last.target]
                if dst_id not in blk.succs:
                    blk.succs.append(dst_id)
                if b_id not in blocks[dst_id].preds:
                    blocks[dst_id].preds.append(b_id)
            if last.cond != "always" and blk.end_idx + 1 < n:
                dst_id = idx_to_block[blk.end_idx + 1]
                if dst_id not in blk.succs:
                    blk.succs.append(dst_id)
                if b_id not in blocks[dst_id].preds:
                    blocks[dst_id].preds.append(b_id)
        elif lt is IRSet and last.to == "@counter":
            for r_idx in sorted(ret_sites.get(last.from_, _EMPTY_SET)):
                dst_id = idx_to_block[r_idx]
                if dst_id not in blk.succs:
                    blk.succs.append(dst_id)
                if b_id not in blocks[dst_id].preds:
                    blocks[dst_id].preds.append(b_id)
        elif lt is IRRaw and last.opcode == "stop":
            pass
        elif lt is IRRaw and last.opcode == "end":
            # end restarts processor execution at instruction 0
            if 0 not in blk.succs:
                blk.succs.append(0)
            if b_id not in blocks[0].preds:
                blocks[0].preds.append(b_id)
        else:
            if blk.end_idx + 1 < n:
                dst_id = idx_to_block[blk.end_idx + 1]
                if dst_id not in blk.succs:
                    blk.succs.append(dst_id)
                if b_id not in blocks[dst_id].preds:
                    blocks[dst_id].preds.append(b_id)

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

    instr_t_info: List[Tuple[Tuple[str, ...] | List[str], Tuple[str, ...] | List[str], bool]] = []
    all_temps: List[str] = []
    seen_temps: Set[str] = set()
    unary_ops = UNARY_LOGIC_OPS

    for instr in instructions:
        it = type(instr)
        if it is IRLabel:
            instr_t_info.append((_EMPTY_TUPLE, _EMPTY_TUPLE, False))
            continue
        if it is IROp:
            d = instr.dest
            a = instr.a
            t_defs = (d,) if _is_compiler_temp(d) else _EMPTY_TUPLE
            if instr.op in unary_ops:
                t_uses = (a,) if _is_compiler_temp(a) else _EMPTY_TUPLE
            else:
                b = instr.b
                ua = _is_compiler_temp(a)
                ub = _is_compiler_temp(b)
                if ua and ub:
                    t_uses = (a, b)
                elif ua:
                    t_uses = (a,)
                elif ub:
                    t_uses = (b,)
                else:
                    t_uses = _EMPTY_TUPLE
            is_barrier = False
        elif it is IRSet:
            d = instr.to
            u = instr.from_
            t_defs = (d,) if _is_compiler_temp(d) else _EMPTY_TUPLE
            t_uses = (u,) if _is_compiler_temp(u) else _EMPTY_TUPLE
            is_barrier = False
        elif it is IRJump:
            t_defs = _EMPTY_TUPLE
            if instr.cond == "always":
                t_uses = _EMPTY_TUPLE
            else:
                a = instr.a
                b = instr.b
                ua = _is_compiler_temp(a)
                ub = _is_compiler_temp(b)
                if ua and ub:
                    t_uses = (a, b)
                elif ua:
                    t_uses = (a,)
                elif ub:
                    t_uses = (b,)
                else:
                    t_uses = _EMPTY_TUPLE
            is_barrier = False
        elif it is IRRaw:
            def_indices, _, is_known = _classify_ir_raw(instr)
            args = instr.args
            if not is_known:
                t_toks = [tok for tok in args if _is_compiler_temp(tok)]
                t_defs = t_toks
                t_uses = t_toks
                is_barrier = True
            else:
                def_set = set(def_indices)
                kw_set = _RAW_KEYWORD_INDICES.get(instr.opcode, _EMPTY_SET)
                t_defs = [
                    args[idx]
                    for idx in def_indices
                    if idx < len(args) and _is_compiler_temp(args[idx])
                ]
                t_uses = [
                    arg
                    for idx, arg in enumerate(args)
                    if idx not in def_set and idx not in kw_set and _is_compiler_temp(arg)
                ]
                is_barrier = False
        else:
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

    blocks = cfg.blocks
    # Compute per-block upward-exposed use_set and def_set (restricted to __tmpN)
    for blk in blocks:
        use_set = blk.use_set
        def_set = blk.def_set
        for idx in blk.instr_indices:
            t_defs, t_uses, _ = instr_t_info[idx]
            for u in t_uses:
                if u not in def_set:
                    use_set.add(u)
            for d in t_defs:
                def_set.add(d)
        if use_set:
            blk.live_in = set(use_set)

    # Backward dataflow fixed-point iteration
    changed = True
    while changed:
        changed = False
        for blk in reversed(blocks):
            succs = blk.succs
            n_succs = len(succs)
            if n_succs == 0:
                continue
            if n_succs == 1:
                succ_in = blocks[succs[0]].live_in
                if succ_in == blk.live_out:
                    continue
                new_out: Set[str] = set(succ_in)
            else:
                new_out = set()
                for succ_id in succs:
                    new_out |= blocks[succ_id].live_in
                if new_out == blk.live_out:
                    continue
            new_in = blk.use_set | (new_out - blk.def_set)
            blk.live_out = new_out
            if new_in != blk.live_in:
                blk.live_in = new_in
            changed = True

    interference: Dict[str, Set[str]] = {t: set() for t in all_temps}
    pinned: Set[str] = set()

    # Any temporary live-in at program entry may be read before definition -> pin it
    if blocks:
        pinned.update(blocks[0].live_in)

    # Intra-block backward sweep to build exact interference edges
    for blk in blocks:
        live = set(blk.live_out)
        for idx in reversed(blk.instr_indices):
            t_defs, t_uses, is_barrier = instr_t_info[idx]

            if is_barrier:
                pinned.update(live)
                pinned.update(t_defs)
                pinned.update(t_uses)

            if t_defs:
                for d in t_defs:
                    int_d = interference[d]
                    for v in live:
                        if d != v:
                            int_d.add(v)
                            interference[v].add(d)
                    if len(t_defs) > 1:
                        for d2 in t_defs:
                            if d != d2:
                                int_d.add(d2)
                                interference[d2].add(d)
                        for u in t_uses:
                            if d != u:
                                int_d.add(u)
                                interference[u].add(d)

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
        it = type(instr)
        if it is IRSet:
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
        elif it is IROp:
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
        elif it is IRJump:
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
        elif it is IRRaw:
            _, _, is_known = _classify_ir_raw(instr)
            if not is_known:
                out.append(instr)
                continue
            kw_set = _RAW_KEYWORD_INDICES.get(instr.opcode, _EMPTY_SET)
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
            it = type(instr)
            if it is IRSet:
                if _is_compiler_temp(instr.to) or _is_compiler_temp(instr.from_):
                    has_any_temp = True
                    break
            elif it is IROp:
                if _is_compiler_temp(instr.dest) or _is_compiler_temp(instr.a) or (
                    instr.op not in UNARY_LOGIC_OPS and _is_compiler_temp(instr.b)
                ):
                    has_any_temp = True
                    break
            elif it is IRJump:
                if instr.cond != "always" and (
                    _is_compiler_temp(instr.a) or _is_compiler_temp(instr.b)
                ):
                    has_any_temp = True
                    break
            elif it is IRRaw:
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
        interference = liveness.interference
        pinned = liveness.pinned_temps

        for tmp in liveness.all_temps:
            if tmp in pinned:
                continue
            nbrs = interference.get(tmp)
            if not nbrs and not reserved_colors:
                assigned_color[tmp] = 0
                continue
            forbidden = set(reserved_colors)
            if nbrs:
                for nbr in nbrs:
                    c = assigned_color.get(nbr)
                    if c is not None:
                        forbidden.add(c)
            color = 0
            while color in forbidden:
                color += 1
            assigned_color[tmp] = color

        mapping: Dict[str, str] = {}
        for tmp, color in assigned_color.items():
            new_name = _TMP_NAMES[color] if color < 512 else f"__tmp{color}"
            if new_name != tmp:
                mapping[tmp] = new_name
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

        need_temp_pass = True
        for _ in range(self.max_iterations):
            c2b = False
            if need_temp_pass:
                ir, _ = self_copy1._optimize_impl(ir, label_names)
                ir, c2 = single_use._optimize_impl(ir, label_names)
                if c2:
                    ir, c2b = self_copy2._optimize_impl(ir, label_names)
            ir, c3 = jump_thread._optimize_impl(ir)
            ir, c4 = fallthrough._optimize_impl(ir)
            # SingleUseTempPropagationPass already reaches its own fixed point;
            # JumpThreadingPass alone neither creates IRSet nor merges non-empty blocks,
            # so only SelfCopy2 or FallthroughJumpElimination can unlock further temp passes.
            if not (c2b or c3 or c4):
                break
            need_temp_pass = bool(c2b or c4)

        ir, _ = self.register_reuse_pass._optimize_impl(ir, label_names)
        return ir

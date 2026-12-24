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
import sys
from typing import Dict, FrozenSet, List, Optional, Set, Tuple, Union

_SLOTS_KWARGS: Dict[str, bool] = {"slots": True} if sys.version_info >= (3, 10) else {}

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
        it = type(instr)
        if it is IRLabel:
            if instr.name in label_names:
                return True, label_names
            label_names.add(instr.name)
        elif it is not IRSet and it is not IROp and it is not IRJump and it is not IRRaw:
            # Custom IRNode subclasses may have opaque effects or @counter writes
            return True, label_names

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
# Derived strictly from Mindustry v160.7 LStatements.java field layouts.
_RAW_KEYWORD_INDICES: Dict[str, Set[int]] = {
    "control": {0},
    "draw": {0},
    "select": {1},
    "lookup": {0},
    "ulocate": {0, 1},
    "ucontrol": {0},
    "radar": {0, 1, 2, 3},
    "uradar": {0, 1, 2, 3},
    "query": {0, 1},
    "getblock": {0},
    "setblock": {0},
    "status": {0},
    "fetch": {0},
    "setrule": {0},
    "effect": {0},
    "message": {0},
    "cutscene": {0},
    "makemarker": {0},
    "setmarker": {0},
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


_EMPTY_INT_TUPLE: Tuple[int, ...] = ()
_EMPTY_FSET: FrozenSet[int] = frozenset()
_RAW_BARRIER_OPS: FrozenSet[str] = frozenset(("sync", "set", "op", "jump"))
_RAW_DYNAMIC_OPS: FrozenSet[str] = frozenset(("ucontrol", "message", "cutscene"))
_RAW_KW_FSETS: Dict[str, FrozenSet[int]] = {
    k: frozenset(v) for k, v in _RAW_KEYWORD_INDICES.items()
}
_RAW_BLOCK_FSETS: Dict[str, FrozenSet[int]] = {
    k: frozenset(v) for k, v in _RAW_BLOCK_INDICES.items()
}
# Precomputed immutable IRRaw metadata: opcode -> (expected_arity, def_tuple, def_fset, non_sub_fset)
_RAW_STATIC_INFO: Dict[
    str, Tuple[int, Tuple[int, ...], FrozenSet[int], FrozenSet[int]]
] = {}
for _op, _arity in OPCODE_ARG_COUNTS.items():
    if _op in _RAW_BARRIER_OPS or _op in _RAW_DYNAMIC_OPS:
        continue
    if _op in _SINGLE_DEST_RAW_OPCODES:
        _dt: Tuple[int, ...] = (_SINGLE_DEST_RAW_OPCODES[_op],)
    elif _op == "uradar":
        _dt = (6,)
    elif _op == "unpackcolor":
        _dt = (0, 1, 2, 3)
    elif _op == "ulocate":
        _dt = (4, 5, 6, 7)
    else:
        _dt = _EMPTY_INT_TUPLE
    _df = frozenset(_dt) if _dt else _EMPTY_FSET
    _ns = _df | _RAW_KW_FSETS.get(_op, _EMPTY_FSET) | _RAW_BLOCK_FSETS.get(_op, _EMPTY_FSET)
    _RAW_STATIC_INFO[_op] = (_arity, _dt, _df, _ns)
del _op, _arity, _dt, _df, _ns


def _classify_ir_raw_fast(
    instr: IRRaw,
) -> Tuple[Tuple[int, ...], FrozenSet[int], FrozenSet[int], bool]:
    """Zero-allocation classification for static IRRaw opcodes.

    Returns (def_indices_tuple, def_indices_fset, non_substitutable_fset, is_known_safe).
    """
    op = instr.opcode
    args = instr.args
    info = _RAW_STATIC_INFO.get(op)
    if info is not None:
        expected_arity, def_tuple, def_fset, non_sub_fset = info
        if len(args) != expected_arity:
            return _EMPTY_INT_TUPLE, _EMPTY_FSET, _EMPTY_FSET, False
        return def_tuple, def_fset, non_sub_fset, True

    expected_arity = OPCODE_ARG_COUNTS.get(op)
    if expected_arity is None or len(args) != expected_arity or op in _RAW_BARRIER_OPS:
        return _EMPTY_INT_TUPLE, _EMPTY_FSET, _EMPTY_FSET, False

    def_list: List[int] = []
    if op == "ucontrol":
        act = args[0] if args else ""
        if act == "getBlock":
            def_list = [3, 4, 5]
        elif act == "within":
            def_list = [4]
    elif op == "message":
        if len(args) >= 3 and args[2] != "@wait":
            def_list = [2]
    elif op == "cutscene":
        if args and args[0] in ("active", "getHud"):
            def_list = [1]

    def_tuple = tuple(def_list) if def_list else _EMPTY_INT_TUPLE
    def_fset = frozenset(def_tuple) if def_tuple else _EMPTY_FSET
    non_sub = set(def_tuple) | _RAW_KW_FSETS.get(op, _EMPTY_FSET) | _RAW_BLOCK_FSETS.get(op, _EMPTY_FSET)
    if op == "ucontrol" and args:
        act = args[0]
        if act in ("itemDrop", "itemTake"):
            non_sub.add(1)
        elif act == "build":
            non_sub.add(3)
    return def_tuple, def_fset, frozenset(non_sub), True


def _classify_ir_raw(instr: IRRaw) -> Tuple[List[int], Set[int], bool]:
    """Classify an IRRaw instruction using SSOT opcode arity and role tables.

    Returns (def_arg_indices, non_substitutable_read_indices, is_known_safe).
    If is_known_safe is False, the instruction acts as an opaque barrier.
    """
    def_tuple, _, non_sub_fset, is_known = _classify_ir_raw_fast(instr)
    if not is_known:
        return [], set(), False
    return list(def_tuple), set(non_sub_fset), True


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
        def_tuple, def_set, _, is_known = _classify_ir_raw_fast(instr)
        args = instr.args
        if not is_known:
            # Unknown raw instruction: treat all variable tokens as potential defs/uses + barrier
            tokens = [
                a for a in args if not _is_literal_or_constant_token(a, label_names)
            ]
            return tokens, tokens, True
        kw_set = _RAW_KW_FSETS.get(instr.opcode, _EMPTY_FSET)
        defs = [
            args[idx]
            for idx in def_tuple
            if idx < len(args)
            and not _is_literal_or_constant_token(args[idx], label_names)
        ]
        uses = [
            arg
            for idx, arg in enumerate(args)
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
            _, _, _, is_known = _classify_ir_raw_fast(instr)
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
        instr_defs: List[Union[Tuple[str, ...], List[str]]] = [_EMPTY_TUPLE] * n
        instr_uses: List[Union[Tuple[str, ...], List[str]]] = [_EMPTY_TUPLE] * n
        instr_barriers: List[bool] = [False] * n
        const_cache: Dict[str, bool] = {}
        known_tmps = _KNOWN_TMP_NAMES
        unary_ops = UNARY_LOGIC_OPS
        is_lit_tok = _is_literal_or_constant_token
        def_setdefault = def_sites.setdefault
        use_setdefault = use_sites.setdefault

        for idx, instr in enumerate(ir_in):
            it = type(instr)
            if it is IRLabel:
                continue
            if it is IRSet:
                to_tok = instr.to
                from_tok = instr.from_
                c_to = const_cache.get(to_tok)
                if c_to is None:
                    c_to = is_lit_tok(to_tok, label_names)
                    const_cache[to_tok] = c_to
                if not c_to:
                    instr_defs[idx] = (to_tok,)
                    if to_tok in known_tmps or (len(to_tok) > 5 and to_tok.startswith("__tmp") and to_tok[5:].isdigit()):
                        def_setdefault(to_tok, []).append(idx)
                c_from = const_cache.get(from_tok)
                if c_from is None:
                    c_from = is_lit_tok(from_tok, label_names)
                    const_cache[from_tok] = c_from
                if not c_from:
                    instr_uses[idx] = (from_tok,)
                    if from_tok in known_tmps or (len(from_tok) > 5 and from_tok.startswith("__tmp") and from_tok[5:].isdigit()):
                        use_setdefault(from_tok, []).append(idx)
            elif it is IROp:
                dest_tok = instr.dest
                a_tok = instr.a
                c_d = const_cache.get(dest_tok)
                if c_d is None:
                    c_d = is_lit_tok(dest_tok, label_names)
                    const_cache[dest_tok] = c_d
                if not c_d:
                    instr_defs[idx] = (dest_tok,)
                    if dest_tok in known_tmps or (len(dest_tok) > 5 and dest_tok.startswith("__tmp") and dest_tok[5:].isdigit()):
                        def_setdefault(dest_tok, []).append(idx)
                c_a = const_cache.get(a_tok)
                if c_a is None:
                    c_a = is_lit_tok(a_tok, label_names)
                    const_cache[a_tok] = c_a
                u_a = not c_a
                if instr.op in unary_ops:
                    u_b = False
                else:
                    b_tok = instr.b
                    c_b = const_cache.get(b_tok)
                    if c_b is None:
                        c_b = is_lit_tok(b_tok, label_names)
                        const_cache[b_tok] = c_b
                    u_b = not c_b
                if u_a and u_b:
                    instr_uses[idx] = (a_tok, b_tok)
                    if a_tok in known_tmps or (len(a_tok) > 5 and a_tok.startswith("__tmp") and a_tok[5:].isdigit()):
                        use_setdefault(a_tok, []).append(idx)
                    if b_tok in known_tmps or (len(b_tok) > 5 and b_tok.startswith("__tmp") and b_tok[5:].isdigit()):
                        use_setdefault(b_tok, []).append(idx)
                elif u_a:
                    instr_uses[idx] = (a_tok,)
                    if a_tok in known_tmps or (len(a_tok) > 5 and a_tok.startswith("__tmp") and a_tok[5:].isdigit()):
                        use_setdefault(a_tok, []).append(idx)
                elif u_b:
                    instr_uses[idx] = (b_tok,)
                    if b_tok in known_tmps or (len(b_tok) > 5 and b_tok.startswith("__tmp") and b_tok[5:].isdigit()):
                        use_setdefault(b_tok, []).append(idx)
            elif it is IRJump:
                if instr.cond != "always":
                    a_tok = instr.a
                    b_tok = instr.b
                    c_a = const_cache.get(a_tok)
                    if c_a is None:
                        c_a = is_lit_tok(a_tok, label_names)
                        const_cache[a_tok] = c_a
                    c_b = const_cache.get(b_tok)
                    if c_b is None:
                        c_b = is_lit_tok(b_tok, label_names)
                        const_cache[b_tok] = c_b
                    u_a = not c_a
                    u_b = not c_b
                    if u_a and u_b:
                        instr_uses[idx] = (a_tok, b_tok)
                        if a_tok in known_tmps or (len(a_tok) > 5 and a_tok.startswith("__tmp") and a_tok[5:].isdigit()):
                            use_setdefault(a_tok, []).append(idx)
                        if b_tok in known_tmps or (len(b_tok) > 5 and b_tok.startswith("__tmp") and b_tok[5:].isdigit()):
                            use_setdefault(b_tok, []).append(idx)
                    elif u_a:
                        instr_uses[idx] = (a_tok,)
                        if a_tok in known_tmps or (len(a_tok) > 5 and a_tok.startswith("__tmp") and a_tok[5:].isdigit()):
                            use_setdefault(a_tok, []).append(idx)
                    elif u_b:
                        instr_uses[idx] = (b_tok,)
                        if b_tok in known_tmps or (len(b_tok) > 5 and b_tok.startswith("__tmp") and b_tok[5:].isdigit()):
                            use_setdefault(b_tok, []).append(idx)
            elif it is IRRaw:
                def_tuple, def_set, _, is_known = _classify_ir_raw_fast(instr)
                args = instr.args
                if not is_known:
                    instr_barriers[idx] = True
                    tokens: List[str] = []
                    for a in args:
                        c_x = const_cache.get(a)
                        if c_x is None:
                            c_x = is_lit_tok(a, label_names)
                            const_cache[a] = c_x
                        if not c_x:
                            tokens.append(a)
                            if a in known_tmps or (len(a) > 5 and a.startswith("__tmp") and a[5:].isdigit()):
                                untouchable_temps.add(a)
                                def_setdefault(a, []).append(idx)
                                use_setdefault(a, []).append(idx)
                    if tokens:
                        instr_defs[idx] = tokens
                        instr_uses[idx] = tokens
                else:
                    defs: List[str] = []
                    for d_idx in def_tuple:
                        if d_idx < len(args):
                            d_tok = args[d_idx]
                            c_x = const_cache.get(d_tok)
                            if c_x is None:
                                c_x = is_lit_tok(d_tok, label_names)
                                const_cache[d_tok] = c_x
                            if not c_x:
                                defs.append(d_tok)
                                if d_tok in known_tmps or (len(d_tok) > 5 and d_tok.startswith("__tmp") and d_tok[5:].isdigit()):
                                    def_setdefault(d_tok, []).append(idx)
                    kw_set = _RAW_KW_FSETS.get(instr.opcode, _EMPTY_FSET)
                    uses: List[str] = []
                    for a_idx, u_tok in enumerate(args):
                        if a_idx not in def_set and a_idx not in kw_set:
                            c_x = const_cache.get(u_tok)
                            if c_x is None:
                                c_x = is_lit_tok(u_tok, label_names)
                                const_cache[u_tok] = c_x
                            if not c_x:
                                uses.append(u_tok)
                                if u_tok in known_tmps or (len(u_tok) > 5 and u_tok.startswith("__tmp") and u_tok[5:].isdigit()):
                                    use_setdefault(u_tok, []).append(idx)
                    if defs:
                        instr_defs[idx] = defs
                    if uses:
                        instr_uses[idx] = uses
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
                        def_setdefault(d, []).append(idx)
                for u in uses:
                    if _is_compiler_temp(u):
                        use_setdefault(u, []).append(idx)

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
                        val_is_var = const_cache.get(val)
                        if val_is_var is None:
                            val_is_var = is_lit_tok(val, label_names)
                            const_cache[val] = val_is_var
                        val_is_var = not val_is_var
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
                            _, _, non_sub, is_known = _classify_ir_raw_fast(consumer)
                            if is_known:
                                c_args = consumer.args
                                replaced = False
                                new_args: Optional[List[str]] = None
                                for arg_idx, arg_val in enumerate(c_args):
                                    if arg_val == tmp and arg_idx not in non_sub:
                                        if new_args is None:
                                            new_args = list(c_args)
                                        new_args[arg_idx] = val
                                        replaced = True
                                if replaced and new_args is not None:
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
                    # Ensure x is not read or written by any intervening instruction in (i, j).
                    # When x is a user-visible variable, also block folding across any
                    # intervening observable write/effect so trace checkpoint ordering is preserved.
                    x_is_temp = _is_compiler_temp(x)
                    x_aliased = False
                    for k in range(i + 1, j):
                        defs_k = instr_defs[k]
                        if x in defs_k or x in instr_uses[k]:
                            x_aliased = True
                            break
                        if not x_is_temp:
                            mid = ir_in[k] if ir is None else ir[k]
                            if mid is None:
                                continue
                            mt = type(mid)
                            if mt is IRSet or mt is IROp:
                                if (mt is IROp and mid.op == "rand") or any(
                                    not _is_compiler_temp(d) for d in defs_k
                                ):
                                    x_aliased = True
                                    break
                            elif mt is not IRLabel:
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
                        def_tuple, _, _, is_known = _classify_ir_raw_fast(instr)
                        if is_known and instr.opcode in _SINGLE_DEST_RAW_OPCODES and len(def_tuple) == 1:
                            d_idx = def_tuple[0]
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
                            x_defs = def_sites.get(x)
                            if x_defs is not None and j in x_defs:
                                x_defs.remove(j)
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


@dataclass(**_SLOTS_KWARGS)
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


@dataclass(**_SLOTS_KWARGS)
class IRCFG:
    """Control Flow Graph constructed over symbolic IR."""

    blocks: List[IRBasicBlock]
    idx_to_block: Dict[int, int]
    label_to_block: Dict[str, int]


@dataclass(**_SLOTS_KWARGS)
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

    instr_t_info: List[Tuple[Union[Tuple[str, ...], List[str]], Union[Tuple[str, ...], List[str]], bool]] = []
    all_temps: List[str] = []
    seen_temps: Set[str] = set()
    unary_ops = UNARY_LOGIC_OPS
    known_tmps = _KNOWN_TMP_NAMES
    append_info = instr_t_info.append
    seen_add = seen_temps.add
    all_append = all_temps.append
    raw_kw_fsets = _RAW_KW_FSETS
    empty_t = _EMPTY_TUPLE
    empty_fs = _EMPTY_FSET

    for instr in instructions:
        it = type(instr)
        if it is IRLabel:
            append_info((empty_t, empty_t, False))
            continue
        if it is IROp:
            d = instr.dest
            a = instr.a
            t_defs = (d,) if (d in known_tmps or (len(d) > 5 and d.startswith("__tmp") and d[5:].isdigit())) else empty_t
            if instr.op in unary_ops:
                t_uses = (a,) if (a in known_tmps or (len(a) > 5 and a.startswith("__tmp") and a[5:].isdigit())) else empty_t
            else:
                b = instr.b
                ua = a in known_tmps or (len(a) > 5 and a.startswith("__tmp") and a[5:].isdigit())
                ub = b in known_tmps or (len(b) > 5 and b.startswith("__tmp") and b[5:].isdigit())
                if ua and ub:
                    t_uses = (a, b)
                elif ua:
                    t_uses = (a,)
                elif ub:
                    t_uses = (b,)
                else:
                    t_uses = empty_t
            is_barrier = False
        elif it is IRSet:
            d = instr.to
            u = instr.from_
            t_defs = (d,) if (d in known_tmps or (len(d) > 5 and d.startswith("__tmp") and d[5:].isdigit())) else empty_t
            t_uses = (u,) if (u in known_tmps or (len(u) > 5 and u.startswith("__tmp") and u[5:].isdigit())) else empty_t
            is_barrier = False
        elif it is IRJump:
            t_defs = empty_t
            if instr.cond == "always":
                t_uses = empty_t
            else:
                a = instr.a
                b = instr.b
                ua = a in known_tmps or (len(a) > 5 and a.startswith("__tmp") and a[5:].isdigit())
                ub = b in known_tmps or (len(b) > 5 and b.startswith("__tmp") and b[5:].isdigit())
                if ua and ub:
                    t_uses = (a, b)
                elif ua:
                    t_uses = (a,)
                elif ub:
                    t_uses = (b,)
                else:
                    t_uses = empty_t
            is_barrier = False
        elif it is IRRaw:
            def_tuple, def_set, _, is_known = _classify_ir_raw_fast(instr)
            args = instr.args
            if not is_known:
                t_toks = [
                    tok for tok in args
                    if tok in known_tmps or (len(tok) > 5 and tok.startswith("__tmp") and tok[5:].isdigit())
                ]
                t_defs = t_toks
                t_uses = t_toks
                is_barrier = True
            else:
                kw_set = raw_kw_fsets.get(instr.opcode, empty_fs)
                n_args = len(args)
                t_defs_list: Optional[List[str]] = None
                for d_idx in def_tuple:
                    if d_idx < n_args:
                        tok = args[d_idx]
                        if tok in known_tmps or (len(tok) > 5 and tok.startswith("__tmp") and tok[5:].isdigit()):
                            if t_defs_list is None:
                                t_defs_list = [tok]
                            else:
                                t_defs_list.append(tok)
                t_uses_list: Optional[List[str]] = None
                for a_idx, arg in enumerate(args):
                    if a_idx not in def_set and a_idx not in kw_set:
                        if arg in known_tmps or (len(arg) > 5 and arg.startswith("__tmp") and arg[5:].isdigit()):
                            if t_uses_list is None:
                                t_uses_list = [arg]
                            else:
                                t_uses_list.append(arg)
                t_defs = t_defs_list if t_defs_list is not None else empty_t
                t_uses = t_uses_list if t_uses_list is not None else empty_t
                is_barrier = False
        else:
            defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
            t_defs = [d for d in defs if _is_compiler_temp(d)]
            t_uses = [u for u in uses if _is_compiler_temp(u)]

        append_info((t_defs, t_uses, is_barrier))
        if t_uses:
            for tok in t_uses:
                if tok not in seen_temps:
                    seen_add(tok)
                    all_append(tok)
        if t_defs:
            for tok in t_defs:
                if tok not in seen_temps:
                    seen_add(tok)
                    all_append(tok)

    blocks = cfg.blocks
    # Compute per-block upward-exposed use_set and def_set (restricted to __tmpN)
    for blk in blocks:
        use_set = blk.use_set
        def_set = blk.def_set
        use_add = use_set.add
        def_add = def_set.add
        for idx in blk.instr_indices:
            t_defs, t_uses, _ = instr_t_info[idx]
            if t_uses:
                for u in t_uses:
                    if u not in def_set:
                        use_add(u)
            if t_defs:
                for d in t_defs:
                    def_add(d)
        if use_set:
            blk.live_in = set(use_set)

    # Backward dataflow fixed-point iteration (skip when single block has no successors)
    if len(blocks) > 1 or (blocks and blocks[0].succs):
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
    if blocks and blocks[0].live_in:
        pinned.update(blocks[0].live_in)

    # Intra-block backward sweep to build exact interference edges
    for blk in blocks:
        live = set(blk.live_out)
        live_discard = live.discard
        live_add = live.add
        for idx in reversed(blk.instr_indices):
            t_defs, t_uses, is_barrier = instr_t_info[idx]

            if is_barrier:
                if live:
                    pinned.update(live)
                if t_defs:
                    pinned.update(t_defs)
                if t_uses:
                    pinned.update(t_uses)

            if t_defs:
                for d in t_defs:
                    int_d = interference[d]
                    if live:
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
                    live_discard(d)
            if t_uses:
                for u in t_uses:
                    live_add(u)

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
    out_append = out.append
    map_get = mapping.get
    unary_ops = UNARY_LOGIC_OPS
    raw_kw_fsets = _RAW_KW_FSETS
    empty_fs = _EMPTY_FSET
    for instr in instructions:
        it = type(instr)
        if it is IRSet:
            to_v = instr.to
            from_v = instr.from_
            new_to = map_get(to_v, to_v)
            new_from = from_v if from_v in label_names else map_get(from_v, from_v)
            if new_to is not to_v or new_from is not from_v:
                out_append(IRSet(to=new_to, from_=new_from, loc=instr.loc))
            else:
                out_append(instr)
        elif it is IROp:
            dest_v = instr.dest
            a_v = instr.a
            b_v = instr.b
            new_dest = map_get(dest_v, dest_v)
            new_a = map_get(a_v, a_v)
            new_b = b_v if instr.op in unary_ops else map_get(b_v, b_v)
            if new_dest is not dest_v or new_a is not a_v or new_b is not b_v:
                out_append(
                    IROp(op=instr.op, dest=new_dest, a=new_a, b=new_b, loc=instr.loc)
                )
            else:
                out_append(instr)
        elif it is IRJump:
            if instr.cond == "always":
                out_append(instr)
            else:
                a_v = instr.a
                b_v = instr.b
                new_a = map_get(a_v, a_v)
                new_b = map_get(b_v, b_v)
                if new_a is not a_v or new_b is not b_v:
                    out_append(
                        IRJump(
                            target=instr.target,
                            cond=instr.cond,
                            a=new_a,
                            b=new_b,
                            loc=instr.loc,
                        )
                    )
                else:
                    out_append(instr)
        elif it is IRRaw:
            _, _, _, is_known = _classify_ir_raw_fast(instr)
            if not is_known:
                out_append(instr)
                continue
            kw_set = raw_kw_fsets.get(instr.opcode, empty_fs)
            orig_args = instr.args
            new_args: Optional[List[str]] = None
            for idx, arg in enumerate(orig_args):
                if idx not in kw_set and arg in mapping:
                    if new_args is None:
                        new_args = list(orig_args)
                    new_args[idx] = mapping[arg]
            if new_args is not None:
                out_append(IRRaw(opcode=instr.opcode, args=new_args, loc=instr.loc))
            else:
                out_append(instr)
        else:
            out_append(instr)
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

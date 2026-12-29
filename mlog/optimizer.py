"""Optimizer interface and passes for Mindustry Logic IR.

Provides modular, conservative IR peephole and CFG optimization passes:
- C1: FallthroughJumpEliminationPass
- C2: JumpThreadingPass (added in Stage C2)
- C3: SelfCopyEliminationPass, SingleUseTempPropagationPass (added in Stage C3)
- C4: TempRegisterReusePass with CFG & liveness analysis (added in Stage C4)
- Pipeline: IROptimizerPipeline
"""

import math
from dataclasses import dataclass, field

from .compiler import ConstantFolder, fold_constants
from .ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet
from .mlog_registry import UNARY_LOGIC_OPS
from .validator import OPCODE_ARG_COUNTS

__all__ = [
    "IRCFG",
    "ConstantFolder",
    "FallthroughJumpEliminationPass",
    "IRBasicBlock",
    "IROptimizer",
    "IROptimizerPipeline",
    "JumpThreadingPass",
    "LivenessResult",
    "PassThroughOptimizer",
    "SelfCopyEliminationPass",
    "SingleUseTempPropagationPass",
    "TempRegisterReusePass",
    "UnreachableCodeEliminationPass",
    "analyze_liveness",
    "build_ir_cfg",
    "fold_constants",
]


def _is_numeric_target(target: str) -> bool:
    """Return True if a jump target token is a numeric instruction address."""
    if not target:
        return False
    return target.isdigit() or (target.startswith("-") and target[1:].isdigit())


def _collect_label_names(instructions: list[IRNode]) -> tuple[set[str], bool]:
    """Return (label_names, has_duplicates) for all IRLabel nodes."""
    names: set[str] = set()
    for instr in instructions:
        if type(instr) is IRLabel:
            if instr.name in names:
                return names, True
            names.add(instr.name)
    return names, False


def _check_safe_layout(instructions: list[IRNode]) -> tuple[bool, set[str]]:
    """Return (is_unsafe, label_names) for IR layout-dependency checks.

    Conservatively marks IR unsafe when:
    - Duplicate IRLabel definitions exist.
    - Any IRJump uses a numeric target address.
    - Any instruction reads or modifies '@counter' outside the compiler's
      structured '__ret_<fn>' call/return protocol.
    """
    label_names: set[str] = set()
    for instr in instructions:
        if type(instr) is IRLabel:
            if instr.name in label_names:
                return True, label_names
            label_names.add(instr.name)
        elif (
            type(instr) is not IRSet
            and type(instr) is not IROp
            and type(instr) is not IRJump
            and type(instr) is not IRRaw
        ):
            # Custom IRNode subclasses may have opaque effects or @counter writes
            return True, label_names

    ret_vars_written_labels_only: dict[str, bool] = {}
    ret_vars_read_in_counter: set[str] = set()
    other_var_uses: set[str] = set()

    for instr in instructions:
        if type(instr) is IRJump:
            if _is_numeric_target(instr.target):
                return True, label_names
            if instr.cond != "always":
                if instr.a == "@counter" or instr.b == "@counter":
                    return True, label_names
                other_var_uses.add(instr.a)
                other_var_uses.add(instr.b)
        elif type(instr) is IROp:
            if instr.dest == "@counter" or instr.a == "@counter":
                return True, label_names
            is_unary = instr.op in UNARY_LOGIC_OPS
            if not is_unary and instr.b == "@counter":
                return True, label_names
            other_var_uses.add(instr.dest)
            other_var_uses.add(instr.a)
            if not is_unary:
                other_var_uses.add(instr.b)
        elif type(instr) is IRRaw:
            if "@counter" in instr.args:
                return True, label_names
            for arg in instr.args:
                other_var_uses.add(arg)
        elif type(instr) is IRSet:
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


def _has_unsafe_layout_dependencies(instructions: list[IRNode]) -> bool:
    """Return True if IR uses address-sensitive constructs outside compiler call protocol."""
    is_unsafe, _ = _check_safe_layout(instructions)
    return is_unsafe


_TMP_NAMES: tuple[str, ...] = tuple(f"__tmp{i}" for i in range(512))
_KNOWN_TMP_NAMES: frozenset[str] = frozenset(_TMP_NAMES)
_CONST_KEYWORDS: frozenset[str] = frozenset(("true", "false", "null"))
_EMPTY_TUPLE: tuple[str, ...] = ()
_EMPTY_SET: frozenset[int] = frozenset()
_BYTE_BIT_OFFSETS: tuple[tuple[int, ...], ...] = tuple(
    tuple(bit for bit in range(8) if (b >> bit) & 1) for b in range(256)
)
_RESERVED_COLOR_DENSE_LIMIT = 4096


def _is_compiler_temp(name: str) -> bool:
    """Return True if token is a compiler-generated temporary (__tmpN)."""
    if name in _KNOWN_TMP_NAMES:
        return True
    if len(name) > 5 and name.startswith("__tmp"):
        suffix = name[5:]
        return suffix.isascii() and suffix.isdigit()
    return False


def _is_literal_or_constant_token(token: str, label_names: set[str]) -> bool:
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
_SINGLE_DEST_RAW_OPCODES: dict[str, int] = {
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
_RAW_KEYWORD_INDICES: dict[str, set[int]] = {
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
_RAW_BLOCK_INDICES: dict[str, set[int]] = {
    "read": {1},
    "write": {1},
    "sensor": {1},
    "control": {1},
    "drawflush": {0},
    "printflush": {0},
    "radar": {4},
}


_EMPTY_INT_TUPLE: tuple[int, ...] = ()
_EMPTY_FSET: frozenset[int] = frozenset()
_RAW_BARRIER_OPS: frozenset[str] = frozenset(("sync", "set", "op", "jump"))
_RAW_DYNAMIC_OPS: frozenset[str] = frozenset(("ucontrol", "message", "cutscene"))
_RAW_KW_FSETS: dict[str, frozenset[int]] = {
    k: frozenset(v) for k, v in _RAW_KEYWORD_INDICES.items()
}
_RAW_BLOCK_FSETS: dict[str, frozenset[int]] = {
    k: frozenset(v) for k, v in _RAW_BLOCK_INDICES.items()
}
# Precomputed immutable IRRaw metadata: opcode -> (expected_arity, def_tuple, def_fset, non_sub_fset)
_RAW_STATIC_INFO: dict[
    str, tuple[int, tuple[int, ...], frozenset[int], frozenset[int]]
] = {}
for _op, _arity in OPCODE_ARG_COUNTS.items():
    if _op in _RAW_BARRIER_OPS or _op in _RAW_DYNAMIC_OPS:
        continue
    if _op in _SINGLE_DEST_RAW_OPCODES:
        _dt: tuple[int, ...] = (_SINGLE_DEST_RAW_OPCODES[_op],)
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
) -> tuple[tuple[int, ...], frozenset[int], frozenset[int], bool]:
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

    dyn_arity = OPCODE_ARG_COUNTS.get(op)
    if dyn_arity is None or len(args) != dyn_arity or op in _RAW_BARRIER_OPS:
        return _EMPTY_INT_TUPLE, _EMPTY_FSET, _EMPTY_FSET, False

    def_list: list[int] = []
    if op == "ucontrol":
        act = args[0] if args else ""
        if act == "getBlock":
            def_list = [3, 4, 5]
        elif act == "within":
            def_list = [4]
    elif op == "message":
        if len(args) >= 3 and args[2] != "@wait":
            def_list = [2]
    elif op == "cutscene" and args and args[0] in ("active", "getHud"):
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


def _classify_ir_raw(instr: IRRaw) -> tuple[list[int], set[int], bool]:
    """Classify an IRRaw instruction using SSOT opcode arity and role tables.

    Returns (def_arg_indices, non_substitutable_read_indices, is_known_safe).
    If is_known_safe is False, the instruction acts as an opaque barrier.
    """
    def_tuple, _, non_sub_fset, is_known = _classify_ir_raw_fast(instr)
    if not is_known:
        return [], set(), False
    return list(def_tuple), set(non_sub_fset), True


def _extract_ir_raw_tokens(
    instr: IRRaw,
) -> tuple[tuple[str, ...] | list[str], tuple[str, ...] | list[str], bool]:
    """Extract unfiltered (def_tokens, use_tokens, is_barrier) for an IRRaw node.

    Single source of truth for IRRaw operand roles shared across _get_ir_defs_uses,
    _build_ir_def_use, and _analyze_liveness_bitsets.
    """
    def_tuple, def_set, _, is_known = _classify_ir_raw_fast(instr)
    args = instr.args
    if not is_known:
        return args, args, True
    n_args = len(args)
    if def_tuple:
        if len(def_tuple) == 1:
            d0 = def_tuple[0]
            raw_defs: tuple[str, ...] | list[str] = (
                (args[d0],) if d0 < n_args else _EMPTY_TUPLE
            )
        else:
            raw_defs = [args[idx] for idx in def_tuple if idx < n_args]
    else:
        raw_defs = _EMPTY_TUPLE
    kw_set = _RAW_KW_FSETS.get(instr.opcode, _EMPTY_FSET)
    if not def_set and not kw_set:
        raw_uses: tuple[str, ...] | list[str] = args
    else:
        raw_uses = [
            arg
            for idx, arg in enumerate(args)
            if idx not in def_set and idx not in kw_set
        ]
    return raw_defs, raw_uses, False


def _get_ir_defs_uses(
    instr: IRNode, label_names: set[str]
) -> tuple[list[str], list[str], bool]:
    """Return (defs, uses, is_opaque_barrier) for an IRNode."""
    if type(instr) is IRLabel:
        return [], [], False

    if type(instr) is IRSet:
        defs = [instr.to] if not _is_literal_or_constant_token(instr.to, label_names) else []
        uses = (
            [instr.from_]
            if not _is_literal_or_constant_token(instr.from_, label_names)
            else []
        )
        return defs, uses, False

    if type(instr) is IROp:
        defs = [instr.dest] if not _is_literal_or_constant_token(instr.dest, label_names) else []
        uses = []
        if not _is_literal_or_constant_token(instr.a, label_names):
            uses.append(instr.a)
        if instr.op not in UNARY_LOGIC_OPS and not _is_literal_or_constant_token(instr.b, label_names):
            uses.append(instr.b)
        return defs, uses, False

    if type(instr) is IRJump:
        uses = []
        if instr.cond != "always":
            if not _is_literal_or_constant_token(instr.a, label_names):
                uses.append(instr.a)
            if not _is_literal_or_constant_token(instr.b, label_names):
                uses.append(instr.b)
        return [], uses, False

    if type(instr) is IRRaw:
        raw_defs, raw_uses, is_barrier = _extract_ir_raw_tokens(instr)
        if is_barrier:
            tokens = [
                a for a in raw_defs if not _is_literal_or_constant_token(a, label_names)
            ]
            return tokens, tokens, True
        defs = [
            tok for tok in raw_defs if not _is_literal_or_constant_token(tok, label_names)
        ]
        uses = [
            tok for tok in raw_uses if not _is_literal_or_constant_token(tok, label_names)
        ]
        return defs, uses, False

    return [], [], True


def _collect_referenced_labels(instructions: list[IRNode], label_names: set[str]) -> set[str]:
    """Return all label names referenced by IRJump targets or IRSet label assignments."""
    refs: set[str] = set()
    for instr in instructions:
        if type(instr) is IRJump and instr.target in label_names:
            refs.add(instr.target)
        elif type(instr) is IRSet and instr.from_ in label_names:
            refs.add(instr.from_)
    return refs


def _compute_basic_block_ids(instructions: list[IRNode], label_names: set[str]) -> list[int]:
    """Assign each instruction index a basic-block ID for local scope analysis.

    Unreferenced IRLabels do not split straight-line blocks; referenced labels,
    function entry labels (__fn_*), jumps, terminators, and unknown raw barriers do.
    """
    ref_labels = _collect_referenced_labels(instructions, label_names)
    n = len(instructions)
    bb_ids = [0] * n
    curr_bb = 0
    for idx, instr in enumerate(instructions):
        if type(instr) is IRLabel:
            if instr.name in ref_labels or instr.name.startswith("__fn_"):
                curr_bb += 1
            bb_ids[idx] = curr_bb
            continue
        bb_ids[idx] = curr_bb
        ends_block = False
        if type(instr) is IRJump or (type(instr) is IRSet and instr.to == "@counter"):
            ends_block = True
        elif type(instr) is IRRaw:
            _, _, _, is_known = _classify_ir_raw_fast(instr)
            if not is_known or instr.opcode in ("stop", "end"):
                ends_block = True
        if ends_block:
            curr_bb += 1
    return bb_ids


class IROptimizer:
    """Base interface for IR optimization passes."""

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        """Perform optimization and return transformed IR instructions."""
        raise NotImplementedError


class PassThroughOptimizer(IROptimizer):
    """Null optimizer for Phase 1 (preserves exact instructions)."""

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        return list(instructions)


class FallthroughJumpEliminationPass(IROptimizer):
    """C1: Eliminate unconditional jumps whose target is the next executable instruction.

    Preserves:
    - All conditional jumps (cond != 'always').
    - All IRLabel nodes (including labels referenced by IRSet).
    - Programs with numeric jump targets or non-protocol '@counter' accesses.
    """

    def _optimize_impl(self, ir: list[IRNode]) -> tuple[list[IRNode], bool]:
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
            kept: list[IRNode] | None = None
            n = len(ir)
            for i, instr in enumerate(ir):
                if type(instr) is IRJump and instr.cond == "always":
                    # Scan forward across consecutive IRLabels to see if target
                    # resolves to the exact address immediately following this jump.
                    is_fallthrough = False
                    j = i + 1
                    while j < n:
                        nxt_instr = ir[j]
                        if type(nxt_instr) is not IRLabel:
                            break
                        if nxt_instr.name == instr.target:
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

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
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

    def _optimize_impl(self, ir: list[IRNode]) -> tuple[list[IRNode], bool]:
        # Map each IRLabel name to the index of the first non-label instruction at or after it,
        # and collect jump indices in the same pass.
        first_exec_idx: dict[str, int | None] = {}
        pending_labels: list[str] = []
        uncond_jumps: list[int] = []
        cond_jumps: list[int] = []
        for idx, instr in enumerate(ir):
            if type(instr) is IRLabel:
                pending_labels.append(instr.name)
            else:
                if pending_labels:
                    for lbl in pending_labels:
                        first_exec_idx[lbl] = idx
                    pending_labels.clear()
                if type(instr) is IRJump:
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
            visited: set[str] = {start_target}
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

        result: list[IRNode] = list(ir)
        changed = False
        # Pass 1: thread unconditional jumps first.
        for idx in uncond_jumps:
            instr = result[idx]
            if type(instr) is IRJump:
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
            if type(instr) is IRJump:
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

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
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
        self, ir: list[IRNode], label_names: set[str]
    ) -> tuple[list[IRNode], bool]:
        kept: list[IRNode] | None = None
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

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


@dataclass(slots=True)
class _IRDefUseInfo:
    """Shared per-IR def/use, barrier, and temp-site table."""

    instr_defs: list[tuple[str, ...] | list[str]]
    instr_uses: list[tuple[str, ...] | list[str]]
    instr_barriers: list[bool]
    def_sites: dict[str, list[int]]
    use_sites: dict[str, list[int]]
    untouchable_temps: set[str]
    const_cache: dict[str, bool]
    source_ir: list[IRNode]
    source_len: int
    source_labels: frozenset[str] | None = None
    source_snapshot: tuple[object, ...] | None = None
    valid: bool = True


def _ir_structural_snapshot(ir: list[IRNode]) -> tuple[object, ...]:
    """Return an exact immutable structural snapshot of IR nodes for cache validation."""
    out: list[object] = []
    append = out.append
    for instr in ir:
        if type(instr) is IROp:
            append((1, instr.op, instr.dest, instr.a, instr.b))
        elif type(instr) is IRSet:
            append((2, instr.to, instr.from_))
        elif type(instr) is IRJump:
            append((3, instr.target, instr.cond, instr.a, instr.b))
        elif type(instr) is IRLabel:
            append((4, instr.name))
        elif type(instr) is IRRaw:
            append((5, instr.opcode, tuple(instr.args)))
        else:
            state = getattr(instr, "__dict__", None)
            if state is not None:
                append((6, type(instr), id(instr), tuple(sorted(state.items()))))
            else:
                append((6, type(instr), id(instr)))
    return tuple(out)


def _is_def_use_valid(
    def_use: _IRDefUseInfo | None,
    ir: list[IRNode],
    label_names: set[str],
    *,
    trusted: bool = False,
) -> bool:
    """Return True iff def_use is provably valid for (ir, label_names)."""
    if def_use is None or not def_use.valid or def_use.source_len != len(ir):
        return False
    if trusted:
        return def_use.source_ir is ir
    if def_use.source_snapshot is None or def_use.source_labels is None:
        return False
    if def_use.source_labels != label_names:
        return False
    return def_use.source_snapshot == _ir_structural_snapshot(ir)


def _build_ir_def_use(
    ir_in: list[IRNode],
    label_names: set[str],
    *,
    _include_snapshot: bool = True,
) -> _IRDefUseInfo:
    """Build per-instruction def/use/barrier tables and temp site maps in one pass."""
    n = len(ir_in)
    def_sites: dict[str, list[int]] = {}
    use_sites: dict[str, list[int]] = {}
    untouchable_temps: set[str] = set()
    instr_defs: list[tuple[str, ...] | list[str]] = [_EMPTY_TUPLE] * n
    instr_uses: list[tuple[str, ...] | list[str]] = [_EMPTY_TUPLE] * n
    instr_barriers: list[bool] = [False] * n
    const_cache: dict[str, bool] = {}
    known_tmps = _KNOWN_TMP_NAMES
    unary_ops = UNARY_LOGIC_OPS
    is_lit_tok = _is_literal_or_constant_token
    is_temp = _is_compiler_temp
    def_setdefault = def_sites.setdefault
    use_setdefault = use_sites.setdefault

    for idx, instr in enumerate(ir_in):
        if type(instr) is IRLabel:
            continue
        if type(instr) is IRSet:
            to_tok = instr.to
            from_tok = instr.from_
            c_to = const_cache.get(to_tok)
            if c_to is None:
                c_to = is_lit_tok(to_tok, label_names)
                const_cache[to_tok] = c_to
            if not c_to:
                instr_defs[idx] = (to_tok,)
                if to_tok in known_tmps or (to_tok.startswith("__tmp") and is_temp(to_tok)):
                    def_setdefault(to_tok, []).append(idx)
            c_from = const_cache.get(from_tok)
            if c_from is None:
                c_from = is_lit_tok(from_tok, label_names)
                const_cache[from_tok] = c_from
            if not c_from:
                instr_uses[idx] = (from_tok,)
                if from_tok in known_tmps or (
                    from_tok.startswith("__tmp") and is_temp(from_tok)
                ):
                    use_setdefault(from_tok, []).append(idx)
        elif type(instr) is IROp:
            dest_tok = instr.dest
            a_tok = instr.a
            c_d = const_cache.get(dest_tok)
            if c_d is None:
                c_d = is_lit_tok(dest_tok, label_names)
                const_cache[dest_tok] = c_d
            if not c_d:
                instr_defs[idx] = (dest_tok,)
                if dest_tok in known_tmps or (
                    dest_tok.startswith("__tmp") and is_temp(dest_tok)
                ):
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
                if a_tok in known_tmps or (a_tok.startswith("__tmp") and is_temp(a_tok)):
                    use_setdefault(a_tok, []).append(idx)
                if b_tok in known_tmps or (b_tok.startswith("__tmp") and is_temp(b_tok)):
                    use_setdefault(b_tok, []).append(idx)
            elif u_a:
                instr_uses[idx] = (a_tok,)
                if a_tok in known_tmps or (a_tok.startswith("__tmp") and is_temp(a_tok)):
                    use_setdefault(a_tok, []).append(idx)
            elif u_b:
                instr_uses[idx] = (b_tok,)
                if b_tok in known_tmps or (b_tok.startswith("__tmp") and is_temp(b_tok)):
                    use_setdefault(b_tok, []).append(idx)
        elif type(instr) is IRJump:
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
                    if a_tok in known_tmps or (a_tok.startswith("__tmp") and is_temp(a_tok)):
                        use_setdefault(a_tok, []).append(idx)
                    if b_tok in known_tmps or (b_tok.startswith("__tmp") and is_temp(b_tok)):
                        use_setdefault(b_tok, []).append(idx)
                elif u_a:
                    instr_uses[idx] = (a_tok,)
                    if a_tok in known_tmps or (a_tok.startswith("__tmp") and is_temp(a_tok)):
                        use_setdefault(a_tok, []).append(idx)
                elif u_b:
                    instr_uses[idx] = (b_tok,)
                    if b_tok in known_tmps or (b_tok.startswith("__tmp") and is_temp(b_tok)):
                        use_setdefault(b_tok, []).append(idx)
        elif type(instr) is IRRaw:
            raw_defs, raw_uses, is_barrier = _extract_ir_raw_tokens(instr)
            if is_barrier:
                instr_barriers[idx] = True
                tokens: list[str] = []
                for a in raw_defs:
                    c_x = const_cache.get(a)
                    if c_x is None:
                        c_x = is_lit_tok(a, label_names)
                        const_cache[a] = c_x
                    if not c_x:
                        tokens.append(a)
                        if a in known_tmps or (a.startswith("__tmp") and is_temp(a)):
                            untouchable_temps.add(a)
                            def_setdefault(a, []).append(idx)
                            use_setdefault(a, []).append(idx)
                if tokens:
                    instr_defs[idx] = tokens
                    instr_uses[idx] = tokens
            else:
                defs: list[str] = []
                for d_tok in raw_defs:
                    c_x = const_cache.get(d_tok)
                    if c_x is None:
                        c_x = is_lit_tok(d_tok, label_names)
                        const_cache[d_tok] = c_x
                    if not c_x:
                        defs.append(d_tok)
                        if d_tok in known_tmps or (
                            d_tok.startswith("__tmp") and is_temp(d_tok)
                        ):
                            def_setdefault(d_tok, []).append(idx)
                uses: list[str] = []
                for u_tok in raw_uses:
                    c_x = const_cache.get(u_tok)
                    if c_x is None:
                        c_x = is_lit_tok(u_tok, label_names)
                        const_cache[u_tok] = c_x
                    if not c_x:
                        uses.append(u_tok)
                        if u_tok in known_tmps or (
                            u_tok.startswith("__tmp") and is_temp(u_tok)
                        ):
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
                    if is_temp(tok):
                        untouchable_temps.add(tok)
                for tok in uses:
                    if is_temp(tok):
                        untouchable_temps.add(tok)
            for d in defs:
                if is_temp(d):
                    def_setdefault(d, []).append(idx)
            for u in uses:
                if is_temp(u):
                    use_setdefault(u, []).append(idx)

    return _IRDefUseInfo(
        instr_defs=instr_defs,
        instr_uses=instr_uses,
        instr_barriers=instr_barriers,
        def_sites=def_sites,
        use_sites=use_sites,
        untouchable_temps=untouchable_temps,
        const_cache=const_cache,
        source_ir=ir_in,
        source_len=n,
        source_labels=frozenset(label_names) if _include_snapshot else None,
        source_snapshot=_ir_structural_snapshot(ir_in) if _include_snapshot else None,
    )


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

    def _optimize_with_def_use(
        self,
        ir_in: list[IRNode],
        label_names: set[str],
        *,
        _include_snapshot: bool = True,
    ) -> tuple[list[IRNode], bool, _IRDefUseInfo | None]:
        n = len(ir_in)
        if n == 0:
            return ir_in, False, None

        du = _build_ir_def_use(ir_in, label_names, _include_snapshot=_include_snapshot)
        def_sites = du.def_sites
        if not def_sites:
            if not du.use_sites:
                # Release per-instruction tables when no compiler temps exist so
                # subsequent Phase-1 passes do not retain unnecessary peak memory.
                du.instr_defs = []
                du.instr_uses = []
                du.instr_barriers = []
                du.const_cache = {}
            return ir_in, False, du

        use_sites = du.use_sites
        untouchable_temps = du.untouchable_temps
        instr_defs = du.instr_defs
        instr_uses = du.instr_uses
        instr_barriers = du.instr_barriers
        const_cache = du.const_cache
        is_lit_tok = _is_literal_or_constant_token

        # Defer basic-block analysis and list copy until a candidate actually needs them.
        bb_ids: list[int] | None = None
        ir: list[IRNode | None] | None = None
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

                    uses_of_tmp = use_sites.get(tmp, _EMPTY_INT_TUPLE)

                    # 1. Dead pure temporary elimination
                    if len(uses_of_tmp) == 0:
                        is_pure_producer = False
                        if (type(instr) is IRSet and not instr.to.startswith("@")) or (
                            type(instr) is IROp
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
                    if consumer is None:
                        break
                    # Quick structural reject before computing bb_ids:
                    # Rule 2 requires producer IRSet; Rule 3 requires consumer IRSet(from_=tmp).
                    if type(instr) is not IRSet and not (
                        type(consumer) is IRSet and consumer.from_ == tmp
                    ):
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
                    if type(instr) is IRSet:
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

                        new_consumer: IRNode | None = None
                        if type(consumer) is IRSet and consumer.from_ == tmp:
                            new_consumer = IRSet(to=consumer.to, from_=val, loc=consumer.loc)
                        elif type(consumer) is IROp:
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
                        elif type(consumer) is IRJump and consumer.cond != "always":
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
                        elif type(consumer) is IRRaw:
                            _, _, non_sub, is_known = _classify_ir_raw_fast(consumer)
                            if is_known:
                                c_args = consumer.args
                                replaced = False
                                new_args: list[str] | None = None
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
                            new_uses_j: list[str] = []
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
                        or x.startswith(("@", "__ret_"))
                        or x in _CONST_KEYWORDS
                        or x in label_names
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
                            if type(mid) is IRSet or type(mid) is IROp:
                                if (type(mid) is IROp and mid.op == "rand") or any(
                                    not _is_compiler_temp(d) for d in defs_k
                                ):
                                    x_aliased = True
                                    break
                            elif type(mid) is not IRLabel:
                                x_aliased = True
                                break
                    if x_aliased:
                        break

                    new_producer: IRNode | None = None
                    if type(instr) is IROp and instr.dest == tmp:
                        new_producer = IROp(
                            op=instr.op,
                            dest=x,
                            a=instr.a,
                            b=instr.b,
                            loc=instr.loc,
                        )
                    elif type(instr) is IRRaw:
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
            return ir_in, False, du
        du.valid = False
        return [node for node in ir if node is not None], True, None

    def _optimize_impl(
        self, ir_in: list[IRNode], label_names: set[str]
    ) -> tuple[list[IRNode], bool]:
        out, changed, _ = self._optimize_with_def_use(ir_in, label_names)
        return out, changed

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


@dataclass(slots=True)
class IRBasicBlock:
    """Basic block over symbolic IR instructions for CFG and liveness analysis."""

    block_id: int
    start_idx: int
    end_idx: int
    instr_indices: list[int] = field(default_factory=list)
    succs: list[int] = field(default_factory=list)
    preds: list[int] = field(default_factory=list)
    use_set: set[str] = field(default_factory=set)
    def_set: set[str] = field(default_factory=set)
    live_in: set[str] = field(default_factory=set)
    live_out: set[str] = field(default_factory=set)


@dataclass(slots=True)
class IRCFG:
    """Control Flow Graph constructed over symbolic IR."""

    blocks: list[IRBasicBlock]
    idx_to_block: dict[int, int]
    label_to_block: dict[str, int]


@dataclass(slots=True)
class LivenessResult:
    """Liveness and interference analysis result for compiler temporaries (__tmpN)."""

    cfg: IRCFG
    interference: dict[str, set[str]]
    pinned_temps: set[str]
    all_temps: list[str]


def build_ir_cfg(
    instructions: list[IRNode], label_names: set[str] | None = None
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

    label_to_idx: dict[str, int] = {}
    ret_site_pairs: list[tuple[str, str]] = []
    leaders: set[int] = {0}

    for i, instr in enumerate(instructions):
        if type(instr) is IRLabel:
            label_to_idx[instr.name] = i
            leaders.add(i)
        elif type(instr) is IRJump:
            if i + 1 < n:
                leaders.add(i + 1)
        elif type(instr) is IRSet:
            if instr.to == "@counter":
                if i + 1 < n:
                    leaders.add(i + 1)
            elif instr.to.startswith("__ret_"):
                ret_site_pairs.append((instr.to, instr.from_))
        elif type(instr) is IRRaw and instr.opcode in ("stop", "end") and i + 1 < n:
            leaders.add(i + 1)

    # Map __ret_<fn> -> set of return-site label instruction indices
    ret_sites: dict[str, set[int]] = {}
    for ret_var, target_lbl in ret_site_pairs:
        lbl_idx = label_to_idx.get(target_lbl)
        if lbl_idx is not None:
            ret_sites.setdefault(ret_var, set()).add(lbl_idx)

    sorted_leaders = sorted(leaders)
    num_blocks = len(sorted_leaders)
    blocks: list[IRBasicBlock] = []
    idx_to_block: dict[int, int] = {}

    for b_id, start in enumerate(sorted_leaders):
        end = (sorted_leaders[b_id + 1] - 1) if (b_id + 1 < num_blocks) else (n - 1)
        indices = list(range(start, end + 1))
        blk = IRBasicBlock(block_id=b_id, start_idx=start, end_idx=end, instr_indices=indices)
        blocks.append(blk)
        for idx in indices:
            idx_to_block[idx] = b_id

    label_to_block: dict[str, int] = {
        lbl: idx_to_block[idx] for lbl, idx in label_to_idx.items()
    }

    for blk in blocks:
        b_id = blk.block_id
        last = instructions[blk.end_idx]
        if type(last) is IRJump:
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
        elif type(last) is IRSet and last.to == "@counter":
            for r_idx in sorted(ret_sites.get(last.from_, _EMPTY_SET)):
                dst_id = idx_to_block[r_idx]
                if dst_id not in blk.succs:
                    blk.succs.append(dst_id)
                if b_id not in blocks[dst_id].preds:
                    blocks[dst_id].preds.append(b_id)
        elif type(last) is IRRaw and last.opcode == "stop":
            pass
        elif type(last) is IRRaw and last.opcode == "end":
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


@dataclass(slots=True)
class _BitsetLiveness:
    """Internal integer-bitset representation of CFG liveness and interference."""

    cfg: IRCFG | None
    all_temps: list[str]
    use_masks: list[int]
    def_masks: list[int]
    live_in_masks: list[int]
    live_out_masks: list[int]
    interference_masks: list[int]
    pinned_mask: int


def _decode_bitmask(mask: int, all_temps: list[str]) -> set[str]:
    """Decode an integer bitmask of temporary indices into a set of temp names."""
    out: set[str] = set()
    add = out.add
    if mask.bit_length() > 64 and mask.bit_count() > 8:
        bb = _BYTE_BIT_OFFSETS
        base = 0
        for b in mask.to_bytes((mask.bit_length() + 7) >> 3, "little"):
            if b:
                for off in bb[b]:
                    add(all_temps[base + off])
            base += 8
        return out
    m = mask
    while m:
        lsb = m & -m
        add(all_temps[lsb.bit_length() - 1])
        m ^= lsb
    return out


def _symmetrize_interference_masks(interference_masks: list[int]) -> None:
    """Symmetrize interference bitmasks in-place so edge (i, j) is recorded in both rows."""
    bb = _BYTE_BIT_OFFSETS
    for d_idx, adj in enumerate(interference_masks):
        if not adj:
            continue
        bit_d = 1 << d_idx
        if adj.bit_length() > 64 and adj.bit_count() > 8:
            base = 0
            for b in adj.to_bytes((adj.bit_length() + 7) >> 3, "little"):
                if b:
                    for off in bb[b]:
                        interference_masks[base + off] |= bit_d
                base += 8
        else:
            m = adj
            while m:
                lsb = m & -m
                interference_masks[lsb.bit_length() - 1] |= bit_d
                m ^= lsb


def _build_compact_cfg(
    instructions: list[IRNode],
) -> tuple[list[int], list[int], list[list[int]]]:
    """Build lightweight parallel CFG arrays (starts, ends, succs) without IRBasicBlock allocation."""
    n = len(instructions)
    if n == 0:
        return [], [], []

    label_to_idx: dict[str, int] = {}
    ret_site_pairs: list[tuple[str, str]] = []
    leaders: set[int] = {0}
    leaders_add = leaders.add

    for i, instr in enumerate(instructions):
        if type(instr) is IRLabel:
            label_to_idx[instr.name] = i
            leaders_add(i)
        elif type(instr) is IRJump:
            if i + 1 < n:
                leaders_add(i + 1)
        elif type(instr) is IRSet:
            if instr.to == "@counter":
                if i + 1 < n:
                    leaders_add(i + 1)
            elif instr.to.startswith("__ret_"):
                ret_site_pairs.append((instr.to, instr.from_))
        elif type(instr) is IRRaw and instr.opcode in ("stop", "end") and i + 1 < n:
            leaders_add(i + 1)

    ret_sites: dict[str, set[int]] = {}
    for ret_var, target_lbl in ret_site_pairs:
        lbl_idx = label_to_idx.get(target_lbl)
        if lbl_idx is not None:
            ret_sites.setdefault(ret_var, set()).add(lbl_idx)

    starts = sorted(leaders)
    num_blocks = len(starts)
    ends = [
        (starts[b + 1] - 1) if (b + 1 < num_blocks) else (n - 1)
        for b in range(num_blocks)
    ]

    # Map leader start index -> block id (every jump/return target or fallthrough start is a leader!)
    start_to_block: dict[int, int] = {s: b for b, s in enumerate(starts)}
    label_to_block: dict[str, int] = {
        lbl: start_to_block[idx] for lbl, idx in label_to_idx.items()
    }

    succs: list[list[int]] = []
    succs_append = succs.append
    for b_id in range(num_blocks):
        end_idx = ends[b_id]
        last = instructions[end_idx]
        if type(last) is IRJump:
            b_succs: list[int] = []
            dst_id = label_to_block.get(last.target)
            if dst_id is not None:
                b_succs.append(dst_id)
            if last.cond != "always" and end_idx + 1 < n:
                fall_id = start_to_block[end_idx + 1]
                if fall_id != dst_id:
                    b_succs.append(fall_id)
            succs_append(b_succs)
        elif type(last) is IRSet and last.to == "@counter":
            b_succs = []
            for r_idx in sorted(ret_sites.get(last.from_, _EMPTY_SET)):
                dst_id = start_to_block[r_idx]
                if dst_id not in b_succs:
                    b_succs.append(dst_id)
            succs_append(b_succs)
        elif type(last) is IRRaw and last.opcode == "stop":
            succs_append([])
        elif type(last) is IRRaw and last.opcode == "end":
            succs_append([0])
        elif end_idx + 1 < n:
            succs_append([start_to_block[end_idx + 1]])
        else:
            succs_append([])

    return starts, ends, succs


def _analyze_liveness_bitsets(
    instructions: list[IRNode],
    label_names: set[str],
    def_use: _IRDefUseInfo | None = None,
    *,
    build_full_cfg: bool = False,
    symmetrize: bool = True,
    _trusted_def_use: bool = False,
) -> _BitsetLiveness:
    """Compute backward liveness and interference using integer bitmasks."""
    n = len(instructions)
    if n == 0:
        cfg = IRCFG(blocks=[], idx_to_block={}, label_to_block={}) if build_full_cfg else None
        return _BitsetLiveness(
            cfg=cfg,
            all_temps=[],
            use_masks=[],
            def_masks=[],
            live_in_masks=[],
            live_out_masks=[],
            interference_masks=[],
            pinned_mask=0,
        )

    if build_full_cfg:
        cfg = build_ir_cfg(instructions, label_names=label_names)
        starts = [blk.start_idx for blk in cfg.blocks]
        ends = [blk.end_idx for blk in cfg.blocks]
        succs_list = [blk.succs for blk in cfg.blocks]
    else:
        cfg = None
        starts, ends, succs_list = _build_compact_cfg(instructions)

    num_blocks = len(starts)
    du_valid = _is_def_use_valid(
        def_use, instructions, label_names, trusted=_trusted_def_use
    )
    if du_valid and def_use is not None and not def_use.def_sites and not def_use.use_sites:
        return _BitsetLiveness(
            cfg=cfg,
            all_temps=[],
            use_masks=[0] * num_blocks,
            def_masks=[0] * num_blocks,
            live_in_masks=[0] * num_blocks,
            live_out_masks=[0] * num_blocks,
            interference_masks=[],
            pinned_mask=0,
        )

    all_temps: list[str] = []
    temp_to_idx: dict[str, int] = {}
    temp_to_bit: dict[str, int] = {}
    all_append = all_temps.append
    idx_get = temp_to_idx.get
    bit_get = temp_to_bit.get
    known_tmps = _KNOWN_TMP_NAMES
    is_temp = _is_compiler_temp

    def _register_temp(tok: str) -> tuple[int, int]:
        t_i = len(all_temps)
        bit = 1 << t_i
        temp_to_idx[tok] = t_i
        temp_to_bit[tok] = bit
        all_append(tok)
        return t_i, bit

    instr_def_masks: list[int] = [0] * n
    instr_single_def_idx: list[int] = [-1] * n
    instr_use_masks: list[int] = [0] * n
    instr_multi_def: list[bool] = [False] * n
    instr_barriers: list[bool]

    if du_valid and def_use is not None:
        instr_barriers = def_use.instr_barriers
        du_defs = def_use.instr_defs
        du_uses = def_use.instr_uses
        for idx in range(n):
            uses_i = du_uses[idx]
            if uses_i:
                if len(uses_i) == 1:
                    tok = uses_i[0]
                    if tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok)):
                        bit = bit_get(tok)
                        if bit is None:
                            _, bit = _register_temp(tok)
                        instr_use_masks[idx] = bit
                else:
                    u_mask = 0
                    for tok in uses_i:
                        if tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok)):
                            bit = bit_get(tok)
                            if bit is None:
                                _, bit = _register_temp(tok)
                            u_mask |= bit
                    if u_mask:
                        instr_use_masks[idx] = u_mask
            defs_i = du_defs[idx]
            if defs_i:
                if len(defs_i) == 1:
                    tok = defs_i[0]
                    if tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok)):
                        t_i = idx_get(tok)
                        if t_i is None:
                            t_i, bit = _register_temp(tok)
                        else:
                            bit = temp_to_bit[tok]
                        instr_def_masks[idx] = bit
                        instr_single_def_idx[idx] = t_i
                else:
                    d_mask = 0
                    d_count = 0
                    last_ti = -1
                    for tok in defs_i:
                        if tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok)):
                            t_i = idx_get(tok)
                            if t_i is None:
                                t_i, bit = _register_temp(tok)
                            else:
                                bit = temp_to_bit[tok]
                            d_mask |= bit
                            d_count += 1
                            last_ti = t_i
                    if d_mask:
                        instr_def_masks[idx] = d_mask
                        if d_count == 1:
                            instr_single_def_idx[idx] = last_ti
                        else:
                            instr_multi_def[idx] = True
    else:
        instr_barriers = [False] * n
        unary_ops = UNARY_LOGIC_OPS
        for idx, instr in enumerate(instructions):
            if type(instr) is IRLabel:
                continue
            if type(instr) is IROp:
                a = instr.a
                u_mask = 0
                if a not in label_names and (
                    a in known_tmps or (a.startswith("__tmp") and is_temp(a))
                ):
                    bit = bit_get(a)
                    if bit is None:
                        _, bit = _register_temp(a)
                    u_mask |= bit
                if instr.op not in unary_ops:
                    b = instr.b
                    if b not in label_names and (
                        b in known_tmps or (b.startswith("__tmp") and is_temp(b))
                    ):
                        bit = bit_get(b)
                        if bit is None:
                            _, bit = _register_temp(b)
                        u_mask |= bit
                if u_mask:
                    instr_use_masks[idx] = u_mask
                d = instr.dest
                if d not in label_names and (
                    d in known_tmps or (d.startswith("__tmp") and is_temp(d))
                ):
                    t_i = idx_get(d)
                    if t_i is None:
                        t_i, bit = _register_temp(d)
                    else:
                        bit = temp_to_bit[d]
                    instr_def_masks[idx] = bit
                    instr_single_def_idx[idx] = t_i
            elif type(instr) is IRSet:
                u = instr.from_
                if u not in label_names and (
                    u in known_tmps or (u.startswith("__tmp") and is_temp(u))
                ):
                    bit = bit_get(u)
                    if bit is None:
                        _, bit = _register_temp(u)
                    instr_use_masks[idx] = bit
                d = instr.to
                if d not in label_names and (
                    d in known_tmps or (d.startswith("__tmp") and is_temp(d))
                ):
                    t_i = idx_get(d)
                    if t_i is None:
                        t_i, bit = _register_temp(d)
                    else:
                        bit = temp_to_bit[d]
                    instr_def_masks[idx] = bit
                    instr_single_def_idx[idx] = t_i
            elif type(instr) is IRJump:
                if instr.cond != "always":
                    a = instr.a
                    b = instr.b
                    u_mask = 0
                    if a not in label_names and (
                        a in known_tmps or (a.startswith("__tmp") and is_temp(a))
                    ):
                        bit = bit_get(a)
                        if bit is None:
                            _, bit = _register_temp(a)
                        u_mask |= bit
                    if b not in label_names and (
                        b in known_tmps or (b.startswith("__tmp") and is_temp(b))
                    ):
                        bit = bit_get(b)
                        if bit is None:
                            _, bit = _register_temp(b)
                        u_mask |= bit
                    if u_mask:
                        instr_use_masks[idx] = u_mask
            elif type(instr) is IRRaw:
                raw_defs, raw_uses, is_barrier = _extract_ir_raw_tokens(instr)
                if is_barrier:
                    instr_barriers[idx] = True
                    t_mask = 0
                    t_count = 0
                    last_ti = -1
                    for tok in raw_defs:
                        if tok not in label_names and (
                            tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok))
                        ):
                            t_i = idx_get(tok)
                            if t_i is None:
                                t_i, bit = _register_temp(tok)
                            else:
                                bit = temp_to_bit[tok]
                            t_mask |= bit
                            t_count += 1
                            last_ti = t_i
                    if t_mask:
                        instr_use_masks[idx] = t_mask
                        instr_def_masks[idx] = t_mask
                        if t_count == 1:
                            instr_single_def_idx[idx] = last_ti
                        else:
                            instr_multi_def[idx] = True
                else:
                    u_mask = 0
                    for tok in raw_uses:
                        if tok not in label_names and (
                            tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok))
                        ):
                            bit = bit_get(tok)
                            if bit is None:
                                _, bit = _register_temp(tok)
                            u_mask |= bit
                    if u_mask:
                        instr_use_masks[idx] = u_mask
                    d_mask = 0
                    d_count = 0
                    last_ti = -1
                    for tok in raw_defs:
                        if tok not in label_names and (
                            tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok))
                        ):
                            t_i = idx_get(tok)
                            if t_i is None:
                                t_i, bit = _register_temp(tok)
                            else:
                                bit = temp_to_bit[tok]
                            d_mask |= bit
                            d_count += 1
                            last_ti = t_i
                    if d_mask:
                        instr_def_masks[idx] = d_mask
                        if d_count == 1:
                            instr_single_def_idx[idx] = last_ti
                        else:
                            instr_multi_def[idx] = True
            else:
                defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
                instr_barriers[idx] = is_barrier
                u_mask = 0
                for tok in uses:
                    if is_temp(tok):
                        bit = bit_get(tok)
                        if bit is None:
                            _, bit = _register_temp(tok)
                        u_mask |= bit
                if u_mask:
                    instr_use_masks[idx] = u_mask
                d_mask = 0
                d_count = 0
                last_ti = -1
                for tok in defs:
                    if is_temp(tok):
                        t_i = idx_get(tok)
                        if t_i is None:
                            t_i, bit = _register_temp(tok)
                        else:
                            bit = temp_to_bit[tok]
                        d_mask |= bit
                        d_count += 1
                        last_ti = t_i
                if d_mask:
                    instr_def_masks[idx] = d_mask
                    if d_count == 1:
                        instr_single_def_idx[idx] = last_ti
                    else:
                        instr_multi_def[idx] = True

    use_masks: list[int] = [0] * num_blocks
    def_masks: list[int] = [0] * num_blocks
    live_in_masks: list[int] = [0] * num_blocks
    live_out_masks: list[int] = [0] * num_blocks

    num_temps = len(all_temps)
    if num_temps == 0:
        return _BitsetLiveness(
            cfg=cfg,
            all_temps=all_temps,
            use_masks=use_masks,
            def_masks=def_masks,
            live_in_masks=live_in_masks,
            live_out_masks=live_out_masks,
            interference_masks=[],
            pinned_mask=0,
        )

    is_single_acyclic = num_blocks == 1 and not succs_list[0]
    if build_full_cfg or not is_single_acyclic:
        # Compute per-block upward-exposed use_mask and def_mask (restricted to __tmpN)
        for b_id in range(num_blocks):
            u_mask = 0
            d_mask = 0
            for idx in range(starts[b_id], ends[b_id] + 1):
                im_use = instr_use_masks[idx]
                if im_use:
                    u_mask |= im_use & ~d_mask
                im_def = instr_def_masks[idx]
                if im_def:
                    d_mask |= im_def
            use_masks[b_id] = u_mask
            def_masks[b_id] = d_mask
            live_in_masks[b_id] = u_mask

        # Backward dataflow fixed-point over integer bitmasks
        if not is_single_acyclic:
            changed = True
            while changed:
                changed = False
                for b_id in range(num_blocks - 1, -1, -1):
                    succs = succs_list[b_id]
                    n_succs = len(succs)
                    if n_succs == 0:
                        continue
                    if n_succs == 1:
                        new_out = live_in_masks[succs[0]]
                    else:
                        new_out = 0
                        for s_id in succs:
                            new_out |= live_in_masks[s_id]
                    if new_out == live_out_masks[b_id]:
                        continue
                    live_out_masks[b_id] = new_out
                    new_in = use_masks[b_id] | (new_out & ~def_masks[b_id])
                    if new_in != live_in_masks[b_id]:
                        live_in_masks[b_id] = new_in
                        changed = True

    interference_masks: list[int] = [0] * num_temps
    # Any temporary live-in at program entry may be read before definition -> pin it
    pinned_mask = live_in_masks[0] if (num_blocks > 0 and (build_full_cfg or not is_single_acyclic)) else 0

    # Intra-block backward sweep to build exact bitmask interference edges
    for b_id in range(num_blocks):
        live = live_out_masks[b_id]
        for idx in range(ends[b_id], starts[b_id] - 1, -1):
            d_mask = instr_def_masks[idx]
            u_mask = instr_use_masks[idx]
            if instr_barriers[idx]:
                pinned_mask |= live | d_mask | u_mask
            if d_mask:
                s_idx = instr_single_def_idx[idx]
                if s_idx >= 0:
                    if live:
                        live &= ~d_mask
                        if live:
                            interference_masks[s_idx] |= live
                else:
                    conflict = (live | d_mask | u_mask) if instr_multi_def[idx] else live
                    if conflict:
                        m = d_mask
                        while m:
                            lsb = m & -m
                            c_without_d = conflict & ~lsb
                            if c_without_d:
                                interference_masks[lsb.bit_length() - 1] |= c_without_d
                            m ^= lsb
                    live &= ~d_mask
            if u_mask:
                live |= u_mask
        if is_single_acyclic and not build_full_cfg:
            # For a single acyclic block, `live` after sweeping to index 0 is live_in_masks[0].
            pinned_mask |= live
            live_in_masks[0] = live

    if symmetrize:
        _symmetrize_interference_masks(interference_masks)

    return _BitsetLiveness(
        cfg=cfg,
        all_temps=all_temps,
        use_masks=use_masks,
        def_masks=def_masks,
        live_in_masks=live_in_masks,
        live_out_masks=live_out_masks,
        interference_masks=interference_masks,
        pinned_mask=pinned_mask,
    )


def analyze_liveness(
    instructions: list[IRNode], label_names: set[str] | None = None
) -> LivenessResult:
    """Compute backward liveness and interference graph for compiler temporaries (__tmpN)."""
    if label_names is None:
        label_names, _ = _collect_label_names(instructions)
    bs = _analyze_liveness_bitsets(instructions, label_names, build_full_cfg=True)
    assert bs.cfg is not None
    all_temps = bs.all_temps
    if not all_temps:
        return LivenessResult(cfg=bs.cfg, interference={}, pinned_temps=set(), all_temps=[])

    for b_id, blk in enumerate(bs.cfg.blocks):
        if bs.use_masks[b_id]:
            blk.use_set = _decode_bitmask(bs.use_masks[b_id], all_temps)
        if bs.def_masks[b_id]:
            blk.def_set = _decode_bitmask(bs.def_masks[b_id], all_temps)
        if bs.live_in_masks[b_id]:
            blk.live_in = _decode_bitmask(bs.live_in_masks[b_id], all_temps)
        if bs.live_out_masks[b_id]:
            blk.live_out = _decode_bitmask(bs.live_out_masks[b_id], all_temps)

    interference: dict[str, set[str]] = {
        all_temps[i]: _decode_bitmask(bs.interference_masks[i], all_temps)
        for i in range(len(all_temps))
    }
    pinned = _decode_bitmask(bs.pinned_mask, all_temps) if bs.pinned_mask else set()
    return LivenessResult(
        cfg=bs.cfg,
        interference=interference,
        pinned_temps=pinned,
        all_temps=all_temps,
    )


def _rewrite_ir_temps(
    instructions: list[IRNode], mapping: dict[str, str], label_names: set[str]
) -> list[IRNode]:
    """Rewrite compiler temporary register names in IR nodes according to mapping."""
    if not mapping:
        return list(instructions)

    out: list[IRNode] = []
    out_append = out.append
    map_get = mapping.get
    unary_ops = UNARY_LOGIC_OPS
    raw_kw_fsets = _RAW_KW_FSETS
    empty_fs = _EMPTY_FSET
    for instr in instructions:
        if type(instr) is IRSet:
            to_v = instr.to
            from_v = instr.from_
            new_to = map_get(to_v, to_v)
            new_from = from_v if from_v in label_names else map_get(from_v, from_v)
            if new_to is not to_v or new_from is not from_v:
                out_append(IRSet(to=new_to, from_=new_from, loc=instr.loc))
            else:
                out_append(instr)
        elif type(instr) is IROp:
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
        elif type(instr) is IRJump:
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
        elif type(instr) is IRRaw:
            _, _, _, is_known = _classify_ir_raw_fast(instr)
            if not is_known:
                out_append(instr)
                continue
            kw_set = raw_kw_fsets.get(instr.opcode, empty_fs)
            orig_args = instr.args
            new_args: list[str] | None = None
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
        self,
        ir: list[IRNode],
        label_names: set[str],
        def_use: _IRDefUseInfo | None = None,
        *,
        _trusted_def_use: bool = False,
    ) -> tuple[list[IRNode], bool]:
        du_valid = _is_def_use_valid(
            def_use, ir, label_names, trusted=_trusted_def_use
        )
        if du_valid and def_use is not None:
            if not def_use.def_sites and not def_use.use_sites:
                return ir, False
            active_def_use: _IRDefUseInfo | None = def_use
            active_trusted = True
        else:
            active_def_use = None
            active_trusted = False
            has_any_temp = False
            for instr in ir:
                if type(instr) is IRSet:
                    if _is_compiler_temp(instr.to) or _is_compiler_temp(instr.from_):
                        has_any_temp = True
                        break
                elif type(instr) is IROp:
                    if _is_compiler_temp(instr.dest) or _is_compiler_temp(instr.a) or (
                        instr.op not in UNARY_LOGIC_OPS and _is_compiler_temp(instr.b)
                    ):
                        has_any_temp = True
                        break
                elif type(instr) is IRJump:
                    if instr.cond != "always" and (
                        _is_compiler_temp(instr.a) or _is_compiler_temp(instr.b)
                    ):
                        has_any_temp = True
                        break
                elif type(instr) is IRRaw and any(_is_compiler_temp(a) for a in instr.args):
                    has_any_temp = True
                    break
            if not has_any_temp:
                return ir, False

        bs = _analyze_liveness_bitsets(
            ir,
            label_names=label_names,
            def_use=active_def_use,
            build_full_cfg=False,
            symmetrize=False,
            _trusted_def_use=active_trusted,
        )
        all_temps = bs.all_temps
        num_temps = len(all_temps)
        if num_temps == 0:
            return ir, False

        pinned_mask = bs.pinned_mask
        dense_limit = min(num_temps, _RESERVED_COLOR_DENSE_LIMIT)
        reserved_color_mask = 0
        reserved_high: set[int] | None = None
        if pinned_mask:
            if pinned_mask.bit_length() > 64 and pinned_mask.bit_count() > 8:
                bb = _BYTE_BIT_OFFSETS
                base = 0
                for b in pinned_mask.to_bytes(
                    (pinned_mask.bit_length() + 7) >> 3, "little"
                ):
                    if b:
                        for off in bb[b]:
                            t = all_temps[base + off]
                            if _is_compiler_temp(t):
                                c_idx = int(t[5:])
                                if c_idx < dense_limit:
                                    reserved_color_mask |= 1 << c_idx
                                elif reserved_high is None:
                                    reserved_high = {c_idx}
                                else:
                                    reserved_high.add(c_idx)
                    base += 8
            else:
                m = pinned_mask
                while m:
                    lsb = m & -m
                    t = all_temps[lsb.bit_length() - 1]
                    if _is_compiler_temp(t):
                        c_idx = int(t[5:])
                        if c_idx < dense_limit:
                            reserved_color_mask |= 1 << c_idx
                        elif reserved_high is None:
                            reserved_high = {c_idx}
                        else:
                            reserved_high.add(c_idx)
                    m ^= lsb

        if label_names:
            known_tmps = _KNOWN_TMP_NAMES
            is_temp = _is_compiler_temp
            for lbl in label_names:
                if lbl in known_tmps or (lbl.startswith("__tmp") and is_temp(lbl)):
                    c_idx = int(lbl[5:])
                    if c_idx < dense_limit:
                        reserved_color_mask |= 1 << c_idx
                    elif reserved_high is None:
                        reserved_high = {c_idx}
                    else:
                        reserved_high.add(c_idx)

        interference_masks = bs.interference_masks
        mapping: dict[str, str] = {}
        tmp_names = _TMP_NAMES

        # Palette-based greedy graph coloring over unsymmetrized interference bitmasks:
        # palette_colors[k] holds strictly increasing non-reserved colors;
        # palette_members[k] is the bitmask of vertices < i assigned palette_colors[k];
        # palette_forbids[k] accumulates upper-triangle edges (adj >= bit_v) from palette_members[k].
        palette_colors: list[int] = []
        palette_members: list[int] = []
        palette_forbids: list[int] = []
        all_forbids = 0
        used_or_reserved_mask = reserved_color_mask
        next_high_color = dense_limit
        has_reserved = reserved_color_mask != 0 or reserved_high is not None

        for i in range(num_temps):
            bit_i = 1 << i
            if pinned_mask and (pinned_mask & bit_i):
                continue
            adj = interference_masks[i]
            n_pal = len(palette_members)
            chosen_slot = -1
            if not (all_forbids and (all_forbids & bit_i)):
                if not adj:
                    if n_pal:
                        chosen_slot = 0
                else:
                    for k in range(n_pal):
                        if not (adj & palette_members[k]):
                            chosen_slot = k
                            break
            else:
                for k in range(n_pal):
                    if not ((adj & palette_members[k]) or (palette_forbids[k] & bit_i)):
                        chosen_slot = k
                        break

            if chosen_slot >= 0:
                color = palette_colors[chosen_slot]
                palette_members[chosen_slot] |= bit_i
                if adj >= bit_i:
                    palette_forbids[chosen_slot] |= adj
                    all_forbids |= adj
            else:
                if not has_reserved:
                    color = n_pal
                else:
                    c = (
                        (~used_or_reserved_mask) & (used_or_reserved_mask + 1)
                    ).bit_length() - 1
                    if c < dense_limit:
                        used_or_reserved_mask |= 1 << c
                        color = c
                    else:
                        c = next_high_color
                        if reserved_high is not None:
                            while c in reserved_high:
                                c += 1
                        next_high_color = c + 1
                        color = c
                palette_colors.append(color)
                palette_members.append(bit_i)
                if adj >= bit_i:
                    palette_forbids.append(adj)
                    all_forbids |= adj
                else:
                    palette_forbids.append(0)

            tmp = all_temps[i]
            new_name = tmp_names[color] if color < 512 else f"__tmp{color}"
            if new_name != tmp:
                mapping[tmp] = new_name

        if not mapping:
            return ir, False

        return _rewrite_ir_temps(ir, mapping, label_names), True

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        ir = list(instructions)
        if not ir:
            return ir
        is_unsafe, label_names = _check_safe_layout(ir)
        if is_unsafe:
            return ir
        out, _ = self._optimize_impl(ir, label_names)
        return out


class UnreachableCodeEliminationPass(IROptimizer):
    """Prune unreachable instructions between an unconditional terminator and the next IRLabel.

    In safe-layout IR (no numeric jump targets, no non-protocol ``@counter`` writes),
    any non-label instruction immediately following an unconditional terminator
    (``jump ... always``, ``stop``, ``end``, or ``set @counter ...``) cannot be
    reached by fallthrough or any jump/return edge until the next ``IRLabel``.
    ``IRLabel`` nodes themselves are preserved (they emit zero mlog instructions).
    """

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
        is_unsafe, _ = _check_safe_layout(instructions)
        if is_unsafe:
            return list(instructions)
        result, changed = self._optimize_impl(instructions)
        return result if changed else list(instructions)

    def _optimize_impl(self, instructions: list[IRNode]) -> tuple[list[IRNode], bool]:
        out: list[IRNode] | None = None
        unreachable = False
        for idx, instr in enumerate(instructions):
            if type(instr) is IRLabel:
                unreachable = False
                if out is not None:
                    out.append(instr)
                continue
            if unreachable:
                if out is None:
                    out = instructions[:idx]
                continue
            if out is not None:
                out.append(instr)
            if (
                (type(instr) is IRJump and instr.cond == "always")
                or (type(instr) is IRRaw and instr.opcode in ("stop", "end"))
                or (type(instr) is IRSet and instr.to == "@counter")
            ):
                unreachable = True
        if out is None:
            return instructions, False
        return out, True


class IROptimizerPipeline(IROptimizer):
    """Deterministic IR optimization pipeline.

    Phase 1 (bounded fixed-point):
      1. SelfCopyEliminationPass
      2. SingleUseTempPropagationPass
      3. SelfCopyEliminationPass (skipped when pass 2 made no changes)
      4. JumpThreadingPass
      5. FallthroughJumpEliminationPass
      6. UnreachableCodeEliminationPass
    Phase 2 (post-peephole, single pass):
      7. TempRegisterReusePass
    """

    def __init__(self, passes: list[IROptimizer] | None = None, max_iterations: int = 8):
        self._custom_passes = passes is not None
        self.passes: list[IROptimizer] = (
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
        self.unreachable_pass = UnreachableCodeEliminationPass()
        self.register_reuse_pass = TempRegisterReusePass()
        self.max_iterations = max_iterations

    def optimize(self, instructions: list[IRNode]) -> list[IRNode]:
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
        unreachable = self.unreachable_pass
        assert isinstance(self_copy1, SelfCopyEliminationPass)
        assert isinstance(single_use, SingleUseTempPropagationPass)
        assert isinstance(self_copy2, SelfCopyEliminationPass)
        assert isinstance(jump_thread, JumpThreadingPass)
        assert isinstance(fallthrough, FallthroughJumpEliminationPass)

        need_temp_pass = True
        shared_def_use: _IRDefUseInfo | None = None
        for _ in range(self.max_iterations):
            c2b = False
            if need_temp_pass:
                ir, c1 = self_copy1._optimize_impl(ir, label_names)
                if c1:
                    shared_def_use = None
                ir, c2, du = single_use._optimize_with_def_use(
                    ir, label_names, _include_snapshot=False
                )
                shared_def_use = None if c2 else du
                if c2:
                    ir, c2b = self_copy2._optimize_impl(ir, label_names)
            ir, c3 = jump_thread._optimize_impl(ir)
            ir, c4 = fallthrough._optimize_impl(ir)
            ir, c5 = unreachable._optimize_impl(ir)
            if c3 or c4 or c5:
                shared_def_use = None
            # SingleUseTempPropagationPass already reaches its own fixed point;
            # JumpThreadingPass alone neither creates IRSet nor merges non-empty blocks,
            # so SelfCopy2, FallthroughJumpElimination, or UnreachableCodeElimination
            # can unlock further temp passes.
            if not (c2b or c3 or c4 or c5):
                break
            need_temp_pass = bool(c2b or c4 or c5)

        ir, _ = self.register_reuse_pass._optimize_impl(
            ir, label_names, def_use=shared_def_use, _trusted_def_use=True
        )
        return ir

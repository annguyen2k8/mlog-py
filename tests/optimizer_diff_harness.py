"""Differential execution harness for Milestone R optimizer semantic equivalence.

Compares ``compile_py(source, optimize=False, ...)`` against
``compile_py(source, optimize=True, ...)`` on the real Mindustry v160.7 JVM
oracle by reusing ``ExecutionTraceHarness`` (``TRACE`` mode).

Guarantees:
- Compares stuttering-invariant observable checkpoints (user vars, memory,
  text_buffer, messages, displays, graphics_buffer_size, bound_unit).
- Compares IO transition checkpoints in exact execution order.
- Compares final state and halted flag.
- Only normalizes proven compiler-generated temporaries (``__*`` / ``___*`` /
  ``tmp_val_*`` / ``@*`` as already filtered by ``MindustryHarness`` and
  ``ExecutionTraceHarness``).
- Preserves ordering wherever semantically observable (never sorts checkpoints).
- Produces reproducible mismatch reports containing source, active optimizer
  pass context, emitted MLOGs, and first divergent observable/IO checkpoint.
"""

import dataclasses
from typing import Any, Collection, Dict, List, Optional, Tuple

from mlog import compile_py
from mlog.ir import IRNode
from mlog.optimizer import (
    FallthroughJumpEliminationPass,
    IROptimizerPipeline,
    JumpThreadingPass,
    SelfCopyEliminationPass,
    SingleUseTempPropagationPass,
    TempRegisterReusePass,
    _check_safe_layout,
)
from tests.execution_trace_harness import (
    ExecutionTrace,
    ExecutionTraceHarness,
    ObservableSnapshot,
    TraceComparisonResult,
    TracePoint,
)


@dataclasses.dataclass(frozen=True)
class PassActivation:
    """Record of one optimizer pass execution on a specific IR input."""

    iteration: int
    pass_name: str
    changed: bool
    ir_len_before: int
    ir_len_after: int


@dataclasses.dataclass(frozen=True)
class CheckpointDiff:
    """First divergent checkpoint between unoptimized and optimized traces."""

    kind: str  # "observable" or "io"
    index: int
    base_len: int
    opt_len: int
    base_step: Optional[int]
    opt_step: Optional[int]
    base_state: Optional[Dict[str, Any]]
    opt_state: Optional[Dict[str, Any]]


@dataclasses.dataclass
class OptimizerMismatchReport:
    """Reproducible diagnostic bundle for a detected optimizer divergence."""

    case_name: str
    category: str
    seed: Optional[int]
    source: str
    base_mlog: str
    opt_mlog: str
    pass_context: List[PassActivation]
    layout_unsafe: bool
    first_observable_diff: Optional[CheckpointDiff]
    first_io_diff: Optional[CheckpointDiff]
    mismatch_reasons: List[str]

    def format(self) -> str:
        lines = [
            f"=== OPTIMIZER MISMATCH: {self.case_name} (category={self.category}, seed={self.seed}) ===",
            f"Reasons: {'; '.join(self.mismatch_reasons)}",
            f"Layout unsafe (pipeline bypassed): {self.layout_unsafe}",
        ]
        active = [
            f"iter{p.iteration}:{p.pass_name}({p.ir_len_before}->{p.ir_len_after})"
            for p in self.pass_context
            if p.changed
        ]
        lines.append(f"Active passes: {', '.join(active) if active else 'none'}")
        if self.first_observable_diff is not None:
            d = self.first_observable_diff
            lines.append(
                f"First observable diff at cp[{d.index}] "
                f"(base_len={d.base_len}, opt_len={d.opt_len}, "
                f"base_step={d.base_step}, opt_step={d.opt_step}):"
            )
            lines.append(f"  BASE: {d.base_state}")
            lines.append(f"  OPT : {d.opt_state}")
        if self.first_io_diff is not None:
            d = self.first_io_diff
            lines.append(
                f"First IO diff at io[{d.index}] "
                f"(base_len={d.base_len}, opt_len={d.opt_len}, "
                f"base_step={d.base_step}, opt_step={d.opt_step}):"
            )
            lines.append(f"  BASE: {d.base_state}")
            lines.append(f"  OPT : {d.opt_state}")
        lines.append("--- SOURCE ---")
        lines.append(self.source.rstrip())
        lines.append("--- BASE MLOG (optimize=False) ---")
        lines.append(self.base_mlog.rstrip())
        lines.append("--- OPT MLOG (optimize=True) ---")
        lines.append(self.opt_mlog.rstrip())
        return "\n".join(lines)


@dataclasses.dataclass
class OptimizerDiffResult:
    """Outcome of one differential execution between optimize=False and optimize=True."""

    case_name: str
    category: str
    seed: Optional[int]
    comparison: TraceComparisonResult
    pass_context: List[PassActivation]
    layout_unsafe: bool
    base_mlog: str
    opt_mlog: str
    base_lines: int
    opt_lines: int
    report: Optional[OptimizerMismatchReport]

    @property
    def is_equivalent(self) -> bool:
        return self.report is None


def trace_optimizer_passes(
    ir_in: List[IRNode], *, max_iterations: int = 8
) -> Tuple[List[PassActivation], bool]:
    """Replay IROptimizerPipeline pass-by-pass to record which passes mutated IR."""
    ir = list(ir_in)
    if not ir:
        return [], False
    is_unsafe, label_names = _check_safe_layout(ir)
    if is_unsafe:
        return [], True

    self_copy1 = SelfCopyEliminationPass()
    single_use = SingleUseTempPropagationPass()
    self_copy2 = SelfCopyEliminationPass()
    jump_thread = JumpThreadingPass()
    fallthrough = FallthroughJumpEliminationPass()
    reg_reuse = TempRegisterReusePass()

    log: List[PassActivation] = []
    need_temp_pass = True
    for it in range(max_iterations):
        c2b = False
        if need_temp_pass:
            n0 = len(ir)
            ir, c1 = self_copy1._optimize_impl(ir, label_names)
            log.append(PassActivation(it, "SelfCopyElimination1", c1, n0, len(ir)))
            n1 = len(ir)
            ir, c2 = single_use._optimize_impl(ir, label_names)
            log.append(PassActivation(it, "SingleUseTempPropagation", c2, n1, len(ir)))
            if c2:
                n2 = len(ir)
                ir, c2b = self_copy2._optimize_impl(ir, label_names)
                log.append(PassActivation(it, "SelfCopyElimination2", c2b, n2, len(ir)))
        n3 = len(ir)
        ir, c3 = jump_thread._optimize_impl(ir)
        log.append(PassActivation(it, "JumpThreading", c3, n3, len(ir)))
        n4 = len(ir)
        ir, c4 = fallthrough._optimize_impl(ir)
        log.append(PassActivation(it, "FallthroughJumpElimination", c4, n4, len(ir)))
        if not (c2b or c3 or c4):
            break
        need_temp_pass = bool(c2b or c4)

    n5 = len(ir)
    ir, c5 = reg_reuse._optimize_impl(ir, label_names)
    log.append(PassActivation(0, "TempRegisterReuse", c5, n5, len(ir)))
    return log, False


def _snapshot_to_obs_dict(snap: ObservableSnapshot) -> Dict[str, Any]:
    return {
        "vars": dict(snap.vars),
        "memory": {m: dict(slots) for m, slots in snap.memory},
        "text_buffer": snap.text_buffer,
        "messages": dict(snap.messages),
        "displays": {d: dict(vals) for d, vals in snap.displays},
        "graphics_buffer_size": snap.graphics_buffer_size,
        "bound_unit": snap.bound_unit,
    }


def _snapshot_to_io_dict(snap: ObservableSnapshot) -> Dict[str, Any]:
    return {
        "memory": {m: dict(slots) for m, slots in snap.memory},
        "text_buffer": snap.text_buffer,
        "messages": dict(snap.messages),
        "displays": {d: dict(vals) for d, vals in snap.displays},
        "graphics_buffer_size": snap.graphics_buffer_size,
        "bound_unit": snap.bound_unit,
    }


def _find_first_checkpoint_diff(
    kind: str,
    base_cps: List[TracePoint],
    opt_cps: List[TracePoint],
) -> Optional[CheckpointDiff]:
    limit = max(len(base_cps), len(opt_cps))
    for i in range(limit):
        b_pt = base_cps[i] if i < len(base_cps) else None
        o_pt = opt_cps[i] if i < len(opt_cps) else None
        if kind == "observable":
            b_sig = b_pt.snapshot.state_signature() if b_pt is not None else None
            o_sig = o_pt.snapshot.state_signature() if o_pt is not None else None
            fmt = _snapshot_to_obs_dict
        else:
            b_sig = b_pt.snapshot.io_signature() if b_pt is not None else None
            o_sig = o_pt.snapshot.io_signature() if o_pt is not None else None
            fmt = _snapshot_to_io_dict
        if b_sig != o_sig:
            return CheckpointDiff(
                kind=kind,
                index=i,
                base_len=len(base_cps),
                opt_len=len(opt_cps),
                base_step=b_pt.step if b_pt is not None else None,
                opt_step=o_pt.step if o_pt is not None else None,
                base_state=fmt(b_pt.snapshot) if b_pt is not None else None,
                opt_state=fmt(o_pt.snapshot) if o_pt is not None else None,
            )
    return None


class OptimizerDiffHarness:
    """Differential JVM harness comparing optimize=False vs optimize=True."""

    def __init__(self, *, ignored_vars: Collection[str] = ()):
        self.trace_harness = ExecutionTraceHarness(ignored_vars=ignored_vars)

    def compare_source(
        self,
        source: str,
        *,
        case_name: str = "<case>",
        category: str = "general",
        seed: Optional[int] = None,
        filename: str = "<stdin>",
        allow_functions: bool = True,
        fold_constants: bool = True,
        validate: bool = True,
        max_steps: int = 500,
        sample_steps: bool = True,
        max_trace_steps: int = 500,
        check_observable_checkpoints: bool = True,
        check_io_checkpoints: bool = True,
        check_idempotence: bool = True,
        world_processor: bool = False,
    ) -> OptimizerDiffResult:
        res_base = compile_py(
            source,
            filename=filename,
            optimize=False,
            validate=validate,
            allow_functions=allow_functions,
            fold_constants=fold_constants,
        )
        res_opt = compile_py(
            source,
            filename=filename,
            optimize=True,
            validate=validate,
            allow_functions=allow_functions,
            fold_constants=fold_constants,
        )

        pass_context, layout_unsafe = trace_optimizer_passes(res_base.ir)
        run_base_mlog = ("#processor: world\n" + res_base.mlog) if world_processor else res_base.mlog
        run_opt_mlog = ("#processor: world\n" + res_opt.mlog) if world_processor else res_opt.mlog
        comparison = self.trace_harness.compare_programs(
            run_base_mlog,
            run_opt_mlog,
            max_steps=max_steps,
            sample_steps=sample_steps,
            max_trace_steps=max_trace_steps,
            check_observable_checkpoints=check_observable_checkpoints,
            check_io_checkpoints=check_io_checkpoints,
            py_source=source,
        )

        reasons = list(comparison.mismatch_reasons)
        if check_idempotence:
            ir_twice = IROptimizerPipeline().optimize(res_opt.ir)
            if ir_twice != res_opt.ir:
                reasons.append("Optimizer pipeline is not idempotent: optimize(optimize(ir)) != optimize(ir)")

        first_obs_diff: Optional[CheckpointDiff] = None
        first_io_diff: Optional[CheckpointDiff] = None
        if reasons:
            if sample_steps and check_observable_checkpoints and not comparison.equivalent_observable_checkpoints:
                first_obs_diff = _find_first_checkpoint_diff(
                    "observable",
                    comparison.orig_trace.observable_checkpoints(),
                    comparison.rt_trace.observable_checkpoints(),
                )
            if sample_steps and check_io_checkpoints and not comparison.equivalent_io_checkpoints:
                first_io_diff = _find_first_checkpoint_diff(
                    "io",
                    comparison.orig_trace.io_checkpoints(),
                    comparison.rt_trace.io_checkpoints(),
                )

        report: Optional[OptimizerMismatchReport] = None
        if reasons:
            report = OptimizerMismatchReport(
                case_name=case_name,
                category=category,
                seed=seed,
                source=source,
                base_mlog=res_base.mlog,
                opt_mlog=res_opt.mlog,
                pass_context=pass_context,
                layout_unsafe=layout_unsafe,
                first_observable_diff=first_obs_diff,
                first_io_diff=first_io_diff,
                mismatch_reasons=reasons,
            )

        return OptimizerDiffResult(
            case_name=case_name,
            category=category,
            seed=seed,
            comparison=comparison,
            pass_context=pass_context,
            layout_unsafe=layout_unsafe,
            base_mlog=res_base.mlog,
            opt_mlog=res_opt.mlog,
            base_lines=len(res_base.mlog.strip().splitlines()) if res_base.mlog.strip() else 0,
            opt_lines=len(res_opt.mlog.strip().splitlines()) if res_opt.mlog.strip() else 0,
            report=report,
        )

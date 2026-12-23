"""Reusable execution trace differential harness for Milestone N.

Compares original MLOG against decompiled -> recompiled MLOG on the real
Mindustry v160.7 JVM engine (``LExecutor`` via ``MindustryHarness``) across:
- Final variables and memory slots
- Intermediate observable state at equivalent execution checkpoints
- Instruction execution step counts and scheduler ticks (measured, not
  naively assumed equal across structural loop rotations)
- Halted state and termination behavior
- Text buffer, flushed messages, displays, graphics buffer, and bound unit

What constitutes an equivalent checkpoint:
1. **Stuttering-invariant observable state checkpoints** (``observable_checkpoints``):
   Each step ``k`` in ``1..N`` produces a snapshot of comparable user variables
   (excluding ``__*``, ``___*``, ``tmp_val_*``, and ``@*``), memory slots,
   ``text_buffer``, ``messages``, ``displays``, ``graphics_buffer_size``, and
   ``bound_unit``. Consecutive identical snapshots (from ``jump``, ``noop``, or
   compiler-temporary evaluation) are collapsed. Two structurally different
   programs (e.g., unrotated vs. rotated post-test ``while`` loops) have
   identical observable checkpoint sequences when they perform the same sequence
   of user-visible state transitions in the same order.
2. **I/O & memory checkpoints** (``io_checkpoints``):
   Subsequence of steps where ``(memory, text_buffer, messages, displays,
   graphics_buffer_size, bound_unit)`` changes. Remains invariant even when
   dead/aliased temporaries or expression scheduling differ.

Limitations:
- Step-prefix tracing calls ``run_with_mindustry(..., max_steps=k)`` per
  sampled step (~40 ms/call via the persistent JVM daemon), so full per-step
  tracing is bounded by ``max_trace_steps``; larger runs support ``step_stride``
  or final-state verification.
- ``MindustryHarness`` hides ``@*`` registers from ``VAR:`` output, so raw PC
  values per step are not directly observable without modifying the Java harness.
- Raw instruction step counts and tick counts legitimately differ when
  unrotated ``while`` loops recompile into Mindustry's canonical guarded
  post-test form (Milestone E/P8).
"""

import ast
import dataclasses
import re
from typing import Any, Collection, Dict, List, Optional, Sequence, Tuple

from mlog import compile_py, decompile
from mlog.mindustry_validator import (
    RunResult,
    run_with_mindustry,
    trace_with_mindustry,
)


_RUN_OK_RE = re.compile(r"^RUN_OK:(\d+)$")


def extract_comparable_vars(
    run: RunResult,
    *,
    ignored_vars: Collection[str] = (),
) -> Dict[str, Any]:
    """Filter RunResult.vars down to user-observable variables."""
    ignored = set(ignored_vars)
    return {
        k: v
        for k, v in sorted(run.vars.items())
        if not k.startswith("__")
        and not k.startswith("___")
        and not k.startswith("tmp_val_")
        and not k.startswith("@")
        and k not in ignored
    }


def parse_step_count(run: RunResult) -> int:
    """Extract executed instruction count from RunResult.message ('RUN_OK:<N>')."""
    m = _RUN_OK_RE.match(run.message.strip())
    return int(m.group(1)) if m else 0


@dataclasses.dataclass(frozen=True)
class ObservableSnapshot:
    """User-observable machine state at a given execution step."""

    vars: Tuple[Tuple[str, Any], ...]
    memory: Tuple[Tuple[str, Tuple[Tuple[int, Any], ...]], ...]
    text_buffer: str
    messages: Tuple[Tuple[str, str], ...]
    displays: Tuple[Tuple[str, Tuple[Tuple[str, int], ...]], ...]
    graphics_buffer_size: int
    bound_unit: Optional[str]
    halted: Optional[bool]

    @classmethod
    def from_run_result(
        cls,
        run: RunResult,
        *,
        ignored_vars: Collection[str] = (),
    ) -> "ObservableSnapshot":
        comp_vars = tuple(sorted(extract_comparable_vars(run, ignored_vars=ignored_vars).items()))
        mem_tuple = tuple(
            (mname, tuple(sorted(slots.items())))
            for mname, slots in sorted(run.memory.items())
        )
        msg_tuple = tuple(sorted(run.messages.items()))
        disp_tuple = tuple(
            (dname, tuple(sorted(dvals.items())))
            for dname, dvals in sorted(run.displays.items())
        )
        return cls(
            vars=comp_vars,
            memory=mem_tuple,
            text_buffer=run.text_buffer,
            messages=msg_tuple,
            displays=disp_tuple,
            graphics_buffer_size=run.graphics_buffer_size,
            bound_unit=run.bound_unit,
            halted=run.halted,
        )

    def state_signature(self) -> tuple:
        """Observable state signature excluding halted flag (for intermediate steps)."""
        return (
            self.vars,
            self.memory,
            self.text_buffer,
            self.messages,
            self.displays,
            self.graphics_buffer_size,
            self.bound_unit,
        )

    def io_signature(self) -> tuple:
        """External I/O and memory state signature excluding local scalar variables."""
        return (
            self.memory,
            self.text_buffer,
            self.messages,
            self.displays,
            self.graphics_buffer_size,
            self.bound_unit,
        )


@dataclasses.dataclass(frozen=True)
class TracePoint:
    """Single sampled execution point."""

    step: int
    ticks: int
    ipt: int
    snapshot: ObservableSnapshot
    pc: Optional[int] = None


@dataclasses.dataclass
class ExecutionTrace:
    """Captured JVM execution trace for one MLOG program."""

    mlog: str
    points: List[TracePoint]
    final_result: RunResult
    final_snapshot: ObservableSnapshot
    total_steps: int
    total_ticks: int
    halted: bool
    timed_out_budget: bool
    pc_steps: List[Tuple[int, int, int, int]] = dataclasses.field(default_factory=list)

    def observable_checkpoints(self) -> List[TracePoint]:
        """Return stuttering-reduced trace points where observable state changed."""
        checkpoints: List[TracePoint] = []
        last_sig: Optional[tuple] = None
        for pt in self.points:
            sig = pt.snapshot.state_signature()
            if sig != last_sig:
                checkpoints.append(pt)
                last_sig = sig
        return checkpoints

    def io_checkpoints(self) -> List[TracePoint]:
        """Return trace points where memory, text buffer, messages, displays, or unit changed."""
        checkpoints: List[TracePoint] = []
        last_sig: Optional[tuple] = None
        for pt in self.points:
            sig = pt.snapshot.io_signature()
            if sig != last_sig:
                checkpoints.append(pt)
                last_sig = sig
        return checkpoints

    def variable_checkpoints(self, var_name: str) -> List[Tuple[int, Any]]:
        """Return (step, value) sequence whenever ``var_name`` changes."""
        history: List[Tuple[int, Any]] = []
        sentinel = object()
        last_val: Any = sentinel
        for pt in self.points:
            val_map = dict(pt.snapshot.vars)
            cur_val = val_map.get(var_name, None)
            if cur_val != last_val:
                history.append((pt.step, cur_val))
                last_val = cur_val
        return history


@dataclasses.dataclass
class TraceComparisonResult:
    """Differential comparison outcome between original and recompiled MLOG."""

    equivalent_final_state: bool
    equivalent_halted: bool
    equivalent_observable_checkpoints: bool
    equivalent_io_checkpoints: bool
    orig_trace: ExecutionTrace
    rt_trace: ExecutionTrace
    py_source: str
    recompiled_mlog: str
    mismatch_reasons: List[str]

    @property
    def is_equivalent(self) -> bool:
        return not self.mismatch_reasons


class ExecutionTraceHarness:
    """Reusable differential execution trace harness backed by MindustryHarness."""

    def __init__(self, *, ignored_vars: Collection[str] = ()):
        self.ignored_vars = set(ignored_vars)

    def capture_trace(
        self,
        mlog_text: str,
        *,
        max_steps: int = 200,
        sample_steps: bool = True,
        step_stride: int = 1,
        max_trace_steps: int = 160,
    ) -> ExecutionTrace:
        """Execute ``mlog_text`` on Mindustry JVM and collect intermediate checkpoints.

        Prefers the single-shot ``TRACE`` command on ``MindustryHarness`` (fast O(1)
        JVM round-trip for up to ``max_steps`` instructions) and falls back to
        step-prefix ``RUN`` queries if an older harness build lacks ``TRACE``.
        """
        pc_steps: List[Tuple[int, int, int, int]] = []
        if sample_steps:
            final_run, pc_steps, snapshots = trace_with_mindustry(
                mlog_text, max_steps=max_steps
            )
            if final_run.success:
                total_steps = parse_step_count(final_run)
                final_snap = ObservableSnapshot.from_run_result(
                    final_run, ignored_vars=self.ignored_vars
                )
                halted = bool(final_run.halted)
                timed_out_budget = (not halted) and (
                    total_steps >= max_steps or final_run.ticks >= max_steps
                )
                points = [
                    TracePoint(
                        step=step_no,
                        ticks=tick_no,
                        ipt=final_run.ipt,
                        pc=pc_before,
                        snapshot=ObservableSnapshot.from_run_result(
                            snap_res, ignored_vars=self.ignored_vars
                        ),
                    )
                    for step_no, tick_no, pc_before, snap_res in snapshots
                ]
                if not points or points[-1].snapshot.state_signature() != final_snap.state_signature():
                    points.append(
                        TracePoint(
                            step=total_steps,
                            ticks=final_run.ticks,
                            ipt=final_run.ipt,
                            snapshot=final_snap,
                        )
                    )
                return ExecutionTrace(
                    mlog=mlog_text,
                    points=points,
                    final_result=final_run,
                    final_snapshot=final_snap,
                    total_steps=total_steps,
                    total_ticks=final_run.ticks,
                    halted=halted,
                    timed_out_budget=timed_out_budget,
                    pc_steps=pc_steps,
                )
            if "Unknown command: TRACE" not in final_run.message:
                raise AssertionError(
                    f"Mindustry trace execution failed: {final_run.message}\n{mlog_text}"
                )

        final_run = run_with_mindustry(mlog_text, max_steps=max_steps)
        if not final_run.success:
            raise AssertionError(f"Mindustry execution failed: {final_run.message}\n{mlog_text}")

        total_steps = parse_step_count(final_run)
        final_snap = ObservableSnapshot.from_run_result(
            final_run, ignored_vars=self.ignored_vars
        )
        halted = bool(final_run.halted)
        timed_out_budget = (not halted) and (total_steps >= max_steps or final_run.ticks >= max_steps)

        points: List[TracePoint] = []
        if sample_steps and total_steps > 0 and total_steps <= max_trace_steps:
            stride = max(1, int(step_stride))
            sampled_steps: List[int] = list(range(1, total_steps + 1, stride))
            if sampled_steps[-1] != total_steps:
                sampled_steps.append(total_steps)
            for k in sampled_steps:
                step_run = final_run if k == total_steps else run_with_mindustry(mlog_text, max_steps=k)
                if not step_run.success:
                    raise AssertionError(
                        f"Mindustry step execution failed at step {k}: {step_run.message}"
                    )
                points.append(
                    TracePoint(
                        step=parse_step_count(step_run),
                        ticks=step_run.ticks,
                        ipt=step_run.ipt,
                        snapshot=ObservableSnapshot.from_run_result(
                            step_run, ignored_vars=self.ignored_vars
                        ),
                    )
                )
        else:
            points.append(
                TracePoint(
                    step=total_steps,
                    ticks=final_run.ticks,
                    ipt=final_run.ipt,
                    snapshot=final_snap,
                )
            )

        return ExecutionTrace(
            mlog=mlog_text,
            points=points,
            final_result=final_run,
            final_snapshot=final_snap,
            total_steps=total_steps,
            total_ticks=final_run.ticks,
            halted=halted,
            timed_out_budget=timed_out_budget,
        )

    def compare_programs(
        self,
        orig_mlog: str,
        other_mlog: str,
        *,
        max_steps: int = 200,
        sample_steps: bool = True,
        step_stride: int = 1,
        max_trace_steps: int = 160,
        check_observable_checkpoints: bool = True,
        check_io_checkpoints: bool = True,
        py_source: str = "",
    ) -> TraceComparisonResult:
        """Compare two MLOG programs across final state, halting, and checkpoints."""
        orig_trace = self.capture_trace(
            orig_mlog,
            max_steps=max_steps,
            sample_steps=sample_steps,
            step_stride=step_stride,
            max_trace_steps=max_trace_steps,
        )
        rt_trace = self.capture_trace(
            other_mlog,
            max_steps=max_steps,
            sample_steps=sample_steps,
            step_stride=step_stride,
            max_trace_steps=max_trace_steps,
        )

        reasons: List[str] = []
        eq_final = (
            orig_trace.final_snapshot.state_signature()
            == rt_trace.final_snapshot.state_signature()
        )
        if not eq_final:
            reasons.append(
                f"Final observable state mismatch: "
                f"orig={dict(orig_trace.final_snapshot.vars)} vs "
                f"rt={dict(rt_trace.final_snapshot.vars)}; "
                f"mem orig={orig_trace.final_snapshot.memory} vs rt={rt_trace.final_snapshot.memory}; "
                f"msgs orig={orig_trace.final_snapshot.messages} vs rt={rt_trace.final_snapshot.messages}"
            )

        eq_halted = orig_trace.halted == rt_trace.halted
        if not eq_halted:
            reasons.append(
                f"Halted state mismatch: orig halted={orig_trace.halted} "
                f"(steps={orig_trace.total_steps}) vs rt halted={rt_trace.halted} "
                f"(steps={rt_trace.total_steps})"
            )

        eq_obs_cp = True
        if check_observable_checkpoints and sample_steps:
            orig_cps = [pt.snapshot.state_signature() for pt in orig_trace.observable_checkpoints()]
            rt_cps = [pt.snapshot.state_signature() for pt in rt_trace.observable_checkpoints()]
            if orig_cps != rt_cps:
                eq_obs_cp = False
                reasons.append(
                    f"Observable checkpoint sequence mismatch: "
                    f"orig len={len(orig_cps)} vs rt len={len(rt_cps)}"
                )

        eq_io_cp = True
        if check_io_checkpoints and sample_steps:
            orig_io = [pt.snapshot.io_signature() for pt in orig_trace.io_checkpoints()]
            rt_io = [pt.snapshot.io_signature() for pt in rt_trace.io_checkpoints()]
            if orig_io != rt_io:
                eq_io_cp = False
                reasons.append(
                    f"I/O checkpoint sequence mismatch: "
                    f"orig len={len(orig_io)} vs rt len={len(rt_io)}"
                )

        return TraceComparisonResult(
            equivalent_final_state=eq_final,
            equivalent_halted=eq_halted,
            equivalent_observable_checkpoints=eq_obs_cp,
            equivalent_io_checkpoints=eq_io_cp,
            orig_trace=orig_trace,
            rt_trace=rt_trace,
            py_source=py_source,
            recompiled_mlog=other_mlog,
            mismatch_reasons=reasons,
        )

    def compare_roundtrip(
        self,
        orig_mlog: str,
        *,
        max_steps: int = 200,
        content_aware: bool = False,
        debug: bool = False,
        allow_functions: bool = True,
        optimize: bool = False,
        validate: bool = True,
        sample_steps: bool = True,
        step_stride: int = 1,
        max_trace_steps: int = 160,
        check_observable_checkpoints: bool = True,
        check_io_checkpoints: bool = True,
    ) -> TraceComparisonResult:
        """Decompile -> ast.parse -> compile_py -> compare_programs."""
        py_src = decompile(orig_mlog, content_aware=content_aware, debug=debug)
        ast.parse(py_src)
        rt_mlog = compile_py(
            py_src,
            allow_functions=allow_functions,
            optimize=optimize,
            validate=validate,
        ).mlog
        return self.compare_programs(
            orig_mlog,
            rt_mlog,
            max_steps=max_steps,
            sample_steps=sample_steps,
            step_stride=step_stride,
            max_trace_steps=max_trace_steps,
            check_observable_checkpoints=check_observable_checkpoints,
            check_io_checkpoints=check_io_checkpoints,
            py_source=py_src,
        )

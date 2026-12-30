"""Real Mindustry JVM execution and debugging engine for ``mlog run``.

Executes Python DSL (`.py`) or vanilla Mindustry Logic (`.mlog`) programs on
the real Mindustry JVM engine via ``tools/harness/MindustryHarness.java`` and
``mindustry_discovery.py``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .comments import transform_comments_to_print
from .compiler import Compiler
from .constants import DefineValue
from .content import MINDUSTRY_VERSION
from .content_analyzer import _detect_source_kind
from .emitter import Emitter
from .errors import CompileError
from .mindustry_validator import (
    RunResult,
    get_mindustry_unavailable_reason,
    run_with_mindustry_ex,
)
from .optimizer import IROptimizerPipeline, PassThroughOptimizer
from .parser import parse_and_validate
from .validator import MlogValidator, ValidationError

VALID_PROCESSORS: tuple[str, ...] = ("micro", "logic", "hyper", "world")
DEFAULT_PROCESSOR_IPT: dict[str, int] = {
    "micro": 2,
    "logic": 8,
    "hyper": 25,
    "world": 8,
}


def format_jvm_setup_instructions(reason: str) -> str:
    """Return actionable setup instructions when Java or Mindustry artifacts are missing."""
    lines = [
        f"Mindustry JVM execution is unavailable: {reason}",
        "",
        "To enable `mlog run` (real Mindustry v8 JVM execution):",
        "  1. Ensure Java (JDK 17+ with `java` and `javac`) is installed and on PATH.",
        "  2. Point mlog-py to compiled Mindustry + Arc artifacts via environment variables",
        "     or a `.mindustry.json` / `~/.config/mlog-py/mindustry.json` config file:",
        "       export MINDUSTRY_CORE_PATH=/path/to/Mindustry/core/build/classes/java/main",
        "       export ARC_JARS_PATH=/path/to/Arc",
        "       export MINDUSTRY_ASSETS_PATH=/path/to/Mindustry/core/assets",
        "  3. Build the Mindustry JVM harness:",
        "       python tools/build_harness.py --test",
    ]
    return "\n".join(lines)


@dataclass(frozen=True)
class RunOptions:
    """Configuration options for :func:`run_source` and :func:`run_file`."""

    ticks: int = 10
    max_steps: int | None = None
    ipt: int | None = None
    processor: str = "logic"
    watch_vars: tuple[str, ...] = ()
    dump_vars: bool = False
    include_internal_vars: bool = False
    optimize: bool = False
    allow_functions: bool = True
    fold_constants: bool = True
    comments_to_print: bool = False
    defines: dict[str, DefineValue] | None = None
    timeout_sec: float = 30.0

    def __post_init__(self) -> None:
        if self.ticks < 1:
            raise ValueError(f"ticks must be >= 1, got {self.ticks}")
        if self.max_steps is not None and self.max_steps < 1:
            raise ValueError(f"max_steps must be >= 1, got {self.max_steps}")
        if self.ipt is not None and self.ipt < 1:
            raise ValueError(f"ipt must be >= 1, got {self.ipt}")
        if self.processor not in VALID_PROCESSORS:
            raise ValueError(
                f"processor must be one of {VALID_PROCESSORS}, got {self.processor!r}"
            )
        if self.timeout_sec <= 0:
            raise ValueError(f"timeout_sec must be > 0, got {self.timeout_sec}")

    @property
    def effective_ipt(self) -> int:
        return self.ipt if self.ipt is not None else DEFAULT_PROCESSOR_IPT[self.processor]

    @property
    def effective_max_steps(self) -> int:
        if self.max_steps is not None:
            return self.max_steps
        return max(1000, self.ticks * self.effective_ipt * 2)


@dataclass(frozen=True)
class WatchEvent:
    """Observed value change for a watched variable during JVM execution."""

    step: int
    tick: int
    pc: int
    var: str
    value: float | str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "tick": self.tick,
            "pc": self.pc,
            "var": self.var,
            "value": self.value,
        }


def _is_internal_var(name: str) -> bool:
    return name.startswith(("__", "tmp_val_"))


def _parse_steps_from_message(msg: str) -> int:
    if msg.startswith("RUN_OK:"):
        try:
            return int(msg.split(":", 1)[1].strip())
        except ValueError:
            return 0
    return 0


def _format_var_value(val: float | str) -> str:
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val)


@dataclass(frozen=True)
class ExecutionReport:
    """Structured execution report returned by :func:`run_source` / :func:`run_file`."""

    file: str
    source_kind: str
    processor: str
    mindustry_version: str
    success: bool
    halted: bool
    steps: int
    ticks: int
    ipt: int
    message: str
    setup_instructions: str | None = None
    text_buffer: str = ""
    messages: dict[str, str] | None = None
    displays: dict[str, dict[str, Any]] | None = None
    draw_buffer_commands: tuple[str, ...] = ()
    display_draw_commands: dict[str, tuple[str, ...]] | None = None
    memory: dict[str, dict[int, Any]] | None = None
    vars: dict[str, float | str] | None = None
    watched_final_vars: dict[str, float | str | None] | None = None
    watch_events: tuple[WatchEvent, ...] = ()
    trace_steps: tuple[tuple[int, int, int, int], ...] = ()
    mlog: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "file": self.file,
            "source_kind": self.source_kind,
            "processor": self.processor,
            "mindustry_version": self.mindustry_version,
            "success": self.success,
            "halted": self.halted,
            "steps": self.steps,
            "ticks": self.ticks,
            "ipt": self.ipt,
            "message": self.message,
            "text_buffer": self.text_buffer,
            "messages": dict(self.messages or {}),
            "displays": dict(self.displays or {}),
            "draw_buffer_commands": list(self.draw_buffer_commands),
            "display_draw_commands": {
                k: list(v) for k, v in (self.display_draw_commands or {}).items()
            },
            "memory": {
                blk: {str(idx): val for idx, val in sorted(slots.items())}
                for blk, slots in (self.memory or {}).items()
            },
            "vars": dict(self.vars or {}),
        }
        if self.watched_final_vars is not None:
            payload["watched_vars"] = dict(self.watched_final_vars)
        if self.watch_events:
            payload["watch_events"] = [ev.to_dict() for ev in self.watch_events]
        if self.trace_steps:
            payload["trace"] = [
                {"step": s, "tick": t, "pc_before": pb, "pc_after": pa}
                for s, t, pb, pa in self.trace_steps
            ]
        if self.setup_instructions is not None:
            payload["setup_instructions"] = self.setup_instructions
        return payload

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_text(self, *, dump_vars: bool = False) -> str:
        if not self.success:
            if self.setup_instructions:
                return self.setup_instructions
            return f"Run error ({self.file}): {self.message}"

        status = "halted" if self.halted else "tick-limit"
        lines: list[str] = [
            (
                f"[mlog run] {self.file} ({self.processor}, {self.mindustry_version}): "
                f"{status} | steps={self.steps} | ticks={self.ticks} | ipt={self.ipt}"
            )
        ]

        if self.text_buffer:
            lines.append("")
            lines.append("textBuffer:")
            lines.append(self.text_buffer)

        if self.messages:
            lines.append("")
            lines.append("Messages:")
            for name, text in sorted(self.messages.items()):
                lines.append(f"  {name}: {text!r}")

        if self.draw_buffer_commands or self.display_draw_commands:
            lines.append("")
            lines.append("Draw commands:")
            if self.draw_buffer_commands:
                lines.append(f"  graphicsBuffer ({len(self.draw_buffer_commands)} pending):")
                for cmd in self.draw_buffer_commands:
                    lines.append(f"    {cmd}")
            for dname, cmds in sorted((self.display_draw_commands or {}).items()):
                ops = (self.displays or {}).get(dname, {}).get("operations", 0)
                lines.append(f"  {dname} ({len(cmds)} cmds, {ops} flush ops):")
                for cmd in cmds:
                    lines.append(f"    {cmd}")

        if self.watch_events:
            lines.append("")
            lines.append("Watch trace:")
            for ev in self.watch_events:
                lines.append(
                    f"  [tick {ev.tick} step {ev.step} pc {ev.pc}] {ev.var} = {_format_var_value(ev.value)}"
                )

        if self.watched_final_vars is not None:
            lines.append("")
            lines.append("Watched variables (final):")
            for name, val in self.watched_final_vars.items():
                rendered = "<unset>" if val is None else _format_var_value(val)
                lines.append(f"  {name} = {rendered}")

        if dump_vars and self.vars is not None:
            lines.append("")
            lines.append("Variables:")
            if not self.vars:
                lines.append("  (none)")
            else:
                for name, val in sorted(self.vars.items()):
                    lines.append(f"  {name} = {_format_var_value(val)}")

        if self.memory:
            lines.append("")
            lines.append("Memory (non-zero slots):")
            for blk, slots in sorted(self.memory.items()):
                formatted = ", ".join(
                    f"[{idx}]={_format_var_value(val) if isinstance(val, (float, str)) else val}"
                    for idx, val in sorted(slots.items())
                )
                lines.append(f"  {blk}: {formatted}")

        return "\n".join(lines)


def _extract_watch_events(
    watch_vars: tuple[str, ...],
    snapshots: list[tuple[int, int, int, RunResult]],
) -> tuple[WatchEvent, ...]:
    if not watch_vars or not snapshots:
        return ()
    events: list[WatchEvent] = []
    last_seen: dict[str, float | str] = {}
    for step_no, tick_no, pc_before, snap_res in snapshots:
        for var in watch_vars:
            if var not in snap_res.vars:
                continue
            val = snap_res.vars[var]
            if var not in last_seen or last_seen[var] != val:
                last_seen[var] = val
                events.append(
                    WatchEvent(
                        step=step_no,
                        tick=tick_no,
                        pc=pc_before,
                        var=var,
                        value=val,
                    )
                )
    return tuple(events)


def run_source(
    source: str,
    *,
    mode: str = "auto",
    filename: str = "<stdin>",
    options: RunOptions | None = None,
    include_trace: bool = False,
) -> ExecutionReport:
    """Compile (if Python) and execute source code on the real Mindustry JVM engine."""
    opts = options or RunOptions()
    if mode not in ("auto", "python", "mlog"):
        raise ValueError(f"Unsupported run mode {mode!r}; expected 'auto', 'python', or 'mlog'.")

    resolved_mode = _detect_source_kind(source, filename) if mode == "auto" else mode

    # 1. Compile Python DSL if needed
    if resolved_mode == "python":
        try:
            processed_source, is_comments_to_print = transform_comments_to_print(
                source, comments_to_print=opts.comments_to_print
            )
            tree = parse_and_validate(
                processed_source, filename, allow_functions=opts.allow_functions
            )
            compiler = Compiler(
                filename,
                allow_functions=opts.allow_functions,
                fold_constants=opts.fold_constants,
                comments_to_print=is_comments_to_print,
                defines=opts.defines,
            )
            ir = compiler.compile(tree)
            optimizer = IROptimizerPipeline() if opts.optimize else PassThroughOptimizer()
            ir = optimizer.optimize(ir)
            emitter = Emitter(ir)
            mlog_text, label_table = emitter.emit()
            if mlog_text.strip():
                MlogValidator.validate_ir(ir, label_table)
        except (CompileError, ValidationError) as exc:
            return ExecutionReport(
                file=filename,
                source_kind=resolved_mode,
                processor=opts.processor,
                mindustry_version=MINDUSTRY_VERSION,
                success=False,
                halted=False,
                steps=0,
                ticks=0,
                ipt=opts.effective_ipt,
                message=f"Compilation error: {exc}",
            )
    else:
        mlog_text = source

    # 2. Check JVM availability with actionable instructions
    unavailable = get_mindustry_unavailable_reason()
    if unavailable:
        return ExecutionReport(
            file=filename,
            source_kind=resolved_mode,
            processor=opts.processor,
            mindustry_version=MINDUSTRY_VERSION,
            success=False,
            halted=False,
            steps=0,
            ticks=0,
            ipt=opts.effective_ipt,
            message=unavailable,
            setup_instructions=format_jvm_setup_instructions(unavailable),
            mlog=mlog_text,
        )

    # 3. Execute on real Mindustry JVM harness
    need_trace = bool(opts.watch_vars) or include_trace
    res, pc_steps, snapshots = run_with_mindustry_ex(
        mlog_text,
        max_ticks=opts.ticks,
        max_steps=opts.effective_max_steps,
        ipt=opts.ipt,
        processor=opts.processor,
        trace=need_trace,
        timeout_sec=opts.timeout_sec,
    )

    if not res.success:
        return ExecutionReport(
            file=filename,
            source_kind=resolved_mode,
            processor=opts.processor,
            mindustry_version=MINDUSTRY_VERSION,
            success=False,
            halted=False,
            steps=0,
            ticks=0,
            ipt=opts.effective_ipt,
            message=res.message,
            mlog=mlog_text,
        )

    filtered_vars: dict[str, float | str] = {
        k: v
        for k, v in sorted(res.vars.items())
        if opts.include_internal_vars or not _is_internal_var(k)
    }

    watched_final: dict[str, float | str | None] | None = None
    if opts.watch_vars:
        watched_final = {w: res.vars.get(w) for w in opts.watch_vars}

    watch_events = _extract_watch_events(opts.watch_vars, snapshots)
    display_draws = {
        k: tuple(v) for k, v in sorted(res.display_draw_commands.items())
    }

    return ExecutionReport(
        file=filename,
        source_kind=resolved_mode,
        processor=opts.processor,
        mindustry_version=MINDUSTRY_VERSION,
        success=True,
        halted=bool(res.halted),
        steps=_parse_steps_from_message(res.message),
        ticks=res.ticks,
        ipt=res.ipt,
        message=res.message,
        text_buffer=res.text_buffer,
        messages=dict(res.messages),
        displays=dict(res.displays),
        draw_buffer_commands=tuple(res.draw_buffer_commands),
        display_draw_commands=display_draws,
        memory={blk: dict(slots) for blk, slots in res.memory.items()},
        vars=filtered_vars,
        watched_final_vars=watched_final,
        watch_events=watch_events,
        trace_steps=tuple(pc_steps) if need_trace else (),
        mlog=mlog_text,
    )


def run_file(
    path: str | Path,
    *,
    options: RunOptions | None = None,
    include_trace: bool = False,
) -> ExecutionReport:
    """Read a ``.py`` or ``.mlog`` file and execute it on the real Mindustry JVM engine."""
    fpath = Path(path)
    if not fpath.is_file():
        raise FileNotFoundError(f"Input file does not exist: '{fpath}'")
    source = fpath.read_text(encoding="utf-8")
    ext = fpath.suffix.lower()
    mode = "mlog" if ext == ".mlog" else ("python" if ext == ".py" else "auto")
    return run_source(
        source,
        mode=mode,
        filename=os.fspath(fpath),
        options=options,
        include_trace=include_trace,
    )


__all__ = [
    "DEFAULT_PROCESSOR_IPT",
    "VALID_PROCESSORS",
    "ExecutionReport",
    "RunOptions",
    "WatchEvent",
    "format_jvm_setup_instructions",
    "run_file",
    "run_source",
]

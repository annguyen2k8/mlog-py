"""Main API and CLI interface for Python-to-mlog compiler."""

import argparse
import builtins
import math
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum, IntFlag, auto
from typing import Any, Optional

_cli_print = builtins.print

from . import beta, content
from .arrays import (
    Array,
    Block,
    BlockArray,
    Building,
    Color,
    Item,
    Liquid,
    LocalArray,
    StatusEffect,
    Team,
    Unit,
    UnitType,
    Weather,
)
from .checker import (
    CheckCacheStats,
    CheckDiagnostic,
    CheckOptions,
    CheckReport,
    FileBudgetStats,
    check_project,
    check_source,
    clear_check_cache,
)
from .comments import transform_comments_to_print
from .compiler import Compiler
from .constants import DefineValue, parse_define_arg
from .content_analyzer import (
    AnalysisOptions,
    CallEdge,
    CallGraph,
    ContentDependency,
    ContentDependencyReport,
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    InterproceduralStats,
    ProjectContentDependency,
    ProjectContentReport,
    ProjectDependencyGraph,
    ProvenanceKind,
    SkippedFile,
    UnknownContentReference,
    analyze_content,
    analyze_project,
    build_call_graph,
    build_project_call_graph,
)
from .content_cache import (
    AnalysisCache,
    CacheOptions,
    CacheStats,
)
from .content_explain import (
    AnalysisTrace,
    DiagnosticExplanation,
    InferenceExplanation,
    build_analysis_trace,
    explain_diagnostic,
    explain_inference,
)
from .content_validator import (
    ContentDiagnostic,
    ContentValidationReport,
    DiagnosticSeverity,
    ProjectValidationReport,
    validate_content,
    validate_project,
)
from .decompiler import decompile, decompile_with_source_map
from .emitter import Emitter
from .errors import CompileError
from .ir import IRNode
from .metadata import (
    MLOG_EXPORTS,
    ColorChannels,
    LocateResult,
    OreLocateResult,
    _ControlCallable,
    _CutsceneCallable,
    _DrawCallable,
    _FetchCallable,
    _LookupCallable,
    _MarkerCallable,
    _MessageCallable,
    _MusicCallable,
    _OpCallable,
    _QueryCallable,
    _rt_bullet as bullet,
    _rt_clientdata as clientdata,
    _rt_control as control,
    _rt_cutscene as cutscene,
    _rt_draw as draw,
    _rt_drawflush as drawflush,
    _rt_effect as effect,
    _rt_end as end,
    _rt_explosion as explosion,
    _rt_fetch as fetch,
    _rt_format as format,
    _rt_getblock as getblock,
    _rt_getflag as getflag,
    _rt_getlink as getlink,
    _rt_jump as jump,
    _rt_localeprint as localeprint,
    _rt_lookup as lookup,
    _rt_makemarker as makemarker,
    _rt_max as max,
    _rt_message as message,
    _rt_min as min,
    _rt_noop as noop,
    _rt_op as op,
    _rt_packcolor as packcolor,
    _rt_playmusic as playmusic,
    _rt_playsound as playsound,
    _rt_print as print,
    _rt_printchar as printchar,
    _rt_printflush as printflush,
    _rt_query as query,
    _rt_radar as radar,
    _rt_raw as raw,
    _rt_read as read,
    _rt_select as select,
    _rt_sensor as sensor,
    _rt_set as set,
    _rt_setblock as setblock,
    _rt_setflag as setflag,
    _rt_setmarker as setmarker,
    _rt_setprop as setprop,
    _rt_setrate as setrate,
    _rt_setrule as setrule,
    _rt_spawn as spawn,
    _rt_spawnwave as spawnwave,
    _rt_status as status,
    _rt_stop as stop,
    _rt_sync as sync,
    _rt_ubind as ubind,
    _rt_ucontrol as ucontrol,
    _rt_ulocate as ulocate,
    _rt_unpackcolor as unpackcolor,
    _rt_uradar as uradar,
    _rt_wait as wait,
    _rt_weathersense as weathersense,
    _rt_weatherset as weatherset,
    _rt_write as write,
    _SoundCallable,
    _StatusCallable,
    _UnitControlCallable,
    _UnitLocateCallable,
    marker,
    music,
    sound,
)
from .mlog_registry import (
    Align,
    BuiltinVarToken,
    Condition,
    ControlProperty,
    CutsceneAction,
    DrawType,
    FetchType,
    Fx,
    Items,
    Liquids,
    LogicOp,
    LogicRules,
    LookupType,
    MarkerControl,
    MarkerType,
    MessageType,
    QueryShape,
    QueryType,
    RadarSort,
    RadarTarget,
    SensorProperty,
    StatusEffects,
    Teams,
    TileLayer,
    UnitControl,
    Units,
    Vars,
    Weathers,
)
from .optimizer import IROptimizerPipeline, PassThroughOptimizer
from .parser import parse_and_validate
from .runner import (
    ExecutionReport,
    RunOptions,
    WatchEvent,
    format_jvm_setup_instructions,
    run_file,
    run_source,
)
from .schematic import (
    PlacedTile,
    ProcessorConfig,
    ProcessorLink,
    Schematic,
    SchematicBuilder,
    SchematicError,
    SchematicTile,
    build_processor_schematic,
    decode_processor_config,
    encode_processor_config,
    infer_linked_blocks,
)
from .validator import MlogValidator, ValidationError, check_link_name_warnings

# Null constant representing null in Mindustry Logic

null = None


def static_assert(cond: Any, msg: str = "") -> None:
    """Compile-time assertion in mlog-py (runtime equivalent checks ``bool(cond)``)."""
    if not cond:
        raise AssertionError(msg or "static assertion failed")


def _get_version() -> str:
    """Resolve package version from pyproject.toml or packaging metadata."""
    try:
        pyproject_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "pyproject.toml"))
        if os.path.exists(pyproject_path):
            with open(pyproject_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("version ="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
    except (OSError, UnicodeDecodeError):  # fall through to importlib.metadata lookup
        pass

    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("mlog-py")
        except PackageNotFoundError:
            pass
    except ImportError:
        pass

    return "0.13.0"


__version__: str = _get_version()

__all__ = sorted(MLOG_EXPORTS)



@dataclass
class CompileResult:
    """Result of compilation containing final mlog text, IR, and label table."""
    mlog: str
    ir: list[IRNode]
    label_table: dict[str, int]


def compile_py(
    source: str,
    filename: str = "<stdin>",
    optimize: bool = False,
    validate: bool = True,
    allow_functions: bool = False,
    fold_constants: bool = True,
    comments_to_print: bool = False,
    defines: dict[str, DefineValue] | None = None,
) -> CompileResult:
    """Compile Python subset source code into canonical vanilla mlog.

    Args:
        source: Python code string.
        filename: Source file name for error reporting.
        optimize: Enable conservative IR optimization passes (default: False).
        validate: Validate emitted mlog against Mindustry syntax rules.
        allow_functions: Allow user-defined function definitions and calls.
        fold_constants: Enable compile-time constant folding (default: True).
        comments_to_print: Convert Python comments into Mindustry 'print' instructions.
        defines: Optional compile-time constant definitions (equivalent to CLI ``-D KEY=VAL``).

    Returns:
        CompileResult containing the emitted mlog, IR instructions, and label table.
    """
    # 0. Optional comments-to-print preprocessing
    processed_source, is_comments_to_print = transform_comments_to_print(
        source, comments_to_print=comments_to_print
    )

    # 1. Parse & validate Python AST subset
    tree = parse_and_validate(processed_source, filename, allow_functions=allow_functions)

    # 2. Lower AST to IR
    compiler = Compiler(
        filename,
        allow_functions=allow_functions,
        fold_constants=fold_constants,
        comments_to_print=is_comments_to_print,
        defines=defines,
    )
    ir = compiler.compile(tree)

    # 3. Optimize IR (PassThrough when optimize=False)
    optimizer = IROptimizerPipeline() if optimize else PassThroughOptimizer()
    ir = optimizer.optimize(ir)

    # 4. Two-pass emit & label resolution
    emitter = Emitter(ir)
    mlog_text, label_table = emitter.emit()

    # 5. Validate emitted IR / mlog
    if validate and mlog_text.strip():
        MlogValidator.validate_ir(ir, label_table)

    return CompileResult(mlog=mlog_text, ir=ir, label_table=label_table)


def _compute_compile_stats(
    result: CompileResult,
    unoptimized_instructions: int | None = None,
) -> str:
    """Format a concise Mindustry resource usage summary for CLI ``--stats``."""
    from .ir import IROp, IRRaw, IRSet
    from .optimizer import _classify_ir_raw_fast
    from .validator import MAX_INSTRUCTIONS, MAX_JUMPS

    mlog_lines = [line for line in result.mlog.splitlines() if line.strip()]
    instr_count = len(mlog_lines)
    jump_count = sum(1 for line in mlog_lines if line.lstrip().startswith("jump "))

    user_vars: builtins.set[str] = builtins.set()
    temp_vars: builtins.set[str] = builtins.set()

    def _record_var(name: str) -> None:
        if not name or name.startswith(("@", '"')) or name in ("null", "true", "false"):
            return
        if name.startswith("__tmp") and name[5:].isascii() and name[5:].isdigit():
            temp_vars.add(name)
        elif not name.startswith("__"):
            user_vars.add(name)

    for node in result.ir:
        nt = type(node)
        if nt is IRSet:
            _record_var(node.to)
        elif nt is IROp:
            _record_var(node.dest)
        elif nt is IRRaw and node.args:
            def_indices, _, _, _ = _classify_ir_raw_fast(node)
            for idx in def_indices:
                if 0 <= idx < len(node.args):
                    _record_var(node.args[idx])

    total_vars = len(user_vars) + len(temp_vars)
    summary = (
        f"[mlog-py] Stats: {instr_count} / {MAX_INSTRUCTIONS} instructions, "
        f"{jump_count} / {MAX_JUMPS} jumps, "
        f"{total_vars} variables ({len(temp_vars)} temps)"
    )
    if unoptimized_instructions is not None and unoptimized_instructions > 0:
        saved = unoptimized_instructions - instr_count
        if saved > 0:
            pct = (saved / unoptimized_instructions) * 100.0
            summary += f" (saved {saved} instructions, -{pct:.1f}% with -O)"
        elif saved == 0:
            summary += " (0 instructions saved with -O)"
    return summary


def _cli_compile_once(
    args: argparse.Namespace,
    *,
    source: str,
    filename: str,
    is_stdin: bool,
    is_tty: bool,
) -> int:
    """Compile one source snapshot and handle output, stats, warnings, and clipboard."""
    if not source.strip():
        _cli_print("Compilation error: input is empty", file=sys.stderr)
        return 1

    optimize_flag = getattr(args, "optimize", False)
    show_source = getattr(args, "show_source", False)
    show_stats = getattr(args, "stats", False)
    raw_defines = getattr(args, "defines", None) or []
    defines_map: dict[str, DefineValue] | None = None
    if raw_defines:
        defines_map = {}
        for spec in raw_defines:
            try:
                dkey, dval = parse_define_arg(spec)
            except ValueError as exc:
                _cli_print(f"Error: {exc}", file=sys.stderr)
                return 1
            defines_map[dkey] = dval

    try:
        result = compile_py(
            source=source,
            filename=filename,
            optimize=optimize_flag,
            validate=not args.no_validate,
            allow_functions=not args.no_functions,
            fold_constants=not getattr(args, "no_fold_constants", False),
            comments_to_print=getattr(args, "comments_to_print", False),
            defines=defines_map,
        )
    except CompileError as e:
        rendered = e.format_snippet(source) if show_source else str(e)
        _cli_print(f"Compilation error: {rendered}", file=sys.stderr)
        return 1
    except ValidationError as e:
        _cli_print(f"Compilation error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
        return 130

    for warn in check_link_name_warnings(result.ir):
        _cli_print(f"Warning: {warn}", file=sys.stderr)

    if args.mindustry:
        from .mindustry_validator import is_mindustry_available, validate_with_mindustry
        if not is_mindustry_available():
            _cli_print("Error: Mindustry engine or Java not available for validation", file=sys.stderr)
            return 1
        try:
            ok, msg, _count = validate_with_mindustry(result.mlog)
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
            return 130
        if not ok:
            _cli_print(f"Mindustry engine validation error: {msg}", file=sys.stderr)
            return 1

    if args.debug:
        _cli_print("=== IR INSTRUCTIONS (IR index) ===")
        for i, instr in enumerate(result.ir):
            loc_str = f" [{instr.loc.line}:{instr.loc.col}]" if instr.loc else ""
            _cli_print(f"  IR[{i:3d}]: {instr}{loc_str}")
        _cli_print("\n=== LABEL TABLE (Resolved instruction address) ===")
        for name, addr in sorted(result.label_table.items()):
            _cli_print(f"  {name} -> mlog[{addr}]")
        _cli_print("\n=== FINAL MLOG (Instruction address) ===")
        for idx, line in enumerate(result.mlog.splitlines()):
            _cli_print(f"  [{idx:3d}]: {line}")
        _cli_print()

    output_target = args.output_file

    if not output_target and is_stdin and is_tty:
        try:
            save_path = _read_interactive_line(
                "[mlog-py] Enter output file path (.mlog) [press Enter to print to stdout]: "
            )
            if save_path:
                output_target = save_path
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
            return 130

    if output_target:
        try:
            parent_dir = os.path.dirname(output_target)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(output_target, "w", encoding="utf-8") as f:
                f.write(result.mlog)
            if not args.output_file:
                _cli_print(f"[mlog-py] Saved compiled bytecode to '{output_target}'.", file=sys.stderr)
        except OSError as e:
            _cli_print(f"Error writing output file '{output_target}': {e}", file=sys.stderr)
            return 1
    elif not args.debug and getattr(args, "msch_output", None) != "-":
        try:
            sys.stdout.write(result.mlog)
            sys.stdout.flush()
        except BrokenPipeError:
            pass

    msch_target = getattr(args, "msch_output", None)
    if msch_target:
        from pathlib import Path as _Path

        proc_type = getattr(args, "processor", "logic") or "logic"
        schem_name = getattr(args, "schematic_name", None)
        if not schem_name:
            schem_name = _Path(filename).stem if filename and filename != "<stdin>" else "mlog-py"
        try:
            schem = build_processor_schematic(
                result.mlog,
                processor=proc_type,
                name=schem_name,
            )
            if msch_target == "-":
                sys.stdout.write(schem.to_base64() + "\n")
                sys.stdout.flush()
            else:
                schem.save(msch_target)
                _cli_print(
                    f"[mlog-py] Exported {schem.width}x{schem.height} schematic "
                    f"({len(schem.tiles)} block(s)) to '{msch_target}'.",
                    file=sys.stderr,
                )
        except (SchematicError, OSError) as exc:
            _cli_print(f"Schematic export error: {exc}", file=sys.stderr)
            return 1

    if show_stats:
        unopt_count: int | None = None
        if optimize_flag:
            try:
                unopt_res = compile_py(
                    source=source,
                    filename=filename,
                    optimize=False,
                    validate=False,
                    allow_functions=not args.no_functions,
                    fold_constants=not getattr(args, "no_fold_constants", False),
                    comments_to_print=getattr(args, "comments_to_print", False),
                    defines=defines_map,
                )
                unopt_count = sum(1 for ln in unopt_res.mlog.splitlines() if ln.strip())
            except (CompileError, ValidationError):
                unopt_count = None
        _cli_print(_compute_compile_stats(result, unoptimized_instructions=unopt_count), file=sys.stderr)

    # Auto-copy clipboard: enabled by default, disabled if --no-clipboard is set or MLOG_NO_CLIPBOARD=1
    # CLI flag (--clipboard / --no-clipboard) takes precedence over MLOG_NO_CLIPBOARD env var
    if getattr(args, "copy_clipboard", None) is not None:
        should_copy = args.copy_clipboard
    elif os.environ.get("MLOG_NO_CLIPBOARD", "").lower() in ("1", "true", "yes"):
        should_copy = False
    else:
        should_copy = True

    if should_copy:
        from .clipboard import copy_to_clipboard
        ok, msg = copy_to_clipboard(result.mlog)
        try:
            if ok:
                _cli_print(f"[mlog-py] {msg}", file=sys.stderr)
            else:
                _cli_print(f"[mlog-py] Notice: Could not copy to clipboard.\n{msg}", file=sys.stderr)
        except BrokenPipeError:
            pass

    return 0


def _cli_compile_watch(
    args: argparse.Namespace,
    input_path: str,
    *,
    _max_polls: int | None = None,
) -> int:
    """Watch a Python source file and recompile on mtime/size/inode changes (stdlib-only)."""
    interval = float(getattr(args, "watch_interval", 0.5))
    if not math.isfinite(interval) or interval <= 0:
        _cli_print("Error: --watch-interval must be a positive finite number", file=sys.stderr)
        return 1

    def _file_sig() -> tuple[int, int, int] | None:
        try:
            st = os.stat(input_path)
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    def _run_once() -> int:
        try:
            with open(input_path, "r", encoding="utf-8") as f:
                src = f.read()
        except (OSError, UnicodeDecodeError) as e:
            _cli_print(f"Error reading file '{input_path}': {e}", file=sys.stderr)
            return 1
        return _cli_compile_once(args, source=src, filename=input_path, is_stdin=False, is_tty=False)

    try:
        last_sig = _file_sig()
        if _run_once() == 130:
            _cli_print("\n[mlog-py] Watch stopped.", file=sys.stderr)
            return 0
        _cli_print(
            f"[mlog-py] Watching '{input_path}' for changes (Ctrl+C to stop)...",
            file=sys.stderr,
        )
        polls = 0
        while _max_polls is None or polls < _max_polls:
            time.sleep(interval)
            polls += 1
            cur_sig = _file_sig()
            if cur_sig is not None and cur_sig != last_sig:
                last_sig = cur_sig
                _cli_print(f"[mlog-py] Change detected in '{input_path}', recompiling...", file=sys.stderr)
                if _run_once() == 130:
                    _cli_print("\n[mlog-py] Watch stopped.", file=sys.stderr)
                    return 0
    except KeyboardInterrupt:
        _cli_print("\n[mlog-py] Watch stopped.", file=sys.stderr)
        return 0
    return 0


def _cli_compile(args: argparse.Namespace) -> int:
    """Handle compile subcommand: Python DSL -> MLog."""
    input_source = args.input_file
    is_stdin = (input_source is None or input_source == "-")
    watch_mode = getattr(args, "watch", False)

    if watch_mode:
        if is_stdin:
            _cli_print(
                "Error: --watch requires an input file path and cannot be used with stdin",
                file=sys.stderr,
            )
            return 1
        return _cli_compile_watch(args, input_source)

    is_tty = False
    if is_stdin:
        filename = "<stdin>"
        is_tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()
        if is_tty:
            eof_key = "Ctrl+Z (Enter)" if sys.platform == "win32" else "Ctrl+D"
            _cli_print(
                "[mlog-py] Enter Python DSL code below.\n"
                f"[mlog-py] Finish input with EOF ({eof_key}) or type 'EOF' on an empty line:",
                file=sys.stderr,
            )
            lines: list[str] = []
            try:
                while True:
                    line = sys.stdin.readline()
                    if not line:
                        break
                    stripped = line.rstrip("\r\n")
                    if stripped in ("EOF", "__EOF__"):
                        break
                    lines.append(line)
                source = "".join(lines)
            except KeyboardInterrupt:
                _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
                return 130
        else:
            try:
                raw_input = sys.stdin.read()
                clean_lines = []
                for line in raw_input.splitlines(True):
                    if line.rstrip("\r\n") in ("EOF", "__EOF__"):
                        break
                    clean_lines.append(line)
                source = "".join(clean_lines)
            except KeyboardInterrupt:
                _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
                return 130
    else:
        filename = input_source
        try:
            with open(input_source, "r", encoding="utf-8") as f:
                source = f.read()
        except OSError as e:
            _cli_print(f"Error reading file '{input_source}': {e}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Compilation aborted by user.", file=sys.stderr)
            return 130

    return _cli_compile_once(
        args,
        source=source,
        filename=filename,
        is_stdin=is_stdin,
        is_tty=is_tty,
    )


_interactive_prompt_hook: Callable[[str], str] | None = None


def _read_interactive_line(prompt: str) -> str:
    """Prompt user interactively for a single line on stderr, handling TTY and test hooks."""
    _cli_print(prompt, file=sys.stderr, end="", flush=True)

    # 1. Testing hook takes priority if configured
    if _interactive_prompt_hook is not None:
        return _interactive_prompt_hook(prompt)

    # 2. If sys.stdin is not the real system stdin (e.g. redirected or mocked in test without hook)
    if sys.stdin is not getattr(sys, "__stdin__", sys.stdin):
        return ""

    # 3. Real interactive terminal: read from controlling terminal device
    try:
        tty_path = "CONIN$" if sys.platform == "win32" else "/dev/tty"
        with open(tty_path, "r", encoding="utf-8", errors="replace") as tty_in:
            line = tty_in.readline()
            return line.strip() if line else ""
    except (KeyboardInterrupt, EOFError):
        raise
    except (OSError, ValueError):
        # Fallback to sys.stdin if terminal device cannot be opened
        try:
            line = sys.stdin.readline()
            return line.strip() if line else ""
        except (OSError, ValueError, AttributeError):
            return ""


def _cli_decompile(args: argparse.Namespace) -> int:
    """Handle decompile subcommand: MLog -> Python DSL."""
    from .decompiler.errors import DecompileError

    input_source = args.input_file
    is_stdin = (input_source is None or input_source == "-")

    if is_stdin:
        filename = "<stdin>"
        is_tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()
        if is_tty:
            eof_key = "Ctrl+Z (Enter)" if sys.platform == "win32" else "Ctrl+D"
            _cli_print(
                "[mlog-py] Paste or enter mlog code below.\n"
                f"[mlog-py] Finish input with EOF ({eof_key}) or type 'EOF' on an empty line:",
                file=sys.stderr,
            )
            lines: list[str] = []
            try:
                while True:
                    line = sys.stdin.readline()
                    if not line:  # Stream EOF
                        break
                    stripped = line.rstrip("\r\n")
                    if stripped in ("EOF", "__EOF__"):
                        break
                    lines.append(line)
                mlog_source = "".join(lines)
            except KeyboardInterrupt:
                _cli_print("\n[mlog-py] Decompilation aborted by user.", file=sys.stderr)
                return 130
        else:
            try:
                raw_input = sys.stdin.read()
                clean_lines = []
                for line in raw_input.splitlines(True):
                    if line.rstrip("\r\n") in ("EOF", "__EOF__"):
                        break
                    clean_lines.append(line)
                mlog_source = "".join(clean_lines)
            except KeyboardInterrupt:
                _cli_print("\n[mlog-py] Decompilation aborted by user.", file=sys.stderr)
                return 130
    else:
        filename = input_source
        try:
            with open(input_source, "r", encoding="utf-8") as f:
                mlog_source = f.read()
        except OSError as e:
            _cli_print(f"Error reading file '{input_source}': {e}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Decompilation aborted by user.", file=sys.stderr)
            return 130

    if not mlog_source.strip():
        _cli_print("Decompilation error: input is empty", file=sys.stderr)
        return 1

    try:
        python_code = decompile(
            mlog_source,
            filename=filename,
            debug=args.debug,
            content_aware=getattr(args, "content_aware", False),
        )
    except DecompileError as e:
        _cli_print(f"Decompilation error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        _cli_print("\n[mlog-py] Decompilation aborted by user.", file=sys.stderr)
        return 130

    output_target = args.output_file

    if not output_target and is_stdin and is_tty:
        try:
            save_path = _read_interactive_line(
                "[mlog-py] Enter output file path (.py) [press Enter to print to stdout]: "
            )
            if save_path:
                output_target = save_path
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Decompilation aborted by user.", file=sys.stderr)
            return 130

    if output_target:
        try:
            parent_dir = os.path.dirname(output_target)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(output_target, "w", encoding="utf-8") as f:
                f.write(python_code)
            if not args.output_file:
                _cli_print(f"[mlog-py] Saved decompiled code to '{output_target}'.", file=sys.stderr)
        except OSError as e:
            _cli_print(f"Error writing output file '{output_target}': {e}", file=sys.stderr)
            return 1
    else:
        try:
            sys.stdout.write(python_code)
            sys.stdout.flush()
        except BrokenPipeError:
            pass

    return 0



def _prepare_cli_cache(args: argparse.Namespace) -> AnalysisCache | None:
    from pathlib import Path as _Path

    target_p = _Path(args.target)
    default_root = target_p if target_p.is_dir() else (target_p.parent if target_p.exists() else _Path.cwd())
    backend = getattr(args, "cache_backend", "json")
    if getattr(args, "clear_cache", False):
        tmp_cache = AnalysisCache(
            CacheOptions(
                enabled=True,
                persist=True,
                cache_dir=getattr(args, "cache_dir", None),
                backend=backend,
            )
        )
        tmp_cache.clear(default_root=default_root)
    if getattr(args, "no_cache", False):
        return None
    if getattr(args, "cache", False) or getattr(args, "cache_dir", None) is not None:
        return AnalysisCache(
            CacheOptions(
                enabled=True,
                persist=True,
                cache_dir=getattr(args, "cache_dir", None),
                backend=backend,
            )
        )
    return None


def _print_cli_cache_stats(stats: CacheStats | None) -> None:
    if stats is None:
        return
    _cli_print(
        (
            f"Cache stats ({stats.backend}): hits={stats.hits} misses={stats.misses} "
            f"val_hits={stats.validation_hits} val_misses={stats.validation_misses} "
            f"added={len(stats.added_files)} modified={len(stats.modified_files)} "
            f"removed={len(stats.removed_files)} unchanged={len(stats.unchanged_files)} "
            f"corrupt_ignored={stats.corrupt_entries_ignored} disk_errors={stats.disk_errors}"
        ),
        file=sys.stderr,
    )


def _cli_analyze(args: argparse.Namespace) -> int:
    """Handle analyze subcommand: project/file content dependency analysis."""
    use_explain = bool(args.explain)
    use_interproc = bool(getattr(args, "interprocedural", False))
    use_dataflow = bool(args.dataflow or use_explain or use_interproc)
    opts = AnalysisOptions(
        dataflow=use_dataflow,
        explain=use_explain,
        interprocedural=use_interproc,
    )
    cache_obj = _prepare_cli_cache(args)
    try:
        report = analyze_project(
            args.target,
            recursive=not args.no_recursive,
            options=opts,
            cache=cache_obj,
        )
    except FileNotFoundError as exc:
        _cli_print(f"Analysis error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        _cli_print(f"Analysis error: {exc}", file=sys.stderr)
        return 1

    output_text = (
        report.to_json(include_explanations=use_explain)
        if args.format == "json"
        else report.to_markdown(include_explanations=use_explain)
    )
    if args.output_file:
        try:
            parent_dir = os.path.dirname(args.output_file)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(args.output_file, "w", encoding="utf-8") as f:
                f.write(output_text)
                if not output_text.endswith("\n"):
                    f.write("\n")
        except OSError as exc:
            _cli_print(f"Error writing output file '{args.output_file}': {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(output_text)
        if not output_text.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    if getattr(args, "cache_stats", False):
        _print_cli_cache_stats(report.cache_stats)

    if args.fail_on_unknown and report.total_unknown > 0:
        return 2
    return 0


def _cli_validate(args: argparse.Namespace) -> int:
    """Handle validate subcommand: static Mindustry content intelligence & validation."""
    use_explain = bool(args.explain)
    use_interproc = bool(getattr(args, "interprocedural", False))
    use_dataflow = bool(args.dataflow or use_explain or use_interproc)
    opts = AnalysisOptions(
        dataflow=use_dataflow,
        explain=use_explain,
        interprocedural=use_interproc,
    )
    cache_obj = _prepare_cli_cache(args)
    try:
        report = validate_project(
            args.target,
            recursive=not args.no_recursive,
            options=opts,
            cache=cache_obj,
        )
    except (FileNotFoundError, OSError) as exc:
        _cli_print(f"Validation error: {exc}", file=sys.stderr)
        return 1

    min_sev = args.severity
    code_filter = args.code
    output_text = (
        report.to_json(
            min_severity=min_sev,
            code=code_filter,
            include_explanations=use_explain,
        )
        if args.format == "json"
        else report.to_markdown(
            min_severity=min_sev,
            code=code_filter,
            include_explanations=use_explain,
        )
    )
    if args.output_file:
        try:
            parent_dir = os.path.dirname(args.output_file)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(args.output_file, "w", encoding="utf-8") as f:
                f.write(output_text)
                if not output_text.endswith("\n"):
                    f.write("\n")
        except OSError as exc:
            _cli_print(f"Error writing output file '{args.output_file}': {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(output_text)
        if not output_text.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    if getattr(args, "cache_stats", False):
        _print_cli_cache_stats(report.cache_stats)

    fail_on = args.fail_on
    if fail_on == "error" and report.errors:
        return 2
    if fail_on == "warning" and (report.errors or report.warnings):
        return 2
    if fail_on == "info" and report.diagnostics:
        return 2
    return 0


def _cli_check(args: argparse.Namespace) -> int:
    """Handle check subcommand: unified compile, content, and processor budget checks."""
    from pathlib import Path as _Path

    raw_defines = getattr(args, "defines", None) or []
    defines_map: dict[str, DefineValue] | None = None
    if raw_defines:
        defines_map = {}
        for spec in raw_defines:
            try:
                dkey, dval = parse_define_arg(spec)
            except ValueError as exc:
                _cli_print(f"Error: {exc}", file=sys.stderr)
                return 1
            defines_map[dkey] = dval

    try:
        opts = CheckOptions(
            strict=bool(args.strict),
            optimize=bool(args.optimize),
            allow_functions=not bool(args.no_functions),
            fold_constants=not bool(args.no_fold_constants),
            comments_to_print=bool(args.comments_to_print),
            defines=defines_map,
            dataflow=bool(args.dataflow or args.interprocedural),
            interprocedural=bool(args.interprocedural),
            max_instructions=int(args.max_instructions),
            max_jumps=int(args.max_jumps),
            max_link_bytes=int(args.max_link_bytes),
        )
    except ValueError as exc:
        _cli_print(f"Check error: {exc}", file=sys.stderr)
        return 1

    if getattr(args, "clear_cache", False):
        target_p = _Path(args.target)
        default_root = target_p if target_p.is_dir() else (target_p.parent if target_p.exists() else _Path.cwd())
        clear_check_cache(getattr(args, "cache_dir", None), default_root=default_root)

    cache_obj = _prepare_cli_cache(args)
    try:
        report = check_project(
            args.target,
            recursive=not args.no_recursive,
            options=opts,
            cache=cache_obj,
        )
    except (FileNotFoundError, OSError) as exc:
        _cli_print(f"Check error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        output_text = report.to_json()
    elif args.format == "sarif":
        output_text = report.to_sarif()
    else:
        output_text = report.to_text()

    if args.output_file:
        try:
            parent_dir = os.path.dirname(args.output_file)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(args.output_file, "w", encoding="utf-8") as f:
                f.write(output_text)
                if not output_text.endswith("\n"):
                    f.write("\n")
        except OSError as exc:
            _cli_print(f"Error writing output file '{args.output_file}': {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(output_text)
        if not output_text.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    if getattr(args, "cache_stats", False) and report.cache_stats is not None:
        _cli_print(
            (
                f"Check compile cache: hits={report.cache_stats.compile_hits} "
                f"misses={report.cache_stats.compile_misses}"
            ),
            file=sys.stderr,
        )
        _print_cli_cache_stats(report.cache_stats.content_cache_stats)

    return report.exit_code


def _parse_watch_vars(raw_items: list[str] | None) -> tuple[str, ...]:
    if not raw_items:
        return ()
    names: list[str] = []
    seen: builtins.set[str] = builtins.set()
    for item in raw_items:
        for part in item.split(","):
            name = part.strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return tuple(names)


def _cli_run(args: argparse.Namespace) -> int:
    """Handle run subcommand: execute Python DSL or .mlog on the real Mindustry JVM engine."""
    raw_defines = getattr(args, "defines", None) or []
    defines_map: dict[str, DefineValue] | None = None
    if raw_defines:
        defines_map = {}
        for spec in raw_defines:
            try:
                dkey, dval = parse_define_arg(spec)
            except ValueError as exc:
                _cli_print(f"Error: {exc}", file=sys.stderr)
                return 1
            defines_map[dkey] = dval

    watch_vars = _parse_watch_vars(getattr(args, "watch_vars", None))
    try:
        opts = RunOptions(
            ticks=int(args.ticks),
            max_steps=args.max_steps,
            ipt=args.ipt,
            processor=str(args.processor),
            watch_vars=watch_vars,
            dump_vars=bool(args.dump_vars),
            include_internal_vars=bool(args.all_vars),
            optimize=bool(args.optimize),
            allow_functions=not bool(args.no_functions),
            fold_constants=not bool(args.no_fold_constants),
            comments_to_print=bool(args.comments_to_print),
            defines=defines_map,
            timeout_sec=float(args.timeout),
        )
    except ValueError as exc:
        _cli_print(f"Run error: {exc}", file=sys.stderr)
        return 1

    try:
        report = run_file(
            args.input_file,
            options=opts,
            include_trace=bool(args.format == "json" and (watch_vars or args.trace)),
        )
    except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
        _cli_print(f"Error reading file '{args.input_file}': {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        output_text = report.to_json()
    else:
        output_text = report.to_text(dump_vars=bool(args.dump_vars or args.all_vars))

    if not report.success and args.format != "json":
        _cli_print(output_text, file=sys.stderr)
        return 1

    if args.output_file:
        try:
            parent_dir = os.path.dirname(args.output_file)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(args.output_file, "w", encoding="utf-8") as f:
                f.write(output_text)
                if not output_text.endswith("\n"):
                    f.write("\n")
        except OSError as exc:
            _cli_print(f"Error writing output file '{args.output_file}': {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(output_text)
        if not output_text.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()

    return 0 if report.success else 1


def _parse_link_block_overrides(raw_items: list[str] | None) -> dict[str, str]:
    overrides: dict[str, str] = {}
    if not raw_items:
        return overrides
    for spec in raw_items:
        if "=" not in spec:
            raise ValueError(
                f"Invalid --link-block specification {spec!r}; expected LINK_NAME=BLOCK_NAME"
            )
        lname, bname = spec.split("=", 1)
        lname = lname.strip()
        bname = bname.strip()
        if not lname or not bname:
            raise ValueError(
                f"Invalid --link-block specification {spec!r}; expected LINK_NAME=BLOCK_NAME"
            )
        overrides[lname] = bname
    return overrides


def _cli_schematic(args: argparse.Namespace) -> int:
    """Handle schematic subcommand: export .py or .mlog to .msch binary or Base64 schematic."""
    from pathlib import Path as _Path

    from .content_analyzer import _detect_source_kind

    input_source = args.input_file
    is_stdin = input_source is None or input_source == "-"
    if is_stdin:
        filename = "<stdin>"
        try:
            raw_source = sys.stdin.read()
        except KeyboardInterrupt:
            _cli_print("\n[mlog-py] Schematic export aborted by user.", file=sys.stderr)
            return 130
    else:
        filename = input_source
        try:
            with open(input_source, "r", encoding="utf-8") as f:
                raw_source = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            _cli_print(f"Error reading file '{input_source}': {exc}", file=sys.stderr)
            return 1

    if not raw_source.strip():
        _cli_print("Schematic export error: input is empty", file=sys.stderr)
        return 1

    raw_defines = getattr(args, "defines", None) or []
    defines_map: dict[str, DefineValue] | None = None
    if raw_defines:
        defines_map = {}
        for spec in raw_defines:
            try:
                dkey, dval = parse_define_arg(spec)
            except ValueError as exc:
                _cli_print(f"Error: {exc}", file=sys.stderr)
                return 1
            defines_map[dkey] = dval

    try:
        overrides = _parse_link_block_overrides(getattr(args, "link_blocks", None))
    except ValueError as exc:
        _cli_print(f"Error: {exc}", file=sys.stderr)
        return 1

    source_kind = _detect_source_kind(raw_source, filename)
    if source_kind == "python":
        try:
            compiled = compile_py(
                source=raw_source,
                filename=filename,
                optimize=bool(args.optimize),
                validate=True,
                allow_functions=not bool(args.no_functions),
                fold_constants=not bool(args.no_fold_constants),
                comments_to_print=bool(args.comments_to_print),
                defines=defines_map,
            )
            mlog_code = compiled.mlog
        except (CompileError, ValidationError) as exc:
            _cli_print(f"Compilation error: {exc}", file=sys.stderr)
            return 1
    else:
        mlog_code = raw_source

    schem_name = args.name or (_Path(filename).stem if not is_stdin else "mlog-py")
    labels = tuple(args.labels or ())
    try:
        schem = build_processor_schematic(
            mlog_code,
            processor=args.processor,
            name=schem_name,
            description=args.description or "",
            labels=labels,
            auto_infer_links=not bool(args.no_links),
            link_block_overrides=overrides or None,
        )
    except SchematicError as exc:
        _cli_print(f"Schematic export error: {exc}", file=sys.stderr)
        return 1

    output_target = args.output_file
    emit_base64 = bool(args.base64) or (output_target is None)

    if output_target and not args.base64:
        try:
            schem.save(output_target)
        except OSError as exc:
            _cli_print(f"Error writing schematic file '{output_target}': {exc}", file=sys.stderr)
            return 1
        _cli_print(
            f"[mlog-py] Exported {schem.width}x{schem.height} schematic "
            f"({len(schem.tiles)} block(s)) to '{output_target}'.",
            file=sys.stderr,
        )
        return 0

    b64_text = schem.to_base64()
    if output_target:
        try:
            parent_dir = os.path.dirname(output_target)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)
            with open(output_target, "w", encoding="utf-8") as f:
                f.write(b64_text + "\n")
        except OSError as exc:
            _cli_print(f"Error writing output file '{output_target}': {exc}", file=sys.stderr)
            return 1
    elif emit_base64:
        sys.stdout.write(b64_text + "\n")
        sys.stdout.flush()

    if getattr(args, "copy_clipboard", None) is not None:
        should_copy = args.copy_clipboard
    elif os.environ.get("MLOG_NO_CLIPBOARD", "").lower() in ("1", "true", "yes"):
        should_copy = False
    else:
        should_copy = False

    if should_copy:
        from .clipboard import copy_to_clipboard

        ok, msg = copy_to_clipboard(b64_text)
        if ok:
            _cli_print(f"[mlog-py] {msg}", file=sys.stderr)
        else:
            _cli_print(f"[mlog-py] Notice: Could not copy schematic to clipboard.\n{msg}", file=sys.stderr)

    return 0


def _build_cli_parser() -> argparse.ArgumentParser:
    """Build the argument parser supporting compile, decompile, analyze, validate, check, run, and schematic subcommands."""
    prog = "mlog"
    if sys.argv and os.path.basename(sys.argv[0]) in ("mlog", "mlog-py"):
        prog = os.path.basename(sys.argv[0])

    parser = argparse.ArgumentParser(
        prog=prog,
        description="Compile a controlled Python subset into Mindustry Logic (mlog) or decompile mlog to Python DSL.",
    )
    parser.add_argument(
        "--version",
        "-V",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        title="subcommands",
        metavar="{compile, decompile, analyze, validate, check, run, schematic}",
        help="Subcommands (compile, decompile, analyze, validate, check, run, schematic)",
    )

    # Subcommand: compile (Python DSL -> MLog)
    compile_p = subparsers.add_parser(
        "compile",
        help="Compile Python DSL -> MLog",
        description="Compile Python DSL into Mindustry Logic (mlog).",
    )
    compile_p.add_argument(
        "input_file",
        nargs="?",
        default=None,
        help="Input Python source file (.py) or '-' / omitted to read from stdin",
    )
    compile_p.add_argument(
        "-o", "--output", dest="output_file", help="Output file path (.mlog)"
    )
    compile_p.add_argument(
        "--debug",
        action="store_true",
        help="Print IR instructions and label table for debugging",
    )
    compile_p.add_argument(
        "--no-validate",
        action="store_true",
        help="Skip mlog syntax validation",
    )
    compile_p.add_argument(
        "--mindustry",
        action="store_true",
        help="Validate generated mlog using Mindustry's actual engine (requires Java)",
    )
    compile_p.add_argument(
        "-O",
        "--optimize",
        dest="optimize",
        action="store_true",
        help="Enable IR peephole and CFG optimization passes",
    )
    compile_p.add_argument(
        "--no-fold-constants",
        action="store_true",
        help="Disable compile-time constant folding",
    )
    compile_p.add_argument(
        "--no-functions",
        action="store_true",
        help="Reject 'def' function definitions and 'return' statements (disabled by default)",
    )
    compile_p.add_argument(
        "--clipboard",
        dest="copy_clipboard",
        action="store_true",
        default=None,
        help="Copy compiled mlog to system clipboard (enabled by default)",
    )
    compile_p.add_argument(
        "--no-clipboard",
        dest="copy_clipboard",
        action="store_false",
        help="Disable automatic copying of compiled mlog to system clipboard",
    )
    compile_p.add_argument(
        "--comments-to-print",
        dest="comments_to_print",
        action="store_true",
        help="Convert Python comments into Mindustry 'print' instructions",
    )
    compile_p.add_argument(
        "--stats",
        action="store_true",
        help="Print Mindustry resource usage statistics (instructions, jumps, variables) to stderr",
    )
    compile_p.add_argument(
        "--show-source",
        action="store_true",
        help="Include source code snippet with caret pointer on CompileError",
    )
    compile_p.add_argument(
        "-D",
        "--define",
        dest="defines",
        action="append",
        default=None,
        metavar="KEY=VAL",
        help="Define a compile-time constant for constant folding and dead-branch pruning (e.g. -D DEBUG=0, -D LIMIT=16)",
    )
    compile_p.add_argument(
        "--watch",
        action="store_true",
        help="Watch input file for changes and recompile automatically",
    )
    compile_p.add_argument(
        "--watch-interval",
        type=float,
        default=0.5,
        help="Polling interval in seconds for --watch mode (default: 0.5)",
    )
    compile_p.add_argument(
        "--msch",
        dest="msch_output",
        default=None,
        metavar="PATH",
        help="Also export compiled program as a Mindustry .msch binary file (or '-' to print Base64 schematic to stdout)",
    )
    compile_p.add_argument(
        "--processor",
        choices=("micro", "logic", "hyper", "world"),
        default="logic",
        help="Processor block type when exporting via --msch (default: logic)",
    )
    compile_p.add_argument(
        "--schematic-name",
        dest="schematic_name",
        default=None,
        help="Schematic name tag when exporting via --msch",
    )


    # Subcommand: decompile (MLog -> Python DSL)
    decompile_p = subparsers.add_parser(
        "decompile",
        help="Decompile MLog -> Python DSL",
        description="Decompile Mindustry Logic (mlog) into structured Python DSL.",
    )
    decompile_p.add_argument(
        "input_file",
        nargs="?",
        default=None,
        help="Input Mindustry Logic file (.mlog) or '-' / omitted to read from stdin",
    )
    decompile_p.add_argument(
        "-o", "--output", dest="output_file", help="Output file path (.py)"
    )
    decompile_p.add_argument(
        "--debug",
        action="store_true",
        help="Include mlog instruction provenance comments (# mlog[<addr>])",
    )
    decompile_p.add_argument(
        "--content-aware",
        action="store_true",
        help="Resolve recognized content tokens to mlog.content references",
    )

    analyze_p = subparsers.add_parser(
        "analyze",
        help="Analyze Mindustry content dependencies across a project or file",
        description="Analyze Python DSL and compiled .mlog files for Mindustry content dependencies.",
    )
    analyze_p.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Project directory or file path to analyze (default: '.')",
    )
    analyze_p.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not scan subdirectories recursively",
    )
    analyze_p.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format: markdown (default) or json",
    )
    analyze_p.add_argument(
        "-o", "--output", dest="output_file", help="Write report to output file path"
    )
    analyze_p.add_argument(
        "--fail-on-unknown",
        action="store_true",
        help="Exit with code 2 if unknown or incompatible content references are found",
    )
    analyze_p.add_argument(
        "--dataflow",
        action="store_true",
        help="Enable flow-sensitive dataflow inference for variables, aliases, and literal lookups",
    )
    analyze_p.add_argument(
        "--explain",
        action="store_true",
        help="Include provenance explanation chains for resolved, ambiguous, and unresolved inferences",
    )
    analyze_p.add_argument(
        "--interprocedural",
        action="store_true",
        help="Enable intra-module call-graph and function summary analysis across function calls",
    )
    analyze_p.add_argument(
        "--cache",
        action="store_true",
        help="Enable incremental persistent cache for unchanged files",
    )
    analyze_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable caching even if --cache or --cache-dir is set",
    )
    analyze_p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear existing persistent cache before running",
    )
    analyze_p.add_argument(
        "--cache-dir",
        default=None,
        help="Directory path for persistent analysis cache (default: <target>/.mlog_cache)",
    )
    analyze_p.add_argument(
        "--cache-backend",
        choices=("json", "sqlite"),
        default="json",
        help="Persistent cache storage backend: json (default) or sqlite (opt-in)",
    )
    analyze_p.add_argument(
        "--cache-stats",
        action="store_true",
        help="Print cache hit/miss and file-change statistics to stderr",
    )

    validate_p = subparsers.add_parser(
        "validate",
        help="Validate Mindustry content usage and relationships across a project or file",
        description="Run static Content Intelligence and Validation on Python DSL and .mlog files.",
    )
    validate_p.add_argument(
        "target",
        nargs="?",
        default=".",
        help="Project directory or file path to validate (default: '.')",
    )
    validate_p.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not scan subdirectories recursively",
    )
    validate_p.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format: markdown (default) or json",
    )
    validate_p.add_argument(
        "-o", "--output", dest="output_file", help="Write report to output file path"
    )
    validate_p.add_argument(
        "--severity",
        choices=("info", "warning", "error"),
        default="info",
        help="Minimum diagnostic severity to include in output (default: info)",
    )
    validate_p.add_argument(
        "--code",
        default=None,
        help="Filter diagnostics to a specific diagnostic code (e.g. MLOG-C001)",
    )
    validate_p.add_argument(
        "--fail-on",
        choices=("none", "error", "warning", "info"),
        default="error",
        help="Minimum severity level that triggers exit code 2 (default: error)",
    )
    validate_p.add_argument(
        "--dataflow",
        action="store_true",
        help="Enable flow-sensitive dataflow inference for variables, aliases, and literal lookups",
    )
    validate_p.add_argument(
        "--explain",
        action="store_true",
        help="Include provenance explanations linking diagnostics to inference chains",
    )
    validate_p.add_argument(
        "--interprocedural",
        action="store_true",
        help="Enable intra-module call-graph and function summary analysis across function calls",
    )
    validate_p.add_argument(
        "--cache",
        action="store_true",
        help="Enable incremental persistent cache for unchanged files",
    )
    validate_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable caching even if --cache or --cache-dir is set",
    )
    validate_p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear existing persistent cache before running",
    )
    validate_p.add_argument(
        "--cache-dir",
        default=None,
        help="Directory path for persistent analysis cache (default: <target>/.mlog_cache)",
    )
    validate_p.add_argument(
        "--cache-backend",
        choices=("json", "sqlite"),
        default="json",
        help="Persistent cache storage backend: json (default) or sqlite (opt-in)",
    )
    validate_p.add_argument(
        "--cache-stats",
        action="store_true",
        help="Print cache hit/miss and file-change statistics to stderr",
    )

    check_p = subparsers.add_parser(
        "check",
        help="Run unified compilation, content validation, and processor budget checks",
        description=(
            "Validate Python DSL and .mlog files across compilation, Mindustry content "
            "rules, and processor resource budgets (1,000 instructions, 500 jumps, "
            "64-byte UTF-8 link names). Exit codes: 0 = pass, 1 = invocation/IO error, "
            "2 = check failure."
        ),
    )
    check_p.add_argument(
        "target",
        nargs="?",
        default=".",
        help="File or project directory to check (default: '.')",
    )
    check_p.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not scan subdirectories recursively",
    )
    check_p.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings (including 64-byte link name and modded content warnings) as failures (exit 2)",
    )
    check_p.add_argument(
        "--format",
        choices=("text", "json", "sarif"),
        default="text",
        help="Output format: text (default), json, or sarif (SARIF 2.1.0)",
    )
    check_p.add_argument(
        "-o", "--output", dest="output_file", help="Write report to output file path"
    )
    check_p.add_argument(
        "-O",
        "--optimize",
        dest="optimize",
        action="store_true",
        help="Compile Python files with IR optimizer enabled before budget checks",
    )
    check_p.add_argument(
        "--no-functions",
        action="store_true",
        help="Reject 'def' function definitions and 'return' statements",
    )
    check_p.add_argument(
        "--no-fold-constants",
        action="store_true",
        help="Disable compile-time constant folding",
    )
    check_p.add_argument(
        "--comments-to-print",
        dest="comments_to_print",
        action="store_true",
        help="Convert Python comments into Mindustry 'print' instructions",
    )
    check_p.add_argument(
        "-D",
        "--define",
        dest="defines",
        action="append",
        default=None,
        metavar="KEY=VAL",
        help="Define a compile-time constant (e.g. -D DEBUG=0)",
    )
    check_p.add_argument(
        "--dataflow",
        action="store_true",
        help="Enable flow-sensitive content dataflow analysis",
    )
    check_p.add_argument(
        "--interprocedural",
        action="store_true",
        help="Enable interprocedural content analysis across function calls",
    )
    check_p.add_argument(
        "--max-instructions",
        type=int,
        default=1000,
        help="Maximum allowed processor instructions per file (default: 1000)",
    )
    check_p.add_argument(
        "--max-jumps",
        type=int,
        default=500,
        help="Maximum allowed jump instructions per file (default: 500)",
    )
    check_p.add_argument(
        "--max-link-bytes",
        type=int,
        default=64,
        help="Maximum allowed UTF-8 byte length for link names (default: 64)",
    )
    check_p.add_argument(
        "--cache",
        action="store_true",
        help="Enable incremental persistent cache for unchanged files",
    )
    check_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable caching even if --cache or --cache-dir is set",
    )
    check_p.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear existing persistent cache before running",
    )
    check_p.add_argument(
        "--cache-dir",
        default=None,
        help="Directory path for persistent check cache (default: <target>/.mlog_cache)",
    )
    check_p.add_argument(
        "--cache-backend",
        choices=("json", "sqlite"),
        default="json",
        help="Persistent content cache backend: json (default) or sqlite",
    )
    check_p.add_argument(
        "--cache-stats",
        action="store_true",
        help="Print cache hit/miss statistics to stderr",
    )

    run_p = subparsers.add_parser(
        "run",
        help="Execute Python DSL or .mlog on the real Mindustry JVM engine",
        description=(
            "Run a .py or .mlog program on the real Mindustry v8 LExecutor via "
            "the JVM harness, inspecting variables, textBuffer, messages, memory, "
            "and draw commands."
        ),
    )
    run_p.add_argument(
        "input_file",
        help="Input Python DSL (.py) or Mindustry Logic (.mlog) file to execute",
    )
    run_p.add_argument(
        "--ticks",
        type=int,
        default=10,
        help="Maximum simulated Mindustry game ticks to execute (default: 10)",
    )
    run_p.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Maximum executed instructions cap (default: auto from ticks * ipt)",
    )
    run_p.add_argument(
        "--ipt",
        type=int,
        default=None,
        help="Override processor instructions per tick (default: processor native IPT)",
    )
    run_p.add_argument(
        "--processor",
        choices=("micro", "logic", "hyper", "world"),
        default="logic",
        help="Target processor block type (default: logic)",
    )
    run_p.add_argument(
        "--watch-vars",
        dest="watch_vars",
        action="append",
        default=None,
        metavar="VARS",
        help="Comma-separated or repeatable variable names to trace changes across steps/ticks",
    )
    run_p.add_argument(
        "--dump-vars",
        action="store_true",
        help="Print all final user variable values after execution",
    )
    run_p.add_argument(
        "--all-vars",
        action="store_true",
        help="Include compiler internal registers (__tmp*, etc.) when dumping variables",
    )
    run_p.add_argument(
        "--trace",
        action="store_true",
        help="Include step-by-step PC execution trace in JSON output",
    )
    run_p.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format: text (default) or json",
    )
    run_p.add_argument(
        "-o", "--output", dest="output_file", help="Write execution report to output file path"
    )
    run_p.add_argument(
        "-O",
        "--optimize",
        dest="optimize",
        action="store_true",
        help="Compile Python input with IR optimizer enabled",
    )
    run_p.add_argument(
        "--no-functions",
        action="store_true",
        help="Reject 'def' function definitions when compiling Python input",
    )
    run_p.add_argument(
        "--no-fold-constants",
        action="store_true",
        help="Disable compile-time constant folding when compiling Python input",
    )
    run_p.add_argument(
        "--comments-to-print",
        dest="comments_to_print",
        action="store_true",
        help="Convert Python comments into Mindustry 'print' instructions",
    )
    run_p.add_argument(
        "-D",
        "--define",
        dest="defines",
        action="append",
        default=None,
        metavar="KEY=VAL",
        help="Define a compile-time constant when compiling Python input",
    )
    run_p.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="JVM execution timeout in seconds (default: 30.0)",
    )

    schematic_p = subparsers.add_parser(
        "schematic",
        help="Export Python DSL or .mlog as a Mindustry .msch binary or Base64 schematic",
        description=(
            "Build a Mindustry schematic (.msch binary or clipboard-ready Base64) "
            "embedding a processor and auto-laid-out linked blocks."
        ),
    )
    schematic_p.add_argument(
        "input_file",
        nargs="?",
        default=None,
        help="Input Python DSL (.py) or .mlog file, or '-' / omitted for stdin",
    )
    schematic_p.add_argument(
        "-o", "--output", dest="output_file", help="Output .msch binary path (or text file with --base64)"
    )
    schematic_p.add_argument(
        "--base64",
        action="store_true",
        help="Emit clipboard-ready Base64 schematic string instead of binary .msch (default when -o is omitted)",
    )
    schematic_p.add_argument(
        "--processor",
        choices=("micro", "logic", "hyper", "world"),
        default="logic",
        help="Processor block type (default: logic)",
    )
    schematic_p.add_argument(
        "--name",
        default=None,
        help="Schematic name tag (default: input filename stem)",
    )
    schematic_p.add_argument(
        "--description",
        default="",
        help="Optional schematic description tag",
    )
    schematic_p.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=None,
        help="Optional schematic label tag (repeatable)",
    )
    schematic_p.add_argument(
        "--no-links",
        action="store_true",
        help="Do not automatically place inferred linked blocks around the processor",
    )
    schematic_p.add_argument(
        "--link-block",
        dest="link_blocks",
        action="append",
        default=None,
        metavar="LINK=BLOCK",
        help="Override inferred block type for a link name (e.g. --link-block display1=large-logic-display)",
    )
    schematic_p.add_argument(
        "-O",
        "--optimize",
        dest="optimize",
        action="store_true",
        help="Compile Python input with IR optimizer enabled",
    )
    schematic_p.add_argument(
        "--no-functions",
        action="store_true",
        help="Reject 'def' function definitions when compiling Python input",
    )
    schematic_p.add_argument(
        "--no-fold-constants",
        action="store_true",
        help="Disable constant folding when compiling Python input",
    )
    schematic_p.add_argument(
        "--comments-to-print",
        dest="comments_to_print",
        action="store_true",
        help="Convert Python comments to 'print' instructions",
    )
    schematic_p.add_argument(
        "-D",
        "--define",
        dest="defines",
        action="append",
        default=None,
        metavar="KEY=VAL",
        help="Define a compile-time constant when compiling Python input",
    )
    schematic_p.add_argument(
        "--clipboard",
        dest="copy_clipboard",
        action="store_true",
        default=None,
        help="Copy Base64 schematic string to system clipboard",
    )
    schematic_p.add_argument(
        "--no-clipboard",
        dest="copy_clipboard",
        action="store_false",
        help="Disable clipboard copy",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for Python-to-mlog compiler and mlog-to-Python decompiler."""
    parser = _build_cli_parser()

    raw_args = list(sys.argv[1:] if argv is None else argv)

    # When no arguments are provided:
    # If stdin is piped/redirected (not a TTY), default to compiling from stdin
    if not raw_args:
        is_tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()
        if not is_tty:
            raw_args = ["compile", "-"]

    # Backward compatibility:
    # If first argument is not a known subcommand ('compile', 'decompile', '-h', '--help', empty),
    # default to the 'compile' command (e.g. `mlog-py script.py -o script.mlog` or `mlog -`).
    if raw_args and raw_args[0] not in ("compile", "decompile", "analyze", "validate", "check", "run", "schematic", "-h", "--help", "-V", "--version"):
        raw_args = ["compile"] + raw_args

    args = parser.parse_args(raw_args)

    if args.command == "compile":
        return _cli_compile(args)
    elif args.command == "decompile":
        return _cli_decompile(args)
    elif args.command == "analyze":
        return _cli_analyze(args)
    elif args.command == "validate":
        return _cli_validate(args)
    elif args.command == "check":
        return _cli_check(args)
    elif args.command == "run":
        return _cli_run(args)
    elif args.command == "schematic":
        return _cli_schematic(args)
    else:
        parser.print_help(sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

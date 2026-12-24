#!/usr/bin/env python3
"""Reproducible compiler, optimizer, and JVM runtime benchmark suite (Milestone T).

Measures separately for ``optimize=False`` and ``optimize=True``:
- Cold-start vs steady-state Python compilation latency (warmups + repeats + medians)
- Per-stage latency: comments, ast.parse, ASTValidator, ConstantFolder, IR lowering,
  optimizer pipeline, Emitter, MlogValidator
- Optimizer per-pass latency, invocation counts, change counts, CFG & liveness times
- Size metrics: source lines, AST nodes, IR nodes (pre/post), emitted MLOG lines,
  jump count, unique ``__tmpN`` registers (pre/post)
- Peak traced memory allocation (KiB) via ``tracemalloc`` (total, lowering, optimizer)
- Optional Mindustry v160.7 JVM execution steps, ticks, runtime, and semantic parity

Usage:
    python3 tools/benchmark_compiler.py --out before.json
    python3 tools/benchmark_compiler.py --jvm --out before.json
    python3 tools/benchmark_compiler.py --compare before.json after.json
    python3 tools/benchmark_compiler.py --workload large_branchy --repeats 30
"""

from __future__ import annotations

import argparse
import ast
import copy
import dataclasses
import gc
import inspect
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mlog import compile_py
from mlog.comments import transform_comments_to_print
from mlog.compiler import Compiler, fold_constants
from mlog.emitter import Emitter
from mlog.ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet
from mlog.optimizer import (
    FallthroughJumpEliminationPass,
    IROptimizerPipeline,
    JumpThreadingPass,
    PassThroughOptimizer,
    SelfCopyEliminationPass,
    SingleUseTempPropagationPass,
    TempRegisterReusePass,
    _check_safe_layout,
    _is_compiler_temp,
    analyze_liveness,
    build_ir_cfg,
)
from mlog.parser import ASTValidator, ValidatedModuleMetadata, parse_and_validate
from mlog.validator import MlogValidator


@dataclasses.dataclass(frozen=True)
class Workload:
    name: str
    category: str
    size: str  # "small" | "medium" | "large" | "stress"
    source: str
    allow_functions: bool = True
    fold_constants: bool = True
    max_steps: int = 5000
    jvm_enabled: bool = True
    note: str = ""


# ---------------------------------------------------------------------------
# Deterministic workload generators (all valid Mindustry v160.7 programs)
# ---------------------------------------------------------------------------

def _gen_straight_line(n_stmts: int) -> str:
    lines = [
        "from mlog import print, printflush, stop",
        "a = 3",
        "b = 5",
        "c = 7",
        "acc = 0",
    ]
    for i in range(n_stmts):
        v = f"v{i % 6}"
        op_choice = i % 4
        if op_choice == 0:
            lines.append(f"{v} = (a + b) * (c + {i + 1}) - (b ^ a)")
        elif op_choice == 1:
            lines.append(f"{v} = ((a << 2) | (c & 7)) + (b + {i})")
        elif op_choice == 2:
            lines.append(f"{v} = (a + {i + 1}) + (b + {i + 2}) * (c - 1)")
        else:
            lines.append(f"acc = acc + {v}")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_branch_heavy(n_blocks: int) -> str:
    lines = [
        "from mlog import print, stop",
        "x = 13",
        "y = 7",
        "acc = 0",
    ]
    for i in range(n_blocks):
        lines.append(f"if (x + {i}) % 3 == 0:")
        lines.append(f"    acc = acc + (y * 2 + {i})")
        lines.append(f"    x = x + 1")
        lines.append("else:")
        lines.append(f"    if (y + {i}) & 1:")
        lines.append(f"        acc = acc + (x ^ {i + 1})")
        lines.append("    else:")
        lines.append(f"        acc = acc - (x - {i})")
        lines.append(f"    y = y + 1")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_loop_heavy(n_loops: int, iters: int) -> str:
    lines = [
        "from mlog import print, stop",
        "acc = 0",
        "seed = 11",
    ]
    for i in range(n_loops):
        lines.append(f"k{i} = 0")
        lines.append(f"while k{i} < {iters}:")
        lines.append(f"    t = (seed + k{i}) * 3 ^ {i + 5}")
        lines.append(f"    if t % 5 == 0:")
        lines.append(f"        k{i} = k{i} + 1")
        lines.append("        continue")
        lines.append(f"    acc = acc + (t & 31)")
        lines.append(f"    if acc > 10000:")
        lines.append("        break")
        lines.append(f"    k{i} = k{i} + 1")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_func_heavy(n_funcs: int, calls_per_func: int) -> str:
    lines = ["from mlog import print, stop"]
    for i in range(n_funcs):
        lines.append(f"def fn_{i}(p, q):")
        lines.append(f"    r = (p + {i + 1}) * (q + 2) - (p & q)")
        lines.append(f"    if r % 2 == 0:")
        lines.append(f"        return r + {i}")
        lines.append(f"    return r ^ {i + 3}")
    lines.append("acc = 1")
    lines.append("b = 3")
    for c in range(calls_per_func):
        for i in range(n_funcs):
            lines.append(f"acc = fn_{i}(acc, b + {c})")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_array_heavy(n_ops: int, array_len: int) -> str:
    lines = [
        "from mlog import print, read, write, stop",
        "acc = 0",
        "base = 0",
    ]
    for i in range(n_ops):
        idx = i % array_len
        lines.append(f"write(acc + {i + 1}, 'cell1', base + {idx})")
        lines.append(f"v = read('cell1', base + {idx})")
        lines.append(f"acc = (acc + v * 2) & 1023")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_unstructured(n_raw: int) -> str:
    lines = [
        "from mlog import print, raw, set, stop",
        "acc = 0",
        "x = 2",
        "y = 3",
    ]
    for i in range(n_raw):
        m = i % 4
        if m == 0:
            lines.append(f"raw('op add acc acc {i + 1}')")
        elif m == 1:
            lines.append(f"raw('op xor x x y')")
        elif m == 2:
            lines.append(f"set(y, (x + {i}) & 63)")
        else:
            lines.append(f"raw('op add acc acc y')")
    lines.append("raw('set acc acc')")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_temp_heavy(n_exprs: int) -> str:
    lines = [
        "from mlog import print, stop",
        "a = 3",
        "b = 5",
        "c = 7",
        "d = 11",
        "acc = 0",
    ]
    for i in range(n_exprs):
        lines.append(
            f"t{i} = ((a + b) * (c + d) - (a ^ c)) + ((b + {i + 1}) * (d - 2) + (c & 7))"
        )
        lines.append(f"u{i} = t{i}")
        lines.append(f"acc = acc + u{i}")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def _gen_jump_chain(n_stages: int) -> str:
    lines = [
        "from mlog import print, stop",
        "x = 5",
        "acc = 0",
    ]
    for i in range(n_stages):
        lines.append(f"if x > {i}:")
        lines.append(f"    if x > {i + 1}:")
        lines.append("        acc = acc + 1")
        lines.append("    else:")
        lines.append("        pass")
        lines.append("else:")
        lines.append("    pass")
    lines.append("print(acc)")
    lines.append("stop()")
    return "\n".join(lines) + "\n"


def build_workloads() -> List[Workload]:
    return [
        # Straight-line (fold_constants=False stresses optimizer temp propagation too)
        Workload("straight_small", "straight_line", "small", _gen_straight_line(6), fold_constants=False),
        Workload("straight_medium", "straight_line", "medium", _gen_straight_line(30), fold_constants=False),
        Workload("straight_large", "straight_line", "large", _gen_straight_line(95), fold_constants=False),
        # Branch-heavy
        Workload("branch_small", "branch_heavy", "small", _gen_branch_heavy(3)),
        Workload("branch_medium", "branch_heavy", "medium", _gen_branch_heavy(14)),
        Workload("branch_large", "branch_heavy", "large", _gen_branch_heavy(36)),
        # Loop-heavy
        Workload("loop_small", "loop_heavy", "small", _gen_loop_heavy(2, 4)),
        Workload("loop_medium", "loop_heavy", "medium", _gen_loop_heavy(8, 5)),
        Workload("loop_large", "loop_heavy", "large", _gen_loop_heavy(20, 4)),
        # Function-heavy
        Workload("func_small", "function_heavy", "small", _gen_func_heavy(2, 2)),
        Workload("func_medium", "function_heavy", "medium", _gen_func_heavy(6, 3)),
        Workload("func_large", "function_heavy", "large", _gen_func_heavy(12, 4)),
        # Array-heavy (memory cell read/write)
        Workload("array_small", "array_heavy", "small", _gen_array_heavy(6, 8)),
        Workload("array_medium", "array_heavy", "medium", _gen_array_heavy(28, 16)),
        Workload("array_large", "array_heavy", "large", _gen_array_heavy(85, 32)),
        # Unstructured (raw IRRaw barriers -> tests conservative bailouts & barrier handling)
        Workload("unstruct_small", "unstructured", "small", _gen_unstructured(12)),
        Workload("unstruct_medium", "unstructured", "medium", _gen_unstructured(70)),
        Workload("unstruct_large", "unstructured", "large", _gen_unstructured(260)),
        # Optimizer-specific stress workloads
        Workload("stress_temp_heavy", "optimizer_stress", "stress", _gen_temp_heavy(32), fold_constants=False),
        Workload("stress_jump_chains", "optimizer_stress", "stress", _gen_jump_chain(48)),
    ]


# ---------------------------------------------------------------------------
# Helpers & instrumentation
# ---------------------------------------------------------------------------

def _count_ast_nodes(tree: ast.AST) -> int:
    return sum(1 for _ in ast.walk(tree))


def _count_unique_tmps(ir: List[IRNode]) -> int:
    tmps = set()
    for instr in ir:
        it = type(instr)
        if it is IRSet:
            if _is_compiler_temp(instr.to):
                tmps.add(instr.to)
            if _is_compiler_temp(instr.from_):
                tmps.add(instr.from_)
        elif it is IROp:
            for tok in (instr.dest, instr.a, instr.b):
                if _is_compiler_temp(tok):
                    tmps.add(tok)
        elif it is IRJump and instr.cond != "always":
            for tok in (instr.a, instr.b):
                if _is_compiler_temp(tok):
                    tmps.add(tok)
        elif it is IRRaw:
            for tok in instr.args:
                if _is_compiler_temp(tok):
                    tmps.add(tok)
    return len(tmps)


def _count_jumps(ir: List[IRNode]) -> int:
    return sum(1 for instr in ir if type(instr) is IRJump)


def _run_instrumented_pipeline(
    ir_in: List[IRNode], max_iterations: int = 8
) -> Tuple[List[IRNode], Dict[str, Any]]:
    """Run IROptimizerPipeline passes with per-pass timing and invocation counts.

    Mirrors IROptimizerPipeline.optimize() exactly without modifying it.
    """
    pass_stats: Dict[str, Dict[str, Any]] = {}

    def _rec(name: str, dt_ms: float, changed: bool, before_len: int, after_len: int) -> None:
        entry = pass_stats.setdefault(
            name,
            {"invocations": 0, "changed_count": 0, "total_ms": 0.0, "ir_delta": 0},
        )
        entry["invocations"] += 1
        if changed:
            entry["changed_count"] += 1
        entry["total_ms"] += dt_ms
        entry["ir_delta"] += after_len - before_len

    ir = list(ir_in)
    t0 = time.perf_counter()
    is_unsafe, label_names = _check_safe_layout(ir)
    layout_check_ms = (time.perf_counter() - t0) * 1000.0

    if not ir or is_unsafe:
        return ir, {
            "layout_unsafe": is_unsafe,
            "layout_check_ms": layout_check_ms,
            "iterations": 0,
            "passes": pass_stats,
            "cfg_ms": 0.0,
            "liveness_ms": 0.0,
        }

    self_copy1 = SelfCopyEliminationPass()
    single_use = SingleUseTempPropagationPass()
    self_copy2 = SelfCopyEliminationPass()
    jump_thread = JumpThreadingPass()
    fallthrough = FallthroughJumpEliminationPass()
    reg_reuse = TempRegisterReusePass()

    iterations = 0
    need_temp_pass = True
    for _ in range(max_iterations):
        iterations += 1
        c2b = False
        if need_temp_pass:
            b = len(ir)
            t0 = time.perf_counter()
            ir, c1 = self_copy1._optimize_impl(ir, label_names)
            _rec("SelfCopy1", (time.perf_counter() - t0) * 1000.0, c1, b, len(ir))

            b = len(ir)
            t0 = time.perf_counter()
            ir, c2 = single_use._optimize_impl(ir, label_names)
            _rec("SingleUseTempPropagation", (time.perf_counter() - t0) * 1000.0, c2, b, len(ir))

            if c2:
                b = len(ir)
                t0 = time.perf_counter()
                ir, c2b = self_copy2._optimize_impl(ir, label_names)
                _rec("SelfCopy2", (time.perf_counter() - t0) * 1000.0, c2b, b, len(ir))

        b = len(ir)
        t0 = time.perf_counter()
        ir, c3 = jump_thread._optimize_impl(ir)
        _rec("JumpThreading", (time.perf_counter() - t0) * 1000.0, c3, b, len(ir))

        b = len(ir)
        t0 = time.perf_counter()
        ir, c4 = fallthrough._optimize_impl(ir)
        _rec("FallthroughJumpElimination", (time.perf_counter() - t0) * 1000.0, c4, b, len(ir))

        if not (c2b or c3 or c4):
            break
        need_temp_pass = bool(c2b or c4)

    # Measure CFG + liveness separately only when TempRegisterReuse will run them.
    if _count_unique_tmps(ir) > 0:
        t0 = time.perf_counter()
        build_ir_cfg(ir, label_names=label_names)
        cfg_ms = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        analyze_liveness(ir, label_names=label_names)
        liveness_ms = (time.perf_counter() - t0) * 1000.0
    else:
        cfg_ms = 0.0
        liveness_ms = 0.0

    b = len(ir)
    t0 = time.perf_counter()
    ir, c_reg = reg_reuse._optimize_impl(ir, label_names)
    _rec("TempRegisterReuse", (time.perf_counter() - t0) * 1000.0, c_reg, b, len(ir))

    return ir, {
        "layout_unsafe": False,
        "layout_check_ms": layout_check_ms,
        "iterations": iterations,
        "passes": pass_stats,
        "cfg_ms": cfg_ms,
        "liveness_ms": liveness_ms,
    }


def _stats_summary(samples: List[float]) -> Dict[str, float]:
    s = sorted(samples)
    p95_idx = min(len(s) - 1, int(0.95 * len(s)))
    return {
        "median_ms": round(statistics.median(s), 4),
        "min_ms": round(s[0], 4),
        "max_ms": round(s[-1], 4),
        "p95_ms": round(s[p95_idx], 4),
        "stdev_ms": round(statistics.stdev(s), 4) if len(s) > 1 else 0.0,
    }


def _measure_stages(
    wl: Workload, optimize: bool, warmups: int, repeats: int
) -> Dict[str, Any]:
    """Measure each compiler stage independently across warmups + repeats."""
    # Pre-warmed stage timings
    stage_samples: Dict[str, List[float]] = {
        "comments": [],
        "ast_parse": [],
        "ast_validate": [],
        "constant_fold": [],
        "ir_lower": [],
        "optimizer": [],
        "emitter": [],
        "validator": [],
    }
    pass_acc: Dict[str, Dict[str, List[float]]] = {}
    pass_meta: Dict[str, Dict[str, Any]] = {}
    layout_check_samples: List[float] = []
    cfg_samples: List[float] = []
    liveness_samples: List[float] = []
    iterations_val = 0
    layout_unsafe = False

    # Measure total compile_py separately (no per-stage instrumentation overhead)
    total_samples: List[float] = []
    for i in range(warmups + repeats):
        t0 = time.perf_counter()
        res = compile_py(
            wl.source,
            filename=f"{wl.name}.py",
            optimize=optimize,
            validate=True,
            allow_functions=wl.allow_functions,
            fold_constants=wl.fold_constants,
        )
        dt = (time.perf_counter() - t0) * 1000.0
        if i >= warmups:
            total_samples.append(dt)

    # Per-stage breakdown
    ir_pre_opt: List[IRNode] = []
    ir_post_opt: List[IRNode] = []
    ast_node_count = 0
    for i in range(warmups + repeats):
        t0 = time.perf_counter()
        processed, is_c2p = transform_comments_to_print(wl.source, comments_to_print=False)
        t_comments = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        tree = ast.parse(processed, filename=f"{wl.name}.py")
        t_parse = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        validator = ASTValidator(f"{wl.name}.py", allow_functions=wl.allow_functions)
        validator.visit(tree)
        tree.constant_registry = validator.constant_registry
        tree._validated_module_meta = ValidatedModuleMetadata(
            constant_registry=validator.constant_registry,
            beta_array_symbols=validator.beta_array_symbols,
            beta_local_array_symbols=validator.beta_local_array_symbols,
            beta_block_array_symbols=validator.beta_block_array_symbols,
            legacy_array_symbols=validator.legacy_array_symbols,
            beta_module_aliases=validator.beta_module_aliases,
            content_module_aliases=validator.content_module_aliases,
            content_collection_aliases=validator.content_collection_aliases,
        )
        t_validate_ast = (time.perf_counter() - t0) * 1000.0

        if wl.fold_constants:
            t0 = time.perf_counter()
            folded_tree = fold_constants(tree)
            t_fold = (time.perf_counter() - t0) * 1000.0
            folded_tree.constant_registry = tree.constant_registry
            folded_tree._validated_module_meta = tree._validated_module_meta
        else:
            t_fold = 0.0
            folded_tree = tree

        compiler = Compiler(
            f"{wl.name}.py",
            allow_functions=wl.allow_functions,
            fold_constants=False,
            comments_to_print=is_c2p,
        )
        t0 = time.perf_counter()
        ir = compiler.compile(folded_tree)
        t_lower = (time.perf_counter() - t0) * 1000.0

        if i == 0:
            ast_node_count = _count_ast_nodes(tree)
            ir_pre_opt = list(ir)

        if optimize:
            t0 = time.perf_counter()
            opt_ir = IROptimizerPipeline().optimize(ir)
            t_opt = (time.perf_counter() - t0) * 1000.0

            _, p_info = _run_instrumented_pipeline(ir)
            if i >= warmups:
                layout_check_samples.append(p_info["layout_check_ms"])
                cfg_samples.append(p_info["cfg_ms"])
                liveness_samples.append(p_info["liveness_ms"])
                iterations_val = p_info["iterations"]
                layout_unsafe = p_info["layout_unsafe"]
                for pname, pdata in p_info["passes"].items():
                    pass_acc.setdefault(pname, {"ms": []})["ms"].append(pdata["total_ms"])
                    pass_meta[pname] = {
                        "invocations": pdata["invocations"],
                        "changed_count": pdata["changed_count"],
                        "ir_delta": pdata["ir_delta"],
                    }
        else:
            t0 = time.perf_counter()
            opt_ir = PassThroughOptimizer().optimize(ir)
            t_opt = (time.perf_counter() - t0) * 1000.0

        if i == 0:
            ir_post_opt = list(opt_ir)

        t0 = time.perf_counter()
        emitter = Emitter(opt_ir)
        mlog_text, label_table = emitter.emit()
        t_emit = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        if mlog_text.strip():
            MlogValidator.validate_ir(opt_ir, label_table)
        t_val = (time.perf_counter() - t0) * 1000.0

        if i >= warmups:
            stage_samples["comments"].append(t_comments)
            stage_samples["ast_parse"].append(t_parse)
            stage_samples["ast_validate"].append(t_validate_ast)
            stage_samples["constant_fold"].append(t_fold)
            stage_samples["ir_lower"].append(t_lower)
            stage_samples["optimizer"].append(t_opt)
            stage_samples["emitter"].append(t_emit)
            stage_samples["validator"].append(t_val)

    # Peak memory allocation (measured separately so tracemalloc does not skew latency)
    gc.collect()
    tracemalloc.start()
    compile_py(
        wl.source,
        filename=f"{wl.name}.py",
        optimize=optimize,
        validate=True,
        allow_functions=wl.allow_functions,
        fold_constants=wl.fold_constants,
    )
    _, peak_total = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    tree_mem = parse_and_validate(wl.source, f"{wl.name}.py", allow_functions=wl.allow_functions)
    gc.collect()
    tracemalloc.start()
    Compiler(
        f"{wl.name}.py",
        allow_functions=wl.allow_functions,
        fold_constants=wl.fold_constants,
    ).compile(tree_mem)
    _, peak_lower = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    if optimize:
        gc.collect()
        tracemalloc.start()
        IROptimizerPipeline().optimize(ir_pre_opt)
        _, peak_opt = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    else:
        peak_opt = 0

    emitted_lines = len([ln for ln in res.mlog.splitlines() if ln.strip()])
    passes_summary: Dict[str, Any] = {}
    for pname, m in pass_meta.items():
        passes_summary[pname] = {
            **m,
            "median_ms": round(statistics.median(pass_acc[pname]["ms"]), 4),
        }

    # Determinism & idempotence checks
    res2 = compile_py(
        wl.source,
        filename=f"{wl.name}.py",
        optimize=optimize,
        validate=True,
        allow_functions=wl.allow_functions,
        fold_constants=wl.fold_constants,
    )
    deterministic = res.mlog == res2.mlog
    idempotent = True
    if optimize:
        ir_opt_twice = IROptimizerPipeline().optimize(res.ir)
        idempotent = ir_opt_twice == res.ir

    return {
        "total": _stats_summary(total_samples),
        "stages_median_ms": {
            k: round(statistics.median(v), 4) for k, v in stage_samples.items()
        },
        "optimizer_detail": {
            "layout_unsafe": layout_unsafe,
            "layout_check_ms": round(statistics.median(layout_check_samples), 4) if layout_check_samples else 0.0,
            "iterations": iterations_val,
            "cfg_median_ms": round(statistics.median(cfg_samples), 4) if cfg_samples else 0.0,
            "liveness_median_ms": round(statistics.median(liveness_samples), 4) if liveness_samples else 0.0,
            "passes": passes_summary,
        },
        "memory_peak_kib": {
            "total": round(peak_total / 1024.0, 2),
            "lower": round(peak_lower / 1024.0, 2),
            "optimizer": round(peak_opt / 1024.0, 2),
        },
        "metrics": {
            "source_lines": len(wl.source.splitlines()),
            "ast_nodes": ast_node_count,
            "ir_nodes_pre_opt": len(ir_pre_opt),
            "ir_nodes_post_opt": len(ir_post_opt),
            "emitted_lines": emitted_lines,
            "jump_count": _count_jumps(ir_post_opt),
            "unique_tmps_pre_opt": _count_unique_tmps(ir_pre_opt),
            "unique_tmps_post_opt": _count_unique_tmps(ir_post_opt),
        },
        "checks": {
            "deterministic": deterministic,
            "idempotent": idempotent,
        },
        "mlog": res.mlog,
    }


def _measure_cold_start(wl: Workload) -> Dict[str, float]:
    """Measure fresh-process cold-start latency for optimize=False and optimize=True."""
    script = (
        "import json, sys, time\n"
        "from mlog import compile_py\n"
        "src = sys.stdin.read()\n"
        "opt = sys.argv[1] == '1'\n"
        "allow_fn = sys.argv[2] == '1'\n"
        "fold = sys.argv[3] == '1'\n"
        "t0 = time.perf_counter()\n"
        "compile_py(src, optimize=opt, validate=True, allow_functions=allow_fn, fold_constants=fold)\n"
        "print(round((time.perf_counter() - t0) * 1000.0, 4))\n"
    )
    out: Dict[str, float] = {}
    for label, flag in (("opt_false_ms", "0"), ("opt_true_ms", "1")):
        p = subprocess.run(
            [sys.executable, "-c", script, flag, "1" if wl.allow_functions else "0", "1" if wl.fold_constants else "0"],
            input=wl.source,
            text=True,
            capture_output=True,
            check=True,
        )
        out[label] = float(p.stdout.strip())
    return out


def _measure_jvm(
    wl: Workload, base_mlog: str, opt_mlog: str, warmups: int, repeats: int
) -> Dict[str, Any]:
    from mlog.mindustry_validator import run_with_mindustry

    def _run_one(mlog_text: str) -> Tuple[Dict[str, Any], Any]:
        times: List[float] = []
        last_res = None
        for i in range(warmups + repeats):
            t0 = time.perf_counter()
            r = run_with_mindustry(mlog_text, max_steps=wl.max_steps)
            dt = (time.perf_counter() - t0) * 1000.0
            last_res = r
            if not r.success:
                raise AssertionError(f"JVM run failed for {wl.name}: {r.message}")
            if i >= warmups:
                times.append(dt)
        steps = None
        if isinstance(last_res.message, str) and last_res.message.startswith("RUN_OK:"):
            try:
                steps = int(last_res.message.split(":", 1)[1])
            except ValueError:
                steps = None
        return (
            {
                "runtime": _stats_summary(times),
                "steps": steps,
                "ticks": getattr(last_res, "ticks", None),
                "halted": getattr(last_res, "halted", None),
            },
            last_res,
        )

    base_info, base_res = _run_one(base_mlog)
    opt_info, opt_res = _run_one(opt_mlog)

    def _norm_vars(v: Dict[str, Any]) -> Dict[str, Any]:
        return {
            k: val
            for k, val in v.items()
            if not (k.startswith("__") or k.startswith("___") or k.startswith("tmp_val_") or k.startswith("@"))
        }

    equiv = (
        _norm_vars(base_res.vars) == _norm_vars(opt_res.vars)
        and getattr(base_res, "memory", None) == getattr(opt_res, "memory", None)
        and getattr(base_res, "text_buffer", None) == getattr(opt_res, "text_buffer", None)
        and getattr(base_res, "halted", None) == getattr(opt_res, "halted", None)
    )
    return {
        "opt_false": base_info,
        "opt_true": opt_info,
        "equivalent": equiv,
    }


def _default_optimize_is_false() -> bool:
    sig = inspect.signature(compile_py)
    return sig.parameters["optimize"].default is False


def _environment_info() -> Dict[str, Any]:
    git_rev = "unknown"
    try:
        git_rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:
        pass
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "git_head": git_rev,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def run_benchmark(args: argparse.Namespace) -> Dict[str, Any]:
    workloads = build_workloads()
    if args.workload:
        wanted = set(args.workload)
        workloads = [w for w in workloads if w.name in wanted]
        if not workloads:
            raise SystemExit(f"No matching workloads for: {args.workload}")

    assert _default_optimize_is_false(), "compile_py default optimize must remain False"

    # Measure JVM cold-start once separately if --jvm is enabled.
    jvm_cold_ms: Optional[float] = None
    if args.jvm:
        from mlog.mindustry_validator import run_with_mindustry
        t0 = time.perf_counter()
        warm = run_with_mindustry("stop\n", max_steps=10)
        jvm_cold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not warm.success:
            raise RuntimeError(f"JVM warmup failed: {warm.message}")

    # Measure fresh-process cold-start for one representative workload if requested.
    cold_starts: Dict[str, Dict[str, float]] = {}
    if args.cold_start:
        for wl in workloads:
            if wl.size in ("small", "large", "stress"):
                cold_starts[wl.name] = _measure_cold_start(wl)

    results: Dict[str, Any] = {}
    for wl in workloads:
        base = _measure_stages(wl, optimize=False, warmups=args.warmups, repeats=args.repeats)
        opt = _measure_stages(wl, optimize=True, warmups=args.warmups, repeats=args.repeats)

        base_mlog = base.pop("mlog")
        opt_mlog = opt.pop("mlog")

        entry: Dict[str, Any] = {
            "category": wl.category,
            "size": wl.size,
            "fold_constants": wl.fold_constants,
            "allow_functions": wl.allow_functions,
            "opt_false": base,
            "opt_true": opt,
        }
        if wl.name in cold_starts:
            entry["cold_start"] = cold_starts[wl.name]
        if args.jvm and wl.jvm_enabled:
            entry["jvm"] = _measure_jvm(wl, base_mlog, opt_mlog, args.jvm_warmups, args.jvm_repeats)
        results[wl.name] = entry

        b_ms = base["total"]["median_ms"]
        o_ms = opt["total"]["median_ms"]
        b_ln = base["metrics"]["emitted_lines"]
        o_ln = opt["metrics"]["emitted_lines"]
        jvm_s = ""
        if "jvm" in entry:
            jv = entry["jvm"]
            jvm_s = (
                f" | jvm={jv['opt_false']['steps']}->{jv['opt_true']['steps']} steps "
                f"({jv['opt_false']['runtime']['median_ms']:.1f}->{jv['opt_true']['runtime']['median_ms']:.1f}ms, "
                f"eq={jv['equivalent']})"
            )
        print(
            f"{wl.name:20s} | F={b_ms:6.2f}ms T={o_ms:6.2f}ms "
            f"| lines={b_ln:3d}->{o_ln:3d} | opt={opt['stages_median_ms']['optimizer']:5.2f}ms "
            f"| memT={opt['memory_peak_kib']['total']:6.1f}KiB{jvm_s}"
        )

    payload = {
        "schema_version": 1,
        "environment": _environment_info(),
        "protocol": {
            "warmups": args.warmups,
            "repeats": args.repeats,
            "jvm_enabled": args.jvm,
            "jvm_warmups": args.jvm_warmups if args.jvm else 0,
            "jvm_repeats": args.jvm_repeats if args.jvm else 0,
            "jvm_cold_start_ms": jvm_cold_ms,
        },
        "default_optimize_is_false": True,
        "workloads": results,
    }
    return payload


def compare_reports(before_path: str, after_path: str, latency_threshold_pct: float, min_ms: float) -> int:
    with open(before_path, "r", encoding="utf-8") as f:
        before = json.load(f)
    with open(after_path, "r", encoding="utf-8") as f:
        after = json.load(f)

    b_wls = before["workloads"]
    a_wls = after["workloads"]
    common = [k for k in b_wls if k in a_wls]

    print(
        f"Comparing {before_path} ({before['environment']['git_head']}) -> "
        f"{after_path} ({after['environment']['git_head']})"
    )
    print(
        f"Threshold: >+{latency_threshold_pct:.1f}% latency regression (for workloads >= {min_ms:.2f} ms), "
        f"any line-count increase, or any check/JVM failure.\n"
    )
    print(
        f"{'Workload':20s} | {'Tot(F) ms':>17s} | {'Tot(T) ms':>17s} | {'Opt ms':>17s} | "
        f"{'Lines(T)':>9s} | {'Mem(T) KiB':>17s} | {'Status':>8s}"
    )
    print("-" * 118)

    regressions: List[str] = []
    for name in common:
        bw, aw = b_wls[name], a_wls[name]

        def _fmt(bv: float, av: float) -> Tuple[str, float]:
            pct = ((av - bv) / bv * 100.0) if bv > 0 else 0.0
            return f"{bv:6.2f}->{av:6.2f}({pct:+4.0f}%)", pct

        sf, pf = _fmt(bw["opt_false"]["total"]["median_ms"], aw["opt_false"]["total"]["median_ms"])
        st, pt = _fmt(bw["opt_true"]["total"]["median_ms"], aw["opt_true"]["total"]["median_ms"])
        so, po = _fmt(
            bw["opt_true"]["stages_median_ms"]["optimizer"],
            aw["opt_true"]["stages_median_ms"]["optimizer"],
        )
        sm, _ = _fmt(
            bw["opt_true"]["memory_peak_kib"]["total"],
            aw["opt_true"]["memory_peak_kib"]["total"],
        )
        bl = bw["opt_true"]["metrics"]["emitted_lines"]
        al = aw["opt_true"]["metrics"]["emitted_lines"]

        status = "OK"
        for mode in ("opt_false", "opt_true"):
            chk = aw[mode]["checks"]
            if not (chk["deterministic"] and chk["idempotent"]):
                status = "FAIL"
                regressions.append(f"{name} ({mode}): failed determinism/idempotence check")
        if "jvm" in aw and not aw["jvm"]["equivalent"]:
            status = "FAIL"
            regressions.append(f"{name}: JVM semantic divergence")
        if al > bl:
            status = "REG"
            regressions.append(f"{name}: emitted_lines increased {bl} -> {al}")
        if bw["opt_false"]["total"]["median_ms"] >= min_ms and pf > latency_threshold_pct:
            status = "REG"
            regressions.append(f"{name}: Tot(F) regressed {pf:+.1f}%")
        if bw["opt_true"]["total"]["median_ms"] >= min_ms and pt > latency_threshold_pct:
            status = "REG"
            regressions.append(f"{name}: Tot(T) regressed {pt:+.1f}%")
        if bw["opt_true"]["stages_median_ms"]["optimizer"] >= min_ms and po > latency_threshold_pct:
            status = "REG"
            regressions.append(f"{name}: Opt regressed {po:+.1f}%")

        print(f"{name:20s} | {sf:>17s} | {st:>17s} | {so:>17s} | {bl:4d}->{al:4d} | {sm:>17s} | {status:>8s}")

    if regressions:
        print("\nFlagged regressions / failures:")
        for r in regressions:
            print(f"  - {r}")
        return 1
    print("\nNo regressions exceeding thresholds.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="mlog-py compiler & optimizer benchmark suite")
    parser.add_argument("--out", help="Write JSON benchmark report to this path")
    parser.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="Compare two JSON reports")
    parser.add_argument("--workload", action="append", help="Restrict run to specific workload name(s)")
    parser.add_argument("--warmups", type=int, default=5, help="Host warmup iterations (default: 5)")
    parser.add_argument("--repeats", type=int, default=25, help="Host timed iterations (default: 25)")
    parser.add_argument("--jvm", action="store_true", help="Also measure Mindustry JVM steps and runtime")
    parser.add_argument("--jvm-warmups", type=int, default=1, help="JVM warmup iterations (default: 1)")
    parser.add_argument("--jvm-repeats", type=int, default=5, help="JVM timed iterations (default: 5)")
    parser.add_argument("--cold-start", action="store_true", help="Measure subprocess cold-start compile latency")
    parser.add_argument("--threshold-pct", type=float, default=10.0, help="Latency regression threshold %% (default: 10)")
    parser.add_argument("--min-ms", type=float, default=0.5, help="Ignore tiny workloads below this ms (default: 0.5)")
    args = parser.parse_args()

    if args.compare:
        return compare_reports(args.compare[0], args.compare[1], args.threshold_pct, args.min_ms)

    payload = run_benchmark(args)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        print(f"\nSaved JSON report to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

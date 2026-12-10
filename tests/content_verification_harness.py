"""Independent verification harness for static Content Analysis & Validation.

Provides:
- Canonical normalization of ProjectContentReport, ProjectValidationReport,
  CallGraph, ProjectDependencyGraph, and AnalysisTrace (stripping unstable
  cache/timing metadata while preserving every semantic & provenance field).
- Multi-backend differential equivalence runner (uncached vs memory vs JSON vs
  SQLite + persistent reload).
- Provenance DAG integrity & structural-sharing auditor.
- Deterministic seeded project generator, mutator, and shrinker for property
  testing without external dependencies.
"""

from __future__ import annotations

import random
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    CallGraph,
    ContentInferenceRecord,
    ExplanationStep,
    InferenceStatus,
    ProjectContentReport,
    ProjectValidationReport,
    ProvenanceKind,
    analyze_project,
    build_analysis_trace,
    explain_diagnostic,
    explain_inference,
    validate_project,
)


def normalize_call_graph(cg: Optional[CallGraph]) -> Optional[Dict[str, Any]]:
    """Normalize a CallGraph into a deterministic JSON-comparable dict."""
    if cg is None:
        return None
    return {
        "functions": list(cg.functions),
        "modules": sorted(cg.modules),
        "sccs": [list(s) for s in cg.sccs],
        "recursive_functions": list(cg.recursive_functions),
        "edges": sorted(
            (
                e.caller,
                e.callee,
                e.line,
                e.resolved,
                e.caller_module,
                e.callee_module,
                e.kind,
                e.reason,
            )
            for e in cg.edges
        ),
        "import_edges": sorted(
            (
                e.caller,
                e.callee,
                e.line,
                e.resolved,
                e.caller_module,
                e.callee_module,
                e.kind,
                e.reason,
            )
            for e in cg.import_edges
        ),
    }


def _normalize_step_dag(step: Optional[ExplanationStep]) -> Optional[Dict[str, Any]]:
    """Normalize an ExplanationStep DAG preserving exact parent-child topology."""
    if step is None:
        return None
    return {
        "kind": step.kind.value,
        "location": step.location.to_dict(),
        "expression": step.expression,
        "detail": step.detail,
        "output": step.output,
        "reason_code": step.reason_code,
        "inputs": [_normalize_step_dag(inp) for inp in step.inputs],
        "candidate_sources": [
            [cand, _normalize_step_dag(cstep)] for cand, cstep in step.candidate_sources
        ],
    }


def normalize_analysis_report(
    report: ProjectContentReport,
    *,
    include_provenance_dag: bool = True,
) -> Dict[str, Any]:
    """Extract all semantically meaningful fields from ProjectContentReport."""
    payload = report.to_dict(include_explanations=True, include_cache_stats=False)
    payload["call_graph"] = normalize_call_graph(report.call_graph)
    if include_provenance_dag:
        payload["provenance_dags"] = {
            rel: [
                {
                    "expression": rec.expression,
                    "status": rec.status.value,
                    "location": rec.location.to_dict(),
                    "reason": rec.reason,
                    "dag": _normalize_step_dag(rec.provenance),
                }
                for rec in frep.inference_records
            ]
            for rel, frep in sorted(report.file_reports.items())
        }
    return payload


def normalize_validation_report(
    report: ProjectValidationReport,
    *,
    include_provenance_dag: bool = True,
) -> Dict[str, Any]:
    """Extract all semantically meaningful fields from ProjectValidationReport."""
    payload = report.to_dict(include_explanations=True, include_cache_stats=False)
    payload["analysis"] = normalize_analysis_report(
        report.project_report,
        include_provenance_dag=include_provenance_dag,
    )
    payload["trace"] = build_analysis_trace(report).to_dict()
    payload["linked_diagnostic_inferences"] = [
        {
            "code": d.code,
            "file": d.file,
            "line": d.line,
            "column": d.column,
            "related": list(d.related_contents),
            "linked_count": len(d.inference_records),
            "linked_exprs": [
                (r.expression, r.status.value, r.resolved.name if r.resolved else None)
                for r in d.inference_records
            ],
        }
        for d in report.diagnostics
    ]
    return payload


def sync_project_files(root: Path, files: Dict[str, str]) -> None:
    """Synchronize *root* on disk to match *files* exactly (supporting deletes/renames)."""
    root.mkdir(parents=True, exist_ok=True)
    for existing in list(root.rglob("*")):
        if existing.is_file():
            rel = existing.relative_to(root).as_posix()
            if rel.startswith(".mlog_cache"):
                continue
            if rel not in files:
                existing.unlink()
    # Prune empty directories (except cache)
    for d in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if d.is_dir() and not d.name.startswith(".mlog_cache"):
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
    for rel, text in files.items():
        fpath = root / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(text, encoding="utf-8")


def verify_differential_step(
    root: Path,
    options: AnalysisOptions,
    *,
    mem_cache: AnalysisCache,
    json_cache_dir: Path,
    sqlite_cache_dir: Path,
    json_cache: Optional[AnalysisCache] = None,
    sqlite_cache: Optional[AnalysisCache] = None,
) -> Tuple[ProjectContentReport, ProjectValidationReport]:
    """Compare uncached full analysis/validation against memory, JSON, and SQLite caches."""
    full_a = analyze_project(root, options=options)
    full_a2 = analyze_project(root, options=options)
    norm_full_a = normalize_analysis_report(full_a)
    if norm_full_a != normalize_analysis_report(full_a2):
        raise AssertionError("Non-deterministic ProjectContentReport on consecutive uncached runs")

    full_v = validate_project(root, options=options)
    full_v2 = validate_project(root, options=options)
    norm_full_v = normalize_validation_report(full_v)
    if norm_full_v != normalize_validation_report(full_v2):
        raise AssertionError("Non-deterministic ProjectValidationReport on consecutive uncached runs")

    jc = json_cache or AnalysisCache(
        CacheOptions(persist=True, cache_dir=json_cache_dir, backend="json")
    )
    sc = sqlite_cache or AnalysisCache(
        CacheOptions(persist=True, cache_dir=sqlite_cache_dir, backend="sqlite")
    )

    for label, cobj in (("memory", mem_cache), ("json", jc), ("sqlite", sc)):
        inc_a = analyze_project(root, options=options, cache=cobj)
        norm_inc_a = normalize_analysis_report(inc_a)
        if norm_inc_a != norm_full_a:
            raise AssertionError(f"Differential analysis mismatch for {label} cache")

        inc_v = validate_project(root, options=options, cache=cobj)
        norm_inc_v = normalize_validation_report(inc_v)
        if norm_inc_v != norm_full_v:
            raise AssertionError(f"Differential validation mismatch for {label} cache")

    # Persistent reload in fresh AnalysisCache instances must also hit & match
    jc_reload = AnalysisCache(CacheOptions(persist=True, cache_dir=json_cache_dir, backend="json"))
    sc_reload = AnalysisCache(CacheOptions(persist=True, cache_dir=sqlite_cache_dir, backend="sqlite"))
    for label, cobj in (("json_reload", jc_reload), ("sqlite_reload", sc_reload)):
        rel_v = validate_project(root, options=options, cache=cobj)
        if normalize_validation_report(rel_v) != norm_full_v:
            raise AssertionError(f"Persistent reload validation mismatch for {label}")

    return full_a, full_v


def verify_provenance_dag_integrity(report: ProjectContentReport) -> None:
    """Audit provenance DAG acyclicity, origin presence, and explanation determinism."""
    for rel, frep in sorted(report.file_reports.items()):
        for rec in frep.inference_records:
            prov = rec.provenance
            if prov is None:
                continue
            # 1. Iterative cycle check & depth/node inspection
            visiting: Set[int] = set()
            visited: Set[int] = set()
            stack: List[Tuple[ExplanationStep, int]] = [(prov, 0)]
            leaves: List[ExplanationStep] = []
            while stack:
                node, state = stack.pop()
                nid = id(node)
                if state == 1:
                    visiting.discard(nid)
                    visited.add(nid)
                    continue
                if nid in visited:
                    continue
                if nid in visiting:
                    raise AssertionError(f"Cycle detected in provenance DAG at {rel}:{rec.location.line}")
                visiting.add(nid)
                stack.append((node, 1))
                if not node.inputs and not node.candidate_sources:
                    leaves.append(node)
                for inp in node.inputs:
                    stack.append((inp, 0))
                for _cand, cstep in node.candidate_sources:
                    stack.append((cstep, 0))

            if not leaves:
                raise AssertionError(f"Provenance DAG has no leaf origin at {rel}:{rec.location.line}")

            # 2. Every explanation output must be deterministic across repeated calls
            exp1 = explain_inference(rec)
            exp2 = explain_inference(rec)
            if exp1.to_dict() != exp2.to_dict() or exp1.to_markdown() != exp2.to_markdown():
                raise AssertionError(f"Non-deterministic explain_inference at {rel}:{rec.location.line}")
            if not exp1.steps:
                raise AssertionError(f"Empty explanation steps at {rel}:{rec.location.line}")

            # 3. Resolved inferences must trace back to a valid origin kind (or lookup/literal)
            if rec.status == InferenceStatus.RESOLVED:
                if rec.resolved is None:
                    raise AssertionError(f"RESOLVED record missing ContentDef at {rel}:{rec.location.line}")
                valid_origin_kinds = {
                    ProvenanceKind.DIRECT_REFERENCE,
                    ProvenanceKind.ENUM_REFERENCE,
                    ProvenanceKind.TOKEN_LITERAL,
                    ProvenanceKind.SCALAR_LITERAL,
                    ProvenanceKind.LOOKUP,
                    ProvenanceKind.MLOG_LOOKUP,
                    ProvenanceKind.MLOG_SET,
                }
                if not any(step.kind in valid_origin_kinds for step in exp1.steps):
                    raise AssertionError(
                        f"RESOLVED inference lacks concrete origin step in {[s.kind for s in exp1.steps]}"
                    )


# ---------------------------------------------------------------------------
# Deterministic seeded project generator, mutator, and shrinker
# ---------------------------------------------------------------------------

_BLOCKS = ("duo", "scatter", "cyclone", "ripple", "salvo", "lancer")
_ITEMS = ("copper", "lead", "coal", "silicon")


def generate_random_project(
    rng: random.Random,
    *,
    n_modules: int = 5,
    include_cycles: bool = True,
) -> Dict[str, str]:
    """Generate a deterministic synthetic multi-module Python DSL project."""
    files: Dict[str, str] = {}
    mod_names: List[str] = []
    for i in range(n_modules):
        if i > 0 and rng.random() < 0.4:
            pkg = f"pkg{i % 2}"
            files.setdefault(f"{pkg}/__init__.py", "")
            mod_names.append(f"{pkg}.m{i}")
        else:
            mod_names.append(f"m{i}")

    for idx, mod in enumerate(mod_names):
        rel = mod.replace(".", "/") + ".py"
        lines: List[str] = [
            "from typing import TYPE_CHECKING",
            "from mlog import content, ucontrol, ubind, status",
        ]
        imported_fns: List[str] = []
        imported_consts: List[str] = []
        for j in range(idx):
            if rng.random() < 0.55:
                other = mod_names[j]
                if rng.random() < 0.5:
                    af = f"fn_{j}_{idx}"
                    ac = f"C_{j}_{idx}"
                    lines.append(f"from {other} import fn_{j} as {af}, CONST_{j} as {ac}")
                    imported_fns.append(af)
                    imported_consts.append(ac)
                else:
                    lines.append(f"import {other} as mod_{j}")
                    imported_fns.append(f"mod_{j}.fn_{j}")
                    imported_consts.append(f"mod_{j}.CONST_{j}")

        if include_cycles and idx == n_modules - 1 and n_modules >= 3 and rng.random() < 0.35:
            # Optional mutual cycle with m0
            lines.append("from m0 import fn_0 as cyc_0")
        if rng.random() < 0.2:
            lines.append("from missing_ghost import ghost_fn")
        if rng.random() < 0.2:
            lines.append("if TYPE_CHECKING:")
            lines.append("    from m0 import fn_0 as tc_only_fn")

        if rng.random() < 0.55:
            lines.append(f"CONST_{idx} = content.blocks.{rng.choice(_BLOCKS)}")
        else:
            lines.append(f"CONST_{idx} = content.items.{rng.choice(_ITEMS)}")

        if rng.random() < 0.3:
            lines.append(f"__all__ = ['fn_{idx}', 'CONST_{idx}']")

        lines.append(f"def fn_{idx}(x, flag=True):")
        pattern = rng.randint(0, 6)
        if pattern == 0:
            lines.append("    ucontrol.build(0, 0, x, 0, 0)")
            lines.append("    return x")
        elif pattern == 1:
            lines.append("    if flag:")
            lines.append("        return x")
            lines.append(f"    return content.blocks.{rng.choice(_BLOCKS)}")
        elif pattern == 2 and imported_fns:
            lines.append(f"    return {rng.choice(imported_fns)}(x)")
        elif pattern == 3:
            lines.append("    try:")
            lines.append(f"        y = content.blocks.{rng.choice(_BLOCKS)}")
            lines.append("        return y")
            lines.append("    except Exception:")
            lines.append(f"        return content.items.{rng.choice(_ITEMS)}")
        elif pattern == 4:
            lines.append("    if dyn_flag:")
            lines.append("        z = x")
            lines.append("    return z")
        elif pattern == 5:
            lines.append("    if flag:")
            lines.append("        return x")
            lines.append("    return dyn_unknown")
        else:
            lines.append(f"    return CONST_{idx}")

        if imported_fns and rng.random() < 0.7:
            callee = rng.choice(imported_fns)
            if rng.random() < 0.45:
                arg = f"content.blocks.{rng.choice(_BLOCKS)}"
            elif rng.random() < 0.5:
                arg = f"content.items.{rng.choice(_ITEMS)}"
            else:
                arg = "dyn_arg"
            lines.append(f"res_{idx} = {callee}({arg})")
            lines.append(f"ucontrol.build(0, 0, res_{idx}, 0, 0)")

        if rng.random() < 0.4:
            lines.append(f"fn_{idx}(CONST_{idx})")

        files[rel] = "\n".join(lines) + "\n"

    for k in list(files.keys()):
        if k.endswith("/__init__.py"):
            pkg = k.split("/")[0]
            subs = [m.split(".")[1] for m in mod_names if m.startswith(pkg + ".")]
            if subs and rng.random() < 0.5:
                files[k] = f"from .{subs[0]} import *\n"

    return files


def mutate_random_project(rng: random.Random, files: Dict[str, str]) -> Dict[str, str]:
    """Apply a random structural or content mutation to a generated project."""
    out = dict(files)
    py_keys = [k for k in sorted(out) if k.endswith(".py") and not k.endswith("__init__.py")]
    if not py_keys:
        return out
    op = rng.choice(
        ["edit_block", "add_mod", "delete_mod", "rename_mod", "toggle_collision", "toggle_init", "toggle_missing"]
    )
    if op == "edit_block":
        k = rng.choice(py_keys)
        b1, b2 = rng.sample(_BLOCKS, 2)
        if b1 in out[k]:
            out[k] = out[k].replace(b1, b2, 1)
        else:
            out[k] += f"\nucontrol.build(0, 0, content.blocks.{b1}, 0, 0)\n"
    elif op == "add_mod":
        idx = rng.randint(10, 99)
        out[f"added_{idx}.py"] = (
            f"from mlog import content, ucontrol\n"
            f"ucontrol.build(0, 0, content.blocks.{rng.choice(_BLOCKS)}, 0, 0)\n"
        )
    elif op == "delete_mod" and len(py_keys) > 2:
        del out[rng.choice(py_keys)]
    elif op == "rename_mod":
        k = rng.choice(py_keys)
        new_k = f"renamed_{rng.randint(1, 99)}.py"
        if new_k not in out:
            out[new_k] = out.pop(k)
    elif op == "toggle_collision":
        pkgs = sorted({k.split("/")[0] for k in out if k.endswith("/__init__.py")})
        if pkgs:
            col = f"{rng.choice(pkgs)}.py"
            if col in out:
                del out[col]
            else:
                out[col] = "def collide(): return 1\n"
    elif op == "toggle_init":
        inits = sorted(k for k in out if k.endswith("/__init__.py"))
        if inits:
            k = rng.choice(inits)
            out[k] = "" if out[k] else "__all__ = []\n"
    elif op == "toggle_missing":
        if "missing_ghost.py" in out:
            del out["missing_ghost.py"]
        else:
            out["missing_ghost.py"] = (
                f"from mlog import content\n"
                f"def ghost_fn():\n    return content.blocks.{rng.choice(_BLOCKS)}\n"
            )
    return out


def shrink_failing_project(
    files: Dict[str, str],
    predicate: Callable[[Dict[str, str]], bool],
) -> Dict[str, str]:
    """Delta-debugging shrinker: minimize files & lines while preserving failure predicate."""
    current = dict(files)
    # 1. Remove unnecessary files
    for fname in sorted(list(current.keys())):
        if len(current) <= 1:
            break
        trial = {k: v for k, v in current.items() if k != fname}
        if predicate(trial):
            current = trial

    # 2. Remove unnecessary lines in each remaining file
    for fname in sorted(list(current.keys())):
        lines = current[fname].splitlines()
        changed = True
        while changed and len(lines) > 1:
            changed = False
            for idx in range(len(lines) - 1, -1, -1):
                trial_lines = lines[:idx] + lines[idx + 1 :]
                trial = dict(current)
                trial[fname] = "\n".join(trial_lines) + "\n"
                try:
                    import ast
                    ast.parse(trial[fname])
                except SyntaxError:
                    continue
                if predicate(trial):
                    lines = trial_lines
                    current = trial
                    changed = True
    return current

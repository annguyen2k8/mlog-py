"""Flow-sensitive static dataflow engine and causal provenance DAG for Mindustry content.

This module performs pure-AST / pure-IR static analysis without executing,
evaluating, or importing analyzed Python code. It tracks direct content
assignments, alias chains, reassignments respecting lexical order and scope,
static literal tuples/lists/dicts, deterministic integer/string lookups, and
lightweight immutable provenance steps explaining every resolved, unresolved,
or ambiguous outcome.
"""

from __future__ import annotations

import ast
import hashlib
import sys
from collections.abc import Mapping
from typing import Any

from ._content_dataflow_expr import (
    _AST_MATCH_BINDING_TYPES,
    _AST_MATCH_TYPES,
    _call_name,
    _collect_match_pattern_names,
    _extract_attr_chain,
    _fast_expr_str,
    _is_irrefutable_match_case,
    _node_loc,
    _resolve_content_db_call,
    _subscript_root_name,
    _unparse_expr,
    _val_output_summary,
    assign_target,
    collect_assigned_and_mutated_names,
    eval_python_expr,
    resolve_at_token_value,
    resolve_lookup_by_id,
    scan_python_content_imports,
)
from ._content_dataflow_interproc import _InterproceduralDataflowMixin
from ._content_dataflow_lattice import (
    _CONTENT_ENUM_CLASSES,
    _LOOKUP_METHODS,
    _MUTATING_METHODS,
    BOTTOM_VAL,
    UNKNOWN_VAL,
    AbstractVal,
    AnalysisOptions,
    CallEdge,
    CallGraph,
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    InterproceduralStats,
    ProvenanceKind,
    TokenIndexFn,
    _abstract_val_sort_key,
    _AmbiguousVal,
    _bind_param_prov,
    _BottomVal,
    _collect_candidate_provs,
    _ContentVal,
    _dedup_defs,
    _depends_on_params,
    _DictVal,
    _format_cdef,
    _LazyProvenanceDescr,
    _ParamVal,
    _same_semantic_value,
    _ScalarVal,
    _SequenceVal,
    _SummaryBranchVal,
    _UnknownVal,
    _with_prov,
    extract_prov,
    join_envs,
    join_values,
)
from ._content_dataflow_mlog import (
    _parse_int_literal,
    analyze_mlog_with_dataflow,
)
from ._content_dataflow_project import (
    _CONDITIONAL_UNBOUND,
    _MAX_SCC_ITERATIONS,
    _STDLIB_MODULES,
    _AssignOp,
    _attach_module_tree,
    _BranchOp,
    _CallOp,
    _classify_if_test,
    _classify_import_target,
    _collect_direct_calls_in_stmts,
    _collect_target_names_fast,
    _ConditionalBinding,
    _extract_local_module_static,
    _extract_module_static_info,
    _extract_static_all_list,
    _format_import_stmt,
    _FunctionSummary,
    _IfOp,
    _ImportOp,
    _LocalModuleStaticData,
    _ModuleStaticInfo,
    _ParamSink,
    _ProjectModuleResolution,
    _RawCallRecord,
    _RawImportRecord,
    _rel_path_to_module_id,
    _ResolvedBinding,
    _SummaryCollectorAcc,
    _tarjan_sccs,
    build_call_graph,
    build_project_call_graph,
    resolve_project_modules,
)
from ._content_dataflow_walker import _PythonDataflowWalker
from .decompiler.content_resolver import _get_token_index


def analyze_python_with_dataflow(
    tree: ast.Module,
    filename: str,
    acc: Any,
    *,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
    interprocedural: bool = False,
) -> None:
    """Run flow-sensitive Python DSL content analysis with provenance DAG into *acc*."""
    content_aliases, collection_aliases = scan_python_content_imports(tree)
    walker = _PythonDataflowWalker(
        filename=filename,
        content_aliases=content_aliases,
        collection_aliases=collection_aliases,
        acc=acc,
        token_index_fn=token_index_fn,
        non_content_tokens=set(non_content_tokens),
        interprocedural=interprocedural,
    )
    if interprocedural:
        walker.run_interprocedural(tree)
    else:
        env: dict[str, AbstractVal] = {}
        walker.walk_stmts(tree.body, env)
        walker.analyze_uncalled_functions()


def compute_project_dependency_fingerprints(
    resolution: _ProjectModuleResolution,
    hashes_by_rel: Mapping[str, str],
) -> dict[str, tuple[str, set[str]]]:
    """Compute dependency-aware cache fingerprints per file from resolved & unresolved edges.

    Each file's fingerprint depends ONLY on:
    - Its own content hash and unresolved/missing/external import specs.
    - All modules transitively reachable via its forward imports/calls.
    - All transitive caller modules whose call chains can reach this module
      (plus their forward transitive closures, which can feed cross-module sinks).
    - Exact dependency graph edges & unresolved specs within that affecting subgraph.
    Unrelated modules keep completely disjoint fingerprints and hit cache.
    """
    forward_cache: dict[str, set[str]] = {}
    caller_cache: dict[str, set[str]] = {}

    def _forward(start_mod: str) -> set[str]:
        if start_mod in forward_cache:
            return forward_cache[start_mod]
        visited: set[str] = {start_mod}
        queue: list[str] = [start_mod]
        while queue:
            cur = queue.pop()
            for nxt in resolution.resolved_import_deps.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        forward_cache[start_mod] = visited
        return visited

    def _caller_closure(start_mod: str) -> set[str]:
        if start_mod in caller_cache:
            return caller_cache[start_mod]
        visited: set[str] = set()
        queue: list[str] = list(resolution.incoming_callers.get(start_mod, ()))
        while queue:
            cur = queue.pop()
            if cur not in visited:
                visited.add(cur)
                for nxt in resolution.incoming_callers.get(cur, ()):
                    if nxt not in visited:
                        queue.append(nxt)
        caller_cache[start_mod] = visited
        return visited

    # Precompute static per-module metadata chunks once for O(1) lookup per fingerprint
    dm_meta: dict[str, str] = {}
    dm_deps: dict[str, str] = {}
    dm_callers_list: dict[str, tuple[str, ...]] = {}
    dm_unres: dict[str, tuple[str, ...]] = {}
    for dm, dinfo in resolution.modules_by_id.items():
        drel = dinfo.rel_path
        dm_meta[dm] = f"M:{dm}:{drel}:{hashes_by_rel.get(drel, '')}"
        deps = resolution.resolved_import_deps.get(dm)
        dm_deps[dm] = f"D:{dm}:{','.join(sorted(deps))}" if deps else ""
        callers = resolution.incoming_callers.get(dm)
        dm_callers_list[dm] = tuple(sorted(callers)) if callers else ()
        specs = resolution.missing_import_specs.get(dm)
        dm_unres[dm] = tuple(f"U:{dm}:{ts}:{rs}" for ts, rs in specs) if specs else ()

    out: dict[str, tuple[str, set[str]]] = {}
    sinks_set = resolution.modules_with_sinks
    for mid, info in resolution.modules_by_id.items():
        if mid in sinks_set:
            affecting: set[str] = set(_forward(mid))
            for caller_mod in _caller_closure(mid):
                affecting.update(_forward(caller_mod))
        else:
            affecting = _forward(mid)
        parts: list[str] = []
        affecting_rels: set[str] = set()
        for dm in sorted(affecting):
            dm_info = resolution.modules_by_id.get(dm)
            if dm_info is None:
                continue
            affecting_rels.add(dm_info.rel_path)
            parts.append(dm_meta[dm])
            d_str = dm_deps[dm]
            if d_str:
                parts.append(d_str)
            c_tup = dm_callers_list[dm]
            if c_tup:
                c_filt = [c for c in c_tup if c in affecting]
                if c_filt:
                    parts.append(f"C:{dm}:{','.join(c_filt)}")
            u_tup = dm_unres[dm]
            if u_tup:
                parts.extend(u_tup)
        digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
        out[info.rel_path] = (digest, affecting_rels)
    return out


def get_interprocedural_active_modules(
    resolution: _ProjectModuleResolution,
    target_modules: set[str] | None = None,
) -> tuple[set[str], set[str]]:
    """Return ``(walk_mods, active_mods)`` for dirty/target modules via transitive closures."""
    all_mods = set(resolution.modules_by_id.keys())
    target_mods = set(target_modules) if target_modules is not None else set(all_mods)

    walk_mods: set[str] = set(target_mods)
    w_queue: list[str] = [m for m in target_mods if m in resolution.modules_with_sinks]
    while w_queue:
        cur = w_queue.pop()
        for caller_m in resolution.incoming_callers.get(cur, ()):
            if caller_m in all_mods and caller_m not in walk_mods:
                walk_mods.add(caller_m)
                w_queue.append(caller_m)

    active_mods: set[str] = set(walk_mods)
    queue: list[str] = list(active_mods)
    while queue:
        cur = queue.pop()
        for nxt in resolution.resolved_import_deps.get(cur, ()):
            if nxt in all_mods and nxt not in active_mods:
                active_mods.add(nxt)
                queue.append(nxt)
    return walk_mods, active_mods


def analyze_python_project_interprocedural(
    resolution: _ProjectModuleResolution,
    acc_by_rel: Mapping[str, Any],
    *,
    target_modules: set[str] | None = None,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
) -> InterproceduralStats:
    """Run cross-module SCC-based interprocedural analysis over resolved project ASTs."""
    non_content = set(non_content_tokens)
    target_mods = (
        set(target_modules)
        if target_modules is not None
        else set(resolution.modules_by_id.keys())
    )
    walk_mods, active_mods = get_interprocedural_active_modules(resolution, target_mods)

    shared_summaries: dict[str, _FunctionSummary] = {}
    shared_walkers: dict[str, _PythonDataflowWalker] = {}
    shared_module_consts: dict[str, dict[str, AbstractVal]] = {}
    shared_called: set[str] = set()
    shared_emitted_functions: set[str] = set()
    shared_emitted_sinks: set[tuple[Any, ...]] = set()
    accs_by_file: dict[str, Any] = {
        resolution.modules_by_id[m].rel_path: acc_by_rel[resolution.modules_by_id[m].rel_path]
        for m in target_mods
        if m in resolution.modules_by_id and resolution.modules_by_id[m].rel_path in acc_by_rel
    }

    for mid in sorted(active_mods):
        info = resolution.modules_by_id[mid]
        assert info.tree is not None, f"AST tree not attached for active module {mid}"
        content_aliases, collection_aliases = scan_python_content_imports(info.tree)
        mod_acc = accs_by_file.get(info.rel_path) or _SummaryCollectorAcc()
        walker = _PythonDataflowWalker(
            filename=info.rel_path,
            content_aliases=content_aliases,
            collection_aliases=collection_aliases,
            acc=mod_acc,
            token_index_fn=token_index_fn,
            non_content_tokens=non_content,
            interprocedural=True,
            module_id=mid,
            module_info=info,
            project_res=resolution,
            shared_summaries=shared_summaries,
            shared_walkers=shared_walkers,
            shared_module_consts=shared_module_consts,
            shared_called=shared_called,
            shared_emitted_functions=shared_emitted_functions,
            shared_emitted_sinks=shared_emitted_sinks,
            accs_by_file=accs_by_file,
        )
        walker.functions = dict(info.unique_fns)
        walker._flow_imports = {
            k: v
            for k, v in info.name_bindings.items()
            if k not in info.rebound_names
        }
        walker._flow_prefixes = {
            k: v
            for k, v in info.prefix_bindings.items()
            if k[0] not in info.rebound_names
        }
        shared_walkers[mid] = walker

    # Resolve immutable module constants bottom-up in topological dependency order
    topo_consts: list[str] = []
    seen_t: set[str] = set()

    def _visit_const_mod(m: str) -> None:
        if m in seen_t or m not in active_mods:
            return
        seen_t.add(m)
        for dep_m in sorted(resolution.resolved_import_deps.get(m, ())):
            _visit_const_mod(dep_m)
        if resolution.modules_by_id[m].const_candidates:
            topo_consts.append(m)

    for m in sorted(active_mods):
        _visit_const_mod(m)

    if topo_consts:
        max_const_passes = max(3, len(topo_consts) + 1)
        changed_mods: set[str] = set(topo_consts)
        for p_idx in range(max_const_passes):
            next_changed: set[str] = set()
            for mid in topo_consts:
                if p_idx > 0 and not any(
                    d in changed_mods for d in resolution.resolved_import_deps.get(mid, ())
                ):
                    continue
                info = resolution.modules_by_id[mid]
                assert info.tree is not None
                prev_vals = {
                    k: _val_output_summary(v)
                    for k, v in shared_module_consts.get(mid, {}).items()
                }
                shared_walkers[mid]._collect_immutable_module_consts(info.tree)
                new_vals = {
                    k: _val_output_summary(v)
                    for k, v in shared_module_consts.get(mid, {}).items()
                }
                if new_vals != prev_vals:
                    next_changed.add(mid)
            if not next_changed:
                break
            changed_mods = next_changed

    # Bottom-up SCC summarization across modules
    cg = resolution.call_graph
    recursive_set = set(cg.recursive_functions)
    total_iterations = 0
    for scc in cg.sccs:
        scc_mods = [
            resolution.fn_key_to_loc[ckey]
            for ckey in scc
            if ckey in resolution.fn_key_to_loc
        ]
        if not scc_mods or not any(m in active_mods for m, _fn in scc_mods):
            continue
        is_rec_scc = len(scc) > 1 or any(ckey in recursive_set for ckey in scc)
        for ckey in scc:
            mod_id, fname = resolution.fn_key_to_loc[ckey]
            fn_def = resolution.modules_by_id[mod_id].unique_fns[fname]
            param_names = tuple(a.arg for a in (*fn_def.args.posonlyargs, *fn_def.args.args))
            shared_summaries[ckey] = _FunctionSummary(
                name=fname,
                param_names=param_names,
                default_vals=(None,) * len(param_names),
                has_vararg=fn_def.args.vararg is not None,
                has_kwarg=fn_def.args.kwarg is not None,
                global_writes=(),
                is_recursive=is_rec_scc,
                return_val=BOTTOM_VAL,
                param_sinks=(),
                static_content_refs=(),
                static_unknowns=(),
                static_inferences=(),
                iteration_count=0,
            )

        max_iters = _MAX_SCC_ITERATIONS if is_rec_scc else 1
        iters_done = 0
        converged = not is_rec_scc
        for it in range(1, max_iters + 1):
            iters_done = it
            changed = False
            for ckey in scc:
                mod_id, fname = resolution.fn_key_to_loc[ckey]
                prev = shared_summaries[ckey]
                fn_def = resolution.modules_by_id[mod_id].unique_fns[fname]
                new_sum = shared_walkers[mod_id]._summarize_single_function(
                    fname,
                    fn_def,
                    is_recursive=is_rec_scc,
                    iteration=it,
                )
                shared_summaries[ckey] = new_sum
                if is_rec_scc and (
                    not _same_semantic_value(prev.return_val, new_sum.return_val)
                    or len(prev.param_sinks) != len(new_sum.param_sinks)
                    or any(
                        ps.opcode != ns.opcode
                        or ps.loc != ns.loc
                        or not _same_semantic_value(ps.arg_val, ns.arg_val)
                        for ps, ns in zip(prev.param_sinks, new_sum.param_sinks)
                    )
                ):
                    changed = True
            if is_rec_scc and not changed:
                converged = True
                break
        total_iterations += iters_done

        if is_rec_scc:
            widen_reason = "non_terminating_recursion" if converged else "recursion_iteration_limit"
            for ckey in scc:
                cur_sum = shared_summaries[ckey]
                widen_ret = (
                    _PythonDataflowWalker._widen_bottom(cur_sum.return_val, widen_reason)
                    if (not converged or _PythonDataflowWalker._contains_bottom(cur_sum.return_val))
                    else cur_sum.return_val
                )
                if not converged and _depends_on_params(widen_ret):
                    widen_ret = _UnknownVal(reason=widen_reason, prov=extract_prov(widen_ret))
                widen_sinks: list[_ParamSink] = []
                for s in cur_sum.param_sinks:
                    sval = (
                        _PythonDataflowWalker._widen_bottom(s.arg_val, widen_reason)
                        if (not converged or _PythonDataflowWalker._contains_bottom(s.arg_val))
                        else s.arg_val
                    )
                    if not converged and _depends_on_params(sval):
                        sval = _UnknownVal(reason=widen_reason, prov=extract_prov(sval))
                    widen_sinks.append(
                        _ParamSink(
                            opcode=s.opcode,
                            arg_expr=s.arg_expr,
                            arg_val=sval,
                            allowed=s.allowed,
                            loc=s.loc,
                            is_direct_lookup=s.is_direct_lookup,
                        )
                    )
                shared_summaries[ckey] = _FunctionSummary(
                    name=cur_sum.name,
                    param_names=cur_sum.param_names,
                    default_vals=cur_sum.default_vals,
                    has_vararg=cur_sum.has_vararg,
                    has_kwarg=cur_sum.has_kwarg,
                    global_writes=cur_sum.global_writes,
                    is_recursive=cur_sum.is_recursive,
                    return_val=widen_ret,
                    param_sinks=tuple(widen_sinks),
                    static_content_refs=cur_sum.static_content_refs,
                    static_unknowns=cur_sum.static_unknowns,
                    static_inferences=cur_sum.static_inferences,
                    iteration_count=iters_done,
                )

    # Walk module top-level bodies (targets + callers of targets)
    for mid in sorted(walk_mods):
        walker = shared_walkers[mid]
        info = resolution.modules_by_id[mid]
        assert info.tree is not None
        walker._dynamic_shadowed = set()
        walker._flow_imports = {}
        walker._flow_prefixes = {}
        walker._in_module_top_level = True
        try:
            env: dict[str, AbstractVal] = {}
            walker._walk_stmts_flow(info.tree.body, env, return_vals=None, is_module_top=True)
        finally:
            walker._in_module_top_level = False

    # Emit static refs & uncalled-function sink diagnostics for target modules
    for ckey, (mid, fname) in resolution.fn_key_to_loc.items():
        if mid not in walk_mods or mid not in shared_walkers:
            continue
        walker = shared_walkers[mid]
        walker._emit_function_statics_once(ckey)
        if mid in target_mods and ckey not in shared_called:
            summary = shared_summaries[ckey]
            fn_def = resolution.modules_by_id[mid].unique_fns[fname]
            fn_loc = _node_loc(walker.filename, fn_def, opcode=fname)
            uncalled_args: list[AbstractVal] = []
            uncalled_provs: list[ExplanationStep | None] = []
            for idx, pname in enumerate(summary.param_names):
                default_v = summary.default_vals[idx] if idx < len(summary.default_vals) else None
                if default_v is not None:
                    uncalled_args.append(default_v)
                    uncalled_provs.append(extract_prov(default_v))
                else:
                    u_step = ExplanationStep(
                        kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                        location=fn_loc,
                        expression=pname,
                        detail=f"Uncalled function '{fname}' parameter '{pname}' has no known caller argument.",
                        output="unresolved",
                        reason_code="uninitialized",
                    )
                    uncalled_args.append(_UnknownVal(reason="uninitialized", prov=u_step))
                    uncalled_provs.append(u_step)
            for sink in summary.param_sinks:
                inst_v = walker._instantiate_val(
                    sink.arg_val,
                    uncalled_args,
                    uncalled_provs,
                    fn_loc,
                    fname,
                )
                if not isinstance(inst_v, _BottomVal) and sink.allowed is not None:
                    walker._apply_resolved_value_at_loc(
                        sink.loc,
                        sink.arg_expr,
                        inst_v,
                        sink.allowed,
                        sink.opcode,
                        skip_add_content_on_match=sink.is_direct_lookup,
                    )

    node_names: set[str] = set(cg.functions) | set(cg.modules)
    for edge in cg.edges:
        node_names.add(edge.caller)
        node_names.add(edge.callee)
    resolved_edges = sum(1 for e in cg.edges if e.resolved)
    cross_edges = sum(
        1
        for e in cg.edges
        if e.resolved and e.callee_module is not None and e.callee_module != e.caller_module
    )
    stats = InterproceduralStats(
        function_count=len(cg.functions),
        summary_count=len(shared_summaries),
        call_graph_nodes=len(node_names),
        call_graph_edges=len(cg.edges),
        resolved_edges=resolved_edges,
        unresolved_edges=len(cg.edges) - resolved_edges,
        recursive_functions=len(cg.recursive_functions),
        scc_count=len(cg.sccs),
        total_iterations=total_iterations,
        module_count=len(resolution.modules_by_id),
        import_edges=len(cg.import_edges),
        cross_module_edges=cross_edges,
    )
    for acc in accs_by_file.values():
        if hasattr(acc, "interprocedural_stats"):
            acc.interprocedural_stats = stats
    return stats


__all__ = [
    "UNKNOWN_VAL",
    "AbstractVal",
    "AnalysisOptions",
    "CallEdge",
    "CallGraph",
    "ContentInferenceRecord",
    "ContentReferenceLocation",
    "ExplanationStep",
    "InferenceStatus",
    "InterproceduralStats",
    "ProvenanceKind",
    "_AmbiguousVal",
    "_BottomVal",
    "_ContentVal",
    "_DictVal",
    "_ParamVal",
    "_ScalarVal",
    "_SequenceVal",
    "_SummaryBranchVal",
    "_UnknownVal",
    "analyze_mlog_with_dataflow",
    "analyze_python_project_interprocedural",
    "analyze_python_with_dataflow",
    "assign_target",
    "build_call_graph",
    "build_project_call_graph",
    "collect_assigned_and_mutated_names",
    "compute_project_dependency_fingerprints",
    "eval_python_expr",
    "extract_prov",
    "join_envs",
    "join_values",
    "resolve_at_token_value",
    "resolve_lookup_by_id",
    "resolve_project_modules",
    "scan_python_content_imports",
]

"""Interprocedural call-graph summary and Tarjan SCC fixpoint mixin."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ._content_dataflow_expr import (
    _AST_MATCH_TYPES,
    _call_name,
    _collect_match_pattern_names,
    _fast_expr_str,
    _is_irrefutable_match_case,
    _node_loc,
    _unparse_expr,
    _val_output_summary,
    assign_target,
    collect_assigned_and_mutated_names,
    eval_python_expr,
)
from ._content_dataflow_lattice import (
    _MUTATING_METHODS,
    BOTTOM_VAL,
    UNKNOWN_VAL,
    AbstractVal,
    ContentReferenceLocation,
    ExplanationStep,
    InterproceduralStats,
    ProvenanceKind,
    _bind_param_prov,
    _BottomVal,
    _ContentVal,
    _depends_on_params,
    _DictVal,
    _ParamVal,
    _same_semantic_value,
    _ScalarVal,
    _SequenceVal,
    _SummaryBranchVal,
    _UnknownVal,
    _with_prov,
    extract_prov,
    join_values,
)
from ._content_dataflow_project import (
    _MAX_SCC_ITERATIONS,
    _classify_if_test,
    _collect_target_names_fast,
    _FunctionSummary,
    _ParamSink,
    _ResolvedBinding,
    _SummaryCollectorAcc,
    build_call_graph,
)

if TYPE_CHECKING:
    from ._content_dataflow_lattice import (
        CallGraph,
        ContentInferenceRecord,
        TokenIndexFn,
    )
    from ._content_dataflow_project import (
        _ModuleStaticInfo,
        _ProjectModuleResolution,
    )
    from .content import ContentDef, ContentType


class _InterproceduralDataflowMixin:
    """Interprocedural summary-based dataflow & SCC fixpoint methods."""

    if TYPE_CHECKING:
        filename: str
        content_aliases: set[str]
        collection_aliases: dict[str, str]
        acc: Any
        token_index_fn: TokenIndexFn
        non_content_tokens: set[str]
        interprocedural: bool
        module_id: str
        module_info: _ModuleStaticInfo | None
        project_res: _ProjectModuleResolution | None
        shared_module_consts: dict[str, dict[str, AbstractVal]] | None
        functions: dict[str, ast.FunctionDef]
        called_functions: set[str]
        active_functions: set[str]
        call_graph: CallGraph | None
        summaries: dict[str, _FunctionSummary]
        _emitted_functions: set[str]
        _emitted_sinks: set[tuple[Any, ...]]
        _summarizing_fn: str | None
        _summary_param_sinks: list[_ParamSink]
        _local_shadow_names: set[str]
        _dynamic_shadowed: set[str]
        _active_local_imports: (
            tuple[dict[str, _ResolvedBinding], dict[tuple[str, ...], _ResolvedBinding]]
            | None
        )
        _flow_imports: dict[str, Any]
        _flow_prefixes: dict[tuple[str, ...], Any]
        _last_call_vals: dict[int, AbstractVal]
        _immutable_module_consts: dict[str, AbstractVal]
        _interproc_stats: InterproceduralStats | None
        _visited_closures: set[tuple[int, int]]
        _in_module_top_level: bool

        def _emit_content(
            self, cdef: ContentDef, loc: ContentReferenceLocation
        ) -> None: ...
        def _emit_unknown(
            self,
            *,
            token: str,
            reason: str,
            message: str,
            loc: ContentReferenceLocation,
            candidates: tuple[ContentDef, ...] = (),
        ) -> None: ...
        def _emit_inference(self, rec: ContentInferenceRecord) -> None: ...
        def _eval_expr(
            self, node: ast.expr, env: dict[str, AbstractVal]
        ) -> AbstractVal: ...
        def _name_resolver(
            self, name: str, node: ast.Name, env: dict[str, AbstractVal]
        ) -> AbstractVal | None: ...
        def _attr_resolver(
            self, node: ast.Attribute, env: dict[str, AbstractVal]
        ) -> AbstractVal | None: ...
        def _apply_resolved_value_at_loc(
            self,
            loc: ContentReferenceLocation,
            expr_text: str,
            val: AbstractVal,
            allowed: tuple[ContentType, ...] | None,
            func_name: str,
            *,
            skip_add_content_on_match: bool = False,
        ) -> None: ...
        def _visit_expr_for_side_effects(
            self, node: ast.AST, env: dict[str, AbstractVal]
        ) -> None: ...
        def _kill_nonlocals_in_nested(
            self,
            fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
            env: dict[str, AbstractVal],
        ) -> None: ...
        def _apply_merged_branches(
            self,
            branches: Sequence[
                tuple[
                    dict[str, AbstractVal],
                    dict[str, Any],
                    dict[tuple[str, ...], Any],
                    set[str],
                ]
            ],
            env: dict[str, AbstractVal],
            join_loc: ContentReferenceLocation,
        ) -> bool: ...

    def _collect_immutable_module_consts(self, tree: ast.Module) -> None:
        """Collect module-level constants safely readable by intra-module functions."""
        if self.module_info is not None:
            if not self.module_info.const_candidates:
                self._immutable_module_consts = {}
                if self.shared_module_consts is not None and self.module_id:
                    self.shared_module_consts[self.module_id] = {}
                return
            candidates = self.module_info.const_candidates
            const_env: dict[str, AbstractVal] = {}
            consts: dict[str, AbstractVal] = {}
            for stmt in tree.body:
                target_name: str | None = None
                val_node: ast.expr | None = None
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                    target_name = stmt.targets[0].id
                    val_node = stmt.value
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                    target_name = stmt.target.id
                    val_node = stmt.value
                if target_name is None or val_node is None or target_name not in candidates:
                    continue
                val = eval_python_expr(
                    val_node,
                    const_env,
                    self.content_aliases,
                    self.collection_aliases,
                    self.filename,
                    self.token_index_fn,
                    name_resolver=self._name_resolver if self.project_res is not None else None,
                    attr_resolver=self._attr_resolver if self.project_res is not None else None,
                )
                if isinstance(val, (_ContentVal, _ScalarVal, _SequenceVal, _DictVal)):
                    stmt_loc = _node_loc(self.filename, stmt)
                    prev_prov = extract_prov(val)
                    rhs_text = _fast_expr_str(val_node)
                    step = ExplanationStep(
                        kind=ProvenanceKind.ASSIGNMENT,
                        location=stmt_loc,
                        expression=f"{target_name} = {rhs_text}",
                        detail=f"Module constant '{target_name} = {rhs_text}' -> {_val_output_summary(val)}.",
                        output=_val_output_summary(val),
                        reason_code="module_constant",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    )
                    wrapped = _with_prov(val, step)
                    const_env[target_name] = wrapped
                    consts[target_name] = wrapped
            self._immutable_module_consts = consts
            if self.shared_module_consts is not None and self.module_id:
                self.shared_module_consts[self.module_id] = consts
            return

        assign_counts: dict[str, int] = {}
        non_simple_writes: set[str] = set()
        fn_names: set[str] = set()

        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef):
                fn_names.add(stmt.name)
                for inner in ast.walk(stmt):
                    if isinstance(inner, ast.Global):
                        non_simple_writes.update(inner.names)
                continue
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                # rhs may still mutate another container via method call
                for inner in ast.walk(stmt.value):
                    if (
                        isinstance(inner, ast.Call)
                        and isinstance(inner.func, ast.Attribute)
                        and isinstance(inner.func.value, ast.Name)
                        and inner.func.attr in _MUTATING_METHODS
                    ):
                        non_simple_writes.add(inner.func.value.id)
                continue
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                tname = stmt.target.id
                assign_counts[tname] = assign_counts.get(tname, 0) + 1
                continue
            non_simple_writes.update(collect_assigned_and_mutated_names([stmt]))

        const_env = {}
        consts = {}
        for stmt in tree.body:
            target_name = None
            val_node = None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target_name = stmt.targets[0].id
                val_node = stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                target_name = stmt.target.id
                val_node = stmt.value
            if target_name is None or val_node is None:
                continue
            if (
                assign_counts.get(target_name, 0) != 1
                or target_name in non_simple_writes
                or target_name in fn_names
            ):
                continue
            val = eval_python_expr(
                val_node,
                const_env,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
                self.token_index_fn,
                name_resolver=self._name_resolver if self.project_res is not None else None,
                attr_resolver=self._attr_resolver if self.project_res is not None else None,
            )
            if isinstance(val, (_ContentVal, _ScalarVal, _SequenceVal, _DictVal)):
                stmt_loc = _node_loc(self.filename, stmt)
                prev_prov = extract_prov(val)
                rhs_text = _fast_expr_str(val_node)
                step = ExplanationStep(
                    kind=ProvenanceKind.ASSIGNMENT,
                    location=stmt_loc,
                    expression=f"{target_name} = {rhs_text}",
                    detail=f"Module constant '{target_name} = {rhs_text}' -> {_val_output_summary(val)}.",
                    output=_val_output_summary(val),
                    reason_code="module_constant",
                    inputs=(prev_prov,) if prev_prov is not None else (),
                )
                wrapped = _with_prov(val, step)
                const_env[target_name] = wrapped
                consts[target_name] = wrapped
        self._immutable_module_consts = consts
        if self.shared_module_consts is not None and self.module_id:
            self.shared_module_consts[self.module_id] = consts

    @staticmethod
    def _contains_bottom(val: AbstractVal) -> bool:
        if isinstance(val, _BottomVal):
            return True
        if isinstance(val, _SummaryBranchVal):
            return any(_InterproceduralDataflowMixin._contains_bottom(o) for o in val.options)
        if isinstance(val, _SequenceVal):
            return any(_InterproceduralDataflowMixin._contains_bottom(i) for i in val.items)
        if isinstance(val, _DictVal):
            return any(_InterproceduralDataflowMixin._contains_bottom(v) for _k, v in val.entries)
        return False

    @staticmethod
    def _widen_bottom(val: AbstractVal, reason: str) -> AbstractVal:
        if isinstance(val, _BottomVal):
            return _UnknownVal(reason=reason, prov=val.prov)
        if isinstance(val, _SummaryBranchVal):
            new_opts = tuple(_InterproceduralDataflowMixin._widen_bottom(o, reason) for o in val.options)
            if any(isinstance(o, _UnknownVal) for o in new_opts):
                return _UnknownVal(reason=reason, prov=val.prov)
            return _SummaryBranchVal(new_opts, join_loc=val.join_loc, var_name=val.var_name, prov=val.prov)
        if isinstance(val, _SequenceVal):
            return _SequenceVal(
                tuple(_InterproceduralDataflowMixin._widen_bottom(i, reason) for i in val.items),
                val.kind,
                prov=val.prov,
            )
        if isinstance(val, _DictVal):
            return _DictVal(
                tuple((k, _InterproceduralDataflowMixin._widen_bottom(v, reason)) for k, v in val.entries),
                prov=val.prov,
            )
        return val

    def _instantiate_val(
        self,
        val: AbstractVal,
        arg_vals: Sequence[AbstractVal],
        arg_provs: Sequence[ExplanationStep | None],
        call_loc: ContentReferenceLocation,
        callee_name: str,
        *,
        _depth: int = 0,
    ) -> AbstractVal:
        if _depth > 32:
            return _UnknownVal(reason="recursion_depth_limit")
        if isinstance(val, _BottomVal):
            return val
        if isinstance(val, _ParamVal):
            pidx = val.param_idx
            concrete = arg_vals[pidx] if 0 <= pidx < len(arg_vals) else UNKNOWN_VAL
            rewired = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(concrete),
            )
            if rewired is not None:
                return _with_prov(concrete, rewired)
            return concrete
        if isinstance(val, _SummaryBranchVal):
            inst_opts = [
                self._instantiate_val(
                    opt,
                    arg_vals,
                    arg_provs,
                    call_loc,
                    callee_name,
                    _depth=_depth + 1,
                )
                for opt in val.options
            ]
            joined = inst_opts[0]
            for nxt in inst_opts[1:]:
                joined = join_values(
                    joined,
                    nxt,
                    join_loc=val.join_loc or call_loc,
                    var_name=val.var_name or f"{callee_name}()",
                )
            if isinstance(joined, _BottomVal):
                return joined
            rewired_branch = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(joined),
            )
            if (
                rewired_branch is not None
                and rewired_branch.kind == ProvenanceKind.FUNCTION_RETURN
            ):
                joined_prov = extract_prov(joined)
                return _with_prov(
                    joined,
                    ExplanationStep(
                        kind=ProvenanceKind.FUNCTION_RETURN,
                        location=rewired_branch.location,
                        expression=rewired_branch.expression,
                        detail=rewired_branch.detail,
                        output=_val_output_summary(joined),
                        reason_code=rewired_branch.reason_code,
                        inputs=(joined_prov,) if joined_prov is not None else (),
                    ),
                )
            return joined
        if isinstance(val, _SequenceVal):
            items = tuple(
                self._instantiate_val(i, arg_vals, arg_provs, call_loc, callee_name, _depth=_depth + 1)
                for i in val.items
            )
            rewired_seq = _bind_param_prov(val.prov, arg_provs)
            return _SequenceVal(items, val.kind, prov=rewired_seq)
        if isinstance(val, _DictVal):
            entries = tuple(
                (k, self._instantiate_val(v, arg_vals, arg_provs, call_loc, callee_name, _depth=_depth + 1))
                for k, v in val.entries
            )
            rewired_dict = _bind_param_prov(val.prov, arg_provs)
            return _DictVal(entries, prov=rewired_dict)
        if val.prov is not None:
            rewired_leaf = _bind_param_prov(
                val.prov,
                arg_provs,
                concrete_output=_val_output_summary(val),
            )
            if rewired_leaf is not None and rewired_leaf is not val.prov:
                return _with_prov(val, rewired_leaf)
        return val

    def _bind_call_args(
        self,
        summary: _FunctionSummary,
        node: ast.Call,
        env: dict[str, AbstractVal],
        call_loc: ContentReferenceLocation,
        *,
        import_binding: _ResolvedBinding | None = None,
    ) -> tuple[list[AbstractVal], list[ExplanationStep | None]]:
        n_params = len(summary.param_names)
        bound: list[AbstractVal | None] = [None] * n_params
        has_unpacking = any(isinstance(a, ast.Starred) for a in node.args) or any(
            kw.arg is None for kw in node.keywords
        )

        def _with_import_step(
            raw_prov: ExplanationStep | None,
            target_label: str,
            out_desc: str,
        ) -> tuple[ExplanationStep, ...]:
            if import_binding is None:
                return (raw_prov,) if raw_prov is not None else ()
            imp_step = ExplanationStep(
                kind=ProvenanceKind.IMPORT_BINDING,
                location=import_binding.import_loc or call_loc,
                expression=import_binding.import_expr or f"{import_binding.target_module}.{target_label}",
                detail=(
                    f"Resolved '{_unparse_expr(node.func)}' via import to "
                    f"'{import_binding.target_module}:{import_binding.target_symbol or target_label}'."
                ),
                output=out_desc,
                reason_code="import_binding",
                inputs=(raw_prov,) if raw_prov is not None else (),
            )
            return (imp_step,)

        if has_unpacking:
            arg_vals: list[AbstractVal] = []
            arg_provs: list[ExplanationStep | None] = []
            for pname in summary.param_names:
                step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}(*{pname})",
                    detail=f"Unpacked arguments (*args/**kwargs) leave '{pname}' of '{summary.name}' unresolved.",
                    output="unresolved",
                    reason_code="dynamic_call_unpacking",
                    inputs=_with_import_step(None, summary.name, "unresolved"),
                )
                arg_vals.append(_UnknownVal(reason="dynamic_call_unpacking", prov=step))
                arg_provs.append(step)
            return arg_vals, arg_provs

        for idx, arg in enumerate(node.args):
            if idx >= n_params:
                break
            pname = summary.param_names[idx]
            av = self._eval_expr(arg, env)
            av_prov = extract_prov(av)
            out_sum = _val_output_summary(av)
            prop_step = ExplanationStep(
                kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                location=call_loc,
                expression=f"{summary.name}({pname}={_unparse_expr(arg)})",
                detail=(
                    f"Propagated argument {idx} ('{_unparse_expr(arg)}') "
                    f"to parameter '{pname}' of '{summary.name}'."
                ),
                output=out_sum,
                reason_code="argument_propagation",
                inputs=_with_import_step(av_prov, summary.name, out_sum),
            )
            wrapped = _with_prov(av, prop_step)
            bound[idx] = wrapped

        param_index_by_name = {pname: idx for idx, pname in enumerate(summary.param_names)}
        for kw in node.keywords:
            if kw.arg is not None and kw.arg in param_index_by_name:
                idx = param_index_by_name[kw.arg]
                av = self._eval_expr(kw.value, env)
                av_prov = extract_prov(av)
                out_sum = _val_output_summary(av)
                prop_step = ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=call_loc,
                    expression=f"{summary.name}({kw.arg}={_unparse_expr(kw.value)})",
                    detail=f"Propagated keyword argument '{kw.arg}' to '{summary.name}'.",
                    output=out_sum,
                    reason_code="argument_propagation",
                    inputs=_with_import_step(av_prov, summary.name, out_sum),
                )
                bound[idx] = _with_prov(av, prop_step)

        out_vals: list[AbstractVal] = []
        out_provs: list[ExplanationStep | None] = []
        for idx in range(n_params):
            val = bound[idx]
            if val is None:
                default_v = summary.default_vals[idx] if idx < len(summary.default_vals) else None
                if default_v is not None:
                    val = default_v
                else:
                    pname = summary.param_names[idx]
                    val = _UnknownVal(
                        reason="missing_argument",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                            location=call_loc,
                            expression=f"{summary.name}({pname}=<missing>)",
                            detail=f"Parameter '{pname}' not provided at call to '{summary.name}'.",
                            output="unresolved",
                            reason_code="missing_argument",
                        ),
                    )
            out_vals.append(val)
            out_provs.append(extract_prov(val))
        return out_vals, out_provs

    def _emit_function_statics_once(self, canonical_key: str) -> None:
        if canonical_key in self._emitted_functions:
            return
        summary = self.summaries.get(canonical_key)
        if summary is None:
            return
        self._emitted_functions.add(canonical_key)
        for cdef, loc in summary.static_content_refs:
            self._emit_content(cdef, loc)
        for token, reason, message, loc, cands in summary.static_unknowns:
            self._emit_unknown(
                token=token, reason=reason, message=message, loc=loc, candidates=cands
            )
        for rec in summary.static_inferences:
            self._emit_inference(rec)
        if self.project_res is not None:
            for callee_key in self.project_res.call_edges_by_caller.get(canonical_key, ()):
                if callee_key not in self._emitted_functions:
                    self._emit_function_statics_once(callee_key)
        elif self.call_graph is not None:
            for edge in self.call_graph.edges:
                if (
                    edge.caller == canonical_key
                    and edge.resolved
                    and edge.kind == "call"
                    and edge.callee not in self._emitted_functions
                ):
                    self._emit_function_statics_once(edge.callee)

    def _resolve_interprocedural_call(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
        *,
        canonical_key: str | None = None,
        import_binding: _ResolvedBinding | None = None,
        eval_only: bool = False,
    ) -> AbstractVal:
        func_name = _call_name(node.func) or _unparse_expr(node.func)
        ckey = canonical_key or func_name
        if ckey not in self.summaries:
            return UNKNOWN_VAL
        summary = self.summaries[ckey]
        callee_mod = import_binding.target_module if import_binding is not None else self.module_id
        call_loc = _node_loc(self.filename, node, opcode=func_name)

        if not eval_only:
            self.called_functions.add(ckey)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

        arg_vals, arg_provs = self._bind_call_args(
            summary,
            node,
            env,
            call_loc,
            import_binding=import_binding,
        )
        inst_ret = self._instantiate_val(
            summary.return_val,
            arg_vals,
            arg_provs,
            call_loc,
            summary.name,
        )
        if isinstance(inst_ret, _BottomVal):
            ret_val: AbstractVal = inst_ret
        else:
            ret_prov = extract_prov(inst_ret)
            ret_inputs: tuple[ExplanationStep, ...] = (ret_prov,) if ret_prov is not None else ()
            if import_binding is not None:
                imp_ret_step = ExplanationStep(
                    kind=ProvenanceKind.IMPORT_BINDING,
                    location=import_binding.import_loc or call_loc,
                    expression=import_binding.import_expr or func_name,
                    detail=(
                        f"Resolved '{func_name}()' via import from "
                        f"'{callee_mod}:{summary.name}'."
                    ),
                    output=_val_output_summary(inst_ret),
                    reason_code="import_binding",
                    inputs=ret_inputs,
                )
                ret_inputs = (imp_ret_step,)
            call_expr_str = _unparse_expr(node)
            ret_call_step = ExplanationStep(
                kind=ProvenanceKind.CALL_RETURN,
                location=call_loc,
                expression=call_expr_str,
                detail=f"Call '{call_expr_str}' returned {_val_output_summary(inst_ret)} from '{summary.name}()'.",
                output=_val_output_summary(inst_ret),
                reason_code="interprocedural_call_return",
                inputs=ret_inputs,
            )
            ret_val = _with_prov(inst_ret, ret_call_step)

        if not eval_only:
            if self._summarizing_fn is None:
                self._emit_function_statics_once(ckey)
            for sink in summary.param_sinks:
                inst_sink_val = self._instantiate_val(
                    sink.arg_val,
                    arg_vals,
                    arg_provs,
                    call_loc,
                    summary.name,
                )
                if isinstance(inst_sink_val, _BottomVal):
                    continue
                if self._summarizing_fn is not None and _depends_on_params(inst_sink_val):
                    nested_sink = _ParamSink(
                        opcode=sink.opcode,
                        arg_expr=sink.arg_expr,
                        arg_val=inst_sink_val,
                        allowed=sink.allowed,
                        loc=sink.loc,
                        is_direct_lookup=sink.is_direct_lookup,
                    )
                    if not any(
                        prev.opcode == nested_sink.opcode
                        and prev.loc == nested_sink.loc
                        and _same_semantic_value(prev.arg_val, nested_sink.arg_val)
                        for prev in self._summary_param_sinks
                    ):
                        self._summary_param_sinks.append(nested_sink)
                elif self._summarizing_fn is not None:
                    self._apply_resolved_value_at_loc(
                        sink.loc,
                        sink.arg_expr,
                        inst_sink_val,
                        sink.allowed,
                        sink.opcode,
                        skip_add_content_on_match=sink.is_direct_lookup,
                    )
                else:
                    sink_key = (
                        sink.opcode,
                        sink.loc.filename,
                        sink.loc.line,
                        sink.loc.column,
                        call_loc.filename,
                        call_loc.line,
                        call_loc.column,
                        _val_output_summary(inst_sink_val),
                    )
                    if sink_key not in self._emitted_sinks:
                        self._emitted_sinks.add(sink_key)
                        self._apply_resolved_value_at_loc(
                            sink.loc,
                            sink.arg_expr,
                            inst_sink_val,
                            sink.allowed,
                            sink.opcode,
                            skip_add_content_on_match=sink.is_direct_lookup,
                        )

            if callee_mod == self.module_id:
                for gname in summary.global_writes:
                    env[gname] = _UnknownVal(
                        reason="global_mutation",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=call_loc,
                            expression=gname,
                            detail=f"Global variable '{gname}' may be modified by '{summary.name}()'.",
                            output="unresolved",
                            reason_code="global_mutation",
                        ),
                    )
            self._last_call_vals[id(node)] = ret_val
        return ret_val

    def _walk_stmts_flow(
        self,
        stmts: Sequence[ast.stmt],
        env: dict[str, AbstractVal],
        return_vals: list[AbstractVal] | None = None,
        *,
        is_module_top: bool = False,
    ) -> bool:
        """Walk statements with early-return control flow; return True if control falls through."""
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if is_module_top and isinstance(stmt, ast.FunctionDef):
                    continue
                # Nested closure/local function: shadows outer names and is scanned once conservatively
                self._kill_nonlocals_in_nested(stmt, env)
                self._local_shadow_names.add(stmt.name)
                ckey = (getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0))
                if ckey not in self._visited_closures:
                    self._visited_closures.add(ckey)
                    saved_sum_fn = self._summarizing_fn
                    saved_shadows = set(self._local_shadow_names)
                    try:
                        self._summarizing_fn = None
                        closure_params = {
                            a.arg for a in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs)
                        }
                        self._local_shadow_names = saved_shadows | closure_params | collect_assigned_and_mutated_names(stmt.body)
                        closure_env: dict[str, AbstractVal] = {}
                        self._walk_stmts_flow(stmt.body, closure_env, None, is_module_top=False)
                    finally:
                        self._summarizing_fn = saved_sum_fn
                        self._local_shadow_names = saved_shadows
                continue

            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                if self.module_info is not None:
                    skey = (getattr(stmt, "lineno", 0), getattr(stmt, "col_offset", 0))
                    for b in self.module_info.stmt_imports.get(skey, ()):
                        self._flow_imports[b.local_name] = b
                        self._dynamic_shadowed.discard(b.local_name)
                        env.pop(b.local_name, None)
                    for ptup, pb in self.module_info.stmt_prefix_imports.get(skey, {}).items():
                        self._flow_prefixes[ptup] = pb
                        self._dynamic_shadowed.discard(ptup[0])
                    for uname in self.module_info.stmt_unbound_names.get(skey, ()):
                        self._flow_imports.pop(uname, None)
                        self._dynamic_shadowed.add(uname)
                        env.pop(uname, None)
                continue

            if isinstance(stmt, ast.Return):
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                if return_vals is not None:
                    loc = _node_loc(self.filename, stmt, opcode="return")
                    if stmt.value is not None:
                        rv = self._eval_expr(stmt.value, env)
                        if isinstance(rv, _BottomVal):
                            return_vals.append(rv)
                        else:
                            rv_prov = extract_prov(rv)
                            ret_step = ExplanationStep(
                                kind=ProvenanceKind.FUNCTION_RETURN,
                                location=loc,
                                expression=f"return {_unparse_expr(stmt.value)}",
                                detail=f"Function '{self._summarizing_fn}' returns {_val_output_summary(rv)}.",
                                output=_val_output_summary(rv),
                                reason_code="function_return",
                                inputs=(rv_prov,) if rv_prov is not None else (),
                            )
                            return_vals.append(_with_prov(rv, ret_step))
                    else:
                        return_vals.append(
                            _UnknownVal(
                                reason="none_return",
                                prov=ExplanationStep(
                                    kind=ProvenanceKind.FUNCTION_RETURN,
                                    location=loc,
                                    expression="return",
                                    detail=f"Function '{self._summarizing_fn}' returns None.",
                                    output="unresolved",
                                    reason_code="none_return",
                                ),
                            )
                        )
                return False

            if isinstance(stmt, ast.Raise):
                for child in ast.iter_child_nodes(stmt):
                    self._visit_expr_for_side_effects(child, env)
                return False

            if isinstance(stmt, ast.Assign):
                self._visit_expr_for_side_effects(stmt.value, env)
                rhs_val = self._eval_expr(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                wn: set[str] = set()
                for target in stmt.targets:
                    assign_target(target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                    if is_module_top or self.module_info is not None:
                        _collect_target_names_fast(target, wn)
                for name_w in wn:
                    self._flow_imports.pop(name_w, None)
                    if is_module_top:
                        self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.AnnAssign):
                stmt_loc = _node_loc(self.filename, stmt)
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = self._eval_expr(stmt.value, env)
                    assign_target(stmt.target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
                if is_module_top or self.module_info is not None:
                    wn = set()
                    _collect_target_names_fast(stmt.target, wn)
                    for name_w in wn:
                        self._flow_imports.pop(name_w, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.AugAssign):
                self._visit_expr_for_side_effects(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                t_name = _unparse_expr(stmt.target)
                prev = env.get(t_name)
                prev_prov = extract_prov(prev) if prev is not None else None
                aug_val = _UnknownVal(
                    reason="augmented_assignment",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                        location=stmt_loc,
                        expression=_unparse_expr(stmt),
                        detail=f"Augmented assignment on '{t_name}' produces a dynamic runtime value.",
                        output="unresolved",
                        reason_code="augmented_assignment",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    ),
                )
                assign_target(stmt.target, aug_val, env)
                if is_module_top or self.module_info is not None:
                    wn = set()
                    _collect_target_names_fast(stmt.target, wn)
                    for name_w in wn:
                        self._flow_imports.pop(name_w, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.Delete):
                stmt_loc = _node_loc(self.filename, stmt)
                wn = set()
                for target in stmt.targets:
                    del_val = _UnknownVal(
                        reason="deleted",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=stmt_loc,
                            expression=f"del {_unparse_expr(target)}",
                            detail=f"Variable '{_unparse_expr(target)}' deleted at line {stmt_loc.line}.",
                            output="unresolved",
                            reason_code="deleted",
                        ),
                    )
                    assign_target(target, del_val, env)
                    if is_module_top or self.module_info is not None:
                        _collect_target_names_fast(target, wn)
                for name_w in wn:
                    self._flow_imports.pop(name_w, None)
                    if is_module_top:
                        self._dynamic_shadowed.add(name_w)
                continue

            if isinstance(stmt, ast.If):
                self._visit_expr_for_side_effects(stmt.test, env)
                static_cond = (
                    _classify_if_test(stmt.test, self.module_info.type_checking_names)
                    if self.module_info is not None
                    else None
                )
                if static_cond is True:
                    if not self._walk_stmts_flow(stmt.body, env, return_vals, is_module_top=is_module_top):
                        return False
                    continue
                if static_cond is False:
                    if not self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=is_module_top):
                        return False
                    continue

                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)

                then_env = dict(env)
                then_falls = self._walk_stmts_flow(
                    stmt.body, then_env, return_vals, is_module_top=is_module_top
                )
                then_imp = dict(self._flow_imports)
                then_pref = dict(self._flow_prefixes)
                then_shad = set(self._dynamic_shadowed)

                self._flow_imports = dict(saved_flow_imp)
                self._flow_prefixes = dict(saved_flow_pref)
                self._dynamic_shadowed = set(saved_dyn_shad)
                else_env = dict(env)
                else_falls = self._walk_stmts_flow(
                    stmt.orelse, else_env, return_vals, is_module_top=is_module_top
                )
                else_imp = dict(self._flow_imports)
                else_pref = dict(self._flow_prefixes)
                else_shad = set(self._dynamic_shadowed)

                falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                if then_falls:
                    falling.append((then_env, then_imp, then_pref, then_shad))
                if else_falls:
                    falling.append((else_env, else_imp, else_pref, else_shad))
                if not self._apply_merged_branches(falling, env, _node_loc(self.filename, stmt)):
                    return False
                continue

            if isinstance(stmt, ast.While):
                loop_loc = _node_loc(self.filename, stmt)
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    prev = env.get(name)
                    prev_prov = extract_prov(prev) if prev is not None else None
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is assigned or mutated inside 'while' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                            inputs=(prev_prov,) if prev_prov is not None else (),
                        ),
                    )
                self._visit_expr_for_side_effects(stmt.test, env)
                loop_env = dict(env)
                self._walk_stmts_flow(stmt.body, loop_env, return_vals, is_module_top=False)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is modified inside 'while' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if stmt.orelse:
                    self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=False)
                continue

            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                loop_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(stmt.iter, env)
                iter_val = self._eval_expr(stmt.iter, env)
                loop_written = collect_assigned_and_mutated_names(stmt.body)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' is assigned or mutated inside 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                assign_target(stmt.target, UNKNOWN_VAL, env)
                loop_env = dict(env)
                if (
                    isinstance(stmt.target, ast.Name)
                    and stmt.target.id not in loop_written
                    and isinstance(iter_val, _SequenceVal)
                    and iter_val.items
                ):
                    joined_item = iter_val.items[0]
                    for item in iter_val.items[1:]:
                        joined_item = join_values(
                            joined_item,
                            item,
                            join_loc=loop_loc,
                            var_name=stmt.target.id,
                            join_kind=ProvenanceKind.LOOP_ITERATION,
                        )
                    if not isinstance(joined_item, _UnknownVal):
                        loop_env[stmt.target.id] = joined_item
                self._walk_stmts_flow(stmt.body, loop_env, return_vals, is_module_top=False)
                for name in loop_written:
                    env[name] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=name,
                            detail=f"Variable '{name}' may vary across iterations of 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if isinstance(stmt.target, ast.Name):
                    env[stmt.target.id] = _UnknownVal(
                        reason="loop_kill",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.LOOP_KILL,
                            location=loop_loc,
                            expression=stmt.target.id,
                            detail=f"Loop variable '{stmt.target.id}' is killed after 'for' loop at line {loop_loc.line}.",
                            output="unresolved",
                            reason_code="loop_kill",
                        ),
                    )
                if stmt.orelse:
                    self._walk_stmts_flow(stmt.orelse, env, return_vals, is_module_top=False)
                continue

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                with_loc = _node_loc(self.filename, stmt)
                for witem in stmt.items:
                    self._visit_expr_for_side_effects(witem.context_expr, env)
                    if witem.optional_vars is not None:
                        assign_target(witem.optional_vars, UNKNOWN_VAL, env, stmt_loc=with_loc)
                        if is_module_top or self.module_info is not None:
                            wn = set()
                            _collect_target_names_fast(witem.optional_vars, wn)
                            for name_w in wn:
                                self._flow_imports.pop(name_w, None)
                                if is_module_top:
                                    self._dynamic_shadowed.add(name_w)
                if not self._walk_stmts_flow(stmt.body, env, return_vals, is_module_top=is_module_top):
                    return False
                continue

            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_f: Any = stmt
                match_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(match_stmt_f.subject, env)
                pre_env = dict(env)
                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)
                match_falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                for case in match_stmt_f.cases:
                    self._flow_imports = dict(saved_flow_imp)
                    self._flow_prefixes = dict(saved_flow_pref)
                    self._dynamic_shadowed = set(saved_dyn_shad)
                    c_env = dict(pre_env)
                    pat_names: set[str] = set()
                    _collect_match_pattern_names(case.pattern, pat_names)
                    for pname in pat_names:
                        c_env[pname] = _UnknownVal(
                            reason="match_pattern_binding",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.ASSIGNMENT,
                                location=match_loc,
                                expression=pname,
                                detail=f"Variable '{pname}' bound by 'match' pattern at line {match_loc.line}.",
                                output="unresolved",
                                reason_code="match_pattern_binding",
                            ),
                        )
                        self._flow_imports.pop(pname, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(pname)
                    if case.guard is not None:
                        self._visit_expr_for_side_effects(case.guard, c_env)
                    if self._walk_stmts_flow(case.body, c_env, return_vals, is_module_top=is_module_top):
                        match_falling.append(
                            (c_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                        )
                if not any(_is_irrefutable_match_case(c) for c in match_stmt_f.cases):
                    match_falling.append((pre_env, saved_flow_imp, saved_flow_pref, saved_dyn_shad))
                if not self._apply_merged_branches(match_falling, env, match_loc):
                    return False
                continue

            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt_f: Any = stmt
                try_loc = _node_loc(self.filename, stmt)
                pre_env = dict(env)
                saved_flow_imp = dict(self._flow_imports)
                saved_flow_pref = dict(self._flow_prefixes)
                saved_dyn_shad = set(self._dynamic_shadowed)
                try_written = collect_assigned_and_mutated_names(try_stmt_f.body)

                try_env = dict(pre_env)
                try_falls = self._walk_stmts_flow(
                    try_stmt_f.body, try_env, return_vals, is_module_top=is_module_top
                )
                if try_falls and try_stmt_f.orelse:
                    try_falls = self._walk_stmts_flow(
                        try_stmt_f.orelse, try_env, return_vals, is_module_top=is_module_top
                    )
                try_falling: list[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]] = []
                if try_falls:
                    try_falling.append(
                        (try_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                    )

                for h in try_stmt_f.handlers:
                    self._flow_imports = dict(saved_flow_imp)
                    self._flow_prefixes = dict(saved_flow_pref)
                    self._dynamic_shadowed = set(saved_dyn_shad)
                    h_env = dict(pre_env)
                    for wname in try_written:
                        prev = h_env.get(wname)
                        prev_prov = extract_prov(prev) if prev is not None else None
                        h_env[wname] = _UnknownVal(
                            reason="try_except_kill",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.DYNAMIC_EXPRESSION,
                                location=try_loc,
                                expression=wname,
                                detail=f"Variable '{wname}' may or may not have been modified before exception at line {try_loc.line}.",
                                output="unresolved",
                                reason_code="try_except_kill",
                                inputs=(prev_prov,) if prev_prov is not None else (),
                            ),
                        )
                        self._flow_imports.pop(wname, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(wname)
                    if h.name:
                        h_env[h.name] = UNKNOWN_VAL
                        self._flow_imports.pop(h.name, None)
                        if is_module_top:
                            self._dynamic_shadowed.add(h.name)
                    if self._walk_stmts_flow(h.body, h_env, return_vals, is_module_top=is_module_top):
                        try_falling.append(
                            (h_env, dict(self._flow_imports), dict(self._flow_prefixes), set(self._dynamic_shadowed))
                        )

                merged_falls = self._apply_merged_branches(try_falling, env, try_loc)
                if try_stmt_f.finalbody:
                    if merged_falls:
                        if not self._walk_stmts_flow(try_stmt_f.finalbody, env, return_vals, is_module_top=is_module_top):
                            return False
                    else:
                        fin_env = dict(pre_env)
                        all_written = try_written | collect_assigned_and_mutated_names(
                            [s for h in try_stmt_f.handlers for s in h.body]
                        )
                        for wname in all_written:
                            fin_env[wname] = UNKNOWN_VAL
                            self._flow_imports.pop(wname, None)
                        self._walk_stmts_flow(try_stmt_f.finalbody, fin_env, return_vals, is_module_top=is_module_top)
                        return False
                elif not merged_falls:
                    return False
                continue

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    if not self._walk_stmts_flow([child], env, return_vals, is_module_top=is_module_top):
                        return False
                else:
                    self._visit_expr_for_side_effects(child, env)
        return True

    def _summarize_single_function(
        self,
        fname: str,
        fn_def: ast.FunctionDef,
        *,
        is_recursive: bool,
        iteration: int = 1,
    ) -> _FunctionSummary:
        param_nodes = [*fn_def.args.posonlyargs, *fn_def.args.args]
        param_names = tuple(a.arg for a in param_nodes)
        if self.module_info is not None and fname in self.module_info.fn_assigned_map:
            global_writes: set[str] = set(self.module_info.fn_globals_map.get(fname, frozenset()))
            local_assigned: set[str] = set(self.module_info.fn_assigned_map[fname]) | global_writes
            fn_imp_names: frozenset[str] = self.module_info.fn_local_import_names_map.get(fname, frozenset())
        else:
            local_assigned = collect_assigned_and_mutated_names(fn_def.body)
            fn_imp_names = frozenset()
            global_writes = set()
            for inner in ast.walk(fn_def):
                if isinstance(inner, ast.Global):
                    global_writes.update(inner.names)

        # Evaluate defaults with immutable module constants (never exposing caller dynamic vars)
        n_defaults = len(fn_def.args.defaults)
        default_vals: list[AbstractVal | None] = [None] * len(param_names)
        if n_defaults > 0:
            offset = len(param_names) - n_defaults
            for i, d_node in enumerate(fn_def.args.defaults):
                default_vals[offset + i] = self._eval_expr(d_node, self._immutable_module_consts)

        fn_loc = _node_loc(self.filename, fn_def, opcode=fname)
        fn_env: dict[str, AbstractVal] = {
            k: v
            for k, v in self._immutable_module_consts.items()
            if k not in param_names and k not in local_assigned and k not in fn_imp_names
        }
        for idx, pname in enumerate(param_names):
            fn_env[pname] = _ParamVal(
                param_idx=idx,
                param_name=pname,
                prov=ExplanationStep(
                    kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                    location=fn_loc,
                    expression=pname,
                    detail=f"Formal parameter '{pname}' of '{fname}'.",
                    output=f"param:{pname}",
                    reason_code=f"__param__:{idx}",
                ),
            )
        if fn_def.args.vararg is not None:
            fn_env[fn_def.args.vararg.arg] = UNKNOWN_VAL
        if fn_def.args.kwarg is not None:
            fn_env[fn_def.args.kwarg.arg] = UNKNOWN_VAL
        for kwarg_node in fn_def.args.kwonlyargs:
            fn_env[kwarg_node.arg] = UNKNOWN_VAL

        collector = _SummaryCollectorAcc()
        saved_acc = self.acc
        saved_sum_fn = self._summarizing_fn
        saved_param_sinks = self._summary_param_sinks
        saved_shadows = self._local_shadow_names
        saved_local_imports = self._active_local_imports
        saved_dyn_shadows = self._dynamic_shadowed
        saved_flow_imp = self._flow_imports
        saved_flow_pref = self._flow_prefixes
        return_vals: list[AbstractVal] = []

        try:
            self.acc = collector
            self._summarizing_fn = fname
            self._summary_param_sinks = []
            self._dynamic_shadowed = set()
            self._active_local_imports = (
                self.module_info.local_import_scopes.get(fname)
                if self.module_info is not None
                else None
            )
            self._local_shadow_names = set(param_names) | local_assigned | {
                a.arg for a in fn_def.args.kwonlyargs
            }
            if fn_def.args.vararg is not None:
                self._local_shadow_names.add(fn_def.args.vararg.arg)
            if fn_def.args.kwarg is not None:
                self._local_shadow_names.add(fn_def.args.kwarg.arg)
            if self.module_info is not None:
                self._flow_imports = {
                    k: v
                    for k, v in self.module_info.name_bindings.items()
                    if k not in self.module_info.rebound_names
                    and k not in self._local_shadow_names
                    and k not in fn_imp_names
                }
                self._flow_prefixes = {
                    k: v
                    for k, v in self.module_info.prefix_bindings.items()
                    if k[0] not in self.module_info.rebound_names
                    and k[0] not in self._local_shadow_names
                    and k[0] not in fn_imp_names
                }
            else:
                self._flow_imports = {}
                self._flow_prefixes = {}

            has_fallthrough = self._walk_stmts_flow(
                fn_def.body,
                fn_env,
                return_vals,
                is_module_top=False,
            )

            if return_vals:
                ret_val = return_vals[0]
                for nxt in return_vals[1:]:
                    ret_val = join_values(
                        ret_val,
                        nxt,
                        join_loc=fn_loc,
                        var_name=f"{fname}()",
                    )
                if has_fallthrough:
                    ret_val = join_values(
                        ret_val,
                        _UnknownVal(
                            reason="implicit_none_return",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.FUNCTION_RETURN,
                                location=fn_loc,
                                expression=f"def {fname}(...)",
                                detail=f"Control flow in '{fname}' can fall through without returning a value.",
                                output="unresolved",
                                reason_code="implicit_none_return",
                            ),
                        ),
                        join_loc=fn_loc,
                        var_name=f"{fname}()",
                    )
            else:
                ret_val = _UnknownVal(
                    reason="no_return",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.FUNCTION_RETURN,
                        location=fn_loc,
                        expression=f"def {fname}(...)",
                        detail=f"Function '{fname}' does not return a content value.",
                        output="unresolved",
                        reason_code="no_return",
                    ),
                )

            return _FunctionSummary(
                name=fname,
                param_names=param_names,
                default_vals=tuple(default_vals),
                has_vararg=fn_def.args.vararg is not None,
                has_kwarg=fn_def.args.kwarg is not None,
                global_writes=tuple(sorted(global_writes)),
                is_recursive=is_recursive,
                return_val=ret_val,
                param_sinks=tuple(self._summary_param_sinks),
                static_content_refs=tuple(collector.content_refs),
                static_unknowns=tuple(collector.unknowns),
                static_inferences=tuple(collector.inferences),
                iteration_count=iteration,
            )
        finally:
            self.acc = saved_acc
            self._summarizing_fn = saved_sum_fn
            self._summary_param_sinks = saved_param_sinks
            self._local_shadow_names = saved_shadows
            self._active_local_imports = saved_local_imports
            self._dynamic_shadowed = saved_dyn_shadows
            self._flow_imports = saved_flow_imp
            self._flow_prefixes = saved_flow_pref

    def _summarize_scc(
        self,
        scc: tuple[str, ...],
        recursive_set: set[str],
    ) -> int:
        is_rec_scc = len(scc) > 1 or any(fname in recursive_set for fname in scc)
        for fname in scc:
            fn_def = self.functions[fname]
            param_names = tuple(a.arg for a in (*fn_def.args.posonlyargs, *fn_def.args.args))
            self.summaries[fname] = _FunctionSummary(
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
            for fname in scc:
                prev = self.summaries[fname]
                new_sum = self._summarize_single_function(
                    fname,
                    self.functions[fname],
                    is_recursive=is_rec_scc,
                    iteration=it,
                )
                self.summaries[fname] = new_sum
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

        if is_rec_scc:
            widen_reason = "non_terminating_recursion" if converged else "recursion_iteration_limit"
            for fname in scc:
                cur = self.summaries[fname]
                widen_ret = (
                    self._widen_bottom(cur.return_val, widen_reason)
                    if (not converged or self._contains_bottom(cur.return_val))
                    else cur.return_val
                )
                if not converged and _depends_on_params(widen_ret):
                    widen_ret = _UnknownVal(reason=widen_reason, prov=extract_prov(widen_ret))
                widen_sinks: list[_ParamSink] = []
                for s in cur.param_sinks:
                    sval = (
                        self._widen_bottom(s.arg_val, widen_reason)
                        if (not converged or self._contains_bottom(s.arg_val))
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
                self.summaries[fname] = _FunctionSummary(
                    name=cur.name,
                    param_names=cur.param_names,
                    default_vals=cur.default_vals,
                    has_vararg=cur.has_vararg,
                    has_kwarg=cur.has_kwarg,
                    global_writes=cur.global_writes,
                    is_recursive=cur.is_recursive,
                    return_val=widen_ret,
                    param_sinks=tuple(widen_sinks),
                    static_content_refs=cur.static_content_refs,
                    static_unknowns=cur.static_unknowns,
                    static_inferences=cur.static_inferences,
                    iteration_count=iters_done,
                )
        return iters_done

    def run_interprocedural(self, tree: ast.Module) -> InterproceduralStats:
        """Build call graph, compute bottom-up SCC summaries, and analyze module."""
        cg = build_call_graph(tree)
        self.call_graph = cg

        fn_defs: dict[str, ast.FunctionDef] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.FunctionDef) and stmt.name in cg.functions:
                fn_defs[stmt.name] = stmt
        self.functions = fn_defs

        self._collect_immutable_module_consts(tree)

        recursive_set = set(cg.recursive_functions)
        total_iterations = 0
        for scc in cg.sccs:
            if all(fname in fn_defs for fname in scc):
                total_iterations += self._summarize_scc(scc, recursive_set)

        env: dict[str, AbstractVal] = {}
        self._walk_stmts_flow(tree.body, env, return_vals=None, is_module_top=True)

        # Emit static refs and parameter-sink diagnostics for uncalled module functions
        for fname in cg.functions:
            self._emit_function_statics_once(fname)
            if fname not in self.called_functions:
                summary = self.summaries[fname]
                fn_loc = _node_loc(self.filename, fn_defs[fname], opcode=fname)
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
                    inst_v = self._instantiate_val(
                        sink.arg_val,
                        uncalled_args,
                        uncalled_provs,
                        fn_loc,
                        fname,
                    )
                    if not isinstance(inst_v, _BottomVal) and sink.allowed is not None:
                        self._apply_resolved_value_at_loc(
                            sink.loc,
                            sink.arg_expr,
                            inst_v,
                            sink.allowed,
                            sink.opcode,
                            skip_add_content_on_match=sink.is_direct_lookup,
                        )

        node_names: set[str] = set(cg.functions)
        for edge in cg.edges:
            node_names.add(edge.caller)
            node_names.add(edge.callee)
        resolved_edges = sum(1 for e in cg.edges if e.resolved)
        stats = InterproceduralStats(
            function_count=len(cg.functions),
            summary_count=len(self.summaries),
            call_graph_nodes=len(node_names),
            call_graph_edges=len(cg.edges),
            resolved_edges=resolved_edges,
            unresolved_edges=len(cg.edges) - resolved_edges,
            recursive_functions=len(cg.recursive_functions),
            scc_count=len(cg.sccs),
            total_iterations=total_iterations,
        )
        self._interproc_stats = stats
        if hasattr(self.acc, "interprocedural_stats"):
            self.acc.interprocedural_stats = stats
        return stats

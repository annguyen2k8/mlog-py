"""Intra-module flow-sensitive Python AST dataflow walker."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from typing import Any

from ._content_dataflow_expr import (
    _AST_MATCH_TYPES,
    _call_name,
    _collect_match_pattern_names,
    _extract_attr_chain,
    _fast_expr_str,
    _is_irrefutable_match_case,
    _node_loc,
    _resolve_content_db_call,
    _unparse_expr,
    _val_output_summary,
    assign_target,
    collect_assigned_and_mutated_names,
    eval_python_expr,
    resolve_lookup_by_id,
)
from ._content_dataflow_interproc import _InterproceduralDataflowMixin
from ._content_dataflow_lattice import (
    _CONTENT_ENUM_CLASSES,
    _LOOKUP_METHODS,
    _MUTATING_METHODS,
    UNKNOWN_VAL,
    AbstractVal,
    CallGraph,
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    InterproceduralStats,
    ProvenanceKind,
    TokenIndexFn,
    _AmbiguousVal,
    _BottomVal,
    _ContentVal,
    _depends_on_params,
    _format_cdef,
    _same_semantic_value,
    _ScalarVal,
    _SequenceVal,
    _UnknownVal,
    _with_prov,
    extract_prov,
    join_envs,
    join_values,
)
from ._content_dataflow_project import (
    _CONDITIONAL_UNBOUND,
    _ConditionalBinding,
    _FunctionSummary,
    _ModuleStaticInfo,
    _ParamSink,
    _ProjectModuleResolution,
    _ResolvedBinding,
)
from .content import ContentDef, ContentType
from .decompiler.content_resolver import allowed_content_types_for_call_arg
from .errors import CompileError
from .mlog_registry import ENUM_CLASS_TO_REGISTRY
from .parser import resolve_content_attr_chain


class _PythonDataflowWalker(_InterproceduralDataflowMixin):
    """Flow-sensitive AST walker integrating direct references and provenance DAG."""

    def __init__(
        self,
        *,
        filename: str,
        content_aliases: set[str],
        collection_aliases: dict[str, str],
        acc: Any,
        token_index_fn: TokenIndexFn,
        non_content_tokens: set[str],
        interprocedural: bool = False,
        module_id: str = "",
        module_info: _ModuleStaticInfo | None = None,
        project_res: _ProjectModuleResolution | None = None,
        shared_summaries: dict[str, _FunctionSummary] | None = None,
        shared_walkers: dict[str, _PythonDataflowWalker] | None = None,
        shared_module_consts: dict[str, dict[str, AbstractVal]] | None = None,
        shared_called: set[str] | None = None,
        shared_emitted_functions: set[str] | None = None,
        shared_emitted_sinks: set[tuple[Any, ...]] | None = None,
        accs_by_file: dict[str, Any] | None = None,
    ) -> None:
        self.filename = filename
        self.content_aliases = content_aliases
        self.collection_aliases = collection_aliases
        self.acc = acc
        self.token_index_fn = token_index_fn
        self.non_content_tokens = non_content_tokens
        self.interprocedural = interprocedural
        self.module_id = module_id
        self.module_info = module_info
        self.project_res = project_res
        self.shared_walkers = shared_walkers
        self.shared_module_consts = shared_module_consts
        self._accs_by_file = accs_by_file

        self.functions: dict[str, ast.FunctionDef] = {}
        self.called_functions: set[str] = shared_called if shared_called is not None else set()
        self.active_functions: set[str] = set()

        # Interprocedural call graph & summary state
        self.call_graph: CallGraph | None = project_res.call_graph if project_res is not None else None
        self.summaries: dict[str, _FunctionSummary] = (
            shared_summaries if shared_summaries is not None else {}
        )
        self._emitted_functions: set[str] = (
            shared_emitted_functions if shared_emitted_functions is not None else set()
        )
        self._emitted_sinks: set[tuple[Any, ...]] = (
            shared_emitted_sinks if shared_emitted_sinks is not None else set()
        )
        self._summarizing_fn: str | None = None
        self._summary_param_sinks: list[_ParamSink] = []
        self._local_shadow_names: set[str] = set()
        self._dynamic_shadowed: set[str] = set()
        self._active_local_imports: tuple[dict[str, _ResolvedBinding], dict[tuple[str, ...], _ResolvedBinding]] | None = None
        self._flow_imports: dict[str, Any] = {}
        self._flow_prefixes: dict[tuple[str, ...], Any] = {}
        self._last_call_vals: dict[int, AbstractVal] = {}
        self._immutable_module_consts: dict[str, AbstractVal] = {}
        self._interproc_stats: InterproceduralStats | None = None
        self._visited_closures: set[tuple[int, int]] = set()
        self._in_module_top_level: bool = False

    def _fn_key(self, mod_id: str, fname: str) -> str:
        return f"{mod_id}:{fname}" if self.module_id else fname

    def _target_acc_for(self, loc: ContentReferenceLocation) -> Any | None:
        if self._summarizing_fn is not None or self._accs_by_file is None:
            return self.acc
        return self._accs_by_file.get(loc.filename)

    def _emit_content(self, cdef: ContentDef, loc: ContentReferenceLocation) -> None:
        acc = self._target_acc_for(loc)
        if acc is not None:
            acc.add_content(cdef, loc)

    def _emit_unknown(
        self,
        *,
        token: str,
        reason: str,
        message: str,
        loc: ContentReferenceLocation,
        candidates: tuple[ContentDef, ...] = (),
    ) -> None:
        acc = self._target_acc_for(loc)
        if acc is not None:
            acc.add_unknown(
                token=token,
                reason=reason,
                message=message,
                loc=loc,
                candidates=candidates,
            )

    def _emit_inference(self, record: ContentInferenceRecord) -> None:
        acc = self._target_acc_for(record.location)
        if acc is not None:
            acc.add_inference(record)

    def _eval_expr(
        self,
        node: ast.AST,
        env: dict[str, AbstractVal],
    ) -> AbstractVal:
        use_ip = self.interprocedural
        use_xm = use_ip and self.project_res is not None
        return eval_python_expr(
            node,
            env,
            self.content_aliases,
            self.collection_aliases,
            self.filename,
            self.token_index_fn,
            call_resolver=self._call_resolver if use_ip else None,
            name_resolver=self._name_resolver if use_xm else None,
            attr_resolver=self._attr_resolver if use_xm else None,
        )

    def _resolve_import_member(
        self,
        mod_id: str,
        member: str,
    ) -> _ResolvedBinding | None:
        if self.project_res is None:
            return None
        visited: set[tuple[str, str]] = set()
        cur_mod = mod_id
        cur_sym = member
        while True:
            if (cur_mod, cur_sym) in visited:
                return None
            visited.add((cur_mod, cur_sym))
            info = self.project_res.modules_by_id.get(cur_mod)
            if info is None:
                return None
            if cur_sym in info.fn_names and cur_sym not in info.rebound_names:
                return _ResolvedBinding(
                    kind="function",
                    local_name=cur_sym,
                    target_module=cur_mod,
                    target_symbol=cur_sym,
                )
            if cur_sym in info.const_candidates and cur_sym not in info.rebound_names:
                return _ResolvedBinding(
                    kind="constant",
                    local_name=cur_sym,
                    target_module=cur_mod,
                    target_symbol=cur_sym,
                )
            if cur_sym in info.name_bindings and cur_sym not in info.rebound_names:
                b = info.name_bindings[cur_sym]
                if b.kind == "module":
                    return b
                if b.target_symbol is not None:
                    cur_mod = b.target_module
                    cur_sym = b.target_symbol
                    continue
            return None

    def _resolve_chain_in_scope(
        self,
        parts: list[str],
    ) -> _ResolvedBinding | _ConditionalBinding | None:
        if not parts or self.module_info is None or self.project_res is None:
            return None
        root = parts[0]
        if root in self._local_shadow_names or root in self._dynamic_shadowed:
            return None
        in_fn = self._summarizing_fn is not None

        def _lookup_name_slot(name: str) -> Any:
            if name in self._flow_imports:
                return self._flow_imports[name]
            l_names = self._active_local_imports[0] if self._active_local_imports is not None else None
            if l_names and name in l_names:
                return l_names[name]
            if not self._in_module_top_level and (
                name in self.module_info.name_bindings  # type: ignore[union-attr]
                and (not in_fn or name not in self.module_info.rebound_names)  # type: ignore[union-attr]
            ):
                return self.module_info.name_bindings[name]  # type: ignore[union-attr]
            return None

        def _lookup_prefix_slot(ptup: tuple[str, ...]) -> Any:
            if ptup in self._flow_prefixes:
                return self._flow_prefixes[ptup]
            l_prefixes = self._active_local_imports[1] if self._active_local_imports is not None else None
            if l_prefixes and ptup in l_prefixes:
                return l_prefixes[ptup]
            if (
                not self._in_module_top_level
                and ptup in self.module_info.prefix_bindings  # type: ignore[union-attr]
                and not (in_fn and ptup[0] in self.module_info.rebound_names)  # type: ignore[union-attr]
            ):
                return self.module_info.prefix_bindings[ptup]  # type: ignore[union-attr]
            return None

        if len(parts) == 1:
            slot = _lookup_name_slot(root)
            if slot is _CONDITIONAL_UNBOUND:
                return None
            if isinstance(slot, (_ResolvedBinding, _ConditionalBinding)):
                return slot
            if f"{self.module_id}:{root}" in self.summaries:
                return _ResolvedBinding(
                    kind="function",
                    local_name=root,
                    target_module=self.module_id,
                    target_symbol=root,
                )
            return None

        # Multi-part attribute chain (`pkg.sub.attr` or `mod.attr`)
        prefix_tuple = tuple(parts[:-1])
        sym_name = parts[-1]
        p_slot = _lookup_prefix_slot(prefix_tuple)
        if p_slot is _CONDITIONAL_UNBOUND:
            return None
        if isinstance(p_slot, (_ResolvedBinding, _ConditionalBinding)):
            p_cands = p_slot.bindings if isinstance(p_slot, _ConditionalBinding) else (p_slot,)
            res_list: list[_ResolvedBinding] = []
            for pb in p_cands:
                resolved = self._resolve_import_member(pb.target_module, sym_name)
                if resolved is not None and resolved.kind != "module":
                    res_list.append(
                        _ResolvedBinding(
                            kind=resolved.kind,
                            local_name=sym_name,
                            target_module=resolved.target_module,
                            target_symbol=resolved.target_symbol,
                            import_loc=pb.import_loc,
                            import_expr=pb.import_expr,
                        )
                    )
            if not res_list:
                return None
            return res_list[0] if len(res_list) == 1 else _ConditionalBinding(sym_name, tuple(res_list))

        root_slot = _lookup_name_slot(root)
        if root_slot is _CONDITIONAL_UNBOUND or not isinstance(root_slot, (_ResolvedBinding, _ConditionalBinding)):
            return None
        root_cands = root_slot.bindings if isinstance(root_slot, _ConditionalBinding) else (root_slot,)
        fin_list: list[_ResolvedBinding] = []
        for cur_b in root_cands:
            if cur_b.kind != "module":
                continue
            cur_mod = cur_b.target_module
            ok_chain = True
            for seg in parts[1:-1]:
                nxt = self._resolve_import_member(cur_mod, seg)
                if nxt is None or nxt.kind != "module":
                    ok_chain = False
                    break
                cur_mod = nxt.target_module
            if ok_chain:
                fin = self._resolve_import_member(cur_mod, sym_name)
                if fin is not None and fin.kind != "module":
                    fin_list.append(
                        _ResolvedBinding(
                            kind=fin.kind,
                            local_name=sym_name,
                            target_module=fin.target_module,
                            target_symbol=fin.target_symbol,
                            import_loc=cur_b.import_loc,
                            import_expr=cur_b.import_expr,
                        )
                    )
        if not fin_list:
            return None
        return fin_list[0] if len(fin_list) == 1 else _ConditionalBinding(sym_name, tuple(fin_list))

    def _eval_const_binding(
        self,
        b: _ResolvedBinding,
        node: ast.AST,
        expr_label: str,
        detail_fmt: str,
    ) -> AbstractVal | None:
        if self.shared_module_consts is None or b.kind != "constant" or b.target_symbol is None:
            return None
        cval = self.shared_module_consts.get(b.target_module, {}).get(b.target_symbol)
        if cval is None:
            return None
        prev_p = extract_prov(cval)
        step = ExplanationStep(
            kind=ProvenanceKind.IMPORT_BINDING,
            location=b.import_loc or _node_loc(self.filename, node, opcode="import"),
            expression=b.import_expr or expr_label,
            detail=detail_fmt.format(target=f"{b.target_module}.{b.target_symbol}"),
            output=_val_output_summary(cval),
            reason_code="import_binding",
            inputs=(prev_p,) if prev_p is not None else (),
        )
        return _with_prov(cval, step)

    def _name_resolver(
        self,
        name: str,
        node: ast.Name,
        env: dict[str, AbstractVal],
    ) -> AbstractVal | None:
        if self.shared_module_consts is None:
            return None
        resolved = self._resolve_chain_in_scope([name])
        if resolved is None:
            return None
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        vals: list[AbstractVal] = []
        for b in cands:
            v = self._eval_const_binding(
                b, node, name, f"Imported constant '{name}' resolved from '{{target}}'."
            )
            if v is not None:
                vals.append(v)
        if not vals:
            return None
        out_v = vals[0]
        if len(vals) > 1:
            loc = _node_loc(self.filename, node)
            for nxt in vals[1:]:
                out_v = join_values(out_v, nxt, join_loc=loc, var_name=name)
        return out_v

    def _attr_resolver(
        self,
        node: ast.Attribute,
        env: dict[str, AbstractVal],
    ) -> AbstractVal | None:
        if self.shared_module_consts is None:
            return None
        parts = _extract_attr_chain(node)
        if parts is None or len(parts) < 2 or parts[0] in env:
            return None
        resolved = self._resolve_chain_in_scope(parts)
        if resolved is None:
            return None
        expr_label = ".".join(parts)
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        vals: list[AbstractVal] = []
        for b in cands:
            v = self._eval_const_binding(
                b, node, expr_label, f"Accessed imported constant '{expr_label}' from '{{target}}'."
            )
            if v is not None:
                vals.append(v)
        if not vals:
            return None
        out_v = vals[0]
        if len(vals) > 1:
            loc = _node_loc(self.filename, node)
            for nxt in vals[1:]:
                out_v = join_values(out_v, nxt, join_loc=loc, var_name=expr_label)
        return out_v

    def _resolve_call_targets(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> list[tuple[str, _ResolvedBinding | None]]:
        if not self.interprocedural:
            return []
        if self.module_id == "":
            func_name = _call_name(node.func)
            if (
                isinstance(node.func, ast.Name)
                and func_name is not None
                and func_name in self.summaries
                and func_name not in self._local_shadow_names
            ):
                return [(func_name, None)]
            return []
        parts = _extract_attr_chain(node.func)
        if parts is None:
            return []
        if parts[0] in self._local_shadow_names or parts[0] in self._dynamic_shadowed:
            return []
        resolved = self._resolve_chain_in_scope(parts)
        if resolved is None:
            return []
        cands = resolved.bindings if isinstance(resolved, _ConditionalBinding) else (resolved,)
        targets: list[tuple[str, _ResolvedBinding | None]] = []
        for b in cands:
            if b.kind != "function" or b.target_symbol is None:
                continue
            ckey = f"{b.target_module}:{b.target_symbol}"
            if ckey not in self.summaries:
                continue
            imp_b = b if b.target_module != self.module_id or b.import_loc is not None else None
            targets.append((ckey, imp_b))
        return targets

    def _resolve_call_target(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> tuple[str, _ResolvedBinding | None] | None:
        targets = self._resolve_call_targets(node, env)
        return targets[0] if len(targets) == 1 else None

    def _call_resolver(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> AbstractVal | None:
        cached = self._last_call_vals.pop(id(node), None)
        if cached is not None:
            return cached
        targets = self._resolve_call_targets(node, env)
        if not targets:
            return None
        if len(targets) == 1:
            ckey, imp_b = targets[0]
            return self._resolve_interprocedural_call(
                node, env, canonical_key=ckey, import_binding=imp_b, eval_only=True
            )
        loc = _node_loc(self.filename, node)
        joined = self._resolve_interprocedural_call(
            node, env, canonical_key=targets[0][0], import_binding=targets[0][1], eval_only=True
        )
        for ckey, imp_b in targets[1:]:
            nxt = self._resolve_interprocedural_call(
                node, env, canonical_key=ckey, import_binding=imp_b, eval_only=True
            )
            joined = join_values(joined, nxt, join_loc=loc, var_name=_fast_expr_str(node))
        return joined

    def _record_at_token(
        self,
        token: str,
        allowed: tuple[ContentType, ...] | None,
        loc: ContentReferenceLocation,
    ) -> None:
        if token in self.non_content_tokens:
            return
        if allowed is not None and len(allowed) == 0:
            return
        all_matches = self.token_index_fn().get(token, ())
        if not all_matches:
            self._emit_unknown(
                token=token,
                reason="unknown_token",
                message=f"Token '{token}' is not a known Mindustry content token (may be modded or unsupported).",
                loc=loc,
            )
            return
        filtered = (
            tuple(m for m in all_matches if m.content_type in allowed)
            if allowed is not None
            else all_matches
        )
        if len(filtered) == 0:
            expected = ", ".join(t.value for t in (allowed or ()))
            actual = ", ".join(m.content_type.value for m in all_matches)
            self._emit_unknown(
                token=token,
                reason="category_mismatch",
                message=f"Token '{token}' has content type '{actual}', expected {expected}.",
                loc=loc,
                candidates=all_matches,
            )
            return
        if len(filtered) > 1:
            self._emit_unknown(
                token=token,
                reason="ambiguous_token",
                message=f"Token '{token}' matches multiple content definitions.",
                loc=loc,
                candidates=filtered,
            )
            return
        self._emit_content(filtered[0], loc)

    def _record_direct_attr(
        self,
        node: ast.Attribute,
        allowed: tuple[ContentType, ...] | None,
        opcode: str | None,
    ) -> bool:
        loc = _node_loc(self.filename, node, opcode=opcode)
        expr_text = _unparse_expr(node)
        try:
            resolved = resolve_content_attr_chain(
                node,
                self.content_aliases,
                self.collection_aliases,
                self.filename,
            )
        except CompileError as exc:
            self.acc.add_unknown(
                token=expr_text,
                reason="unknown_token",
                message=str(exc),
                loc=loc,
            )
            return True

        if resolved is not None:
            kind, _coll, cdef, _prop = resolved
            if kind in ("def", "prop") and cdef is not None:
                direct_step = ExplanationStep(
                    kind=ProvenanceKind.DIRECT_REFERENCE,
                    location=loc,
                    expression=expr_text,
                    detail=f"Direct Mindustry content reference '{expr_text}' -> {_format_cdef(cdef)}.",
                    output=_format_cdef(cdef),
                    reason_code="direct_content_attr",
                )
                if allowed is not None and cdef.content_type not in allowed:
                    expected = (
                        ", ".join(t.value for t in allowed)
                        if allowed
                        else "a non-content runtime value"
                    )
                    self.acc.add_unknown(
                        token=cdef.mlog_token or cdef.name,
                        reason="category_mismatch",
                        message=(
                            f"Content '{cdef.name}' ({cdef.content_type.value}) is incompatible "
                            f"with '{opcode or 'call'}': expected {expected}."
                        ),
                        loc=loc,
                        candidates=(cdef,),
                    )
                else:
                    self.acc.add_content(cdef, loc)
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=cdef,
                            candidates=(cdef,),
                            allowed_types=allowed,
                            reason="direct_content_attr",
                            provenance=direct_step,
                        )
                    )
            return True

        if isinstance(node.value, ast.Name) and node.value.id in _CONTENT_ENUM_CLASSES:
            reg = ENUM_CLASS_TO_REGISTRY.get(node.value.id)
            if reg is None:
                return False
            entry = reg.by_source_name.get(node.attr.upper())
            if entry is None:
                self.acc.add_unknown(
                    token=f"{node.value.id}.{node.attr}",
                    reason="unknown_token",
                    message=f"Unknown {node.value.id} member '{node.attr}'.",
                    loc=loc,
                )
                return True
            self._record_at_token(entry.mlog_token, allowed, loc)
            matches = self.token_index_fn().get(entry.mlog_token, ())
            if len(matches) == 1 and (allowed is None or matches[0].content_type in allowed):
                enum_step = ExplanationStep(
                    kind=ProvenanceKind.ENUM_REFERENCE,
                    location=loc,
                    expression=expr_text,
                    detail=f"Enum reference '{expr_text}' resolves to {_format_cdef(matches[0])}.",
                    output=_format_cdef(matches[0]),
                    reason_code="direct_enum_member",
                )
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=matches[0],
                        candidates=(matches[0],),
                        allowed_types=allowed,
                        reason="direct_enum_member",
                        provenance=enum_step,
                    )
                )
            return True

        return False

    def _apply_resolved_value_at_arg(
        self,
        arg: ast.AST,
        val: AbstractVal,
        allowed: tuple[ContentType, ...] | None,
        opcode: str,
        *,
        skip_add_content_on_match: bool = False,
    ) -> None:
        loc = _node_loc(self.filename, arg, opcode=opcode)
        expr_text = _unparse_expr(arg)
        self._apply_resolved_value_at_loc(
            loc,
            expr_text,
            val,
            allowed,
            opcode,
            skip_add_content_on_match=skip_add_content_on_match,
        )

    def _apply_resolved_value_at_loc(
        self,
        loc: ContentReferenceLocation,
        expr_text: str,
        val: AbstractVal,
        allowed: tuple[ContentType, ...] | None,
        opcode: str,
        *,
        skip_add_content_on_match: bool = False,
    ) -> None:
        val_prov = extract_prov(val)
        inputs = (val_prov,) if val_prov is not None else ()

        if isinstance(val, _ContentVal):
            cdef = val.cdef
            call_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=f"Passed '{expr_text}' (resolved to {_format_cdef(cdef)}) into '{opcode}'.",
                output=_format_cdef(cdef),
                reason_code="dataflow_resolved",
                inputs=inputs,
            )
            if allowed is not None and cdef.content_type not in allowed:
                expected = (
                    ", ".join(t.value for t in allowed)
                    if allowed
                    else "a non-content runtime value"
                )
                self._emit_unknown(
                    token=cdef.mlog_token or cdef.name,
                    reason="category_mismatch",
                    message=(
                        f"Content '{cdef.name}' ({cdef.content_type.value}) is incompatible "
                        f"with '{opcode}': expected {expected}."
                    ),
                    loc=loc,
                    candidates=(cdef,),
                )
                self._emit_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=cdef,
                        candidates=(cdef,),
                        allowed_types=allowed,
                        reason="category_mismatch",
                        provenance=call_step,
                    )
                )
            elif not skip_add_content_on_match:
                self._emit_content(cdef, loc)
                self._emit_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=cdef,
                        candidates=(cdef,),
                        allowed_types=allowed,
                        reason="dataflow_resolved",
                        provenance=call_step,
                    )
                )
            return

        if isinstance(val, _AmbiguousVal):
            cand_sources = (
                tuple((_format_cdef(c), cp) for c, cp in val.candidate_provs)
                if val.candidate_provs
                else (val_prov.candidate_sources if val_prov is not None else ())
            )
            amb_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=(
                    f"Argument '{expr_text}' to '{opcode}' is ambiguous across branches: "
                    + ", ".join(_format_cdef(c) for c in val.candidates)
                    + "."
                ),
                output=_val_output_summary(val),
                reason_code="branching_or_iteration_merge",
                inputs=inputs,
                candidate_sources=cand_sources,
            )
            self._emit_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.AMBIGUOUS,
                    location=loc,
                    candidates=val.candidates,
                    allowed_types=allowed,
                    reason="branching_or_iteration_merge",
                    provenance=amb_step,
                )
            )
            return

        if isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
            if opcode not in ("print", "format", "printchar", "select") and allowed is not None and len(allowed) > 0:
                self._record_at_token(val.value, allowed, loc)
                token_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=f"{opcode}(..., {expr_text}, ...)",
                    detail=f"Argument '{expr_text}' propagates token literal '{val.value}' into '{opcode}'.",
                    output=val.value,
                    reason_code="token_literal_propagation",
                    inputs=inputs,
                )
                matches = self.token_index_fn().get(val.value, ())
                if len(matches) == 1:
                    self._emit_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=matches[0],
                            candidates=(matches[0],),
                            allowed_types=allowed,
                            reason="token_literal_propagation",
                            provenance=token_step,
                        )
                    )
                elif not matches:
                    self._emit_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            allowed_types=allowed,
                            reason="unknown_token",
                            provenance=token_step,
                        )
                    )
            return

        if allowed is not None and len(allowed) > 0 and opcode not in ("print", "format", "printchar", "select"):
            reason = val.reason if isinstance(val, _UnknownVal) else "non_content_scalar"
            unres_step = ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=loc,
                expression=f"{opcode}(..., {expr_text}, ...)",
                detail=f"Argument '{expr_text}' to '{opcode}' could not be resolved ({reason}).",
                output="unresolved",
                reason_code=reason,
                inputs=inputs,
            )
            self._emit_inference(
                ContentInferenceRecord(
                    expression=expr_text,
                    status=InferenceStatus.UNRESOLVED,
                    location=loc,
                    allowed_types=allowed,
                    reason=reason,
                    provenance=unres_step,
                )
            )

    def _visit_expr_for_side_effects(
        self,
        node: ast.AST,
        env: dict[str, AbstractVal],
    ) -> None:
        """Scan an expression for direct references, nested calls, and mutating calls."""
        if isinstance(node, ast.Attribute):
            if self._record_direct_attr(node, allowed=None, opcode=None):
                return
            self._visit_expr_for_side_effects(node.value, env)
            return

        if isinstance(node, ast.Call):
            self._handle_call(node, env)
            return

        if isinstance(node, ast.NamedExpr):
            self._visit_expr_for_side_effects(node.value, env)
            rhs_val = self._eval_expr(node.value, env)
            stmt_loc = _node_loc(self.filename, node)
            assign_target(node.target, rhs_val, env, rhs_node=node.value, stmt_loc=stmt_loc)
            if self._in_module_top_level or self.module_info is not None:
                self._flow_imports.pop(node.target.id, None)
                if self._in_module_top_level:
                    self._dynamic_shadowed.add(node.target.id)
            return

        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            comp_env = dict(env)
            for gen in node.generators:
                self._visit_expr_for_side_effects(gen.iter, comp_env)
                assign_target(gen.target, UNKNOWN_VAL, comp_env)
                for if_clause in gen.ifs:
                    self._visit_expr_for_side_effects(if_clause, comp_env)
            if isinstance(node, ast.DictComp):
                self._visit_expr_for_side_effects(node.key, comp_env)
                if node.value is not None:
                    self._visit_expr_for_side_effects(node.value, comp_env)
            else:
                self._visit_expr_for_side_effects(node.elt, comp_env)
            # Propagate any walrus (:=) bindings out of the comprehension conservatively
            comp_loc = _node_loc(self.filename, node)
            for sub in ast.walk(node):
                if isinstance(sub, ast.NamedExpr):
                    walrus_kill = _UnknownVal(
                        reason="comprehension_walrus",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=comp_loc,
                            expression=sub.target.id,
                            detail=f"Variable '{sub.target.id}' assigned via walrus operator inside comprehension.",
                            output="unresolved",
                            reason_code="comprehension_walrus",
                        ),
                    )
                    env[sub.target.id] = walrus_kill
                    self._flow_imports.pop(sub.target.id, None)
                    if self._in_module_top_level:
                        self._dynamic_shadowed.add(sub.target.id)
            return

        for child in ast.iter_child_nodes(node):
            self._visit_expr_for_side_effects(child, env)

    def _handle_call(
        self,
        node: ast.Call,
        env: dict[str, AbstractVal],
    ) -> None:
        # Interprocedural summary-based dispatch (intra-module or cross-module)
        call_targets = self._resolve_call_targets(node, env)
        if call_targets:
            if len(call_targets) == 1:
                ckey, imp_b = call_targets[0]
                self._resolve_interprocedural_call(
                    node, env, canonical_key=ckey, import_binding=imp_b, eval_only=False
                )
            else:
                loc = _node_loc(self.filename, node)
                joined = self._resolve_interprocedural_call(
                    node, env, canonical_key=call_targets[0][0], import_binding=call_targets[0][1], eval_only=False
                )
                for ckey, imp_b in call_targets[1:]:
                    nxt = self._resolve_interprocedural_call(
                        node, env, canonical_key=ckey, import_binding=imp_b, eval_only=False
                    )
                    joined = join_values(joined, nxt, join_loc=loc, var_name=_fast_expr_str(node))
                self._last_call_vals[id(node)] = joined
            return

        func_name = _call_name(node.func)
        if func_name is None:
            for child in ast.iter_child_nodes(node):
                self._visit_expr_for_side_effects(child, env)
            return

        # Track container mutation methods (e.g. lst.append(...), lst.clear())
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.attr in _MUTATING_METHODS
        ):
            target_var = node.func.value.id
            prev = env.get(target_var)
            prev_prov = extract_prov(prev) if prev is not None else None
            mut_loc = _node_loc(self.filename, node, opcode=func_name)
            kill_step = ExplanationStep(
                kind=ProvenanceKind.MUTATION_KILL,
                location=mut_loc,
                expression=_unparse_expr(node),
                detail=f"Container '{target_var}' mutated by '.{node.func.attr}(...)', invalidating static element knowledge.",
                output="unresolved",
                reason_code="mutation_kill",
                inputs=(prev_prov,) if prev_prov is not None else (),
            )
            env[target_var] = _UnknownVal(reason="mutation_kill", prov=kill_step)

        # Resolve deterministic lookup.<cat>(...)
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "lookup"
            and node.func.attr in _LOOKUP_METHODS
        ):
            loc = _node_loc(self.filename, node, opcode=func_name)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

            if len(node.args) in (1, 2) and not node.keywords:
                idx_val = self._eval_expr(node.args[0], env)
                idx_prov = extract_prov(idx_val)
                inputs = (idx_prov,) if idx_prov is not None else ()
                expr_text = _unparse_expr(node)
                if isinstance(idx_val, _ScalarVal) and isinstance(idx_val.value, int) and not isinstance(idx_val.value, bool):
                    found = resolve_lookup_by_id(node.func.attr, idx_val.value)
                    if found is not None:
                        step = ExplanationStep(
                            kind=ProvenanceKind.LOOKUP,
                            location=loc,
                            expression=expr_text,
                            detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' mapped to {_format_cdef(found)}.",
                            output=_format_cdef(found),
                            reason_code="literal_integer_lookup",
                            inputs=inputs,
                        )
                        self.acc.add_content(found, loc)
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=expr_text,
                                status=InferenceStatus.RESOLVED,
                                location=loc,
                                resolved=found,
                                candidates=(found,),
                                reason="literal_integer_lookup",
                                provenance=step,
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env[node.args[1].id] = _ContentVal(found, prov=step)
                    else:
                        step = ExplanationStep(
                            kind=ProvenanceKind.LOOKUP,
                            location=loc,
                            expression=expr_text,
                            detail=f"Integer lookup 'lookup.{node.func.attr}({idx_val.value})' is outside vanilla Mindustry IDs.",
                            output="unresolved",
                            reason_code="lookup_out_of_range",
                            inputs=inputs,
                        )
                        self.acc.add_inference(
                            ContentInferenceRecord(
                                expression=expr_text,
                                status=InferenceStatus.UNRESOLVED,
                                location=loc,
                                reason="lookup_out_of_range",
                                provenance=step,
                            )
                        )
                        if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                            env[node.args[1].id] = _UnknownVal(reason="lookup_out_of_range", prov=step)
                else:
                    step = ExplanationStep(
                        kind=ProvenanceKind.LOOKUP,
                        location=loc,
                        expression=expr_text,
                        detail=f"Lookup index '{_unparse_expr(node.args[0])}' is dynamic/unresolved.",
                        output="unresolved",
                        reason_code="dynamic_lookup_index",
                        inputs=inputs,
                    )
                    self.acc.add_inference(
                        ContentInferenceRecord(
                            expression=expr_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="dynamic_lookup_index",
                            provenance=step,
                        )
                    )
                    if len(node.args) == 2 and isinstance(node.args[1], ast.Name):
                        env[node.args[1].id] = _UnknownVal(reason="dynamic_lookup_index", prov=step)
            return

        db_val = _resolve_content_db_call(
            node,
            env,
            self.content_aliases,
            self.collection_aliases,
            self.filename,
            self.token_index_fn,
            call_resolver=self._call_resolver if self.interprocedural else None,
        )
        if db_val is not None:
            loc = _node_loc(self.filename, node, opcode=func_name)
            expr_text = _unparse_expr(node)
            if isinstance(db_val, _ContentVal):
                self.acc.add_content(db_val.cdef, loc)
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.RESOLVED,
                        location=loc,
                        resolved=db_val.cdef,
                        candidates=(db_val.cdef,),
                        reason="literal_registry_lookup",
                        provenance=db_val.prov,
                    )
                )
            elif isinstance(db_val, _UnknownVal):
                self.acc.add_inference(
                    ContentInferenceRecord(
                        expression=expr_text,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason=db_val.reason,
                        provenance=db_val.prov,
                    )
                )
            return

        # User-defined helper function call in the same module (intraprocedural mode)
        if not self.interprocedural and func_name in self.functions and func_name not in self.active_functions:
            fn_def = self.functions[func_name]
            self.called_functions.add(func_name)
            for arg in node.args:
                self._visit_expr_for_side_effects(arg, env)
            for kw in node.keywords:
                self._visit_expr_for_side_effects(kw.value, env)

            call_loc = _node_loc(self.filename, node, opcode=func_name)
            fn_env = dict(env)
            local_assigned = collect_assigned_and_mutated_names(fn_def.body)
            for lname in local_assigned:
                fn_env.pop(lname, None)
            param_names = [a.arg for a in fn_def.args.args]
            for pname in param_names:
                fn_env.pop(pname, None)
            for idx, pname in enumerate(param_names):
                if idx < len(node.args):
                    arg_val = eval_python_expr(
                        node.args[idx], env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    arg_prov = extract_prov(arg_val)
                    prop_step = ExplanationStep(
                        kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                        location=call_loc,
                        expression=f"{func_name}({pname}={_unparse_expr(node.args[idx])})",
                        detail=(
                            f"Propagated argument {idx} ('{_unparse_expr(node.args[idx])}') "
                            f"to parameter '{pname}' of '{func_name}'."
                        ),
                        output=_val_output_summary(arg_val),
                        reason_code="argument_propagation",
                        inputs=(arg_prov,) if arg_prov is not None else (),
                    )
                    fn_env[pname] = _with_prov(arg_val, prop_step)
            for kw in node.keywords:
                if kw.arg is not None and kw.arg in param_names:
                    kw_val = eval_python_expr(
                        kw.value, env, self.content_aliases, self.collection_aliases, self.filename, self.token_index_fn
                    )
                    kw_prov = extract_prov(kw_val)
                    prop_step = ExplanationStep(
                        kind=ProvenanceKind.ARGUMENT_PROPAGATION,
                        location=call_loc,
                        expression=f"{func_name}({kw.arg}={_unparse_expr(kw.value)})",
                        detail=f"Propagated keyword argument '{kw.arg}' to '{func_name}'.",
                        output=_val_output_summary(kw_val),
                        reason_code="argument_propagation",
                        inputs=(kw_prov,) if kw_prov is not None else (),
                    )
                    fn_env[kw.arg] = _with_prov(kw_val, prop_step)

            self.active_functions.add(func_name)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(func_name)

            # Kill module variables declared global inside the function
            for inner in ast.walk(fn_def):
                if isinstance(inner, ast.Global):
                    for gname in inner.names:
                        env[gname] = _UnknownVal(
                            reason="global_mutation",
                            prov=ExplanationStep(
                                kind=ProvenanceKind.MUTATION_KILL,
                                location=call_loc,
                                expression=gname,
                                detail=f"Global variable '{gname}' may be modified by '{func_name}()'.",
                                output="unresolved",
                                reason_code="global_mutation",
                            ),
                        )
            return

        total = len(node.args)
        for idx, arg in enumerate(node.args):
            allowed = allowed_content_types_for_call_arg(func_name, idx, total)
            if isinstance(arg, ast.Attribute) and self._record_direct_attr(
                arg, allowed=allowed, opcode=func_name
            ):
                continue
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.startswith("@")
                and func_name not in ("print", "format", "printchar", "select")
                and allowed is not None
                and len(allowed) > 0
            ):
                loc = _node_loc(self.filename, arg, opcode=func_name)
                self._record_at_token(arg.value, allowed, loc)
                continue

            # For nested calls/subscripts/names, first visit nested side effects
            self._visit_expr_for_side_effects(arg, env)
            if allowed is not None and not isinstance(arg, ast.Constant):
                val = self._eval_expr(arg, env)
                is_direct_lookup = isinstance(arg, ast.Call) and (
                    (
                        isinstance(arg.func, ast.Attribute)
                        and isinstance(arg.func.value, ast.Name)
                        and arg.func.value.id == "lookup"
                    )
                    or _resolve_content_db_call(
                        arg,
                        env,
                        self.content_aliases,
                        self.collection_aliases,
                        self.filename,
                        self.token_index_fn,
                        call_resolver=self._call_resolver if self.interprocedural else None,
                    )
                    is not None
                )
                if self._summarizing_fn is not None and _depends_on_params(val):
                    loc = _node_loc(self.filename, arg, opcode=func_name)
                    sig = _ParamSink(
                        opcode=func_name,
                        arg_expr=_unparse_expr(arg),
                        arg_val=val,
                        allowed=allowed,
                        loc=loc,
                        is_direct_lookup=is_direct_lookup,
                    )
                    if not any(
                        prev.opcode == sig.opcode
                        and prev.loc == sig.loc
                        and _same_semantic_value(prev.arg_val, sig.arg_val)
                        for prev in self._summary_param_sinks
                    ):
                        self._summary_param_sinks.append(sig)
                elif not isinstance(val, _BottomVal):
                    self._apply_resolved_value_at_arg(
                        arg, val, allowed, func_name, skip_add_content_on_match=is_direct_lookup
                    )

        for kw in node.keywords:
            self._visit_expr_for_side_effects(kw.value, env)

    def _kill_nonlocals_in_nested(self, fn_node: ast.AST, env: dict[str, AbstractVal]) -> None:
        """Conservatively kill outer variables declared ``nonlocal`` inside a nested function."""
        fn_loc = _node_loc(self.filename, fn_node)
        for inner in ast.walk(fn_node):
            if isinstance(inner, ast.Nonlocal):
                for nname in inner.names:
                    prev = env.get(nname)
                    prev_prov = extract_prov(prev) if prev is not None else None
                    env[nname] = _UnknownVal(
                        reason="nonlocal_mutation",
                        prov=ExplanationStep(
                            kind=ProvenanceKind.MUTATION_KILL,
                            location=fn_loc,
                            expression=nname,
                            detail=f"Variable '{nname}' may be modified via 'nonlocal' in nested function.",
                            output="unresolved",
                            reason_code="nonlocal_mutation",
                            inputs=(prev_prov,) if prev_prov is not None else (),
                        ),
                    )

    @staticmethod
    def _merge_two_flow_maps(
        m1: dict[str, Any],
        s1: set[str],
        m2: dict[str, Any],
        s2: set[str],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for k in m1.keys() | m2.keys():
            if k in s1 or k in s2 or k not in m1 or k not in m2:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            v1, v2 = m1[k], m2[k]
            if v1 is _CONDITIONAL_UNBOUND or v2 is _CONDITIONAL_UNBOUND:
                merged[k] = _CONDITIONAL_UNBOUND
                continue
            c1 = v1.bindings if isinstance(v1, _ConditionalBinding) else (v1,)
            c2 = v2.bindings if isinstance(v2, _ConditionalBinding) else (v2,)
            by_tgt: dict[tuple[str, str, str | None], _ResolvedBinding] = {}
            for b in (*c1, *c2):
                by_tgt.setdefault((b.kind, b.target_module, b.target_symbol), b)
            uniq = tuple(by_tgt.values())
            merged[k] = uniq[0] if len(uniq) == 1 else _ConditionalBinding(uniq[0].local_name, uniq)
        return merged

    @staticmethod
    def _merge_two_prefix_maps(
        p1: dict[tuple[str, ...], Any],
        s1: set[str],
        p2: dict[tuple[str, ...], Any],
        s2: set[str],
    ) -> dict[tuple[str, ...], Any]:
        merged: dict[tuple[str, ...], Any] = {}
        for kp in p1.keys() | p2.keys():
            if kp[0] in s1 or kp[0] in s2 or kp not in p1 or kp not in p2:
                merged[kp] = _CONDITIONAL_UNBOUND
                continue
            v1p, v2p = p1[kp], p2[kp]
            if v1p is _CONDITIONAL_UNBOUND or v2p is _CONDITIONAL_UNBOUND:
                merged[kp] = _CONDITIONAL_UNBOUND
                continue
            c1p = v1p.bindings if isinstance(v1p, _ConditionalBinding) else (v1p,)
            c2p = v2p.bindings if isinstance(v2p, _ConditionalBinding) else (v2p,)
            by_tgt_p: dict[tuple[str, str, str | None], _ResolvedBinding] = {}
            for bp in (*c1p, *c2p):
                by_tgt_p.setdefault((bp.kind, bp.target_module, bp.target_symbol), bp)
            uniq_p = tuple(by_tgt_p.values())
            merged[kp] = uniq_p[0] if len(uniq_p) == 1 else _ConditionalBinding(kp[0], uniq_p)
        return merged

    def _apply_merged_branches(
        self,
        branches: Sequence[tuple[dict[str, AbstractVal], dict[str, Any], dict[tuple[str, ...], Any], set[str]]],
        env: dict[str, AbstractVal],
        join_loc: ContentReferenceLocation,
    ) -> bool:
        """Merge falling-through control-flow branch states into *env* and flow imports."""
        if not branches:
            return False
        cur_env, cur_imp, cur_pref, cur_shad = branches[0]
        for b_env, b_imp, b_pref, b_shad in branches[1:]:
            cur_env = join_envs(cur_env, b_env, join_loc=join_loc)
            merged_imp = self._merge_two_flow_maps(cur_imp, cur_shad, b_imp, b_shad)
            merged_pref = self._merge_two_prefix_maps(cur_pref, cur_shad, b_pref, b_shad)
            cur_shad = (cur_shad | b_shad) - {
                k for k, v in merged_imp.items() if v is not _CONDITIONAL_UNBOUND
            }
            cur_imp = merged_imp
            cur_pref = merged_pref
        env.clear()
        env.update(cur_env)
        self._flow_imports = cur_imp
        self._flow_prefixes = cur_pref
        self._dynamic_shadowed = cur_shad
        return True

    def walk_stmts(
        self,
        stmts: Sequence[ast.stmt],
        env: dict[str, AbstractVal],
    ) -> None:
        """Walk statements sequentially, updating *env* and provenance in lexical order."""
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not self.active_functions and isinstance(stmt, ast.FunctionDef):
                    self.functions[stmt.name] = stmt
                else:
                    self._kill_nonlocals_in_nested(stmt, env)
                    self.walk_stmts(stmt.body, {})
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

            if isinstance(stmt, ast.Assign):
                self._visit_expr_for_side_effects(stmt.value, env)
                rhs_val = self._eval_expr(stmt.value, env)
                stmt_loc = _node_loc(self.filename, stmt)
                for target in stmt.targets:
                    assign_target(target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                continue

            if isinstance(stmt, ast.AnnAssign):
                stmt_loc = _node_loc(self.filename, stmt)
                if stmt.value is not None:
                    self._visit_expr_for_side_effects(stmt.value, env)
                    rhs_val = self._eval_expr(stmt.value, env)
                    assign_target(stmt.target, rhs_val, env, rhs_node=stmt.value, stmt_loc=stmt_loc)
                else:
                    assign_target(stmt.target, UNKNOWN_VAL, env, stmt_loc=stmt_loc)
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
                continue

            if isinstance(stmt, ast.Delete):
                stmt_loc = _node_loc(self.filename, stmt)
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
                continue

            if isinstance(stmt, ast.If):
                self._visit_expr_for_side_effects(stmt.test, env)
                then_env = dict(env)
                else_env = dict(env)
                self.walk_stmts(stmt.body, then_env)
                self.walk_stmts(stmt.orelse, else_env)
                merged = join_envs(then_env, else_env, join_loc=_node_loc(self.filename, stmt))
                env.clear()
                env.update(merged)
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
                self.walk_stmts(stmt.body, loop_env)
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
                    self.walk_stmts(stmt.orelse, env)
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

                self.walk_stmts(stmt.body, loop_env)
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
                    self.walk_stmts(stmt.orelse, env)
                continue

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                with_loc = _node_loc(self.filename, stmt)
                for witem in stmt.items:
                    self._visit_expr_for_side_effects(witem.context_expr, env)
                    if witem.optional_vars is not None:
                        assign_target(witem.optional_vars, UNKNOWN_VAL, env, stmt_loc=with_loc)
                self.walk_stmts(stmt.body, env)
                continue

            if _AST_MATCH_TYPES and isinstance(stmt, _AST_MATCH_TYPES):
                match_stmt_w: Any = stmt
                match_loc = _node_loc(self.filename, stmt)
                self._visit_expr_for_side_effects(match_stmt_w.subject, env)
                pre_env = dict(env)
                branch_envs: list[dict[str, AbstractVal]] = []
                for case in match_stmt_w.cases:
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
                    if case.guard is not None:
                        self._visit_expr_for_side_effects(case.guard, c_env)
                    self.walk_stmts(case.body, c_env)
                    branch_envs.append(c_env)
                if not any(_is_irrefutable_match_case(c) for c in match_stmt_w.cases):
                    branch_envs.append(pre_env)
                if branch_envs:
                    cur_env = branch_envs[0]
                    for b_env in branch_envs[1:]:
                        cur_env = join_envs(cur_env, b_env, join_loc=match_loc)
                    env.clear()
                    env.update(cur_env)
                continue

            if isinstance(stmt, ast.Try) or type(stmt).__name__ == "TryStar":
                try_stmt_w: Any = stmt
                try_loc = _node_loc(self.filename, stmt)
                pre_env = dict(env)
                try_written = collect_assigned_and_mutated_names(try_stmt_w.body)
                try_env = dict(pre_env)
                self.walk_stmts(try_stmt_w.body, try_env)
                if try_stmt_w.orelse:
                    self.walk_stmts(try_stmt_w.orelse, try_env)
                branch_envs = [try_env]
                for h in try_stmt_w.handlers:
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
                    if h.name:
                        h_env[h.name] = UNKNOWN_VAL
                    self.walk_stmts(h.body, h_env)
                    branch_envs.append(h_env)
                cur_env = branch_envs[0]
                for b_env in branch_envs[1:]:
                    cur_env = join_envs(cur_env, b_env, join_loc=try_loc)
                env.clear()
                env.update(cur_env)
                if try_stmt_w.finalbody:
                    self.walk_stmts(try_stmt_w.finalbody, env)
                continue

            if isinstance(stmt, ast.Expr):
                self._visit_expr_for_side_effects(stmt.value, env)
                continue

            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    self.walk_stmts([child], env)
                else:
                    self._visit_expr_for_side_effects(child, env)

    def analyze_uncalled_functions(self) -> None:
        """Analyze any FunctionDef never invoked at module level with unknown params."""
        for fname, fn_def in self.functions.items():
            if fname in self.called_functions:
                continue
            fn_env: dict[str, AbstractVal] = {}
            self.active_functions.add(fname)
            try:
                self.walk_stmts(fn_def.body, fn_env)
            finally:
                self.active_functions.remove(fname)

"""Flow-sensitive MLOG IR dataflow analyzer for Mindustry content."""

from __future__ import annotations

from typing import Any

from ._content_dataflow_expr import (
    _val_output_summary,
    resolve_at_token_value,
    resolve_lookup_by_id,
)
from ._content_dataflow_lattice import (
    _LOOKUP_METHODS,
    UNKNOWN_VAL,
    AbstractVal,
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    ProvenanceKind,
    TokenIndexFn,
    _AmbiguousVal,
    _ContentVal,
    _format_cdef,
    _ScalarVal,
    _UnknownVal,
    _with_prov,
    extract_prov,
    join_envs,
)
from .content import ContentType
from .decompiler.content_resolver import _get_token_index, allowed_content_types_for_arg
from .decompiler.parser import parse_mlog
from .decompiler.semantics import get_instruction_dest_vars


def _parse_int_literal(token: str) -> int | None:
    if not token:
        return None
    if token.startswith(("0x", "-0x", "+0x", "0X", "-0X", "+0X")):
        return None
    try:
        return int(token)
    except ValueError:
        return None


def analyze_mlog_with_dataflow(
    source: str,
    filename: str,
    acc: Any,
    *,
    token_index_fn: TokenIndexFn = _get_token_index,
    non_content_tokens: set[str] = frozenset(),  # type: ignore[assignment]
) -> None:
    """Run flow-sensitive `.mlog` content analysis with jump/loop awareness and provenance."""
    instructions = parse_mlog(source, filename=filename)
    if not instructions:
        return

    written_at: dict[int, set[str]] = {}
    for instr in instructions:
        written_at[instr.address] = set(get_instruction_dest_vars(instr))

    loop_kills: dict[int, tuple[set[str], ContentReferenceLocation]] = {}
    for instr in instructions:
        if instr.opcode == "jump" and instr.args:
            try:
                target = int(instr.args[0])
            except ValueError:
                target = -1
            if 0 <= target <= instr.address:
                killed_set, _ = loop_kills.get(
                    target,
                    (
                        set(),
                        ContentReferenceLocation(
                            filename=filename,
                            line=instr.loc.line,
                            column=0,
                            address=instr.address,
                            opcode=instr.opcode,
                            context=instr.raw_text,
                        ),
                    ),
                )
                for addr in range(target, instr.address + 1):
                    killed_set.update(written_at.get(addr, ()))
                loop_kills[target] = (
                    killed_set,
                    ContentReferenceLocation(
                        filename=filename,
                        line=instr.loc.line,
                        column=0,
                        address=instr.address,
                        opcode=instr.opcode,
                        context=instr.raw_text,
                    ),
                )

    def _classify_token(
        token: str,
        allowed: tuple[ContentType, ...] | None,
        loc: ContentReferenceLocation,
    ) -> None:
        if token in non_content_tokens:
            return
        if allowed is not None and len(allowed) == 0:
            return
        all_matches = token_index_fn().get(token, ())
        if not all_matches:
            acc.add_unknown(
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
            acc.add_unknown(
                token=token,
                reason="category_mismatch",
                message=f"Token '{token}' has content type '{actual}', expected {expected}.",
                loc=loc,
                candidates=all_matches,
            )
            return
        if len(filtered) > 1:
            acc.add_unknown(
                token=token,
                reason="ambiguous_token",
                message=f"Token '{token}' matches multiple content definitions.",
                loc=loc,
                candidates=filtered,
            )
            return
        acc.add_content(filtered[0], loc)

    def _eval_mlog_arg(
        arg: str,
        cur_env: dict[str, AbstractVal],
        loc: ContentReferenceLocation,
    ) -> AbstractVal:
        if arg.startswith("@"):
            if arg in non_content_tokens:
                return UNKNOWN_VAL
            return resolve_at_token_value(arg, token_index_fn, loc=loc)
        int_val = _parse_int_literal(arg)
        if int_val is not None:
            return _ScalarVal(
                int_val,
                prov=ExplanationStep(
                    kind=ProvenanceKind.SCALAR_LITERAL,
                    location=loc,
                    expression=arg,
                    detail=f"Integer literal {int_val}.",
                    output=str(int_val),
                    reason_code="scalar_literal",
                ),
            )
        if len(arg) >= 2 and arg.startswith('"') and arg.endswith('"'):
            return _ScalarVal(arg[1:-1])
        return cur_env.get(arg, UNKNOWN_VAL)

    env: dict[str, AbstractVal] = {}
    pending_joins: dict[int, list[dict[str, AbstractVal]]] = {}
    fallthrough_active = True

    for instr in instructions:
        addr = instr.address
        loc = ContentReferenceLocation(
            filename=filename,
            line=instr.loc.line,
            column=0,
            address=addr,
            opcode=instr.opcode,
            context=instr.raw_text,
        )

        incoming = pending_joins.pop(addr, None)
        if incoming is not None:
            if not fallthrough_active:
                merged_env = dict(incoming[0])
                for branch_env in incoming[1:]:
                    merged_env = join_envs(
                        merged_env,
                        branch_env,
                        join_loc=loc,
                        join_kind=ProvenanceKind.MLOG_JUMP_MERGE,
                    )
                env = merged_env
            else:
                for branch_env in incoming:
                    env = join_envs(
                        env,
                        branch_env,
                        join_loc=loc,
                        join_kind=ProvenanceKind.MLOG_JUMP_MERGE,
                    )
            fallthrough_active = True
        elif not fallthrough_active:
            env = {}
            fallthrough_active = True

        if addr in loop_kills:
            killed_vars, back_loc = loop_kills[addr]
            for var_name in killed_vars:
                prev = env.get(var_name)
                prev_prov = extract_prov(prev) if prev is not None else None
                env[var_name] = _UnknownVal(
                    reason="mlog_loop_kill",
                    prov=ExplanationStep(
                        kind=ProvenanceKind.LOOP_KILL,
                        location=back_loc,
                        expression=var_name,
                        detail=f"Register '{var_name}' is modified inside jump loop targeting address {addr}.",
                        output="unresolved",
                        reason_code="mlog_loop_kill",
                        inputs=(prev_prov,) if prev_prov is not None else (),
                    ),
                )

        # Check content-typed input arguments (both literal @tokens and dataflow variables)
        for idx, arg in enumerate(instr.args):
            allowed = allowed_content_types_for_arg(instr.opcode, idx, instr.args)
            if allowed is None or len(allowed) == 0:
                continue
            if arg.startswith("@"):
                _classify_token(arg, allowed, loc)
                continue
            if _parse_int_literal(arg) is not None or (arg.startswith('"') and arg.endswith('"')):
                continue
            val = env.get(arg, UNKNOWN_VAL)
            val_prov = extract_prov(val)
            inputs = (val_prov,) if val_prov is not None else ()
            if isinstance(val, _ContentVal):
                call_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Instruction '{instr.opcode}' uses register '{arg}' -> {_format_cdef(val.cdef)}.",
                    output=_format_cdef(val.cdef),
                    reason_code="mlog_dataflow_resolved",
                    inputs=inputs,
                )
                if val.cdef.content_type not in allowed:
                    expected = (
                        ", ".join(t.value for t in allowed)
                        if allowed
                        else "a non-content runtime value"
                    )
                    acc.add_unknown(
                        token=val.cdef.mlog_token or val.cdef.name,
                        reason="category_mismatch",
                        message=f"Variable '{arg}' holds '{val.cdef.content_type.value}' ({val.cdef.name}), expected {expected}.",
                        loc=loc,
                        candidates=(val.cdef,),
                    )
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=arg,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=val.cdef,
                            candidates=(val.cdef,),
                            allowed_types=allowed,
                            reason="category_mismatch",
                            provenance=call_step,
                        )
                    )
                else:
                    acc.add_content(val.cdef, loc)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=arg,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=val.cdef,
                            candidates=(val.cdef,),
                            allowed_types=allowed,
                            reason="mlog_dataflow_resolved",
                            provenance=call_step,
                        )
                    )
            elif isinstance(val, _AmbiguousVal):
                cand_sources = (
                    tuple((_format_cdef(c), cp) for c, cp in val.candidate_provs)
                    if val.candidate_provs
                    else (val_prov.candidate_sources if val_prov is not None else ())
                )
                amb_step = ExplanationStep(
                    kind=ProvenanceKind.CALL_ARGUMENT,
                    location=loc,
                    expression=instr.raw_text,
                    detail=(
                        f"Register '{arg}' at '{instr.opcode}' is ambiguous across jump branches: "
                        + ", ".join(_format_cdef(c) for c in val.candidates)
                        + "."
                    ),
                    output=_val_output_summary(val),
                    reason_code="mlog_branch_merge",
                    inputs=inputs,
                    candidate_sources=cand_sources,
                )
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.AMBIGUOUS,
                        location=loc,
                        candidates=val.candidates,
                        allowed_types=allowed,
                        reason="mlog_branch_merge",
                        provenance=amb_step,
                    )
                )
            elif isinstance(val, _ScalarVal) and isinstance(val.value, str) and val.value.startswith("@"):
                if instr.opcode not in ("set", "select", "jump", "print", "printchar", "format"):
                    _classify_token(val.value, allowed, loc)
            elif instr.opcode not in ("set", "select", "jump", "print", "printchar", "format", "setprop", "sensor"):
                reason = val.reason if isinstance(val, _UnknownVal) else "mlog_unresolved_variable"
                unres_step = (
                    val_prov
                    if val_prov is not None
                    else ExplanationStep(
                        kind=ProvenanceKind.UNINITIALIZED,
                        location=loc,
                        expression=arg,
                        detail=f"Register '{arg}' has no static content assignment before '{instr.opcode}'.",
                        output="unresolved",
                        reason_code="mlog_unresolved_variable",
                    )
                )
                if val_prov is not None:
                    unres_step = ExplanationStep(
                        kind=ProvenanceKind.CALL_ARGUMENT,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"Register '{arg}' at '{instr.opcode}' is unresolved ({reason}).",
                        output="unresolved",
                        reason_code=reason,
                        inputs=(val_prov,),
                    )
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=arg,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        allowed_types=allowed,
                        reason=reason,
                        provenance=unres_step,
                    )
                )

        # Update variable environment for instructions that write registers
        if instr.opcode == "set" and len(instr.args) >= 2:
            dest, src_arg = instr.args[0], instr.args[1]
            new_val = _eval_mlog_arg(src_arg, env, loc)
            src_prov = extract_prov(new_val)
            is_alias = src_arg in env and not src_arg.startswith("@") and _parse_int_literal(src_arg) is None
            set_kind = ProvenanceKind.ALIAS if is_alias else ProvenanceKind.MLOG_SET
            if isinstance(new_val, _UnknownVal):
                kill_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_REGISTER_KILL,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Register '{dest}' set from unresolved source '{src_arg}'.",
                    output="unresolved",
                    reason_code="mlog_unresolved_set",
                    inputs=(src_prov,) if src_prov is not None else (),
                )
                env[dest] = _UnknownVal(reason="mlog_unresolved_set", prov=kill_step)
            else:
                set_step = ExplanationStep(
                    kind=set_kind,
                    location=loc,
                    expression=instr.raw_text,
                    detail=(
                        f"Register alias '{dest} <- {src_arg}' ({_val_output_summary(new_val)})."
                        if is_alias
                        else f"Set register '{dest}' to {_val_output_summary(new_val)}."
                    ),
                    output=_val_output_summary(new_val),
                    reason_code="mlog_alias" if is_alias else "mlog_set",
                    inputs=(src_prov,) if src_prov is not None else (),
                )
                env[dest] = _with_prov(new_val, set_step)
        elif instr.opcode == "lookup" and len(instr.args) >= 3:
            cat_arg, dest, idx_arg = instr.args[0], instr.args[1], instr.args[2]
            idx_val = _eval_mlog_arg(idx_arg, env, loc)
            idx_prov = extract_prov(idx_val)
            inputs = (idx_prov,) if idx_prov is not None else ()
            if (
                cat_arg in _LOOKUP_METHODS
                and isinstance(idx_val, _ScalarVal)
                and isinstance(idx_val.value, int)
                and not isinstance(idx_val.value, bool)
            ):
                found = resolve_lookup_by_id(cat_arg, idx_val.value)
                if found is not None:
                    lk_step = ExplanationStep(
                        kind=ProvenanceKind.MLOG_LOOKUP,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"mlog lookup '{cat_arg} {idx_val.value}' resolved to {_format_cdef(found)}.",
                        output=_format_cdef(found),
                        reason_code="mlog_literal_lookup",
                        inputs=inputs,
                    )
                    env[dest] = _ContentVal(found, prov=lk_step)
                    acc.add_content(found, loc)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.RESOLVED,
                            location=loc,
                            resolved=found,
                            candidates=(found,),
                            reason="mlog_literal_lookup",
                            provenance=lk_step,
                        )
                    )
                else:
                    lk_step = ExplanationStep(
                        kind=ProvenanceKind.MLOG_LOOKUP,
                        location=loc,
                        expression=instr.raw_text,
                        detail=f"mlog lookup '{cat_arg} {idx_val.value}' is outside vanilla Mindustry IDs.",
                        output="unresolved",
                        reason_code="lookup_out_of_range",
                        inputs=inputs,
                    )
                    env[dest] = _UnknownVal(reason="lookup_out_of_range", prov=lk_step)
                    acc.add_inference(
                        ContentInferenceRecord(
                            expression=instr.raw_text,
                            status=InferenceStatus.UNRESOLVED,
                            location=loc,
                            reason="lookup_out_of_range",
                            provenance=lk_step,
                        )
                    )
            else:
                lk_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_LOOKUP,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"mlog lookup index '{idx_arg}' is dynamic/unresolved.",
                    output="unresolved",
                    reason_code="dynamic_lookup_index",
                    inputs=inputs,
                )
                env[dest] = _UnknownVal(reason="dynamic_lookup_index", prov=lk_step)
                acc.add_inference(
                    ContentInferenceRecord(
                        expression=instr.raw_text,
                        status=InferenceStatus.UNRESOLVED,
                        location=loc,
                        reason="dynamic_lookup_index",
                        provenance=lk_step,
                    )
                )
        else:
            for dest_var in written_at.get(addr, ()):
                prev = env.get(dest_var)
                prev_prov = extract_prov(prev) if prev is not None else None
                kill_step = ExplanationStep(
                    kind=ProvenanceKind.MLOG_REGISTER_KILL,
                    location=loc,
                    expression=instr.raw_text,
                    detail=f"Register '{dest_var}' overwritten by '{instr.opcode}' instruction.",
                    output="unresolved",
                    reason_code="mlog_register_kill",
                    inputs=(prev_prov,) if prev_prov is not None else (),
                )
                env[dest_var] = _UnknownVal(reason="mlog_register_kill", prov=kill_step)

        # Propagate forward jump edges
        if instr.opcode == "jump" and instr.args:
            try:
                target = int(instr.args[0])
            except ValueError:
                target = -1
            if target > addr:
                pending_joins.setdefault(target, []).append(dict(env))
            cond = instr.args[1] if len(instr.args) > 1 else ""
            if cond == "always":
                fallthrough_active = False

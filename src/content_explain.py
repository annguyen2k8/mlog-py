"""Provenance-based explanation API for static Content Analysis and Validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from .content_dataflow import (
    ContentInferenceRecord,
    ContentReferenceLocation,
    ExplanationStep,
    InferenceStatus,
    ProvenanceKind,
)

if TYPE_CHECKING:
    from .content_analyzer import ContentDependencyReport, ProjectContentReport
    from .content_validator import (
        ContentDiagnostic,
        ContentValidationReport,
        ProjectValidationReport,
    )


def _flatten_steps(root: Optional[ExplanationStep]) -> Tuple[ExplanationStep, ...]:
    """Flatten a causal provenance DAG in deterministic origin-to-sink order."""
    if root is None:
        return ()
    if not root.inputs:
        return (root,)
    if len(root.inputs) == 1 and not root.inputs[0].inputs:
        return (root.inputs[0], root)

    ordered: List[ExplanationStep] = []
    seen_ids: Set[int] = set()
    stack: List[Tuple[ExplanationStep, bool]] = [(root, False)]

    while stack:
        step, expanded = stack.pop()
        sid = id(step)
        if expanded:
            ordered.append(step)
            continue
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        stack.append((step, True))
        for inp in reversed(step.inputs):
            if id(inp) not in seen_ids:
                stack.append((inp, False))

    return tuple(ordered)


@dataclass(frozen=True)
class InferenceExplanation:
    """Structured explanation for a single ContentInferenceRecord."""

    record: ContentInferenceRecord
    status: InferenceStatus
    expression: str
    location: ContentReferenceLocation
    summary: str
    reason_code: str
    steps: Tuple[ExplanationStep, ...]
    candidate_origins: Tuple[Tuple[str, Tuple[ExplanationStep, ...]], ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        payload: Dict[str, Any] = {
            "expression": self.expression,
            "status": self.status.value,
            "location": self.location.to_dict(),
            "reason_code": self.reason_code,
            "summary": self.summary,
            "steps": [step.to_dict(include_inputs=False) for step in self.steps],
        }
        if self.candidate_origins:
            payload["candidate_origins"] = [
                {
                    "candidate": cand,
                    "steps": [s.to_dict(include_inputs=False) for s in csteps],
                }
                for cand, csteps in self.candidate_origins
            ]
        return payload

    def to_markdown(self) -> str:
        """Format this inference explanation as readable Markdown."""
        lines: List[str] = [
            f"### `{self.expression}` ({self.status.value.upper()}) at `{self.location.filename}:{self.location.line}`",
            "",
            f"- **Summary**: {self.summary}",
            f"- **Reason**: `{self.reason_code}`",
        ]
        if self.steps:
            lines.append("- **Provenance chain**:")
            for idx, step in enumerate(self.steps, start=1):
                lines.append(
                    f"  {idx}. `[{step.kind.value}]` `{step.location.filename}:{step.location.line}`: {step.detail}"
                )
        if self.candidate_origins:
            lines.append("- **Candidate origins**:")
            for cand, csteps in self.candidate_origins:
                origin_loc = csteps[-1].location if csteps else self.location
                lines.append(
                    f"  - `{cand}` <- `{origin_loc.filename}:{origin_loc.line}` ({csteps[-1].detail if csteps else 'branch'})"
                )
        lines.append("")
        return "\n".join(lines)


@dataclass(frozen=True)
class DiagnosticExplanation:
    """Structured explanation linking a ContentDiagnostic back to inference provenance."""

    diagnostic: "ContentDiagnostic"
    summary: str
    rule_reason: str
    linked_inferences: Tuple[InferenceExplanation, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "code": self.diagnostic.code,
            "severity": self.diagnostic.severity.value,
            "file": self.diagnostic.file,
            "line": self.diagnostic.line,
            "message": self.diagnostic.message,
            "rule_reason": self.rule_reason,
            "summary": self.summary,
            "related_contents": list(self.diagnostic.related_contents),
            "suggestion": self.diagnostic.suggestion,
            "linked_inferences": [inf.to_dict() for inf in self.linked_inferences],
        }

    def to_markdown(self) -> str:
        """Format this diagnostic explanation as readable Markdown."""
        loc_str = f"{self.diagnostic.file}:{self.diagnostic.line}" if self.diagnostic.line is not None else self.diagnostic.file
        lines: List[str] = [
            f"### `{self.diagnostic.code}` [{self.diagnostic.severity.value.upper()}] at `{loc_str}`",
            "",
            f"- **Summary**: {self.summary}",
            f"- **Rule**: `{self.rule_reason}`",
            f"- **Message**: {self.diagnostic.message}",
        ]
        if self.diagnostic.suggestion:
            lines.append(f"- **Suggestion**: {self.diagnostic.suggestion}")
        if self.linked_inferences:
            lines.append("- **Linked inference provenance**:")
            for inf in self.linked_inferences:
                lines.append(f"  - `{inf.expression}` ({inf.status.value}): {inf.summary}")
                for idx, step in enumerate(inf.steps, start=1):
                    lines.append(
                        f"    {idx}. `[{step.kind.value}]` `{step.location.filename}:{step.location.line}`: {step.detail}"
                    )
                if inf.candidate_origins:
                    for cand, csteps in inf.candidate_origins:
                        src_desc = csteps[-1].detail if csteps else "branch"
                        src_line = csteps[-1].location.line if csteps else inf.location.line
                        lines.append(
                            f"    - candidate `{cand}` <- line {src_line}: {src_desc}"
                        )
        lines.append("")
        return "\n".join(lines)


@dataclass(frozen=True)
class AnalysisTrace:
    """Combined provenance trace of inferences and/or diagnostics without re-parsing."""

    inference_explanations: Tuple[InferenceExplanation, ...] = ()
    diagnostic_explanations: Tuple[DiagnosticExplanation, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "inference_explanations": [inf.to_dict() for inf in self.inference_explanations],
            "diagnostic_explanations": [diag.to_dict() for diag in self.diagnostic_explanations],
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        """Serialize the analysis trace to JSON."""
        return json.dumps(self.to_dict(), indent=indent)

    def to_markdown(self) -> str:
        """Format the analysis trace as a structured Markdown section."""
        lines: List[str] = ["## Explanations", ""]
        if self.diagnostic_explanations:
            for d_exp in self.diagnostic_explanations:
                lines.append(d_exp.to_markdown())
        if self.inference_explanations:
            for i_exp in self.inference_explanations:
                lines.append(i_exp.to_markdown())
        if not self.diagnostic_explanations and not self.inference_explanations:
            lines.append("No provenance explanations available for this report.")
            lines.append("")
        return "\n".join(lines)


def explain_inference(record: ContentInferenceRecord) -> InferenceExplanation:
    """Build an :class:`InferenceExplanation` from a :class:`ContentInferenceRecord`.

    Operates strictly on the provenance DAG already attached to *record*,
    without re-parsing or re-running analysis.
    """
    steps = _flatten_steps(record.provenance)
    if not steps and record.provenance is None:
        # Synthesize a single conservative step when record has no attached DAG
        steps = (
            ExplanationStep(
                kind=ProvenanceKind.CALL_ARGUMENT,
                location=record.location,
                expression=record.expression,
                detail=f"Inference recorded with reason '{record.reason or record.status.value}'.",
                output=record.resolved.name if record.resolved is not None else record.status.value,
                reason_code=record.reason or record.status.value,
            ),
        )

    candidate_origins: Tuple[Tuple[str, Tuple[ExplanationStep, ...]], ...] = ()
    if record.provenance is not None and record.provenance.candidate_sources:
        candidate_origins = tuple(
            (cand_label, _flatten_steps(src_step))
            for cand_label, src_step in record.provenance.candidate_sources
        )

    reason_code = record.reason or (steps[-1].reason_code if steps else record.status.value)

    if record.status == InferenceStatus.RESOLVED and record.resolved is not None:
        cdef = record.resolved
        tok = f" ({cdef.mlog_token})" if cdef.mlog_token else ""
        summary = (
            f"Resolved '{record.expression}' to {cdef.content_type.value}:{cdef.name}{tok} "
            f"via {len(steps)} provenance step(s)."
        )
    elif record.status == InferenceStatus.AMBIGUOUS:
        cand_names = ", ".join(c.mlog_token or c.name for c in record.candidates)
        summary = (
            f"Expression '{record.expression}' is ambiguous across control-flow paths; "
            f"valid static candidates: {cand_names}."
        )
    else:
        tail_detail = steps[-1].detail if steps else "insufficient static information"
        summary = f"Expression '{record.expression}' is unresolved ({reason_code}): {tail_detail}"

    return InferenceExplanation(
        record=record,
        status=record.status,
        expression=record.expression,
        location=record.location,
        summary=summary,
        reason_code=reason_code,
        steps=steps,
        candidate_origins=candidate_origins,
    )


_RULE_REASON_BY_CODE: Dict[str, str] = {
    "MLOG-C001": "category_mismatch",
    "MLOG-C002": "invalid_content_category",
    "MLOG-C003": "unavailable_dsl_content_in_v160_7",
    "MLOG-C004": "ambiguous_token",
    "MLOG-C005": "skipped_or_unreadable_file",
    "MLOG-C010": "unknown_or_modded_token",
    "MLOG-C011": "non_buildable_or_privileged_ucontrol_build",
    "MLOG-C012": "opposite_status_effects_applied",
    "MLOG-C013": "mixed_exclusive_planet_content",
    "MLOG-C015": "project_mixed_exclusive_planet_content",
    "MLOG-C016": "ambiguous_branch_with_incompatible_candidate",
    "MLOG-C020": "status_effect_affinity",
    "MLOG-C021": "liquid_or_weather_status_link",
    "MLOG-C022": "block_construction_requirement_match",
    "MLOG-C023": "tech_tree_parent_child_link",
    "MLOG-C024": "privileged_world_processor_block",
    "MLOG-C025": "ambiguous_branch_all_candidates_valid",
}


def _record_labels(rec: ContentInferenceRecord) -> Set[str]:
    labels: Set[str] = set()
    if rec.resolved is not None:
        labels.add(rec.resolved.name)
        if rec.resolved.mlog_token:
            labels.add(rec.resolved.mlog_token)
    for c in rec.candidates:
        labels.add(c.name)
        if c.mlog_token:
            labels.add(c.mlog_token)
    return labels


def _match_inferences_for_diagnostic(
    diag: "ContentDiagnostic",
    records: Sequence[ContentInferenceRecord],
) -> Tuple[ContentInferenceRecord, ...]:
    if diag.inference_records:
        return diag.inference_records
    if not records:
        return ()

    diag_loc = diag.location
    related_set = set(diag.related_contents)
    exact_matches: List[ContentInferenceRecord] = []
    seen: Set[int] = set()

    if diag_loc is not None:
        for rec in records:
            if (
                rec.location.filename == diag_loc.filename
                and rec.location.line == diag_loc.line
                and (diag_loc.opcode is None or rec.location.opcode == diag_loc.opcode)
            ):
                if id(rec) not in seen:
                    seen.add(id(rec))
                    exact_matches.append(rec)
        if exact_matches:
            col_matches = [r for r in exact_matches if r.location.column == diag_loc.column]
            candidates = col_matches if col_matches else exact_matches
            if related_set:
                rel_matches = [r for r in candidates if _record_labels(r) & related_set]
                if rel_matches:
                    return tuple(rel_matches)
            return tuple(candidates)

    if not related_set:
        return ()

    matched: List[ContentInferenceRecord] = []
    for rec in records:
        if _record_labels(rec) & related_set and rec.location.filename == diag.file:
            if id(rec) not in seen:
                seen.add(id(rec))
                matched.append(rec)

    return tuple(matched)


def explain_diagnostic(
    diagnostic: "ContentDiagnostic",
    report: Optional[
        Union[
            "ContentValidationReport",
            "ProjectValidationReport",
            "ContentDependencyReport",
            "ProjectContentReport",
        ]
    ] = None,
) -> DiagnosticExplanation:
    """Explain why *diagnostic* was emitted and link it to inference provenance."""
    records: Sequence[ContentInferenceRecord] = diagnostic.inference_records
    if not records and report is not None:
        if hasattr(report, "dependency_report"):
            records = report.dependency_report.inference_records  # type: ignore[union-attr]
        elif hasattr(report, "file_reports"):
            file_rep = report.file_reports.get(diagnostic.file)  # type: ignore[union-attr]
            if file_rep is not None:
                if hasattr(file_rep, "dependency_report"):
                    records = file_rep.dependency_report.inference_records
                elif hasattr(file_rep, "inference_records"):
                    records = file_rep.inference_records
        elif hasattr(report, "inference_records"):
            records = report.inference_records  # type: ignore[union-attr]

    matched_records = _match_inferences_for_diagnostic(diagnostic, records)
    linked = tuple(explain_inference(rec) for rec in matched_records)
    rule_reason = _RULE_REASON_BY_CODE.get(diagnostic.code, "content_validation_rule")

    sev_label = diagnostic.severity.value.upper()
    if linked:
        lead = linked[0]
        summary = (
            f"[{sev_label}] {diagnostic.code} ({rule_reason}): {diagnostic.message} "
            f"Derived from: {lead.summary}"
        )
    else:
        summary = f"[{sev_label}] {diagnostic.code} ({rule_reason}): {diagnostic.message}"

    return DiagnosticExplanation(
        diagnostic=diagnostic,
        summary=summary,
        rule_reason=rule_reason,
        linked_inferences=linked,
    )


def build_analysis_trace(
    report: Union[
        "ContentDependencyReport",
        "ProjectContentReport",
        "ContentValidationReport",
        "ProjectValidationReport",
    ],
) -> AnalysisTrace:
    """Build an :class:`AnalysisTrace` from an existing analyzer or validator report."""
    # Import locally to avoid circular imports at module load time while
    # narrowing the union explicitly for static type checkers.
    from .content_analyzer import ContentDependencyReport, ProjectContentReport
    from .content_validator import ContentValidationReport, ProjectValidationReport

    if isinstance(report, ContentValidationReport):
        diag_exps = tuple(explain_diagnostic(d, report) for d in report.diagnostics)
        inf_exps = tuple(
            explain_inference(r) for r in report.dependency_report.inference_records
        )
        return AnalysisTrace(
            inference_explanations=inf_exps,
            diagnostic_explanations=diag_exps,
        )

    if isinstance(report, ProjectValidationReport):
        diag_exps = tuple(explain_diagnostic(d, report) for d in report.diagnostics)
        inf_list: List[InferenceExplanation] = []
        for _path, f_val_rep in sorted(report.file_reports.items()):
            for rec in f_val_rep.dependency_report.inference_records:
                inf_list.append(explain_inference(rec))
        return AnalysisTrace(
            inference_explanations=tuple(inf_list),
            diagnostic_explanations=diag_exps,
        )

    if isinstance(report, ContentDependencyReport):
        return AnalysisTrace(
            inference_explanations=tuple(
                explain_inference(r) for r in report.inference_records
            )
        )

    # ProjectContentReport
    proj_infs: List[InferenceExplanation] = []
    for _path, f_dep_rep in sorted(report.file_reports.items()):
        for rec in f_dep_rep.inference_records:
            proj_infs.append(explain_inference(rec))
    return AnalysisTrace(inference_explanations=tuple(proj_infs))


__all__ = [
    "AnalysisTrace",
    "DiagnosticExplanation",
    "InferenceExplanation",
    "build_analysis_trace",
    "explain_diagnostic",
    "explain_inference",
]

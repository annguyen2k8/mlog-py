#!/usr/bin/env python3
"""Authoritative autonomous engineering workflow engine for mlog-py.

Implements operational state management, dependency-aware roadmap selection,
canonical memory/handoff auditing, compact Helium review handoff generation,
review report ingestion and blocking-finding gating, stop-condition evaluation,
fresh-session cold-start recovery, and optional Termux completion notifications.

Pure Python >=3.11 standard library only (zero external runtime dependencies).
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

IMPLEMENTER_MODEL = "Gemini 4 Neon (High)"
REVIEWER_MODEL = "Gemini 4 Helium (High)"
REQUIRED_REVIEW_CONTEXT = "fresh_manual_session"

PROTECTED_AGENTS_FILE = "AGENTS.md"
PROTECTED_STUBS: tuple[str, ...] = (
    "mlog.pyi",
    "mlog/__init__.pyi",
    "src/mlog.pyi",
    "mlog/mlog_registry.pyi",
    "src/mlog_registry.pyi",
    "mlog/content/__init__.pyi",
    "src/content/__init__.pyi",
)

CANONICAL_FILES: tuple[str, ...] = (
    "AGENTS.md",
    ".agents/memory/context.md",
    ".agents/memory/handoff.md",
    ".agents/memory/workflow_state.json",
    "docs/HANDOFF.md",
    "docs/autonomous-workflow.md",
    "docs/agent-memory.md",
    "docs/adr/README.md",
    "docs/adr/0007-autonomous-engineering-workflow.md",
)

POLICY_SCAN_FILES: tuple[str, ...] = (
    ".agents/memory/context.md",
    ".agents/memory/handoff.md",
    "docs/HANDOFF.md",
    "docs/autonomous-workflow.md",
    "docs/agent-memory.md",
)

# Forbidden legacy directive: invoking Helium via Neon's subagent tool.
FORBIDDEN_HELIUM_SUBAGENT_RE = re.compile(
    r"invoke_subagent\s*\([^)]*Helium",
    re.IGNORECASE | re.DOTALL,
)

VALID_PHASES = frozenset(
    {
        "planning",
        "implementing",
        "ci_verifying",
        "awaiting_helium_review",
        "remediating",
        "ready_to_integrate",
        "integrated",
        "blocked",
    }
)
VALID_CHANGE_KINDS = frozenset({"python_or_config", "docs_only"})
VALID_WORKSTREAM_STATUSES = frozenset({"merged", "planned", "in_progress", "deferred"})
VALID_REVIEW_VERDICTS = frozenset(
    {"PASS", "PASS_WITH_NOTES", "CHANGES_REQUESTED", "BLOCKED"}
)
VALID_SEVERITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"})
BLOCKING_SEVERITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM"})
VALID_FINDING_CLASSIFICATIONS = frozenset({"blocking", "non_blocking", "pre_existing"})
VALID_FINDING_STATUSES = frozenset({"open", "fixed", "deferred", "wontfix"})

STANDING_AUTONOMOUS_ACTIONS = frozenset(
    {
        "create_branch",
        "implement",
        "run_tests",
        "commit_branch",
        "push_branch",
        "open_pr",
        "verify_ci",
        "remediate",
        "prepare_review_handoff",
        "merge_after_gates",
        "update_memory",
        "prepare_next_milestone",
    }
)

ALWAYS_STOP_ACTIONS = frozenset(
    {
        "helium_review_boundary",
        "destructive_git",
        "out_of_scope_release",
        "unrelated_merge",
        "modify_agents_md",
        "modify_external_mindustry",
        "regenerate_stubs_without_approval",
        "start_deferred_p3",
    }
)

HEX_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HANDOFF_DATE_RE = re.compile(r"\*\*Updated\*\*:\s*(\d{4}-\d{2}-\d{2})")
HANDOFF_STATUS_RE = re.compile(
    r"\*\*Status\*\*:\s*(in-progress|blocked|ready-for-review|done)"
)

REVIEW_HANDOFF_REQUIRED_MARKERS: tuple[str, ...] = (
    "## 1. Review Target & Exact SHAs",
    "## 2. Fresh Review Context Contract",
    "## 3. Diff Scope",
    "## 4. Test Commands & Evidence",
    "## 5. Protected Boundaries",
    "## 6. Specific Risk Areas",
    "## 7. Structured Review Report Contract",
)

DEFAULT_SOUND_CANDIDATES: tuple[str, ...] = (
    "/system/media/audio/notifications/Chirp.ogg",
    "/system/media/audio/notifications/Bubble.ogg",
    "/system/media/audio/notifications/Bottle.ogg",
)


@dataclasses.dataclass(frozen=True)
class AuditReport:
    """Result of auditing canonical memory, policy, and workflow state."""

    ok: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    checked_files: tuple[str, ...]
    resolved_head_sha: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "checked_files": list(self.checked_files),
            "resolved_head_sha": self.resolved_head_sha,
        }


@dataclasses.dataclass(frozen=True)
class NextMilestonePlan:
    """Dependency-aware roadmap selection and prompt preparation result."""

    eligible_ids: tuple[str, ...]
    primary_id: str | None
    primary_wave: str | None
    blocked_items: tuple[dict[str, Any], ...]
    deferred_ids: tuple[str, ...]
    prompt_markdown: str
    implementer_model: str
    reviewer_model: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "eligible_ids": list(self.eligible_ids),
            "primary_id": self.primary_id,
            "primary_wave": self.primary_wave,
            "blocked_items": list(self.blocked_items),
            "deferred_ids": list(self.deferred_ids),
            "implementer_model": self.implementer_model,
            "reviewer_model": self.reviewer_model,
            "prompt_markdown": self.prompt_markdown,
        }


@dataclasses.dataclass(frozen=True)
class ReviewIngestionResult:
    """Result of validating and classifying a Gemini 4 Helium review report."""

    accepted: bool
    next_phase: str
    verdict: str
    reviewed_sha: str
    blocking_findings: tuple[dict[str, Any], ...]
    non_blocking_findings: tuple[dict[str, Any], ...]
    errors: tuple[str, ...]
    stop_required: bool
    stop_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "next_phase": self.next_phase,
            "verdict": self.verdict,
            "reviewed_sha": self.reviewed_sha,
            "blocking_findings": list(self.blocking_findings),
            "non_blocking_findings": list(self.non_blocking_findings),
            "errors": list(self.errors),
            "stop_required": self.stop_required,
            "stop_reason": self.stop_reason,
        }


@dataclasses.dataclass(frozen=True)
class StopDecision:
    """Explicit autonomous stop-or-continue evaluation."""

    should_stop: bool
    reason: str
    category: str
    details: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "should_stop": self.should_stop,
            "reason": self.reason,
            "category": self.category,
            "details": list(self.details),
        }


@dataclasses.dataclass(frozen=True)
class GateCheckResult:
    """Pre-integration gate evaluation across lint, tests, CI, and Helium review."""

    ready_to_integrate: bool
    failures: tuple[str, ...]
    notes: tuple[str, ...]
    stop_decision: StopDecision

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready_to_integrate": self.ready_to_integrate,
            "failures": list(self.failures),
            "notes": list(self.notes),
            "stop_decision": self.stop_decision.to_dict(),
        }


@dataclasses.dataclass(frozen=True)
class RecoveryReport:
    """Fresh-session cold-start recovery summary loaded strictly from disk."""

    ok: bool
    active_milestone: str
    phase: str
    branch: str
    base_sha: str
    head_sha: str | None
    handoff_status: str | None
    review_handoff_present: bool
    review_report_present: bool
    next_eligible_milestone: str | None
    next_action: str
    audit: AuditReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "active_milestone": self.active_milestone,
            "phase": self.phase,
            "branch": self.branch,
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "handoff_status": self.handoff_status,
            "review_handoff_present": self.review_handoff_present,
            "review_report_present": self.review_report_present,
            "next_eligible_milestone": self.next_eligible_milestone,
            "next_action": self.next_action,
            "audit": self.audit.to_dict(),
        }


@dataclasses.dataclass(frozen=True)
class NotificationResult:
    """Actual delivery report for Android notification and Termux sound."""

    notification_status: str
    notification_detail: str
    sound_status: str
    sound_detail: str
    vibration_used: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "notification_status": self.notification_status,
            "notification_detail": self.notification_detail,
            "sound_status": self.sound_status,
            "sound_detail": self.sound_detail,
            "vibration_used": self.vibration_used,
        }


def _run_git(
    repo_root: Path, args: list[str], *, check: bool = False
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        text=True,
        capture_output=True,
        check=check,
    )


def workflow_state_path(repo_root: Path) -> Path:
    return repo_root / ".agents" / "memory" / "workflow_state.json"


def load_workflow_state(repo_root: Path) -> dict[str, Any]:
    path = workflow_state_path(repo_root)
    if not path.is_file():
        raise FileNotFoundError(f"Missing workflow state file: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("workflow_state.json root must be a JSON object")
    return data


def save_workflow_state(repo_root: Path, state: dict[str, Any]) -> Path:
    """Persist workflow_state.json atomically via temporary file + os.replace."""
    errors = validate_workflow_state(state)
    if errors:
        raise ValueError(f"Refusing to save invalid workflow state: {errors}")
    path = workflow_state_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, sort_keys=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".workflow_state_", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def resolve_head_sha(
    repo_root: Path, configured_sha: str | None = None
) -> str | None:
    if configured_sha and HEX_SHA_RE.match(configured_sha):
        return configured_sha
    proc = _run_git(repo_root, ["rev-parse", "HEAD"])
    if proc.returncode == 0:
        sha = proc.stdout.strip()
        if HEX_SHA_RE.match(sha):
            return sha
    return None


def check_optimize_default(repo_root: Path) -> tuple[bool, str]:
    """Verify compile_py(..., optimize=False) default via AST without importing."""
    init_path = repo_root / "mlog" / "__init__.py"
    if not init_path.is_file():
        return True, "mlog/__init__.py not present in synthetic fixture"
    tree = ast.parse(init_path.read_text(encoding="utf-8"), filename=str(init_path))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "compile_py":
            args = node.args
            all_pos = list(args.posonlyargs) + list(args.args)
            pos_defaults = [None] * (len(all_pos) - len(args.defaults)) + list(
                args.defaults
            )
            for arg, default in zip(all_pos, pos_defaults, strict=True):
                if arg.arg == "optimize":
                    if isinstance(default, ast.Constant) and default.value is False:
                        return True, "compile_py optimize=False default verified"
                    return False, "compile_py optimize default is not False"
            for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
                if arg.arg == "optimize":
                    if isinstance(default, ast.Constant) and default.value is False:
                        return True, "compile_py optimize=False default verified"
                    return False, "compile_py optimize keyword default is not False"
            return False, "compile_py missing optimize parameter"
    return False, "compile_py function not found in mlog/__init__.py"


def validate_workflow_state(state: dict[str, Any]) -> list[str]:
    """Validate workflow_state.json structure, policy invariants, and roadmap DAG."""
    errors: list[str] = []

    if state.get("schema_version") != 1:
        errors.append("schema_version must be 1")

    baseline = state.get("baseline")
    if not isinstance(baseline, dict):
        errors.append("baseline must be an object")
    else:
        if baseline.get("mindustry_version") != "v160.7":
            errors.append("baseline.mindustry_version must remain 'v160.7'")
        if baseline.get("optimize_default") is not False:
            errors.append("baseline.optimize_default must remain False")

    policy = state.get("policy")
    if not isinstance(policy, dict):
        errors.append("policy must be an object")
    else:
        if policy.get("implementer_model") != IMPLEMENTER_MODEL:
            errors.append(f"policy.implementer_model must be {IMPLEMENTER_MODEL!r}")
        if policy.get("reviewer_model") != REVIEWER_MODEL:
            errors.append(f"policy.reviewer_model must be {REVIEWER_MODEL!r}")
        if policy.get("allow_reviewer_subagent") is not False:
            errors.append("policy.allow_reviewer_subagent must be False")
        if policy.get("require_fresh_manual_review_session") is not True:
            errors.append("policy.require_fresh_manual_review_session must be True")
        max_rounds = policy.get("max_remediation_rounds")
        if not isinstance(max_rounds, int) or max_rounds < 1:
            errors.append("policy.max_remediation_rounds must be a positive integer")
        boundaries = policy.get("protected_boundaries")
        if not isinstance(boundaries, dict):
            errors.append("policy.protected_boundaries must be an object")
        else:
            stubs = boundaries.get("protected_stubs")
            if stubs != list(PROTECTED_STUBS):
                errors.append(
                    "policy.protected_boundaries.protected_stubs must match the 7 protected stubs"
                )
            if boundaries.get("agents_md") != PROTECTED_AGENTS_FILE:
                errors.append("policy.protected_boundaries.agents_md must be AGENTS.md")
            if boundaries.get("optimize_default") is not False:
                errors.append("policy.protected_boundaries.optimize_default must be False")
        auth = policy.get("standing_authorizations")
        if not isinstance(auth, dict):
            errors.append("policy.standing_authorizations must be an object")
        else:
            for forbidden_flag in (
                "destructive_git_ops",
                "unrelated_merges",
                "out_of_scope_releases",
                "modify_agents_md",
            ):
                if auth.get(forbidden_flag) is not False:
                    errors.append(
                        f"policy.standing_authorizations.{forbidden_flag} must be False"
                    )

    active = state.get("active_run")
    if not isinstance(active, dict):
        errors.append("active_run must be an object")
    else:
        if active.get("phase") not in VALID_PHASES:
            errors.append(f"Invalid active_run.phase: {active.get('phase')!r}")
        if active.get("change_kind") not in VALID_CHANGE_KINDS:
            errors.append(
                f"Invalid active_run.change_kind: {active.get('change_kind')!r}"
            )
        base_sha = active.get("base_sha", "")
        if not isinstance(base_sha, str) or not HEX_SHA_RE.match(base_sha):
            errors.append(f"active_run.base_sha must be a 40-hex SHA: {base_sha!r}")
        head_sha = active.get("head_sha", "")
        if not isinstance(head_sha, str) or (
            head_sha != "HEAD" and not HEX_SHA_RE.match(head_sha)
        ):
            errors.append(
                f"active_run.head_sha must be 'HEAD' or a 40-hex SHA: {head_sha!r}"
            )

    decisions = state.get("decisions")
    if not isinstance(decisions, dict):
        errors.append("decisions must be an object")
        decision_ids: set[str] = set()
    else:
        decision_ids = set(decisions.keys())

    roadmap = state.get("roadmap")
    if not isinstance(roadmap, list) or not roadmap:
        errors.append("roadmap must be a non-empty list")
        return errors

    by_id: dict[str, dict[str, Any]] = {}
    for idx, item in enumerate(roadmap):
        if not isinstance(item, dict):
            errors.append(f"roadmap[{idx}] must be an object")
            continue
        ws_id = item.get("id")
        if not isinstance(ws_id, str) or not ws_id:
            errors.append(f"roadmap[{idx}] missing non-empty id")
            continue
        if ws_id in by_id:
            errors.append(f"Duplicate roadmap workstream id: {ws_id}")
        by_id[ws_id] = item
        status = item.get("status")
        if status not in VALID_WORKSTREAM_STATUSES:
            errors.append(f"{ws_id}: invalid status {status!r}")
        if status == "merged":
            merge_sha = item.get("merge_sha", "")
            if not isinstance(merge_sha, str) or not HEX_SHA_RE.match(merge_sha):
                errors.append(f"{ws_id}: merged workstream missing 40-hex merge_sha")
        for dec_id in item.get("blocking_decisions", []):
            if dec_id not in decision_ids:
                errors.append(f"{ws_id}: unknown blocking decision {dec_id!r}")

    # Validate dependency references and acyclicity (DFS 3-color).
    color: dict[str, int] = {}

    def dfs(node_id: str) -> None:
        color[node_id] = 1
        for dep in by_id[node_id].get("depends_on", []):
            if dep not in by_id:
                errors.append(f"{node_id}: unknown dependency {dep!r}")
                continue
            state_c = color.get(dep, 0)
            if state_c == 1:
                errors.append(f"Dependency cycle involving {node_id} -> {dep}")
            elif state_c == 0:
                dfs(dep)
        color[node_id] = 2

    for ws_id in by_id:
        if color.get(ws_id, 0) == 0:
            dfs(ws_id)

    return errors


def _changed_files_since(repo_root: Path, base_sha: str) -> list[str]:
    proc = _run_git(repo_root, ["diff", "--name-only", f"{base_sha}..HEAD"])
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]


def audit_repository(repo_root: Path, *, check_git: bool = True) -> AuditReport:
    """Audit canonical memory, handoffs, policy consistency, and protected boundaries."""
    errors: list[str] = []
    warnings: list[str] = []
    checked_files: list[str] = []

    for rel in CANONICAL_FILES:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"Missing canonical file: {rel}")
        else:
            checked_files.append(rel)

    # Check for forbidden Helium subagent invocation directives in canonical docs.
    for rel in POLICY_SCAN_FILES:
        path = repo_root / rel
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if FORBIDDEN_HELIUM_SUBAGENT_RE.search(text):
                errors.append(
                    f"Forbidden Helium subagent directive found in {rel}; "
                    "Helium reviews must use a fresh manual /clear session"
                )

    # Verify handoff sync between .agents/memory/handoff.md and docs/HANDOFF.md.
    mem_handoff_path = repo_root / ".agents" / "memory" / "handoff.md"
    doc_handoff_path = repo_root / "docs" / "HANDOFF.md"
    if mem_handoff_path.is_file() and doc_handoff_path.is_file():
        mem_text = mem_handoff_path.read_text(encoding="utf-8")
        doc_text = doc_handoff_path.read_text(encoding="utf-8")
        mem_date = HANDOFF_DATE_RE.search(mem_text)
        doc_date = HANDOFF_DATE_RE.search(doc_text)
        if not mem_date:
            errors.append(".agents/memory/handoff.md missing '**Updated**: YYYY-MM-DD'")
        if not doc_date:
            errors.append("docs/HANDOFF.md missing '**Updated**: YYYY-MM-DD'")
        if mem_date and doc_date and mem_date.group(1) != doc_date.group(1):
            errors.append(
                f"Handoff date mismatch: .agents/memory/handoff.md ({mem_date.group(1)}) "
                f"!= docs/HANDOFF.md ({doc_date.group(1)})"
            )
        if not HANDOFF_STATUS_RE.search(mem_text):
            errors.append(
                ".agents/memory/handoff.md missing valid '**Status**: "
                "(in-progress|blocked|ready-for-review|done)'"
            )

    # Check optimize=False default invariant.
    opt_ok, opt_msg = check_optimize_default(repo_root)
    if not opt_ok:
        errors.append(opt_msg)

    # Validate workflow_state.json.
    state: dict[str, Any] | None = None
    if workflow_state_path(repo_root).is_file():
        try:
            state = load_workflow_state(repo_root)
            errors.extend(validate_workflow_state(state))
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            errors.append(f"Invalid workflow_state.json: {exc}")

    resolved_head: str | None = None
    if check_git and state is not None:
        active = state.get("active_run", {})
        resolved_head = resolve_head_sha(repo_root, active.get("head_sha"))
        if resolved_head is None:
            warnings.append("Could not resolve git HEAD SHA")
        else:
            base_sha = active.get("base_sha", "")
            if HEX_SHA_RE.match(base_sha):
                cat_proc = _run_git(repo_root, ["cat-file", "-e", f"{base_sha}^{{commit}}"])
                if cat_proc.returncode == 0:
                    changed = _changed_files_since(repo_root, base_sha)
                    allow_agents = bool(
                        state.get("policy", {})
                        .get("standing_authorizations", {})
                        .get("modify_agents_md", False)
                    )
                    if PROTECTED_AGENTS_FILE in changed and not allow_agents:
                        errors.append(
                            "Protected boundary violation: AGENTS.md modified without explicit authorization"
                        )
                    stub_approval = bool(active.get("stub_regeneration_approved", False))
                    touched_stubs = [f for f in changed if f in PROTECTED_STUBS]
                    if touched_stubs and not stub_approval:
                        errors.append(
                            f"Protected stub(s) modified without approval: {touched_stubs}"
                        )
            # Verify merged roadmap SHAs are ancestors of HEAD when repo has main history.
            for item in state.get("roadmap", []):
                if item.get("status") == "merged":
                    merge_sha = item.get("merge_sha", "")
                    if HEX_SHA_RE.match(merge_sha):
                        anc = _run_git(
                            repo_root, ["merge-base", "--is-ancestor", merge_sha, "HEAD"]
                        )
                        if anc.returncode != 0:
                            errors.append(
                                f"Roadmap state drift: {item['id']} marked merged at "
                                f"{merge_sha[:7]} which is not an ancestor of HEAD"
                            )

    return AuditReport(
        ok=not errors,
        errors=tuple(errors),
        warnings=tuple(warnings),
        checked_files=tuple(checked_files),
        resolved_head_sha=resolved_head,
    )


def _wave_sort_key(wave: str) -> tuple[int, str]:
    m = re.match(r"^W(\d+)$", wave)
    if m:
        return (int(m.group(1)), wave)
    if wave.startswith("Gate"):
        return (0, wave)
    return (999, wave)


def select_next_milestone(state: dict[str, Any]) -> NextMilestonePlan:
    """Compute dependency-aware next eligible milestone(s) and generate prompt."""
    roadmap = state.get("roadmap", [])
    decisions = state.get("decisions", {})
    policy = state.get("policy", {})
    implementer = policy.get("implementer_model", IMPLEMENTER_MODEL)
    reviewer = policy.get("reviewer_model", REVIEWER_MODEL)

    status_by_id = {item["id"]: item["status"] for item in roadmap}
    deferred_ids = tuple(
        item["id"] for item in roadmap if item.get("status") == "deferred"
    )
    remaining = [
        item for item in roadmap if item.get("status") not in {"merged", "deferred"}
    ]

    if not remaining:
        prompt = (
            "# Next Milestone: Active Roadmap Complete\n\n"
            "All active Waves 1–5 workstreams are merged on `main`.\n"
            "Deferred P3 items require explicit owner trigger/ADR authorization.\n"
        )
        return NextMilestonePlan(
            eligible_ids=(),
            primary_id=None,
            primary_wave=None,
            blocked_items=(),
            deferred_ids=deferred_ids,
            prompt_markdown=prompt,
            implementer_model=implementer,
            reviewer_model=reviewer,
        )

    # Select the earliest wave that still has unmerged active workstreams.
    earliest_wave = min(
        (item["wave"] for item in remaining),
        key=_wave_sort_key,
    )
    wave_items = [item for item in remaining if item["wave"] == earliest_wave]

    eligible: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    for item in wave_items:
        unmet_deps = [
            dep
            for dep in item.get("depends_on", [])
            if status_by_id.get(dep) != "merged"
        ]
        open_decisions = [
            dec_id
            for dec_id in item.get("blocking_decisions", [])
            if decisions.get(dec_id, {}).get("status") not in {"decided", "completed", "verified"}
        ]
        if unmet_deps or open_decisions:
            blocked.append(
                {
                    "id": item["id"],
                    "wave": item["wave"],
                    "unmet_dependencies": unmet_deps,
                    "open_blocking_decisions": open_decisions,
                }
            )
        else:
            eligible.append(item)

    if not eligible:
        prompt = (
            f"# Next Milestone Blocked ({earliest_wave})\n\n"
            "No workstream is currently unblocked without owner action or prerequisite completion.\n"
            f"Blocked items: {json.dumps(blocked, indent=2)}\n"
        )
        return NextMilestonePlan(
            eligible_ids=(),
            primary_id=None,
            primary_wave=earliest_wave,
            blocked_items=tuple(blocked),
            deferred_ids=deferred_ids,
            prompt_markdown=prompt,
            implementer_model=implementer,
            reviewer_model=reviewer,
        )

    primary = eligible[0]
    if primary.get("solo_barrier"):
        selected = [primary]
    else:
        # Include conflict-zone-disjoint peers in the same wave only if neither is solo.
        selected = [primary]
        used_zones = set(primary.get("conflict_zones", []))
        for candidate in eligible[1:]:
            if candidate.get("solo_barrier"):
                continue
            cand_zones = set(candidate.get("conflict_zones", []))
            if not (used_zones & cand_zones):
                selected.append(candidate)
                used_zones |= cand_zones

    prompt = format_next_milestone_prompt(
        primary,
        parallel_peers=selected[1:],
        implementer_model=implementer,
        reviewer_model=reviewer,
        base_main_sha=state.get("baseline", {}).get("main_sha", "main"),
    )
    return NextMilestonePlan(
        eligible_ids=tuple(item["id"] for item in selected),
        primary_id=primary["id"],
        primary_wave=earliest_wave,
        blocked_items=tuple(blocked),
        deferred_ids=deferred_ids,
        prompt_markdown=prompt,
        implementer_model=implementer,
        reviewer_model=reviewer,
    )


def format_next_milestone_prompt(
    workstream: dict[str, Any],
    *,
    parallel_peers: list[dict[str, Any]],
    implementer_model: str,
    reviewer_model: str,
    base_main_sha: str,
) -> str:
    """Build a self-contained implementation prompt and model allocation."""
    ws_id = workstream["id"]
    title = workstream["title"]
    wave = workstream["wave"]
    branch = workstream["branch"]
    zones = ", ".join(workstream.get("conflict_zones", [])) or "none"
    deps = ", ".join(workstream.get("depends_on", [])) or "none"
    review_tier = workstream.get("review_tier", "mandatory")
    acceptance = workstream.get("acceptance_summary", "Meet all roadmap acceptance criteria.")
    focused = workstream.get("focused_tests", "python3 run_tests.py --fast")
    advisory = workstream.get("advisory_decisions", [])

    lines = [
        f"Next Eligible Roadmap Milestone — {ws_id}: {title} ({wave})",
        "",
        f"Implementation & Remediation Model: {implementer_model}",
        f"Independent Review Model: {reviewer_model} (fresh manual `/clear` session only; never as a Neon subagent)",
        f"Branch: `{branch}` (branched from clean `main` @ `{base_main_sha}`)",
        f"Dependencies Satisfied: `{deps}` | Conflict Zones: `{zones}` | Review Tier: `{review_tier}`",
        "",
        "Objective:",
        f"Implement `{ws_id}` ({title}) following `docs/autonomous-workflow.md` and `docs/DEVELOPMENT_STRATEGY.md`.",
        "",
        "Mandatory Execution & Verification Steps:",
        "1. Run `python3 tools/autonomous_workflow.py recover` to verify fresh-session state before coding.",
        f"2. Create clean isolated worktree/branch `{branch}` from latest verified `main`.",
        f"3. Implement `{ws_id}` strictly within scope; preserve `mlog/` <-> `src/` byte-for-byte mirror parity and `optimize=False` default.",
        "4. Preserve all protected boundaries (`AGENTS.md`, all 7 protected `.pyi` stubs, `../Mindustry`, unrelated dirty files/worktrees).",
        "5. Run quality gates: `ruff check .`, `isort --check-only .`, `python3 -m unittest tests.test_mirror_parity tests.test_agent_memory -v`,",
        f"   focused tests (`{focused}`), and full `python3 run_tests.py --all` (real Mindustry `v160.7` JVM).",
        "6. Commit cleanly, push branch, open PR targeting `main`, and verify exact-SHA GitHub Actions `CI` (`6/6`, `0` annotations) and non-publishing `Publish to PyPI`.",
        f"7. Generate `.agents/memory/review_handoff.md` via `python3 tools/autonomous_workflow.py prepare-review ...`, create a clean detached review worktree at the exact pushed SHA, and stop for manual `/clear` + `{reviewer_model}` independent review.",
        "8. After Helium review, consume `.agents/memory/review_report.json` via `ingest-review`, fix any blocking findings, rerun gates + exact-SHA re-review until clean, then integrate via `gate-check` and update canonical memory/handoffs.",
        "",
        f"Acceptance Criteria: {acceptance}",
    ]
    if advisory:
        lines.append(
            f"Advisory / Watch Decisions (do not expand scope without owner sign-off): {', '.join(advisory)}"
        )
    if parallel_peers:
        peer_list = ", ".join(f"{p['id']} (`{p['branch']}`)" for p in parallel_peers)
        lines.append(f"Disjoint Same-Wave Parallelizable Peers: {peer_list}")
    else:
        lines.append(
            "Serialization Note: Execute solo / serialized in canonical order before starting dependent workstreams."
        )
    return "\n".join(lines) + "\n"


def build_review_handoff(
    repo_root: Path,
    *,
    milestone_id: str,
    title: str,
    branch: str,
    base_sha: str,
    head_sha: str,
    review_worktree: str,
    pr_number: int | None,
    test_commands: list[str],
    evidence_paths: list[str],
    risk_areas: list[str],
    ci_summary: str,
    protected_boundary_notes: list[str] | None = None,
) -> str:
    """Build a compact, self-contained Gemini 4 Helium (High) review handoff."""
    stat_proc = _run_git(repo_root, ["diff", "--stat", f"{base_sha}..{head_sha}"])
    diff_stat = stat_proc.stdout.strip() if stat_proc.returncode == 0 else "(diff stat unavailable)"
    files_proc = _run_git(repo_root, ["diff", "--name-only", f"{base_sha}..{head_sha}"])
    changed_files = (
        [ln.strip() for ln in files_proc.stdout.splitlines() if ln.strip()]
        if files_proc.returncode == 0
        else []
    )

    pr_line = f"#{pr_number}" if pr_number is not None else "Pending / Local branch"
    boundary_lines = protected_boundary_notes or [
        "`AGENTS.md`: 0 diff (protected boundary).",
        "7 protected `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`): 0 diff.",
        "`../Mindustry`: untouched at `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`).",
        "`mlog/` <-> `src/` byte-for-byte mirror parity & `compile_py(..., optimize=False)` default: preserved.",
        "Unrelated dirty files & other worktrees: preserved intact.",
    ]

    report_schema = {
        "schema_version": 1,
        "milestone_id": milestone_id,
        "reviewer_model": REVIEWER_MODEL,
        "review_context": REQUIRED_REVIEW_CONTEXT,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "verdict": "PASS | PASS_WITH_NOTES | CHANGES_REQUESTED | BLOCKED",
        "findings": [
            {
                "id": "F-1",
                "severity": "CRITICAL | HIGH | MEDIUM | LOW | INFO",
                "classification": "blocking | non_blocking | pre_existing",
                "status": "open",
                "files": ["path/to/file.py"],
                "summary": "Concise defect description and required fix.",
            }
        ],
    }

    lines = [
        f"# Independent Helium Review Handoff — {milestone_id}: {title}",
        "",
        f"- **Generated**: {datetime.date.today().isoformat()}",
        f"- **Implementer**: {IMPLEMENTER_MODEL}",
        f"- **Required Reviewer**: {REVIEWER_MODEL}",
        "",
        "## 1. Review Target & Exact SHAs",
        "",
        f"- **Branch**: `{branch}`",
        f"- **PR**: `{pr_line}`",
        f"- **Base SHA**: `{base_sha}`",
        f"- **Exact Head SHA**: `{head_sha}`",
        f"- **Clean Detached Review Worktree**: `{review_worktree}`",
        "",
        "## 2. Fresh Review Context Contract",
        "",
        "- Perform this review ONLY after a manual `/clear` and model switch to **Gemini 4 Helium (High)**.",
        "- Read-only independent review: do NOT mutate Git history, merge PRs, or edit product code.",
        "- Verify `git rev-parse HEAD` in the detached review worktree equals the exact Head SHA above before issuing a verdict.",
        "- Write the structured verdict to `.agents/memory/review_report.json` so Neon can consume findings directly without owner copy-paste.",
        "",
        "## 3. Diff Scope",
        "",
        f"Changed files ({len(changed_files)}):",
        *[f"- `{f}`" for f in changed_files],
        "",
        "```text",
        diff_stat,
        "```",
        "",
        "## 4. Test Commands & Evidence",
        "",
        "Commands to verify independently in the clean detached review worktree:",
        *[f"- `{cmd}`" for cmd in test_commands],
        "",
        f"CI / Evidence Summary: {ci_summary}",
        "",
        "Evidence paths:",
        *[f"- `{ep}`" for ep in evidence_paths],
        "",
        "## 5. Protected Boundaries",
        "",
        *[f"- {b}" for b in boundary_lines],
        "",
        "## 6. Specific Risk Areas",
        "",
        *[f"- {r}" for r in risk_areas],
        "",
        "## 7. Structured Review Report Contract",
        "",
        "Write the review outcome to `.agents/memory/review_report.json` using:",
        "",
        "```json",
        json.dumps(report_schema, indent=2),
        "```",
        "",
    ]
    return "\n".join(lines)


def validate_review_handoff(text: str) -> list[str]:
    """Validate that a generated Helium review handoff contains every mandatory field."""
    errors: list[str] = []
    for marker in REVIEW_HANDOFF_REQUIRED_MARKERS:
        if marker not in text:
            errors.append(f"Review handoff missing section: {marker}")
    for key in ("**Base SHA**:", "**Exact Head SHA**:", "**Branch**:", "**Clean Detached Review Worktree**:"):
        if key not in text:
            errors.append(f"Review handoff missing field: {key}")
    if FORBIDDEN_HELIUM_SUBAGENT_RE.search(text):
        errors.append("Review handoff must not contain Helium subagent invocation directives")
    return errors


def ingest_review_report(
    state: dict[str, Any],
    report: dict[str, Any],
    *,
    current_head_sha: str,
) -> ReviewIngestionResult:
    """Validate a Helium review report, classify findings, and enforce re-review gating."""
    errors: list[str] = []
    active = state.get("active_run", {})
    policy = state.get("policy", {})
    expected_base = active.get("base_sha", "")
    max_rounds = int(policy.get("max_remediation_rounds", 3))
    current_round = int(active.get("remediation_round", 0))

    reviewer_model = str(report.get("reviewer_model", ""))
    review_context = str(report.get("review_context", ""))
    reviewed_sha = str(report.get("head_sha", ""))
    report_base = str(report.get("base_sha", ""))
    verdict = str(report.get("verdict", ""))
    findings = report.get("findings")

    if reviewer_model != REVIEWER_MODEL:
        errors.append(
            f"Invalid reviewer_model {reviewer_model!r}; expected {REVIEWER_MODEL!r}"
        )
    if review_context != REQUIRED_REVIEW_CONTEXT:
        errors.append(
            f"Invalid review_context {review_context!r}; independent review requires "
            f"{REQUIRED_REVIEW_CONTEXT!r} (subagent reviews are prohibited)"
        )
    if not HEX_SHA_RE.match(reviewed_sha) or reviewed_sha != current_head_sha:
        errors.append(
            f"Stale or invalid review head_sha {reviewed_sha!r}; current HEAD is "
            f"{current_head_sha!r}. Exact-SHA re-review is mandatory."
        )
    if expected_base and report_base != expected_base:
        errors.append(
            f"Review base_sha {report_base!r} does not match active base_sha {expected_base!r}"
        )
    if verdict not in VALID_REVIEW_VERDICTS:
        errors.append(f"Invalid review verdict {verdict!r}")
    if not isinstance(findings, list):
        errors.append("Review report 'findings' must be a list")
        findings = []

    blocking: list[dict[str, Any]] = []
    non_blocking: list[dict[str, Any]] = []
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            errors.append(f"findings[{idx}] must be an object")
            continue
        sev = finding.get("severity")
        cls = finding.get("classification")
        st = finding.get("status")
        if sev not in VALID_SEVERITIES:
            errors.append(f"findings[{idx}] invalid severity {sev!r}")
        if cls not in VALID_FINDING_CLASSIFICATIONS:
            errors.append(f"findings[{idx}] invalid classification {cls!r}")
        if st not in VALID_FINDING_STATUSES:
            errors.append(f"findings[{idx}] invalid status {st!r}")
        is_blocking = st == "open" and (
            sev in BLOCKING_SEVERITIES or cls == "blocking"
        )
        if is_blocking:
            blocking.append(finding)
        else:
            non_blocking.append(finding)

    if verdict in {"PASS", "PASS_WITH_NOTES"} and blocking:
        errors.append(
            f"Inconsistent report: verdict is {verdict!r} while {len(blocking)} "
            "open blocking finding(s) remain"
        )

    if errors:
        return ReviewIngestionResult(
            accepted=False,
            next_phase="awaiting_helium_review",
            verdict=verdict or "INVALID",
            reviewed_sha=reviewed_sha,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=tuple(errors),
            stop_required=True,
            stop_reason="invalid_or_stale_review_report",
        )

    if verdict == "BLOCKED":
        return ReviewIngestionResult(
            accepted=True,
            next_phase="blocked",
            verdict=verdict,
            reviewed_sha=reviewed_sha,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=True,
            stop_reason="reviewer_declared_blocked",
        )

    if verdict == "CHANGES_REQUESTED" or blocking:
        next_round = current_round + 1
        if next_round > max_rounds:
            return ReviewIngestionResult(
                accepted=True,
                next_phase="blocked",
                verdict=verdict,
                reviewed_sha=reviewed_sha,
                blocking_findings=tuple(blocking),
                non_blocking_findings=tuple(non_blocking),
                errors=(),
                stop_required=True,
                stop_reason=f"exhausted_remediation_rounds ({current_round}/{max_rounds})",
            )
        return ReviewIngestionResult(
            accepted=True,
            next_phase="remediating",
            verdict=verdict,
            reviewed_sha=reviewed_sha,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=False,
            stop_reason=None,
        )

    return ReviewIngestionResult(
        accepted=True,
        next_phase="ready_to_integrate",
        verdict=verdict,
        reviewed_sha=reviewed_sha,
        blocking_findings=(),
        non_blocking_findings=tuple(non_blocking),
        errors=(),
        stop_required=False,
        stop_reason=None,
    )


def evaluate_stop_conditions(
    state: dict[str, Any],
    *,
    requested_action: str,
    remediation_round: int | None = None,
    protected_diff_files: list[str] | None = None,
    unresolved_decisions: list[str] | None = None,
    external_blocker: str | None = None,
) -> StopDecision:
    """Decide whether Neon may proceed autonomously or must stop for owner input."""
    policy = state.get("policy", {})
    max_rounds = int(policy.get("max_remediation_rounds", 3))
    eff_round = (
        remediation_round
        if remediation_round is not None
        else int(state.get("active_run", {}).get("remediation_round", 0))
    )

    if external_blocker:
        return StopDecision(
            should_stop=True,
            reason=f"Genuine external/technical blocker: {external_blocker}",
            category="external_blocker",
            details=(external_blocker,),
        )

    if requested_action in ALWAYS_STOP_ACTIONS:
        return StopDecision(
            should_stop=True,
            reason=f"Action {requested_action!r} crosses an explicit stop boundary",
            category=requested_action,
            details=(f"Owner action or authorization required for {requested_action}",),
        )

    if protected_diff_files:
        return StopDecision(
            should_stop=True,
            reason="Protected boundary file(s) modified without explicit authorization",
            category="protected_boundary_mutation",
            details=tuple(protected_diff_files),
        )

    if unresolved_decisions:
        return StopDecision(
            should_stop=True,
            reason="Unresolved owner architecture/policy decision(s) block execution",
            category="owner_decision_required",
            details=tuple(unresolved_decisions),
        )

    if eff_round >= max_rounds and requested_action == "remediate":
        return StopDecision(
            should_stop=True,
            reason=f"Exhausted safe remediation rounds ({eff_round}/{max_rounds})",
            category="exhausted_remediation",
            details=(f"max_remediation_rounds={max_rounds}",),
        )

    if requested_action in STANDING_AUTONOMOUS_ACTIONS:
        return StopDecision(
            should_stop=False,
            reason=f"Action {requested_action!r} is authorized within standing scope",
            category="standing_scope",
            details=(),
        )

    return StopDecision(
        should_stop=True,
        reason=f"Unrecognized action {requested_action!r} outside standing authorization",
        category="unknown_action",
        details=(requested_action,),
    )


def evaluate_gate_check(
    repo_root: Path,
    state: dict[str, Any],
    *,
    review_report: dict[str, Any] | None = None,
    check_git: bool = True,
) -> GateCheckResult:
    """Evaluate all pre-integration quality, CI, and Helium review gates."""
    failures: list[str] = []
    notes: list[str] = []

    audit = audit_repository(repo_root, check_git=check_git)
    if not audit.ok:
        failures.extend(f"audit: {err}" for err in audit.errors)

    active = state.get("active_run", {})
    change_kind = active.get("change_kind", "python_or_config")
    local = active.get("local_checks", {})
    ci = active.get("ci_checks", {})
    current_head = resolve_head_sha(repo_root, active.get("head_sha"))
    if not current_head:
        failures.append("Unable to resolve exact current HEAD SHA")
        current_head = ""

    # Ruff and isort gate (mandatory for Python/config, explicit N/A for docs-only).
    ruff_status = local.get("ruff")
    isort_status = local.get("isort")
    if change_kind == "python_or_config":
        if ruff_status != "pass":
            failures.append(f"Ruff gate not passed for Python/config milestone: {ruff_status!r}")
        if isort_status != "pass":
            failures.append(f"isort gate not passed for Python/config milestone: {isort_status!r}")
    else:
        if ruff_status not in {"n/a", "pass"} or isort_status not in {"n/a", "pass"}:
            failures.append(
                "Docs-only milestone must explicitly mark ruff and isort as 'n/a' (or 'pass')"
            )
        else:
            notes.append("Docs-only milestone: Ruff and isort explicitly marked N/A.")

    for req_key in ("mirror_parity", "agent_memory", "fast_suite", "jvm_suite", "optimize_default"):
        if local.get(req_key) != "pass":
            failures.append(f"Local gate {req_key!r} not passed: {local.get(req_key)!r}")

    # Exact-SHA CI verification.
    if ci.get("head_sha") != current_head:
        failures.append(
            f"CI head_sha ({ci.get('head_sha')!r}) does not match current HEAD ({current_head!r})"
        )
    if ci.get("ci_conclusion") != "success":
        failures.append(f"CI workflow conclusion is not 'success': {ci.get('ci_conclusion')!r}")
    if ci.get("annotations", 1) != 0:
        failures.append(f"CI reported non-zero annotations: {ci.get('annotations')!r}")

    # Fresh manual Helium High review gate.
    if review_report is None:
        failures.append(
            "Missing independent Gemini 4 Helium (High) review report; "
            "integration is blocked until fresh manual /clear review completes"
        )
        stop = evaluate_stop_conditions(state, requested_action="helium_review_boundary")
    else:
        ingested = ingest_review_report(state, review_report, current_head_sha=current_head)
        if not ingested.accepted:
            failures.extend(f"review: {err}" for err in ingested.errors)
        if ingested.blocking_findings:
            failures.append(
                f"{len(ingested.blocking_findings)} open blocking review finding(s) remain"
            )
        if ingested.next_phase != "ready_to_integrate":
            failures.append(f"Review phase is {ingested.next_phase!r}, not 'ready_to_integrate'")
        stop = (
            evaluate_stop_conditions(
                state,
                requested_action="merge_after_gates",
                external_blocker=ingested.stop_reason if ingested.stop_required else None,
            )
            if not failures
            else evaluate_stop_conditions(state, requested_action="helium_review_boundary")
        )

    return GateCheckResult(
        ready_to_integrate=not failures and not stop.should_stop,
        failures=tuple(failures),
        notes=tuple(notes),
        stop_decision=stop,
    )


def recover_fresh_session(
    repo_root: Path, *, check_git: bool = True
) -> RecoveryReport:
    """Perform a cold-start reload strictly from canonical persisted files on disk."""
    audit = audit_repository(repo_root, check_git=check_git)
    state = load_workflow_state(repo_root)
    active = state.get("active_run", {})
    phase = str(active.get("phase", "blocked"))
    branch = str(active.get("branch", ""))
    base_sha = str(active.get("base_sha", ""))
    head_sha = resolve_head_sha(repo_root, active.get("head_sha"))

    mem_handoff = (repo_root / ".agents" / "memory" / "handoff.md").read_text(
        encoding="utf-8"
    )
    status_match = HANDOFF_STATUS_RE.search(mem_handoff)
    handoff_status = status_match.group(1) if status_match else None

    handoff_rel = str(active.get("review_handoff_path", ".agents/memory/review_handoff.md"))
    report_rel = str(active.get("review_report_path", ".agents/memory/review_report.json"))
    review_handoff_present = (repo_root / handoff_rel).is_file()
    review_report_present = (repo_root / report_rel).is_file()

    next_plan = select_next_milestone(state)

    if not audit.ok:
        next_action = f"Fix audit error(s) before proceeding: {'; '.join(audit.errors)}"
    elif phase == "awaiting_helium_review":
        if review_report_present:
            next_action = (
                f"Run `python3 tools/autonomous_workflow.py ingest-review --report {report_rel}` "
                "to consume Helium findings."
            )
        else:
            next_action = (
                "Stop for manual `/clear` + Gemini 4 Helium (High) independent review "
                f"using `{handoff_rel}`."
            )
    elif phase == "remediating":
        next_action = (
            "Consume blocking findings from review report, implement fixes with Gemini 4 Neon (High), "
            "rerun local+CI gates, and prepare exact-SHA Helium re-review."
        )
    elif phase == "ready_to_integrate":
        next_action = (
            "Run `python3 tools/autonomous_workflow.py gate-check` and integrate into `main`."
        )
    elif phase == "integrated":
        next_action = (
            f"Start next eligible roadmap milestone: {next_plan.primary_id or 'none'}"
        )
    else:
        next_action = f"Resume active milestone in phase {phase!r} on branch `{branch}`."

    return RecoveryReport(
        ok=audit.ok,
        active_milestone=str(active.get("milestone_id", "")),
        phase=phase,
        branch=branch,
        base_sha=base_sha,
        head_sha=head_sha,
        handoff_status=handoff_status,
        review_handoff_present=review_handoff_present,
        review_report_present=review_report_present,
        next_eligible_milestone=next_plan.primary_id,
        next_action=next_action,
        audit=audit,
    )


def send_completion_notification(
    title: str,
    content: str,
    *,
    sound_path: str | None = None,
    dry_run: bool = False,
) -> NotificationResult:
    """Send Android notification via Termux:API and play subtle completion sound (no vibration)."""
    notif_bin = shutil.which("termux-notification")
    player_bin = shutil.which("termux-media-player")

    chosen_sound = sound_path
    if chosen_sound is None:
        for candidate in DEFAULT_SOUND_CANDIDATES:
            if os.path.isfile(candidate):
                chosen_sound = candidate
                break

    if dry_run:
        return NotificationResult(
            notification_status="dry_run",
            notification_detail=(
                f"would invoke {notif_bin or 'termux-notification'} without vibration"
            ),
            sound_status="dry_run",
            sound_detail=f"would invoke {player_bin or 'termux-media-player'} with {chosen_sound}",
            vibration_used=False,
        )

    if notif_bin:
        notif_cmd = [
            notif_bin,
            "--title",
            title,
            "--content",
            content,
            "--sound",
        ]
        try:
            proc = subprocess.run(
                notif_cmd, text=True, capture_output=True, timeout=15, check=False
            )
            if proc.returncode == 0:
                notif_status = "delivered"
                notif_detail = f"termux-notification exit 0 ({title})"
            else:
                notif_status = "failed"
                notif_detail = f"exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()}"
        except (OSError, subprocess.SubprocessError) as exc:
            notif_status = "failed"
            notif_detail = str(exc)
    else:
        notif_status = "unavailable"
        notif_detail = "termux-notification not found on PATH"

    if player_bin and chosen_sound and os.path.isfile(chosen_sound):
        try:
            proc = subprocess.run(
                [player_bin, "play", chosen_sound],
                text=True,
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                sound_status = "delivered"
                sound_detail = f"played {os.path.basename(chosen_sound)}"
            else:
                sound_status = "failed"
                sound_detail = f"exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()}"
        except (OSError, subprocess.SubprocessError) as exc:
            sound_status = "failed"
            sound_detail = str(exc)
    else:
        sound_status = "unavailable"
        sound_detail = (
            "termux-media-player not found on PATH"
            if not player_bin
            else "no notification audio file found"
        )

    return NotificationResult(
        notification_status=notif_status,
        notification_detail=notif_detail,
        sound_status=sound_status,
        sound_detail=sound_detail,
        vibration_used=False,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="mlog-py autonomous engineering workflow controller"
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (default: detected mlog-py root)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Audit memory, policy, and boundaries")
    p_audit.add_argument("--json", action="store_true")
    p_audit.add_argument("--no-git", action="store_true")

    p_next = sub.add_parser("next-milestone", help="Select next eligible milestone")
    p_next.add_argument("--json", action="store_true")
    p_next.add_argument("--prompt", action="store_true")

    p_prep = sub.add_parser("prepare-review", help="Generate Helium review handoff")
    p_prep.add_argument("--milestone-id", required=True)
    p_prep.add_argument("--title", required=True)
    p_prep.add_argument("--branch", required=True)
    p_prep.add_argument("--base-sha", required=True)
    p_prep.add_argument("--head-sha", default="HEAD")
    p_prep.add_argument("--review-worktree", required=True)
    p_prep.add_argument("--pr", type=int, default=None)
    p_prep.add_argument("--ci-summary", default="Pending exact-SHA CI verification")
    p_prep.add_argument("--test-cmd", action="append", default=[])
    p_prep.add_argument("--evidence", action="append", default=[])
    p_prep.add_argument("--risk", action="append", default=[])
    p_prep.add_argument("--output", type=Path, default=None)

    p_ingest = sub.add_parser("ingest-review", help="Ingest Helium review report JSON")
    p_ingest.add_argument("--report", type=Path, required=True)
    p_ingest.add_argument("--head-sha", default=None)
    p_ingest.add_argument("--write-state", action="store_true")
    p_ingest.add_argument("--json", action="store_true")

    p_gate = sub.add_parser("gate-check", help="Evaluate pre-integration gates")
    p_gate.add_argument("--report", type=Path, default=None)
    p_gate.add_argument("--no-git", action="store_true")
    p_gate.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("recover", help="Cold-start fresh-session recovery")
    p_rec.add_argument("--json", action="store_true")
    p_rec.add_argument("--no-git", action="store_true")

    p_notify = sub.add_parser("notify", help="Send Termux completion notification")
    p_notify.add_argument("--title", required=True)
    p_notify.add_argument("--content", required=True)
    p_notify.add_argument("--sound", default=None)
    p_notify.add_argument("--dry-run", action="store_true")
    p_notify.add_argument("--json", action="store_true")

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root: Path = args.repo_root.resolve()

    if args.command == "audit":
        report = audit_repository(repo_root, check_git=not args.no_git)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(f"Audit OK: {report.ok} (head={report.resolved_head_sha})")
            for err in report.errors:
                print(f"  ERROR: {err}")
            for warn in report.warnings:
                print(f"  WARN: {warn}")
        return 0 if report.ok else 1

    if args.command == "next-milestone":
        state = load_workflow_state(repo_root)
        plan = select_next_milestone(state)
        if args.json:
            print(json.dumps(plan.to_dict(), indent=2))
        elif args.prompt:
            print(plan.prompt_markdown, end="")
        else:
            print(
                f"Primary: {plan.primary_id} ({plan.primary_wave}) | "
                f"Eligible: {', '.join(plan.eligible_ids) or 'none'}"
            )
        return 0

    if args.command == "prepare-review":
        resolved = resolve_head_sha(repo_root, args.head_sha)
        if not resolved:
            print("ERROR: Could not resolve exact 40-hex head SHA", file=sys.stderr)
            return 1
        handoff_md = build_review_handoff(
            repo_root,
            milestone_id=args.milestone_id,
            title=args.title,
            branch=args.branch,
            base_sha=args.base_sha,
            head_sha=resolved,
            review_worktree=args.review_worktree,
            pr_number=args.pr,
            test_commands=args.test_cmd or ["python3 run_tests.py --all"],
            evidence_paths=args.evidence or [".agents/memory/workflow_state.json"],
            risk_areas=args.risk or ["Verify all protected boundaries and regressions."],
            ci_summary=args.ci_summary,
        )
        validation_errors = validate_review_handoff(handoff_md)
        if validation_errors:
            print(f"ERROR: Invalid review handoff: {validation_errors}", file=sys.stderr)
            return 1
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(handoff_md, encoding="utf-8")
            print(f"Wrote review handoff to {args.output}")
        else:
            print(handoff_md, end="")
        return 0

    if args.command == "ingest-review":
        state = load_workflow_state(repo_root)
        report_data = json.loads(args.report.read_text(encoding="utf-8"))
        head_sha = resolve_head_sha(
            repo_root, args.head_sha or state.get("active_run", {}).get("head_sha")
        )
        if not head_sha:
            print("ERROR: Could not resolve current head SHA", file=sys.stderr)
            return 1
        result = ingest_review_report(state, report_data, current_head_sha=head_sha)
        if args.write_state and result.accepted:
            state["active_run"]["phase"] = result.next_phase
            if result.next_phase == "remediating":
                state["active_run"]["remediation_round"] = (
                    int(state["active_run"].get("remediation_round", 0)) + 1
                )
            save_workflow_state(repo_root, state)
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(
                f"Review accepted={result.accepted} verdict={result.verdict} "
                f"next_phase={result.next_phase} blocking={len(result.blocking_findings)}"
            )
            for err in result.errors:
                print(f"  ERROR: {err}")
        return 0 if result.accepted and not result.errors else 1

    if args.command == "gate-check":
        state = load_workflow_state(repo_root)
        report_data = (
            json.loads(args.report.read_text(encoding="utf-8"))
            if args.report and args.report.is_file()
            else None
        )
        gate_res = evaluate_gate_check(
            repo_root, state, review_report=report_data, check_git=not args.no_git
        )
        if args.json:
            print(json.dumps(gate_res.to_dict(), indent=2))
        else:
            print(f"Ready to integrate: {gate_res.ready_to_integrate}")
            for fail in gate_res.failures:
                print(f"  FAIL: {fail}")
            for note in gate_res.notes:
                print(f"  NOTE: {note}")
        return 0 if gate_res.ready_to_integrate else 1

    if args.command == "recover":
        rec = recover_fresh_session(repo_root, check_git=not args.no_git)
        if args.json:
            print(json.dumps(rec.to_dict(), indent=2))
        else:
            print(
                f"Recovery OK: {rec.ok} | Milestone: {rec.active_milestone} | "
                f"Phase: {rec.phase} | Branch: {rec.branch} | Head: {rec.head_sha}"
            )
            print(f"Next Eligible Roadmap Item: {rec.next_eligible_milestone}")
            print(f"Next Action: {rec.next_action}")
        return 0 if rec.ok else 1

    if args.command == "notify":
        notify_res = send_completion_notification(
            args.title,
            args.content,
            sound_path=args.sound,
            dry_run=args.dry_run,
        )
        if args.json:
            print(json.dumps(notify_res.to_dict(), indent=2))
        else:
            print(
                f"Notification: {notify_res.notification_status} ({notify_res.notification_detail}) | "
                f"Sound: {notify_res.sound_status} ({notify_res.sound_detail}) | "
                f"Vibration: {notify_res.vibration_used}"
            )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

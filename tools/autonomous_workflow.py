#!/usr/bin/env python3
"""Authoritative autonomous engineering workflow engine for mlog-py.

Implements operational state management (schema v2 with v1 migration),
dependency-aware roadmap selection, canonical memory/handoff auditing,
cross-worktree shared review exchange (git-common-dir), compact Gemini 4
Helium review handoff generation with nonce and SHA-256 binding, strict
schema/provenance-aware review report ingestion, legal phase transition
enforcement, stop-condition evaluation, fresh-session cold-start recovery,
and optional Termux completion notifications.

Pure Python >=3.11 standard library only (zero external runtime dependencies).
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import copy
import dataclasses
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, TypeGuard

REPO_ROOT = Path(__file__).resolve().parent.parent

CURRENT_SCHEMA_VERSION = 2
SUPPORTED_MIGRATION_SOURCE_VERSIONS = frozenset({1})
REVIEW_REPORT_SCHEMA_VERSION = 2
HANDOFF_META_SCHEMA_VERSION = 1
EVIDENCE_SCHEMA_VERSION = 1

DEFAULT_GIT_TIMEOUT_SECONDS = 30.0

IMPLEMENTER_MODEL = "Gemini 4 Neon (High)"
REVIEWER_MODEL = "Gemini 4 Helium (High)"
REQUIRED_REVIEW_CONTEXT = "fresh_manual_session"

PROVENANCE_LIMITATION_NOTE = (
    "Local unsigned JSON cannot cryptographically authenticate LLM model identity "
    "or verify that a manual /clear session occurred; external/owner attestation or "
    "GitHub review protection is required for cryptographic merge authorization."
)

PROTECTED_AGENTS_FILE = "AGENTS.md"
PROTECTED_EXTERNAL_MINDUSTRY_REPO = "../Mindustry"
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
    "docs/DEVELOPMENT_STRATEGY.md",
    "docs/adr/0007-autonomous-engineering-workflow.md",
)

# Retained for backward-compatible symbol imports; actual policy enforcement
# uses balanced-parenthesis scanning in find_forbidden_helium_subagent_directives().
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

LEGAL_PHASE_TRANSITIONS: dict[str, frozenset[str]] = {
    "planning": frozenset({"implementing", "blocked"}),
    "implementing": frozenset({"ci_verifying", "blocked"}),
    "ci_verifying": frozenset({"awaiting_helium_review", "implementing", "blocked"}),
    "awaiting_helium_review": frozenset(
        {"remediating", "ready_to_integrate", "blocked"}
    ),
    "remediating": frozenset({"ci_verifying", "awaiting_helium_review", "blocked"}),
    "ready_to_integrate": frozenset(
        {"integrated", "awaiting_helium_review", "blocked"}
    ),
    "integrated": frozenset({"planning"}),
    "blocked": frozenset(),
}

RECOVERY_TARGET_PHASES = frozenset(
    {"planning", "implementing", "awaiting_helium_review", "remediating"}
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
RESOLVED_DECISION_STATUSES = frozenset({"decided", "completed", "verified"})

REQUIRED_LOCAL_CHECKS: tuple[str, ...] = (
    "mirror_parity",
    "agent_memory",
    "fast_suite",
    "jvm_suite",
    "optimize_default",
)
ALL_LOCAL_CHECK_KEYS: tuple[str, ...] = ("ruff", "isort", *REQUIRED_LOCAL_CHECKS)

DOCS_ONLY_EXACT_ALLOWLIST = frozenset({".agents/memory/workflow_state.json"})
DOCS_ONLY_SUFFIXES = frozenset({".md", ".rst", ".txt"})

FORBIDDEN_STANDING_FLAGS: tuple[str, ...] = (
    "destructive_git_ops",
    "unrelated_merges",
    "out_of_scope_releases",
    "modify_agents_md",
    "regenerate_protected_stubs_without_decision",
)

STANDING_ACTION_AUTH_FLAGS: dict[str, str] = {
    "commit_branch": "in_scope_branch_commit",
    "push_branch": "in_scope_branch_push",
    "open_pr": "in_scope_pr_open",
    "merge_after_gates": "in_scope_merge_after_all_gates",
}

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
NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_MILESTONE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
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

EXCHANGE_SUBDIR = ("mlog-workflow", "reviews")
LOCK_SUBDIR = ("mlog-workflow", "locks")


def _is_strict_int(value: Any) -> TypeGuard[int]:
    """Return True only for genuine integers (explicitly rejecting bool)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _canonical_json_sha256(data: Any) -> str:
    """Compute a deterministic SHA-256 hex digest for JSON-serializable data."""
    payload = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_valid_branch_name(branch: Any) -> bool:
    if not isinstance(branch, str) or not SAFE_BRANCH_RE.match(branch):
        return False
    if any(
        bad in branch
        for bad in ("..", "//", "@{", ".lock")
    ):
        return False
    return not branch.endswith(("/", "."))


def _is_safe_repo_relative_path(raw: Any) -> bool:
    """Lexically verify that raw is a non-empty relative path without traversal."""
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        return False
    if raw.startswith(("/", "\\")):
        return False
    if "\\" in raw:
        return False
    parts = raw.split("/")
    if any(part in ("", "..") for part in parts):
        return False
    # Disallow Windows-style drive prefixes too.
    return not (len(parts[0]) >= 2 and parts[0][1] == ":")


def resolve_contained_path(
    base_dir: Path,
    raw_path: str | Path,
    *,
    allow_dirs: tuple[Path, ...] = (),
    require_relative: bool = False,
) -> Path:
    """Resolve raw_path and verify containment within base_dir or allow_dirs."""
    raw_str = str(raw_path)
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Invalid path: {raw_path!r}")
    if require_relative and not _is_safe_repo_relative_path(raw_str):
        raise ValueError(f"Path must be safe repo-relative without traversal: {raw_str!r}")

    candidate = Path(raw_path)
    if not candidate.is_absolute():
        if ".." in candidate.parts:
            raise ValueError(f"Relative path traversal rejected: {raw_str!r}")
        resolved = (base_dir / candidate).resolve()
    else:
        if require_relative:
            raise ValueError(f"Absolute path rejected where relative required: {raw_str!r}")
        resolved = candidate.resolve()

    allowed_roots = [base_dir.resolve(), *(d.resolve() for d in allow_dirs)]
    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise ValueError(
        f"Path {raw_str!r} escapes allowed directory boundaries"
    )


def find_forbidden_helium_subagent_directives(text: str) -> list[str]:
    """Find invoke_subagent(...) calls referencing Helium using balanced parens."""
    matches: list[str] = []
    idx = 0
    lower_text = text.lower()
    needle = "invoke_subagent"

    while True:
        pos = lower_text.find(needle, idx)
        if pos == -1:
            break
        # Require identifier boundary before invoke_subagent.
        if pos > 0 and (text[pos - 1].isalnum() or text[pos - 1] == "_"):
            idx = pos + len(needle)
            continue
        cursor = pos + len(needle)
        while cursor < len(text) and text[cursor].isspace():
            cursor += 1
        if cursor >= len(text) or text[cursor] != "(":
            idx = pos + len(needle)
            continue

        # Balanced-parenthesis scan respecting quoted strings and escapes.
        depth = 0
        in_quote: str | None = None
        escaped = False
        end = -1
        for scan in range(cursor, len(text)):
            ch = text[scan]
            if in_quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
                continue
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = scan + 1
                    break

        snippet = text[pos:end] if end != -1 else text[pos : min(len(text), cursor + 200)]
        if "helium" in snippet.lower():
            matches.append(snippet)
        idx = end if end != -1 else cursor + 1

    return matches


def is_docs_only_file(rel_path: str) -> bool:
    """Return True only for allowlisted documentation/state files."""
    normalized = rel_path.replace("\\", "/").lstrip("./")
    if normalized in DOCS_ONLY_EXACT_ALLOWLIST:
        return True
    name = os.path.basename(normalized)
    if name == "MANIFEST.in":
        return False
    return Path(normalized).suffix.lower() in DOCS_ONLY_SUFFIXES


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
    already_ingested: bool = False
    report_digest: str | None = None
    provenance_limitation: str = PROVENANCE_LIMITATION_NOTE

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
            "already_ingested": self.already_ingested,
            "report_digest": self.report_digest,
            "provenance_limitation": self.provenance_limitation,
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
    review_exchange_path: str | None = None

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
            "review_exchange_path": self.review_exchange_path,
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
    repo_root: Path,
    args: list[str],
    *,
    check: bool = False,
    timeout: float = DEFAULT_GIT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[str]:
    """Run git with an explicit argument array and mandatory timeout (fail closed)."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=repo_root,
            text=True,
            capture_output=True,
            check=check,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        if check:
            raise
        return subprocess.CompletedProcess(
            ["git", *args],
            returncode=124,
            stdout="",
            stderr=f"git command timed out after {timeout}s: {exc.cmd}",
        )
    except OSError as exc:
        if check:
            raise
        return subprocess.CompletedProcess(
            ["git", *args],
            returncode=127,
            stdout="",
            stderr=f"git execution failed: {exc}",
        )


def resolve_git_common_dir(repo_root: Path) -> Path | None:
    """Resolve the shared git-common-dir across linked worktrees."""
    proc = _run_git(repo_root, ["rev-parse", "--git-common-dir"])
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    common = Path(raw)
    if not common.is_absolute():
        common = repo_root / common
    return common.resolve()


def _lock_path_for(target: Path, repo_root: Path | None = None) -> Path:
    """Place advisory lockfiles outside the git worktree to avoid dirtying it."""
    key = hashlib.sha256(str(target.resolve()).encode("utf-8")).hexdigest()[:24]
    base: Path | None = None
    if repo_root is not None:
        common = resolve_git_common_dir(repo_root)
        if common is not None:
            base = common.joinpath(*LOCK_SUBDIR)
    if base is None:
        # Check whether target already lives inside a git common dir.
        for parent in (target.parent, *target.parent.parents):
            if parent.name == LOCK_SUBDIR[0]:
                base = parent / LOCK_SUBDIR[1]
                break
    if base is None:
        base = Path(tempfile.gettempdir()) / "mlog-workflow-locks"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{key}.lock"


def _fsync_dir(dir_path: Path) -> None:
    """Best-effort directory fsync so atomic renames survive crashes."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        dir_fd = os.open(str(dir_path), flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


@contextlib.contextmanager
def _exclusive_file_lock(
    target: Path, *, repo_root: Path | None = None
) -> Iterator[None]:
    """Acquire an exclusive advisory flock for target outside the worktree."""
    lock_file = _lock_path_for(target, repo_root=repo_root)
    with open(lock_file, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write_text_unlocked(path: Path, payload: str) -> Path:
    """Write text to sibling temp file, flush + fsync, os.replace, fsync dir."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        _fsync_dir(path.parent)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def _atomic_write_text(
    path: Path, payload: str, *, repo_root: Path | None = None
) -> Path:
    """Atomically write text under exclusive flock + fsync + os.replace."""
    with _exclusive_file_lock(path, repo_root=repo_root):
        return _atomic_write_text_unlocked(path, payload)


def review_exchange_dir(
    repo_root: Path, milestone_id: str, head_sha: str
) -> Path:
    """Return canonical shared exchange directory under git-common-dir."""
    if not isinstance(milestone_id, str) or not SAFE_MILESTONE_ID_RE.match(milestone_id):
        raise ValueError(f"Invalid milestone_id for exchange path: {milestone_id!r}")
    if not isinstance(head_sha, str) or not HEX_SHA_RE.match(head_sha):
        raise ValueError(f"Invalid 40-hex head_sha for exchange path: {head_sha!r}")
    common_dir = resolve_git_common_dir(repo_root)
    if common_dir is None:
        raise ValueError("Unable to resolve git-common-dir for shared review exchange")
    exchange_root = common_dir.joinpath(*EXCHANGE_SUBDIR).resolve()
    target = (exchange_root / milestone_id / head_sha).resolve()
    target.relative_to(exchange_root)
    return target


def workflow_state_path(repo_root: Path) -> Path:
    return repo_root / ".agents" / "memory" / "workflow_state.json"


def load_json_object(path: Path, label: str = "JSON file") -> dict[str, Any]:
    """Read a UTF-8 JSON file and strictly require a top-level JSON object."""
    if not path.is_file():
        raise FileNotFoundError(f"Missing {label}: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{label} root must be a JSON object, got {type(data).__name__}")
    return data


def load_workflow_state(repo_root: Path) -> dict[str, Any]:
    return load_json_object(workflow_state_path(repo_root), "workflow_state.json")


def save_workflow_state(
    repo_root: Path, state: dict[str, Any], *, _already_locked: bool = False
) -> Path:
    """Persist workflow_state.json atomically with flock + fsync + os.replace."""
    errors = validate_workflow_state(state)
    if errors:
        raise ValueError(f"Refusing to save invalid workflow state: {errors}")
    path = workflow_state_path(repo_root)
    payload = json.dumps(state, indent=2, sort_keys=False) + "\n"
    if _already_locked:
        return _atomic_write_text_unlocked(path, payload)
    return _atomic_write_text(path, payload, repo_root=repo_root)


@contextlib.contextmanager
def locked_workflow_state(repo_root: Path) -> Iterator[dict[str, Any]]:
    """Hold an exclusive lock across read-modify-write of workflow_state.json."""
    path = workflow_state_path(repo_root)
    with _exclusive_file_lock(path, repo_root=repo_root):
        state = load_json_object(path, "workflow_state.json")
        yield state


def migrate_workflow_state(state: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Migrate a workflow_state.json object to CURRENT_SCHEMA_VERSION (v2).

    Does NOT silently forgive invalid security settings (e.g., stub approval
    without a backing decision still fails validate_workflow_state).
    """
    if not isinstance(state, dict):
        raise TypeError("workflow_state.json root must be a JSON object")
    version = state.get("schema_version")
    if not _is_strict_int(version):
        raise ValueError(f"Unsupported schema_version for migration: {version!r}")
    if version == CURRENT_SCHEMA_VERSION:
        return copy.deepcopy(state), []
    if version not in SUPPORTED_MIGRATION_SOURCE_VERSIONS:
        raise ValueError(f"Unsupported schema_version for migration: {version!r}")

    migrated = copy.deepcopy(state)
    notes: list[str] = [f"Upgraded schema_version from {version} to {CURRENT_SCHEMA_VERSION}"]
    migrated["schema_version"] = CURRENT_SCHEMA_VERSION

    policy = migrated.get("policy")
    if isinstance(policy, dict):
        auth = policy.get("standing_authorizations")
        if isinstance(auth, dict) and "regenerate_protected_stubs_without_decision" not in auth:
            auth["regenerate_protected_stubs_without_decision"] = False
            notes.append(
                "Added policy.standing_authorizations.regenerate_protected_stubs_without_decision=false"
            )

    active = migrated.get("active_run")
    if isinstance(active, dict):
        local_checks = active.get("local_checks")
        if isinstance(local_checks, dict) and "head_sha" not in local_checks:
            local_checks["head_sha"] = None
            notes.append("Added active_run.local_checks.head_sha=null")
        defaults: dict[str, Any] = {
            "stub_regeneration_decision": None,
            "review_handoff_id": None,
            "review_handoff_sha256": None,
            "consumed_handoff_ids": [],
            "last_ingested_review": None,
            "blocking_decisions": [],
        }
        for key, default_val in defaults.items():
            if key not in active:
                active[key] = copy.deepcopy(default_val)
                notes.append(f"Added active_run.{key}")

    return migrated, notes


def get_actual_head_sha(repo_root: Path) -> str | None:
    """Resolve the live git commit SHA at HEAD (fail closed on error)."""
    proc = _run_git(repo_root, ["rev-parse", "--verify", "HEAD^{commit}"])
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if HEX_SHA_RE.match(sha) else None


def verify_exact_head_sha(
    repo_root: Path,
    configured_sha: str | None = None,
    *,
    cli_head_sha: str | None = None,
) -> tuple[str | None, list[str]]:
    """Always query live HEAD and reject stale/mismatched pinned or CLI SHAs."""
    errors: list[str] = []
    actual_head = get_actual_head_sha(repo_root)
    if actual_head is None:
        return None, ["Could not resolve live git rev-parse HEAD commit SHA"]

    if configured_sha is not None and configured_sha != "HEAD":
        if not isinstance(configured_sha, str) or not HEX_SHA_RE.match(configured_sha):
            errors.append(
                f"Configured head_sha must be 'HEAD' or a 40-hex SHA: {configured_sha!r}"
            )
        elif configured_sha != actual_head:
            errors.append(
                f"Configured/pinned head_sha ({configured_sha}) does not match live "
                f"git rev-parse HEAD ({actual_head})"
            )

    if cli_head_sha is not None and cli_head_sha != "HEAD":
        if not isinstance(cli_head_sha, str) or not HEX_SHA_RE.match(cli_head_sha):
            errors.append(
                f"CLI --head-sha must be 'HEAD' or a 40-hex SHA: {cli_head_sha!r}"
            )
        elif cli_head_sha != actual_head:
            errors.append(
                f"CLI --head-sha ({cli_head_sha}) does not match live "
                f"git rev-parse HEAD ({actual_head})"
            )

    if errors:
        return None, errors
    return actual_head, []


def resolve_head_sha(
    repo_root: Path, configured_sha: str | None = None
) -> str | None:
    """Resolve live HEAD strictly; return None if configured_sha mismatches HEAD."""
    actual, errors = verify_exact_head_sha(repo_root, configured_sha)
    return actual if not errors else None


def validate_git_commit_sha(
    repo_root: Path, sha: Any, label: str = "SHA"
) -> str | None:
    """Validate 40-hex syntax and verify the commit object exists in git."""
    if not isinstance(sha, str) or not HEX_SHA_RE.match(sha):
        return f"{label} must be a lowercase 40-hex SHA: {sha!r}"
    proc = _run_git(repo_root, ["cat-file", "-e", f"{sha}^{{commit}}"])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return f"{label} commit {sha} does not exist in repository: {detail or 'cat-file failed'}"
    return None


def verify_ancestry(
    repo_root: Path, ancestor: str, descendant: str, label: str = "ancestry"
) -> str | None:
    """Verify both SHAs exist and ancestor is an ancestor of descendant."""
    anc_err = validate_git_commit_sha(repo_root, ancestor, f"{label} ancestor")
    if anc_err:
        return anc_err
    desc_err = validate_git_commit_sha(repo_root, descendant, f"{label} descendant")
    if desc_err:
        return desc_err
    proc = _run_git(
        repo_root, ["merge-base", "--is-ancestor", ancestor, descendant]
    )
    if proc.returncode != 0:
        return (
            f"{label}: {ancestor[:12]} is not an ancestor of {descendant[:12]}"
        )
    return None


def _current_branch_name(repo_root: Path) -> tuple[str | None, str | None]:
    """Return (branch_name, error). Returns (None, None) on detached HEAD."""
    proc = _run_git(repo_root, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    if proc.returncode == 0:
        name = proc.stdout.strip()
        return (name if name else None), None
    if proc.returncode == 1:
        return None, None  # Detached HEAD
    detail = (proc.stderr or proc.stdout).strip()
    return None, f"git symbolic-ref failed (rc={proc.returncode}): {detail}"


def _dirty_status_files(repo_root: Path) -> tuple[list[str] | None, str | None]:
    """Parse git status --porcelain=v1 -z cleanly, failing closed on git error."""
    proc = _run_git(repo_root, ["status", "--porcelain=v1", "-z"])
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return None, f"git status failed (rc={proc.returncode}): {detail}"
    entries = proc.stdout.split("\x00")
    dirty: list[str] = []
    idx = 0
    while idx < len(entries):
        rec = entries[idx]
        idx += 1
        if not rec:
            continue
        if len(rec) < 4:
            continue
        status_xy = rec[:2]
        path_part = rec[3:]
        if path_part:
            dirty.append(path_part)
        # In porcelain v1 -z, renames/copies include a second NUL-terminated orig path.
        if ("R" in status_xy or "C" in status_xy) and idx < len(entries):
            orig_part = entries[idx]
            idx += 1
            if orig_part:
                dirty.append(orig_part)
    return sorted(set(dirty)), None


def _changed_files_since(
    repo_root: Path, base_sha: str, head_sha: str = "HEAD"
) -> tuple[list[str] | None, str | None]:
    """Return changed file list for base_sha..head_sha, failing closed on error."""
    base_err = validate_git_commit_sha(repo_root, base_sha, "base_sha")
    if base_err:
        return None, base_err
    resolved_head = (
        get_actual_head_sha(repo_root) if head_sha == "HEAD" else head_sha
    )
    if not resolved_head:
        return None, "Could not resolve HEAD commit SHA for diff"
    head_err = validate_git_commit_sha(repo_root, resolved_head, "head_sha")
    if head_err:
        return None, head_err
    proc = _run_git(
        repo_root, ["diff", "--name-only", f"{base_sha}..{resolved_head}", "--"]
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        return None, f"git diff --name-only failed (rc={proc.returncode}): {detail}"
    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()], None


def check_optimize_default(repo_root: Path) -> tuple[bool, str]:
    """Verify compile_py(..., optimize=False) default via AST (fail closed)."""
    init_path = repo_root / "mlog" / "__init__.py"
    if not init_path.is_file():
        return False, f"Missing required file for optimize=False check: {init_path}"
    try:
        source = init_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(init_path))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
        return False, f"Failed to parse {init_path} for optimize=False check: {exc}"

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


def is_stub_regeneration_authorized(state: dict[str, Any]) -> tuple[bool, str]:
    """Verify stub regeneration approval is backed by a resolved explicit decision."""
    active = state.get("active_run")
    if not isinstance(active, dict):
        return False, "active_run missing or not an object"
    if active.get("stub_regeneration_approved") is not True:
        return False, "active_run.stub_regeneration_approved is not True"
    dec_id = active.get("stub_regeneration_decision")
    if not isinstance(dec_id, str) or not dec_id:
        return (
            False,
            "active_run.stub_regeneration_approved=True requires active_run.stub_regeneration_decision",
        )
    decisions = state.get("decisions")
    if not isinstance(decisions, dict) or dec_id not in decisions:
        return (
            False,
            f"stub_regeneration_decision {dec_id!r} not found in state.decisions",
        )
    decision = decisions[dec_id]
    if not isinstance(decision, dict):
        return False, f"Decision {dec_id!r} must be an object"
    if decision.get("status") not in RESOLVED_DECISION_STATUSES:
        return (
            False,
            f"Decision {dec_id!r} status {decision.get('status')!r} is not resolved",
        )
    if decision.get("authorizes_stub_regeneration") is not True:
        return (
            False,
            f"Decision {dec_id!r} does not set authorizes_stub_regeneration=True",
        )
    milestone_id = active.get("milestone_id")
    if decision.get("workstream") != milestone_id:
        return (
            False,
            (
                f"Decision {dec_id!r} workstream {decision.get('workstream')!r} "
                f"does not match active_run.milestone_id {milestone_id!r}"
            ),
        )
    return True, f"Stub regeneration authorized by decision {dec_id!r}"


def _check_external_mindustry(
    repo_root: Path, state: dict[str, Any], *, required: bool
) -> list[str]:
    """Verify external ../Mindustry repo is clean and pinned at baseline.mindustry_sha."""
    errors: list[str] = []
    rel = (
        state.get("policy", {})
        .get("protected_boundaries", {})
        .get("external_mindustry_repo", PROTECTED_EXTERNAL_MINDUSTRY_REPO)
    )
    if rel != PROTECTED_EXTERNAL_MINDUSTRY_REPO:
        errors.append(
            f"external_mindustry_repo must remain {PROTECTED_EXTERNAL_MINDUSTRY_REPO!r}, got {rel!r}"
        )
        return errors

    expected_sha = state.get("baseline", {}).get("mindustry_sha", "")
    if not isinstance(expected_sha, str) or not HEX_SHA_RE.match(expected_sha):
        errors.append(f"baseline.mindustry_sha must be a 40-hex SHA: {expected_sha!r}")
        return errors

    mindustry_dir = (repo_root / rel).resolve()
    if not mindustry_dir.is_dir():
        if required:
            errors.append(f"Required external Mindustry repo not found: {mindustry_dir}")
        return errors

    actual_sha = get_actual_head_sha(mindustry_dir)
    if actual_sha is None:
        errors.append(f"Could not resolve HEAD in external Mindustry repo: {mindustry_dir}")
        return errors
    if actual_sha != expected_sha:
        errors.append(
            f"External Mindustry HEAD ({actual_sha}) does not match "
            f"baseline.mindustry_sha ({expected_sha})"
        )
    dirty, dirty_err = _dirty_status_files(mindustry_dir)
    if dirty_err:
        errors.append(f"External Mindustry status check failed: {dirty_err}")
    elif dirty:
        errors.append(
            f"External Mindustry repository is dirty ({len(dirty)} path(s)): {dirty[:5]}"
        )
    return errors


def _validate_review_worktree(
    repo_root: Path, review_worktree: str, expected_head_sha: str
) -> list[str]:
    """Verify detached review worktree exists, belongs to same repo, is clean, and at HEAD."""
    errors: list[str] = []
    if not isinstance(review_worktree, str) or not review_worktree.strip():
        return ["review_worktree must be a non-empty path string"]
    wt_path = Path(review_worktree).resolve()
    if not wt_path.is_dir():
        return [f"Review worktree directory does not exist: {wt_path}"]

    repo_common = resolve_git_common_dir(repo_root)
    wt_common = resolve_git_common_dir(wt_path)
    if repo_common is None or wt_common is None or wt_common != repo_common:
        errors.append(
            f"Review worktree {wt_path} does not share git-common-dir with {repo_root}"
        )

    wt_head = get_actual_head_sha(wt_path)
    if wt_head is None:
        errors.append(f"Could not resolve HEAD in review worktree {wt_path}")
    elif wt_head != expected_head_sha:
        errors.append(
            f"Review worktree HEAD ({wt_head}) does not match expected SHA ({expected_head_sha})"
        )

    branch_name, branch_err = _current_branch_name(wt_path)
    if branch_err:
        errors.append(f"Review worktree branch check failed: {branch_err}")
    elif branch_name is not None:
        errors.append(
            f"Review worktree {wt_path} must use detached HEAD, not attached branch {branch_name!r}"
        )

    dirty, dirty_err = _dirty_status_files(wt_path)
    if dirty_err:
        errors.append(f"Review worktree status check failed: {dirty_err}")
    elif dirty:
        errors.append(
            f"Review worktree {wt_path} is not clean ({len(dirty)} dirty path(s)): {dirty[:5]}"
        )
    return errors


def validate_workflow_state(state: dict[str, Any]) -> list[str]:
    """Validate workflow_state.json v2 structure, policy invariants, and roadmap DAG."""
    errors: list[str] = []
    if not isinstance(state, dict):
        return ["workflow_state.json root must be a JSON object"]

    schema_ver = state.get("schema_version")
    if not _is_strict_int(schema_ver) or schema_ver != CURRENT_SCHEMA_VERSION:
        hint = (
            " (run 'migrate-state' to upgrade from v1)"
            if _is_strict_int(schema_ver) and schema_ver in SUPPORTED_MIGRATION_SOURCE_VERSIONS
            else ""
        )
        errors.append(
            f"schema_version must be integer {CURRENT_SCHEMA_VERSION}, got {schema_ver!r}{hint}"
        )

    baseline = state.get("baseline")
    if not isinstance(baseline, dict):
        errors.append("baseline must be an object")
    else:
        if baseline.get("mindustry_version") != "v160.7":
            errors.append("baseline.mindustry_version must remain 'v160.7'")
        if baseline.get("optimize_default") is not False:
            errors.append("baseline.optimize_default must remain False")
        m_sha = baseline.get("mindustry_sha")
        if not isinstance(m_sha, str) or not HEX_SHA_RE.match(m_sha):
            errors.append(f"baseline.mindustry_sha must be a 40-hex SHA: {m_sha!r}")

    policy = state.get("policy")
    max_rounds = 3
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
        raw_max_rounds = policy.get("max_remediation_rounds")
        if not _is_strict_int(raw_max_rounds) or raw_max_rounds < 1:
            errors.append(
                "policy.max_remediation_rounds must be a positive integer (bool rejected)"
            )
        else:
            max_rounds = raw_max_rounds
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
            if boundaries.get("external_mindustry_repo") != PROTECTED_EXTERNAL_MINDUSTRY_REPO:
                errors.append(
                    f"policy.protected_boundaries.external_mindustry_repo must be {PROTECTED_EXTERNAL_MINDUSTRY_REPO!r}"
                )
            if boundaries.get("optimize_default") is not False:
                errors.append("policy.protected_boundaries.optimize_default must be False")
        auth = policy.get("standing_authorizations")
        if not isinstance(auth, dict):
            errors.append("policy.standing_authorizations must be an object")
        else:
            for forbidden_flag in FORBIDDEN_STANDING_FLAGS:
                if auth.get(forbidden_flag) is not False:
                    errors.append(
                        f"policy.standing_authorizations.{forbidden_flag} must be False"
                    )

    decisions = state.get("decisions")
    if not isinstance(decisions, dict):
        errors.append("decisions must be an object")
        decision_ids: set[str] = set()
    else:
        decision_ids = set(decisions.keys())
        for dec_key, dec_val in decisions.items():
            if not isinstance(dec_val, dict):
                errors.append(
                    f"decisions.{dec_key} must be an object, got {type(dec_val).__name__}"
                )

    active = state.get("active_run")
    if not isinstance(active, dict):
        errors.append("active_run must be an object")
    else:
        milestone_id = active.get("milestone_id")
        if not isinstance(milestone_id, str) or not SAFE_MILESTONE_ID_RE.match(milestone_id):
            errors.append(
                f"active_run.milestone_id must match safe identifier pattern: {milestone_id!r}"
            )
        branch = active.get("branch")
        if not _is_valid_branch_name(branch):
            errors.append(f"active_run.branch is invalid: {branch!r}")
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
        rem_round = active.get("remediation_round")
        if not _is_strict_int(rem_round) or rem_round < 0 or rem_round > max_rounds:
            errors.append(
                f"active_run.remediation_round must be an integer in [0, {max_rounds}] "
                f"(bool rejected), got {rem_round!r}"
            )
        stub_approved = active.get("stub_regeneration_approved")
        if not isinstance(stub_approved, bool):
            errors.append("active_run.stub_regeneration_approved must be a boolean")
        elif stub_approved:
            ok_stub, stub_msg = is_stub_regeneration_authorized(state)
            if not ok_stub:
                errors.append(f"Unauthorized stub regeneration approval: {stub_msg}")

        for path_key in ("review_handoff_path", "review_report_path"):
            raw_rel = active.get(path_key)
            if raw_rel is not None and not _is_safe_repo_relative_path(raw_rel):
                errors.append(
                    f"active_run.{path_key} must be a safe repo-relative path: {raw_rel!r}"
                )

        handoff_id = active.get("review_handoff_id")
        if handoff_id is not None and (
            not isinstance(handoff_id, str) or not NONCE_RE.match(handoff_id)
        ):
            errors.append(
                f"active_run.review_handoff_id must be null or 32-hex nonce: {handoff_id!r}"
            )
        handoff_sha = active.get("review_handoff_sha256")
        if handoff_sha is not None and (
            not isinstance(handoff_sha, str) or not SHA256_RE.match(handoff_sha)
        ):
            errors.append(
                f"active_run.review_handoff_sha256 must be null or 64-hex SHA-256: {handoff_sha!r}"
            )
        consumed = active.get("consumed_handoff_ids", [])
        if not isinstance(consumed, list) or not all(
            isinstance(cid, str) and NONCE_RE.match(cid) for cid in consumed
        ):
            errors.append(
                "active_run.consumed_handoff_ids must be a list of 32-hex nonces"
            )
        last_ing = active.get("last_ingested_review")
        if last_ing is not None:
            if not isinstance(last_ing, dict):
                errors.append("active_run.last_ingested_review must be null or an object")
            else:
                if not isinstance(last_ing.get("report_digest"), str) or not SHA256_RE.match(
                    last_ing["report_digest"]
                ):
                    errors.append("active_run.last_ingested_review.report_digest invalid")
                if not isinstance(last_ing.get("head_sha"), str) or not HEX_SHA_RE.match(
                    last_ing["head_sha"]
                ):
                    errors.append("active_run.last_ingested_review.head_sha invalid")
                if not isinstance(last_ing.get("handoff_id"), str) or not NONCE_RE.match(
                    last_ing["handoff_id"]
                ):
                    errors.append("active_run.last_ingested_review.handoff_id invalid")

        blocking_decs = active.get("blocking_decisions", [])
        if not isinstance(blocking_decs, list) or not all(
            isinstance(d, str) and d in decision_ids for d in blocking_decs
        ):
            errors.append(
                "active_run.blocking_decisions must reference known decision IDs"
            )

        local_checks = active.get("local_checks")
        if not isinstance(local_checks, dict):
            errors.append("active_run.local_checks must be an object")
        else:
            lc_sha = local_checks.get("head_sha")
            if lc_sha is not None and (
                not isinstance(lc_sha, str) or not HEX_SHA_RE.match(lc_sha)
            ):
                errors.append(
                    f"active_run.local_checks.head_sha must be null or 40-hex SHA: {lc_sha!r}"
                )

        ci_checks = active.get("ci_checks")
        if not isinstance(ci_checks, dict):
            errors.append("active_run.ci_checks must be an object")
        else:
            cc_sha = ci_checks.get("head_sha")
            if cc_sha is not None and (
                not isinstance(cc_sha, str) or not HEX_SHA_RE.match(cc_sha)
            ):
                errors.append(
                    f"active_run.ci_checks.head_sha must be null or 40-hex SHA: {cc_sha!r}"
                )
            for run_key in ("ci_run_id", "publish_run_id"):
                val = ci_checks.get(run_key)
                if val is not None and (not _is_strict_int(val) or val <= 0):
                    errors.append(
                        f"active_run.ci_checks.{run_key} must be null or positive int (bool rejected)"
                    )
            ann = ci_checks.get("annotations")
            if ann is not None and (not _is_strict_int(ann) or ann < 0):
                errors.append(
                    "active_run.ci_checks.annotations must be null or non-negative int (bool rejected)"
                )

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


def transition_phase(
    state: dict[str, Any], target_phase: str
) -> list[str]:
    """Validate legal state-machine transition without mutating state."""
    active = state.get("active_run", {})
    current = active.get("phase")
    if current not in VALID_PHASES:
        return [f"Current active_run.phase is invalid: {current!r}"]
    if target_phase not in VALID_PHASES:
        return [f"Target phase is invalid: {target_phase!r}"]
    if target_phase == current:
        return []
    allowed = LEGAL_PHASE_TRANSITIONS.get(current, frozenset())
    if target_phase not in allowed:
        return [
            (
                f"Illegal phase transition {current!r} -> {target_phase!r} "
                f"(allowed: {sorted(allowed) or 'none; blocked is irreversible without authorized recovery'})"
            )
        ]
    return []


def authorize_recovery_transition(
    state: dict[str, Any],
    *,
    target_phase: str,
    decision_id: str,
) -> tuple[bool, list[str]]:
    """Explicitly authorize recovery from 'blocked' via a resolved decision."""
    active = state.get("active_run", {})
    if active.get("phase") != "blocked":
        return False, [
            f"Recovery transition only applies when phase=='blocked', got {active.get('phase')!r}"
        ]
    if target_phase not in RECOVERY_TARGET_PHASES:
        return False, [
            f"Invalid recovery target phase {target_phase!r}; allowed: {sorted(RECOVERY_TARGET_PHASES)}"
        ]
    decisions = state.get("decisions", {})
    decision = decisions.get(decision_id) if isinstance(decisions, dict) else None
    if not isinstance(decision, dict):
        return False, [f"Recovery decision {decision_id!r} not found in state.decisions"]
    if decision.get("status") not in RESOLVED_DECISION_STATUSES:
        return False, [
            f"Recovery decision {decision_id!r} is not resolved (status={decision.get('status')!r})"
        ]
    if decision.get("authorizes_recovery") is not True:
        return False, [
            f"Recovery decision {decision_id!r} does not set authorizes_recovery=True"
        ]
    milestone_id = active.get("milestone_id")
    if decision.get("workstream") != milestone_id:
        return False, [
            (
                f"Recovery decision {decision_id!r} workstream {decision.get('workstream')!r} "
                f"does not match active_run.milestone_id {milestone_id!r}"
            )
        ]
    return True, []


def _reset_checks_for_remediation(active: dict[str, Any]) -> None:
    """Invalidate SHA-bound local and CI checks upon entering remediation."""
    local_checks: dict[str, Any] = {"head_sha": None}
    for key in ALL_LOCAL_CHECK_KEYS:
        local_checks[key] = "pending"
    active["local_checks"] = local_checks
    active["ci_checks"] = {
        "head_sha": None,
        "ci_run_id": None,
        "ci_conclusion": "pending",
        "publish_run_id": None,
        "publish_conclusion": "pending",
        "annotations": None,
    }


def load_effective_active_run(
    repo_root: Path, state: dict[str, Any], actual_head: str | None
) -> tuple[dict[str, Any], Path | None, list[str]]:
    """Overlay exact-SHA shared exchange evidence & handoff metadata onto active_run."""
    active = copy.deepcopy(state.get("active_run", {}))
    errors: list[str] = []
    if not isinstance(active, dict) or not actual_head or not HEX_SHA_RE.match(actual_head):
        return active if isinstance(active, dict) else {}, None, errors
    milestone_id = active.get("milestone_id", "")
    if not isinstance(milestone_id, str) or not SAFE_MILESTONE_ID_RE.match(milestone_id):
        return active, None, errors

    try:
        ex_dir = review_exchange_dir(repo_root, milestone_id, actual_head)
    except ValueError:
        return active, None, errors

    # Overlay exact-SHA evidence.json if present (contained inside ex_dir).
    try:
        ev_path = resolve_contained_path(ex_dir, "evidence.json", require_relative=True)
    except ValueError as exc:
        errors.append(f"Unsafe shared evidence.json path: {exc}")
        ev_path = None
    if ev_path is not None and ev_path.is_file():
        try:
            ev = load_json_object(ev_path, "evidence.json")
        except (OSError, ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            errors.append(f"Corrupt shared evidence.json: {exc}")
        else:
            if ev.get("head_sha") == actual_head and ev.get("milestone_id") == milestone_id:
                if isinstance(ev.get("local_checks"), dict):
                    lc = copy.deepcopy(ev["local_checks"])
                    if lc.get("head_sha") == actual_head:
                        active["local_checks"] = lc
                    else:
                        errors.append(
                            f"Shared evidence.json local_checks.head_sha ({lc.get('head_sha')!r}) "
                            f"does not match exact HEAD ({actual_head})"
                        )
                if isinstance(ev.get("ci_checks"), dict):
                    cc = copy.deepcopy(ev["ci_checks"])
                    if cc.get("head_sha") == actual_head:
                        active["ci_checks"] = cc
                    else:
                        errors.append(
                            f"Shared evidence.json ci_checks.head_sha ({cc.get('head_sha')!r}) "
                            f"does not match exact HEAD ({actual_head})"
                        )
            else:
                errors.append(
                    "Shared evidence.json milestone_id/head_sha mismatch against exact HEAD"
                )

    # Overlay exact-SHA handoff metadata if present (contained inside ex_dir).
    try:
        meta_path = resolve_contained_path(
            ex_dir, "review_handoff.meta.json", require_relative=True
        )
    except ValueError as exc:
        errors.append(f"Unsafe shared review_handoff.meta.json path: {exc}")
        meta_path = None
    if meta_path is not None and meta_path.is_file():
        try:
            meta = load_json_object(meta_path, "review_handoff.meta.json")
        except (OSError, ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            errors.append(f"Corrupt shared review_handoff.meta.json: {exc}")
        else:
            if meta.get("head_sha") == actual_head and meta.get("milestone_id") == milestone_id:
                state_hid = active.get("review_handoff_id")
                state_hsha = active.get("review_handoff_sha256")
                meta_hid = meta.get("handoff_id")
                meta_hsha = meta.get("handoff_sha256")
                if state_hid is not None and meta_hid != state_hid:
                    errors.append(
                        f"Shared review_handoff.meta.json handoff_id ({meta_hid!r}) "
                        f"conflicts with active_run.review_handoff_id ({state_hid!r})"
                    )
                elif state_hsha is not None and meta_hsha != state_hsha:
                    errors.append(
                        f"Shared review_handoff.meta.json handoff_sha256 ({meta_hsha!r}) "
                        f"conflicts with active_run.review_handoff_sha256 ({state_hsha!r})"
                    )
                else:
                    if isinstance(meta_hid, str) and NONCE_RE.match(meta_hid):
                        active["review_handoff_id"] = meta_hid
                    if isinstance(meta_hsha, str) and SHA256_RE.match(meta_hsha):
                        active["review_handoff_sha256"] = meta_hsha
                    if isinstance(meta.get("review_worktree"), str) and meta["review_worktree"]:
                        active["review_worktree"] = meta["review_worktree"]

    return active, ex_dir, errors


def _scan_policy_files(
    repo_root: Path, state: dict[str, Any] | None, resolved_head: str | None
) -> list[str]:
    errors: list[str] = []
    paths_to_scan: list[tuple[str, Path]] = [
        (rel, repo_root / rel) for rel in POLICY_SCAN_FILES
    ]
    # Dynamically scan local and shared review handoffs when present.
    local_handoff = repo_root / ".agents" / "memory" / "review_handoff.md"
    if local_handoff.is_file():
        paths_to_scan.append((".agents/memory/review_handoff.md", local_handoff))
    if state is not None and resolved_head:
        active = state.get("active_run", {})
        ms_id = active.get("milestone_id", "") if isinstance(active, dict) else ""
        if isinstance(ms_id, str) and SAFE_MILESTONE_ID_RE.match(ms_id):
            try:
                shared_handoff = review_exchange_dir(repo_root, ms_id, resolved_head) / "review_handoff.md"
                if shared_handoff.is_file():
                    paths_to_scan.append((str(shared_handoff), shared_handoff))
            except ValueError:
                pass

    for label, path in paths_to_scan:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"Failed to read policy scan file {label}: {exc}")
            continue
        hits = find_forbidden_helium_subagent_directives(text)
        if hits:
            errors.append(
                f"Forbidden Helium subagent directive found in {label}; "
                "Helium reviews must use a fresh manual /clear session"
            )
    return errors


def audit_repository(repo_root: Path, *, check_git: bool = True) -> AuditReport:
    """Audit canonical memory, policy, and protected boundaries (fail closed)."""
    errors: list[str] = []
    warnings: list[str] = []
    checked_files: list[str] = []

    for rel in CANONICAL_FILES:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"Missing canonical file: {rel}")
        else:
            checked_files.append(rel)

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

    # Check optimize=False default invariant (fail closed).
    opt_ok, opt_msg = check_optimize_default(repo_root)
    if not opt_ok:
        errors.append(opt_msg)

    # Validate workflow_state.json.
    state: dict[str, Any] | None = None
    if workflow_state_path(repo_root).is_file():
        try:
            state = load_workflow_state(repo_root)
            errors.extend(validate_workflow_state(state))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError) as exc:
            errors.append(f"Invalid workflow_state.json: {exc}")

    resolved_head: str | None = None
    if check_git and state is not None:
        active = state.get("active_run", {})
        if not isinstance(active, dict):
            errors.append("active_run must be an object for git audit")
        else:
            actual_head, head_errs = verify_exact_head_sha(
                repo_root, active.get("head_sha")
            )
            if head_errs or actual_head is None:
                errors.extend(head_errs or ["Could not resolve git HEAD SHA"])
            else:
                resolved_head = actual_head
                base_sha = active.get("base_sha", "")
                anc_err = verify_ancestry(
                    repo_root, base_sha, actual_head, "base_sha..HEAD"
                )
                if anc_err:
                    errors.append(anc_err)
                else:
                    committed_changed, diff_err = _changed_files_since(
                        repo_root, base_sha, actual_head
                    )
                    dirty_files, dirty_err = _dirty_status_files(repo_root)
                    if diff_err:
                        errors.append(diff_err)
                    if dirty_err:
                        errors.append(dirty_err)
                    if committed_changed is not None and dirty_files is not None:
                        all_touched = sorted(set(committed_changed) | set(dirty_files))
                        allow_agents = (
                            state.get("policy", {})
                            .get("standing_authorizations", {})
                            .get("modify_agents_md")
                            is True
                        )
                        if PROTECTED_AGENTS_FILE in all_touched and not allow_agents:
                            errors.append(
                                "Protected boundary violation: AGENTS.md modified (committed or dirty) "
                                "without explicit authorization"
                            )
                        touched_stubs = [f for f in all_touched if f in PROTECTED_STUBS]
                        if touched_stubs:
                            stub_ok, stub_msg = is_stub_regeneration_authorized(state)
                            if not stub_ok:
                                errors.append(
                                    f"Protected stub(s) modified without authorized decision "
                                    f"({stub_msg}): {touched_stubs}"
                                )

            # Verify merged roadmap SHAs are ancestors of HEAD when repo has history.
            if resolved_head is not None:
                for item in state.get("roadmap", []):
                    if isinstance(item, dict) and item.get("status") == "merged":
                        merge_sha = item.get("merge_sha", "")
                        if HEX_SHA_RE.match(merge_sha):
                            anc = _run_git(
                                repo_root,
                                ["merge-base", "--is-ancestor", merge_sha, resolved_head],
                            )
                            if anc.returncode != 0:
                                errors.append(
                                    f"Roadmap state drift: {item['id']} marked merged at "
                                    f"{merge_sha[:7]} which is not an ancestor of HEAD"
                                )

            # Verify ../Mindustry if present during audit (mandatory in gate-check).
            errors.extend(
                _check_external_mindustry(repo_root, state, required=False)
            )

    # Policy scan across canonical docs and generated review handoffs.
    errors.extend(_scan_policy_files(repo_root, state, resolved_head))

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
            if decisions.get(dec_id, {}).get("status") not in RESOLVED_DECISION_STATUSES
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
    acceptance = workstream.get(
        "acceptance_summary", "Meet all roadmap acceptance criteria."
    )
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
        (
            "7. Record exact-SHA evidence via `python3 tools/autonomous_workflow.py record-evidence ...`, create a clean detached review worktree at the exact pushed SHA, generate shared handoff via `python3 tools/autonomous_workflow.py prepare-review ...`, and stop for manual `/clear` + "
            f"`{reviewer_model}` independent review."
        ),
        "8. After Helium review, consume the shared `review_report.json` via `ingest-review`, fix any blocking findings, rerun gates + exact-SHA re-review until clean, then integrate via `gate-check` and update canonical memory/handoffs.",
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
    handoff_id: str | None = None,
    report_output_path: str | None = None,
    protected_boundary_notes: list[str] | None = None,
) -> str:
    """Build a compact, validated Gemini 4 Helium review handoff (fail closed)."""
    if not isinstance(milestone_id, str) or not SAFE_MILESTONE_ID_RE.match(milestone_id):
        raise ValueError(f"Invalid milestone_id: {milestone_id!r}")
    if not _is_valid_branch_name(branch):
        raise ValueError(f"Invalid branch name: {branch!r}")

    actual_head, head_errs = verify_exact_head_sha(repo_root, head_sha)
    if head_errs or actual_head is None:
        raise ValueError(f"Invalid head_sha: {'; '.join(head_errs)}")

    anc_err = verify_ancestry(repo_root, base_sha, actual_head, "base_sha..head_sha")
    if anc_err:
        raise ValueError(anc_err)

    stat_proc = _run_git(
        repo_root, ["diff", "--stat", f"{base_sha}..{actual_head}", "--"]
    )
    if stat_proc.returncode != 0:
        detail = (stat_proc.stderr or stat_proc.stdout).strip()
        raise ValueError(f"git diff --stat failed (rc={stat_proc.returncode}): {detail}")
    diff_stat = stat_proc.stdout.strip()

    changed_files, diff_err = _changed_files_since(repo_root, base_sha, actual_head)
    if diff_err or changed_files is None:
        raise ValueError(diff_err or "git diff --name-only failed")

    nonce = handoff_id if handoff_id is not None else secrets.token_hex(16)
    if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
        raise ValueError(f"handoff_id must be a 32-hex nonce: {nonce!r}")

    report_target = report_output_path or ".agents/memory/review_report.json"
    pr_line = f"#{pr_number}" if pr_number is not None else "Pending / Local branch"
    boundary_lines = protected_boundary_notes or [
        "`AGENTS.md`: 0 diff (protected boundary).",
        "7 protected `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`): 0 diff.",
        "`../Mindustry`: untouched at `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`).",
        "`mlog/` <-> `src/` byte-for-byte mirror parity & `compile_py(..., optimize=False)` default: preserved.",
        "Unrelated dirty files & other worktrees: preserved intact.",
    ]

    report_schema = {
        "schema_version": REVIEW_REPORT_SCHEMA_VERSION,
        "milestone_id": milestone_id,
        "handoff_id": nonce,
        "handoff_sha256": "<sha256-of-this-review_handoff.md>",
        "reviewer_model": REVIEWER_MODEL,
        "review_context": REQUIRED_REVIEW_CONTEXT,
        "base_sha": base_sha,
        "head_sha": actual_head,
        "verdict": "PASS | PASS_WITH_NOTES | CHANGES_REQUESTED | BLOCKED",
        "findings": [
            {
                "id": "F-1",
                "severity": "CRITICAL | HIGH | MEDIUM | LOW | INFO",
                "classification": "blocking | non_blocking | pre_existing",
                "status": "open | fixed | deferred | wontfix",
                "verified_in_sha": actual_head,
                "files": ["path/to/file.py"],
                "summary": "Concise defect description and required fix.",
            }
        ],
    }

    lines = [
        f"# Independent Helium Review Handoff — {milestone_id}: {title}",
        "",
        f"- **Generated**: {datetime.date.today().isoformat()}",
        f"- **Handoff ID**: `{nonce}`",
        f"- **Implementer**: {IMPLEMENTER_MODEL}",
        f"- **Required Reviewer**: {REVIEWER_MODEL}",
        "",
        "## 1. Review Target & Exact SHAs",
        "",
        f"- **Branch**: `{branch}`",
        f"- **PR**: `{pr_line}`",
        f"- **Base SHA**: `{base_sha}`",
        f"- **Exact Head SHA**: `{actual_head}`",
        f"- **Clean Detached Review Worktree**: `{review_worktree}`",
        f"- **Shared Review Report Path**: `{report_target}`",
        "",
        "## 2. Fresh Review Context Contract",
        "",
        "- Perform this review ONLY after a manual `/clear` and model switch to **Gemini 4 Helium (High)**.",
        "- Read-only independent review: do NOT mutate Git history, merge PRs, or edit product code.",
        "- Verify `git rev-parse HEAD` in the detached review worktree equals the exact Head SHA above before issuing a verdict.",
        f"- Write the structured verdict to `{report_target}` so both worktrees share it without dirtying the detached review worktree.",
        f"- Provenance limitation: {PROVENANCE_LIMITATION_NOTE}",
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
        f"Write the review outcome (schema v{REVIEW_REPORT_SCHEMA_VERSION}) to `{report_target}` using:",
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
    for key in (
        "**Handoff ID**:",
        "**Base SHA**:",
        "**Exact Head SHA**:",
        "**Branch**:",
        "**Clean Detached Review Worktree**:",
        "**Shared Review Report Path**:",
    ):
        if key not in text:
            errors.append(f"Review handoff missing field: {key}")
    if find_forbidden_helium_subagent_directives(text):
        errors.append("Review handoff must not contain Helium subagent invocation directives")
    return errors


def ingest_review_report(
    state: dict[str, Any],
    report: dict[str, Any],
    *,
    current_head_sha: str,
    expected_handoff_id: str | None = None,
    expected_handoff_sha256: str | None = None,
    allow_ready_verification: bool = False,
) -> ReviewIngestionResult:
    """Validate a schema-v2 Helium review report with state-machine & idempotency checks."""
    if not isinstance(report, dict):
        return ReviewIngestionResult(
            accepted=False,
            next_phase=str(state.get("active_run", {}).get("phase", "blocked"))
            if isinstance(state, dict) and isinstance(state.get("active_run"), dict)
            else "blocked",
            verdict="INVALID",
            reviewed_sha="",
            blocking_findings=(),
            non_blocking_findings=(),
            errors=(f"Review report must be a JSON object, got {type(report).__name__}",),
            stop_required=True,
            stop_reason="malformed_review_report",
        )

    errors: list[str] = []
    active = state.get("active_run", {}) if isinstance(state, dict) else {}
    policy = state.get("policy", {}) if isinstance(state, dict) else {}
    current_phase = str(active.get("phase", "blocked"))
    expected_milestone = str(active.get("milestone_id", ""))
    expected_base = str(active.get("base_sha", ""))

    raw_max_rounds = policy.get("max_remediation_rounds", 3)
    raw_current_round = active.get("remediation_round", 0)
    if not _is_strict_int(raw_max_rounds) or raw_max_rounds < 1:
        errors.append("policy.max_remediation_rounds must be a positive integer (bool rejected)")
        max_rounds = 3
    else:
        max_rounds = raw_max_rounds
    if not _is_strict_int(raw_current_round) or raw_current_round < 0:
        errors.append("active_run.remediation_round must be a non-negative integer (bool rejected)")
        current_round = 0
    else:
        current_round = raw_current_round

    report_digest = _canonical_json_sha256(report)
    schema_ver = report.get("schema_version")
    report_milestone = report.get("milestone_id")
    reviewer_model = report.get("reviewer_model")
    review_context = report.get("review_context")
    reviewed_sha = report.get("head_sha")
    report_base = report.get("base_sha")
    verdict = report.get("verdict")
    report_handoff_id = report.get("handoff_id")
    report_handoff_sha = report.get("handoff_sha256")
    findings = report.get("findings")

    reviewed_sha_str = reviewed_sha if isinstance(reviewed_sha, str) else ""
    verdict_str = verdict if isinstance(verdict, str) else ""

    # Determine expected handoff binding (explicit arg > active_run).
    eff_handoff_id = (
        expected_handoff_id
        if expected_handoff_id is not None
        else active.get("review_handoff_id")
    )
    eff_handoff_sha = (
        expected_handoff_sha256
        if expected_handoff_sha256 is not None
        else active.get("review_handoff_sha256")
    )

    # Compute exact idempotency flag, but NEVER short-circuit before full
    # handoff binding, schema, provenance, verdict, and finding validation (M19-R1).
    last_ing = active.get("last_ingested_review")
    is_exact_idempotent = (
        isinstance(last_ing, dict)
        and last_ing.get("report_digest") == report_digest
        and last_ing.get("head_sha") == current_head_sha
        and reviewed_sha_str == current_head_sha
        and isinstance(eff_handoff_id, str)
        and isinstance(report_handoff_id, str)
        and report_handoff_id == eff_handoff_id
        and last_ing.get("handoff_id") == eff_handoff_id
        and current_phase != "blocked"
    )

    # Enforce legal ingestion phase.
    allowed_input_phases = {"awaiting_helium_review"}
    if allow_ready_verification:
        allowed_input_phases.add("ready_to_integrate")
    if is_exact_idempotent and current_phase in {"remediating", "ready_to_integrate"}:
        allowed_input_phases.add(current_phase)
    if current_phase not in allowed_input_phases:
        errors.append(
            f"Cannot ingest review report while active_run.phase is {current_phase!r}; "
            f"expected one of {sorted(allowed_input_phases)}"
        )

    # Schema and identity checks (F-5).
    if not _is_strict_int(schema_ver) or schema_ver != REVIEW_REPORT_SCHEMA_VERSION:
        errors.append(
            f"Invalid review report schema_version {schema_ver!r}; "
            f"expected integer {REVIEW_REPORT_SCHEMA_VERSION}"
        )
    if not isinstance(report_milestone, str) or not report_milestone or report_milestone != expected_milestone:
        errors.append(
            f"Review milestone_id {report_milestone!r} does not match active_run.milestone_id "
            f"{expected_milestone!r}"
        )
    if reviewer_model != REVIEWER_MODEL:
        errors.append(
            f"Invalid reviewer_model {reviewer_model!r}; expected {REVIEWER_MODEL!r}"
        )
    if review_context != REQUIRED_REVIEW_CONTEXT:
        errors.append(
            f"Invalid review_context {review_context!r}; independent review requires "
            f"{REQUIRED_REVIEW_CONTEXT!r} (subagent reviews are prohibited)"
        )
    if not isinstance(current_head_sha, str) or not HEX_SHA_RE.match(current_head_sha):
        errors.append(f"Invalid current_head_sha {current_head_sha!r}")
    if not HEX_SHA_RE.match(reviewed_sha_str) or reviewed_sha_str != current_head_sha:
        errors.append(
            f"Stale or invalid review head_sha {reviewed_sha!r}; current HEAD is "
            f"{current_head_sha!r}. Exact-SHA re-review is mandatory."
        )
    if not expected_base or not HEX_SHA_RE.match(expected_base):
        errors.append(f"Active base_sha is missing or invalid: {expected_base!r}")
    elif report_base != expected_base:
        errors.append(
            f"Review base_sha {report_base!r} does not match active base_sha {expected_base!r}"
        )

    # Handoff nonce & SHA-256 binding and replay protection (F-6).
    consumed_ids = active.get("consumed_handoff_ids", [])
    if not isinstance(eff_handoff_id, str) or not NONCE_RE.match(eff_handoff_id):
        errors.append(
            "Missing or invalid expected handoff_id binding; run prepare-review first"
        )
    elif not isinstance(report_handoff_id, str) or not NONCE_RE.match(report_handoff_id):
        errors.append(
            f"Invalid or missing report handoff_id {report_handoff_id!r}; expected 32-hex nonce"
        )
    elif report_handoff_id != eff_handoff_id:
        errors.append(
            f"Review handoff_id {report_handoff_id!r} does not match expected {eff_handoff_id!r} (stale/mismatched handoff)"
        )
    elif (
        isinstance(consumed_ids, list)
        and report_handoff_id in consumed_ids
        and not is_exact_idempotent
    ):
        errors.append(
            f"Review handoff_id {report_handoff_id!r} was already consumed (replay rejected)"
        )

    if not isinstance(eff_handoff_sha, str) or not SHA256_RE.match(eff_handoff_sha):
        errors.append(
            "Missing or invalid expected handoff_sha256 binding; run prepare-review first"
        )
    elif not isinstance(report_handoff_sha, str) or not SHA256_RE.match(report_handoff_sha):
        errors.append(
            f"Invalid or missing report handoff_sha256 {report_handoff_sha!r}; expected 64-hex SHA-256"
        )
    elif report_handoff_sha != eff_handoff_sha:
        errors.append(
            f"Review handoff_sha256 {report_handoff_sha!r} does not match expected {eff_handoff_sha!r}"
        )

    if verdict_str not in VALID_REVIEW_VERDICTS:
        errors.append(f"Invalid review verdict {verdict!r}")
    if not isinstance(findings, list):
        errors.append("Review report 'findings' must be a list")
        findings = []

    blocking: list[dict[str, Any]] = []
    non_blocking: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            errors.append(f"findings[{idx}] must be an object")
            continue
        fid = finding.get("id")
        if not isinstance(fid, str) or not fid.strip():
            errors.append(f"findings[{idx}] missing non-empty string 'id'")
        elif fid in seen_ids:
            errors.append(f"findings[{idx}] duplicate finding id {fid!r}")
        else:
            seen_ids.add(fid)

        files = finding.get("files")
        if (
            not isinstance(files, list)
            or not files
            or not all(isinstance(f, str) and f.strip() for f in files)
        ):
            errors.append(f"findings[{idx}] 'files' must be a non-empty list of strings")

        summary = finding.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            errors.append(f"findings[{idx}] missing non-empty string 'summary'")

        sev = finding.get("severity")
        cls = finding.get("classification")
        st = finding.get("status")
        if sev not in VALID_SEVERITIES:
            errors.append(f"findings[{idx}] invalid severity {sev!r}")
        if cls not in VALID_FINDING_CLASSIFICATIONS:
            errors.append(f"findings[{idx}] invalid classification {cls!r}")
        if st not in VALID_FINDING_STATUSES:
            errors.append(f"findings[{idx}] invalid status {st!r}")

        is_critical_or_blocking = sev in BLOCKING_SEVERITIES or cls == "blocking"
        verified_sha = finding.get("verified_in_sha")
        is_verified_fixed = (
            st == "fixed"
            and isinstance(verified_sha, str)
            and HEX_SHA_RE.match(verified_sha) is not None
            and verified_sha == current_head_sha
        )
        if is_critical_or_blocking and not is_verified_fixed:
            blocking.append(finding)
        else:
            non_blocking.append(finding)

    if verdict_str in {"PASS", "PASS_WITH_NOTES"} and blocking:
        errors.append(
            f"Inconsistent report: verdict is {verdict_str!r} while {len(blocking)} "
            "unresolved/wontfix/deferred/unverified blocking finding(s) remain"
        )

    if errors:
        return ReviewIngestionResult(
            accepted=False,
            next_phase=current_phase if current_phase in VALID_PHASES else "blocked",
            verdict=verdict_str or "INVALID",
            reviewed_sha=reviewed_sha_str,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=tuple(errors),
            stop_required=True,
            stop_reason="invalid_or_stale_review_report",
            report_digest=report_digest,
        )

    if is_exact_idempotent:
        if allow_ready_verification and (
            verdict_str not in {"PASS", "PASS_WITH_NOTES"} or blocking
        ):
            return ReviewIngestionResult(
                accepted=False,
                next_phase=current_phase,
                verdict=verdict_str,
                reviewed_sha=reviewed_sha_str,
                blocking_findings=tuple(blocking),
                non_blocking_findings=tuple(non_blocking),
                errors=(
                    "Non-passing review report cannot satisfy ready_to_integrate verification",
                ),
                stop_required=True,
                stop_reason="non_passing_review_report",
                report_digest=report_digest,
            )
        return ReviewIngestionResult(
            accepted=True,
            next_phase=current_phase,
            verdict=verdict_str,
            reviewed_sha=reviewed_sha_str,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=False,
            stop_reason=None,
            already_ingested=True,
            report_digest=report_digest,
        )

    if allow_ready_verification and current_phase == "ready_to_integrate":
        if verdict_str == "BLOCKED" or verdict_str == "CHANGES_REQUESTED" or blocking:
            return ReviewIngestionResult(
                accepted=False,
                next_phase="ready_to_integrate",
                verdict=verdict_str,
                reviewed_sha=reviewed_sha_str,
                blocking_findings=tuple(blocking),
                non_blocking_findings=tuple(non_blocking),
                errors=("Non-passing review report cannot satisfy ready_to_integrate verification",),
                stop_required=True,
                stop_reason="non_passing_review_report",
                report_digest=report_digest,
            )
        return ReviewIngestionResult(
            accepted=True,
            next_phase="ready_to_integrate",
            verdict=verdict_str,
            reviewed_sha=reviewed_sha_str,
            blocking_findings=(),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=False,
            stop_reason=None,
            report_digest=report_digest,
        )

    if verdict_str == "BLOCKED":
        return ReviewIngestionResult(
            accepted=True,
            next_phase="blocked",
            verdict=verdict_str,
            reviewed_sha=reviewed_sha_str,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=True,
            stop_reason="reviewer_declared_blocked",
            report_digest=report_digest,
        )

    if verdict_str == "CHANGES_REQUESTED" or blocking:
        next_round = current_round + 1
        if next_round > max_rounds:
            return ReviewIngestionResult(
                accepted=True,
                next_phase="blocked",
                verdict=verdict_str,
                reviewed_sha=reviewed_sha_str,
                blocking_findings=tuple(blocking),
                non_blocking_findings=tuple(non_blocking),
                errors=(),
                stop_required=True,
                stop_reason=f"exhausted_remediation_rounds ({current_round}/{max_rounds})",
                report_digest=report_digest,
            )
        return ReviewIngestionResult(
            accepted=True,
            next_phase="remediating",
            verdict=verdict_str,
            reviewed_sha=reviewed_sha_str,
            blocking_findings=tuple(blocking),
            non_blocking_findings=tuple(non_blocking),
            errors=(),
            stop_required=False,
            stop_reason=None,
            report_digest=report_digest,
        )

    return ReviewIngestionResult(
        accepted=True,
        next_phase="ready_to_integrate",
        verdict=verdict_str,
        reviewed_sha=reviewed_sha_str,
        blocking_findings=(),
        non_blocking_findings=tuple(non_blocking),
        errors=(),
        stop_required=False,
        stop_reason=None,
        report_digest=report_digest,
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
    active = state.get("active_run", {})
    phase = active.get("phase", "") if isinstance(active, dict) else ""

    raw_max_rounds = policy.get("max_remediation_rounds", 3) if isinstance(policy, dict) else 3
    if not _is_strict_int(raw_max_rounds) or raw_max_rounds < 1:
        return StopDecision(
            should_stop=True,
            reason=f"Invalid max_remediation_rounds: {raw_max_rounds!r}",
            category="invalid_policy",
            details=("policy.max_remediation_rounds must be a positive integer (bool rejected)",),
        )
    max_rounds = raw_max_rounds

    raw_round = (
        remediation_round
        if remediation_round is not None
        else (active.get("remediation_round", 0) if isinstance(active, dict) else 0)
    )
    if not _is_strict_int(raw_round) or raw_round < 0:
        return StopDecision(
            should_stop=True,
            reason=f"Invalid remediation_round: {raw_round!r}",
            category="invalid_policy",
            details=("remediation_round must be a non-negative integer (bool rejected)",),
        )
    eff_round = raw_round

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

    if phase == "blocked":
        return StopDecision(
            should_stop=True,
            reason="Active run is in irreversible 'blocked' phase pending authorized recovery decision",
            category="blocked_state",
            details=("Provide a resolved decision with authorizes_recovery=True to exit blocked state",),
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

    # Consistent remediation-round semantics (F-4):
    # - While already inside phase=='remediating', rounds 1..max_rounds are allowed.
    # - When requesting to start a new remediation round, eff_round < max_rounds is required.
    if requested_action == "remediate":
        if phase == "remediating":
            if eff_round > max_rounds:
                return StopDecision(
                    should_stop=True,
                    reason=f"Exhausted safe remediation rounds ({eff_round}/{max_rounds})",
                    category="exhausted_remediation",
                    details=(f"max_remediation_rounds={max_rounds}",),
                )
        elif eff_round >= max_rounds:
            return StopDecision(
                should_stop=True,
                reason=f"Exhausted safe remediation rounds ({eff_round}/{max_rounds})",
                category="exhausted_remediation",
                details=(f"max_remediation_rounds={max_rounds}",),
            )

    # Enforce standing_authorizations dynamically (F-7).
    auth = policy.get("standing_authorizations", {}) if isinstance(policy, dict) else {}
    auth_flag = STANDING_ACTION_AUTH_FLAGS.get(requested_action)
    if auth_flag is not None and (not isinstance(auth, dict) or auth.get(auth_flag) is not True):
        return StopDecision(
            should_stop=True,
            reason=(
                f"Standing authorization {auth_flag!r} is disabled for action "
                f"{requested_action!r}"
            ),
            category="authorization_denied",
            details=(f"policy.standing_authorizations.{auth_flag} must be True",),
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
    """Evaluate all pre-integration quality, auth, boundary, CI, and review gates."""
    failures: list[str] = []
    notes: list[str] = [PROVENANCE_LIMITATION_NOTE]

    if not check_git:
        failures.append(
            "Git verification is required for integration gates (--no-git cannot authorize integration)"
        )

    audit = audit_repository(repo_root, check_git=check_git)
    if not audit.ok:
        failures.extend(f"audit: {err}" for err in audit.errors)

    raw_active = state.get("active_run", {})
    if not isinstance(raw_active, dict):
        failures.append("active_run must be an object")
        stop = StopDecision(
            should_stop=True,
            reason="Invalid active_run",
            category="invalid_policy",
            details=("active_run must be an object",),
        )
        return GateCheckResult(
            ready_to_integrate=False,
            failures=tuple(failures),
            notes=tuple(notes),
            stop_decision=stop,
        )

    current_head: str | None = None
    if check_git:
        actual_head, head_errs = verify_exact_head_sha(
            repo_root, raw_active.get("head_sha")
        )
        if head_errs or actual_head is None:
            failures.extend(head_errs or ["Unable to resolve exact current HEAD SHA"])
        else:
            current_head = actual_head

    # Overlay exact-SHA evidence & handoff metadata from shared exchange dir.
    active, ex_dir, overlay_errs = load_effective_active_run(
        repo_root, state, current_head
    )
    failures.extend(overlay_errs)

    phase = active.get("phase")
    if phase == "blocked":
        failures.append("Active run is in irreversible 'blocked' phase")
    elif phase != "ready_to_integrate":
        failures.append(
            f"Active run phase must be 'ready_to_integrate' before integration, got {phase!r}"
        )

    # Active branch, workstream eligibility, deferred status, and blocking decisions (F-7).
    expected_branch = active.get("branch", "")
    if check_git:
        branch_name, branch_err = _current_branch_name(repo_root)
        if branch_err:
            failures.append(branch_err)
        elif branch_name != expected_branch:
            failures.append(
                f"Active git branch {branch_name!r} does not match active_run.branch {expected_branch!r}"
            )

        # Clean working tree required prior to integration.
        dirty_files, dirty_err = _dirty_status_files(repo_root)
        if dirty_err:
            failures.append(dirty_err)
        elif dirty_files:
            failures.append(
                f"Working tree is dirty ({len(dirty_files)} path(s)); clean tree required before integration: {dirty_files[:5]}"
            )

        # Mandatory ../Mindustry cleanliness & baseline SHA check (F-7).
        failures.extend(_check_external_mindustry(repo_root, state, required=True))

    decisions = state.get("decisions", {})
    roadmap = state.get("roadmap", [])
    milestone_id = active.get("milestone_id", "")
    status_by_id = {
        item["id"]: item.get("status")
        for item in roadmap
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    ws_entry = next(
        (item for item in roadmap if isinstance(item, dict) and item.get("id") == milestone_id),
        None,
    )
    unresolved_decs: list[str] = []
    for dec_id in active.get("blocking_decisions", []):
        if (
            not isinstance(decisions, dict)
            or decisions.get(dec_id, {}).get("status") not in RESOLVED_DECISION_STATUSES
        ):
            unresolved_decs.append(str(dec_id))
    if ws_entry is not None:
        ws_status = ws_entry.get("status")
        if ws_status == "deferred":
            failures.append(
                f"Workstream {milestone_id!r} is deferred and cannot be integrated autonomously"
            )
        elif ws_status == "merged":
            failures.append(
                f"Workstream {milestone_id!r} is already marked merged"
            )
        for dep in ws_entry.get("depends_on", []):
            if status_by_id.get(dep) != "merged":
                failures.append(
                    f"Workstream {milestone_id!r} has unmerged dependency {dep!r}"
                )
        for dec_id in ws_entry.get("blocking_decisions", []):
            if (
                not isinstance(decisions, dict)
                or decisions.get(dec_id, {}).get("status") not in RESOLVED_DECISION_STATUSES
            ):
                unresolved_decs.append(str(dec_id))
    elif isinstance(milestone_id, str) and milestone_id.startswith("P3-"):
        failures.append(
            f"Deferred P3 milestone {milestone_id!r} cannot be integrated without explicit authorization"
        )
    if unresolved_decs:
        dedup_decs = sorted(set(unresolved_decs))
        failures.append(
            f"Unresolved blocking decision(s) prevent integration: {dedup_decs}"
        )

    # Docs-only classification verified against actual git diff (F-2).
    change_kind = active.get("change_kind", "python_or_config")
    local = active.get("local_checks")
    ci = active.get("ci_checks")
    docs_only_verified = False
    if change_kind == "docs_only":
        if not check_git or current_head is None:
            failures.append(
                "Cannot verify docs_only classification without live git diff"
            )
        else:
            base_sha = active.get("base_sha", "")
            committed, diff_err = _changed_files_since(repo_root, base_sha, current_head)
            dirty, dirty_err = _dirty_status_files(repo_root)
            if diff_err or committed is None:
                failures.append(
                    f"Cannot verify docs_only classification due to diff error: {diff_err}"
                )
            elif dirty_err or dirty is None:
                failures.append(
                    f"Cannot verify docs_only classification due to status error: {dirty_err}"
                )
            else:
                non_docs = sorted(
                    f for f in (set(committed) | set(dirty)) if not is_docs_only_file(f)
                )
                if non_docs:
                    failures.append(
                        f"False docs_only claim: non-doc file(s) changed: {non_docs[:10]}"
                    )
                else:
                    docs_only_verified = True

    # SHA-bound local checks (F-2).
    if not isinstance(local, dict):
        failures.append("active_run.local_checks must be an object")
    else:
        local_sha = local.get("head_sha")
        if not current_head or local_sha != current_head:
            failures.append(
                f"Local checks head_sha ({local_sha!r}) does not match exact current HEAD ({current_head!r})"
            )
        ruff_status = local.get("ruff")
        isort_status = local.get("isort")
        if change_kind == "python_or_config":
            if ruff_status != "pass":
                failures.append(
                    f"Ruff gate not passed for Python/config milestone: {ruff_status!r}"
                )
            if isort_status != "pass":
                failures.append(
                    f"isort gate not passed for Python/config milestone: {isort_status!r}"
                )
        elif docs_only_verified:
            if ruff_status not in {"n/a", "pass"} or isort_status not in {"n/a", "pass"}:
                failures.append(
                    "Docs-only milestone must explicitly mark ruff and isort as 'n/a' (or 'pass')"
                )
            else:
                notes.append("Docs-only milestone verified against diff: Ruff and isort marked N/A.")
        else:
            failures.append(
                "docs_only classification unverified; Ruff/isort cannot be skipped"
            )

        for req_key in REQUIRED_LOCAL_CHECKS:
            if local.get(req_key) != "pass":
                failures.append(
                    f"Local gate {req_key!r} not passed: {local.get(req_key)!r}"
                )

    # Strict exact-SHA CI & non-publishing package verification (F-2).
    if not isinstance(ci, dict):
        failures.append("active_run.ci_checks must be an object")
    else:
        if not current_head or ci.get("head_sha") != current_head:
            failures.append(
                f"CI head_sha ({ci.get('head_sha')!r}) does not match current HEAD ({current_head!r})"
            )
        ci_run_id = ci.get("ci_run_id")
        if not _is_strict_int(ci_run_id) or ci_run_id <= 0:
            failures.append(
                f"CI run ID must be a positive integer (bool rejected): {ci_run_id!r}"
            )
        if ci.get("ci_conclusion") != "success":
            failures.append(
                f"CI workflow conclusion is not 'success': {ci.get('ci_conclusion')!r}"
            )
        pub_run_id = ci.get("publish_run_id")
        if not _is_strict_int(pub_run_id) or pub_run_id <= 0:
            failures.append(
                f"Publish workflow run ID must be a positive integer (bool rejected): {pub_run_id!r}"
            )
        if ci.get("publish_conclusion") != "success":
            failures.append(
                f"Publish (non-publishing verify) conclusion is not 'success': {ci.get('publish_conclusion')!r}"
            )
        annotations = ci.get("annotations")
        if not _is_strict_int(annotations) or annotations != 0:
            failures.append(
                f"CI annotations must be strict integer 0 (bool rejected): {annotations!r}"
            )

    # Verify shared handoff integrity & detached review worktree if configured (F-6).
    if ex_dir is not None and current_head is not None:
        expected_hsha = active.get("review_handoff_sha256")
        if expected_hsha is not None:
            try:
                handoff_file = resolve_contained_path(
                    ex_dir, "review_handoff.md", require_relative=True
                )
            except ValueError as exc:
                failures.append(f"Unsafe shared review_handoff.md path: {exc}")
            else:
                if not handoff_file.is_file():
                    failures.append(f"Missing shared review_handoff.md in {ex_dir}")
                else:
                    actual_hsha = _text_sha256(handoff_file.read_text(encoding="utf-8"))
                    if actual_hsha != expected_hsha:
                        failures.append(
                            f"Shared review_handoff.md SHA-256 mismatch: expected {expected_hsha}, got {actual_hsha}"
                        )
        rw = active.get("review_worktree")
        if isinstance(rw, str) and rw.strip():
            failures.extend(_validate_review_worktree(repo_root, rw, current_head))

    # Review report gate (F-5/F-6).
    if review_report is None:
        failures.append(
            "Missing independent Gemini 4 Helium (High) review report; "
            "integration is blocked until fresh manual /clear review completes"
        )
        stop = evaluate_stop_conditions(state, requested_action="helium_review_boundary")
    else:
        eval_state = copy.deepcopy(state)
        eval_state["active_run"] = active
        ingested = ingest_review_report(
            eval_state,
            review_report,
            current_head_sha=current_head or "",
            expected_handoff_id=active.get("review_handoff_id"),
            expected_handoff_sha256=active.get("review_handoff_sha256"),
            allow_ready_verification=True,
        )
        if not ingested.accepted:
            failures.extend(f"review: {err}" for err in ingested.errors)
        if ingested.blocking_findings:
            failures.append(
                f"{len(ingested.blocking_findings)} unresolved blocking review finding(s) remain"
            )
        if ingested.next_phase != "ready_to_integrate":
            failures.append(
                f"Review phase is {ingested.next_phase!r}, not 'ready_to_integrate'"
            )
        stop = evaluate_stop_conditions(
            eval_state,
            requested_action="merge_after_gates",
            unresolved_decisions=sorted(set(unresolved_decs)) or None,
            external_blocker=ingested.stop_reason if ingested.stop_required else None,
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
    raw_active = state.get("active_run", {})
    if not isinstance(raw_active, dict):
        raise TypeError("active_run must be a JSON object")

    head_sha = (
        resolve_head_sha(repo_root, raw_active.get("head_sha"))
        if check_git
        else (
            raw_active.get("head_sha")
            if isinstance(raw_active.get("head_sha"), str)
            and HEX_SHA_RE.match(raw_active["head_sha"])
            else None
        )
    )
    active, ex_dir, _overlay_errs = load_effective_active_run(
        repo_root, state, head_sha
    )
    phase = str(active.get("phase", "blocked"))
    branch = str(active.get("branch", ""))
    base_sha = str(active.get("base_sha", ""))

    handoff_status: str | None = None
    mem_handoff_path = repo_root / ".agents" / "memory" / "handoff.md"
    if mem_handoff_path.is_file():
        mem_handoff = mem_handoff_path.read_text(encoding="utf-8")
        status_match = HANDOFF_STATUS_RE.search(mem_handoff)
        handoff_status = status_match.group(1) if status_match else None

    raw_handoff_rel = active.get("review_handoff_path")
    handoff_rel = (
        raw_handoff_rel
        if isinstance(raw_handoff_rel, str) and raw_handoff_rel
        else ".agents/memory/review_handoff.md"
    )
    raw_report_rel = active.get("review_report_path")
    report_rel = (
        raw_report_rel
        if isinstance(raw_report_rel, str) and raw_report_rel
        else ".agents/memory/review_report.json"
    )
    local_handoff_path = resolve_contained_path(repo_root, handoff_rel, require_relative=True)
    local_report_path = resolve_contained_path(repo_root, report_rel, require_relative=True)

    shared_handoff_path = (ex_dir / "review_handoff.md") if ex_dir is not None else None
    shared_report_path = (ex_dir / "review_report.json") if ex_dir is not None else None

    review_handoff_present = (
        (shared_handoff_path is not None and shared_handoff_path.is_file())
        or local_handoff_path.is_file()
    )
    review_report_present = (
        (shared_report_path is not None and shared_report_path.is_file())
        or local_report_path.is_file()
    )
    report_hint = (
        str(shared_report_path)
        if shared_report_path is not None and shared_report_path.is_file()
        else (str(shared_report_path) if shared_report_path is not None else report_rel)
    )
    handoff_hint = (
        str(shared_handoff_path)
        if shared_handoff_path is not None and shared_handoff_path.is_file()
        else handoff_rel
    )

    next_plan = select_next_milestone(state)

    if not audit.ok:
        next_action = f"Fix audit error(s) before proceeding: {'; '.join(audit.errors)}"
    elif phase == "blocked":
        next_action = (
            "Active run is in irreversible 'blocked' phase; "
            "stop and obtain an explicit authorized recovery decision."
        )
    elif phase == "awaiting_helium_review":
        if review_report_present:
            next_action = (
                f"Run `python3 tools/autonomous_workflow.py ingest-review --report {report_hint}` "
                "to consume Helium findings."
            )
        else:
            next_action = (
                "Stop for manual `/clear` + Gemini 4 Helium (High) independent review "
                f"using `{handoff_hint}`."
            )
    elif phase == "remediating":
        next_action = (
            "Consume blocking findings from review report, implement fixes with Gemini 4 Neon (High), "
            "rerun local+CI gates, and prepare exact-SHA Helium re-review."
        )
    elif phase == "ready_to_integrate":
        next_action = (
            f"Run `python3 tools/autonomous_workflow.py gate-check --report {report_hint}` "
            "and integrate into `main`."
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
        review_exchange_path=str(ex_dir) if ex_dir is not None else None,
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


def _emit_error(message: str, *, as_json: bool, error_type: str = "WorkflowError") -> int:
    if as_json:
        print(
            json.dumps(
                {"ok": False, "error": message, "error_type": error_type}, indent=2
            )
        )
    else:
        print(f"ERROR: {message}", file=sys.stderr)
    return 1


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

    p_mig = sub.add_parser("migrate-state", help="Migrate workflow_state.json v1 -> v2")
    p_mig.add_argument("--write-state", action="store_true")
    p_mig.add_argument("--json", action="store_true")

    p_ev = sub.add_parser(
        "record-evidence",
        help="Record exact-SHA local and CI evidence into shared git-common-dir exchange",
    )
    p_ev.add_argument("--milestone-id", required=True)
    p_ev.add_argument("--head-sha", default="HEAD")
    p_ev.add_argument("--local-checks-json", default=None)
    p_ev.add_argument("--ci-checks-json", default=None)
    p_ev.add_argument("--json", action="store_true")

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
    p_prep.add_argument("--write-state", action="store_true")
    p_prep.add_argument("--json", action="store_true")

    p_ingest = sub.add_parser("ingest-review", help="Ingest Helium review report JSON")
    p_ingest.add_argument("--report", type=Path, default=None)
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


def _resolve_report_path(
    repo_root: Path,
    raw_report: Path | None,
    ex_dir: Path | None,
) -> Path | None:
    """Resolve and confine a review report path to repo_root or shared exchange dir."""
    allow_dirs: tuple[Path, ...] = (ex_dir,) if ex_dir is not None else ()
    if raw_report is not None:
        return resolve_contained_path(repo_root, raw_report, allow_dirs=allow_dirs)
    if ex_dir is not None:
        shared = resolve_contained_path(
            ex_dir, "review_report.json", require_relative=True
        )
        if shared.is_file():
            return shared
    return None


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    repo_root: Path = args.repo_root.resolve()

    try:
        if args.command == "audit":
            report = audit_repository(repo_root, check_git=not args.no_git)
            if as_json:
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
            if as_json:
                print(json.dumps(plan.to_dict(), indent=2))
            elif args.prompt:
                print(plan.prompt_markdown, end="")
            else:
                print(
                    f"Primary: {plan.primary_id} ({plan.primary_wave}) | "
                    f"Eligible: {', '.join(plan.eligible_ids) or 'none'}"
                )
            return 0

        if args.command == "migrate-state":
            with _exclusive_file_lock(workflow_state_path(repo_root), repo_root=repo_root):
                current = load_workflow_state(repo_root)
                migrated, notes = migrate_workflow_state(current)
                val_errors = validate_workflow_state(migrated)
                if args.write_state and not val_errors:
                    save_workflow_state(repo_root, migrated, _already_locked=True)
            payload = {
                "ok": not val_errors,
                "schema_version": migrated.get("schema_version"),
                "notes": notes,
                "validation_errors": val_errors,
                "wrote_state": bool(args.write_state and not val_errors),
            }
            if as_json:
                print(json.dumps(payload, indent=2))
            else:
                print(
                    f"Migrate OK: {payload['ok']} | schema_version={payload['schema_version']} | "
                    f"wrote={payload['wrote_state']}"
                )
                for n in notes:
                    print(f"  NOTE: {n}")
                for err in val_errors:
                    print(f"  ERROR: {err}")
            return 0 if not val_errors else 1

        if args.command == "record-evidence":
            state = load_workflow_state(repo_root)
            active_ms = state.get("active_run", {}).get("milestone_id")
            if args.milestone_id != active_ms:
                return _emit_error(
                    f"--milestone-id {args.milestone_id!r} does not match "
                    f"active_run.milestone_id {active_ms!r}",
                    as_json=as_json,
                )
            actual_head, head_errs = verify_exact_head_sha(
                repo_root,
                state.get("active_run", {}).get("head_sha"),
                cli_head_sha=args.head_sha,
            )
            if head_errs or actual_head is None:
                return _emit_error("; ".join(head_errs), as_json=as_json)
            ex_dir = review_exchange_dir(repo_root, args.milestone_id, actual_head)
            ev_path = ex_dir / "evidence.json"
            existing: dict[str, Any] = {}
            if ev_path.is_file():
                existing = load_json_object(ev_path, "evidence.json")
            ev_doc: dict[str, Any] = {
                "schema_version": EVIDENCE_SCHEMA_VERSION,
                "milestone_id": args.milestone_id,
                "head_sha": actual_head,
                "recorded_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "local_checks": existing.get("local_checks"),
                "ci_checks": existing.get("ci_checks"),
            }
            if args.local_checks_json is not None:
                lc = json.loads(args.local_checks_json)
                if not isinstance(lc, dict):
                    raise TypeError("--local-checks-json must decode to a JSON object")
                if lc.get("head_sha") not in (None, actual_head):
                    raise ValueError(
                        f"local_checks.head_sha ({lc.get('head_sha')!r}) != live HEAD ({actual_head})"
                    )
                lc["head_sha"] = actual_head
                ev_doc["local_checks"] = lc
            if args.ci_checks_json is not None:
                cc = json.loads(args.ci_checks_json)
                if not isinstance(cc, dict):
                    raise TypeError("--ci-checks-json must decode to a JSON object")
                if cc.get("head_sha") not in (None, actual_head):
                    raise ValueError(
                        f"ci_checks.head_sha ({cc.get('head_sha')!r}) != live HEAD ({actual_head})"
                    )
                cc["head_sha"] = actual_head
                ev_doc["ci_checks"] = cc
            _atomic_write_text(
                ev_path, json.dumps(ev_doc, indent=2) + "\n", repo_root=repo_root
            )
            if as_json:
                print(json.dumps({"ok": True, "evidence_path": str(ev_path), "head_sha": actual_head}, indent=2))
            else:
                print(f"Recorded exact-SHA evidence to {ev_path}")
            return 0

        if args.command == "prepare-review":
            state = load_workflow_state(repo_root)
            actual_head, head_errs = verify_exact_head_sha(
                repo_root,
                state.get("active_run", {}).get("head_sha"),
                cli_head_sha=args.head_sha,
            )
            if head_errs or actual_head is None:
                return _emit_error("; ".join(head_errs), as_json=as_json)

            wt_errors = _validate_review_worktree(
                repo_root, args.review_worktree, actual_head
            )
            if wt_errors:
                return _emit_error("; ".join(wt_errors), as_json=as_json)

            ex_dir = review_exchange_dir(repo_root, args.milestone_id, actual_head)
            shared_handoff_path = ex_dir / "review_handoff.md"
            shared_meta_path = ex_dir / "review_handoff.meta.json"
            shared_report_path = ex_dir / "review_report.json"

            nonce = secrets.token_hex(16)
            handoff_md = build_review_handoff(
                repo_root,
                milestone_id=args.milestone_id,
                title=args.title,
                branch=args.branch,
                base_sha=args.base_sha,
                head_sha=actual_head,
                review_worktree=str(Path(args.review_worktree).resolve()),
                pr_number=args.pr,
                test_commands=args.test_cmd or ["python3 run_tests.py --all"],
                evidence_paths=args.evidence or [str(ex_dir / "evidence.json")],
                risk_areas=args.risk or ["Verify all protected boundaries and regressions."],
                ci_summary=args.ci_summary,
                handoff_id=nonce,
                report_output_path=str(shared_report_path),
            )
            validation_errors = validate_review_handoff(handoff_md)
            if validation_errors:
                return _emit_error(
                    f"Invalid review handoff: {validation_errors}", as_json=as_json
                )

            handoff_sha256 = _text_sha256(handoff_md)
            meta_doc = {
                "schema_version": HANDOFF_META_SCHEMA_VERSION,
                "milestone_id": args.milestone_id,
                "branch": args.branch,
                "base_sha": args.base_sha,
                "head_sha": actual_head,
                "handoff_id": nonce,
                "handoff_sha256": handoff_sha256,
                "review_worktree": str(Path(args.review_worktree).resolve()),
                "review_handoff_path": str(shared_handoff_path),
                "review_report_path": str(shared_report_path),
                "generated_at": datetime.datetime.now(datetime.UTC).isoformat(),
            }

            _atomic_write_text(shared_handoff_path, handoff_md, repo_root=repo_root)
            _atomic_write_text(
                shared_meta_path,
                json.dumps(meta_doc, indent=2) + "\n",
                repo_root=repo_root,
            )

            extra_output: str | None = None
            if args.output is not None:
                out_path = resolve_contained_path(
                    repo_root, args.output, allow_dirs=(ex_dir,)
                )
                if out_path != shared_handoff_path:
                    _atomic_write_text(out_path, handoff_md, repo_root=repo_root)
                extra_output = str(out_path)

            if args.write_state:
                with locked_workflow_state(repo_root) as locked_state:
                    active = locked_state["active_run"]
                    if active.get("phase") != "awaiting_helium_review":
                        trans_errs = transition_phase(
                            locked_state, "awaiting_helium_review"
                        )
                        if trans_errs:
                            return _emit_error("; ".join(trans_errs), as_json=as_json)
                        active["phase"] = "awaiting_helium_review"
                    prev_hid = active.get("review_handoff_id")
                    consumed = list(active.get("consumed_handoff_ids", []))
                    if (
                        isinstance(prev_hid, str)
                        and NONCE_RE.match(prev_hid)
                        and prev_hid != nonce
                        and prev_hid not in consumed
                    ):
                        consumed.append(prev_hid)
                    active["consumed_handoff_ids"] = consumed
                    active["review_handoff_id"] = nonce
                    active["review_handoff_sha256"] = handoff_sha256
                    active["review_worktree"] = str(Path(args.review_worktree).resolve())
                    active["last_ingested_review"] = None
                    save_workflow_state(repo_root, locked_state, _already_locked=True)

            if as_json:
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "exchange_dir": str(ex_dir),
                            "review_handoff_path": str(shared_handoff_path),
                            "review_report_path": str(shared_report_path),
                            "extra_output": extra_output,
                            "handoff_id": nonce,
                            "handoff_sha256": handoff_sha256,
                            "head_sha": actual_head,
                        },
                        indent=2,
                    )
                )
            else:
                print(
                    f"Wrote atomic review handoff to {shared_handoff_path} "
                    f"(handoff_id={nonce}, sha256={handoff_sha256[:12]}...)"
                )
            return 0

        if args.command == "ingest-review":
            def _execute_ingest(
                state_obj: dict[str, Any], *, persist: bool
            ) -> tuple[ReviewIngestionResult | None, str | None]:
                actual_head, head_errs = verify_exact_head_sha(
                    repo_root,
                    state_obj.get("active_run", {}).get("head_sha"),
                    cli_head_sha=args.head_sha,
                )
                if head_errs or actual_head is None:
                    return None, "; ".join(head_errs)

                effective_active, ingest_ex_dir, overlay_errs = load_effective_active_run(
                    repo_root, state_obj, actual_head
                )
                if overlay_errs:
                    return None, "; ".join(overlay_errs)

                ingest_report_path = _resolve_report_path(
                    repo_root, args.report, ingest_ex_dir
                )
                if ingest_report_path is None:
                    return (
                        None,
                        "No review report supplied and none found in shared exchange dir",
                    )
                report_data = load_json_object(ingest_report_path, "review report")

                # Verify on-disk review_handoff.md SHA-256 (contained in ex_dir).
                if ingest_ex_dir is not None and effective_active.get(
                    "review_handoff_sha256"
                ):
                    handoff_file = resolve_contained_path(
                        ingest_ex_dir, "review_handoff.md", require_relative=True
                    )
                    if not handoff_file.is_file():
                        return (
                            None,
                            f"Missing shared review_handoff.md in {ingest_ex_dir}",
                        )
                    actual_hsha = _text_sha256(handoff_file.read_text(encoding="utf-8"))
                    if actual_hsha != effective_active["review_handoff_sha256"]:
                        return (
                            None,
                            (
                                f"Shared review_handoff.md SHA-256 mismatch: expected "
                                f"{effective_active['review_handoff_sha256']}, got {actual_hsha}"
                            ),
                        )

                rw = effective_active.get("review_worktree")
                if isinstance(rw, str) and rw.strip():
                    wt_errs = _validate_review_worktree(repo_root, rw, actual_head)
                    if wt_errs:
                        return None, "; ".join(wt_errs)

                eval_state = copy.deepcopy(state_obj)
                eval_state["active_run"] = effective_active
                res = ingest_review_report(
                    eval_state,
                    report_data,
                    current_head_sha=actual_head,
                    expected_handoff_id=effective_active.get("review_handoff_id"),
                    expected_handoff_sha256=effective_active.get("review_handoff_sha256"),
                )

                if persist and res.accepted and not res.already_ingested:
                    active = state_obj["active_run"]
                    trans_errs = transition_phase(state_obj, res.next_phase)
                    if trans_errs:
                        return None, "; ".join(trans_errs)
                    hid = report_data.get("handoff_id")
                    consumed = list(active.get("consumed_handoff_ids", []))
                    if (
                        isinstance(hid, str)
                        and NONCE_RE.match(hid)
                        and hid not in consumed
                    ):
                        consumed.append(hid)
                    active["consumed_handoff_ids"] = consumed
                    active["last_ingested_review"] = {
                        "report_digest": res.report_digest,
                        "head_sha": actual_head,
                        "handoff_id": hid,
                        "verdict": res.verdict,
                    }
                    active["phase"] = res.next_phase
                    if res.next_phase == "remediating":
                        active["remediation_round"] = active.get("remediation_round", 0) + 1
                        _reset_checks_for_remediation(active)
                    save_workflow_state(repo_root, state_obj, _already_locked=True)

                return res, None

            if args.write_state:
                with locked_workflow_state(repo_root) as locked_state:
                    result, ingest_err = _execute_ingest(locked_state, persist=True)
            else:
                result, ingest_err = _execute_ingest(
                    load_workflow_state(repo_root), persist=False
                )
            if ingest_err is not None or result is None:
                return _emit_error(ingest_err or "Review ingestion failed", as_json=as_json)

            if as_json:
                print(json.dumps(result.to_dict(), indent=2))
            else:
                print(
                    f"Review accepted={result.accepted} verdict={result.verdict} "
                    f"next_phase={result.next_phase} blocking={len(result.blocking_findings)} "
                    f"already_ingested={result.already_ingested}"
                )
                for err in result.errors:
                    print(f"  ERROR: {err}")
            return 0 if result.accepted and not result.errors else 1

        if args.command == "gate-check":
            state = load_workflow_state(repo_root)
            gate_report_data: dict[str, Any] | None = None
            ex_dir_gc: Path | None = None
            if not args.no_git:
                actual_head_gc = get_actual_head_sha(repo_root)
                if actual_head_gc is not None:
                    _, ex_dir_gc, _ = load_effective_active_run(
                        repo_root, state, actual_head_gc
                    )
            report_path_gc = _resolve_report_path(repo_root, args.report, ex_dir_gc)
            if report_path_gc is not None and report_path_gc.is_file():
                gate_report_data = load_json_object(report_path_gc, "review report")
            gate_res = evaluate_gate_check(
                repo_root, state, review_report=gate_report_data, check_git=not args.no_git
            )
            if as_json:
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
            if as_json:
                print(json.dumps(rec.to_dict(), indent=2))
            else:
                print(
                    f"Recovery OK: {rec.ok} | Milestone: {rec.active_milestone} | "
                    f"Phase: {rec.phase} | Branch: {rec.branch} | Head: {rec.head_sha}"
                )
                print(f"Review Exchange: {rec.review_exchange_path}")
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
            failed = (
                notify_res.notification_status == "failed"
                or notify_res.sound_status == "failed"
            )
            if as_json:
                out = notify_res.to_dict()
                out["ok"] = not failed
                print(json.dumps(out, indent=2))
            else:
                print(
                    f"Notification: {notify_res.notification_status} ({notify_res.notification_detail}) | "
                    f"Sound: {notify_res.sound_status} ({notify_res.sound_detail}) | "
                    f"Vibration: {notify_res.vibration_used}"
                )
            return 1 if failed else 0

        return 2
    except (
        OSError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        subprocess.TimeoutExpired,
    ) as exc:
        return _emit_error(str(exc), as_json=as_json, error_type=type(exc).__name__)


if __name__ == "__main__":
    raise SystemExit(main())

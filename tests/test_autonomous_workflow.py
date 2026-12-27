"""Tests for the hardened autonomous engineering workflow engine (schema v2)."""

import copy
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tools import autonomous_workflow as aw

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_SCRIPT = REPO_ROOT / "tools" / "autonomous_workflow.py"


def _git(cwd: Path, *args: str) -> str:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test Bot",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test Bot",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
    )
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_synthetic_repo(
    parent: Path,
    *,
    create_mindustry: bool = True,
    milestone_id: str = "P1-4A",
    branch: str = "compiler/modularize-lowering",
) -> tuple[Path, str, str, str]:
    """Initialize a disposable repo + sibling Mindustry repo matching schema v2."""
    root = parent / "repo"
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init")
    _git(root, "checkout", "-b", "main")

    mindustry_sha = "17012d61d9e4c3cbd9820d87e81c24495486ac53"
    if create_mindustry:
        m_dir = parent / "Mindustry"
        m_dir.mkdir(parents=True, exist_ok=True)
        _git(m_dir, "init")
        (m_dir / "README.md").write_text("# Mindustry mock\n", encoding="utf-8")
        _git(m_dir, "add", ".")
        _git(m_dir, "commit", "-m", "chore: mock mindustry v160.7")
        mindustry_sha = _git(m_dir, "rev-parse", "HEAD")

    (root / "AGENTS.md").write_text(
        "# mlog-py agent instructions\n\n## Memory protocol\n\n## Handoff format\n",
        encoding="utf-8",
    )
    (root / "mlog").mkdir(parents=True)
    (root / "mlog" / "__init__.py").write_text(
        "def compile_py(source: str, optimize: bool = False) -> str:\n    return source\n",
        encoding="utf-8",
    )
    for stub in aw.PROTECTED_STUBS:
        stub_path = root / stub
        stub_path.parent.mkdir(parents=True, exist_ok=True)
        stub_path.write_text("# stub\n", encoding="utf-8")
    (root / "docs" / "adr").mkdir(parents=True)
    (root / ".agents" / "memory").mkdir(parents=True)

    (root / "docs" / "adr" / "README.md").write_text(
        "# ADRs\n\n| [ADR-007](0007-autonomous-engineering-workflow.md) | Accepted | Workflow |\n",
        encoding="utf-8",
    )
    (root / "docs" / "adr" / "0007-autonomous-engineering-workflow.md").write_text(
        "# ADR-007\n",
        encoding="utf-8",
    )
    (root / "docs" / "agent-memory.md").write_text("# Agent Memory\n", encoding="utf-8")
    (root / "docs" / "autonomous-workflow.md").write_text(
        "# Autonomous Workflow\n", encoding="utf-8"
    )
    (root / "docs" / "DEVELOPMENT_STRATEGY.md").write_text(
        "# Development Strategy\n", encoding="utf-8"
    )
    (root / ".agents" / "memory" / "context.md").write_text(
        "# Project context\nSee docs/autonomous-workflow.md.\n",
        encoding="utf-8",
    )
    (root / ".agents" / "memory" / "handoff.md").write_text(
        "# Task handoff\n\n"
        "- **Updated**: 2026-12-27\n"
        "- **Agent**: Antigravity / Gemini 4 Neon (High)\n"
        "- **Status**: ready-for-review\n"
        "- **Goal**: Test milestone.\n\n"
        "## Done\n- ok\n\n## Next\n1. review\n\n## Blocked\n- none\n\n## Verification\n- ok\n",
        encoding="utf-8",
    )
    (root / "docs" / "HANDOFF.md").write_text(
        "# Handoff\n\n- **Updated**: 2026-12-27\n- **Status**: ready-for-review\n",
        encoding="utf-8",
    )

    _git(root, "add", ".")
    _git(root, "commit", "-m", "chore: initial synthetic baseline")
    base_sha = _git(root, "rev-parse", "HEAD")

    _git(root, "checkout", "-b", branch)

    state = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
    state["baseline"]["main_sha"] = base_sha
    state["baseline"]["mindustry_sha"] = mindustry_sha
    state["active_run"]["milestone_id"] = milestone_id
    state["active_run"]["branch"] = branch
    state["active_run"]["base_sha"] = base_sha
    state["active_run"]["head_sha"] = "HEAD"
    state["active_run"]["phase"] = "awaiting_helium_review"
    state["active_run"]["remediation_round"] = 0
    state["active_run"]["review_handoff_id"] = None
    state["active_run"]["review_handoff_sha256"] = None
    state["active_run"]["consumed_handoff_ids"] = []
    state["active_run"]["last_ingested_review"] = None
    state["active_run"]["blocking_decisions"] = []
    state["active_run"]["stub_regeneration_approved"] = False
    state["active_run"]["stub_regeneration_decision"] = None
    state["active_run"]["local_checks"] = {
        "head_sha": None,
        "ruff": "pass",
        "isort": "pass",
        "mirror_parity": "pass",
        "agent_memory": "pass",
        "fast_suite": "pass",
        "jvm_suite": "pass",
        "optimize_default": "pass",
    }
    state["active_run"]["ci_checks"] = {
        "head_sha": None,
        "ci_run_id": None,
        "ci_conclusion": "pending",
        "publish_run_id": None,
        "publish_conclusion": "pending",
        "annotations": None,
    }
    for item in state["roadmap"]:
        if item["status"] == "merged":
            item["merge_sha"] = base_sha

    aw.save_workflow_state(root, state)
    (root / "docs" / "autonomous-workflow.md").write_text(
        "# Autonomous Workflow\n\nUpdated on feature branch.\n",
        encoding="utf-8",
    )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "feat: synthetic workflow state")
    head_sha = _git(root, "rev-parse", "HEAD")
    return root, base_sha, head_sha, mindustry_sha


def _make_review_report(
    *,
    milestone_id: str,
    base_sha: str,
    head_sha: str,
    handoff_id: str,
    handoff_sha256: str,
    verdict: str = "PASS",
    findings: list[dict] | None = None,
    reviewer_model: str = aw.REVIEWER_MODEL,
    review_context: str = aw.REQUIRED_REVIEW_CONTEXT,
    schema_version: int = aw.REVIEW_REPORT_SCHEMA_VERSION,
) -> dict:
    return {
        "schema_version": schema_version,
        "milestone_id": milestone_id,
        "handoff_id": handoff_id,
        "handoff_sha256": handoff_sha256,
        "reviewer_model": reviewer_model,
        "review_context": review_context,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "verdict": verdict,
        "findings": findings if findings is not None else [],
    }


def _make_passing_checks(head_sha: str) -> tuple[dict, dict]:
    local_checks = {
        "head_sha": head_sha,
        "ruff": "pass",
        "isort": "pass",
        "mirror_parity": "pass",
        "agent_memory": "pass",
        "fast_suite": "pass",
        "jvm_suite": "pass",
        "optimize_default": "pass",
    }
    ci_checks = {
        "head_sha": head_sha,
        "ci_run_id": 12345,
        "ci_conclusion": "success",
        "publish_run_id": 12346,
        "publish_conclusion": "success",
        "annotations": 0,
    }
    return local_checks, ci_checks


def _bind_handoff(
    root: Path, state: dict, base_sha: str, head_sha: str
) -> tuple[str, str, Path]:
    """Create a real shared handoff inside git-common-dir and return (nonce, sha256, review_wt)."""
    nonce = secrets.token_hex(16)
    ex_dir = aw.review_exchange_dir(root, state["active_run"]["milestone_id"], head_sha)
    review_wt = root.parent / f"review-{head_sha[:8]}"
    if not review_wt.exists():
        _git(root, "worktree", "add", "--detach", str(review_wt), head_sha)
    handoff_md = aw.build_review_handoff(
        root,
        milestone_id=state["active_run"]["milestone_id"],
        title="Test Milestone",
        branch=state["active_run"]["branch"],
        base_sha=base_sha,
        head_sha=head_sha,
        review_worktree=str(review_wt),
        pr_number=10,
        test_commands=["python3 run_tests.py --all"],
        evidence_paths=[str(ex_dir / "evidence.json")],
        risk_areas=["Security remediation verification."],
        ci_summary="CI 6/6 success, 0 annotations",
        handoff_id=nonce,
        report_output_path=str(ex_dir / "review_report.json"),
    )
    handoff_sha = aw._text_sha256(handoff_md)
    aw._atomic_write_text(ex_dir / "review_handoff.md", handoff_md, repo_root=root)
    aw._atomic_write_text(
        ex_dir / "review_handoff.meta.json",
        json.dumps(
            {
                "schema_version": 1,
                "milestone_id": state["active_run"]["milestone_id"],
                "branch": state["active_run"]["branch"],
                "base_sha": base_sha,
                "head_sha": head_sha,
                "handoff_id": nonce,
                "handoff_sha256": handoff_sha,
                "review_worktree": str(review_wt),
                "review_handoff_path": str(ex_dir / "review_handoff.md"),
                "review_report_path": str(ex_dir / "review_report.json"),
            },
            indent=2,
        )
        + "\n",
        repo_root=root,
    )
    state["active_run"]["review_handoff_id"] = nonce
    state["active_run"]["review_handoff_sha256"] = handoff_sha
    state["active_run"]["review_worktree"] = str(review_wt)
    return nonce, handoff_sha, review_wt


class TestAutonomousWorkflow(unittest.TestCase):
    """Comprehensive tests for M17 workflow + M19 F-1..F-10 security remediation."""

    def test_live_repository_state_audit_and_optimize_default(self):
        state = aw.load_workflow_state(REPO_ROOT)
        self.assertEqual(state["schema_version"], aw.CURRENT_SCHEMA_VERSION)
        self.assertEqual(aw.validate_workflow_state(state), [])
        opt_ok, opt_msg = aw.check_optimize_default(REPO_ROOT)
        self.assertTrue(opt_ok, opt_msg)
        audit = aw.audit_repository(REPO_ROOT, check_git=False)
        self.assertTrue(audit.ok, f"Live audit errors: {audit.errors}")

    def test_migrate_workflow_state_v1_to_v2_and_preserves_invalid_flags(self):
        v1 = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
        v1["schema_version"] = 1
        del v1["policy"]["standing_authorizations"][
            "regenerate_protected_stubs_without_decision"
        ]
        del v1["active_run"]["local_checks"]["head_sha"]
        for key in (
            "stub_regeneration_decision",
            "review_handoff_id",
            "review_handoff_sha256",
            "consumed_handoff_ids",
            "last_ingested_review",
            "blocking_decisions",
        ):
            v1["active_run"].pop(key, None)

        migrated, notes = aw.migrate_workflow_state(v1)
        self.assertEqual(migrated["schema_version"], 2)
        self.assertTrue(notes)
        self.assertEqual(aw.validate_workflow_state(migrated), [])

        # Invalid stub approval MUST NOT be silently forgiven by migration.
        v1_bad = copy.deepcopy(v1)
        v1_bad["active_run"]["stub_regeneration_approved"] = True
        migrated_bad, _ = aw.migrate_workflow_state(v1_bad)
        self.assertTrue(
            any("stub" in e.lower() for e in aw.validate_workflow_state(migrated_bad))
        )

        # Bool or unsupported schema_version rejected.
        v1_bool = copy.deepcopy(v1)
        v1_bool["schema_version"] = True
        with self.assertRaises(ValueError):
            aw.migrate_workflow_state(v1_bool)

    def test_f1_exact_head_sha_rejects_stale_pinned_and_cli_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            # Pinned old SHA must be rejected even if 40-hex valid.
            self.assertIsNone(aw.resolve_head_sha(root, base_sha))
            actual, errs = aw.verify_exact_head_sha(
                root, configured_sha=base_sha
            )
            self.assertIsNone(actual)
            self.assertTrue(any("does not match live" in e for e in errs))

            # Caller CLI --head-sha override must be rejected when stale.
            actual_cli, cli_errs = aw.verify_exact_head_sha(
                root, configured_sha="HEAD", cli_head_sha=base_sha
            )
            self.assertIsNone(actual_cli)
            self.assertTrue(any("CLI --head-sha" in e for e in cli_errs))

            # Exact live HEAD succeeds.
            ok_head, ok_errs = aw.verify_exact_head_sha(
                root, configured_sha=head_sha, cli_head_sha=head_sha
            )
            self.assertEqual(ok_head, head_sha)
            self.assertEqual(ok_errs, [])

    def test_f2_fail_closed_gates_no_git_diff_dirty_docs_only_ci_and_local_sha(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            nonce, hsha, _ = _bind_handoff(root, state, base_sha, head_sha)
            local_checks, ci_checks = _make_passing_checks(head_sha)
            state["active_run"]["phase"] = "ready_to_integrate"
            state["active_run"]["local_checks"] = local_checks
            state["active_run"]["ci_checks"] = ci_checks
            clean_rev = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
            )

            # Baseline green passes.
            ok = aw.evaluate_gate_check(root, state, review_report=clean_rev)
            self.assertTrue(ok.ready_to_integrate, ok.failures)

            # 1. --no-git can NEVER authorize integration.
            no_git = aw.evaluate_gate_check(
                root, state, review_report=clean_rev, check_git=False
            )
            self.assertFalse(no_git.ready_to_integrate)
            self.assertTrue(any("--no-git" in f for f in no_git.failures))

            # 2. Failed git diff fails closed (returns (None, err), not []).
            with mock.patch.object(
                aw,
                "_run_git",
                return_value=subprocess.CompletedProcess(["git"], 128, "", "boom"),
            ):
                changed, diff_err = aw._changed_files_since(root, base_sha, head_sha)
                self.assertIsNone(changed)
                self.assertIsNotNone(diff_err)

            # 3. Missing/invalid base_sha fails closed in audit.
            bad_base_state = copy.deepcopy(state)
            bad_base_state["active_run"]["base_sha"] = "f" * 40
            aw.save_workflow_state(root, bad_base_state)
            audit_bad_base = aw.audit_repository(root, check_git=True)
            self.assertFalse(audit_bad_base.ok)
            aw.save_workflow_state(root, state)

            # 4. Dirty protected AGENTS.md and stub edits are caught by audit & gate-check.
            orig_agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            (root / "AGENTS.md").write_text("# dirty edit\n", encoding="utf-8")
            audit_dirty = aw.audit_repository(root, check_git=True)
            self.assertFalse(audit_dirty.ok)
            self.assertTrue(any("AGENTS.md" in e for e in audit_dirty.errors))
            gate_dirty = aw.evaluate_gate_check(root, state, review_report=clean_rev)
            self.assertFalse(gate_dirty.ready_to_integrate)
            (root / "AGENTS.md").write_text(orig_agents, encoding="utf-8")

            # 5. CI strictness: publish failure, missing run_id, bool annotations=False all fail.
            for label, mut in (
                ("publish_failure", {"publish_conclusion": "failure"}),
                ("ci_run_id_none", {"ci_run_id": None}),
                ("ci_run_id_bool", {"ci_run_id": True}),
                ("annotations_bool", {"annotations": False}),
                ("annotations_nonzero", {"annotations": 1}),
            ):
                with self.subTest(case=label):
                    s = copy.deepcopy(state)
                    s["active_run"]["ci_checks"].update(mut)
                    res = aw.evaluate_gate_check(root, s, review_report=clean_rev)
                    self.assertFalse(res.ready_to_integrate, f"{label} should fail")

            # 6. Stale local_checks.head_sha fails.
            stale_local = copy.deepcopy(state)
            stale_local["active_run"]["local_checks"]["head_sha"] = base_sha
            res_sl = aw.evaluate_gate_check(root, stale_local, review_report=clean_rev)
            self.assertFalse(res_sl.ready_to_integrate)
            self.assertTrue(any("Local checks head_sha" in f for f in res_sl.failures))

            # 7. False docs_only claim hiding Python changes fails closed.
            (root / "helper.py").write_text("X = 1\n", encoding="utf-8")
            _git(root, "add", "helper.py")
            _git(root, "commit", "-m", "feat: add python file")
            py_head = _git(root, "rev-parse", "HEAD")
            docs_state = copy.deepcopy(state)
            docs_state["active_run"]["change_kind"] = "docs_only"
            docs_state["active_run"]["local_checks"]["head_sha"] = py_head
            docs_state["active_run"]["local_checks"]["ruff"] = "n/a"
            docs_state["active_run"]["local_checks"]["isort"] = "n/a"
            docs_state["active_run"]["ci_checks"]["head_sha"] = py_head
            p_nonce, p_hsha, _ = _bind_handoff(root, docs_state, base_sha, py_head)
            py_rev = _make_review_report(
                milestone_id=docs_state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=py_head,
                handoff_id=p_nonce,
                handoff_sha256=p_hsha,
            )
            res_docs = aw.evaluate_gate_check(root, docs_state, review_report=py_rev)
            self.assertFalse(res_docs.ready_to_integrate)
            self.assertTrue(any("False docs_only" in f for f in res_docs.failures))

    def test_f3_git_flag_injection_blocked_and_file_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            evil_target = Path(tmp) / "evil_injected_output"
            wt = Path(tmp) / "wt"
            _git(root, "worktree", "add", "--detach", str(wt), head_sha)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "prepare-review",
                    "--milestone-id",
                    "P1-4A",
                    "--title",
                    "Injection Test",
                    "--branch",
                    "compiler/modularize-lowering",
                    f"--base-sha=--output={evil_target}",
                    "--head-sha",
                    head_sha,
                    "--review-worktree",
                    str(wt),
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(evil_target.exists())
            parsed = json.loads(proc.stdout)
            self.assertFalse(parsed["ok"])

            # Verify valid diff works with '--' and invalid branch names rejected.
            with self.assertRaises(ValueError):
                aw.build_review_handoff(
                    root,
                    milestone_id="P1-4A",
                    title="Bad Branch",
                    branch="--upload-pack=evil",
                    base_sha=base_sha,
                    head_sha=head_sha,
                    review_worktree=str(wt),
                    pr_number=None,
                    test_commands=["true"],
                    evidence_paths=[],
                    risk_areas=[],
                    ci_summary="ok",
                )

    def test_f4_state_machine_idempotency_rounds_and_strict_ints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            nonce, hsha, _ = _bind_handoff(root, state, base_sha, head_sha)

            # 1. Bool max_remediation_rounds and negative remediation_round fail validation.
            bad_bool = copy.deepcopy(state)
            bad_bool["policy"]["max_remediation_rounds"] = True
            self.assertTrue(
                any("max_remediation_rounds" in e for e in aw.validate_workflow_state(bad_bool))
            )
            bad_neg = copy.deepcopy(state)
            bad_neg["active_run"]["remediation_round"] = -1
            self.assertTrue(
                any("remediation_round" in e for e in aw.validate_workflow_state(bad_neg))
            )

            # 2. Illegal phase transitions blocked & blocked is irreversible without decision.
            blocked_state = copy.deepcopy(state)
            blocked_state["active_run"]["phase"] = "blocked"
            self.assertTrue(aw.transition_phase(blocked_state, "ready_to_integrate"))
            ok_rec, rec_errs = aw.authorize_recovery_transition(
                blocked_state, target_phase="remediating", decision_id="NOPE"
            )
            self.assertFalse(ok_rec)
            self.assertTrue(rec_errs)

            blocked_state["decisions"]["D_REC"] = {
                "status": "decided",
                "workstream": "P1-4A",
                "summary": "Authorized recovery",
                "authorizes_recovery": True,
            }
            ok_rec2, rec_errs2 = aw.authorize_recovery_transition(
                blocked_state, target_phase="remediating", decision_id="D_REC"
            )
            self.assertTrue(ok_rec2, rec_errs2)

            # 3. gate-check fails closed when phase == 'blocked'.
            local_c, ci_c = _make_passing_checks(head_sha)
            blocked_state["active_run"]["local_checks"] = local_c
            blocked_state["active_run"]["ci_checks"] = ci_c
            pass_rep = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
            )
            gate_blocked = aw.evaluate_gate_check(root, blocked_state, review_report=pass_rep)
            self.assertFalse(gate_blocked.ready_to_integrate)
            self.assertTrue(any("blocked" in f for f in gate_blocked.failures))

            # 4. ingest-review rejects phase='integrated' and phase='blocked'.
            for illegal_phase in ("planning", "implementing", "integrated", "blocked"):
                s = copy.deepcopy(state)
                s["active_run"]["phase"] = illegal_phase
                res = aw.ingest_review_report(s, pass_rep, current_head_sha=head_sha)
                self.assertFalse(res.accepted, f"Should reject phase={illegal_phase}")

            # 5. Round 2 -> 3 consistency: no off-by-one contradiction!
            chg_rep = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
                verdict="CHANGES_REQUESTED",
                findings=[
                    {
                        "id": "F-1",
                        "severity": "HIGH",
                        "classification": "blocking",
                        "status": "open",
                        "files": ["tools/autonomous_workflow.py"],
                        "summary": "Fix defect.",
                    }
                ],
            )
            r2 = copy.deepcopy(state)
            r2["active_run"]["remediation_round"] = 2
            res_r2 = aw.ingest_review_report(r2, chg_rep, current_head_sha=head_sha)
            self.assertTrue(res_r2.accepted)
            self.assertEqual(res_r2.next_phase, "remediating")
            self.assertFalse(res_r2.stop_required)

            # After bumping to round 3 INSIDE phase='remediating', remediate is ALLOWED.
            r3_active = copy.deepcopy(r2)
            r3_active["active_run"]["phase"] = "remediating"
            r3_active["active_run"]["remediation_round"] = 3
            stop_r3 = aw.evaluate_stop_conditions(r3_active, requested_action="remediate")
            self.assertFalse(stop_r3.should_stop)

            # At round 3, another CHANGES_REQUESTED triggers blocked (exhaustion).
            r3_await = copy.deepcopy(r2)
            r3_await["active_run"]["remediation_round"] = 3
            res_ex = aw.ingest_review_report(r3_await, chg_rep, current_head_sha=head_sha)
            self.assertEqual(res_ex.next_phase, "blocked")
            self.assertTrue(res_ex.stop_required)
            self.assertIn("exhausted_remediation_rounds", res_ex.stop_reason or "")

            # 6. Repeated ingestion of the same report is idempotent via CLI --write-state.
            aw.save_workflow_state(root, state)
            ex_dir = aw.review_exchange_dir(root, state["active_run"]["milestone_id"], head_sha)
            rep_path = ex_dir / "review_report.json"
            rep_path.write_text(json.dumps(chg_rep, indent=2), encoding="utf-8")

            p1 = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "ingest-review",
                    "--report",
                    str(rep_path),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
            d1 = json.loads(p1.stdout)
            self.assertEqual(d1["next_phase"], "remediating")
            self.assertFalse(d1["already_ingested"])
            self.assertEqual(aw.load_workflow_state(root)["active_run"]["remediation_round"], 1)

            # Second identical ingestion does NOT increment round or hit blocked!
            p2 = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "ingest-review",
                    "--report",
                    str(rep_path),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
            d2 = json.loads(p2.stdout)
            self.assertTrue(d2["already_ingested"])
            self.assertEqual(aw.load_workflow_state(root)["active_run"]["remediation_round"], 1)

    def test_f5_review_schema_contradictory_pass_and_provenance_limitation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            nonce, hsha, _ = _bind_handoff(root, state, base_sha, head_sha)

            # Wrong schema version, wrong milestone, subagent context, wrong model.
            for label, kwargs in (
                ("schema_v1", {"schema_version": 1}),
                ("schema_bool", {"schema_version": True}),
                ("wrong_milestone", {"milestone_id": "M999"}),
                ("subagent", {"review_context": "subagent"}),
                ("wrong_model", {"reviewer_model": aw.IMPLEMENTER_MODEL}),
            ):
                with self.subTest(case=label):
                    rep = _make_review_report(
                        milestone_id=kwargs.get("milestone_id", state["active_run"]["milestone_id"]),
                        base_sha=base_sha,
                        head_sha=head_sha,
                        handoff_id=nonce,
                        handoff_sha256=hsha,
                        schema_version=kwargs.get("schema_version", 2),
                        review_context=kwargs.get("review_context", aw.REQUIRED_REVIEW_CONTEXT),
                        reviewer_model=kwargs.get("reviewer_model", aw.REVIEWER_MODEL),
                    )
                    res = aw.ingest_review_report(state, rep, current_head_sha=head_sha)
                    self.assertFalse(res.accepted)
                    self.assertIn("cryptographically", res.provenance_limitation)

            # PASS with CRITICAL wontfix, HIGH deferred, or unverified fixed MUST fail.
            for bad_finding in (
                {
                    "id": "F-1",
                    "severity": "CRITICAL",
                    "classification": "blocking",
                    "status": "wontfix",
                    "files": ["a.py"],
                    "summary": "Ignored critical bug.",
                },
                {
                    "id": "F-2",
                    "severity": "HIGH",
                    "classification": "blocking",
                    "status": "deferred",
                    "files": ["a.py"],
                    "summary": "Deferred blocker.",
                },
                {
                    "id": "F-3",
                    "severity": "MEDIUM",
                    "classification": "blocking",
                    "status": "fixed",
                    "files": ["a.py"],
                    "summary": "Unverified fix without verified_in_sha.",
                },
                {
                    "id": "F-4",
                    "severity": "HIGH",
                    "classification": "blocking",
                    "status": "fixed",
                    "verified_in_sha": base_sha,
                    "files": ["a.py"],
                    "summary": "Fixed only in stale SHA.",
                },
            ):
                with self.subTest(finding=bad_finding["id"]):
                    rep = _make_review_report(
                        milestone_id=state["active_run"]["milestone_id"],
                        base_sha=base_sha,
                        head_sha=head_sha,
                        handoff_id=nonce,
                        handoff_sha256=hsha,
                        verdict="PASS",
                        findings=[bad_finding],
                    )
                    res = aw.ingest_review_report(state, rep, current_head_sha=head_sha)
                    self.assertFalse(res.accepted)

            # Missing required finding fields (id, files, summary) and duplicate IDs rejected.
            bad_fields = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
                findings=[{"severity": "LOW", "classification": "non_blocking", "status": "open"}],
            )
            self.assertFalse(
                aw.ingest_review_report(state, bad_fields, current_head_sha=head_sha).accepted
            )

            # PASS with verified_in_sha == exact head_sha succeeds.
            verified_fix = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
                verdict="PASS",
                findings=[
                    {
                        "id": "F-1",
                        "severity": "HIGH",
                        "classification": "blocking",
                        "status": "fixed",
                        "verified_in_sha": head_sha,
                        "files": ["a.py"],
                        "summary": "Verified fix on exact head.",
                    }
                ],
            )
            ok_res = aw.ingest_review_report(state, verified_fix, current_head_sha=head_sha)
            self.assertTrue(ok_res.accepted, ok_res.errors)
            self.assertEqual(ok_res.next_phase, "ready_to_integrate")

    def test_f6_shared_git_common_dir_exchange_nonce_hash_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            review_wt = Path(tmp) / "detached-review"
            _git(root, "worktree", "add", "--detach", str(review_wt), head_sha)

            # 1. prepare-review writes atomically to shared git-common-dir without dirtying either worktree.
            prep = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "prepare-review",
                    "--milestone-id",
                    state["active_run"]["milestone_id"],
                    "--title",
                    "Shared Exchange Test",
                    "--branch",
                    state["active_run"]["branch"],
                    "--base-sha",
                    base_sha,
                    "--head-sha",
                    head_sha,
                    "--review-worktree",
                    str(review_wt),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(prep.returncode, 0, prep.stdout + prep.stderr)
            meta = json.loads(prep.stdout)
            nonce = meta["handoff_id"]
            hsha = meta["handoff_sha256"]
            shared_report = Path(meta["review_report_path"])

            # Detached review worktree remains clean and sees the exact same handoff via recover!
            self.assertEqual(_git(review_wt, "status", "--porcelain"), "")
            rec_wt = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(review_wt),
                    "recover",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rec_wt.returncode, 0, rec_wt.stdout + rec_wt.stderr)
            rec_wt_data = json.loads(rec_wt.stdout)
            self.assertTrue(rec_wt_data["review_handoff_present"])
            self.assertEqual(rec_wt_data["review_exchange_path"], meta["exchange_dir"])

            # 2. Wrong nonce, mismatched handoff hash, and consumed replay are rejected.
            cur_state = aw.load_workflow_state(root)
            bad_nonce = _make_review_report(
                milestone_id=cur_state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id="0" * 32,
                handoff_sha256=hsha,
            )
            self.assertFalse(
                aw.ingest_review_report(cur_state, bad_nonce, current_head_sha=head_sha).accepted
            )
            bad_hsha = _make_review_report(
                milestone_id=cur_state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256="f" * 64,
            )
            self.assertFalse(
                aw.ingest_review_report(cur_state, bad_hsha, current_head_sha=head_sha).accepted
            )
            replay_state = copy.deepcopy(cur_state)
            replay_state["active_run"]["consumed_handoff_ids"] = [nonce]
            good_rep = _make_review_report(
                milestone_id=cur_state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
            )
            self.assertFalse(
                aw.ingest_review_report(replay_state, good_rep, current_head_sha=head_sha).accepted
            )

            # 3. Writing report to shared exchange makes it visible from Neon's worktree cleanly.
            shared_report.write_text(json.dumps(good_rep, indent=2), encoding="utf-8")
            rec_neon = aw.recover_fresh_session(root, check_git=True)
            self.assertTrue(rec_neon.review_report_present)
            self.assertEqual(_git(review_wt, "status", "--porcelain"), "")

            # 4. Dirty detached review worktree fails validation.
            (review_wt / "stray.txt").write_text("dirty\n", encoding="utf-8")
            self.assertTrue(aw._validate_review_worktree(root, str(review_wt), head_sha))

    def test_f7_authorization_branch_deferred_decisions_stubs_and_mindustry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            nonce, hsha, _ = _bind_handoff(root, state, base_sha, head_sha)
            local_c, ci_c = _make_passing_checks(head_sha)
            state["active_run"]["phase"] = "ready_to_integrate"
            state["active_run"]["local_checks"] = local_c
            state["active_run"]["ci_checks"] = ci_c
            pass_rep = _make_review_report(
                milestone_id=state["active_run"]["milestone_id"],
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
            )

            # 1. in_scope_merge_after_all_gates=False blocks merge_after_gates & gate-check.
            no_merge = copy.deepcopy(state)
            no_merge["policy"]["standing_authorizations"]["in_scope_merge_after_all_gates"] = False
            self.assertTrue(
                aw.evaluate_stop_conditions(no_merge, requested_action="merge_after_gates").should_stop
            )
            self.assertFalse(
                aw.evaluate_gate_check(root, no_merge, review_report=pass_rep).ready_to_integrate
            )

            # 2. regenerate_protected_stubs_without_decision=True fails validation.
            bad_auth = copy.deepcopy(state)
            bad_auth["policy"]["standing_authorizations"][
                "regenerate_protected_stubs_without_decision"
            ] = True
            self.assertTrue(
                any(
                    "regenerate_protected_stubs_without_decision" in e
                    for e in aw.validate_workflow_state(bad_auth)
                )
            )

            # 3. stub_regeneration_approved=True without valid resolved decision fails.
            bad_stub = copy.deepcopy(state)
            bad_stub["active_run"]["stub_regeneration_approved"] = True
            self.assertTrue(
                any("stub" in e.lower() for e in aw.validate_workflow_state(bad_stub))
            )

            # 4. Wrong active branch rejected by gate-check.
            wrong_branch = copy.deepcopy(state)
            wrong_branch["active_run"]["branch"] = "other/branch"
            gate_br = aw.evaluate_gate_check(root, wrong_branch, review_report=pass_rep)
            self.assertFalse(gate_br.ready_to_integrate)
            self.assertTrue(any("branch" in f.lower() for f in gate_br.failures))

            # 5. Deferred P3 workstream rejected by gate-check.
            deferred = copy.deepcopy(state)
            deferred["active_run"]["milestone_id"] = "P3-1"
            p3_rep = _make_review_report(
                milestone_id="P3-1",
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=nonce,
                handoff_sha256=hsha,
            )
            gate_p3 = aw.evaluate_gate_check(root, deferred, review_report=p3_rep)
            self.assertFalse(gate_p3.ready_to_integrate)
            self.assertTrue(any("deferred" in f.lower() for f in gate_p3.failures))

            # 6. Unresolved blocking decision rejected by gate-check.
            dec_state = copy.deepcopy(state)
            dec_state["active_run"]["blocking_decisions"] = ["D4"]
            gate_dec = aw.evaluate_gate_check(root, dec_state, review_report=pass_rep)
            self.assertFalse(gate_dec.ready_to_integrate)
            self.assertTrue(any("D4" in f for f in gate_dec.failures))

            # 7. Dirty external ../Mindustry repo blocks gate-check.
            mindustry_dir = Path(tmp) / "Mindustry"
            (mindustry_dir / "dirty.txt").write_text("tamper\n", encoding="utf-8")
            gate_m = aw.evaluate_gate_check(root, state, review_report=pass_rep)
            self.assertFalse(gate_m.ready_to_integrate)
            self.assertTrue(any("Mindustry" in f for f in gate_m.failures))

    def test_f8_path_traversal_malformed_json_syntax_error_locking_and_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)

            # 1. Path traversal rejected in validation & resolve_contained_path.
            bad_path = copy.deepcopy(state)
            bad_path["active_run"]["review_handoff_path"] = "../../etc/passwd"
            self.assertTrue(
                any("review_handoff_path" in e for e in aw.validate_workflow_state(bad_path))
            )
            with self.assertRaises(ValueError):
                aw.resolve_contained_path(root, "../escape.json")
            with self.assertRaises(ValueError):
                aw.resolve_contained_path(root, "/etc/passwd", require_relative=True)

            # Symlink escape rejected.
            outside = Path(tmp) / "outside.txt"
            outside.write_text("secret\n", encoding="utf-8")
            sym = root / "link.txt"
            sym.symlink_to(outside)
            with self.assertRaises(ValueError):
                aw.resolve_contained_path(root, "link.txt")

            # 2. Malformed non-object JSON report returns structured fail-closed JSON (no traceback).
            arr_report = root / ".agents" / "memory" / "bad_array.json"
            arr_report.write_text("[]", encoding="utf-8")
            proc_arr = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "ingest-review",
                    "--report",
                    str(arr_report),
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc_arr.returncode, 1)
            self.assertNotIn("Traceback", proc_arr.stderr)
            self.assertFalse(json.loads(proc_arr.stdout)["ok"])

            # 3. Corrupt workflow_state.json returns structured fail-closed JSON in recover.
            orig_state_txt = aw.workflow_state_path(root).read_text(encoding="utf-8")
            aw.workflow_state_path(root).write_text("{corrupt", encoding="utf-8")
            proc_rec = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "recover",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc_rec.returncode, 1)
            self.assertNotIn("Traceback", proc_rec.stderr)
            self.assertFalse(json.loads(proc_rec.stdout)["ok"])
            aw.workflow_state_path(root).write_text(orig_state_txt, encoding="utf-8")

            # 4. Missing or unparseable mlog/__init__.py fails closed.
            missing_ok, _ = aw.check_optimize_default(Path(tmp) / "nonexistent")
            self.assertFalse(missing_ok)
            init_py = root / "mlog" / "__init__.py"
            orig_init = init_py.read_text(encoding="utf-8")
            init_py.write_text("def broken(:\n", encoding="utf-8")
            syn_ok, syn_msg = aw.check_optimize_default(root)
            self.assertFalse(syn_ok)
            self.assertIn("Failed to parse", syn_msg)
            init_py.write_text(orig_init, encoding="utf-8")

            # 5. Concurrent atomic state writes under flock never corrupt JSON.
            errors: list[Exception] = []

            def writer(idx: int) -> None:
                try:
                    for j in range(5):
                        with aw.locked_workflow_state(root) as s:
                            s["active_run"]["title"] = f"worker-{idx}-{j}"
                            aw.save_workflow_state(root, s, _already_locked=True)
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            final_state = aw.load_workflow_state(root)
            self.assertEqual(aw.validate_workflow_state(final_state), [])

            # 6. _run_git timeout fails closed with returncode 124.
            with mock.patch(
                "subprocess.run",
                side_effect=subprocess.TimeoutExpired(["git", "status"], timeout=0.1),
            ):
                t_proc = aw._run_git(root, ["status"], timeout=0.1)
                self.assertEqual(t_proc.returncode, 124)
                self.assertIn("timed out", t_proc.stderr)

            # Verify valid SHA still resolves cleanly.
            self.assertEqual(aw.get_actual_head_sha(root), head_sha)
            self.assertTrue(aw.HEX_SHA_RE.match(base_sha))

    def test_f10_policy_scanner_nested_parens_and_notify_exit_code(self):
        # Nested parentheses inside invoke_subagent(...) MUST be caught.
        nested = 'Call invoke_subagent(Role="Audit (RO)", Model="Gemini Helium (High)")\n'
        hits = aw.find_forbidden_helium_subagent_directives(nested)
        self.assertEqual(len(hits), 1)
        self.assertIn("Helium", hits[0])

        # Non-Helium subagent call or plain prohibition prose must not falsely trigger.
        clean = (
            'Never use Helium as a subagent.\n'
            'invoke_subagent(Role="Helper (RO)", Model="Gemini Neon (High)")\n'
        )
        self.assertEqual(aw.find_forbidden_helium_subagent_directives(clean), [])

        # notify CLI exits non-zero when notification fails.
        fake_fail = aw.NotificationResult(
            notification_status="failed",
            notification_detail="termux error",
            sound_status="unavailable",
            sound_detail="no binary",
            vibration_used=False,
        )
        with mock.patch.object(aw, "send_completion_notification", return_value=fake_fail):
            rc = aw.main(["notify", "--title", "T", "--content", "C", "--json"])
            self.assertEqual(rc, 1)

        # notify helper never vibrates and handles missing binaries.
        with mock.patch("shutil.which", return_value=None):
            unavail = aw.send_completion_notification("Test", "Done")
            self.assertEqual(unavail.notification_status, "unavailable")
            self.assertFalse(unavail.vibration_used)

        called_cmds: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            called_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"),
            mock.patch("os.path.isfile", return_value=True),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            ok_res = aw.send_completion_notification(
                "M19", "Ready", sound_path="/fake/Chirp.ogg"
            )
            self.assertEqual(ok_res.notification_status, "delivered")
            self.assertEqual(ok_res.sound_status, "delivered")
            self.assertFalse(ok_res.vibration_used)
            self.assertNotIn("--vibrate", called_cmds[0])

    def test_dependency_aware_roadmap_selection_and_prompt_generation(self):
        state = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
        plan = aw.select_next_milestone(state)
        self.assertEqual(plan.primary_id, "P1-4A")
        self.assertEqual(plan.primary_wave, "W3")
        self.assertEqual(plan.eligible_ids, ("P1-4A",))
        self.assertEqual(plan.deferred_ids, ("P3-1", "P3-2", "P3-3", "P3-4"))
        self.assertIn("record-evidence", plan.prompt_markdown)

        fake_sha = "a" * 40
        for item in state["roadmap"]:
            if item["id"] in {"P1-4A", "P1-4B", "P1-4C"}:
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_w4 = aw.select_next_milestone(state)
        self.assertEqual(plan_w4.eligible_ids, ("P1-5A", "P2-2"))

        for item in state["roadmap"]:
            if item["id"] in {"P1-5A", "P2-2", "P1-5B"}:
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_w5 = aw.select_next_milestone(state)
        self.assertEqual(plan_w5.eligible_ids, ("P2-4",))

    def test_stop_conditions_distinguish_standing_scope_from_hard_stops(self):
        state = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
        state["active_run"]["phase"] = "implementing"
        for allowed in (
            "create_branch",
            "implement",
            "run_tests",
            "commit_branch",
            "push_branch",
            "open_pr",
            "verify_ci",
            "remediate",
            "merge_after_gates",
            "update_memory",
            "prepare_next_milestone",
        ):
            dec = aw.evaluate_stop_conditions(state, requested_action=allowed)
            self.assertFalse(dec.should_stop, f"Unexpected stop for {allowed}: {dec}")

        for blocked in (
            "helium_review_boundary",
            "destructive_git",
            "out_of_scope_release",
            "unrelated_merge",
            "modify_agents_md",
            "start_deferred_p3",
        ):
            dec = aw.evaluate_stop_conditions(state, requested_action=blocked)
            self.assertTrue(dec.should_stop, f"Expected stop for {blocked}")

    def test_m19_r1_to_r6_audit_remediation(self):
        """Regression tests for M19-R1..M19-R6 and F-2 polish findings."""
        with tempfile.TemporaryDirectory() as tmp:
            root, base_sha, head_sha, _ = _create_synthetic_repo(Path(tmp))
            state = aw.load_workflow_state(root)
            review_wt = Path(tmp) / "m19-wt"
            _git(root, "worktree", "add", "--detach", str(review_wt), head_sha)

            # Prepare initial handoff N1 and bind passing checks.
            p_n1 = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "prepare-review",
                    "--milestone-id",
                    "P1-4A",
                    "--title",
                    "Handoff N1",
                    "--branch",
                    state["active_run"]["branch"],
                    "--base-sha",
                    base_sha,
                    "--head-sha",
                    head_sha,
                    "--review-worktree",
                    str(review_wt),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(p_n1.returncode, 0, p_n1.stdout + p_n1.stderr)
            meta1 = json.loads(p_n1.stdout)
            n1, hsha1 = meta1["handoff_id"], meta1["handoff_sha256"]
            rep1_path = Path(meta1["review_report_path"])
            rep1 = _make_review_report(
                milestone_id="P1-4A",
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=n1,
                handoff_sha256=hsha1,
                verdict="PASS",
            )
            rep1_path.write_text(json.dumps(rep1, indent=2), encoding="utf-8")

            # Ingest R1 -> phase becomes ready_to_integrate.
            ing1 = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "ingest-review",
                    "--report",
                    str(rep1_path),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(ing1.returncode, 0, ing1.stdout + ing1.stderr)
            self.assertEqual(
                aw.load_workflow_state(root)["active_run"]["phase"],
                "ready_to_integrate",
            )

            # M19-R1: Rotate handoff to N2 -> clears last_ingested_review and resets phase;
            # stale report R1 MUST fail both ingest_review_report and gate-check!
            p_n2 = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "prepare-review",
                    "--milestone-id",
                    "P1-4A",
                    "--title",
                    "Handoff N2",
                    "--branch",
                    state["active_run"]["branch"],
                    "--base-sha",
                    base_sha,
                    "--head-sha",
                    head_sha,
                    "--review-worktree",
                    str(review_wt),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(p_n2.returncode, 0, p_n2.stdout + p_n2.stderr)
            meta2 = json.loads(p_n2.stdout)
            after_n2 = aw.load_workflow_state(root)
            self.assertIsNone(after_n2["active_run"]["last_ingested_review"])
            self.assertEqual(after_n2["active_run"]["phase"], "awaiting_helium_review")
            self.assertIn(n1, after_n2["active_run"]["consumed_handoff_ids"])

            # Direct spoof attempt keeping old last_ingested_review against rotated handoff N2.
            spoof = copy.deepcopy(after_n2)
            spoof["active_run"]["phase"] = "ready_to_integrate"
            spoof["active_run"]["last_ingested_review"] = {
                "report_digest": aw._canonical_json_sha256(rep1),
                "head_sha": head_sha,
                "handoff_id": n1,
                "verdict": "PASS",
            }
            local_c, ci_c = _make_passing_checks(head_sha)
            spoof["active_run"]["local_checks"] = local_c
            spoof["active_run"]["ci_checks"] = ci_c
            spoof_res = aw.ingest_review_report(
                spoof,
                rep1,
                current_head_sha=head_sha,
                expected_handoff_id=meta2["handoff_id"],
                expected_handoff_sha256=meta2["handoff_sha256"],
                allow_ready_verification=True,
            )
            self.assertFalse(spoof_res.accepted)
            gate_stale = aw.evaluate_gate_check(root, spoof, review_report=rep1)
            self.assertFalse(gate_stale.ready_to_integrate)

            # M19-R2: Tampered meta.json handoff_sha256 with matching handoff_id MUST fail closed.
            ex_dir = Path(meta2["exchange_dir"])
            meta_file = ex_dir / "review_handoff.meta.json"
            orig_meta_txt = meta_file.read_text(encoding="utf-8")
            tampered_meta = json.loads(orig_meta_txt)
            tampered_meta["handoff_sha256"] = "e" * 64
            meta_file.write_text(json.dumps(tampered_meta, indent=2), encoding="utf-8")
            _, _, ov_errs = aw.load_effective_active_run(root, after_n2, head_sha)
            self.assertTrue(any("handoff_sha256" in e for e in ov_errs))
            meta_file.write_text(orig_meta_txt, encoding="utf-8")

            # M19-R3: Concurrent identical CHANGES_REQUESTED ingest-review calls
            # MUST serialize cleanly and increment remediation_round ONLY ONCE.
            chg_rep = _make_review_report(
                milestone_id="P1-4A",
                base_sha=base_sha,
                head_sha=head_sha,
                handoff_id=meta2["handoff_id"],
                handoff_sha256=meta2["handoff_sha256"],
                verdict="CHANGES_REQUESTED",
                findings=[
                    {
                        "id": "F-1",
                        "severity": "HIGH",
                        "classification": "blocking",
                        "status": "open",
                        "files": ["tools/autonomous_workflow.py"],
                        "summary": "Concurrency check.",
                    }
                ],
            )
            rep1_path.write_text(json.dumps(chg_rep, indent=2), encoding="utf-8")
            cmd = [
                sys.executable,
                str(WORKFLOW_SCRIPT),
                "--repo-root",
                str(root),
                "ingest-review",
                "--report",
                str(rep1_path),
                "--write-state",
                "--json",
            ]
            proc_a = subprocess.Popen(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            proc_b = subprocess.Popen(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out_a, err_a = proc_a.communicate(timeout=30)
            out_b, err_b = proc_b.communicate(timeout=30)
            self.assertEqual(proc_a.returncode, 0, out_a + err_a)
            self.assertEqual(proc_b.returncode, 0, out_b + err_b)
            self.assertEqual(
                aw.load_workflow_state(root)["active_run"]["remediation_round"], 1
            )
            flags = sorted(
                [json.loads(out_a)["already_ingested"], json.loads(out_b)["already_ingested"]]
            )
            self.assertEqual(flags, [False, True])

            # M19-R5: authorize_recovery_transition rejects wrong workstream.
            rec_state = copy.deepcopy(after_n2)
            rec_state["active_run"]["phase"] = "blocked"
            rec_state["decisions"]["D_WRONG_WS"] = {
                "status": "decided",
                "workstream": "OTHER-MS",
                "summary": "Wrong milestone recovery",
                "authorizes_recovery": True,
            }
            ok_wrong, errs_wrong = aw.authorize_recovery_transition(
                rec_state, target_phase="remediating", decision_id="D_WRONG_WS"
            )
            self.assertFalse(ok_wrong)
            self.assertTrue(any("workstream" in e for e in errs_wrong))

            # M19-R6 + F-2 polish: non-dict decision value, bad ci_checks.head_sha,
            # symlink escape inside ex_dir, explicit None paths in recover, and
            # record-evidence mismatched --milestone-id.
            bad_dec = copy.deepcopy(after_n2)
            bad_dec["decisions"]["D_BAD"] = "not-an-object"
            self.assertTrue(
                any("decisions.D_BAD" in e for e in aw.validate_workflow_state(bad_dec))
            )
            bad_ci_sha = copy.deepcopy(after_n2)
            bad_ci_sha["active_run"]["ci_checks"]["head_sha"] = "not-a-sha"
            self.assertTrue(
                any("ci_checks.head_sha" in e for e in aw.validate_workflow_state(bad_ci_sha))
            )

            outside_ev = Path(tmp) / "outside_ev.json"
            outside_ev.write_text('{"head_sha": "' + head_sha + '"}', encoding="utf-8")
            ev_link = ex_dir / "evidence.json"
            ev_link.symlink_to(outside_ev)
            _, _, sym_errs = aw.load_effective_active_run(root, after_n2, head_sha)
            self.assertTrue(any("Unsafe shared evidence.json" in e for e in sym_errs))
            ev_link.unlink()

            none_path_state = copy.deepcopy(after_n2)
            none_path_state["active_run"]["review_handoff_path"] = None
            none_path_state["active_run"]["review_report_path"] = None
            aw.save_workflow_state(root, none_path_state)
            rec_none = aw.recover_fresh_session(root, check_git=True)
            self.assertTrue(rec_none.ok, rec_none.audit.errors)

            bad_ev = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "record-evidence",
                    "--milestone-id",
                    "WRONG-MS",
                    "--head-sha",
                    head_sha,
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(bad_ev.returncode, 1)
            self.assertFalse(json.loads(bad_ev.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()

"""Tests for the autonomous engineering workflow engine and fresh-session recovery."""

import copy
import json
import os
import subprocess
import sys
import tempfile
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


def _create_synthetic_repo(root: Path) -> tuple[str, str]:
    """Initialize a self-contained disposable Git repo mirroring canonical workflow layout."""
    _git(root, "init")
    _git(root, "checkout", "-b", "main")

    (root / "AGENTS.md").write_text(
        "# mlog-py agent instructions\n\n## Memory protocol\n\n## Handoff format\n",
        encoding="utf-8",
    )
    (root / "mlog").mkdir(parents=True)
    (root / "mlog" / "__init__.py").write_text(
        "def compile_py(source: str, optimize: bool = False) -> str:\n    return source\n",
        encoding="utf-8",
    )
    (root / "mlog.pyi").write_text("# stub\n", encoding="utf-8")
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

    _git(root, "checkout", "-b", "infra/test-workflow")

    state = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
    state["baseline"]["main_sha"] = base_sha
    state["active_run"]["branch"] = "infra/test-workflow"
    state["active_run"]["base_sha"] = base_sha
    state["active_run"]["head_sha"] = "HEAD"
    state["active_run"]["phase"] = "awaiting_helium_review"
    state["active_run"]["local_checks"] = {
        "ruff": "pass",
        "isort": "pass",
        "mirror_parity": "pass",
        "agent_memory": "pass",
        "fast_suite": "pass",
        "jvm_suite": "pass",
        "optimize_default": "pass",
    }
    # Rebind merged roadmap SHAs to base_sha so git ancestry checks pass in synthetic repo.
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
    return base_sha, head_sha


class TestAutonomousWorkflow(unittest.TestCase):
    """End-to-end verification of roadmap selection, audits, review gates, and recovery."""

    def test_live_repository_state_audit_and_optimize_default(self):
        state = aw.load_workflow_state(REPO_ROOT)
        self.assertEqual(aw.validate_workflow_state(state), [])
        opt_ok, opt_msg = aw.check_optimize_default(REPO_ROOT)
        self.assertTrue(opt_ok, opt_msg)
        audit = aw.audit_repository(REPO_ROOT, check_git=False)
        self.assertTrue(audit.ok, f"Live audit errors: {audit.errors}")

    def test_dependency_aware_roadmap_selection_and_prompt_generation(self):
        state = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
        # After Wave 2 completion on main, Wave 3 P1-4A must be selected first.
        plan = aw.select_next_milestone(state)
        self.assertEqual(plan.primary_id, "P1-4A")
        self.assertEqual(plan.primary_wave, "W3")
        self.assertEqual(plan.eligible_ids, ("P1-4A",))
        self.assertEqual(plan.implementer_model, aw.IMPLEMENTER_MODEL)
        self.assertEqual(plan.reviewer_model, aw.REVIEWER_MODEL)
        self.assertIn("P1-4A", plan.prompt_markdown)
        self.assertIn("compiler/modularize-lowering", plan.prompt_markdown)
        self.assertIn("Gemini 4 Neon (High)", plan.prompt_markdown)
        self.assertIn("Gemini 4 Helium (High)", plan.prompt_markdown)
        self.assertEqual(plan.deferred_ids, ("P3-1", "P3-2", "P3-3", "P3-4"))
        blocked_ids = {b["id"] for b in plan.blocked_items}
        self.assertEqual(blocked_ids, {"P1-4B", "P1-4C"})

        # Merging P1-4A unlocks P1-4B (and keeps P1-4C serialized behind P1-4B).
        fake_sha = "a" * 40
        for item in state["roadmap"]:
            if item["id"] == "P1-4A":
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_b = aw.select_next_milestone(state)
        self.assertEqual(plan_b.primary_id, "P1-4B")
        self.assertEqual(plan_b.eligible_ids, ("P1-4B",))

        # Completing Wave 3 unlocks disjoint Wave 4 peers P1-5A and P2-2, keeping P1-5B blocked.
        for item in state["roadmap"]:
            if item["id"] in {"P1-4B", "P1-4C"}:
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_w4 = aw.select_next_milestone(state)
        self.assertEqual(plan_w4.primary_wave, "W4")
        self.assertEqual(plan_w4.eligible_ids, ("P1-5A", "P2-2"))
        self.assertEqual([b["id"] for b in plan_w4.blocked_items], ["P1-5B"])

        # Completing Wave 4 selects solo barrier P2-4 alone.
        for item in state["roadmap"]:
            if item["id"] in {"P1-5A", "P2-2", "P1-5B"}:
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_w5 = aw.select_next_milestone(state)
        self.assertEqual(plan_w5.primary_id, "P2-4")
        self.assertEqual(plan_w5.eligible_ids, ("P2-4",))

        # Open blocking decision prevents selection until resolved.
        for item in state["roadmap"]:
            if item["id"] == "P2-4":
                item["blocking_decisions"] = ["D5"]
        plan_blocked = aw.select_next_milestone(state)
        self.assertIsNone(plan_blocked.primary_id)
        self.assertEqual(plan_blocked.blocked_items[0]["open_blocking_decisions"], ["D5"])

        # Deferred P3 items are never auto-selected even after Wave 5 completes.
        for item in state["roadmap"]:
            if item["id"] in {"P2-4", "P2-1"}:
                item["status"] = "merged"
                item["merge_sha"] = fake_sha
        plan_done = aw.select_next_milestone(state)
        self.assertIsNone(plan_done.primary_id)
        self.assertEqual(plan_done.eligible_ids, ())

    def test_validate_workflow_state_rejects_policy_and_dag_violations(self):
        bad = copy.deepcopy(aw.load_workflow_state(REPO_ROOT))
        bad["policy"]["allow_reviewer_subagent"] = True
        bad["baseline"]["optimize_default"] = True
        bad["roadmap"][0]["depends_on"] = ["P1-4A"]
        bad["roadmap"][9]["depends_on"] = ["P0-1"]
        errs = aw.validate_workflow_state(bad)
        self.assertTrue(any("allow_reviewer_subagent" in e for e in errs))
        self.assertTrue(any("optimize_default" in e for e in errs))
        self.assertTrue(any("cycle" in e.lower() for e in errs))

    def test_audit_catches_subagent_directive_handoff_drift_and_protected_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha, _ = _create_synthetic_repo(root)

            # Clean baseline passes full git-backed audit.
            clean_audit = aw.audit_repository(root, check_git=True)
            self.assertTrue(clean_audit.ok, clean_audit.errors)

            # 1. Inject forbidden Helium subagent directive.
            ctx = root / ".agents" / "memory" / "context.md"
            orig_ctx = ctx.read_text(encoding="utf-8")
            ctx.write_text(
                orig_ctx + '\nUse invoke_subagent(Model="Gemini Helium (High)")\n',
                encoding="utf-8",
            )
            bad_sub = aw.audit_repository(root, check_git=True)
            self.assertFalse(bad_sub.ok)
            self.assertTrue(any("Helium subagent" in e for e in bad_sub.errors))
            ctx.write_text(orig_ctx, encoding="utf-8")

            # 2. Inject handoff date mismatch.
            doc_handoff = root / "docs" / "HANDOFF.md"
            orig_doc = doc_handoff.read_text(encoding="utf-8")
            doc_handoff.write_text("# Handoff\n- **Updated**: 2026-12-20\n", encoding="utf-8")
            bad_sync = aw.audit_repository(root, check_git=True)
            self.assertFalse(bad_sync.ok)
            self.assertTrue(any("Handoff date mismatch" in e for e in bad_sync.errors))
            doc_handoff.write_text(orig_doc, encoding="utf-8")

            # 3. Break optimize=False default.
            init_py = root / "mlog" / "__init__.py"
            orig_init = init_py.read_text(encoding="utf-8")
            init_py.write_text(
                "def compile_py(source: str, optimize: bool = True) -> str:\n    return source\n",
                encoding="utf-8",
            )
            bad_opt = aw.audit_repository(root, check_git=True)
            self.assertFalse(bad_opt.ok)
            self.assertTrue(any("optimize default" in e for e in bad_opt.errors))
            init_py.write_text(orig_init, encoding="utf-8")

            # 4. Mutate protected AGENTS.md and mlog.pyi on branch.
            (root / "AGENTS.md").write_text("# tampered\n", encoding="utf-8")
            (root / "mlog.pyi").write_text("# hand edited\n", encoding="utf-8")
            _git(root, "add", "AGENTS.md", "mlog.pyi")
            _git(root, "commit", "-m", "bad: mutate protected boundaries")
            bad_prot = aw.audit_repository(root, check_git=True)
            self.assertFalse(bad_prot.ok)
            self.assertTrue(any("AGENTS.md" in e for e in bad_prot.errors))
            self.assertTrue(any("Protected stub" in e for e in bad_prot.errors))
            self.assertTrue(aw.HEX_SHA_RE.match(base_sha))

    def test_review_handoff_generation_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha, head_sha = _create_synthetic_repo(root)
            handoff_md = aw.build_review_handoff(
                root,
                milestone_id="M17",
                title="Autonomous Workflow",
                branch="infra/test-workflow",
                base_sha=base_sha,
                head_sha=head_sha,
                review_worktree="/tmp/review-wt",
                pr_number=9,
                test_commands=["ruff check .", "python3 run_tests.py --all"],
                evidence_paths=[".agents/memory/workflow_state.json"],
                risk_areas=["Check stop conditions and exact-SHA re-review gating."],
                ci_summary="CI 6/6 success, 0 annotations",
            )
            self.assertEqual(aw.validate_review_handoff(handoff_md), [])
            self.assertIn(base_sha, handoff_md)
            self.assertIn(head_sha, handoff_md)
            self.assertIn("docs/autonomous-workflow.md", handoff_md)
            self.assertIn("PR**: `#9`", handoff_md)

            bad_errors = aw.validate_review_handoff("# Incomplete handoff\n")
            self.assertGreaterEqual(len(bad_errors), 7)

    def test_review_ingestion_remediation_and_exact_sha_rereview_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha, head_sha = _create_synthetic_repo(root)
            state = aw.load_workflow_state(root)

            # 1. Subagent review must be rejected.
            subagent_rep = {
                "reviewer_model": aw.REVIEWER_MODEL,
                "review_context": "subagent",
                "base_sha": base_sha,
                "head_sha": head_sha,
                "verdict": "PASS",
                "findings": [],
            }
            res_sub = aw.ingest_review_report(state, subagent_rep, current_head_sha=head_sha)
            self.assertFalse(res_sub.accepted)
            self.assertTrue(any("subagent" in e for e in res_sub.errors))

            # 2. Wrong reviewer model (self-review by Neon) must be rejected.
            self_rep = dict(subagent_rep, reviewer_model=aw.IMPLEMENTER_MODEL, review_context="fresh_manual_session")
            res_self = aw.ingest_review_report(state, self_rep, current_head_sha=head_sha)
            self.assertFalse(res_self.accepted)

            # 3. Contradictory PASS with open HIGH finding must be rejected.
            bad_pass = {
                "reviewer_model": aw.REVIEWER_MODEL,
                "review_context": "fresh_manual_session",
                "base_sha": base_sha,
                "head_sha": head_sha,
                "verdict": "PASS",
                "findings": [
                    {
                        "id": "F-1",
                        "severity": "HIGH",
                        "classification": "blocking",
                        "status": "open",
                        "files": ["tools/autonomous_workflow.py"],
                        "summary": "Must fix before merge.",
                    }
                ],
            }
            res_bad_pass = aw.ingest_review_report(state, bad_pass, current_head_sha=head_sha)
            self.assertFalse(res_bad_pass.accepted)

            # 4. Actionable CHANGES_REQUESTED transitions to remediating.
            changes_rep = dict(bad_pass, verdict="CHANGES_REQUESTED")
            res_chg = aw.ingest_review_report(state, changes_rep, current_head_sha=head_sha)
            self.assertTrue(res_chg.accepted)
            self.assertEqual(res_chg.next_phase, "remediating")
            self.assertEqual(len(res_chg.blocking_findings), 1)
            self.assertFalse(res_chg.stop_required)

            # 5. After remediation commit produces a new SHA, prior SHA review is rejected.
            (root / "docs" / "autonomous-workflow.md").write_text(
                "# Autonomous Workflow\n\nFixed F-1.\n", encoding="utf-8"
            )
            _git(root, "add", ".")
            _git(root, "commit", "-m", "fix: address F-1")
            new_sha = _git(root, "rev-parse", "HEAD")
            self.assertNotEqual(new_sha, head_sha)

            stale_pass = {
                "reviewer_model": aw.REVIEWER_MODEL,
                "review_context": "fresh_manual_session",
                "base_sha": base_sha,
                "head_sha": head_sha,
                "verdict": "PASS",
                "findings": [],
            }
            res_stale = aw.ingest_review_report(state, stale_pass, current_head_sha=new_sha)
            self.assertFalse(res_stale.accepted)
            self.assertTrue(any("re-review is mandatory" in e for e in res_stale.errors))

            # 6. Clean re-review on exact new SHA transitions to ready_to_integrate.
            clean_rep = {
                "reviewer_model": aw.REVIEWER_MODEL,
                "review_context": "fresh_manual_session",
                "base_sha": base_sha,
                "head_sha": new_sha,
                "verdict": "PASS_WITH_NOTES",
                "findings": [
                    {
                        "id": "N-1",
                        "severity": "LOW",
                        "classification": "non_blocking",
                        "status": "open",
                        "files": ["docs/autonomous-workflow.md"],
                        "summary": "Optional wording polish.",
                    }
                ],
            }
            res_clean = aw.ingest_review_report(state, clean_rep, current_head_sha=new_sha)
            self.assertTrue(res_clean.accepted)
            self.assertEqual(res_clean.next_phase, "ready_to_integrate")
            self.assertEqual(len(res_clean.blocking_findings), 0)
            self.assertEqual(len(res_clean.non_blocking_findings), 1)

            # 7. Exhausting max_remediation_rounds triggers hard stop.
            state["active_run"]["remediation_round"] = 3
            res_exhaust = aw.ingest_review_report(
                state,
                dict(changes_rep, head_sha=new_sha),
                current_head_sha=new_sha,
            )
            self.assertEqual(res_exhaust.next_phase, "blocked")
            self.assertTrue(res_exhaust.stop_required)
            self.assertIn("exhausted_remediation_rounds", res_exhaust.stop_reason or "")

    def test_gate_check_enforces_lint_docs_only_ci_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha, head_sha = _create_synthetic_repo(root)
            state = aw.load_workflow_state(root)
            state["active_run"]["ci_checks"] = {
                "head_sha": head_sha,
                "ci_run_id": 12345,
                "ci_conclusion": "success",
                "publish_run_id": 12346,
                "publish_conclusion": "success",
                "annotations": 0,
            }
            clean_review = {
                "reviewer_model": aw.REVIEWER_MODEL,
                "review_context": "fresh_manual_session",
                "base_sha": base_sha,
                "head_sha": head_sha,
                "verdict": "PASS",
                "findings": [],
            }

            # Missing review blocks integration.
            no_rev = aw.evaluate_gate_check(root, state, review_report=None)
            self.assertFalse(no_rev.ready_to_integrate)
            self.assertTrue(no_rev.stop_decision.should_stop)

            # Missing Ruff on python_or_config blocks integration.
            state["active_run"]["local_checks"]["ruff"] = "pending"
            no_ruff = aw.evaluate_gate_check(root, state, review_report=clean_review)
            self.assertFalse(no_ruff.ready_to_integrate)
            self.assertTrue(any("Ruff" in f for f in no_ruff.failures))

            # Docs-only explicitly marking ruff & isort as n/a passes.
            state["active_run"]["change_kind"] = "docs_only"
            state["active_run"]["local_checks"]["ruff"] = "n/a"
            state["active_run"]["local_checks"]["isort"] = "n/a"
            docs_ok = aw.evaluate_gate_check(root, state, review_report=clean_review)
            self.assertTrue(docs_ok.ready_to_integrate, docs_ok.failures)
            self.assertTrue(any("N/A" in n for n in docs_ok.notes))

            # Python/config with all gates green passes.
            state["active_run"]["change_kind"] = "python_or_config"
            state["active_run"]["local_checks"]["ruff"] = "pass"
            state["active_run"]["local_checks"]["isort"] = "pass"
            full_ok = aw.evaluate_gate_check(root, state, review_report=clean_review)
            self.assertTrue(full_ok.ready_to_integrate, full_ok.failures)
            self.assertFalse(full_ok.stop_decision.should_stop)

    def test_stop_conditions_distinguish_standing_scope_from_hard_stops(self):
        state = aw.load_workflow_state(REPO_ROOT)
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

        dec_prot = aw.evaluate_stop_conditions(
            state, requested_action="commit_branch", protected_diff_files=["mlog.pyi"]
        )
        self.assertTrue(dec_prot.should_stop)
        self.assertEqual(dec_prot.category, "protected_boundary_mutation")

        dec_dec = aw.evaluate_stop_conditions(
            state, requested_action="implement", unresolved_decisions=["D4"]
        )
        self.assertTrue(dec_dec.should_stop)
        self.assertEqual(dec_dec.category, "owner_decision_required")

    def test_simulated_fresh_session_recovery_and_persistence_via_subprocess(self):
        """Simulate cold-start fresh-session reload across independent Python processes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_sha, head_sha = _create_synthetic_repo(root)

            # 1. Generate review handoff via CLI subprocess.
            handoff_out = root / ".agents" / "memory" / "review_handoff.md"
            prep_proc = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "prepare-review",
                    "--milestone-id",
                    "M17",
                    "--title",
                    "Autonomous Workflow",
                    "--branch",
                    "infra/test-workflow",
                    "--base-sha",
                    base_sha,
                    "--head-sha",
                    head_sha,
                    "--review-worktree",
                    str(root),
                    "--output",
                    str(handoff_out),
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(prep_proc.returncode, 0, prep_proc.stderr)
            self.assertTrue(handoff_out.is_file())

            # 2. Fresh-session recover subprocess #1 (awaiting Helium review).
            rec1 = subprocess.run(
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
            self.assertEqual(rec1.returncode, 0, rec1.stdout + rec1.stderr)
            data1 = json.loads(rec1.stdout)
            self.assertTrue(data1["ok"])
            self.assertEqual(data1["phase"], "awaiting_helium_review")
            self.assertEqual(data1["head_sha"], head_sha)
            self.assertTrue(data1["review_handoff_present"])
            self.assertFalse(data1["review_report_present"])
            self.assertEqual(data1["next_eligible_milestone"], "P1-4A")

            # 3. Simulated fresh Helium session writes review_report.json, Neon ingests with --write-state.
            report_path = root / ".agents" / "memory" / "review_report.json"
            report_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "milestone_id": "M17",
                        "reviewer_model": aw.REVIEWER_MODEL,
                        "review_context": "fresh_manual_session",
                        "base_sha": base_sha,
                        "head_sha": head_sha,
                        "verdict": "PASS",
                        "findings": [],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            ingest_proc = subprocess.run(
                [
                    sys.executable,
                    str(WORKFLOW_SCRIPT),
                    "--repo-root",
                    str(root),
                    "ingest-review",
                    "--report",
                    str(report_path),
                    "--write-state",
                    "--json",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(ingest_proc.returncode, 0, ingest_proc.stdout + ingest_proc.stderr)
            ingest_data = json.loads(ingest_proc.stdout)
            self.assertTrue(ingest_data["accepted"])
            self.assertEqual(ingest_data["next_phase"], "ready_to_integrate")

            # 4. Fresh-session recover subprocess #2 proves persisted transition survives restart.
            rec2 = subprocess.run(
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
            self.assertEqual(rec2.returncode, 0, rec2.stdout + rec2.stderr)
            data2 = json.loads(rec2.stdout)
            self.assertTrue(data2["ok"])
            self.assertEqual(data2["phase"], "ready_to_integrate")
            self.assertTrue(data2["review_report_present"])
            self.assertIn("gate-check", data2["next_action"])

    def test_notification_helper_never_vibrates_and_handles_missing_binaries(self):
        dry = aw.send_completion_notification("Test", "Done", dry_run=True)
        self.assertEqual(dry.notification_status, "dry_run")
        self.assertEqual(dry.sound_status, "dry_run")
        self.assertFalse(dry.vibration_used)

        with mock.patch("shutil.which", return_value=None):
            unavail = aw.send_completion_notification("Test", "Done")
            self.assertEqual(unavail.notification_status, "unavailable")
            self.assertEqual(unavail.sound_status, "unavailable")
            self.assertFalse(unavail.vibration_used)

        called_cmds: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            called_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            mock.patch(
                "shutil.which",
                side_effect=lambda name: f"/usr/bin/{name}",
            ),
            mock.patch("os.path.isfile", return_value=True),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            ok_res = aw.send_completion_notification(
                "M17", "Ready for Helium review", sound_path="/fake/Chirp.ogg"
            )
            self.assertEqual(ok_res.notification_status, "delivered")
            self.assertEqual(ok_res.sound_status, "delivered")
            self.assertFalse(ok_res.vibration_used)
            self.assertEqual(len(called_cmds), 2)
            self.assertNotIn("--vibrate", called_cmds[0])
            self.assertEqual(called_cmds[1], ["/usr/bin/termux-media-player", "play", "/fake/Chirp.ogg"])


if __name__ == "__main__":
    unittest.main()

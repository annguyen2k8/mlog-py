# Autonomous Engineering Workflow (`mlog-py`)

This document is the **single authoritative operational specification** for the autonomous engineering lifecycle in `mlog-py`, backed by [ADR-007](adr/0007-autonomous-engineering-workflow.md), structured operational state in [`.agents/memory/workflow_state.json`](../.agents/memory/workflow_state.json), and executable enforcement in [`tools/autonomous_workflow.py`](../tools/autonomous_workflow.py).

Other repository files (`.agents/memory/context.md`, `docs/agent-memory.md`, `docs/DEVELOPMENT_STRATEGY.md`) must link here rather than duplicating lifecycle rules.

---

## 1. Model Ownership & Independence Contract

| Role | Exclusive Model | Permitted Actions | Forbidden Actions |
| :--- | :--- | :--- | :--- |
| **Implementation & Remediation** | **Gemini 4 Neon (High)** | Roadmap selection, branch/worktree creation, coding, testing, CI verification, review-handoff generation, finding remediation, post-gate integration, memory/handoff updates, next-milestone preparation | Self-approving changes, running Helium as a Neon subagent, claiming independent review without a fresh manual session |
| **Independent Review** | **Gemini 4 Helium (High)** | Read-only adversarial audit in a **genuinely fresh manually switched `/clear` session** against a clean detached review worktree; writing structured verdicts to `.agents/memory/review_report.json` | Mutating repository code, rewriting Git history, merging PRs, relying on Neon's prior chat context |

- **Zero-Subagent Independence Rule**: Neon must **never** launch Helium via any subagent mechanism or claim independent review from a shared conversation context. Every independent review requires a manual `/clear` and model switch to **Gemini 4 Helium (High)**.

---

## 2. End-to-End 6-Stage Lifecycle

```mermaid
flowchart TD
    S1["1. Recover & Select\n(autonomous_workflow.py recover + next-milestone)"] --> S2["2. Isolated Implementation\n(Neon High in clean branch worktree)"]
    S2 --> S3["3. Local Gates & Exact-SHA CI\n(Ruff/isort, mirror parity, --all JVM v160.7, GH Actions)"]
    S3 --> S4["4. Fresh Helium Review Boundary\n(prepare-review -> manual /clear -> Helium High)"]
    S4 --> S5{"5. Ingest Review Report\n(ingest-review exact SHA)"}
    S5 -->|"Blocking findings & round < max"| S2
    S5 -->|"Stop condition / rounds exhausted"| STOP["STOP & Report to Owner"]
    S5 -->|"PASS / PASS_WITH_NOTES\n0 open blocking findings"| S6["6. Gate Check, Integrate & Prepare Next\n(gate-check -> merge -> memory sync -> notify)"]
```

### Stage 1: Cold-Start Recovery & Dependency-Aware Milestone Selection
1. At session start, load `AGENTS.md` (automatic), `.agents/memory/context.md`, `.agents/memory/handoff.md`, `docs/adr/README.md`, and run:
   ```bash
   python3 tools/autonomous_workflow.py recover
   python3 tools/autonomous_workflow.py next-milestone --prompt
   ```
2. Selection strictly obeys `.agents/memory/workflow_state.json`:
   - Earliest wave containing unmerged non-deferred workstreams.
   - All `depends_on` prerequisites must be `merged` (verified against Git ancestry).
   - All `blocking_decisions` must be resolved (`decided`, `completed`, or `verified`).
   - `solo_barrier` workstreams (`P2-4`, `P2-1`) run strictly alone on quiet `main`.
   - Deferred `P3-*` workstreams are never auto-selected.

### Stage 2: Branch-Isolated Implementation (Gemini 4 Neon High)
1. Never develop in a dirty root checkout or directly on `main`. Create a clean branch worktree from verified `main` (`git worktree add -b <branch> <path> main`).
2. Preserve all unrelated dirty files, untracked reports, and other worktrees untouched.
3. Preserve all protected boundaries:
   - `AGENTS.md` (`0` diff without explicit owner approval).
   - All `7` protected generated `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`) unless explicitly authorized.
   - `../Mindustry` (`v160.7` @ `17012d61d9e4c3cbd9820d87e81c24495486ac53`, never modified).
   - `mlog/` <-> `src/` byte-for-byte mirror parity (`tests/test_mirror_parity.py`).
   - Safe default `compile_py(..., optimize=False)`.

### Stage 3: Automated Local Validation & Exact-SHA CI Verification
- **Python or config changes (`change_kind="python_or_config"`)**:
  - `ruff check .` (exit `0`, never blanket unsafe autofixes).
  - `isort --check-only .` (exit `0`).
  - `mypy --no-native-parser --follow-imports=silent` on changed Python modules (`0` regressions).
  - `python3 -m unittest tests.test_mirror_parity tests.test_agent_memory -v`.
  - `python3 run_tests.py --fast -v` + `python3 tools/verify_ci_fast_hygiene.py <log>`.
  - `python3 run_tests.py --all` (full suite including real Mindustry `v160.7` JVM).
- **Docs-only changes (`change_kind="docs_only"`)**:
  - Explicitly record `ruff` and `isort` as `n/a` (never silently omitted) and run `tests.test_agent_memory` + `tools/autonomous_workflow.py audit`.
- **Exact-SHA GitHub Actions**:
  - Commit cleanly, push branch, open PR targeting `main`.
  - Query runs strictly by exact head SHA (`gh api repos/annguyen2k8/mlog-py/actions/runs?head_sha=<sha>`) and verify `CI` (`6/6` `success`, `0` annotations) and non-publishing `Publish to PyPI` (`build/verify` `success`, `store`/`publish` `skipped`, `0` annotations/artifacts). Never cite runs from `main` or older SHAs.

### Stage 4: Compact Self-Contained Helium Review Handoff
1. Create a clean detached review worktree at the exact pushed SHA (`git worktree add --detach <review-path> <head-sha>`).
2. Generate and validate `.agents/memory/review_handoff.md` via:
   ```bash
   python3 tools/autonomous_workflow.py prepare-review ... --output .agents/memory/review_handoff.md
   ```
   The handoff MUST contain: exact `head_sha`, `base_sha`, branch, PR number, clean detached review worktree path, diff scope (`git diff --stat` + file list), test commands, CI/evidence paths, protected boundaries, specific risk areas, and the structured JSON report contract.
3. Update `.agents/memory/handoff.md`, `docs/HANDOFF.md`, and `.agents/memory/workflow_state.json`, verify persisted files by reopening/reloading via `recover`, send notification, and **STOP** for manual `/clear` + model switch to **Gemini 4 Helium (High)**.

### Stage 5: Review Report Consumption, Remediation & Mandatory Re-Review
1. After Helium writes `.agents/memory/review_report.json` in its fresh session, Neon runs:
   ```bash
   python3 tools/autonomous_workflow.py ingest-review --report .agents/memory/review_report.json --write-state
   ```
2. **Hard validation**:
   - `reviewer_model` MUST equal `"Gemini 4 Helium (High)"`.
   - `review_context` MUST equal `"fresh_manual_session"` (subagent reviews are rejected).
   - `head_sha` MUST equal the exact current branch `HEAD`.
3. **Finding classification**:
   - **Blocking**: any `open` finding with severity `CRITICAL`, `HIGH`, or `MEDIUM`, or `classification == "blocking"`.
   - **Non-blocking**: `LOW`/`INFO` or `pre_existing` notes not classified as blocking.
4. **Remediation loop**:
   - If blocking findings exist (and `remediation_round < max_remediation_rounds`, default `3`), Neon fixes all blocking findings on the same branch, reruns all affected tests + `ruff`/`isort` + exact-SHA CI, creates a fresh detached review worktree at the new SHA, regenerates `.agents/memory/review_handoff.md`, and stops for mandatory exact-SHA Helium re-review.
   - Any new commit automatically invalidates the prior review SHA until Helium re-reviews the exact remediated SHA.

### Stage 6: Integration, Memory Sync, Next-Milestone Prep & Notification
1. Run `python3 tools/autonomous_workflow.py gate-check --report .agents/memory/review_report.json`. Integration is **strictly blocked** unless `ready_to_integrate == true`.
2. Merge via normal GitHub merge commit (`gh pr merge <num> --merge --match-head-commit <exact-sha>`), preserving branch history.
3. Run post-merge exact-SHA verification on `main` (local `--all` + exact-SHA CI).
4. Update `.agents/memory/workflow_state.json` (mark workstream `merged` with exact `merge_sha` and `merged_pr`), `.agents/memory/context.md` (only if stable project facts changed), `.agents/memory/handoff.md`, and `docs/HANDOFF.md`.
5. Run `python3 tools/autonomous_workflow.py next-milestone --prompt` to prepare the next eligible roadmap prompt and model allocation without crossing authorization boundaries.
6. Verify persistence via `python3 tools/autonomous_workflow.py recover` and deliver completion notification (Android notification + subtle Termux audio, strictly **no vibration**), reporting exact delivery status.

---

## 3. Standing Authorizations vs. Explicit Stop Conditions

### Authorized Within Standing Scope (Do Not Ask Owner)
- Creating scoped branches and clean worktrees from `main`.
- Implementing in-scope code, tests, docs, and remediation fixes.
- Running local lint (`ruff`/`isort`), `mypy`, `--fast`, `--jvm`, `--all`, and exact-SHA GitHub Actions queries.
- Committing on the scoped branch, pushing the scoped branch, opening PRs targeting `main`.
- Merging an in-scope PR into `main` **only after** `gate-check` passes (all local gates, exact-SHA CI `6/6`, and clean exact-SHA fresh Helium High review).
- Updating canonical operational memory (`.agents/memory/workflow_state.json`, `.agents/memory/context.md`, `.agents/memory/handoff.md`, `docs/HANDOFF.md`) and generating the next eligible milestone prompt.

### Explicit Stop Conditions (Must Stop & Report Concisely)
1. **Fresh Helium Review Boundary (`helium_review_boundary`)**: Manual `/clear` + model switch to Gemini 4 Helium (High) is required before integration or after remediation.
2. **Genuine Technical / Environment Blocker (`external_blocker`)**: Missing required credentials, broken upstream service, or unavailable required JVM runtime.
3. **Missing Authorization Outside Standing Scope**:
   - Editing `AGENTS.md` (`modify_agents_md`).
   - Regenerating the `7` protected `.pyi` stubs without an approved decision (`regenerate_stubs_without_approval`).
   - Cutting tags, releases, or publishing to PyPI (`out_of_scope_release`).
   - Touching `../Mindustry` (`modify_external_mindustry`).
   - Starting deferred `P3-*` items (`start_deferred_p3`).
4. **Destructive Operations (`destructive_git`, `unrelated_merge`)**: `git push --force`, `git reset --hard`, `git clean -fd`, rebasing shared history, amending pushed commits, deleting unrelated dirty files/worktrees, or merging unrelated PRs/branches.
5. **Owner Architecture / Policy Decisions (`owner_decision_required`)**: Unresolved decisions (`D4`, `D5`, `D6`, SemVer selection, or new breaking public-API changes).
6. **Exhausted Safe Remediation (`exhausted_remediation`)**: `>= 3` remediation cycles without clearing blocking review findings, or conflicting invariants that cannot be safely resolved autonomously.

---

## 4. Minimizing Owner Relay & Notification Protocol

- **Zero routine copy-paste**: Neon and Helium communicate through persisted repository artifacts (`.agents/memory/workflow_state.json`, `.agents/memory/review_handoff.md`, `.agents/memory/review_report.json`, `.agents/memory/handoff.md`, `docs/HANDOFF.md`) and Git/GitHub Actions APIs. Never ask the owner to paste test logs, CI results, or review outputs that are available from the workspace or GitHub.
- **Notifications**: At milestone completion or a stop boundary, send an Android notification via the `android-notifications` MCP (`send_notification`) or `tools/autonomous_workflow.py notify` (`termux-notification` + `termux-media-player` subtle sound, strictly **no vibration**) and report actual delivery status (`delivered`, `unavailable`, or `failed`).

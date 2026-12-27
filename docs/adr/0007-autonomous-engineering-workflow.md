# ADR-007: Autonomous Engineering Workflow and Operational State

- **Status**: Accepted
- **Date**: 2026-12-27
- **Deciders**: mlog-py maintainers
- **Supersedes / Clarifies**: Superseded legacy Helium subagent review notes in `.agents/memory/context.md`; extends [ADR-002](0002-shared-agent-memory.md) with executable operational state and review/integration gating.

---

## 1. Context

An audit of `mlog-py`'s canonical memory, handoffs, and roadmap before Milestone 17 exposed four operational failure modes:

1. **Contradictory review rules**: `.agents/memory/context.md` still documented delegating independent Gemini 4 Helium (High) reviews via Neon's subagent mechanism, contradicting the mandatory fresh manual `/clear` + model-switch independence contract.
2. **Split-brain memory and stale roadmap**: `main` (`01b26fd`) still carried Wave 1 (`IC-1`) handoffs and marked merged Wave 2 workstreams (`P1-6`, `P2-3B`, `P1-1`) as `Planned` in `docs/DEVELOPMENT_STRATEGY.md`, while Milestone 15's IC-3 updates lived only as uncommitted edits in a dirty checkout on `infra/ci-test-hygiene`.
3. **Prose-only state without automated enforcement**: Milestone dependency resolution, review handoff completeness, blocking-finding classification, exact-SHA re-review gating, stop conditions, and handoff synchronization had no executable validator or tests.
4. **Owner relay overhead**: Without a canonical review handoff and structured review report schema on disk, the owner had to manually copy diffs, SHAs, test commands, CI runs, and review verdicts between Neon and Helium sessions.

---

## 2. Decision

Adopt one authoritative, executable autonomous engineering workflow grounded in plain repository files and zero external dependencies:

1. **Authoritative Specification**: [`docs/autonomous-workflow.md`](../autonomous-workflow.md) is the single source of truth for the 6-stage lifecycle, model ownership, standing authorizations, stop conditions, and notification protocol.
2. **Structured Operational State**: [`.agents/memory/workflow_state.json`](../../.agents/memory/workflow_state.json) stores machine-readable baseline metadata, policy invariants, owner decision status (`D1`–`D6`), active run state, and the 21-workstream dependency DAG. Upgraded to **schema v2** in Milestone 19 with `migrate-state` (v1 -> v2) and durable locked atomic writes (`fcntl.flock` + sibling temp file + `flush()` + `os.fsync()` + `os.replace()` + parent directory `fsync()`).
3. **Executable Workflow Engine**: [`tools/autonomous_workflow.py`](../../tools/autonomous_workflow.py) (pure Python `>=3.11` stdlib) enforces `audit`, `migrate-state`, `record-evidence`, `next-milestone`, `prepare-review`, `ingest-review`, `gate-check`, `recover`, and `notify`.
4. **Strict Model Separation**:
   - **Gemini 4 Neon (High)** owns implementation, testing, remediation, and post-gate integration.
   - **Gemini 4 Helium (High)** owns read-only independent review exclusively in a genuinely fresh manually switched `/clear` session against a clean detached review worktree. Invoking Helium as a Neon subagent is strictly prohibited and rejected by automated tests.
5. **Disk-Mediated Neon <-> Helium Handoff**:
   - Neon emits a validated compact `review_handoff.md` and binding metadata `review_handoff.meta.json` into the shared cross-worktree exchange directory `<git-common-dir>/mlog-workflow/reviews/<milestone_id>/<head_sha>/`, alongside `evidence.json` (recorded via `record-evidence`) and Helium's `review_report.json`.
   - Helium writes schema v2 `review_report.json` (`schema_version: 2`, `milestone_id`, `handoff_id`, `handoff_sha256`, `reviewer_model`, `review_context="fresh_manual_session"`, exact `head_sha`, `verdict`, classified `findings` with unique `id`, non-empty `files`/`summary`, and `verified_in_sha == head_sha` for fixed blocking findings).
   - Integration is blocked by `gate-check` unless every local gate (`ruff`/`isort` or explicit docs-only N/A, mirror parity, `--all` `v160.7` JVM, `optimize=False`), exact-SHA CI (`6/6`, `publish_conclusion == "success"`, `0` annotations), and exact-SHA fresh Helium review (`PASS`/`PASS_WITH_NOTES`, `0` open/unverified blocking findings) pass.
6. **Preserve `AGENTS.md` Protected Boundary**: Do not modify `AGENTS.md` without explicit owner approval. Because `AGENTS.md` already instructs every fresh session to read `.agents/memory/context.md`, `.agents/memory/handoff.md`, and `docs/adr/README.md`, all fresh sessions discover this workflow automatically without touching `AGENTS.md`.

---

## 3. Milestone 19 Security Hardening Addendum

Milestone 19 remediated findings F-1 through F-10 against the initial M17 workflow implementation:

1. **Schema v2 & Migration**: Both `workflow_state.json` and `review_report.json` use schema v2, with `migrate-state` converting v1 state files cleanly. Schema v2 review reports require `milestone_id`, `handoff_id`, `handoff_sha256`, unique finding `id`, non-empty `files` and `summary`, and `verified_in_sha == head_sha` for any blocking finding marked `fixed`. `PASS`/`PASS_WITH_NOTES` is rejected if any blocking finding is `open`, `wontfix`, `deferred`, or unverified `fixed`.
2. **Cross-Worktree Exchange & Nonce Binding**: Review artifacts moved to `<git-common-dir>/mlog-workflow/reviews/<milestone_id>/<head_sha>/` (`review_handoff.md`, `review_handoff.meta.json`, `review_report.json`, and `evidence.json` via `record-evidence`), keeping detached review worktrees clean and eliminating split-brain. Each handoff binds a 32-hex random nonce (`handoff_id`) and SHA-256 digest (`handoff_sha256`) with replay prevention via `consumed_handoff_ids`, protected by `fcntl.flock` + `flush()` + `os.fsync()` + `os.replace()` + parent directory `fsync()`.
3. **Fail-Closed State, Git, CI & Authorization Gates**: Enforces a strict legal phase transition table (`blocked` is irreversible without a resolved `state.decisions` entry with `authorizes_recovery: true`), idempotent report ingestion, strict integer validation (rejecting `bool` and negative integers), remediation rounds `1..max_remediation_rounds`, live `git rev-parse --verify HEAD^{commit}` comparison, fail-closed rejection of `--no-git`, invalid/non-ancestor `base_sha`, failed `git diff`, dirty trees or protected files, false `docs_only`, missing/non-int CI run IDs, `publish_conclusion != "success"`, non-zero/boolean `annotations`, stale `local_checks.head_sha`, branch mismatches, dirty/drifted `../Mindustry`, and stub regeneration without a resolved `authorizes_stub_regeneration: true` decision matching `milestone_id`.
4. **Expanded Policy Scanning & Notification Exit Semantics**: `POLICY_SCAN_FILES` now covers `docs/DEVELOPMENT_STRATEGY.md`, `docs/adr/0007-autonomous-engineering-workflow.md`, and generated review handoffs using balanced-parenthesis matching. `notify` exits non-zero when notification or sound delivery fails.
5. **Honest Provenance Limitation (F-5)**: Unsigned local JSON files cannot cryptographically prove LLM model identity or verify that a manual `/clear` occurred. Only exact `HEAD`, `handoff_sha256`, `handoff_id`, clean detached worktree, diff/CI/local checks, and authorization rules are mechanically verifiable; `reviewer_model` and `review_context` are self-asserted metadata. External/owner attestation or GitHub review protection is required for cryptographic merge authorization.

---

## 4. Consequences

- **Positive**:
  - Cold-start recovery (`tools/autonomous_workflow.py recover`) deterministically reconstructs active phase, branch, SHAs, audit health, and next action with zero prior chat history.
  - Regression tests (`tests/test_agent_memory.py`, `tests/test_autonomous_workflow.py`) catch policy drift (such as reintroducing Helium subagent instructions, breaking handoff sync, bypassing exact-SHA re-review, or altering `optimize=False`) in CI across Python `3.11`–`3.14`.
  - Next eligible roadmap milestone selection and prompt generation are dependency- and conflict-zone-aware.
- **Limitations & Trade-offs**:
  - Genuine fresh-context review independence intentionally requires one manual owner action (`/clear` + switch to Gemini 4 Helium High) at review boundaries.
  - `AGENTS.md` retains its conservative wording ("Do not commit unless the user asks. Never push unless explicitly requested.") until the owner explicitly authorizes editing `AGENTS.md`; standing in-scope commit/push/merge authorization is documented in `docs/autonomous-workflow.md` and `.agents/memory/workflow_state.json`.
  - `P2-4`'s future `src/` lifecycle ADR will take the next available ADR number (`0008+`) when Wave 5 begins.

---

## 5. Verification

- Automated pure-Python unit and subprocess fresh-session recovery tests in `tests/test_autonomous_workflow.py` and `tests/test_agent_memory.py`.
- Live CLI execution of `audit`, `recover`, `next-milestone`, `prepare-review`, `ingest-review`, and `gate-check` on the repository and isolated temporary Git repositories.
- Full `ruff check .`, `isort --check-only .`, `mypy --no-native-parser`, `tests.test_mirror_parity`, `run_tests.py --all` (Mindustry `v160.7` JVM), and exact-SHA GitHub Actions CI verification.

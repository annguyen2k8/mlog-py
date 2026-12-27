# Handoff: Milestone 17 — Autonomous Engineering Workflow

- **Updated**: 2026-12-27
- **Implementer**: Antigravity / Gemini 4 Neon (High)
- **Independent Reviewer**: Pending — stopped for manual `/clear` + **Gemini 4 Helium (High)** read-only review in clean detached worktree `mlog-py-m17-review` (Helium subagent prohibited and NOT invoked)
- **Branch**: `infra/autonomous-engineering-workflow`
- **Base `main` SHA**: `01b26fd549b7b5e051f3e76d99ebbba99165efef`
- **Mindustry Baseline**: `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, clean, untouched; [ADR-006](adr/0006-mindustry-baseline-policy.md))
- **Status**: **`ready-for-review`** — implementation and local/CI verification complete on isolated branch; awaiting fresh manual `/clear` Gemini 4 Helium (High) review before integration

---

## 1. Authoritative Workflow Architecture

Milestone 17 establishes one authoritative, executable autonomous engineering workflow backed by plain repository files and zero external dependencies ([`docs/autonomous-workflow.md`](autonomous-workflow.md), [ADR-007](adr/0007-autonomous-engineering-workflow.md)):

1. **Operational State (`.agents/memory/workflow_state.json`)**: Machine-readable baseline metadata, model-ownership and protected-boundary policy, owner decision status (`D1`–`D6`), active milestone run state, and the `21`-workstream dependency DAG (`9` merged through Wave 2 `IC-3` @ `01b26fd`, `P1-4A` next eligible in Wave 3).
2. **Executable Controller (`tools/autonomous_workflow.py`)**: Pure-stdlib Python `>=3.11` engine implementing `audit`, `next-milestone`, `prepare-review`, `ingest-review`, `gate-check`, `recover`, and `notify`.
3. **Strict Model Separation & Disk-Mediated Review Handoff**: Neon owns implementation, remediation, and post-gate integration; Helium owns independent review strictly in a fresh manually switched `/clear` session reading `.agents/memory/review_handoff.md` and writing `.agents/memory/review_report.json`. Any remediation commit invalidates the prior SHA and mandates exact-SHA re-review.
4. **Explicit Stop Conditions & Standing Scope**: Standing in-scope commits, pushes, PRs, and post-gate merges proceed autonomously; hard stops trigger for Helium review boundaries, genuine blockers, destructive Git ops, protected-boundary mutations, unresolved owner decisions, out-of-scope releases, or exhausted remediation rounds (`max=3`).

---

## 2. Audit Findings Resolved

1. Removed legacy Helium subagent invocation directive from `.agents/memory/context.md` and enforced zero regressions via `tests/test_agent_memory.py` and `tools/autonomous_workflow.py audit`.
2. Reconciled stale Wave 1 (`IC-1`) memory/handoffs and Wave 2 roadmap status (`P1-6` #6, `P2-3B` #7, `P1-1` #8, `D2` completed, `IC-2`/`IC-3` vs `IC-W3`) onto the branch targeting `main`.
3. Added automated synchronization checks between `.agents/memory/handoff.md` and `docs/HANDOFF.md`, `optimize=False` AST check, and protected-boundary diff enforcement.
4. Eliminated routine owner copy-paste relay via canonical `.agents/memory/review_handoff.md` and `.agents/memory/review_report.json` contracts.

---

## 3. Protected Boundaries & Owner-Only Decision Points

- **Protected Boundaries Preserved (`0` diff)**: `AGENTS.md`, all `7` protected `.pyi` stubs, `mlog/`, `src/`, `../Mindustry`, and root checkout unrelated dirty files (`5` untracked `docs/MILESTONE_9*.md` files) & other worktrees.
- **Owner-Only Decision Points**:
  1. Manual `/clear` + model switch to **Gemini 4 Helium (High)** at independent review / re-review boundaries.
  2. Optional future approval to update `AGENTS.md`'s conservative commit/push sentence (kept untouched here to preserve the `AGENTS.md` protected boundary).
  3. Roadmap owner decisions `D4` (`P2-2`), `D5` (`P2-4`), `D6` (`P2-1`), SemVer release cuts, and deferred `P3-*` activation triggers.

---

## 4. Next Step & Next Eligible Roadmap Milestone

1. **Immediate Next Step**: Manual `/clear` + switch to **Gemini 4 Helium (High)** to review `infra/autonomous-engineering-workflow` using `.agents/memory/review_handoff.md` in clean detached worktree `mlog-py-m17-review`, writing `.agents/memory/review_report.json`.
2. **Next Eligible Roadmap Workstream (post-Milestone 17 integration)**: **`P1-4A`** (`compiler/modularize-lowering`, Wave 3, serialized on `src/__init__.py` before `P1-4B` and `P1-4C`). Generate its full prompt anytime via `python3 tools/autonomous_workflow.py next-milestone --prompt`.

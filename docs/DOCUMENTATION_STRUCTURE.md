# Documentation Structure & Maintenance Governance

This document defines the canonical documentation hierarchy, authoritative sources of truth, historical archive boundaries, navigation map, and governance rules for `mlog-py`.

---

## 1. Repository Documentation Hierarchy

```text
mlog-py/
├── README.md                              # Primary user entry point (install, CLI, API, examples, docs index)
├── CHANGELOG.md                           # Keep a Changelog release history (v0.4.0 – v0.11.0)
├── AGENTS.md                              # Always-on shared agent rules & memory protocol (Antigravity + OpenCode)
├── SKILL.md                               # Deep compiler/decompiler operational manual for AI agents
├── LICENSE                                # MIT License
│
├── .agents/memory/                        # Concise operational state for AI agents
│   ├── context.md                         # Stable project facts, architecture map, and invariants
│   ├── handoff.md                         # Current task snapshot (replaced at checkpoints, never an endless log)
│   ├── workflow_state.json                # Machine-readable roadmap DAG, policy invariants, and active run state
│   └── review_handoff.md                  # Compact generated Helium High review packet (runtime / fresh-review boundary)
│
├── examples/
│   └── README.md                          # Catalog of paired compiler/decompiler examples & array API comparison
│
└── docs/                                  # Authoritative technical documentation & organized archives
    ├── HANDOFF.md                         # Human-readable operational handoff synchronized with .agents/memory/handoff.md
    ├── DOCUMENTATION_STRUCTURE.md         # This file: hierarchy, navigation, and doc governance rules
    ├── DOCUMENTATION_AUDIT.md             # Full repository documentation inventory, audit ledger, and cleanup record
    ├── DEVELOPMENT_STRATEGY.md            # Verified architecture, feature backlog, branch plan, and roadmap
    │
    ├── architecture.md                    # Unified system architecture (compiler, optimizer, decompiler, content API, mirrors)
    ├── compiler.md                        # Python -> MLog compiler specification, optimizer pipeline, CLI & API
    ├── decompiler.md                      # MLog -> Python DSL decompiler pipeline (Phases 1–5) & API
    ├── semantic-arguments.md              # SSOT semantic argument roles & hardware link quoting rules
    ├── source-mapping.md                  # Instruction provenance, debug comments, and SourceMap JSON schema
    ├── mlog-command-coverage.md           # Mindustry v160.7 53/53 statement & opcode coverage cross-reference
    ├── mindustry-updates.md               # Upstream Mindustry synchronization & Java harness procedure
    ├── agent-memory.md                    # Shared agent memory workflow, tool discovery, and verification
    ├── autonomous-workflow.md             # Authoritative autonomous engineering lifecycle, review & stop-condition spec
    │
    ├── RELEASE_NOTES_0.11.0.md            # Published v0.11.0 release notes (current release)
    ├── RELEASE_NOTES_0.10.0.md            # Published v0.10.0 release notes (previous release record)
    │
    ├── adr/                               # Durable Architecture Decision Records (append-only, immutable rationale)
    │   ├── README.md                      # ADR index and creation procedure
    │   ├── 0001-modulo-semantics.md
    │   ├── 0002-shared-agent-memory.md
    │   ├── 0003-p6-control-flow-and-recursion-contracts.md
    │   ├── 0004-p7-decompiler-fidelity-contracts.md
    │   ├── 0005-p9-p12-hybrid-array-architecture.md
    │   ├── 0006-mindustry-baseline-policy.md
    │   └── 0007-autonomous-engineering-workflow.md
    │
    └── history/                           # Point-in-time historical milestone & audit archive (NOT current policy)
        ├── README.md                      # Archive index, era descriptions, and historical accuracy notice
        ├── v0.10.0-engineering/           # 27 docs: COMPILER_PERFORMANCE_AUDIT.md + Milestones A–U
        ├── v0.10.0-release/               # 9 docs: release-readiness-0.9.0.md + Milestones V–AD
        ├── mindustry-baseline/            # 4 docs: Milestones AK–AN (supporting ADR-006)
        └── v0.11.0-quality-release/       # 22 docs: Milestones AO1–AO6 and B1–B11
```

---

## 2. Authoritative Documents (Current Guidance)

Every current policy or technical specification has **one** authoritative home. Other documents should link to it rather than duplicating rules that can drift.

| Document | Authoritative Scope | Update Trigger |
| :--- | :--- | :--- |
| [`README.md`](../README.md) | User overview, installation, Python support summary, quick start, feature highlights, CLI summary, docs index | User-facing API, CLI, support matrix, or top-level docs changes |
| [`CHANGELOG.md`](../CHANGELOG.md) | Chronological release changelog (`Keep a Changelog`) | Release preparation (or unreleased section if adopted) |
| [`AGENTS.md`](../AGENTS.md) | Always-on AI agent rules, memory protocol, handoff schema, verification commands (kept `< 24 KB`) | Only when cross-agent workflow rules change |
| [`SKILL.md`](../SKILL.md) | Deep compiler/decompiler internals and golden rules for AI agents | Compiler/decompiler pipeline or invariant changes |
| [`.agents/memory/context.md`](../.agents/memory/context.md) | Stable project context, architecture map, and core invariants | Project-wide architecture, tooling, or invariant changes |
| [`.agents/memory/handoff.md`](../.agents/memory/handoff.md) & [`docs/HANDOFF.md`](HANDOFF.md) | Concise operational snapshot of current repo state, verification, and exact next actions | Meaningfully replaced at task checkpoints and session end |
| [`docs/architecture.md`](architecture.md) | End-to-end architecture, `mlog/` ↔ `src/` mirror model, SSOT metadata, optimizer, decompiler, content stack | Subsystem additions or pipeline boundary changes |
| [`docs/compiler.md`](compiler.md) | Python DSL subset, constant folding, IR lowering, opt-in optimizer, CLI/API reference | Compiler syntax, semantics, or optimizer changes |
| [`docs/decompiler.md`](decompiler.md) | Decompiler Phases 1–5, structuring, dataflow, naming, function recovery, API | Decompiler pass or recovery contract changes |
| [`docs/semantic-arguments.md`](semantic-arguments.md) | 6 semantic argument roles, hardware quoting, `raw("@...")` register rules | Semantic classification or quoting changes |
| [`docs/source-mapping.md`](source-mapping.md) | Provenance tracking, `debug=True`, `SourceMap` JSON schema, coarse vs statement coverage | Provenance or `SourceMap` schema changes |
| [`docs/mlog-command-coverage.md`](mlog-command-coverage.md) | Mindustry `v160.7` 53/53 opcode and variant coverage matrix | New Mindustry opcodes, enums, or DSL namespace methods |
| [`docs/mindustry-updates.md`](mindustry-updates.md) | Upstream Mindustry sync procedure and Java harness discovery | Harness discovery or upstream sync process changes |
| [`docs/agent-memory.md`](agent-memory.md) | Shared agent memory setup, tool discovery, limits, and structural check | Agent memory mechanism changes |
| [`docs/autonomous-workflow.md`](autonomous-workflow.md) & [`.agents/memory/workflow_state.json`](../.agents/memory/workflow_state.json) | Authoritative autonomous lifecycle, model ownership, stop conditions, exact-SHA review/CI gates, and machine-readable roadmap state | Workflow policy, gate, or roadmap state changes |
| [`docs/adr/`](adr/README.md) | Durable architectural and semantic decisions (`ADR-001`–`ADR-007`+) | Any lasting architecture, semantics, or policy decision |
| [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) | Post-`v0.11.0` technical debt, feature backlog, branch strategy, and roadmap | Roadmap updates or completed strategic waves |
| [`docs/DOCUMENTATION_STRUCTURE.md`](DOCUMENTATION_STRUCTURE.md) | Documentation hierarchy, navigation, and governance rules | Documentation layout or policy changes |
| [`docs/DOCUMENTATION_AUDIT.md`](DOCUMENTATION_AUDIT.md) | Repository-wide documentation inventory, contradiction log, and cleanup record | Major documentation audits |
| [`examples/README.md`](../examples/README.md) | Paired runnable examples index and legacy vs `mlog.beta` Array comparison | New or modified example programs |

**Code & Build Config as Ground Truth**:
- Package version, `requires-python`, classifiers, Ruff, and `isort` policies are defined canonically in [`pyproject.toml`](../pyproject.toml).
- CI validation matrix and required checks are defined canonically in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), [`.github/workflows/publish.yml`](../.github/workflows/publish.yml), and [`.github/workflows/mindustry-v160-9.yml`](../.github/workflows/mindustry-v160-9.yml).
- Opcodes, properties, signatures, and the 7 generated `.pyi` stubs are defined canonically in [`mlog/metadata.py`](../mlog/metadata.py) and [`mlog/mlog_registry.py`](../mlog/mlog_registry.py) (mirrored in `src/`).

---

## 3. Historical Archive Organization (`docs/history/`)

Historical milestone reports and point-in-time audits are preserved under [`docs/history/`](history/README.md), organized chronologically by development era rather than mixed into the `docs/` root:

1. [`docs/history/v0.10.0-engineering/`](history/v0.10.0-engineering/) — Compiler performance audit and Milestones `A`–`U`.
2. [`docs/history/v0.10.0-release/`](history/v0.10.0-release/) — `0.9.0` pre-freeze audit and `v0.10.0` release/CI Milestones `V`–`AD`.
3. [`docs/history/mindustry-baseline/`](history/mindustry-baseline/) — Mindustry `v160.9` audit, verification, and CI policy Milestones `AK`–`AN`.
4. [`docs/history/v0.11.0-quality-release/`](history/v0.11.0-quality-release/) — Worktree recovery (`AO1`–`AO6`), lint/typing remediation (`B1`–`B5`), chained comparisons (`B6`–`B6.1`), integration/Python `>=3.11` migration (`B7`–`B9`), and `v0.11.0` release (`B10`–`B11`).

**Historical Integrity Contract**:
- Archived reports are **immutable snapshots** of what was true when they were written. Do not rewrite historical facts (e.g., `v0.10.0` Python `>=3.9` test tables) to match newer policies.
- Only broken relative links or missing-file references in archived documents may be repaired (with an explicit historical note if a target was superseded).
- Never cite an archived milestone report as current policy; promote lasting rules into `docs/adr/` or the authoritative current docs above.

---

## 4. Navigation by Role

| Audience | Start Here | Next Stops |
| :--- | :--- | :--- |
| **End Users (DSL / CLI)** | [`README.md`](../README.md) | [`examples/README.md`](../examples/README.md), [`docs/compiler.md`](compiler.md), [`docs/decompiler.md`](decompiler.md) |
| **Compiler / Optimizer Devs** | [`docs/architecture.md`](architecture.md) | [`docs/compiler.md`](compiler.md), [`docs/mlog-command-coverage.md`](mlog-command-coverage.md), [`docs/adr/README.md`](adr/README.md) |
| **Decompiler Devs** | [`docs/decompiler.md`](decompiler.md) | [`docs/semantic-arguments.md`](semantic-arguments.md), [`docs/source-mapping.md`](source-mapping.md), [`docs/adr/0003-p6-control-flow-and-recursion-contracts.md`](adr/0003-p6-control-flow-and-recursion-contracts.md), [`docs/adr/0004-p7-decompiler-fidelity-contracts.md`](adr/0004-p7-decompiler-fidelity-contracts.md) |
| **Contributors & Planners** | [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) | [`docs/HANDOFF.md`](HANDOFF.md), [`docs/mindustry-updates.md`](mindustry-updates.md) |
| **AI Coding Agents** | [`AGENTS.md`](../AGENTS.md) | [`.agents/memory/context.md`](../.agents/memory/context.md), [`.agents/memory/handoff.md`](../.agents/memory/handoff.md), [`SKILL.md`](../SKILL.md) |
| **Release Maintainers** | [`docs/RELEASE_NOTES_0.11.0.md`](RELEASE_NOTES_0.11.0.md) | [`CHANGELOG.md`](../CHANGELOG.md), [`docs/adr/0006-mindustry-baseline-policy.md`](adr/0006-mindustry-baseline-policy.md), [`docs/history/v0.11.0-quality-release/MILESTONE_B11_RELEASE_EXECUTION.md`](history/v0.11.0-quality-release/MILESTONE_B11_RELEASE_EXECUTION.md) |

---

## 5. Rules for Adding Future Documentation

1. **Update existing authoritative docs first**: When adding a compiler feature, optimizer pass, decompiler rule, or CLI flag, update the corresponding section in `docs/compiler.md`, `docs/decompiler.md`, `docs/architecture.md`, `docs/mlog-command-coverage.md`, and/or `README.md` in the same branch.
2. **Record durable decisions as ADRs**: Any choice that changes language semantics, compatibility policy, public contracts, or cross-cutting workflow belongs in `docs/adr/NNNN-short-title.md` and must be indexed in `docs/adr/README.md`.
3. **Keep `docs/` root lean**: Only add a new top-level file under `docs/` if it represents a long-lived subsystem specification (e.g., a future `docs/content-api.md` or `docs/testing.md`) or official published `RELEASE_NOTES_<version>.md`. Register it in this file and in `README.md`.
4. **Validate links and memory tests**: After editing documentation, verify all relative Markdown links resolve and run `python3 -m unittest tests.test_agent_memory -v`.
5. **Preserve path stability**: Do not rename or move files tracked by automated tests (`AGENTS.md`, `.agents/memory/context.md`, `.agents/memory/handoff.md`, `docs/adr/README.md`, `docs/agent-memory.md`) without updating `tests/test_agent_memory.py` and all incoming links.

---

## 6. Rules Preventing Duplicate Milestone Documentation

To prevent `docs/` from re-accumulating dozens of disconnected milestone reports:

1. **No new `docs/MILESTONE_*.md` files at `docs/` root**: Routine feature branches, bug fixes, and refactors must **not** create standalone milestone report files in `docs/`.
2. **Use Git commits, PR descriptions, and concise handoffs for execution receipts**: Per-branch test outputs, diff summaries, and commit tables belong in Git commit messages and pull requests—not permanent standalone Markdown files.
3. **One snapshot handoff, never a log**: Replace stale status in `.agents/memory/handoff.md` and `docs/HANDOFF.md` at checkpoints rather than copying historical milestone reports into them.
4. **Never duplicate live policy across multiple docs**: Reference `pyproject.toml`, `.github/workflows/ci.yml`, `docs/adr/`, or `docs/architecture.md` instead of restating Python support matrices, Ruff ignores, or mirror parity rules in multiple places.
5. **Rare major audit or release-execution records**: Only when a formal multi-subsystem audit or release execution requires permanent evidence outside `CHANGELOG.md` and `RELEASE_NOTES_<ver>.md` may an archival report be added—and it must be placed directly under `docs/history/<cycle>/` and indexed in [`docs/history/README.md`](history/README.md).

# Historical Milestone & Audit Archive

> [!IMPORTANT]
> **Historical Records Only — Not Current Policy.**
> Documents in `docs/history/` are point-in-time engineering reports, audits, benchmark snapshots, and release checklists preserved for provenance, regression history, and decision traceability.
> They intentionally retain historical facts accurate at the time they were written (for example, pre-`v0.11.0` references to `requires-python = ">=3.9"`, earlier test counts, or uncommitted working-tree states).
>
> For **current** project guidance, architecture, policies, and active planning, see:
> - [`docs/DOCUMENTATION_STRUCTURE.md`](../DOCUMENTATION_STRUCTURE.md)
> - [`docs/architecture.md`](../architecture.md), [`docs/compiler.md`](../compiler.md), [`docs/decompiler.md`](../decompiler.md)
> - [`docs/adr/README.md`](../adr/README.md)
> - [`docs/DEVELOPMENT_STRATEGY.md`](../DEVELOPMENT_STRATEGY.md)
> - [`docs/HANDOFF.md`](../HANDOFF.md)

---

## Archive Structure (62 Archived Documents)

| Era Directory | Period | Count | Scope |
| :--- | :--- | ---: | :--- |
| [`v0.10.0-engineering/`](#1-v0100-engineering-27-documents) | 2026-12-20 – 2026-12-23 | 27 | Pre-`v0.10.0` compiler performance audit (`COMPILER_PERFORMANCE_AUDIT.md`) and Milestones `A`–`U` (optimizer pipeline, loop structuring, decompiler fidelity, execution trace verification, performance engineering, API compatibility). |
| [`v0.10.0-release/`](#2-v0100-release-9-documents) | 2026-12-10 & 2026-12-24 | 9 | Historical `0.9.0` readiness audit (`release-readiness-0.9.0.md`) and Milestones `V`–`AD` (`v0.10.0` freeze, version bump, commit series, remote CI activation, Python `3.9`–`3.14` compatibility remediation). |
| [`mindustry-baseline/`](#3-mindustry-baseline-4-documents) | 2026-12-24 | 4 | Milestones `AK`–`AN` (Mindustry `v160.9` upstream diff audit, isolated JVM verification, baseline policy, and Option B CI implementation supporting [ADR-006](../adr/0006-mindustry-baseline-policy.md)). |
| [`v0.11.0-quality-release/`](#4-v0110-quality-release-22-documents) | 2026-12-24 – 2026-12-25 | 22 | Milestones `AO1`–`AO6` (Ruff/`isort` worktree recovery, lint policy, stub test isolation) and `B1`–`B11` (zero-error lint/typing cleanup, native chained comparisons, Python `>=3.11` migration, and `v0.11.0` official release execution). |

---

## 1. `v0.10.0-engineering/` (27 Documents)

- [`COMPILER_PERFORMANCE_AUDIT.md`](v0.10.0-engineering/COMPILER_PERFORMANCE_AUDIT.md) — Pre-Milestone A research audit and 6-proposal optimization roadmap.
- [`MILESTONE_A_BENCHMARKS.md`](v0.10.0-engineering/MILESTONE_A_BENCHMARKS.md) — Post-test `BlockArray.fill()` and direct-target lowering benchmarks.
- [`MILESTONE_B_BENCHMARKS.md`](v0.10.0-engineering/MILESTONE_B_BENCHMARKS.md) — Negative literal folding, constant branch folding, and dead-jump elimination.
- [`MILESTONE_C_BENCHMARKS.md`](v0.10.0-engineering/MILESTONE_C_BENCHMARKS.md) — Stage-by-stage `IROptimizerPipeline` benchmark results.
- [`MILESTONE_C_OPTIMIZER.md`](v0.10.0-engineering/MILESTONE_C_OPTIMIZER.md) — Initial `IROptimizerPipeline` architecture and safety proofs.
- [`MILESTONE_D_DECOMPILER.md`](v0.10.0-engineering/MILESTONE_D_DECOMPILER.md) — Recursive dataflow def/use counting and terminal-jump precedence fixes.
- [`MILESTONE_D_PERFORMANCE.md`](v0.10.0-engineering/MILESTONE_D_PERFORMANCE.md) — Host-side `IROptimizerPipeline` speedups (`O(N)` incremental temp propagation).
- [`MILESTONE_E_FRONTEND_PERFORMANCE.md`](v0.10.0-engineering/MILESTONE_E_FRONTEND_PERFORMANCE.md) — `ASTValidator` whitelists, deduplicated scans, and direct IR validation.
- [`MILESTONE_E_LOOP_STRUCTURING.md`](v0.10.0-engineering/MILESTONE_E_LOOP_STRUCTURING.md) — Shared region-aware `CFGStructurer` replacing `FunctionAnalyzer._structure_range()`.
- [`MILESTONE_F_COMPILER_PERFORMANCE.md`](v0.10.0-engineering/MILESTONE_F_COMPILER_PERFORMANCE.md) — Slotted `SourceLocation` and direct-dispatched `ConstantFolder`.
- [`MILESTONE_F_CONTROL_FLOW.md`](v0.10.0-engineering/MILESTONE_F_CONTROL_FLOW.md) — Nested `continue` latch reconstruction, `__retval` folding, and `ForNode` soundness rationale.
- [`MILESTONE_G_AST_VALIDATION.md`](v0.10.0-engineering/MILESTONE_G_AST_VALIDATION.md) — Direct `type(node)` dispatch in `ASTValidator`.
- [`MILESTONE_G_DSL_SYMBOLS.md`](v0.10.0-engineering/MILESTONE_G_DSL_SYMBOLS.md) — `DSL_SYMBOLS` vs `MLOG_EXPORTS` split and multi-latch `for` loop fallback proof.
- [`MILESTONE_H_SOURCEMAP.md`](v0.10.0-engineering/MILESTONE_H_SOURCEMAP.md) — `SourceMapEmitter` import alignment and provenance invariant audit.
- [`MILESTONE_I_LEXICAL_SCOPE.md`](v0.10.0-engineering/MILESTONE_I_LEXICAL_SCOPE.md) — LEGB lexical scoping in `_DSLSymbolASTVisitor` and single-pass `SourceMapEmitter`.
- [`MILESTONE_J_COMPILER_LOWERING.md`](v0.10.0-engineering/MILESTONE_J_COMPILER_LOWERING.md) — Slotted `IRNode` dataclasses and compiler lowering hot-path optimizations.
- [`MILESTONE_K_INTRINSICS.md`](v0.10.0-engineering/MILESTONE_K_INTRINSICS.md) — User-defined function shadowing rules for `raw`, `len`, and DSL intrinsics.
- [`MILESTONE_K_OPTIMIZER_PROFILE.md`](v0.10.0-engineering/MILESTONE_K_OPTIMIZER_PROFILE.md) — Optimizer pass scheduling, lazy BB creation, and temp-specialized liveness.
- [`MILESTONE_L_DECOMPILER_SCOPE.md`](v0.10.0-engineering/MILESTONE_L_DECOMPILER_SCOPE.md) — Scope-aware `is_content_shadowed()` and `_AST_DISPATCH` optimization.
- [`MILESTONE_M_DECOMPILER_FIDELITY.md`](v0.10.0-engineering/MILESTONE_M_DECOMPILER_FIDELITY.md) — 11 decompiler semantic, syntax, and provenance fixes across the 32-file corpus.
- [`MILESTONE_N_EXECUTION_FIDELITY.md`](v0.10.0-engineering/MILESTONE_N_EXECUTION_FIDELITY.md) — `MindustryHarness` `TRACE` mode, `ExecutionTraceHarness`, and unknown-opcode contract.
- [`MILESTONE_P_ROUNDTRIP_AUDIT.md`](v0.10.0-engineering/MILESTONE_P_ROUNDTRIP_AUDIT.md) — End-to-end 32-file corpus round-trip audit and 6 defect families.
- [`MILESTONE_Q_INTEGRATION_REVIEW.md`](v0.10.0-engineering/MILESTONE_Q_INTEGRATION_REVIEW.md) — Integration audit and 4-commit plan for Milestones `L`–`P`.
- [`MILESTONE_R_OPTIMIZER_EQUIVALENCE.md`](v0.10.0-engineering/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md) — Optimizer differential trace harness, 91-case corpus, and 3 soundness fixes.
- [`MILESTONE_S_OPTIMIZER_INTEGRATION.md`](v0.10.0-engineering/MILESTONE_S_OPTIMIZER_INTEGRATION.md) — 165-case optimizer diff verification and `35.2×` JVM harness `arc.Events` leak fix.
- [`MILESTONE_T_COMPILER_PERFORMANCE.md`](v0.10.0-engineering/MILESTONE_T_COMPILER_PERFORMANCE.md) — Persistent 20-workload `tools/benchmark_compiler.py` suite and hot-path speedups.
- [`MILESTONE_U_API_COMPATIBILITY.md`](v0.10.0-engineering/MILESTONE_U_API_COMPATIBILITY.md) — Public API audit, custom `IRNode` subclass fallbacks, and historical Python 3.9 compatibility.

---

## 2. `v0.10.0-release/` (9 Documents)

- [`release-readiness-0.9.0.md`](v0.10.0-release/release-readiness-0.9.0.md) — Historical pre-freeze release readiness assessment (initially drafted before `v0.10.0` version bump).
- [`MILESTONE_V_RELEASE_CANDIDATE.md`](v0.10.0-release/MILESTONE_V_RELEASE_CANDIDATE.md) — Initial RC checklist and `.github/workflows/ci.yml` introduction.
- [`MILESTONE_W_FINAL_FREEZE.md`](v0.10.0-release/MILESTONE_W_FINAL_FREEZE.md) — Remote tag/PyPI freeze audit identifying `v0.9.0` already published and targeting `0.10.0`.
- [`MILESTONE_X_VERSION_BUMP.md`](v0.10.0-release/MILESTONE_X_VERSION_BUMP.md) — Version bump to `0.10.0`, `CHANGELOG.md` `[0.9.0]` restoration, and `RELEASE_NOTES_0.10.0.md`.
- [`MILESTONE_Y_COMMIT_REVIEW.md`](v0.10.0-release/MILESTONE_Y_COMMIT_REVIEW.md) — 7-commit local integration plan for `0.10.0`.
- [`MILESTONE_Z_LOCAL_COMMITS.md`](v0.10.0-release/MILESTONE_Z_LOCAL_COMMITS.md) — Execution receipt for the 7 local `0.10.0` commits (`8934751`–`ba573d2`).
- [`MILESTONE_AA_REMOTE_CI.md`](v0.10.0-release/MILESTONE_AA_REMOTE_CI.md) — First remote CI push and failure diagnosis (`51547628052`).
- [`MILESTONE_AB_CI_REMEDIATION.md`](v0.10.0-release/MILESTONE_AB_CI_REMEDIATION.md) — `requirements-dev.txt`, `tests/_mypy_helper.py`, and CI matrix remediation.
- [`MILESTONE_AD_COMPAT_REMEDIATION.md`](v0.10.0-release/MILESTONE_AD_COMPAT_REMEDIATION.md) — Cross-version `mypy` and Python 3.9 compatibility remediation (plus Milestone AE review).

---

## 3. `mindustry-baseline/` (4 Documents)

- [`MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md`](mindustry-baseline/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md) — Commit-by-commit upstream audit of Mindustry `v160.7 -> v160.8 -> v160.9`.
- [`MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md`](mindustry-baseline/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md) — Isolated real-JVM `v160.9` verification (`UnitAssembler.@config` and `maxLinkNameLength` probes).
- [`MILESTONE_AM_BASELINE_POLICY.md`](mindustry-baseline/MILESTONE_AM_BASELINE_POLICY.md) — Gradle cache discovery fix, scaling-test flake analysis, and Option B policy proposal.
- [`MILESTONE_AN_CI_IMPLEMENTATION.md`](mindustry-baseline/MILESTONE_AN_CI_IMPLEMENTATION.md) — Implementation of `jvm-v160-7` in `ci.yml` and experimental `mindustry-v160-9.yml`.

---

## 4. `v0.11.0-quality-release/` (22 Documents)

- [`MILESTONE_AO1_WORKTREE_AUDIT.md`](v0.11.0-quality-release/MILESTONE_AO1_WORKTREE_AUDIT.md) — Audit of external unconfigured `isort` modifications and stub-test mutation discovery.
- [`MILESTONE_AO2_POST_RUFF_AUDIT.md`](v0.11.0-quality-release/MILESTONE_AO2_POST_RUFF_AUDIT.md) — Forensic post-mortem of unconfigured `ruff --fix --unsafe-fixes` regressions.
- [`MILESTONE_AO3_RECOVERY_PLAN.md`](v0.11.0-quality-release/MILESTONE_AO3_RECOVERY_PLAN.md) — File/hunk recovery plan restoring AO2 regressions while preserving AK–AN work.
- [`MILESTONE_AO4_INTEGRATION_READINESS.md`](v0.11.0-quality-release/MILESTONE_AO4_INTEGRATION_READINESS.md) — Verification of AO3 Option 1 recovery and 4-commit integration readiness.
- [`MILESTONE_AO5_RUFF_ISORT_POLICY.md`](v0.11.0-quality-release/MILESTONE_AO5_RUFF_ISORT_POLICY.md) — Initial `[tool.ruff]` and `[tool.isort]` policy configuration and B1–B6 roadmap.
- [`MILESTONE_AO6_STUB_TEST_ISOLATION.md`](v0.11.0-quality-release/MILESTONE_AO6_STUB_TEST_ISOLATION.md) — Temporary-directory isolation for `test_python_m_mlog_metadata_entrypoint`.
- [`MILESTONE_B1_IMPORT_ORDERING.md`](v0.11.0-quality-release/MILESTONE_B1_IMPORT_ORDERING.md) — Import ordering remediation (`I001` `170 -> 0`) and Ruff/`isort` fixed-point alignment.
- [`MILESTONE_B2_SAFE_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B2_SAFE_CLEANUP.md) — Safe unused/redefinition Ruff cleanup (`285` diagnostics resolved).
- [`MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md) — Manual safety/exception Ruff cleanup (`273` diagnostics resolved).
- [`MILESTONE_B3R_INDEPENDENT_REVIEW.md`](v0.11.0-quality-release/MILESTONE_B3R_INDEPENDENT_REVIEW.md) — Independent diff review of B3 and execution plan for B4.
- [`MILESTONE_B4_1_SAFE_MECHANICAL_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B4_1_SAFE_MECHANICAL_CLEANUP.md) — B4 Group 1 mechanical cleanup (`97/98` fixed; `PLR1716` deferred to B6).
- [`MILESTONE_B4_2_ANNOTATION_EXPORT_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B4_2_ANNOTATION_EXPORT_CLEANUP.md) — B4 Group 2 `UP037` quoted annotation and `RUF022` `__all__` ordering cleanup.
- [`MILESTONE_B4_3_MYPY_STUB_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B4_3_MYPY_STUB_CLEANUP.md) — B4 Group 3 mypy-sensitive and hand-maintained stub cleanup (`49/49`).
- [`MILESTONE_B4_4_MANUAL_CLEANUP.md`](v0.11.0-quality-release/MILESTONE_B4_4_MANUAL_CLEANUP.md) — B4 Group 4 manual cleanup (`290/290` resolved, `0` new `# noqa`).
- [`MILESTONE_B5_TYPING_MODERNIZATION.md`](v0.11.0-quality-release/MILESTONE_B5_TYPING_MODERNIZATION.md) — PEP 585 (`UP006`) and `collections.abc` (`UP035`) typing modernization (`4,327` diagnostics).
- [`MILESTONE_B6_CHAINED_COMPARISONS.md`](v0.11.0-quality-release/MILESTONE_B6_CHAINED_COMPARISONS.md) — Native chained comparisons (`a < b < c`) implementation achieving `0` Ruff errors.
- [`MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md`](v0.11.0-quality-release/MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md) — Volatile `@*` intermediate operand snapshotting fix (resolving B7-1).
- [`MILESTONE_B7_FINAL_AUDIT.md`](v0.11.0-quality-release/MILESTONE_B7_FINAL_AUDIT.md) — Independent pre-integration audit and caveat ledger (`C1`–`C10`).
- [`MILESTONE_B8_GIT_INTEGRATION_PLAN.md`](v0.11.0-quality-release/MILESTONE_B8_GIT_INTEGRATION_PLAN.md) — 244-file working-tree audit and 6-commit integration plan.
- [`MILESTONE_B9_GIT_INTEGRATION.md`](v0.11.0-quality-release/MILESTONE_B9_GIT_INTEGRATION.md) — Git integration (`C1`–`C6`), Python `>=3.11` policy migration, and Python `3.15` deferral.
- [`MILESTONE_B10_RELEASE_PREPARATION.md`](v0.11.0-quality-release/MILESTONE_B10_RELEASE_PREPARATION.md) — `v0.11.0` version bump, release notes, CI `lint` job, and pre-release validation.
- [`MILESTONE_B11_RELEASE_EXECUTION.md`](v0.11.0-quality-release/MILESTONE_B11_RELEASE_EXECUTION.md) — Official `v0.11.0` tag push, GitHub Release, OIDC PyPI Trusted Publishing, and artifact verification.

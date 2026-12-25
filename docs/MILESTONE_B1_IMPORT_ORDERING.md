# Milestone B1 — Controlled Import Ordering Remediation

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`
- **Scope**: Resolve all Ruff `I001` diagnostics and make `isort --check-only .` pass in small batches, preserving runtime behavior, public API, generated stubs, and `mlog/`/`src/` mirror parity.
- **Outcome**: **All 170 Ruff `I001` diagnostics (141 files) eliminated.** `isort --check-only .` exits `0` (12 skipped by existing exact exclusions). Total Ruff errors dropped exactly `5,598 -> 5,428` (`-170`), with no new non-`I001` diagnostics.

---

## 1. Baseline Verification (AO5 Contract)

Before any edit, repository state matched [`MILESTONE_AO5_RUFF_ISORT_POLICY.md`](MILESTONE_AO5_RUFF_ISORT_POLICY.md):

- `HEAD = b8b6b8a...`, branch `main`, upstream `origin/main`, ahead 4 commits.
- Pre-existing uncommitted AO5 working-tree files: `pyproject.toml`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`, and untracked `docs/MILESTONE_AO5_RUFF_ISORT_POLICY.md`.
- `ruff check . --statistics` -> exit `1`, **`5,598`** errors (`695` fixable, `4,240` unsafe fixes); `I001` = **`170`** diagnostics across **`141`** files.
- `isort --check-only .` -> exit `1`, **`141`** failing files, **`12`** skipped; exact `141/141` file-set parity with Ruff `I001`.
- Mirror audit: 50 shared `mlog/`/`src/` entries (`48` identical, `2` expected same-path differences); `mlog/__init__.py == src/mlog.py` byte-identical; generated `.pyi` hashes matched AO5.

### 1.1 Tool Configuration Alignment

While processing test batch 2, a genuine fixed-point mismatch was proven between Ruff `0.17.6` and `isort 9.0.2` under the AO5 config: for a module importing both plain and aliased names (for example `from mlog import (..., main as cli_main, validate_content, ...)`), `isort` split plain imports around the alias while Ruff `I001` merged them, so no file formatting satisfied both tools.

B1 therefore added the minimal symmetric alignment to `pyproject.toml`:

- `[tool.ruff.lint.isort]`: `combine-as-imports = true`
- `[tool.isort]`: `combine_as_imports = true`

No rules were ignored or suppressed. This alignment also made 4 baseline-failing files compliant without edits: `mlog/mindustry_validator.py`, `src/mindustry_validator.py`, `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi` (all hand-maintained or source files; no generated `.pyi`).

---

## 2. Before / After Diagnostics

| Check | AO5 Baseline | B1 Final | Delta |
| --- | ---: | ---: | ---: |
| `ruff check . --statistics` total | `5,598` (exit `1`) | **`5,428`** (exit `1`) | **`-170`** |
| Ruff safe fixable (`--fix`) | `695` | **`525`** | `-170` |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,240` | `4,240` | `0` |
| Ruff `I001` diagnostics | `170` | **`0`** | **`-170`** |
| Ruff `I001` affected files | `141` | **`0`** | **`-141`** |
| `isort --check-only .` failing files | `141` (exit `1`) | **`0`** (exit `0`) | **`-141`** |
| `isort --check-only .` skipped entries | `12` | `12` | `0` |
| `git diff --check` | clean | **clean (exit `0`)** | none |
| `mlog/__init__.py` vs `src/mlog.py` | byte-identical | **byte-identical** | unchanged |
| Generated `.pyi` files modified | — | **`0`** | none |

Remaining Ruff errors belong to deferred B2–B5 rule batches (`UP006`, `UP035`, `F401`, `RUF059`, `UP037`, `SIM102`, `BLE001`, etc.). Net change is exactly `-170`, matching removed `I001` diagnostics; unsafe-fix count is unchanged.

---

## 3. Reviewable Batches and Verification

Every batch was applied only to explicit file lists (never repository-wide `isort .`, never `ruff check . --fix`), followed by diff review, targeted tests, mirror parity, Ruff/isort checks, and `git diff --check`.

| Batch | Scope | Files | Post-Batch Ruff Total | Post-Batch `isort` Failing Files | Targeted Tests |
| --- | --- | ---: | ---: | ---: | --- |
| 0 — Baseline | AO5 verified | 0 | `5,598` | `141` | — |
| 1 — Root & examples | `compiler.py`, 4 `examples/compiler/*.py` | 5 | `5,593` | `136` | `4/4 OK` (`test_compiler_examples`) |
| 2 — Tests A | `tests/` sorted entries 0–26, plus `combine_as_imports` alignment | 27 | `5,558` | `105` | `143/143 OK` |
| 3 — Tests B | `tests/` sorted entries 27–53 | 27 | `5,528` | `78` | `169/169 OK` |
| 4 — Tests C | `tests/` sorted entries 54–79 | 26 | `5,496` | `52` (`I001`: 68 diags) | `184/184 OK` |
| 5 — Core mirrors & unique | 15 mirror pairs + `mlog/__main__.py` + `src/__init__.py` | 32 | `5,464` | `20` (`I001`: 36 diags) | `107/107 OK` |
| 6 — Decompiler mirrors | 9 decompiler mirror pairs | 18 | `5,432` | `2` entrypoint files | `98/98 OK` |
| 7 — Entrypoints | `mlog/__init__.py` + `src/mlog.py` together | 2 | **`5,428`** | **`0`** | `43/43 OK` |

Total B1-modified Python files: **`137`** (`80 tests`, `26 mlog`, `26 src`, `4 examples`, `1 root`). Four additional baseline `I001` files became compliant solely through the `combine_as_imports` alignment; no generated stub was touched.

---

## 4. Semantic Safety Review

- **Entrypoint ordering preserved:** `_cli_print = builtins.print` remains at line 11 in both `mlog/__init__.py` and `src/mlog.py`, before all relative imports and before `_rt_print as print` (now line 105). The post-assignment import block contains only imports; no executable statement was crossed. `__all__ = sorted(list(MLOG_EXPORTS))` remains after imports.
- **Late import blocks:** `mlog/optimizer.py`, `mlog/decompiler/dataflow.py`, `mlog/decompiler/semantics.py`, `mlog/decompiler/structured_ir.py`, and local function/method imports were only reordered within their existing contiguous import blocks; no import was moved across an executable statement or function definition.
- **Mirrored pairs:** All `mlog/` + `src/` source pairs were processed together in the same batch; final files remain byte-identical per pair.
- **No forbidden changes:** `AGENTS.md`, `../Mindustry`, and all generated `.pyi` stubs were untouched. No staging, commit, push, tag, release, or upload occurred.

---

## 5. Final Validation Results

Executed on 2026-12-25 at final B1 state:

- `ruff check . --statistics` -> exit `1`, **`5,428`** errors (`525` fixable, `4,240` unsafe fixes), **`I001` absent (`0`)**.
- `ruff check . --select I001` -> exit `0`, `All checks passed!`.
- `isort --check-only .` -> exit `0`, `Skipped 12 files`.
- `git diff --check` -> exit `0` (clean).
- Targeted import/API batches -> all passed (`4 + 143 + 169 + 184 + 107 + 98 + 43 = 748` targeted test executions, `0` failures/errors; includes `test_milestone_u_compat`, `test_public_api_contracts`, `test_decompiler_imports`, `test_content_*`, `test_milestone_*`, CLI/API suites).
- Full discovered suite via file-backed runner **excluding only** `tests/test_imports_and_stub.py` (AO6 live stub mutation): `2,192` tests run, **`2,190` passed**, `0` failures, `2` environment errors (both the same `multiprocessing` forkserver case `test_content_cache...test_multiprocess_concurrent_reads_writes_and_clear`; the test passes standalone `1/1 OK` in `8.455s`). No JVM test failures; JVM modules ran under the available `../Mindustry` checkout.
- `tests/test_imports_and_stub.py` (21 tests) intentionally **not run** due AO6 hazard (`python -m mlog.metadata` rewrites all 7 live generated `.pyi` files in-place); its imports were syntax-checked and its source was updated by B1 import sorting only.
- Python 3.9 syntax check: `ast.parse(..., feature_version=(3, 9))` over all `137` modified `.py` files -> `0` failures. `tests.test_milestone_u_compat` Python 3.9 annotation/packaging checks passed.
- Mirror parity: `only_mlog = [__init__.pyi, __main__.py, py.typed]`, `only_src = [mlog.pyi]`; shared `50` entries, `48` byte-identical, expected same-path differences only (`__init__.py`, `mlog.py`); `mlog/__init__.py == src/mlog.py` byte-identical (`True`).
- Generated stub SHA-256 hashes unchanged from AO5: `6840f6dd...` (`mlog.pyi`/`mlog/__init__.pyi`/`src/mlog.pyi`), `97a8471b...` (`mlog/mlog_registry.pyi`/`src/mlog_registry.pyi`), `46c8add4...` (`mlog/content/__init__.pyi`/`src/content/__init__.pyi`).
- `mypy` was not run for B1: no type annotations or runtime logic changed; import ordering only.

---

## 6. Remaining Risks

1. **Other Ruff rules remain (`5,428`)** for B2–B5; `ruff check .` still exits `1` by design. Do not wire CI blocking until B2–B5 remediation completes.
2. **Config alignment delta:** `combine_as_imports` was added to both Ruff and isort sections of `pyproject.toml`; future edits must keep both keys synchronized or Ruff `I001`/isort can diverge again.
3. **AO6 stub-mutation hazard:** `tests/test_imports_and_stub.py:520-530` still rewrites live generated `.pyi` stubs when run; isolate before wiring full suite/CI.
4. **Multiprocessing test flake in full discovery:** `test_content_cache` forkserver test errored only inside the large discovery run, passes standalone; likely environment/runtime resource issue, not import ordering, but should be tracked separately if CI reproduces.
5. **No semantic-change blockers encountered:** no import ordering required a runtime/API change.

---

## Appendix — Exact B1-Modified Python Files (137)

### Root (1)

```text
compiler.py
```

### Examples (4)

```text
examples/compiler/block_vs_variable.py
examples/compiler/reactor_safety.py
examples/compiler/special_constants.py
examples/compiler/unit_operations.py
```

### `mlog/` (26)

```text
mlog/__init__.py
mlog/__main__.py
mlog/comments.py
mlog/compiler.py
mlog/constants.py
mlog/content_analyzer.py
mlog/content_cache.py
mlog/content_dataflow.py
mlog/content_validator.py
mlog/decompiler/__init__.py
mlog/decompiler/dataflow.py
mlog/decompiler/errors.py
mlog/decompiler/expression.py
mlog/decompiler/function_analyzer.py
mlog/decompiler/naming.py
mlog/decompiler/semantics.py
mlog/decompiler/sourcemap.py
mlog/decompiler/structured_ir.py
mlog/emitter.py
mlog/errors.py
mlog/extract_content.py
mlog/ir.py
mlog/metadata.py
mlog/mindustry_discovery.py
mlog/optimizer.py
mlog/parser.py
```

### `src/` (26)

```text
src/__init__.py
src/comments.py
src/compiler.py
src/constants.py
src/content_analyzer.py
src/content_cache.py
src/content_dataflow.py
src/content_validator.py
src/decompiler/__init__.py
src/decompiler/dataflow.py
src/decompiler/errors.py
src/decompiler/expression.py
src/decompiler/function_analyzer.py
src/decompiler/naming.py
src/decompiler/semantics.py
src/decompiler/sourcemap.py
src/decompiler/structured_ir.py
src/emitter.py
src/errors.py
src/extract_content.py
src/ir.py
src/metadata.py
src/mindustry_discovery.py
src/mlog.py
src/optimizer.py
src/parser.py
```

### `tests/` (80)

```text
tests/_mypy_helper.py
tests/corpus/compiler_generated/sensor_monitoring.py
tests/corpus/mindustry_api/sensor_control_full.py
tests/execution_trace_harness.py
tests/test_block_array.py
tests/test_builtins_and_properties.py
tests/test_cli_functions.py
tests/test_compiler_examples.py
tests/test_constant_folding.py
tests/test_content_api.py
tests/test_content_cache.py
tests/test_content_dataflow.py
tests/test_content_explain.py
tests/test_content_validator.py
tests/test_control_namespace.py
tests/test_corpus_hardening.py
tests/test_decompiler_control_flow_realworld.py
tests/test_decompiler_dest_var_recovery.py
tests/test_decompiler_examples.py
tests/test_decompiler_full_coverage.py
tests/test_decompiler_imports.py
tests/test_decompiler_loops.py
tests/test_decompiler_temporaries.py
tests/test_decompiler_ucontrol_aliases.py
tests/test_draw_clear.py
tests/test_draw_namespace.py
tests/test_fstring_formatting.py
tests/test_imports_and_stub.py
tests/test_int_enum.py
tests/test_lattice_diagnostic_provenance.py
tests/test_local_array.py
tests/test_loop_jvm_differential.py
tests/test_memory_bank_header_protocol.py
tests/test_milestone_c_jvm.py
tests/test_milestone_f_frontend_perf.py
tests/test_milestone_g_dsl_symbols.py
tests/test_milestone_i_lexical_scope.py
tests/test_milestone_k_optimizer.py
tests/test_milestone_l_scope.py
tests/test_milestone_m_decompiler_fidelity.py
tests/test_milestone_m_jvm.py
tests/test_milestone_n_execution_fidelity.py
tests/test_milestone_n_jvm.py
tests/test_milestone_p_jvm.py
tests/test_milestone_p_roundtrip_audit.py
tests/test_milestone_r_jvm.py
tests/test_milestone_r_optimizer.py
tests/test_milestone_t_perf.py
tests/test_milestone_u_compat.py
tests/test_min_max_support.py
tests/test_noop.py
tests/test_op_namespace.py
tests/test_p1_ergonomics.py
tests/test_p2_ergonomics.py
tests/test_p3_ergonomics.py
tests/test_p4_remediation.py
tests/test_p5_remediation.py
tests/test_packaging_and_wheel.py
tests/test_phase1a.py
tests/test_phase1b.py
tests/test_phase1c.py
tests/test_phase1d.py
tests/test_phase1e.py
tests/test_phase1f.py
tests/test_phase2_control_flow.py
tests/test_phase2_golden.py
tests/test_phase2_semantics.py
tests/test_print_buffer_semantics.py
tests/test_public_api_contracts.py
tests/test_registry.py
tests/test_select_and_ternary.py
tests/test_semantic_argument_recovery.py
tests/test_tier4_audio_markers_and_final.py
tests/test_tier4_combat_spawning.py
tests/test_tier4_messaging_and_cutscene.py
tests/test_tier4_rules_and_queries.py
tests/test_tier4_weather_and_effects.py
tests/test_tier4_world_state.py
tests/test_unit_namespace.py
tests/test_vars_api.py
```

### Other B1-modified / added files

- `pyproject.toml` (added `combine-as-imports = true` to `[tool.ruff.lint.isort]` and `combine_as_imports = true` to `[tool.isort]` on top of AO5 policy).
- `docs/MILESTONE_B1_IMPORT_ORDERING.md` (new).
- `docs/HANDOFF.md` (updated to B1 handoff).
- `.agents/memory/handoff.md` (updated to B1 handoff).

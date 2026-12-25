# mlog-py 0.11.0 Release Notes

- **Version**: `0.11.0`
- **Previous Published Release**: `v0.10.0` (`1395571`, `2026-12-24`, live on GitHub Releases and PyPI)
- **Date**: `2026-12-25`
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Python Compatibility**: `requires-python = ">=3.11"` (officially supported and CI-verified on Python `3.11`–`3.14`; Python `3.9` and `3.10` dropped; Python `3.15` deferred/unsupported pending full toolchain and build-backend verification)
- **Runtime Dependencies**: None (pure Python standard library)
- **Default Optimizer Behavior**: `optimize=False` (unchanged)

---

## Highlights

`mlog-py 0.11.0` raises the minimum Python version to `>=3.11`, adds native chained-comparison compilation with volatile operand snapshotting, completes repository-wide Ruff and `isort` zero-error remediation across all runtime/test/tool/example files, isolates stub-generation tests, and adds automated Mindustry `v160.7` JVM CI alongside an isolated non-blocking `v160.9` experimental workflow:

1. **Python `>=3.11` Support Policy**: Official matrix restricted to Python `3.11`–`3.14`, dropping legacy `<3.11` runtime workarounds and adopting native `sys.stdlib_module_names`, `typing.Self`, and `collections.abc.Callable`.
2. **Native Chained Comparisons (`a < b < c`)**: Arbitrary-length comparison chains compile with left-to-right, at-most-once, short-circuit, mutation-safe evaluation, volatile `@*` intermediate operand snapshotting, and strict `is`/`is not` (`strictEqual`) semantics.
3. **Zero-Error Ruff & `isort` Policy + CI Integration**: Complete AO5–B5 cleanup reduced Ruff diagnostics from `5,598` to `0` and `isort` failures from `141` to `0`, wired into `.github/workflows/ci.yml` via a dedicated `lint` job.
4. **Isolated Stub-Generation Tests (AO6)**: `test_python_m_mlog_metadata_entrypoint` runs inside a temporary directory so the `7` live generated `.pyi` stubs are never overwritten during tests.
5. **Mindustry Baseline CI & Experimental `v160.9` Workflow (ADR-006)**: Required `jvm-v160-7` CI job (`735/735` tests on real Mindustry `v160.7` engine) plus isolated manual/weekly `mindustry-v160-9.yml` verification workflow.

---

## What Changed Since `v0.10.0`

### 1. Native Chained Comparisons (`78c71b2`, Milestones B6 & B6.1)

- Compiles `ast.Compare` nodes with `len(ops) >= 2` in both condition and value contexts (`if a < b < c:`, `while 0 < x < n:`, `r = a < b < c`, ternaries, negated chains, and aliased assignments such as `a = a < b < c`).
- **Evaluation guarantees**:
  - Left-to-right, at-most-once operand evaluation with immediate short-circuiting on the first false link.
  - Mutation-safe snapshotting before evaluating operands containing `ast.Call`.
  - **Volatile `@*` intermediate operand snapshotting (B6.1 / B7-1 fix)**: Any intermediate operand starting with `@` (including all `Vars.*` tokens and `raw("@...")`) is snapshotted once into a fresh `__tmpN` register before its first comparison use and reused across both adjacent links under both `optimize=False` and `optimize=True` (verified with Mindustry `v160.7` JVM `@counter` double-read tests).
  - Strict `is` / `is not` semantics preserved on every link via `strictEqual` + skip-jump inversion (avoiding Mindustry's `0 not null` quirk).
  - Unsupported membership operators (`in`, `not in`) remain rejected with `CompileError`.
  - Binary comparison (`len(ops) == 1`) codegen is unchanged.
- Updated `tests/corpus/control_flow/short_circuit_ladder.py` to `(a < b < c)`, eliminating the final Ruff `PLR1716` diagnostic.

### 2. Python `>=3.11` Support Policy (`f72f094`, `de0be2d`, `3e09e67`, Milestone B9)

- Raised `requires-python` from `>=3.9` to `>=3.11` in `pyproject.toml`.
- Restricted PyPI classifiers and `.github/workflows/ci.yml` matrix to Python `3.11`, `3.12`, `3.13`, and `3.14`.
- **Removed `<3.11` workarounds** (byte-identical across `mlog/` and `src/`):
  - `_SLOTS_KWARGS` helper in `errors.py`, `ir.py`, and `optimizer.py` (unconditional `slots=True`).
  - `hasattr(ast, "Match"|"TryStar")` guards in `parser.py`, `decompiler/dsl_symbols.py`, and `content_dataflow.py`.
  - `hasattr(ast, "unparse")` guards in `content_analyzer.py` and `content_dataflow.py`.
  - `_discover_stdlib_modules_from_filesystem()` fallback in `content_dataflow.py` (now uses native `sys.stdlib_module_names` directly).
- Adopted `typing.Self` for `_CrossProcessLock.__enter__`, migrated `typing.Callable` imports to `collections.abc.Callable` (`UP035`), declared narrowed `mod_sdata3: _LocalModuleStaticData`, and added a sound `if node.value is not None:` guard on `ast.DictComp.value` in `content_dataflow.py`.
- Python `3.15` is **deferred / unsupported** pending full toolchain and build-backend verification.

### 3. Ruff, `isort` & PEP 585 Typing Cleanup (Milestones AO5, B1–B5, B10)

- Configured `[tool.ruff]` (`target-version = "py311"`, `line-length = 88`, exact default rule set with only `UP007` and `UP045` deferred) and `[tool.isort]` (`profile = "black"`, `py_version = 311`, `combine-as-imports = true`) in `pyproject.toml` (`9024c39`).
- Eliminated all `5,598` post-policy Ruff diagnostics and all `141` `isort` failures (`0e70f01`, `874d420`, `78c71b2`) without changing runtime behavior, mirror parity (`48/50`), public API (`150` sorted symbols), or generated `.pyi` stubs (`7/7`).
- Added `ruff>=0.17.6,<0.18` and `isort>=9.0.2,<10` to `requirements-dev.txt` and added a dedicated `lint` job running `ruff check .` and `isort --check-only .` in `.github/workflows/ci.yml`.
- Hand-maintained typing stubs (`mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`) remain linted and checked.

### 4. Isolated Generated Stub Test (`64c9eeb`, Milestone AO6)

- Isolated `test_python_m_mlog_metadata_entrypoint` in `tests/test_imports_and_stub.py` to execute `python -m mlog.metadata` inside a unique `tempfile.TemporaryDirectory` with `PYTHONPATH=root_dir`.
- Verifies all `7` generated `.pyi` stubs and LF-exact outputs inside the temp directory without overwriting live repository files.

### 5. Mindustry Baseline CI & Experimental `v160.9` Workflow (`9adc855`, `ed475b8`, `f3218e0`, `a15ffb7`, ADR-006)

- Codified Mindustry `v160.7` as the default semantic baseline in `docs/adr/0006-mindustry-baseline-policy.md`.
- Added required `jvm-v160-7` job (Python `3.13`, JDK `21`, exact `archash=7445105cd2`, `lz4-java:1.10.2`) to `.github/workflows/ci.yml`.
- Added isolated, non-blocking `.github/workflows/mindustry-v160-9.yml` (`workflow_dispatch` and weekly Monday `06:00 UTC` schedule; never triggers on push/PR).
- Fixed `${{ runner.temp }}` job-level `env:` parse error in both workflows by moving path exports into a `$GITHUB_ENV` step (`a15ffb7`).
- Added `UnitAssembler` `@config` differential harness and discovery hardening (`mlog/mindustry_discovery.py`, `tools/harness/MindustryHarness.java`, `tests/test_harness_classpath.py`, `tests/test_milestone_al_jvm.py`).

---

## Compatibility & Migration Notes

- **Breaking Requirement Change — Python `3.9` and `3.10` Dropped**: `mlog-py 0.11.0` requires **Python `>=3.11`**. Users on Python `3.9` or `3.10` should stay on `mlog-py==0.10.0`.
- **Supported & CI-Verified Matrix**: Python `3.11`, `3.12`, `3.13`, and `3.14` (plus required Mindustry `v160.7` JVM verification on Python `3.13` / JDK `21`).
- **Python `3.15`**: Deferred / unsupported until the complete toolchain and build backend are verified.
- **Unchanged Contracts**:
  - Zero runtime dependencies (`Requires-Dist: None`).
  - `compile_py(..., optimize=False)` remains the default.
  - `decompile(..., content_aware=False)` remains the default.
  - Public API (`mlog.__all__`): `150` sorted symbols unchanged.
  - All `7` generated `.pyi` stubs unchanged and excluded from Ruff/`isort` (SSOT: `python -m mlog.metadata`).
  - Mindustry `v160.7` semantic baseline unchanged.

---

## Known Limitations

- Python `3.15` is deferred/unsupported pending full toolchain and build-backend verification.
- Ruff `UP007` (`224` sites) and `UP045` (`1,326` sites) remain ignored in `pyproject.toml` for a separate pure-style PEP 604 follow-up.
- Experimental `.github/workflows/mindustry-v160-9.yml` is active and ready for manual `workflow_dispatch`, but has not yet been dispatched end-to-end.
- Pre-existing minor items remain unchanged: latent `B017` `message`/`cutscene` cases, historical doc citation drift, `typing.*` in `metadata.py` stub templates, `in`/`not in` rejected with `CompileError`, `0 / 0 -> null` on Mindustry `v160.7`, and minor `mlog.beta.__init__.pyi` `Array` factory typing edge cases.
- `twine` and `check-wheel-contents` are executed in `.github/workflows/publish.yml` during GitHub Release publication (not installed in local Termux).

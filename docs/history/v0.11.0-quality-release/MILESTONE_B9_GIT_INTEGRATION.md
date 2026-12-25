# Milestone B9 — Controlled Git Integration, Push, CI Fixes & Python >=3.11 Policy Migration

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Branch**: `main...origin/main` (synced)
- **Previous `origin/main` / Tag `v0.10.0`**: `139557110b96a002f765162768c19963ac8ad685`
- **Final Pushed `HEAD` / `origin/main`**: `3e09e678ccc5c378112cdf8a6ab6a728c812d46a` (`3e09e67`)
- **Mindustry Baseline (Unchanged)**: `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, `archash=7445105cd2`, `lz4-java:1.10.2`)
- **Support Policy**: **`requires-python = ">=3.11"`** (supported and CI-verified on Python `3.11`–`3.14`; Python `3.9` and `3.10` dropped; Python `3.15` deferred/unsupported)
- **Final Verdict**: **`PASS — COMMITTED, PUSHED, REMOTE CI GREEN`**

*(Note: This report and the two updated handoff files are left uncommitted in the working tree for review, matching B8 hygiene. No release, tag, version bump, or PyPI upload was performed.)*

---

## 1. Existing Four Commits Preserved Verbatim

All four pre-existing local commits remain untouched, unamended, and in their original order:

| # | Short SHA | Full SHA | Subject |
| --- | --- | --- | --- |
| 1 | `9adc855` | `9adc855cdfe766ef2895d75ac6feae30e28d3985` | `feat(discovery): verify UnitAssembler classes and distinguish Arc Gradle caches` |
| 2 | `ed475b8` | `ed475b8e64811f9c12912bccda634dc93532d2ea` | `test(jvm): add UnitAssembler @config differential harness and AL test` |
| 3 | `f3218e0` | `f3218e024a6ccac35340e6b8fb1c8c0116eecb10` | `ci: add required v160.7 JVM job and isolated v160.9 workflow (Option B)` |
| 4 | `b8b6b8a` | `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` | `docs: record ADR-006, AK-AN reports, AO1-AO4 audits, and handoffs` |

---

## 2. Six Planned Integration Commits (`C1`–`C6`)

Executed strictly in B8 §3.3 order with exact hunk-split staging via `git apply --cached` (never `git add -A`) and validated at every boundary:

| Commit | Short SHA | Full SHA | Subject | Stat & Scope |
| --- | --- | --- | --- | --- |
| `C1` | `9024c39` | `9024c3941c3f0ad349a69dd2a93e0153763f939c` | `chore(lint): configure Ruff and isort policy for Python 3.9+` | `1` file (`+78`): `pyproject.toml`. `tomllib.load` OK, `test_milestone_u_compat` + `test_public_api_contracts` `26/26 OK`. |
| `C2` | `64c9eeb` | `64c9eeb609cac0c7672c041a6f024253262ba21d` | `test(stubs): isolate python -m mlog.metadata stub generation test` | `1` hunk-split file (`+52/-8`): AO6 hunk of `tests/test_imports_and_stub.py` only (excluded B1–B4.1 lines `1-515`). `21/21 OK`, `7/7` stubs unchanged, `TEMP_LEAKS=0`. |
| `C3` | `0e70f01` | `0e70f0153242b47575bc91f12458c4a0e2aef4b7` | `refactor(runtime): apply B1-B5 lint, safety, and PEP 585 typing cleanup` | `95` files (`+4,623/-4,481`): `93` full runtime/hand-stub files + `34` non-B6/B6.1 hunks each of `mlog/compiler.py` and `src/compiler.py` (zero B6/B6.1 markers; mirror-identical). Exported index tree: Ruff `0`, `isort` `0`, `95/95` Py3.9 AST, mirror `48/50`, API `150`, stubs `7/7`, `mypy` hand-stubs `0` errors, fast tests `1,477/1,486` (`9` JVM skips). |
| `C4` | `874d420` | `874d4203ff5196b5894cc87fa507c486d778655c` | `refactor(tests): apply B1-B5 lint, safety, and typing cleanup to tests, tools, and examples` | `129` files (`+941/-1,024`, `3` modes `100644 => 100755`): `127` full + `tests/test_imports_and_stub.py` remaining hunks + `run_tests.py` (`100755` + `removeprefix` hunk only; excluded `test_chained_comparisons_jvm`, `short_circuit_ladder.py`, and both B6 test files). Exported index tree: Ruff `1` (exact expected `PLR1716` in `short_circuit_ladder.py:6`), `isort` `0`, `129/129` Py3.9 AST, fast tests `1,477/1,486` (`9` JVM skips). |
| `C5` | `78c71b2` | `78c71b280eb2b2e0aff4f034a4c88e9d28c16481` | `feat(compiler): support native chained comparisons with volatile operand snapshotting` | `6` files (`+1,402/-409`): `mlog/compiler.py` & `src/compiler.py` (exact `3` B6/B6.1 hunks, byte-identical), `run_tests.py` (`test_chained_comparisons_jvm`), `tests/corpus/control_flow/short_circuit_ladder.py`, `tests/test_chained_comparisons.py`, `tests/test_chained_comparisons_jvm.py`. Ruff `0`, `isort` `0`, Py3.9 AST `6/6`, `mypy` `740` (`370` each compiler, `0` other `4`), focused `22/22 OK`, full suite **`2,235/2,235 PASSED`** (`0` skipped, `231.499s`), API `150`, mirror `48/50`, stubs `7/7`, `TEMP_LEAKS=0`. |
| `C6` | `8e1ef77` | `8e1ef770d04a4c9192b573ec8a1c0d319bbf6116` | `docs: record AO5-B8 milestone reports and update handoffs` | `17` files (`+3,236/-68`): `2` handoffs + `15` AO5–B8 milestone reports. `tests.test_agent_memory` `6/6 OK`. Post-C6 working tree clean, `0` staged. |

Initial push: `git push origin main` -> `1395571..8e1ef77 main -> main`.

---

## 3. Forward Follow-Up Commits (Remote CI Fixes & Python `>=3.11` Support Policy)

All follow-up commits were added strictly forward (no amend/rebase/force-push):

| Short SHA | Full SHA | Subject | Why & Summary |
| --- | --- | --- | --- |
| `a15ffb7` | `a15ffb7566c323b556ed2903f2e5037ea96017c9` | `fix(ci): move runner.temp paths from job env to GITHUB_ENV` | Commit `f3218e0` referenced `${{ runner.temp }}` inside `jobs.<job_id>.env` (disallowed at job level), causing GitHub Actions parse failures on runs `51763377968` (`ci.yml`) and `51763379452` (`mindustry-v160-9.yml`). Moved the `7` path vars into a `Configure isolated Mindustry v160.{7,9} paths` step writing `$RUNNER_TEMP/...` to `$GITHUB_ENV`. |
| `f72f094` | `f72f09476e52115ce17a3e74efb037f03212b6af` | `feat(policy): raise minimum Python version to 3.11 and update CI matrix to 3.11-3.15` | Per user direction after Python `3.9` failed `7` mypy tests (`mod_sdata3` narrowing under legacy `mypy 1.19.x` on run `51763614767`): raised `requires-python` to `>=3.11`, Ruff `target-version = "py311"` (dropped `PYI034` & `FA100` ignores; kept `UP007`/`UP045` deferred), `isort` `py_version = 311`, removed proven-unnecessary `<3.11` code (`_SLOTS_KWARGS`, `hasattr(ast, "Match"\|"TryStar"\|"unparse")`, filesystem stdlib fallback in favor of native `sys.stdlib_module_names`), adopted `typing.Self` for `_CrossProcessLock.__enter__`, migrated `typing.Callable` -> `collections.abc.Callable` (`UP035`), declared narrowed `mod_sdata3: _LocalModuleStaticData = _raw_sdata3`, updated tests/docs (`40` files, `+145/-588`). Full local suite **`2,233/2,233 PASSED`** (`0` skipped, `224.14s`). |
| `de0be2d` | `de0be2de15882c53986e6007f62260437bbbd668` | `fix(typing): guard DictComp.value for Python 3.15 AST` | Guarded `if node.value is not None:` at `mlog/content_dataflow.py:4769` / `src/content_dataflow.py:4769` after Python `3.15.3` CI (run `51765132433`) caught `ast.DictComp.value: expr | None` (PEP 798). Sound and harmless on Python `3.11`–`3.14`. |
| `3e09e67` | `3e09e678ccc5c378112cdf8a6ab6a728c812d46a` | `chore(policy): defer Python 3.15 and restrict support matrix to 3.11-3.14` | Per final user policy directive: removed Python `3.15` from `pyproject.toml` classifiers, `.github/workflows/ci.yml` matrix, `requirements-dev.txt`, `README.md`, `CHANGELOG.md`, and `tests/test_milestone_u_compat.py` (now asserts `3.15` is absent and `3.11`–`3.14` are present). Documented Python `3.15` as deferred/unsupported pending full toolchain and build-backend verification. |

---

## 4. Python Support Policy Audit Summary (`>=3.11`)

- **Active declarations updated**: `pyproject.toml` (`requires-python = ">=3.11"`, classifiers `3.11`–`3.14`, `target-version = "py311"`, `py_version = 311`, dropped `PYI034` & `FA100`), `.github/workflows/ci.yml` (`3.11`–`3.14` matrix + `jvm-v160-7`), `requirements-dev.txt`, `README.md`, `CHANGELOG.md` (`[Unreleased]`).
- **Removed `<3.11` workarounds (mirror-identical)**: `_SLOTS_KWARGS` (`errors.py`, `ir.py`, `optimizer.py`), `hasattr(ast, "Match"|"TryStar")` (`parser.py`, `decompiler/dsl_symbols.py`, `content_dataflow.py`), `hasattr(ast, "unparse")` (`content_analyzer.py`, `content_dataflow.py`), `_discover_stdlib_modules_from_filesystem()` + `_discover_stdlib_modules()` (`content_dataflow.py` -> direct `sys.stdlib_module_names`).
- **Retained intentionally**:
  - `typing_extensions` string literals in `mlog/content_dataflow.py:2381,2494` (detect user code imports; NOT a runtime dependency).
  - `if sys.version_info >= (3, 12):` in `tests/test_milestone_g_frontend.py:46` (PEP 695 test; still needed on Python `3.11`).
  - `tests/_mypy_helper.py` dynamic `--no-native-parser` probe (needed for uncompiled Termux `mypy 2.4.1`).
  - `UP007` (`224` sites) and `UP045` (`1,326` sites) Ruff ignores (deferred pure-style PEP 604 migration).
  - `if node.value is not None:` guard on `ast.DictComp.value` (`de0be2d`, sound on `3.11`–`3.14`).
- **Tests updated**: `tests/test_milestone_u_compat.py` (renamed to `TestMilestoneUStubAndPython311Compatibility`, removed obsolete `test_no_pep604_runtime_annotations_without_future_annotations` and `test_no_unconditional_dataclass_slots_kwarg`, added policy assertions), `tests/test_public_api_contracts.py` (updated to `TestPython311AstCompatibility` guarding Python `3.12+` `ast.TypeAlias`), `tests/test_cross_module_interprocedural.py` (replaced synthetic `python3.9` fixture with direct `sys.stdlib_module_names` check), `tests/test_lattice_diagnostic_provenance.py`, `tests/test_milestone_f_frontend_perf.py`, `tests/test_milestone_j_lowering.py`, `tests/test_milestone_t_perf.py`.
- **Historical docs preserved verbatim**: `38` `docs/MILESTONE_*.md` reports, `docs/RELEASE_NOTES_0.10.0.md`, `docs/release-readiness-0.9.0.md`, `docs/adr/0006-mindustry-baseline-policy.md`, `docs/COMPILER_PERFORMANCE_AUDIT.md`, and `[0.10.0]` in `CHANGELOG.md`.
- **Python `3.15` status**: **Deferred / unsupported / unverified** as an official support target until the complete development toolchain, build backend, and relevant dependencies demonstrate compatibility.

---

## 5. Remote GitHub Actions CI History

| Run ID | Commit | Trigger | Conclusion | Summary |
| --- | --- | --- | :---: | --- |
| `51763377968` | `8e1ef77` | `push` | `failure` | Workflow parse error (`${{ runner.temp }}` in job-level `env:`) in `ci.yml`. Fixed in `a15ffb7`. |
| `51763379452` | `8e1ef77` | `push` | `failure` | Same workflow parse error in `mindustry-v160-9.yml`. Fixed in `a15ffb7`; no longer triggers on push. |
| `51763614767` | `a15ffb7` | `push` | `failure` | `jvm-v160-7` **PASS** (`735/735`, `8.25s`, cold Gradle compile `1m46s`); Python `3.10`–`3.14` **PASS**; Python `3.9` failed `7` mypy tests (`mod_sdata3`). Triggered `>=3.11` migration (`f72f094`). |
| `51765132433` | `f72f094` | `push` | `failure` | `jvm-v160-7` **PASS** (`29s` warm cache); Python `3.11`–`3.14` **PASS**; Python `3.15.3` failed `1/1498` (`ast.DictComp.value` `expr \| None`). Fixed in `de0be2d`. |
| `51765501115` | `de0be2d` | `push` | `success` | `6/6` jobs green (informational only; `3.15` subsequently removed from matrix per policy). |
| **`51765670974`** | **`3e09e67`** | `push` | **`success`** | **Final official CI run — `5/5` jobs GREEN!** |

### Final CI Run `51765670974` (`3e09e678ccc5c378112cdf8a6ab6a728c812d46a`)

| Job | Job ID | Runtime | Duration | Result |
| --- | --- | --- | ---: | --- |
| `Mindustry v160.7 JVM (Python 3.13, JDK 21)` | `160030906594` | Python `3.13.18`, JDK `21`, `9` Arc JARs (`7445105cd2`) | `30s` | **PASS** — `735/735 passed, 0 skipped, 0 failures, 0 errors` (`6.48s`) |
| `Python 3.11 (ubuntu-latest)` | `160030906949` | Python `3.11.18` | `53s` | **PASS** — `1488/1498 passed` (`10` env skips, `0` failures); wheel & sdist clean-install `OK: 0.10.0 3.11.18` |
| `Python 3.12 (ubuntu-latest)` | `160030906856` | Python `3.12.16` | `46s` | **PASS** — `1488/1498 passed` (`10` env skips, `0` failures); wheel & sdist clean-install `OK: 0.10.0 3.12.16` |
| `Python 3.13 (ubuntu-latest)` | `160030906958` | Python `3.13.18` | `48s` | **PASS** — `1488/1498 passed` (`10` env skips, `0` failures); wheel & sdist clean-install `OK: 0.10.0 3.13.18` |
| `Python 3.14 (ubuntu-latest)` | `160030906835` | Python `3.14.11` | `47s` | **PASS** — `1488/1498 passed` (`10` env skips, `0` failures); wheel & sdist clean-install `OK: 0.10.0 3.14.11` |

`mindustry-v160-9.yml`: valid schema, not triggered on `push` (runs on `workflow_dispatch` / weekly Monday `06:00 UTC` schedule per ADR-006).

---

## 6. Final Local Validation Snapshot

| Check | Result |
| --- | --- |
| `ruff check .` (`target-version = "py311"`, `PYI034` & `FA100` removed) | exit `0` — **`All checks passed!`** |
| `isort --check-only .` (`py_version = 311`) | exit `0` — **`Skipped 12 files`** |
| `git diff --check` | exit `0` (clean) |
| Full test suite (`env -u PYTHONPATH python run_tests.py --all`, on `f72f094`) | **`2,233/2,233 PASSED`** (`0` skipped, `0` failures, `0` errors, `224.14s`) |
| `tests.test_content_dataflow` (after `de0be2d`) | **`11/11 OK`** (`2.586s`), `mypy` **`0` errors** (`mlog/` & `src/`) |
| `tests.test_milestone_u_compat` (on `3e09e67`) | **`10/10 OK`** (`1.063s`) |
| Package build & wheel metadata (on `3e09e67`) | **`mlog-py 0.10.0`**, `Requires-Python: >=3.11`, `Requires-Dist: None`, classifiers `3.11`–`3.14` only, zero `src/` |
| Python `3.11` AST (`35/35` modified `.py` files in `f72f094`) | **`35/35 OK`** |
| Mirror parity (`mlog/` vs `src/`) | `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `mlog/__init__.py == src/mlog.py: True` |
| Public API consistency | **`150`** sorted symbols, version **`0.10.0`** |
| Generated `.pyi` stubs (`7/7`) | All unchanged (SHA-256, byte size, `st_mtime_ns`) |
| AO6 temp-dir leaks | **`TEMP_LEAKS=0`** |
| Protected scope (`AGENTS.md`, `../Mindustry`) | **`0`** diff / clean |

---

## 7. Remaining Limitations & Recommended Next Milestone

- **Open / deferred items (unchanged or out of B9 scope)**:
  - Python `3.15` remains **deferred / unsupported** pending full toolchain and build-backend verification.
  - Ruff `UP007` (`224` sites) and `UP045` (`1,326` sites) remain ignored in `pyproject.toml` for a separate typing-style follow-up.
  - `ruff check .` and `isort --check-only .` are not yet wired into `.github/workflows/ci.yml` / `requirements-dev.txt`.
  - Pre-existing minor items from B7/B8 remain untouched (latent `B017` `message`/`cutscene` cases, historical doc citation drift, `typing.*` in `metadata.py` stub templates, `in`/`not in` rejected with `CompileError`, `0 / 0 -> null` on `v160.7`).
  - `mindustry-v160-9.yml` has not yet been manually dispatched end-to-end.
  - Local Termux runs Python `3.14.10` with uncompiled `mypy 2.4.1` (`--no-native-parser`).
- **Recommended next milestone — `v0.11.0` Release Preparation**:
  1. Commit/review this B9 report and updated handoffs (`docs/MILESTONE_B9_GIT_INTEGRATION.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`).
  2. Bump version from already-published `0.10.0` to **`0.11.0`** (`pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, `tests/test_packaging_and_wheel.py`), finalize `CHANGELOG.md` `[0.11.0]`, create `docs/RELEASE_NOTES_0.11.0.md`, and update `README.md` CI badge link to `51765670974` + chained-comparison overview.
  3. Optionally add `ruff` / `isort` steps to `ci.yml` and trigger `mindustry-v160-9.yml` via `workflow_dispatch`.
  4. Remove stale gitignored `dist/mlog_py-0.8.0-py3-none-any.whl` before any local build, then tag and publish `v0.11.0` when authorized.

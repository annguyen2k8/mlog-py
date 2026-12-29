# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: ready-for-review
- **Goal**: Complete pre-release audit, documentation audit, and `v0.12.0` release preparation on local `main` (Mindustry `v160.9` baseline), ready for user confirmation to push, tag `v0.12.0`, and publish GitHub Release / PyPI.

## Done

- **Phase 2A.1 (`6ef8b8a` -> merge `be28ea0`)**: Modularized `mlog/compiler.py` (`7,784` -> `2,971` LOC) into 4 internal modules (`_compiler_constfold.py`, `_compiler_arrays.py`, `_compiler_namespaces.py`, `_compiler_intrinsics.py`), mirrored in `src/` + `src/__init__.py` (`_SUBMODULES`). `144/144` byte-identical MLOG hashes across 20 benchmarks + 32 corpus files.
- **Phase 3A+3B (`d09d6ab` -> merge `79fe72d`)**: CFG-based function return reachability (`_ir_range_always_terminates`), opt-in `CompileError.format_snippet()`, `message()` keyword argument parity & `**kwargs` rejection, and `mlog/beta/__init__.pyi` overload tightening.
- **Phase 3C+3D (`d1bab95` -> merge `3d4904e`)**: Opt-in `UnreachableCodeEliminationPass` under `-O`, non-fatal 64-byte UTF-8 LogicBlock link-name warnings, and CLI `--stats`, `--show-source`, `--watch` / `--watch-interval`.
- **Mindustry `v160.9` Promotion (`c6d2b11` -> merge `fd8292b`)**: Regenerated `mlog/content/data.py` & `src/content/data.py` from `Anuken/Mindustry@v160.9` (`160c0494`), promoted CI JVM job to `jvm-v160-9`, added `.github/workflows/mindustry-upstream-latest.yml`, and updated `docs/adr/0006-mindustry-baseline-policy.md`.
- **Pre-release `v0.12.0` audit & docs cleanup**:
  - Fixed critical unescaped backtick command substitution in `.github/workflows/mindustry-upstream-latest.yml`.
  - Hardened `_detect_discovered_mindustry_version()` in `tests/test_milestone_al_jvm.py` (checkout validation, `OSError` guard, SHA fallback).
  - Bumped version `0.11.0` -> `0.12.0` in `pyproject.toml`, `mlog/__init__.py`, and `src/mlog.py`.
  - Added `CHANGELOG.md` `[0.12.0]` section and `docs/RELEASE_NOTES_0.12.0.md`; updated `README.md`, `SKILL.md`, `docs/mindustry-updates.md`, `docs/mlog-command-coverage.md`, `docs/adr/README.md`, `docs/adr/0006-mindustry-baseline-policy.md`, `.agents/memory/context.md`, and module docstrings (`mlog/extract_content.py`, `mlog/content/__init__.py`, `tests/test_content_api.py`, `run_tests.py` + `src/` mirrors) to reflect `v160.9` and `v0.12.0`.
- Protected boundaries preserved: `AGENTS.md` (`0` diff), `../Mindustry` untouched at `v160.7`, `optimize=False` default intact, all commits local-only (not pushed).

## Next

1. On user confirmation: `git push origin main` and verify remote GitHub Actions (`CI` including `jvm-v160-9`, plus `mindustry-upstream-latest.yml`).
2. Create annotated tag `v0.12.0`, push tag, and publish GitHub Release using `docs/RELEASE_NOTES_0.12.0.md` (triggering `.github/workflows/publish.yml` OIDC publish to PyPI).
3. Post-`v0.12.0` engineering wave: Phase 2A.2 (`content_dataflow.py`), Phase 2A.3 (`structurer.py`), Phase 2B (`mypy` CI gate), and Phase 2C (`sync_src_mirror.py` + PEP 604).

## Blocked

- none.

## Verification

- `ruff check .`: `All checks passed!` (exit `0`); `isort --check-only .`: `Skipped 12 files` (exit `0`).
- Workflow bash syntax (`bash -n`): `ci.yml` (`12` blocks), `mindustry-upstream-latest.yml` (`1` block), `publish.yml` (`4` blocks) — all OK.
- Markdown audit (`25` `.md` files): `0` trailing whitespace, `0` unclosed code fences, `0` broken local links.
- Isolated `0.12.0` wheel & sdist build + clean-venv smoke test: `mlog_py-0.12.0-py3-none-any.whl` (`63` entries, `0 src/`, `0` deps), `mlog_py-0.12.0.tar.gz` (`225` entries, `0 src/`), `mlog.__version__ == "0.12.0"`, `MINDUSTRY_VERSION == "v160.9"`.
- `python3 run_tests.py --fast -v` + `tools/verify_ci_fast_hygiene.py`: **`1,605/1,605` passed** (`5/5` mirror parity, `0` skipped, `0` failures, `0` errors, `300.75s`, exit `0`).
- `python3 tools/build_harness.py -o "$TMP" --test`: zero `javac` warnings, sanity test passed (exit `0`).
- `python3 run_tests.py --jvm`: **`751/751` passed** (`0` skipped, `0` failures, `0` errors, `45.31s`, exit `0`).
- **Combined full suite**: **`2,356/2,356` PASSED** (`0` skips, `0` failures, `0` errors).

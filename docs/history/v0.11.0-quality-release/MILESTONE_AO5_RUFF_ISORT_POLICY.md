# Milestone AO5 — Ruff and isort Policy & Zero-Error Roadmap

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (4 local AO4 integration commits on top of `1395571` / `v0.10.0`)
- **Python Support**: `requires-python = ">=3.9"` (CI matrix 3.9–3.14; zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`
- **Scope**: Configuration-only linting policy milestone. No runtime behavior, public API, generated `.pyi` stub, or mass autofix changes were made.
- **Outcome**: Reproducible `[tool.ruff]` and `[tool.isort]` contract added to [`pyproject.toml`](../../../pyproject.toml). Exact `141/141` parity verified between Ruff `I001` and `isort --check-only .`. Remaining violations are cataloged honestly without artificial suppression.

---

## 1. Executive Summary

| Metric | Baseline (Unconfigured) | Post-Policy (`pyproject.toml`) | Delta |
| --- | ---: | ---: | ---: |
| `ruff check . --statistics` total | **`8,537`** (exit `1`) | **`5,598`** (exit `1`) | **`-2,939`** |
| Ruff safe auto-fixable (`--fix`) | `1,075` | `695` | `-380` |
| Ruff unsafe fixes (`--unsafe-fixes`) | `6,400` | `4,240` | `-2,160` |
| `ruff check .` excluding `UP006`/`UP035` | `2,023` *(excl. `UP006`/`007`/`045`/`FA100`/`UP035`)* | **`1,267`** | `-756` |
| `isort --check-only .` failing files | **`213`** (exit `1`) | **`141`** (exit `1`) | **`-72`** |
| `isort` skipped entries | `4` (default dirs) | `12` (`4` dirs + `7` gen `.pyi` + `1` UTF-16 fixture) | `+8` |
| Ruff `I001` ↔ `isort` file-set parity | Unaligned (`148` vs `213`) | **`141` vs `141` (`0` differences)** | Exact match |
| `mlog/` vs `src/` Ruff diagnostic symmetry | `3,722` vs `3,721` | **`2,420` vs `2,420`** | Exact symmetry |
| Generated `.pyi` stub diagnostics | `1,166` (across 7 files) | **`0`** (excluded; fix in generator) | `-1,166` |
| Hand-maintained `.pyi` stub diagnostics | `72` (across 4 files) | **`36`** (active; `UP007`/`UP045` ignored) | `-36` |

> **Contract note:** Neither `ruff check .` nor `isort --check-only .` exits `0` yet. This milestone intentionally establishes the enforceable contract and remediation roadmap rather than suppressing rule families or running unsafe mass autofixes (which caused 4 regressions / 9 test failures in AO2).

---

## 2. Read-Only Repository Audit

### 2.1 Existing Configuration & Tooling
- `pyproject.toml` (pre-AO5) contained only `[build-system]`, `[project]`, `[project.urls]`, `[project.scripts]`, `[tool.setuptools.packages.find]`, and `[tool.setuptools.package-data]`. No `[tool.ruff]`, `[tool.isort]`, `ruff.toml`, `.ruff.toml`, `.isort.cfg`, or `setup.cfg` existed.
- `requirements-dev.txt` declares only `build>=1.0` and `mypy>=1.0`. Ruff and `isort` are not yet wired into `.github/workflows/ci.yml` (recommended only after remediation completes).
- `.github/workflows/ci.yml` runs `python run_tests.py --fast` across Python 3.9–3.14, clean wheel/sdist installs with zero runtime dependencies, and a required `jvm-v160-7` job (Python 3.13, JDK 21).
- `.github/workflows/mindustry-v160-9.yml` is manual/scheduled and non-blocking (ADR-006).

### 2.2 Mirror Parity & Entrypoints
- `mlog/` vs `src/`:
  - `only_mlog` (3): `__init__.pyi`, `__main__.py`, `py.typed`
  - `only_src` (1): `mlog.pyi`
  - `shared` (50): `48` byte-identical, `2` expected entrypoint differences (`__init__.py`, `mlog.py`)
- `mlog/__init__.py` and `src/mlog.py` are **byte-identical** (enforced by `tests/test_milestone_u_compat.py:369-373`).
  - Line 11 intentionally captures `_cli_print = builtins.print` before importing `_rt_print as print` at line 96 (`E402`, though `E402` is not in Ruff `0.17.6`'s default 407-rule set).
  - Line 210 defines `__all__ = sorted(list(MLOG_EXPORTS))` (150 symbols), causing Ruff to emit `PLE0605` and flag `139` `F401` re-exports in **both** files.
- `src/__init__.py` is a backward-compatibility shim forwarding submodules and attributes to `mlog`.
- `mlog/mlog.py` is a 3-line compatibility alias (`from . import *` and `from . import __all__`).

### 2.3 Typing Stubs (`.pyi`) — Generated vs Hand-Maintained
- **7 Auto-Generated Stubs** (SSOT: `python -m mlog.metadata`, implemented in `src/metadata.py` / `mlog/metadata.py`):
  1. `mlog.pyi` == `mlog/__init__.pyi` == `src/mlog.pyi` (`sha256: 6840f6dd0565...`)
  2. `mlog/mlog_registry.pyi` == `src/mlog_registry.pyi` (`sha256: 97a8471b310c...`)
  3. `mlog/content/__init__.pyi` == `src/content/__init__.pyi` (`sha256: 46c8add4a415...`)
- **4 Hand-Maintained Stubs** (MUST remain linted):
  1. `mlog/beta/__init__.pyi` == `src/beta/__init__.pyi` (`sha256: 4a4c8a58be64...`)
  2. `mlog/decompiler/__init__.pyi` == `src/decompiler/__init__.pyi` (`sha256: b7ddea9f89ee...`)
- **Test-mutation hazard (AO6):** `tests/test_imports_and_stub.py:520-530` (`test_python_m_mlog_metadata_entrypoint`) overwrites all 7 live generated `.pyi` stubs in-place before sync checks at L161 and L240. Avoid running that test module without isolation.

### 2.4 Non-UTF-8 Fixture, Examples & Dynamic Constructs
- `tests/fixtures/3-7segments.py` is **UTF-16 LE** (`b'\xff\xfe...'`), causing Ruff `E902 stream did not contain valid UTF-8`.
- `examples/decompiler/bitwise.py` (`9` `F821`) and `examples/decompiler/min_max.py` (`4` `F821`) are illustrative decompiler output snippets referencing recovered Mindustry register names (`x`, `y`, `val1`, `val2`).
- `examples/compiler/constant_folding.py:21` (`PLR0133`) intentionally compares constants (`10 > 5`) to demonstrate constant folding.
- `tests/test_decompiler_imports.py:199` (`S102`) intentionally uses `exec(py, namespace)` to verify decompiled Python DSL executes without `NameError`.
- `mlog/content/models.py:38` and `src/content/models.py:38` (`PIE796`) define an intentional enum alias `UTILITY = "effect"` matching Mindustry's `Category.effect`.
- `mlog/mlog_registry_data.py` and `src/mlog_registry_data.py` (generated registry data) currently have `0` Ruff errors and pass `isort --profile black --line-length 88`, so they are **not** excluded.
- `from __future__ import annotations` is currently present in **38 / 309** `.py` files and absent in the **59** files triggering `FA100`.

### 2.5 Unconfigured Baseline Breakdown (`8,537` Ruff Errors, `407` Default Rules)
Ruff `0.17.6` enables **407 rules** by default and infers `target-version = 3.9` from `pyproject.toml`. Note that `E402` (`65`), `E741` (`121`), `E701` (`16`), and `F403` (`1`) are **not** in Ruff `0.17.6`'s default 407-rule set.

- **By extension**: `.py`: `7,299`, `.pyi`: `1,238`.
- **By directory**: `mlog`: `3,722`, `src`: `3,721`, `tests`: `721`, `<root>`: `287`, `tools`: `65`, `examples`: `21`.
- **Unconfigured `isort`**: `213` failing files (`.py`: `202`, `.pyi`: `11`; `tests`: `120`, `mlog`: `39`, `src`: `39`, `examples`: `11`, `tools`: `2`, `<root>`: `2`), `4` skipped (`build`, `.git`, `dist`, `.mypy_cache`). Unconfigured `isort` used `line_length = 79` with no `black` profile, causing `65` spurious disagreements with Ruff `I001`.
- **Check on `UP006` / `UP007` / `UP045` / `FA100` Python 3.9 distribution**:
  - `UP006` (`4,129`): `2,461` in future-annotated `.py`, `1,544` in non-future `.py`, `124` in `.pyi` (PEP 585 is natively supported in Python 3.9).
  - `UP007` (`629`): `136` in future-annotated `.py`, `0` in non-future `.py`, `493` in `.pyi` (PEP 604 is **not** runtime-valid in Python 3.9).
  - `UP045` (`866`): `743` in future-annotated `.py`, `0` in non-future `.py`, `123` in `.pyi` (PEP 604 is **not** runtime-valid in Python 3.9).
  - `FA100` (`557`): `0` in future-annotated `.py`, `557` in non-future `.py`, `0` in `.pyi`.

### 2.6 Diagnostic Classification Summary
1. **Actual defects / high-signal code quality**:
   - `F401` outside entrypoints/generated stubs (`208` total: `183` in tests, `20` mirrored in `mlog/`/`src/`, `3` in `tools/`, `2` in `examples/`).
   - `F811` (`44`: `34` test var shadowing `import mlog`, `8` mirrored late imports in `decompiler/semantics.py`, `2` mirrored local `from .decompiler import decompile` in `mlog/__init__.py` & `src/mlog.py`).
   - `F841` (`8`), `SIM115` (`8` unclosed/non-context `open()` in `content_cache.py`), `PLW1510` (`40` `subprocess.run` without explicit `check=`), `B023` (`45` — requires manual check of loop-local closures vs immediately-invoked helpers), `RUF012` (`4`), `RUF013` (`2`), `PLW0602` (`2`), `PYI036` (`6`), `EXE001` (`3`), `B017` (`15`).
2. **Safe style improvements (verify mirrors & `mypy` when fixing)**:
   - `I001` (`170` diagnostics across `141` files, identical to `isort`).
   - `UP037` (`92`), `RUF059` (`102`), `RUF010` (`20`), `RUF022` (`18` — changes `__all__` order only), `RUF023` (`2`), `UP012` (`16`), `PIE790` (`14`), `F541` (`13`), `C414` (`12`), `RET501` (`12`), `SIM117` (`12`), `SIM102` (`86`), `SIM114` (`39` — note AO2 mypy narrowing regressions!), `SIM103` (`10`), `B009` (`8`), `B010` (`4` — note AO2 mypy descriptor regression!), `FURB188` (`7`), `FLY002` (`7`), `PLR1730` (`6`), `PLR0402` (`6`), `PIE810` (`5`), `FURB122` (`4`), `SIM211` (`4`), `PLR1711` (`4`), `RUF046` (`3`), `UP034` (`2`), `SIM210` (`2`), `SIM113` (`2`), `SIM401` (`2`), `PLR1716` (`1`), `PYI029` (`4`), `PYI001` (`2`).
   - Deferred Python 3.9-compatible typing modernization: `UP006` (`4,023`), `UP035` (`308`: `294` typing aliases + `14+` `collections.abc` moves across non-excluded files).
3. **Intentional project conventions (narrowly ignored)**:
   - `mlog/__init__.py` & `src/mlog.py`: `F401` (`139` each), `PLE0605` (`1` each).
   - `mlog/mlog.py`: `F401` (`1`).
   - `mlog/content/models.py` & `src/content/models.py`: `PIE796` (`1` each).
   - `examples/decompiler/bitwise.py`: `F821` (`9`); `examples/decompiler/min_max.py`: `F821` (`4`).
   - `examples/compiler/constant_folding.py`: `PLR0133` (`1`).
   - `tests/test_decompiler_imports.py`: `S102` (`1`).
4. **Generated-file & binary/encoding artifacts (exact paths excluded)**:
   - 7 generated `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`) — total `586` non-`UP007`/`UP045` diagnostics (`PYI048`: `213`, `PIE790`: `213`, `UP006`: `106`, `UP035`: `25`, `PYI029`: `10`, `I001`: `7`, `PYI001`: `4`, `F401`: `4`, `PYI020`: `2`, `PYI035`: `2`).
   - `tests/fixtures/3-7segments.py` (UTF-16 LE): `E902` (`1`).
5. **Incompatible / policy-deferred rules (globally ignored individually)**:
   - `PYI034` (`2`): `typing.Self` requires Python 3.11+; unsafe fix injects undeclared `typing_extensions`.
   - `FA100` (`557`): would force `from __future__ import annotations` across `59` files.
   - `UP007` (`629`), `UP045` (`866`): PEP 604 `X | Y` / `X | None` unsupported at runtime on Python 3.9 without future annotations.

### 2.7 Exact Accounting Reconciliation
```
8,537 (baseline)
-   629 (UP007 global ignore)
-   866 (UP045 global ignore)
-   557 (FA100 global ignore)
-     2 (PYI034 global ignore)
-   586 (7 generated .pyi exact exclusions, excl. UP007/UP045)
-     1 (tests/fixtures/3-7segments.py E902 exact exclusion)
-   298 (narrow per-file ignores: 280 __init__/mlog.py + 1 mlog/mlog.py + 2 PIE796 + 13 F821 + 1 PLR0133 + 1 S102)
= 5,598 (verified post-policy total)
```

---

## 3. Final Ruff & isort Policy (`pyproject.toml`)

Added to [`pyproject.toml`](../../../pyproject.toml):

- `[tool.ruff]`:
  - `target-version = "py39"`, `line-length = 88`
  - `extend-exclude`: **exact 8 paths** (7 generated `.pyi` stubs + `tests/fixtures/3-7segments.py`). Hand-maintained `.pyi` stubs stay enabled.
- `[tool.ruff.lint]`:
  - Retains Ruff's default 407-rule set (no blanket `ignore = ["ALL"]`, no suppressed rule families).
  - `ignore = ["PYI034", "FA100", "UP007", "UP045"]` — 4 individual rules justified by Python 3.9 + zero runtime dependencies + annotation-evaluation policy.
- `[tool.ruff.lint.isort]`:
  - `known-first-party = ["mlog", "src"]`
- `[tool.ruff.lint.per-file-ignores]`:
  - Narrow path-specific entries only (`mlog/__init__.py`, `src/mlog.py`, `mlog/mlog.py`, `mlog/content/models.py`, `src/content/models.py`, `examples/decompiler/bitwise.py`, `examples/decompiler/min_max.py`, `examples/compiler/constant_folding.py`, `tests/test_decompiler_imports.py`).
- `[tool.isort]`:
  - `profile = "black"`, `line_length = 88`, `py_version = 39`, `skip_gitignore = true`, `known_first_party = ["mlog", "src"]`
  - `extend_skip`: exact same 8 paths as Ruff `extend-exclude`.

**Why `mlog/__init__.py` & `src/mlog.py` are not autofixed independently:** Ruff spares `F401` only in `__init__.py` files, not `src/mlog.py`; keeping both mirrored in `per-file-ignores` preserves their required byte-identity invariant.

---

## 4. Prioritized Zero-Error Remediation Roadmap

Do **not** apply mass autofixing. Execute in small, reviewable batches keeping `mlog/` and `src/` byte-identical and running `mypy` + tests after each batch.

### Post-Policy Remaining Diagnostics (`5,598` total, `141` isort files)

| Batch | Rules Included | Diagnostics | Affected Files | Risk | Fix Strategy | Compat / AO2 Impact | Required Validation |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| **B1 — Import Sorting Alignment (`isort` + `I001`)** | `I001` (`isort`) | `170` | `141` (`39 mlog`, `39 src`, `~59 tests/examples/tools/root` + `2 .pyi`) | **Low–Med** | Apply import sorting **per directory** (`examples/`, `tools/`, `tests/`, then mirrored `mlog/`+`src/` pairs in sync). Check `mlog/__init__.py` / `src/mlog.py` line 11 (`_cli_print = builtins.print` before `_rt_print as print`) carefully — never move imports above line 11! | Preserve runtime shadowing order in `mlog/__init__.py` and byte-identity with `src/mlog.py`. | `isort --check-only .`, `ruff check . --select I001`, `test_milestone_u_compat`, `test_public_api_contracts`, `python run_tests.py --fast` |
| **B2 — High-Signal Dead Imports & Shadowing** | `F401`, `F811`, `F841`, `F541`, `PLR0402`, `PLW0602` | `281` (`208+44+8+13+6+2`) | `~85` | **Low–Med** | Review each `F401` in `mlog/`/`src/` (10 mirrored items) to confirm not re-exported; remove test `F401`; rename `mlog = self.compile_code(...)` in `tests/test_p1_ergonomics.py` & `tests/test_p2_ergonomics.py` (`F811`); inspect `F841` lines (especially `structurer.py:878`, `roundtrip_verify.py:70`) rather than blindly deleting calls. | None expected if re-exports preserved; keep `mlog/`+`src/` mirrors identical. | `ruff check . --select F401,F811,F841,F541,PLR0402,PLW0602`, `mypy`, `python run_tests.py --fast` |
| **B3 — Correctness, Subprocess, Resource & Exception Review** | `B023`, `PLW1510`, `SIM115`, `RUF012`, `RUF013`, `PYI036`, `B017`, `EXE001`, `BLE001`, `S110`, `TRY004` | `273` (`45+40+8+4+2+6+15+3+85+29+36`) | `~45` | **High (Semantic)** | Manual review only — **no autofix**. Add explicit `check=False`/`check=True` (`PLW1510`); wrap `open()` in `with` (`SIM115`); confirm whether `B023` closures are immediately invoked (document/bind default args or narrow `# noqa: B023`); replace `assertRaises(Exception)` (`B017`) with specific exceptions; evaluate `BLE001`/`S110`/`TRY004` per site (preserve error contracts and `mypy` types!). Fix `chmod +x` or remove shebang (`EXE001`). | High care in `content_cache.py` (`TRY004` changing `ValueError`→`TypeError` can break callers!) and `mindustry_validator.py`. | Targeted unit tests, `mypy`, full `python run_tests.py --all` (with JVM if available) |
| **B4 — Safe Mechanical Style & Hand-Maintained Stubs** | `RUF059`, `UP037`, `SIM102`, `SIM114`, `ISC004`, `RUF010`, `RUF022`, `UP012`, `PIE790`, `RUF015`, `C414`, `RET501`, `SIM117`, `SIM103`, `B009`, `FURB188`, `FLY002`, `PLR1730`, `PIE810`, `B010`, `PYI029`, `FURB122`, `SIM211`, `PLR1711`, `RUF046`, `SIM113`, `UP034`, `SIM401`, `SIM210`, `PYI001`, `RUF023`, `PLR1716` *(32 rules)* | `543` | `~65` | **Med (mypy risk)** | Apply selectively by rule, **never globally with `--unsafe-fixes`**. Specifically protect `mlog/content_dataflow.py` (`B010`, `SIM114`) and `mlog/content_validator.py` (`SIM114`) where AO2 proved Ruff breaks `mypy` narrowing and descriptor assignment — use narrow inline `# noqa` with rationale where needed. Clean up 4 hand-maintained `.pyi` stubs (`PYI029`, `PYI001`, `RUF022`, `I001`). | Must preserve `mypy` compatibility (`content_dataflow.py`, `content_validator.py`) and exact `mlog/`/`src/` mirror parity. | `mypy`, `python run_tests.py --fast`, stub sync/mypy tests |
| **B5 — Deferred Python 3.9-Compatible PEP 585 Typing Modernization** | `UP006`, `UP035` | `4,331` (`4,023+308`) | `100` | **Med (High churn)** | Optional dedicated milestone. Python 3.9 supports `list`/`dict`/`tuple`/`set`/`type` and `collections.abc` natively; modernize `mlog/`+`src/` mirrors together (and check `src/metadata.py` stub generator separately). Run on clean git diff only. | Check `mypy` on Python 3.9 target (`--python-version 3.9`) and `test_packaging_and_wheel`. | `mypy --python-version 3.9`, `python run_tests.py --all`, CI matrix 3.9–3.14 |
| **B6 (Separate, Optional) — Generated Stub Generator Cleanup** | Generator in `src/metadata.py` / `mlog/metadata.py` | `0` *(currently excluded)* | `2` generator + `7` generated | **Low** | Follow-up after AO6 (stub test isolation): optionally update `generate_pyi()` / `generate_content_pyi()` so generated stubs satisfy `I001`, `F401`, `PYI020`, `PYI035`, `PYI048`, `PIE790`, and then consider re-enabling stub linting. | Must preserve `BuiltinVarToken.__repr__`/`__str__` and all public exports (`tests/test_imports_and_stub.py`). | Isolated stub-generation test, `mypy`, `python run_tests.py --fast` |

**Exact batch reconciliation (`52` active rules remaining):** `B1 (170) + B2 (281) + B3 (273) + B4 (543) + B5 (4,331) = 5,598`.

---

## 5. Regression Risks & Validation Strategy

### Key Risks
1. **AO2 Zero-Dependency Regression (`PYI034`)** — prevented by global ignore of `PYI034` and documenting `requires-python = ">=3.9"` + zero runtime dependencies.
2. **AO2 `mypy` Regressions (`B010`, `SIM114`)** — prevented by banning global `--unsafe-fixes` and requiring `mypy` verification on every remediation batch touching `content_dataflow.py` or `content_validator.py`.
3. **AO2 Mirror Split (`mlog/__init__.py` vs `src/mlog.py`)** — prevented by matching per-file ignores on both files and requiring byte-identical updates during B1–B5.
4. **AO2 Generated Stub Drift** — prevented by excluding the exact 7 generated `.pyi` paths from both Ruff and `isort`.
5. **AO6 Live Stub Mutation** — `tests/test_imports_and_stub.py:520-530` mutates all 7 live `.pyi` stubs in-place; do not run it without isolation.

### Validation Executed for AO5
- Full test suite assessment: **NOT NECESSARY** for a configuration-only `pyproject.toml` edit (no runtime `.py` files, stubs, or packaging fields changed). `tests/test_imports_and_stub.py` was **NOT RUN** to avoid live stub mutation (AO6).
- Executed targeted checks:
  - `tomllib.loads(pyproject.toml)` → `PASS` (`requires-python = ">=3.9"`).
  - `ruff check . --statistics` → exit `1`, **`5,598`** errors (`695` fixable, `4,240` unsafe fixes).
  - `isort --check-only .` → exit `1`, **`141`** failing files, **`12`** skipped.
  - Exact Ruff `I001` ↔ `isort` parity check → `141` vs `141`, **`0`** discrepancies.
  - Excluded-path check → `0` diagnostics from all 7 generated `.pyi` stubs + `tests/fixtures/3-7segments.py`.
  - Hand-maintained stub check → `mlog/beta/__init__.pyi` (`12`), `src/beta/__init__.pyi` (`12`), `mlog/decompiler/__init__.pyi` (`6`), `src/decompiler/__init__.pyi` (`6`).
  - Representative file checks:
    - `mlog/__init__.py` & `src/mlog.py`: identical `17` errors each (`F401`/`PLE0605` suppressed cleanly).
    - `mlog/mlog.py`, `examples/decompiler/bitwise.py`, `examples/decompiler/min_max.py`, `examples/compiler/constant_folding.py`, `tests/test_milestone_al_jvm.py`: **`0`** errors.
    - `mlog/content/models.py` & `src/content/models.py`: `6` errors each (`PIE796` suppressed cleanly).
    - `tests/test_decompiler_imports.py`: `5` errors (`S102` suppressed cleanly).
    - `mlog/content_cache.py`: `216` errors (`PYI034`, `FA100`, `UP007`, `UP045` suppressed cleanly).
  - Targeted `pyproject.toml`-reading test modules (`tests.test_milestone_u_compat`, `tests.test_public_api_contracts`): **`26/26 OK`** (`12.560s`).

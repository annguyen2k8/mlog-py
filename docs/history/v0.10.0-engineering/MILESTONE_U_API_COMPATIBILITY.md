# Milestone U — API & Compatibility Stabilization

- **Date**: 2026-12-23
- **Baseline**: `beacb58` (`origin/main`) vs current `main` (`85ef624` + uncommitted Milestones R, S, T, and U)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Environment**: Linux `aarch64` (Android/Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **No staging, commits, or push performed.** `AGENTS.md` untouched. `optimize=False` default preserved.

---

## U1 — Public API Inventory

### Core Entry Points & Contracts

| Symbol | Canonical Import Path | Exported in `__all__` | Exact Signature | Notes |
| --- | --- | --- | --- | --- |
| `compile_py` | `mlog.compile_py` | Yes (`mlog.__all__`) | `(source: str, filename: str = '<stdin>', optimize: bool = False, validate: bool = True, allow_functions: bool = False, fold_constants: bool = True, comments_to_print: bool = False) -> CompileResult` | Default `optimize=False` preserved. Stale docstring line `"PassThrough in Phase 1"` updated to reflect conservative IR optimizer passes. |
| `CompileResult` | `mlog.CompileResult` | Yes (`mlog.__all__`) | `(mlog: str, ir: List[IRNode], label_table: Dict[str, int])` | `@dataclass` (non-slotted, non-frozen). |
| `decompile` | `mlog.decompile` / `mlog.decompiler.decompile` | Yes (both) | `(mlog_text: str, filename: str = '<stdin>', *, debug: bool = False, return_source_map: bool = False, content_aware: bool = False) -> Union[str, Tuple[str, SourceMap]]` | Same function object re-exported on root `mlog`. Keyword-only flags default `False`. |
| `decompile_with_source_map` | `mlog.decompile_with_source_map` / `mlog.decompiler.decompile_with_source_map` | Yes (both) | `(mlog_text: str, filename: str = '<stdin>', *, debug: bool = False, content_aware: bool = False) -> Tuple[str, SourceMap]` | Same function object re-exported on root `mlog`. |
| `decompile_program` | `mlog.decompiler.decompile_program` | Yes (`decompiler.__all__`) | `(mlog_text: str, filename: str = '<stdin>') -> FunctionProgram` | Not re-exported on root `mlog`. |
| `MlogParser` | `mlog.decompiler.MlogParser` | Yes (`decompiler.__all__`) | `(filename: str = '<stdin>')` | Intentionally scoped to `mlog.decompiler` (not on root `mlog`). |
| `MlogValidator` | `mlog.validator.MlogValidator` | Attribute on `mlog` (not in `mlog.__all__`) | `.validate(mlog_text: str)` / `.validate_ir(ir: Sequence[IRNode], label_table: Optional[Dict[str, int]] = None) -> None` | Imported internally in `mlog/__init__.py`. |
| `IRNode` / IR classes | `mlog.ir` (`IRNode`, `IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`) | No (`mlog.IRNode` attribute only) | Dataclasses with `loc: Optional[SourceLocation] = None` | Slotted on Python 3.10+, non-slotted fallback on Python 3.9 (fixed in U). |
| Optimizer API | `mlog.optimizer` | Yes (`optimizer.__all__`, 15 symbols) | `IROptimizer`, `PassThroughOptimizer`, `FallthroughJumpEliminationPass`, `JumpThreadingPass`, `SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `IRBasicBlock`, `IRCFG`, `LivenessResult`, `build_ir_cfg`, `analyze_liveness`, `TempRegisterReusePass`, `IROptimizerPipeline`, `ConstantFolder`, `fold_constants` | `IROptimizerPipeline` and `PassThroughOptimizer` also exist as attributes on root `mlog` (not in `mlog.__all__`). |
| `SourceLocation` | `mlog.errors.SourceLocation` | No (not on root `mlog`) | `(filename: str = '<stdin>', line: int = 1, col: int = 1, end_line: Optional[int] = None, end_col: Optional[int] = None)` | Frozen dataclass; slotted on Python 3.10+, fallback on 3.9. |
| `SourceMap` / `SourceMapping` / `MlogSourceLocation` / `SourceMapEmitter` | `mlog.decompiler` | Yes (`decompiler.__all__`) | `SourceMap(version='1.0', mappings=..., instruction_by_address=...)` | `SourceMap` is imported in `mlog/__init__.pyi` for return typing of `decompile*`. |
| CLI | `mlog.main(argv=None) -> int`, `python -m mlog`, `mlog`, `mlog-py` | Yes (`mlog.__all__`) | Subcommands: `compile`, `decompile`, `analyze`, `validate` (+ implicit `compile` fallback) | Console scripts point to `mlog:main`. |

### Exported vs Internal Symbols & Accidental Exposure

- `mlog.__all__` contains **150** symbols; `mlog.decompiler.__all__` contains **71**; `mlog.optimizer.__all__` contains **15**; `mlog.beta.__all__` contains **3**; `mlog.content.__all__` contains **54**.
- Every symbol in `__all__` resolves cleanly at runtime across all public modules.
- **Accidental namespace exposure (documented, not removed for backward compatibility)**: `dir(mlog)` exposes **39** non-underscore names outside `mlog.__all__`, including stdlib imports (`argparse`, `builtins`, `os`, `sys`, `dataclass`, `Callable`, `Dict`, `List`, `Optional`), internal helpers (`MLOG_EXPORTS`, `parse_and_validate`, `transform_comments_to_print`), and submodules (`allocator`, `compiler`, `emitter`, `errors`, `ir`, `metadata`, `optimizer`, `parser`, `validator`, etc.). `__all__` remains the authoritative public export list; existing module attributes were intentionally preserved so no caller breaks.

---

## U2 — Typing, Stubs & Introspection

### Stub Freshness & Parity

- Verified byte-for-byte freshness against `mlog.metadata` generators:
  - `mlog.pyi == mlog/__init__.pyi == src/mlog.pyi == generate_pyi()`
  - `mlog/mlog_registry.pyi == src/mlog_registry.pyi == generate_registry_pyi()`
  - `mlog/content/__init__.pyi == generate_content_pyi()`
- Verified `__all__` parity between runtime modules and `.pyi` stubs:
  - `mlog`: 150 / 150 exact match
  - `mlog.decompiler`: 71 / 71 exact match
  - `mlog.beta`: 3 / 3 exact match
  - `mlog.content`: all 54 runtime exports defined in stub (stub omits explicit `__all__`)
- Verified parameter names, kinds (positional-or-keyword vs keyword-only), and defaults match runtime `inspect.signature()` for `compile_py`, `decompile`, `decompile_with_source_map`, `decompile_program`, and `main`.

### Confirmed Defects Fixed in Milestone U

1. **Python 3.9 incompatibility from PEP 604 runtime annotations in `mlog/optimizer.py` (introduced in Milestone T)**:
   - Lines 663, 664, and 1256 used `Tuple[str, ...] | List[str]` without `from __future__ import annotations`, which raises `TypeError` at import time on Python 3.9 (`requires-python = ">=3.9"`).
   - **Fix**: Replaced with `Union[Tuple[str, ...], List[str]]` (mirrored to `src/optimizer.py`).
2. **Python 3.9 incompatibility from unconditional `@dataclass(slots=True)`**:
   - Present in `mlog/errors.py` (`SourceLocation`), `mlog/ir.py` (`IRNode`, `IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`), and added in Milestone T to `mlog/optimizer.py` (`IRBasicBlock`, `IRCFG`, `LivenessResult`).
   - **Fix**: Replaced with `_SLOTS_KWARGS: Dict[str, bool] = {"slots": True} if sys.version_info >= (3, 10) else {}` and `@dataclass(**_SLOTS_KWARGS)` (preserving `frozen=True` on `SourceLocation`). Preserves `__slots__` on Python 3.10+ (including `test_milestone_t_perf.py`) while restoring Python 3.9 compatibility. `mypy` reports zero issues on `mlog/errors.py` and `mlog/ir.py`.
3. **Custom IR subclass dispatch regression in `mlog/emitter.py` and `mlog/validator.py` (introduced in Milestone T)**:
   - Replacing `isinstance(...)` with `type(x) is ...` caused custom subclasses of `IRLabel`, `IRJump`, and `IRSet` to either miscount label addresses or raise `NotImplementedError` when falling through to `emit_vanilla()`.
   - **Fix**: Retained exact-type fast paths for built-in IR classes (`IRLabel`, `IRSet`, `IROp`, `IRRaw`, `IRJump`) and added cold-path `isinstance` fallbacks for custom subclasses in `Emitter.pass1_build_labels`, `Emitter.pass2_emit`, `MlogValidator.validate_ir` (label table, line count, and custom subclass dispatch), and `MlogValidator._emit_ir_text`. Mirrored byte-identically to `src/`.
4. **Optimizer soundness guard for custom IR subclasses in `mlog/optimizer.py`**:
   - `_check_safe_layout()` used exact-type checks only, meaning a `CustomSet(IRSet)` writing `@counter` would not be flagged as layout-unsafe.
   - **Fix**: Added a 2-line conservative fallback marking any non-exact-builtin `IRNode` subclass as layout-unsafe so optimizer passes never rewrite across opaque custom nodes. Mirrored byte-identically to `src/`.
5. **Stale docstring on `compile_py`**:
   - Updated `optimize: Enable optimization passes (PassThrough in Phase 1).` to `optimize: Enable conservative IR optimization passes (default: False).` in `mlog/__init__.py` and `src/mlog.py`.

### Dataclass & Typing Notes (Documented, Unchanged)

- `IRBasicBlock`, `IRCFG`, and `LivenessResult` retain `slots=True` on Python 3.10+ (added in Milestone T; instances have no `__dict__` and reject arbitrary ad-hoc attributes, though subclasses without `__slots__` get their own `__dict__`).
- `mypy` reports pre-existing narrowing errors in `optimizer.py`, `emitter.py`, and `validator.py` because mypy does not narrow types on `type(x) is Cls` checks (245 total errors across the 9 checked core modules; `errors.py`, `ir.py`, `decompiler/sourcemap.py`, `decompiler/parser.py`, and `decompiler/__init__.py` have 0 errors; `mlog/__init__.py` has 2 pre-existing `str | tuple[str, SourceMap]` narrowing errors in `_cli_decompile`).

---

## U3 — Backward Compatibility vs `beacb58`

Automated snapshot comparison of `beacb58` (`origin/main`) against current HEAD + working tree:

- **Version**: `0.9.0` -> `0.9.0` (unchanged)
- **`__all__` diffs**: `mlog`, `mlog.decompiler`, `mlog.optimizer` -> **none**
- **Public signature & default diffs**: **none** across all 29 audited functions/classes
- **CLI flags & defaults diff**: **none** across top-level and `compile`, `decompile`, `analyze`, `validate` subcommands
- **`compile_py(..., optimize=False)`**: confirmed default

### Intentional Post-`beacb58` Behavioral Changes (Preserved)

1. **`mlog/decompiler/parser.py` & `mlog/validator.py`**:
   - Semicolon `;` statement separators are now rejected with explicit parse/validation errors (previously silently split/mis-parsed).
   - `select` instruction condition operands are validated against `VALID_CONDITION_OPS`.
2. **`mlog/decompiler/sourcemap.py`**:
   - `SourceMapEmitter` applies scope-aware `content_aware` suppression inside `FunctionDef` nodes when `content` is shadowed (Milestone L). `SourceMap` schema `version="1.0"` and JSON/dict serialization remain unchanged.
3. **`mlog/optimizer.py` (Milestones R–T)**:
   - Safe direct-dest folding, dynamic `raw` keyword guards, Rule 3 stale `def_sites` fix, and `slots=True` on CFG/liveness dataclasses (Python 3.10+).
4. **Milestones M–Q decompiler fidelity fixes**:
   - Hardened bare-token escaping via `raw(...)`, loop exit addresses, and round-trip safety without guessing.

---

## U4 — Packaging & Installation

- **`pyproject.toml` audit**:
  - `requires-python = ">=3.9"`, `build-backend = "setuptools.build_meta"`, zero runtime third-party dependencies.
  - `[project.scripts]`: `mlog = "mlog:main"`, `mlog-py = "mlog:main"`.
  - `[tool.setuptools.packages.find]`: `include = ["mlog*"]`, `exclude = ["src*", "tests*", "tools*", "examples*"]`.
  - `[tool.setuptools.package-data]`: `mlog = ["py.typed", "*.pyi", "*/*.pyi"]`.
- **Wheel build (`mlog_py-0.9.0-py3-none-any.whl`)**:
  - `59` entries; `src/*`: `[]` (no internal `src/` leakage).
  - Contains `mlog/py.typed` and all 5 stubs (`mlog/__init__.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`, `mlog/mlog_registry.pyi`).
  - `Metadata-Version: 2.4`, `License-Expression: MIT`, `Requires-Python: >=3.9`, `entry_points.txt` maps both `mlog` and `mlog-py` to `mlog:main`.
- **Source distribution (`mlog_py-0.9.0.tar.gz`)**:
  - `210` entries; includes `mlog/py.typed`, `mlog.pyi`, `src/mlog.pyi`, and all 5 package `.pyi` stubs via `MANIFEST.in`.
- **Clean virtualenv verification**:
  - `tests/test_packaging_and_wheel.py` (included in `run_tests.py --fast` and `--all`) builds the wheel, installs it into a fresh temp venv, verifies `import src` fails outside the repo, tests shadowing resilience against a user project's local `src/`, checks `mlog`, `mlog-py`, and `python -m mlog` CLI entry points, and verifies public API imports.
- **Environment note**:
  - Global Termux site-packages currently has an unrelated older `mlog-py 0.8.1` installed; running outside repo root without activating a clean venv resolves to `0.8.1`. Repo-local `python3 -m mlog --version` and the clean venv wheel install both report `0.9.0`.

---

## U5 — Compatibility Regression Suite

Added [`tests/test_milestone_u_compat.py`](../../../tests/test_milestone_u_compat.py) (**12 tests**):

- Public signatures, defaults, keyword-only markers, and canonical import paths (`compile_py`, `decompile`, `decompile_with_source_map`, `MlogValidator`, `IROptimizerPipeline`, `PassThroughOptimizer`, `SourceLocation`, `SourceMap`, `MlogParser`).
- Generated stub freshness (`generate_pyi`, `generate_registry_pyi`, `generate_content_pyi`) and `__all__` parity.
- Python 3.9 static guards: no PEP 604 `X | Y` runtime annotations without `from __future__ import annotations`, and no unconditional `dataclass(slots=...)`.
- Dataclass introspection (`SourceLocation`, IR nodes, CFG/liveness dataclasses) and custom IR subclass compatibility across `Emitter`, `MlogValidator.validate_ir`, and `IROptimizerPipeline`.
- `SourceMap` v1.0 JSON/dict deterministic round-trips, bidirectional lookups, and `coverage_summary()` schema.
- CLI backward compatibility (implicit compile without subcommand, `-O` flag) and `src/` ↔ `mlog/` mirror byte-identity.

---

## U6 — Final Verification

| Check | Result |
| --- | --- |
| Targeted tests (`test_milestone_u_compat`, `test_public_api_contracts`, `test_milestone_t_perf`, `test_milestone_r_optimizer`, `test_milestone_s_optimizer`) | **54 / 54 Pass** (`12.56s`) |
| `python3 run_tests.py --fast` | **1480 / 1480 Pass** (`145.17s`, `0` skipped/failures/errors) |
| `python3 run_tests.py --jvm` | **726 / 726 Pass** (`36.41s`, `0` skipped/failures/errors) |
| `python3 run_tests.py --all` | **2206 / 2206 Pass** (`170.89s`, `0` skipped/failures/errors) |
| `python3 tools/benchmark_compiler.py --jvm --cold-start --warmups 1 --repeats 3` | **20 / 20 `eq=True`**, determinism & idempotence pass (`array_large` `opt=9.78ms`, `branch_large` `opt=9.71ms`, `straight_large` `opt=4.62ms`) |
| Wheel & sdist build check | **Pass** (`mlog_py-0.9.0-py3-none-any.whl`, `mlog_py-0.9.0.tar.gz`) |
| `src/` ↔ `mlog/` mirror consistency | **Pass** (byte-identical across all mirrored `.py` files and `mlog/__init__.py` ↔ `src/mlog.py`) |
| `git diff --check` | **Pass** (exit `0`) |
| `compile_py(..., optimize=False)` default | **Confirmed** |

### Unresolved Risks / Notes

- **Python 3.9 runtime execution**: Verified statically (AST checks for PEP 604 annotations, Python 3.10+ AST node guards, and unconditional `slots=True`); no Python 3.9 interpreter is installed in this Termux environment for direct execution testing.
- **Pre-existing `mypy` errors on exact-type dispatch**: `mlog/optimizer.py`, `mlog/emitter.py`, and `mlog/validator.py` use `type(x) is ...` fast paths that mypy does not narrow (245 total errors across core modules); resolving them cleanly without runtime overhead would require separate typing/cast annotations or `TypeGuard` helpers.
- **Legacy global install**: System site-packages in this environment contains `mlog-py 0.8.1` (outside repo scope; do not modify).
- **Root namespace exposure**: `mlog/__init__.py` leaves stdlib imports and internal module names accessible outside `__all__` to avoid breaking any implicit imports.

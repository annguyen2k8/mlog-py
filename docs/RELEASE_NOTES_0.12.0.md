# mlog-py `v0.12.0` Release Notes

- **Release Date**: 2026-12-29
- **Baseline Mindustry Target**: Mindustry v8 (`v160.9`, `160c049424cf6f5e78b7876b3be70c1ae336b544`)
- **Python Support**: `requires-python = ">=3.11"` (CI-verified `3.11`–`3.14`, zero runtime dependencies)

---

## Highlights

### 1. Mindustry `v160.9` Baseline & Full `53/53` Opcode / `37` Token Coverage
- **Promoted default baseline to Mindustry `v160.9`** (ADR-006): officially re-extracted `mlog/content/data.py` against `Anuken/Mindustry@v160.9`, promoted CI JVM verification to `jvm-v160-9`, and added `.github/workflows/mindustry-upstream-latest.yml` to automatically detect future upstream Mindustry releases.
- **Exported `Vars.queries` (`@queries`)** across `mlog.mlog_registry` and all 7 regenerated `.pyi` stubs (`53/53` opcodes, `37` built-in tokens).
- **Compile-time validation for World Processor intrinsics**: strict validation with deterministic suggestions for `message()`, `cutscene()`, `effect()`, `makemarker()`, `marker.make()`, `setmarker()` (Group A static-only) and `status()`, `weathersense()`, `weatherset()` (Group B variable-capable).

### 2. Compiler Ergonomics, Diagnostics & Modular Core
- **Dead trailing return elimination**: functions whose paths provably terminate (`if/elif/else` returns, `stop()`, `end()`) no longer emit unreachable trailing `set @counter __ret_<fn>` instructions.
- **Opt-in rich source snippets**: `CompileError.format_snippet(source, context_lines=1)` renders line numbers and caret (`^`) underlines while preserving `str(CompileError)` unchanged.
- **`message()` keyword arguments & parity**: `message(type=..., duration=..., out_success=...)` now works end-to-end with matching assignment behavior to `message.<method>()`, and `**kwargs` unpacking in intrinsics is cleanly rejected.
- **`mlog.beta` stub fixes**: tightened `mlog/beta/__init__.pyi` overloads to reject invalid `Array[T](block=..., default=...)` and mismatched `BlockArray[T] = Array("cell1", 10, OtherType)` statically in `mypy`.
- **Modularized compiler core**: split `mlog/compiler.py` (`7,784` → `2,971` LOC) into 4 internal `_compiler_*.py` modules with 100% byte-identical MLOG output across all 20 benchmark workloads and 32 corpus programs.

### 3. Opt-In Optimizer & CLI Developer Experience
- **Faster opt-in optimizer (`-O` / `optimize=True`, default remains `False`)**:
  - Bitset liveness analysis, bitmask register palette coloring, and shared def-use caching.
  - New `UnreachableCodeEliminationPass` pruning dead instructions after unconditional terminators (`jump always`, `stop`, `end`, `set @counter`) up to the next label.
- **New CLI `compile` flags**:
  - `--stats`: prints Mindustry resource usage (`instructions / 1000`, `jumps / 500`, variables/temps, and `-O` savings) to `stderr`.
  - `--show-source`: displays rich `CompileError.format_snippet()` diagnostics on error.
  - `--watch` / `--watch-interval`: stdlib-only file watcher for automatic recompilation on save.
- **Non-fatal 64-byte UTF-8 link warnings**: `mlog/validator.py` (`check_link_name_warnings`) warns on `stderr` when named hardware links exceed Mindustry `v160.9+`'s 64-byte UTF-8 LogicBlock binary cap without blocking plain-text compilation.

### 4. Reliability, Decompiler Round-Trip & Packaging Hygiene
- **Decompiler round-trip hardening**: fixed `__ret_<fn>_<N>` return-label collisions, recovered function-name shadowing (`raw`, `sensor`), static keyword slot precedence, and deduplicated `is_python_keyword()`.
- **Narrowed exception handling**: `mlog/content_cache.py` and `mlog/content_analyzer.py` now propagate unexpected programming errors instead of swallowing them.
- **Clean packaging & CI gates**: excluded `src/` from both wheels and sdists (`MANIFEST.in`), added automated `TestMirrorParity` and `--fast` zero-skip hygiene verification, cleaned `MindustryHarness.java` (`0` `javac` warnings, deterministic `GlobalVars.rand` reset), and trimmed 62 obsolete historical milestone reports from `docs/`.

---

## Verification Summary
- `ruff check .` & `isort --check-only .`: **0 errors**.
- Pure-Python `--fast` suite + hygiene verifier: **`1,605/1,605` passed** (`5/5` mirror parity, `0` skips).
- Real Mindustry JVM `--jvm` suite: **`751/751` passed** (`0` skips).
- Isolated `0.12.0` wheel & sdist builds verified with zero `src/` files, zero runtime dependencies, and clean-venv smoke tests.

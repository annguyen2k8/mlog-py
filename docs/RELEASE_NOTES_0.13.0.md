# mlog-py `v0.13.0` Release Notes

- **Release Date**: 2026-12-30
- **Baseline Mindustry Target**: Mindustry v8 (`v160.9`, `160c049424cf6f5e78b7876b3be70c1ae336b544`)
- **Python Support**: `requires-python = ">=3.11"` (CI-verified `3.11`–`3.14`, zero runtime dependencies)

---

## Highlights

### 1. Engineering Foundation: Mirror Sync, Modularization & Package-Wide `mypy` Gate
- **Automated `mlog/` ↔ `src/` mirror parity (`8effb14`)**: added `tools/sync_src_mirror.py` (`--check` / `--write`) and wired it into `.github/workflows/ci.yml`.
- **PEP 604 typing & `mypy` CI gate (`8effb14`, `79401c3`)**: removed deferred `UP007`/`UP045` ignores, modernized `Union`/`Optional` annotations to `X | Y` / `X | None`, resolved all static typing errors across `mlog/` and hand-maintained `.pyi` stubs, and enabled a mandatory `mypy mlog` gate in CI.
- **Modularized high-LOC modules (`0f566ab`)**: split `mlog/content_dataflow.py` and `mlog/decompiler/structurer.py` into cohesive internal modules with 100% public import compatibility and byte-identical MLOG output across all 20 benchmarks and 32 corpus files.

### 2. Hardware-Honest In-Game Typed Arrays & `mlog.beta` Promotion (ADR-007)
- **Top-level promotion (`31560da`)**: promoted `LocalArray`, `BlockArray`, unified `Array`, and 10 first-class Mindustry element type tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) to top-level `mlog`, keeping `mlog.beta` as an exact backward-compatible alias.
- **Hardware-honest semantics**:
  - `LocalArray[T]` stores all 15 supported scalar and in-game types directly in processor registers with compile-time type checking on assignment, `default`, and `.fill()`.
  - `BlockArray[T]` stores `int`, `float`, `bool`, `Color`, and `Any` directly as 64-bit IEEE-754 doubles, automatically encodes/decodes `logic_id`-backed content (`Item`, `Liquid`, `Block`, `UnitType`) via native 0-based `logic_id`, and rejects non-storable live references (`Unit`, `Building`, `str`) at compile time.

### 3. Lightweight Zero-Overhead DSL Ergonomics
- **`IntFlag` bitmasks (`8ddf11b`)**: `from enum import IntFlag, auto` with powers-of-two `auto()` and zero-overhead compile-time bitwise composition (`|`, `&`, `~`, `^`).
- **Compile-time constant tuples (`ConstTable`)**: read-only module/local constant tuples supporting `len(T)`, positive/negative constant indexing `T[k]`, zero-register-init unrolled `for x in T:` loops (with `break`/`continue`/`else`), and typed array interop.
- **Python math built-ins**: built-in `abs(x)` and `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log`, `log10`, plus `pi`/`e`/`tau`) lowering directly to native Mindustry `op` instructions.
- **Compile-time flags (`-D KEY=VAL` / `--define`) & `static_assert(cond[, msg])`**: override top-level defaults, prune dead branches cleanly (`0` emitted instructions), and enforce zero-cost compile-time invariants.

### 4. Mindustry Ecosystem CLI: `mlog check`, `mlog run` & `mlog schematic`
- **Unified `mlog check` (`9b6f286`)**: combines compilation validation (`MLOG-E001`), `.mlog` syntax validation (`MLOG-E002`), static content validation (`MLOG-C*`), and Mindustry processor resource budgets (`MLOG-B001` `1,000` instructions, `MLOG-B002` `500` jumps, `MLOG-B003` `64-byte` UTF-8 link names) with `--strict`, persistent `--cache`, and `--format text|json|sarif` (SARIF 2.1.0).
- **Real JVM `mlog run` (`edfd4d8`)**: executes `.py` and `.mlog` programs on the authentic Mindustry `v160.9` JVM engine with `--ticks`, `--ipt`, `--processor`, `--watch-vars`, `--dump-vars`, `textBuffer`/`messages`/`memory`/`draw` command output, `--format json` traces, and actionable setup instructions when Java or Mindustry artifacts are missing.
- **Pure-Python `.msch` & Base64 schematic exporter (`4b29448`)**: stdlib-only `mlog/schematic.py` (`zlib`, `struct`, `base64`, `json`) with composable `SchematicBuilder`, automatic multi-tile non-overlapping layout of inferred linked blocks (`cell1`, `bank1`, `message1`, `display1`, `switch1`, etc.), `mlog schematic`, and `mlog compile --msch` — verified round-trip against real Mindustry `Schematics.read()` and `Schematics.place()`.

---

## Verification Summary
- `python tools/sync_src_mirror.py --check`: exit `0` (`68 mirrored targets + src/__init__.py shim`).
- `ruff check .` & `isort --check-only .`: **0 errors**.
- `mypy --python-version 3.13 mlog` & `3.11` & hand-maintained `.pyi` stubs: **0 errors** (`63` source files + `2` stubs).
- Pure-Python `--fast` suite + `verify_ci_fast_hygiene.py`: **`1,666/1,666` passed**, `0` skips.
- Real Mindustry `v160.9` JVM `--jvm` suite: **`766/766` passed**, `0` skips (**`2,432/2,432` total passed**).
- Isolated `0.13.0` wheel & sdist builds verified with `Metadata-Version: 2.4` (`License-Expression: MIT`, `License-File: LICENSE`), all 6 package `.pyi` stubs (including `mlog/arrays.pyi`), zero `src/` paths, zero runtime dependencies, and clean-venv smoke tests.

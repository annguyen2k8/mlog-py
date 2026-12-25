# Milestone B6.1 — Fix Volatile Intermediate Operand Double-Read

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Local `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by `4` local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Python `3.14.10`, Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, `mypy 2.4.1` (`--no-native-parser`), Mindustry **`v160.7`** JVM harness
- **Target Defect**: **B7-1** (`docs/MILESTONE_B7_FINAL_AUDIT.md`, §4.1 & Caveat `C4`)
- **Outcome**: **`PASS`** — Volatile `@*` intermediate operands in chained comparisons are now snapshotted **once before their first comparison use** and reused across both adjacent links in both condition and value contexts and under both `optimize=False` and `optimize=True`. All **`2,235 / 2,235`** tests pass (`0` skipped, `0` failures, `0` errors), including the new Mindustry `v160.7` JVM `@counter` double-read proof.

---

## 1. Root Cause

In `mlog/compiler.py:6459-6475` and identical mirror `src/compiler.py:6459-6475` (`_compile_chained_compare_condition`), the B6 implementation only checked whether `left_val` needed snapshotting at the start of each loop iteration:

- For an **initial** operand `e_0`, `left_val.startswith("@")` triggered `IRSet(snap, left_val)` before link `0`.
- For an **intermediate** operand `e_i` (`1 <= i < n`), `right_val = self._compile_compare_operand(right_node)` was passed directly to `_emit_compare_jump` for link `i - 1` **without** snapshotting. Only on the *next* iteration (`i`), when `e_i` became `left_val`, did `left_val.startswith("@")` emit `IRSet(snap, left_val)` for link `i`.

This affected **every** volatile `@*` intermediate operand in chained comparisons — including all `36` `Vars.*` tokens in `BUILTIN_VARIABLES_DATA` (every one of which starts with `@`) and `raw("@...")` expressions — across value context (`compile_expr`), condition context (`compile_condition`), negated conditions (`not (...)`), `and`/`or`/ternary (`ifexp`), and `while` loops, under both `optimize=False` and `optimize=True`.

Because the two adjacent instructions read the hardware register separately, a register that changes between instructions (e.g., `@time`/`@tick` across a tick boundary, `@unit`, or `@counter` on every instruction) could produce different values for link `i - 1` and link `i`, violating Python's once-only middle-operand evaluation contract.

---

## 2. Fix Applied

Identical `8`-line change in `mlog/compiler.py:6475-6484` and `src/compiler.py:6475-6484` inside `_compile_chained_compare_condition`:

```python
            right_val = self._compile_compare_operand(right_node)
            if (
                i < last_idx
                and type(right_node) is not ast.Constant
                and right_val.startswith("@")
            ):
                snap = self.new_temp(loc)
                self.instructions.append(IRSet(to=snap, from_=right_val, loc=loc))
                right_val = snap
            cmp_cls = type(op)
```

### Snapshot Ordering & Semantic Guarantees

1. **Before first comparison use**: Whenever `i < last_idx` and `right_val` starts with `@` (and is not an `ast.Constant`), `IRSet(snap, right_val)` is emitted immediately after compiling `right_node` and **before** link `i`'s `_emit_compare_jump`.
2. **Reused across every link referencing that operand**: `right_val` is replaced with `snap` (`__tmpN`) before link `i`, and at the end of the loop iteration `left_val = right_val` carries `__tmpN` into link `i + 1`.
3. **Never re-read or re-snapshotted**: On link `i + 1`, `not left_val.startswith("__tmp")` is `False`, so the original volatile `@*` register is never read or snapshotted again for that operand.
4. **Optimizer safety (`optimize=True`)**: `SingleUseTempPropagationPass` in `mlog/optimizer.py` both forbids forward-copy-propagating `@*` registers (line `921`) and only folds single-use temps (the snapshot temp is used by two links). `TempRegisterReusePass` preserves distinct `__tmpN` registers while adjacent volatile live ranges overlap (e.g., `0 < Vars.tick < Vars.time < 1e18`).
5. **Left-to-right & short-circuit preserved**: In `0 < Vars.tick < Vars.time < 1e18`, `@tick` is snapshotted before jump `0`, `@time` is snapshotted strictly between jump `0` and jump `1`, and failing link `0` skips reading `@time` entirely.
6. **No unnecessary snapshots**:
   - Ordinary chains (`a < b < c`): zero `set __tmp` snapshots.
   - Final-only volatile operand (`a < b < Vars.time`): zero snapshots; `@time` read once directly in the final jump.
   - Initial-only volatile operand (`Vars.time < b < c`): `@time` snapshotted once; `b` is not snapshotted.
7. **B6 mutation/strict-equality handling preserved**: `ast.Call` mutation snapshotting on `left_val`, `strictEqual` handling for `is`/`is not` (never emitting `notEqual`), binary comparisons, and `optimize=False` / `fold_constants=False` behavior are untouched.

---

## 3. Before / After IR

### Original B7-1 Reproduction: `from mlog import Vars; r = 0 < Vars.time < 1e18`

**Before (both `optimize=False` and `optimize=True`):**
```mlog
jump 5 greaterThanEq 0 @time
set __tmp0 @time
jump 5 greaterThanEq __tmp0 1e+18
set r 1
jump 6 always 0 0
set r 0
```

**After (both `optimize=False` and `optimize=True`):**
```mlog
set __tmp0 @time
jump 5 greaterThanEq 0 __tmp0
jump 5 greaterThanEq __tmp0 1e+18
set r 1
jump 6 always 0 0
set r 0
```

### Condition Context: `from mlog import Vars; if 0 < Vars.time < 1e18: r = 1`

**Before:**
```mlog
jump 4 greaterThanEq 0 @time
set __tmp0 @time
jump 4 greaterThanEq __tmp0 1e+18
set r 1
```

**After:**
```mlog
set __tmp0 @time
jump 4 greaterThanEq 0 __tmp0
jump 4 greaterThanEq __tmp0 1e+18
set r 1
```

### Multiple Volatile Intermediates: `r = 0 < Vars.tick < Vars.time < 1e18`

**Before (`optimize=True`):**
```mlog
jump 7 greaterThanEq 0 @tick
set __tmp0 @tick
jump 7 greaterThanEq __tmp0 @time
set __tmp0 @time
jump 7 greaterThanEq __tmp0 1e+18
set r 1
jump 8 always 0 0
set r 0
```

**After (both `optimize=False` and `optimize=True`):**
```mlog
set __tmp0 @tick
jump 7 greaterThanEq 0 __tmp0
set __tmp1 @time
jump 7 greaterThanEq __tmp0 __tmp1
jump 7 greaterThanEq __tmp1 1e+18
set r 1
jump 8 always 0 0
set r 0
```

### Strict `is not`: `r = None is not Vars.unit is not None`

**Before:**
```mlog
jump 5 strictEqual null @unit
set __tmp0 @unit
jump 5 strictEqual __tmp0 null
set r 1
jump 6 always 0 0
set r 0
```

**After:**
```mlog
set __tmp0 @unit
jump 5 strictEqual null __tmp0
jump 5 strictEqual __tmp0 null
set r 1
jump 6 always 0 0
set r 0
```

### Volatile Intermediate + Mutating Call: `r = 0 < Vars.time < f()`

**After (`optimize=True`):**
```mlog
jump 3 always 0 0
set __retval_f 100
set @counter __ret_f
set __tmp0 @time
jump 10 greaterThanEq 0 __tmp0
set __ret_f 7
jump 1 always 0 0
jump 10 greaterThanEq __tmp0 __retval_f
set r 1
jump 11 always 0 0
set r 0
```

---

## 4. Regression Tests Added

| File | Tests Added | Coverage |
| --- | --- | --- |
| `tests/test_chained_comparisons.py` | `test_volatile_intermediate_operand_single_read_b7_1` | Exact B7-1 `0 < Vars.time < 1e18` (value, condition, negated condition) and `0 < raw('@time') < 1e18` (value, condition) across all `4` `(fold_constants, optimize)` modes: asserts exactly `1` `@time` occurrence, snapshot `set __tmpN @time` before first comparison jump, and both jumps reuse `__tmpN`. |
| `tests/test_chained_comparisons.py` | `test_volatile_intermediate_longer_chains_and_multiple_operands` | `0 < Vars.tick < Vars.time < 1e18` (value + condition), `-1 < Vars.tick < Vars.time < Vars.counter < 1e18`, `None is not Vars.unit is not None`, `0 < Vars.time < f()`, `0 < Vars.time < Vars.time`, `Vars.time <= Vars.time <= Vars.time`, and `while 0 <= Vars.tick < 10:` across all `4` modes: exact read counts, distinct overlapping temps, strict left-to-right & short-circuit ordering. |
| `tests/test_chained_comparisons.py` | `test_no_unnecessary_snapshots_for_ordinary_and_edge_volatile_chains` | Ordinary `a < b < c` (zero snapshots), `a < b < Vars.time` (zero snapshots, single read in final jump), and `Vars.time < b < c` (single snapshot of `@time`, `b` not snapshotted). |
| `tests/test_chained_comparisons_jvm.py` | `test_volatile_intermediate_operands_jvm` | Real Mindustry `v160.7` JVM across all `4` modes: `@counter` double-read proof (`a = Vars.counter; target = a + 2; target == Vars.counter == target` in value and condition contexts, returning `1.0` where unfixed code reads `3.0` then `4.0` and returns `0.0`), plus `Vars.time`, `Vars.tick`, `Vars.unit`, and multi-volatile chains. |

---

## 5. Validation Results

| Check | Command | Exit | Result |
| --- | --- | :---: | --- |
| Focused chained-comparison tests | `env -u PYTHONPATH python -m unittest -v tests.test_chained_comparisons tests.test_chained_comparisons_jvm` | `0` | **`22 / 22 OK`** (`7.530s`, `0` skipped, `0` failures, `0` errors) |
| AO6 stub isolation regression tests | `env -u PYTHONPATH python -m unittest -v tests.test_imports_and_stub` | `0` | **`21 / 21 OK`** (`5.063s`, `0` skipped, `0` failures, `0` errors) |
| Full suite (incl. JVM `v160.7` tier) | `env -u PYTHONPATH python run_tests.py --all` | `0` | **`2,235 / 2,235 PASSED`** (`205.874s`, `0` skipped, `0` failures, `0` errors; `+4` vs B6/B7 `2,231`) |
| Ruff (repo-wide) | `ruff check .` | `0` | **`All checks passed!`** |
| `isort` (repo-wide) | `isort --check-only .` | `0` | **`Skipped 12 files`** |
| Whitespace / conflict check | `git diff --check` | `0` | Clean |
| Python 3.9 AST | `ast.parse(..., feature_version=(3, 9))` on `mlog/compiler.py`, `src/compiler.py`, `tests/test_chained_comparisons.py`, `tests/test_chained_comparisons_jvm.py` | `0` | **`PY39_AST_OK 4`** |
| `mypy` (`--no-native-parser`) | `mypy --no-native-parser --no-incremental --follow-imports=silent --explicit-package-bases mlog/compiler.py src/compiler.py run_tests.py tests/corpus/control_flow/short_circuit_ladder.py tests/test_chained_comparisons.py tests/test_chained_comparisons_jvm.py` | `1` | **`Found 740 errors in 2 files (checked 6 source files)`** — exact match to B6/B7 baseline (`370` each in `mlog/compiler.py` & `src/compiler.py`, **`0`** in the other `4` files) |
| Mirror parity | Byte comparison `mlog/` vs `src/` | `0` | `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `diff -u mlog/compiler.py src/compiler.py` = `0` lines (`MLOG_COMPILER_EQ_SRC=True`) |
| Public API | `mlog.__version__`, `mlog.__all__` | `0` | `VERSION=0.10.0`, `ALL_LEN=150`, `SORTED=True` |
| Temp leaks | `ls -d /data/data/com.termux/files/usr/tmp/mlog_stubs_*` | `0` | `B6_1_TEMP_LEAKS=0` |

### Generated Stub Integrity (All `7 / 7` Unchanged Post-Suite)

Verified identical SHA-256 hashes, byte sizes, and `st_mtime_ns` timestamps both before edits and after `run_tests.py --all`:

| Generated Stub | Size (B) | `st_mtime_ns` | SHA-256 |
| --- | ---: | ---: | --- |
| `mlog.pyi` | `68802` | `1798129859818333585` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` |
| `mlog/__init__.pyi` | `68802` | `1798129859818333585` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` |
| `src/mlog.pyi` | `68802` | `1798129859818333585` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` |
| `mlog/mlog_registry.pyi` | `18809` | `1798129859818333585` | `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33` |
| `src/mlog_registry.pyi` | `18809` | `1798129859818333585` | `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33` |
| `mlog/content/__init__.pyi` | `42988` | `1798129859826333585` | `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf` |
| `src/content/__init__.pyi` | `42988` | `1798129859826333585` | `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf` |

---

## 6. Remaining Limitations (Unchanged from B6 / B7)

1. **`in` / `not in` operators**: Unsupported in Mindustry Logic; rejected at parse time with `CompileError`.
2. **Multi-link constant folding**: `_fold_compare` intentionally leaves multi-link chains unfolded (subexpressions inside chains still fold normally).
3. **`0 / 0` / `NaN` on Mindustry `v160.7`**: Coerced to `null` by the engine.
4. **Immutable `@*` content enums**: Tokens starting with `@` from content registries (e.g., `Items.copper` -> `@copper`) share the `@` prefix and are harmlessly snapshotted if used in an intermediate position; keeping the guard simple (`right_val.startswith("@")`) avoids maintaining a separate volatile-token allowlist and matches the existing `left_val` guard.
5. **Local toolchain caveats**: Termux runs Python `3.14.10` (Python `3.9` checked via AST only) and `mypy 2.4.1` requires `--no-native-parser`.
6. **Release-workflow caveats from B7 (`C1`–`C3`, `C5`–`C10`)**: Uncommitted AO5–B6.1 working tree on `b8b6b8a...` (`4` commits ahead of `origin/main`), `0.10.0` already published on PyPI, no remote CI run yet on post-`v0.10.0` commits / Python `3.9` runtime, Ruff/`isort` not yet wired into `ci.yml`, latent `B017` `message`/`cutscene` cases, B3/B4 minor doc citation drift, and legacy `typing.*` in generated `.pyi` templates.

---

## 7. Git State & Boundary Confirmation

- Local `HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`).
- Pre-B6.1 working tree: `243` entries (`228 M`, `15 ??`), `STAGED=0`.
- Post-B6.1 working tree (before adding this report): `243` entries (`228 M`, `15 ??`), `STAGED=0` (all `4` edited files were already modified/untracked in the AO5–B7 working tree).
- Post-report working tree (incl. this new report): `244` entries (`228 M`, `16 ??`), `STAGED=0`.
- `AGENTS.md`: untouched (`AGENTS_DIFF=0`).
- `../Mindustry`: untouched (`MINDUSTRY_STATUS=0`).
- All `7/7` generated `.pyi` stubs: untouched (exact SHA-256, byte size, and `st_mtime_ns`).
- No existing user changes were overwritten or discarded.
- No staging, committing, pushing, tagging, releasing, or uploading was performed.

---

## 8. Final Verdict

**`PASS`** — Defect **B7-1** (`0 < Vars.time < 1e18` and all other volatile `@*` intermediate operands in chained comparisons) is fixed cleanly and identically in `mlog/compiler.py` and `src/compiler.py`, proven via IR assertions and a Mindustry `v160.7` JVM `@counter` regression test across all `4` `(fold_constants, optimize)` modes, and verified by **`2,235 / 2,235`** passing tests, `ruff check .` exit `0`, `isort --check-only .` exit `0`, `mypy` baseline match (`740`), mirror parity, and `7/7` untouched generated `.pyi` stubs.

# Milestone B6 — Native Chained Comparisons Support

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Python `3.14.10`, Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, `mypy 2.4.1` (`--no-native-parser`), Mindustry **`v160.7`** JVM harness
- **Outcome**: **`PASS`** — Native Python chained-comparison support (`ast.Compare` with `len(ops) >= 2`) is implemented in `mlog/compiler.py` and identical mirror `src/compiler.py` with left-to-right, at-most-once, short-circuit, mutation-safe evaluation and strict `is`/`is not` semantics. `tests/corpus/control_flow/short_circuit_ladder.py` was updated to `(a < b < c)` eliminating the final repo-wide Ruff diagnostic (`PLR1716`: **`1 -> 0`**; `ruff check .` exits **`0`**). Full suite passes **`2,231 / 2,231`** (`0` skipped, `0` failures, `0` errors).

---

## 1. Audit Findings

- **Parser (`mlog/parser.py`, `src/parser.py`)**:
  - `_validate_expr` (lines `583-596`) and `visit_Compare` (lines `1250-1263`) already accept arbitrary-length `ast.Compare` chains, reject f-strings in any operand position, and restrict operators to `_ALLOWED_CMPOP_TYPES = {Eq, NotEq, Lt, LtE, Gt, GtE, Is, IsNot}`.
  - Unsupported operators (`in`, `not in`) are already rejected via `_reject_unsupported(op)` with `CompileError` (`unsupported Python feature: In` / `NotIn`).
- **Compiler (`mlog/compiler.py`, `src/compiler.py`)**:
  - `compile_expr` and `compile_condition` previously rejected `len(ops) != 1 or len(comparators) != 1` with `CompileError("chained comparisons are not supported")`.
  - `_is_pure_expression` (line `325`) returns `False` for chained `ast.Compare`, so `compile_if_exp` (ternary) automatically uses the branching, short-circuiting path via `compile_condition`.
  - `_condition_rotation_cost` (line `6699`) returns `None` for chained `ast.Compare`, so `while` loops safely use the pre-test fallback layout (`rotate=False`), never duplicating the chain.
  - `_fold_compare` (line `1021`) folds only binary comparisons (`len(ops) == 1`); subexpressions inside chains are still folded by `ConstantFolder._fold_expr`, while the chain itself is left intact to preserve short-circuit, mixed-type, `NaN`, and `is` semantics.
  - `ast.Assign` / `ast.AugAssign` bool-array normalization (lines `5857`, `6172`) already recognizes `ast.Compare` as producing boolean `0`/`1`.
  - `_expr_may_read_var` (line `1252`) and `_collect_var_reads` (line `7181`) already walk `node.left` and all `node.comparators`.
- **Decompiler (`mlog/decompiler/expression.py`, `mlog/decompiler/dsl_symbols.py`)**:
  - Already handles multi-link `ast.Compare` nodes and precedence parenthesization.
- **Metadata / Stubs**:
  - No opcode, signature, registry, or `.pyi` stub changes were required.

---

## 2. Lowering Design & Semantic Guarantees

For a chained comparison `e_0 op_0 e_1 op_1 ... op_{n-1} e_n` (`n = len(ops) >= 2`), implemented via four cohesive helpers in `mlog/compiler.py` (byte-identical in `src/compiler.py`):

1. **`_expr_may_mutate(expr)`**: Iteratively checks whether evaluating `expr` contains any `ast.Call` (covering user functions and `raw(...)`).
2. **`_compile_compare_operand(node)`**: Shared operand helper using the direct `ast.Name` / safe 64-bit `ast.Constant(int)` fast path when no arrays are declared, falling back to `compile_expr(node)`. Uses `isinstance` narrowing on final AST leaf nodes (`ast.Name`, `ast.Constant`).
3. **`_emit_compare_jump(cmp_cls, left_val, right_val, true_label, false_label, loc, *, error_node)`**: Shared branch emitter used by both binary and chained comparisons. Preserves the existing `strictEqual` + skip-jump inversion for `ast.Is` / `ast.IsNot` so Mindustry's `0 not null` bug never triggers on any link in a chain.
4. **`_compile_chained_compare_condition(node, true_label, false_label)`**:
   - Validates `len(ops) == len(comparators) >= 1` and every `type(op)` is in `CMP_OP_MAP`; otherwise raises `CompileError`.
   - Allocates `f_lbl = false_label` if provided, else a fresh `__cmp_chain_false_<k>` label.
   - Evaluates `e_0` once into `left_val`.
   - For each link `i, (op, right_node)`:
     - **Mutation / volatile-register snapshot**: Before evaluating `right_node`, if `left_val` is not already a fresh compiler temporary (`__tmp*`) and `left_node` is not an `ast.Constant`, and either `left_val.startswith("@")` or `_expr_may_mutate(right_node)`, emits `IRSet(snap, left_val)` into a fresh temp `snap` and advances `left_val = snap`. Mutations inside `e_{i+1}` cannot retroactively alter `e_i` (verified on JVM for both `a < b < bump()` mutating `b` and `a < bump() < c` mutating `a`, under both `optimize=False` and `optimize=True`).
     - Evaluates `right_node` once into `right_val`.
     - Intermediate links (`i < n - 1`) jump to `f_lbl` when false, short-circuiting all later operands.
     - Final link jumps according to `(true_label, false_label)`.
     - Advances `left_node = right_node`, `left_val = right_val` without re-evaluating `right_node`.
   - Emits `IRLabel(f_lbl)` when a local false label was allocated.
5. **Value-context lowering (`compile_expr`)**:
   - Uses `elif isinstance(expr, ast.Compare):` for clean mypy narrowing.
   - Reuses `_compile_chained_compare_condition(expr, true_label=None, false_label=false_lbl)`, emitting `1` on fall-through and `0` at `false_lbl`.
   - `dest` is written only after all links evaluate or short-circuit, so aliased assignments (`a = a < b < c`, `b = a < b < c`, `c = a < b < c`) never clobber live operands prematurely.
6. **Binary comparisons & `optimize=False` preserved**:
   - `len(ops) == 1` paths emit identical mlog instructions (verified by regression test `test_binary_compare_codegen_regression`).
   - Standard `IRSet` / `IRJump` / `IRLabel` primitives integrate cleanly with `SingleUseTempPropagationPass` and `TempRegisterReusePass` (verified under all 4 combinations of `fold_constants in {False, True}` × `optimize in {False, True}`).

---

## 3. Changes Made

| File | Change |
| --- | --- |
| `mlog/compiler.py` | Added `_expr_may_mutate`, `_compile_compare_operand`, `_emit_compare_jump`, `_compile_chained_compare_condition`; enabled chained `ast.Compare` in `compile_expr` and `compile_condition` with `isinstance` narrowing on `ast.Compare`, `ast.Name`, `ast.Constant`. |
| `src/compiler.py` | Byte-identical mirror of `mlog/compiler.py`. |
| `tests/corpus/control_flow/short_circuit_ladder.py` | Line `6`: updated `(a < b and b < c)` to `(a < b < c)`, resolving `PLR1716` natively without suppression. |
| `run_tests.py` | Registered `"test_chained_comparisons_jvm"` in `JVM_TEST_MODULES`. |
| `tests/test_chained_comparisons.py` | New pure-Python suite (`11` tests): all 8 operators, mixed/multi-link chains, `is`/`is not` never emitting `notEqual`, exactly-once & short-circuit IR checks, mutation snapshot IR, conditions/boolops/ternary/while/nested, target aliasing, binary regression, constant subexpression folding, `LocalArray`/`BlockArray`/bool-array assign, unsupported operators (`in`/`not in`), f-strings, malformed AST nodes, and emitter check. |
| `tests/test_chained_comparisons_jvm.py` | New Mindustry v160.7 JVM differential suite (`7` tests × 4 `fold`/`opt` modes): differential matrix across basic/mixed/4-link chains vs Python, side-effect order/exactly-once/short-circuit (including constant-false prefix), mutation snapshotting, `is`/`is not` with `0` and `None`, target aliasing & `while`, `BlockArray` & `bool` array, and `short_circuit_ladder.py` (original + false variant). |
| `docs/MILESTONE_B6_CHAINED_COMPARISONS.md` | This report. |
| `docs/HANDOFF.md`, `.agents/memory/handoff.md` | Updated handoffs. |

---

## 4. Validation Results

| Check | Command / Method | Result |
| --- | --- | --- |
| Focused comparison suites | `env -u PYTHONPATH python -m unittest -v tests.test_chained_comparisons tests.test_chained_comparisons_jvm` | **`18 / 18 OK`** (`8.361s`, `0` skipped, `0` failures, `0` errors) |
| Full suite (incl. 21 stub tests + 18 new comparison tests) | `env -u PYTHONPATH python run_tests.py --all` | **`2,231 / 2,231 PASSED`** (`208.70s`, `0` skipped, `0` failures, `0` errors) |
| Ruff (repo-wide) | `ruff check .` | exit **`0`**, **`All checks passed!`** (`PLR1716`: **`1 -> 0`**) |
| `isort` | `isort --check-only .` | exit **`0`**, **`Skipped 12 files`** |
| `git diff --check` | `git diff --check` | exit **`0`** |
| Python 3.9 AST | `ast.parse(..., feature_version=(3, 9))` on all `6` modified/new `.py` files | **`PY39_AST_OK 6`** |
| `mypy` (`--no-native-parser`) | `mypy --no-native-parser --no-incremental --follow-imports=silent --explicit-package-bases` on all `6` modified/new `.py` files | **`740` errors in `2` files** (`mlog/compiler.py`: `370`, `src/compiler.py`: `370` — down **`8`** from B5 baseline `748`); **`0` errors** in `run_tests.py`, `short_circuit_ladder.py`, `test_chained_comparisons.py`, and `test_chained_comparisons_jvm.py` |
| Mirror parity | `mlog/` vs `src/` byte compare | `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `ENTRY_EQ=True`, `COMPILER_EQ=True` |
| Public API | `mlog.__all__` | **`150`** sorted symbols (`SORTED=True`) |

*Pre-typing-cleanup run note:* An earlier `run_tests.py --all` run prior to the `isinstance` / `CompileError` import narrowing also passed **`2,231 / 2,231`** (`194.55s`); the final numbers above are from the post-cleanup run matching the exact files on disk.

---

## 5. Generated Stub Integrity (All 7 Files Unchanged)

Verified SHA-256 hashes, byte sizes, and `st_mtime_ns` timestamps identical to the AO6/B5 baseline after the full `2,231`-test run:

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

## 6. Known Limitations & Unresolved Items

1. **`in` / `not in` operators**: Unsupported in Mindustry Logic; rejected at parse time with `CompileError` (`unsupported Python feature: In` / `NotIn`).
2. **Constant folding of chains**: `_fold_compare` intentionally leaves multi-link chains unfolded to avoid unsound folding across short-circuit side effects, mixed types, non-finite values, and `True is 1` (constant subexpressions inside chains still fold normally).
3. **Non-finite (`0 / 0`) / `NaN` behavior on Mindustry v160.7**: Empirically probed on v160.7: Mindustry coerces `0 / 0` to `null` (so `a = 1; b = 0 / 0; c = 5; a < b < c` evaluates to `0.0` in both condition and value contexts). Inverse conditional jumps (`greaterThanEq`, etc.) remain consistent with existing binary `if a < b:` behavior in `mlog-py`.
4. **Volatile / external mutation caveat**: `_expr_may_mutate` conservatively treats any `ast.Call` as potentially mutating and always snapshots `@*` registers; `BlockArray` writes inside a user function are covered by `ast.Call`, while direct `raw(...)` calls are also covered.
5. **Environment caveats (unchanged)**:
   - Termux runs Python `3.14.10` (Python 3.9 compatibility checked statically via `ast.parse(..., feature_version=(3, 9))`).
   - Termux `mypy 2.4.1` requires `--no-native-parser`.
6. **Deferred unrelated items (unchanged)**:
   - Latent `B017` `message`/`cutscene` cases and B3 §4.7 citation inaccuracy remain separate.

---

## 7. Git State & Boundary Confirmation

- `HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`)
- `STAGED=0` (`git diff --cached` empty).
- `AGENTS.md`: untouched (`0` diff lines).
- `../Mindustry`: untouched (`0` status lines).
- All `7` generated `.pyi` stubs: untouched (identical SHA-256, byte size, and `st_mtime_ns`).
- `git status --short` (before updating `HANDOFF.md` / `handoff.md`, incl. this report): `242` entries (`228 M`, `14 ??`).
- No staging, committing, pushing, tagging, releasing, or uploading was performed.

---

## 8. Final Verdict

**`PASS`** — Native Python chained comparisons are implemented with exact left-to-right, at-most-once, short-circuit, mutation-safe evaluation and strict `is`/`is not` semantics across Mindustry v160.7 and both `optimize=False`/`True` and `fold_constants=False`/`True`. **`ruff check .` exits `0` (`0` diagnostics repository-wide)**, `isort --check-only .` exits `0`, `mypy` drops to `740` (below the `748` B5 baseline, `0` in all new/test files), mirror parity and all `7/7` generated stub hashes match exactly, and **`run_tests.py --all` passes `2,231 / 2,231` (`0` skipped, `0` failures, `0` errors)**.

# Milestone B4.4 — Manual Cleanup (Group 4)

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (`--no-native-parser --no-incremental --follow-imports=silent` due Termux `ast_serialize.abi3.so` `dlopen` issue)
- **Scope**: Milestone **B4.4 (Group 4 only)** — `290` diagnostics across `14` rules and `80` distinct files (`20` `mlog/` + `20` `src/` exact byte-identical mirrors, `38` `tests/`, `2` `tools/`). Stopped `PLR1716` (`1`), B4.3 retained `# noqa` directives (`B010`: `2`, `SIM114`: `8`), latent B017 `message`/`cutscene` cases, B5 (`UP006`: `4,023`, `UP035`: `304`), AO6 (`tests/test_imports_and_stub.py`), all `7` generated `.pyi` stubs, all `4` hand-maintained `.pyi` stubs, `AGENTS.md`, and `../Mindustry` were **not** modified.
- **Outcome**: **`290 / 290` B4.4 diagnostics resolved (`0` retained, `0` new `# noqa` directives added)** across **`80` distinct files** with zero blanket `ruff --fix`, unsafe autofixes, or repository-wide rewrites.
  - Also resolved **`5` newly exposed collateral `RUF059` diagnostics** surfaced after renaming shadowing variables (`mlog/metadata.py:841`, `src/metadata.py:841`, `tests/test_milestone_d_jvm.py:107`, `tests/test_unit_namespace.py:442`).
  - Total Ruff diagnostics dropped **`4,618 -> 4,328` (`-290` exact)**; remaining diagnostics are exclusively B5 (`UP006`: `4,023`, `UP035`: `304`) and stopped `PLR1716` (`1`).
  - **Mid-task defect caught and fixed:** During the `SIM102` edit in `mlog/compiler.py` (and `src/compiler.py`), a non-unique `Target` pattern accidentally matched a second `if literal_idx is not None:` block at line `5876` whose sibling `abs_addr` write path was indented inside the error branch. The full safe suite immediately caught all `16` resulting failures; line `5876` was restored in both mirrors, the `5` affected modules passed **`158/158 OK`**, and the full safe suite was re-run cleanly (**`2,192/2,192 OK`**).
  - **Overall Verdict: `PASS`** (with pre-existing caveats documented: AO6 live stub mutation, uncommitted accumulated tree, stopped `PLR1716`, latent B017 `message`/`cutscene` cases, and Termux `mypy --no-native-parser`).

---

## 1. Baseline Reconciliation (Post-B4.3 State)

Before editing, fresh verification confirmed the exact post-B4.3 baseline:

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main` (uncommitted working tree accumulates AO5 + B1 + B2 + B3 + B4.1 + B4.2 + B4.3; `0` staged files).
- `ruff check . --statistics` -> exit `1`, **`4,618`** errors (`35` safe fixable, `4,230` unsafe).
- Exact Group 4 inventory (`b4_4_baseline.json`): **`290`** diagnostics across **`80`** files — exact match to prompt specification:
  - `RUF059`: `102`, `SIM102`: `90`, `ISC004`: `27`, `RUF015`: `14`, `C414`: `12`, `SIM117`: `10`, `SIM103`: `10`, `FLY002`: `7`, `PIE810`: `5`, `SIM211`: `4`, `RUF046`: `3`, `SIM113`: `2`, `SIM401`: `2`, `SIM210`: `2`.
- `ruff check . --select I001` -> exit `0` (`All checks passed!`); `isort --check-only .` -> exit `0` (`Skipped 12 files`); `git diff --check` -> exit `0`.
- All `7` generated `.pyi` stub SHA-256 hashes matched baseline; `AGENTS.md` and `../Mindustry` untouched.

---

## 2. Per-Rule Diagnostic Counts & Exact Reductions

| Rule | Baseline (Before B4.4) | After B4.4 | Delta | Collateral | Resolution Summary |
| --- | ---: | ---: | ---: | --- | --- |
| `RUF059` (`unused-unpacked-variable`) | `102` | **`0`** | **`-102`** | **`+5` exposed & resolved** | Prefixed unused unpacked vars with `_<name>` across `4` mirror pairs + `23` test files, preserving unpacking arity, side effects, and self-documentation. |
| `SIM102` (`collapsible-if`) | `90` | **`0`** | **`-90`** | `0` | Collapsed nested `if`/`elif` conditions manually across `12` mirror pairs + `test_milestone_u_compat.py` + `tools/build_harness.py`, preserving branch ordering, `or` precedence parens, `# type: ignore[union-attr]`, and `brace_stack.pop()` short-circuit order. |
| `ISC004` (`implicit-string-concatenation-in-collection-literal`) | `27` | **`0`** | **`-27`** | `0` | Added explicit `+` between multi-line literal string chunks inside tuple literals across `4` test files (byte-identical constant-folded strings). |
| `RUF015` (`unnecessary-iterable-allocation-for-first-element`) | `14` | **`0`** | **`-14`** | `0` | Replaced `[...][0]` with `next(...)` across `4` test files (none catch `IndexError`; missing match still fails loudly with `StopIteration`). |
| `C414` (`unnecessary-double-cast-or-process`) | `12` | **`0`** | **`-12`** | `0` | Removed redundant `list()` inside `sorted(...)` in `mlog/__init__.py`/`src/mlog.py` (`__all__ = sorted(MLOG_EXPORTS)`), `metadata.py` pair, `decompiler/sourcemap.py` pair (`sorted(set(...))`), and `tests/content_verification_harness.py` (`sorted(current.keys())`). |
| `SIM117` (`multiple-with-statements`) | `10` | **`0`** | **`-10`** | `0` | Merged nested `with` statements using Python 3.9-compatible comma/backslash syntax (no parenthesized multi-line `with (...)`) across `3` test files. |
| `SIM103` (`needless-bool`) | `10` | **`0`** | **`-10`** | `0` | Returned boolean conditions directly across `4` mirror pairs (`compiler.py`, `decompiler/instruction.py`, `decompiler/naming.py`, `decompiler/structured_ir.py`). |
| `FLY002` (`static-join-to-f-string`) | `7` | **`0`** | **`-7`** | `0` | Replaced literal `"\n".join([...])` with parenthesized explicit `+` concatenated string literals (avoiding `ISC004` inside tuples) in `test_loop_codegen.py` & `test_loop_jvm_differential.py`. |
| `PIE810` (`multiple-starts-ends-with`) | `5` | **`0`** | **`-5`** | `0` | Combined repeated `.startswith(...)` checks into tuple arguments in `content_dataflow.py` pair, `optimizer.py` pair, and `tools/benchmark_compiler.py`. |
| `SIM211` (`if-expr-with-false-true`) | `4` | **`0`** | **`-4`** | `0` | Replaced `False if invert else True` with `not invert` in `decompiler/dataflow.py` pair. |
| `RUF046` (`unnecessary-cast-to-int`) | `3` | **`0`** | **`-3`** | `0` | Dropped redundant `int(...)` around `math.floor(float(value))` (`metadata.py` pair) and `round(f)` (`test_loop_jvm_differential.py`); Python 3 returns `int` directly. |
| `SIM113` (`enumerate-for-loop`) | `2` | **`0`** | **`-2`** | `0` | Replaced manual `loop_counter = 0` / `loop_counter += 1` with `enumerate(loops_by_header_id.items())` in `decompiler/structurer.py` pair. |
| `SIM401` (`if-else-block-instead-of-dict-get`) | `2` | **`0`** | **`-2`** | `0` | Replaced `label_table[node.target] if node.target in label_table else node.target` with `label_table.get(node.target, node.target)` in `validator.py` pair. |
| `SIM210` (`if-expr-with-true-false`) | `2` | **`0`** | **`-2`** | `0` | Replaced `True if invert else False` with `bool(invert)` in `decompiler/dataflow.py` pair. |
| **B4.4 subtotal (14 rules)** | **`290`** | **`0`** | **`-290`** | **`+5` resolved** | **Zero retained B4.4 diagnostics; zero new `# noqa` comments** |
| `PLR1716` (stopped fixture, untouched) | `1` | **`1`** | `0` | `0` | `tests/corpus/control_flow/short_circuit_ladder.py:6` (compiler rejects chained comparisons). |
| `UP006` (B5, untouched) | `4,023` | **`4,023`** | `0` | `0` | Exact unchanged. |
| `UP035` (B5, untouched) | `304` | **`304`** | `0` | `0` | Exact unchanged. |
| **`ruff check . --statistics` total** | **`4,618`** | **`4,328`** | **`-290`** | `0` net | **Exact (`4,618 - 290 = 4,328`)** |
| Ruff safe fixable (`--fix`) | `35` | **`35`** | `0` | `0` | Exact (`34` `UP035` + `1` `PLR1716`). |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,230` | **`4,023`** | **`-207`** | `0` | Exact (`4,023` `UP006` only). |

---

## 3. Intentionally Retained & Collateral Diagnostics

- **B4.4 diagnostics intentionally retained:** **`0`**. All `290` diagnostics were cleanly resolved without sacrificing semantics, readability, Python 3.9 compatibility, or `mypy` narrowing.
- **Collateral `RUF059` exposed and resolved (`+5`):** Prefixing previously shadowed variables uncovered 5 earlier unused unpackings in the same functions:
  - `mlog/metadata.py:841` & `src/metadata.py:841`: `dest, cond, a, b = args` -> `_dest, cond, a, b = args` (previously shadowed by line `847`).
  - `tests/test_milestone_d_jvm.py:107`: `py, orig_r, rt_r = ...` -> `py, _orig_r, rt_r = ...` (previously shadowed by line `121`).
  - `tests/test_unit_namespace.py:442`: `a, b = ulocate.ore("@copper")` -> `_a, _b = ulocate.ore("@copper")` (previously shadowed by line `445`).
- **Pre-existing exclusions preserved untouched:**
  - `PLR1716` (`1`): `tests/corpus/control_flow/short_circuit_ladder.py:6`.
  - B4.3 `# noqa` directives: `B010` (`2`, `content_dataflow.py:270` pair) and `SIM114` (`8`, `compiler.py:885`, `content_dataflow.py:1633,2456`, `content_validator.py:868` pairs).
  - B017 latent `message`/`cutscene` cases (`tests/test_tier4_messaging_and_cutscene.py:255,260`).
  - B5 `UP006` (`4,023`) and `UP035` (`304`).
  - Note on `mlog/__init__.py:209` / `src/mlog.py:209`: `__all__ = sorted(list(MLOG_EXPORTS))` -> `__all__ = sorted(MLOG_EXPORTS)` (`C414`). Produces the identical sorted `list[str]` with `150` symbols.

---

## 4. File-by-File Change Summary (`80` Distinct Files)

### `mlog/` + byte-identical `src/` mirror pairs (`20` pairs = `40` files)
- `__init__.py` / `src/mlog.py`: `C414` (`sorted(MLOG_EXPORTS)`), `RUF059` (`_count`)
- `comments.py`: `RUF059` (`_c_end`, `_c_e`)
- `compiler.py`: `SIM103` (`2`), `SIM102` (`15`, with line `5876` non-collapsible `abs_addr` write guard restored)
- `content_dataflow.py`: `PIE810` (`1`), `RUF059` (`1`: `_reason`), `SIM102` (`9`, including the `3` collateral pairs from B4.3 at `3848`, `6869`, `7327`)
- `content_explain.py`: `SIM102` (`2`)
- `content_validator.py`: `SIM102` (`1`)
- `decompiler/cfg.py`: `SIM102` (`1`)
- `decompiler/dataflow.py`: `SIM210` (`1`), `SIM211` (`2`), `SIM102` (`1`)
- `decompiler/dsl_symbols.py`: `SIM102` (`1`)
- `decompiler/function_analyzer.py`: `SIM102` (`2`)
- `decompiler/instruction.py`: `SIM103` (`1`)
- `decompiler/naming.py`: `SIM103` (`1`)
- `decompiler/sourcemap.py`: `C414` (`3`)
- `decompiler/structured_ir.py`: `SIM103` (`1`)
- `decompiler/structurer.py`: `SIM113` (`1`), `SIM102` (`3`)
- `extract_content.py`: `SIM102` (`2` collapsed into single `elif` preserving `brace_stack.pop()` short-circuit order)
- `metadata.py`: `RUF046` (`1`), `RUF059` (`1` + `1` collateral), `C414` (`1`)
- `optimizer.py`: `PIE810` (`1`), `SIM102` (`4`)
- `parser.py`: `SIM102` (`3`)
- `validator.py`: `SIM401` (`1`)

### `tests/` (`38` files)
- `content_verification_harness.py`: `C414` (`2`)
- `test_content_cache.py`: `SIM117` (`2`)
- `test_cross_module_interprocedural.py`: `RUF015` (`11`)
- `test_harness_classpath.py`: `SIM117` (`7`, Python 3.9 backslash continuation where multi-line)
- `test_interprocedural_dataflow.py`: `RUF015` (`1`)
- `test_lattice_diagnostic_provenance.py`: `RUF015` (`1`)
- `test_loop_codegen.py`: `FLY002` (`4`)
- `test_loop_jvm_differential.py`: `RUF046` (`1`), `FLY002` (`3`)
- `test_milestone_k_intrinsics.py`: `SIM117` (`1`)
- `test_milestone_n_execution_fidelity.py`: `ISC004` (`3`)
- `test_milestone_n_jvm.py`: `ISC004` (`10`)
- `test_milestone_p_jvm.py`: `ISC004` (`10`)
- `test_milestone_p_roundtrip_audit.py`: `ISC004` (`4`)
- `test_milestone_u_compat.py`: `SIM102` (`1`)
- `test_select_and_ternary.py`: `RUF015` (`1`)
- `RUF059` (`23` test files, `92` baseline + `2` collateral): `test_bitwise_support.py` (`4`), `test_block_array.py` (`2`), `test_cli_decompile_stdin.py` (`10`), `test_constant_folding.py` (`2`), `test_corpus_hardening.py` (`5`), `test_decompiler_full_coverage.py` (`9`), `test_fstring_formatting.py` (`1`), `test_local_array.py` (`1`), `test_milestone_d_jvm.py` (`1` + `1`), `test_milestone_f_jvm.py` (`1`), `test_noop.py` (`5`), `test_p7_remediation_jvm.py` (`1`), `test_p8_remediation_jvm.py` (`16`), `test_phase1c.py` (`3`), `test_phase1d.py` (`4`), `test_phase2_control_flow.py` (`1`), `test_phase2_golden.py` (`1`), `test_phase2_semantics.py` (`1`), `test_print_buffer_semantics.py` (`5`), `test_source_mapping.py` (`3`), `test_unified_array.py` (`2`), `test_unit_namespace.py` (`5` + `2`), `test_ux_and_cli_compile_stdin.py` (`9`).

### `tools/` (`2` files)
- `benchmark_compiler.py`: `PIE810` (`1`)
- `build_harness.py`: `SIM102` (`1`)

---

## 5. Mypy Baseline Comparison (`--no-native-parser`)

Invocation: `mypy --no-native-parser --no-incremental --follow-imports=silent` across all `21` modified `.py` file groups (`41` files):

| Group | Baseline (errors) | Post-B4.4 (rc / errors) | Newly Introduced | Notes |
| --- | ---: | :---: | :---: | --- |
| `mlog_init` (`mlog/__init__.py`, `src/mlog.py`) | `0` | `0` / `0` | `0` | Exact match |
| `comments` | *(untyped)* | `1` / `2` | `0` | Pre-existing `var-annotated` on `comments_by_line` L70; edited L91/L117 clean |
| `compiler` *(re-checked post-fix)* | `748` | `1` / `748` | `0` | Exact match to B4.3 (`748`) |
| `content_dataflow` | `0` | `0` / `0` | `0` | Exact match |
| `content_explain` | `0` | `0` / `0` | `0` | Exact match |
| `content_validator` | `0` | `0` / `0` | `0` | Exact match |
| `decompiler_cfg` | `0` | `0` / `0` | `0` | Clean |
| `decompiler_dataflow` | `14` | `1` / `14` | `0` | Exact match to B4.3 (`14`) |
| `decompiler_dsl_symbols` | `14` | `1` / `14` | `0` | Exact match to B4.2 (`800 - 748 - 38 = 14`) |
| `decompiler_function_analyzer` | `16` | `1` / `16` | `0` | Exact match to B4.1 (`16`) |
| `decompiler_instruction` | `0` | `0` / `0` | `0` | Clean |
| `decompiler_naming` | *(pre-existing)* | `1` / `4` | `0` | `0` errors on edited L79 |
| `decompiler_sourcemap` | `0` | `0` / `0` | `0` | Exact match to B4.1 (`0`) |
| `decompiler_structured_ir` | `0` | `0` / `0` | `0` | Clean |
| `decompiler_structurer` | `48` | `1` / `48` | `0` | Exact match to B3R/B4.1 (`24` each) |
| `extract_content` | `0` | `0` / `0` | `0` | Exact match to B4.1 (`0`) |
| `metadata` | `6` | `1` / `6` | `0` | Exact match to B4.3 (`6`) |
| `optimizer` | `434` | `1` / `434` | `0` | Exact match to B4.3 (`434`) |
| `parser` | `186` | `1` / `186` | `0` | Exact match to B4.3 (`186`) |
| `validator` | *(pre-existing)* | `1` / `46` | `0` | Pre-existing `IRNode` attr errors; `0` errors on edited L496 |
| `test_u_compat` | `7` | `1` / `7` | `0` | Exact match to B4.3 (`7`) |

**Zero newly introduced `mypy` diagnostics across all `41` checked files.**

---

## 6. Validation Results

1. **Ruff total & per-rule:** `4,618 -> 4,328` (`-290` exact), exit `1`; safe fixable `35`, unsafe fixable `4,023`.
2. **`ruff check . --select SIM102,RUF059,ISC004,RUF015,C414,SIM117,SIM103,FLY002,PIE810,SIM211,RUF046,SIM113,SIM401,SIM210`:** exit `0`, **`All checks passed!`**.
3. **`ruff check . --select I001`:** exit `0`, **`All checks passed!`**.
4. **`isort --check-only .`:** exit `0`, **`Skipped 12 files`**.
5. **`git diff --check`:** exit `0` (clean).
6. **Python 3.9 AST (`ast.parse(..., feature_version=(3, 9))`):** **`207/207 OK`** (`BAD=[]`) across all modified `.py` and `.pyi` files.
7. **Mirror parity & public API:**
   - `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `ENTRY_EQ=True`.
   - Line 11: `'_cli_print = builtins.print'`, line 105: `'    _rt_print as print,'`, line 209: `'__all__ = sorted(MLOG_EXPORTS)'`, `len(mlog.__all__) = 150`, `ALL_IS_SORTED_LIST = True`.
8. **Stub SHA-256 verification (all `7` generated + `4` hand-maintained unchanged vs post-B4.3):**
   - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
   - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
   - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
   - `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`: `91b49f636787e55b160ca4537f2ca6235e09fe66795054e93396d1accf878b37`
   - `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`: `49a3335f45374cc29860a281e47f4d5ea36440a55883117fe8c1bbc4caf8d9bb`
9. **Focused tests:**
   - Batch 1 (`test_loop_codegen`, `test_source_mapping`, `test_decompiler_full_coverage`, `test_milestone_u_compat`, `test_public_api_contracts`): **`81/81 OK`** (`37.215s`).
   - Batch 2 (`test_cross_module_interprocedural`, `test_interprocedural_dataflow`, `test_lattice_diagnostic_provenance`, `test_select_and_ternary`, `test_milestone_k_intrinsics`, `test_harness_classpath`, `test_milestone_n_execution_fidelity`, `test_milestone_p_roundtrip_audit`, `test_content_cache`): **`172/172 OK`** (`64.873s`).
   - Post-fix `compiler.py:5876` regression check (`test_array`, `test_block_array`, `test_compiler_examples`, `test_memory_bank_header_protocol`, `test_unified_array`): **`158/158 OK`** (`4.771s`).
10. **Full safe suite** (`137` modules, excl. only `tests/test_imports_and_stub.py` due AO6; scratch script guarded by `if __name__ == "__main__":`, `env -u PYTHONPATH`):
    - Initial run caught the `compiler.py:5876` literal-index bug (`16` failures, `0` errors).
    - **Post-fix clean run:** **`RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0`** (`217.7s`, exit `0`, includes Mindustry `v160.7` JVM tests, `test_agent_memory`, multiprocess `test_content_cache`, and `test_packaging_and_wheel`).
11. **`tests/test_imports_and_stub.py` (21 tests):** **NOT RUN** (AO6 live stub mutation hazard).

---

## 7. Git Status & Boundary Confirmation

- `HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits)
- Pre-report `git status --short`: `218` entries (`210 M`, `8 ??`), plus this report (`219` total, `9 ??`).
- `STAGED=0` (`git diff --cached` empty).
- `AGENTS.md`: untouched (`0` diff lines).
- `../Mindustry`: untouched (`0` status lines).
- **Explicit confirmation:** No `git add`/stage, commit, push, tag, release, or upload was performed. Neither **B5** nor **AO6** was started.

---

## 8. Remaining Diagnostics & Final Verdict

- **Stopped (`1`):** `PLR1716` (`tests/corpus/control_flow/short_circuit_ladder.py:6`).
- **B4.1–B4.4:** **COMPLETE** (only `PLR1716` stopped).
- **B5 (`4,327`, not started):** `UP006` (`4,023`), `UP035` (`304`).
- **AO6 (not started):** `tests/test_imports_and_stub.py:520-530` live stub mutation hazard.

**Final Verdict: `PASS`** — all `290/290` B4.4 diagnostics (plus `5` collateral `RUF059` exposures) are cleanly resolved with zero new `# noqa` comments, zero new `mypy` diagnostics, all `11` `.pyi` stubs unchanged, Python 3.9 syntax `207/207 OK`, mirror parity intact, and the clean post-fix full safe suite passing **`2,192/2,192 OK`** (excluding only AO6-blocked `tests/test_imports_and_stub.py`).

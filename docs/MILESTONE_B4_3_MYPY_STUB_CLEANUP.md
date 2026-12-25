# Milestone B4.3 — Mypy-Sensitive & Handwritten Stub Cleanup (Group 3)

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (`--no-native-parser --no-incremental --follow-imports=silent` due Termux `ast_serialize.abi3.so` `dlopen` issue)
- **Scope**: Milestone **B4 Group 3 only** (`49` expected diagnostics: `B010`: `4`, `SIM114`: `39`, `PYI029`: `4`, `PYI001`: `2`). Stopped `PLR1716` (`1`), Group 4 (`284` pre-B4.3 / `290` post-B4.3 after `+6` collateral `SIM102`), and B5 (`UP006`: `4,023`, `UP035`: `304`) were **not** modified.
- **Outcome**: **`49 / 49` Group 3 diagnostics resolved** across **`19` distinct files** (`9` `mlog/` + `9` `src/` exact byte-identical mirrors, including `2` hand-maintained `.pyi` stubs, + `1` test file). Zero blanket autofixes used.
  - **`39` removed by refactoring** (`PYI001`: `2`, `PYI029`: `4`, `B010`: `2`, `SIM114`: `31`).
  - **`10` intentionally retained with narrow inline `# noqa` directives** (`B010`: `2`, `SIM114`: `8`) where merging or replacing breaks `mypy` type narrowing or descriptor assignment.
  - **Collateral impact:** Combining `3` `SIM114` `if/elif` chains inside `if` blocks in `mlog/content_dataflow.py` and `src/content_dataflow.py` (lines `3848`, `6869`, `7327`) exposed **`+6` collateral `SIM102`** diagnostics (`84 -> 90`; left untouched as `SIM102` belongs to B4.4).
  - Total Ruff diagnostics dropped **`4,661 -> 4,618` (`-49 + 6 = -43` exact)**; safe fixable **`82 -> 35`** (`-47`); unsafe fixable **`4,226 -> 4,230`** (`+4` from the collateral `SIM102` sites).
  - **Overall Verdict: `PASS`** (with pre-existing caveats documented: AO6 live stub mutation, uncommitted accumulated tree, stopped `PLR1716`, latent `B017` `message`/`cutscene` cases, and Termux `mypy --no-native-parser`).

---

## 1. Baseline Reconciliation (Post-B4.2 State)

Before editing, fresh checks confirmed the exact B4.2 baseline:

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main` (uncommitted working tree accumulates AO5 + B1 + B2 + B3 + B4.1 + B4.2; zero staged changes).
- `ruff check . --statistics` -> exit `1`, **`4,661`** errors (`82` safe fixable, `4,226` unsafe fixes).
- Exact Group 3 recount (`ruff check . --select B010,SIM114,PYI029,PYI001 --output-format=concise`): **`49`** diagnostics (`B010`: `4`, `SIM114`: `39`, `PYI029`: `4`, `PYI001`: `2`). **Exact match** to B3R §5 / B4.2 §6.
- All 7 generated `.pyi` stub SHA-256 hashes matched baseline; `AGENTS.md` and `../Mindustry` clean.
- Note on AO2 line shifts: AO2 cited `mlog/content_dataflow.py:2448` for the `ExceptHandler` narrowing site; in current code (after B1–B4.2), `2447` is the safe `AnnAssign`/`AugAssign` pair and `2462` is the `ExceptHandler` narrowing site. Every diagnostic site was inspected directly from current source before editing.

---

## 2. Before / After Diagnostics

| Metric / Rule | Baseline (Before B4.3) | After B4.3 | Delta | Resolution Notes |
| --- | ---: | ---: | ---: | --- |
| `PYI001` (`unprefixed-type-param`) | `2` | **`0`** | **`-2`** | Renamed `T = TypeVar("T")` -> `_T = TypeVar("_T")` and all type-parameter references in `mlog/beta/__init__.pyi` & `src/beta/__init__.pyi`. |
| `PYI029` (`str-or-repr-defined-in-stub`) | `4` | **`0`** | **`-4`** | Removed redundant `def __repr__(self) -> str: ...` from `LocalArray` (L25) and `BlockArray` (L52) in `mlog/beta/__init__.pyi` & `src/beta/__init__.pyi`. |
| `B010` (`set-attr-with-constant`) | `4` | **`0`** | **`-4`** | `2` fixed (`metadata.py:655` pair); `2` retained with `# noqa: B010` (`content_dataflow.py:270` pair). |
| `SIM114` (`if-with-same-arms`) | `39` | **`0`** | **`-39`** | `31` fixed (`15` mirror pairs + `tests/test_milestone_u_compat.py:171`); `8` retained with `# noqa: SIM114` (`4` mirror pairs). |
| **Group 3 subtotal** | **`49`** | **`0`** | **`-49`** | **`39` refactored, `10` narrowly suppressed** |
| `SIM102` (collateral, B4.4 — untouched) | `84` | **`90`** | **`+6`** | Exposed by eliminating `elif` inside 3 `if` blocks in `mlog/content_dataflow.py` & `src/content_dataflow.py` (`3848`, `6869`, `7327`). |
| `PLR1716` (stopped fixture) | `1` | **`1`** | `0` | Untouched (`tests/corpus/control_flow/short_circuit_ladder.py:6`). |
| `UP006` (B5, untouched) | `4,023` | **`4,023`** | `0` | Exact unchanged. |
| `UP035` (B5, untouched) | `304` | **`304`** | `0` | Exact unchanged. |
| **`ruff check . --statistics` total** | **`4,661`** | **`4,618`** | **`-43`** | **Exact (`4,661 - 49 + 6 = 4,618`)** |
| Ruff safe fixable (`--fix`) | `82` | **`35`** | **`-47`** | Exact (`82 - 47` = `35`). |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,226` | **`4,230`** | **`+4`** | Exact (`+4` unsafe fixes among the 6 collateral `SIM102` sites). |
| Ruff `I001` | `0` | **`0`** | `0` | `All checks passed!` |
| `isort --check-only .` | exit `0` (`12` skipped) | **exit `0` (`12` skipped)** | `0` | — |
| `git diff --check` | clean | **clean (exit `0`)** | `0` | — |

---

## 3. Exact Diagnostic Inventory: Removed vs Intentionally Retained

### 3.1 Handwritten Stubs: `PYI001` (`2`) & `PYI029` (`4`)

File pair: `mlog/beta/__init__.pyi` & `src/beta/__init__.pyi` (hand-maintained, byte-identical mirror). Runtime `mlog/beta/__init__.py` was not modified.

- **`PYI001` (`2` removed, line `3`):** Verified `T` is not in `__all__ = ["Array", "BlockArray", "LocalArray"]` and is never imported from `mlog.beta` / `src.mlog.beta` anywhere in the repo. Renamed `T = TypeVar("T")` -> `_T = TypeVar("_T")` and updated all type-parameter occurrences inside the stub pair (leaving the prose docstring ``Array[T]`` intact). Overloads, defaults, parameter names, return types, aliases, and Python 3.9 compatibility are preserved verbatim.
- **`PYI029` (`4` removed, lines `25`, `52`):** Removed `def __repr__(self) -> str: ...` from `LocalArray` and `BlockArray`. Both match `object.__repr__(self) -> str` identically; no public typing contract change.

### 3.2 `B010` (`4`: `2` fixed, `2` retained)

| File pair (`mlog/` + `src/`) | Line | Action | Rationale |
| --- | ---: | --- | --- |
| `metadata.py` | `655` | **Fixed (`2`)** | Inside `_rt_printflush(message: Any = None)`, replaced `setattr(message, "message", text)` with `message.message = text`. Matches sibling `message.printable()`, `message.is_valid`, and `message.print(text)` directly above; identical runtime semantics (`__setattr__`) and `mypy` accepts it cleanly on `Any`. |
| `content_dataflow.py` | `270` | **Retained (`2`)** | `setattr(ContentInferenceRecord, "provenance", _LazyProvenanceDescr())` — **AO2 regression**: direct attribute assignment onto the `Optional[ExplanationStep]` frozen dataclass field fails `mypy [assignment]`. Retained with `# noqa: B010 - descriptor install avoids mypy [assignment] on Optional[ExplanationStep] dataclass field`. |

### 3.3 `SIM114` (`39`: `31` fixed, `8` retained)

#### Fixed (`31` diagnostics: `15` mirror pairs + `1` test file)

| File(s) | Pre-edit Line(s) | Count | Change & Equivalence Note |
| --- | ---: | ---: | --- |
| `mlog/compiler.py` + `src/` | `624` | 2 | Combined `_get_literal_int(first_arg) is not None` and `isinstance(first_arg, ast.UnaryOp) and isinstance(first_arg.op, ast.USub)` (`is_block = False`); no narrowing needed in body; short-circuit order preserved. |
| `mlog/compiler.py` + `src/` | `2644` | 2 | Combined `arg0` constant/`Units.*` check with `unit_arg` token check (`self.validate_arg(...)`); short-circuit order and types unchanged. |
| `mlog/compiler.py` + `src/` | `6512` | 2 | Combined `(it is IRRaw and instr.opcode in ("stop", "end"))` and `(it is IRSet and instr.to == "@counter")` (`continue`); exact same pre-existing mypy behavior. |
| `mlog/content_dataflow.py` + `src/` | `1625`, `1627` | 4 | Combined `ast.AugAssign`, `ast.AnnAssign`, `ast.For`, `ast.AsyncFor` into one `isinstance` tuple (`_collect_target(node.target)`). |
| `mlog/content_dataflow.py` + `src/` | `2447` | 2 | Combined `ast.AnnAssign`, `ast.AugAssign` (`_collect_target_names_fast(cur.target, writes_out)`). |
| `mlog/content_dataflow.py` + `src/` | `3855` | 2 | Combined lookup-attr/suffix check with `not call.is_mutating_attr and any(...)` (`modules_with_sinks.add(mid)`). *Exposes collateral `SIM102` at L3848.* |
| `mlog/content_dataflow.py` + `src/` | `6871` | 2 | Combined `not _same_semantic_value(...)` with `len(...) != len(...) or any(...)` (`changed = True`). *Exposes collateral `SIM102` at L6869.* |
| `mlog/content_dataflow.py` + `src/` | `7327` | 2 | Same pattern as L6871 (`changed = True`). *Exposes collateral `SIM102` at L7327.* |
| `mlog/decompiler/dataflow.py` + `src/` | `865` | 2 | Combined `IfNode` and `WhileNode` into `isinstance(target_node, (IfNode, WhileNode)) and target_node.condition_expr is not None`; verified both define `condition_expr: Optional[Any] = None` and `source_addresses: List[int]`. |
| `mlog/decompiler/dataflow.py` + `src/` | `1071` | 2 | Combined `InstructionNode` and `ExprStmtNode` `printflush` checks (`is_flush = True`). |
| `mlog/decompiler/expression.py` + `src/` | `301` | 2 | Combined `self.right.precedence < self.precedence` with equal-precedence non-associative/comparison check (`right_str = f"({right_str})"`). |
| `mlog/optimizer.py` + `src/` | `424` | 2 | Combined `it is IRJump` and `(it is IRSet and instr.to == "@counter")` (`ends_block = True`). |
| `mlog/optimizer.py` + `src/` | `871` | 2 | Combined `(it is IRSet and ...)` and `(it is IROp and ...)` (`is_pure_producer = True`). |
| `mlog/parser.py` + `src/` | `702` | 2 | Combined `self.allow_functions and (node_type is ast.FunctionDef or node_type is ast.Return)` and `node_type is ast.ClassDef` (`pass`). |
| `tests/test_milestone_u_compat.py` | `171` | 1 | Combined `ast.AnnAssign` and `ast.arg` (`ann = node.annotation`; line 176 already guards `if ann is not None:`). |

#### Intentionally Retained with Inline `# noqa: SIM114` (`8` diagnostics: `4` mirror pairs)

| File pair (`mlog/` + `src/`) | Line | Count | Reason Retained |
| --- | ---: | ---: | --- |
| `compiler.py` | `885` | 2 | **Proven mypy regression via isolated probe:** merging `(int/float, int/float) or (str, str)` destroys correlated narrowing for `v1 + v2`, turning `1` pre-existing `[assignment]` error into `4` `[operator]` errors (`int+str`, `float+str`, `str+int`, `str+float`). Retained with `# noqa: SIM114 - keep separate to preserve correlated mypy narrowing on v1 + v2`. |
| `content_dataflow.py` | `1637` *(now `1633`)* | 2 | **AO2 mypy regression:** merging `ExceptHandler and node.name` into `FunctionDef`/`AsyncFunctionDef`/`ClassDef` breaks narrowing of `node.name` (`str \| None` -> `set.add(str)`). Retained with `# noqa: SIM114 - keep separate so mypy narrows ExceptHandler.name to str`. |
| `content_dataflow.py` | `2462` *(now `2456`)* | 2 | **AO2 mypy regression:** same `ExceptHandler.name` narrowing issue as above. Retained with `# noqa: SIM114 - keep separate so mypy narrows ExceptHandler.name to str`. |
| `content_validator.py` | `868` | 2 | **AO2 mypy regression:** merging `ast.Return and stmt.value is not None` with `ast.Expr` breaks narrowing of `stmt.value` (`expr \| None` -> `_scan_expr(AST)`). Retained with `# noqa: SIM114 - keep separate so mypy narrows Return.value to AST`. |

---

## 4. File-by-File Change Summary (`19` Distinct Files)

- **`mlog/` (`9`):** `beta/__init__.pyi`, `compiler.py`, `content_dataflow.py`, `content_validator.py`, `decompiler/dataflow.py`, `decompiler/expression.py`, `metadata.py`, `optimizer.py`, `parser.py`
- **`src/` (`9`):** exact byte-identical mirrors of the `9` `mlog/` files above
- **`tests/` (`1`):** `test_milestone_u_compat.py`

Cumulative code `# noqa:` directives added across the uncommitted working tree (AO5–B4.3): **`98`** (`TRY004`: `36`, `BLE001`: `36`, `SIM115`: `8`, `SIM114`: `8`, `RUF022`: `6`, `B017`: `2`, `B010`: `2`; `10` added in B4.3). Plus `1` pre-existing (`tests/test_content_api.py:250` `# noqa: F401`). In Ruff's default rule set (`ruff check .`), `RUF100` = **`0`**. (Passing `--select RUF100` alone flags non-enabled rule codes because `--select` disables them, matching B3R/B4.2.)

---

## 5. Mypy Baseline vs Post-Edit Comparison

Invocation: `mypy --no-native-parser --no-incremental --follow-imports=silent` (per file group, before and after edits; line-number-normalized diagnostic equality verified programmatically):

| Group | Files | Baseline (rc / errors) | Post-edit (rc / errors) | Newly Introduced | Status |
| --- | --- | :---: | :---: | :---: | :---: |
| `stubs` | `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi` | `0` / `0` | `0` / `0` | `0` | **`EXACT_MATCH`** |
| `content_dataflow` | `mlog/content_dataflow.py`, `src/content_dataflow.py` | `0` / `0` | `0` / `0` | `0` | **`EXACT_MATCH`** |
| `content_validator` | `mlog/content_validator.py`, `src/content_validator.py` | `0` / `0` | `0` / `0` | `0` | **`EXACT_MATCH`** |
| `metadata` | `mlog/metadata.py`, `src/metadata.py` | `1` / `6` | `1` / `6` | `0` | **`EXACT_MATCH`** |
| `compiler` | `mlog/compiler.py`, `src/compiler.py` | `1` / `748` | `1` / `748` | `0` | **`EXACT_MATCH`** |
| `decompiler_dataflow` | `mlog/decompiler/dataflow.py`, `src/decompiler/dataflow.py` | `1` / `14` | `1` / `14` | `0` | **`EXACT_MATCH`** |
| `decompiler_expression` | `mlog/decompiler/expression.py`, `src/decompiler/expression.py` | `0` / `0` | `0` / `0` | `0` | **`EXACT_MATCH`** |
| `optimizer` | `mlog/optimizer.py`, `src/optimizer.py` | `1` / `434` | `1` / `434` | `0` | **`EXACT_MATCH`** |
| `parser` | `mlog/parser.py`, `src/parser.py` | `1` / `186` | `1` / `186` | `0` | **`EXACT_MATCH`** |
| `test_u_compat` | `tests/test_milestone_u_compat.py` | `1` / `7` | `1` / `7` | `0` | **`EXACT_MATCH`** |

**`OVERALL_MYPY_MATCH=True`** — zero new diagnostics and zero narrowing regressions across all `19` edited files.

---

## 6. Validation Results

### 6.1 Newly Executed Checks (This B4.3 Session)
1. **Ruff total & per-rule stats:** `4,661 -> 4,618` (`-43`: `-49` B4.3, `+6` collateral `SIM102`), exit `1`; safe fixable `82 -> 35`, unsafe fixable `4,226 -> 4,230`.
2. **`ruff check . --select B010,SIM114,PYI029,PYI001`:** exit `0`, **`All checks passed!`**.
3. **`ruff check . --select I001`:** exit `0`, **`All checks passed!`**.
4. **`isort --check-only .`:** exit `0`, **`Skipped 12 files`**.
5. **`git diff --check`:** exit `0` (clean).
6. **Python 3.9 AST compatibility (`ast.parse(..., feature_version=(3, 9))`):** **`191/191 OK`** (`BAD=[]`) across all modified `.py` and `.pyi` files.
7. **Mirror parity & public API:**
   - `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `ENTRY_EQ=True`.
   - Line 11 `'_cli_print = builtins.print'`, line 105 `'    _rt_print as print,'`, line 209 `'__all__ = sorted(list(MLOG_EXPORTS))'`, `len(mlog.__all__) = 150`.
8. **Generated `.pyi` stub SHA-256 verification (`7/7` unchanged):**
   - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
   - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
   - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
   - Hand-maintained stub hashes (mirrors byte-identical):
     - `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`: `91b49f636787e55b160ca4537f2ca6235e09fe66795054e93396d1accf878b37` (updated by B4.3)
     - `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`: `49a3335f45374cc29860a281e47f4d5ea36440a55883117fe8c1bbc4caf8d9bb` (unchanged from B4.2)
9. **Focused B4.3 unit tests** (`test_print_buffer_semantics`, `test_content_dataflow`, `test_content_validator`, `test_local_array`, `test_block_array`, `test_unified_array`, `test_milestone_u_compat`, `test_public_api_contracts`, `test_constant_folding`, `test_ir_optimizer`, `test_decompiler_full_coverage`, `test_decompiler_phase2`, `test_decompiler_phase3`): **`310/310 OK`** (`57.269s`, exit `0`).
10. **Focused `mypy --no-native-parser` comparison** (per batch + final full comparison across all `19` edited files): **`OVERALL_MYPY_MATCH=True`** (see §5). Isolated `compiler.py:885` probe confirmed `MERGED`: 4 new `[operator]` errors vs `SEPARATE`: 1 pre-existing `[assignment]` error.
11. **Clean full safe discovered test suite** (`137` modules, excl. only `tests/test_imports_and_stub.py` due AO6; executed from script file with `if __name__ == "__main__":` guard and `env -u PYTHONPATH`):
    - **`RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0`** (`265.9s`, exit `0`, includes Mindustry `v160.7` JVM tests, `test_agent_memory`, multiprocess `test_content_cache`, and `test_packaging_and_wheel`).
    - *(Note: an earlier run missed `if __name__ == "__main__":` in the scratch runner, causing Python 3.14 `forkserver` recursion on the 2 multiprocess subtests; a second run was stopped by a server restart; this clean pass supersedes both.)*
12. **`tests/test_imports_and_stub.py` (21 tests):** **NOT RUN** (AO6 live stub mutation hazard).

### 6.2 Git State & Boundary Confirmation
- `HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits)
- `git diff --cached`: empty (`0` staged files)
- `AGENTS.md`: untouched (`0` diff lines)
- `../Mindustry`: untouched (`git -C ../Mindustry status -s` empty)
- **No `git add`/stage, commit, push, tag, release, or upload occurred.**
- Working tree pre-report: `201` entries (`194 M`, `7 ??`), plus this report (`202` total, `8 ??`).

---

## 7. Remaining Diagnostics (`4,618` total, 17 rules)

- **B4 Group 1 stopped (`1`):** `PLR1716` (`1`).
- **B4 Group 2 (`0`):** cleared (`UP037`: `0`, `RUF022`: `0`).
- **B4 Group 3 (`0`):** cleared (`B010`: `0`, `SIM114`: `0`, `PYI029`: `0`, `PYI001`: `0`).
- **B4.4 / Group 4 (`290`):** `RUF059` (`102`), `SIM102` (`90`, `+6` collateral from B4.3), `ISC004` (`27`), `RUF015` (`14`), `C414` (`12`), `SIM117` (`10` manual), `SIM103` (`10`), `FLY002` (`7`), `PIE810` (`5`), `SIM211` (`4`), `RUF046` (`3`), `SIM113` (`2`), `SIM401` (`2`), `SIM210` (`2`).
- **B5 (`4,327`):** `UP006` (`4,023`), `UP035` (`304`).

Exact reconciliation: `1 + 0 + 0 + 290 + 4,327 = 4,618`.

---

## 8. Remaining Work & Verdict

- **B4.4 (Group 4: `290` diagnostics):** `RUF059`, `SIM102` (now `90`, including the 6 newly exposed sites in `content_dataflow.py`), `ISC004`, `RUF015`, `C414`, `SIM117` (`10` manual), `SIM103`, `FLY002`, `PIE810`, `SIM211`, `RUF046`, `SIM113`, `SIM401`, `SIM210`.
- **B5 (`4,327` diagnostics):** `UP006` (`4,023`), `UP035` (`304`).
- **AO6:** Isolate `tests/test_imports_and_stub.py:520-530` (`python -m mlog.metadata` live stub mutation) so all 21 stub tests can run safely without overwriting the 7 live generated `.pyi` files.
- **Open carry-forwards:** Uncommitted accumulated tree (AO5–B4.3), stopped `PLR1716` (`tests/corpus/control_flow/short_circuit_ladder.py:6`), latent `B017` `message`/`cutscene` cases, B3 §4.7 citation inaccuracy, and Termux `mypy 2.4.1` `--no-native-parser`.

**Final Verdict: `PASS`** — all 49 B4.3 diagnostics are cleanly resolved (39 refactored, 10 narrowly suppressed with proven mypy rationale), zero new mypy errors or regressions were introduced, all 7 generated stubs remain untouched, and the clean full safe suite passed **`2,192/2,192 OK`** (only AO6-excluded `tests/test_imports_and_stub.py` was not run).

# Milestone B4.2 — Annotation & `__all__` Cleanup (Group 2)

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (`--no-native-parser` due Termux `ast_serialize.abi3.so` `dlopen` issue)
- **Scope**: Milestone **B4 Group 2 only** (`110` expected diagnostics: `UP037`: `92`, `RUF022`: `18`). Stopped `PLR1716` (`1`), Group 3 (`49`), Group 4 (`284`), and B5 (`UP006`: `4,023`, `UP035`: `304`) were **not** modified.
- **Outcome**: **`110 / 110` Group 2 diagnostics resolved** across **`26` distinct files** (`13` `mlog/` + `13` `src/` exact byte-identical mirrors, including 4 hand-maintained `.pyi` stubs). Zero blanket autofixes used.
  - `UP037`: **`92 -> 0`** (all 92 unquoted with Python 3.9 runtime safety verified and zero new/modified `UP006`/`UP035`).
  - `RUF022`: **`18 -> 0`** (`12` sorted across 6 mirror pairs; `6` intentionally preserved in original domain/phase order with inline `# noqa: RUF022` and explanatory comments across 3 mirror pairs).
  - Total Ruff diagnostics dropped **`4,771 -> 4,661` (`-110` exact)**; safe fixable **`190 -> 82`** (`-108`); unsafe fixable **`4,228 -> 4,226`** (`-2`).

---

## 1. Baseline Reconciliation (Post-B4.1 State)

Before editing, fresh checks confirmed the exact B4.1 baseline:

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main` (uncommitted tree accumulates AO5 + B1 + B2 + B3 + B4.1; zero staged changes).
- `ruff check . --statistics` -> exit `1`, **`4,771`** errors (`190` safe fixable, `4,228` unsafe fixes).
- Group 2 exact recount: **`110`** (`UP037`: `92`, `RUF022`: `18`). **No count discrepancy** from B3R §5 / B4.1 §6.
- All 7 generated `.pyi` stub SHA-256 hashes matched baseline; `AGENTS.md` and `../Mindustry` clean.
- Note on B4.1 carry-forward caveat: B4.1's full safe suite had 1 failure (`test_handoff_has_required_fields`) fixed afterward in `.agents/memory/handoff.md` without re-running the full suite. In **this** milestone, the clean full safe suite (`137` modules, `2,192` tests) was actually re-executed and passed **`2192/2192 OK`** (see §5.1).

---

## 2. Before / After Diagnostics

| Metric / Rule | Baseline (Before B4.2) | After B4.2 | Delta | Resolution Notes |
| --- | ---: | ---: | ---: | --- |
| `UP037` (`quoted-annotation`) | `92` | **`0`** | **`-92`** | All 46 mirrored pairs unquoted manually (`compiler.py`, `content_cache.py`, `content_dataflow.py`, `content_explain.py`, `decompiler/dsl_symbols.py`, `mindustry_validator.py`). |
| `RUF022` (`unsorted-dunder-all`) | `18` | **`0`** | **`-18`** | `12` sorted (6 pairs); `6` preserved with `# noqa: RUF022` (3 pairs). |
| **Group 2 subtotal** | **`110`** | **`0`** | **`-110`** | **Exact match** |
| `UP006` (B5, untouched) | `4,023` | **`4,023`** | `0` | Exact unchanged (verified Ruff counts quoted `List`/`Tuple` inside baseline `4,023`). |
| `UP035` (B5, untouched) | `304` | **`304`** | `0` | Exact unchanged. |
| `PLR1716` (stopped fixture) | `1` | **`1`** | `0` | Untouched (`tests/corpus/control_flow/short_circuit_ladder.py:6`). |
| Group 3 + Group 4 (20 rules) | `333` | **`333`** | `0` | Exact unchanged. |
| **`ruff check . --statistics` total** | **`4,771`** | **`4,661`** | **`-110`** | **Exact (`4,771 - 110 = 4,661`)** |
| Ruff safe fixable (`--fix`) | `190` | **`82`** | **`-108`** | Exact (`190 - 92 UP037 - 16 safe RUF022 = 82`). |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,228` | **`4,226`** | **`-2`** | Exact (`4,228 - 2 unsafe RUF022 = 4,226`). |
| Ruff `I001` | `0` | **`0`** | `0` | `All checks passed!` |
| `isort --check-only .` | exit `0` (`12` skipped) | **exit `0` (`12` skipped)** | `0` | — |
| `git diff --check` | clean | **clean (exit `0`)** | `0` | — |

---

## 3. Detailed Decisions & Rationale

### 3.1 `UP037` (`92 -> 0`, 6 mirrored pairs = 12 files)

Repo-wide runtime inspection (`git grep` for `get_type_hints`, `__annotations__`, `inspect.signature`) confirmed zero runtime annotation evaluation in `mlog/`, `src/`, or `tests/` (`inspect.signature` in tests inspects parameter names/defaults only). All 92 unquoted expressions were validated with `ast.parse(..., mode="eval", feature_version=(3, 9))`.

| File pair (`mlog/` + `src/`) | Count | `from __future__ import annotations` | AST Context & Python 3.9 Safety |
| --- | ---: | :---: | --- |
| `compiler.py` | 2 | No | L7199 `path: List[str] = []` (function-local annotation; never evaluated at runtime). Kept `List[str]` (not `list[str]`) because Ruff `0.17.6` already counted `List` in baseline B5 `UP006` (`4,023`). |
| `content_cache.py` | 50 | Yes | 21 class/forward-ref annotations (`ContentDependencyReport`, `ContentValidationReport`, `ContentDiagnostic`, `_CrossProcessLock`) + 4 local/instance `OrderedDict[..., Tuple[...]]` annotations (L1825, L2360, L2363, L2366). PEP 563 stringifies all annotations at compile time; kept `Tuple` verbatim so B5 `UP006` remains exact `4,023`. |
| `content_dataflow.py` | 14 | Yes | Dataclass fields (`ExplanationStep`, `AbstractVal`), descriptor `__get__` param (`ContentInferenceRecord`), and `__init__` param (`_PythonDataflowWalker`). PEP 563 handles all forward refs identically. |
| `content_explain.py` | 22 | Yes | `DiagnosticExplanation.diagnostic` (`ContentDiagnostic`), function params/unions referencing `TYPE_CHECKING` imports. PEP 563 handles all at compile time. |
| `decompiler/dsl_symbols.py` | 2 | No | L289 `self.children: List[_LexicalScope] = []` inside `__init__` (instance annotation is never evaluated at runtime in Python; class already exists before `__init__` executes). |
| `mindustry_validator.py` | 2 | No | L481 `self._chunks: queue.Queue[Optional[bytes]] = queue.Queue()` inside `__init__` (instance annotation is never evaluated at runtime; `queue.Queue.__class_getitem__` also exists since Python 3.9). |

**Verification note on `UP006` interaction:** An initial edit temporarily converted `compiler.py:7199` and `content_cache.py:1825,2360,2363,2366` to PEP 585 `list`/`tuple`, which dropped `UP006` from `4,023` to `4,013` (`-10`). A `--stdin-filename` probe confirmed Ruff `0.17.6` already flags `UP006` inside quoted annotations. Those 5 mirrored lines were immediately restored to `List[str]` / `OrderedDict[..., Tuple[...]]` so zero B5 `UP006` diagnostics were modified or introduced.

### 3.2 `RUF022` (`18 -> 0`, 9 mirrored pairs = 18 files)

Every `__all__` block was inspected manually against module structure, comments, AO2 findings, and test references. Exact symbol sets and counts were verified identical to `HEAD` across all 18 files, and runtime `hasattr` checks confirmed 100% of exported symbols exist.

#### Sorted (6 mirrored pairs = 12 diagnostics)
| File pair (`mlog/` + `src/`) | Symbols | Action & Rationale |
| --- | ---: | --- |
| `beta/__init__.py` | 3 | Sorted to `["Array", "BlockArray", "LocalArray"]` (no comments, no ordering contract). |
| `beta/__init__.pyi` | 3 | Sorted identically to `beta/__init__.py`. |
| `content_analyzer.py` | 21 | Moved `"DEFAULT_EXCLUDE_DIRS"` first; remaining 20 symbols were already isort-sorted. |
| `content_cache.py` | 14 | Grouped 3 `SCREAMING_SNAKE` constants first; classes and functions were already internally sorted. |
| `content_dataflow.py` | 36 | Moved `"UNKNOWN_VAL"` first and `"resolve_project_modules"` between `"resolve_lookup_by_id"` and `"scan_python_content_imports"`. |
| `optimizer.py` | 15 | Sorted cleanly (`"IRCFG"` first per Ruff isort-style ordering, then CamelCase classes, then snake_case functions). No comments or ordering contract. |

#### Intentionally Preserved with Inline `# noqa: RUF022` (3 mirrored pairs = 6 diagnostics)
| File pair (`mlog/` + `src/`) | Symbols | Rationale |
| --- | ---: | --- |
| `content/__init__.py` | 54 | Intentionally ordered by API category matching lines 40–72 and the module docstring (`MINDUSTRY_VERSION` -> types matching `ContentType` order -> singleton/helper -> convenience collections -> lookup helpers -> relationship helpers). Alphabetical sorting scatters related bindings (e.g., `blocks_using_item` next to `blocks`, `all` next to `blocks`). Preserved verbatim with explanatory comment and `# noqa: RUF022`. |
| `decompiler/__init__.py` | 71 | Contains 7 architectural section comments (`# Phase 1`, `# Phase 2`, `# Phase 3`, `# Phase 4`, `# Phase 4.5`, `# Semantics`, `# DSL Symbols & Imports`), and each section is already sorted internally. Ruff's unsafe autofix misplaces `# Semantics` above `ArgumentSemanticRole`, `# Phase 3` above `AssignNode`, `# Phase 1` above `BasicBlock`, etc. (confirmed by AO2 and fresh JSON inspection). Preserved verbatim with explanatory comment and `# noqa: RUF022`. |
| `decompiler/__init__.pyi` | 71 | Exact 1-for-1 mirror of `mlog/decompiler/__init__.py`'s 71-symbol phase/section order (without the comments). Sorting the stub alone would diverge from its `.py` counterpart. Preserved verbatim with explanatory comment and `# noqa: RUF022`. |

---

## 4. Exact Files Modified in B4.2 (`26` distinct files)

- **`mlog/` (`13`):** `beta/__init__.py`, `beta/__init__.pyi`, `compiler.py`, `content/__init__.py`, `content_analyzer.py`, `content_cache.py`, `content_dataflow.py`, `content_explain.py`, `decompiler/__init__.py`, `decompiler/__init__.pyi`, `decompiler/dsl_symbols.py`, `mindustry_validator.py`, `optimizer.py`
- **`src/` (`13`):** exact byte-identical mirrors of the 13 `mlog/` files above

*(Overlap between `UP037` and `RUF022`: `content_cache.py` and `content_dataflow.py` pairs.)*

---

## 5. Validation Results

### 5.1 Newly Executed Checks (This B4.2 Session)
- `ruff check . --statistics` -> exit `1`, **`4,661`** errors (`82` safe fixable, `4,226` unsafe fixes).
- `ruff check . --select UP037,RUF022` -> exit `0`, **`All checks passed!`**.
- `ruff check . --select I001` -> exit `0`, **`All checks passed!`**.
- `isort --check-only .` -> exit `0`, **`Skipped 12 files`**.
- `git diff --check` -> exit `0` (clean).
- `ruff check` on the 6 preserved `RUF022` files with `--select RUF100` -> flags those 6 `# noqa: RUF022` directives only as `non-enabled: RUF022` because `--select RUF100` disables `RUF022`; in Ruff's default rule set (`ruff check .`), `RUF100` = **`0`** (same behavior documented in B3R §4.1).
- Python 3.9 syntax (`ast.parse(..., feature_version=(3, 9))`) on all **`191`** modified `.py`/`.pyi` files -> **`191/191 OK`**.
- Mirror parity -> `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `ENTRY_EQ=True`.
- Public API invariants -> line 11 `'_cli_print = builtins.print'`, line 105 `'    _rt_print as print,'`, line 209 `'__all__ = sorted(list(MLOG_EXPORTS))'`, `len(mlog.__all__) = 150`.
- Exact `__all__` symbol-set comparison vs `HEAD` across all `18` `RUF022` files -> **`18/18` identical sets and lengths** (`6` order-unchanged, `12` sorted); runtime `hasattr` verified on all 8 imported modules (`beta`: 3, `content`: 54, `content_analyzer`: 21, `content_cache`: 14, `content_dataflow`: 36, `content_explain`: 6, `decompiler`: 71, `optimizer`: 15).
- Generated stub SHA-256 (`7` files) -> **`7/7` unchanged**:
  - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
  - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
  - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
- Hand-maintained stub SHA-256 (`4` files, updated by B4.2 `RUF022` handling, mirrors byte-identical):
  - `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`: `73e8dfc14940ffbeac183027c68dcbef4aacc09a1737e3b6a8ca440200f030b2`
  - `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`: `49a3335f45374cc29860a281e47f4d5ea36440a55883117fe8c1bbc4caf8d9bb`
- Boundary checks -> `STAGED=0`, `AGENTS=0`, `MINDUSTRY=0`.
- `mypy --no-native-parser --no-incremental --follow-imports=silent`:
  - Clean 10 mirror `.py` files (`content/__init__.py`, `content_analyzer.py`, `content_cache.py`, `content_dataflow.py`, `content_explain.py` pairs): **`Success: no issues found in 10 source files`**.
  - Hand-maintained 4 `.pyi` stubs (`beta/__init__.pyi`, `decompiler/__init__.pyi` pairs): **`Success: no issues found in 4 source files`**.
  - `beta/__init__.py` & `optimizer.py` pairs: `440` pre-existing unrelated errors, **`0` errors on edited `__all__` lines**.
  - `decompiler/dsl_symbols.py`, `mindustry_validator.py`, `compiler.py` pairs: `800` pre-existing unrelated errors, **`0` errors on edited lines `289`/`481`/`7199`** (standard `annotation-unchecked` info note on untyped `_MindustryDaemonClient.__init__:481`).
- Targeted UP037 batch tests (`test_content_cache`, `test_content_dataflow`, `test_content_explain`, `test_decompiler_api_coverage`, `test_milestone_g_dsl_symbols`): **`96/96 OK`** (`42.096s`).
- Standalone `tests.test_packaging_and_wheel`: **`7/7 OK`** (`29.434s`, includes Pyright clean-wheel verification).
- **Clean full safe discovered test suite** (`137` modules, excl. only `tests/test_imports_and_stub.py` due AO6; executed via script file with `sys.path.insert(0, os.getcwd())` and no `PYTHONPATH` env var):
  - **`RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0`** (`185.2s`, exit `0`, includes Mindustry `v160.7` JVM tests, `test_agent_memory`, multiprocess `test_content_cache`, and `test_packaging_and_wheel`).
  - *(Note: two earlier invocation-artifact runs are superseded by this clean pass — an initial stdin heredoc run hit Python 3.14 `forkserver` `FileNotFoundError: '<stdin>'` on the 2 multiprocess cache subtests, and a second run with `PYTHONPATH=.` leaked into `test_packaging_and_wheel`'s clean wheel venv causing 3 packaging errors.)*
- `tests/test_imports_and_stub.py` (21 tests): **NOT RUN** (AO6 live stub mutation hazard).

### 5.2 Inherited Evidence (Not Re-Run in B4.2)
- Prior B4.1 `test_content_cache` / `metadata.py` extractor generator smoke test (`EXTRACT_GENERATORS_SMOKE_OK`).
- Prior B3R live `compile_py` probes on B017 `message`/`cutscene` latent cases and B4.1 probe on `PLR1716` chained comparisons.

---

## 6. Remaining Diagnostics (`4,661` total, 21 rules)

- **B4 Group 1 stopped (`1`):** `PLR1716` (`1`).
- **B4 Group 2 (`0`):** cleared (`UP037`: `0`, `RUF022`: `0`).
- **B4 Groups 3–4 remaining (`333`):**
  - **Group 3 (`49`):** `SIM114` (`39`), `B010` (`4`), `PYI029` (`4`), `PYI001` (`2`).
  - **Group 4 (`284`):** `RUF059` (`102`), `SIM102` (`84`), `ISC004` (`27`), `RUF015` (`14`), `C414` (`12`), `SIM117` (`10` manual), `SIM103` (`10`), `FLY002` (`7`), `PIE810` (`5`), `SIM211` (`4`), `RUF046` (`3`), `SIM113` (`2`), `SIM401` (`2`), `SIM210` (`2`).
- **B5 (`4,327`):** `UP006` (`4,023`), `UP035` (`304`).

Exact reconciliation: `1 + 0 + 49 + 284 + 4,327 = 4,661`.

---

## 7. Unresolved Caveats & Next Actions

- **Uncommitted working tree:** AO5 + B1 + B2 + B3 + B4.1 + B4.2 share one uncommitted tree on `b8b6b8a...` (no staging/commit/push/tag/release/upload).
- **AO6 live stub mutation:** `tests/test_imports_and_stub.py` remains excluded until isolated.
- **Stopped `PLR1716`:** Decide separately whether to add a narrow per-file ignore for `tests/corpus/control_flow/short_circuit_ladder.py`.
- **Pre-existing B3R caveats remain open:** latent `message`/`cutscene` `B017` test defect, B3 §4.7 citation inaccuracy, and Termux `mypy 2.4.1` `--no-native-parser` requirement.
- **Next milestone (do not start here):** **B4.3 (Group 3: `49` diagnostics)** — `B010` (`4`), `SIM114` (`39`), `PYI029` (`4`), `PYI001` (`2`), strictly guarded by `mypy --no-native-parser`.

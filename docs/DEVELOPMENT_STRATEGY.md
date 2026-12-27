# Complete Project Implementation Blueprint, Technical Debt & Branch Architecture

- **Baseline Release**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Reconciled `main` Baseline (pre-Milestone 3)**: `049db8a4b800458bf362232fa427d72bb442a529` (Milestone 1 audit & doc reconciliation)
- **Milestone 3 Planning Blueprint**: `36da83e0839585ca2f89614bf6aa10fae361f29d`
- **Gate 0 Independent Review (`P0-1` / B2)**: [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md) — Verdict **`PASS`** (committed on `main` at `55124bfd9c82eed585e4b5aedb0601f3db9f000e`)
- **Integrated Feature Branch (Milestone 2 / B2 / `P0-1`)**: `fix/messaging-cutscene-validation` (`5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`) — **merged into `main` at `66f38c92057b33fcde3837ed76eaebe56cd42f44`**
- **Target Engine Baseline**: Mindustry v8 (`v160.7`, pinned in [ADR-006](adr/0006-mindustry-baseline-policy.md))
- **Python Support Policy**: `requires-python = ">=3.11"` (CI-verified `3.11`–`3.14`; `3.15` deferred/unsupported)
- **Next Release Version**: **Unassigned** (SemVer will be chosen strictly from actual merged branches at release time)
- **Blueprint Status**: Gate 0 **`PASS`** (`P0-1` integrated at `66f38c9`); **Wave 1 / `IC-1` Complete** (`P1-2` `76c818c` → `P0-2` `a67bcb1` → `P1-3` `172b44a` → `P2-3A` `07393e3` → `P2-5` `e8412de`); **Wave 2 Complete (`IC-2` + `IC-3`)** (`P1-6` #6 `74d1ef8` → `P2-3B` #7 `7a202ee` → `P1-1` #8 `01b26fd`; `53/53` full typed opcode support, `37` built-in tokens, `2,330/2,330` local `--all`, `6/6` CI green); **12 remaining workstreams** (`6` P1, `2` P2, `4` P3 deferred) + `5` rejected anti-goals. **Next eligible roadmap workstream**: **Wave 3 (`P1-4A` `compiler/modularize-lowering` → `P1-4B` → `P1-4C`)**. Operational state and dependency selection are enforced in [`.agents/memory/workflow_state.json`](../.agents/memory/workflow_state.json) and [`docs/autonomous-workflow.md`](autonomous-workflow.md).

---

## 1. Reconciled Project State & Verified Architecture

Reconciled against `main` (`66f38c92057b33fcde3837ed76eaebe56cd42f44`, post-Gate-0 integration of `fix/messaging-cutscene-validation` `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`) during Milestone 4:

| Dimension | Verified Ground Truth |
| :--- | :--- |
| **Git State** | `main` includes Milestone 3 (`36da83e`), Gate 0 review report (`55124bf`), and `--no-ff` merge of `fix/messaging-cutscene-validation` (`5bb7118`) at `66f38c9` (B2 history preserved). Three legacy local-only branches (`feature/array` `f97cc94`, `feature/aug-assign` `e91a39c`, `feature/constant-folding` `937e165`) are 100% merged into `main`. |
| **Canonical Package (`mlog/`)** | `52` Python/stub files (`mlog/**/*.py` + `.pyi`, plus `mlog/py.typed`), `~52,000` LOC, zero runtime dependencies (`Requires-Dist: None`), packaged exclusively via `[tool.setuptools.packages.find] include = ["mlog*"]`. |
| **Mirror & Shim (`src/`)** | `51` Python/stub files: `src/__init__.py` forwards `src.<mod>` → `mlog.<mod>` via `sys.modules` (`_SUBMODULES` + `_DECOMP_SUBMODULES`) for runtime class/exception identity, while `48/50` common modules + `src/mlog.py == mlog/__init__.py` + `src/mlog.pyi == mlog/__init__.pyi == mlog.pyi` are maintained byte-for-byte identical and enforced by `tests/test_mirror_parity.py`. Excluded from both wheels and sdists (`MANIFEST.in` `prune src`, `P1-3`). |
| **Public API Surface** | `mlog.__all__`: `150` sorted symbols (including `14` internal `_XCallable` protocol classes); `mlog.content.__all__`: `54`; `mlog.decompiler.__all__`: `71`; `mlog.optimizer.__all__`: `15`; `mlog.beta.__all__`: `3`. |
| **Protected Generated Stubs (7)** | `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi` (SSOT: `python3 -m mlog.metadata`, excluded from Ruff/`isort` in `pyproject.toml`). Hand-maintained stubs (`mlog/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`, and `src/` mirrors) remain linted. |
| **Compiler & Optimizer** | `mlog/parser.py` (`1,327` LOC) → `mlog/compiler.py` (`7,616` LOC post-B2) → `mlog/optimizer.py` (`2,343` LOC post-`P2-3A`; `optimize=False` default `PassThroughOptimizer`; opt-in `IROptimizerPipeline` 5-pass fixed-point with bitset liveness, palette coloring & shared def-use) → `mlog/emitter.py` (`131` LOC) → `mlog/validator.py` (`541` LOC, direct `validate_ir`). |
| **Decompiler** | 5-phase pipeline under `mlog/decompiler/` (`parser`, `cfg`, `structurer` `1,858` LOC, `dataflow` `1,114` LOC, `naming`, `function_analyzer`, `sourcemap`, `semantics`, `content_resolver`, `dsl_symbols`). Upholds strict zero-guessing (`UnstructuredNode` fallback). |
| **Static Content & Analysis Stack** | `mlog/content/` (static Mindustry `v160.7` DB), `mlog/content_analyzer.py` (`1,839` LOC), `mlog/content_validator.py` (`1,613` LOC), `mlog/content_dataflow.py` (`7,873` LOC — dataflow + interprocedural + Tarjan SCC), `mlog/content_explain.py` (`449` LOC), `mlog/content_cache.py` (`3,027` LOC — JSON `split-v1` + SQLite WAL). |
| **Test & CI Infrastructure** | `144` test modules on `main` post-`IC-1` (`2,292` tests total: `1,546` `--fast` + `746` `--jvm`). `75` test modules still import `src.*`. CI (`.github/workflows/ci.yml`) runs `6` required jobs (`lint` Ruff+`isort`, Python `3.11`–`3.14` `--fast` verified by `tools/verify_ci_fast_hygiene.py` + wheel/sdist smoke, `jvm-v160-7` on Python `3.13`/JDK `21` with `0` `javac` warnings). `.github/workflows/mindustry-v160-9.yml` runs isolated experimental `v160.9` checks. |
| **Static Quality Baseline** | `ruff check .`: `0` errors (`UP007` `224` + `UP045` `1,326` = `1,550` deferred ignores in `pyproject.toml`); `isort --check-only .`: `0` errors; `mypy --no-native-parser --explicit-package-bases mlog/`: `784` errors across `14` internal files (`mlog/content/` and public API contracts are clean). |

### Architectural Complexity Hotspots

| File (+ `src/` Mirror) | LOC (`main`) | Largest Functions (LOC) | Primary Parallel-Work Risk |
| :--- | ---: | :--- | :--- |
| `mlog/content_dataflow.py` | 7,873 | `resolve_project_modules` (928), `_extract_local_module_static` (617), `eval_python_expr` (512), `_walk_stmts_flow` (472) | Zone `Z6A` (monolith + `src/__init__.py` on split) |
| `mlog/compiler.py` | 7,517 | `compile_call` (1,667), `compile_expr` (345), `compile_draw_method` (313), `compile_assignment` (279) | Zone `Z1` (highest contention; `370` mypy errors) |
| `mlog/metadata.py` | 4,705 | `generate_pyi` (805), `generate_content_pyi` (406), `generate_registry_pyi` (148) | Zone `Z2` (regenerates all `7` protected `.pyi` stubs) |
| `mlog/content_cache.py` | 3,027 | Storage/lock/index rebuild orchestration | Zone `Z6A` (disjoint from `compiler.py`) |
| `mlog/decompiler/structurer.py` | 1,858 | `_structure_range` (997) | Zone `Z6B` (`24` mypy errors; zero-guessing contract) |
| `mlog/optimizer.py` | 1,706 | `_optimize_impl` (439), `analyze_liveness` (226) | Zone `Z7` (`217` mypy errors; hot-path latency) |

### Newly Discovered Technical Debt & Dependencies (Milestone 2 → Milestone 3)

1. **Six Sibling World Processor Intrinsics Bypass Compile-Time Validation (`P1-6`)**: Live compiler probing + direct Mindustry `v160.7` `LStatements.java` audit proved six sibling opcodes still silently emit bogus tokens:
   - `setmarker` (`LStatements.java:2449-2523`): `public LMarkerControl type` — assembly-time Java enum (`valueOf()`), identical to `message`/`cutscene` (`InvalidStatement` on invalid literals or variables).
   - `effect` (`LStatements.java:1796-1848`): `new EffectI(LogicFx.get(type), ...)` — assembly-time static lookup (NOT `builder.var(type)`).
   - `makemarker` (`LStatements.java:2532-2566`): `new MakeMarkerI(type, ...)` — assembly-time static marker type name (NOT `builder.var(type)`).
   - `status` (`LStatements.java:1429-1484`), `weathersense` (`L1493-1538`), `weatherset` (`L1547-1588`): use `builder.var(...)` — **runtime variables ARE valid in Mindustry**, so validation must reject invalid string literals while **preserving** runtime variables (`ast.Name`).
2. **B2 → Decompiler Keyword-vs-Variable Round-Trip Interaction (`P2-3B`)**: In `mlog/decompiler/semantics.py`, if an MLog program defines a variable matching a static keyword (e.g., `set announce 1` followed by `message announce 3 @wait`), `defined_variables` overrides `KEYWORD_OR_ENUM` and renders `message(announce)` instead of `message("announce")`. Because B2 now properly rejects runtime variables in `message()`/`cutscene()`, this pre-existing decompiler quirk now breaks round-trip for that edge case and is scheduled in `P2-3B`.
3. **Exact Scaling-Test Location (`P1-2`)**: `test_linear_scaling_and_memory` resides at `tests/test_corpus_hardening.py:216` (not `test_milestone_t_perf.py`).
4. **B2 Integration & Gate 0 Pre-Existing Findings (Assigned Workstreams)**: B2 (`5bb7118`) passed Gate 0 independent adversarial review ([`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md), `55124bf`) with zero Critical/High defects and is merged into `main` at `66f38c9` (handoff conflicts resolved cleanly). Non-blocking pre-existing Medium/Low findings from Gate 0 are tracked and assigned:

   | Severity | Pre-Existing Finding (Location) | Assigned Workstream |
   | :---: | :--- | :--- |
   | **Medium** | `BaseRegistry` `@`-prefix case/snake asymmetry (`mlog/mlog_registry.py:72-87`): exact-case `@` accepted (`"@announce"`, `"@getHud"`), `@ANNOUNCE` / `@get_hud` rejected (`D1`; not introduced by B2; all `28` registries audited, zero collisions). | **`D1` / Optional registry polish** (retain normalization now; optionally align + test in `P1-6` or dedicated PR) |
   | **Medium** | `parser.py` vs `compiler.py` keyword-argument mismatch on `message()` (`mlog/parser.py:333` omits `"message"` from `_INTRINSICS_WITH_KEYWORDS`; `compiler.py:3721-3778` & `mlog/__init__.pyi:1192-1194` define kwargs; `tests/test_messaging_and_cutscene_validation.py:232-235` bypassed `parser.py`; `tests/test_p2_ergonomics.py:317-324` expects `CompileError`). | **`P2-2`** (`compiler/ergonomics-diagnostics` — align/decide kwargs & update test) |
   | **Low** | `raw(...)` escape-hatch edge cases in `_validate_static_enum_arg` (`mlog/compiler.py:2021-2029`): accepts `raw(x)`/`raw(123)` via `format_intrinsic_arg`, module-level `raw = ...` does not disable hatch, `raw("get_hud")` skips query-form alias branch; plus missing shadowed-`raw` test for `cutscene` and `@`-prefix contract tests. | **`P1-6`** (`fix/world-processor-intrinsic-validation` — when reusing `_validate_static_enum_arg`) |
   | **Low** | `cutscene`/`message` multi-destination / non-query assignment quirks (`mlog/compiler.py:3763-3782, 3796-3827`): `x = cutscene("get_hud", out)` ignores `out`, `x = message("announce", 3, out)` ignores `x`, `x = cutscene("pan", 10, 20)` ignores `x`. | **`P2-2`** (`compiler/ergonomics-diagnostics`) |
   | **Low** | Decompiler round-trip edge cases: `mlog/decompiler/structured_ir.py:570-604` accepts invalid mlog `cutscene get_hud`/`set_hud` and emits valid Python instead of `UnstructuredNode`; `mlog/decompiler/semantics.py:198-206` prioritizes `defined_variables` over `KEYWORD_OR_ENUM` (`set announce 1; message announce 3 @wait`). | **`P2-3B`** (`decompiler/roundtrip-cleanup`) |
   | **Info** | Remaining static-only sibling World Processor opcodes (`setmarker`, `effect`, `makemarker`) vs variable-capable (`status`, `weathersense`, `weatherset`). | **`P1-6`** (`fix/world-processor-intrinsic-validation`) |

---

## 2. Investigation of B2 Semantic Discrepancy (`@`-Prefixed Message & Cutscene Tokens)

### Discrepancy Statement
The Milestone 2 (B2) report stated both that:
1. Mindustry `v160.7` rejects `@`-prefixed message types and cutscene actions, and
2. `message("@announce")` and `cutscene("@pan")` are accepted after registry normalization.

### Evidence Collected (Non-Speculative, Verified Against Source & Live JVM)

1. **Mindustry `v160.7` Java Source (`../Mindustry`)**:
   - `core/src/mindustry/logic/MessageType.java`: `enum MessageType { notify, announce, toast, mission; }` (no `@` prefixes).
   - `core/src/mindustry/logic/CutsceneAction.java`: `enum CutsceneAction { active, pan, zoom, stop, shake, getHud, setHud; }` (no `@` prefixes).
   - `core/src/mindustry/logic/LStatements.java:1692-1737`: `FlushMessageStatement.type` is `MessageType`; `CutsceneStatement.action` is `CutsceneAction`.
   - `annotations/src/main/java/mindustry/annotations/misc/LogicStatementProcessor.java:83-90`: Generated `LogicIO.read()` parses enum fields via exact Java `MessageType.valueOf(tokens[1])` and `CutsceneAction.valueOf(tokens[1])`.
2. **Live Mindustry `v160.7` JVM Assembly (`run_with_mindustry` on World Processor)**:
   - `#processor: world\nmessage announce 3 @wait\n` → **`success: True` (`RUN_OK:1`)**
   - `#processor: world\nmessage @announce 3 @wait\n` → **`success: False` (`InvalidStatement: 'message @announce 3 @wait'`)**
   - `#processor: world\ncutscene pan 10 20 0.5 0\n` → **`success: True` (`RUN_OK:1`)**
   - `#processor: world\ncutscene @pan 10 20 0.5 0\n` → **`success: False` (`InvalidStatement: 'cutscene @pan 10 20 0.5 0'`)**
3. **Actual `mlog-py` Registry Normalization (`mlog/mlog_registry.py:64-100`) & Compiler (`mlog/compiler.py:2051` on `5bb7118`)**:
   - `BaseRegistry.__init__` (`mlog/mlog_registry.py:82-87`) registers every entry in `self.by_token` **both with and without a leading `@`**:
     ```python
     self.by_token[e.mlog_token] = e
     # Also allow token with or without '@'
     if e.mlog_token.startswith("@"):
         self.by_token[e.mlog_token[1:]] = e
     else:
         self.by_token["@" + e.mlog_token] = e
     ```
   - `Compiler._validate_static_enum_arg()` (`mlog/compiler.py:2051`) calls `canon = registry.get_token(const_val)` and returns `e.mlog_token` (the **canonical `@`-free token**).
   - Live `compile_py()` execution on B2 (`5bb7118`):
     - `message("@announce", 3)` → emits **`message announce 3 @wait`** (strips `@`; valid on JVM).
     - `cutscene("@pan", 10, 20, 0.5, 0)` → emits **`cutscene pan 10 20 0.5 0`** (strips `@`; valid on JVM).
     - `x = cutscene("@getHud")` → emits **`cutscene getHud x 0 0 0`** (strips `@`; valid on JVM).
     - `x = cutscene("@get_hud")` → **rejected** (`CompileError: unknown cutscene action '@get_hud'. Did you mean 'getHud'?`) because `@` aliasing is only added on `by_token[e.mlog_token]`, not `by_source_name` snake_case keys.
   - **Repo-Wide Uniformity**: Every other `BaseRegistry`-backed non-`@` intrinsic in `mlog-py` behaves identically on `main` and B2:
     - `control("@enabled", switch1, 1)` → `control enabled switch1 1 0 0 0`
     - `ucontrol("@stop")` → `ucontrol stop 0 0 0 0 0`
     - `draw("@clear", 0, 0, 0)` → `draw clear 0 0 0 0 0 0`
     - `setrule("@waveTimer", 1)` → `setrule waveTimer 1 0 0 0 0`
     - `radar("@enemy", "@any", "@any", "@distance", turret1, 1)` → `radar enemy any any distance turret1 1 x`
     - `op("@add", x, a, b)` → `op add x a b`
     - `jump(0, "@equal", a, b)` → `jump 0 equal a b`
4. **Existing Tests**: `tests/test_messaging_and_cutscene_validation.py` does not assert `"@announce"` or `"@pan"`; `tests/test_registry.py:163-190` explicitly tests `@`-optional normalization for `@`-prefixed registries (`"@health"` / `"health"`).

### Classification & Gate 0 Resolution
- **Verdict**: **NOT a compatibility bug.** B2 never emits `@announce` or `@pan` to MLog bytecode — it normalizes them to canonical `announce` and `pan`, which Mindustry `v160.7` assembles and runs cleanly. It **IS an intentional, repository-wide `BaseRegistry` DSL normalization behavior with a valid canonical conversion**, combined with imprecise phrasing in the B2 summary that conflated raw MLog assembly with Python DSL input normalization.
- **Gate 0 Review Resolution (`PASS` — [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md))**:
  1. **Confirmed non-blocking & merged**: B2 (`5bb7118`) was audited across all `28` `BaseRegistry` singletons (`0` collisions, `tests/test_builtins_and_properties.py:240-252` explicitly relies on `control("@enabled", ...)` → `control enabled ...`) and merged into `main` at `66f38c9` without altering `BaseRegistry.__init__`.
  2. **Follow-up (`D1`)**: Retain `BaseRegistry` `@`-prefix normalization for now. The pre-existing `@`-prefix case/snake asymmetry (`"@announce"` / `"@getHud"` accepted vs `"@ANNOUNCE"` / `"@get_hud"` rejected) is recorded as a Medium non-blocking finding; optionally add explicit contract tests and decide whether to normalize `@` across `by_source_name` in a future PR (`P1-6` or dedicated registry ADR).

---

## 3. Complete Workstream Decomposition (P0–P3)

### Master Workstream Inventory (`21` Workstreams)

| ID | Priority | Proposed Branch | Status | Conflict Zone(s) | Wave | Risk | Review Tier |
| :--- | :---: | :--- | :--- | :--- | :---: | :---: | :--- |
| **`P0-1`** | P0 | `fix/messaging-cutscene-validation` | **Merged (`66f38c9` · Gate 0 `PASS`)** | `Z1` | Gate 0 ✅ | Low | **Mandatory ✅** |
| **`P0-2`** | P0 | `fix/content-exception-narrowing` | **Merged (`a67bcb1` · PR #2 · `513ab3a`)** | `Z6A` | W1 ✅ | Low | Lightweight ✅ |
| **`P1-1`** | P1 | `runtime/vars-queries-token` | **Merged (`01b26fd` · PR #8 · `adc60fa`)** | `Z2` (+ 7 stubs) | W2 ✅ | Medium | **Mandatory ✅** |
| **`P1-2`** | P1 | `infra/ci-test-hygiene` | **Merged (`76c818c` · PR #1 · `69a0431`)** | `Z5` (+ tests) | W1 ✅ | Low | Lightweight ✅ |
| **`P1-3`** | P1 | `infra/sdist-packaging-hygiene` | **Merged (`172b44a` · PR #4 · `c028f0c`)** | `Z5` (disjoint) | W1 ✅ | Low | Lightweight ✅ |
| **`P1-4A`** | P1 | `compiler/modularize-lowering` | Planned | `Z1`, `Z3` | W3 | Medium | **Mandatory** |
| **`P1-4B`** | P1 | `infra/modularize-content-dataflow` | Planned | `Z6A`, `Z3` | W3 | Medium | **Mandatory** |
| **`P1-4C`** | P1 | `decompiler/modularize-structurer` | Planned | `Z6B`, `Z3` | W3 | Medium | **Mandatory** |
| **`P1-5A`** | P1 | `decompiler/mypy-remediation` | Planned | `Z6B` | W4 | Low | Lightweight |
| **`P1-5B`** | P1 | `infra/mypy-core-typing` | Planned | `Z1`, `Z2`, `Z5`, `Z7` | W4 | Medium | **Mandatory** |
| **`P1-6`** | P1 | `fix/world-processor-intrinsic-validation` | **Merged (`74d1ef8` · PR #6 · `dd44900`)** | `Z1` | W2 ✅ | Medium | **Mandatory ✅** |
| **`P2-1`** | P2 | `infra/pep604-typing-style` | Planned | `Z4` (Solo) | W5 | Low | Lightweight |
| **`P2-2`** | P2 | `compiler/ergonomics-diagnostics` | Planned | `Z1`, `Z3` | W4 | Low–Med | **Mandatory** |
| **`P2-3A`** | P2 | `optimizer/liveness-and-defuse` | **Merged (`07393e3` · PR #5 · `e7eb08d`)** | `Z7` | W1 ✅ | Medium | **Mandatory ✅** |
| **`P2-3B`** | P2 | `decompiler/roundtrip-cleanup` | **Merged (`7a202ee` · PR #7 · `1fbfc5f`)** | `Z6B` | W2 ✅ | Low–Med | **Mandatory ✅** |
| **`P2-4`** | P2 | `infra/src-mirror-lifecycle` | Planned | `Z3`, `Z4` (tests) | W5 | Low–Med | **Mandatory** *(if ADR)* |
| **`P2-5`** | P2 | `infra/jvm-harness-cleanup` | **Merged (`e8412de` · PR #3 · `f82d28e`)** | `Z8` | W1 ✅ | Low | Lightweight ✅ |
| **`P3-1`** | P3 | `infra/python-315-support` | **Deferred** | `Z5` | Post-W5 | Medium | **Mandatory** |
| **`P3-2`** | P3 | `runtime/mindustry-v160-9-promotion` | **Deferred** | `Z2`, `Z5`, `Z8` | Post-W5 | High | **Mandatory** |
| **`P3-3`** | P3 | `compiler/recursive-functions-stack` | **Deferred** | `Z1`, `Z6B` | Post-W5 | High | **Mandatory** |
| **`P3-4`** | P3 | `optimizer/interprocedural-liveness` | **Deferred** | `Z7` | Post-W5 | High | **Mandatory** |

---

### P0 Workstreams (Correctness & Reliability Defects)

#### `P0-1`: Validate `message()` and `cutscene()` Mode/Action Tokens & Fix Masked `B017` Tests
- **Workstream ID**: `P0-1` *(Status: **Implemented at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`, Gate 0 Independent Review `PASS` [`55124bf`], merged into `main` at `66f38c92057b33fcde3837ed76eaebe56cd42f44`**)*
- **Proposed branch name**: `fix/messaging-cutscene-validation` *(exists on `origin`)*
- **Problem statement**: Prior to `5bb7118`, `compile_py` silently forwarded invalid `message()` types, invalid `cutscene()` actions, wrong types, variables, and dynamic expressions verbatim into MLog bytecode that Mindustry `v160.7` rejects as `InvalidStatement`, while `tests/test_tier4_messaging_and_cutscene.py:255,260` masked the bug with `# noqa: B017` `Compiler().compile(str)` (`AttributeError`).
- **Root-cause evidence**: `mlog/compiler.py` (`main` `049db8a`) checked `if ... in REG_*.by_source_name else str(...)`; `../Mindustry/core/src/mindustry/logic/LStatements.java:1692-1761` and `LogicStatementProcessor.java:83-90` prove `FlushMessageStatement` and `CutsceneStatement` parse `MessageType` and `CutsceneAction` via assembly-time `valueOf()`.
- **Scope and non-goals**:
  - *Scope*: Compile-time static enum validation for `message()` and `cutscene()`, typo/case suggestions (`difflib`), `raw(...)` escape hatch (unless shadowed), replacing masked `B017` assertions, pure-Python regression suite.
  - *Non-goals*: Sibling World Processor opcodes (`P1-6`), `BaseRegistry` `@`-prefix policy redesign (Section 2), decompiler keyword-vs-variable collision (`P2-3B`).
- **Files/modules affected**: `mlog/compiler.py`, `src/compiler.py`, `tests/test_tier4_messaging_and_cutscene.py`, `tests/test_messaging_and_cutscene_validation.py` (+ branch handoffs `docs/HANDOFF.md`, `.agents/memory/handoff.md`).
- **Dependencies**: None (`main` `049db8a`).
- **Shared-file conflict analysis**: Occupies Zone `Z1` (`mlog/compiler.py`, `src/compiler.py`). Must merge before `P1-6` and `P1-4A`. Trivial docs-only conflict expected on `docs/HANDOFF.md` and `.agents/memory/handoff.md` when merging after Milestone 3.
- **Implementation steps**: *(Already completed in `5bb7118`)*
  1. Add `Compiler._validate_static_enum_arg()` backed by SSOT `REG_MESSAGE_TYPES` / `REG_CUTSCENE_ACTIONS`.
  2. Wire `message()` and `cutscene()` lowering in `mlog/compiler.py` and mirror to `src/compiler.py`.
  3. Replace both `# noqa: B017` tests in `tests/test_tier4_messaging_and_cutscene.py` with `compile_py` + `CompileError` assertions.
  4. Add `21` pure-Python regression tests in `tests/test_messaging_and_cutscene_validation.py`.
- **Acceptance criteria**: Invalid literal/type/variable/dynamic `message`/`cutscene` arguments raise `CompileError` with `SourceLocation`; valid enums, canonical/alias strings, folded strings, and `raw()` compile cleanly; `0` `# noqa: B017` in `tests/test_tier4_messaging_and_cutscene.py`; Section 2 `@`-prefix decision recorded by independent reviewer.
- **Focused tests**: `python3 -m unittest tests.test_messaging_and_cutscene_validation tests.test_tier4_messaging_and_cutscene tests.test_p2_ergonomics tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_registry -v` (`157/157` passing on `5bb7118`).
- **Full validation requirements**: `python3 run_tests.py --all` (`2,254/2,254` passed on `5bb7118`), `mypy --no-native-parser` clean on changed lines.
- **Ruff/isort requirements**: Required (`ruff check .` and `isort --check-only .` exit `0` — verified on `5bb7118`).
- **Mirror parity requirements**: `mlog/compiler.py == src/compiler.py` byte-for-byte identical (verified on `5bb7118`).
- **Generated-stub implications**: None (`0` diffs across all `7` protected `.pyi` stubs).
- **Risk level**: Low.
- **Rollback considerations**: Single atomic commit (`5bb7118`); clean `git revert -m 1 <merge-sha>` if reverted post-merge. No schema or stub changes.
- **Merge prerequisites**: **Satisfied** — Gate 0 independent adversarial review **`PASS`** ([`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md)), `D1` confirmed non-blocking, handoff conflict resolved cleanly in favor of `main` + B2 record, merged at `66f38c9`.

---

#### `P0-2`: Narrow Broad Exception Catches in Content Cache & Analyzer
- **Workstream ID**: `P0-2`
- **Proposed branch name**: `fix/content-exception-narrowing`
- **Problem statement**: `mlog/content_cache.py:1792` uses broad `except Exception: # noqa: BLE001` around index-rebuild entry reading/unlinking, and `mlog/content_analyzer.py:1503,1524,1662,1683` catches `Exception` and classifies **every** failure (including internal `TypeError`/`AttributeError`/`RuntimeError` bugs) as `SkippedFile(reason="parse_error")`.
- **Root-cause evidence**: Verified directly at `mlog/content_cache.py:1765,1791-1797` and `mlog/content_analyzer.py:1503,1524,1662,1683`; previously flagged in Milestones B3R, B7 (`C10`), and B8 §3.4.
- **Scope and non-goals**:
  - *Scope*: Narrow `content_cache.py` index-rebuild exception clauses to explicit expected failure types (`OSError`, `json.JSONDecodeError`, `UnicodeDecodeError`, `ValueError`, `KeyError`, `TypeError` only where malformed JSON structure is parsed, with inner `unlink()` strictly `OSError`), and separate genuine parse failures (`SyntaxError`, `UnicodeDecodeError`, `ValueError` from malformed input) from unexpected internal failures (e.g., `reason="analysis_error"` or narrower documented category) in `content_analyzer.py`.
  - *Non-goals*: Refactoring `content_dataflow.py` (`P1-4B`), changing cache on-disk schema (`split-v1` / SQLite WAL), or breaking graceful degradation on `EROFS`/`EACCES`/`ENOSPC`/corrupt cache files.
- **Files/modules affected**: `mlog/content_cache.py`, `src/content_cache.py`, `mlog/content_analyzer.py`, `src/content_analyzer.py`, `tests/test_content_cache.py` (and `test_content_cache_*.py`), `tests/test_project_content_analysis.py`.
- **Dependencies**: None.
- **Shared-file conflict analysis**: Zone `Z6A` (`content_cache.py`, `content_analyzer.py`). Zero overlap with `compiler.py` (`Z1`), `ci.yml` (`Z5`), `optimizer.py` (`Z7`), `decompiler/` (`Z6B`), or `content_dataflow.py` (`P1-4B`). Safe in Wave 1 parallel execution.
- **Implementation steps**:
  1. Audit every `# noqa: BLE001` in `mlog/content_cache.py` and `mlog/content_analyzer.py` and document each boundary's expected exception classes.
  2. Narrow `content_cache.py` rebuild/corrupt-entry handling (`(OSError, ValueError, UnicodeDecodeError)` on decode/envelope verification; `OSError` on `unlink()`).
  3. In `content_analyzer.py`, split `except (SyntaxError, UnicodeDecodeError)` (`reason="parse_error"`) from unexpected `Exception` isolation (`reason="analysis_error"` — check public API/test contracts on `SkippedFile.reason` before changing any documented enum/literal!).
  4. Mirror `mlog/content_cache.py` → `src/content_cache.py` and `mlog/content_analyzer.py` → `src/content_analyzer.py`.
  5. Add regression tests for corrupt cache entry unlink error, syntax error (`parse_error`), and simulated internal analyzer failure (distinct reason, not `parse_error`), while verifying all graceful-degradation tests remain green.
- **Acceptance criteria**: Unlink cleanup catches `OSError` specifically; non-syntax/non-decode failures in `analyze_project`/`validate_project` are never mislabeled as `parse_error`; all existing `EROFS`/`EACCES`/`ENOSPC`/corrupt JSON/SQLite tests pass unchanged; `mypy` on `mlog/content_*.py` stays at `0` errors.
- **Focused tests**: `python3 -m unittest tests.test_project_content_analysis tests.test_content_api tests.test_content_validator tests.test_content_cache* -v` (discovering all `test_content_cache*.py`).
- **Full validation requirements**: `mypy --no-native-parser --explicit-package-bases mlog/content_cache.py mlog/content_analyzer.py`, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: `mlog/content_cache.py == src/content_cache.py` and `mlog/content_analyzer.py == src/content_analyzer.py` byte-identical.
- **Generated-stub implications**: None (`0` diffs across all `7` `.pyi` stubs; verify `SkippedFile` signature unchanged).
- **Risk level**: Low.
- **Rollback considerations**: Clean single-branch `git revert`; no on-disk cache schema changes.
- **Merge prerequisites**: Green CI (`6/6`), `0` `mypy` errors on content modules, mirror parity verified, lightweight review confirming graceful degradation invariants.

---

### P1 Workstreams (Essential Parity, Hygiene, Modularity & Type Safety)

#### `P1-1`: Export `Vars.queries` (`@queries`) in Registry & Stubs
- **Workstream ID**: `P1-1` *(Status: **Merged into `main` at `01b26fd` · PR #8 · `adc60fa`**)*
- **Proposed branch name**: `runtime/vars-queries-token`
- **Problem statement**: `query.circle(...)` and `query.rect(...)` populate Mindustry's built-in `@queries` buffer, yet `Vars.queries` does not exist in `mlog-py`. Users must write raw `"@queries"` strings — the sole partial-support gap preventing `53/53` full typed opcode coverage for Mindustry `v160.7`.
- **Root-cause evidence**: Verified in `../Mindustry/core/src/mindustry/logic/LExecutor.java:139` (`if(builder.privileged) queryResult = builder.putConst("@queries", null);`); absent from `BUILTIN_VARS_SPEC` in `mlog/extract_registry.py:184-226` and `mlog/mlog_registry_data.py:33`; documented as the sole API gap in `docs/mlog-command-coverage.md:65,186,341-343`.
- **Scope and non-goals**:
  - *Scope*: Add `queries` (`@queries`, `readonly=True`, World Processor / Map category matching `@wait`) to `BUILTIN_VARS_SPEC` in `extract_registry.py` and `mlog_registry_data.py`, verify `Vars.queries` resolution in `mlog_registry.py`/`compiler.py`/`decompiler/semantics.py`, regenerate all `7` protected `.pyi` stubs via `python3 -m mlog.metadata`, update `docs/mlog-command-coverage.md` and `docs/compiler.md`, add unit + World Processor JVM tests.
  - *Non-goals*: Adding `v160.9` symbols (`P3-2`), changing `query` instruction lowering, or refactoring `metadata.py` (`P2-1`).
- **Files/modules affected**: `mlog/extract_registry.py`, `mlog/mlog_registry_data.py`, `mlog/mlog_registry.py`, `mlog/metadata.py` (only if `Vars` stub docstring/grouping needs update), `src/` mirrors of each, **all `7` generated `.pyi` stubs**, `docs/mlog-command-coverage.md`, `docs/compiler.md`, `tests/test_vars_api.py`, `tests/test_tier4_world_state.py`, `tests/test_imports_and_stub.py`, `tests/test_public_api_contracts.py`.
- **Dependencies**: Merge `P1-2` (`infra/ci-test-hygiene`) first so automated mirror-parity & stub checks run in CI; requires **explicit stub-regeneration approval** per project invariants.
- **Shared-file conflict analysis**: Zone `Z2` (`extract_registry.py`, `mlog_registry_data.py`, `mlog_registry.py`, `metadata.py`, all `7` `.pyi` stubs). Must NOT overlap with `P1-5B` (`metadata.py` mypy fixes) or `P2-1` (stub template modernization).
- **Implementation steps**:
  1. Confirm `@queries` read-only and privileged semantics in `../Mindustry/core/src/mindustry/logic/LExecutor.java` and `GlobalVars.java`.
  2. Add `queries` entry next to `wait` in `BUILTIN_VARS_SPEC` (`mlog/extract_registry.py`) and regenerate/sync `mlog/mlog_registry_data.py` (+ `src/` mirrors).
  3. Verify `compiler.py` (`Vars.queries` read allowed in `sensor`/`read`, assignment `Vars.queries = ...` rejected with `CompileError`) and `decompiler/` (`@queries` round-trip behavior).
  4. Run `python3 -m mlog.metadata` to regenerate all `7` protected `.pyi` stubs; inspect exact `git diff` of all `7` stubs to confirm only `queries` changed.
  5. Update `docs/mlog-command-coverage.md` (53/53 full support) and `docs/compiler.md`.
  6. Add unit tests (`tests/test_vars_api.py`) and live World Processor JVM tests (`tests/test_tier4_world_state.py`) verifying `sensor(n, Vars.queries, SensorProperty.SIZE)` and `read(u, Vars.queries, 0)`.
- **Acceptance criteria**: `Vars.queries` compiles to `@queries` in `sensor`/`read`, rejects writes with `CompileError`, executes on live Mindustry `v160.7` World Processor JVM, all `7` `.pyi` stubs are cleanly regenerated with minimal diff, `test_imports_and_stub.py` and `test_public_api_contracts.py` pass, `docs/mlog-command-coverage.md` reflects `53/53` full support.
- **Focused tests**: `python3 -m unittest tests.test_vars_api tests.test_tier4_world_state tests.test_imports_and_stub tests.test_public_api_contracts tests.test_registry tests.test_decompiler_full_coverage -v`.
- **Full validation requirements**: `python3 -m mlog.metadata`, `mypy` on stub-importing test cases, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required on all non-excluded Python files (`ruff check . && isort --check-only .` exit `0`; `7` generated stubs remain excluded in `pyproject.toml`).
- **Mirror parity requirements**: All modified `mlog/`↔`src/` files + `mlog.pyi == mlog/__init__.pyi == src/mlog.pyi`, `mlog/mlog_registry.pyi == src/mlog_registry.pyi`, `mlog/content/__init__.pyi == src/content/__init__.pyi` byte-identical.
- **Generated-stub implications**: **Regenerates all `7` protected `.pyi` stubs** via `python3 -m mlog.metadata`. Never hand-edit stubs.
- **Risk level**: Medium (public API addition + 7 generated stubs).
- **Rollback considerations**: Revert commit atomically (must revert both registry data and all `7` regenerated stubs together).
- **Merge prerequisites**: Mandatory independent review of registry + exact 7-stub diff, green `6/6` CI including `jvm-v160-7`, `test_public_api_contracts.py` pass.

---

#### `P1-2`: CI Test-Tier Skip Hygiene, Scaling-Test Stability & Mirror-Parity Gate
- **Workstream ID**: `P1-2`
- **Proposed branch name**: `infra/ci-test-hygiene`
- **Problem statement**: `run_tests.py --fast` currently skips `9` Mindustry-dependent tests living outside `JVM_TEST_MODULES` (which also hides them from `run_tests.py --jvm` in CI!), `tests/test_corpus_hardening.py:216` (`test_linear_scaling_and_memory`) takes a single jitter-prone timing sample, `mlog/`↔`src/` mirror parity is only checked manually, and `.github/workflows/mindustry-v160-9.yml` has never been verified via manual `workflow_dispatch`.
- **Root-cause evidence**: Verified in `run_tests.py:15-64` and `grep` across `tests/`: `9` Mindustry-dependent tests sit in pure-tier modules (`test_block_array.py:403,421`, `test_local_array.py:354`, `test_unified_array.py:753,770`, `test_p5_remediation.py:50,82`, `test_int_enum.py:139`, `test_content_api.py:231`); `tests/test_corpus_hardening.py:216` single-sample scaling check; no `tests/test_mirror_parity.py`.
- **Scope and non-goals**:
  - *Scope*: Extract those `9` Mindustry-checkout/JVM test methods into dedicated `*_jvm.py` modules registered in `JVM_TEST_MODULES` (or method-level tier classification in `run_tests.py`), add `tests/test_mirror_parity.py` asserting `mlog/`↔`src/` byte-parity and 7-stub identity, stabilize `test_linear_scaling_and_memory` with multi-trial median + GC stabilization, and verify `.github/workflows/mindustry-v160-9.yml` via `workflow_dispatch`.
  - *Non-goals*: Modifying `MANIFEST.in` or `publish.yml` (`P1-3`), wiring `mypy` into `ci.yml` (`P1-5B`), migrating `src.*` imports in tests (`P2-4`).
- **Files/modules affected**: `run_tests.py`, `tests/test_mirror_parity.py` (new), `tests/test_block_array.py`, `tests/test_local_array.py`, `tests/test_unified_array.py`, `tests/test_p5_remediation.py`, `tests/test_int_enum.py`, `tests/test_content_api.py`, extracted `tests/test_*_jvm.py` module(s), `tests/test_corpus_hardening.py`, `.github/workflows/ci.yml` (optional skip-assertion hardening).
- **Dependencies**: None.
- **Shared-file conflict analysis**: Zone `Z5` (`run_tests.py`, `ci.yml`) + specific test modules. Zero overlap with `P0-1`, `P0-2`, `P1-3`, `P2-3A`, `P2-5`. Must merge **before** `P1-1`, `P1-4A/B/C` (so mirror-parity gate protects refactors), `P1-5B` (before `ci.yml` mypy job), and `P2-4` (avoids test file move conflicts).
- **Implementation steps**:
  1. Move the `9` Mindustry-dependent test methods out of the `6` pure-tier test modules into dedicated JVM test module(s) (e.g., `tests/test_beta_arrays_jvm.py`, `tests/test_misc_mindustry_jvm.py`) and register them in `run_tests.py` `JVM_TEST_MODULES`.
  2. Add `tests/test_mirror_parity.py` verifying every mirrored `mlog/`↔`src/` pair (`mlog/__init__.py == src/mlog.py`, `48/50` common files, and `mlog.pyi == mlog/__init__.pyi == src/mlog.pyi`, `mlog/mlog_registry.pyi == src/mlog_registry.pyi`, `mlog/content/__init__.pyi == src/content/__init__.pyi`) plus `src/__init__.py` `_SUBMODULES`/`_DECOMP_SUBMODULES` completeness.
  3. Stabilize `tests/test_corpus_hardening.py:216` (`test_linear_scaling_and_memory`) using median-of-N trials after warm-up/GC.
  4. Verify `--fast` has `0` Mindustry skips and `--jvm` executes all `735 + 9 = 744` JVM tests with `0` skips.
  5. Trigger and verify `.github/workflows/mindustry-v160-9.yml` via `workflow_dispatch` (or record maintainer action if token lacks workflow-dispatch permission).
- **Acceptance criteria**: `run_tests.py --fast` produces `0` Mindustry-related skips; `run_tests.py --jvm` executes all `744`+ tests with `0` skips; `tests/test_mirror_parity.py` fails immediately when any mirrored file is perturbed; scaling test passes reliably over repeated runs; `mindustry-v160-9.yml` verified.
- **Focused tests**: `python3 -m unittest tests.test_mirror_parity tests.test_corpus_hardening tests.test_block_array tests.test_local_array tests.test_unified_array tests.test_p5_remediation tests.test_int_enum tests.test_content_api -v`.
- **Full validation requirements**: `python3 run_tests.py --fast`, `python3 run_tests.py --jvm`, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Zero runtime `mlog/`/`src/` edits; introduces the automated parity gate for all future branches.
- **Generated-stub implications**: None (`0` stub edits; `test_mirror_parity.py` verifies stub identity read-only).
- **Risk level**: Low.
- **Rollback considerations**: Pure test/CI change; clean `git revert`.
- **Merge prerequisites**: Green `6/6` CI jobs (`0` Mindustry skips in `test-matrix`, `0` skips in `jvm-v160-7`), total test count preserved (`>= 2,233` on `main`, `>= 2,254` post-B2), lightweight review.

---

#### `P1-3`: Sdist & Release-Workflow Packaging Hygiene
- **Workstream ID**: `P1-3`
- **Proposed branch name**: `infra/sdist-packaging-hygiene`
- **Problem statement**: `MANIFEST.in:4` includes `src/mlog.pyi`, causing sdists to ship `1` legacy `src/` file (while wheels have `0`); `CHANGELOG.md` is omitted from sdist; `.github/workflows/publish.yml:30-52` smoke-tests only the wheel (not the sdist) and does not assert `github.ref_name == f"v{mlog.__version__}"`.
- **Root-cause evidence**: Verified in `MANIFEST.in:1-4` (`include src/mlog.pyi`) and `.github/workflows/publish.yml:27-55` (wheel-only venv smoke, no tag-version check).
- **Scope and non-goals**:
  - *Scope*: Remove `include src/mlog.pyi` from `MANIFEST.in`, optionally include `CHANGELOG.md` in sdist, add sdist clean-venv smoke test and release-tag vs `mlog.__version__` equality guard to `.github/workflows/publish.yml`, add regression assertion in `tests/test_packaging_and_wheel.py` ensuring `0` `src/` paths appear in built sdists.
  - *Non-goals*: Publishing a release, bumping `version`, editing `.github/workflows/ci.yml` (`P1-2`/`P1-5B`), or removing local `src/mlog.pyi` from Git (`P2-4`).
- **Files/modules affected**: `MANIFEST.in`, `.github/workflows/publish.yml`, `tests/test_packaging_and_wheel.py`.
- **Dependencies**: None.
- **Shared-file conflict analysis**: Zone `Z5` (packaging subset — zero file overlap with `P1-2`'s `run_tests.py`/`ci.yml`). Completely safe to run in parallel in Wave 1.
- **Implementation steps**:
  1. Remove `include src/mlog.pyi` from `MANIFEST.in` (add `include CHANGELOG.md` if verified clean with `twine check --strict`).
  2. Update `.github/workflows/publish.yml`: add sdist clean-venv install & CLI/import smoke test + `github.ref_name == f"v{mlog.__version__}"` assertion.
  3. Extend `tests/test_packaging_and_wheel.py` to assert `0` `src/` entries in sdist tarballs alongside wheel checks.
  4. Build both artifacts locally (`python3 -m build`), run `twine check --strict dist/*`, and verify clean-venv wheel + sdist installs.
- **Acceptance criteria**: Built sdist contains `0` `src/` entries; wheel and sdist both pass `twine check --strict` and clean-venv smoke tests; `publish.yml` enforces sdist smoke and tag/version parity; `test_imports_and_stub.py` and `test_packaging_and_wheel.py` pass.
- **Focused tests**: `python3 -m unittest tests.test_packaging_and_wheel tests.test_imports_and_stub -v`.
- **Full validation requirements**: `python3 -m build` + clean-venv wheel/sdist smoke + `python3 run_tests.py --fast` (and `--all` pre-merge).
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Not affected (`src/mlog.pyi` stays in Git untouched).
- **Generated-stub implications**: None (`0` stub edits; `mlog.pyi` and `mlog/__init__.pyi` remain packaged in sdist/wheel).
- **Risk level**: Low.
- **Rollback considerations**: Trivial `git revert` across 3 config/test files.
- **Merge prerequisites**: Green `6/6` CI (including `test-matrix` wheel+sdist smoke), verified `0` `src/` paths in sdist, lightweight review.

---

#### `P1-4A`: Modularize Compiler Core (`mlog/compiler.py`)
- **Workstream ID**: `P1-4A` *(Parent: `P1-4`)*
- **Proposed branch name**: `compiler/modularize-lowering`
- **Problem statement**: `mlog/compiler.py` (`7,517` LOC; `compile_call` is `1,667` LOC) is a monolith duplicated in `src/compiler.py`, causing severe merge contention (`Z1`), review friction, and slow incremental type-checking (`370` mypy errors).
- **Root-cause evidence**: Verified AST/LOC audit (`compile_call` `1,667` LOC, `compile_expr` `345` LOC, `compile_draw_method` `313` LOC, `compile_assignment` `279` LOC).
- **Scope and non-goals**:
  - *Scope*: Pure behavior-preserving extraction of cohesive internal helper/mixin modules (e.g., `mlog/_compiler_intrinsics.py` for World/standard intrinsic dispatch, `mlog/_compiler_namespaces.py` for `draw`/`ucontrol`/`ulocate`/`fetch`/`query`/`message`/`cutscene` namespace methods, `mlog/_compiler_arrays.py` for legacy + `mlog.beta` array lowering) with byte-identical MLOG output, identical `CompileError` messages/locations, and unchanged public API (`from mlog.compiler import Compiler`).
  - *Non-goals*: Behavior changes, `mypy` remediation (`P1-5B`), dead-return elimination (`P2-2`), or `content_dataflow.py`/`structurer.py` splits (`P1-4B`/`P1-4C`).
- **Files/modules affected**: `mlog/compiler.py`, new internal `mlog/_compiler_*.py` modules, mirrored `src/compiler.py` & `src/_compiler_*.py`, `src/__init__.py` (`_SUBMODULES`), `tests/test_mirror_parity.py` (auto-validates new pairs).
- **Dependencies**: Must follow `P0-1` (`fix/messaging-cutscene-validation`), `P1-6` (`fix/world-processor-intrinsic-validation`), and `P1-2` (`infra/ci-test-hygiene` mirror-parity gate).
- **Shared-file conflict analysis**: Zones `Z1` (`compiler.py`) and `Z3` (`src/__init__.py`). **Strictly sequential** with `P0-1`, `P1-6`, `P1-5B`, `P2-2` on `Z1`, and serialized on `src/__init__.py` with `P1-4B` and `P1-4C`.
- **Implementation steps**:
  1. Capture baseline MLOG hashes & benchmark timings from `tools/benchmark_compiler.py` (`20` workloads) and `32` corpus files on `main`.
  2. Extract cohesive method groups into internal `mlog/_compiler_*.py` modules (mixin or explicit compiler-delegation pattern keeping `Compiler` method names intact for backward-compatible callers/tests).
  3. Mirror every new/modified module byte-for-byte into `src/` and register new submodule names in `src/__init__.py` `_SUBMODULES`.
  4. Verify `100%` byte-identical MLOG across all `20` benchmarks, `32` corpus files, and full test suite, with `<= 3%` compile-time variance.
- **Acceptance criteria**: `mlog/compiler.py` significantly decomposed (no single function `> 400` LOC); `100%` byte-identical MLOG output; `<= 3%` benchmark latency delta; `0` public API changes; `tests/test_mirror_parity.py` passes; `0` `mypy` error increase.
- **Focused tests**: `python3 tools/benchmark_compiler.py`, `python3 -m unittest tests.test_mirror_parity tests.test_public_api_contracts tests.test_messaging_and_cutscene_validation tests.test_p1_ergonomics tests.test_p2_ergonomics -v`.
- **Full validation requirements**: `tools/benchmark_compiler.py` before/after comparison, `python3 run_tests.py --all`, `mypy` error-count non-regression check.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Every new `mlog/_compiler_*.py` mirrored byte-for-byte in `src/_compiler_*.py` and forwarded in `src/__init__.py`.
- **Generated-stub implications**: None (`0` stub changes; internal `_compiler_*` modules are private).
- **Risk level**: Medium.
- **Rollback considerations**: Clean `git revert -m 1 <merge-sha>`; pure internal reorganization with no external API changes.
- **Merge prerequisites**: Mandatory independent review verifying zero semantic drift + byte-identical benchmark receipt, green `6/6` CI, mirror parity pass.

---

#### `P1-4B`: Modularize Static Content Dataflow (`mlog/content_dataflow.py`)
- **Workstream ID**: `P1-4B` *(Parent: `P1-4`)*
- **Proposed branch name**: `infra/modularize-content-dataflow`
- **Problem statement**: `mlog/content_dataflow.py` (`7,873` LOC — the largest file in the repository, with `resolve_project_modules` `928` LOC, `_extract_local_module_static` `617` LOC, `eval_python_expr` `512` LOC, `_walk_stmts_flow` `472` LOC) is duplicated in `src/content_dataflow.py`, making content analysis maintenance and review difficult.
- **Root-cause evidence**: Verified AST/LOC audit on `main` (`049db8a`); `mlog/content_dataflow.py` is already `mypy`-clean, so any refactor must preserve `0` `mypy` errors.
- **Scope and non-goals**:
  - *Scope*: Pure behavior-preserving extraction of cohesive internal modules (e.g., `mlog/_content_dataflow_eval.py`, `mlog/_content_dataflow_project.py`, `mlog/_content_dataflow_interproc.py`) while keeping all public/re-exported symbols in `mlog/content_dataflow.py` intact.
  - *Non-goals*: Changing dataflow inference semantics, cache serialization formats, or `content_cache.py`/`content_analyzer.py` exception logic (`P0-2`).
- **Files/modules affected**: `mlog/content_dataflow.py`, new `mlog/_content_dataflow_*.py`, `src/` mirrors, `src/__init__.py` (`_SUBMODULES`).
- **Dependencies**: Must follow `P0-2`, `P1-2` (mirror-parity gate), and `P1-4A` (to serialize `src/__init__.py` edits cleanly).
- **Shared-file conflict analysis**: Zones `Z6A` (`content_dataflow.py`) and `Z3` (`src/__init__.py`). Zero overlap with `compiler.py` (`Z1`) or `decompiler/` (`Z6B`), except `src/__init__.py` — serialize merge order `P1-4A` → `P1-4B` → `P1-4C`.
- **Implementation steps**:
  1. Inventory all symbols imported from `mlog.content_dataflow` across `mlog/` and `tests/` to preserve 100% import compatibility.
  2. Extract expression evaluation, project/module resolution + Tarjan SCC, and intraprocedural flow walking into typed internal `mlog/_content_dataflow_*.py` modules.
  3. Mirror into `src/` and register in `src/__init__.py`.
  4. Verify `0` `mypy` errors across all content modules and `100%` identical analysis/cache outputs.
- **Acceptance criteria**: `0` `mypy` errors across `mlog/content*.py` and `mlog/_content_dataflow_*.py`; `0` behavioral/report/cache-key changes; `tests/test_mirror_parity.py` passes; full `--all` suite passes.
- **Focused tests**: `python3 -m unittest tests.test_mirror_parity tests.test_content_api tests.test_content_validator tests.test_project_content_analysis -v` + all `tests/test_content_*` modules.
- **Full validation requirements**: `mypy --no-native-parser --explicit-package-bases mlog/content_dataflow.py mlog/_content_dataflow_*.py mlog/content_analyzer.py mlog/content_validator.py mlog/content_cache.py`, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Every new/modified `mlog/` module mirrored byte-for-byte in `src/` and added to `src/__init__.py`.
- **Generated-stub implications**: None (`0` diffs across all `7` `.pyi` stubs).
- **Risk level**: Medium.
- **Rollback considerations**: Clean `git revert -m 1 <merge-sha>`; no on-disk cache schema impact.
- **Merge prerequisites**: Mandatory independent review, `0` `mypy` errors on content stack, green `6/6` CI, mirror parity pass.

---

#### `P1-4C`: Modularize Decompiler Structurer (`mlog/decompiler/structurer.py`)
- **Workstream ID**: `P1-4C` *(Parent: `P1-4`)*
- **Proposed branch name**: `decompiler/modularize-structurer`
- **Problem statement**: `mlog/decompiler/structurer.py` (`1,858` LOC, with `_structure_range` at `997` LOC) is a dense control-flow recovery monolith duplicated in `src/decompiler/structurer.py`, complicating review and subsequent `mypy` remediation (`24` errors).
- **Root-cause evidence**: Verified AST/LOC audit on `main` (`049db8a`); `mlog/decompiler/structurer.py` carries `24` `mypy` errors and houses loop, branch, short-circuit, and fallback structuring inside one `997`-LOC method.
- **Scope and non-goals**:
  - *Scope*: Pure behavior-preserving extraction of cohesive internal structuring helpers (e.g., loop structuring, branch/elif structuring, jump-target/condition helpers) under `mlog/decompiler/` while preserving exact zero-guessing `UnstructuredNode` fallback behavior and `32/32` corpus output.
  - *Non-goals*: Changing CFG structuring heuristics, introducing speculative `ForNode` recovery (anti-goal), or fixing all `49` decompiler `mypy` errors (`P1-5A`).
- **Files/modules affected**: `mlog/decompiler/structurer.py`, new internal `mlog/decompiler/_structurer_*.py` (if created), `src/decompiler/` mirrors, `src/__init__.py` (`_DECOMP_SUBMODULES` if new submodule added).
- **Dependencies**: Must follow `P2-3B` (`decompiler/roundtrip-cleanup`), `P1-2` (mirror-parity gate), and `P1-4B` (for clean `src/__init__.py` serialization).
- **Shared-file conflict analysis**: Zones `Z6B` (`mlog/decompiler/`) and `Z3` (`src/__init__.py`). Must merge **before** `P1-5A` (`decompiler/mypy-remediation`).
- **Implementation steps**:
  1. Snapshot decompiled Python + `SourceMap` outputs across the `32`-file corpus and decompiler test suite.
  2. Decompose `_structure_range` into well-scoped helper methods/internal modules without altering control-flow predicates or fallback order.
  3. Mirror into `src/decompiler/` and update `src/__init__.py` `_DECOMP_SUBMODULES` if new submodules are added.
  4. Verify `100%` identical decompiled output and source maps across the entire corpus and all round-trip JVM tests.
- **Acceptance criteria**: `_structure_range` decomposed into focused helpers (`< 250` LOC each); `32/32` corpus output byte-identical; zero-guessing `UnstructuredNode` contract untouched; `0` `mypy` error increase.
- **Focused tests**: `python3 -m unittest tests.test_mirror_parity tests.test_corpus_hardening tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_p6_remediation_jvm tests.test_p7_remediation_jvm tests.test_p8_remediation_jvm -v`.
- **Full validation requirements**: `python3 run_tests.py --all`, corpus output diff check.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: All modified/new `mlog/decompiler/` files mirrored byte-for-byte in `src/decompiler/` and registered in `src/__init__.py` `_DECOMP_SUBMODULES`.
- **Generated-stub implications**: None (`0` diffs across all `7` generated stubs and `mlog/decompiler/__init__.pyi`).
- **Risk level**: Medium (strict zero-guessing and ADR-003/ADR-004 invariants).
- **Rollback considerations**: Clean `git revert -m 1 <merge-sha>`.
- **Merge prerequisites**: Mandatory independent review verifying zero structuring-logic drift + `32/32` corpus byte-parity, green `6/6` CI.

---

#### `P1-5A`: Decompiler `mypy` Type-Safety Remediation
- **Workstream ID**: `P1-5A` *(Parent: `P1-5`)*
- **Proposed branch name**: `decompiler/mypy-remediation`
- **Problem statement**: `mlog/decompiler/` currently reports `49` internal `mypy` errors (`structurer.py` `24`, `function_analyzer.py` `8`, `dsl_symbols.py` `7`, `dataflow.py` `7`, `naming.py` `2`, `function_ir.py` `1`), including real `MlogInstruction | None` attribute-access hazards.
- **Root-cause evidence**: Verified via live `mypy --no-native-parser --explicit-package-bases mlog/` baseline (`784` total errors, `49` under `mlog/decompiler/`).
- **Scope and non-goals**:
  - *Scope*: Eliminate all `49` `mypy` errors in `mlog/decompiler/` via precise narrowing, proper annotations, and `None` guards without `# type: ignore` blankets or behavioral drift.
  - *Non-goals*: Core compiler/optimizer/beta stub typing (`P1-5B`), structural splitting (`P1-4C`), or changing decompiler semantics (`P2-3B`).
- **Files/modules affected**: `mlog/decompiler/{structurer,dataflow,function_analyzer,dsl_symbols,naming,function_ir}.py` (plus any `_structurer_*.py` from `P1-4C`) and `src/decompiler/` mirrors.
- **Dependencies**: Must follow `P1-4C` (`decompiler/modularize-structurer`) and `P2-3B` (`decompiler/roundtrip-cleanup`).
- **Shared-file conflict analysis**: Zone `Z6B` only. Disjoint from `Z1` (`P2-2`) so it can execute in parallel with `P2-2` during Wave 4, and must merge before `P1-5B` enables package-wide `mypy` in CI.
- **Implementation steps**:
  1. Run `python3 -m mypy --no-native-parser --explicit-package-bases mlog/decompiler/` to list all remaining errors post-`P1-4C`.
  2. Fix `None`/union narrowing (`assert ... is not None` or explicit guards where runtime `None` is possible) and parameter/return annotations file by file.
  3. Mirror all edits byte-for-byte into `src/decompiler/`.
  4. Verify `0` `mypy` errors across `mlog/decompiler/` and `0` behavioral diff on corpus/JVM tests.
- **Acceptance criteria**: `python3 -m mypy --no-native-parser --explicit-package-bases mlog/decompiler/` exits `0` with `0` errors and `0` new `# type: ignore` blankets; `32/32` corpus and full `--all` suite pass.
- **Focused tests**: `python3 -m unittest tests.test_mirror_parity tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_corpus_hardening -v`.
- **Full validation requirements**: `mypy --no-native-parser --explicit-package-bases mlog/decompiler/`, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: All modified `mlog/decompiler/` files mirrored byte-for-byte in `src/decompiler/`.
- **Generated-stub implications**: None (`0` diffs across all `7` generated stubs).
- **Risk level**: Low.
- **Rollback considerations**: Clean `git revert`.
- **Merge prerequisites**: `0` `mypy` errors in `mlog/decompiler/`, green `6/6` CI, lightweight review checking no `# type: ignore` shortcuts.

---

#### `P1-5B`: Core Package `mypy` Remediation, `mlog.beta` Stub Edge Cases & CI `mypy` Gate
- **Workstream ID**: `P1-5B` *(Parent: `P1-5`)*
- **Proposed branch name**: `infra/mypy-core-typing`
- **Problem statement**: `735` remaining `mypy` errors sit in `8` core files (`compiler.py` `370`, `optimizer.py` `217`, `parser.py` `93`, `validator.py` `23`, `mindustry_validator.py` `19`, `emitter.py` `9`, `metadata.py` `3`, `comments.py` `1`), preventing package-wide `mypy` CI gating. Additionally, `mlog/beta/__init__.pyi` has `2` documented overload edge cases (`Array[float](size=2, block="cell1", default=1.0)` statically accepted; contextual `BlockArray[str] = Array("cell1", 10, int)` widening to `BlockArray[Any]`).
- **Root-cause evidence**: Verified via live `mypy --no-native-parser --explicit-package-bases mlog/` (`784` errors total: `458` `attr-defined` largely from `type(x) is Cls` non-narrowing, `116` `union-attr`, `102` `arg-type`); `mlog/beta/__init__.pyi:50-210`; `docs/RELEASE_NOTES_0.11.0.md` Known Limitations.
- **Scope and non-goals**:
  - *Scope*: Fix both `mlog/beta/__init__.pyi` (and `src/beta/__init__.pyi`) overload edge cases with typing tests; burn down all remaining `mypy` errors across `mlog/` while preserving `type(x) is ...` hot-path speed (`cast` or typed locals where benchmarks show `isinstance` overhead); add `mypy --no-native-parser --explicit-package-bases mlog/` to `.github/workflows/ci.yml` `lint` job.
  - *Non-goals*: PEP 604 `UP007`/`UP045` bulk style migration (`P2-1`), regenerating the `7` `.pyi` stubs (only `3` internal errors in `metadata.py` code, zero stub output changes).
- **Files/modules affected**: `mlog/beta/__init__.pyi`, `mlog/{compiler,optimizer,parser,validator,emitter,mindustry_validator,metadata,comments}.py` (plus `mlog/_compiler_*.py` from `P1-4A`), all `src/` mirrors, `.github/workflows/ci.yml`, `tests/test_unified_array.py` (or typing test module).
- **Dependencies**: Must follow **`P1-1`**, **`P1-4A`**, **`P1-5A`**, **`P2-2`**, and **`P2-3A`** so all structural, optimization, and ergonomics changes to `compiler.py`, `optimizer.py`, `metadata.py`, and `decompiler/` have already settled.
- **Shared-file conflict analysis**: Spans Zones `Z1`, `Z2` (`metadata.py` internal typing only), `Z5` (`ci.yml`), and `Z7` (`optimizer.py`). Must execute **sequentially** at the end of Wave 4 after `P1-5A` and `P2-2`.
- **Implementation steps**:
  1. Fix both `mlog/beta/__init__.pyi` overload edge cases (mirror to `src/beta/__init__.pyi`) and add `mypy` regression assertions proving `Array[float](size=2, block="cell1", default=1.0)` is rejected and `BlockArray[str] = Array("cell1", 10, int)` raises a type mismatch.
  2. Remediate `mypy` errors in clean layers: `comments.py` + `metadata.py` (`4`) → `emitter.py` + `validator.py` + `mindustry_validator.py` (`51`) → `parser.py` (`93`) → `optimizer.py` (`217`) → `compiler.py` + `_compiler_*.py` (`370`). Keep `type(x) is ...` speed on hot loops via `typing.cast` / typed locals where needed.
  3. Mirror every edited file byte-for-byte into `src/`.
  4. Verify `python3 -m mypy --no-native-parser --explicit-package-bases mlog/` reports **`0` errors**, `tools/benchmark_compiler.py` shows `<= 3%` latency variance, and `python3 -m mlog.metadata` produces `0` stub diffs.
  5. Add `mypy --no-native-parser --explicit-package-bases mlog/` to `.github/workflows/ci.yml`.
- **Acceptance criteria**: Package-wide `mypy` exits `0` across all `mlog/` files with `0` blanket `# type: ignore` suppressions; both `mlog.beta` stub edge cases fixed and tested; `<= 3%` compile-time benchmark variance; `0` diffs across `7` generated stubs; CI enforces `mypy`.
- **Focused tests**: `python3 -m mypy --no-native-parser --explicit-package-bases mlog/`, `python3 tools/benchmark_compiler.py`, `python3 -m unittest tests.test_mirror_parity tests.test_unified_array tests.test_imports_and_stub tests.test_public_api_contracts -v`.
- **Full validation requirements**: `python3 run_tests.py --all`, benchmark equivalence + latency check, stub non-diff check.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Every modified `mlog/` file and `mlog/beta/__init__.pyi` mirrored byte-for-byte in `src/`.
- **Generated-stub implications**: `0` diffs across all `7` generated `.pyi` stubs (edit `mlog/beta/__init__.pyi`, which is hand-maintained and linted).
- **Risk level**: Medium (wide core touch + hot-path latency sensitivity + new CI gate).
- **Rollback considerations**: Revert commit atomically (also drops CI `mypy` gate cleanly if reverted).
- **Merge prerequisites**: Mandatory independent review verifying zero runtime behavior change, no `# type: ignore` blankets, `<= 3%` benchmark variance, and green CI with `mypy` enabled.

---

#### `P1-6`: Compile-Time Validation for Sibling World Processor Intrinsics *(Newly Discovered)*
- **Workstream ID**: `P1-6` *(Discovered during Milestone 2 / Milestone 3 audit; **Merged into `main` at `74d1ef8` · PR #6 · `dd44900`**)*
- **Proposed branch name**: `fix/world-processor-intrinsic-validation`
- **Problem statement**: Six sibling World Processor intrinsics (`setmarker`, `effect`, `makemarker`, `status`, `weathersense`, `weatherset`) still bypass compile-time token validation and silently emit bogus MLog tokens (e.g., `effect bogus_fx 0 0 0 0 0`, `setmarker bogus_prop 1 0 0 0`, `weatherset bogus_weather 1`).
- **Root-cause evidence**: Live `compile_py` reproduction in Milestone 3 + direct audit of `../Mindustry/core/src/mindustry/logic/LStatements.java`:
  - **Group A — Assembly-time static tokens (variables invalid in Mindustry)**:
    - `setmarker` (`L2449-2523`): `public LMarkerControl type` (`LMarkerControl.valueOf()` — rejects variables & invalid literals as `InvalidStatement`).
    - `effect` (`L1796-1848`): `new EffectI(LogicFx.get(type), ...)` (static lookup, NOT `builder.var(type)`).
    - `makemarker` (`L2532-2566`): `new MakeMarkerI(type, ...)` (static marker type key, NOT `builder.var(type)`).
  - **Group B — Runtime-variable-capable content operands (variables VALID in Mindustry)**:
    - `status` (`L1429-1484`): `builder.var(effect)` — valid runtime variable OR valid `@status-*` literal/enum.
    - `weathersense` (`L1493-1538`): `builder.var(weather)` — valid runtime variable OR valid weather literal/enum.
    - `weatherset` (`L1547-1588`): `builder.var(weather)` — valid runtime variable OR valid weather literal/enum.
- **Scope and non-goals**:
  - *Scope*: Apply `Compiler._validate_static_enum_arg()` (reusing B2's helper!) to Group A (`setmarker`, `effect`, `makemarker`), and enforce literal/enum-only validation (rejecting invalid string literals & wrong non-variable types while **preserving** `ast.Name` runtime variables and `raw(...)`) for Group B (`status`, `weathersense`, `weatherset`). Verify each case against live Mindustry `v160.7` JVM.
  - *Non-goals*: Changing `message`/`cutscene` (`P0-1`), changing `BaseRegistry` `@`-prefix rules (Section 2), or touching `getblock`/`setblock`/`fetch`/`query` (already validated).
- **Files/modules affected**: `mlog/compiler.py`, `src/compiler.py`, `tests/test_world_processor_validation.py` (new pure-Python regression suite), `tests/test_tier4_weather_and_effects.py`, `tests/test_tier4_audio_markers_and_final.py`, `tests/test_tier4_combat_spawning.py`.
- **Dependencies**: Must follow **`P0-1`** (`fix/messaging-cutscene-validation` — reuses `Compiler._validate_static_enum_arg()`).
- **Shared-file conflict analysis**: Zone `Z1` (`mlog/compiler.py`, `src/compiler.py`). Must execute **after `P0-1` merges** and **before `P1-4A`** (`compiler/modularize-lowering`). Zero overlap with `P1-1` (`Z2`) or `P2-3B` (`Z6B`), so it runs safely in parallel during Wave 2!
- **Implementation steps**:
  1. Live-verify on Mindustry `v160.7` JVM how `setmarker`, `effect`, `makemarker`, `status`, `weathersense`, `weatherset` handle valid enums, invalid literals, and runtime variables.
  2. Wire `setmarker`, `effect`, `makemarker` through `_validate_static_enum_arg(...)` with SSOT registries (`REG_MARKER_CONTROLS`, `REG_LOGIC_FX`, `REG_MARKER_TYPES`).
  3. Wire `status`, `weathersense`, `weatherset` through a shared literal-or-variable helper (matching `format_team_operand` / `format_unit_type_operand` pattern: allow `ast.Name` variables, matching enum, valid string literal via `REG_STATUS_EFFECTS`/`REG_WEATHERS`, `raw(...)`; reject invalid string literals with `difflib` hints and wrong constant/enum types).
  4. Mirror `mlog/compiler.py` → `src/compiler.py`.
  5. Add pure-Python + JVM regression tests covering both valid runtime variables (Group B) and compile-time rejections (Groups A & B).
- **Acceptance criteria**: All `6` opcodes reject invalid string literals with `CompileError` + `difflib` hints; Group A rejects runtime variables while Group B accepts runtime variables (verified on JVM); `raw(...)` escape hatch works for all `6`; all existing Tier 4 and decompiler round-trip tests pass.
- **Focused tests**: `python3 -m unittest tests.test_world_processor_validation tests.test_tier4_weather_and_effects tests.test_tier4_audio_markers_and_final tests.test_tier4_combat_spawning tests.test_decompiler_full_coverage -v`.
- **Full validation requirements**: `python3 run_tests.py --all` (full JVM verification).
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: `mlog/compiler.py == src/compiler.py` byte-identical.
- **Generated-stub implications**: None (`0` diffs across all `7` `.pyi` stubs).
- **Risk level**: Medium (must strictly separate static-only Group A from variable-allowing Group B so valid dynamic `status`/`weather` programs are never broken).
- **Rollback considerations**: Clean single-branch `git revert`.
- **Merge prerequisites**: Mandatory independent review verifying Mindustry `v160.7` JVM semantics for all `6` opcodes, green `6/6` CI, mirror parity pass.

---

### P2 Workstreams (Quality, Performance, Ergonomics & Hygiene)

#### `P2-1`: PEP 604 Typing Migration (`UP007`/`UP045`) & Stub Template Modernization
- **Workstream ID**: `P2-1`
- **Proposed branch name**: `infra/pep604-typing-style`
- **Problem statement**: `pyproject.toml:74-79` carries only `2` remaining Ruff lint ignores (`UP007` `224` `Union[X, Y]` sites + `UP045` `1,326` `Optional[X]` sites = `1,550` Python 3.9-era annotations), even though `requires-python = ">=3.11"`. Additionally, stub generator templates in `mlog/metadata.py` (`L3326`, `L4127`, `L4281`) emit legacy `typing.Dict`/`List`/`Tuple`.
- **Root-cause evidence**: Verified in `pyproject.toml:74-79` and Milestone 1 live `ruff check --select UP007,UP045 --statistics .` (`1,550` sites, `1,546` safe-fixable).
- **Scope and non-goals**:
  - *Scope*: Mechanical rewrite of all `UP007`/`UP045` sites to PEP 604 (`X | Y`, `X | None`) across non-excluded `.py`/`.pyi` files, removal of `UP007` and `UP045` from `[tool.ruff.lint].ignore` in `pyproject.toml` (achieving **zero Ruff lint ignores**), and cleaning unused `Optional`/`Union` imports.
  - *Non-goals*: Logic edits (STRICTLY zero behavioral changes); keep stub template modernization (`mlog/metadata.py` + regenerating `7` stubs) explicitly **out** of this commit unless separately approved so `7` generated stubs stay untouched in the solo style commit.
- **Files/modules affected**: `pyproject.toml`, `~100` `.py` and hand-maintained `.pyi` files across `mlog/`, `src/`, `tests/`, `tools/`, `examples/`.
- **Dependencies**: **Solo Barrier Branch** — MUST run ONLY after all Wave 1–4 branches AND `P2-4` have merged into `main` (zero open feature branches).
- **Shared-file conflict analysis**: Zone `Z4` (touches almost every `.py` file in the repo). **Cannot run in parallel with ANY other branch.**
- **Implementation steps**:
  1. Verify `main` is completely quiet (zero unmerged active branches).
  2. Remove `"UP007"` and `"UP045"` from `pyproject.toml`.
  3. Run targeted Ruff safe fixes (`ruff check --select UP007,UP045,F401 --fix .` — never `--unsafe-fixes`!), manually inspect the `~4` non-autofixable sites, and run `isort .` to keep import blocks clean.
  4. Verify `mlog/`↔`src/` mirror parity (`tests/test_mirror_parity.py`), `mypy --no-native-parser --explicit-package-bases mlog/` (`0` errors), and `0` diffs across the `7` protected `.pyi` stubs.
- **Acceptance criteria**: `[tool.ruff.lint].ignore` is empty (`[]`); `ruff check .` and `isort --check-only .` exit `0`; `mypy` remains at `0` errors; `0` diffs across the `7` protected stubs; `0` runtime/behavioral diffs; full `--all` suite passes.
- **Focused tests**: `python3 -m unittest tests.test_mirror_parity tests.test_imports_and_stub tests.test_public_api_contracts -v`.
- **Full validation requirements**: `ruff check .`, `isort --check-only .`, `mypy --no-native-parser --explicit-package-bases mlog/`, `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Core objective — `ruff check . && isort --check-only .` exit `0` with `0` ignored rules.
- **Mirror parity requirements**: Every modified `mlog/`↔`src/` pair stays byte-identical (`test_mirror_parity.py`).
- **Generated-stub implications**: `0` diffs across the `7` generated `.pyi` stubs (excluded in `pyproject.toml`). Optional future stub-template modernization (`typing.Dict`/`List`/`Tuple` → `dict`/`list`/`tuple` in `mlog/metadata.py`) is deferred to its own stub-regen PR if desired.
- **Risk level**: Low (when strictly mechanical and executed alone).
- **Rollback considerations**: Single-commit `git revert` (safe only before subsequent commits layer on top).
- **Merge prerequisites**: Green `6/6` CI (including `mypy` and Python `3.11`–`3.14` matrix), `0` generated-stub diffs, lightweight mechanical review.

---

#### `P2-2`: Compiler Ergonomics & Diagnostic Enhancements
- **Workstream ID**: `P2-2`
- **Proposed branch name**: `compiler/ergonomics-diagnostics`
- **Problem statement**: (1) `compile_function_def` emits a redundant trailing `set @counter __ret_<fn>` even when every `if`/`elif`/`else` branch inside the function already returns (Milestone B); (2) `CompileError` (`mlog/errors.py:1-25`) outputs only `filename:line:col: message` without optional source-line caret excerpts for CLI/developer usability; (3) `mlog/__all__` exposes `14` internal `_XCallable` protocol classes (`_ControlCallable`..`_UnitLocateCallable`).
- **Root-cause evidence**: Verified in `mlog/errors.py:1-25`, `mlog/__init__.py` / `mlog/metadata.py` (`MLOG_EXPORTS` contains `14` `_XCallable` entries), and Milestone B §4 open note on dead trailing returns.
- **Scope and non-goals**:
  - *Scope*: (a) Omit dead trailing `set @counter __ret_<fn>` in `compile_function_def` ONLY when `_ir_range_always_terminates` proves every execution path returns; (b) add opt-in `format_with_source(source: str)` helper (and CLI display formatting) on `CompileError` while keeping `str(CompileError)` strictly `f"{self.loc}: {self.message}"` for 100% backward compatibility; (c) document/evaluate deprecation of the `14` `_XCallable` exports without breaking `v0.x` contracts (do NOT silently remove from `__all__` without maintainer SemVer sign-off).
  - *Non-goals*: Breaking `str(CompileError)` prefix format, changing `optimize=False` default, or modifying `7` generated stubs without explicit approval.
- **Files/modules affected**: `mlog/errors.py`, `mlog/compiler.py` (or extracted function-lowering helper from `P1-4A`), `mlog/__init__.py` (CLI error formatting), `src/` mirrors, `tests/test_milestone_b_jvm.py` (or new `tests/test_compiler_ergonomics.py`), `docs/compiler.md`.
- **Dependencies**: Must follow **`P1-4A`** (`compiler/modularize-lowering`).
- **Shared-file conflict analysis**: Zones `Z1` (`compiler.py`, `errors.py`) and `Z3` (`mlog/__init__.py`, `src/mlog.py`). Must merge **before** `P1-5B` (`infra/mypy-core-typing`). Disjoint from `P1-5A` (`Z6B`), so it can run alongside `P1-5A` in Wave 4.
- **Implementation steps**:
  1. Audit `_ir_range_always_terminates` soundness across nested `if`/`elif`/`else`, `while`, `for`, `return`, `end()`, and `stop()` paths.
  2. Skip emitting trailing `set @counter __ret_<fn>` when function body provably terminates on all paths; add JVM differential + decompiler round-trip tests.
  3. Add opt-in `CompileError.format_snippet(source)` method in `mlog/errors.py` (preserving `str(err)` byte-for-byte) and wire it into CLI error reporting (`mlog/__init__.py`) without breaking CLI stderr tests.
  4. Mirror all edits byte-for-byte into `src/`.
  5. Record maintainer decision on `_XCallable` `__all__` deprecation (leave `__all__` untouched unless explicitly approved for a minor/major bump).
- **Acceptance criteria**: Provably all-returning functions emit `1` fewer instruction (`set @counter` omitted) with identical JVM execution and clean decompiler round-trip; non-exhaustive functions retain trailing return unchanged; `str(CompileError)` format 100% backward-compatible; `format_snippet()` renders accurate line/caret excerpts.
- **Focused tests**: `python3 -m unittest tests.test_milestone_b_jvm tests.test_p6_remediation_jvm tests.test_public_api_contracts tests.test_decompiler_full_coverage -v` + new ergonomics unit/JVM tests.
- **Full validation requirements**: `python3 run_tests.py --all`, `tools/benchmark_compiler.py`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: `mlog/errors.py == src/errors.py`, `mlog/compiler.py == src/compiler.py`, `mlog/__init__.py == src/mlog.py` byte-identical.
- **Generated-stub implications**: None (`0` stub diffs unless maintainer separately approves removing `_XCallable` from `MLOG_EXPORTS`, which would require regenerating stubs).
- **Risk level**: Low–Medium (dead-return analysis must be sound across all control-flow constructs and preserve decompiler function recovery).
- **Rollback considerations**: Clean `git revert`.
- **Merge prerequisites**: Mandatory independent review verifying termination-proof soundness and decompiler round-trip fidelity, green `6/6` CI.

---

#### `P2-3A`: Optimizer Liveness Bitsets & Shared Def-Use Analysis
- **Workstream ID**: `P2-3A` *(Parent: `P2-3`)*
- **Proposed branch name**: `optimizer/liveness-and-defuse`
- **Problem statement**: `TempRegisterReusePass` uses Python `set[str]` union/difference loops inside `analyze_liveness()` (`mlog/optimizer.py:1243`, `226` LOC), identified in Milestone T as the main remaining compile-time bottleneck on branch-heavy CFGs. Additionally, `SingleUseTempPropagationPass` (`L814`) and `analyze_liveness()` (`L1354`) invoke `_get_ir_defs_uses()` redundantly per iteration.
- **Root-cause evidence**: Verified at `mlog/optimizer.py:326,814,1243,1354,1586` and archived Milestones D, K, and T.
- **Scope and non-goals**:
  - *Scope*: Replace inner `set[str]` fixed-point operations in `analyze_liveness()` with integer bitsets (`int` bitmasks mapped to variable indices) while preserving `analyze_liveness()`'s public return type (`LivenessInfo` with `set[str]` views or lazy decoding so public API tests stay 100% compatible), and cache/share per-IR def-use tables within an optimizer pass iteration without weakening barrier/function-call conservatism.
  - *Non-goals*: Changing `optimize=False` default, altering optimization semantics or adding interprocedural liveness (`P3-4`), or fixing all `217` `mypy` errors in `optimizer.py` (`P1-5B`).
- **Files/modules affected**: `mlog/optimizer.py`, `src/optimizer.py`, `tests/test_ir_optimizer.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_s_jvm.py` (if adding new perf/edge tests).
- **Dependencies**: None (can start immediately in Wave 1).
- **Shared-file conflict analysis**: Zone `Z7` (`mlog/optimizer.py`, `src/optimizer.py`). Completely disjoint from all other Wave 1 branches (`P0-1`, `P0-2`, `P1-2`, `P1-3`, `P2-5`). **Must merge before** `P1-5B` (`infra/mypy-core-typing`).
- **Implementation steps**:
  1. Benchmark baseline `tools/benchmark_compiler.py` (`optimize=True` timings + instruction counts across all `20` workloads).
  2. Implement integer bitmask liveness propagation inside `analyze_liveness()`, mapping each symbol to `1 << idx` and preserving exact `live_in`/`live_out` semantics and public `analyze_liveness()` return contract.
  3. Share/cache `_get_ir_defs_uses` tuples per immutable IR list within fixed-point pass steps where IR has not mutated.
  4. Mirror `mlog/optimizer.py` → `src/optimizer.py`.
  5. Verify `100%` identical optimized MLOG output (or strictly equivalent with `165/165` JVM differential pass) and measurable speedup on branch-heavy benchmarks.
- **Acceptance criteria**: Measurable `optimize=True` speedup on branch-heavy workloads in `tools/benchmark_compiler.py` (`eq=True`); `165/165` differential JVM optimizer cases pass (`test_milestone_r_jvm`, `test_milestone_s_jvm`); `optimize=False` untouched; `0` `mypy` error increase in `optimizer.py`.
- **Focused tests**: `python3 tools/benchmark_compiler.py`, `python3 -m unittest tests.test_ir_optimizer tests.test_milestone_r_jvm tests.test_milestone_s_jvm tests.test_public_api_contracts -v`.
- **Full validation requirements**: `python3 run_tests.py --all`, before/after `tools/benchmark_compiler.py` report.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: `mlog/optimizer.py == src/optimizer.py` byte-identical.
- **Generated-stub implications**: None (`0` diffs across all `7` `.pyi` stubs).
- **Risk level**: Medium (liveness bugs cause silent register-clobbering miscompilations).
- **Rollback considerations**: Clean single-branch `git revert`.
- **Merge prerequisites**: Mandatory independent review verifying bitmask equivalence + barrier handling, `165/165` JVM differential pass, benchmark proof, green `6/6` CI.

---

#### `P2-3B`: Decompiler Helper Deduplication & Round-Trip Edge-Case Fixes
- **Workstream ID**: `P2-3B` *(Parent: `P2-3`; **Merged into `main` at `7a202ee` · PR #7 · `1fbfc5f`**)*
- **Proposed branch name**: `decompiler/roundtrip-cleanup`
- **Problem statement**: Three concrete decompiler defects/duplications exist: (1) `is_python_keyword()` is duplicated verbatim in `mlog/decompiler/structured_ir.py:15` and `mlog/decompiler/dataflow.py:13`; (2) a function parameter named `raw` shadowing `raw("@unit")` inside a decompiled function body raises `CompileError` on round-trip (Milestone P); (3) in `mlog/decompiler/semantics.py`, when an MLog program defines a variable matching a static keyword (e.g., `set announce 1; message announce 3 @wait`), `defined_variables` takes precedence over `KEYWORD_OR_ENUM` and renders `message(announce)` instead of `message("announce")`, which B2 (`P0-1`) now rejects on round-trip.
- **Root-cause evidence**: Verified at `mlog/decompiler/structured_ir.py:15`, `mlog/decompiler/dataflow.py:13`, `mlog/decompiler/semantics.py:188-207`, Milestone P report, and Milestone 2 (`P0-1`) handoff §3.
- **Scope and non-goals**:
  - *Scope*: Single-source `is_python_keyword()` (import from one canonical location, e.g., `semantics.py` or `naming.py`); rename/avoid `raw` parameter shadowing when `raw(...)` is needed inside a recovered function body (or preserve zero-guessing fallback); fix `semantics.py` argument rendering so mandatory static-enum operands (`message` arg 0, `cutscene` arg 0, and sibling static `KEYWORD_OR_ENUM` slots) ALWAYS render as string literals/enums rather than colliding user variables.
  - *Non-goals*: Structurer modularization (`P1-4C`), full decompiler `mypy` pass (`P1-5A`), or speculative `ForNode` recovery.
- **Files/modules affected**: `mlog/decompiler/structured_ir.py`, `mlog/decompiler/dataflow.py`, `mlog/decompiler/semantics.py`, `mlog/decompiler/naming.py` (and/or `function_analyzer.py`), `src/decompiler/` mirrors, `tests/test_milestone_p_jvm.py` (or new `tests/test_decompiler_roundtrip_edge_cases.py`).
- **Dependencies**: Must follow **`P0-1`** (`fix/messaging-cutscene-validation`) so the `set announce 1; message announce 3 @wait` round-trip test exercises B2's compile-time validation directly.
- **Shared-file conflict analysis**: Zone `Z6B` (`mlog/decompiler/`). Must merge **before** `P1-4C` (`decompiler/modularize-structurer`) and `P1-5A` (`decompiler/mypy-remediation`). Disjoint from `P1-1` (`Z2`) and `P1-6` (`Z1`) in Wave 2.
- **Implementation steps**:
  1. Single-source `is_python_keyword()` in one decompiler module and import it in `structured_ir.py` and `dataflow.py` (re-export if any external test imports it directly).
  2. Fix `raw`-parameter shadowing during function-parameter naming/rendering so `raw("@...")` calls inside recovered functions never collide with a parameter named `raw`.
  3. Update `decompiler/semantics.py` rendering for static `KEYWORD_OR_ENUM` slots (especially `message` arg 0 and `cutscene` arg 0) so `defined_variables` never turns a static MLog enum keyword into a bare Python variable reference.
  4. Mirror all edited files byte-for-byte into `src/decompiler/`.
  5. Add pure-Python + JVM round-trip regression tests for `set announce 1; message announce 3 @wait`, `set pan 1; cutscene pan ...`, and `raw`-parameter shadowing.
- **Acceptance criteria**: Single `is_python_keyword()` implementation; `set announce 1; message announce 3 @wait` decompiles to `message("announce", 3)` (or `MessageType.ANNOUNCE`) and round-trips cleanly through `compile_py`; `raw`-parameter round-trip passes; `32/32` corpus parity intact; zero-guessing contract upheld.
- **Focused tests**: `python3 -m unittest tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_milestone_p_jvm tests.test_corpus_hardening tests.test_mirror_parity -v`.
- **Full validation requirements**: `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: All modified `mlog/decompiler/*.py` files mirrored byte-for-byte in `src/decompiler/`.
- **Generated-stub implications**: None (`0` diffs across all `7` generated stubs and `mlog/decompiler/__init__.pyi`).
- **Risk level**: Low–Medium (must ensure `semantics.py` change only affects truly static `KEYWORD_OR_ENUM` slots and never breaks opcodes where a variable is legitimately read).
- **Rollback considerations**: Clean `git revert`.
- **Merge prerequisites**: Mandatory independent review verifying `semantics.py` role precedence + zero-guessing contract, green `6/6` CI, `32/32` corpus pass.

---

#### `P2-4`: `src/` Mirror-Parity Automation, Test-Import Migration & Lifecycle ADR
- **Workstream ID**: `P2-4`
- **Proposed branch name**: `infra/src-mirror-lifecycle`
- **Problem statement**: `75` of `140` test modules still import `src.*` instead of canonical `mlog.*`, and `48` mirrored files (`~50,000` LOC) must be manually synced on every edit even though `src/__init__.py` already forwards all `src.<mod>` imports to `mlog.<mod>` via `sys.modules`.
- **Root-cause evidence**: Verified via `grep -rn -l "from src\.\|import src\." tests/ | wc -l` → `75` test modules; `src/__init__.py:1-79` forwards all submodules; `48/50` common files duplicated manually.
- **Scope and non-goals**:
  - *Scope*: (1) Migrate `~73` legacy test modules from `src.*` to `mlog.*` while explicitly preserving dedicated backward-compatibility tests (`test_src_compat*` / `test_imports_and_stub.py`) proving `src.<mod> is mlog.<mod>` identity; (2) add a small developer helper script (`tools/sync_src_mirror.py` with `--check` and `--sync`) to eliminate manual copy errors; (3) draft a formal ADR in `docs/adr/` evaluating long-term physical `src/*.py` retirement (keeping `src/__init__.py` shim) for future maintainer approval.
  - *Non-goals*: Deleting physical `src/*.py` mirror files in this branch — **MUST preserve the byte-for-byte mirror-parity invariant until a new ADR is explicitly accepted!**
- **Files/modules affected**: `~73` `tests/test_*.py` files, `tools/sync_src_mirror.py` (new), `docs/adr/0007-src-mirror-lifecycle.md` (proposed draft ADR) + `docs/adr/README.md`.
- **Dependencies**: Must follow **`P1-2`** (`infra/ci-test-hygiene`) and all Wave 1–4 branches (runs in Wave 5 right before `P2-1` so `75` test file diffs never collide with Wave 1–4 test additions or `P2-1` PEP 604 rewrites).
- **Shared-file conflict analysis**: Touches `~75` test modules (overlapping `Z4`) and `docs/adr/`. Must run **solo** in Wave 5 prior to `P2-1`.
- **Implementation steps**:
  1. Add `tools/sync_src_mirror.py` (`--check` verifies exact parity; `--sync` copies `mlog/` → `src/`).
  2. Migrate non-compat `tests/test_*.py` imports from `from src.` / `import src.` to `from mlog.` / `import mlog.`, keeping dedicated `src.*` shim identity tests intact.
  3. Draft `docs/adr/0007-src-mirror-lifecycle.md` (Status: `Proposed`) documenting options, compatibility guarantees, and migration checklist for eventually retiring duplicated physical files while retaining `src/__init__.py`.
  4. Verify `tests/test_mirror_parity.py`, `tests/test_agent_memory.py`, and full `--all` suite pass.
- **Acceptance criteria**: All non-compat tests import canonical `mlog.*`; dedicated `src.*` backward-compatibility tests still pass (`src.mlog is mlog`, `src.compiler.Compiler is mlog.compiler.Compiler`); physical `mlog/`↔`src/` byte-parity invariant remains `100%` intact; `tools/sync_src_mirror.py --check` exits `0`.
- **Focused tests**: `python3 tools/sync_src_mirror.py --check`, `python3 -m unittest tests.test_mirror_parity tests.test_imports_and_stub tests.test_agent_memory -v`.
- **Full validation requirements**: `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0` — import rewrites must preserve `isort` ordering).
- **Mirror parity requirements**: Preserved 100% unchanged; automated via `tools/sync_src_mirror.py`.
- **Generated-stub implications**: None (`0` stub edits).
- **Risk level**: Low–Medium (wide test import touch; ADR is `Proposed` only, no runtime removal).
- **Rollback considerations**: Clean `git revert`.
- **Merge prerequisites**: Green `6/6` CI, `src.*` shim compatibility tests verified, mandatory independent review if ADR recommends future architectural change.

---

#### `P2-5`: JVM Harness Cleanliness (`tools/harness/MindustryHarness.java`)
- **Workstream ID**: `P2-5`
- **Proposed branch name**: `infra/jvm-harness-cleanup`
- **Problem statement**: `tools/harness/MindustryHarness.java` duplicates parts of `appendObservableCoreState()` (`L364`) in its final-state dump block (Milestone Q), does not reset `GlobalVars.rand` inside `resetWorld()` (Milestones R/S — potential non-determinism for tests using `op rand`), and triggers `sun.misc.Unsafe` `javac` warnings (Milestones S/AL).
- **Root-cause evidence**: Verified at `tools/harness/MindustryHarness.java:364,982` and archived Milestones Q, R, S, AL.
- **Scope and non-goals**:
  - *Scope*: Deduplicate final-state dump via `appendObservableCoreState()`, deterministically reset `GlobalVars.rand` in `resetWorld()`, and resolve/suppress `javac` `sun.misc.Unsafe` build warnings cleanly in `tools/build_harness.py` or `MindustryHarness.java` without changing wire protocol.
  - *Non-goals*: Modifying `../Mindustry` (strictly forbidden), changing the JSON/line daemon protocol, or upgrading to `v160.9` (`P3-2`).
- **Files/modules affected**: `tools/harness/MindustryHarness.java`, `tools/build_harness.py` (if compiler flags adjusted), `tests/test_harness_classpath.py`.
- **Dependencies**: None.
- **Shared-file conflict analysis**: Zone `Z8` (Java harness only). **Zero file overlap** with any Python compiler/decompiler/optimizer/CI branch — completely safe in Wave 1 parallel execution!
- **Implementation steps**:
  1. Deduplicate the final-state dump block in `MindustryHarness.java` to call `appendObservableCoreState()`.
  2. Reset `GlobalVars.rand` seed deterministically inside `resetWorld()` and add a JVM test verifying repeatable `op rand` execution across daemon resets.
  3. Address `javac` `sun.misc.Unsafe` warning cleanly and rebuild harness via `python3 tools/build_harness.py --test`.
  4. Run the full `--jvm` suite (`735+` tests) and `--all` suite to confirm zero regressions.
- **Acceptance criteria**: `python3 tools/build_harness.py --test` exits `0` with clean compiler output; all `735+` JVM tests pass identically; repeated `op rand` runs across daemon resets are deterministic.
- **Focused tests**: `python3 tools/build_harness.py --test`, `python3 -m unittest tests.test_harness_classpath tests.test_milestone_r_jvm tests.test_milestone_s_jvm -v`.
- **Full validation requirements**: `python3 run_tests.py --jvm` and `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required if `tools/build_harness.py` or Python test files are modified (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Not applicable (`tools/` is not mirrored).
- **Generated-stub implications**: None (`0` stub edits).
- **Risk level**: Low.
- **Rollback considerations**: Clean `git revert` + rebuild harness.
- **Merge prerequisites**: Green `6/6` CI (specifically `jvm-v160-7` passing with `0` skips), `build_harness.py --test` pass, lightweight review.

---

### P3 Workstreams (Deferred / Postponed — Full Specifications & Deferral Triggers)

All `4` P3 items are **intentionally deferred** post-Wave 5. Each is fully specified below with explicit activation triggers so none are lost or prematurely started.

#### `P3-1`: Python `3.15` Support *(Deferred)*
- **Workstream ID**: `P3-1`
- **Proposed branch name**: `infra/python-315-support` *(Do not create until trigger met)*
- **Problem statement**: Python `3.15` was explicitly deferred in Milestone B9 (`3e09e67`) because pre-release `3.15` lacked stable `setuptools`, `build`, `mypy`, `ruff`, and `isort` wheels/AST compatibility.
- **Root-cause evidence**: Commit `3e09e67` (`chore(policy): defer Python 3.15 and restrict support matrix to 3.11-3.14`), `pyproject.toml:16-24`, `.github/workflows/ci.yml:46-54`.
- **Scope and non-goals**: *Scope*: Add `3.15` to `pyproject.toml` classifiers and `.github/workflows/ci.yml` `test-matrix`, verify AST compatibility (e.g., `ast.DictComp`, `ast.Constant` deprecations), and update `README.md`/`.agents/memory/context.md`. *Non-goals*: Dropping Python `3.11`, supporting alpha/beta pre-releases.
- **Files/modules affected**: `pyproject.toml`, `.github/workflows/ci.yml`, `mlog/parser.py`, `mlog/compiler.py`, `mlog/content_dataflow.py` (only if `3.15` AST changes require guards) + `src/` mirrors, `README.md`, `.agents/memory/context.md`.
- **Dependencies**: External trigger — Python `3.15` RC/GA release + stable wheels for `ruff`, `isort`, `mypy`, `build`, `setuptools` on `actions/setup-python`.
- **Shared-file conflict analysis**: Zone `Z5` (`ci.yml`, `pyproject.toml`) + optional `Z1`/`Z6A`.
- **Implementation steps**: (1) Test full `--fast` and wheel/sdist build on Python `3.15` RC/GA; (2) fix any AST/stdlib incompatibilities; (3) add `"3.15"` to CI matrix and `pyproject.toml` classifiers; (4) update docs.
- **Acceptance criteria**: CI `3.15` job passes `--fast` + wheel/sdist smoke + `ruff`/`isort`/`mypy` with `0` errors.
- **Focused tests**: `python3.15 run_tests.py --fast` + clean-venv wheel/sdist smoke.
- **Full validation requirements**: Full `ci.yml` matrix (`3.11`–`3.15`) + `--all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Required for any `mlog/` edits.
- **Generated-stub implications**: None unless Python `3.15` typing changes affect `.pyi` syntax.
- **Risk level**: Medium.
- **Rollback considerations**: Clean `git revert` removing `3.15` from matrix/classifiers.
- **Merge prerequisites**: Python `3.15` RC/GA available, mandatory independent review, green full CI.
- **Deferral rationale**: Pre-release ecosystem instability violates `main` stability policy; zero user impact until `3.15` GA ships.

---

#### `P3-2`: Mindustry `v160.9`+ Baseline Promotion *(Deferred)*
- **Workstream ID**: `P3-2`
- **Proposed branch name**: `runtime/mindustry-v160-9-promotion` *(Do not create until ADR-006 criteria met)*
- **Problem statement**: `mlog-py` pins Mindustry `v160.7` as default baseline per [ADR-006](adr/0006-mindustry-baseline-policy.md), while `v160.9` (which changed `UnitAssembler.@config` semantics) is isolated in non-blocking `.github/workflows/mindustry-v160-9.yml`.
- **Root-cause evidence**: [ADR-006](adr/0006-mindustry-baseline-policy.md), `.github/workflows/ci.yml:125-134`, `.github/workflows/mindustry-v160-9.yml`, Milestones AK–AN.
- **Scope and non-goals**: *Scope*: Re-extract static content DB (`mlog/content/`), registry data (`mlog/mlog_registry_data.py`), regenerate all `7` `.pyi` stubs, update `ci.yml` pinned SHA/`archash`/`lz4-java`, reconcile `UnitAssembler.@config` & any new opcodes, write superseding ADR. *Non-goals*: Dual-version v7/v8 runtime flags.
- **Files/modules affected**: `mlog/content/*`, `mlog/mlog_registry_data.py`, `mlog/mlog_registry.py`, `mlog/metadata.py`, `src/` mirrors, all `7` generated `.pyi` stubs, `tools/harness/MindustryHarness.java`, `.github/workflows/ci.yml`, `docs/adr/0006-mindustry-baseline-policy.md` (superseded by new ADR), `docs/mlog-command-coverage.md`, `tests/test_content_api.py`.
- **Dependencies**: All `5` promotion criteria in [ADR-006](adr/0006-mindustry-baseline-policy.md) + explicit maintainer approval + `P1-2` verified `mindustry-v160-9.yml` dispatch.
- **Shared-file conflict analysis**: Cross-cutting across `Z2`, `Z5`, `Z8` (effectively a solo baseline-upgrade barrier).
- **Implementation steps**: (1) Verify all `5` ADR-006 promotion gates; (2) run `extract_content.py` & `extract_registry.py` against target Mindustry tag; (3) regenerate all `7` stubs via `python3 -m mlog.metadata`; (4) update harness, CI pin, and docs; (5) write new ADR superseding ADR-006.
- **Acceptance criteria**: `100%` `--all` JVM suite passes against new pinned Mindustry tag with `0` skips; content DB, registry, and `7` stubs cleanly regenerated; new ADR accepted.
- **Focused tests**: `tests/test_content_api.py`, `tests/test_milestone_al_jvm.py`, `tests/test_tier4_*`, `tests/test_imports_and_stub.py`.
- **Full validation requirements**: `python3 -m mlog.metadata`, `python3 tools/build_harness.py --test`, `python3 run_tests.py --all`, CI cold+warm cache verification.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Full `mlog/`↔`src/` + `7`-stub parity.
- **Generated-stub implications**: **Regenerates all `7` protected `.pyi` stubs** and static content DB.
- **Risk level**: High (upstream engine semantic changes + global DB/stub regeneration).
- **Rollback considerations**: Atomic revert of baseline PR + CI cache key rollback.
- **Merge prerequisites**: ADR-006 5-gate sign-off, explicit maintainer approval, mandatory independent review, green `6/6` CI.
- **Deferral rationale**: Strictly gated by ADR-006 until target Mindustry release stabilizes and maintainer approves baseline bump.

---

#### `P3-3`: Recursive Functions via Opt-In Software Call Stack *(Deferred)*
- **Workstream ID**: `P3-3`
- **Proposed branch name**: `compiler/recursive-functions-stack` *(Do not create without dedicated ADR)*
- **Problem statement**: Direct and mutual recursion are currently rejected with `CompileError` per [ADR-003](adr/0003-p6-control-flow-and-recursion-contracts.md) because MLog has no hardware call stack and functions use a single scalar `__ret_<fn>` return-address register.
- **Root-cause evidence**: [ADR-003](adr/0003-p6-control-flow-and-recursion-contracts.md), `mlog/compiler.py` recursion detection.
- **Scope and non-goals**: *Scope*: Design and implement an opt-in Memory-Cell/Bank-backed software call stack (e.g., `@recursive(stack="cell1")` or compiler option) pushing/popping return address + live locals, with stack-overflow bounds policy and decompiler handling (`UnstructuredNode` fallback unless provably structured). *Non-goals*: Enabling software stack overhead on non-recursive functions or relaxing ADR-003's default rejection of unbounded recursion.
- **Files/modules affected**: New ADR in `docs/adr/`, `mlog/parser.py`, `mlog/compiler.py` (+ `_compiler_*.py`), `mlog/decompiler/function_analyzer.py`, `src/` mirrors, `docs/compiler.md`, new JVM tests.
- **Dependencies**: `P1-4A` (`compiler/modularize-lowering`), `P1-5B` (`mypy`), and a newly approved ADR defining ABI, memory-block protocol, and instruction-budget constraints.
- **Shared-file conflict analysis**: Zones `Z1` (`compiler.py`, `parser.py`) and `Z6B` (`decompiler/function_analyzer.py`).
- **Implementation steps**: (1) Author and approve software-stack ABI ADR; (2) implement opt-in stack prologue/epilogue lowering; (3) ensure optimizer treats stack ops as side-effect barriers; (4) verify JVM execution (factorial, Fibonacci, mutual recursion) and decompiler fallback safety.
- **Acceptance criteria**: Non-recursive functions emit byte-identical code (`0` overhead); opt-in recursive functions execute accurately on live Mindustry `v160.7` JVM within 1,000-instruction limits; unadorned recursion remains rejected per ADR-003.
- **Focused tests**: New pure-Python + JVM recursion test suite + `test_p6_remediation_jvm.py`.
- **Full validation requirements**: `python3 run_tests.py --all`, `tools/benchmark_compiler.py`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: Full `mlog/`↔`src/` parity.
- **Generated-stub implications**: Only if a new public decorator/parameter is added to `mlog.__all__` (would require `python3 -m mlog.metadata`).
- **Risk level**: High (instruction budget pressure against Mindustry's 1,000-instruction cap + ABI complexity).
- **Rollback considerations**: Clean `git revert` if opt-in and isolated behind explicit decorator/flag.
- **Merge prerequisites**: Approved design ADR, mandatory independent review, green `6/6` CI.
- **Deferral rationale**: High instruction/memory cost in Mindustry's 1,000-instruction hardware model and low practical demand compared to iterative loops; requires formal ADR first.

---

#### `P3-4`: Interprocedural Optimizer Liveness & Cross-Block Coalescing *(Deferred)*
- **Workstream ID**: `P3-4`
- **Proposed branch name**: `optimizer/interprocedural-liveness` *(Do not create without register-pressure evidence)*
- **Problem statement**: `IROptimizerPipeline` (`mlog/optimizer.py`) treats function calls and non-local control-flow edges conservatively as liveness barriers (Milestone C), leaving potential register/temp coalescing unexploited on large multi-function programs.
- **Root-cause evidence**: Archived Milestone C report and `mlog/optimizer.py` call/barrier handling in `_get_ir_defs_uses()` / `analyze_liveness()`.
- **Scope and non-goals**: *Scope*: Whole-program call-graph summary (`MOD`/`REF` register sets per user function) + sound cross-block copy coalescing under `optimize=True`, proven against differential JVM execution. *Non-goals*: Changing `optimize=False` default or weakening indirect-jump (`@counter`) safety barriers.
- **Files/modules affected**: `mlog/optimizer.py`, `src/optimizer.py`, `tests/test_ir_optimizer.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_s_jvm.py`.
- **Dependencies**: `P2-3A` (`optimizer/liveness-and-defuse`) and `P1-5B` (`infra/mypy-core-typing`).
- **Shared-file conflict analysis**: Zone `Z7` (`mlog/optimizer.py`, `src/optimizer.py`).
- **Implementation steps**: (1) Profile real-world register pressure to justify complexity; (2) write soundness specification for call-graph `MOD`/`REF` summaries and `@counter` barriers; (3) implement interprocedural liveness & coalescing; (4) verify `100%` JVM differential equivalence.
- **Acceptance criteria**: Measurable instruction/register reduction on multi-function benchmarks with `100%` JVM differential equivalence (`eq=True`) and `<= 5%` compile-time overhead.
- **Focused tests**: `tools/benchmark_compiler.py`, `tests/test_ir_optimizer.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_s_jvm.py`.
- **Full validation requirements**: `python3 run_tests.py --all`.
- **Ruff/isort requirements**: Required (`ruff check . && isort --check-only .` exit `0`).
- **Mirror parity requirements**: `mlog/optimizer.py == src/optimizer.py` byte-identical.
- **Generated-stub implications**: None.
- **Risk level**: High (high miscompilation surface across call boundaries and indirect jumps).
- **Rollback considerations**: Clean `git revert`.
- **Merge prerequisites**: Soundness proof, mandatory independent review, `100%` differential JVM pass, green `6/6` CI.
- **Deferral rationale**: Low urgency until real MLog programs hit variable/instruction limits that current 5-pass fixed-point optimization cannot solve; high soundness-verification cost.

---

### Explicitly Rejected Anti-Goals (Do Not Implement)

1. **Mindustry v7 (`v146`) legacy compatibility**: Violates v8-only baseline invariant ([ADR-006](adr/0006-mindustry-baseline-policy.md)).
2. **Runtime heap collections (`list`, `dict`, `set`), arbitrary user classes, `try/except`, `async/await`**: Incompatible with Mindustry's flat register file and 1,000-instruction hardware model (`LocalArray`/`BlockArray` and `IntEnum` are the right abstractions).
3. **Speculative `ForNode` recovery or irreducible-loop guessing in the decompiler**: Proven unsound in Milestones F and G; violates the Zero-Guessing contract (`UnstructuredNode` fallback).
4. **Switching `compile_py(..., optimize=False)` default to `True` without a major-version ADR**: Violates safe-default invariants.
5. **Binary compressed `LogicBlock` schematic serialization (`maxLinkNameLength = 64`)**: Out of plain-text vanilla MLog scope per [ADR-006](adr/0006-mindustry-baseline-policy.md).

---

## 4. Shared-File Conflict Zones, Complete Dependency DAG & Execution Waves

### Shared-File Conflict Zones (Cross-Directory Conflicts Included)

> [!IMPORTANT]
> Separate directories (`mlog/compiler.py` vs `mlog/content_dataflow.py` vs `mlog/decompiler/structurer.py`) do **NOT** guarantee conflict-free parallel work in `mlog-py` because new submodules all register in **`src/__init__.py`** (`Z3`), test reorganizations collide across **`tests/`** and **`run_tests.py`** (`Z4`/`Z5`), and CI gates share **`.github/workflows/ci.yml`** (`Z5`).

| Zone | Files / Surfaces | Contending Workstreams | Concurrency Rule |
| :---: | :--- | :--- | :--- |
| **`Z1`** | `mlog/compiler.py`, `src/compiler.py`, `mlog/parser.py`, `src/parser.py`, `mlog/errors.py`, `src/errors.py` | `P0-1`, `P1-6`, `P1-4A`, `P2-2`, `P1-5B` | **Strictly sequential** — max `1` active branch in `Z1`. |
| **`Z2`** | `mlog/extract_registry.py`, `mlog/mlog_registry_data.py`, `mlog/mlog_registry.py`, `mlog/metadata.py` (+ `src/` mirrors) + **all `7` generated `.pyi` stubs** | `P1-1`, `P1-5B` (`metadata.py` 3 errors), `P3-2` | **Strictly sequential** — never run two stub/metadata branches in parallel. |
| **`Z3`** | `mlog/__init__.py`, `src/mlog.py`, `src/__init__.py` (`_SUBMODULES`, `_DECOMP_SUBMODULES`) | `P1-4A`, `P1-4B`, `P1-4C`, `P2-2`, `P2-4` | **Serialize merges** whenever `src/__init__.py` or `__all__` changes. |
| **`Z4`** | `pyproject.toml`, `~75`–`100` `.py` files across `mlog/`, `src/`, `tests/`, `tools/`, `examples/` | `P2-4` (`75` test files), `P2-1` (`~100` files) | **Solo barrier** — zero concurrent branches during Wave 5 (`P2-4` then `P2-1`). |
| **`Z5`** | `run_tests.py`, `.github/workflows/ci.yml`, `.github/workflows/publish.yml`, `MANIFEST.in` | `P1-2` (`run_tests.py`, `ci.yml`), `P1-3` (`MANIFEST.in`, `publish.yml`), `P1-5B` (`ci.yml`) | `P1-2` and `P1-3` are file-disjoint (safe in parallel); `P1-5B` must follow `P1-2`. |
| **`Z6A`** | `mlog/content_cache.py`, `mlog/content_analyzer.py`, `mlog/content_dataflow.py` (+ `src/`) | `P0-2` (`cache`/`analyzer`), `P1-4B` (`dataflow`) | File-disjoint; sequence `P1-4B` after `P0-2` + `P1-2` for clean verification. |
| **`Z6B`** | `mlog/decompiler/*.py` (+ `src/decompiler/*.py`) | `P2-3B`, `P1-4C`, `P1-5A` | **Strictly sequential**: `P2-3B` → `P1-4C` → `P1-5A`. |
| **`Z7`** | `mlog/optimizer.py`, `src/optimizer.py` | `P2-3A`, `P1-5B`, `P3-4` | **Strictly sequential**: `P2-3A` → `P1-5B` (→ deferred `P3-4`). |
| **`Z8`** | `tools/harness/MindustryHarness.java`, `tools/build_harness.py`, `tests/test_harness_classpath.py` | `P2-5`, `P3-2` | Disjoint from all Python compiler/decompiler/content modules. |

### Complete Dependency DAG

```mermaid
flowchart TD
    M4["Milestone 4 Complete\n(Gate 0 PASS · P0-1 merged at 66f38c9)"]

    subgraph W1["Wave 1: Remaining Parallel-Safe Start (5 Disjoint Streams — NEXT MILESTONE)"]
        P01["P0-1: fix/messaging-cutscene-validation\n(MERGED 66f38c9 · Gate 0 PASS)"]
        P02["P0-2: fix/content-exception-narrowing\n(Z6A: cache/analyzer)"]
        P12["P1-2: infra/ci-test-hygiene\n(Z5: run_tests/ci.yml/parity)"]
        P13["P1-3: infra/sdist-packaging-hygiene\n(Z5-disjoint: MANIFEST/publish)"]
        P23A["P2-3A: optimizer/liveness-and-defuse\n(Z7: optimizer.py)"]
        P25["P2-5: infra/jvm-harness-cleanup\n(Z8: MindustryHarness.java)"]
    end

    IC1{"IC-1: Wave 1 Checkpoint\n(0 P0s · 0 fast Mindustry skips · parity live)"}

    subgraph W2["Wave 2: Semantic Parity & Validation (3 Disjoint Streams)"]
        P16["P1-6: fix/world-processor-intrinsic-validation\n(Z1: 6 sibling opcodes + raw/D1 tests)"]
        P11["P1-1: runtime/vars-queries-token\n(Z2: @queries + 7 stubs)"]
        P23B["P2-3B: decompiler/roundtrip-cleanup\n(Z6B: semantics/get_hud/raw/dedup)"]
    end

    IC2{"IC-2: Wave 2 Checkpoint\n(53/53 opcode parity · all WP ops validated)"}

    subgraph W3["Wave 3: Monolith Modularization (Serialized on Z3 src/__init__.py)"]
        P14A["P1-4A: compiler/modularize-lowering\n(Z1 + Z3)"]
        P14B["P1-4B: infra/modularize-content-dataflow\n(Z6A + Z3)"]
        P14C["P1-4C: decompiler/modularize-structurer\n(Z6B + Z3)"]
    end

    IC3{"IC-3: Wave 3 Checkpoint\n(Byte-identical MLOG · <=3% latency · 32/32 corpus)"}

    subgraph W4["Wave 4: Full Package Typing & Ergonomics"]
        P15A["P1-5A: decompiler/mypy-remediation\n(Z6B: 49 -> 0 mypy errors)"]
        P22["P2-2: compiler/ergonomics-diagnostics\n(Z1 + Z3: dead-ret/snippets/msg-kwargs/assign)"]
        P15B["P1-5B: infra/mypy-core-typing\n(Z1/Z2/Z5/Z7 + beta.pyi + CI mypy)"]
    end

    IC4{"IC-4: Wave 4 Checkpoint\n(0 mypy errors repo-wide · CI mypy active)"}

    subgraph W5["Wave 5: Solo Barriers (Strictly Sequential, Quiet main)"]
        P24["P2-4: infra/src-mirror-lifecycle\n(Z3 + Z4 tests + ADR draft)"]
        P21["P2-1: infra/pep604-typing-style\n(Z4 Solo: 1,550 UP007/UP045 -> 0 ignores)"]
    end

    IC5{"IC-5: Active Roadmap Complete\n(0 Ruff ignores · 0 mypy · 53/53 · clean sdist)"}

    subgraph P3["Deferred Backlog (Post-Wave 5, Trigger/ADR-Gated)"]
        P31["P3-1: Python 3.15 (wait for GA)"]
        P32["P3-2: Mindustry v160.9+ (ADR-006 5 gates)"]
        P33["P3-3: Recursion Stack (new ABI ADR)"]
        P34["P3-4: Interproc Optimizer (pressure + proof)"]
    end

    M4 --> P02 & P12 & P13 & P23A & P25
    P01 -.->|"done"| IC1
    P02 & P12 & P13 & P23A & P25 --> IC1

    IC1 --> P16 & P11 & P23B
    P16 & P11 & P23B --> IC2

    IC2 --> P14A
    P14A --> P14B
    P14B --> P14C
    P14C --> IC3

    IC3 --> P15A & P22
    P15A & P22 --> P15B
    P15B --> IC4

    IC4 --> P24
    P24 --> P21
    P21 --> IC5

    IC5 -.-> P31 & P32 & P33 & P34
```

### Parallel Safety vs. Incompatible Branch Pairs

- **Safe Parallel Groups**:
  - **Wave 1 (Next Milestone)**: `P0-2`, `P1-2`, `P1-3`, `P2-3A`, `P2-5` — **all 5 remaining Wave 1 streams touch completely disjoint files** (`P0-1` already merged at `66f38c9`).
  - **Wave 2**: `P1-6` (`Z1`), `P1-1` (`Z2`), `P2-3B` (`Z6B`) — **all 3 touch completely disjoint files**.
  - **Wave 4 (Phase A)**: `P1-5A` (`Z6B`) and `P2-2` (`Z1`/`Z3`) — **file-disjoint**.
- **Unsafe / Forbidden Parallel Pairs**:
  - Any two of `{P0-1, P1-6, P1-4A, P2-2, P1-5B}` (`compiler.py` `Z1` collisions).
  - Any two of `{P1-4A, P1-4B, P1-4C}` merging concurrently (`src/__init__.py` `Z3` collisions — develop carefully or serialize rebase/merge order `P1-4A` → `P1-4B` → `P1-4C`).
  - Any two of `{P2-3B, P1-4C, P1-5A}` (`mlog/decompiler/` `Z6B` collisions).
  - `{P1-1, P1-5B}` (`metadata.py` `Z2` collisions).
  - `{P2-3A, P1-5B}` (`optimizer.py` `Z7` collisions).
  - `{P1-2, P1-5B}` (`.github/workflows/ci.yml` `Z5` collisions) or `{P1-2, P2-4}` (`tests/` file-move vs import-rewrite collisions).
  - `P2-4` or `P2-1` alongside **ANY** other open branch (`Z4` repo-wide conflict storm).

### Canonical Merge Order into `main` & Stability Protocol

**Canonical Merge Sequence (17 Active Branches)**:
1. ~~`P0-1` (`fix/messaging-cutscene-validation`)~~ — **MERGED** at `66f38c9` (Gate 0 review `PASS` at `55124bf`)
2. ~~`P1-2` (`infra/ci-test-hygiene`)~~ — **MERGED** at `76c818c` (PR #1 @ `69a0431`)
3. ~~`P0-2` (`fix/content-exception-narrowing`)~~ — **MERGED** at `a67bcb1` (PR #2 @ `513ab3a`)
4. ~~`P1-3` (`infra/sdist-packaging-hygiene`)~~ — **MERGED** at `172b44a` (PR #4 @ `c028f0c`)
5. ~~`P2-3A` (`optimizer/liveness-and-defuse`)~~ — **MERGED** at `07393e3` (PR #5 @ `e7eb08d`)
6. ~~`P2-5` (`infra/jvm-harness-cleanup`)~~ — **MERGED** at `e8412de` (PR #3 @ `f82d28e`) → **`[IC-1]` COMPLETE**
7. ~~`P1-6` (`fix/world-processor-intrinsic-validation`)~~ — **MERGED** at `74d1ef8` (PR #6 @ `dd44900`)
8. ~~`P2-3B` (`decompiler/roundtrip-cleanup`)~~ — **MERGED** at `7a202ee` (PR #7 @ `1fbfc5f`) → **`[IC-2]` COMPLETE**
9. ~~`P1-1` (`runtime/vars-queries-token`)~~ — **MERGED** at `01b26fd` (PR #8 @ `adc60fa`, `D2` 7-stub regen clean) → **`[IC-3 / Wave 2]` COMPLETE**
10. `P1-4A` (`compiler/modularize-lowering`) — **NEXT ELIGIBLE**
11. `P1-4B` (`infra/modularize-content-dataflow`)
12. `P1-4C` (`decompiler/modularize-structurer`) → **`[IC-W3]`**
13. `P1-5A` (`decompiler/mypy-remediation`)
14. `P2-2` (`compiler/ergonomics-diagnostics`)
15. `P1-5B` (`infra/mypy-core-typing`) → **`[IC-W4]`**
16. `P2-4` (`infra/src-mirror-lifecycle`)
17. `P2-1` (`infra/pep604-typing-style`) → **`[IC-W5]`**

**Keeping `main` Continuously Releasable**:
- Never commit unverified product code directly to `main`; every workstream lands via its scoped branch after passing `ruff check .`, `isort --check-only .`, `python3 run_tests.py --all`, mirror parity, and required review gate.
- Rebase/fast-forward-check each branch onto latest `main` immediately before merge so CI validates the actual post-merge tree.
- Verify `main` CI (`6/6` required checks; `7/7` once `mypy` lands in `P1-5B`) is green at every Integration Checkpoint (`IC-1`–`IC-5`) before starting the next wave.
- Do not assign a release version (`v0.11.1`, `v0.12.0`, etc.) until a cut point (`IC-1`, `IC-2`, `IC-4`, or `IC-5`) is selected; determine SemVer strictly from the merged commits.
- Local cleanup note: Three legacy already-merged local branches (`feature/array`, `feature/aug-assign`, `feature/constant-folding`) can be pruned by the maintainer anytime without affecting `main`.

---

## 5. Model Allocation Policy & Review Checkpoints

### Binding Model Allocation Policy

Authoritative lifecycle, review independence, stop conditions, and gating rules live in [`docs/autonomous-workflow.md`](autonomous-workflow.md) and [ADR-007](adr/0007-autonomous-engineering-workflow.md).

| Phase / Role | Allocated Model | Rules |
| :--- | :--- | :--- |
| **Implementation & Remediation (Waves 1–5)** | **Gemini 4 Neon (High)** *(exclusively)* | Owns roadmap selection, coding, tests, CI verification, finding remediation, and post-gate integration. Never runs Helium as a subagent. |
| **Independent Code & Semantic Review (Pre-Merge & Re-Review)** | **Gemini 4 Helium (High)** *(exclusively)* | Read-only adversarial review in a **genuinely fresh manually switched `/clear` session** against a clean detached review worktree, emitting `review_report.json` in the shared exchange directory (see [`docs/autonomous-workflow.md`](autonomous-workflow.md)). |

### Tiered Independent Review Checkpoints

1. **Mandatory Independent Review (Required before merge into `main`)** — triggered whenever a branch alters compiler/decompiler/optimizer semantics, public API, generated stubs, CI policy, or core monolith architecture:
   - **Gate 0**: ~~`P0-1` (`fix/messaging-cutscene-validation`, `5bb7118`)~~ — **`PASS`** ([`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md), merged at `66f38c9`; `D1` confirmed non-blocking).
   - **Wave 1**: `P2-3A` (`optimizer/liveness-and-defuse`) — liveness bitmask soundness & differential JVM proof.
   - **Wave 2**: `P1-6` (`fix/world-processor-intrinsic-validation` — 6-opcode Mindustry `v160.7` static-vs-var audit), `P1-1` (`runtime/vars-queries-token` — `7` regenerated stubs & `Vars.queries` API), `P2-3B` (`decompiler/roundtrip-cleanup` — `semantics.py` role precedence & zero-guessing).
   - **Wave 3**: `P1-4A`, `P1-4B`, `P1-4C` — byte-identical output proof, `<= 3%` latency variance, `src/__init__.py` forwarding integrity.
   - **Wave 4**: `P2-2` (termination-proof soundness + `__all__` deprecation policy), `P1-5B` (`mlog/beta/__init__.pyi` public stub overloads, hot-path typing, no `# type: ignore` blankets, CI `mypy` gate).
   - **Wave 5**: `P2-4` (if `docs/adr/0007-src-mirror-lifecycle.md` proposes future architectural changes).
   - **Post-Wave 5 (if activated)**: All `P3-1`–`P3-4` branches.
2. **Lightweight / Automated-Gate-First Review** — low semantic risk (test/CI/packaging/mechanical style/narrow exception catches); rely primarily on green CI + focused sanity review:
   - `P0-2`, `P1-2`, `P1-3`, `P2-5`, `P1-5A`, `P2-1`.

### Explicit Unresolved Decisions (Maintainer / Review Sign-Off Required Before Acting)

| # | Decision Point | Triggering Workstream | Options & Recommendation |
| :---: | :--- | :---: | :--- |
| **D1** | **`BaseRegistry` `@`-prefix normalization on non-`@` enum registries** | `P0-1` (Gate 0 **`PASS`**) | **Decided (Non-blocking):** Retain uniform repo-wide `@`-stripping (`message("@announce")` → `message announce ...`) for backward compatibility across `28` registries. Optional future cleanup for `@`-prefix case/snake asymmetry + contract tests. |
| **D2** | **Authorization to regenerate the `7` protected `.pyi` stubs** | `P1-1` (Wave 2) | **Completed (`PASS`):** Approved and executed cleanly in PR #8 (`runtime/vars-queries-token` @ `adc60fa`, merged at `01b26fd`; `0` drift on post-merge re-run). |
| **D3** | **Manual `workflow_dispatch` execution of `mindustry-v160-9.yml`** | `P1-2` (Wave 1) | **Verified (`PASS`):** Dispatched on `main` (run `51799144754`), completed with conclusion `success`. |
| **D4** | **Disposition of `14` private `_XCallable` exports in `mlog/__all__`** | `P2-2` (Wave 4) | **(Recommended)** Keep in `__all__` on `0.x` (or emit deprecation note) to preserve `test_public_api_contracts.py` & SemVer stability; remove only with explicit breaking/minor-policy sign-off. |
| **D5** | **Future retirement of physical duplicated `src/*.py` mirror files** | `P2-4` (Wave 5 ADR) | Preserve byte-for-byte mirror parity throughout Waves 1–5; draft next-numbered lifecycle ADR (`ADR-008+`, `Proposed`) separately before ever deleting physical `src/*.py` copies. |
| **D6** | **Optional stub-template modernization (`typing.Dict`/`List`/`Tuple`)** | `P2-1` (Wave 5) | **(Recommended)** Keep out of `P2-1` solo style commit so `7` protected `.pyi` stubs have `0` diffs; bundle with a future stub-regeneration branch (`P1-1` or `P3-2`) only if approved. |

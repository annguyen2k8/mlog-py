# Gate 0 — Independent Adversarial Review of P0-1 (B2)

- **Reviewer**: Antigravity / Gemini 4 Hydrogen (High) — Fresh Independent Context
- **Date**: 2026-12-25
- **Target Branch**: `fix/messaging-cutscene-validation`
- **Target Commit**: `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`
- **Base Commit**: `049db8a4b800458bf362232fa427d72bb442a529`
- **Current `main` HEAD (Unchanged)**: `36da83e0839585ca2f89614bf6aa10fae361f29d`
- **Mindustry Baseline (Read-Only)**: `../Mindustry` (`v160.7`)

## Verdict: `PASS`

The P0-1 (B2) implementation in commit `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` is **approved for integration into `main`**, subject to the merge prerequisites below (notably resolving the expected docs-only handoff conflict in favor of `main` and running a post-merge `--all` check on `main`). No Critical or High defects were found in B2's compiler changes, mirror parity, protected stubs, or regression tests.

---

## 1. Diff & Commit Audit (`049db8a..5bb7118`)

`git diff --stat 049db8a4b800458bf362232fa427d72bb442a529..5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` touches exactly **6 files** (`+730 / -74` lines):

| File | Change | Scope Assessment |
| --- | --- | --- |
| `mlog/compiler.py` | Added `Compiler._validate_static_enum_arg(...)` (`2002-2093`) and wired `message()` (`3739-3745`) and `cutscene()` (`3789-3795`) | Clean, focused, zero unrelated edits |
| `src/compiler.py` | Identical mirror of `mlog/compiler.py` | Byte-for-byte identical |
| `tests/test_messaging_and_cutscene_validation.py` | New 461-line pure-Python unit suite (21 test methods) | Focused regression coverage |
| `tests/test_tier4_messaging_and_cutscene.py` | Replaced `# noqa: B017` `Compiler().compile(str)` checks (`247-260`) with `compile_py(...)` + `CompileError` assertions | Fixes masked latent test bug |
| `.agents/memory/handoff.md` | B2 Milestone 2 handoff update | Expected docs conflict with `main` (`36da83e`) |
| `docs/HANDOFF.md` | B2 Milestone 2 handoff update | Expected docs conflict with `main` (`36da83e`) |

Unintended file changes: **None**. All 7 protected `.pyi` stubs, `AGENTS.md`, `mlog/metadata.py`, `mlog/mlog_registry.py`, and `../Mindustry` are completely untouched.

---

## 2. Findings Ranked by Severity

### Critical / High
None.

### Medium

1. **Pre-existing `BaseRegistry` `@`-prefix case/snake asymmetry (`mlog/mlog_registry.py:72-87`)** *(D1 — Not introduced by B2; non-blocking for merge)*
   - `BaseRegistry.__init__` registers `by_token[e.mlog_token]` and `by_token["@" + e.mlog_token]` **only in exact canonical case**, while `by_source_name` registers uppercase/lowercase/snake_case variants **only without `@`**.
   - Consequently, `message("@announce", 3)` and `cutscene("@getHud")` compile to canonical `message announce 3 @wait` and `cutscene getHud ...`, whereas `message("@ANNOUNCE", 3)`, `cutscene("@PAN", 1, 2)`, `cutscene("@get_hud")`, and `cutscene("@set_hud", True)` are rejected with `CompileError` (`Did you mean ...?`).
   - Also note mixed-case non-`@` strings like `"Announce"` and `"gethud"` are rejected (only exact `src`, `.upper()`, `.lower()`, `snake.upper()`, `snake.lower()` exist in `by_source_name`).
   - See Section 4 for the full D1 investigation and reproduced edge-case matrix.

2. **Pre-existing `parser.py` vs `compiler.py` keyword-argument mismatch on `message()` (`mlog/parser.py:333`, exposed in `tests/test_messaging_and_cutscene_validation.py:232-235`)** *(Not introduced by B2)*
   - `Compiler` (`mlog/compiler.py:3721-3778`) and `mlog/__init__.pyi:1192-1194` implement/document keyword arguments on `message(type=..., duration=..., out_success=..., outSuccess=...)`.
   - However, `mlog/parser.py:333` defines `_INTRINSICS_WITH_KEYWORDS = frozenset({"read", "sensor", "uradar"})`, omitting `"message"`.
   - As a result, `compile_py("from mlog import message\nmessage(type='announce', duration=3)")` fails in `parser.py:1199` with `CompileError: keyword arguments are not supported in intrinsics`.
   - B2's test `test_message_missing_and_excess_arguments_rejected` (`tests/test_messaging_and_cutscene_validation.py:232-235`) bypassed `parser.py` by calling `Compiler().compile(ast.parse(...))` directly, while `tests/test_p2_ergonomics.py:317-324` expects `CompileError` on `message('announce', 5, duration=10)` (which currently passes only because `parser.py` rejects all kwargs on `message`).

### Low

3. **`raw(...)` escape hatch edge cases in `_validate_static_enum_arg` (`mlog/compiler.py:2021-2029`)**
   - `_validate_static_enum_arg` checks `not (self.allow_functions and "raw" in self.functions)` and delegates to `self.format_intrinsic_arg(node, is_ident=True)` (`mlog/compiler.py:2135-2143`).
   - Unlike `compile_raw_value` (`mlog/compiler.py:2248`, which requires a string literal), `format_intrinsic_arg` accepts a variable inside `raw(x)` (emitting `message x 3 @wait`) or an integer `raw(123)` (emitting `message 123 3 @wait`), and a module-level variable assignment `raw = "announce"` does not prevent `raw("announce")` from acting as the escape hatch. (Consistent with all existing `validate_arg` + `format_intrinsic_arg` call sites; `raw("a b")` and `raw("")` are still caught downstream by `MlogValidator`.)
   - Passing `raw("get_hud")` to `cutscene(...)` returns `"get_hud"` verbatim (by design for `raw()`), so `if action in ("active", "getHud"):` (`mlog/compiler.py:3796`) does not trigger, whereas `x = cutscene(raw("active"))` does trigger the query-form branch and emits `cutscene active x 0 0 0`.

4. **Pre-existing `cutscene`/`message` multi-destination / non-query assignment quirks (`mlog/compiler.py:3763-3782, 3796-3827`)** *(Pre-existing, unchanged by B2)*
   - `x = cutscene("get_hud", out)` silently ignores `out` (`args[1]`) and emits `cutscene getHud x 0 0 0`.
   - `x = message("announce", 3, out)` emits `message announce 3 out` without assigning `x`.
   - `x = cutscene("pan", 10, 20)` emits `cutscene pan 10 20 0 0` and returns `"0"` without assigning `x`.

5. **Pre-existing decompiler round-trip edge cases (`mlog/decompiler/structured_ir.py:570-604`, `mlog/decompiler/semantics.py:198-206`)** *(Pre-existing, unchanged by B2)*
   - `decompile("cutscene get_hud res 0 0 0")` accepts the invalid token `get_hud` (`InvalidStatement` on Mindustry JVM) and emits `res = cutscene.get_hud()`, which recompiles to valid `cutscene getHud res 0 0 0` (violating zero-guessing equivalence for invalid mlog input).
   - `decompile("set announce 1\nmessage announce 3 @wait")` renders `announce = 1\nmessage(announce)` because `semantics.py` prioritizes `defined_variables`, which now cleanly fails on recompile with `CompileError` under B2 (since Mindustry itself rejects `message announce` when `announce` is a variable? Actually in Mindustry `message announce` still parses `MessageType.valueOf("announce")` regardless of `set announce 1`, because `LogicIO.read` reads `tokens[1]` as a `MessageType` enum rather than `builder.var(tokens[1])`).

### Info

6. **Remaining static-only sibling World Processor opcodes (`setmarker`, `effect`, `makemarker`)**
   - Deliberately excluded from B2 and queued for `P1-6`; `_validate_static_enum_arg` is cleanly parameterized and directly reusable for `P1-6`.

---

## 3. Adversarial Edge-Case Verification (`compile_py` on `5bb7118`)

All probes were executed directly against detached commit `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`:

| Case | Result | Output / Diagnostic |
| --- | --- | --- |
| `message(MessageType.ANNOUNCE, 4)` / `MISSION` / `NOTIFY` / `TOAST` | PASS | Canonical `message <type> <dur> @wait` |
| `message('ann' + 'ounce', 6)` (`fold_constants=True`) | PASS | `message announce 6 @wait` |
| `message('ann' + 'ounce', 6)` (`fold_constants=False`) | REJECT | `CompileError`: `not a dynamic expression` |
| `message(f"announce", 3)` / `message(f"{'announce'}", 3)` | REJECT | `CompileError` (`parser.py`: f-strings not supported) |
| `message("announce" * 1, 3)` / `b"announce"` / `1j` / `...` | REJECT | `CompileError` |
| `message(" announce", 3)` / `message("announce ", 3)` | REJECT | `CompileError`: `unknown message type ... Did you mean 'announce'?` |
| `message(123, 3)` / `-5` / `3.14` / `True` / `False` / `None` / `not False` | REJECT | `CompileError`: `got int/float/bool/NoneType` |
| `message(+True, 3)` / `-True` / `~0` | REJECT | `CompileError`: `not a dynamic expression` |
| `message(CutsceneAction.PAN, 3)` / `cutscene(UnitControl.STOP)` | REJECT | `CompileError`: `invalid message type / cutscene action` |
| `message(Vars.time, 3)` / `cutscene(Vars.counter)` | REJECT | `CompileError`: `invalid ... 'Vars.*'` |
| `message(Mode.A, 3)` (`IntEnum`) | REJECT | `CompileError`: `got int (1)` |
| `import mlog; mlog.message(mlog.MessageType.ANNOUNCE, 3)` | REJECT | `CompileError` (`parser.py`: `unknown namespace or function call: 'mlog.message()'`) |
| `M = "announce"; message(M, 3)` / `announce = "toast"; message(announce, 3)` | REJECT | `CompileError`: `not variable '...'` |
| `def f(m): message(m, 3)` (`allow_functions=True`) | REJECT | `CompileError`: `not variable 'm'` |
| `def raw(x): return x; message(raw('announce'), 3)` (`allow_functions=True`) | REJECT | `CompileError`: `not a dynamic expression` |
| `def f(raw): message(raw('announce'), 3)` (`allow_functions=True`) | REJECT | `CompileError`: `cannot call parameter 'raw'` |
| `message.mission()` / `cutscene.fade()` | REJECT | `CompileError`: `unknown message/cutscene method` |
| `if message("announce", 2):` / `while cutscene("active"):` | PASS | Emits temp dest + `jump ... equal __tmp0 0` |
| `cutscene("active")` / `cutscene("get_hud")` (statement, no dest) | REJECT | `CompileError`: `requires a destination variable or assignment` |
| `cutscene("get_hud", out)` (statement, 2 args) | PASS | `cutscene getHud out 0 0 0` |

---

## 4. D1 Investigation: `BaseRegistry` `@`-Prefix Normalization

### Evidence from Mindustry `v160.7` Java Source & Live JVM
- `MessageType.java` (`core/src/mindustry/logic/MessageType.java:3-10`): `notify`, `announce`, `toast`, `mission`.
- `CutsceneAction.java` (`core/src/mindustry/logic/CutsceneAction.java:3-13`): `active`, `pan`, `zoom`, `stop`, `shake`, `getHud`, `setHud`.
- `LogicStatementProcessor.java` (`annotations/src/main/java/mindustry/annotations/misc/LogicStatementProcessor.java:79-87`): generates `LogicIO.read`, which parses enum fields using `<EnumClass>.valueOf(tokens[i])`.
- `LParser.java:182-187`: any `IllegalArgumentException` from `Enum.valueOf(...)` is caught and converts the line into `new InvalidStatement()`.
- Live Mindustry `v160.7` JVM reproduction (on `5bb7118` worktree):
  - `message announce 3 @wait` -> `val_ok=True`, `run_ok=True`
  - `message @announce 3 @wait` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `message ANNOUNCE 3 @wait` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `cutscene pan 10 20 0.06 0` -> `val_ok=True`, `run_ok=True`
  - `cutscene @pan 10 20 0.06 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `cutscene getHud res 0 0 0` -> `val_ok=True`, `run_ok=True`
  - `cutscene get_hud res 0 0 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `cutscene @getHud res 0 0 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `control @enabled switch1 1 0 0 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `ucontrol @stop 0 0 0 0 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)
  - `setmarker @pos 0 10 20 0` -> `val_ok=False`, `run_ok=False` (`InvalidStatement`)

### Evidence from `mlog-py` Registry & Existing Tests
- `mlog/mlog_registry.py:82-87` (`BaseRegistry.__init__`) intentionally stores both `e.mlog_token` and `"@" + e.mlog_token` (or `e.mlog_token[1:]` if `@`-prefixed) in `self.by_token`, so `get_token()` always returns the **canonical `@`-free `mlog_token`** (for non-`@` enums) or **canonical `@`-prefixed `mlog_token`** (for `@`-prefixed enums).
- Therefore, `mlog-py` **never emits** `message @announce` or `cutscene @pan` to Mindustry; `compile_py("from mlog import message\nmessage('@announce', 2)")` emits `message announce 2 @wait` (`RUN_OK:1` on live JVM).
- Crucially, `tests/test_builtins_and_properties.py:240-252` (`test_control_and_sensor_enabled_distinction`) **explicitly asserts this behavior** (`control("@enabled", conveyor1, 1)` -> `control enabled conveyor1 1 0 0 0`).
- **Cross-registry safety audit**: Audited all **28** `BaseRegistry` singletons in `mlog/mlog_registry.py` (`14` plain-token registries, `14` `@`-prefixed registries). Zero distinct `mlog_token` values collide under `@`-stripping/addition (`REG_WEATHERS` has `SNOW` and `SNOWING` both intentionally mapping to `@snowing`), and zero entries differ between `by_token` and `by_source_name`.

### Reproduced D1 Edge-Case Matrix (`compile_py` on `5bb7118`)

| Input Token | `compile_py` Result | Emitted Mlog / Error |
| --- | --- | --- |
| `message("announce", 3)` | PASS | `message announce 3 @wait` |
| `message("@announce", 3)` | PASS | `message announce 3 @wait` (JVM `RUN_OK`) |
| `message("ANNOUNCE", 3)` | PASS | `message announce 3 @wait` |
| `message("@ANNOUNCE", 3)` | REJECT | `unknown message type '@ANNOUNCE'. Did you mean 'announce'?` |
| `cutscene("pan", 1, 2)` | PASS | `cutscene pan 1 2 0 0` |
| `cutscene("@pan", 1, 2)` | PASS | `cutscene pan 1 2 0 0` (JVM `RUN_OK`) |
| `cutscene("PAN", 1, 2)` | PASS | `cutscene pan 1 2 0 0` |
| `cutscene("@PAN", 1, 2)` | REJECT | `unknown cutscene action '@PAN'. Did you mean 'pan'?` |
| `cutscene("getHud")` | PASS | `cutscene getHud x 0 0 0` |
| `cutscene("@getHud")` | PASS | `cutscene getHud x 0 0 0` |
| `cutscene("get_hud")` | PASS | `cutscene getHud x 0 0 0` |
| `cutscene("@get_hud")` | REJECT | `unknown cutscene action '@get_hud'. Did you mean 'getHud'?` |
| `cutscene("GET_HUD")` | PASS | `cutscene getHud x 0 0 0` |
| `cutscene("@GET_HUD")` | REJECT | `unknown cutscene action '@GET_HUD'. Did you mean 'getHud'?` |
| `cutscene("setHud", True)` | PASS | `cutscene setHud 1 0 0 0` |
| `cutscene("@setHud", True)` | PASS | `cutscene setHud 1 0 0 0` |
| `cutscene("set_hud", True)` | PASS | `cutscene setHud 1 0 0 0` |
| `cutscene("@set_hud", True)` | REJECT | `unknown cutscene action '@set_hud'. Did you mean 'setHud'?` |
| `cutscene("SET_HUD", True)` | PASS | `cutscene setHud 1 0 0 0` |
| `cutscene("@SET_HUD", True)` | REJECT | `unknown cutscene action '@SET_HUD'. Did you mean 'setHud'?` |

### D1 Recommendation
**Keep `BaseRegistry` `@`-prefix normalization as-is (non-blocking for B2 merge).**
- Removing `@`-prefix normalization in `BaseRegistry` would break existing documented/tested DSL usage (`control("@enabled", ...)` in `tests/test_builtins_and_properties.py:244`).
- `mlog-py` always emits canonical `@`-free tokens to Mindustry, so there is zero Mindustry compatibility hazard.
- Optionally, in a future cleanup (`P1-6` or registry polish), decide explicitly whether `BaseRegistry` should either preserve exact-case `@`-prefix tolerance only or also normalize `@` uniformly across `by_source_name` (and add tests for whichever contract is chosen).

---

## 5. Sibling World Processor Intrinsics Scope Assessment (`P1-6`)

Verified all 6 sibling World Processor opcodes in `../Mindustry/core/src/mindustry/logic/{LStatements.java, LExecutor.java, LParser.java}` and live `compile_py()` on `5bb7118`:

| Opcode | Mindustry `LStatement` / `LExecutor` Semantics | Static vs Runtime Variable | Current `mlog-py` Behavior | Scope Assessment |
| --- | --- | --- | --- | --- |
| `setmarker` | `SetMarkerStatement.type` is `LMarkerControl` Java enum (`LStatements.java:2452`), parsed via `LMarkerControl.valueOf(tokens[1])` | **Static-only** (variables/invalid literals -> `InvalidStatement`) | `mlog/compiler.py:3885-3887` falls back to `str(type_arg)` (`setmarker bogus ...` & `setmarker m ...` accepted) | Defer to `P1-6` (`_validate_static_enum_arg` directly applicable, also check `marker.make`) |
| `effect` | `EffectStatement.type` is `String`, resolved at build time via `LogicFx.get(type)` (`LStatements.java:1844`) | **Static-only** (`type == null` -> silent no-op in `EffectI.run`) | `mlog/compiler.py:3702-3704` falls back to `str(fx_arg)` (`effect bogus ...` & `effect e ...` accepted) | Defer to `P1-6` (`_validate_static_enum_arg` directly applicable) |
| `makemarker` | `MakeMarkerStatement.type` is `String`, passed raw to `MakeMarkerI` (`LStatements.java:2565`) & `MapObjectives.markerNameToType.get(type)` (`LExecutor.java:2342`) | **Static-only** (unknown key/var -> silent no-op at runtime) | `mlog/compiler.py:3867-3869, 4994-4996` falls back to `str(type_arg)` (`makemarker bogus ...` & `makemarker t ...` accepted) | Defer to `P1-6` (`_validate_static_enum_arg` directly applicable) |
| `status` | `ApplyStatusStatement` passes `builder.var(effect)` (`LStatements.java:1483`); `LParser.checkRead` (`LParser.java:113-116`) rewrites bare valid names to `@status-<name>` | **Runtime variables allowed** (`status false eff @unit 5` valid if `eff` holds status object) | `mlog/compiler.py:3395-3399, 5163-5166, 5215-5218` validates `@`/known names and allows variables | **Must NOT** use `_validate_static_enum_arg` (would break runtime variables) |
| `weathersense` | `WeatherSenseStatement` passes `builder.var(weather)` (`LStatements.java:1538`) | **Runtime variables allowed** (`SenseWeatherI` checks `type.obj() instanceof Weather`) | `mlog/compiler.py:3615, 3627, 3639` validates `@`/known names and allows variables | **Must NOT** use `_validate_static_enum_arg` (would break runtime variables) |
| `weatherset` | `WeatherSetStatement` passes `builder.var(weather)` (`LStatements.java:1590`) | **Runtime variables allowed** (`SetWeatherI` checks `type.obj() instanceof Weather`) | `mlog/compiler.py:3663` validates `@`/known names and allows variables | **Must NOT** use `_validate_static_enum_arg` (would break runtime variables) |

**Conclusion**: Leaving all 6 sibling intrinsics out of B2 is a sound scope decision. Half of them (`status`, `weathersense`, `weatherset`) legitimately accept runtime variables, while the 3 static-only ones (`setmarker`, `effect`, `makemarker`) belong cleanly in `P1-6`.

---

## 6. Mirror Parity & Protected `.pyi` Stubs Audit

- `mlog/` vs `src/` parity check in `5bb7118` worktree:
  - `mlog/compiler.py == src/compiler.py`: **byte-for-byte identical**.
  - `common: 50`, `diffs: ['__init__.py', 'mlog.py']`, `mlog/__init__.py == src/mlog.py`: **True** (all 48 mirrored modules + `src/mlog.py` synchronized).
- `git diff --stat 049db8a4b800458bf362232fa427d72bb442a529..5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd -- mlog.pyi mlog/__init__.pyi src/mlog.pyi mlog/mlog_registry.pyi src/mlog_registry.pyi mlog/content/__init__.pyi src/content/__init__.pyi`: **empty (0 diffs across all 7 protected `.pyi` stubs)**.

---

## 7. Test Quality Audit (`tests/test_messaging_and_cutscene_validation.py` & `tests/test_tier4_messaging_and_cutscene.py`)

- **No false positives or `# noqa: B017` suppressions**: Both masked `assertRaises(Exception)  # noqa: B017` checks in `tests/test_tier4_messaging_and_cutscene.py` were replaced with `compile_py(..., filename=...)` + `assertRaises(CompileError)` asserting exact error messages and `file:line:` locations. All 21 methods in `tests/test_messaging_and_cutscene_validation.py` assert exact mlog output or exact `CompileError` diagnostics.
- **Residual gaps / follow-ups** (non-blocking):
  1. Neither test file covers `@`-prefixed tokens (`@announce`, `@pan`, `@getHud`, `@ANNOUNCE`, `@get_hud`) to pin down the D1 contract.
  2. `test_message_missing_and_excess_arguments_rejected` (`tests/test_messaging_and_cutscene_validation.py:232-235`) tests `message(type='invalid_type', duration=3)` via `Compiler().compile(...)`, masking the `mlog/parser.py:333` `_INTRINSICS_WITH_KEYWORDS` omission.
  3. `TestCutsceneCompileTimeValidation` lacks a `test_cutscene_shadowed_raw_not_bypassed` counterpart (covered via shared helper on `TestMessageCompileTimeValidation`).

---

## 8. Reproduced Validation Results (Executed on Detached `5bb7118` Worktree)

All commands ran inside an isolated detached worktree at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` with explicit `MINDUSTRY_HARNESS_BUILD`, `MINDUSTRY_CORE_PATH`, and `MINDUSTRY_ASSETS_PATH` pointing to the local `v160.7` build so JVM tests executed rather than skipped:

| Check | Command | Exit Code | Result |
| --- | --- | --- | --- |
| Focused B2 + Tier 4 JVM tests | `python3 -m unittest tests.test_messaging_and_cutscene_validation tests.test_tier4_messaging_and_cutscene -v` | `0` | **34 / 34 passed** (`7.278s`, JVM enabled) |
| Related ergonomics, decompiler, registry, builtins | `python3 -m unittest tests.test_p2_ergonomics tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_registry tests.test_builtins_and_properties -v` | `0` | **142 / 142 passed** (`4.512s`, JVM enabled) |
| Agent memory & compiler examples | `python3 -m unittest tests.test_agent_memory -v` & `tests.test_compiler_examples -v` | `0` | **6 / 6** (`0.004s`) & **4 / 4** (`0.400s`) |
| Full test suite (`--all`) | `python3 run_tests.py --all` | `0` | **Ran: 2254 \| Passed: 2253 \| Skipped: 1 \| Failures: 0 \| Errors: 0** (`188.81s`; the 1 skip was `tests.test_content_api.TestContentAPI.test_logicids_dat_integrity_if_present`, which checks relative `../../Mindustry` absent from the `/tmp` detached worktree; verified separately) |
| Ruff lint | `ruff check .` | `0` | `All checks passed!` |
| Import sort check | `isort --check-only .` | `0` | Exit `0` (`Skipped 8 files`) |
| Mypy on changed compiler lines | `python3 -m mypy mlog/compiler.py --no-error-summary` (filtered to changed lines) | `0` | `0` errors in changed lines |

---

## 9. Python Development Mode Results (`PYTHONDEVMODE=1`)

Executed all focused B2 suites, related suites, and the full `--all` suite in the detached `5bb7118` worktree with `PYTHONDEVMODE=1` (verified `sys.flags.dev_mode == True`, `sys.warnoptions == ['default']`, and `0` warning-suppression calls in `mlog/`, `tests/`, or `run_tests.py`), capturing full stdout+stderr without masking exit codes and keeping explicit `MINDUSTRY_HARNESS_BUILD`, `MINDUSTRY_CORE_PATH`, and `MINDUSTRY_ASSETS_PATH` set so JVM tests executed:

| Check (`PYTHONDEVMODE=1`) | Command | Exit Code | Result & Timing | Normal Mode Comparison |
| --- | --- | :---: | --- | --- |
| B2 unit validation | `PYTHONDEVMODE=1 python3 -m unittest tests.test_messaging_and_cutscene_validation -v` | `0` | **21 / 21 passed** (`0.039s`) | Matches normal mode (`21/21`, `0` new warnings) |
| Tier 4 JVM messaging & cutscene | `PYTHONDEVMODE=1 python3 -m unittest tests.test_tier4_messaging_and_cutscene -v` | `0` | **13 / 13 passed** (`8.293s`, JVM enabled) | Matches normal mode (`13/13`, `0` new warnings) |
| Related suites (ergonomics, decompiler, registry, builtins) | `PYTHONDEVMODE=1 python3 -m unittest tests.test_p2_ergonomics tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_registry tests.test_builtins_and_properties` | `0` | **142 / 142 passed** (`4.952s`, JVM enabled) | Matches normal mode (`142/142`, `0` new warnings; `4.952s` vs `4.512s`) |
| Full suite (`--all`) | `PYTHONDEVMODE=1 python3 run_tests.py --all` | `0` | **Ran: 2254 \| Passed: 2253 \| Skipped: 1 \| Failures: 0 \| Errors: 0** (`205.32s`, JVM enabled) | Identical outcome (`2253/2254`, same 1 `/tmp` worktree skip for `test_logicids_dat_integrity_if_present`; `+16.5s` dev-mode overhead vs `188.81s`) |

### Development-Mode Diagnostics Breakdown
- `ResourceWarning`: **0** (0 pre-existing, 0 introduced by B2)
- `DeprecationWarning` / `PendingDeprecationWarning`: **0** (0 pre-existing, 0 introduced by B2)
- `RuntimeWarning`: **0** (0 pre-existing, 0 introduced by B2)
- `ImportWarning`: **0** (0 pre-existing, 0 introduced by B2)
- `BytesWarning` / `SyntaxWarning` / `EncodingWarning` / `UserWarning`: **0** (0 pre-existing, 0 introduced by B2)

---

## 10. Merge Prerequisites & Follow-Up Work

### Merge Prerequisites (Before/During Merge into `main`)
1. **Resolve docs-only handoff merge conflict**: Both `main` (`36da83e`) and `fix/messaging-cutscene-validation` (`5bb7118`) modified `.agents/memory/handoff.md` and `docs/HANDOFF.md`. Keep `main`'s newer Milestone 3 handoff content and update it to record `P0-1` merged.
2. **Post-merge verification on `main`**: Run `python3 run_tests.py --all` directly inside `/data/data/com.termux/files/home/mlog-project/mlog-py` after merge to confirm `2,254 / 2,254` passed (`0` skipped, including `test_logicids_dat_integrity_if_present`).

### Non-Blocking Follow-Up Work (For Gemini 4 Neon in Subsequent Waves)
1. **P1-6 (`setmarker`, `effect`, `makemarker` + `marker.make`)**: Reuse `Compiler._validate_static_enum_arg(...)` for the 3 static-only sibling World Processor opcodes, leaving `status`, `weathersense`, and `weatherset` variable-capable.
2. **Parser vs Compiler `message()` kwargs alignment**: Decide whether `message(type=..., duration=..., out_success=...)` should be added to `_INTRINSICS_WITH_KEYWORDS` in `mlog/parser.py:333` (updating `tests/test_p2_ergonomics.py:317-324` accordingly) or deprecated from `compiler.py` / `mlog/__init__.pyi`.
3. **D1 polish (optional)**: Add explicit tests covering `@`-prefix normalization on `message`/`cutscene` and decide whether `BaseRegistry` should keep exact-case `@`-prefix tolerance or normalize `@` across `by_source_name` as well.
4. **Decompiler `cutscene get_hud` guard (optional)**: In `mlog/decompiler/structured_ir.py:572, 597`, stop normalizing invalid mlog `get_hud` / `set_hud` tokens into `cutscene.get_hud()` / `cutscene.set_hud()` so invalid mlog falls back cleanly to `UnstructuredNode`.

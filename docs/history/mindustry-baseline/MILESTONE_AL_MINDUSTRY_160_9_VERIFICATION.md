# Milestone AL — Mindustry v160.9 JVM Baseline Verification

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py` (`HEAD == origin/main == 139557110b96a002f765162768c19963ac8ad685`, tag `v0.10.0`)
- **Default Baseline (Unchanged)**: Mindustry `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`)
- **Verified Target (Isolated)**: Mindustry `v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`)
- **Final Verdict**: **`VERIFIED WITH LIMITATIONS`**

---

## 1. Executive Summary

This milestone experimentally verified Milestone AK's conclusion against a real, isolated Mindustry `v160.9` JVM build while leaving `../Mindustry`, `~/.gradle/caches`, and the default `v160.7` baseline completely untouched.

Key outcomes:

- **Zero compiler, parser, emitter, optimizer, validator, decompiler, metadata, registry, content, or stub defects** were found against Mindustry `v160.9`. None of those modules required changes.
- **All 727 JVM tests passed on both `v160.7` and `v160.9`**, including all existing optimizer differential tests and the new `UnitAssembler` `@config` differential fixture (`tests/test_milestone_al_jvm.py`).
- **Live `UnitAssembler` `@config` semantic difference confirmed experimentally**:
  - `v160.7`: `null` for `tank-assembler`, `ship-assembler`, and `mech-assembler` at both tier 0 and tier 1.
  - `v160.9`: `vanquish` / `quell` / `tecta` (tier 0) and `conquer` / `disrupt` / `collaris` (tier 1).
- **Live `LogicBlock` `maxLinkNameLength = 64` boundary confirmed experimentally** via an isolated Java probe (`LinkNameBoundaryProbe.java`):
  - Enforced on **UTF-8 byte length > 64** (not Java `String.length()`) inside binary `LogicBlock.readCompressed` and `LogicBlock.pointConfig` deserialization.
  - Does **not** affect plain-text mlog parsing/assembly (`LAssembler.read` accepts a 65-character link identifier on both `v160.7` and `v160.9`).
  - `findLinkName` returns identical `"switch2"` on both versions when existing links are `["switch1", "switch999999999"]`.
- **Important dependency finding**: All 9 Arc JARs resolved under `archash=2f367c89060e89f743982012fba27c932736b050` have **identical** artifact SHA-1 hashes to the `7445105cd2` JARs used by `v160.7` (only `lz4-java` actually changed: `1.10.2` → `1.12.0`).
- **Discovery quirk observed**: `mlog.mindustry_discovery._looks_like_arc_checkout()` misclassifies a Gradle cache root directory `.../com.github.Anuken.Arc` as an Arc source checkout because it contains an `arc-core/` subdirectory; passing explicit colon-separated JAR paths via `ARC_JARS_PATH` avoids this without touching discovery logic.
- **Default baseline remains `v160.7`**, as required.

---

## 2. Source Commits, Environment & Isolation

### Verified repositories & assets

| Component | Path / Reference | Exact Version / Commit | Status |
| --- | --- | --- | --- |
| `mlog-py` | `/data/data/com.termux/files/home/mlog-project/mlog-py` | `139557110b96a002f765162768c19963ac8ad685` (`v0.10.0`) | No commits/staging; pre-existing AK docs preserved |
| Mindustry `v160.7` | `../Mindustry` | `17012d61d9e4c3cbd9820d87e81c24495486ac53` (`v160.7`) | **Untouched** (clean detached HEAD) |
| Mindustry `v160.9` | `<scratch>/mindustry-v160.9` | `160c049424cf6f5e78b7876b3be70c1ae336b544` (`v160.9`) | Isolated shallow clone outside `~/mlog-project` |
| `logicids.dat` (`v160.7` vs `v160.9`) | `core/assets/logicids.dat` | SHA-256 `0176ec62384a3e8448e0857110343ecb27f8cc151c0629477311c95b52c2b22f` | **Byte-identical** |

`<scratch>` = `/data/data/com.termux/files/home/.gemini/antigravity-cli/brain/aa62f8e8-2943-4984-be80-d17cea05e533/scratch`

Putting the `v160.9` checkout outside `~/mlog-project` prevents `mlog.mindustry_discovery._candidate_checkout_roots()` from auto-discovering it via `Mindustry*` globbing.

### Runtime & dependency configuration

- **Java**: OpenJDK `21.0.13.1` (`javac 21.0.13.1`)
- **Gradle**: `9.3.1` (distribution reused via symlink to `~/.gradle/wrapper`; caches isolated in `<scratch>/gradle-home-v160.9`)
- **Isolated `v160.9` build command**:
  ```bash
  export GRADLE_USER_HOME="$SCRATCH/gradle-home-v160.9"
  cd "$SCRATCH/mindustry-v160.9"
  sh ./gradlew :core:compileJava --no-daemon --stacktrace \
    -Dorg.gradle.jvmargs="-Xms256m -Xmx2048m --add-opens=jdk.compiler/com.sun.tools.javac.api=ALL-UNNAMED ..."
  ```
  Result: **`BUILD SUCCESSFUL in 11m 35s`** (`7 actionable tasks: 7 executed`).

| Dependency | `v160.7` (`~/.gradle/caches`) | `v160.9` (`$SCRATCH/gradle-home-v160.9/caches`) | Artifact SHA-1 Comparison |
| --- | --- | --- | --- |
| `com.github.Anuken.Arc:arc-core` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`3d9b6d454b47985d79701d61553d18dd7b3c10`) |
| `com.github.Anuken.Arc:arcnet` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`4f62b88c6ea41b4ec135b3a6fc06083d9ee21991`) |
| `com.github.Anuken.Arc:flabel` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`9d26ff70609df27ee6a483cd4b63aaf978200e5c`) |
| `com.github.Anuken.Arc:freetype` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`8956f6e55568c01900fbd3b17766816eb4b182`) |
| `com.github.Anuken.Arc:fx` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`74572136da3870f62d0de9eae94a4a7b4472105e`) |
| `com.github.Anuken.Arc:g3d` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`12e56aac572588da1ddd6681caf99101ee75d032`) |
| `com.github.Anuken.Arc:natives-android` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`ecbd303f9a7ba4c290a5269234102bd4dbb41dbd`) |
| `com.github.Anuken.Arc:natives-freetype-android` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`46ab16fa0f8ead7b54873abbd6ee749bf5af4934`) |
| `com.github.Anuken.Arc:packer` | `7445105cd2` | `2f367c89060e89f743982012fba27c932736b050` | Identical (`c74c01bce26ad21bf40b61e62e41a3089d409336`) |
| `at.yawk.lz4:lz4-java` | `1.10.2` (`1df182cf1b030e347c81ca8768c24dab414a04d8`) | `1.12.0` (`4aeb33effcf8f9e29f4a2e206c224afebd2621d`) | **Upgraded** |

### Harness build isolation

- `v160.7` harness output: `build/` (compiled via `python tools/build_harness.py --test`) — passed sanity check (`Assembled 3 instructions cleanly.`).
- `v160.9` harness output: `<scratch>/harness-build-v160.9` (compiled via `python tools/build_harness.py -o "$V1609_HARNESS" --test` with explicit `MINDUSTRY_CORE_PATH`, `ARC_JARS_PATH`, `MINDUSTRY_ASSETS_PATH`, and `MINDUSTRY_HARNESS_BUILD`) — passed sanity check (`Assembled 3 instructions cleanly.`).
- Both compiled cleanly with only the 3 pre-existing `sun.misc.Unsafe` warnings.

---

## 3. Minimal Harness & Discovery Changes

Only minimal, compatibility-preserving edits were made:

- **`tools/harness/MindustryHarness.java`**:
  - Resolved `Blocks.tankAssembler` (`tank-assembler`), `Blocks.shipAssembler` (`ship-assembler`), and `Blocks.mechAssembler` (`mech-assembler`) with `Vars.content.block(...)` fallback (matching existing block-resolution pattern).
  - Added link-name matching for:
    - `^(enemy_|dead_)?(tankassembler|tank-assembler|assembler)[0-9]*$`
    - `^(enemy_|dead_)?(shipassembler|ship-assembler)[0-9]*$`
    - `^(enemy_|dead_)?(mechassembler|mech-assembler)[0-9]*$`
  - Placed `5x5` assembler tiles at non-overlapping coordinates `tileX = 55 + (assemblerCount % 7) * 6`, `tileY = 50 + (assemblerCount / 7) * 6` so their footprints never overwrite the processor tile `(50, 50)` or each other.
  - Added `#assembler_tier:1` / `#assembler_tier: 1` comment directive (matching existing `#processor: hyper` style) to set `UnitAssemblerBuild.currentTier = 1` for tier-1 testing.
- **`mlog/mindustry_discovery.py` & `src/mindustry_discovery.py`** (mirror-synced):
  - Added `UnitAssembler.class` and `UnitAssembler$UnitAssemblerBuild.class` to `_CORE_REQUIRED_CLASSES` so discovery verifies all classes directly referenced by `MindustryHarness.java`.
- **`tests/test_milestone_al_jvm.py`** (new, registered in `run_tests.py` `JVM_TEST_MODULES`):
  - Compiles Python DSL programs using `SensorProperty.CONFIG`, `"@config"`, and `"config"`.
  - Validates emitted mlog via `validate_with_mindustry` (`LAssembler.read` + `assemble`).
  - Executes live via `run_with_mindustry` against tier 0 and tier 1 `UnitAssembler` blocks, verifying block linking, `@size == 5.0`, `@type`, and `@config`.
  - Checks explicit `MLOG_MINDUSTRY_VERSION` (`"v160.7"` default baseline vs `"v160.9"`) so semantic mismatches fail loudly rather than silently adapting.

No compiler, parser, emitter, optimizer, validator, decompiler, metadata, registry, content data, or stub files were modified.

---

## 4. Differential Fixture Results

### 4.1 `UnitAssembler` `@config` (`tests/test_milestone_al_jvm.py`)

Both tier-0 and tier-1 programs compiled identically with `mlog-py` and passed `LAssembler` validation on both `v160.7` and `v160.9`.

| Linked Block | Property | Tier | `v160.7` Runtime (`VAR:`) | `v160.9` Runtime (`VAR:`) |
| --- | --- | :---: | --- | --- |
| `tankassembler1` (`tank-assembler`) | `@size` | 0 | `5.0` | `5.0` |
| `tankassembler1` (`tank-assembler`) | `@type` | 0 | `tank-assembler` | `tank-assembler` |
| `tankassembler1` (`tank-assembler`) | `@config` | 0 | `null` | `vanquish` |
| `shipassembler1` (`ship-assembler`) | `@config` | 0 | `null` | `quell` |
| `mechassembler1` (`mech-assembler`) | `@config` | 0 | `null` | `tecta` |
| `shipassembler1` (`ship-assembler`) | `@size` | 1 | `5.0` | `5.0` |
| `shipassembler1` (`ship-assembler`) | `@type` | 1 | `ship-assembler` | `ship-assembler` |
| `tankassembler1` (`tank-assembler`) | `@config` | 1 | `null` | `conquer` |
| `shipassembler1` (`ship-assembler`) | `@config` | 1 | `null` | `disrupt` |
| `mechassembler1` (`mech-assembler`) | `@config` | 1 | `null` | `collaris` |

This directly confirms upstream commit `6ffe17b96` (PR `#12869`) at runtime. Because `mlog-py` does not constant-fold `sensor(..., @config)` or assume `UnitAssembler.@config == null`, no compiler/optimizer change is indicated.

### 4.2 `LogicBlock` binary link-name boundary (`<scratch>/LinkNameBoundaryProbe.java`)

`MindustryHarness.java` does not deserialize compressed binary `LogicBlock` configs (which is also outside `mlog-py`'s plain-text mlog scope). Therefore, a dedicated standalone probe was compiled and executed separately against both `v160.7` and `v160.9`, passing a mixed version-1 compressed payload with 7 link entries:

`[switch1 (7B), "a"*32 (32B), "b"*64 (64B), "c"*65 (65B), "é"*32 (32 chars, 64 UTF-8 bytes), "é"*33 (33 chars, 66 UTF-8 bytes), cell1 (5B)]`

| Check | `v160.7` | `v160.9` | Interpretation |
| --- | --- | --- | --- |
| `LogicBuild.readCompressed(payload, false)` | `7` links kept (all 7, incl. `65B` and `33c/66B`) | `5` links kept (`c*65` and `é*33` silently skipped; `switch1`, `a*32`, `b*64`, `é*32`, `cell1` preserved with exact `(x,y)`) | `maxLinkNameLength = 64` enforces **UTF-8 byte length <= 64** without corrupting subsequent stream entries |
| `LogicBlock.pointConfig(payload, p -> {})` | `7` links kept | `5` links kept (exact same 5 entries & coordinates) | Identical deserialization drop on paste/transform |
| `LogicBuild.findLinkName(Blocks.switchBlock)` with `["switch1", "switch999999999"]` | `switch2` | `switch2` | Output preserved; `v160.9` bounds `Bits` allocation to `links.size + 2` |
| `LAssembler.read("sensor out " + "x"*65 + " @enabled", false)` | `VALID:true` (`SensorStatement`, `VAR_PRESENT:true`) | `VALID:true` (`SensorStatement`, `VAR_PRESENT:true`) | **Plain-text mlog parsing/assembly has no 64-byte limit** |

**Scope conclusion**: `maxLinkNameLength = 64` affects **only** binary compressed `LogicBlock` map/schematic/paste deserialization (`readCompressed`, `pointConfig`), not `mlog-py`'s supported plain-text vanilla mlog compilation, decompilation, optimization, or validation workflows. `mlog-py` was intentionally **not** expanded into a binary serializer.

---

## 5. Verification Matrix & Exact Counts

| Command / Check | Target Runtime | Ran | Passed | Skipped | Failures | Errors | Duration | Notes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `python run_tests.py --fast` | Pure Python | 1482 | 1482 | 0 | 0 | 0 | 231.55s | Ran concurrently with Gradle build (CPU contention inflated duration) |
| `python tools/build_harness.py --test` | `v160.7` | — | OK | — | — | — | — | Assembled 3 instructions cleanly into `build/` |
| `python tools/build_harness.py -o $V1609_HARNESS --test` | `v160.9` | — | OK | — | — | — | — | Assembled 3 instructions cleanly into isolated dir |
| `LinkNameBoundaryProbe v160.7` | `v160.7` | 4 checks | 4 | 0 | 0 | 0 | — | 7/7 compressed, `switch2`, 65-char `LAssembler` valid |
| `LinkNameBoundaryProbe v160.9` | `v160.9` | 4 checks | 4 | 0 | 0 | 0 | — | 5/7 compressed (dropped 65B & 66B), `switch2`, 65-char `LAssembler` valid |
| `python run_tests.py --all` (1st run) | `v160.9` | 2209 | 2206 | 0 | 3 | 0 | 184.23s | 3 subtest failures in new `test_milestone_al_jvm.py` due to `# assembler_tier: 1` spacing typo (fixed) |
| `python -m unittest -v tests/test_milestone_al_jvm.py` | `v160.9` | 1 | 1 | 0 | 0 | 0 | 7.94s | Tier 0 (`vanquish`/`quell`/`tecta`) & Tier 1 (`conquer`/`disrupt`/`collaris`) passed |
| `python run_tests.py --all` (2nd run) | `v160.9` | 2209 | 2208 | 0 | 1 | 0 | 206.10s | **All 727/727 JVM tests passed**; 1 transient pure-Python timing flake (`test_linear_scaling_and_memory`: `5.51x > 3.5x`) |
| `python -m unittest -v tests/test_corpus_hardening.py -k test_linear_scaling_and_memory` | Pure Python | 1 | 1 | 0 | 0 | 0 | 1.84s | Standalone re-check passed |
| `python run_tests.py --jvm` | `v160.7` | 727 | 727 | 0 | 0 | 0 | 66.64s | Full `v160.7` JVM regression suite (incl. optimizer diff tests + `test_milestone_al_jvm` asserting `null`) |
| `python -m unittest tests/test_imports_and_stub.py tests/test_packaging_and_wheel.py` | Pure Python | 28 | 28 | 0 | 0 | 0 | 57.71s | Stub & packaging/wheel verification passed |
| Mirror parity check (`mlog/` ↔ `src/`) | Repo | 46 shared | 44 identical | — | 0 | 0 | — | Expected diffs only: `__init__.py`, `mlog.py`; `ONLY_MLOG: __main__.py` |
| Stub parity check (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`) | Repo | 3 | 3 identical | — | 0 | 0 | — | `sha256=6840f6dd0565` |
| `mlog.mindustry_discovery.discover()` | Default (`v160.7`) | — | OK | — | — | — | — | Points to `../Mindustry` + `build/` + `arc-core:7445105cd2` |

Note: Optimizer differential tests (`test_loop_jvm_differential`, `test_milestone_s_jvm`, and other `test_milestone_*_jvm` modules) are included in both the 727/727 `v160.7` JVM run and the 727/727 `v160.9` JVM portion of `run_tests.py --all`.

---

## 6. Unresolved Issues & Limitations

1. **Client OpenGL rendering path untested**: `LogicDisplay` `processedFrame` / `maxSourceDepth = 32` (`c4352a0af`) executes inside client `Draw.draw` queues, which the headless JVM harness does not invoke.
2. **Mod custom parsers out of scope**: `LParser.java` custom-parser fixes (`c2f74b91a` in `v160.8`, `55573a5f0` in `v160.9`) are not tested because `mlog-py` targets vanilla mlog only.
3. **Binary schematic/paste serialization outside `mlog-py` scope**: External tools producing compressed `LogicBlock` payloads with link names > 64 UTF-8 bytes will have those links silently dropped on `v160.9`.
4. **Upstream `UnitAssembler` `@config` behavioral divergence**: Cross-version mlog scripts sensing `@config` on a `UnitAssembler` observe `null` on `v160.7`/`v160.8` and the active target `UnitType` on `v160.9`.
5. **Discovery quirk with Gradle cache directories**: Passing `.../com.github.Anuken.Arc` as `ARC_JARS_PATH` fails because `_looks_like_arc_checkout()` sees the `arc-core/` subdirectory and only searches `**/build/libs/*.jar`. Passing explicit pathsep-separated JARs works cleanly.
6. **Pure-Python timing flake under load**: `test_linear_scaling_and_memory` occasionally exceeds its `3.5x` wall-clock ratio threshold on Termux (`5.51x` during the 2nd `--all` run; passed in `--fast`, 1st `--all`, and standalone re-run in `1.84s`).
7. **Unrelated pre-existing warnings**: `MindustryHarness.java` emits 3 `sun.misc.Unsafe` compiler warnings on JDK 21; Mindustry's `ContentLoader` prints `Preset 'sunkenPier'/'fallenVessel' doesn't have a sector assigned.` on stderr during standalone init.

---

## 7. Baseline Recommendation

- **Do NOT change the default `v160.7` baseline automatically in this milestone.**
- Upgrading the default baseline to `v160.9` IS now technically feasible because:
  1. Reproducible isolated `v160.9` build and JVM execution succeeded (`archash=2f367c89060e89f743982012fba27c932736b050`, `lz4-java:1.12.0`).
  2. `v160.7` coverage remains fully intact and green (`727/727`).
  3. All semantic differences (`UnitAssembler.@config`, `LogicBlock.maxLinkNameLength = 64`) are experimentally understood.
  4. CI note: `.github/workflows/ci.yml` currently runs only `python run_tests.py --fast` (pure-Python matrix, Python 3.9–3.14) and wheel/sdist checks — it does not build Mindustry JVM. Any future baseline bump must explicitly decide how dual-version JVM verification (`v160.7` + `v160.9`) is run locally or in a dedicated JVM workflow, and update `MINDUSTRY_VERSION` / docs / ADR only after explicit approval.
- Note that `mlog/mindustry_discovery.py` can optionally be improved in a separate small fix so `_looks_like_arc_checkout()` also handles Gradle cache roots (`com.github.Anuken.Arc`).

---

## 8. Final Verdict

### Verdict: **`VERIFIED WITH LIMITATIONS`**

- **Evidence supporting runtime verification**:
  - Real isolated Mindustry `v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`) compiled cleanly (`BUILD SUCCESSFUL`) with `archash=2f367c89060e89f743982012fba27c932736b050` and `lz4-java:1.12.0`.
  - Byte-identical `logicids.dat` (`SHA-256 0176ec62...`) and byte-identical Arc JAR SHA-1 hashes verified against `v160.7`.
  - All `727/727` JVM tests (including `test_milestone_al_jvm` and all optimizer differential tests) passed on both `v160.9` and `v160.7`.
  - `UnitAssembler` `@config` tier 0 & tier 1 runtime behavior verified experimentally on both versions.
  - `LogicBlock` `maxLinkNameLength = 64` (UTF-8 byte length) boundary verified experimentally via `LinkNameBoundaryProbe` on both versions.
  - Mirror parity, stub parity, and packaging/wheel tests passed (`28/28`).
- **Why `WITH LIMITATIONS` rather than unconditional `VERIFIED`**:
  - Bounded out-of-scope / headless-unexercised areas remain: binary `LogicBlock` link-name drops > 64 UTF-8 bytes, client OpenGL `LogicDisplay` recursion cap, and mod-registered custom parsers.
  - `UnitAssembler.@config` is a real upstream runtime semantic change between `v160.7` (`null`) and `v160.9` (`UnitType`) that requires explicit version awareness in `test_milestone_al_jvm.py` (`MLOG_MINDUSTRY_VERSION`).
  - Passing a Gradle cache root dir directly in `ARC_JARS_PATH` hits a minor `_looks_like_arc_checkout()` quirk (workaround: pass colon-separated JAR paths).

---

## 9. Suggested Next Milestone

**Milestone AM — Optional Mindustry `v160.9` Baseline Promotion & Discovery Polish** (only upon explicit user approval):

1. Decide whether to promote `mlog-py`'s documented target baseline from `v160.7` to `v160.9` (or maintain a dual `v160.7`/`v160.9` matrix).
2. Fix `_looks_like_arc_checkout()` in `mlog/mindustry_discovery.py` + `src/mindustry_discovery.py` to avoid misclassifying Gradle cache roots, with a focused regression test in `tests/test_harness_classpath.py`.
3. Optionally update `MINDUSTRY_VERSION` (`mlog/extract_content.py`, `mlog/content/data.py`, `src/` mirrors), docstrings, and add an ADR in `docs/adr/` documenting the baseline version policy and `UnitAssembler.@config` / `LogicBlock.maxLinkNameLength = 64` notes.
4. Keep `tests/test_milestone_al_jvm.py` and consider documenting `MLOG_MINDUSTRY_VERSION` in `AGENTS.md` / contributor docs (only if authorized).

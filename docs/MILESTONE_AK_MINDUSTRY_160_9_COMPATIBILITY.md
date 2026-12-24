# Milestone AK — Mindustry v160.9 Compatibility Audit

- **Date**: 2026-12-24
- **Audit Scope**: Mindustry `v160.7` → `v160.8` → `v160.9` vs `mlog-py` `v0.10.0` (`139557110b96a002f765162768c19963ac8ad685`)
- **Mode**: Read-only audit (no runtime implementation, test, baseline, or dependency changes)
- **Final Verdict**: **`PARTIAL COMPATIBILITY`**

---

## 1. Executive Summary

Between Mindustry `v160.7` (the current `mlog-py` semantic baseline) and `v160.9`, upstream contains **30 commits** across two separate release intervals (`v160.7..v160.8`: 15 commits, 20 files; `v160.8..v160.9`: 15 commits, 38 files).

Key findings:

- **Zero changes** occurred in `LStatements.java`, `LExecutor.java`, `LAssembler.java`, `LogicIO.java`, `LAccess.java`, `LVar.java`, `GlobalVars.java`, `LogicIDs.java`, or `logicids.dat`. Vanilla mlog instruction syntax, tokenizing, argument counts, numeric parsing, escaping, jump/select limits, opcodes, content IDs, and `LAccess` enum definitions are **completely unchanged**.
- **No compiler, parser, emitter, optimizer, validator, or decompiler defects** are introduced by `v160.8` or `v160.9` for vanilla mlog.
- **One confirmed vanilla mlog runtime semantic change** exists in `v160.9`: `UnitAssembler.UnitAssemblerBuild.senseObject(LAccess)` (`6ffe17b96`, PR `#12869`) now returns `unit()` (`plan().unit`) for `@config` instead of inheriting `Building.senseObject(LAccess.config)` (`null`).
- **Two `LParser.java` changes** (`c2f74b91a` in `v160.8` and `55573a5f0` in `v160.9`) affect **mod-registered custom parsers** (`LAssembler.customParsers`) only. Vanilla statement parsing is untouched.
- **One `LogicBlock.java` hardening change** (`56fa103d0` in `v160.9`) adds `maxLinkNameLength = 64` and `readLinkName(DataInputStream)` (silently dropping link names > 64 bytes on load/paste and decoding UTF-8 via `charset` rather than modified UTF-8) and bounds `findLinkName(Block)` allocation while preserving output for valid link sets.
- **One `LogicDisplay.java` crash fix** (`c4352a0af` in `v160.9`) adds per-frame deduplication (`processedFrame`) and recursion capping (`maxSourceDepth = 32`, `sourceDepth`) when displays draw other displays via `commandImage`.
- **Two JVM harness dependency bumps** exist (`build.gradle` `lz4-java:1.10.2` → `1.12.0` in `v160.8`; `gradle.properties` `archash=7445105cd2` → `2f367c89060e89f743982012fba27c932736b050` in `v160.9`).
- **Live `v160.9` JVM execution was not performed** during this audit because the sibling `../Mindustry` checkout and compiled Gradle artifacts remain intentionally pinned at `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`) and `arc-core:7445105cd2`.

Because there is one unverified vanilla runtime semantic change (`UnitAssembler` `@config`), one binary link-name deserialization limit (`maxLinkNameLength = 64`), and no live `v160.9` JVM test run yet, **`PARTIAL COMPATIBILITY`** is recorded rather than claiming full `v160.9` compatibility.

---

## 2. Exact Source Versions and Commit IDs

### `mlog-py` repository

| Item | Value |
| --- | --- |
| Repository | `/data/data/com.termux/files/home/mlog-project/mlog-py` |
| Branch / `HEAD` | `main` (`origin/main`) at `139557110b96a002f765162768c19963ac8ad685` |
| Tag | `v0.10.0` |
| Working tree | Clean before audit |
| Semantic baseline | Mindustry `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`) |
| Mirror parity (`mlog/` ↔ `src/`) | 50 shared files: 48 byte-identical + intentional `__init__.py` ↔ `mlog.py` entry-point split and `mlog/mlog.py` compatibility alias (note: `mlog/__init__.py` and `src/mlog.py` are verified in CI/release checks; `src/mlog.pyi` and `mlog/__init__.pyi` mirror stubs) |

### Mindustry upstream references

The sibling checkout `../Mindustry` is a `blob:none` partial clone detached at `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`) and was **not modified**. Tags `v160.7`, `v160.8`, and `v160.9` were verified via `git ls-remote` and fetched into an isolated bare scratch repository (`scratch/mindustry-tags`, `--filter=blob:none`, `--shallow-since="2026-10-05"`) to inspect exact commits and diffs.

| Tag | Full Commit ID | Commit Date | Subject | Matches Expected Prefix? |
| --- | --- | --- | --- | :---: |
| `v160.7` | `17012d61d9e4c3cbd9820d87e81c24495486ac53` | `2026-10-07T20:11:20-04:00` | `Fixed #12748` | Yes (`17012d6`) |
| `v160.8` | `19a0f40d44514f4802a8b79770456e7e32e34da0` | `2026-11-18T14:30:03-05:00` | `Fixed #12776` | Yes (`19a0f40`) |
| `v160.9` | `160c049424cf6f5e78b7876b3be70c1ae336b544` | `2026-12-21T18:03:24-05:00` | `Merge branch 'master' of https://github.com/Anuken/Mindustry` | Yes (`160c049`) |

Ancestry verification (`git merge-base --is-ancestor`):
- `v160.7` → `v160.8`: **YES** (15 commits)
- `v160.8` → `v160.9`: **YES** (15 commits)

Local compiled JVM harness discovery (`mlog.mindustry_discovery.discover()`):
- `core_path`: `/data/data/com.termux/files/home/mlog-project/Mindustry/core/build/classes/java/main` (`v160.7`)
- `assets_path`: `/data/data/com.termux/files/home/mlog-project/Mindustry/core/assets` (`v160.7`)
- `arc_entries`: 9 JARs pinned at `7445105cd2` in Gradle cache (`arc-core`, `arcnet`, `flabel`, `freetype`, `fx`, `g3d`, `natives-android`, `natives-freetype-android`, `packer`)
- `harness_build`: `/data/data/com.termux/files/home/mlog-project/mlog-py/build`
- Note: `../Mindustry/gradle.properties` pins `archash=7445105cd2`.

---

## 3. Upstream Changed-File Inventory

### Interval A: `v160.7..v160.8` (15 commits, 20 modified files)

#### Commits
| Full SHA | Date | Subject |
| --- | --- | --- |
| `19a0f40d44514f4802a8b79770456e7e32e34da0` | 2026-11-18 | `Fixed #12776` |
| `2168bff2487c8ebef42c5ab951caae43884cf3bb` | 2026-11-18 | `Fixed #12821` |
| `9beb1f17bab073043c7e22e5ff6dbce1dd3f60ee` | 2026-11-18 | `Fixed #12759` |
| `18329d91fbfe968f94137ba5c878f2f9adbcf24f` | 2026-11-18 | `Possible fix for #12782` |
| `5e00ee96271128daddeca81a6108fd7e76abe1d5` | 2026-11-18 | `Fixed #12832` |
| `c2f74b91a7f2591c5bb795c987f09988558d4d6b` | 2026-11-15 | `v8 Bugfix: wrong custom instruction parsing (#12835)` |
| `1a22b880576d2f8f97550280f76bfdd0d0069543` | 2026-11-04 | `Fix wrong mod update detection (#12801)` |
| `b873c01ed559a8803c2dad5c5c79d7ad750d5b95` | 2026-10-22 | `Merge remote-tracking branch 'origin/master'` |
| `07d62ea8f1c02bf84a8523a0f0da5b6dc68cf65a` | 2026-10-22 | `Switched building indices to ints` |
| `4e9adf10f97dba8c92213230501a270b511c9c7c` | 2026-10-22 | `Fixed pathfinder stalling.` |
| `1dff972adad2d0589d5ccf62b8fba20f7a33b49e` | 2026-10-22 | `Skip wall autotiling on headless devices (#12784)` |
| `c3b49285e738bdb3f3ca7a47dfa0b3bf3876e22f` | 2026-10-21 | `Merge remote-tracking branch 'origin/master'` |
| `05b53edddbcefc4bff29e6bf1cf7a7ddac84b8fd` | 2026-10-21 | `Updated lz4 library` |
| `84fd6bf8f42128bbdaa4799670694a83b6c61adb` | 2026-10-19 | `Lightning fix (#12779)` |
| `00913c17bccb4ef9342a2ae32729dcf8eaac2ed0` | 2026-10-19 | `Add TCP_NODELAY and SO_REUSEADDR to socketInput (#12773)` |

#### Modified Files (`v160.7..v160.8`)
- `.gitignore` — `NO IMPACT` (Steam/service dev ignore rules)
- `README.md` — `NO IMPACT`
- `build.gradle` — `HARNESS/TEST INFRASTRUCTURE` (`at.yawk.lz4:lz4-java:1.10.2` → `1.12.0`)
- `core/assets/bundles/bundle.properties` — `NO IMPACT`
- `core/src/mindustry/ai/BlockIndexer.java` — `NO IMPACT` (indexer array indices widened from `short` to `int`)
- `core/src/mindustry/ai/ControlPathfinder.java` — `NO IMPACT` (pathfinding thread deduplication/stalling fix)
- `core/src/mindustry/editor/EditorTool.java` — `NO IMPACT`
- `core/src/mindustry/entities/Lightning.java` — `NO IMPACT`
- `core/src/mindustry/entities/bullet/RailBulletType.java` — `NO IMPACT`
- `core/src/mindustry/entities/comp/BuildingComp.java` — `NO IMPACT` (`indexerBuildIndex`, `indexerBuildTypeIndex`: `short` → `int`)
- `core/src/mindustry/logic/LParser.java` — `PARSER COMPATIBILITY` (mod custom parser slice fix, `c2f74b91a`)
- `core/src/mindustry/service/Achievement.java` — `NO IMPACT`
- `core/src/mindustry/service/GameService.java` — `NO IMPACT`
- `core/src/mindustry/service/SStat.java` — `NO IMPACT`
- `core/src/mindustry/ui/dialogs/ModsDialog.java` — `NO IMPACT`
- `core/src/mindustry/world/blocks/defense/Wall.java` — `NO IMPACT` (skips autotiling when `headless`)
- `core/src/mindustry/world/blocks/storage/CoreBlock.java` — `NO IMPACT` (core/storage item network split/merge duplication fix; `#12776`)
- `core/src/mindustry/world/consumers/ConsumePayloadDynamic.java` — `NO IMPACT` (indexed loop replaces shared `Seq` iterator to avoid multithreading crash; `#12832`)
- `server/src/mindustry/server/ServerControl.java` — `NO IMPACT` (`TCP_NODELAY`/`SO_REUSEADDR`)
- `tests/src/test/java/ApplicationTests.java` — `NO IMPACT` (upstream unit tests for core item networks `#12776`)

### Interval B: `v160.8..v160.9` (15 commits, 38 modified files)

#### Commits
| Full SHA | Date | Subject |
| --- | --- | --- |
| `160c049424cf6f5e78b7876b3be70c1ae336b544` | 2026-12-21 | `Merge branch 'master' of https://github.com/Anuken/Mindustry` |
| `22a7ae87bd20f9c6af306902e37543e864e4ed5f` | 2026-12-21 | `Data import fix & HUD shield display fix` |
| `6ffe17b96e205dd88e3d69f3161ff810c4f9b33d` | 2026-12-21 | `v8 Bugfix: Sensor config in UnitAssembler (#12869)` |
| `008c4aff3bdd1f42ebdf5ef66be1ba0f423a7ced` | 2026-12-21 | `v8 Bugfix: Ammo null check in findEnemy() (#12873)` |
| `46b473dfc534bea73c969251193a928830a564dd` | 2026-12-21 | `Fix: Playtested maps incorrectly save mapname as "Editor Playtesting" (#12904)` |
| `009d8616bbc94019a51e5d77f3fe76fd931712fe` | 2026-12-21 | `Fixed #12887` |
| `a174083b547a27efe666e5cf551582518969f60e` | 2026-12-21 | `Fixed #12892` |
| `cb0dfa11e90307d3a5f429583ae26cd8b6a11ab4` | 2026-12-21 | `Fixed #12872` |
| `a92fab9101c7579c48e6ba63bc5a79b2defce0ba` | 2026-12-21 | `Fixed #12858` |
| `183e3ede0470149d552d77c610d8e18c295fd85d` | 2026-12-21 | `Fixed #12856` |
| `5920230725a3e1e057e6b2ee4af0990463c54509` | 2026-12-21 | `Fixed #12845 / Fixed #12842` |
| `c4352a0af975af90eaa361433b9ac35d2a25ff10` | 2026-12-20 | `Misc crash fixes` |
| `1ddadc16012e509240222d38c36675622937b8b9` | 2026-11-18 | `arc` |
| `55573a5f0a4bccea97674caa72963fa07ebad295` | 2026-11-18 | `Fixed lightning double-damage multiplier and other misc bugs` |
| `56fa103d0c23ec1ad93e832a52e69843b174ad45` | 2026-11-18 | `JSON mod/patch parsing restrictions & other fixes` |

#### Modified Files (`v160.8..v160.9`)
- `android/src/mindustry/android/AndroidLauncher.java` — `NO IMPACT`
- `core/src/mindustry/content/Blocks.java` — `NO IMPACT` (`armoredConveyor.speed`: `0.08f` → `0.0801f`; `displayedSpeed` unchanged at `10f`; no ID/name/token change)
- `core/src/mindustry/core/NetServer.java` — `NO IMPACT`
- `core/src/mindustry/entities/Lightning.java` — `NO IMPACT`
- `core/src/mindustry/entities/Predict.java` — `NO IMPACT` (turret/unit intercept returns target directly when `followAimSpeed > 0f || speed < 0.01f`)
- `core/src/mindustry/entities/abilities/ForceFieldAbility.java` — `NO IMPACT`
- `core/src/mindustry/entities/bullet/BulletType.java` — `NO IMPACT` (`hit(b)` on heal restricted to `direct` hits)
- `core/src/mindustry/graphics/FloorRenderer.java` — `NO IMPACT`
- `core/src/mindustry/input/InputHandler.java` — `NO IMPACT`
- `core/src/mindustry/io/SaveVersion.java` — `NO IMPACT` (`maxMapSize = 8192`, `mapname` preservation, `DataAsset.validPath`)
- `core/src/mindustry/io/TypeIO.java` — `NO IMPACT` (`rotation` normalized with `Mathf.mod(..., 4)` in `BuildPlan` reads)
- `core/src/mindustry/io/versions/LegacySaveVersion.java` — `NO IMPACT`
- `core/src/mindustry/io/versions/Save11.java` — `NO IMPACT`
- `core/src/mindustry/io/versions/Save12.java` — `NO IMPACT`
- `core/src/mindustry/io/versions/ShortChunkSaveVersion.java` — `NO IMPACT`
- `core/src/mindustry/logic/LParser.java` — `PARSER COMPATIBILITY` (custom parser exception/null guard, `55573a5f0`)
- `core/src/mindustry/maps/Maps.java` — `NO IMPACT`
- `core/src/mindustry/mod/ContentParser.java` — `NO IMPACT` (JSON mod/patch parsing restrictions)
- `core/src/mindustry/mod/DataImagePacker.java` — `NO IMPACT`
- `core/src/mindustry/mod/DataManager.java` — `NO IMPACT`
- `core/src/mindustry/mod/DataPatcher.java` — `NO IMPACT`
- `core/src/mindustry/mod/data/DataAsset.java` — `NO IMPACT`
- `core/src/mindustry/mod/data/ImageAsset.java` — `NO IMPACT`
- `core/src/mindustry/net/Administration.java` — `NO IMPACT`
- `core/src/mindustry/net/ArcNetProvider.java` — `NO IMPACT`
- `core/src/mindustry/ui/Menus.java` — `NO IMPACT`
- `core/src/mindustry/ui/dialogs/ModsDialog.java` — `NO IMPACT`
- `core/src/mindustry/ui/dialogs/SettingsMenuDialog.java` — `NO IMPACT`
- `core/src/mindustry/ui/fragments/HudFragment.java` — `NO IMPACT`
- `core/src/mindustry/world/Build.java` — `NO IMPACT` (derelict repair `rotation = Mathf.mod(rotation, 4)`)
- `core/src/mindustry/world/blocks/defense/turrets/Turret.java` — `NO IMPACT` (null-check `ammo != null` in `findEnemy`)
- `core/src/mindustry/world/blocks/logic/LogicBlock.java` — `RUNTIME SEMANTIC CHANGE` / hardening (`maxLinkNameLength = 64`, `readLinkName`, bounded `findLinkName`, `56fa103d0`)
- `core/src/mindustry/world/blocks/logic/LogicDisplay.java` — `NO IMPACT` (render-time recursion depth cap & frame dedupe, `c4352a0af`)
- `core/src/mindustry/world/blocks/production/BeamDrill.java` — `NO IMPACT` (laser draw call update & light)
- `core/src/mindustry/world/blocks/storage/CoreBlock.java` — `NO IMPACT` (`takeShare` helper refactor)
- `core/src/mindustry/world/blocks/units/UnitAssembler.java` — `RUNTIME SEMANTIC CHANGE` (`senseObject(LAccess.config)` now returns `unit()`, `6ffe17b96`)
- `core/src/mindustry/world/consumers/ConsumePayloads.java` — `NO IMPACT` (indexed loop replaces shared `Seq` iterator)
- `gradle.properties` — `HARNESS/TEST INFRASTRUCTURE` (`archash=7445105cd2` → `2f367c89060e89f743982012fba27c932736b050`, `1ddadc160`)

---

## 4. Detailed P0 / P1 Findings

### Finding 1 (P0 — `PARSER COMPATIBILITY`): Custom instruction token slice in `v160.8`

- **Interval / Commit**: `v160.7..v160.8` — `c2f74b91a7f2591c5bb795c987f09988558d4d6b` (`v8 Bugfix: wrong custom instruction parsing (#12835)`)
- **Upstream file & symbol**: `core/src/mindustry/logic/LParser.java` (lines 204–211, `LParser.parse()` / `LParser.statement()`)
- **Exact diff**:
  ```java
  - var parsed = LAssembler.customParsers.get(tokens[0]).get(tokens);
  + var parsed = LAssembler.customParsers.get(tokens[0]).get(Arrays.copyOf(tokens, tok));
  ```
- **Analysis**: Previously, `LParser` passed the reused static `String[16]` backing array directly to mod-registered `LAssembler.customParsers`, exposing stale tokens beyond `tok` from earlier longer lines and risking aliasing bugs if a custom parser retained the array. In `v160.8`, it passes a fresh array sliced to the exact token count `tok`.
- **Tokenization/grammar impact**: None. `LParser.string()`, `LParser.token()`, `LParser.comment()`, `LParser.checkRead()`, `LParser.utf16size()`, `tokens.length` (`16`), `maxJumps` (`500`), numeric parsing, escaping (`\n`, `\"`, `\\`, `\uXXXX`), aliases (`atan2` → `angle`, `dst` → `len`, `@configure` → `@config`, `configure` → `config`), and `LogicIO.read(tokens, tok)` are all **completely unchanged**.
- **Affected `mlog-py` modules**: None directly (`mlog-py` targets vanilla mlog only and rejects unknown opcodes in `mlog/validator.py` and `mlog/decompiler/parser.py`). Note: `mlog/mindustry_validator.py` delegates to `LAssembler.read()` / `LAssembler.assemble()`, which will inherit the fix automatically when run on `v160.8+`.
- **Reproducibility evidence**: Verified in `git show c2f74b91a7f2591c5bb795c987f09988558d4d6b`.
- **Severity**: Low (mod-only; zero impact on vanilla mlog).
- **Recommended action**: No code change required. Keep vanilla-only opcode contract.
- **Blocks `v160.9` compatibility claim?**: No.

### Finding 2 (P0 — `PARSER COMPATIBILITY`): Custom parser null/exception guard in `v160.9`

- **Interval / Commit**: `v160.8..v160.9` — `55573a5f0a4bccea97674caa72963fa07ebad295` (`Fixed lightning double-damage multiplier and other misc bugs`)
- **Upstream file & symbol**: `core/src/mindustry/logic/LParser.java` (lines 205–217)
- **Exact diff**:
  ```java
  - var parsed = LAssembler.customParsers.get(tokens[0]).get(Arrays.copyOf(tokens, tok));
  - if(!privileged && parsed != null && parsed.privileged()){
  + LStatement parsed;
  + try{
  +     parsed = LAssembler.customParsers.get(tokens[0]).get(Arrays.copyOf(tokens, tok));
  + }catch(Exception e){
  +     parsed = new InvalidStatement();
  + }
  + if(parsed == null || (!privileged && parsed.privileged())){
        statements.add(new InvalidStatement());
    }else{
        statements.add(parsed);
    }
  ```
- **Analysis**: In `v160.7`/`v160.8`, a mod custom parser throwing an exception crashed `LParser`, and returning `null` added `null` into `statements` (risking later NPEs). In `v160.9`, both produce `new InvalidStatement()`.
- **Affected `mlog-py` modules**: None (vanilla mlog only; `LogicIO.read` already wrapped in `try/catch` producing `InvalidStatement` in `v160.7`).
- **Reproducibility evidence**: Verified in `git diff v160.8..v160.9 -- core/src/mindustry/logic/LParser.java`.
- **Severity**: Low (mod-only crash fix).
- **Recommended action**: No code change required.
- **Blocks `v160.9` compatibility claim?**: No.

### Finding 3 (P0 — `RUNTIME SEMANTIC CHANGE`): `UnitAssembler` `@config` sensor now returns current target `UnitType`

- **Interval / Commit**: `v160.8..v160.9` — `6ffe17b96e205dd88e3d69f3161ff810c4f9b33d` (`v8 Bugfix: Sensor config in UnitAssembler (#12869)`)
- **Upstream file & symbol**: `core/src/mindustry/world/blocks/units/UnitAssembler.java` (`UnitAssemblerBuild.senseObject(LAccess)`, lines 708–711)
- **Exact diff**:
  ```java
  + @Override
  + public Object senseObject(LAccess sensor){
  +     if(sensor == LAccess.config) return unit();
  +     return super.senseObject(sensor);
  + }
  ```
- **Analysis**:
  - `UnitAssembler` extends `PayloadBlock` and declares no `configurable` flag, no `config(...)` handlers, and no `configSenseable()` override (`Block.configSenseable()` checks `configurations.containsKey(...)` and returns `false`; `Building.config()` returns `null`).
  - **In `v160.7` and `v160.8`**: `sensor out assembler @config` falls through to `Building.senseObject(LAccess.config)` and returns **`null`**.
  - **In `v160.9`**: `sensor out assembler @config` returns `unit()`, which is `plan().unit` (`plans.get(Math.min(currentTier, plans.size - 1)).unit`):
    - `tank-assembler`: `@vanquish` (tier 0) or `@conquer` (tier 1)
    - `ship-assembler`: `@quell` (tier 0) or `@disrupt` (tier 1)
    - `mech-assembler`: `@tecta` (tier 0) or `@collaris` (tier 1)
  - `LExecutor.SenseI` and `LAccess.config` enum are unchanged; the semantic change is solely in `UnitAssemblerBuild.senseObject`.
- **Affected `mlog-py` modules**:
  - `mlog/compiler.py`, `src/compiler.py`, `mlog/optimizer.py`, `src/optimizer.py`: **No code change required** (none of them constant-fold or hardcode `UnitAssembler` `@config` to `null`; `optimizer.py` marks `"sensor"` with 0 side effects and output arg `{1}`).
  - `mlog/content/data.py`, `src/content/data.py`: **No schema impact** (block metadata stores `logic_id` and `block_class: 'UnitAssembler'`, not per-block `senseObject` return semantics).
  - `mlog/metadata.py`, `src/metadata.py`, `mlog/mlog_registry.py`, `src/mlog_registry.py`, `mlog.pyi`, `src/mlog.pyi`: **No change required** (`@config` is already a valid senseable `LAccess` property).
  - `tools/harness/MindustryHarness.java`: **Gap** — lines 578–625 only recognize `message`, `cell`, `bank`, `duo`/`turret`, `display`/`logicDisplay`/`largelogicdisplay`, `switch`, `container`/`storage`, and `conv`/`conveyor`/`payloadconveyor`. `UnitAssembler` blocks (`tank-assembler`, `ship-assembler`, `mech-assembler`) cannot yet be auto-linked in the harness.
- **Reproducibility evidence**: Verified in `git show 6ffe17b96`, `UnitAssembler.java` (`unit()`, `plan()`, zero `config(` calls), `Block.java` (`configSenseable()` lines 822–825), `BuildingComp.java` (`config()` lines 2031–2033, `senseObject()` lines 2136–2144), and `Blocks.java` lines 6558–6598.
- **Severity**: Medium (genuine observable runtime difference for vanilla mlog programs sensing `@config` on `UnitAssembler` blocks).
- **Recommended action**: Document in compatibility notes; in a future `v160.9` upgrade milestone, add `UnitAssembler` linking support to `tools/harness/MindustryHarness.java` and add a differential JVM test verifying `sensor out assembler @config` returns `null` on `v160.7` and `@vanquish`/`@quell`/`@tecta` on `v160.9`.
- **Blocks `v160.9` compatibility claim?**: **Yes** (until verified against a live `v160.9` JVM build with a regression fixture).

### Finding 4 (P0 — `RUNTIME SEMANTIC CHANGE` / Deserialization Hardening): `LogicBlock` link-name length cap and bounded `findLinkName`

- **Interval / Commit**: `v160.8..v160.9` — `56fa103d0c23ec1ad93e832a52e69843b174ad45` (`JSON mod/patch parsing restrictions & other fixes`)
- **Upstream file & symbol**: `core/src/mindustry/world/blocks/logic/LogicBlock.java` (`maxLinkNameLength = 64`, `readLinkName(DataInputStream)`, `pointConfig`, `readCompressed`, `findLinkName(Block)`)
- **Summary of changes**:
  1. Adds `private static final int maxLinkNameLength = 64;` (note existing `public static final int maxNameLength = 32`).
  2. Replaces `stream.readUTF()` in `pointConfig` (line 211) and `readCompressed` (line 316) with `readLinkName(stream)`, which reads the 2-byte unsigned length prefix; if `length > 64`, it skips `length` bytes without allocating and returns `null`, causing the link entry to be skipped. Otherwise it allocates `new byte[length]`, calls `readFully`, and decodes with `new String(bytes, charset)` (UTF-8, whereas `DataInputStream.readUTF()` uses modified UTF-8).
  3. Rewrites `findLinkName(Block)` to bound `Bits taken = new Bits(max + 1)` with `int max = links.size + 1`, only sets bits where `val > 0 && val <= max`, and returns `bname + taken.nextClearBit(1)`. By the pigeonhole principle, the lowest positive free integer across `links.size` existing links is at most `links.size + 1`, so output for valid link sets is mathematically identical (just DoS-safe against huge numeric suffixes).
- **Affected `mlog-py` modules**: None directly (`mlog-py` emits plain mlog text, not binary compressed `LogicBlock` configs, and `MindustryHarness.java` does not deserialize compressed link payloads). Note: if any external tooling generates compressed `LogicBlock` schematics with link names exceeding 64 UTF-8 bytes, `v160.9` will silently drop those links.
- **Reproducibility evidence**: Verified in `git diff v160.8..v160.9 -- core/src/mindustry/world/blocks/logic/LogicBlock.java`.
- **Severity**: Low (defensive anti-DoS hardening; link names are normally capped at `maxNameLength = 32` in UI/code).
- **Recommended action**: Document the 64-byte link-name deserialization limit for schematic/clipboard consumers; no `mlog-py` compiler change required.
- **Blocks `v160.9` compatibility claim?**: No (for plain mlog output; note caveat for external binary schematic serializers).

### Finding 5 (P0 — `NO IMPACT`): `LogicDisplay` recursive `commandImage` crash fix

- **Interval / Commit**: `v160.8..v160.9` — `c4352a0af975af90eaa361433b9ac35d2a25ff10` (`Misc crash fixes`)
- **Upstream file & symbol**: `core/src/mindustry/world/blocks/logic/LogicDisplay.java` (`maxSourceDepth = 32`, `sourceDepth`, `processedFrame`, `processCommands()`)
- **Summary of changes**: Replaces `boolean processing` with `long processedFrame = -1` checked against `Core.graphics.getFrameId()` so commands are not queued twice in the same render frame, and bounds recursive source-display processing with `sourceDepth < maxSourceDepth` (`32`).
- **Affected `mlog-py` modules**: None (`mlog-py` emits `draw` / `drawflush` instructions only; `extract_registry.py` extracts `GraphicsType` enum constants from `LogicDisplay.java`, which were untouched; `MindustryHarness.java` executes headless without `Draw.draw` frame queues).
- **Reproducibility evidence**: Verified in `git diff v160.8..v160.9 -- core/src/mindustry/world/blocks/logic/LogicDisplay.java`.
- **Severity**: Low (client rendering stability fix).
- **Recommended action**: No code change required.
- **Blocks `v160.9` compatibility claim?**: No.

### Finding 6 (P1 — `NO IMPACT` on Registry / Content IDs): Zero diffs in instruction metadata, `LAccess`, and `logicids.dat`

- Checked across full `v160.7..v160.9` range:
  - `core/src/mindustry/logic/LStatements.java`: **0 diffs**
  - `core/src/mindustry/logic/LExecutor.java`: **0 diffs**
  - `core/src/mindustry/logic/LAssembler.java`: **0 diffs**
  - `core/src/mindustry/logic/LogicIO.java`: **0 diffs**
  - `core/src/mindustry/logic/LAccess.java`: **0 diffs**
  - `core/src/mindustry/logic/LVar.java`: **0 diffs**
  - `core/src/mindustry/logic/GlobalVars.java`: **0 diffs**
  - `core/assets/logicids.dat`: **0 diffs** (no matching files changed)
  - `core/src/mindustry/content/`: **only** `Blocks.java` line 2095 (`armoredConveyor.speed`: `0.08f` → `0.0801f`, `displayedSpeed` unchanged at `10f`, `logic_id = 44` unchanged).
- **Affected `mlog-py` modules**: None. Neither `mlog/mlog_registry_data.py`, `mlog/content/data.py`, `mlog/extract_registry.py`, `mlog/extract_content.py`, `mlog/metadata.py`, `mlog.pyi`, nor `src/` mirrors need regeneration or edits.
- **Blocks `v160.9` compatibility claim?**: No.

### Finding 7 (P1 — `HARNESS/TEST INFRASTRUCTURE`): Upstream Gradle dependency bumps (`lz4-java` & `archash`)

- **Intervals / Commits**:
  - `v160.7..v160.8` — `05b53edddbcefc4bff29e6bf1cf7a7ddac84b8fd`: `build.gradle` `at.yawk.lz4:lz4-java:1.10.2` → `1.12.0`
  - `v160.8..v160.9` — `1ddadc16012e509240222d38c36675622937b8b9`: `gradle.properties` `archash=7445105cd2` → `2f367c89060e89f743982012fba27c932736b050`
- **Affected `mlog-py` modules**: No hardcoded `7445105cd2` or `lz4` version strings exist in `mlog/`, `src/`, `tools/`, or `tests/`. However, the local Gradle cache and `../Mindustry` build currently provide `arc-core:7445105cd2` (`v160.7`).
- **Severity**: Low (only affects building a future `v160.9` JVM test target).
- **Recommended action**: When upgrading the baseline to `v160.9` (or adding a dual-version JVM matrix), build `v160.9` with its matching `archash` and `lz4-java:1.12.0` so `mlog.mindustry_discovery` resolves matching Arc JARs.
- **Blocks `v160.9` compatibility claim?**: **Yes** (indirectly — live `v160.9` JVM execution has not been run yet).

### Other upstream gameplay fixes checked (`NO IMPACT` on `mlog-py`)

- `CoreBlock.java` (`19a0f40d4` `#12776`, `55573a5f0` `takeShare`): prevents item duplication/loss when cores or storage join/leave/change-team networks. Does not alter mlog instruction semantics (note: live `@totalItems`/item-sensing on multi-core networks will reflect accurate item totals in `v160.8+`).
- `BlockIndexer.java` & `BuildingComp.java` (`07d62ea8f`): widens internal `indexerBuildIndex` / `indexerBuildTypeIndex` from `short` to `int` (fixes index overflow on maps with > 32,767/65,535 buildings).
- `Turret.java` (`008c4aff3` `#12873`): guards `ammo != null` in `findEnemy()`.
- `Build.java` (`c4352a0af`) & `TypeIO.java` (`c4352a0af`): normalizes block rotation with `Mathf.mod(..., 4)` in derelict repair and `BuildPlan` network deserialization.
- `ConsumePayloadDynamic.java` (`5e00ee962` `#12832`) & `ConsumePayloads.java` (`55573a5f0`): replaces shared `Seq` iterator with indexed loops to prevent multithreading crashes.
- `Blocks.java` (`a174083b5` `#12892`): `armoredConveyor.speed` `0.08f` → `0.0801f`. `mlog/content/data.py` does not track conveyor `speed`.
- `ContentParser.java` / `DataPatcher.java` / `SaveVersion.java` / `NetServer.java` / `Administration.java` / `ArcNetProvider.java`: mod/patch security restrictions, save limits, and networking fixes outside mlog scope.

---

## 5. `mlog-py` Impact Matrix

| Module (`mlog/` & `src/` mirror) | Finding(s) | Classification | Code Change Needed? | Notes |
| --- | --- | --- | :---: | --- |
| `mlog/parser.py` / `src/parser.py` | F1, F2 | `NO IMPACT` | No | Parses Python DSL, not mlog custom instructions |
| `mlog/decompiler/parser.py` / `src/decompiler/parser.py` | F1, F2 | `PARSER COMPATIBILITY` | No | Vanilla mlog only; `LParser` tokenization/escaping/limits unchanged |
| `mlog/compiler.py` / `src/compiler.py` | F3, F6 | `NO IMPACT` | No | Does not fold `sensor(..., @config)` or assume `UnitAssembler.@config == null` |
| `mlog/emitter.py` / `src/emitter.py` | F6 | `NO IMPACT` | No | `MAX_INSTRUCTIONS = 1000`, `MAX_JUMPS = 500` unchanged |
| `mlog/optimizer.py` / `src/optimizer.py` | F3 | `NO IMPACT` | No | Treats `sensor` as non-folding read into arg index `1` |
| `mlog/validator.py` / `src/validator.py` | F1, F2, F6 | `NO IMPACT` | No | `OPCODE_ARG_COUNTS`, `VALID_CONDITION_OPS`, `MAX_LINE_TOKENS = 16` unchanged |
| `mlog/decompiler/` / `src/decompiler/` | F1, F2, F3, F6 | `NO IMPACT` | No | Zero opcode/argument layout changes; preserves `sensor` semantics |
| `mlog/metadata.py` / `src/metadata.py` | F3, F6 | `NO IMPACT` | No | `@config` already modeled as senseable; docstrings still reference `v160.7` baseline |
| `mlog/mlog_registry.py`, `mlog_registry_data.py` (+ `src/` mirrors) | F6 | `NO IMPACT` | No | `LAccess`, `GraphicsType`, and opcode tables have 0 upstream diffs |
| `mlog/content/data.py`, `extract_content.py` (+ `src/` mirrors) | F3, F6 | `NO IMPACT` | No | `logicids.dat` unchanged; `armored-conveyor` `speed` not stored; `MINDUSTRY_VERSION` intentionally stays `'v160.7'` |
| `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi` | F6 | `NO IMPACT` | No | Generated stubs remain valid; no regeneration needed |
| `mlog/mindustry_validator.py` / `src/mindustry_validator.py` | F1, F2, F7 | `HARNESS/TEST INFRASTRUCTURE` | No | Delegates to `LAssembler.read()`/`assemble()`; inherits `v160.8`/`v160.9` parser fixes automatically |
| `mlog/mindustry_discovery.py` / `src/mindustry_discovery.py` | F7 | `HARNESS/TEST INFRASTRUCTURE` | No | No hardcoded `archash` or `lz4` version |
| `tools/harness/MindustryHarness.java` | F3, F7 | `HARNESS/TEST INFRASTRUCTURE` | Future | Needs `UnitAssembler` link-name support (`tank-assembler`, `ship-assembler`, `mech-assembler`) to test F3 on JVM |

Note: `mlog/` and `src/` remain aligned (48 identical shared files + intentional entry-point split and `mlog/mlog.py` alias; no edits made).

---

## 6. Existing Test Coverage and Gaps

### Existing coverage relevant to audited areas
- **`@config` sensor syntax & assembly**:
  - `tests/test_builtins_and_properties.py` (`TestSensorProperties.test_sensor_config_and_color`, line 218): verifies compiling `sensor(sorter1, SensorProperty.CONFIG)`, `"@config"`, and `"config"`, and validates against Mindustry `LAssembler` (line 359).
  - `tests/test_tier3_runtime.py`: covers `sensor` runtime execution (including `LAccess.size` on `CharSequence`, `LAccess.dead` on `null`, and privileged `LAccess` checks) against `v160.7` JVM.
- **`draw image` & `drawflush`**:
  - `tests/test_draw_namespace.py` (lines 107–124): compiles `draw.image(...)` calls.
  - `tests/test_decompiler_ucontrol_aliases.py` (lines 97–99) & `tests/test_decompiler_api_coverage.py` (line 55): round-trip decompilation of `draw image`.
  - `tests/test_tier3_runtime.py` (`test_drawflush_to_display_and_clear`, line 994): verifies headless `drawflush` command buffer transfer.
- **Invalid/unknown opcodes (`InvalidStatement`)**:
  - `tests/test_noop.py` (lines 234–304), `tests/test_tier3_runtime.py` (line 1791), `tests/test_tier4_world_state.py`, `tests/test_tier4_combat_spawning.py`, `tests/test_tier4_rules_and_queries.py`: verify `LParser` returns `InvalidStatement` for malformed or unauthorized instructions.

### Coverage gaps
1. **No `UnitAssembler` `@config` runtime test**: zero occurrences of `tank-assembler`, `ship-assembler`, `mech-assembler`, or `UnitAssembler` in `tests/` or `tools/harness/MindustryHarness.java`.
2. **No live `v160.9` JVM test run**: the existing `--jvm` suite (`726/726` in Milestone AI) executes against `v160.7` only.
3. **No mod custom-parser boundary test** (intentionally out of scope for vanilla-only `mlog-py`, unless optional JVM-level parser contract tests are desired).
4. **No binary `LogicBlock` link-name > 64-byte test** (outside `mlog-py`'s plain-text mlog emission scope).
5. **No multi-display recursive `commandImage` rendering test** (client OpenGL rendering path; headless harness does not execute `Draw.draw` lambdas).

---

## 7. Proposed Differential Regression Fixtures (Design Only — Not Added)

Keep parser acceptance tests separate from runtime execution tests, and preserve stuttering-invariant comparisons where timing could differ.

### Fixture 1 — `UnitAssembler` `@config` sensor (JVM runtime, P0)
- **Prerequisite**: Extend `tools/harness/MindustryHarness.java` to recognize `tank-assembler`, `ship-assembler`, and `mech-assembler` (or `tankassembler`/`shipassembler`/`mechassembler` link names matching harness regex conventions) and initialize their `AssemblerUnitPlan`s.
- **Type**: Runtime execution test (`run_with_mindustry`).
- **Minimal mlog**:
  ```mlog
  # links: tankassembler1 shipassembler1 mechassembler1
  sensor t0 tankassembler1 @config
  sensor s0 shipassembler1 @config
  sensor m0 mechassembler1 @config
  end
  ```
- **Expected observable state (stuttering-invariant, post-`end` halted state)**:
  - On `v160.7` and `v160.8`: `t0 == null`, `s0 == null`, `m0 == null`.
  - On `v160.9`: `t0 == @vanquish`, `s0 == @quell`, `m0 == @tecta` (tier 0 plans; higher tier plans return `@conquer`, `@disrupt`, `@collaris` when modules raise `currentTier`).
- **Parser acceptance check**: Same program is accepted by `LAssembler.read()` on `v160.7`, `v160.8`, and `v160.9` with zero `InvalidStatement` entries.

### Fixture 2 — Custom parser token isolation & null/exception safety (optional JVM parser test, P1)
- **Type**: Parser acceptance test (direct `LAssembler.customParsers` check in a small Java harness method or isolated JUnit test, NOT vanilla `mlog-py` compiler output).
- **Scenario**:
  1. Register a custom parser `foo` recording the received `String[]` length and identity; parse a 6-token vanilla line followed by `foo a b`.
  2. Register a custom parser `boom` that throws `RuntimeException` and `nullop` that returns `null`.
- **Expected parser result**:
  - `v160.7`: `foo` receives length `16` with stale trailing tokens; `boom` throws out of `LParser`; `nullop` inserts `null` into `Seq<LStatement>`.
  - `v160.8`: `foo` receives `["foo", "a", "b"]` (length `3`); `boom` still throws; `nullop` still inserts `null`.
  - `v160.9`: `foo` receives `["foo", "a", "b"]` (length `3`); `boom` and `nullop` both produce `InvalidStatement`.

### Fixture 3 — `LogicBlock.readLinkName` & `findLinkName` (optional unit test, P2)
- **Type**: Serialization/unit test (only needed if `mlog-py` ever ships compressed schematic export).
- **Scenario**:
  1. Compressed `LogicBlock` config containing a valid link (`<= 64` UTF-8 bytes) and an oversized link (`> 64` UTF-8 bytes).
  2. `findLinkName` with existing links `["switch1", "switch999999999"]`.
- **Expected result**:
  - `v160.9` skips the oversized link cleanly without throwing or allocating > 64 bytes and preserves the valid link.
  - Both `v160.7` and `v160.9` return `"switch2"` from `findLinkName`, without allocating a huge `Bits` bitmap in `v160.9`.

### Fixture 4 — `mlog-py` vanilla `sensor(..., @config)` regression sanity (existing, no diff expected)
- **Existing test**: `tests/test_builtins_and_properties.py::TestSensorProperties::test_sensor_config_and_color`.
- **Expected result**: Identical emitted mlog and `LAssembler` acceptance on `v160.7`, `v160.8`, and `v160.9`.

---

## 8. Compatibility Recommendation & Final Verdict

### Verdict: **`PARTIAL COMPATIBILITY`**

- **Why not `NO MATERIAL COMPATIBILITY IMPACT`?**
  - `UnitAssembler.UnitAssemblerBuild.senseObject(LAccess.config)` (`6ffe17b96`, PR `#12869`) is a confirmed **observable runtime semantic change** in vanilla mlog (`null` → target `UnitType`) with no existing fixture or harness support.
  - `LogicBlock.readLinkName` (`56fa103d0`) introduces a 64-byte UTF-8 link-name deserialization drop on compressed configs.
  - Live `v160.9` JVM execution has not been performed yet because the local checkout and `arc-core` artifacts remain on `v160.7` (`7445105cd2`).
- **Why not `COMPATIBILITY CHANGES REQUIRED`?**
  - Zero compiler, parser, emitter, optimizer, validator, decompiler, registry, stub, or content-ID changes are required to preserve valid vanilla mlog compilation and decompilation on `v160.9`.
- **Why not `INSUFFICIENT EVIDENCE`?**
  - Full SHA-1 commit IDs and complete diffs for both `v160.7..v160.8` and `v160.8..v160.9` were fetched and inspected directly from official upstream tags.

### Immediate recommendation
- Keep `mlog-py`'s semantic baseline at **`v160.7`** until an explicit upgrade milestone builds and tests against `v160.9` on JVM.
- Do **not** alter `mlog/compiler.py`, `mlog/parser.py`, `mlog/emitter.py`, `mlog/optimizer.py`, `mlog/validator.py`, `mlog/decompiler/`, `mlog/metadata.py`, `mlog/mlog_registry_data.py`, `mlog/content/data.py`, or `mlog.pyi` for `v160.9`.

---

## 9. Suggested Next Milestone

**Milestone AL — Optional Mindustry `v160.9` Baseline Verification & Harness Upgrade** (execute only if upgrading the official target baseline from `v160.7` to `v160.9`):

1. Provision an isolated `v160.9` Mindustry build checkout (matching `archash=2f367c89060e89f743982012fba27c932736b050` and `lz4-java:1.12.0`) alongside or replacing the `v160.7` baseline without losing reproducibility.
2. Extend `tools/harness/MindustryHarness.java` to support linking `UnitAssembler` blocks (`tank-assembler`, `ship-assembler`, `mech-assembler`).
3. Add Fixture 1 (`UnitAssembler` `@config` differential JVM test) and optionally Fixture 2 (`LAssembler.customParsers` contract check).
4. Run `python run_tests.py --all` against `v160.9` and compare results against the `v160.7` baseline (`726/726` JVM + `1482/1482` fast).
5. Only if green and explicitly authorized, update baseline documentation strings (`v160.7` → `v160.9`) and `MINDUSTRY_VERSION` in `mlog/extract_content.py` / `mlog/content/data.py` (with `src/` mirror parity) and record an ADR in `docs/adr/`.

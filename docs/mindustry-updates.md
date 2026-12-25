# Upstream Mindustry Update & Synchronization Guide

This guide describes the standard procedure for auditing, updating, and synchronizing `mlog-py` whenever **Mindustry** releases a new upstream version (e.g., evaluating `v160.9` or `v161+` against the `v160.7` baseline codified in [ADR-006](adr/0006-mindustry-baseline-policy.md)).

---

## 1. Integration Architecture Overview

`mlog-py` maintains a direct test harness bridge with an official Mindustry engine source tree:

- **Test Harness**: `tools/harness/MindustryHarness.java` compiles independently into `build/` and runs via Java.
- **Engine Classes**: Discovered from compiled Mindustry core classes (for example `../Mindustry-source/core/build/classes/java/main`).
- **Arc Dependencies**: Discovered from a local Arc checkout, its `build/libs` jars, the Gradle cache (`~/.gradle/caches/.../com.github.Anuken.Arc`), or explicit paths.
- **Validator & Runner**: `mlog/mindustry_validator.py` & `mlog/mindustry_discovery.py` (mirrored in `src/`) invoke the actual Mindustry engine to verify assembly syntax and execute runtime instructions in `LExecutor`.

Discovery is shared by the validator and `tools/build_harness.py` and runs in this order:

1. Explicit environment variables: `MINDUSTRY_CORE_PATH`, `ARC_JARS_PATH`, `MINDUSTRY_HARNESS_BUILD`, `MINDUSTRY_ASSETS_PATH`.
2. A JSON config file: `MLOG_MINDUSTRY_CONFIG`, `.mindustry.json` in the repository, or `~/.config/mlog-py/mindustry.json` (keys: `core_path`, `arc_path`, `harness_build`, `assets_path`; relative paths are resolved against the config file).
3. Common sibling checkouts/build outputs such as `Mindustry`, `Mindustry-source`, `Arc`, the Gradle cache, and the repository's `build/` directory.

`logicids.dat` is derived from the discovered core checkout (usually `<Mindustry>/core/assets/logicids.dat`) and passed to the harness as `-Dmindustry.assets=<assets-dir>`. Discovery validates the required classes and asset file before enabling JVM tests; if something is missing, tests skip with the concrete reason instead of reporting a false pass.

Explicit environment and config paths are authoritative: if one is set but invalid, discovery reports the checked path instead of silently falling back to a sibling checkout. Validation checks every core and Arc class directly referenced by the harness, so partial builds and mixed jar/class-directory Arc builds are handled correctly.

---

## 2. Step-by-Step Update Procedure

```mermaid
flowchart TD
    A["1. Update Mindustry Upstream & Rebuild Core"] --> B["2. Rebuild Test Harness in mlog-py"]
    B --> C["3. Audit Logic Changes (Opcodes / Content / Enums)"]
    C --> D["4. Update Metadata, Stubs & Pipeline"]
    D --> E["5. Run Full Test Suite"]
```

### Step 1: Update Mindustry Source & Rebuild Engine Classes

Navigate to the Mindustry repository, fetch and checkout the latest tag or branch:

```bash
cd ../Mindustry
git fetch --tags origin
git checkout <new_tag>   # or git pull origin master
```

Recompile the core module `.class` files:

```bash
./gradlew :core:classes
```

### Step 2: Rebuild the Test Harness in `mlog-py`

Return to the `mlog-py` repository and recompile the Java test harness against the updated Mindustry classes:

```bash
cd ../mlog-py
python3 tools/build_harness.py --test
```

> [!TIP]
> The `--test` flag automatically runs a quick sanity check (assembling 3 sample MLog instructions). If it outputs `Sanity test passed!`, the harness is fully operational.

### Step 3: Audit Changes in Mindustry Logic

Inspect whether Mindustry modified MLog grammar, added new opcodes, changed execution semantics, or introduced new constants:

```bash
cd ../Mindustry
git diff <old_tag> <new_tag> -- core/src/mindustry/logic/
```

**Key upstream files to review:**

1. `core/src/mindustry/logic/LStatements.java`: Syntax definitions of user-facing MLog instructions.
2. `core/src/mindustry/logic/LAssembler.java`: Parser and assembler transforming MLog into bytecode.
3. `core/src/mindustry/logic/LExecutor.java`: Virtual machine executing instructions (`LVar`, `OpI`, operations).
4. `core/src/mindustry/content/`: Content definitions adding units (`UnitTypes.java`), blocks (`Blocks.java`), items (`Items.java`), or liquids (`Liquids.java`).

### Step 4: Synchronize Changes in `mlog-py` (If Applicable)

Depending on the nature of the upstream changes, update the relevant modules in `mlog/` and synchronize them byte-for-byte to `src/`:

1. **New Content & Enums (Units, Items, Liquids, Sensor/Control Properties, Teams)**:
   - Update `mlog/extract_registry.py` / `mlog/mlog_registry.py` (and `mlog/extract_content.py` for `mlog.content`).
2. **New Opcodes or Instruction Syntax**:
   - Add the definition to the Single Source of Truth: `mlog/metadata.py` (mirrored in `src/metadata.py`).
   - Regenerate all 7 IDE typing stubs:

     ```bash
     python3 -m mlog.metadata
     ```

   - Update the Compiler (AST $\to$ IR lowering): `mlog/compiler.py` (and `src/compiler.py`).
   - Update the Decompiler (IR $\to$ Python structured recovery): `mlog/decompiler/` (and `src/decompiler/`).
3. **Add Validation & Regression Tests**:
   - Add unit tests, round-trip tests, and engine execution assertions in `tests/`. See [ADR-006](adr/0006-mindustry-baseline-policy.md) for the mandatory baseline-promotion checklist before changing `MINDUSTRY_VERSION`.

### Step 5: Run the Full Test Suite

Execute the entire test suite to guarantee 100% compatibility:

```bash
python3 -m unittest discover -s tests -p "test_*.py"
```

---

## 3. Quick Commands

For routine Mindustry releases that **do not alter logic syntax or opcodes** (e.g., balance tweaks, graphics, sound, gameplay bug fixes):

```bash
# 1. Update Mindustry & build core classes
cd ../Mindustry && git pull origin master && ./gradlew :core:classes

# 2. Rebuild harness & verify full mlog-py test suite
cd ../mlog-py && python3 tools/build_harness.py --test && python3 -m unittest discover -s tests -p "test_*.py"
```

If all tests pass (`OK`), `mlog-py` is verified to be fully compatible with the new upstream version without requiring code changes.

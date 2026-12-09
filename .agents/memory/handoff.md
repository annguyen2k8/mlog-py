# Task handoff

- **Updated**: 2026-12-09
- **Agent**: Antigravity / Gemini 4 Hydrogen (Medium)
- **Status**: done
- **Goal**: Design and implement a typed, authoritative Mindustry v160.7 static Content API (`mlog.content`) for discovering, inspecting, filtering, and relating Items, Blocks, Units, Liquids, Status Effects, Sectors, Planets, Weathers, Teams, Unit Commands, and Unit Stances, with `.pyi` stubs, tests, and examples.

## Done

- Built authoritative Mindustry v160.7 content extractor (`mlog/extract_content.py`, synced to `src/extract_content.py`) parsing `../Mindustry` (`v160.7` tag `17012d61d`):
  - `core/assets/logicids.dat` (exact `logic_id` mapping: 262 blocks, 56 units, 20 items, 11 liquids).
  - `core/assets/bundles/bundle.properties` (localized names and descriptions).
  - `content/*.java` (`Items.java`, `Liquids.java`, `Blocks.java`, `UnitTypes.java`, `StatusEffects.java`, `SectorPresets.java`, `Planets.java`, `Weathers.java`, `SerpuloTechTree.java`, `ErekirTechTree.java`), `game/Team.java`, `ai/UnitCommand.java`, `ai/UnitStance.java`, and generated `EntityMapping.java` (for naval unit classification).
  - Generated `mlog/content/data.py` (synced to `src/content/data.py`).
- Implemented `mlog/content/` package (synced to `src/content/`):
  - `models.py`: `ContentType`, `BlockCategory` (including `UTILITY = "effect"` alias), `UnitCategory` (`GROUND`, `AIR`, `NAVAL`), `ItemStack`, `ContentDef`, `ItemDef`, `LiquidDef`, `BlockDef`, `UnitDef`, `StatusEffectDef`, `SectorDef`, `PlanetDef`, `WeatherDef`, `TeamDef`, `UnitCommandDef`, `UnitStanceDef`.
  - `registry.py`: `UnknownContentError`, `ContentCollection[T]`, `BlockCollection`, `UnitCollection`, `ContentDatabase`, singleton `content`, lookup (`get`, `require`, `by_token`, `by_logic_id`), filtering/grouping (`filter`, `search`, `by_planet`, `group_by`), and relationship discovery (`blocks_using_item`, `requirements_for`, `status_for_liquid`, `liquids_causing_status`, `status_for_weather`, `status_opposites`, `status_affinities`, `sectors_on_planet`, `planet_of_sector`, `tech_parent`, `tech_children`).
  - `__init__.py`: Re-exports `content`, models, enums, collections, and helper functions.
- Integrated with `mlog/__init__.py` (`from . import content`), `src/__init__.py` (`"content"`, `"extract_content"`), and `mlog/metadata.py` (synced to `src/metadata.py`):
  - Added `"content"` to `MLOG_EXPORTS` and `generate_pyi()`.
  - Added `generate_content_pyi()` to `mlog/metadata.py` and updated `python -m mlog.metadata` to generate `mlog/content/__init__.pyi` and `src/content/__init__.pyi`.
- Added `tests/test_content_api.py` (11 tests), updated `tests/test_imports_and_stub.py` to check `mlog/content/__init__.pyi` sync, added runnable example `examples/content_discovery.py`, and updated `README.md` and `examples/README.md`.

## Next

- none

## Blocked

- none

## Verification

- `python -m mlog.extract_content`: generated `mlog/content/data.py` and `src/content/data.py` (22 items, 11 liquids, 423 blocks [262 non-hidden], 62 units [56 playable: 26 ground, 20 air, 10 naval], 23 status effects, 46 sectors, 7 planets, 6 weathers, 7 teams, 10 unit commands, 8 unit stances).
- `python -m mlog.metadata`: regenerated `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`.
- `python -m mypy --no-native-parser --follow-imports=silent mlog/content/`: 0 issues in 4 source files.
- `PYTHONPATH=. python examples/content_discovery.py` and `mypy --no-native-parser --follow-imports=silent examples/content_discovery.py`: exited 0, 0 issues.
- `python -m unittest tests.test_content_api tests.test_imports_and_stub tests.test_packaging_and_wheel -v`: 39 tests, OK (including `mypy` type checks, wheel `.pyi` packaging, and Pyright clean-wheel verification).
- `python run_tests.py --all`: Ran 1700 | Passed 1455 | Skipped 243 (JVM/Arc jars unavailable on Termux) | Failures 1 | Errors 1 (both pre-existing: `test_p5_remediation.test_crit03_loop_instruction_preservation_base_manager` hardcoded Windows path and `test_decompiler_control_flow_realworld.test_real_files_roundtrip_coverage`; 0 regressions).

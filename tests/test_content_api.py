"""Tests for the Mindustry v160.7 static Content API (mlog.content)."""

import os
import struct
import subprocess
import sys
import tempfile
import unittest

from mlog import content
from mlog.content import (
    MINDUSTRY_VERSION,
    BlockCategory,
    BlockDef,
    ContentType,
    ItemDef,
    LiquidDef,
    PlanetDef,
    SectorDef,
    StatusEffectDef,
    TeamDef,
    UnitCategory,
    UnknownContentError,
    WeatherDef,
    blocks,
    by_logic_id,
    by_token,
    get,
    items,
    liquids,
    planets,
    require,
    search,
    sectors,
    status_effects,
    teams,
    unit_commands,
    unit_stances,
    units,
    weathers,
)
from tests._mypy_helper import mypy_cmd


class TestContentAPI(unittest.TestCase):
    """Comprehensive tests for Mindustry content discovery, lookup, and integrity."""

    def test_public_imports_and_shim(self):
        import mlog
        import src
        import src.content as src_content

        self.assertIs(mlog.content, src.content)
        self.assertIs(content, src_content)
        self.assertEqual(content.version, "v160.7")
        self.assertEqual(MINDUSTRY_VERSION, "v160.7")

    def test_lookup_by_name_attr_token_and_id(self):
        copper = items.copper
        self.assertIsInstance(copper, ItemDef)
        self.assertEqual(copper.name, "copper")
        self.assertEqual(copper.mlog_token, "@copper")
        self.assertIs(items["copper"], copper)
        self.assertIs(items.get("copper"), copper)
        self.assertIs(items.require("copper"), copper)
        self.assertIs(items.by_token("@copper"), copper)
        self.assertIs(items.by_logic_id(copper.logic_id), copper)  # type: ignore[arg-type]
        self.assertIs(get("copper"), copper)
        self.assertIs(by_token("@copper"), copper)
        self.assertIs(by_logic_id(ContentType.ITEM, copper.logic_id), copper)  # type: ignore[arg-type]

        # Kebab-case -> snake_case attribute access
        surge = items.surge_alloy
        self.assertEqual(surge.name, "surge-alloy")
        self.assertIs(items["surge-alloy"], surge)
        self.assertIs(items["surge_alloy"], surge)
        self.assertIn("surge-alloy", items)
        self.assertIn("@surge-alloy", items)
        self.assertIn(surge, items)

    def test_unknown_content_errors(self):
        self.assertIsNone(items.get("nonexistent-item"))
        self.assertIsNone(get("nonexistent-thing"))
        self.assertIsNone(by_token("@nonexistent-token"))
        self.assertNotIn("nonexistent-item", items)

        with self.assertRaises(UnknownContentError):
            items.require("nonexistent-item")
        with self.assertRaises(KeyError):
            _ = items["nonexistent-item"]
        with self.assertRaises(UnknownContentError):
            require("nonexistent-item")
        with self.assertRaises(AttributeError):
            _ = items.nonexistent_item

    def test_block_categories_and_enumeration(self):
        # All Core Database block categories
        self.assertGreater(len(blocks.turret), 20)
        self.assertGreater(len(blocks.production), 10)
        self.assertGreater(len(blocks.distribution), 20)
        self.assertGreater(len(blocks.liquid), 15)
        self.assertGreater(len(blocks.power), 15)
        self.assertGreater(len(blocks.defense), 20)
        self.assertGreater(len(blocks.crafting), 25)
        self.assertGreater(len(blocks.units), 25)
        self.assertGreater(len(blocks.effect), 20)
        self.assertGreater(len(blocks.logic), 10)
        self.assertGreater(len(blocks.environment), 100)

        # Utility is an alias for effect (Mindustry Category.effect)
        self.assertIs(BlockCategory.UTILITY, BlockCategory.EFFECT)
        self.assertEqual(blocks.utility.names(), blocks.effect.names())

        # Spot-check representative blocks per category
        self.assertEqual(blocks.turret.duo.category, BlockCategory.TURRET)
        self.assertEqual(blocks.production.mechanical_drill.category, BlockCategory.PRODUCTION)
        self.assertEqual(blocks.distribution.conveyor.category, BlockCategory.DISTRIBUTION)
        self.assertEqual(blocks.liquid.conduit.category, BlockCategory.LIQUID)
        self.assertEqual(blocks.power.combustion_generator.category, BlockCategory.POWER)
        self.assertEqual(blocks.defense.copper_wall.category, BlockCategory.DEFENSE)
        self.assertEqual(blocks.crafting.graphite_press.category, BlockCategory.CRAFTING)
        self.assertEqual(blocks.units.ground_factory.category, BlockCategory.UNITS)
        self.assertEqual(blocks.utility.vault.category, BlockCategory.EFFECT)
        self.assertEqual(blocks.logic.micro_processor.category, BlockCategory.LOGIC)

        # Privileged world blocks
        priv_names = set(blocks.privileged().names(include_hidden=True))
        self.assertIn("world-processor", priv_names)
        self.assertTrue(blocks.world_processor.privileged)

        # Default len(blocks) matches buildable/visible blocks, include_hidden adds environment
        self.assertEqual(len(list(blocks)), len(blocks))
        self.assertGreater(len(blocks.all(include_hidden=True)), len(blocks))

    def test_unit_categories_and_enumeration(self):
        self.assertEqual(len(units), 56)
        self.assertEqual(len(units.ground), 26)
        self.assertEqual(len(units.air), 20)
        self.assertEqual(len(units.naval), 10)
        self.assertGreater(len(units.internal), 0)

        self.assertTrue(units.ground.dagger.is_ground)
        self.assertTrue(units.air.flare.is_air)
        self.assertTrue(units.naval.risso.is_naval)
        self.assertEqual(units.naval.risso.category, UnitCategory.NAVAL)
        self.assertEqual(units.air.flare.mlog_token, "@flare")

    def test_liquids_statuses_sectors_planets_weathers_teams(self):
        # Liquids include neoplasm (CellLiquid in Mindustry v8)
        self.assertEqual(len(liquids), 11)
        self.assertIn("neoplasm", liquids)
        self.assertIsInstance(liquids.water, LiquidDef)
        self.assertTrue(liquids.ozone.is_gas)

        # Status effects
        self.assertEqual(len(status_effects), 23)
        self.assertIsInstance(status_effects.burning, StatusEffectDef)
        self.assertEqual(status_effects.burning.mlog_token, "@status-burning")
        self.assertIs(by_token("@status-burning"), status_effects.burning)

        # Sectors & Planets
        self.assertGreater(len(sectors), 40)
        self.assertIsInstance(sectors.ground_zero, SectorDef)
        self.assertEqual(sectors.ground_zero.planet, "serpulo")
        self.assertIsInstance(planets.serpulo, PlanetDef)
        self.assertIsInstance(planets.erekir, PlanetDef)

        # Weathers & Teams & UnitCommands & UnitStances
        self.assertEqual(len(weathers), 6)
        self.assertIsInstance(weathers.rain, WeatherDef)
        self.assertEqual(len(teams), 7)
        self.assertIsInstance(teams.sharded, TeamDef)
        self.assertGreater(len(unit_commands), 5)
        self.assertGreater(len(unit_stances), 5)

    def test_filtering_grouping_and_search(self):
        serpulo_items = items.by_planet("serpulo")
        self.assertIn("copper", serpulo_items)
        self.assertNotIn("beryllium", serpulo_items)

        erekir_items = items.by_planet("erekir")
        self.assertIn("beryllium", erekir_items)

        grouped = units.group_by(lambda u: u.category)
        self.assertEqual(len(grouped[UnitCategory.NAVAL]), 10)

        hits = search("processor", ContentType.BLOCK)
        self.assertTrue(any(b.name == "micro-processor" for b in hits))
        self.assertTrue(all(isinstance(b, BlockDef) for b in hits))

    def test_relationships(self):
        # Block requirements -> Items
        duo_reqs = content.requirements_for("duo")
        self.assertEqual(duo_reqs, ((items.copper, 35),))

        surge_blocks = content.blocks_using_item(items.surge_alloy)
        self.assertTrue(any(b.name == "surge-wall" for b in surge_blocks))

        # Liquid -> StatusEffect
        self.assertIs(content.status_for_liquid("cryofluid"), status_effects.freezing)
        self.assertEqual(content.liquids_causing_status("freezing"), (liquids.cryofluid,))

        # Weather -> StatusEffect
        self.assertIs(content.status_for_weather("rain"), status_effects.wet)

        # Status opposites & affinities
        self.assertIn(status_effects.wet, content.status_opposites("burning"))
        self.assertIn(status_effects.tarred, content.status_affinities("burning"))

        # Planet <-> Sector
        self.assertIs(content.planet_of_sector("groundZero"), planets.serpulo)
        serpulo_sectors = content.sectors_on_planet("serpulo")
        self.assertIn(sectors.ground_zero, serpulo_sectors)

        # Tech tree
        self.assertIn(blocks.scatter, content.tech_children("duo"))
        self.assertIs(content.tech_parent("scatter"), blocks.duo)

    def test_sand_item_vs_block_token_disambiguation(self):
        # @sand resolves to ItemDef; sand floor block is named 'sand-floor' in v8
        self.assertEqual(items.sand.mlog_token, "@sand")
        self.assertEqual(blocks.sand_floor.mlog_token, "@sand-floor")
        self.assertIs(by_token("@sand"), items.sand)
        self.assertIs(content.get("sand"), items.sand)

    def test_logicids_dat_integrity_if_present(self):
        logicids_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "Mindustry", "core", "assets", "logicids.dat")
        )
        if not os.path.isfile(logicids_path):
            self.skipTest("Sibling Mindustry checkout not present")

        with open(logicids_path, "rb") as f:
            expected = {}
            for ctype in (ContentType.BLOCK, ContentType.UNIT, ContentType.ITEM, ContentType.LIQUID):
                amount = struct.unpack(">h", f.read(2))[0]
                expected[ctype] = [
                    f.read(struct.unpack(">H", f.read(2))[0]).decode("utf-8")
                    for _ in range(amount)
                ]

        for ctype, names in expected.items():
            for idx, name in enumerate(names):
                obj = by_logic_id(ctype, idx)
                self.assertIsNotNone(obj, f"Missing {ctype.value} logic_id={idx} ({name})")
                self.assertEqual(obj.name, name)  # type: ignore[union-attr]

    def test_mypy_typecheck_content_api(self):
        try:
            import mypy  # noqa: F401
        except ImportError:
            self.skipTest("mypy not installed")

        sample = (
            "from mlog import content\n"
            "from mlog.content import BlockDef, ItemDef, UnitDef, items, blocks, units\n"
            "c: ItemDef = content.items.copper\n"
            "c2: ItemDef = items.copper\n"
            "d: BlockDef = content.blocks.turret.duo\n"
            "d2: BlockDef = blocks.logic.micro_processor\n"
            "f: UnitDef = content.units.air.flare\n"
            "r: UnitDef = units.naval.risso\n"
            "assert c.mlog_token == '@copper'\n"
            "assert d.is_turret and f.is_air and r.is_naval\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tmp:
            tmp.write(sample)
            tmp_path = tmp.name

        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            res = subprocess.run(
                [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", tmp_path],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        finally:
            os.unlink(tmp_path)


if __name__ == "__main__":
    unittest.main()

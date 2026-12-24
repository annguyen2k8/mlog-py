"""Tests for content-aware DSL integration between mlog.content and mlog."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import CompileError, compile_py, decompile
from tests._mypy_helper import mypy_cmd


class TestContentDSLIntegration(unittest.TestCase):
    """Verify content-aware DSL compilation, validation, roundtrips, and typing."""

    def test_standard_content_aware_dsl_operations(self) -> None:
        source = """
from mlog import (
    sensor, ubind, ucontrol, ulocate, control, lookup, print,
    SensorProperty, TileLayer, LookupType,
)
from mlog.content import content, items, blocks, units, liquids, status_effects

core_copper = sensor("core1", content.items.copper)
tank_water = sensor("tank1", liquids.water)
is_burning = sensor("unit1", status_effects.burning)
item0 = lookup.item(content.items.copper.logic_id)
block_by_id = lookup(LookupType.BLOCK, blocks.copper_wall.logic_id)

ubind(units.flare)
ore_x, ore_y, found = ulocate.ore(items.copper)
if found:
    ucontrol.item_take("core1", items.copper, 10)
    ucontrol.build(ore_x, ore_y, blocks.conveyor, 0, 0)

control.config("sorter1", content.items.silicon)
if item0 == content.items.copper:
    print(content.items.copper.name)
"""
        res = compile_py(source)
        self.assertIn("sensor core_copper core1 @copper", res.mlog)
        self.assertIn("sensor tank_water tank1 @water", res.mlog)
        self.assertIn("sensor is_burning unit1 @status-burning", res.mlog)
        self.assertIn(f"lookup item item0 {0}", res.mlog)
        self.assertIn("ubind @flare", res.mlog)
        self.assertIn("ulocate ore core true @copper", res.mlog)
        self.assertIn("ucontrol itemTake core1 @copper 10 0 0", res.mlog)
        self.assertIn("ucontrol build ore_x ore_y @conveyor 0 0", res.mlog)
        self.assertIn("control config sorter1 @silicon 0 0 0", res.mlog)
        self.assertIn('print "copper"', res.mlog)

    def test_world_processor_content_aware_operations(self) -> None:
        source = """
from mlog import (
    getblock, setblock, spawn, bullet, status, explosion, fetch, query,
    weathersense, weatherset, setprop, setrule,
    TileLayer, QueryType, LogicRules,
)
from mlog.content import content, blocks, units, teams, status_effects, weathers, items

setblock(TileLayer.BLOCK, blocks.copper_wall, 10, 20, teams.sharded, 1)
blk = getblock(TileLayer.BLOCK, 10, 20)
if blk == blocks.copper_wall:
    u = spawn(units.dagger, 10, 20, 90, teams.crux)
    status.apply(u, status_effects.burning, 5)
    status.clear(u, content.status_effects.burning)
    explosion(teams.crux, 10, 20, 5, 50)
    b = bullet(blocks.duo, items.copper, 10, 20, 90, teams.sharded)
    c = fetch.core(teams.sharded, 0)
    uc = fetch.unit_count(teams.sharded, units.flare)
    bc = fetch.build_count(teams.sharded, blocks.core_shard)
    query.circle(QueryType.UNIT, teams.sharded, 10, 20, 30)
    raining = weathersense(weathers.rain)
    weatherset(weathers.rain, True)
    setprop(items.copper, "core1", 100)
    setrule(LogicRules.UNIT_HEALTH, 2.0, teams.sharded)
"""
        res = compile_py(source)
        self.assertIn("setblock block @copper-wall 10 20 @sharded 1", res.mlog)
        self.assertIn("getblock block blk 10 20", res.mlog)
        self.assertIn("notEqual blk @copper-wall", res.mlog)
        self.assertIn("spawn @dagger 10 20 90 @crux u 0", res.mlog)
        self.assertIn("status false @status-burning u 5", res.mlog)
        self.assertIn("status true @status-burning u 0", res.mlog)
        self.assertIn("explosion @crux 10 20 5 50 1 1 0 1", res.mlog)
        self.assertIn("bullet b @duo @copper 10 20 90 @sharded", res.mlog)
        self.assertIn("fetch core c @sharded 0 0", res.mlog)
        self.assertIn("fetch unitCount uc @sharded 0 @flare", res.mlog)
        self.assertIn("fetch buildCount bc @sharded 0 @core-shard", res.mlog)
        self.assertIn("query circle unit @sharded 10 20 30 0", res.mlog)
        self.assertIn("weathersense raining @rain", res.mlog)
        self.assertIn("weatherset @rain 1", res.mlog)
        self.assertIn("setprop @copper core1 100", res.mlog)
        self.assertIn("setrule unitHealth 2.0 @sharded 0 0 0", res.mlog)

    def test_mlog_token_and_scalar_properties_and_backward_compatibility(self) -> None:
        content_src = """
from mlog import sensor, ubind, setblock, TileLayer
from mlog.content import content

x = sensor("core1", content.items.copper.mlog_token)
ubind(content.units.flare)
setblock(TileLayer.BLOCK, content.blocks.router, 1, 2, content.teams.sharded)
sz = content.blocks.core_shard.size
"""
        legacy_src = """
from mlog import sensor, ubind, setblock, TileLayer, Items, Units, Teams

x = sensor("core1", Items.COPPER)
ubind(Units.FLARE)
setblock(TileLayer.BLOCK, "@router", 1, 2, Teams.SHARDED)
sz = 3
"""
        self.assertEqual(compile_py(content_src).mlog, compile_py(legacy_src).mlog)

    def test_invalid_content_categories_raise_compile_error(self) -> None:
        bad_programs = [
            "from mlog import ubind\nfrom mlog.content import content\nubind(content.items.copper)\n",
            "from mlog import ubind\nfrom mlog.content import content\nubind(content.sectors.ground_zero)\n",
            'from mlog import sensor\nfrom mlog.content import content\nx = sensor("core1", content.blocks.copper_wall)\n',
            "from mlog import setblock, TileLayer\nfrom mlog.content import content\nsetblock(TileLayer.BLOCK, content.items.copper, 1, 2)\n",
            "from mlog import setblock, TileLayer\nfrom mlog.content import content\nsetblock(TileLayer.BLOCK, content.blocks.copper_wall, 1, 2, content.items.copper)\n",
            'from mlog import ucontrol\nfrom mlog.content import content\nucontrol.item_take("core1", content.blocks.copper_wall, 1)\n',
            "from mlog import ucontrol\nfrom mlog.content import content\nucontrol.build(1, 2, content.items.copper, 0, 0)\n",
            "from mlog import ulocate\nfrom mlog.content import content\nx, y, f = ulocate.ore(content.blocks.copper_wall)\n",
            'from mlog import status\nfrom mlog.content import content\nstatus.apply("u", content.items.copper)\n',
            "from mlog import weathersense\nfrom mlog.content import content\nw = weathersense(content.items.copper)\n",
            "from mlog import fetch\nfrom mlog.content import content\nb = fetch.build(content.teams.sharded, 0, content.items.copper)\n",
            "from mlog import fetch\nfrom mlog.content import content\nu = fetch.unit(content.teams.sharded, 0, content.blocks.copper_wall)\n",
            "from mlog import ubind\nfrom mlog.content import content\nubind(content.units.flar)\n",
        ]
        for src in bad_programs:
            with self.subTest(src=src):
                with self.assertRaises(CompileError):
                    compile_py(src)

    def test_decompiler_roundtrip_with_content_dsl(self) -> None:
        source = """
from mlog import sensor, ubind, ucontrol, control, TileLayer, setblock
from mlog.content import content

ubind(content.units.flare)
c = sensor("core1", content.items.copper)
if c > 100:
    control.config("sorter1", content.items.copper)
setblock(TileLayer.BLOCK, content.blocks.copper_wall, 5, 6, content.teams.sharded, 0)
"""
        compiled1 = compile_py(source)
        decomp_py = decompile(compiled1.mlog)
        compiled2 = compile_py(decomp_py)
        self.assertEqual(compiled1.mlog, compiled2.mlog)

    def test_mypy_and_pyright_content_dsl_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        good_code = """
from mlog import (
    sensor, ubind, ucontrol, ulocate, setblock, spawn, status, fetch,
    weathersense, weatherset, query, TileLayer, QueryType,
)
from mlog.content import content

c = sensor("core1", content.items.copper)
w = sensor("tank1", content.liquids.water)
s = sensor("u", content.status_effects.burning)
ubind(content.units.flare)
ucontrol.item_take("core1", content.items.copper, 10)
ucontrol.build(1, 2, content.blocks.copper_wall, 0, 0)
ox, oy, found = ulocate.ore(content.items.copper)
setblock(TileLayer.BLOCK, content.blocks.copper_wall, 1, 2, content.teams.sharded)
u = spawn(content.units.dagger, 1, 2, 0, content.teams.crux)
status.apply(u, content.status_effects.burning, 5)
b = fetch.build(content.teams.sharded, 0, content.blocks.core_shard)
uc = fetch.unit_count(content.teams.sharded, content.units.flare)
query.circle(QueryType.UNIT, content.teams.sharded, 0, 0, 10)
r = weathersense(content.weathers.rain)
weatherset(content.weathers.rain, True)
"""
        bad_code = """
from mlog import ubind, sensor, setblock, TileLayer
from mlog.content import content

ubind(content.items.copper)
sensor("core1", content.blocks.copper_wall)
setblock(TileLayer.BLOCK, content.items.copper, 1, 2)
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            good_file = Path(tmpdir) / "good.py"
            bad_file = Path(tmpdir) / "bad.py"
            good_file.write_text(good_code, encoding="utf-8")
            bad_file.write_text(bad_code, encoding="utf-8")

            mypy_res = subprocess.run(
                [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", str(good_file)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

            mypy_bad = subprocess.run(
                [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", str(bad_file)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(mypy_bad.returncode, 0, "Expected mypy to reject invalid content types")

            pyright_bin = shutil.which("pyright")
            if pyright_bin:
                pyright_good = subprocess.run(
                    [pyright_bin, str(good_file)],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(pyright_good.returncode, 0, pyright_good.stdout + pyright_good.stderr)

                pyright_bad = subprocess.run(
                    [pyright_bin, str(bad_file)],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(pyright_bad.returncode, 0, "Expected pyright to reject invalid content types")


if __name__ == "__main__":
    unittest.main()

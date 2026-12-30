"""Real Mindustry v160.9 JVM runtime execution tests for ADR-007 hardware-honest typed arrays."""

from __future__ import annotations

import unittest

from mlog import compile_py
from mlog.mindustry_validator import is_mindustry_available, run_with_mindustry


class TestTypedArraysJvmExecution(unittest.TestCase):
    """Execute ADR-007 LocalArray and BlockArray in-game typed programs on real Mindustry v160.9 LExecutor."""

    def _require_jvm(self) -> None:
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.9 JVM harness not available")

    def test_jvm_local_array_all_ten_in_game_types(self) -> None:
        self._require_jvm()
        code = """
from mlog import (
    LocalArray, Item, Liquid, Block, UnitType, StatusEffect, Team, Weather,
    Building, Unit, Color, Vars, packcolor, unpackcolor, op, stop,
)
from mlog.content import items, liquids, blocks, units, status_effects, teams, weathers

a_item = LocalArray[Item](2, default=items.copper)
a_item[1] = items.titanium

a_liq = LocalArray[Liquid](1)
a_liq[0] = liquids.cryofluid

a_blk = LocalArray[Block](1)
a_blk[0] = blocks.duo

a_ut = LocalArray[UnitType](1)
a_ut[0] = units.flare

a_st = LocalArray[StatusEffect](1)
a_st[0] = status_effects.burning

a_tm = LocalArray[Team](1)
a_tm[0] = teams.sharded

a_wt = LocalArray[Weather](1)
a_wt[0] = weathers.rain

a_bld = LocalArray[Building](1)
a_bld[0] = Vars.this

a_unit = LocalArray[Unit](1)
a_unit[0] = Vars.unit

a_col = LocalArray[Color](1)
a_col[0] = packcolor(1, 0.5, 0.25, 1)

eq_item0 = op.strict_equal(a_item[0], items.copper)
eq_item1 = op.strict_equal(a_item[1], items.titanium)
eq_liq = op.strict_equal(a_liq[0], liquids.cryofluid)
eq_blk = op.strict_equal(a_blk[0], blocks.duo)
eq_ut = op.strict_equal(a_ut[0], units.flare)
eq_st = op.strict_equal(a_st[0], status_effects.burning)
eq_tm = op.strict_equal(a_tm[0], teams.sharded)
eq_wt = op.strict_equal(a_wt[0], weathers.rain)
eq_bld = op.strict_equal(a_bld[0], Vars.this)
eq_unit = op.strict_equal(a_unit[0], Vars.unit)
cr, cg, cb, ca = unpackcolor(a_col[0])
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=200)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        for key in (
            "eq_item0",
            "eq_item1",
            "eq_liq",
            "eq_blk",
            "eq_ut",
            "eq_st",
            "eq_tm",
            "eq_wt",
            "eq_bld",
            "eq_unit",
        ):
            self.assertEqual(run.vars.get(key), 1.0, f"Mismatch for {key}: vars={run.vars}")
        self.assertAlmostEqual(float(run.vars["cr"]), 1.0, places=2)
        self.assertAlmostEqual(float(run.vars["cg"]), 0.5, places=2)
        self.assertAlmostEqual(float(run.vars["cb"]), 0.25, places=2)
        self.assertAlmostEqual(float(run.vars["ca"]), 1.0, places=2)

    def test_jvm_block_array_logic_id_roundtrip_static_and_dynamic(self) -> None:
        self._require_jvm()
        code = """
from mlog import Array, BlockArray, LocalArray, Item, Liquid, Block, UnitType, op, stop
from mlog.content import items, liquids, blocks, units

# Static writes + reads
b_items = BlockArray[Item]("cell1", 4)
b_items[0] = items.copper
b_items[1] = items.titanium

# Dynamic variable write into logic_id BlockArray
dyn_src = LocalArray[Item](2)
dyn_src[0] = items.silicon
b_items[2] = dyn_src[0]

# Second array (base_offset > 0) for Liquid, Block, UnitType
b_liqs = Array[Liquid]("cell1", 2)
b_liqs[0] = liquids.water
b_liqs[1] = liquids.slag

b_blks = BlockArray[Block]("cell1", 2)
b_blks[0] = blocks.duo
idx = 1
b_blks[idx] = blocks.router

b_units = BlockArray[UnitType]("cell1", 2)
b_units[0] = units.dagger
b_units[1] = units.flare

eq_it0 = op.strict_equal(b_items[0], items.copper)
eq_it1 = op.strict_equal(b_items[1], items.titanium)
eq_it2 = op.strict_equal(b_items[2], items.silicon)
eq_lq0 = op.strict_equal(b_liqs[0], liquids.water)
eq_lq1 = op.strict_equal(b_liqs[1], liquids.slag)
eq_bl0 = op.strict_equal(b_blks[0], blocks.duo)
eq_bl1 = op.strict_equal(b_blks[idx], blocks.router)
eq_ut0 = op.strict_equal(b_units[0], units.dagger)
eq_ut1 = op.strict_equal(b_units[1], units.flare)
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=300)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        for key in (
            "eq_it0",
            "eq_it1",
            "eq_it2",
            "eq_lq0",
            "eq_lq1",
            "eq_bl0",
            "eq_bl1",
            "eq_ut0",
            "eq_ut1",
        ):
            self.assertEqual(run.vars.get(key), 1.0, f"Mismatch for {key}: vars={run.vars}")

        # Hardware honesty: cell1 holds numeric 0-based logic_id doubles, NOT raw Java objects
        cell1 = run.memory.get("cell1", {})
        self.assertEqual(cell1.get(1), 6.0)   # titanium logic_id = 6
        self.assertEqual(cell1.get(2), 9.0)   # silicon logic_id = 9
        self.assertEqual(cell1.get(6), 96.0)  # duo logic_id = 96

    def test_jvm_block_array_fill_and_color_roundtrip(self) -> None:
        self._require_jvm()
        code = """
from mlog import BlockArray, LocalArray, Item, Color, packcolor, unpackcolor, op, stop
from mlog.content import items

# Static small fill + dynamic large fill
small_it = BlockArray[Item]("cell1", 3)
small_it.fill(items.lead)

src = LocalArray[Item](1, default=items.graphite)
large_it = BlockArray[Item]("cell1", 6)
large_it.fill(src[0])

# Packed 64-bit RGBA Color persistence on BlockArray
palette = BlockArray[Color]("cell1", 2)
palette[0] = packcolor(0.25, 0.75, 1, 0.5)
loaded = palette[0]
r, g, b, a = unpackcolor(loaded)

eq_s0 = op.strict_equal(small_it[0], items.lead)
eq_s2 = op.strict_equal(small_it[2], items.lead)
eq_l0 = op.strict_equal(large_it[0], items.graphite)
eq_l5 = op.strict_equal(large_it[5], items.graphite)
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=300)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        for key in ("eq_s0", "eq_s2", "eq_l0", "eq_l5"):
            self.assertEqual(run.vars.get(key), 1.0, f"Mismatch for {key}: vars={run.vars}")
        self.assertAlmostEqual(float(run.vars["r"]), 0.25, places=2)
        self.assertAlmostEqual(float(run.vars["g"]), 0.75, places=2)
        self.assertAlmostEqual(float(run.vars["b"]), 1.0, places=2)
        self.assertAlmostEqual(float(run.vars["a"]), 0.5, places=2)


if __name__ == "__main__":
    unittest.main()

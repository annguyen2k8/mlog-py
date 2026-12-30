"""Comprehensive unit and typing tests for ADR-007 hardware-honest in-game typed arrays."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import mlog
import mlog.beta
from mlog import (
    Array,
    Block,
    BlockArray,
    Building,
    Color,
    Item,
    Liquid,
    LocalArray,
    StatusEffect,
    Team,
    Unit,
    UnitType,
    Weather,
    compile_py,
)
from mlog.errors import CompileError
from mlog.validator import MlogValidator
from tests._mypy_helper import mypy_cmd


class TestTopLevelPromotionAndBetaAlias(unittest.TestCase):
    """Verify ADR-007 promotion of LocalArray, BlockArray, Array, and type tokens to top-level mlog."""

    def test_beta_is_exact_compatibility_alias(self) -> None:
        self.assertIs(mlog.Array, mlog.beta.Array)
        self.assertIs(mlog.LocalArray, mlog.beta.LocalArray)
        self.assertIs(mlog.BlockArray, mlog.beta.BlockArray)

    def test_runtime_array_dispatch_and_hierarchy(self) -> None:
        loc = Array[Item](4)
        self.assertIsInstance(loc, LocalArray)
        self.assertIsInstance(loc, Array)
        self.assertEqual(loc.dtype, Item)

        blk = Array[Item]("cell1", 8)
        self.assertIsInstance(blk, BlockArray)
        self.assertIsInstance(blk, Array)
        self.assertEqual(blk.dtype, Item)

        loc_direct = LocalArray[Unit](3)
        self.assertIsInstance(loc_direct, LocalArray)
        self.assertEqual(loc_direct.dtype, Unit)

        blk_direct = BlockArray[Color]("bank1", 16)
        self.assertIsInstance(blk_direct, BlockArray)
        self.assertEqual(blk_direct.dtype, Color)

    def test_type_tokens_are_non_instantiable(self) -> None:
        for tok in (Item, Liquid, Block, UnitType, StatusEffect, Team, Weather, Building, Unit, Color):
            with self.subTest(token=tok.__name__), self.assertRaises(TypeError):
                tok()

    def test_top_level_imports_compile_cleanly(self) -> None:
        code = """
from mlog import (
    Array, LocalArray, BlockArray,
    Item, Liquid, Block, UnitType, StatusEffect, Team, Weather,
    Building, Unit, Color,
    packcolor, Vars,
)
from mlog.content import items, liquids, blocks, units, status_effects, teams, weathers

a_local = Array[Item](2, default=items.copper)
a_block = Array[Item]("cell1", 4)
a_block[0] = items.lead
b_local = LocalArray[Unit](2, default=Vars.unit)
b_block = BlockArray[Color]("cell1", 4)
b_block[0] = packcolor(1, 0.5, 0.25, 1)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set a_local_0 @copper", res.mlog)
        self.assertIn("set a_local_1 @copper", res.mlog)
        self.assertIn("write 1 cell1 0", res.mlog)
        self.assertIn("set b_local_0 @unit", res.mlog)
        self.assertIn("packcolor", res.mlog)


class TestLocalArrayInGameTypes(unittest.TestCase):
    """Verify LocalArray[T] supports all 10 in-game types with zero runtime overhead and strict checking."""

    def test_all_ten_in_game_types_compile_zero_overhead(self) -> None:
        code = """
from mlog import (
    LocalArray, Item, Liquid, Block, UnitType, StatusEffect, Team, Weather,
    Building, Unit, Color, Vars, packcolor, getlink,
)
from mlog.content import items, liquids, blocks, units, status_effects, teams, weathers

it = LocalArray[Item](2)
it[0] = items.copper
it[1] = null

lq = LocalArray[Liquid](1)
lq[0] = liquids.water

bl = LocalArray[Block](1)
bl[0] = blocks.duo

ut = LocalArray[UnitType](1)
ut[0] = units.dagger

st = LocalArray[StatusEffect](1)
st[0] = status_effects.burning

tm = LocalArray[Team](1)
tm[0] = teams.sharded

wt = LocalArray[Weather](1)
wt[0] = weathers.rain

bd = LocalArray[Building](2)
bd[0] = Vars.this
bd[1] = getlink(0)

un = LocalArray[Unit](1)
un[0] = Vars.unit

cl = LocalArray[Color](1)
cl[0] = packcolor(1, 0, 0.5, 1)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set it_0 @copper", res.mlog)
        self.assertIn("set it_1 null", res.mlog)
        self.assertIn("set lq_0 @water", res.mlog)
        self.assertIn("set bl_0 @duo", res.mlog)
        self.assertIn("set ut_0 @dagger", res.mlog)
        self.assertIn("set st_0 @status-burning", res.mlog)
        self.assertIn("set tm_0 @sharded", res.mlog)
        self.assertIn("set wt_0 @rain", res.mlog)
        self.assertIn("set bd_0 @this", res.mlog)
        self.assertIn("getlink bd_1 0", res.mlog)
        self.assertIn("set un_0 @unit", res.mlog)
        self.assertIn("packcolor cl_0 1 0 0.5 1", res.mlog)
        self.assertNotIn("read ", res.mlog)
        self.assertNotIn("write ", res.mlog)

    def test_string_dtype_and_qualified_type_tokens(self) -> None:
        code = """
import mlog
from mlog import LocalArray
from mlog.content import items, units, status_effects

a = LocalArray(2, dtype="item")
a[0] = items.silicon
b = LocalArray(2, dtype="unittype")
b[0] = units.flare
c = LocalArray(2, dtype="status")
c[0] = status_effects.freezing
d = mlog.LocalArray[mlog.Item](2)
d[0] = items.graphite
e = LocalArray(2, dtype=mlog.UnitType)
e[0] = units.mono
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set a_0 @silicon", res.mlog)
        self.assertIn("set b_0 @flare", res.mlog)
        self.assertIn("set c_0 @status-freezing", res.mlog)
        self.assertIn("set d_0 @graphite", res.mlog)
        self.assertIn("set e_0 @mono", res.mlog)

    def test_compile_time_type_mismatches_rejected(self) -> None:
        bad_cases = [
            (
                "item_gets_unit_type",
                "from mlog import LocalArray, Item\nfrom mlog.content import units\na = LocalArray[Item](2)\na[0] = units.dagger\n",
                "cannot store value of type 'UnitType'",
            ),
            (
                "item_default_gets_unit_type",
                "from mlog import LocalArray, Item\nfrom mlog.content import units\na = LocalArray[Item](2, default=units.dagger)\n",
                "cannot store value of type 'UnitType'",
            ),
            (
                "item_fill_gets_liquid",
                "from mlog import LocalArray, Item\nfrom mlog.content import liquids\na = LocalArray[Item](2)\na.fill(liquids.water)\n",
                "cannot store value of type 'Liquid'",
            ),
            (
                "unit_gets_unit_type_hint",
                "from mlog import LocalArray, Unit\nfrom mlog.content import units\na = LocalArray[Unit](2)\na[0] = units.dagger\n",
                "use UnitType for unit type references",
            ),
            (
                "building_gets_block_hint",
                "from mlog import LocalArray, Building\nfrom mlog.content import blocks\na = LocalArray[Building](2)\na[0] = blocks.duo\n",
                "use Block for block type references",
            ),
            (
                "unit_gets_building_var",
                "from mlog import LocalArray, Unit, Vars\na = LocalArray[Unit](2)\na[0] = Vars.this\n",
                "cannot store value of type 'Building'",
            ),
            (
                "item_gets_int_literal",
                "from mlog import LocalArray, Item\na = LocalArray[Item](2)\na[0] = 42\n",
                "cannot store integer literal",
            ),
            (
                "color_gets_item",
                "from mlog import LocalArray, Color\nfrom mlog.content import items\na = LocalArray[Color](2)\na[0] = items.copper\n",
                "only stores packed RGBA colors",
            ),
            (
                "cross_array_mismatch",
                "from mlog import LocalArray, Item, UnitType\na = LocalArray[Item](2)\nb = LocalArray[UnitType](2)\na[0] = b[0]\n",
                "cannot store value of type 'UnitType'",
            ),
            (
                "aug_assign_on_item_rejected",
                "from mlog import LocalArray, Item\na = LocalArray[Item](2)\na[0] += 1\n",
                "unsupported augmented assignment operator '+=' for LocalArray of type 'item'",
            ),
        ]
        for label, code, expected_msg in bad_cases:
            with self.subTest(case=label), self.assertRaises(CompileError) as ctx:
                compile_py(code)
            self.assertIn(expected_msg, str(ctx.exception))


class TestBlockArrayHardwareHonestSemantics(unittest.TestCase):
    """Verify BlockArray[T] logic_id encode/decode, Color double storage, and live-ref rejection."""

    def test_logic_id_static_writes_and_reads(self) -> None:
        code = """
from mlog import BlockArray, Item, Liquid, Block, UnitType, Items, raw
from mlog.content import items, liquids, blocks, units

it = BlockArray[Item]("cell1", 4)
it[0] = items.copper
it[1] = Items.LEAD
it[2] = raw("@titanium")
x_it = it[0]

lq = BlockArray[Liquid]("cell1", 2)
lq[0] = liquids.water
x_lq = lq[0]

bl = BlockArray[Block]("cell1", 2)
bl[0] = blocks.duo
x_bl = bl[0]

ut = BlockArray[UnitType]("cell1", 2)
ut[0] = units.dagger
x_ut = ut[0]
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        # Static writes emit direct logic_id constants (0 sensor overhead)
        self.assertIn("write 0 cell1 0", res.mlog)
        self.assertIn("write 1 cell1 1", res.mlog)
        self.assertIn("write 6 cell1 2", res.mlog)
        self.assertIn("write 0 cell1 4", res.mlog)
        self.assertIn("write 96 cell1 6", res.mlog)
        self.assertIn("write 0 cell1 8", res.mlog)
        self.assertNotIn("sensor ", res.mlog)
        # Reads emit read + lookup <cat>
        self.assertIn("lookup item x_it ", res.mlog)
        self.assertIn("lookup liquid x_lq ", res.mlog)
        self.assertIn("lookup block x_bl ", res.mlog)
        self.assertIn("lookup unit x_ut ", res.mlog)

    def test_logic_id_dynamic_write_and_dynamic_index(self) -> None:
        code = """
from mlog import BlockArray, Item
arr = BlockArray[Item]("cell1", 8)
i = 3
arr[i] = dyn_item
out = arr[i]
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("sensor __tmp0 dyn_item @id", res.mlog)
        self.assertIn("write __tmp0 cell1 i", res.mlog)
        self.assertIn("read __tmp1 cell1 i", res.mlog)
        self.assertIn("lookup item out __tmp1", res.mlog)

    def test_logic_id_fill_static_and_dynamic(self) -> None:
        code = """
from mlog import BlockArray, Item
from mlog.content import items
small = BlockArray[Item]("cell1", 3)
small.fill(items.lead)
large = BlockArray[Item]("cell1", 6)
large.fill(dyn_item)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("write 1 cell1 0", res.mlog)
        self.assertIn("write 1 cell1 1", res.mlog)
        self.assertIn("write 1 cell1 2", res.mlog)
        # sensor @id computed ONCE before loop for dynamic fill
        self.assertEqual(res.mlog.count("sensor "), 1)
        self.assertIn("sensor __tmp0 dyn_item @id", res.mlog)

    def test_color_block_array_direct_double_storage(self) -> None:
        code = """
from mlog import BlockArray, Color, packcolor, unpackcolor
palette = BlockArray[Color]("cell1", 4)
palette[0] = packcolor(1, 0.5, 0.25, 1)
c = palette[0]
r, g, b, a = unpackcolor(c)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("packcolor __tmp0 1 0.5 0.25 1", res.mlog)
        self.assertIn("write __tmp0 cell1 0", res.mlog)
        self.assertIn("read c cell1 0", res.mlog)
        self.assertIn("unpackcolor r g b a c", res.mlog)
        self.assertNotIn("lookup ", res.mlog)

    def test_reject_content_without_logic_id_on_block_array(self) -> None:
        cases = [
            ("blocks.air", "from mlog import BlockArray, Block\nfrom mlog.content import blocks\na = BlockArray[Block]('cell1', 4)\na[0] = blocks.air\n"),
            ("items.fissile_matter", "from mlog import BlockArray, Item\nfrom mlog.content import items\na = BlockArray[Item]('cell1', 4)\na[0] = items.fissile_matter\n"),
            ("units.assembly_drone", "from mlog import BlockArray, UnitType\nfrom mlog.content import units\na = BlockArray[UnitType]('cell1', 4)\na[0] = units.assembly_drone\n"),
        ]
        for label, code in cases:
            with self.subTest(content=label), self.assertRaises(CompileError) as ctx:
                compile_py(code)
            self.assertIn("has no Mindustry logic_id", str(ctx.exception))
            self.assertIn("LocalArray[", str(ctx.exception))

    def test_reject_non_storable_types_on_block_array(self) -> None:
        cases = [
            ("Unit", "from mlog import BlockArray, Unit\na = BlockArray[Unit]('cell1', 4)\n", "LocalArray[Unit]"),
            ("Building", "from mlog import BlockArray, Building\na = BlockArray[Building]('cell1', 4)\n", "LocalArray[Building]"),
            ("str", "from mlog import BlockArray\na = BlockArray[str]('cell1', 4)\n", "LocalArray[str]"),
            ("StatusEffect", "from mlog import BlockArray, StatusEffect\na = BlockArray[StatusEffect]('cell1', 4)\n", "LocalArray[StatusEffect]"),
            ("Team", "from mlog import BlockArray, Team\na = BlockArray[Team]('cell1', 4)\n", "LocalArray[Team]"),
            ("Weather", "from mlog import BlockArray, Weather\na = BlockArray[Weather]('cell1', 4)\n", "LocalArray[Weather]"),
            ("Array_Unit", "from mlog import Array, Unit\na = Array[Unit]('cell1', 4)\n", "LocalArray[Unit]"),
            ("Array_str", "from mlog import Array\na = Array('cell1', 4, dtype=str)\n", "LocalArray[str]"),
        ]
        for label, code, expected_hint in cases:
            with self.subTest(dtype=label), self.assertRaises(CompileError) as ctx:
                compile_py(code)
            self.assertIn(expected_hint, str(ctx.exception))

    def test_reject_null_on_logic_id_block_array(self) -> None:
        code = """
from mlog import BlockArray, Item
a = BlockArray[Item]("cell1", 4)
a[0] = null
"""
        with self.assertRaises(CompileError) as ctx:
            compile_py(code)
        self.assertIn("cannot store null", str(ctx.exception))
        self.assertIn("LocalArray[Item]", str(ctx.exception))


class TestTypedArraysMypyStubVerification(unittest.TestCase):
    """Verify mypy accepts promoted Array/LocalArray/BlockArray, beta alias, and all 10 in-game types."""

    def test_mypy_accepts_promoted_arrays_and_in_game_types(self) -> None:
        mypy_bin = shutil.which("mypy")
        if not mypy_bin:
            self.skipTest("mypy is not installed")

        repo_root = str(Path(__file__).resolve().parent.parent)
        sample = """\
from typing import Any
from mlog import (
    Array,
    Block,
    BlockArray,
    Building,
    Color,
    Item,
    Liquid,
    LocalArray,
    StatusEffect,
    Team,
    Unit,
    UnitType,
    Weather,
)
from mlog.beta import Array as BetaArray, BlockArray as BetaBlockArray, LocalArray as BetaLocalArray

a_item: LocalArray[Item] = Array[Item](4)
b_item: BlockArray[Item] = Array[Item]("cell1", 8)
a_liq: LocalArray[Liquid] = LocalArray[Liquid](2)
b_liq: BlockArray[Liquid] = BlockArray[Liquid]("cell1", 2)
a_blk: LocalArray[Block] = Array[Block](2)
b_blk: BlockArray[Block] = Array[Block]("cell1", 2)
a_ut: LocalArray[UnitType] = Array[UnitType](2)
b_ut: BlockArray[UnitType] = Array[UnitType]("cell1", 2)
a_st: LocalArray[StatusEffect] = Array[StatusEffect](2)
a_tm: LocalArray[Team] = Array[Team](2)
a_wt: LocalArray[Weather] = Array[Weather](2)
a_bd: LocalArray[Building] = Array[Building](2)
a_un: LocalArray[Unit] = Array[Unit](2)
a_cl: LocalArray[Color] = Array[Color](2)
b_cl: BlockArray[Color] = Array[Color]("cell1", 2)

# Top-level and mlog.beta share identical types
cross_loc: LocalArray[Item] = BetaArray[Item](2)
cross_blk: BlockArray[Item] = BetaArray[Item]("cell1", 4)
cross_loc2: BetaLocalArray[int] = LocalArray[int](2)
cross_blk2: BetaBlockArray[float] = BlockArray[float]("cell1", 4)
legacy_compat: Array = Array("cell1", 10)
"""
        with tempfile.TemporaryDirectory(prefix="mlog_typed_arrays_mypy_") as tmpdir:
            test_py = os.path.join(tmpdir, "check_typed_arrays.py")
            with open(test_py, "w", encoding="utf-8") as f:
                f.write(sample)
            env = os.environ.copy()
            env["PYTHONPATH"] = repo_root
            proc = subprocess.run(
                [*mypy_cmd(mypy_bin), "--follow-imports=silent", test_py],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"mypy typed arrays stub check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )


if __name__ == "__main__":
    unittest.main()

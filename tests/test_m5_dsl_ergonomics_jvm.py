"""Real Mindustry v160.9 JVM execution tests for v0.13.0 M5 DSL ergonomics."""

from __future__ import annotations

import unittest

from mlog import compile_py
from mlog.mindustry_validator import is_mindustry_available, run_with_mindustry


class TestM5DslErgonomicsJvm(unittest.TestCase):
    """Execute M5 IntFlag, constant tuple, math built-ins, -D flags, and static_assert on real Mindustry v160.9 JVM."""

    def _require_jvm(self) -> None:
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.9 JVM harness not available")

    def test_jvm_intflag_bitmask_operations(self) -> None:
        self._require_jvm()
        code = """
from enum import IntFlag, auto
from mlog import stop

class Status(IntFlag):
    NONE = 0
    POWER = auto()
    WATER = auto()
    CRYO = auto()
    READY = POWER | WATER

state = Status.NONE
state |= Status.POWER
state |= Status.CRYO
has_power = (state & Status.POWER) != 0
has_water = (state & Status.WATER) != 0
state ^= Status.WATER
state &= ~Status.POWER
ready_mask = Status.READY
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=100)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        self.assertEqual(run.vars.get("has_power"), 1.0)
        self.assertEqual(run.vars.get("has_water"), 0.0)
        # state started 0 -> |1 (=1) -> |4 (=5) -> ^2 (=7) -> &~1 (=6)
        self.assertEqual(run.vars.get("state"), 6.0)
        self.assertEqual(run.vars.get("ready_mask"), 3.0)

    def test_jvm_const_tuple_unroll_break_continue_else_and_typed_arrays(self) -> None:
        self._require_jvm()
        code = """
from mlog import BlockArray, Item, op, stop
from mlog.content import items

NUMS = (10, 20, 30, 40)
acc = 0
for n in NUMS:
    if n == 20:
        continue
    if n == 40:
        break
    acc += n
else:
    acc = -999

# Loop completing normally runs else clause
sum2 = 0
for k in (1, 2, 3):
    sum2 += k
else:
    sum2 += 100

# Content tuple -> BlockArray[Item] logic_id persistence
ORES = (items.copper, items.lead, items.titanium)
store = BlockArray[Item]("cell1", 3)
for idx in (0, 1, 2):
    store[idx] = ORES[idx]

eq0 = op.strict_equal(store[0], ORES[0])
eq2 = op.strict_equal(store[2], ORES[-1])
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=200)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        # acc skips 20, breaks on 40 -> 10 + 30 = 40 (else skipped)
        self.assertEqual(run.vars.get("acc"), 40.0)
        # sum2 completes 1+2+3=6 then runs else +100 -> 106
        self.assertEqual(run.vars.get("sum2"), 106.0)
        self.assertEqual(run.vars.get("eq0"), 1.0)
        self.assertEqual(run.vars.get("eq2"), 1.0)

    def test_jvm_math_builtins_and_mindustry_degree_conventions(self) -> None:
        self._require_jvm()
        code = """
import math
from mlog import stop

neg = -12.5
r_abs = abs(neg)
r_floor = math.floor(3.7)
r_floor_neg = math.floor(-3.2)
r_ceil = math.ceil(3.2)
r_ceil_neg = math.ceil(-3.7)
r_sqrt = math.sqrt(25)
# Mindustry native degree trig conventions
r_sin90 = math.sin(90)
r_cos180 = math.cos(180)
# math.atan2(y, x) -> Mindustry op angle dest x y (degrees in [0, 360))
r_atan2_90 = math.atan2(1, 0)
r_atan2_270 = math.atan2(-1, 0)
r_hypot = math.hypot(3, 4)
r_log = math.log(math.e)
r_log2 = math.log(8, 2)
r_log10 = math.log10(1000)
stop()
"""
        res = compile_py(code)
        run = run_with_mindustry(res.mlog, max_steps=200)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        self.assertAlmostEqual(float(run.vars["r_abs"]), 12.5, places=6)
        self.assertEqual(run.vars.get("r_floor"), 3.0)
        self.assertEqual(run.vars.get("r_floor_neg"), -4.0)
        self.assertEqual(run.vars.get("r_ceil"), 4.0)
        self.assertEqual(run.vars.get("r_ceil_neg"), -3.0)
        self.assertAlmostEqual(float(run.vars["r_sqrt"]), 5.0, places=6)
        self.assertAlmostEqual(float(run.vars["r_sin90"]), 1.0, places=3)
        self.assertAlmostEqual(float(run.vars["r_cos180"]), -1.0, places=3)
        self.assertAlmostEqual(float(run.vars["r_atan2_90"]), 90.0, places=2)
        self.assertAlmostEqual(float(run.vars["r_atan2_270"]), 270.0, places=2)
        self.assertAlmostEqual(float(run.vars["r_hypot"]), 5.0, places=6)
        self.assertAlmostEqual(float(run.vars["r_log"]), 1.0, places=5)
        self.assertAlmostEqual(float(run.vars["r_log2"]), 3.0, places=5)
        self.assertAlmostEqual(float(run.vars["r_log10"]), 3.0, places=5)

    def test_jvm_defines_dead_branch_pruning_and_static_assert(self) -> None:
        self._require_jvm()
        code = """
from mlog import static_assert, stop

DEBUG = False
static_assert(SCALE == 4, "expected SCALE == 4")
out = 10 * SCALE
if DEBUG:
    out += 999
stop()
"""
        res = compile_py(code, defines={"DEBUG": False, "SCALE": 4})
        self.assertNotIn("999", res.mlog)
        self.assertNotIn("jump", res.mlog)
        run = run_with_mindustry(res.mlog, max_steps=50)
        self.assertTrue(run.success, f"JVM execution failed: {run.message}")
        self.assertEqual(run.vars.get("out"), 40.0)


if __name__ == "__main__":
    unittest.main()

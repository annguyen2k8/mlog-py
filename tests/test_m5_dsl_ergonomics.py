"""Comprehensive unit and CLI tests for v0.13.0 M5: Lightweight Zero-Overhead DSL Ergonomics.

Covers:
1. IntFlag (`from enum import IntFlag, auto`) with powers-of-two auto() and zero-overhead
   compile-time bitwise composition (`|`, `&`, `~`, `^`).
2. Compile-time constant tuples (`ConstTable`): module/local read-only tuples, constant-folded
   indexing (including negative indices), `len(T)`, and zero-register-init unrolled `for x in T:`.
3. Python math built-ins: `abs(x)` and verified `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`,
   `cos`, `atan2`, `hypot`, `log`, `log10`) lowered directly to native Mindustry `op` instructions,
   including documented Mindustry degree conventions.
4. Compile-time flags (`-D KEY=VAL` / `--define`) with dead-branch pruning and `static_assert(cond, msg)`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import mlog
from mlog import compile_py, static_assert
from mlog.constants import parse_define_arg
from mlog.errors import CompileError
from mlog.validator import MlogValidator


class TestIntFlagErgonomics(unittest.TestCase):
    """Verify IntFlag + auto() powers of two and compile-time bitwise folding."""

    def test_intflag_auto_and_bitwise_composition_zero_overhead(self) -> None:
        code = """
from enum import IntFlag, auto

class Perm(IntFlag):
    NONE = 0
    READ = auto()
    WRITE = auto()
    EXEC = auto()
    RW = READ | WRITE
    ALL = READ | WRITE | EXEC
    NO_WRITE = ALL & ~WRITE
    FLIP = READ ^ EXEC

a = Perm.NONE
b = Perm.READ | Perm.EXEC
c = Perm.ALL & ~Perm.WRITE
d = Perm.READ ^ Perm.WRITE
e = ~Perm.READ
f = ~(Perm.READ | Perm.WRITE)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
        self.assertEqual(
            lines,
            [
                "set a 0",
                "set b 5",
                "set c 5",
                "set d 3",
                "set e -2",
                "set f -4",
            ],
        )
        self.assertNotIn("op ", res.mlog)

    def test_intflag_runtime_mask_operations(self) -> None:
        code = """
from enum import IntFlag, auto

class Flag(IntFlag):
    ACTIVE = auto()
    BOOST = auto()
    SHIELD = auto()

mask = Flag.ACTIVE
mask |= Flag.BOOST
mask &= ~Flag.ACTIVE
has_boost = (mask & Flag.BOOST) != 0
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set mask 1", res.mlog)
        self.assertIn("op or mask mask 2", res.mlog)
        self.assertIn("op and mask mask -2", res.mlog)
        self.assertIn("op and __tmp0 mask 2", res.mlog)

    def test_intflag_auto_after_explicit_gap_and_enum_qualified(self) -> None:
        code = """
import enum

class Bits(enum.IntFlag):
    LOW = enum.auto()
    HIGH = 16
    NEXT = enum.auto()

x = Bits.LOW
y = Bits.HIGH
z = Bits.NEXT
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set x 1", res.mlog)
        self.assertIn("set y 16", res.mlog)
        self.assertIn("set z 32", res.mlog)

    def test_intflag_auto_with_args_rejected(self) -> None:
        code = """
from enum import IntFlag, auto

class Bad(IntFlag):
    A = auto(1)
"""
        with self.assertRaises(CompileError) as ctx:
            compile_py(code)
        self.assertIn("auto() takes no arguments", str(ctx.exception))


class TestConstTableTuples(unittest.TestCase):
    """Verify compile-time constant tuples, constant indexing, and zero-init unrolled loops."""

    def test_const_tuple_indexing_len_and_unrolled_loop_zero_init(self) -> None:
        code = """
from mlog import sensor
from mlog.content import items

ORES = (items.copper, items.lead, items.titanium)
first = ORES[0]
last = ORES[-1]
count = len(ORES)
total = 0
for ore in ORES:
    total += sensor("core1", ore)
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set first @copper", res.mlog)
        self.assertIn("set last @titanium", res.mlog)
        self.assertIn("set count 3", res.mlog)
        self.assertIn("sensor __tmp0 core1 @copper", res.mlog)
        self.assertIn("sensor __tmp1 core1 @lead", res.mlog)
        self.assertIn("sensor __tmp2 core1 @titanium", res.mlog)
        # Zero register initialization for loop variable `ore` or `ORES`
        self.assertNotIn("set ore ", res.mlog)
        self.assertNotIn("ORES", res.mlog)
        self.assertNotIn("jump ", res.mlog)

    def test_inline_const_tuple_loop_with_local_array_indexing(self) -> None:
        code = """
from mlog import LocalArray

buf = LocalArray(3, default=0)
for idx in (0, 1, 2):
    buf[idx] = idx * 10 + 5
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("set buf_0 5", res.mlog)
        self.assertIn("set buf_1 15", res.mlog)
        self.assertIn("set buf_2 25", res.mlog)
        self.assertNotIn("set idx ", res.mlog)

    def test_const_tuple_integrates_with_typed_block_array_logic_id(self) -> None:
        code = """
from mlog import BlockArray, Item
from mlog.content import items

ORES = (items.copper, items.lead, items.titanium)
b = BlockArray[Item]("cell1", 3)
b[0] = ORES[0]
b[1] = ORES[1]
b[2] = ORES[2]
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("write 0 cell1 0", res.mlog)
        self.assertIn("write 1 cell1 1", res.mlog)
        self.assertIn("write 6 cell1 2", res.mlog)
        self.assertNotIn("sensor ", res.mlog)

    def test_local_const_tuple_inside_function(self) -> None:
        code = """
def sum_weights():
    WEIGHTS = (2, 4, 8)
    acc = 0
    for w in WEIGHTS:
        acc += w
    return acc

out = sum_weights()
"""
        res = compile_py(code, allow_functions=True)
        MlogValidator.validate(res.mlog)
        self.assertIn("op add acc acc 2", res.mlog)
        self.assertIn("op add acc acc 4", res.mlog)
        self.assertIn("op add acc acc 8", res.mlog)

    def test_const_tuple_diagnostics_and_immutability(self) -> None:
        bad_cases = [
            (
                "dynamic_element",
                "x = 1\nT = (x, 2)\n",
                "must be a compile-time constant",
            ),
            (
                "dynamic_index",
                "T = (10, 20)\ni = 1\nv = T[i]\n",
                "only supports compile-time constant indexing",
            ),
            (
                "oob_index",
                "T = (10, 20)\nv = T[2]\n",
                "constant tuple index out of bounds",
            ),
            (
                "oob_neg_index",
                "T = (10, 20)\nv = T[-3]\n",
                "constant tuple index out of bounds",
            ),
            (
                "mutate_element",
                "T = (10, 20)\nT[0] = 5\n",
                "cannot modify read-only constant tuple 'T'",
            ),
            (
                "reassign_tuple",
                "T = (10, 20)\nT = (30, 40)\n",
                "cannot reassign constant tuple 'T'",
            ),
            (
                "direct_use_value",
                "T = (10, 20)\nx = T\n",
                "cannot use constant tuple 'T' directly",
            ),
            (
                "for_non_tuple_name",
                "x = 5\nfor i in x:\n    pass\n",
                "is not a constant tuple",
            ),
        ]
        for label, code, expected in bad_cases:
            with self.subTest(case=label), self.assertRaises(CompileError) as ctx:
                compile_py(code)
            self.assertIn(expected, str(ctx.exception))


class TestPythonMathBuiltins(unittest.TestCase):
    """Verify abs() and verified math.* subset lower directly to native Mindustry op instructions."""

    def test_abs_and_all_verified_math_functions_compile_natively(self) -> None:
        code = """
import math

a = abs(x)
b = abs(-7)
c = math.floor(x)
d = math.ceil(x)
e = math.sqrt(x)
f = math.sin(deg)
g = math.cos(deg)
h = math.atan2(dy, dx)
i = math.hypot(dx, dy)
j = math.log(x)
k = math.log(x, 2)
m = math.log10(x)
p = math.pi
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("op abs a x 0", res.mlog)
        self.assertIn("set b 7", res.mlog)
        self.assertIn("op floor c x 0", res.mlog)
        self.assertIn("op ceil d x 0", res.mlog)
        self.assertIn("op sqrt e x 0", res.mlog)
        self.assertIn("op sin f deg 0", res.mlog)
        self.assertIn("op cos g deg 0", res.mlog)
        # atan2(dy, dx) swaps arguments to Mindustry `op angle dest dx dy` (degrees [0, 360))
        self.assertIn("op angle h dx dy", res.mlog)
        self.assertIn("op len i dx dy", res.mlog)
        self.assertIn("op log j x 0", res.mlog)
        self.assertIn("op logn k x 2", res.mlog)
        self.assertIn("op log10 m x 0", res.mlog)
        self.assertIn("set p 3.141592653589793", res.mlog)

    def test_from_math_import_aliases(self) -> None:
        code = """
from math import floor, hypot, atan2 as angle_deg, pi

v1 = floor(x)
v2 = hypot(dx, dy)
v3 = angle_deg(dy, dx)
v4 = pi
"""
        res = compile_py(code)
        MlogValidator.validate(res.mlog)
        self.assertIn("op floor v1 x 0", res.mlog)
        self.assertIn("op len v2 dx dy", res.mlog)
        self.assertIn("op angle v3 dx dy", res.mlog)
        self.assertIn("set v4 3.141592653589793", res.mlog)

    def test_unsupported_math_functions_and_arities_rejected(self) -> None:
        bad_cases = [
            ("import math\nx = math.factorial(5)\n", "unsupported math attribute 'math.factorial'"),
            ("from math import gamma\n", "cannot import name 'gamma' from 'math'"),
            ("import math\nx = math.hypot(1)\n", "math.hypot() expects 2 argument(s), got 1"),
            ("x = abs(1, 2)\n", "abs() expects exactly 1 argument"),
        ]
        for code, expected in bad_cases:
            with self.subTest(code=code.strip()), self.assertRaises(CompileError) as ctx:
                compile_py(code)
            self.assertIn(expected, str(ctx.exception))


class TestCompileTimeDefinesAndStaticAssert(unittest.TestCase):
    """Verify -D KEY=VAL flags, dead-branch pruning, and static_assert(cond, msg)."""

    def test_parse_define_arg_variants(self) -> None:
        self.assertEqual(parse_define_arg("DEBUG"), ("DEBUG", True))
        self.assertEqual(parse_define_arg("DEBUG=0"), ("DEBUG", 0))
        self.assertEqual(parse_define_arg("DEBUG=false"), ("DEBUG", False))
        self.assertEqual(parse_define_arg("DEBUG=True"), ("DEBUG", True))
        self.assertEqual(parse_define_arg("MASK=0xFF"), ("MASK", 255))
        self.assertEqual(parse_define_arg("RATE=2.5"), ("RATE", 2.5))
        self.assertEqual(parse_define_arg("MODE=fast"), ("MODE", "fast"))
        self.assertEqual(parse_define_arg('LABEL="core unit"'), ("LABEL", "core unit"))
        self.assertEqual(parse_define_arg("EMPTY=null"), ("EMPTY", None))

        with self.assertRaises(ValueError):
            parse_define_arg("123BAD=1")
        with self.assertRaises(ValueError):
            parse_define_arg("class=1")

    def test_define_prunes_dead_branches_with_zero_instructions(self) -> None:
        code = """
from mlog import print, printflush

DEBUG = False
if DEBUG:
    print("debug trace")
    printflush("message1")
limit = MAX_ITEMS * 2
"""
        res_off = compile_py(code, defines={"DEBUG": 0, "MAX_ITEMS": 8})
        MlogValidator.validate(res_off.mlog)
        self.assertEqual(res_off.mlog.strip(), "set limit 16")
        self.assertNotIn("print", res_off.mlog)
        self.assertNotIn("jump", res_off.mlog)
        self.assertNotIn("DEBUG", res_off.mlog)

        res_on = compile_py(code, defines={"DEBUG": True, "MAX_ITEMS": 8})
        MlogValidator.validate(res_on.mlog)
        self.assertIn('print "debug trace"', res_on.mlog)
        self.assertIn("printflush message1", res_on.mlog)
        self.assertIn("set limit 16", res_on.mlog)
        self.assertNotIn("jump", res_on.mlog)

    def test_static_assert_zero_cost_and_failure_diagnostics(self) -> None:
        code = """
from mlog import Array, static_assert
from mlog.content import items

buf = Array("cell1", 16)
ORES = (items.copper, items.lead, items.titanium)
static_assert(len(buf) <= 64, "cell overflow")
static_assert(len(ORES) == 3)
static_assert(MAX_UNITS > 0 and MAX_UNITS <= 24, msg="unit cap out of range")
if False:
    static_assert(False, "dead branch must not trigger")
x = MAX_UNITS
"""
        res = compile_py(code, defines={"MAX_UNITS": 8})
        MlogValidator.validate(res.mlog)
        self.assertEqual(res.mlog.strip(), "set x 8")

        # Failure with message
        with self.assertRaises(CompileError) as ctx:
            compile_py(code, defines={"MAX_UNITS": 99})
        self.assertIn("static assertion failed: unit cap out of range", str(ctx.exception))

        # Dynamic condition rejected
        with self.assertRaises(CompileError) as ctx_dyn:
            compile_py("from mlog import static_assert\nx = 1\nstatic_assert(x > 0)\n")
        self.assertIn("compile-time constant expression", str(ctx_dyn.exception))

        # Value context rejected
        with self.assertRaises(CompileError) as ctx_val:
            compile_py("from mlog import static_assert\ny = static_assert(True)\n")
        self.assertIn("does not return a value", str(ctx_val.exception))

    def test_runtime_static_assert_helper(self) -> None:
        static_assert(True, "ok")
        with self.assertRaises(AssertionError) as ctx:
            static_assert(False, "boom")
        self.assertIn("boom", str(ctx.exception))

    def test_cli_define_flag_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m5_cli_") as tmp:
            root = Path(tmp)
            src_py = root / "prog.py"
            out_mlog = root / "prog.mlog"
            src_py.write_text(
                "from mlog import static_assert\n"
                "DEBUG = False\n"
                "static_assert(LIMIT > 0, 'limit must be positive')\n"
                "if DEBUG:\n"
                "    dbg = 1\n"
                "res = LIMIT + 5\n",
                encoding="utf-8",
            )
            rc = mlog.main([
                "compile",
                str(src_py),
                "-o",
                str(out_mlog),
                "-D",
                "DEBUG=0",
                "--define",
                "LIMIT=10",
                "--no-clipboard",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(out_mlog.read_text(encoding="utf-8").strip(), "set res 15")

            # Failing static_assert via CLI -D returns exit code 1
            rc_fail = mlog.main([
                "compile",
                str(src_py),
                "-D",
                "LIMIT=0",
                "--no-clipboard",
            ])
            self.assertEqual(rc_fail, 1)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for Milestone A compiler codegen optimizations (pure Python)."""

import re
import unittest

from mlog import compile_py, decompile
from mlog.errors import CompileError
from mlog.validator import MlogValidator


class TestMilestoneA1BlockArrayFill(unittest.TestCase):
    """A1: Post-test BlockArray.fill() with inline constant bound."""

    def test_empty_array_rejected(self):
        with self.assertRaises(CompileError):
            compile_py('from mlog.beta import BlockArray\narr = BlockArray("cell1", 0)\n')

    def test_single_element_unrolled(self):
        res = compile_py('from mlog.beta import BlockArray\narr = BlockArray("cell1", 1)\narr.fill(7)\n')
        MlogValidator.validate(res.mlog)
        self.assertEqual(res.mlog.strip().splitlines(), ["write 7 cell1 0"])

    def test_four_elements_unrolled(self):
        res = compile_py('from mlog.beta import BlockArray\narr = BlockArray("cell1", 4)\narr.fill(9)\n')
        MlogValidator.validate(res.mlog)
        self.assertEqual(
            res.mlog.strip().splitlines(),
            ["write 9 cell1 0", "write 9 cell1 1", "write 9 cell1 2", "write 9 cell1 3"],
        )

    def test_five_elements_uses_post_test_loop_without_end_temp(self):
        res = compile_py('from mlog.beta import BlockArray\narr = BlockArray("cell1", 5)\narr.fill(42)\n')
        MlogValidator.validate(res.mlog)
        self.assertEqual(
            res.mlog.strip().splitlines(),
            [
                "set __tmp0 0",
                "write 42 cell1 __tmp0",
                "op add __tmp0 __tmp0 1",
                "jump 1 lessThan __tmp0 5",
            ],
        )

    def test_nonzero_base_offset_inline_bounds(self):
        res = compile_py(
            'from mlog.beta import BlockArray\n'
            'hdr = BlockArray("bank1", 10)\n'
            'buf = BlockArray("bank1", 16)\n'
            'buf.fill(3)\n'
        )
        MlogValidator.validate(res.mlog)
        self.assertEqual(
            res.mlog.strip().splitlines(),
            [
                "set __tmp0 10",
                "write 3 bank1 __tmp0",
                "op add __tmp0 __tmp0 1",
                "jump 1 lessThan __tmp0 26",
            ],
        )

    def test_dynamic_fill_value_evaluated_once_before_loop(self):
        res = compile_py(
            'from mlog.beta import BlockArray\n'
            'x = 10\n'
            'buf = BlockArray("cell1", 8)\n'
            'buf.fill(x * 2 + 1)\n'
        )
        MlogValidator.validate(res.mlog)
        lines = res.mlog.strip().splitlines()
        self.assertEqual(lines[0], "set x 10")
        self.assertEqual(lines[1], "op mul __tmp0 x 2")
        self.assertEqual(lines[2], "op add __tmp1 __tmp0 1")
        self.assertEqual(lines[3], "set __tmp2 0")
        self.assertEqual(lines[4], "write __tmp1 cell1 __tmp2")
        self.assertEqual(lines[5], "op add __tmp2 __tmp2 1")
        self.assertEqual(lines[6], "jump 4 lessThan __tmp2 8")

    def test_decompiler_roundtrip_fill(self):
        src = (
            'from mlog.beta import BlockArray\n'
            'buf = BlockArray("cell1", 8)\n'
            'buf.fill(5)\n'
            'v = buf[7]\n'
        )
        mlog = compile_py(src).mlog
        py = decompile(mlog)
        recompiled = compile_py(py).mlog
        MlogValidator.validate(recompiled)
        self.assertIn("write 5 cell1", recompiled)


class TestMilestoneA2DirectTarget(unittest.TestCase):
    """A2: Direct-target lowering for return, BoolOp, and non-aliasing call args."""

    def test_return_expression_writes_directly_to_retval(self):
        src = (
            "def calc(a, b):\n"
            "    return a * 2 + b\n"
            "res = calc(3, 4)\n"
        )
        res = compile_py(src, allow_functions=True)
        MlogValidator.validate(res.mlog)
        self.assertIn("op add __retval_calc __tmp0 b", res.mlog)
        self.assertNotIn("set __retval_calc __tmp", res.mlog)

    def test_return_literal_and_var(self):
        src = (
            "def f(x):\n"
            "    if x > 0:\n"
            "        return 10\n"
            "    return x\n"
            "r = f(5)\n"
        )
        res = compile_py(src, allow_functions=True)
        MlogValidator.validate(res.mlog)
        self.assertIn("set __retval_f 10", res.mlog)
        self.assertIn("set __retval_f x", res.mlog)

    def test_boolop_non_aliasing_targets_dest_directly(self):
        src = (
            "x = 10\n"
            "y = 20\n"
            "flag = x > 5 and y < 30\n"
        )
        res = compile_py(src)
        MlogValidator.validate(res.mlog)
        self.assertNotIn("__tmp", res.mlog)
        self.assertEqual(
            res.mlog.strip().splitlines(),
            [
                "set x 10",
                "set y 20",
                "op greaterThan flag x 5",
                "jump 5 equal flag 0",
                "op lessThan flag y 30",
            ],
        )

    def test_boolop_aliasing_preserves_temp_accumulator(self):
        src = (
            "x = 10\n"
            "x = (x > 5) and (x + 1)\n"
        )
        res = compile_py(src)
        MlogValidator.validate(res.mlog)
        # Must NOT overwrite x before evaluating (x + 1)
        self.assertIn("__tmp", res.mlog)
        self.assertRegex(res.mlog, r"set x __tmp\d+")

    def test_boolop_user_call_in_tail_preserves_temp_accumulator(self):
        src = (
            "def bump():\n"
            "    return x + 1\n"
            "x = 10\n"
            "x = (x > 5) and bump()\n"
        )
        res = compile_py(src, allow_functions=True)
        MlogValidator.validate(res.mlog)
        # bump() may read global x, so x must not be overwritten before bump()
        self.assertRegex(res.mlog, r"set x __tmp\d+")

    def test_boolop_vars_counter_not_used_as_accum(self):
        src = (
            "from mlog import Vars\n"
            "a = 1\n"
            "b = 2\n"
            "Vars.counter = a and b\n"
        )
        res = compile_py(src)
        MlogValidator.validate(res.mlog)
        self.assertRegex(res.mlog, r"set @counter __tmp\d+")

    def test_boolop_local_array_aliasing_preserves_temp_accumulator(self):
        src = (
            "from mlog.beta import LocalArray\n"
            "arr = LocalArray(4, dtype=int)\n"
            "arr[0] = 10\n"
            "arr[0] = (arr[0] > 5) and (arr[0] + 1)\n"
        )
        res = compile_py(src)
        MlogValidator.validate(res.mlog)
        self.assertRegex(res.mlog, r"set arr_0 __tmp\d+")

    def test_call_args_skip_self_set_and_target_non_aliasing(self):
        src = (
            "def add(a, b):\n"
            "    return a + b\n"
            "a = 1\n"
            "b = 2\n"
            "r1 = add(a, b)\n"
            "r2 = add(10 + 1, 20 + 2)\n"
        )
        res = compile_py(src, allow_functions=True)
        MlogValidator.validate(res.mlog)
        self.assertNotIn("set a a", res.mlog)
        self.assertNotIn("set b b", res.mlog)
        self.assertIn("set a 11", res.mlog)
        self.assertIn("set b 22", res.mlog)

    def test_call_args_aliasing_uses_temp(self):
        src = (
            "def sub(a, b):\n"
            "    return a - b\n"
            "a = 10\n"
            "b = 3\n"
            "r = sub(b + 1, a + 2)\n"
        )
        res = compile_py(src, allow_functions=True)
        MlogValidator.validate(res.mlog)
        # First arg cannot write directly to 'a' because second arg reads 'a'
        self.assertRegex(res.mlog, r"op add __tmp\d+ b 1")
        self.assertIn("op add b a 2", res.mlog)

    def test_recursion_still_rejected(self):
        src = (
            "def rec(n):\n"
            "    if n <= 0:\n"
            "        return 0\n"
            "    return rec(n - 1)\n"
            "r = rec(3)\n"
        )
        with self.assertRaises(CompileError):
            compile_py(src, allow_functions=True)


if __name__ == "__main__":
    unittest.main()

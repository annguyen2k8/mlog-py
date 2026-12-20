"""Unit and codegen tests for Milestone B compiler optimizations (B1, B2, B3)."""

import unittest

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.errors import CompileError


class TestMilestoneB1NegativeLiteralFolding(unittest.TestCase):
    """Tests for B1: direct negative numeric literal folding."""

    def test_negative_integer_literals(self):
        res = compile_py("a = -1\nb = -5\nc = -42\n")
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertEqual(lines, ["set a -1", "set b -5", "set c -42"])
        self.assertNotIn("op sub", res.mlog)

    def test_negative_float_literals(self):
        res = compile_py("a = -3.14\nb = -0.001\nc = -0.0\nd = -0\n")
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertEqual(lines, ["set a -3.14", "set b -0.001", "set c -0.0", "set d 0"])
        self.assertNotIn("op sub", res.mlog)

    def test_negative_literals_in_arithmetic_and_precedence(self):
        res = compile_py(
            "a = x + (-5)\n"
            "b = (-1) * y\n"
            "c = -(2 + 3)\n"
            "d = -2**2\n"
            "e = (-2)**3\n"
        )
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertIn("op add a x -5", lines)
        self.assertIn("op mul b -1 y", lines)
        self.assertIn("set c -5", lines)
        self.assertIn("set d -4", lines)
        self.assertIn("set e -8", lines)

    def test_negative_range_step(self):
        res = compile_py("s = 0\nfor i in range(10, 0, -1):\n    s += i\n")
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertIn("op add i i -1", lines)
        self.assertNotIn("op sub", res.mlog)

        res2 = compile_py("s = 0\nfor i in range(10, -5, -3):\n    s += i\n")
        lines2 = [l.strip() for l in res2.mlog.strip().splitlines()]
        self.assertIn("op add i i -3", lines2)
        self.assertIn("jump 2 greaterThan i -5", lines2)

    def test_nested_unary_expressions(self):
        res = compile_py(
            "a = -(-5)\n"
            "b = -(-(-5))\n"
            "c = +(-5)\n"
            "d = -(+5)\n"
            "e = ~(-5)\n"
            "f = -(~5)\n"
        )
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertIn("set a 5", lines)
        self.assertIn("set b -5", lines)
        self.assertIn("set c -5", lines)
        self.assertIn("set d -5", lines)
        self.assertIn("op not e -5 0", lines)
        self.assertTrue(any(l.startswith("op not __tmp") and l.endswith(" 5 0") for l in lines))

    def test_int64_boundaries_and_neg_2_pow_63(self):
        # -2**63 literal must remain op shl dest 1 63
        res_min = compile_py("x = -9223372036854775808")
        self.assertEqual(res_min.mlog.strip(), "op shl x 1 63")

        # -2**63 expression must retain exact lowering (2**63 > MAX_SAFE_INT)
        res_pow = compile_py("x = -2**63")
        lines_pow = [l.strip() for l in res_pow.mlog.strip().splitlines()]
        self.assertEqual(lines_pow, ["op pow __tmp0 2 63", "op sub x 0 __tmp0"])

        # -(-9223372036854775808) stays unfolded via shl + sub
        res_dbl_min = compile_py("x = -(-9223372036854775808)")
        lines_dbl = [l.strip() for l in res_dbl_min.mlog.strip().splitlines()]
        self.assertEqual(lines_dbl, ["op shl __tmp0 1 63", "op sub x 0 __tmp0"])

        # Adjacent valid 64-bit integer -(2**63 - 1) folds directly
        res_adj = compile_py("x = -9223372036854775807")
        self.assertEqual(res_adj.mlog.strip(), "set x -9223372036854775807")

        # -(2**63 + 1) must still be rejected
        with self.assertRaises(CompileError):
            compile_py("x = -9223372036854775809")

    def test_dynamic_and_non_foldable_unary_minus_preserved(self):
        res = compile_py("a = -x\nb = -(x + 1)\nc = -True\nd = -1e309\n")
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertIn("op sub a 0 x", lines)
        self.assertTrue(any(l.startswith("op add __tmp") and l.endswith(" x 1") for l in lines))
        self.assertTrue(any(l.startswith("op sub b 0 __tmp") for l in lines))
        self.assertIn("op sub c 0 true", lines)
        self.assertIn("op sub d 0 inf", lines)

    def test_decompiler_roundtrip_negative_literals(self):
        src = "a = -1\nb = -5\nc = -3.14\nd = -0.0\n"
        mlog = compile_py(src).mlog
        py = decompile(mlog)
        recompiled = compile_py(py).mlog
        self.assertEqual(recompiled.strip(), mlog.strip())


class TestMilestoneB2ConstantBranchFolding(unittest.TestCase):
    """Tests for B2: constant branch folding in if and while."""

    def test_if_constant_true_and_false_numeric_bool_none(self):
        cases_true = ["True", "1", "-5", "3.14", "not False", "not 0", "not None", "1 + 2 == 3"]
        for cond in cases_true:
            with self.subTest(cond=cond):
                res = compile_py(f"if {cond}:\n    x = 1\nelse:\n    x = 2\n")
                self.assertEqual(res.mlog.strip(), "set x 1")

        cases_false = ["False", "0", "0.0", "-0.0", "None", "not True", "not 1", "1 > 2"]
        for cond in cases_false:
            with self.subTest(cond=cond):
                res = compile_py(f"if {cond}:\n    x = 1\nelse:\n    x = 2\n")
                self.assertEqual(res.mlog.strip(), "set x 2")

    def test_string_truthiness_not_folded_with_python_rules(self):
        # Mindustry treats all strings (including "") as truthy; must never fold as falsy.
        for src in (
            'if "":\n    x = 1\nelse:\n    x = 2\n',
            'if not "":\n    x = 1\nelse:\n    x = 2\n',
            'while "":\n    x = 1\n',
            'while not "":\n    x = 1\n',
        ):
            with self.subTest(src=src):
                res = compile_py(src)
                self.assertIn("jump", res.mlog)
                self.assertIn("set x 1", res.mlog)

    def test_while_constant_false_and_else(self):
        res_empty = compile_py("while False:\n    x = 1\n")
        self.assertEqual(res_empty.mlog.strip(), "")

        res_else = compile_py("while 0:\n    x = 1\nelse:\n    x = 2\n")
        self.assertEqual(res_else.mlog.strip(), "set x 2")

        res_none = compile_py("while None:\n    x = 1\nelse:\n    x = 3\n")
        self.assertEqual(res_none.mlog.strip(), "set x 3")

    def test_nested_if_elif_intenum_and_loop_break_continue(self):
        src = (
            "from enum import IntEnum\n"
            "class Flag(IntEnum):\n"
            "    OFF = 0\n"
            "    ON = 1\n"
            "s = 0\n"
            "for i in range(5):\n"
            "    if Flag.OFF:\n"
            "        continue\n"
            "    elif Flag.ON:\n"
            "        if False:\n"
            "            break\n"
            "        elif True:\n"
            "            s += i\n"
        )
        res = compile_py(src)
        self.assertNotIn("99", res.mlog)
        # Only loop jump remains (no jumps for the folded if/elif)
        jumps = [l for l in res.mlog.splitlines() if l.startswith("jump ")]
        self.assertEqual(len(jumps), 1)

    def test_side_effect_short_circuit_and_evaluation_order(self):
        # f() and 0 MUST still evaluate f()
        src1 = (
            "hits = 0\n"
            "def f():\n"
            "    hits += 1\n"
            "    return 1\n"
            "if f() and 0:\n"
            "    x = 1\n"
            "else:\n"
            "    x = 2\n"
        )
        res1 = compile_py(src1, allow_functions=True)
        self.assertIn("jump", res1.mlog)
        self.assertIn("set __ret_f", res1.mlog)
        self.assertIn("__retval_f", res1.mlog)

        # 0 and f() short-circuits without evaluating f()
        src2 = (
            "hits = 0\n"
            "def f():\n"
            "    hits += 1\n"
            "    return 1\n"
            "if 0 and f():\n"
            "    x = 1\n"
            "else:\n"
            "    x = 2\n"
        )
        res2 = compile_py(src2, allow_functions=True)
        self.assertIn("set x 2", res2.mlog)
        self.assertNotIn("set x 1", res2.mlog)
        self.assertNotIn("set __ret_f", res2.mlog)

        # Non-finite float and dynamic expressions are not folded
        res3 = compile_py("if 1e309:\n    x = 1\nelse:\n    x = 2\n")
        self.assertIn("jump", res3.mlog)
        res4 = compile_py("if y > 0:\n    x = 1\nelse:\n    x = 2\n")
        self.assertIn("jump", res4.mlog)


class TestMilestoneB3DeadJumpElimination(unittest.TestCase):
    """Tests for B3: CFG-based dead unconditional jump elimination after terminators."""

    def test_dead_jump_after_return_eliminated(self):
        src = (
            "def clamp_val(v, lo, hi):\n"
            "    if v < lo:\n"
            "        return lo\n"
            "    elif v > hi:\n"
            "        return hi\n"
            "    else:\n"
            "        return v\n"
            "r = clamp_val(x, 0, 10)\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        # Only preamble jump + call jump + 2 conditional branch jumps remain (no always if_end jumps)
        always_jumps = [l for l in lines if " always 0 0" in l]
        self.assertEqual(len(always_jumps), 2)

    def test_dead_jump_after_break_and_continue_in_for_loop(self):
        src = (
            "total = 0\n"
            "for i in range(1, 10):\n"
            "    if i == 3:\n"
            "        continue\n"
            "    elif i == 7:\n"
            "        break\n"
            "    else:\n"
            "        total += i\n"
        )
        res = compile_py(src)
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        # Always jumps are strictly the continue (to latch) and break (to end); no dead if_end jumps
        always_jumps = [l for l in lines if " always 0 0" in l]
        self.assertEqual(len(always_jumps), 2)

    def test_dead_jump_after_stop_and_end_eliminated(self):
        src = (
            "from mlog import stop, end\n"
            "if a == 1:\n"
            "    stop()\n"
            "elif a == 2:\n"
            "    end()\n"
            "else:\n"
            "    x = 5\n"
        )
        res = compile_py(src)
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        self.assertEqual([l for l in lines if " always 0 0" in l], [])
        self.assertEqual(lines, [
            "jump 2 notEqual a 1",
            "stop",
            "jump 4 notEqual a 2",
            "end",
            "set x 5",
        ])

    def test_nested_cfg_both_branches_vs_one_branch_terminates(self):
        # Both nested branches terminate -> outer always jump eliminated
        src_both = (
            "def f(a, b):\n"
            "    if a > 0:\n"
            "        if b > 0:\n"
            "            return 1\n"
            "        else:\n"
            "            return 2\n"
            "    else:\n"
            "        return 3\n"
            "r = f(x, y)\n"
        )
        res_both = compile_py(src_both, allow_functions=True)
        # Only preamble jump + call jump are always jumps
        self.assertEqual(sum(1 for l in res_both.mlog.splitlines() if " always 0 0" in l), 2)

        # Only one nested branch terminates -> outer always jump MUST be preserved
        src_one = (
            "def g(a, b):\n"
            "    res = 0\n"
            "    if a > 0:\n"
            "        if b > 0:\n"
            "            return 1\n"
            "        else:\n"
            "            res = 2\n"
            "    else:\n"
            "        res = 3\n"
            "    return res\n"
            "r = g(x, y)\n"
        )
        res_one = compile_py(src_one, allow_functions=True)
        # Preamble + call + outer if_end jump (3 always jumps)
        self.assertEqual(sum(1 for l in res_one.mlog.splitlines() if " always 0 0" in l), 3)

    def test_function_call_in_if_branch_preserves_end_jump(self):
        # User function call uses IRJump to __fn_helper and returns to ret_site_lbl;
        # CFG must know it returns and preserve jump if_end always 0 0.
        src = (
            "def helper(v):\n"
            "    return v + 1\n"
            "if x > 0:\n"
            "    y = helper(x)\n"
            "else:\n"
            "    y = 0\n"
        )
        res = compile_py(src, allow_functions=True)
        # Preamble (1) + call (1) + if_end (1) = 3 always jumps
        self.assertEqual(sum(1 for l in res.mlog.splitlines() if " always 0 0" in l), 3)

    def test_nested_loop_boundaries_and_while_true_continue_break(self):
        src = (
            "i = 0\n"
            "while True:\n"
            "    i += 1\n"
            "    if i < 3:\n"
            "        continue\n"
            "    break\n"
        )
        res = compile_py(src)
        lines = [l.strip() for l in res.mlog.strip().splitlines()]
        # 0: set i 0
        # 1: op add i i 1
        # 2: jump 4 greaterThanEq i 3
        # 3: jump 1 always 0 0   (continue)
        # 4: jump 5 always 0 0   (break; dead back-jump after break eliminated)
        self.assertEqual(lines, [
            "set i 0",
            "op add i i 1",
            "jump 4 greaterThanEq i 3",
            "jump 1 always 0 0",
            "jump 5 always 0 0",
        ])

    def test_decompiler_roundtrip_after_dead_jump_elimination(self):
        src_stop_end = (
            "from mlog import stop, end\n"
            "if a == 1:\n"
            "    stop()\n"
            "elif a == 2:\n"
            "    end()\n"
            "else:\n"
            "    x = 5\n"
        )
        mlog1 = compile_py(src_stop_end).mlog
        py1 = decompile(mlog1)
        self.assertNotIn("[UNSTRUCTURED REGION]", py1)
        self.assertEqual(compile_py(py1).mlog.strip(), mlog1.strip())

        src_clamp = (
            "def clamp_val(v, lo, hi):\n"
            "    if v < lo:\n"
            "        return lo\n"
            "    elif v > hi:\n"
            "        return hi\n"
            "    return v\n"
            "r = clamp_val(x, 0, 10)\n"
        )
        mlog2 = compile_py(src_clamp, allow_functions=True).mlog
        py2 = decompile(mlog2)
        self.assertNotIn("[UNSTRUCTURED REGION]", py2)
        self.assertEqual(compile_py(py2, allow_functions=True).mlog.strip(), mlog2.strip())


if __name__ == "__main__":
    unittest.main()

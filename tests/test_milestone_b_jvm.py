"""Mindustry v160.7 JVM differential verification tests for Milestone B (B1, B2, B3)."""

import unittest

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneB1NegativeLiteralsJVM(unittest.TestCase):
    """JVM verification for B1 negative literal folding and boundaries."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run_pair(self, source: str, max_steps: int = 10000):
        mlog_opt = compile_py(source, allow_functions=True, fold_constants=True).mlog
        mlog_raw = compile_py(source, allow_functions=True, fold_constants=False).mlog
        r_opt = run_with_mindustry(mlog_opt, max_steps=max_steps)
        r_raw = run_with_mindustry(mlog_raw, max_steps=max_steps)
        self.assertTrue(r_opt.success, f"Optimized JVM failed: {r_opt.message}\n{mlog_opt}")
        self.assertTrue(r_raw.success, f"Unfolded JVM failed: {r_raw.message}\n{mlog_raw}")
        return r_opt, r_raw, mlog_opt

    def test_negative_literals_and_arithmetic_jvm(self):
        src = (
            "from mlog import stop\n"
            "a = -1\n"
            "b = -5\n"
            "c = -3.14\n"
            "d = -0.0\n"
            "e = -(-5)\n"
            "f = -(-(-5))\n"
            "g = ~(-5)\n"
            "h = -(2 + 3)\n"
            "x = 10\n"
            "y = x + (-5)\n"
            "z = (-x) + (-2)\n"
            "stop()\n"
        )
        r_opt, r_raw, mlog = self._run_pair(src)
        self.assertTrue(r_opt.halted)
        self.assertEqual(r_opt.vars.get("a"), -1.0)
        self.assertEqual(r_opt.vars.get("b"), -5.0)
        self.assertEqual(r_opt.vars.get("c"), -3.14)
        self.assertEqual(r_opt.vars.get("d"), -0.0)
        self.assertEqual(r_opt.vars.get("e"), 5.0)
        self.assertEqual(r_opt.vars.get("f"), -5.0)
        self.assertEqual(r_opt.vars.get("g"), 4.0)
        self.assertEqual(r_opt.vars.get("h"), -5.0)
        self.assertEqual(r_opt.vars.get("y"), 5.0)
        self.assertEqual(r_opt.vars.get("z"), -12.0)
        for k in ("a", "b", "c", "e", "f", "g", "h", "y", "z"):
            self.assertEqual(r_opt.vars.get(k), r_raw.vars.get(k))
        self.assertNotIn("op sub a", mlog)
        self.assertNotIn("op sub b", mlog)

    def test_negative_range_steps_jvm(self):
        src = (
            "from mlog import stop\n"
            "s1 = 0\n"
            "for i in range(10, 0, -1):\n"
            "    s1 += i\n"
            "s2 = 0\n"
            "for j in range(10, -5, -3):\n"
            "    s2 += j\n"
            "stop()\n"
        )
        r_opt, r_raw, _ = self._run_pair(src)
        self.assertEqual(r_opt.vars.get("s1"), 55.0)
        self.assertEqual(r_opt.vars.get("s2"), 10.0 + 7 + 4 + 1 + (-2))
        self.assertEqual(r_opt.vars.get("s1"), r_raw.vars.get("s1"))
        self.assertEqual(r_opt.vars.get("s2"), r_raw.vars.get("s2"))

    def test_signed_64bit_boundary_values_jvm(self):
        src = (
            "from mlog import stop\n"
            "min64_lit = -9223372036854775808\n"
            "min64_pow = -2**63\n"
            "adj_neg = -9223372036854775807\n"
            "adj_neg2 = -9223372036854775806\n"
            "safe_neg = -9007199254740991\n"
            "safe_neg_m1 = -9007199254740992\n"
            "dbl_min = -(-9223372036854775808)\n"
            "and_min = min64_lit & 1\n"
            "and_adj = adj_neg & 1\n"
            "and_safe = safe_neg & 1\n"
            "stop()\n"
        )
        r_opt, r_raw, mlog = self._run_pair(src)
        self.assertEqual(r_opt.vars.get("min64_lit"), -9.223372036854776e18)
        self.assertEqual(r_opt.vars.get("min64_pow"), -9.223372036854776e18)
        self.assertEqual(r_opt.vars.get("adj_neg"), -9.223372036854776e18)
        self.assertEqual(r_opt.vars.get("adj_neg2"), -9.223372036854776e18)
        self.assertEqual(r_opt.vars.get("safe_neg"), -9007199254740991.0)
        self.assertEqual(r_opt.vars.get("safe_neg_m1"), -9007199254740992.0)
        self.assertEqual(r_opt.vars.get("dbl_min"), 9.223372036854776e18)
        self.assertEqual(r_opt.vars.get("and_min"), 0.0)
        self.assertEqual(r_opt.vars.get("and_adj"), 0.0)
        self.assertEqual(r_opt.vars.get("and_safe"), 1.0)
        for k in r_opt.vars:
            if not k.startswith("__") and not k.startswith("@"):
                self.assertEqual(r_opt.vars.get(k), r_raw.vars.get(k), f"Mismatch for {k}")
        self.assertIn("op shl min64_lit 1 63", mlog)
        self.assertIn("set adj_neg -9223372036854775807", mlog)


class TestMilestoneB2ConstantBranchesJVM(unittest.TestCase):
    """JVM differential verification for B2 constant branch folding & Mindustry truthiness."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run_pair(self, source: str, max_steps: int = 10000):
        mlog_opt = compile_py(source, allow_functions=True, fold_constants=True).mlog
        mlog_raw = compile_py(source, allow_functions=True, fold_constants=False).mlog
        r_opt = run_with_mindustry(mlog_opt, max_steps=max_steps)
        r_raw = run_with_mindustry(mlog_raw, max_steps=max_steps)
        self.assertTrue(r_opt.success, f"Optimized JVM failed: {r_opt.message}\n{mlog_opt}")
        self.assertTrue(r_raw.success, f"Unfolded JVM failed: {r_raw.message}\n{mlog_raw}")
        return r_opt, r_raw, mlog_opt

    def test_mindustry_string_truthiness_jvm(self):
        """Empty string "" is truthy in Mindustry v160.7 for if/not/while."""
        src = (
            "from mlog import stop\n"
            "r_if_empty = 0\n"
            'if "":\n'
            "    r_if_empty = 1\n"
            "else:\n"
            "    r_if_empty = 2\n"
            "r_if_not_empty = 0\n"
            'if not "":\n'
            "    r_if_not_empty = 1\n"
            "else:\n"
            "    r_if_not_empty = 2\n"
            "r_while_empty = 0\n"
            'while "":\n'
            "    r_while_empty += 1\n"
            "    break\n"
            "else:\n"
            "    r_while_empty = 99\n"
            "r_while_not_empty = 0\n"
            'while not "":\n'
            "    r_while_not_empty += 1\n"
            "    break\n"
            "else:\n"
            "    r_while_not_empty = 77\n"
            "stop()\n"
        )
        r_opt, r_raw, _ = self._run_pair(src)
        self.assertTrue(r_opt.halted)
        self.assertEqual(r_opt.vars.get("r_if_empty"), 1.0)
        self.assertEqual(r_opt.vars.get("r_if_not_empty"), 2.0)
        self.assertEqual(r_opt.vars.get("r_while_empty"), 1.0)
        self.assertEqual(r_opt.vars.get("r_while_not_empty"), 77.0)
        for k in ("r_if_empty", "r_if_not_empty", "r_while_empty", "r_while_not_empty"):
            self.assertEqual(r_opt.vars.get(k), r_raw.vars.get(k))

    def test_numeric_bool_none_and_mixed_branches_jvm(self):
        src = (
            "from enum import IntEnum\n"
            "from mlog import stop\n"
            "class Mode(IntEnum):\n"
            "    OFF = 0\n"
            "    ON = 1\n"
            "a = 0\n"
            "if 0:\n"
            "    a = 1\n"
            "elif -0.0:\n"
            "    a = 2\n"
            "elif None:\n"
            "    a = 3\n"
            "elif not None:\n"
            "    a = 4\n"
            "b = 0\n"
            "if -2.5:\n"
            "    b = 10\n"
            "c = 0\n"
            "while None:\n"
            "    c = 99\n"
            "else:\n"
            "    c = 5\n"
            "d = 0\n"
            "while not None:\n"
            "    d = 6\n"
            "    break\n"
            "e = 0\n"
            "for i in range(4):\n"
            "    if Mode.OFF:\n"
            "        break\n"
            "    if Mode.ON:\n"
            "        if i == 2:\n"
            "            continue\n"
            "        e += i\n"
            "stop()\n"
        )
        r_opt, r_raw, _ = self._run_pair(src)
        self.assertEqual(r_opt.vars.get("a"), 4.0)
        self.assertEqual(r_opt.vars.get("b"), 10.0)
        self.assertEqual(r_opt.vars.get("c"), 5.0)
        self.assertEqual(r_opt.vars.get("d"), 6.0)
        self.assertEqual(r_opt.vars.get("e"), 4.0)  # 0 + 1 + 3
        for k in ("a", "b", "c", "d", "e"):
            self.assertEqual(r_opt.vars.get(k), r_raw.vars.get(k))

    def test_side_effect_conditions_preserved_jvm(self):
        src = (
            "from mlog import stop\n"
            "hits = 0\n"
            "def bump(ret):\n"
            "    hits += 1\n"
            "    return ret\n"
            "r1 = 0\n"
            "if bump(1) and 0:\n"
            "    r1 = 10\n"
            "else:\n"
            "    r1 = 20\n"
            "r2 = 0\n"
            "if 0 and bump(1):\n"
            "    r2 = 10\n"
            "else:\n"
            "    r2 = 20\n"
            "r3 = 0\n"
            "if 1 or bump(0):\n"
            "    r3 = 30\n"
            "r4 = 0\n"
            "while bump(0):\n"
            "    r4 = 99\n"
            "else:\n"
            "    r4 = 40\n"
            "stop()\n"
        )
        r_opt, r_raw, _ = self._run_pair(src)
        self.assertEqual(r_opt.vars.get("hits"), 2.0)  # bump(1) in r1 and bump(0) in r4
        self.assertEqual(r_opt.vars.get("r1"), 20.0)
        self.assertEqual(r_opt.vars.get("r2"), 20.0)
        self.assertEqual(r_opt.vars.get("r3"), 30.0)
        self.assertEqual(r_opt.vars.get("r4"), 40.0)
        for k in ("hits", "r1", "r2", "r3", "r4"):
            self.assertEqual(r_opt.vars.get(k), r_raw.vars.get(k))


class TestMilestoneB3DeadJumpsJVM(unittest.TestCase):
    """JVM differential verification for B3 dead jump elimination."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run(self, source: str, max_steps: int = 10000):
        mlog = compile_py(source, allow_functions=True).mlog
        res = run_with_mindustry(mlog, max_steps=max_steps)
        self.assertTrue(res.success, f"JVM failed: {res.message}\n{mlog}")
        return res, mlog

    def _assert_vars_equal(self, a, b):
        va = {k: v for k, v in a.vars.items() if not k.startswith("__") and not k.startswith("@")}
        vb = {k: v for k, v in b.vars.items() if not k.startswith("__") and not k.startswith("@")}
        self.assertEqual(va, vb)
        self.assertEqual(a.halted, b.halted)
        self.assertEqual(a.text_buffer, b.text_buffer)
        self.assertEqual(a.memory, b.memory)

    def test_if_elif_break_continue_nested_loops_jvm(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'mem = BlockArray("cell1", 8, dtype=int)\n'
            "outer_sum = 0\n"
            "skipped = 0\n"
            "for i in range(1, 8):\n"
            "    if i == 2:\n"
            "        skipped += 1\n"
            "        continue\n"
            "    elif i == 6:\n"
            "        break\n"
            "    else:\n"
            "        inner = 0\n"
            "        for j in range(1, 5):\n"
            "            if j == 2:\n"
            "                continue\n"
            "            elif j == 4:\n"
            "                break\n"
            "            else:\n"
            "                inner += j\n"
            "        mem[i] = inner\n"
            "        outer_sum += i * inner\n"
            "stop()\n"
        )
        res, mlog = self._run(src)
        self.assertTrue(res.halted)
        # inner = 1 + 3 = 4; i in {1, 3, 4, 5} -> outer_sum = (1+3+4+5)*4 = 52
        self.assertEqual(res.vars.get("skipped"), 1.0)
        self.assertEqual(res.vars.get("outer_sum"), 52.0)
        self.assertEqual(res.memory.get("cell1", {}).get(1), 4.0)
        self.assertEqual(res.memory.get("cell1", {}).get(5), 4.0)
        self.assertNotIn(6, res.memory.get("cell1", {}))

        # Verify decompiler roundtrip executes identically on JVM
        py = decompile(mlog)
        recompiled = compile_py(py, allow_functions=True).mlog
        res_rt = run_with_mindustry(recompiled, max_steps=10000)
        self.assertTrue(res_rt.success, res_rt.message)
        self._assert_vars_equal(res, res_rt)

    def test_nested_return_and_call_in_if_branch_jvm(self):
        src = (
            "from mlog import stop\n"
            "def helper(v):\n"
            "    return v * 2\n"
            "def classify(a, b):\n"
            "    if a < 0:\n"
            "        if b < 0:\n"
            "            return -2\n"
            "        else:\n"
            "            return -1\n"
            "    elif a == 0:\n"
            "        if b > 0:\n"
            "            return helper(b)\n"
            "        else:\n"
            "            res = 10\n"
            "    else:\n"
            "        res = helper(a)\n"
            "    return res + 1\n"
            "r1 = classify(-1, -1)\n"
            "r2 = classify(-1, 5)\n"
            "r3 = classify(0, 3)\n"
            "r4 = classify(0, 0)\n"
            "r5 = classify(4, 0)\n"
            "stop()\n"
        )
        res, mlog = self._run(src)
        self.assertTrue(res.halted)
        self.assertEqual(res.vars.get("r1"), -2.0)
        self.assertEqual(res.vars.get("r2"), -1.0)
        self.assertEqual(res.vars.get("r3"), 6.0)
        self.assertEqual(res.vars.get("r4"), 11.0)
        self.assertEqual(res.vars.get("r5"), 9.0)

        py = decompile(mlog)
        recompiled = compile_py(py, allow_functions=True).mlog
        res_rt = run_with_mindustry(recompiled, max_steps=10000)
        self.assertTrue(res_rt.success, res_rt.message)
        self._assert_vars_equal(res, res_rt)

    def test_stop_end_and_while_true_continue_break_jvm(self):
        src_stop = (
            "from mlog import stop\n"
            "x = 0\n"
            "y = 0\n"
            "if x == 0:\n"
            "    y = 42\n"
            "    stop()\n"
            "else:\n"
            "    y = 99\n"
            "y = 777\n"
        )
        r_stop, mlog_stop = self._run(src_stop)
        self.assertTrue(r_stop.halted)
        self.assertEqual(r_stop.vars.get("y"), 42.0)
        r_stop_rt = run_with_mindustry(compile_py(decompile(mlog_stop), allow_functions=True).mlog)
        self._assert_vars_equal(r_stop, r_stop_rt)

        src_end = (
            "from mlog import end\n"
            "a = 2\n"
            "out = 0\n"
            "if a == 1:\n"
            "    out = 10\n"
            "elif a == 2:\n"
            "    out = 20\n"
            "    end()\n"
            "else:\n"
            "    out = 30\n"
            "out = 999\n"
        )
        r_end, mlog_end = self._run(src_end)
        self.assertEqual(r_end.vars.get("out"), 20.0)
        r_end_rt = run_with_mindustry(compile_py(decompile(mlog_end), allow_functions=True).mlog)
        self._assert_vars_equal(r_end, r_end_rt)

        src_wt = (
            "from mlog import stop\n"
            "i = 0\n"
            "acc = 0\n"
            "while True:\n"
            "    i += 1\n"
            "    acc += i\n"
            "    if i < 4:\n"
            "        continue\n"
            "    break\n"
            "stop()\n"
        )
        r_wt, _ = self._run(src_wt)
        self.assertTrue(r_wt.halted)
        self.assertEqual(r_wt.vars.get("i"), 4.0)
        self.assertEqual(r_wt.vars.get("acc"), 10.0)


if __name__ == "__main__":
    unittest.main()

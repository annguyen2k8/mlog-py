"""Mindustry v160.7 JVM differential tests for Milestone A optimizations."""

import unittest

from mlog import compile_py
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneA1BlockArrayFillJVM(unittest.TestCase):
    """JVM verification for A1: BlockArray.fill() post-test optimization."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run(self, source: str, max_steps: int = 10000):
        mlog = compile_py(source, allow_functions=True).mlog
        res = run_with_mindustry(mlog, max_steps=max_steps)
        self.assertTrue(res.success, f"JVM failed: {res.message}\n{mlog}")
        return res, mlog

    def test_single_and_boundary_sizes(self):
        for size in (1, 4, 5, 16, 64):
            with self.subTest(size=size):
                src = (
                    "from mlog import stop\n"
                    "from mlog.beta import BlockArray\n"
                    f'arr = BlockArray("cell1", {size}, dtype=int)\n'
                    "arr.fill(77)\n"
                    "s = 0\n"
                    f"for i in range({size}):\n"
                    "    s += arr[i]\n"
                    "stop()\n"
                )
                res, _ = self._run(src)
                self.assertTrue(res.halted)
                self.assertEqual(res.vars.get("s"), float(77 * size))
                mem = res.memory.get("cell1", {})
                for idx in range(size):
                    self.assertEqual(mem.get(idx), 77.0)
                self.assertNotIn(size, mem)

    def test_nonzero_base_offset_preserves_neighbors(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'a = BlockArray("cell1", 3, dtype=int)\n'
            'b = BlockArray("cell1", 8, dtype=int)\n'
            'c = BlockArray("cell1", 3, dtype=int)\n'
            "a.fill(11)\n"
            "c.fill(33)\n"
            "b.fill(22)\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        mem = res.memory.get("cell1", {})
        for i in range(3):
            self.assertEqual(mem.get(i), 11.0)
        for i in range(3, 11):
            self.assertEqual(mem.get(i), 22.0)
        for i in range(11, 14):
            self.assertEqual(mem.get(i), 33.0)

    def test_zero_iteration_dynamic_guard_around_fill(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'arr = BlockArray("cell1", 8, dtype=int)\n'
            "arr.fill(5)\n"
            "n = 0\n"
            "for i in range(n):\n"
            "    arr.fill(99)\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        mem = res.memory.get("cell1", {})
        for i in range(8):
            self.assertEqual(mem.get(i), 5.0)

    def test_nested_loop_and_dynamic_fill_expr(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'arr = BlockArray("cell1", 6, dtype=int)\n'
            "total = 0\n"
            "for outer in range(1, 4):\n"
            "    for inner in range(2):\n"
            "        arr.fill(outer * 10 + inner)\n"
            "        total += arr[0] + arr[5]\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        # (10+11 + 20+21 + 30+31) * 2 = 123 * 2 = 246
        self.assertEqual(res.vars.get("total"), 246.0)
        mem = res.memory.get("cell1", {})
        for i in range(6):
            self.assertEqual(mem.get(i), 31.0)

    def test_bank_512_full_capacity_fill(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'buf = BlockArray("bank1", 512, dtype=int)\n'
            "buf.fill(42)\n"
            "first = buf[0]\n"
            "last = buf[511]\n"
            "stop()\n"
        )
        res, _ = self._run(src, max_steps=10000)
        self.assertTrue(res.halted)
        self.assertEqual(res.vars.get("first"), 42.0)
        self.assertEqual(res.vars.get("last"), 42.0)


class TestMilestoneA2DirectTargetJVM(unittest.TestCase):
    """JVM differential verification for A2 direct-target codegen."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run(self, source: str, max_steps: int = 5000):
        mlog = compile_py(source, allow_functions=True).mlog
        res = run_with_mindustry(mlog, max_steps=max_steps)
        self.assertTrue(res.success, f"JVM failed: {res.message}\n{mlog}")
        return res, mlog

    def test_return_variants_and_nested_calls_jvm(self):
        src = (
            "from mlog import stop\n"
            "def leaf(v):\n"
            "    return v * 3 - 1\n"
            "def mid(a, b):\n"
            "    if a > b:\n"
            "        return leaf(a) + b\n"
            "    return leaf(b)\n"
            "def top(x, y):\n"
            "    return mid(x + 1, y + 2)\n"
            "r1 = top(4, 1)\n"
            "r2 = top(1, 5)\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        # r1: mid(5, 3) -> leaf(5)+3 = 14+3 = 17
        # r2: mid(2, 7) -> leaf(7) = 20
        self.assertEqual(res.vars.get("r1"), 17.0)
        self.assertEqual(res.vars.get("r2"), 20.0)

    def test_aliasing_and_swap_arguments_jvm(self):
        src = (
            "from mlog import stop\n"
            "def diff(a, b):\n"
            "    return a * 10 - b\n"
            "a = 7\n"
            "b = 3\n"
            "r_swap = diff(b + 1, a + 2)\n"
            "a = 7\n"
            "b = 3\n"
            "r_same = diff(a, b)\n"
            "r_chain = diff(diff(2, 1), diff(3, 2))\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        # r_swap: diff(4, 9) = 40 - 9 = 31
        # r_same: diff(7, 3) = 70 - 3 = 67
        # r_chain: diff(19, 28) = 190 - 28 = 162
        self.assertEqual(res.vars.get("r_swap"), 31.0)
        self.assertEqual(res.vars.get("r_same"), 67.0)
        self.assertEqual(res.vars.get("r_chain"), 162.0)

    def test_boolop_nested_short_circuit_and_crit02_aliasing_jvm(self):
        src = (
            "from mlog import stop\n"
            "hits = 0\n"
            "def side(v):\n"
            "    hits += 1\n"
            "    return v\n"
            "x = 10\n"
            "x = (x > 5) and (x + 2)\n"
            "y = 10\n"
            "y = (y < 5) and side(99)\n"
            "z = 0\n"
            "z = (z == 0) or side(88)\n"
            "w = 5\n"
            "w = ((w == 5) and (w * 3)) or (w + 100)\n"
            "g = 10\n"
            "def read_g():\n"
            "    return g + 5\n"
            "g = (g > 5) and read_g()\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        self.assertEqual(res.vars.get("hits"), 0.0)
        self.assertEqual(res.vars.get("x"), 12.0)
        self.assertEqual(res.vars.get("y"), 0.0)
        self.assertEqual(res.vars.get("z"), 1.0)
        self.assertEqual(res.vars.get("w"), 15.0)
        self.assertEqual(res.vars.get("g"), 15.0)

    def test_boolop_local_array_element_aliasing_jvm(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import LocalArray\n"
            "arr = LocalArray(4, dtype=int)\n"
            "arr[0] = 10\n"
            "arr[0] = (arr[0] > 5) and (arr[0] + 1)\n"
            "arr[1] = 10\n"
            "arr[1] = False or (arr[1] + 2)\n"
            "r0 = arr[0]\n"
            "r1 = arr[1]\n"
            "stop()\n"
        )
        res, _ = self._run(src)
        self.assertTrue(res.halted)
        self.assertEqual(res.vars.get("r0"), 11.0)
        self.assertEqual(res.vars.get("r1"), 12.0)


if __name__ == "__main__":
    unittest.main()

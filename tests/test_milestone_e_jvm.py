"""Mindustry v160.7 JVM differential tests for Milestone E1 function loop structuring."""

import unittest

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneEJVM(unittest.TestCase):
    """Verify decompile -> recompile -> JVM execution parity on function loops."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(self, src: str, optimize: bool = False, max_steps: int = 10000):
        orig_mlog = compile_py(src, allow_functions=True, optimize=optimize, validate=True).mlog
        orig_run = run_with_mindustry(orig_mlog, max_steps=max_steps)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{orig_mlog}")

        py_rt = decompile(orig_mlog)
        rt_mlog = compile_py(py_rt, allow_functions=True, optimize=False, validate=True).mlog
        rt_run = run_with_mindustry(rt_mlog, max_steps=max_steps)
        self.assertTrue(rt_run.success, f"Roundtrip JVM failed: {rt_run.message}\n{py_rt}\n{rt_mlog}")

        orig_vars = {
            k: v
            for k, v in orig_run.vars.items()
            if not k.startswith("__") and not k.startswith("@") and not k.startswith("tmp_val_")
        }
        rt_vars = {
            k: v
            for k, v in rt_run.vars.items()
            if not k.startswith("__") and not k.startswith("@") and not k.startswith("tmp_val_")
        }
        self.assertEqual(orig_vars, rt_vars, f"Vars mismatch:\nPY:\n{py_rt}\nMLOG:\n{rt_mlog}")
        self.assertEqual(orig_run.halted, rt_run.halted)
        self.assertEqual(orig_run.memory, rt_run.memory)
        self.assertEqual(orig_run.text_buffer, rt_run.text_buffer)
        return py_rt, orig_run, rt_run

    def test_e1_range_and_leading_continue_in_functions_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def sum_skip(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s += i\n"
            "    return s\n"
            "def wait_skip(n):\n"
            "    i = 0\n"
            "    s = 0\n"
            "    while True:\n"
            "        if i < 2:\n"
            "            i += 1\n"
            "            continue\n"
            "        if i >= n:\n"
            "            break\n"
            "        s += i\n"
            "        i += 1\n"
            "    return s\n"
            "a = sum_skip(6)\n"
            "b = wait_skip(6)\n"
            "c = sum_skip(0)\n"
            "write(a, \"cell1\", 0)\n"
            "write(b, \"cell1\", 1)\n"
            "print(a + b + c)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                _, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertEqual(rt_run.vars.get("a"), 13.0)  # 0+1+3+4+5
                self.assertEqual(rt_run.vars.get("b"), 14.0)  # 2+3+4+5
                self.assertEqual(rt_run.vars.get("c"), 0.0)
                self.assertEqual(rt_run.memory.get("cell1", {}).get(0), 13.0)
                self.assertEqual(rt_run.memory.get("cell1", {}).get(1), 14.0)
                self.assertEqual(rt_run.text_buffer, "27")
                self.assertTrue(rt_run.halted)

    def test_e1_nested_loops_multi_exit_and_calls_in_function_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def helper(x):\n"
            "    return x * 2 + 1\n"
            "def compute(n, m):\n"
            "    acc = 0\n"
            "    for i in range(1, n, 1):\n"
            "        j = 0\n"
            "        while j < m:\n"
            "            j += 1\n"
            "            if j == 2:\n"
            "                continue\n"
            "            v = helper(i + j)\n"
            "            if v > 11:\n"
            "                break\n"
            "            if acc > 50:\n"
            "                break\n"
            "            acc += v\n"
            "            write(v, \"cell1\", i * 4 + j)\n"
            "    return acc\n"
            "res = compute(4, 4)\n"
            "print(res)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                _, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertTrue(rt_run.halted)

    def test_e1_early_return_and_dynamic_range_steps_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def find_val(n, target):\n"
            "    for i in range(10, 0, -2):\n"
            "        if i == 8:\n"
            "            continue\n"
            "        if i == target:\n"
            "            return i * 10\n"
            "    i = 0\n"
            "    while i < n:\n"
            "        if i == target:\n"
            "            return i + 100\n"
            "        i += 1\n"
            "    return -1\n"
            "r1 = find_val(5, 4)\n"
            "r2 = find_val(5, 3)\n"
            "r3 = find_val(2, 99)\n"
            "write(r1, \"cell1\", 0)\n"
            "write(r2, \"cell1\", 1)\n"
            "write(r3, \"cell1\", 2)\n"
            "print(r1 + r2 + r3)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                _, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertEqual(rt_run.vars.get("r1"), 40.0)
                self.assertEqual(rt_run.vars.get("r2"), 103.0)
                self.assertEqual(rt_run.vars.get("r3"), -1.0)
                self.assertEqual(rt_run.text_buffer, "142")
                self.assertTrue(rt_run.halted)

    def test_e1_top_level_vs_function_jvm_equivalence(self):
        src_fn = (
            "from mlog import print, stop, write\n"
            "def run_calc(limit):\n"
            "    s = 0\n"
            "    for i in range(limit):\n"
            "        if i == 1:\n"
            "            continue\n"
            "        if i % 2 == 0:\n"
            "            s += i * 3\n"
            "        else:\n"
            "            s += i\n"
            "        if s > 20:\n"
            "            break\n"
            "    return s\n"
            "out = run_calc(10)\n"
            "write(out, \"cell1\", 0)\n"
            "print(out)\n"
            "stop()\n"
        )
        src_top = (
            "from mlog import print, stop, write\n"
            "limit = 10\n"
            "s = 0\n"
            "for i in range(limit):\n"
            "    if i == 1:\n"
            "        continue\n"
            "    if i % 2 == 0:\n"
            "        s += i * 3\n"
            "    else:\n"
            "        s += i\n"
            "    if s > 20:\n"
            "        break\n"
            "out = s\n"
            "write(out, \"cell1\", 0)\n"
            "print(out)\n"
            "stop()\n"
        )
        _, _, rt_fn = self._assert_roundtrip_jvm(src_fn, optimize=False)
        _, _, rt_top = self._assert_roundtrip_jvm(src_top, optimize=False)
        self.assertEqual(rt_fn.vars.get("out"), rt_top.vars.get("out"))
        self.assertEqual(rt_fn.memory, rt_top.memory)
        self.assertEqual(rt_fn.text_buffer, rt_top.text_buffer)


if __name__ == "__main__":
    unittest.main()

"""Mindustry v160.7 JVM differential tests for Milestone F1 nested continue & return folding."""

import unittest

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneFJVM(unittest.TestCase):
    """Verify decompile -> recompile -> Mindustry v160.7 execution parity for F1 cases."""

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

    def test_f1_nested_continue_range_steps_and_break_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "s1 = 0\n"
            "for i in range(6):\n"
            "    if i > 0:\n"
            "        s1 += 1\n"
            "        if i == 2:\n"
            "            continue\n"
            "        if i == 5:\n"
            "            continue\n"
            "        s1 += 10\n"
            "    s1 += i\n"
            "s2 = 0\n"
            "for j in range(10, 0, -2):\n"
            "    if j < 9:\n"
            "        s2 += 1\n"
            "        if j == 4:\n"
            "            continue\n"
            "        if j == 2:\n"
            "            break\n"
            "        s2 += 5\n"
            "    s2 += j\n"
            "write(s1, \"cell1\", 0)\n"
            "write(s2, \"cell1\", 1)\n"
            "print(s1 + s2)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                py_rt, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertNotIn("UNSTRUCTURED REGION", py_rt)
                self.assertTrue(rt_run.halted)

    def test_f1_nested_loops_and_loop_var_reassignment_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def compute(n):\n"
            "    acc = 0\n"
            "    for i in range(n):\n"
            "        if i > 0:\n"
            "            if i == 1:\n"
            "                i = 2\n"
            "                continue\n"
            "            acc += 10\n"
            "        for j in range(4):\n"
            "            if j > 0:\n"
            "                acc += 1\n"
            "                if j == 2:\n"
            "                    continue\n"
            "            acc += i + j\n"
            "    return acc\n"
            "res = compute(6)\n"
            "write(res, \"cell1\", 0)\n"
            "print(res)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                py_rt, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertNotIn("UNSTRUCTURED REGION", py_rt)
                self.assertTrue(rt_run.halted)

    def test_f1_multi_branch_continue_and_func_calls_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def scale(v):\n"
            "    return v * 2 + 1\n"
            "def run(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        v = scale(i)\n"
            "        if i % 2 == 0:\n"
            "            if i == 4:\n"
            "                continue\n"
            "            s += v\n"
            "        else:\n"
            "            if i == 3:\n"
            "                continue\n"
            "            s += v * 2\n"
            "        if s > 50:\n"
            "            break\n"
            "    return s\n"
            "out = run(8)\n"
            "write(out, \"cell1\", 0)\n"
            "print(out)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                py_rt, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertNotIn("UNSTRUCTURED REGION", py_rt)
                self.assertNotIn("__retval_scale", py_rt)
                self.assertNotIn("__retval_run", py_rt)
                self.assertTrue(rt_run.halted)

    def test_f1_return_expressions_and_dynamic_fallback_jvm(self):
        src = (
            "from mlog import print, read, stop, write\n"
            "write(7, \"cell1\", 0)\n"
            "write(11, \"cell1\", 1)\n"
            "def pair_sum(x):\n"
            "    return x * 3 + 1\n"
            "def pick(idx):\n"
            "    if idx < 0:\n"
            "        return -idx\n"
            "    if idx == 0:\n"
            "        return read(\"cell1\", 0) + 2\n"
            "    return pair_sum(read(\"cell1\", 1)) + 5\n"
            "def dyn_loop(a, b, step):\n"
            "    s = 0\n"
            "    for i in range(a, b, step):\n"
            "        if i > 0:\n"
            "            s += 1\n"
            "            if i == 2:\n"
            "                continue\n"
            "        s += i\n"
            "    return s\n"
            "r1 = pick(-4)\n"
            "r2 = pick(0)\n"
            "r3 = pick(1)\n"
            "r4 = dyn_loop(0, 6, 1)\n"
            "print(r1 + r2 + r3 + r4)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                _py_rt, _, rt_run = self._assert_roundtrip_jvm(src, optimize=opt)
                self.assertEqual(rt_run.vars.get("r1"), 4.0)
                self.assertEqual(rt_run.vars.get("r2"), 9.0)
                self.assertEqual(rt_run.vars.get("r3"), 39.0)
                self.assertEqual(rt_run.vars.get("r4"), 18.0)
                self.assertTrue(rt_run.halted)


if __name__ == "__main__":
    unittest.main()

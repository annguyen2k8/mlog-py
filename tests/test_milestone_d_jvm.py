"""Mindustry v160.7 JVM differential tests for Milestone D1 decompiler roundtrip correctness."""

import unittest

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneDDecompilerJVM(unittest.TestCase):
    """Verify decompile -> recompile -> JVM execution parity against original compiled/raw MLOG."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(self, mlog_text: str, allow_functions: bool = True, max_steps: int = 10000):
        orig_run = run_with_mindustry(mlog_text, max_steps=max_steps)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{mlog_text}")

        py_rt = decompile(mlog_text)
        res_rt = compile_py(py_rt, allow_functions=allow_functions, optimize=False, validate=True)
        rt_run = run_with_mindustry(res_rt.mlog, max_steps=max_steps)
        self.assertTrue(rt_run.success, f"Roundtrip JVM failed: {rt_run.message}\n{py_rt}\n{res_rt.mlog}")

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
        self.assertEqual(orig_vars, rt_vars, f"Vars mismatch:\nPY:\n{py_rt}\nMLOG:\n{res_rt.mlog}")
        self.assertEqual(orig_run.halted, rt_run.halted)
        self.assertEqual(orig_run.memory, rt_run.memory)
        self.assertEqual(orig_run.text_buffer, rt_run.text_buffer)
        return py_rt, orig_run, rt_run

    def test_d11_for_range_expr_in_function_and_top_level_jvm(self):
        src = (
            "from mlog import stop, write, read\n"
            "def combine(u, v):\n"
            "    return (u + 2) * (v + 3)\n"
            "write(4, \"cell1\", 0)\n"
            "n = read(\"cell1\", 0)\n"
            "acc = 0\n"
            "for i in range(0, n + 1):\n"
            "    p = (i + 1) * (i + 2)\n"
            "    q = (i + 3) * (i + 4)\n"
            "    if i % 2 == 0:\n"
            "        r = (p + 1) + combine(i, i + 1)\n"
            "    else:\n"
            "        r = (q + 2) + combine(i + 2, i + 3)\n"
            "    acc += p + q + r\n"
            "write(acc, \"cell1\", 1)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                _, _, rt_run = self._assert_roundtrip_jvm(mlog, allow_functions=True)
                self.assertEqual(rt_run.vars.get("acc"), 521.0)
                self.assertEqual(rt_run.memory.get("cell1", {}).get(1), 521.0)
                self.assertTrue(rt_run.halted)

    def test_d11_dynamic_range_zero_and_positive_iterations_jvm(self):
        for n_val, expected in ((-1, 0.0), (0, 0.0), (4, 10.0)):
            src = (
                "from mlog import stop\n"
                "def calc(limit):\n"
                "    s = 0\n"
                "    for i in range(0, limit + 1):\n"
                "        s += i\n"
                "    return s\n"
                f"n = {n_val}\n"
                "res = calc(n)\n"
                "stop()\n"
            )
            for opt in (False, True):
                with self.subTest(n_val=n_val, optimize=opt):
                    mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                    _, _, rt_run = self._assert_roundtrip_jvm(mlog, allow_functions=True)
                    self.assertEqual(rt_run.vars.get("res"), expected)
                    self.assertTrue(rt_run.halted)

    def test_d12_conditional_terminal_branches_around_else_and_eof_jvm(self):
        # Case 1: conditional jump to EOF inside then-body of if/else, both taken and untaken
        for z_val in (0, 1):
            with self.subTest(case="else_boundary", z=z_val):
                mlog = (
                    "set x 1\n"
                    f"set z {z_val}\n"
                    "jump 5 equal x 0\n"
                    "jump 6 equal z 0\n"
                    "jump 6 always 0 0\n"
                    "set y 3\n"
                )
                # Note: running without stop() wraps at EOF; restrict max_steps=6 so single pass is checked
                py, _orig_r, rt_r = self._assert_roundtrip_jvm(mlog, allow_functions=False, max_steps=6)
                self.assertIn("end()", py)

        # Case 2: conditional jump to EOF when stop_address == n_instructions - 1
        for z_val, expected_y in ((0, "null"), (1, 3.0)):
            with self.subTest(case="stop_n_minus_1", z=z_val):
                mlog = (
                    "set x 1\n"
                    f"set z {z_val}\n"
                    "jump 5 equal x 0\n"
                    "jump 6 equal z 0\n"
                    "set a 1\n"
                    "set y 3\n"
                )
                py, _orig_r, rt_r = self._assert_roundtrip_jvm(mlog, allow_functions=False, max_steps=6)
                self.assertEqual(rt_r.vars.get("y"), expected_y)

    def test_d13_nested_loops_break_continue_memory_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "k = 3\n"
            "acc = 0\n"
            "for i in range(1, k + 2):\n"
            "    for j in range(i + 2, 0, -1):\n"
            "        if j == 2:\n"
            "            continue\n"
            "        if i + j > 6:\n"
            "            break\n"
            "        val = i * 10 + j\n"
            "        acc += val\n"
            "        write(val, \"cell1\", i)\n"
            "print(acc)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=False, optimize=opt).mlog
                py, orig_r, rt_r = self._assert_roundtrip_jvm(mlog, allow_functions=False)
                self.assertNotIn("UNSTRUCTURED REGION", py)
                self.assertTrue(rt_r.halted)
                self.assertEqual(orig_r.memory, rt_r.memory)

    def test_d13_functions_return_sites_if_else_and_loops_jvm(self):
        src = (
            "from mlog import print, stop, write\n"
            "def score(a, b):\n"
            "    if a > b:\n"
            "        return a - b\n"
            "    elif a == b:\n"
            "        return 10\n"
            "    else:\n"
            "        return b - a + 1\n"
            "k = 3\n"
            "acc = 0\n"
            "for i in range(1, k + 2):\n"
            "    for j in range(1, i + 2):\n"
            "        val = score(i, j)\n"
            "        acc += val\n"
            "        write(val, \"cell1\", i)\n"
            "print(acc)\n"
            "stop()\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                _, orig_r, rt_r = self._assert_roundtrip_jvm(mlog, allow_functions=True)
                self.assertTrue(rt_r.halted)
                self.assertEqual(orig_r.memory, rt_r.memory)

    def test_d13_unstructured_forward_jump_preserves_jvm_semantics(self):
        mlog = (
            "set i 0\n"
            "set s 0\n"
            "jump 7 greaterThanEq i 4\n"
            "jump 8 equal i 2\n"
            "op add s s i\n"
            "op add i i 1\n"
            "jump 2 always 0 0\n"
            "set out 100\n"
            "stop\n"
        )
        py, _, rt_r = self._assert_roundtrip_jvm(mlog, allow_functions=False)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        self.assertEqual(rt_r.vars.get("s"), 1.0)
        self.assertEqual(rt_r.vars.get("out"), "null")
        self.assertTrue(rt_r.halted)


if __name__ == "__main__":
    unittest.main()

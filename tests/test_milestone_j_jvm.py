"""Mindustry v160.7 JVM differential tests for Milestone J lowering optimizations."""

import unittest

from mlog import compile_py
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneJJVM(unittest.TestCase):
    """Verify Milestone J optimized lowering preserves exact Mindustry v160.7 runtime behavior."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_both_modes_match_jvm(self, src: str, *, allow_functions: bool = False):
        res_f = compile_py(src, allow_functions=allow_functions, optimize=False)
        res_t = compile_py(src, allow_functions=allow_functions, optimize=True)
        run_f = run_with_mindustry(res_f.mlog, max_steps=10000)
        run_t = run_with_mindustry(res_t.mlog, max_steps=10000)
        self.assertTrue(run_f.success, f"optimize=False JVM failed: {run_f.message}\n{res_f.mlog}")
        self.assertTrue(run_t.success, f"optimize=True JVM failed: {run_t.message}\n{res_t.mlog}")

        vars_f = {k: v for k, v in run_f.vars.items() if not k.startswith("__") and not k.startswith("@")}
        vars_t = {k: v for k, v in run_t.vars.items() if not k.startswith("__") and not k.startswith("@")}
        self.assertEqual(vars_t, vars_f)
        self.assertEqual(run_t.memory, run_f.memory)
        self.assertEqual(run_t.text_buffer, run_f.text_buffer)
        self.assertEqual(run_t.halted, run_f.halted)
        return vars_f, run_f

    def test_branchy_arithmetic_and_bitwise_jvm(self):
        lines = ["from mlog import write", "acc = 0", "x = 17", "y = 23"]
        for i in range(20):
            lines.extend([
                f"if (x + {i}) % 3 == 0 and y > {i % 10}:",
                f"    t_{i} = ((x ^ {i + 1}) & 255) + (y * 3 - {i})",
                f"    acc = acc + t_{i}",
                f"    if t_{i} > 50:",
                f"        write(t_{i}, 'cell1', {i % 16})",
                "else:",
                f"    t_{i} = (x << 1) | (y >> 1) + {i}",
                f"    acc = acc ^ t_{i}",
            ])
        vars_f, run_f = self._assert_both_modes_match_jvm("\n".join(lines) + "\n")
        self.assertIn("acc", vars_f)
        self.assertTrue(run_f.halted)

    def test_functions_aliasing_and_boolop_jvm(self):
        src = (
            "from enum import IntEnum\n"
            "from mlog.beta import LocalArray\n"
            "class Mode(IntEnum):\n"
            "    ADD = 1\n"
            "    SUB = 2\n"
            "arr = LocalArray(2, dtype=int, default=3)\n"
            "def combine(a, b, mode):\n"
            "    if mode == Mode.ADD:\n"
            "        return (a + b) * 2\n"
            "    return (a - b) * 3\n"
            "x = 10\n"
            "y = 4\n"
            "a = 10\n"
            "b = 4\n"
            "r1 = combine(b, a, Mode.SUB)\n"
            "r2 = combine(x, arr[1], Mode.ADD)\n"
            "flag = (r1 < 0) and (r2 > 10)\n"
            "r1 = (flag != 0) and (r1 + r2)\n"
        )
        vars_f, _ = self._assert_both_modes_match_jvm(src, allow_functions=True)
        self.assertEqual(vars_f["r1"], 8.0)
        self.assertEqual(vars_f["r2"], 26.0)
        self.assertEqual(vars_f["flag"], 1.0)

    def test_string_escaping_and_raw_intrinsics_jvm(self):
        src = (
            "from mlog import print, printflush, raw, set, op\n"
            's = "ok:\\n\\"1\\\\2\\""\n'
            "x = op('add', 4, 5)\n"
            "set(raw('y'), x)\n"
            "print(s)\n"
            'printflush("message1")\n'
        )
        vars_f, run_f = self._assert_both_modes_match_jvm(src)
        self.assertEqual(vars_f["x"], 9.0)
        self.assertEqual(vars_f["y"], 9.0)
        self.assertEqual(run_f.messages.get("message1"), 'ok:\n"1\\2"')


if __name__ == "__main__":
    unittest.main()

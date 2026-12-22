"""Mindustry v160.7 JVM differential tests for Milestone K intrinsics and optimizer."""

import ast
import unittest

from mlog import compile_py, decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)
from mlog.optimizer import IROptimizerPipeline


class TestMilestoneKJVM(unittest.TestCase):
    """Verify Milestone K intrinsic dispatch and optimizer outputs on Mindustry v160.7 JVM."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_opt_parity_jvm(self, src: str, *, allow_functions: bool = False):
        res_f = compile_py(src, allow_functions=allow_functions, optimize=False, validate=True)
        res_t = compile_py(src, allow_functions=allow_functions, optimize=True, validate=True)
        self.assertEqual(IROptimizerPipeline().optimize(res_t.ir), res_t.ir)
        for node in res_t.ir:
            self.assertIsNotNone(node.loc)

        run_f = run_with_mindustry(res_f.mlog, max_steps=50000)
        run_t = run_with_mindustry(res_t.mlog, max_steps=50000)
        self.assertTrue(run_f.success, f"optimize=False JVM failed: {run_f.message}\n{res_f.mlog}")
        self.assertTrue(run_t.success, f"optimize=True JVM failed: {run_t.message}\n{res_t.mlog}")

        vf = {k: v for k, v in run_f.vars.items() if not k.startswith("__") and not k.startswith("@")}
        vt = {k: v for k, v in run_t.vars.items() if not k.startswith("__") and not k.startswith("@")}
        self.assertEqual(vt, vf)
        self.assertEqual(run_t.memory, run_f.memory)
        self.assertEqual(run_t.text_buffer, run_f.text_buffer)
        self.assertEqual(run_t.halted, run_f.halted)
        return res_f, res_t, run_f, run_t

    def test_user_defined_raw_function_execution_jvm(self):
        src = (
            "from mlog import op, print, stop\n"
            "def raw(x):\n"
            "    return x * 2 + 1\n"
            "def helper(a):\n"
            "    return raw(a) + 3\n"
            "v1 = raw(5)\n"
            "v2 = helper(4)\n"
            "v3 = op('add', raw(2), 10)\n"
            "i = 0\n"
            "acc = 0\n"
            "while raw(i) < 7:\n"
            "    acc = acc + raw(i)\n"
            "    i = i + 1\n"
            "print(raw(6))\n"
            "print(':')\n"
            "print(acc)\n"
            "stop()\n"
        )
        _, _, run_f, run_t = self._assert_opt_parity_jvm(src, allow_functions=True)
        self.assertEqual(run_f.vars["v1"], 11.0)
        self.assertEqual(run_f.vars["v2"], 12.0)
        self.assertEqual(run_f.vars["v3"], 15.0)
        # raw(0)=1, raw(1)=3, raw(2)=5 -> sum=9; raw(3)=7 stops loop
        self.assertEqual(run_f.vars["acc"], 9.0)
        self.assertEqual(run_f.text_buffer, "13:9")
        self.assertEqual(run_t.text_buffer, "13:9")
        self.assertTrue(run_f.halted)

    def test_shadowed_intrinsics_len_min_sensor_and_param_raw_jvm(self):
        src = (
            "from mlog import print, stop\n"
            "def len(a, b):\n"
            "    return a * 10 + b\n"
            "def min(x):\n"
            "    return x + 100\n"
            "def sensor(x):\n"
            "    return x * 3\n"
            "out = len(2, 5) + min(4) + sensor(7)\n"
            "print(out)\n"
            "stop()\n"
        )
        _, _, run_f, _ = self._assert_opt_parity_jvm(src, allow_functions=True)
        self.assertEqual(run_f.vars["out"], 150.0)
        self.assertEqual(run_f.text_buffer, "150")

        # Parameter named `raw` + module-level `raw()` escape hatch + `raw = raw('@time')`
        src_param = (
            "from mlog import print, raw, stop\n"
            "def bump(raw):\n"
            "    return raw + 10\n"
            "a = bump(5)\n"
            "tok = raw('@copper')\n"
            "raw = raw('@time')\n"
            "print(a)\n"
            "print(tok)\n"
            "stop()\n"
        )
        _, _, run_p, _ = self._assert_opt_parity_jvm(src_param, allow_functions=True)
        self.assertEqual(run_p.vars["a"], 15.0)
        self.assertEqual(run_p.vars["tok"], "copper")
        self.assertEqual(run_p.text_buffer, "15copper")

    def test_decompile_and_recompile_def_raw_roundtrip_jvm(self):
        src = (
            "from mlog import print, stop\n"
            "def raw(x):\n"
            "    return x + 2\n"
            "z = raw(5)\n"
            "print(z)\n"
            "stop()\n"
        )
        orig = compile_py(src, allow_functions=True, optimize=False, validate=True).mlog
        orig_run = run_with_mindustry(orig, max_steps=10000)
        self.assertTrue(orig_run.success)

        py_rt = decompile(orig)
        ast.parse(py_rt)
        self.assertIn("def raw(", py_rt)
        rt_mlog = compile_py(py_rt, allow_functions=True, optimize=True, validate=True).mlog
        rt_run = run_with_mindustry(rt_mlog, max_steps=10000)
        self.assertTrue(rt_run.success)
        self.assertEqual(rt_run.vars.get("z"), 7.0)
        self.assertEqual(rt_run.text_buffer, orig_run.text_buffer)

    def test_optimizer_parity_across_stress_workloads_jvm(self):
        # Branchy + Temp-heavy + Function-heavy + Enum-heavy + Raw-heavy
        lb_lines = ["from mlog import write", "acc = 0", "x = 17", "y = 23"]
        for i in range(45):
            lb_lines.extend([
                f"if (x + {i}) % 3 == 0 and y > {i % 10}:",
                f"    t_{i} = ((x ^ {i + 1}) & 255) + (y * 3 - {i})",
                f"    acc = acc + t_{i}",
                f"    if t_{i} > 50:",
                f"        write(t_{i}, 'cell1', {i % 16})",
                "else:",
                f"    t_{i} = (x << 1) | (y >> 1) + {i}",
                f"    acc = acc ^ t_{i}",
            ])
        _, _, run_lb_f, run_lb_t = self._assert_opt_parity_jvm("\n".join(lb_lines) + "\n")
        self.assertEqual(run_lb_t.message, run_lb_f.message)
        self.assertEqual(run_lb_t.ticks, run_lb_f.ticks)

        th_lines = ["a = 3", "b = 5", "c = 7", "d = 11", "out = 0"]
        for i in range(30):
            th_lines.append(
                f"r_{i} = ((a + {i + 1}) * (b - {i % 4 + 1}) + (c ^ {i + 2}) * (d | 1)) - ((a & 7) + (b << 1) + (c + d))"
            )
            th_lines.append(f"out = out + r_{i}")
        res_th_f, res_th_t, run_th_f, run_th_t = self._assert_opt_parity_jvm("\n".join(th_lines) + "\n")
        self.assertEqual(run_th_t.message, run_th_f.message)
        self.assertEqual(run_th_t.ticks, run_th_f.ticks)
        # Verify temp register reuse actually reduced unique __tmp registers on temp_heavy_30
        self.assertLess(
            len({tok for ln in res_th_t.mlog.splitlines() for tok in ln.split() if tok.startswith("__tmp")}),
            len({tok for ln in res_th_f.mlog.splitlines() for tok in ln.split() if tok.startswith("__tmp")}),
        )

        fh_lines = [
            "from enum import IntEnum",
            "class Mode(IntEnum):",
            "    A = 1",
            "    B = 2",
            "    C = 3",
        ]
        for i in range(10):
            fh_lines.extend([
                f"def fn_{i}(x, y):",
                f"    t = (x + {i + 1}) * (y + Mode.B)",
                f"    if t > 10:",
                f"        return t + Mode.A",
                f"    return t - Mode.C",
            ])
        fh_lines.append("acc = 1")
        for i in range(10):
            fh_lines.append(f"acc = fn_{i}(acc, {i + 2})")
        _, _, run_fh_f, run_fh_t = self._assert_opt_parity_jvm("\n".join(fh_lines) + "\n", allow_functions=True)
        self.assertEqual(run_fh_t.message, run_fh_f.message)
        self.assertEqual(run_fh_t.ticks, run_fh_f.ticks)


if __name__ == "__main__":
    unittest.main()

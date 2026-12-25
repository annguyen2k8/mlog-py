"""Mindustry v160.7 JVM differential verification tests for Milestone C IR Optimizer."""

import unittest
from pathlib import Path

from mlog import compile_py
from mlog.decompiler import decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


def _extract_steps(run_res) -> int:
    msg = run_res.message or ""
    if ":" in msg:
        return int(msg.split(":", 1)[1])
    return 0


class TestMilestoneCJVM(unittest.TestCase):
    """JVM differential verification comparing optimize=False vs optimize=True and decompiler roundtrip."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _verify_equiv(self, source: str, allow_functions: bool = True, max_steps: int = 10000):
        res_base = compile_py(source, allow_functions=allow_functions, optimize=False)
        res_opt = compile_py(source, allow_functions=allow_functions, optimize=True)

        run_base = run_with_mindustry(res_base.mlog, max_steps=max_steps)
        run_opt = run_with_mindustry(res_opt.mlog, max_steps=max_steps)

        self.assertTrue(run_base.success, f"Baseline JVM failed: {run_base.message}\n{res_base.mlog}")
        self.assertTrue(run_opt.success, f"Optimized JVM failed: {run_opt.message}\n{res_opt.mlog}")

        vars_base = {k: v for k, v in run_base.vars.items() if not k.startswith("__") and not k.startswith("@")}
        vars_opt = {k: v for k, v in run_opt.vars.items() if not k.startswith("__") and not k.startswith("@")}
        self.assertEqual(vars_base, vars_opt, f"Vars mismatch:\nBASE:\n{res_base.mlog}\nOPT:\n{res_opt.mlog}")
        self.assertEqual(run_base.halted, run_opt.halted)
        self.assertEqual(run_base.text_buffer, run_opt.text_buffer)
        self.assertEqual(run_base.memory, run_opt.memory)

        # Decompiler roundtrip must also execute identically
        py_rt = decompile(res_opt.mlog)
        mlog_rt = compile_py(py_rt, allow_functions=allow_functions, optimize=False).mlog
        run_rt = run_with_mindustry(mlog_rt, max_steps=max_steps)
        self.assertTrue(run_rt.success, f"Roundtrip JVM failed: {run_rt.message}\n{py_rt}\n{mlog_rt}")
        vars_rt = {
            k: v
            for k, v in run_rt.vars.items()
            if not k.startswith("__") and not k.startswith("@") and not k.startswith("tmp_val_")
        }
        self.assertEqual(vars_opt, vars_rt)
        self.assertEqual(run_opt.halted, run_rt.halted)
        self.assertEqual(run_opt.text_buffer, run_rt.text_buffer)
        self.assertEqual(run_opt.memory, run_rt.memory)

        return res_base, res_opt, run_base, run_opt

    def test_c1_fallthrough_empty_else_and_loops_jvm(self):
        src = (
            "from mlog import stop\n"
            "x = 0\n"
            "for i in range(6):\n"
            "    if i % 2 == 0:\n"
            "        x += i\n"
            "    else:\n"
            "        pass\n"
            "j = 0\n"
            "acc = 0\n"
            "while True:\n"
            "    j += 1\n"
            "    acc += j\n"
            "    if j < 4:\n"
            "        continue\n"
            "    break\n"
            "stop()\n"
        )
        res_base, res_opt, _, run_opt = self._verify_equiv(src)
        self.assertTrue(run_opt.halted)
        self.assertEqual(run_opt.vars.get("x"), 6.0)
        self.assertEqual(run_opt.vars.get("acc"), 10.0)
        self.assertLess(
            len(res_opt.mlog.strip().splitlines()),
            len(res_base.mlog.strip().splitlines()),
        )

    def test_c2_jump_threading_nested_branches_and_loop_break_continue_jvm(self):
        src = (
            "from mlog import stop\n"
            "out = 0\n"
            "for flag in range(2):\n"
            "    for a in range(3):\n"
            "        if flag == 1:\n"
            "            if a == 0:\n"
            "                out += 1\n"
            "            elif a == 1:\n"
            "                out += 10\n"
            "            else:\n"
            "                for k in range(4):\n"
            "                    if k == 1:\n"
            "                        continue\n"
            "                    if k == 3:\n"
            "                        break\n"
            "                    out += k\n"
            "        else:\n"
            "            out += 100\n"
            "stop()\n"
        )
        _, _, run_base, run_opt = self._verify_equiv(src)
        self.assertTrue(run_opt.halted)
        self.assertEqual(run_opt.vars.get("out"), 313.0)
        # Threading eliminates intermediate jump hops on dynamic path
        self.assertLess(_extract_steps(run_opt), _extract_steps(run_base))

    def test_c3_temp_propagation_calls_and_special_registers_jvm(self):
        src = (
            "from mlog import raw, read, stop, write\n"
            "def sq(v):\n"
            "    return v * v\n"
            "a = 3\n"
            "b = 4\n"
            "r1 = sq(a) + 5\n"
            "r2 = sq(a) + sq(b)\n"
            "write(r1, \"cell1\", 0)\n"
            "c = read(\"cell1\", 0) + 10\n"
            "t0 = raw(\"@tick\")\n"
            "t1 = raw(\"@tick\")\n"
            "dt = t1 - t0\n"
            "stop()\n"
        )
        res_base, res_opt, run_base, run_opt = self._verify_equiv(src)
        self.assertTrue(run_opt.halted)
        self.assertEqual(run_opt.vars.get("r1"), 14.0)
        self.assertEqual(run_opt.vars.get("r2"), 25.0)
        self.assertEqual(run_opt.vars.get("c"), 24.0)
        self.assertLess(
            len(res_opt.mlog.strip().splitlines()),
            len(res_base.mlog.strip().splitlines()),
        )
        self.assertLess(_extract_steps(run_opt), _extract_steps(run_base))

    def test_c4_temp_reuse_loops_calls_and_branches_jvm(self):
        src_rt = (
            "from mlog import stop\n"
            "def combine(u, v):\n"
            "    return (u + 2) * (v + 3)\n"
            "n = 5\n"
            "acc = 0\n"
            "for i in range(n):\n"
            "    p = (i + 1) * (i + 2)\n"
            "    q = (i + 3) * (i + 4)\n"
            "    if i % 2 == 0:\n"
            "        r = (p + 1) + combine(i, i + 1)\n"
            "    else:\n"
            "        r = (q + 2) + combine(i + 2, i + 3)\n"
            "    acc += p + q + r\n"
            "stop()\n"
        )
        res_base, res_opt, _, run_opt = self._verify_equiv(src_rt)
        self.assertTrue(run_opt.halted)
        self.assertEqual(run_opt.vars.get("acc"), 521.0)
        base_tmps = {t for t in res_base.mlog.split() if t.startswith("__tmp")}
        opt_tmps = {t for t in res_opt.mlog.split() if t.startswith("__tmp")}
        self.assertLess(len(opt_tmps), len(base_tmps))

        # Also verify loop-carried dynamic range bound temp (n + 1) on JVM directly
        src_dyn_bound = src_rt.replace("n = 5\nacc = 0\nfor i in range(n):", "n = 4\nacc = 0\nfor i in range(0, n + 1):")
        res_b2 = compile_py(src_dyn_bound, allow_functions=True, optimize=False)
        res_o2 = compile_py(src_dyn_bound, allow_functions=True, optimize=True)
        r_b2 = run_with_mindustry(res_b2.mlog, max_steps=10000)
        r_o2 = run_with_mindustry(res_o2.mlog, max_steps=10000)
        self.assertTrue(r_b2.success and r_o2.success)
        self.assertEqual(r_b2.vars.get("acc"), 521.0)
        self.assertEqual(r_o2.vars.get("acc"), 521.0)

    def test_c4_array_fill_and_temp_heavy_arithmetic_jvm(self):
        src = (
            "from mlog import stop\n"
            "from mlog.beta import BlockArray\n"
            'mem = BlockArray("cell1", 16, dtype=int)\n'
            "mem.fill(7)\n"
            "x = 3\n"
            "y = 5\n"
            "s = 0\n"
            "for i in range(8):\n"
            "    mem[i] = (i + x) * (i + y) + (i * 2 + 1)\n"
            "    s += mem[i]\n"
            "stop()\n"
        )
        res_base, res_opt, _, run_opt = self._verify_equiv(src)
        self.assertTrue(run_opt.halted)
        base_tmps = {t for t in res_base.mlog.split() if t.startswith("__tmp")}
        opt_tmps = {t for t in res_opt.mlog.split() if t.startswith("__tmp")}
        self.assertLess(len(opt_tmps), len(base_tmps))

    def test_examples_compiler_optimize_equiv_jvm(self):
        examples_dir = Path(__file__).resolve().parent.parent / "examples" / "compiler"
        for py_file in sorted(examples_dir.glob("*.py")):
            if py_file.name == "roundtrip_demo.py":
                continue
            with self.subTest(example=py_file.name):
                src = py_file.read_text(encoding="utf-8")
                res_b = compile_py(src, filename=str(py_file), allow_functions=True, optimize=False)
                res_o = compile_py(src, filename=str(py_file), allow_functions=True, optimize=True)
                jb = run_with_mindustry(res_b.mlog, max_steps=10000)
                jo = run_with_mindustry(res_o.mlog, max_steps=10000)
                self.assertTrue(jb.success, jb.message)
                self.assertTrue(jo.success, jo.message)
                vb = {k: v for k, v in jb.vars.items() if not k.startswith("__") and not k.startswith("@")}
                vo = {k: v for k, v in jo.vars.items() if not k.startswith("__") and not k.startswith("@")}
                self.assertEqual(vb, vo)
                self.assertEqual(jb.halted, jo.halted)
                self.assertEqual(jb.memory, jo.memory)
                self.assertEqual(jb.text_buffer, jo.text_buffer)


if __name__ == "__main__":
    unittest.main()

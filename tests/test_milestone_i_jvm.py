"""Mindustry v160.7 JVM differential tests for Milestone I lexical-scope DSL symbol resolution."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneIJVM(unittest.TestCase):
    """Verify Milestone I decompile/sourcemap -> recompile -> Mindustry v160.7 execution parity."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(
        self, mlog_text: str, *, content_aware: bool = False, debug: bool = False
    ):
        orig_run = run_with_mindustry(mlog_text, max_steps=10000)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{mlog_text}")

        py = decompile(mlog_text, content_aware=content_aware, debug=debug)
        sm_py, sm = decompile_with_source_map(
            mlog_text, content_aware=content_aware, debug=debug
        )
        self.assertEqual(py, sm_py)
        ast.parse(sm_py)
        compile(sm_py, "<milestone_i_jvm>", "exec")

        n_instrs = len([line for line in mlog_text.strip().splitlines() if line.strip()])
        self.assertEqual(sm.missing_addresses(n_instrs, include_coarse=True), [])

        rt_mlog = compile_py(sm_py, allow_functions=True, optimize=False, validate=True).mlog
        rt_run = run_with_mindustry(rt_mlog, max_steps=10000)
        self.assertTrue(rt_run.success, f"Roundtrip JVM failed: {rt_run.message}\n{sm_py}\n{rt_mlog}")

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
        self.assertEqual(rt_vars, orig_vars, f"Vars mismatch:\n{sm_py}\n{rt_mlog}")
        self.assertEqual(rt_run.text_buffer, orig_run.text_buffer)
        self.assertEqual(rt_run.halted, orig_run.halted)
        return sm_py, sm, rt_run

    def test_param_and_local_shadow_raw_with_module_raw_jvm(self):
        src = (
            "from mlog import print, raw, stop\n"
            "def calc(raw, n):\n"
            "    acc = raw\n"
            "    for i in range(n):\n"
            "        if i > 0:\n"
            "            acc += i\n"
            "    return acc\n"
            "def local_shadow(x):\n"
            "    raw = x * 2\n"
            "    return raw + 1\n"
            "a = calc(10, 4)\n"
            "b = local_shadow(3)\n"
            'tok = raw("@copper")\n'
            "print(a + b)\n"
            "print(tok)\n"
            "stop()\n"
        )
        orig_mlog = compile_py(src, allow_functions=True, optimize=False, validate=True).mlog
        for debug in (False, True):
            with self.subTest(debug=debug):
                sm_py, _, rt_run = self._assert_roundtrip_jvm(
                    orig_mlog, content_aware=False, debug=debug
                )
                self.assertEqual(sm_py.splitlines()[0], "from mlog import print, raw, stop")
                self.assertEqual(rt_run.vars.get("a"), 16.0)
                self.assertEqual(rt_run.vars.get("b"), 7.0)
                self.assertEqual(rt_run.vars.get("tok"), "copper")
                self.assertEqual(rt_run.text_buffer, "23copper")

    def test_param_items_alongside_module_printchar_jvm(self):
        mlog_text = (
            "jump 3 always 0 0\n"
            "op add __retval_inc Items 1\n"
            "set @counter __ret_inc\n"
            "set Items 5\n"
            "set __ret_inc 6\n"
            "jump 1 always 0 0\n"
            "set out __retval_inc\n"
            "print out\n"
            "printchar @copper\n"
            "stop\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                sm_py, _, rt_run = self._assert_roundtrip_jvm(
                    mlog_text, content_aware=content_aware
                )
                header = sm_py.splitlines()[0]
                if content_aware:
                    self.assertEqual(header, "from mlog import content, print, printchar, stop")
                else:
                    self.assertEqual(header, "from mlog import Items, print, printchar, stop")
                self.assertEqual(rt_run.vars.get("out"), 6.0)

    def test_user_defined_sensor_and_main_functions_with_intrinsics_jvm(self):
        src = (
            "from mlog import print, stop\n"
            "def sensor(x):\n"
            "    return x * 2\n"
            "def main(y):\n"
            "    return sensor(y) + 1\n"
            "res = main(5)\n"
            "print(res)\n"
            "stop()\n"
        )
        orig_mlog = compile_py(src, allow_functions=True, optimize=False, validate=True).mlog
        sm_py, _, rt_run = self._assert_roundtrip_jvm(orig_mlog, content_aware=True)
        self.assertEqual(sm_py.splitlines()[0], "from mlog import print, stop")
        self.assertEqual(rt_run.vars.get("res"), 11.0)
        self.assertEqual(rt_run.text_buffer, "11")


if __name__ == "__main__":
    unittest.main()

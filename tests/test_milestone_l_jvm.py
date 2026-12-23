"""Mindustry v160.7 JVM differential tests for Milestone L scope-aware content resolution."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneLJVM(unittest.TestCase):
    """Verify Milestone L decompile/sourcemap -> recompile -> Mindustry v160.7 parity."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(
        self, mlog_text: str, *, content_aware: bool = True, debug: bool = False
    ):
        orig_run = run_with_mindustry(mlog_text, max_steps=10000)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{mlog_text}")

        py = decompile(mlog_text, content_aware=content_aware, debug=debug)
        sm_py, sm = decompile_with_source_map(
            mlog_text, content_aware=content_aware, debug=debug
        )
        self.assertEqual(py, sm_py)
        ast.parse(sm_py)
        compile(sm_py, "<milestone_l_jvm>", "exec")

        n_instrs = len([ln for ln in mlog_text.strip().splitlines() if ln.strip()])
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

    def test_param_content_isolated_from_sibling_and_module_jvm(self):
        src = (
            "from mlog import content, print, printchar, stop\n"
            "def f(content):\n"
            "    return content * 2 + 1\n"
            "def g(x):\n"
            "    printchar(content.items.copper)\n"
            "    return x + 10\n"
            "a = f(4)\n"
            "b = g(5)\n"
            "print(a + b)\n"
            "printchar(content.items.lead)\n"
            "stop()\n"
        )
        orig_mlog = compile_py(src, allow_functions=True, optimize=False, validate=True).mlog
        for debug in (False, True):
            with self.subTest(debug=debug):
                sm_py, _, rt_run = self._assert_roundtrip_jvm(
                    orig_mlog, content_aware=True, debug=debug
                )
                header = sm_py.splitlines()[0]
                self.assertEqual(header, "from mlog import content, print, printchar, stop")
                self.assertIn("content.items.copper", sm_py)
                self.assertIn("content.items.lead", sm_py)
                self.assertEqual(rt_run.vars.get("a"), 9.0)
                self.assertEqual(rt_run.vars.get("b"), 15.0)
                self.assertIn("24", rt_run.text_buffer)

    def test_param_content_with_printchar_in_same_and_sibling_fn_jvm(self):
        mlog_text = (
            "jump 6 always 0 0\n"
            "printchar @copper\n"
            "op add __retval_f content 3\n"
            "set @counter __ret_f\n"
            "printchar @silicon\n"
            "set @counter __ret_g\n"
            "set content 7\n"
            "set __ret_f 9\n"
            "jump 1 always 0 0\n"
            "set out __retval_f\n"
            "set __ret_g 12\n"
            "jump 4 always 0 0\n"
            "print out\n"
            "printchar @lead\n"
            "stop\n"
        )
        sm_py, _, rt_run = self._assert_roundtrip_jvm(mlog_text, content_aware=True)
        header = sm_py.splitlines()[0]
        self.assertEqual(header, "from mlog import Items, content, print, printchar, stop")
        fn_f = sm_py.split("def f(content):")[1].split("def g():")[0]
        self.assertIn("Items.copper", fn_f)
        self.assertNotIn("content.items.copper", fn_f)
        fn_g = sm_py.split("def g():")[1].split("\nout =")[0]
        self.assertIn("content.items.silicon", fn_g)
        self.assertIn("content.items.lead", sm_py)
        self.assertEqual(rt_run.vars.get("out"), 10.0)


if __name__ == "__main__":
    unittest.main()

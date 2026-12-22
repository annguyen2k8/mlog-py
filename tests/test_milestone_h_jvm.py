"""Mindustry v160.7 JVM differential tests for Milestone H SourceMap & DSL import parity."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneHJVM(unittest.TestCase):
    """Verify decompile_with_source_map -> recompile -> Mindustry v160.7 execution parity."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_sourcemap_roundtrip_jvm(self, mlog_text: str, *, content_aware: bool = False):
        orig_run = run_with_mindustry(mlog_text, max_steps=10000)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{mlog_text}")

        py = decompile(mlog_text, content_aware=content_aware)
        sm_py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
        self.assertEqual(py, sm_py)
        ast.parse(sm_py)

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

    def test_raw_tokens_in_function_if_while_and_printchar_jvm(self):
        mlog_text = (
            "jump 6 always 0 0\n"
            "set tmp @copper\n"
            "op strictEqual eq tmp @copper\n"
            "set __retval_chk eq\n"
            "set @counter __ret_chk\n"
            "set @counter __ret_chk\n"
            "set i 0\n"
            "set acc 0\n"
            "jump 14 greaterThanEq i 3\n"
            "set __ret_chk 11\n"
            "jump 1 always 0 0\n"
            "set ok __retval_chk\n"
            "op add acc acc ok\n"
            "op add i i 1\n"
            "jump 8 always 0 0\n"
            "printchar @copper\n"
            "print acc\n"
            "stop\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                sm_py, _, rt_run = self._assert_sourcemap_roundtrip_jvm(
                    mlog_text, content_aware=content_aware
                )
                header = sm_py.splitlines()[0]
                if content_aware:
                    self.assertIn("content", header)
                else:
                    self.assertIn("Items", header)
                    self.assertIn("raw", header)
                self.assertEqual(rt_run.vars.get("acc"), 3.0)
                self.assertEqual(rt_run.vars.get("tmp"), "copper")

    def test_raw_in_unstructured_and_content_shadowed_jvm(self):
        mlog_unstructured = (
            "set content 7\n"
            "jump 3 lessThan content 5\n"
            "set tok @copper\n"
            "jump 5 always 0 0\n"
            "set tok @lead\n"
            "jump 2 lessThan content 0\n"
            "print content\n"
            "print tok\n"
            "stop\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                sm_py, _, rt_run = self._assert_sourcemap_roundtrip_jvm(
                    mlog_unstructured, content_aware=content_aware
                )
                header = sm_py.splitlines()[0]
                self.assertIn("raw", header)
                self.assertNotIn("content", header)
                self.assertIn("# [UNSTRUCTURED REGION]:", sm_py)
                self.assertEqual(rt_run.vars.get("content"), 7.0)
                self.assertEqual(rt_run.vars.get("tok"), "copper")


if __name__ == "__main__":
    unittest.main()

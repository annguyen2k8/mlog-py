"""Mindustry v160.7 JVM differential tests for Milestone G2 DSL symbol collision roundtrips."""

import unittest

from mlog import compile_py, decompile
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestMilestoneGJVM(unittest.TestCase):
    """Verify decompile -> recompile -> Mindustry v160.7 execution parity for Milestone G."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(self, src: str, content_aware: bool = False):
        orig_mlog = compile_py(src, allow_functions=True, optimize=False, validate=True).mlog
        orig_run = run_with_mindustry(orig_mlog, max_steps=10000)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{orig_mlog}")

        py_rt = decompile(orig_mlog, content_aware=content_aware)
        self.assertNotIn("from mlog import main", py_rt)
        rt_mlog = compile_py(py_rt, allow_functions=True, optimize=False, validate=True).mlog
        rt_run = run_with_mindustry(rt_mlog, max_steps=10000)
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
        self.assertEqual(rt_vars, orig_vars)
        self.assertEqual(rt_run.text_buffer, orig_run.text_buffer)

    def test_user_defined_main_function_roundtrip_jvm(self):
        src = (
            "from mlog import print, stop\n"
            "def main(a, b):\n"
            "    total = 0\n"
            "    for i in range(a, b):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        total += i\n"
            "    return total\n"
            "ans = main(0, 6)\n"
            "print(ans)\n"
            "stop()\n"
        )
        self._assert_roundtrip_jvm(src)

    def test_user_defined_main_and_content_functions_content_aware_jvm(self):
        src = (
            "from mlog import lookup, Items, print, stop\n"
            "def main(x):\n"
            "    return x * 2\n"
            "def beta(x):\n"
            "    return x + 3\n"
            "v = beta(main(4))\n"
            "item_ref = Items.copper\n"
            "print(v)\n"
            "stop()\n"
        )
        self._assert_roundtrip_jvm(src, content_aware=True)


if __name__ == "__main__":
    unittest.main()

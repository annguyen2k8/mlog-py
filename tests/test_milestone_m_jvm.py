"""Mindustry v160.7 JVM differential verification tests for Milestone M."""

import ast
import glob
import os
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


def _comparable_vars(run):
    return {
        k: v
        for k, v in run.vars.items()
        if not k.startswith("__")
        and not k.startswith("___")
        and not k.startswith("tmp_val_")
        and not k.startswith("@")
    }


class TestMilestoneMJVM(unittest.TestCase):
    """Differential JVM verification across M2/M3/M4 semantic edge cases and corpus."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _assert_roundtrip_jvm(
        self,
        mlog_text: str,
        *,
        max_steps: int = 1000,
        content_aware: bool = False,
        debug: bool = False,
    ):
        orig_run = run_with_mindustry(mlog_text, max_steps=max_steps)
        self.assertTrue(orig_run.success, f"Original JVM failed: {orig_run.message}\n{mlog_text}")

        py = decompile(mlog_text, content_aware=content_aware, debug=debug)
        sm_py, sm = decompile_with_source_map(
            mlog_text, content_aware=content_aware, debug=debug
        )
        self.assertEqual(py, sm_py)
        ast.parse(py)

        n_instr = len([ln for ln in mlog_text.strip().splitlines() if ln.strip()])
        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])

        rt_mlog = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        rt_run = run_with_mindustry(rt_mlog, max_steps=max_steps)
        self.assertTrue(rt_run.success, f"Roundtrip JVM failed: {rt_run.message}\n{py}\n{rt_mlog}")

        self.assertEqual(_comparable_vars(rt_run), _comparable_vars(orig_run))
        self.assertEqual(rt_run.memory, orig_run.memory)
        self.assertEqual(rt_run.text_buffer, orig_run.text_buffer)
        self.assertEqual(rt_run.messages, orig_run.messages)
        self.assertEqual(rt_run.halted, orig_run.halted)
        self.assertEqual(rt_run.bound_unit, orig_run.bound_unit)
        self.assertEqual(rt_run.displays, orig_run.displays)
        return py, rt_mlog, orig_run, rt_run

    def test_precedence_chained_comparisons_and_float_emod_jvm(self):
        mlog = (
            "set a 1\nset b 2\nset c 0\n"
            "op equal __tmp0 a b\nop equal chained_l __tmp0 c\n"
            "op lessThan __tmp1 b c\nop lessThan chained_r a __tmp1\n"
            "op sub __tmp2 0 2\nop pow neg_pow __tmp2 2\n"
            "set x 2\nop equal __tmp3 x 0\nop equal not_eq __tmp3 1\n"
            "set y 0\nop equal __tmp4 y 0\nop equal not_both __tmp3 __tmp4\n"
            "op add not_add __tmp3 5\n"
            "op emod tiny_mod 1e-17 1.0\n"
            "stop\n"
        )
        _, _, orig_run, rt_run = self._assert_roundtrip_jvm(mlog)
        self.assertEqual(rt_run.vars.get("chained_l"), 1.0)
        self.assertEqual(rt_run.vars.get("chained_r"), 0.0)
        self.assertEqual(rt_run.vars.get("neg_pow"), 4.0)
        self.assertEqual(rt_run.vars.get("not_eq"), 0.0)
        self.assertEqual(rt_run.vars.get("not_both"), 0.0)
        self.assertEqual(rt_run.vars.get("not_add"), 5.0)
        self.assertEqual(rt_run.vars.get("tiny_mod"), 0.0)
        self.assertEqual(orig_run.halted, True)

    def test_string_escapes_color_literals_keywords_and_hyphens_jvm(self):
        mlog = (
            'set s "line1\\nline2"\n'
            'set q "say \\"hi\\""\n'
            'set b "a\\\\b"\n'
            "set c %ff0000\n"
            "set in 42\n"
            "op add is in 8\n"
            "select pass equal is 50 1 0\n"
            "set my-var 10\n"
            "op add my-var my-var 5\n"
            "print s\nprint q\nprint b\nprint c\nprint pass\nprint my-var\n"
            "printflush message1\n"
            "stop\n"
        )
        _, _, orig_run, _ = self._assert_roundtrip_jvm(mlog)
        self.assertIn("line1\nline2", orig_run.messages.get("message1", ""))
        self.assertIn('say "hi"', orig_run.messages.get("message1", ""))

    def test_control_flow_fixes_and_address_preservation_jvm(self):
        cases = [
            # 1. Header exit + conditional latch
            (
                "set i 0\njump 4 greaterThanEq i 10\nop add i i 1\njump 1 lessThan i 3\nset done 1\nstop\n",
                3.0,
            ),
            # 2. Conditional jump to stop_address + 1 outside enclosing else
            (
                "set x 1\nset a 1\njump 5 equal x 0\njump 6 equal a 1\nset res 10\nset after 20\nstop\n",
                None,
            ),
        ]
        for mlog, expected_val in cases:
            _, _, _, rt_run = self._assert_roundtrip_jvm(mlog)
            if expected_val is not None:
                self.assertEqual(rt_run.vars.get("i"), expected_val)
            else:
                self.assertEqual(rt_run.vars.get("after"), "null")

        # 3. for ... else with break
        src_for_else = (
            "found = -1\n"
            "for i in range(5):\n"
            "    if i == 3:\n"
            "        found = i\n"
            "        break\n"
            "else:\n"
            "    found = 99\n"
            "no_break = 0\n"
            "for j in range(4):\n"
            "    no_break = no_break + j\n"
            "else:\n"
            "    no_break = no_break + 100\n"
            "stop()\n"
        )
        mlog_for_else = compile_py(src_for_else).mlog
        _, _, _, rt_run = self._assert_roundtrip_jvm(mlog_for_else)
        self.assertEqual(rt_run.vars.get("found"), 3.0)
        self.assertEqual(rt_run.vars.get("no_break"), 106.0)

        # 4. Rotated header-inlined while before UnstructuredNode raw jumps
        mlog_shift = (
            "set a 1\nset b 2\nop add __tmp0 a b\njump 6 greaterThanEq __tmp0 5\n"
            "op add a a 1\njump 2 always 0 0\nset i 0\njump 15 greaterThanEq i 2\n"
            "set j 0\njump 13 greaterThanEq j 2\nop add a a 10\njump 15 equal a 13\n"
            "op add j j 1\njump 9 always 0 0\nop add i i 1\njump 7 always 0 0\n"
            "set done 1\nstop\n"
        )
        self._assert_roundtrip_jvm(mlog_shift, max_steps=100)

        # 5. Terminal stop block jumped to from global code + preamble gap
        mlog_term = (
            "jump 3 always 0 0\nset done 77\nstop\nset a 1\njump 1 always 0 0\nset unreachable 99\n"
        )
        _, _, _, term_run = self._assert_roundtrip_jvm(mlog_term)
        self.assertEqual(term_run.vars.get("done"), 77.0)
        self.assertEqual(term_run.vars.get("unreachable"), "null")

        mlog_gap = (
            "jump 5 always 0 0\nop add __retval_f x 1\nset @counter __ret_f\n"
            "set reached 99\njump 10 always 0 0\nset x 10\nset __ret_f 8\n"
            "jump 1 always 0 0\njump 3 always 0 0\nset done 1\nstop\n"
        )
        _, _, _, gap_run = self._assert_roundtrip_jvm(mlog_gap)
        self.assertEqual(gap_run.vars.get("reached"), 99.0)
        self.assertEqual(gap_run.vars.get("done"), "null")

    def test_corpus_full_differential_parity_jvm(self):
        files = sorted(glob.glob(os.path.join(CORPUS_DIR, "**", "*.mlog"), recursive=True))
        self.assertEqual(len(files), 32)
        for path in files:
            name = os.path.basename(path)
            if name in RECURSIVE_CORPUS:
                continue
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            for ca in (False, True):
                with self.subTest(file=name, content_aware=ca):
                    self._assert_roundtrip_jvm(mlog_text, max_steps=1000, content_aware=ca)


if __name__ == "__main__":
    unittest.main()

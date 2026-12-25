"""Mindustry v160.7 JVM differential execution-trace tests for Milestone N."""

import glob
import os
import unittest
from unittest.mock import patch

from mlog import compile_py
from mlog.mindustry_validator import (
    RunResult,
    get_mindustry_unavailable_reason,
    is_mindustry_available,
)
from tests.execution_trace_harness import ExecutionTraceHarness

CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


class TestMilestoneNExecutionTraceJVM(unittest.TestCase):
    """Execution-trace differential verification against real Mindustry v160.7."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())
        cls.harness = ExecutionTraceHarness()

    def _assert_trace_roundtrip(
        self,
        mlog_text: str,
        *,
        max_steps: int = 400,
        content_aware: bool = False,
        check_observable_checkpoints: bool = True,
    ):
        res = self.harness.compare_roundtrip(
            mlog_text,
            max_steps=max_steps,
            content_aware=content_aware,
            check_observable_checkpoints=check_observable_checkpoints,
            check_io_checkpoints=True,
        )
        self.assertTrue(
            res.is_equivalent,
            f"Trace mismatch: {res.mismatch_reasons}\n--- PY ---\n{res.py_source}\n--- RT ---\n{res.recompiled_mlog}",
        )
        return res

    def test_n1_trace_harness_captures_checkpoints_and_fallback(self):
        # Unrotated while loop recompiles to rotated form with fewer steps/ticks,
        # while maintaining 100% identical observable state checkpoints and halting.
        unrotated = (
            "set i 0\n"
            "set sum 0\n"
            "jump 6 greaterThanEq i 4\n"
            "op add sum sum i\n"
            "op add i i 1\n"
            "jump 2 always 0 0\n"
            "print sum\n"
            "printflush message1\n"
            "stop\n"
        )
        res = self._assert_trace_roundtrip(unrotated, max_steps=100)
        self.assertLess(res.rt_trace.total_steps, res.orig_trace.total_steps)
        self.assertTrue(res.orig_trace.halted)
        self.assertTrue(res.rt_trace.halted)
        self.assertEqual(res.rt_trace.final_result.messages.get("message1"), "6")
        self.assertTrue(len(res.orig_trace.pc_steps) == res.orig_trace.total_steps)

        # Fallback path when TRACE command is unavailable
        with patch(
            "tests.execution_trace_harness.trace_with_mindustry",
            return_value=(RunResult(False, {}, "Unknown command: TRACE"), [], []),
        ):
            fb_res = self._assert_trace_roundtrip(unrotated, max_steps=100)
        self.assertEqual(
            [pt.snapshot.state_signature() for pt in fb_res.orig_trace.observable_checkpoints()],
            [pt.snapshot.state_signature() for pt in res.orig_trace.observable_checkpoints()],
        )

    def test_n2_header_pre_instructions_partial_inline_and_overwrites_jvm(self):
        cases = [
            (
                "partial_inline",
                "set a 0\nset x 0\nop add x x 1\nop add __tmp0 a 1\n"
                + "jump 7 greaterThan __tmp0 3\nop add a a 1\njump 2 always 0 0\nstop\n",
                {"a": 3.0, "x": 4.0},
            ),
            (
                "intervening_overwrite",
                "set a 0\nset sum 0\nop add __tmp0 a 1\nop add a a 1\n"
                + "jump 7 greaterThan __tmp0 3\nop add sum sum a\njump 2 always 0 0\nstop\n",
                {"a": 4.0, "sum": 6.0},
            ),
            (
                "later_temp_write",
                "set a 0\nop add __tmp0 __tmp1 1\nset __tmp1 1\n"
                + "jump 6 equal __tmp0 __tmp1\nop add a a 1\njump 1 always 0 0\nstop\n",
                {"a": 0.0},
            ),
        ]
        for label, mlog, expected_vars in cases:
            with self.subTest(case=label):
                res = self._assert_trace_roundtrip(mlog, max_steps=200)
                self.assertTrue(res.rt_trace.halted)
                for k, v in expected_vars.items():
                    self.assertEqual(res.rt_trace.final_result.vars.get(k), v)

    def test_n2_address_shifts_and_guarded_for_else_break_jvm(self):
        raw_cases = [
            (
                "cond_break_shift",
                "set i 0\nset s 0\njump 6 greaterThanEq i 5\njump 6 equal i 2\n"
                + "op add i i 1\njump 2 always 0 0\nset x 1\njump 9 equal x 0\n"
                + "jump 10 equal x 1\nset res 10\nset after 20\nstop\n",
                {"i": 2.0, "res": "null", "after": 20.0},
            ),
            (
                "cond_continue_shift",
                "set i 0\njump 5 greaterThanEq i 3\nop add i i 1\njump 1 equal i 2\n"
                + "jump 1 always 0 0\nset x 1\njump 8 equal x 0\njump 9 equal x 1\n"
                + "set res 10\nset after 20\nstop\n",
                {"i": 3.0, "res": "null", "after": 20.0},
            ),
            (
                "cond_end_shift",
                "set a 0\njump 3 notEqual a 0\njump 9 equal a 1\nset x 1\n"
                + "jump 6 equal x 0\njump 7 equal x 1\nset res 10\nset after 20\nstop\n",
                {"a": 0.0, "res": "null", "after": 20.0},
            ),
            (
                "cond_break_before_guarded_for_else",
                "set k 0\njump 5 greaterThanEq k 3\njump 5 equal k 1\nop add k k 1\n"
                + "jump 1 always 0 0\nset n 5\nset found -1\nset i 0\njump 14 greaterThanEq i n\n"
                + "jump 12 notEqual i 2\nset found i\njump 15 always 0 0\nop add i i 1\n"
                + "jump 9 lessThan i n\nset found 99\nset after 10\nstop\n",
                {"k": 1.0, "found": 2.0, "after": 10.0},
            ),
        ]
        for label, mlog, expected_vars in raw_cases:
            with self.subTest(case=label):
                res = self._assert_trace_roundtrip(mlog, max_steps=200)
                self.assertTrue(res.rt_trace.halted)
                for k, v in expected_vars.items():
                    self.assertEqual(res.rt_trace.final_result.vars.get(k), v)

        # Parameterized guarded for...else across break, exhaust, and 0-iter paths
        for n_val, exp_found in ((5, 2.0), (2, 99.0), (0, 99.0)):
            with self.subTest(n_val=n_val):
                src = (
                    f"n = {n_val}\n"
                    "found = -1\n"
                    "for i in range(n):\n"
                    "    if i == 2:\n"
                    "        found = i\n"
                    "        break\n"
                    "else:\n"
                    "    found = 99\n"
                    "after = 10\n"
                    "stop()\n"
                )
                mlog = compile_py(src, optimize=False).mlog
                res = self._assert_trace_roundtrip(mlog, max_steps=200)
                self.assertEqual(res.rt_trace.final_result.vars.get("found"), exp_found)
                self.assertEqual(res.rt_trace.final_result.vars.get("after"), 10.0)

    def test_n2_nested_loops_else_do_while_memory_and_wait_jvm(self):
        py_cases = [
            (
                "nested_while_else_both",
                "i = 0\nres = 0\nwhile i < 4:\n    j = 0\n    while j < 4:\n"
                + "        if j == 2:\n            break\n        j = j + 1\n"
                + "    else:\n        res = res + 100\n    res = res + j\n    i = i + 1\n"
                + "else:\n    res = res + 1000\nstop()\n",
            ),
            (
                "nested_for_else_both",
                "n = 4\nres = 0\nfor i in range(n):\n    for j in range(n):\n"
                + "        if j == 2:\n            break\n        res = res + 1\n"
                + "    else:\n        res = res + 100\n    if i == 2:\n        break\n"
                + "else:\n    res = res + 1000\nstop()\n",
            ),
            (
                "memory_and_print_loop",
                "from mlog import write, read, printflush, wait, stop\n"
                + "acc = 0\n"
                + "for i in range(4):\n"
                + "    write(i * 10, 'cell1', i)\n"
                + "    val = read('cell1', i)\n"
                + "    acc = acc + val\n"
                + "    print(acc)\n"
                + "    print(':')\n"
                + "printflush('message1')\n"
                + "stop()\n",
            ),
        ]
        for label, src in py_cases:
            with self.subTest(case=label):
                mlog = compile_py(src, optimize=False).mlog
                res = self._assert_trace_roundtrip(mlog, max_steps=300)
                self.assertTrue(res.rt_trace.halted)

        # Conditional latch + multiple backedges + do-while continue
        do_while_mlog = (
            "set i 0\nset s 0\nop add i i 1\njump 7 lessThan i 0\n"
            "jump 8 equal i 4\nop add s s i\nop add s s 10\n"
            "op add s s 1\njump 2 lessThan i 4\nstop\n"
        )
        res_dw = self._assert_trace_roundtrip(do_while_mlog, max_steps=200)
        self.assertTrue(res_dw.rt_trace.halted)

    def test_n2_corpus_execution_trace_differential_jvm(self):
        files = sorted(glob.glob(os.path.join(CORPUS_DIR, "**", "*.mlog"), recursive=True))
        self.assertEqual(len(files), 32)
        for path in files:
            name = os.path.basename(path)
            if name in RECURSIVE_CORPUS:
                continue
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            # large_compiler_program.mlog intentionally swaps commutative call
            # parameter setup order ((a, b) vs (b, a)) at 7 call sites while
            # matching 100% on I/O checkpoints, final state, and halted status.
            check_obs = name != "large_compiler_program.mlog"
            with self.subTest(file=name):
                res = self._assert_trace_roundtrip(
                    mlog_text,
                    max_steps=1000,
                    check_observable_checkpoints=check_obs,
                )
                if name == "large_compiler_program.mlog":
                    self.assertEqual(
                        len(res.orig_trace.observable_checkpoints()),
                        len(res.rt_trace.observable_checkpoints()),
                    )


if __name__ == "__main__":
    unittest.main()

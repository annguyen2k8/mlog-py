"""Mindustry v160.7 JVM differential round-trip audit tests for Milestone P."""

import ast
import glob
import os
import unittest

from mlog import compile_py, decompile_with_source_map
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)
from tests.execution_trace_harness import ExecutionTraceHarness

CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


class TestMilestonePJVM(unittest.TestCase):
    """End-to-end Mindustry v160.7 JVM differential trace audit for Milestone P."""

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
        py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
        ast.parse(py)
        n_instr = len([ln for ln in mlog_text.strip().splitlines() if ln.strip()])
        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])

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

    def test_p_corpus_content_aware_execution_trace_differential_jvm(self):
        files = sorted(glob.glob(os.path.join(CORPUS_DIR, "**", "*.mlog"), recursive=True))
        self.assertEqual(len(files), 32)
        for path in files:
            name = os.path.basename(path)
            if name in RECURSIVE_CORPUS:
                continue
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            check_obs = name != "large_compiler_program.mlog"
            with self.subTest(file=name, content_aware=True):
                res = self._assert_trace_roundtrip(
                    mlog_text,
                    max_steps=1000,
                    content_aware=True,
                    check_observable_checkpoints=check_obs,
                )
                if name == "large_compiler_program.mlog":
                    self.assertEqual(
                        len(res.orig_trace.observable_checkpoints()),
                        len(res.rt_trace.observable_checkpoints()),
                    )

    def test_p_address_shift_and_counter_fallbacks_jvm(self):
        cases = [
            (
                "if_pass_shift_real_target",
                "set a 1\njump 3 equal a 0\njump 3 always 0 0\nset x 1\n"
                + "jump 7 equal x 0\njump 8 equal x 1\nset res 10\nset after 20\nset hit 99\nstop\n",
                {"hit": 99.0, "res": "null", "after": "null"},
            ),
            (
                "multi_unstructured_and_structured",
                "set a 1\njump 3 equal a 0\njump 3 always 0 0\nset b 2\n"
                + "set x 1\njump 8 equal x 0\njump 9 equal x 1\nset res 10\nset after 20\nset hit 99\nstop\n",
                {"b": 2.0, "hit": 99.0, "res": "null", "after": "null"},
            ),
            (
                "fn_at_entry1_if_pass_before_unstr",
                "jump 11 always 0 0\nset a 1\njump 4 equal a 0\njump 4 always 0 0\n"
                + "set x 1\njump 8 equal x 0\njump 9 equal x 1\nset res 10\nset after 20\n"
                + "set hit 99\nset @counter __ret_f\nset __ret_f 13\njump 1 always 0 0\nstop\n",
                {"hit": 99.0, "res": "null", "after": "null"},
            ),
            (
                "const_if_before_unstr",
                "set a 1\njump 3 equal true 0\nset b 2\nset x 1\n"
                + "jump 7 equal x 0\njump 8 equal x 1\nset res 10\nset after 20\nset hit 99\nstop\n",
                {"b": 2.0, "hit": 99.0, "res": "null", "after": "null"},
            ),
            (
                "counter_structured_op_add",
                "set a 1\nop add @counter @counter 1\nset b 2\nset c 3\nstop\n",
                {"a": 1.0, "b": "null", "c": 3.0},
            ),
            (
                "counter_after_shift",
                "set a 1\njump 3 equal a 0\njump 3 always 0 0\n"
                + "set @counter 5\nset bad 99\nset good 42\nstop\n",
                {"a": 1.0, "bad": "null", "good": 42.0},
            ),
        ]
        for label, mlog, expected_vars in cases:
            with self.subTest(case=label):
                res = self._assert_trace_roundtrip(mlog, max_steps=200)
                self.assertTrue(res.rt_trace.halted)
                for k, v in expected_vars.items():
                    self.assertEqual(res.rt_trace.final_result.vars.get(k), v)

    def test_p_literals_precedence_bitwise_functions_and_arrays_jvm(self):
        raw_cases = [
            (
                "inf_float_literal",
                "set x 1e999\nop add y x 1\nprint y\nprintflush message1\nstop\n",
                {"x": 0.0, "y": 1.0},
            ),
            (
                "nan_var_used_twice",
                "set x NaN\nop add z x 1\njump 4 equal x 0\nset y 1\nstop\n",
                {"NaN": "null", "x": "null", "z": 1.0, "y": "null"},
            ),
            (
                "underscore_ident_1_000",
                "set 1_000 42\nop add res 1_000 8\nstop\n",
                {"1_000": 42.0, "res": 50.0},
            ),
            (
                "huge_int_65bit",
                "set x 99999999999999999999\nset y -9223372036854775809\nstop\n",
                {"x": "null", "y": "null"},
            ),
            (
                "neg_const_pow_var",
                "set n 2\nop pow res -2 n\nstop\n",
                {"n": 2.0, "res": 4.0},
            ),
            (
                "neg_const_pow_half",
                "op pow res -2 0.5\nstop\n",
                {"res": "null"},
            ),
            (
                "bitwise_edge_ops",
                "op shl s63 1 63\nop shl s64 1 64\nop shl sneg 8 -1\n"
                + "op and bflt 1.5 3\nop not nflt 1.5 0\nstop\n",
                {"s64": 1.0, "bflt": 1.0, "nflt": -2.0},
            ),
            (
                "ulocate_keywords",
                "ulocate ore core true @copper in y f __tmp0\nstop\n",
                {},
            ),
        ]
        for label, mlog, expected_vars in raw_cases:
            with self.subTest(case=label):
                res = self._assert_trace_roundtrip(mlog, max_steps=200)
                for k, v in expected_vars.items():
                    self.assertEqual(res.rt_trace.final_result.vars.get(k), v)

        # World Processor message opcode with keyword/hyphen destinations
        world_mlog = (
            'print "hi"\n'
            "message announce 3 in\n"
            "message notify 4 my-var\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(world_mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(4, include_coarse=True), [])
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        r_orig = run_with_mindustry("#processor: world\n" + world_mlog, max_steps=100)
        r_rt = run_with_mindustry("#processor: world\n" + rt, max_steps=100)
        self.assertTrue(r_orig.success, r_orig.message)
        self.assertTrue(r_rt.success, r_rt.message)
        self.assertEqual(r_rt.vars.get("in"), r_orig.vars.get("in"))
        self.assertEqual(r_rt.vars.get("my-var"), r_orig.vars.get("my-var"))
        self.assertEqual(r_rt.announce_text, r_orig.announce_text)

        py_programs = [
            (
                "early_return_two_calls",
                "def f(n):\n"
                + "    for i in range(n):\n"
                + "        if i == 2:\n"
                + "            return 99\n"
                + "    return -1\n"
                + "a = f(5)\n"
                + "b = f(2)\n"
                + "stop()\n",
            ),
            (
                "fn_void_early_return",
                "def log_pos(x):\n"
                + "    if x <= 0:\n"
                + "        return\n"
                + "    print(x)\n"
                + "log_pos(-1)\n"
                + "log_pos(7)\n"
                + "printflush('message1')\n"
                + "stop()\n",
            ),
            (
                "local_array",
                "from mlog.beta import Array\n"
                + "arr = Array(4)\n"
                + "arr[0] = 10\narr[1] = 20\narr[2] = 30\narr[3] = 40\n"
                + "s = arr[0] + arr[1] + arr[2] + arr[3]\n"
                + "stop()\n",
            ),
            (
                "block_array",
                "from mlog.beta import Array\n"
                + "arr = Array('cell1', 4)\n"
                + "for i in range(4):\n"
                + "    arr[i] = i * 10\n"
                + "s = 0\n"
                + "for i in range(4):\n"
                + "    s = s + arr[i]\n"
                + "stop()\n",
            ),
        ]
        for label, py_src in py_programs:
            with self.subTest(program=label):
                mlog = compile_py(py_src, allow_functions=True, optimize=False).mlog
                res = self._assert_trace_roundtrip(mlog, max_steps=400)
                self.assertTrue(res.rt_trace.halted)

    def test_p2_3b_keyword_collision_and_raw_param_shadowing_jvm(self):
        """Verify P2-3B static-keyword variable collision and raw-parameter shadowing on JVM."""
        # 1. World Processor message/cutscene with colliding defined variables
        world_mlog = (
            'print "wave2"\n'
            "set announce 1\n"
            "message announce 3 @wait\n"
            "set pan 7\n"
            "cutscene pan 10 20 0.06 0\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(world_mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(6, include_coarse=True), [])
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        r_orig = run_with_mindustry("#processor: world\n" + world_mlog, max_steps=100)
        r_rt = run_with_mindustry("#processor: world\n" + rt, max_steps=100)
        self.assertTrue(r_orig.success, r_orig.message)
        self.assertTrue(r_rt.success, r_rt.message)
        self.assertEqual(r_rt.vars.get("announce"), 1.0)
        self.assertEqual(r_rt.vars.get("pan"), 7.0)
        self.assertEqual(r_rt.announce_text, r_orig.announce_text)

        # 2. Function with 'raw' parameter register calling raw("@unit") and RAW dependence
        raw_param_cases = [
            (
                "raw_param_multi_call",
                (
                    "jump 4 always 0 0\n"
                    "sensor hp @unit @health\n"
                    "op add __retval_f hp raw\n"
                    "set @counter __ret_f\n"
                    "set raw 10\n"
                    "set __ret_f 7\n"
                    "jump 1 always 0 0\n"
                    "set x __retval_f\n"
                    "set raw 25\n"
                    "set __ret_f 11\n"
                    "jump 1 always 0 0\n"
                    "set y __retval_f\n"
                    "stop\n"
                ),
                {"raw": 25.0, "x": 10.0, "y": 25.0},
            ),
            (
                "raw_param_with_data_dependence",
                (
                    "jump 5 always 0 0\n"
                    "sensor hp @unit @health\n"
                    "op add __tmp0 hp raw\n"
                    "op add __retval_f __tmp0 a\n"
                    "set @counter __ret_f\n"
                    "set raw 7\n"
                    "set a raw\n"
                    "set raw 10\n"
                    "set __ret_f 10\n"
                    "jump 1 always 0 0\n"
                    "set out __retval_f\n"
                    "stop\n"
                ),
                {"a": 7.0, "raw": 10.0, "out": 17.0},
            ),
            (
                "ret_raw_function_name_shadowing",
                (
                    "jump 4 always 0 0\n"
                    "sensor hp @unit @health\n"
                    "op add __retval_raw hp x\n"
                    "set @counter __ret_raw\n"
                    "set x 10\n"
                    "set __ret_raw 7\n"
                    "jump 1 always 0 0\n"
                    "set r __retval_raw\n"
                    "stop\n"
                ),
                {"x": 10.0, "r": 10.0},
            ),
            (
                "ret_raw_and_raw_param_combined_shadowing",
                (
                    "jump 4 always 0 0\n"
                    "sensor hp @unit @health\n"
                    "op add __retval_raw hp raw\n"
                    "set @counter __ret_raw\n"
                    "set raw 12\n"
                    "set __ret_raw 7\n"
                    "jump 1 always 0 0\n"
                    "set r __retval_raw\n"
                    "stop\n"
                ),
                {"raw": 12.0, "r": 12.0},
            ),
            (
                "numeric_suffix_candidate_pair_avoids_ret_label_collision",
                (
                    "jump 5 always 0 0\n"
                    "op add __retval_foo x 1\n"
                    "set @counter __ret_foo\n"
                    "op add __retval_foo_1 y 2\n"
                    "set @counter __ret_foo_1\n"
                    "set x 10\n"
                    "set __ret_foo 8\n"
                    "jump 1 always 0 0\n"
                    "set r1 __retval_foo\n"
                    "set y 20\n"
                    "set __ret_foo_1 12\n"
                    "jump 3 always 0 0\n"
                    "set r2 __retval_foo_1\n"
                    "stop\n"
                ),
                {"x": 10.0, "y": 20.0, "r1": 11.0, "r2": 22.0},
            ),
        ]
        for label, mlog_case, expected_vars in raw_param_cases:
            with self.subTest(case=label):
                res = self._assert_trace_roundtrip(mlog_case, max_steps=200)
                self.assertTrue(res.rt_trace.halted)
                for k, v in expected_vars.items():
                    self.assertEqual(res.rt_trace.final_result.vars.get(k), v)

        # 3. Duplicate candidate name (non-__ret_ link register 'ret' colliding with '__ret_func_3')
        # must use _alt<N> instead of _<N> so return-site label __ret_func_3_1 cannot cause a loop.
        dup_mlog = (
            "jump 5 always 0 0\n"
            "op add __retval_func_3 x 1\n"
            "set @counter __ret_func_3\n"
            "op add __retval_ret y 2\n"
            "set @counter ret\n"
            "set x 10\n"
            "set __ret_func_3 8\n"
            "jump 1 always 0 0\n"
            "set r1 __retval_func_3\n"
            "set y 20\n"
            "set ret 12\n"
            "jump 3 always 0 0\n"
            "set r2 __retval_ret\n"
            "stop\n"
        )
        dup_py, dup_sm = decompile_with_source_map(dup_mlog)
        ast.parse(dup_py)
        self.assertEqual(dup_sm.missing_addresses(14, include_coarse=True), [])
        self.assertIn("def func_3_alt1(y):", dup_py)
        dup_rt = compile_py(dup_py, allow_functions=True, optimize=False, validate=True).mlog
        r_dup_orig = run_with_mindustry(dup_mlog, max_steps=100)
        r_dup_rt = run_with_mindustry(dup_rt, max_steps=100)
        self.assertTrue(r_dup_orig.success, r_dup_orig.message)
        self.assertTrue(r_dup_rt.success, r_dup_rt.message)
        for k, v in {"x": 10.0, "y": 20.0, "r1": 11.0, "r2": 22.0}.items():
            self.assertEqual(r_dup_orig.vars.get(k), v)
            self.assertEqual(r_dup_rt.vars.get(k), v)


if __name__ == "__main__":
    unittest.main()

"""Milestone N pure-Python regression tests for execution trace, loop fidelity, and unknown opcodes."""

import ast
import glob
import os
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import MlogParseError, MlogParser, decompile_program, parse_mlog
from mlog.errors import CompileError
from mlog.mindustry_validator import RunResult, _parse_trace_output
from mlog.validator import OPCODE_ARG_COUNTS
from tests.execution_trace_harness import (
    ExecutionTrace,
    ObservableSnapshot,
    TracePoint,
    extract_comparable_vars,
)

CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


class TestMilestoneNTraceHarnessContracts(unittest.TestCase):
    """Verify N1 execution trace snapshot filtering, stuttering reduction, and TRACE parsing."""

    def test_observable_checkpoints_collapse_stuttering_steps(self):
        r1 = RunResult(True, {"a": 1.0, "__tmp0": 9.0, "@counter": 1.0}, "RUN_OK:1", halted=False)
        r2 = RunResult(True, {"a": 1.0, "__tmp0": 42.0, "@counter": 2.0}, "RUN_OK:2", halted=False)
        r3 = RunResult(True, {"a": 2.0, "__tmp0": 42.0, "@counter": 3.0}, "RUN_OK:3", halted=False)
        r4 = RunResult(
            True,
            {"a": 2.0, "__tmp0": 42.0, "@counter": 4.0},
            "RUN_OK:4",
            messages={"message1": "done"},
            halted=True,
        )

        points = [
            TracePoint(step=i + 1, ticks=1, ipt=8, snapshot=ObservableSnapshot.from_run_result(r))
            for i, r in enumerate((r1, r2, r3, r4))
        ]
        trace = ExecutionTrace(
            mlog="",
            points=points,
            final_result=r4,
            final_snapshot=points[-1].snapshot,
            total_steps=4,
            total_ticks=1,
            halted=True,
            timed_out_budget=False,
        )

        obs = trace.observable_checkpoints()
        self.assertEqual([pt.step for pt in obs], [1, 3, 4])
        io = trace.io_checkpoints()
        self.assertEqual([pt.step for pt in io], [1, 4])
        self.assertEqual(trace.variable_checkpoints("a"), [(1, 1.0), (3, 2.0)])
        self.assertEqual(extract_comparable_vars(r1), {"a": 1.0})

    def test_parse_trace_output_extracts_pc_steps_and_state_blocks(self):
        lines = [
            "TRACE_STEP:1:0:0:1",
            "TRACE_STATE_BEGIN:1:0:0",
            "TEXT_BUFFER_B64:",
            "TEXT_BUFFER_LEN:0",
            "GRAPHICS_BUFFER_SIZE:0",
            "BOUND_UNIT:null",
            "VAR:a=1.0",
            "TRACE_STATE_END",
            "TRACE_STEP:2:0:1:2",
            "RUN_OK:2",
            "HALTED:true",
            "TICKS:1",
            "IPT:8",
            "TEXT_BUFFER_B64:",
            "TEXT_BUFFER_LEN:0",
            "BOUND_UNIT:null",
            "VAR:a=1.0",
        ]
        final_res, pc_steps, snapshots = _parse_trace_output(lines)
        self.assertTrue(final_res.success)
        self.assertEqual(final_res.halted, True)
        self.assertEqual(pc_steps, [(1, 0, 0, 1), (2, 0, 1, 2)])
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0][0], 1)
        self.assertEqual(snapshots[0][3].vars.get("a"), 1.0)


class TestMilestoneNLoopAndFallbackFidelity(unittest.TestCase):
    """Verify N2 loop pre-instruction, address-shift, and guarded multi-exit fixes."""

    def test_header_pre_instrs_partial_inline_preserves_all_pre_instructions(self):
        mlog = (
            "set a 0\n"
            "set x 0\n"
            "op add x x 1\n"
            "op add __tmp0 a 1\n"
            "jump 7 greaterThan __tmp0 3\n"
            "op add a a 1\n"
            "jump 2 always 0 0\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        # Must never reference an undefined tmp_val_0 without assigning or inlining it.
        self.assertTrue("a + 1 > 3" in py or "tmp_val_0 =" in py, py)
        self.assertEqual(sm.missing_addresses(8, include_coarse=True), [])
        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_header_pre_instrs_intervening_overwrite_not_inlined_across_write(self):
        mlog = (
            "set a 0\n"
            "set sum 0\n"
            "op add __tmp0 a 1\n"
            "op add a a 1\n"
            "jump 7 greaterThan __tmp0 3\n"
            "op add sum sum a\n"
            "jump 2 always 0 0\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("tmp_val_0 = a + 1", py)
        self.assertIn("if tmp_val_0 > 3:", py)
        self.assertLess(py.index("tmp_val_0 = a + 1"), py.index("a = a + 1"))
        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_header_pre_instrs_later_temp_write_blocks_unsafe_inlining(self):
        mlog = (
            "set a 0\n"
            "op add __tmp0 __tmp1 1\n"
            "set __tmp1 1\n"
            "jump 6 equal __tmp0 __tmp1\n"
            "op add a a 1\n"
            "jump 1 always 0 0\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("tmp_val_0 = tmp_val_1 + 1", py)
        self.assertLess(py.index("tmp_val_0 = tmp_val_1 + 1"), py.index("tmp_val_1 = 1"))
        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_cond_break_continue_end_record_address_shifts_for_unstructured_nodes(self):
        cases = [
            (
                "cond_break",
                "set i 0\nset s 0\njump 6 greaterThanEq i 5\njump 6 equal i 2\n"
                + "op add i i 1\njump 2 always 0 0\nset x 1\njump 9 equal x 0\n"
                + "jump 10 equal x 1\nset res 10\nset after 20\nstop\n",
            ),
            (
                "cond_continue",
                "set i 0\njump 5 greaterThanEq i 3\nop add i i 1\njump 1 equal i 2\n"
                + "jump 1 always 0 0\nset x 1\njump 8 equal x 0\njump 9 equal x 1\n"
                + "set res 10\nset after 20\nstop\n",
            ),
            (
                "cond_end",
                "set a 0\njump 3 notEqual a 0\njump 9 equal a 1\nset x 1\n"
                + "jump 6 equal x 0\njump 7 equal x 1\nset res 10\nset after 20\nstop\n",
            ),
        ]
        for label, mlog in cases:
            with self.subTest(case=label):
                prog = decompile_program(mlog)
                self.assertFalse(prog.is_fully_structured)
                py, sm = decompile_with_source_map(mlog)
                ast.parse(py)
                self.assertIn("# [UNSTRUCTURED REGION]", py)
                n_instr = len([ln for ln in mlog.strip().splitlines() if ln.strip()])
                self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])
                compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_guarded_rotated_for_else_break_falls_back_cleanly(self):
        src = (
            "n = 5\n"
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
        prog = decompile_program(mlog)
        self.assertFalse(prog.is_fully_structured)
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        n_instr = len([ln for ln in mlog.strip().splitlines() if ln.strip()])
        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])
        compile_py(py, allow_functions=True, optimize=False, validate=True)


class TestMilestoneNUnknownOpcodeRobustness(unittest.TestCase):
    """Verify N3 explicit MlogParseError behavior and line isolation on unknown opcodes."""

    def test_unknown_opcode_raises_mlog_parse_error_at_exact_line(self):
        mlog = "set a 1\nfutureop x y 10\nset b 2\n"
        with self.assertRaises(MlogParseError) as ctx:
            MlogParser(filename="future.mlog").parse(mlog)
        err = ctx.exception
        self.assertEqual(err.loc.filename, "future.mlog")
        self.assertEqual(err.loc.line, 2)
        self.assertIn("Unknown mlog opcode: 'futureop'", str(err))

    def test_decompile_rejects_unknown_opcode_without_consuming_subsequent_lines(self):
        mlog = "set a 1\ncustom_ext foo bar\nprint a\nprintflush message1\n"
        with self.assertRaises(MlogParseError) as ctx:
            decompile(mlog)
        self.assertEqual(ctx.exception.loc.line, 2)
        self.assertIn("custom_ext", str(ctx.exception))

    def test_wrong_arg_count_fails_on_offending_line_without_line_bleed(self):
        mlog = "set a 1\nop add b 1\nset c 3\n"
        with self.assertRaises(MlogParseError) as ctx:
            parse_mlog(mlog)
        self.assertEqual(ctx.exception.loc.line, 2)
        self.assertIn("expects 4 argument(s), got 3", str(ctx.exception))

    def test_ssot_opcode_arg_counts_nonempty_and_contracts_preserved(self):
        import inspect
        sig = inspect.signature(compile_py)
        self.assertEqual(sig.parameters["optimize"].default, False)

        self.assertGreaterEqual(len(OPCODE_ARG_COUNTS), 50)
        self.assertIn("clientdata", OPCODE_ARG_COUNTS)
        # ADR-003 recursion rejection & optimize=False default preserved
        for name in sorted(RECURSIVE_CORPUS):
            path = glob.glob(os.path.join(CORPUS_DIR, "**", name), recursive=True)[0]
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            for ca in (False, True):
                for dbg in (False, True):
                    py = decompile(mlog_text, content_aware=ca, debug=dbg)
                    sm_py, _ = decompile_with_source_map(mlog_text, content_aware=ca, debug=dbg)
                    self.assertEqual(py, sm_py)
                    ast.parse(py)
            with self.assertRaises(CompileError):
                compile_py(decompile(mlog_text), allow_functions=True, validate=True)


if __name__ == "__main__":
    unittest.main()

"""Pure-Python regression tests for Milestone S optimizer integration & hardening."""

import ast
import inspect
import pathlib
import unittest
from unittest.mock import patch

from mlog import compile_py, decompile_with_source_map
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.mindustry_validator import RunResult
from mlog.optimizer import (
    FallthroughJumpEliminationPass,
    IROptimizerPipeline,
    JumpThreadingPass,
    SingleUseTempPropagationPass,
    TempRegisterReusePass,
)
from tests.execution_trace_harness import ExecutionTraceHarness
from tests.optimizer_corpus import build_cross_feature_cases
from tests.optimizer_diff_harness import OptimizerDiffHarness, trace_optimizer_passes

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestMilestoneSOptimizer(unittest.TestCase):
    """Verify Rule 3 def_sites fix, timeout contract, SourceLocation, mirrors, and pass interplay."""

    def test_default_optimize_remains_false(self):
        self.assertIs(inspect.signature(compile_py).parameters["optimize"].default, False)

    def test_src_and_mlog_mirror_consistency(self):
        src_root = REPO_ROOT / "src"
        mlog_root = REPO_ROOT / "mlog"
        expected_diffs = {"__init__.py", "mlog.py"}
        for sp in sorted(src_root.rglob("*.py")):
            rel = sp.relative_to(src_root)
            if rel.as_posix() in expected_diffs:
                continue
            mp = mlog_root / rel
            self.assertTrue(mp.exists(), f"Missing mirror file: mlog/{rel}")
            self.assertEqual(sp.read_bytes(), mp.read_bytes(), f"Mirror mismatch: {rel}")
        # Package entry-point equivalence: src/mlog.py mirrors mlog/__init__.py
        self.assertEqual(
            (src_root / "mlog.py").read_bytes(),
            (mlog_root / "__init__.py").read_bytes(),
        )

    def test_rule3_stale_def_sites_fixed_for_chained_folding(self):
        # Single invocation of SingleUseTempPropagationPass should now fold the
        # entire chain producer(__tmp0) -> set __tmp1 __tmp0 -> set x __tmp1
        # directly into producer(x).
        ir_op = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="__tmp1", from_="__tmp0"),
            IRSet(to="x", from_="__tmp1"),
        ]
        out_op = SingleUseTempPropagationPass().optimize(ir_op)
        self.assertEqual(out_op, [IROp(op="add", dest="x", a="a", b="b")])

        # Same for a single-dest IRRaw producer (read)
        ir_raw = [
            IRRaw(opcode="read", args=["__tmp0", "cell1", "0"]),
            IRSet(to="__tmp1", from_="__tmp0"),
            IRSet(to="x", from_="__tmp1"),
        ]
        out_raw = SingleUseTempPropagationPass().optimize(ir_raw)
        self.assertEqual(out_raw, [IRRaw(opcode="read", args=["x", "cell1", "0"])])

    def test_rule3_chained_folding_still_guards_multi_def_and_side_effects(self):
        # If __tmp1 has a second definition elsewhere, folding into __tmp1 must
        # NOT collapse __tmp1 into x.
        ir_multi_def = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="__tmp1", from_="__tmp0"),
            IRSet(to="x", from_="__tmp1"),
            IRSet(to="__tmp1", from_="99"),
            IRSet(to="y", from_="__tmp1"),
        ]
        out_multi = SingleUseTempPropagationPass().optimize(ir_multi_def)
        self.assertTrue(
            any(isinstance(n, IROp) and n.dest == "__tmp1" for n in out_multi),
            f"Multi-def temp __tmp1 was unexpectedly folded past its def count: {out_multi}",
        )

        # Intervening write to another user variable z blocks folding into user var x.
        ir_alias = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="__tmp1", from_="__tmp0"),
            IRSet(to="z", from_="10"),
            IRSet(to="x", from_="__tmp1"),
        ]
        out_alias = SingleUseTempPropagationPass().optimize(ir_alias)
        self.assertEqual(
            out_alias,
            [
                IROp(op="add", dest="__tmp1", a="a", b="b"),
                IRSet(to="z", from_="10"),
                IRSet(to="x", from_="__tmp1"),
            ],
        )

        # op rand must never be deleted even when destination temp chain is dead
        ir_rand = [
            IROp(op="rand", dest="__tmp0", a="100", b="0"),
            IRSet(to="__tmp1", from_="__tmp0"),
        ]
        out_rand = SingleUseTempPropagationPass().optimize(ir_rand)
        self.assertEqual(len(out_rand), 1)
        self.assertIsInstance(out_rand[0], IROp)
        self.assertEqual(out_rand[0].op, "rand")

    def test_timeout_cannot_be_mistaken_for_semantic_equivalence(self):
        timeout_res = (
            RunResult(False, {}, "Execution timed out after 30.0s", text_buffer="", messages={}),
            [],
            [],
        )
        with patch("tests.execution_trace_harness.trace_with_mindustry", return_value=timeout_res):
            with self.assertRaisesRegex(AssertionError, "timed out"):
                ExecutionTraceHarness().capture_trace("stop\n", max_steps=100, sample_steps=True)
            with self.assertRaisesRegex(AssertionError, "timed out"):
                OptimizerDiffHarness().compare_source(
                    "from mlog import stop\nstop()\n",
                    case_name="timeout_probe",
                    max_steps=100,
                    sample_steps=True,
                )

    def test_cross_feature_cases_exercise_multiple_passes(self):
        cases = {c.name: c for c in build_cross_feature_cases()}
        multi_pass_activated = 0
        for name, case in cases.items():
            res_base = compile_py(
                case.source,
                allow_functions=case.allow_functions,
                fold_constants=case.fold_constants,
                optimize=False,
            )
            res_opt = compile_py(
                case.source,
                allow_functions=case.allow_functions,
                fold_constants=case.fold_constants,
                optimize=True,
            )
            acts, unsafe = trace_optimizer_passes(res_base.ir)
            changed_passes = {p.pass_name for p in acts if p.changed}
            if name == "cross_counter_and_temp_bailout_with_funcs":
                self.assertTrue(unsafe)
                self.assertEqual(res_base.mlog, res_opt.mlog)
            else:
                self.assertFalse(unsafe, f"{name} unexpectedly bailed out")
                if len(changed_passes) >= 2:
                    multi_pass_activated += 1
            # Idempotence on every cross-feature case
            self.assertEqual(IROptimizerPipeline().optimize(res_opt.ir), res_opt.ir, name)
        self.assertGreaterEqual(multi_pass_activated, 3)

    def test_source_locations_preserved_across_all_optimizer_passes(self):
        ir = [
            IRJump(target="L1", cond="always", a="0", b="0", loc="loc_j1"),
            IRLabel(name="L1", loc="loc_l1"),
            IRJump(target="L2", cond="always", a="0", b="0", loc="loc_j2"),
            IRLabel(name="L2", loc="loc_l2"),
            IROp(op="add", dest="__tmp0", a="a", b="b", loc="loc_op"),
            IRSet(to="__tmp1", from_="__tmp0", loc="loc_s1"),
            IRSet(to="x", from_="__tmp1", loc="loc_s2"),
            IROp(op="mul", dest="__tmp5", a="x", b="2", loc="loc_op2"),
            IRSet(to="y", from_="__tmp5", loc="loc_s3"),
        ]
        # Individual passes preserve loc
        t_out = JumpThreadingPass().optimize(ir)
        for n in t_out:
            self.assertIsNotNone(n.loc)
        f_out = FallthroughJumpEliminationPass().optimize(t_out)
        for n in f_out:
            self.assertIsNotNone(n.loc)
        s_out = SingleUseTempPropagationPass().optimize(f_out)
        for n in s_out:
            self.assertIsNotNone(n.loc)
        r_out = TempRegisterReusePass().optimize(
            [
                IROp(op="add", dest="__tmp9", a="a", b="b", loc="l1"),
                IRSet(to="z", from_="__tmp9", loc="l2"),
            ]
        )
        self.assertEqual([n.loc for n in r_out], ["l1", "l2"])

    def test_decompiler_sourcemap_both_modes_under_optimize(self):
        src = (
            "from mlog import print, printflush, raw, stop\n"
            "item = raw('@copper')\n"
            "x = (2 + 3) * 4\n"
            "if x > 10:\n"
            "    print(item)\n"
            "else:\n"
            "    pass\n"
            "printflush('message1')\n"
            "stop()\n"
        )
        res_b = compile_py(src, fold_constants=False, optimize=False)
        res_o = compile_py(src, fold_constants=False, optimize=True)
        n_b = len(res_b.mlog.strip().splitlines())
        n_o = len(res_o.mlog.strip().splitlines())
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py_b, sm_b = decompile_with_source_map(res_b.mlog, content_aware=content_aware)
                py_o, sm_o = decompile_with_source_map(res_o.mlog, content_aware=content_aware)
                ast.parse(py_b)
                ast.parse(py_o)
                self.assertGreater(len(sm_b.mappings), 0)
                self.assertGreater(len(sm_o.mappings), 0)
                # Address 5 in BASE is the dead fallthrough jump emitted for `else: pass`;
                # OPT removes it and achieves complete SourceMap coverage.
                self.assertEqual(sm_b.missing_addresses(n_b), [5])
                self.assertEqual(sm_o.missing_addresses(n_o), [])
                if content_aware:
                    self.assertIn("content.items.copper", py_b)
                    self.assertIn("content.items.copper", py_o)


if __name__ == "__main__":
    unittest.main()

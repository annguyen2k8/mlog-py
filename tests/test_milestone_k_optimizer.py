"""Regression and parity tests for Milestone K3/K4 IROptimizerPipeline improvements."""

import glob
import inspect
import os
import unittest

from mlog import compile_py
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.optimizer import (
    IROptimizerPipeline,
    _is_compiler_temp,
    _is_literal_or_constant_token,
    analyze_liveness,
    build_ir_cfg,
)


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestMilestoneKOptimizer(unittest.TestCase):
    """Verify Milestone K optimizer improvements preserve semantics, SourceLocation, and idempotence."""

    def test_default_optimize_remains_false(self):
        self.assertIs(inspect.signature(compile_py).parameters["optimize"].default, False)

    def test_mlog_and_src_mirrors_byte_identical(self):
        pairs = [
            ("mlog/compiler.py", "src/compiler.py"),
            ("mlog/parser.py", "src/parser.py"),
            ("mlog/optimizer.py", "src/optimizer.py"),
            ("mlog/ir.py", "src/ir.py"),
            ("mlog/metadata.py", "src/metadata.py"),
            ("mlog/__init__.py", "src/mlog.py"),
        ]
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                with open(os.path.join(REPO_ROOT, left), "rb") as f1:
                    b1 = f1.read()
                with open(os.path.join(REPO_ROOT, right), "rb") as f2:
                    b2 = f2.read()
                self.assertEqual(b1, b2, f"{left} and {right} diverged")

    def test_compiler_temp_and_literal_token_helpers(self):
        for t in ("__tmp0", "__tmp1", "__tmp511", "__tmp512", "__tmp1024"):
            self.assertTrue(_is_compiler_temp(t), t)
        for non_t in ("", "__tmp", "__tmpa", "__tmp-1", "__if_else_0", "x", "@time"):
            self.assertFalse(_is_compiler_temp(non_t), non_t)

        labels = {"L0"}
        for lit in ("", "true", "false", "null", "L0", '"abc"', "%ff00ff", "0", "42", "-7", "+1.5", ".25", "1e-3"):
            self.assertTrue(_is_literal_or_constant_token(lit, labels), lit)
        for var in ("x", "_x", "α", "@time", "@counter", "inf", "-inf", "nan", "-nan"):
            self.assertFalse(_is_literal_or_constant_token(var, labels), var)

    def test_jump_threading_to_fallthrough_still_triggers_temp_propagation(self):
        # J1 -> L1 -> L2, where L1 is immediately followed by L2, so:
        # Iter 1: JumpThreading rewrites J1 -> L2; Fallthrough removes J1 (c4=True).
        # Because L2 is still referenced by L1's trailing jump, L2 remains a block leader
        # and __tmp0 must NOT be folded across it; meanwhile a second fallthrough before
        # an unreferenced label L_unbuf still triggers temp propagation via c4=True.
        ir_threaded = [
            IRSet(to="__tmp0", from_="a"),
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L2"),
            IROp(op="add", dest="x", a="__tmp0", b="1"),
            IRJump(target="L_done", cond="always", a="0", b="0"),
            IRLabel(name="L1"),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRLabel(name="L_done"),
        ]
        out_threaded = IROptimizerPipeline().optimize(ir_threaded)
        self.assertEqual(
            out_threaded,
            [
                IRSet(to="__tmp0", from_="a"),
                IRLabel(name="L2"),
                IROp(op="add", dest="x", a="__tmp0", b="1"),
                IRJump(target="L_done", cond="always", a="0", b="0"),
                IRLabel(name="L1"),
                IRJump(target="L2", cond="always", a="0", b="0"),
                IRLabel(name="L_done"),
            ],
        )
        self.assertEqual(IROptimizerPipeline().optimize(out_threaded), out_threaded)

        ir_fallthrough = [
            IRSet(to="__tmp0", from_="a"),
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L1"),
            IROp(op="add", dest="x", a="__tmp0", b="1"),
        ]
        out_fallthrough = IROptimizerPipeline().optimize(ir_fallthrough)
        self.assertEqual(
            out_fallthrough,
            [IRLabel(name="L1"), IROp(op="add", dest="x", a="a", b="1")],
        )
        self.assertEqual(IROptimizerPipeline().optimize(out_fallthrough), out_fallthrough)

    def test_liveness_and_cfg_across_join_loop_and_barriers(self):
        ir = [
            IROp(op="add", dest="__tmp0", a="x", b="1"),
            IRJump(target="L_else", cond="equal", a="flag", b="0"),
            IROp(op="add", dest="__tmp1", a="__tmp0", b="2"),
            IRJump(target="L_join", cond="always", a="0", b="0"),
            IRLabel(name="L_else"),
            IROp(op="mul", dest="__tmp1", a="__tmp0", b="3"),
            IRLabel(name="L_join"),
            IRRaw(opcode="sync", args=["__tmp1"]),
            IROp(op="add", dest="__tmp2", a="__tmp1", b="__tmp0"),
            IRSet(to="res", from_="__tmp2"),
        ]
        cfg = build_ir_cfg(ir)
        self.assertGreaterEqual(len(cfg.blocks), 4)
        liveness = analyze_liveness(ir)
        self.assertIn("__tmp1", liveness.pinned_temps)
        self.assertIn("__tmp0", liveness.pinned_temps)
        self.assertIn("__tmp1", liveness.interference["__tmp0"])

        out = IROptimizerPipeline().optimize(ir)
        # Both __tmp0 and __tmp1 are pinned by sync barrier (live across sync),
        # so __tmp2 must NOT be recolored to __tmp0 or __tmp1.
        self.assertIn(IROp(op="add", dest="res", a="__tmp1", b="__tmp0"), out)
        self.assertEqual(IROptimizerPipeline().optimize(out), out)

    def test_idempotence_and_sourcelocation_across_examples_and_workloads(self):
        pipe = IROptimizerPipeline()
        example_files = sorted(glob.glob(os.path.join(REPO_ROOT, "examples", "compiler", "*.py")))
        for path in example_files:
            if not os.path.exists(os.path.splitext(path)[0] + ".mlog"):
                continue
            with self.subTest(example=os.path.basename(path)):
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                allow_fn = os.path.basename(path) == "functions.py"
                res_f = compile_py(src, filename=path, allow_functions=allow_fn, optimize=False)
                res_t = compile_py(src, filename=path, allow_functions=allow_fn, optimize=True)
                self.assertEqual(pipe.optimize(res_t.ir), res_t.ir)
                for node in res_t.ir:
                    self.assertIsNotNone(node.loc)
                self.assertTrue(res_f.mlog.strip())
                self.assertTrue(res_t.mlog.strip())

        # Verify @counter safety guard still preserves raw @counter IR verbatim
        res_cnt = compile_py("from mlog import raw, set\nset(raw('@counter'), 0)\n", optimize=True)
        self.assertEqual(res_cnt.mlog.strip(), "set @counter 0")


if __name__ == "__main__":
    unittest.main()

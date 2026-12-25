"""Pure-Python regression tests for Milestone R optimizer correctness fixes."""

import inspect
import os
import unittest

from mlog import compile_py, decompile_with_source_map
from mlog.ir import IROp, IRRaw, IRSet
from mlog.optimizer import (
    _RAW_KEYWORD_INDICES,
    IROptimizerPipeline,
    SingleUseTempPropagationPass,
    _classify_ir_raw,
    _get_ir_defs_uses,
    analyze_liveness,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestMilestoneROptimizer(unittest.TestCase):
    """Verify Milestone R metadata, barrier, and checkpoint-order fixes."""

    def test_default_optimize_remains_false(self):
        self.assertIs(inspect.signature(compile_py).parameters["optimize"].default, False)

    def test_optimizer_mirror_byte_identical(self):
        with open(os.path.join(REPO_ROOT, "src", "optimizer.py"), "rb") as f1:
            b1 = f1.read()
        with open(os.path.join(REPO_ROOT, "mlog", "optimizer.py"), "rb") as f2:
            b2 = f2.read()
        self.assertEqual(b1, b2)

    def test_raw_keyword_indices_match_mindustry_v160_7(self):
        # Dynamic LVar operands must NOT be classified as keywords:
        self.assertNotIn("ubind", _RAW_KEYWORD_INDICES)
        self.assertNotIn("spawn", _RAW_KEYWORD_INDICES)
        self.assertNotIn("weatherset", _RAW_KEYWORD_INDICES)
        self.assertNotIn("weathersense", _RAW_KEYWORD_INDICES)
        self.assertNotIn("setprop", _RAW_KEYWORD_INDICES)
        self.assertEqual(_RAW_KEYWORD_INDICES["radar"], {0, 1, 2, 3})
        self.assertEqual(_RAW_KEYWORD_INDICES["status"], {0})
        # ulocate arg 1 (BlockFlag) IS a keyword:
        self.assertEqual(_RAW_KEYWORD_INDICES["ulocate"], {0, 1})

    def test_single_use_and_liveness_preserve_dynamic_raw_temp_operands(self):
        cases = [
            IRRaw(opcode="ubind", args=["__tmp0"]),
            IRRaw(opcode="spawn", args=["__tmp0", "10", "10", "0", "@sharded", "u", "1"]),
            IRRaw(opcode="weatherset", args=["__tmp0", "1"]),
            IRRaw(opcode="setprop", args=["__tmp0", "u", "12"]),
            IRRaw(opcode="status", args=["false", "__tmp0", "u", "5"]),
            IRRaw(opcode="radar", args=["enemy", "any", "any", "distance", "turret1", "__tmp0", "t"]),
        ]
        pipe = IROptimizerPipeline()
        for raw_use in cases:
            with self.subTest(opcode=raw_use.opcode):
                ir = [
                    IROp(op="add", dest="__tmp0", a="x", b="0"),
                    raw_use,
                    IROp(op="add", dest="__tmp1", a="y", b="1"),
                    IRSet(to="z", from_="__tmp1"),
                ]
                defs, uses, is_barrier = _get_ir_defs_uses(raw_use, set())
                self.assertFalse(is_barrier)
                self.assertIn("__tmp0", uses)
                self.assertNotIn("__tmp0", defs)

                opt = pipe.optimize(ir)
                self.assertTrue(
                    any(isinstance(n, IROp) and n.dest == "__tmp0" for n in opt),
                    f"Producer of __tmp0 was wrongly deleted for {raw_use.opcode}: {opt}",
                )

    def test_raw_set_op_jump_treated_as_opaque_barriers(self):
        for raw_instr in (
            IRRaw(opcode="set", args=["x", "99"]),
            IRRaw(opcode="op", args=["add", "x", "a", "b"]),
            IRRaw(opcode="jump", args=["0", "always", "0", "0"]),
        ):
            with self.subTest(opcode=raw_instr.opcode):
                defs, non_sub, is_known = _classify_ir_raw(raw_instr)
                self.assertFalse(is_known)
                self.assertEqual(defs, [])
                self.assertEqual(non_sub, set())

                ir = [
                    IRSet(to="__tmp0", from_="x"),
                    raw_instr,
                    IRSet(to="y", from_="__tmp0"),
                ]
                opt = SingleUseTempPropagationPass().optimize(ir)
                self.assertEqual(opt, ir)
                liv = analyze_liveness(ir)
                self.assertIn("__tmp0", liv.pinned_temps)

    def test_radar_sort_order_compile_py_preserved(self):
        src = (
            "from mlog import radar, stop\n"
            "order = 1\n"
            "t = radar('enemy', 'any', 'any', 'distance', 'turret1', order + 0)\n"
            "stop()\n"
        )
        res_opt = compile_py(src, fold_constants=False, optimize=True)
        self.assertIn("op add __tmp0 order 0", res_opt.mlog)
        self.assertIn("radar enemy any any distance turret1 __tmp0 t", res_opt.mlog)

    def test_direct_dest_folding_preserves_user_var_order(self):
        # User variable x must NOT be folded across intervening write to user variable z.
        ir_user = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="z", from_="10"),
            IRSet(to="x", from_="__tmp0"),
        ]
        self.assertEqual(SingleUseTempPropagationPass().optimize(ir_user), ir_user)

        # Intervening write to another temp (__tmp1) does NOT change observable state,
        # so direct-dest folding into x remains allowed.
        ir_temp = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="__tmp1", from_="10"),
            IRSet(to="x", from_="__tmp0"),
            IRSet(to="w", from_="__tmp1"),
        ]
        out_temp = SingleUseTempPropagationPass().optimize(ir_temp)
        self.assertIn(IROp(op="add", dest="x", a="a", b="b"), out_temp)

    def test_direct_dest_folding_across_eliminated_dead_temp(self):
        # Regression check: dead temp turned into None in sweep must not spuriously block folding.
        ir = [
            IROp(op="add", dest="__tmp0", a="a", b="b"),
            IRSet(to="__tmp1", from_="123"),  # dead, becomes None
            IRSet(to="x", from_="__tmp0"),
        ]
        out = SingleUseTempPropagationPass().optimize(ir)
        self.assertEqual(out, [IROp(op="add", dest="x", a="a", b="b")])

    def test_content_aware_sourcemap_preserved_under_optimize(self):
        src = (
            "from mlog import print, raw, stop\n"
            "item = raw('@copper')\n"
            "x = 5\n"
            "if x > 2:\n"
            "    print(item)\n"
            "else:\n"
            "    pass\n"
            "stop()\n"
        )
        res_b = compile_py(src, optimize=False)
        res_o = compile_py(src, optimize=True)
        py_b, sm_b = decompile_with_source_map(res_b.mlog, content_aware=True)
        py_o, sm_o = decompile_with_source_map(res_o.mlog, content_aware=True)
        self.assertIn("content.items.copper", py_b)
        self.assertIn("content.items.copper", py_o)
        self.assertGreater(len(sm_b.mappings), 0)
        self.assertGreater(len(sm_o.mappings), 0)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for Milestone C IR Peephole & CFG Optimizer passes (C1-C4)."""

import tempfile
import unittest
from pathlib import Path

from mlog import compile_py, main
from mlog.decompiler import decompile
from mlog.emitter import Emitter
from mlog.errors import CompileError
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.optimizer import (
    FallthroughJumpEliminationPass,
    IROptimizerPipeline,
    JumpThreadingPass,
    PassThroughOptimizer,
    SelfCopyEliminationPass,
    SingleUseTempPropagationPass,
    TempRegisterReusePass,
    analyze_liveness,
)


class TestC1FallthroughJumpElimination(unittest.TestCase):
    """Tests for Stage C1: FallthroughJumpEliminationPass."""

    def test_direct_fallthrough_eliminated(self):
        ir = [
            IRSet(to="x", from_="1"),
            IRJump(target="L_next", cond="always", a="0", b="0"),
            IRLabel(name="L_next"),
            IRSet(to="y", from_="2"),
        ]
        out = FallthroughJumpEliminationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(mlog.strip().splitlines(), ["set x 1", "set y 2"])

    def test_fallthrough_through_consecutive_labels_and_chained_jumps(self):
        ir = [
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L1"),
            IRLabel(name="L2"),
            IRSet(to="x", from_="42"),
            IRJump(target="L_eof", cond="always", a="0", b="0"),
            IRLabel(name="L_eof"),
        ]
        out = FallthroughJumpEliminationPass().optimize(ir)
        mlog, label_table = Emitter(out).emit()
        self.assertEqual(mlog.strip().splitlines(), ["set x 42"])
        self.assertEqual(label_table["L1"], 0)
        self.assertEqual(label_table["L2"], 0)
        self.assertEqual(label_table["L_eof"], 1)

    def test_empty_basic_blocks_preserved_and_fallthrough_removed(self):
        src = (
            "if a > 0:\n"
            "    x = 1\n"
            "else:\n"
            "    pass\n"
            "y = 2\n"
        )
        res_base = compile_py(src, optimize=False)
        res_opt = compile_py(src, optimize=True)
        self.assertIn("always 0 0", res_base.mlog)
        self.assertNotIn("always 0 0", res_opt.mlog)
        self.assertEqual(
            res_opt.mlog.strip().splitlines(),
            ["jump 2 lessThanEq a 0", "set x 1", "set y 2"],
        )

    def test_conditional_jump_to_next_instruction_preserved(self):
        ir = [
            IRJump(target="L_next", cond="equal", a="x", b="0"),
            IRLabel(name="L_next"),
            IRSet(to="y", from_="1"),
        ]
        out = FallthroughJumpEliminationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(
            mlog.strip().splitlines(),
            ["jump 1 equal x 0", "set y 1"],
        )

    def test_non_fallthrough_jump_preserved(self):
        ir = [
            IRJump(target="L_far", cond="always", a="0", b="0"),
            IRSet(to="x", from_="1"),
            IRLabel(name="L_far"),
            IRSet(to="y", from_="2"),
        ]
        out = FallthroughJumpEliminationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(
            mlog.strip().splitlines(),
            ["jump 2 always 0 0", "set x 1", "set y 2"],
        )

    def test_function_return_labels_preserved(self):
        src = (
            "def f(v):\n"
            "    if v > 0:\n"
            "        return v + 1\n"
            "    else:\n"
            "        pass\n"
            "    return 0\n"
            "r = f(5)\n"
        )
        res_opt = compile_py(src, allow_functions=True, optimize=True)
        ret_labels = [k for k in res_opt.label_table if k.startswith("__ret_f_")]
        self.assertEqual(len(ret_labels), 1)
        # Return address label must still point to the instruction right after call jump
        self.assertIn(f"set __ret_f {res_opt.label_table[ret_labels[0]]}", res_opt.mlog)
        self.assertIn("set @counter __ret_f", res_opt.mlog)

    def test_loop_headers_latches_and_trailing_break(self):
        # Back-edge latch jump must never be removed
        src_loop = "s = 0\nfor i in range(5):\n    s += i\n"
        res_loop = compile_py(src_loop, optimize=True)
        self.assertIn("jump 2 lessThan i 5", res_loop.mlog)

        # while True with trailing break at EOF removes fallthrough break jump
        src_wt = (
            "i = 0\n"
            "while True:\n"
            "    i += 1\n"
            "    if i < 3:\n"
            "        continue\n"
            "    break\n"
        )
        res_base = compile_py(src_wt, optimize=False)
        res_opt = compile_py(src_wt, optimize=True)
        self.assertEqual(len(res_base.mlog.strip().splitlines()), 5)
        self.assertEqual(
            res_opt.mlog.strip().splitlines(),
            [
                "set i 0",
                "op add i i 1",
                "jump 4 greaterThanEq i 3",
                "jump 1 always 0 0",
            ],
        )

    def test_preserves_counter_and_numeric_jump_layouts(self):
        ir_counter = [
            IRSet(to="saved", from_="@counter"),
            IRJump(target="L_next", cond="always", a="0", b="0"),
            IRLabel(name="L_next"),
            IRSet(to="x", from_="1"),
        ]
        out_counter = FallthroughJumpEliminationPass().optimize(ir_counter)
        self.assertEqual(len(out_counter), len(ir_counter))

        ir_num = [
            IRJump(target="2", cond="always", a="0", b="0"),
            IRJump(target="L_next", cond="always", a="0", b="0"),
            IRLabel(name="L_next"),
            IRSet(to="x", from_="1"),
        ]
        out_num = FallthroughJumpEliminationPass().optimize(ir_num)
        self.assertEqual(len(out_num), len(ir_num))

    def test_decompiler_roundtrip_c1(self):
        src1 = "if a > 0:\n    x = 1\nelse:\n    pass\ny = 2\n"
        mlog1 = compile_py(src1, optimize=True).mlog
        py1 = decompile(mlog1)
        self.assertNotIn("[UNSTRUCTURED REGION]", py1)
        self.assertEqual(compile_py(py1).mlog.strip(), mlog1.strip())

        src2 = "i = 0\nwhile True:\n    i += 1\n    if i < 3:\n        continue\n    break\n"
        mlog2 = compile_py(src2, optimize=True).mlog
        py2 = decompile(mlog2)
        self.assertNotIn("[UNSTRUCTURED REGION]", py2)
        self.assertTrue(compile_py(py2).mlog.strip())

    def test_passthrough_unchanged_by_default(self):
        src = "if a > 0:\n    x = 1\nelse:\n    pass\ny = 2\n"
        res_default = compile_py(src)
        res_false = compile_py(src, optimize=False)
        self.assertEqual(res_default.mlog, res_false.mlog)
        self.assertIn("always 0 0", res_default.mlog)
        self.assertEqual(PassThroughOptimizer().optimize(res_default.ir), res_default.ir)


class TestC2JumpThreading(unittest.TestCase):
    """Tests for Stage C2: JumpThreadingPass."""

    def test_simple_jump_chain(self):
        ir = [
            IRJump(target="B", cond="always", a="0", b="0"),
            IRSet(to="skipped", from_="1"),
            IRLabel(name="B"),
            IRJump(target="C", cond="always", a="0", b="0"),
            IRSet(to="also_skipped", from_="2"),
            IRLabel(name="C"),
            IRSet(to="out", from_="3"),
        ]
        out = JumpThreadingPass().optimize(ir)
        self.assertEqual(out[0].target, "C")

    def test_multiple_intermediate_labels(self):
        ir = [
            IRJump(target="B1", cond="always", a="0", b="0"),
            IRSet(to="x", from_="1"),
            IRLabel(name="B1"),
            IRLabel(name="B2"),
            IRJump(target="C1", cond="always", a="0", b="0"),
            IRSet(to="y", from_="2"),
            IRLabel(name="C1"),
            IRLabel(name="C2"),
            IRJump(target="D", cond="always", a="0", b="0"),
            IRSet(to="z", from_="3"),
            IRLabel(name="D"),
            IRSet(to="done", from_="4"),
        ]
        out = JumpThreadingPass().optimize(ir)
        self.assertEqual(out[0].target, "D")
        self.assertEqual(out[4].target, "D")

    def test_cyclic_jumps_terminate_and_are_idempotent(self):
        # Self-loop and 2-node pure jump cycle must terminate without oscillation
        ir = [
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L1"),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRLabel(name="L2"),
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L_self"),
            IRJump(target="L_self", cond="always", a="0", b="0"),
        ]
        p = JumpThreadingPass()
        out1 = p.optimize(ir)
        out2 = p.optimize(out1)
        self.assertEqual(out1, out2)
        self.assertEqual(out1[0].target, "L1")
        self.assertEqual(out1[2].target, "L2")
        self.assertEqual(out1[4].target, "L1")
        self.assertEqual(out1[6].target, "L_self")

    def test_conditional_jumps_threaded_only_through_unconditional(self):
        # Conditional jump targeting an unconditional jump IS threaded:
        ir_ok = [
            IRJump(target="L1", cond="equal", a="x", b="0"),
            IRSet(to="y", from_="1"),
            IRLabel(name="L1"),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRSet(to="y", from_="2"),
            IRLabel(name="L2"),
            IRSet(to="z", from_="3"),
        ]
        out_ok = JumpThreadingPass().optimize(ir_ok)
        self.assertEqual(out_ok[0].target, "L2")
        self.assertEqual(out_ok[0].cond, "equal")

        # Jump targeting a conditional jump MUST NOT bypass the intermediate condition:
        ir_no = [
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRSet(to="x", from_="1"),
            IRLabel(name="L1"),
            IRJump(target="L2", cond="lessThan", a="a", b="5"),
            IRSet(to="y", from_="2"),
            IRLabel(name="L2"),
            IRSet(to="z", from_="3"),
        ]
        out_no = JumpThreadingPass().optimize(ir_no)
        self.assertEqual(out_no[0].target, "L1")

    def test_does_not_cross_raw_instructions(self):
        ir = [
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRSet(to="x", from_="1"),
            IRLabel(name="L1"),
            IRRaw(opcode="print", args=['"hi"']),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRLabel(name="L2"),
            IRSet(to="y", from_="2"),
        ]
        out = JumpThreadingPass().optimize(ir)
        self.assertEqual(out[0].target, "L1")

    def test_function_call_and_return_boundaries_preserved(self):
        ir = [
            IRSet(to="__ret_f", from_="__ret_f_0"),
            IRJump(target="__fn_f", cond="always", a="0", b="0"),
            IRLabel(name="__ret_f_0"),
            IRJump(target="L_done", cond="always", a="0", b="0"),
            IRLabel(name="__fn_f"),
            IRJump(target="__fn_body", cond="always", a="0", b="0"),
            IRLabel(name="__fn_body"),
            IRSet(to="__retval_f", from_="1"),
            IRSet(to="@counter", from_="__ret_f"),
            IRLabel(name="L_done"),
            IRSet(to="out", from_="__retval_f"),
        ]
        out = JumpThreadingPass().optimize(ir)
        # Do not thread across __fn_f entry label
        self.assertEqual(out[1].target, "__fn_f")
        self.assertEqual(out[0].from_, "__ret_f_0")

    def test_nested_branches_and_loop_break_continue_threaded(self):
        src_nested = (
            "if a > 0:\n"
            "    if b > 0:\n"
            "        x = 1\n"
            "    else:\n"
            "        x = 2\n"
            "else:\n"
            "    x = 3\n"
            "z = 4\n"
        )
        res_base = compile_py(src_nested, optimize=False)
        res_opt = compile_py(src_nested, optimize=True)
        # Inner if's trailing jump to __if_end_3 -> __if_end_1 (address 7) directly
        opt_lines = res_opt.mlog.strip().splitlines()
        self.assertEqual(opt_lines[3], "jump 7 always 0 0")
        self.assertEqual(opt_lines[5], "jump 7 always 0 0")
        # Both branches still execute identically and recompile
        self.assertEqual(len(opt_lines), len(res_base.mlog.strip().splitlines()))

        src_loop = (
            "if flag:\n"
            "    for i in range(5):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        if i == 4:\n"
            "            break\n"
            "        s += i\n"
            "else:\n"
            "    s = -1\n"
            "done = 1\n"
        )
        res_loop_opt = compile_py(src_loop, optimize=True)
        # break jumps directly to done = 1 instead of intermediate jump to if_end
        self.assertNotIn("jump 8 always 0 0", res_loop_opt.mlog)


class TestC3SelfCopyAndSingleUseTemp(unittest.TestCase):
    """Tests for Stage C3: SelfCopyEliminationPass and SingleUseTempPropagationPass."""

    def test_self_copy_elimination_and_special_register_guards(self):
        ir = [
            IRSet(to="x", from_="x"),
            IRSet(to="@unit", from_="@unit"),
            IRSet(to="true", from_="true"),
            IRRaw(opcode="set", args=["y", "y"]),
            IRSet(to="z", from_="1"),
        ]
        out = SelfCopyEliminationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(
            mlog.strip().splitlines(),
            [
                "set @unit @unit",
                "set true true",
                "set y y",
                "set z 1",
            ],
        )

        # @counter self-copy (infinite loop) and layout-sensitive programs are preserved
        ir_counter = [
            IRSet(to="x", from_="x"),
            IRSet(to="@counter", from_="@counter"),
        ]
        out_counter = SelfCopyEliminationPass().optimize(ir_counter)
        self.assertEqual(len(out_counter), 2)

    def test_single_use_temp_forward_and_dest_folding(self):
        ir = [
            IRSet(to="__tmp0", from_="5"),
            IROp(op="add", dest="__tmp1", a="a", b="__tmp0"),
            IRSet(to="res", from_="__tmp1"),
            IRRaw(opcode="read", args=["__tmp2", "cell1", "idx"]),
            IRSet(to="val", from_="__tmp2"),
            IRSet(to="__tmp3", from_="val"),
            IRRaw(opcode="print", args=["__tmp3"]),
        ]
        out = SingleUseTempPropagationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(
            mlog.strip().splitlines(),
            [
                "op add res a 5",
                "read val cell1 idx",
                "print val",
            ],
        )

    def test_multiple_use_temporary_preserved(self):
        ir = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IRSet(to="x", from_="__tmp0"),
            IRSet(to="y", from_="__tmp0"),
        ]
        out = SingleUseTempPropagationPass().optimize(ir)
        self.assertEqual(len(out), 3)

        ir_same_instr = [
            IRSet(to="__tmp0", from_="5"),
            IROp(op="mul", dest="z", a="__tmp0", b="__tmp0"),
        ]
        out_same = SingleUseTempPropagationPass().optimize(ir_same_instr)
        self.assertEqual(len(out_same), 2)

    def test_dead_pure_temporary_eliminated_and_side_effect_preserved(self):
        ir = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IRSet(to="__tmp1", from_="42"),
            IROp(op="rand", dest="__tmp2", a="10", b="0"),
            IRRaw(opcode="read", args=["__tmp3", "cell1", "0"]),
            IRSet(to="dead_user", from_="99"),
        ]
        out = SingleUseTempPropagationPass().optimize(ir)
        mlog, _ = Emitter(out).emit()
        self.assertEqual(
            mlog.strip().splitlines(),
            [
                "op rand __tmp2 10 0",
                "read __tmp3 cell1 0",
                "set dead_user 99",
            ],
        )

    def test_branch_and_loop_boundaries_not_crossed(self):
        # Across branch boundary: must NOT propagate __tmp0 into branch body
        ir_branch = [
            IRSet(to="__tmp0", from_="x"),
            IRJump(target="L_else", cond="equal", a="cond", b="0"),
            IRSet(to="y", from_="__tmp0"),
            IRLabel(name="L_else"),
            IRSet(to="z", from_="1"),
        ]
        out_branch = SingleUseTempPropagationPass().optimize(ir_branch)
        self.assertEqual(len(out_branch), len(ir_branch))

        # Across loop header label: must NOT propagate __tmp0 into loop
        ir_loop = [
            IRSet(to="__tmp0", from_="10"),
            IRLabel(name="L_loop"),
            IROp(op="add", dest="s", a="s", b="__tmp0"),
            IRJump(target="L_loop", cond="lessThan", a="s", b="100"),
        ]
        out_loop = SingleUseTempPropagationPass().optimize(ir_loop)
        self.assertEqual(len(out_loop), len(ir_loop))

    def test_function_calls_and_intervening_overwrite_guards(self):
        # Function return value capture in same block IS folded, while
        # temp defined before a call is NOT propagated across the call.
        src = (
            "def inc(v):\n"
            "    return v + 1\n"
            "r = inc(x) + inc(y)\n"
        )
        res_base = compile_py(src, allow_functions=True, optimize=False)
        res_opt = compile_py(src, allow_functions=True, optimize=True)
        # First call capture __tmp0 crosses second call -> preserved;
        # Second call capture __tmp1 is immediately before op add -> eliminated.
        self.assertIn("set __tmp0 __retval_inc", res_opt.mlog)
        self.assertNotIn("set __tmp1 __retval_inc", res_opt.mlog)
        self.assertLess(
            len(res_opt.mlog.strip().splitlines()),
            len(res_base.mlog.strip().splitlines()),
        )

    def test_raw_mlog_barrier_and_special_registers(self):
        # Unknown raw opcode acts as barrier; @time / @counter never propagated
        ir_raw = [
            IRSet(to="__tmp0", from_="x"),
            IRRaw(opcode="custom_mod_op", args=["z"]),
            IRSet(to="y", from_="__tmp0"),
        ]
        self.assertEqual(len(SingleUseTempPropagationPass().optimize(ir_raw)), 3)

        ir_special = [
            IRSet(to="__tmp0", from_="@time"),
            IRRaw(opcode="wait", args=["1"]),
            IROp(op="sub", dest="dt", a="@time", b="__tmp0"),
            IROp(op="add", dest="__tmp1", a="a", b="1"),
            IRSet(to="@counter", from_="__tmp1"),
        ]
        out_spec = SingleUseTempPropagationPass().optimize(ir_special)
        self.assertEqual(len(out_spec), len(ir_special))

    def test_intervening_write_or_read_blocks_dest_folding(self):
        # Reading x between producer and set x __tmp0 must block folding
        ir = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IRRaw(opcode="print", args=["x"]),
            IRSet(to="x", from_="__tmp0"),
        ]
        out = SingleUseTempPropagationPass().optimize(ir)
        self.assertEqual(len(out), 3)

    def test_decompiler_roundtrip_c3(self):
        src = (
            "def add1(v):\n"
            "    return v + 1\n"
            "a = add1(x) + 2\n"
            "b = add1(y) + add1(z)\n"
        )
        mlog = compile_py(src, allow_functions=True, optimize=True).mlog
        py = decompile(mlog)
        self.assertNotIn("[UNSTRUCTURED REGION]", py)
        self.assertTrue(compile_py(py, allow_functions=True).mlog.strip())


class TestC4LivenessAndRegisterReuse(unittest.TestCase):
    """Tests for Stage C4: CFG, LivenessAnalysis, interference, and TempRegisterReusePass."""

    def test_cfg_and_liveness_across_control_flow_join(self):
        # __tmp0 defined before branch, used only in then-branch;
        # __tmp1 defined in else-branch, __tmp2 live across both into merge -> interferes with both.
        ir = [
            IROp(op="add", dest="__tmp2", a="x", b="1"),
            IROp(op="add", dest="__tmp0", a="a", b="2"),
            IRJump(target="L_else", cond="equal", a="cond", b="0"),
            IROp(op="mul", dest="r", a="__tmp0", b="3"),
            IRJump(target="L_end", cond="always", a="0", b="0"),
            IRLabel(name="L_else"),
            IROp(op="add", dest="__tmp1", a="b", b="4"),
            IROp(op="sub", dest="r", a="__tmp1", b="1"),
            IRLabel(name="L_end"),
            IROp(op="add", dest="out", a="r", b="__tmp2"),
        ]
        liv = analyze_liveness(ir)
        cfg = liv.cfg
        self.assertGreaterEqual(len(cfg.blocks), 4)
        # Entry block has two successors (then and L_else)
        self.assertEqual(len(cfg.blocks[0].succs), 2)
        # L_end block has two predecessors (then-jump and L_else fallthrough)
        end_blk = cfg.blocks[cfg.label_to_block["L_end"]]
        self.assertEqual(len(end_blk.preds), 2)
        self.assertIn("__tmp2", end_blk.live_in)
        # __tmp2 interferes with both __tmp0 and __tmp1; __tmp0 and __tmp1 do NOT interfere
        self.assertIn("__tmp0", liv.interference["__tmp2"])
        self.assertIn("__tmp1", liv.interference["__tmp2"])
        self.assertNotIn("__tmp1", liv.interference["__tmp0"])

        out = TempRegisterReusePass().optimize(ir)
        # __tmp0 and __tmp1 can safely share __tmp1/__tmp0 while __tmp2 stays distinct
        used_tmps = {
            tok
            for ins in out
            for tok in ([ins.dest, ins.a, ins.b] if isinstance(ins, IROp) else [])
            if tok.startswith("__tmp")
        }
        self.assertEqual(len(used_tmps), 2)

    def test_loop_back_edge_preserves_loop_carried_temp(self):
        # __tmp0 is computed before loop and used inside loop -> must interfere with __tmp1 inside loop
        ir = [
            IROp(op="add", dest="__tmp0", a="n", b="1"),
            IRSet(to="i", from_="0"),
            IRLabel(name="L_loop"),
            IROp(op="mul", dest="__tmp1", a="i", b="2"),
            IROp(op="add", dest="s", a="s", b="__tmp1"),
            IROp(op="add", dest="i", a="i", b="1"),
            IRJump(target="L_loop", cond="lessThan", a="i", b="__tmp0"),
        ]
        liv = analyze_liveness(ir)
        loop_blk = liv.cfg.blocks[liv.cfg.label_to_block["L_loop"]]
        self.assertIn("__tmp0", loop_blk.live_in)
        self.assertIn("__tmp0", loop_blk.live_out)
        self.assertIn("__tmp1", liv.interference["__tmp0"])

        out = TempRegisterReusePass().optimize(ir)
        # __tmp0 and __tmp1 MUST remain distinct registers
        self.assertEqual(out[0].dest, "__tmp0")
        self.assertEqual(out[3].dest, "__tmp1")

    def test_function_call_return_edges_prevent_clobbering_live_temp(self):
        # __tmp0 is live across call to f(); __tmp1 inside f() MUST interfere with __tmp0
        ir = [
            IRJump(target="__main", cond="always", a="0", b="0"),
            IRLabel(name="__fn_f"),
            IROp(op="mul", dest="__tmp1", a="p", b="2"),
            IROp(op="add", dest="__retval_f", a="__tmp1", b="1"),
            IRSet(to="@counter", from_="__ret_f"),
            IRLabel(name="__main"),
            IROp(op="add", dest="__tmp0", a="x", b="5"),
            IRSet(to="p", from_="y"),
            IRSet(to="__ret_f", from_="__ret_f_0"),
            IRJump(target="__fn_f", cond="always", a="0", b="0"),
            IRLabel(name="__ret_f_0"),
            IROp(op="add", dest="res", a="__tmp0", b="__retval_f"),
        ]
        liv = analyze_liveness(ir)
        self.assertIn("__tmp1", liv.interference["__tmp0"])
        out = TempRegisterReusePass().optimize(ir)
        # Both __tmp0 and __tmp1 stay distinct
        self.assertNotEqual(out[2].dest, out[6].dest)

    def test_sequential_disjoint_temps_reused_and_idempotent(self):
        ir = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IROp(op="sub", dest="__tmp1", a="b", b="2"),
            IROp(op="mul", dest="r1", a="__tmp0", b="__tmp1"),
            IROp(op="add", dest="__tmp2", a="c", b="3"),
            IROp(op="sub", dest="__tmp3", a="d", b="4"),
            IROp(op="mul", dest="r2", a="__tmp2", b="__tmp3"),
        ]
        p = TempRegisterReusePass()
        out1 = p.optimize(ir)
        out2 = p.optimize(out1)
        self.assertEqual(out1, out2)
        self.assertEqual(out1[3].dest, "__tmp0")
        self.assertEqual(out1[4].dest, "__tmp1")

    def test_opaque_raw_barrier_pins_live_temps_and_special_vars_untouched(self):
        ir = [
            IROp(op="add", dest="__tmp0", a="x", b="1"),
            IRRaw(opcode="custom_mod", args=["z"]),
            IROp(op="add", dest="r1", a="__tmp0", b="2"),
            IROp(op="add", dest="__tmp1", a="y", b="3"),
            IROp(op="add", dest="r2", a="__tmp1", b="4"),
        ]
        liv = analyze_liveness(ir)
        self.assertIn("__tmp0", liv.pinned_temps)
        out = TempRegisterReusePass().optimize(ir)
        # __tmp0 is pinned across the unknown raw instruction, so __tmp1 cannot reuse __tmp0
        self.assertEqual(out[0].dest, "__tmp0")
        self.assertNotEqual(out[3].dest, "__tmp0")

    def test_uninitialized_temp_and_multi_output_raw_interference(self):
        # Live-in at entry -> pinned
        ir_entry = [
            IROp(op="add", dest="x", a="__tmp5", b="1"),
            IROp(op="add", dest="__tmp0", a="y", b="2"),
            IRSet(to="z", from_="__tmp0"),
        ]
        liv_entry = analyze_liveness(ir_entry)
        self.assertIn("__tmp5", liv_entry.pinned_temps)

        # Multi-output unpackcolor: all 4 outputs interfere with each other and input
        ir_unpack = [
            IRRaw(opcode="unpackcolor", args=["__tmp0", "__tmp1", "__tmp2", "__tmp3", "__tmp4"]),
            IRRaw(opcode="print", args=["__tmp0"]),
        ]
        liv_unpack = analyze_liveness(ir_unpack)
        for t in ("__tmp1", "__tmp2", "__tmp3", "__tmp4"):
            self.assertIn(t, liv_unpack.interference["__tmp0"])

    def test_pipeline_idempotence_and_temp_reduction(self):
        src = (
            "def f(a, b):\n"
            "    return (a + 1) * (b + 2)\n"
            "total = 0\n"
            "for i in range(4):\n"
            "    if i % 2 == 0:\n"
            "        total += (i + 1) * (i + 2) + f(i, i + 1)\n"
            "    else:\n"
            "        pass\n"
        )
        res_base = compile_py(src, allow_functions=True, optimize=False)
        res_opt = compile_py(src, allow_functions=True, optimize=True)
        pipeline = IROptimizerPipeline()
        ir_once = pipeline.optimize(res_base.ir)
        ir_twice = pipeline.optimize(ir_once)
        self.assertEqual(ir_once, ir_twice)

        base_tmps = {t for t in res_base.mlog.split() if t.startswith("__tmp")}
        opt_tmps = {t for t in res_opt.mlog.split() if t.startswith("__tmp")}
        self.assertLess(len(opt_tmps), len(base_tmps))

    def test_decompiler_roundtrip_c4_pipeline(self):
        src = (
            "x = (a + 1) * (b + 2)\n"
            "y = (c + 3) * (d + 4)\n"
            "z = (e + 5) * (f + 6)\n"
        )
        mlog = compile_py(src, optimize=True).mlog
        py = decompile(mlog)
        self.assertNotIn("[UNSTRUCTURED REGION]", py)
        self.assertTrue(compile_py(py).mlog.strip())

    def test_cli_optimize_flag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = Path(tmpdir) / "prog.py"
            out_base = Path(tmpdir) / "base.mlog"
            out_opt = Path(tmpdir) / "opt.mlog"
            src_path.write_text(
                "x = (a + 1) * (b + 2)\ny = (c + 3) * (d + 4)\n",
                encoding="utf-8",
            )
            self.assertEqual(main(["compile", str(src_path), "-o", str(out_base), "--no-clipboard"]), 0)
            self.assertEqual(main(["compile", str(src_path), "-o", str(out_opt), "-O", "--no-clipboard"]), 0)
            base_tmps = {t for t in out_base.read_text(encoding="utf-8").split() if t.startswith("__tmp")}
            opt_tmps = {t for t in out_opt.read_text(encoding="utf-8").split() if t.startswith("__tmp")}
            self.assertLess(len(opt_tmps), len(base_tmps))

    def test_recursion_still_rejected_with_optimize_true(self):
        src = (
            "def f(n):\n"
            "    if n <= 0:\n"
            "        return 0\n"
            "    return f(n - 1)\n"
            "r = f(3)\n"
        )
        with self.assertRaises(CompileError):
            compile_py(src, allow_functions=True, optimize=True)


class TestD2OptimizerCorrectnessAndFixedPoint(unittest.TestCase):
    """D2: Verify fixed-point scheduling, incremental temp propagation, and token fast-paths."""

    def test_fallthrough_removal_exposes_cross_block_temp_propagation(self):
        ir = [
            IRSet(to="__tmp0", from_="a"),
            IRJump(target="L1", cond="always", a="0", b="0"),
            IRLabel(name="L1"),
            IROp(op="add", dest="x", a="__tmp0", b="1"),
        ]
        out = IROptimizerPipeline().optimize(ir)
        self.assertEqual(
            out,
            [IRLabel(name="L1"), IROp(op="add", dest="x", a="a", b="1")],
        )
        self.assertEqual(IROptimizerPipeline().optimize(out), out)

    def test_single_use_temp_exposes_self_copy_cleaned_in_same_iteration(self):
        ir = [
            IRSet(to="__tmp0", from_="x"),
            IRSet(to="x", from_="__tmp0"),
        ]
        out = IROptimizerPipeline().optimize(ir)
        self.assertEqual(out, [])

    def test_dead_temp_cascade_and_multi_use_drop_to_single_use(self):
        ir_cascade = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IROp(op="add", dest="__tmp1", a="__tmp0", b="2"),
            IROp(op="add", dest="__tmp2", a="__tmp1", b="3"),
        ]
        self.assertEqual(SingleUseTempPropagationPass().optimize(ir_cascade), [])

        ir_drop = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IROp(op="add", dest="__tmp1", a="__tmp0", b="2"),
            IRSet(to="res", from_="__tmp0"),
        ]
        out = SingleUseTempPropagationPass().optimize(ir_drop)
        self.assertEqual(out, [IROp(op="add", dest="res", a="a", b="1")])

    def test_literal_token_classification_edge_cases(self):
        from mlog.optimizer import _is_literal_or_constant_token

        labels = {"L_entry"}
        for tok in ("true", "false", "null", "L_entry", '"str"', "%abc", "0", "-5", "-0.0", "+1.5", ".5", "1e-3"):
            self.assertTrue(_is_literal_or_constant_token(tok, labels), tok)
        for tok in ("x", "_x", "__tmp0", "@time", "@counter", "inf", "-inf", "nan", "-nan"):
            self.assertFalse(_is_literal_or_constant_token(tok, labels), tok)

    def test_linear_scaling_chain_of_60_temp_folds(self):
        ir_chain = []
        for i in range(60):
            ir_chain.append(IROp(op="add", dest=f"__tmp{i}", a="a", b=str(i)))
            ir_chain.append(IRSet(to=f"v{i}", from_=f"__tmp{i}"))
        out = IROptimizerPipeline().optimize(ir_chain)
        self.assertEqual(len(out), 60)
        self.assertEqual(IROptimizerPipeline().optimize(out), out)


class TestBitsetLivenessAndSharedDefUse(unittest.TestCase):
    """Proof-oriented equivalence and edge-case tests for P2-3A bitset liveness & shared def-use."""

    @staticmethod
    def _reference_set_liveness(instructions):
        """Simple textbook set[str]-based liveness reference for cross-checking bitsets."""
        from mlog.optimizer import (
            _collect_label_names,
            _get_ir_defs_uses,
            _is_compiler_temp,
            build_ir_cfg,
        )

        label_names, _ = _collect_label_names(instructions)
        cfg = build_ir_cfg(instructions, label_names=label_names)
        info = []
        all_temps = []
        seen = set()
        for instr in instructions:
            defs, uses, is_barrier = _get_ir_defs_uses(instr, label_names)
            t_defs = [d for d in defs if _is_compiler_temp(d)]
            t_uses = [u for u in uses if _is_compiler_temp(u)]
            info.append((t_defs, t_uses, is_barrier))
            for tok in (*t_uses, *t_defs):
                if tok not in seen:
                    seen.add(tok)
                    all_temps.append(tok)

        for blk in cfg.blocks:
            for idx in blk.instr_indices:
                t_defs, t_uses, _ = info[idx]
                for u in t_uses:
                    if u not in blk.def_set:
                        blk.use_set.add(u)
                for d in t_defs:
                    blk.def_set.add(d)
            blk.live_in = set(blk.use_set)

        changed = True
        while changed:
            changed = False
            for blk in reversed(cfg.blocks):
                new_out = set()
                for s in blk.succs:
                    new_out |= cfg.blocks[s].live_in
                new_in = blk.use_set | (new_out - blk.def_set)
                if new_out != blk.live_out or new_in != blk.live_in:
                    blk.live_out = new_out
                    blk.live_in = new_in
                    changed = True

        interference = {t: set() for t in all_temps}
        pinned = set(cfg.blocks[0].live_in) if cfg.blocks else set()
        for blk in cfg.blocks:
            live = set(blk.live_out)
            for idx in reversed(blk.instr_indices):
                t_defs, t_uses, is_barrier = info[idx]
                if is_barrier:
                    pinned.update(live)
                    pinned.update(t_defs)
                    pinned.update(t_uses)
                for d in t_defs:
                    for v in live:
                        if d != v:
                            interference[d].add(v)
                            interference[v].add(d)
                    if len(t_defs) > 1:
                        for other in (*t_defs, *t_uses):
                            if d != other:
                                interference[d].add(other)
                                interference[other].add(d)
                for d in t_defs:
                    live.discard(d)
                for u in t_uses:
                    live.add(u)
        return cfg, interference, pinned, all_temps

    def _assert_matches_reference(self, ir):
        from mlog.optimizer import (
            _analyze_liveness_bitsets,
            _build_compact_cfg,
            _build_ir_def_use,
            _collect_label_names,
            build_ir_cfg,
        )

        # Direct _build_compact_cfg vs build_ir_cfg equivalence
        label_names, _ = _collect_label_names(ir)
        full_cfg = build_ir_cfg(ir, label_names=label_names)
        c_starts, c_ends, c_succs = _build_compact_cfg(ir)
        self.assertEqual(c_starts, [b.start_idx for b in full_cfg.blocks])
        self.assertEqual(c_ends, [b.end_idx for b in full_cfg.blocks])
        self.assertEqual(c_succs, [b.succs for b in full_cfg.blocks])

        ref_cfg, ref_interf, ref_pinned, ref_temps = self._reference_set_liveness(ir)
        liv = analyze_liveness(ir)
        self.assertEqual(liv.all_temps, ref_temps)
        self.assertEqual(liv.pinned_temps, ref_pinned)
        self.assertEqual(liv.interference, ref_interf)
        self.assertEqual(len(liv.cfg.blocks), len(ref_cfg.blocks))
        for b_got, b_ref in zip(liv.cfg.blocks, ref_cfg.blocks):
            self.assertEqual(b_got.use_set, b_ref.use_set)
            self.assertEqual(b_got.def_set, b_ref.def_set)
            self.assertEqual(b_got.live_in, b_ref.live_in)
            self.assertEqual(b_got.live_out, b_ref.live_out)

        # Shared def-use bitmasks must match fresh-scan bitmasks identically
        du = _build_ir_def_use(ir, label_names)
        bs_fresh = _analyze_liveness_bitsets(ir, label_names, def_use=None)
        bs_shared = _analyze_liveness_bitsets(ir, label_names, def_use=du)
        self.assertEqual(bs_shared.all_temps, bs_fresh.all_temps)
        self.assertEqual(bs_shared.use_masks, bs_fresh.use_masks)
        self.assertEqual(bs_shared.def_masks, bs_fresh.def_masks)
        self.assertEqual(bs_shared.live_in_masks, bs_fresh.live_in_masks)
        self.assertEqual(bs_shared.live_out_masks, bs_fresh.live_out_masks)
        self.assertEqual(bs_shared.interference_masks, bs_fresh.interference_masks)
        self.assertEqual(bs_shared.pinned_mask, bs_fresh.pinned_mask)

        # Shared def-use register reuse path must match fresh-scan path identically
        reuse = TempRegisterReusePass()
        out_fresh, ch_fresh = reuse._optimize_impl(ir, label_names, def_use=None)
        out_shared, ch_shared = reuse._optimize_impl(ir, label_names, def_use=du)
        self.assertEqual(out_shared, out_fresh)
        self.assertEqual(ch_shared, ch_fresh)

    def test_bitset_equivalence_branches_loops_calls_and_end_restart(self):
        """Bitset liveness matches reference set liveness on nested control flow, calls, and end()."""
        programs = [
            # Nested if/elif/else + shared variables
            """
x = 1
y = 2
if x > 0:
    if y > 1:
        z = (x + 1) * (y + 2) + (x * 3)
    else:
        z = (x - 1) * (y - 2)
elif y == 2:
    z = (x + y) * (x - y)
else:
    z = 0
out = z + x + y
""",
            # Nested loops with break/continue and loop-carried expressions
            """
total = 0
i = 0
while i < 5:
    j = 0
    while j < 4:
        if (i + j) % 2 == 0:
            j += 1
            continue
        total += (i * 3 + 1) + (j * 2 + 5)
        if total > 50:
            break
        j += 1
    i += 1
""",
            # Multi-caller function with live temps across calls
            """
def helper(a, b):
    return (a + 1) * (b + 2) + (a - b)
r1 = helper(1, 2) + helper(3, 4)
r2 = (r1 + 5) * helper(r1, 6)
""",
        ]
        for idx, src in enumerate(programs):
            with self.subTest(program=idx):
                ir = compile_py(src, allow_functions=True, optimize=False).ir
                self._assert_matches_reference(ir)

        # Explicit end() restart edge feeding back to block 0
        ir_end = [
            IROp(op="add", dest="x", a="__tmp0", b="1"),
            IROp(op="add", dest="__tmp1", a="x", b="2"),
            IRRaw(opcode="end", args=[]),
            IROp(op="add", dest="__tmp0", a="__tmp1", b="3"),
        ]
        self._assert_matches_reference(ir_end)

    def test_bitset_over_64_and_over_512_temps_no_overflow(self):
        """Arbitrary-precision Python int bitmasks handle >64 live temps and >512 color indices."""
        # 75 simultaneously live temps -> proves >64-bit integer bitmasks & interference
        ir_75 = [IROp(op="add", dest=f"__tmp{i}", a="x", b=str(i)) for i in range(75)]
        ir_75.append(IRSet(to="acc", from_="0"))
        for i in range(75):
            ir_75.append(IROp(op="add", dest="acc", a="acc", b=f"__tmp{i}"))
        self._assert_matches_reference(ir_75)
        liv = analyze_liveness(ir_75)
        self.assertEqual(len(liv.all_temps), 75)
        # __tmp0 is live while __tmp1..__tmp74 are defined -> interferes with all 74 others
        self.assertEqual(len(liv.interference["__tmp0"]), 74)

        # High-index pinned temp (__tmp600) + unpinned temp (__tmp601 -> coalesced to __tmp0)
        ir_high = [
            IROp(op="add", dest="a", a="__tmp600", b="1"),
            IROp(op="add", dest="__tmp601", a="a", b="2"),
            IRSet(to="b", from_="__tmp601"),
        ]
        self._assert_matches_reference(ir_high)
        out = TempRegisterReusePass().optimize(ir_high)
        self.assertEqual(out[1].dest, "__tmp0")

    def test_duplicate_dest_multi_output_raw_and_barriers(self):
        """Multi-output IRRaw with duplicate dests and opaque barriers match reference exactly."""
        ir_dup_multi = [
            IROp(op="add", dest="__tmp1", a="x", b="1"),
            IRRaw(opcode="unpackcolor", args=["__tmp0", "__tmp0", "r", "g", "__tmp1"]),
            IRRaw(opcode="print", args=["__tmp0"]),
        ]
        self._assert_matches_reference(ir_dup_multi)
        liv = analyze_liveness(ir_dup_multi)
        self.assertIn("__tmp1", liv.interference["__tmp0"])
        self.assertIn("__tmp0", liv.interference["__tmp1"])

        # Opaque barrier pinning live-across, def, and use temps
        ir_barrier = [
            IROp(op="add", dest="__tmp0", a="a", b="1"),
            IROp(op="add", dest="__tmp2", a="b", b="2"),
            IRRaw(opcode="unknown_mod_op", args=["__tmp2", "z"]),
            IROp(op="add", dest="out", a="__tmp0", b="__tmp2"),
            IROp(op="add", dest="__tmp3", a="c", b="3"),
            IRSet(to="out2", from_="__tmp3"),
        ]
        self._assert_matches_reference(ir_barrier)
        liv_b = analyze_liveness(ir_barrier)
        self.assertEqual(liv_b.pinned_temps, {"__tmp0", "__tmp2"})
        out_b = TempRegisterReusePass().optimize(ir_barrier)
        # __tmp3 can reuse __tmp1 (smallest color not in {0, 2})
        self.assertEqual(out_b[4].dest, "__tmp1")

    def test_shared_def_use_invalidation_on_pipeline_mutations(self):
        """Verify actual c1/c2/c3/c4 pipeline invalidation, reuse fast path, and default optimize=False."""
        src = (
            "def f(v):\n"
            "    return (v + 1) * (v + 2)\n"
            "s = 0\n"
            "for i in range(3):\n"
            "    if i == 1:\n"
            "        s += f(i)\n"
            "    else:\n"
            "        s += (i + 3) * (i + 4)\n"
        )
        # Verify default compile_py still has optimize=False
        res_default = compile_py(src, allow_functions=True)
        res_off = compile_py(src, allow_functions=True, optimize=False)
        self.assertEqual(res_default.mlog, res_off.mlog)

        # Verify pipeline output is strictly idempotent
        res_on = compile_py(src, allow_functions=True, optimize=True)
        self.assertEqual(IROptimizerPipeline().optimize(res_on.ir), res_on.ir)

        def run_instrumented(ir_in, max_iterations=8):
            pipe = IROptimizerPipeline(max_iterations=max_iterations)
            events = []
            p_sc1, p_su, _p_sc2, p_jt, p_ft = pipe.passes
            orig_sc1 = p_sc1._optimize_impl
            orig_su = p_su._optimize_with_def_use
            orig_jt = p_jt._optimize_impl
            orig_ft = p_ft._optimize_impl
            orig_rr = pipe.register_reuse_pass._optimize_impl

            def wrap_sc1(ir, labels):
                out, ch = orig_sc1(ir, labels)
                events.append(("c1", ch))
                return out, ch

            def wrap_su(ir, labels, **kw):
                out, ch, du = orig_su(ir, labels, **kw)
                events.append(("c2", ch, du is not None))
                return out, ch, du

            def wrap_jt(ir):
                out, ch = orig_jt(ir)
                events.append(("c3", ch))
                return out, ch

            def wrap_ft(ir):
                out, ch = orig_ft(ir)
                events.append(("c4", ch))
                return out, ch

            def wrap_rr(ir, labels, def_use=None, **kw):
                events.append(("reuse", def_use is not None, len(ir), def_use.source_len if def_use is not None else None))
                return orig_rr(ir, labels, def_use=def_use, **kw)

            p_sc1._optimize_impl = wrap_sc1
            p_su._optimize_with_def_use = wrap_su
            p_jt._optimize_impl = wrap_jt
            p_ft._optimize_impl = wrap_ft
            pipe.register_reuse_pass._optimize_impl = wrap_rr
            out = pipe.optimize(ir_in)
            return out, events

        # 1. No Phase-1 mutations -> shared def_use is reused by TempRegisterReusePass
        ir_noop = [
            IROp(op="add", dest="__tmp5", a="x", b="1"),
            IROp(op="mul", dest="y", a="__tmp5", b="__tmp5"),
        ]
        out_noop, ev_noop = run_instrumented(ir_noop)
        self.assertEqual(ev_noop[-1], ("reuse", True, 2, 2))
        self.assertEqual(out_noop[0].dest, "__tmp0")

        # 2. c1 (SelfCopy1) mutates, c2/c3/c4 do not -> fresh def_use rebuilt on post-c1 IR and reused
        ir_c1 = [
            IRSet(to="x", from_="x"),
            IROp(op="add", dest="__tmp5", a="x", b="1"),
            IROp(op="mul", dest="y", a="__tmp5", b="__tmp5"),
        ]
        out_c1, ev_c1 = run_instrumented(ir_c1)
        self.assertIn(("c1", True), ev_c1)
        self.assertEqual(ev_c1[-1], ("reuse", True, 2, 2))
        self.assertEqual(out_c1[0].dest, "__tmp0")

        # 3. c2 (SingleUseTempPropagation) mutates -> shared_def_use invalidated (None reaches reuse)
        ir_c2 = [
            IROp(op="add", dest="__tmp0", a="x", b="1"),
            IRSet(to="y", from_="__tmp0"),
            IROp(op="add", dest="__tmp5", a="y", b="2"),
            IROp(op="mul", dest="z", a="__tmp5", b="__tmp5"),
        ]
        out_c2, ev_c2 = run_instrumented(ir_c2)
        self.assertIn(("c2", True, False), ev_c2)
        self.assertEqual(ev_c2[-1], ("reuse", False, 3, None))
        self.assertEqual(out_c2[1].dest, "__tmp0")

        # 4. c3 (JumpThreading) ONLY mutates (c1=False, c2=False, c4=False) -> invalidated (None reaches reuse)
        ir_c3_only = [
            IROp(op="add", dest="__tmp5", a="x", b="1"),
            IRJump(target="L1", cond="equal", a="__tmp5", b="0"),
            IROp(op="mul", dest="y", a="__tmp5", b="__tmp5"),
            IRRaw(opcode="stop", args=[]),
            IRLabel(name="L1"),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRLabel(name="L_spacer"),
            IRRaw(opcode="print", args=["x"]),
            IRLabel(name="L2"),
            IRRaw(opcode="print", args=["__tmp5"]),
        ]
        out_c3, ev_c3 = run_instrumented(ir_c3_only)
        self.assertIn(("c3", True), ev_c3)
        self.assertNotIn(("c4", True), ev_c3)
        self.assertEqual(ev_c3[-1], ("reuse", False, len(out_c3), None))
        self.assertEqual(out_c3[0].dest, "__tmp0")

        # 5. c4 (FallthroughJumpElimination) mutates -> invalidated on iter 1, rebuilt on iter 2;
        #    with max_iterations=1, None reaches reuse directly.
        ir_c4 = [
            IROp(op="add", dest="__tmp5", a="x", b="1"),
            IRJump(target="L_next", cond="always", a="0", b="0"),
            IRLabel(name="L_next"),
            IROp(op="mul", dest="y", a="__tmp5", b="__tmp5"),
        ]
        out_c4_1, ev_c4_1 = run_instrumented(ir_c4, max_iterations=1)
        self.assertIn(("c4", True), ev_c4_1)
        self.assertEqual(ev_c4_1[-1], ("reuse", False, 3, None))
        self.assertEqual(out_c4_1[0].dest, "__tmp0")

        out_c4_full, ev_c4_full = run_instrumented(ir_c4, max_iterations=8)
        self.assertEqual(out_c4_full, out_c4_1)
        self.assertEqual(ev_c4_full[-1], ("reuse", True, 3, 3))

        # 6. max_iterations=0 -> Phase 1 skipped, def_use is None
        out_zero, ev_zero = run_instrumented(ir_noop, max_iterations=0)
        self.assertEqual(ev_zero, [("reuse", False, 2, None)])
        self.assertEqual(out_zero[0].dest, "__tmp0")

    def test_sparse_high_index_pinned_temps_f1(self):
        """F1: High-index pinned temps (__tmp10000000, __tmp1000000000) stay sparse and bounded in memory."""
        import tracemalloc

        from mlog.optimizer import _RESERVED_COLOR_DENSE_LIMIT, _check_safe_layout

        for hi_idx in (10_000, 1_000_000, 10_000_000, 1_000_000_000):
            with self.subTest(hi_idx=hi_idx):
                ir_hi = [IROp(op="add", dest="a", a=f"__tmp{hi_idx}", b="1")]
                for k in range(20):
                    ir_hi.append(IROp(op="add", dest=f"__tmp{k + 1}", a="a", b=str(k)))
                    ir_hi.append(IRSet(to=f"v{k}", from_=f"__tmp{k + 1}"))
                self._assert_matches_reference(ir_hi)
                _, labels = _check_safe_layout(ir_hi)

                tracemalloc.start()
                out, changed = TempRegisterReusePass()._optimize_impl(ir_hi, labels)
                _, peak_bytes = tracemalloc.get_traced_memory()
                tracemalloc.stop()

                self.assertTrue(changed)
                # Pinned high-index temp must be preserved verbatim
                self.assertEqual(out[0].a, f"__tmp{hi_idx}")
                # All 20 disjoint unpinned temps coalesce to __tmp0
                for k in range(20):
                    self.assertEqual(out[1 + 2 * k].dest, "__tmp0")
                    self.assertEqual(out[2 + 2 * k].from_, "__tmp0")
                # Must NOT allocate a dense bitmask proportional to hi_idx (d33bd6a allocated >6.5 MiB)
                self.assertLess(peak_bytes, 256 * 1024)

        # Dense-to-sparse spillover across _RESERVED_COLOR_DENSE_LIMIT
        limit = _RESERVED_COLOR_DENSE_LIMIT
        pinned_indices = list(range(limit)) + [limit, limit + 2]
        ir_spill = [
            IROp(op="add", dest="acc", a="acc", b=f"__tmp{idx}")
            for idx in pinned_indices
        ]
        unpinned = ["__tmp9000", "__tmp9001", "__tmp9002", "__tmp9003"]
        for t in unpinned:
            ir_spill.append(IROp(op="add", dest=t, a="x", b="1"))
        for t in unpinned:
            ir_spill.append(IROp(op="add", dest="acc", a="acc", b=t))
        _, labels_spill = _check_safe_layout(ir_spill)
        out_spill, ch_spill = TempRegisterReusePass()._optimize_impl(
            ir_spill, labels_spill
        )
        self.assertTrue(ch_spill)
        assigned_names = [out_spill[len(pinned_indices) + k].dest for k in range(4)]
        self.assertEqual(
            assigned_names,
            [
                f"__tmp{limit + 1}",
                f"__tmp{limit + 3}",
                f"__tmp{limit + 4}",
                f"__tmp{limit + 5}",
            ],
        )

    def test_dense_cliques_forward_and_reversed_coloring_f2(self):
        """F2: Palette coloring handles forward, reversed, and pinned dense cliques exactly."""
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                names = [
                    f"__tmp{i}" for i in (range(99, -1, -1) if reverse else range(100))
                ]
                ir = [IROp(op="add", dest=t, a="x", b=str(i)) for i, t in enumerate(names)]
                ir.append(IRSet(to="acc", from_="0"))
                for t in names:
                    ir.append(IROp(op="add", dest="acc", a="acc", b=t))
                self._assert_matches_reference(ir)
                out = TempRegisterReusePass().optimize(ir)
                dests = [out[i].dest for i in range(100)]
                self.assertEqual(len(set(dests)), 100)
                self.assertEqual(dests, [f"__tmp{i}" for i in range(100)])

        # 100-node clique with pinned __tmp0 and __tmp2 -> assigns 100 distinct colors avoiding 0 and 2
        ir_pin = [
            IROp(op="add", dest="acc", a="__tmp0", b="__tmp2"),
        ]
        for i in range(100):
            ir_pin.append(IROp(op="add", dest=f"__tmp{200 + i}", a="x", b=str(i)))
        for i in range(100):
            ir_pin.append(IROp(op="add", dest="acc", a="acc", b=f"__tmp{200 + i}"))
        self._assert_matches_reference(ir_pin)
        out_pin = TempRegisterReusePass().optimize(ir_pin)
        assigned = [out_pin[1 + i].dest for i in range(100)]
        self.assertEqual(len(set(assigned)), 100)
        self.assertNotIn("__tmp0", assigned)
        self.assertNotIn("__tmp2", assigned)
        expected_colors = [1] + list(range(3, 102))
        self.assertEqual(assigned, [f"__tmp{c}" for c in expected_colors])

    def test_stale_same_length_def_use_cache_rejected_f3(self):
        """F3: Same-length IR/label mutations cannot silently reuse stale _IRDefUseInfo."""
        from mlog.optimizer import (
            _analyze_liveness_bitsets,
            _build_ir_def_use,
            _collect_label_names,
        )

        reuse = TempRegisterReusePass()

        # 1. Different IR list of identical length
        ir_a = [
            IROp(op="add", dest="__tmp0", a="x", b="1"),
            IRRaw(opcode="print", args=["__tmp0"]),
        ]
        ir_b = [
            IROp(op="add", dest="__tmp1", a="x", b="1"),
            IRRaw(opcode="print", args=["__tmp1"]),
        ]
        labels_a, _ = _collect_label_names(ir_a)
        du_a = _build_ir_def_use(ir_a, labels_a)
        out_stale, ch_stale = reuse._optimize_impl(ir_b, labels_a, def_use=du_a)
        out_fresh, ch_fresh = reuse._optimize_impl(ir_b, labels_a, def_use=None)
        self.assertEqual(out_stale, out_fresh)
        self.assertEqual(ch_stale, ch_fresh)
        self.assertTrue(ch_stale)
        self.assertEqual(out_stale[0].dest, "__tmp0")

        bs_stale = _analyze_liveness_bitsets(ir_b, labels_a, def_use=du_a)
        self.assertEqual(bs_stale.all_temps, ["__tmp1"])

        # 2. In-place element replacement (same list object, same length)
        ir_mut = list(ir_a)
        du_mut = _build_ir_def_use(ir_mut, labels_a)
        ir_mut[0] = IROp(op="add", dest="__tmp3", a="x", b="1")
        ir_mut[1] = IRRaw(opcode="print", args=["__tmp3"])
        out_mut, ch_mut = reuse._optimize_impl(ir_mut, labels_a, def_use=du_mut)
        self.assertTrue(ch_mut)
        self.assertEqual(out_mut[0].dest, "__tmp0")
        self.assertEqual(out_mut[1].args, ["__tmp0"])

        # 3. In-place IRNode field mutation (same list, same node objects, same length)
        ir_field = [
            IROp(op="add", dest="__tmp0", a="x", b="1"),
            IRRaw(opcode="print", args=["__tmp0"]),
        ]
        du_field = _build_ir_def_use(ir_field, labels_a)
        ir_field[0].dest = "__tmp7"
        ir_field[1].args[0] = "__tmp7"
        out_field, ch_field = reuse._optimize_impl(ir_field, labels_a, def_use=du_field)
        self.assertTrue(ch_field)
        self.assertEqual(out_field[0].dest, "__tmp0")
        self.assertEqual(out_field[1].args, ["__tmp0"])

        # 4. Label set mutation after building def_use
        labels_mut = set()
        ir_lbl = [
            IROp(op="add", dest="__tmp2", a="x", b="1"),
            IRRaw(opcode="print", args=["__tmp2"]),
        ]
        du_lbl = _build_ir_def_use(ir_lbl, labels_mut)
        labels_mut.add("__tmp2")
        bs_lbl = _analyze_liveness_bitsets(ir_lbl, labels_mut, def_use=du_lbl)
        self.assertEqual(bs_lbl.all_temps, [])

        # 5. Direct SingleUseTempPropagationPass._optimize_with_def_use on 0-temp IR then mutated
        ir_zero = [IRSet(to="x", from_="1"), IRRaw(opcode="print", args=["x"])]
        _, ch_z, du_z = SingleUseTempPropagationPass()._optimize_with_def_use(
            ir_zero, set()
        )
        self.assertFalse(ch_z)
        self.assertIsNotNone(du_z)
        ir_zero[0] = IROp(op="add", dest="__tmp4", a="x", b="1")
        ir_zero[1] = IRRaw(opcode="print", args=["__tmp4"])
        out_z, ch_rz = reuse._optimize_impl(ir_zero, set(), def_use=du_z)
        self.assertTrue(ch_rz)
        self.assertEqual(out_z[0].dest, "__tmp0")

    def test_compact_cfg_and_adversarial_cfg_topologies_f4(self):
        """F4: Verify _build_compact_cfg and liveness on irreducible, unreachable, empty/singleton, and dup-dest CFGs."""
        from mlog.optimizer import _build_compact_cfg, build_ir_cfg

        # Empty and singleton CFGs
        singleton_cases = [
            [],
            [IRLabel(name="L0")],
            [IRLabel(name="L0"), IRLabel(name="L1")],
            [IRRaw(opcode="end", args=[])],
            [IRRaw(opcode="stop", args=[])],
            [IROp(op="add", dest="__tmp3", a="x", b="1")],
        ]
        for idx, ir in enumerate(singleton_cases):
            with self.subTest(singleton=idx):
                self._assert_matches_reference(ir)

        # Irreducible two-entry loop CFG (entries L1 and L2 jump into each other)
        ir_irred = [
            IROp(op="add", dest="__tmp1", a="x", b="1"),
            IROp(op="add", dest="__tmp2", a="y", b="2"),
            IRJump(target="L2", cond="equal", a="flag", b="1"),
            IRLabel(name="L1"),
            IROp(op="add", dest="__tmp1", a="__tmp1", b="__tmp2"),
            IRJump(target="L_exit", cond="greaterThan", a="__tmp1", b="10"),
            IRLabel(name="L2"),
            IROp(op="add", dest="__tmp2", a="__tmp2", b="__tmp1"),
            IRJump(target="L1", cond="lessThan", a="__tmp2", b="20"),
            IRLabel(name="L_exit"),
            IRRaw(opcode="print", args=["__tmp1"]),
        ]
        self._assert_matches_reference(ir_irred)
        liv_irred = analyze_liveness(ir_irred)
        # __tmp1 and __tmp2 are mutually live across both entries of the irreducible cycle
        self.assertIn("__tmp2", liv_irred.interference["__tmp1"])
        self.assertIn("__tmp1", liv_irred.interference["__tmp2"])

        # Unreachable blocks and unreachable dead cycle
        ir_unreach = [
            IROp(op="add", dest="__tmp5", a="x", b="1"),
            IRRaw(opcode="print", args=["__tmp5"]),
            IRRaw(opcode="stop", args=[]),
            IRLabel(name="L_dead_a"),
            IROp(op="add", dest="__tmp6", a="a", b="1"),
            IROp(op="add", dest="__tmp7", a="__tmp6", b="2"),
            IRJump(target="L_dead_b", cond="equal", a="b", b="0"),
            IRLabel(name="L_dead_b"),
            IROp(op="add", dest="z", a="__tmp6", b="__tmp7"),
            IRJump(target="L_dead_a", cond="always", a="0", b="0"),
        ]
        self._assert_matches_reference(ir_unreach)
        liv_unreach = analyze_liveness(ir_unreach)
        self.assertIn("__tmp7", liv_unreach.interference["__tmp6"])

        # Duplicate-destination edge: conditional jump targeting the immediately following label
        ir_dup_edge = [
            IROp(op="add", dest="__tmp2", a="x", b="1"),
            IRJump(target="L_fall", cond="equal", a="__tmp2", b="0"),
            IRLabel(name="L_fall"),
            IRRaw(opcode="print", args=["__tmp2"]),
        ]
        self._assert_matches_reference(ir_dup_edge)
        cfg_dup = build_ir_cfg(ir_dup_edge)
        starts_d, ends_d, succs_d = _build_compact_cfg(ir_dup_edge)
        self.assertEqual(cfg_dup.blocks[0].succs, [1])
        self.assertEqual(succs_d, [[1], []])
        self.assertEqual(starts_d, [0, 2])
        self.assertEqual(ends_d, [1, 3])

        # Duplicate return sites pointing to the same label -> deduplicated successor
        ir_dup_ret = [
            IRSet(to="__ret_f", from_="L_ret"),
            IRSet(to="__ret_f", from_="L_ret"),
            IRJump(target="__fn_f", cond="always", a="0", b="0"),
            IRLabel(name="__fn_f"),
            IROp(op="add", dest="__tmp2", a="x", b="1"),
            IRSet(to="@counter", from_="__ret_f"),
            IRLabel(name="L_ret"),
            IRRaw(opcode="print", args=["__tmp2"]),
        ]
        self._assert_matches_reference(ir_dup_ret)
        _, _, succs_r = _build_compact_cfg(ir_dup_ret)
        self.assertEqual(succs_r[1], [2])

        # Duplicate multi-output ulocate, invalid-arity stop/end/unpackcolor, and raw barriers
        ir_edge_raws = [
            IROp(op="add", dest="__tmp1", a="x", b="1"),
            IRRaw(
                opcode="ulocate",
                args=["building", "core", "true", "@copper", "__tmp2", "__tmp2", "found", "b"],
            ),
            IRRaw(opcode="stop", args=["extra_invalid_arg"]),
            IRRaw(opcode="end", args=["extra_invalid_arg"]),
            IRRaw(opcode="unpackcolor", args=["__tmp3", "g"]),
            IRRaw(opcode="sync", args=["__tmp1"]),
            IRRaw(opcode="set", args=["__tmp4", "1"]),
            IRRaw(opcode="op", args=["add", "__tmp5", "__tmp4", "1"]),
            IRRaw(opcode="jump", args=["0", "always", "0", "0"]),
            IRRaw(opcode="print", args=["__tmp2"]),
        ]
        self._assert_matches_reference(ir_edge_raws)
        liv_raw = analyze_liveness(ir_edge_raws)
        for pinned_tok in ("__tmp1", "__tmp2", "__tmp3", "__tmp4", "__tmp5"):
            self.assertIn(pinned_tok, liv_raw.pinned_temps)

    def test_label_collision_with_temp_names_f4(self):
        """F4: IRLabel colliding with __tmpN is excluded from temps and never clobbered by register reuse."""
        from mlog.emitter import Emitter

        ir = [
            IRLabel(name="__tmp0"),
            IRLabel(name="__tmp10000000"),
            IROp(op="add", dest="__tmp2", a="x", b="1"),
            IRSet(to="y", from_="__tmp2"),
        ]
        self._assert_matches_reference(ir)
        liv = analyze_liveness(ir)
        self.assertEqual(liv.all_temps, ["__tmp2"])
        self.assertEqual(liv.pinned_temps, set())

        out = TempRegisterReusePass().optimize(ir)
        # Color 0 is reserved by IRLabel("__tmp0"), so __tmp2 coalesces to __tmp1 instead of colliding
        self.assertEqual(out[2].dest, "__tmp1")
        self.assertEqual(out[3].from_, "__tmp1")
        # Emitted mlog must still reference register __tmp1, never corrupted to label address 0
        emitted, _ = Emitter(out).emit()
        self.assertIn("op add __tmp1 x 1", emitted)
        self.assertIn("set y __tmp1", emitted)

        # Label reference in IRSet(__ret_f, __tmp0) must not treat __tmp0 as a compiler temporary
        ir_ret_lbl = [
            IRSet(to="__ret_f", from_="__tmp0"),
            IRJump(target="__fn_f", cond="always", a="0", b="0"),
            IRLabel(name="__fn_f"),
            IROp(op="add", dest="__tmp3", a="x", b="1"),
            IRSet(to="out", from_="__tmp3"),
            IRSet(to="@counter", from_="__ret_f"),
            IRLabel(name="__tmp0"),
            IRRaw(opcode="print", args=["out"]),
        ]
        self._assert_matches_reference(ir_ret_lbl)
        liv_ret = analyze_liveness(ir_ret_lbl)
        self.assertNotIn("__tmp0", liv_ret.all_temps)
        out_ret = TempRegisterReusePass().optimize(ir_ret_lbl)
        self.assertEqual(out_ret[3].dest, "__tmp1")
        self.assertEqual(out_ret[0].from_, "__tmp0")

    def test_unicode_and_malformed_temp_names_r1(self):
        """R1: _is_compiler_temp requires ASCII decimal suffixes; Unicode digits never crash reuse."""
        from mlog.emitter import Emitter
        from mlog.optimizer import _is_compiler_temp

        valid_cases = [
            ("__tmp0", 0),
            ("__tmp12", 12),
            ("__tmp00", 0),
            ("__tmp012", 12),
            ("__tmp10000000", 10_000_000),
            ("__tmp1000000000", 1_000_000_000),
        ]
        for tok, expected_idx in valid_cases:
            with self.subTest(valid_tok=tok):
                self.assertTrue(_is_compiler_temp(tok))
                suffix = tok[5:]
                self.assertTrue(suffix.isascii() and suffix.isdigit())
                self.assertEqual(int(suffix), expected_idx)

        invalid_cases = [
            "__tmp",
            "__tmpa",
            "__tmp-1",
            "__tmp+1",
            "__tmp1_0",
            "__tmp 0",
            "__tmp\u00b2",  # superscript 2 (²)
            "__tmp\u00b3",  # superscript 3 (³)
            "__tmp\u2082",  # subscript 2 (₂)
            "__tmp\u0660",  # Arabic-Indic digit zero (٠)
            "__tmp\u0966",  # Devanagari digit zero (०)
            "__tmp\uff10",  # fullwidth digit zero (０)
            "__tmp\u2460",  # circled digit one (①)
        ]
        for tok in invalid_cases:
            with self.subTest(invalid_tok=tok):
                self.assertFalse(_is_compiler_temp(tok))

        # IRLabel("__tmp²") and other Unicode-digit labels/operands must not raise ValueError
        for uni_tok in ("__tmp\u00b2", "__tmp\u0660", "__tmp\u0966", "__tmp\uff10", "__tmp\u2082"):
            with self.subTest(unicode_ir=uni_tok):
                ir_lbl = [
                    IRLabel(name=uni_tok),
                    IROp(op="add", dest="__tmp2", a="x", b="1"),
                    IRSet(to="y", from_="__tmp2"),
                ]
                self._assert_matches_reference(ir_lbl)
                out_lbl = TempRegisterReusePass().optimize(ir_lbl)
                self.assertEqual(out_lbl[1].dest, "__tmp0")
                self.assertEqual(out_lbl[2].from_, "__tmp0")
                self.assertEqual(
                    IROptimizerPipeline().optimize(ir_lbl),
                    [
                        IRLabel(name=uni_tok),
                        IROp(op="add", dest="y", a="x", b="1"),
                    ],
                )

                ir_var = [
                    IROp(op="add", dest=uni_tok, a="x", b="1"),
                    IROp(op="add", dest="__tmp2", a=uni_tok, b="2"),
                    IRSet(to="y", from_="__tmp2"),
                ]
                self._assert_matches_reference(ir_var)
                liv_var = analyze_liveness(ir_var)
                self.assertEqual(liv_var.all_temps, ["__tmp2"])
                out_var = TempRegisterReusePass().optimize(ir_var)
                self.assertEqual(out_var[0].dest, uni_tok)
                self.assertEqual(out_var[1].dest, "__tmp0")

        # Leading-zero label reserves parsed index 0; valid ASCII collision fix preserved
        for lbl_zero in ("__tmp0", "__tmp00"):
            with self.subTest(lbl_zero=lbl_zero):
                ir_z = [
                    IRLabel(name=lbl_zero),
                    IROp(op="add", dest="__tmp2", a="x", b="1"),
                    IRSet(to="y", from_="__tmp2"),
                ]
                self._assert_matches_reference(ir_z)
                out_z = TempRegisterReusePass().optimize(ir_z)
                self.assertEqual(out_z[1].dest, "__tmp1")
                emitted, _ = Emitter(out_z).emit()
                self.assertIn("op add __tmp1 x 1", emitted)
                self.assertIn("set y __tmp1", emitted)

        # Large ASCII pinned temp stays preserved verbatim alongside unpinned coalescing
        ir_big = [
            IROp(op="add", dest="a", a="__tmp10000000", b="__tmp1000000000"),
            IROp(op="add", dest="__tmp12", a="a", b="1"),
            IRSet(to="y", from_="__tmp12"),
        ]
        self._assert_matches_reference(ir_big)
        out_big = TempRegisterReusePass().optimize(ir_big)
        self.assertEqual(out_big[0].a, "__tmp10000000")
        self.assertEqual(out_big[0].b, "__tmp1000000000")
        self.assertEqual(out_big[1].dest, "__tmp0")


if __name__ == "__main__":
    unittest.main()

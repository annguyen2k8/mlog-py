"""Mindustry v160.7 JVM integration & regression suite for Milestone S."""

import ast
import unittest

from mlog import compile_py, decompile_with_source_map
from mlog.emitter import Emitter
from mlog.ir import IROp, IRRaw, IRSet
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)
from mlog.optimizer import IROptimizerPipeline
from tests.optimizer_corpus import _gen_seeded_program, build_cross_feature_cases
from tests.optimizer_diff_harness import OptimizerDiffHarness


class TestMilestoneSJVM(unittest.TestCase):
    """JVM-backed cross-feature, radar sortOrder, Rule 3, and SourceMap parity tests."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())
        cls.harness = OptimizerDiffHarness()

    def test_radar_sort_order_runtime_turret_jvm(self):
        """Verify live Mindustry radar sortOrder selection using existing turret1 fixture."""
        # near_enemy_unit (x = 50*8 + 15 -> 51.875) and mid_enemy_unit (x = 50*8 + 30 -> 53.75)
        # are already spawned by MindustryHarness when those tokens appear in mlog text.
        template = (
            "from mlog import raw, radar, sensor, stop\n"
            "order = {order}\n"
            "raw('# near_enemy_unit mid_enemy_unit')\n"
            "t = radar('enemy', 'any', 'any', 'distance', 'turret1', order + 0)\n"
            "tx = sensor(t, '@x')\n"
            "stop()\n"
        )
        expected_tx = {1: 51.875, 0: 53.75}
        for order_val, exp_x in expected_tx.items():
            with self.subTest(sort_order=order_val):
                src = template.format(order=order_val)
                rb = compile_py(src, fold_constants=False, optimize=False)
                ro = compile_py(src, fold_constants=False, optimize=True)
                self.assertIn("op add __tmp0 order 0", ro.mlog)
                self.assertIn("radar enemy any any distance turret1 __tmp0 t", ro.mlog)
                # Prepend fixture trigger comment (compile_py strips Python comments)
                mb = "# near_enemy_unit mid_enemy_unit\n" + rb.mlog
                mo = "# near_enemy_unit mid_enemy_unit\n" + ro.mlog
                jb = run_with_mindustry(mb, max_steps=100)
                jo = run_with_mindustry(mo, max_steps=100)
                self.assertTrue(jb.success and jo.success, f"{jb.message} / {jo.message}")
                self.assertEqual(jb.vars.get("tx"), exp_x)
                self.assertEqual(jo.vars.get("tx"), exp_x)
                comp = self.harness.trace_harness.compare_programs(
                    mb, mo, max_steps=100, sample_steps=True
                )
                self.assertTrue(comp.is_equivalent, f"radar sortOrder diverged: {comp.mismatch_reasons}")

    def test_cross_feature_and_extended_seeded_corpus_jvm(self):
        cases = build_cross_feature_cases()
        for offset in range(60, 90):
            cases.append(_gen_seeded_program(20261223 + offset))
        for case in cases:
            with self.subTest(case=case.name, category=case.category, seed=case.seed):
                res = self.harness.compare_source(
                    case.source,
                    case_name=case.name,
                    category=case.category,
                    seed=case.seed,
                    allow_functions=case.allow_functions,
                    fold_constants=case.fold_constants,
                    max_steps=case.max_steps,
                    sample_steps=case.sample_steps,
                    max_trace_steps=case.max_steps,
                    check_observable_checkpoints=case.check_observable_checkpoints,
                    check_io_checkpoints=case.check_io_checkpoints,
                    world_processor=case.world_processor,
                )
                self.assertTrue(
                    res.is_equivalent,
                    res.report.format() if res.report is not None else "mismatch",
                )

    def test_chained_rule3_dest_fold_jvm(self):
        cases = {
            "op_chain": [
                IRSet(to="a", from_="4"),
                IRSet(to="b", from_="7"),
                IROp(op="add", dest="__tmp0", a="a", b="b"),
                IRSet(to="__tmp1", from_="__tmp0"),
                IRSet(to="x", from_="__tmp1"),
                IRRaw(opcode="stop", args=[]),
            ],
            "read_chain": [
                IRRaw(opcode="write", args=["42", "cell1", "0"]),
                IRRaw(opcode="read", args=["__tmp0", "cell1", "0"]),
                IRSet(to="__tmp1", from_="__tmp0"),
                IRSet(to="x", from_="__tmp1"),
                IRRaw(opcode="stop", args=[]),
            ],
            "chain_with_intervening_user_write": [
                IRSet(to="a", from_="2"),
                IRSet(to="b", from_="3"),
                IRSet(to="x", from_="0"),
                IRSet(to="z", from_="0"),
                IROp(op="add", dest="__tmp0", a="a", b="b"),
                IRSet(to="__tmp1", from_="__tmp0"),
                IRSet(to="z", from_="10"),
                IRSet(to="x", from_="__tmp1"),
                IRRaw(opcode="stop", args=[]),
            ],
        }
        pipe = IROptimizerPipeline()
        for name, ir_base in cases.items():
            with self.subTest(case=name):
                ir_opt = pipe.optimize(ir_base)
                m_base, _ = Emitter(ir_base).emit()
                m_opt, _ = Emitter(ir_opt).emit()
                comp = self.harness.trace_harness.compare_programs(
                    m_base, m_opt, max_steps=100, sample_steps=True
                )
                self.assertTrue(
                    comp.is_equivalent,
                    f"{name} diverged: {comp.mismatch_reasons}\nBASE:\n{m_base}\nOPT:\n{m_opt}",
                )

    def test_decompiler_sourcemap_roundtrip_both_modes_jvm(self):
        src = (
            "from mlog import print, printflush, raw, stop\n"
            "item = raw('@copper')\n"
            "a = 3\n"
            "b = 4\n"
            "total = (a + 1) * (b + 2)\n"
            "if total > 10:\n"
            "    print(item)\n"
            "    print(':')\n"
            "    print(total)\n"
            "else:\n"
            "    pass\n"
            "printflush('message1')\n"
            "stop()\n"
        )
        rb = compile_py(src, fold_constants=False, optimize=False)
        ro = compile_py(src, fold_constants=False, optimize=True)
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py_b, sm_b = decompile_with_source_map(rb.mlog, content_aware=content_aware)
                py_o, sm_o = decompile_with_source_map(ro.mlog, content_aware=content_aware)
                ast.parse(py_b)
                ast.parse(py_o)
                self.assertGreater(len(sm_b.mappings), 0)
                self.assertGreater(len(sm_o.mappings), 0)
                mb = compile_py(py_b, optimize=False).mlog
                mo = compile_py(py_o, optimize=False).mlog
                comp = self.harness.trace_harness.compare_programs(
                    mb, mo, max_steps=200, sample_steps=True
                )
                self.assertTrue(
                    comp.is_equivalent,
                    f"roundtrip (content_aware={content_aware}) mismatch: {comp.mismatch_reasons}",
                )


if __name__ == "__main__":
    unittest.main()

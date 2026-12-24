"""Mindustry v160.7 JVM differential verification suite for Milestone R."""

import ast
from pathlib import Path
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
from tests.optimizer_corpus import build_corpus
from tests.optimizer_diff_harness import OptimizerDiffHarness

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestMilestoneRJVM(unittest.TestCase):
    """JVM-backed semantic equivalence tests comparing optimize=False vs optimize=True."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())
        cls.harness = OptimizerDiffHarness()

    def test_differential_corpus_trace_equivalence_jvm(self):
        corpus = build_corpus(num_generated=60, base_seed=20261223)
        for case in corpus:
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

    def test_ir_raw_world_processor_operand_regressions_jvm(self):
        """JVM regressions for confirmed R1 _RAW_KEYWORD_INDICES miscompilations."""
        cases = {
            "ubind_temp": [
                IRRaw(opcode="spawn", args=["@flare", "10", "10", "0", "@sharded", "u", "1"]),
                IRSet(to="__tmp0", from_="@flare"),
                IRRaw(opcode="ubind", args=["__tmp0"]),
                IRRaw(opcode="print", args=["@unit"]),
                IRRaw(opcode="stop", args=[]),
            ],
            "spawn_temp": [
                IRSet(to="__tmp0", from_="@flare"),
                IRRaw(opcode="spawn", args=["__tmp0", "10", "10", "0", "@sharded", "u", "1"]),
                IRRaw(opcode="stop", args=[]),
            ],
            "weatherset_temp": [
                IRSet(to="__tmp0", from_="@rain"),
                IRRaw(opcode="weatherset", args=["__tmp0", "1"]),
                IRRaw(opcode="weathersense", args=["out", "@rain"]),
                IRRaw(opcode="stop", args=[]),
            ],
            "setprop_temp": [
                IRRaw(opcode="spawn", args=["@flare", "10", "10", "0", "@sharded", "u", "1"]),
                IRSet(to="__tmp0", from_="@health"),
                IRRaw(opcode="setprop", args=["__tmp0", "u", "12"]),
                IRRaw(opcode="sensor", args=["hp", "u", "@health"]),
                IRRaw(opcode="stop", args=[]),
            ],
            "status_temp": [
                IRRaw(opcode="spawn", args=["@flare", "10", "10", "0", "@sharded", "u", "1"]),
                IRSet(to="__tmp0", from_="@burning"),
                IRRaw(opcode="status", args=["false", "__tmp0", "u", "5"]),
                IRRaw(opcode="stop", args=[]),
            ],
            "dest_fold_checkpoint_order": [
                IRSet(to="a", from_="2"),
                IRSet(to="b", from_="3"),
                IRSet(to="x", from_="0"),
                IRSet(to="z", from_="0"),
                IROp(op="add", dest="__tmp0", a="a", b="b"),
                IRSet(to="z", from_="10"),
                IRSet(to="x", from_="__tmp0"),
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
                    "#processor: world\n" + m_base,
                    "#processor: world\n" + m_opt,
                    max_steps=100,
                    sample_steps=True,
                )
                self.assertTrue(
                    comp.is_equivalent,
                    f"{name} diverged: {comp.mismatch_reasons}\nBASE:\n{m_base}\nOPT:\n{m_opt}",
                )

    def test_random_op_preservation_and_ordering_jvm(self):
        src = (
            "from mlog import op, print, printflush, write, stop\n"
            "r1 = op('rand', 100)\n"
            "write(r1, 'cell1', 0)\n"
            "r2 = op('rand', 100)\n"
            "write(r2, 'cell1', 1)\n"
            "print(r1 >= 0 and r1 < 100)\n"
            "print(',')\n"
            "print(r2 >= 0 and r2 < 100)\n"
            "printflush('message1')\n"
            "stop()\n"
        )
        rb = compile_py(src, optimize=False)
        ro = compile_py(src, optimize=True)
        # Neither op rand call may be eliminated or reordered past writes
        self.assertEqual(rb.mlog.count("op rand "), 2)
        self.assertEqual(ro.mlog.count("op rand "), 2)
        jb = run_with_mindustry(rb.mlog, max_steps=200)
        jo = run_with_mindustry(ro.mlog, max_steps=200)
        self.assertTrue(jb.success and jo.success)
        self.assertEqual(jb.messages, {"message1": "1,1"})
        self.assertEqual(jo.messages, {"message1": "1,1"})
        self.assertEqual(jb.halted, jo.halted)

    def test_content_aware_decompile_sourcemap_equivalence_jvm(self):
        src = (
            "from mlog import print, raw, stop\n"
            "item = raw('@copper')\n"
            "flag = 1\n"
            "if flag > 0:\n"
            "    print(item)\n"
            "else:\n"
            "    pass\n"
            "stop()\n"
        )
        rb = compile_py(src, optimize=False)
        ro = compile_py(src, optimize=True)
        py_b, sm_b = decompile_with_source_map(rb.mlog, content_aware=True)
        py_o, sm_o = decompile_with_source_map(ro.mlog, content_aware=True)
        ast.parse(py_b)
        ast.parse(py_o)
        self.assertGreater(len(sm_b.mappings), 0)
        self.assertGreater(len(sm_o.mappings), 0)
        mb = compile_py(py_b, optimize=False).mlog
        mo = compile_py(py_o, optimize=False).mlog
        comp = self.harness.trace_harness.compare_programs(mb, mo, max_steps=200, sample_steps=True)
        self.assertTrue(comp.is_equivalent, f"content_aware roundtrip mismatch: {comp.mismatch_reasons}")

    def test_examples_compiler_trace_equivalence_jvm(self):
        examples_dir = REPO_ROOT / "examples" / "compiler"
        for py_file in sorted(examples_dir.glob("*.py")):
            if py_file.name == "roundtrip_demo.py":
                continue
            with self.subTest(example=py_file.name):
                src = py_file.read_text(encoding="utf-8")
                res = self.harness.compare_source(
                    src,
                    case_name=py_file.name,
                    category="examples_compiler",
                    filename=str(py_file),
                    allow_functions=True,
                    max_steps=400,
                    sample_steps=True,
                    max_trace_steps=400,
                )
                self.assertTrue(
                    res.is_equivalent,
                    res.report.format() if res.report is not None else "mismatch",
                )


if __name__ == "__main__":
    unittest.main()

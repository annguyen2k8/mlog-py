"""Milestone T regression tests for targeted performance changes and benchmark suite.

No flaky hard wall-clock timing thresholds are enforced here; performance
deltas are measured reproducibly via ``tools/benchmark_compiler.py``.
"""

import ast
import dataclasses
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import compile_py
from mlog.compiler import Compiler
from mlog.emitter import Emitter, MAX_INSTRUCTIONS, MAX_JUMPS
from mlog.errors import CompileError
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.optimizer import (
    IRBasicBlock,
    IRCFG,
    IROptimizerPipeline,
    LivenessResult,
    SingleUseTempPropagationPass,
    TempRegisterReusePass,
    _classify_ir_raw,
    _classify_ir_raw_fast,
    _is_compiler_temp,
    analyze_liveness,
    build_ir_cfg,
)
from mlog.parser import get_loc
from mlog.validator import MlogValidator, OPCODE_ARG_COUNTS, ValidationError
from tools import benchmark_compiler


class TestMilestoneTOptimizerContracts(unittest.TestCase):
    """Verify fast-path metadata and slots optimizations preserve exact contracts."""

    def test_classify_ir_raw_fast_matches_public_helper_for_all_opcodes(self):
        cases = []
        for op, arity in OPCODE_ARG_COUNTS.items():
            args = [f"a{i}" for i in range(arity)]
            cases.append(IRRaw(opcode=op, args=args))
            # Wrong arity
            cases.append(IRRaw(opcode=op, args=args + ["extra"]))
            if arity > 0:
                cases.append(IRRaw(opcode=op, args=args[:-1]))
        # Unknown opcode
        cases.append(IRRaw(opcode="not_a_real_op", args=["x", "y"]))
        # Dynamic opcodes
        for act in ("move", "getBlock", "within", "itemDrop", "itemTake", "build"):
            cases.append(IRRaw(opcode="ucontrol", args=[act, "p1", "p2", "p3", "p4", "p5"]))
        cases.append(IRRaw(opcode="message", args=["notify", "1", "@wait"]))
        cases.append(IRRaw(opcode="message", args=["notify", "1", "out_var"]))
        for act in ("pan", "active", "getHud"):
            cases.append(IRRaw(opcode="cutscene", args=[act, "p1", "p2", "p3", "p4"]))

        for instr in cases:
            dt, df, ns, ok_fast = _classify_ir_raw_fast(instr)
            d_list, ns_set, ok_pub = _classify_ir_raw(instr)
            self.assertEqual(ok_fast, ok_pub, instr)
            self.assertEqual(list(dt), d_list, instr)
            self.assertEqual(set(df), set(d_list), instr)
            self.assertEqual(set(ns), ns_set, instr)

    def test_cfg_and_liveness_dataclasses_use_slots(self):
        if sys.version_info >= (3, 10):
            for cls in (IRBasicBlock, IRCFG, LivenessResult):
                self.assertTrue(hasattr(cls, "__slots__"), f"{cls.__name__} missing __slots__")
                self.assertNotIn("__dict__", cls.__slots__, f"{cls.__name__} should not have __dict__")
        else:
            for cls in (IRBasicBlock, IRCFG, LivenessResult):
                self.assertTrue(dataclasses.is_dataclass(cls), f"{cls.__name__} is not a dataclass")
            ir = [IRSet(to="__tmp0", from_="1"), IRRaw(opcode="end", args=[])]
            cfg = build_ir_cfg(ir)
            self.assertIsInstance(cfg, IRCFG)
            self.assertTrue(cfg.blocks)
            self.assertIsInstance(cfg.blocks[0], IRBasicBlock)
            lv = analyze_liveness(ir)
            self.assertIsInstance(lv, LivenessResult)
            self.assertIn("__tmp0", lv.all_temps)

    def test_temps_above_512_handled_identically_by_fast_paths(self):
        ir = [
            IROp(op="add", dest="__tmp515", a="x", b="1"),
            IRSet(to="__tmp516", from_="__tmp515"),
            IROp(op="mul", dest="__tmp517", a="__tmp516", b="2"),
            IRSet(to="out", from_="__tmp517"),
            IRRaw(opcode="stop", args=[]),
        ]
        self.assertTrue(_is_compiler_temp("__tmp515"))
        self.assertTrue(_is_compiler_temp("__tmp516"))
        self.assertTrue(_is_compiler_temp("__tmp517"))

        prop_ir = SingleUseTempPropagationPass().optimize(ir)
        # __tmp515 -> __tmp516 -> direct-dest or propagated
        self.assertNotIn("__tmp516", [getattr(n, "to", None) for n in prop_ir])

        lv = analyze_liveness(ir)
        self.assertIn("__tmp515", lv.all_temps)
        self.assertIn("__tmp516", lv.all_temps)
        self.assertIn("__tmp517", lv.all_temps)

        reused = TempRegisterReusePass().optimize(ir)
        # Should reuse down to __tmp0 instead of keeping __tmp515..517
        emitted = "\n".join(str(n) for n in reused)
        self.assertIn("__tmp0", emitted)
        self.assertNotIn("__tmp517", emitted)

    def test_rewrite_ir_temps_leaves_untouched_irraw_unmodified(self):
        raw_node = IRRaw(opcode="write", args=["val", "cell1", "0"])
        ir = [
            IROp(op="add", dest="__tmp9", a="a", b="b"),
            IROp(op="mul", dest="out", a="__tmp9", b="2"),
            raw_node,
        ]
        out = IROptimizerPipeline().optimize(ir)
        raws = [n for n in out if type(n) is IRRaw]
        self.assertEqual(len(raws), 1)
        self.assertIs(raws[0], raw_node)


class TestMilestoneTEmitterValidatorCompiler(unittest.TestCase):
    """Verify emitter, validator, and Compiler.loc fast paths preserve edge cases."""

    def test_validator_max_instructions_boundary_with_labels(self):
        # 1001 IR nodes where 2 are labels -> 999 instructions (valid)
        ir_ok = [IRLabel(name="L0"), IRLabel(name="L1")] + [
            IRSet(to="x", from_="1") for _ in range(MAX_INSTRUCTIONS - 1)
        ]
        MlogValidator.validate_ir(ir_ok)

        # 1001 instructions -> must raise ValidationError
        ir_bad = [IRSet(to="x", from_="1") for _ in range(MAX_INSTRUCTIONS + 1)]
        with self.assertRaises(ValidationError):
            MlogValidator.validate_ir(ir_bad)

    def test_validator_scoped_cache_and_unsafe_token_fallback(self):
        ir_ok = [
            IRSet(to="x", from_="1"),
            IRSet(to="x", from_="2"),
            IRRaw(opcode="print", args=['"hello world"']),
            IRRaw(opcode="select", args=["r", "equal", "x", "2", "10", "20"]),
        ]
        MlogValidator.validate_ir(ir_ok)

        with self.assertRaises(ValidationError):
            MlogValidator.validate_ir([IRRaw(opcode="badop", args=["x"])])

        with self.assertRaises(ValidationError):
            MlogValidator.validate_ir([IRRaw(opcode="select", args=["r", "bogus", "x", "2", "10", "20"])])

        with self.assertRaises(ValidationError):
            MlogValidator.validate_ir([IRJump(target="0", cond="bogus", a="0", b="0")])

        with self.assertRaises(ValidationError):
            MlogValidator.validate_ir([IRJump(target="0", cond="always", a="0", b="0")] * (MAX_JUMPS + 1))

    def test_emitter_type_dispatch_contracts(self):
        ir = [
            IRLabel(name="start"),
            IRSet(to="ret", from_="after"),
            IRJump(target="start", cond="equal", a="x", b="1"),
            IRJump(target="5", cond="always", a="0", b="0"),
            IRLabel(name="after"),
            IRRaw(opcode="stop", args=[]),
        ]
        text, labels = Emitter(ir).emit()
        self.assertEqual(labels, {"start": 0, "after": 3})
        self.assertIn("set ret 3", text)
        self.assertIn("jump 0 equal x 1", text)
        self.assertIn("jump 5 always 0 0", text)

        with self.assertRaises(CompileError):
            Emitter([IRLabel(name="dup"), IRLabel(name="dup")]).emit()

        with self.assertRaises(CompileError):
            Emitter([IRJump(target="missing", cond="always", a="0", b="0")]).emit()

    def test_compiler_loc_matches_get_loc(self):
        tree = ast.parse("x = 1 + 2\n", filename="sample.py")
        c = Compiler("sample.py")
        assign = tree.body[0]
        self.assertEqual(c.loc(assign), get_loc(assign, "sample.py"))
        synth = ast.Name(id="y", ctx=ast.Load())
        self.assertEqual(c.loc(synth), get_loc(synth, "sample.py"))


class TestMilestoneTBenchmarkSuiteAndMirrors(unittest.TestCase):
    """Verify benchmark suite contracts, default optimize flag, and mirror sync."""

    def test_default_optimize_remains_false(self):
        sig = inspect.signature(compile_py)
        self.assertIs(sig.parameters["optimize"].default, False)

    def test_src_mlog_mirrors_identical(self):
        root = Path(__file__).resolve().parent.parent
        for name in ("optimizer.py", "emitter.py", "validator.py", "compiler.py"):
            self.assertEqual(
                (root / "src" / name).read_bytes(),
                (root / "mlog" / name).read_bytes(),
                f"Mirror drift detected in {name}",
            )

    def test_benchmark_workloads_and_compare_cli(self):
        wls = benchmark_compiler.build_workloads()
        categories = {w.category for w in wls}
        self.assertEqual(
            categories,
            {
                "straight_line",
                "branch_heavy",
                "loop_heavy",
                "function_heavy",
                "array_heavy",
                "unstructured",
                "optimizer_stress",
            },
        )
        self.assertEqual(len(wls), 20)

        # Quick correctness smoke check on smallest workloads & --compare logic
        wl = next(w for w in wls if w.name == "straight_small")
        base = benchmark_compiler._measure_stages(wl, optimize=False, warmups=1, repeats=2)
        opt = benchmark_compiler._measure_stages(wl, optimize=True, warmups=1, repeats=2)
        base.pop("mlog")
        opt.pop("mlog")
        report = {
            "schema_version": 1,
            "environment": {"git_head": "test"},
            "workloads": {
                wl.name: {
                    "opt_false": base,
                    "opt_true": opt,
                }
            },
        }
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "b.json"
            p2 = Path(td) / "a.json"
            p1.write_text(json.dumps(report), encoding="utf-8")
            p2.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(benchmark_compiler.compare_reports(str(p1), str(p2), 10.0, 0.5), 0)

            bad = json.loads(json.dumps(report))
            bad["workloads"][wl.name]["opt_true"]["metrics"]["emitted_lines"] += 1
            p2.write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(benchmark_compiler.compare_reports(str(p1), str(p2), 10.0, 0.5), 1)


if __name__ == "__main__":
    unittest.main()

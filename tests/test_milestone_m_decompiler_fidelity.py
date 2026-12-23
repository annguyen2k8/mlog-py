"""Milestone M pure-Python regression tests for decompiler semantic fidelity & fallbacks."""

import ast
import glob
import os
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import decompile_program
from mlog.decompiler.expression import BinaryExpr, ConstantExpr, UnaryExpr, VariableExpr
from mlog.decompiler.sourcemap import SourceMap
from mlog.errors import CompileError


CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


class TestMilestoneMExpressionAndLiteralFidelity(unittest.TestCase):
    """Verify precedence, chained comparisons, string escapes, colors, keywords, and hyphenated vars."""

    def test_unary_not_and_power_precedence_and_chained_comparisons(self):
        a = VariableExpr("a")
        b = VariableExpr("b")
        c = VariableExpr("c")
        x = VariableExpr("x")
        y = VariableExpr("y")

        self.assertEqual(BinaryExpr("**", UnaryExpr("-", x), ConstantExpr(2)).to_python(), "(-x) ** 2")
        self.assertEqual(BinaryExpr("==", UnaryExpr("not", x), ConstantExpr(1)).to_python(), "(not x) == 1")
        self.assertEqual(
            BinaryExpr("==", UnaryExpr("not", x), UnaryExpr("not", y)).to_python(),
            "(not x) == (not y)",
        )
        self.assertEqual(BinaryExpr("+", UnaryExpr("not", x), ConstantExpr(5)).to_python(), "(not x) + 5")
        self.assertEqual(BinaryExpr("==", BinaryExpr("==", a, b), c).to_python(), "(a == b) == c")
        self.assertEqual(BinaryExpr("<", a, BinaryExpr("<", b, c)).to_python(), "a < (b < c)")

        mlog = (
            "set a 1\nset b 2\nset c 0\n"
            "op equal __tmp0 a b\nop equal chained_l __tmp0 c\n"
            "op lessThan __tmp1 b c\nop lessThan chained_r a __tmp1\n"
            "op sub __tmp2 0 2\nop pow neg_pow __tmp2 2\n"
            "set x 2\nop equal __tmp3 x 0\nop equal not_eq __tmp3 1\n"
            "set y 0\nop equal __tmp4 y 0\nop equal not_both __tmp3 __tmp4\n"
            "op add not_add __tmp3 5\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("(a == b) == c", py)
        self.assertIn("a < (b < c)", py)
        compile_py(py, allow_functions=False, validate=True)

    def test_string_escapes_and_quotes_roundtrip_without_double_escaping(self):
        src = (
            's = "line1\\nline2"\n'
            'q = "say \\"hi\\""\n'
            'b = "a\\\\b"\n'
            'print(s)\nprint(q)\nprint(b)\nprintflush("message1")\n'
        )
        mlog = compile_py(src).mlog
        py = decompile(mlog)
        ast.parse(py)
        rt = compile_py(py).mlog
        self.assertEqual(rt.strip().splitlines(), mlog.strip().splitlines())

    def test_mlog_color_literals_preserved_via_raw(self):
        for line in (
            "set x %ff0000",
            "draw col %ff0000 0 0 0 0 0",
            "setmarker color 0 %ff0000 0 0",
        ):
            with self.subTest(line=line):
                py = decompile(line + "\n")
                ast.parse(py)
                self.assertTrue("raw('%ff0000')" in py or 'raw("%ff0000")' in py)
                rt = compile_py(py, validate=True).mlog.strip()
                self.assertEqual(rt, line)

    def test_keyword_and_hyphenated_identifiers_in_select_and_operands(self):
        mlog = (
            "set in 42\n"
            "op add is in 8\n"
            "select pass equal is 50 1 0\n"
            "print pass\n"
            "set my-var 10\n"
            "op add my-var my-var 5\n"
            "read my-var cell1 0\n"
            "print my-var\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        rt = compile_py(py, validate=True).mlog
        self.assertIn("set in 42", rt)
        self.assertIn("op add is in 8", rt)
        self.assertIn("set my-var 10", rt)
        self.assertIn("print my-var", rt)

    def test_float_emod_constant_folding_respects_mindustry_semantics(self):
        mlog = "op emod x 1e-17 1.0\n"
        py = decompile(mlog)
        ast.parse(py)
        # Must not fold 1e-17 % 1.0 to 1e-17 because Mindustry emod returns 0.0.
        self.assertIn("%", py)
        rt = compile_py(py, validate=True).mlog
        self.assertIn("op emod x 1e-17 1.0", rt)


class TestMilestoneMControlFlowAndFallbackFidelity(unittest.TestCase):
    """Verify CFG structuring fixes and UnstructuredNode preservation invariants."""

    def test_header_exit_plus_conditional_latch_not_dropped(self):
        mlog = (
            "set i 0\n"
            "jump 4 greaterThanEq i 10\n"
            "op add i i 1\n"
            "jump 1 lessThan i 3\n"
            "set done 1\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("if i >= 3:", py)
        self.assertIn("break", py)
        compile_py(py, validate=True)

    def test_conditional_jump_to_stop_address_plus_one_preserved_as_unstructured(self):
        mlog = (
            "set x 1\n"
            "set a 1\n"
            "jump 5 equal x 0\n"
            "jump 6 equal a 1\n"
            "set res 10\n"
            "set after 20\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        self.assertIn('jump(6, "equal", a, 1)', py)
        compile_py(py, validate=True)

    def test_for_else_multi_exit_loop_preserves_jump_target(self):
        src = (
            "found = -1\n"
            "for i in range(5):\n"
            "    if i == 3:\n"
            "        found = i\n"
            "        break\n"
            "else:\n"
            "    found = 99\n"
            "after = 1\n"
        )
        mlog = compile_py(src).mlog
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        n_instr = len([ln for ln in mlog.strip().splitlines() if ln.strip()])
        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])
        compile_py(py, validate=True)

    def test_terminal_stop_block_not_misrecovered_as_returning_procedure(self):
        mlog = (
            "jump 3 always 0 0\n"
            "set done 77\n"
            "stop\n"
            "set a 1\n"
            "jump 1 always 0 0\n"
            "set unreachable 99\n"
        )
        prog = decompile_program(mlog)
        self.assertEqual(prog.functions, [])
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertNotIn("def proc_", py)
        self.assertEqual(sm.missing_addresses(6, include_coarse=True), [])
        compile_py(py, validate=True)

    def test_preamble_gap_outside_functions_not_dropped(self):
        mlog = (
            "jump 5 always 0 0\n"
            "op add __retval_f x 1\n"
            "set @counter __ret_f\n"
            "set reached 99\n"
            "jump 10 always 0 0\n"
            "set x 10\n"
            "set __ret_f 8\n"
            "jump 1 always 0 0\n"
            "jump 3 always 0 0\n"
            "set done 1\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertIn("reached = 99", py)
        self.assertEqual(sm.missing_addresses(11, include_coarse=True), [])
        compile_py(py, allow_functions=True, validate=True)

    def test_corpus_all_modes_and_sourcemap_json_parity(self):
        files = sorted(glob.glob(os.path.join(CORPUS_DIR, "**", "*.mlog"), recursive=True))
        self.assertEqual(len(files), 32)
        for path in files:
            name = os.path.basename(path)
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            n_instr = len([ln for ln in mlog_text.strip().splitlines() if ln.strip()])
            for ca in (False, True):
                for dbg in (False, True):
                    with self.subTest(file=name, content_aware=ca, debug=dbg):
                        py = decompile(mlog_text, filename=path, content_aware=ca, debug=dbg)
                        sm_py, sm = decompile_with_source_map(
                            mlog_text, filename=path, content_aware=ca, debug=dbg
                        )
                        self.assertEqual(py, sm_py)
                        ast.parse(py)
                        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])
                        restored = SourceMap.from_json(sm.to_json())
                        self.assertEqual(len(restored.mappings), len(sm.mappings))
                        if name in RECURSIVE_CORPUS:
                            with self.assertRaises(CompileError):
                                compile_py(py, allow_functions=True, optimize=False, validate=True)
                        else:
                            compile_py(py, allow_functions=True, optimize=False, validate=True)


if __name__ == "__main__":
    unittest.main()

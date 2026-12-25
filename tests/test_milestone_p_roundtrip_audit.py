"""Milestone P pure-Python regression tests for full decompiler round-trip audit."""

import ast
import glob
import os
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import (
    BinaryExpr,
    ConstantExpr,
    MlogParseError,
    MlogParser,
    VariableExpr,
    decompile_program,
    parse_mlog,
)
from mlog.decompiler.semantics import (
    is_numeric_literal,
    parse_mlog_float,
    parse_mlog_int,
)
from mlog.decompiler.sourcemap import SourceMap
from mlog.errors import CompileError
from mlog.validator import MlogValidator, ValidationError

CORPUS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
RECURSIVE_CORPUS = {"recursive_factorial.mlog", "recursion.mlog"}


class TestMilestonePParserAndValidatorContracts(unittest.TestCase):
    """Verify P4 parser and validator error contracts and line isolation."""

    def test_semicolon_outside_strings_raises_actionable_error_without_hanging(self):
        for bad in ("set a 1; set b 2", ";", "noop;"):
            with self.subTest(line=bad):
                with self.assertRaises(MlogParseError) as p_ctx:
                    MlogParser(filename="semi.mlog").parse(bad)
                self.assertEqual(p_ctx.exception.loc.line, 1)
                self.assertIn("Semicolon", str(p_ctx.exception))

                with self.assertRaises(ValidationError) as v_ctx:
                    MlogValidator.validate(bad)
                self.assertIn("Semicolon", str(v_ctx.exception))

        # Semicolons inside quoted string literals remain valid.
        py = decompile('print "a;b"\nprintflush message1\n')
        ast.parse(py)
        rt = compile_py(py, validate=True).mlog
        self.assertIn('print "a;b"', rt)

    def test_select_invalid_condition_rejected_with_exact_location(self):
        mlog = "set a 1\nselect x badCond a 1 10 20\nset b 2\n"
        with self.assertRaises(MlogParseError) as ctx:
            MlogParser(filename="sel.mlog").parse(mlog)
        self.assertEqual(ctx.exception.loc.filename, "sel.mlog")
        self.assertEqual(ctx.exception.loc.line, 2)
        self.assertIn("Invalid select condition", str(ctx.exception))

    def test_malformed_operands_and_limits_rejected_explicitly(self):
        bad_cases = [
            ("jump foo always 0 0", "Jump destination must be a numeric address"),
            ("jump -1 always 0 0", "cannot be negative"),
            ("jump 0 badCond a b", "Invalid jump condition"),
            ("set a 1\njump 5 always 0 0", "out-of-bounds address 5"),
            ('set s "unterminated\\', "Unterminated string literal"),
            ("unknownop 1 2 3", "Unknown mlog opcode"),
            ("set x", "expects 2 argument(s), got 1"),
            ("noop " + " ".join(f"a{i}" for i in range(16)), "exceeds maximum 16 tokens"),
        ]
        for text, expected in bad_cases:
            with self.subTest(text=text):
                with self.assertRaises(MlogParseError) as ctx:
                    parse_mlog(text)
                self.assertIn(expected, str(ctx.exception))


class TestMilestonePNumericAndExpressionContracts(unittest.TestCase):
    """Verify P2/P4 literal bounds, power precedence, constant folding, and @counter ops."""

    def test_mindustry_numeric_literals_exclude_words_underscores_nonfinite_and_65bit(self):
        for non_num in ("inf", "-inf", "nan", "NaN", "Infinity", "1_000", "1e999", "99999999999999999999"):
            self.assertFalse(is_numeric_literal(non_num), non_num)
        self.assertIsNone(parse_mlog_float("1_000"))
        self.assertIsNone(parse_mlog_float("inf"))
        self.assertIsNone(parse_mlog_float("nan"))
        self.assertIsNone(parse_mlog_float("1e999"))
        self.assertIsNone(parse_mlog_int("99999999999999999999"))
        self.assertEqual(parse_mlog_int("9223372036854775807"), (1 << 63) - 1)
        self.assertEqual(parse_mlog_float("+1"), 1.0)
        self.assertEqual(parse_mlog_float(".5"), 0.5)

        mlog = (
            "set 1_000 42\n"
            "op add res 1_000 8\n"
            "set x 1e999\n"
            "set big 99999999999999999999\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertNotIn("1008", py)
        self.assertIn('raw("1_000")', py)
        self.assertIn('raw("1e999")', py)
        self.assertIn('raw("99999999999999999999")', py)
        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_negative_constant_power_base_parenthesized(self):
        expr = BinaryExpr("**", ConstantExpr(-2, raw_str="-2"), VariableExpr("n"))
        self.assertEqual(expr.to_python(), "(-2) ** n")

        mlog = "set n 2\nop pow res -2 n\nstop\n"
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("(-2) ** n", py)
        compile_py(py, validate=True)

    def test_complex_pow_and_64bit_shift_and_float_bitwise_safety(self):
        mlog = (
            "op pow p_complex -2 0.5\n"
            "op shl s63 1 63\n"
            "op shl s64 1 64\n"
            "op shl sneg 8 -1\n"
            "op and bflt 1.5 3\n"
            "op not nflt 1.5 0\n"
            "stop\n"
        )
        prog = decompile_program(mlog)
        self.assertTrue(prog.is_fully_structured)
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn('op("shl", 1, 64)', py)
        self.assertIn('op("shl", 8, -1)', py)
        self.assertIn('op("and", 1.5, 3)', py)
        self.assertIn('op("not", 1.5)', py)
        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_structured_op_targeting_counter_not_split_into_temp_assign(self):
        mlog = "set a 1\nop add @counter @counter 1\nset b 2\nset c 3\nstop\n"
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn('op("add", raw("@counter"), raw("@counter"), 1)', py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("op add @counter @counter 1", rt)


class TestMilestonePOpcodeDestinationsAndFallbacks(unittest.TestCase):
    """Verify P3/P5 destination preservation, address-shift fallbacks, and SourceMap parity."""

    def test_ulocate_and_message_keyword_or_hyphen_destinations_preserve_semantics(self):
        mlog = (
            "ulocate ore core true @copper in y f __tmp0\n"
            "ulocate building core true @copper my-x y2 f2 __tmp1\n"
            "ulocate spawn core false @copper x3 pass f3 b3\n"
            "ulocate damaged core true @copper x4 y4 in b4\n"
            "message announce 3 in\n"
            "message notify 5 my-var\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(7, include_coarse=True), [])
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("ulocate ore core true @copper in y f __tmp0", rt)
        self.assertIn("ulocate building core true @copper my-x y2 f2 __tmp1", rt)
        self.assertIn("message announce 3 in", rt)
        self.assertIn("message notify 5 my-var", rt)

    def test_dropped_uncond_jump_and_constant_if_and_counter_protect_unstructured_jumps(self):
        cases = [
            (
                "if_pass_dropped_jump",
                "set a 1\njump 3 equal a 0\njump 3 always 0 0\nset x 1\n"
                + "jump 7 equal x 0\njump 8 equal x 1\nset res 10\nset after 20\nset hit 99\nstop\n",
            ),
            (
                "const_if_folded",
                "set a 1\njump 3 equal true 0\nset b 2\nset x 1\n"
                + "jump 7 equal x 0\njump 8 equal x 1\nset res 10\nset after 20\nset hit 99\nstop\n",
            ),
            (
                "fn_entry1_if_pass",
                "jump 11 always 0 0\nset a 1\njump 4 equal a 0\njump 4 always 0 0\n"
                + "set x 1\njump 8 equal x 0\njump 9 equal x 1\nset res 10\nset after 20\n"
                + "set hit 99\nset @counter __ret_f\nset __ret_f 13\njump 1 always 0 0\nstop\n",
            ),
            (
                "counter_after_shift",
                "set a 1\njump 3 equal a 0\njump 3 always 0 0\n"
                + "set @counter 5\nset bad 99\nset good 42\nstop\n",
            ),
        ]
        for label, mlog in cases:
            for ca in (False, True):
                for dbg in (False, True):
                    with self.subTest(case=label, content_aware=ca, debug=dbg):
                        py = decompile(mlog, content_aware=ca, debug=dbg)
                        sm_py, sm = decompile_with_source_map(mlog, content_aware=ca, debug=dbg)
                        self.assertEqual(py, sm_py)
                        ast.parse(py)
                        self.assertIn("# [UNSTRUCTURED REGION]", py)
                        n_instr = len([ln for ln in mlog.strip().splitlines() if ln.strip()])
                        self.assertEqual(sm.missing_addresses(n_instr, include_coarse=True), [])
                        restored = SourceMap.from_json(sm.to_json())
                        self.assertEqual(len(restored.mappings), len(sm.mappings))
                        compile_py(py, allow_functions=True, optimize=False, validate=True)

    def test_empty_and_comments_only_sourcemap_and_adr003_preserved(self):
        for txt in ("", "# comment only\n   \n"):
            py, sm = decompile_with_source_map(txt)
            ast.parse(py)
            self.assertEqual(sm.missing_addresses(0, include_coarse=True), [])
            self.assertEqual(compile_py(py, allow_functions=True, optimize=False, validate=True).mlog, "")

        for name in sorted(RECURSIVE_CORPUS):
            path = glob.glob(os.path.join(CORPUS_DIR, "**", name), recursive=True)[0]
            with open(path, encoding="utf-8") as handle:
                mlog_text = handle.read()
            with self.assertRaises(CompileError):
                compile_py(decompile(mlog_text), allow_functions=True, optimize=False, validate=True)


if __name__ == "__main__":
    unittest.main()

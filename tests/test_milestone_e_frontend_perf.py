"""Regression tests for Milestone E2 frontend validation & Proposal 6 optimizations."""

import ast
import unittest

from mlog import compile_py
from mlog.compiler import Compiler
from mlog.errors import CompileError
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.parser import parse_and_validate
from mlog.validator import MAX_INSTRUCTIONS, MAX_JUMPS, MlogValidator, ValidationError


class TestE2ASTValidatorAndScanDedup(unittest.TestCase):
    """Verify ASTValidator frozenset checks, visit_Return merge, and metadata reuse."""

    def test_unsupported_ast_nodes_still_rejected_with_locations(self):
        cases = [
            ("x = [1, 2]\n", "list literal", 1, 5),
            ("d = {'a': 1}\n", "dict literal", 1, 5),
            ("f = lambda x: x + 1\n", "lambda expression", 1, 5),
            ("def foo():\n    return 1\n", "function definition", 1, 1),
            ("return 1\n", "return statement", 1, 1),
        ]
        for src, expected_msg, exp_line, exp_col in cases:
            with self.subTest(src=src.strip()):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(src, allow_functions=False)
                self.assertIn(expected_msg, str(ctx.exception))
                self.assertEqual(ctx.exception.loc.line, exp_line)
                self.assertEqual(ctx.exception.loc.col, exp_col)

    def test_return_fstring_rejected_when_functions_allowed(self):
        src = "def f(x):\n    return f'{x}'\n"
        with self.assertRaises(CompileError) as ctx:
            compile_py(src, allow_functions=True)
        self.assertIn("f-strings cannot be returned", str(ctx.exception))

    def test_compiler_works_with_or_without_validated_module_meta(self):
        src = (
            "from enum import IntEnum\n"
            "from mlog.beta import BlockArray\n"
            "class Mode(IntEnum):\n"
            "    A = 3\n"
            "    B = A + 4\n"
            'arr = BlockArray("cell1", 8, dtype=int)\n'
            "arr[0] = Mode.B\n"
        )
        # Path 1: via parse_and_validate (reuses _validated_module_meta)
        tree_validated = parse_and_validate(src)
        self.assertTrue(hasattr(tree_validated, "_validated_module_meta"))
        ir_fast = Compiler().compile(tree_validated)

        # Path 2: direct ast.parse (fallback scan inside Compiler.compile)
        tree_raw = ast.parse(src)
        self.assertFalse(hasattr(tree_raw, "_validated_module_meta"))
        ir_fallback = Compiler().compile(tree_raw)

        self.assertEqual([str(n) for n in ir_fast], [str(n) for n in ir_fallback])


class TestE2MlogValidatorIR(unittest.TestCase):
    """Verify MlogValidator.validate_ir parity with MlogValidator.validate."""

    def _assert_both_fail(self, ir, label_table, mlog_text, expected_substr):
        with self.assertRaises(ValidationError) as ctx_txt:
            MlogValidator.validate(mlog_text)
        with self.assertRaises(ValidationError) as ctx_ir:
            MlogValidator.validate_ir(ir, label_table)
        self.assertIn(expected_substr, str(ctx_txt.exception))
        self.assertEqual(str(ctx_ir.exception), str(ctx_txt.exception))

    def test_valid_ir_passes_both_validators(self):
        ir = [
            IRSet(to="x", from_="1"),
            IRLabel(name="loop"),
            IROp(op="add", dest="x", a="x", b="1"),
            IRRaw(opcode="print", args=['"hello world"']),
            IRRaw(opcode="select", args=["y", "lessThan", "x", "10", "1", "0"]),
            IRJump(target="loop", cond="lessThan", a="x", b="5"),
            IRRaw(opcode="stop", args=[]),
        ]
        lbl = {"loop": 1}
        text = MlogValidator._emit_ir_text(ir, lbl)
        MlogValidator.validate(text)
        MlogValidator.validate_ir(ir, lbl)
        MlogValidator.validate_ir(ir, None)

    def test_malformed_ir_diagnostics_match_text_validator(self):
        self._assert_both_fail(
            [IRRaw(opcode="bogus", args=["1", "2"])],
            {},
            "bogus 1 2",
            "Unknown or unsupported mlog opcode 'bogus'",
        )
        self._assert_both_fail(
            [IRRaw(opcode="set", args=["x"])],
            {},
            "set x",
            "Opcode 'set' expects 2 arguments, got 1",
        )
        self._assert_both_fail(
            [IRJump(target="-1", cond="always", a="0", b="0")],
            {},
            "jump -1 always 0 0",
            "Jump address must be a non-negative integer",
        )
        self._assert_both_fail(
            [IRJump(target="0", cond="badCond", a="0", b="0")],
            {},
            "jump 0 badCond 0 0",
            "Invalid jump condition 'badCond'",
        )
        self._assert_both_fail(
            [IRRaw(opcode="select", args=["y", "badCond", "a", "b", "1", "2"])],
            {},
            "select y badCond a b 1 2",
            "Invalid select condition 'badCond'",
        )

    def test_raw_special_tokens_and_unterminated_string_caught(self):
        # Space inside raw token splits into extra token -> caught by validate_ir fallback
        self._assert_both_fail(
            [IRSet(to="a b", from_="1")],
            {},
            "set a b 1",
            "Opcode 'set' expects 2 arguments, got 3",
        )
        # Unterminated string literal -> caught by tokenize_mlog_line fallback
        ir_unclosed = [IRRaw(opcode="print", args=['"unclosed'])]
        with self.assertRaises(ValidationError) as ctx_txt:
            MlogValidator.validate('print "unclosed')
        with self.assertRaises(ValidationError) as ctx_ir:
            MlogValidator.validate_ir(ir_unclosed, {})
        self.assertEqual(str(ctx_ir.exception), str(ctx_txt.exception))

        # Embedded newline in raw token -> falls back cleanly
        self._assert_both_fail(
            [IRRaw(opcode="set", args=["x", "1\nbogus 1"])],
            {},
            "set x 1\nbogus 1",
            "Unknown or unsupported mlog opcode 'bogus'",
        )

        # Too many tokens
        many_args = ["a"] * 16
        self._assert_both_fail(
            [IRRaw(opcode="set", args=many_args)],
            {},
            "set " + " ".join(many_args),
            "max allowed is 16",
        )

    def test_limits_enforced_identically(self):
        too_many_instrs = [IRRaw(opcode="noop", args=[]) for _ in range(MAX_INSTRUCTIONS + 1)]
        text_instrs = "\n".join("noop" for _ in range(MAX_INSTRUCTIONS + 1))
        self._assert_both_fail(too_many_instrs, {}, text_instrs, "exceeds max processor limit")

        too_many_jumps = [IRJump(target="0", cond="always", a="0", b="0") for _ in range(MAX_JUMPS + 1)]
        text_jumps = "\n".join("jump 0 always 0 0" for _ in range(MAX_JUMPS + 1))
        self._assert_both_fail(too_many_jumps, {}, text_jumps, "exceeds max processor limit")


if __name__ == "__main__":
    unittest.main()

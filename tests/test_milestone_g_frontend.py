"""Regression tests for Milestone G1: direct-dispatched ASTValidator parity."""

import ast
import glob
import os
import sys
import unittest

from mlog import compile_py
from mlog.errors import CompileError
from mlog.parser import ASTValidator, parse_and_validate


class TestG1ASTValidatorParity(unittest.TestCase):
    """Verify direct type-dispatched ASTValidator preserves all diagnostics and semantics."""

    def test_unsupported_statements_and_expressions_preserve_diagnostics(self):
        cases = [
            ("x = [1, 2]\n", False, "list literal", 1, 5),
            ("d = {'a': 1}\n", False, "dict literal", 1, 5),
            ("s = {1, 2}\n", False, "set literal", 1, 5),
            ("x = 1 + (1, 2)\n", False, "tuple literal", 1, 9),
            ("f = lambda x: x + 1\n", False, "lambda expression", 1, 5),
            ("x = a @ b\n", False, "MatMult", 1, 1),
            ("x = a in b\n", False, "In", 1, 1),
            ("x = a not in b\n", False, "NotIn", 1, 1),
            ("x: int = 1\n", False, "annotated assignment", 1, 1),
            ("del x\n", False, "del statement", 1, 1),
            ("if (y := 1):\n    pass\n", False, "walrus operator", 1, 5),
            ("def foo():\n    return 1\n", False, "function definition", 1, 1),
            ("return 1\n", False, "return statement", 1, 1),
            ("x = ...\n", False, "Ellipsis (...) is only supported as a placeholder statement", 1, 5),
        ]
        for src, allow_fn, substr, exp_line, exp_col in cases:
            with self.subTest(src=src.strip()):
                with self.assertRaises(CompileError) as ctx:
                    parse_and_validate(src, allow_functions=allow_fn)
                self.assertIn(substr, str(ctx.exception))
                self.assertEqual(ctx.exception.loc.line, exp_line)
                self.assertEqual(ctx.exception.loc.col, exp_col)

    def test_unsupported_nested_function_constructs(self):
        # TypeVar / type_params (Python 3.12+ PEP 695 syntax)
        with self.assertRaises(CompileError) as ctx_tp:
            parse_and_validate("def f[T]():\n    pass\n", allow_functions=True)
        if sys.version_info >= (3, 12):
            self.assertIn("TypeVar", str(ctx_tp.exception))
        else:
            self.assertIn("syntax error", str(ctx_tp.exception))

        # Invalid decorator expression
        with self.assertRaises(CompileError) as ctx_dec:
            parse_and_validate("@[1]\ndef f():\n    pass\n", allow_functions=True)
        self.assertIn("list literal", str(ctx_dec.exception))

        # Invalid parameter annotation expression
        with self.assertRaises(CompileError) as ctx_ann:
            parse_and_validate("def f(x: [1]):\n    pass\n", allow_functions=True)
        self.assertIn("list literal", str(ctx_ann.exception))

        # Invalid return annotation expression
        with self.assertRaises(CompileError) as ctx_ret:
            parse_and_validate("def f() -> [1]:\n    pass\n", allow_functions=True)
        self.assertIn("list literal", str(ctx_ret.exception))

        # Valid simple decorator / annotations still accepted by validator
        parse_and_validate("@dec\ndef f(x: int) -> int:\n    return x\n", allow_functions=True)

    def test_fstring_and_enum_and_ellipsis_validation(self):
        parse_and_validate("...\n")

        with self.assertRaises(CompileError) as ctx_f1:
            parse_and_validate('x = f"{a}" + "b"\n')
        self.assertIn("binary operations", str(ctx_f1.exception))

        with self.assertRaises(CompileError) as ctx_f2:
            parse_and_validate('x = f"{a}" == "b"\n')
        self.assertIn("cannot be compared", str(ctx_f2.exception))

        with self.assertRaises(CompileError) as ctx_f3:
            parse_and_validate('from mlog import print\nprint(f"{a:.2f}")\n')
        self.assertIn("format specifiers", str(ctx_f3.exception))

        with self.assertRaises(CompileError) as ctx_enum:
            parse_and_validate(
                "from enum import IntEnum\nclass Mode(IntEnum):\n    A = 1\nx = Mode\n"
            )
        self.assertIn("cannot be used as a standalone value", str(ctx_enum.exception))

    def test_direct_visit_api_compatibility(self):
        v = ASTValidator("<direct>", allow_functions=True)
        v.visit(ast.parse("1 + 2", mode="eval").body)
        v.visit(ast.parse("x = 1\n").body[0])
        v.visit(ast.Load())
        v.visit(ast.Add())
        with self.assertRaises(CompileError):
            v.visit(ast.parse("[1, 2]", mode="eval").body)
        with self.assertRaises(CompileError):
            v.visit(ast.Name(id="x", ctx=ast.Del()))

    def test_all_compiler_examples_validate_and_compile_cleanly(self):
        repo_root = os.path.dirname(os.path.dirname(__file__))
        example_files = sorted(glob.glob(os.path.join(repo_root, "examples", "compiler", "*.py")))
        self.assertGreater(len(example_files), 0)
        for path in example_files:
            if not os.path.exists(os.path.splitext(path)[0] + ".mlog"):
                continue
            with self.subTest(example=os.path.basename(path)):
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                allow_fn = os.path.basename(path) == "functions.py"
                res = compile_py(src, filename=path, allow_functions=allow_fn, validate=True)
                self.assertTrue(res.mlog.strip())


if __name__ == "__main__":
    unittest.main()

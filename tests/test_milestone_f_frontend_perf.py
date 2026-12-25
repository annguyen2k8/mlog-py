"""Regression tests for Milestone F2: SourceLocation accuracy & ConstantFolder parity."""

import ast
import sys
import unittest
from dataclasses import FrozenInstanceError, is_dataclass

from mlog import compile_py
from mlog.compiler import (
    MAX_INT64,
    MAX_SAFE_INT,
    MIN_INT64,
    MIN_SAFE_INT,
    Compiler,
    ConstantFolder,
    fold_constants,
)
from mlog.constants import NamedConstantRegistry
from mlog.errors import CompileError, SourceLocation
from mlog.parser import get_loc


class TestF2SourceLocationAccuracy(unittest.TestCase):
    """Verify SourceLocation slots, get_loc fallback, IR locations, and CompileError coords."""

    def test_sourcelocation_slots_and_str(self):
        loc = SourceLocation(filename="a.py", line=3, col=5, end_line=3, end_col=10)
        self.assertEqual(str(loc), "a.py:3:5")
        self.assertEqual(loc.end_line, 3)
        self.assertEqual(loc.end_col, 10)
        if sys.version_info >= (3, 10):
            with self.assertRaises(AttributeError):
                _ = loc.__dict__
        else:
            self.assertTrue(is_dataclass(loc))
            self.assertEqual(loc.filename, "a.py")
            self.assertEqual(loc.line, 3)
            self.assertEqual(loc.col, 5)
            with self.assertRaises(FrozenInstanceError):
                loc.line = 9  # type: ignore[misc]

    def test_get_loc_exact_and_missing_location_fallback(self):
        tree = ast.parse("x = 10 + 20\n")
        assign = tree.body[0]
        loc = get_loc(assign, "test.py")
        self.assertEqual(loc, SourceLocation("test.py", 1, 1, 1, 12))

        # Synthetic AST node missing lineno/col_offset must use fallback defaults
        synth = ast.Constant(value=42)
        synth_loc = get_loc(synth, "synth.py")
        self.assertEqual(synth_loc, SourceLocation("synth.py", 1, 1, None, None))

    def test_ir_and_nested_diagnostic_locations_preserved(self):
        src = (
            "a = 1\n"
            "if a > 0 and a < 10:\n"
            "    b = a + 2\n"
        )
        ir = Compiler("prog.py").compile(ast.parse(src))
        # IRSet for `a = 1` sits on line 1
        self.assertEqual(ir[0].loc.line, 1)
        # Nested BoolOp / Compare jumps on line 2 keep line 2 coordinates
        line2_nodes = [n for n in ir if n.loc and n.loc.line == 2]
        self.assertGreaterEqual(len(line2_nodes), 2)
        # Line 3 `b = a + 2`
        line3_nodes = [n for n in ir if n.loc and n.loc.line == 3]
        self.assertEqual(len(line3_nodes), 1)
        self.assertEqual(line3_nodes[0].loc.col, 9)

    def test_lazy_error_locations_on_constants_and_names(self):
        # Integer overflow in un-targeted Constant operand must still report exact location
        src_overflow = "x = 1\ny = x + 9223372036854775808\n"
        with self.assertRaises(CompileError) as ctx:
            compile_py(src_overflow, filename="ov.py")
        self.assertEqual(ctx.exception.loc.filename, "ov.py")
        self.assertEqual(ctx.exception.loc.line, 2)
        self.assertEqual(ctx.exception.loc.col, 9)

        # Reserved __tmp name in expression operand must still report exact location
        src_tmp = "x = 1\ny = x + __tmp0\n"
        with self.assertRaises(CompileError) as ctx2:
            compile_py(src_tmp, filename="tmp.py")
        self.assertEqual(ctx2.exception.loc.filename, "tmp.py")
        self.assertEqual(ctx2.exception.loc.line, 2)
        self.assertEqual(ctx2.exception.loc.col, 9)

        # Modulo by zero inside ConstantFolder
        src_mod = "x = 10 % 0\n"
        with self.assertRaises(CompileError) as ctx3:
            compile_py(src_mod, filename="mod.py")
        self.assertEqual(ctx3.exception.loc.filename, "mod.py")
        self.assertEqual(ctx3.exception.loc.line, 1)
        self.assertEqual(ctx3.exception.loc.col, 5)


class TestF2ConstantFolderParity(unittest.TestCase):
    """Verify fast ConstantFolder preserves all Mindustry v160.7 & Python semantics."""

    def test_safe_boundaries_and_special_numbers(self):
        src = (
            f"a = {MAX_SAFE_INT} + 1\n"       # exceeds MAX_SAFE_INT -> NOT folded
            f"b = {MIN_SAFE_INT} - 1\n"       # below MIN_SAFE_INT -> NOT folded
            f"c = {MAX_SAFE_INT} - 1\n"       # inside safe range -> folded
            f"d = -({-MIN_INT64})\n"          # -2**63 -> NOT folded to constant, lowers to shl
            f"e = {MAX_INT64}\n"
        )
        res = compile_py(src, fold_constants=True)
        self.assertIn(f"op add a {MAX_SAFE_INT} 1", res.mlog)
        self.assertIn(f"op sub b {MIN_SAFE_INT} 1", res.mlog)
        self.assertIn(f"set c {MAX_SAFE_INT - 1}", res.mlog)
        self.assertIn("op shl d 1 63", res.mlog)
        self.assertIn(f"set e {MAX_INT64}", res.mlog)

    def test_string_truthiness_floats_booleans_and_short_circuit(self):
        src = (
            "from mlog import print\n"
            "def ping():\n"
            "    print('hi')\n"
            "    return 1\n"
            "if '':\n"
            "    print('truthy')\n"
            "s = not ''\n"
            "b1 = True and False\n"
            "b2 = True & False\n"
            "b3 = True + 1\n"
            "f1 = 1.5 + 2.5\n"
            "sc = 0 and ping()\n"
            "c1 = (1 + 2) if (3 > 1) else ping()\n"
        )
        res_f = compile_py(src, allow_functions=True, fold_constants=True, optimize=False)
        res_t = compile_py(src, allow_functions=True, fold_constants=True, optimize=True)
        self.assertIn('print "truthy"', res_f.mlog)
        self.assertIn("set b1 false", res_f.mlog)
        self.assertIn("set b2 false", res_f.mlog)
        self.assertIn("op add b3 true 1", res_f.mlog)
        self.assertIn("set f1 4.0", res_f.mlog)
        self.assertIn("set c1 3", res_f.mlog)
        # Ensure short-circuit still works and side effects aren't folded away
        self.assertIn("jump", res_f.mlog)
        self.assertTrue(res_t.mlog.strip())

    def test_subscript_targets_calls_and_direct_visitor_api(self):
        src = (
            "from mlog.beta import LocalArray\n"
            "arr = LocalArray(4, dtype=int)\n"
            "arr[1 + 1] = 2 * 3\n"
            "arr[0 + 1] += 4 + 5\n"
        )
        res = compile_py(src, fold_constants=True)
        self.assertIn("set arr_2 6", res.mlog)
        self.assertIn("op add arr_1 arr_1 9", res.mlog)

        # Direct ConstantFolder.visit(expr) compatibility
        reg = NamedConstantRegistry()
        reg.register_namespace("Mode", {"A": 10})
        cf = ConstantFolder("<test>", constant_registry=reg)
        expr = ast.parse("Mode.A + (2 * 3)", mode="eval").body
        folded = cf.visit(expr)
        self.assertIsInstance(folded, ast.Constant)
        self.assertEqual(folded.value, 16)

        cmp_node = ast.parse("3 < 5", mode="eval").body
        self.assertIs(cf.visit(cmp_node).value, True)

        bool_node = ast.parse("1 and 2", mode="eval").body
        self.assertEqual(cf.visit(bool_node).value, 2)

        ifexp_node = ast.parse("10 if 1 else 20", mode="eval").body
        self.assertEqual(cf.visit(ifexp_node).value, 10)

        # fold_constants helper parity
        mod = ast.parse("x = (4 + 5) * 2\n")
        fold_constants(mod)
        self.assertIsInstance(mod.body[0].value, ast.Constant)
        self.assertEqual(mod.body[0].value.value, 18)


if __name__ == "__main__":
    unittest.main()

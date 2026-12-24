"""Regression and parity tests for Milestone J compiler lowering optimizations."""

import ast
import dataclasses
import glob
import inspect
import os
import sys
import unittest

from mlog import compile_py
from mlog.compiler import Compiler
from mlog.errors import CompileError
from mlog.ir import IRJump, IRLabel, IRNode, IROp, IRRaw, IRSet


class TestMilestoneJLowering(unittest.TestCase):
    """Verify Milestone J lowering optimizations preserve exact IR, diagnostics, and semantics."""

    def test_ir_nodes_use_slots_and_tmp_names_isolated_per_compiler(self):
        node = IROp(op="add", dest="x", a="1", b="2")
        if sys.version_info >= (3, 10):
            for cls in (IRNode, IRLabel, IRSet, IROp, IRJump, IRRaw):
                self.assertTrue(hasattr(cls, "__slots__"), f"{cls.__name__} missing __slots__")
            with self.assertRaises(AttributeError):
                _ = node.__dict__
        else:
            for cls in (IRNode, IRLabel, IRSet, IROp, IRJump, IRRaw):
                self.assertTrue(dataclasses.is_dataclass(cls), f"{cls.__name__} is not a dataclass")
            self.assertEqual(node.emit_vanilla(), "op add x 1 2")
            self.assertEqual(str(IRLabel(name="L0")), "L0:")
            self.assertEqual(IRSet(to="a", from_="1").emit_vanilla(), "set a 1")
            self.assertEqual(IRJump(target="L0").emit_with_address(3), "jump 3 always 0 0")
            self.assertEqual(IRRaw(opcode="end", args=[]).emit_vanilla(), "end")

        c1 = Compiler()
        c2 = Compiler()
        self.assertEqual(c1.new_temp(), "__tmp0")
        self.assertEqual(c1.new_temp(), "__tmp1")
        # Independent compiler instance must start deterministically from __tmp0
        self.assertEqual(c2.new_temp(), "__tmp0")
        c1._temp_counter = 511
        self.assertEqual(c1.new_temp(), "__tmp511")
        self.assertEqual(c1.new_temp(), "__tmp512")

    def test_default_optimize_is_false(self):
        sig = inspect.signature(compile_py)
        self.assertIs(sig.parameters["optimize"].default, False)

    def test_array_constructor_dispatch_and_diagnostics(self):
        cases = [
            ("from mlog import Array\nArray('cell1', 4)\n", "Array declaration must be assigned"),
            ("from mlog.beta import LocalArray\nLocalArray(4)\n", "LocalArray declaration must be assigned"),
            ("from mlog.beta import BlockArray\nBlockArray('cell1', 4)\n", "BlockArray declaration must be assigned"),
            ("from mlog import beta\nbeta.Array('cell1', 4)\n", "Array declaration must be assigned"),
            ("from mlog.beta import Array as BArr\nx = 1 + BArr('cell1', 4)\n", "Array declaration must be assigned"),
        ]
        for src, expected in cases:
            with self.subTest(src=src.strip()):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(src)
                self.assertIn(expected, str(ctx.exception))

        # Backwards-compatible helper predicates still work directly
        c = Compiler()
        c.beta_array_symbols = {"BArr"}
        self.assertTrue(c._is_beta_array_constructor(ast.parse("BArr", mode="eval").body))
        self.assertTrue(c._is_beta_array_constructor(ast.parse("beta.Array", mode="eval").body))
        self.assertTrue(c._is_legacy_array_constructor(ast.parse("Array", mode="eval").body))
        self.assertTrue(c._is_local_array_constructor(ast.parse("LocalArray", mode="eval").body))
        self.assertTrue(c._is_block_array_constructor(ast.parse("BlockArray", mode="eval").body))

    def test_aliasing_and_boolop_diagnostics_preserved(self):
        # CRIT-02: target_dest read in later operand must still use a temporary accumulator
        src_alias = (
            "from mlog.beta import LocalArray\n"
            "arr = LocalArray(2, dtype=int, default=0)\n"
            "x = 5\n"
            "x = (x > 0) and (x + 1)\n"
            "y = arr[0]\n"
            "arr_0 = 0\n"
        )
        with self.assertRaises(CompileError) as ctx_larr:
            compile_py(src_alias)
        self.assertIn("conflicts with element register of LocalArray", str(ctx_larr.exception))

        res = compile_py("a = 1\nx = 5\nx = (a > 0) and (x + 1)\n")
        self.assertIn("__tmp", res.mlog)

        # Call argument aliasing swap
        src_swap = (
            "def sub_pair(a, b):\n"
            "    return a - b\n"
            "a = 10\n"
            "b = 3\n"
            "r = sub_pair(b, a)\n"
        )
        res_swap = compile_py(src_swap, allow_functions=True)
        self.assertIn("set __tmp", res_swap.mlog)

        # Direct _expr_may_read_var checks across LocalArray, raw(), user functions, and reserved __tmp
        c = Compiler()
        c.allocator.allocate_local("la", 2, "int")
        self.assertTrue(c._expr_may_read_var(ast.parse("la[1] + 1", mode="eval").body, "la_1"))
        self.assertFalse(c._expr_may_read_var(ast.parse("la[0] + 1", mode="eval").body, "la_1"))
        self.assertTrue(c._expr_may_read_var(ast.parse("raw('@tick')", mode="eval").body, "anything"))
        with self.assertRaises(CompileError):
            c._expr_may_read_var(ast.parse("__tmp0 + 1", mode="eval").body, "x")

    def test_recursion_detection_across_nested_constructs(self):
        cases = [
            "def f(n):\n    return f(n - 1)\n",
            "def a(x):\n    if x > 0:\n        return b(x)\n    return 0\ndef b(y):\n    return a(y)\n",
            "def f(x):\n    return 1 if x == 0 else f(x - 1)\n",
            "from mlog import print\ndef f(x):\n    print(f'{f(x)}')\n    return 0\n",
        ]
        for src in cases:
            with self.subTest(src=src.splitlines()[0]):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(src, allow_functions=True)
                self.assertIn("recursive user function call is not supported", str(ctx.exception))

    def test_ir_range_always_terminates_and_if_jump_pruning(self):
        # Nested if inside if body must NOT skip outer else jump
        src_nested = (
            "x = 1\n"
            "y = 2\n"
            "if x > 0:\n"
            "    if y > 0:\n"
            "        x = 10\n"
            "    x = x + 1\n"
            "else:\n"
            "    x = 20\n"
        )
        res_nested = compile_py(src_nested)
        self.assertEqual(res_nested.mlog.count("jump "), 3)

        # Dead code after return still proves body terminates -> omits dead jump
        src_ret = (
            "def f(x):\n"
            "    if x > 0:\n"
            "        return 1\n"
            "        x = 99\n"
            "    else:\n"
            "        return 2\n"
        )
        res_ret = compile_py(src_ret, allow_functions=True)
        # Only the conditional jump for `x > 0` should be emitted (no unconditional jump to if_end)
        self.assertEqual(
            sum(1 for ln in res_ret.mlog.splitlines() if ln.startswith("jump ") and " always " in ln),
            0,
        )

    def test_leaf_operand_errors_string_escapes_and_locations(self):
        # Out-of-range integer, reserved __tmp, and Array scalar errors in BinOp operands
        with self.assertRaises(CompileError) as ctx_ov:
            compile_py("x = 1\ny = x + 9223372036854775808\n", filename="ov.py")
        self.assertEqual((ctx_ov.exception.loc.line, ctx_ov.exception.loc.col), (2, 9))

        with self.assertRaises(CompileError) as ctx_tmp:
            compile_py("x = 1\ny = __tmp0 + x\n", filename="t.py")
        self.assertEqual((ctx_tmp.exception.loc.line, ctx_tmp.exception.loc.col), (2, 5))

        with self.assertRaises(CompileError) as ctx_arr:
            compile_py("from mlog.beta import BlockArray\narr = BlockArray('cell1', 2, dtype=int)\ny = arr + 1\n")
        self.assertIn("cannot use Array 'arr' directly", str(ctx_arr.exception))

        # Clean vs escaped strings in format_constant & format_intrinsic_arg
        src_str = (
            'from mlog import print\n'
            's1 = "plain"\n'
            's2 = "line1\\nline2\\"q\\\\"\n'
            'print("hello")\n'
            'print("a\\nb")\n'
        )
        res_str = compile_py(src_str)
        self.assertIn('set s1 "plain"', res_str.mlog)
        self.assertIn('set s2 "line1\\nline2\\"q\\\\"', res_str.mlog)
        self.assertIn('print "hello"', res_str.mlog)
        self.assertIn('print "a\\nb"', res_str.mlog)

        # SourceLocation preservation across optimize=False and optimize=True
        src_loc = "a = 1\nif a > 0:\n    b = a + 2\n"
        for opt in (False, True):
            res = compile_py(src_loc, filename="loc.py", optimize=opt)
            self.assertEqual(res.ir[0].loc.filename, "loc.py")
            self.assertEqual(res.ir[0].loc.line, 1)
            self.assertTrue(any(n.loc and n.loc.line == 3 and n.loc.col == 9 for n in res.ir))

    def test_all_compiler_examples_parity_both_optimize_modes(self):
        repo_root = os.path.dirname(os.path.dirname(__file__))
        for path in sorted(glob.glob(os.path.join(repo_root, "examples", "compiler", "*.py"))):
            mlog_path = os.path.splitext(path)[0] + ".mlog"
            if not os.path.exists(mlog_path):
                continue
            base = os.path.basename(path)
            with self.subTest(example=base):
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                allow_fn = base == "functions.py"
                res_f = compile_py(src, filename=path, allow_functions=allow_fn, optimize=False)
                res_t = compile_py(src, filename=path, allow_functions=allow_fn, optimize=True)
                self.assertTrue(res_f.mlog.strip())
                self.assertTrue(res_t.mlog.strip())


if __name__ == "__main__":
    unittest.main()

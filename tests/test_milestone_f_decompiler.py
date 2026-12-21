"""Regression tests for Milestone F1: Nested continue reconstruction & return folding."""

import ast
import unittest

from mlog import compile_py
from mlog.decompiler import (
    AssignNode,
    BinaryExpr,
    CallExpr,
    ConstantExpr,
    FunctionDef,
    FunctionProgram,
    IfNode,
    ReturnNode,
    UnstructuredNode,
    WhileNode,
    decompile,
    decompile_program,
    decompile_with_source_map,
)
from mlog.decompiler.function_analyzer import FunctionAnalyzer
from mlog.decompiler.parser import parse_mlog


def _get_func_def(py_code: str, name: str) -> ast.FunctionDef:
    tree = ast.parse(py_code)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"Function {name!r} not found in:\n{py_code}")


def _walk_nodes(node: ast.AST, cls):
    return [n for n in ast.walk(node) if isinstance(n, cls)]


class TestF1NestedContinueReconstruction(unittest.TestCase):
    """F1.1 / F1.2: Safe nested continue reconstruction for range-based loops."""

    def _assert_structured_and_recompilable(self, src: str, *, allow_functions: bool = True):
        results = {}
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=allow_functions, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(
                    prog.is_fully_structured,
                    f"Expected structured output (optimize={opt}), got reasons={prog.unstructured_reasons}\n{prog.to_python()}",
                )
                py, smap = decompile_with_source_map(mlog)
                self.assertNotIn("UNSTRUCTURED REGION", py)
                self.assertNotIn("jump(", py)
                tree = ast.parse(py)
                total = len(parse_mlog(mlog))
                self.assertEqual(smap.missing_addresses(total, include_coarse=True), [])
                compile_py(py, allow_functions=allow_functions, validate=True)
                results[opt] = (mlog, prog, py, tree)
        return results

    def test_nested_continue_two_and_three_levels(self):
        src_2lvl = (
            "s = 0\n"
            "for i in range(6):\n"
            "    if i > 0:\n"
            "        s += 1\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s += 10\n"
            "    s += i\n"
        )
        res2 = self._assert_structured_and_recompilable(src_2lvl, allow_functions=False)
        for opt in (False, True):
            _, _, _, tree = res2[opt]
            whiles = _walk_nodes(tree, ast.While)
            self.assertEqual(len(whiles), 1)
            continues = _walk_nodes(whiles[0], ast.Continue)
            self.assertEqual(len(continues), 1)
            # Bottom-tested while True must guard continue with exit break check
            breaks = _walk_nodes(whiles[0], ast.Break)
            self.assertGreaterEqual(len(breaks), 2)

        src_3lvl = (
            "s = 0\n"
            "for i in range(8):\n"
            "    if i > 0:\n"
            "        s += 1\n"
            "        if i % 2 == 0:\n"
            "            s += 2\n"
            "            if i == 4:\n"
            "                continue\n"
            "            s += 3\n"
            "    s += i\n"
        )
        res3 = self._assert_structured_and_recompilable(src_3lvl, allow_functions=False)
        for opt in (False, True):
            _, _, _, tree = res3[opt]
            continues = _walk_nodes(tree, ast.Continue)
            self.assertEqual(len(continues), 1)

    def test_trailing_nested_continue_and_and_short_circuit(self):
        src_trailing = (
            "s = 0\n"
            "for i in range(6):\n"
            "    if i > 0:\n"
            "        s += 1\n"
            "        if i == 2:\n"
            "            continue\n"
            "    s += i\n"
        )
        self._assert_structured_and_recompilable(src_trailing, allow_functions=False)

        src_and = (
            "s = 0\n"
            "for i in range(6):\n"
            "    if i > 0:\n"
            "        s += 1\n"
            "        if i == 2 and s > 0:\n"
            "            continue\n"
            "    s += i\n"
        )
        self._assert_structured_and_recompilable(src_and, allow_functions=False)

    def test_positive_and_negative_range_steps_top_and_function(self):
        src = (
            "def pos_step(a, b):\n"
            "    s = 0\n"
            "    for i in range(a, b, 2):\n"
            "        if i > 2:\n"
            "            s += 1\n"
            "            if i == 5:\n"
            "                continue\n"
            "            s += 10\n"
            "        s += i\n"
            "    return s\n"
            "def neg_step(a, b):\n"
            "    t = 0\n"
            "    for j in range(a, b, -3):\n"
            "        if j < 9:\n"
            "            t += 1\n"
            "            if j == 4:\n"
            "                continue\n"
            "            t += 10\n"
            "        t += j\n"
            "    return t\n"
            "r1 = pos_step(1, 10)\n"
            "r2 = neg_step(10, 0)\n"
        )
        res = self._assert_structured_and_recompilable(src)
        for opt in (False, True):
            _, _, py, _ = res[opt]
            fn1 = _get_func_def(py, "pos_step")
            fn2 = _get_func_def(py, "neg_step")
            self.assertEqual(len(_walk_nodes(fn1, ast.Continue)), 1)
            self.assertEqual(len(_walk_nodes(fn2, ast.Continue)), 1)
            self.assertEqual(len(_walk_nodes(fn1, ast.Return)), 1)
            self.assertEqual(len(_walk_nodes(fn2, ast.Return)), 1)

    def test_multi_nested_if_else_and_continue_break_combinations(self):
        src_branches = (
            "s = 0\n"
            "for i in range(8):\n"
            "    if i % 2 == 0:\n"
            "        if i == 4:\n"
            "            continue\n"
            "        s += i\n"
            "    else:\n"
            "        if i == 5:\n"
            "            continue\n"
            "        s += i * 2\n"
        )
        res_b = self._assert_structured_and_recompilable(src_branches, allow_functions=False)
        for opt in (False, True):
            _, _, _, tree = res_b[opt]
            ifs = _walk_nodes(tree, ast.If)
            self.assertGreaterEqual(len(ifs), 2)
            self.assertEqual(len(_walk_nodes(tree, ast.Continue)), 1)

        src_combo = (
            "s = 0\n"
            "for i in range(10):\n"
            "    if i > 1:\n"
            "        if i == 3:\n"
            "            continue\n"
            "        if i == 7:\n"
            "            break\n"
            "    s += i\n"
        )
        res_c = self._assert_structured_and_recompilable(src_combo, allow_functions=False)
        for opt in (False, True):
            _, _, _, tree = res_c[opt]
            self.assertGreaterEqual(len(_walk_nodes(tree, ast.Continue)), 1)
            self.assertGreaterEqual(len(_walk_nodes(tree, ast.Break)), 2)

    def test_nested_loops_independent_continue_targets(self):
        src = (
            "total = 0\n"
            "for i in range(4):\n"
            "    if i == 1:\n"
            "        total += 1\n"
            "        if total >= 0:\n"
            "            continue\n"
            "        total += 100\n"
            "    for j in range(4):\n"
            "        if j == 2:\n"
            "            total += 2\n"
            "            if i >= 0:\n"
            "                continue\n"
            "            total += 200\n"
            "        total += i + j\n"
        )
        res = self._assert_structured_and_recompilable(src, allow_functions=False)
        for opt in (False, True):
            _, _, _, tree = res[opt]
            whiles = _walk_nodes(tree, ast.While)
            self.assertEqual(len(whiles), 2)
            self.assertEqual(len(_walk_nodes(whiles[0], ast.Continue)), 2)
            self.assertEqual(len(_walk_nodes(whiles[1], ast.Continue)), 1)

    def test_loop_variable_reassignment_before_continue(self):
        src = (
            "def fn(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        if i > 0:\n"
            "            if i == 2:\n"
            "                i = 4\n"
            "                continue\n"
            "            s += 10\n"
            "        s += i\n"
            "    return s\n"
            "out = fn(8)\n"
        )
        res = self._assert_structured_and_recompilable(src)
        for opt in (False, True):
            _, _, py, _ = res[opt]
            fn = _get_func_def(py, "fn")
            continues = _walk_nodes(fn, ast.Continue)
            self.assertEqual(len(continues), 1)
            # Inside the continue branch, `i = 4` must precede `i = i + 1` before `continue`
            self.assertIn("i = 4", py)

    def test_function_calls_in_loop_condition_and_body_with_nested_continue(self):
        src = (
            "def step_score(x):\n"
            "    return x * 2 + 1\n"
            "def run_body(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        v = step_score(i)\n"
            "        if v > 3:\n"
            "            s += 1\n"
            "            if i == 2:\n"
            "                continue\n"
            "            s += 10\n"
            "        s += v\n"
            "    return s\n"
            "def run_cond(n):\n"
            "    i = 0\n"
            "    s = 0\n"
            "    while step_score(i) < n:\n"
            "        i += 1\n"
            "        if i > 1:\n"
            "            if i == 3:\n"
            "                continue\n"
            "            s += 10\n"
            "        s += i\n"
            "    return s\n"
            "a = run_body(5)\n"
            "b = run_cond(12)\n"
        )
        res = self._assert_structured_and_recompilable(src)
        for opt in (False, True):
            _, _, py, _ = res[opt]
            self.assertEqual(len(_walk_nodes(_get_func_def(py, "run_body"), ast.Continue)), 1)
            self.assertEqual(len(_walk_nodes(_get_func_def(py, "run_cond"), ast.Continue)), 1)

    def test_unsafe_fallbacks_preserve_semantics_and_source_map(self):
        """Unsafe multi-level outer epilogue jumps and dynamic-step continue keep valid fallback."""
        # 1. Dynamic-step for loop with nested continue: multi-latch -> valid fallback
        src_dyn = (
            "def f(a, b, step):\n"
            "    s = 0\n"
            "    for i in range(a, b, step):\n"
            "        if i > 0:\n"
            "            s += 1\n"
            "            if i == 2:\n"
            "                continue\n"
            "            s += 10\n"
            "        s += i\n"
            "    return s\n"
            "out = f(0, 6, 1)\n"
        )
        for opt in (False, True):
            with self.subTest(case="dynamic_step", optimize=opt):
                mlog = compile_py(src_dyn, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertFalse(prog.is_fully_structured)
                py, smap = decompile_with_source_map(mlog)
                ast.parse(py)
                self.assertEqual(smap.missing_addresses(len(parse_mlog(mlog)), include_coarse=True), [])
                compile_py(py, allow_functions=True, validate=True)

        # 2. Multi-level jump from inner loop directly to outer loop's epilogue
        #    (skipping outer statement `op add s s 10` at address 8 -> not an inner break!)
        mlog_multilevel = (
            "set i 0\n"
            "set s 0\n"
            "set j 0\n"
            "jump 6 notEqual j 1\n"
            "jump 9 always 0 0\n"
            "op add s s 1\n"
            "op add j j 1\n"
            "jump 3 lessThan j 3\n"
            "op add s s 10\n"
            "op add i i 1\n"
            "jump 2 lessThan i 3\n"
        )
        prog = decompile_program(mlog_multilevel)
        self.assertFalse(prog.is_fully_structured)
        py, smap = decompile_with_source_map(mlog_multilevel)
        ast.parse(py)
        self.assertIn("Multi-level jump to outer loop", py)
        self.assertEqual(smap.missing_addresses(len(parse_mlog(mlog_multilevel)), include_coarse=True), [])
        compile_py(py, allow_functions=False, validate=True)


class TestF1ReturnExpressionSimplification(unittest.TestCase):
    """F1.3: Safe folding of `__retval_<fn> = expr; return` into `return expr`."""

    def test_return_expressions_fold_cleanly_in_both_opt_modes(self):
        src = (
            "from mlog import read, sensor, op\n"
            "def add2(a, b):\n"
            "    return a + b\n"
            "def early(x):\n"
            "    if x < 0:\n"
            "        return -x\n"
            "    if x == 0:\n"
            "        return 100\n"
            "    return x * 3 + 1\n"
            "def side_effects(idx):\n"
            "    if idx < 0:\n"
            "        return op('rand', 10)\n"
            "    if idx == 0:\n"
            "        return sensor('reactor1', '@heat')\n"
            "    return read('cell1', idx)\n"
            "def with_temp(x):\n"
            "    return add2(x, 1) + 2\n"
            "def direct_call(x):\n"
            "    return add2(x, 5)\n"
            "r = add2(1, 2) + early(-3) + side_effects(1) + with_temp(4) + direct_call(6)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py, smap = decompile_with_source_map(mlog)
                ast.parse(py)
                self.assertEqual(smap.missing_addresses(len(parse_mlog(mlog)), include_coarse=True), [])

                for fn_name, expected_rets in (
                    ("add2", 1),
                    ("early", 3),
                    ("side_effects", 3),
                    ("with_temp", 1),
                    ("direct_call", 1),
                ):
                    fn_ast = _get_func_def(py, fn_name)
                    rets = _walk_nodes(fn_ast, ast.Return)
                    self.assertEqual(len(rets), expected_rets, f"{fn_name} in:\n{py}")
                    for r in rets:
                        self.assertIsNotNone(r.value, f"Empty return in {fn_name}:\n{py}")

                # In optimize=False, temporary for add2(x, 1) must be preserved before return
                if not opt:
                    self.assertNotIn("__retval_add2", py)
                    self.assertNotIn("__retval_early", py)
                    self.assertNotIn("__retval_side_effects", py)
                    self.assertNotIn("__retval_with_temp", py)
                    self.assertNotIn("__retval_direct_call", py)

                compile_py(py, allow_functions=True, validate=True)

    def test_unused_caller_return_still_detected_and_folded(self):
        src = (
            "from mlog import write\n"
            "def compute(a, b):\n"
            "    write(a, 'cell1', 0)\n"
            "    return a + b\n"
            "compute(3, 4)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                py = decompile(mlog)
                fn_ast = _get_func_def(py, "compute")
                rets = _walk_nodes(fn_ast, ast.Return)
                self.assertEqual(len(rets), 1)
                self.assertIsInstance(rets[0].value, ast.BinOp)
                self.assertNotIn("__retval_compute", py)
                compile_py(py, allow_functions=True, validate=True)

    def test_non_adjacent_or_other_retval_assignment_not_removed(self):
        """Assignments to __retval used elsewhere or targeting a different function stay intact."""
        # Non-adjacent default assignment before conditional branch + bare return
        nodes = [
            AssignNode(target="__retval_f", value=ConstantExpr(0), source_addresses=[1]),
            IfNode(
                condition_str="x > 0",
                condition_expr=BinaryExpr(">", ast.Name(id="x", ctx=ast.Load()), ConstantExpr(0)),  # type: ignore[arg-type]
                then_body=[
                    AssignNode(target="__retval_f", value=ConstantExpr(42), source_addresses=[3]),
                    ReturnNode(value=None, source_addresses=[4]),
                ],
                else_body=[],
                source_addresses=[2],
            ),
            ReturnNode(value=None, source_addresses=[5]),
        ]
        folded = FunctionAnalyzer._fold_retval_returns(nodes, "__retval_f")
        # Top-level default assignment must NOT be removed
        self.assertIsInstance(folded[0], AssignNode)
        self.assertEqual(folded[0].target, "__retval_f")
        self.assertIsInstance(folded[2], ReturnNode)
        self.assertIsNone(folded[2].value)
        # Adjacent branch assignment folds cleanly into return 42
        inner_then = folded[1].then_body
        self.assertEqual(len(inner_then), 1)
        self.assertIsInstance(inner_then[0], ReturnNode)
        self.assertEqual(inner_then[0].value, ConstantExpr(42))
        self.assertEqual(inner_then[0].source_addresses, [3, 4])

        # Assignment to a DIFFERENT function's retval must NOT fold into f's return
        other_nodes = [
            AssignNode(target="__retval_other", value=ConstantExpr(7), source_addresses=[1]),
            ReturnNode(value=None, source_addresses=[2]),
        ]
        not_folded = FunctionAnalyzer._fold_retval_returns(other_nodes, "__retval_f")
        self.assertEqual(len(not_folded), 2)
        self.assertIsInstance(not_folded[0], AssignNode)
        self.assertIsInstance(not_folded[1], ReturnNode)
        self.assertIsNone(not_folded[1].value)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for Milestone E1: Function loop structuring & shared CFG analysis."""

import ast
import unittest

from mlog import compile_py
from mlog.decompiler import (
    BreakNode,
    ContinueNode,
    IfNode,
    UnstructuredNode,
    WhileNode,
    decompile,
    decompile_program,
    decompile_with_source_map,
)
from mlog.decompiler.cfg import build_region_cfg
from mlog.decompiler.parser import parse_mlog


def _get_func_def(py_code: str, name: str) -> ast.FunctionDef:
    tree = ast.parse(py_code)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"Function {name!r} not found in:\n{py_code}")


def _walk_while_nodes(node: ast.AST) -> list[ast.While]:
    return [n for n in ast.walk(node) if isinstance(n, ast.While)]


class TestE1FunctionLoopStructuring(unittest.TestCase):
    """E1.1 / E1.2: Verify function-level loop reconstruction via shared CFGStructurer."""

    def test_e11_range_loop_inside_function_fuses_rotated_guard(self):
        """Issue 1: range(n) inside a function must emit `while i < n:`, not `if i < n: while True:`."""
        src = (
            "def sum_range(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        s += i\n"
            "    return s\n"
            "res = sum_range(5)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()

                fn_ast = _get_func_def(py, "sum_range")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                # No redundant outer `if i < n:` wrapping `while True:`
                top_ifs = [s for s in fn_ast.body if isinstance(s, ast.If)]
                self.assertEqual(top_ifs, [])
                compile_py(py, allow_functions=True, validate=True)

    def test_e11_leading_continue_inside_function_while_true_and_for(self):
        """Issue 2: leading `if cond: continue` must not be mistaken for the loop exit condition."""
        src_while_true = (
            "def wait_skip(n):\n"
            "    i = 0\n"
            "    s = 0\n"
            "    while True:\n"
            "        if i < 2:\n"
            "            i += 1\n"
            "            continue\n"
            "        if i >= n:\n"
            "            break\n"
            "        s += i\n"
            "        i += 1\n"
            "    return s\n"
            "res = wait_skip(5)\n"
        )
        src_for = (
            "def sum_skip(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s += i\n"
            "    return s\n"
            "res = sum_skip(5)\n"
        )
        for opt in (False, True):
            with self.subTest(case="while_true", optimize=opt):
                mlog = compile_py(src_while_true, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                self.assertNotIn("UNSTRUCTURED REGION", py)
                fn_ast = _get_func_def(py, "wait_skip")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Constant)
                self.assertIs(whiles[0].test.value, True)
                self.assertTrue(any(isinstance(n, ast.Continue) for n in ast.walk(whiles[0])))
                self.assertTrue(any(isinstance(n, ast.Break) for n in ast.walk(whiles[0])))
                compile_py(py, allow_functions=True, validate=True)

            with self.subTest(case="for_range", optimize=opt):
                mlog = compile_py(src_for, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                self.assertNotIn("UNSTRUCTURED REGION", py)
                self.assertNotIn("jump(", py)
                fn_ast = _get_func_def(py, "sum_skip")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                compile_py(py, allow_functions=True, validate=True)

    def test_range_start_stop_step_and_while_loops(self):
        """Verify range(start, stop, step) and explicit while loops inside functions."""
        src = (
            "def sum_step(a, b):\n"
            "    s = 0\n"
            "    for i in range(a, b, 2):\n"
            "        s += i\n"
            "    return s\n"
            "def countdown(k):\n"
            "    acc = 0\n"
            "    for j in range(10, 0, -3):\n"
            "        if j == 4:\n"
            "            continue\n"
            "        acc += j\n"
            "    while k > 0:\n"
            "        acc += k\n"
            "        k -= 1\n"
            "    return acc\n"
            "r1 = sum_step(1, 9)\n"
            "r2 = countdown(3)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                fn1 = _get_func_def(py, "sum_step")
                fn2 = _get_func_def(py, "countdown")
                self.assertEqual(len(_walk_while_nodes(fn1)), 1)
                self.assertIsInstance(_walk_while_nodes(fn1)[0].test, ast.Compare)
                self.assertEqual(len(_walk_while_nodes(fn2)), 2)
                compile_py(py, allow_functions=True, validate=True)

    def test_leading_and_trailing_continue_in_while_loop(self):
        """Verify both leading and trailing continue inside function while loops."""
        src = (
            "def process(n):\n"
            "    i = 0\n"
            "    s = 0\n"
            "    while i < n:\n"
            "        i += 1\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s += i\n"
            "        if i == 4:\n"
            "            continue\n"
            "    return s\n"
            "res = process(6)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                fn_ast = _get_func_def(py, "process")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                self.assertTrue(any(isinstance(n, ast.Continue) for n in ast.walk(whiles[0])))
                compile_py(py, allow_functions=True, validate=True)

    def test_break_inside_nested_conditionals_and_multiple_exits(self):
        """Verify break inside nested if/else and multiple conditional exits inside function loops."""
        src = (
            "def multi_exit(n):\n"
            "    i = 0\n"
            "    s = 0\n"
            "    while i < n:\n"
            "        if s > 15:\n"
            "            break\n"
            "        if i % 2 == 0:\n"
            "            if i == 8:\n"
            "                break\n"
            "            s += i * 2\n"
            "        else:\n"
            "            if i == 5:\n"
            "                break\n"
            "            s += i\n"
            "        i += 1\n"
            "    return s\n"
            "res = multi_exit(12)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                fn_ast = _get_func_def(py, "multi_exit")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                breaks = [n for n in ast.walk(whiles[0]) if isinstance(n, ast.Break)]
                self.assertGreaterEqual(len(breaks), 3)
                compile_py(py, allow_functions=True, validate=True)

    def test_nested_loops_and_calls_inside_function_loops(self):
        """Verify nested loops and function calls inside loop bodies."""
        src = (
            "def score(v):\n"
            "    return v * 2 + 1\n"
            "def matrix_sum(n, m):\n"
            "    total = 0\n"
            "    for i in range(n):\n"
            "        for j in range(m):\n"
            "            if j == 1:\n"
            "                continue\n"
            "            val = score(i + j)\n"
            "            if val > 9:\n"
            "                break\n"
            "            total += val\n"
            "    return total\n"
            "out = matrix_sum(4, 4)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                fn_ast = _get_func_def(py, "matrix_sum")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 2)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                self.assertIsInstance(whiles[1].test, ast.Compare)
                calls = [
                    n for n in ast.walk(whiles[1])
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "score"
                ]
                self.assertEqual(len(calls), 1)
                compile_py(py, allow_functions=True, validate=True)

    def test_early_returns_inside_function_loops(self):
        """Verify early returns inside for/while loops and nested if/else within functions."""
        src = (
            "def search(n, target):\n"
            "    for i in range(n):\n"
            "        if i == target:\n"
            "            if i % 2 == 0:\n"
            "                return i * 10\n"
            "            return i * 5\n"
            "    return -1\n"
            "ans = search(8, 3)\n"
        )
        for opt in (False, True):
            with self.subTest(optimize=opt):
                mlog = compile_py(src, allow_functions=True, optimize=opt).mlog
                prog = decompile_program(mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                fn_ast = _get_func_def(py, "search")
                whiles = _walk_while_nodes(fn_ast)
                self.assertEqual(len(whiles), 1)
                self.assertIsInstance(whiles[0].test, ast.Compare)
                returns = [n for n in ast.walk(fn_ast) if isinstance(n, ast.Return)]
                self.assertEqual(len(returns), 3)
                compile_py(py, allow_functions=True, validate=True)

    def test_equivalent_top_level_and_function_level_loop_structure(self):
        """Equivalent top-level and function-level loops must recover matching loop structure."""
        src_top = (
            "n = 6\n"
            "s = 0\n"
            "for i in range(n):\n"
            "    if i == 2:\n"
            "        continue\n"
            "    if i == 5:\n"
            "        break\n"
            "    s += i\n"
        )
        src_fn = (
            "def compute(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        if i == 5:\n"
            "            break\n"
            "        s += i\n"
            "    return s\n"
            "res = compute(6)\n"
        )
        py_top = decompile(compile_py(src_top, allow_functions=True).mlog)
        py_fn = decompile(compile_py(src_fn, allow_functions=True).mlog)

        top_whiles = _walk_while_nodes(ast.parse(py_top))
        fn_whiles = _walk_while_nodes(_get_func_def(py_fn, "compute"))
        self.assertEqual(len(top_whiles), 1)
        self.assertEqual(len(fn_whiles), 1)
        self.assertEqual(ast.dump(top_whiles[0]), ast.dump(fn_whiles[0]))

    def test_function_irreducible_loop_falls_back_to_unstructured_safely(self):
        """Irreducible CFG inside a function must fall back to UnstructuredNode without guessing."""
        mlog = (
            "jump 7 always 0 0\n"
            "jump 4 equal mode 1\n"
            "op add a a 1\n"
            "jump 5 always 0 0\n"
            "op add b b 1\n"
            "jump 2 lessThan a 10\n"
            "set @counter __ret_irr\n"
            "set mode 1\n"
            "set __ret_irr 10\n"
            "jump 1 always 0 0\n"
        )
        prog = decompile_program(mlog)
        self.assertFalse(prog.is_fully_structured)
        py, smap = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertIn("# [UNSTRUCTURED REGION]", py)
        self.assertEqual(smap.missing_addresses(len(parse_mlog(mlog))), [])
        compile_py(py, allow_functions=True, validate=True)

    def test_source_map_covers_all_instructions_with_function_loops(self):
        """SourceMap must preserve full address provenance for function-bearing loop programs."""
        src = (
            "def f(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s += i\n"
            "    return s\n"
            "out = f(5)\n"
        )
        mlog = compile_py(src, allow_functions=True).mlog
        total = len(parse_mlog(mlog))
        py, smap = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(smap.missing_addresses(total, include_coarse=True), [])
        self.assertEqual(smap.missing_addresses(total, include_coarse=False), [0])

    def test_build_region_cfg_isolates_function_and_global_regions(self):
        """Direct unit check on shared build_region_cfg primitive."""
        src = (
            "def f(n):\n"
            "    s = 0\n"
            "    for i in range(n):\n"
            "        s += i\n"
            "    return s\n"
            "out = f(4)\n"
        )
        mlog = compile_py(src, allow_functions=True).mlog
        instrs = parse_mlog(mlog)
        ret_addr = next(i.address for i in instrs if i.opcode == "set" and i.args[0] == "@counter")
        fn_cfg = build_region_cfg(instrs, entry_address=1, stop_address=ret_addr + 1, terminal_addresses={ret_addr})
        self.assertTrue(all(1 <= b.start_address and b.end_address <= ret_addr for b in fn_cfg.blocks))
        self.assertTrue(any(e.is_back_edge for e in fn_cfg.edges))


if __name__ == "__main__":
    unittest.main()

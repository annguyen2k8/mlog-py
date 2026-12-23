"""Regression tests for Milestone L (lexical-scope content shadowing & AST traversal)."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler.content_resolver import is_content_shadowed
from mlog.decompiler.dsl_symbols import (
    _DSLSymbolASTVisitor,
    collect_used_dsl_symbols,
    extract_dsl_symbols_from_ast,
    get_required_dsl_imports,
)
from mlog.decompiler.expression import BinaryExpr, CallExpr, ConstantExpr, VariableExpr
from mlog.decompiler.function_ir import CallNode, FunctionDef, FunctionProgram, ReturnNode
from mlog.decompiler.parser import parse_mlog
from mlog.decompiler.structured_ir import (
    AssignNode,
    ExprStmtNode,
    InstructionNode,
    StructuredProgram,
    UnstructuredNode,
)


class TestMilestoneLContentShadowingScope(unittest.TestCase):
    """Verify scope-aware is_content_shadowed() and content_aware rendering."""

    def _assert_roundtrip_and_parity(self, mlog_text: str, *, content_aware: bool = True):
        for debug in (False, True):
            with self.subTest(debug=debug, content_aware=content_aware):
                py = decompile(mlog_text, content_aware=content_aware, debug=debug)
                sm_py, sm = decompile_with_source_map(
                    mlog_text, content_aware=content_aware, debug=debug
                )
                self.assertEqual(py, sm_py)
                ast.parse(sm_py)
                compile(sm_py, "<milestone_l>", "exec")
                rt = compile_py(sm_py, allow_functions=True, optimize=False, validate=True)
                self.assertTrue(rt.mlog.strip())
                n_instrs = len([ln for ln in mlog_text.strip().splitlines() if ln.strip()])
                self.assertEqual(sm.missing_addresses(n_instrs, include_coarse=True), [])
        return decompile_with_source_map(mlog_text, content_aware=content_aware, debug=False)

    def test_param_content_in_one_function_does_not_suppress_sibling_or_module(self):
        src = (
            "from mlog import content, sensor\n"
            "def f(content):\n"
            "    return content + 1\n"
            "def g():\n"
            '    return sensor("vault1", content.items.copper)\n'
            "y = f(5)\n"
            "z = g()\n"
            'm = sensor("core1", content.items.lead)\n'
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        py, _ = self._assert_roundtrip_and_parity(mlog_out, content_aware=True)
        header = py.splitlines()[0]
        self.assertEqual(header, "from mlog import content, sensor")
        self.assertIn("content.items.copper", py)
        self.assertIn("content.items.lead", py)
        self.assertNotIn('raw("@copper")', py)
        self.assertNotIn('raw("@lead")', py)

    def test_param_content_disables_content_aware_inside_that_function_only(self):
        # f has param `content` AND accesses @copper; g does NOT shadow `content`.
        mlog_text = (
            "jump 6 always 0 0\n"
            "sensor __tmp0 vault1 @copper\n"
            "op add __retval_f content __tmp0\n"
            "set @counter __ret_f\n"
            "sensor __retval_g vault1 @silicon\n"
            "set @counter __ret_g\n"
            "set content 5\n"
            "set __ret_f 9\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
            "set __ret_g 12\n"
            "jump 4 always 0 0\n"
            "set z __retval_g\n"
            "sensor m core1 @lead\n"
        )
        py, _ = self._assert_roundtrip_and_parity(mlog_text, content_aware=True)
        header = py.splitlines()[0]
        self.assertEqual(header, "from mlog import content, raw, sensor")
        # Inside f(content), must NOT emit content.items.copper
        fn_f = py.split("def f(content):")[1].split("def g():")[0]
        self.assertIn('raw("@copper")', fn_f)
        self.assertNotIn("content.items.copper", fn_f)
        # Inside g() and module scope, MUST emit content.*
        fn_g = py.split("def g():")[1].split("\ny =")[0]
        self.assertIn("content.items.silicon", fn_g)
        self.assertIn("content.items.lead", py)

    def test_local_content_assignment_in_function_does_not_suppress_module(self):
        mlog_text = (
            "jump 5 always 0 0\n"
            "set content 5\n"
            "sensor __tmp0 vault1 @copper\n"
            "op add __retval_f content __tmp0\n"
            "set @counter __ret_f\n"
            "set __ret_f 7\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
            "sensor m core1 @lead\n"
        )
        py, _ = self._assert_roundtrip_and_parity(mlog_text, content_aware=True)
        header = py.splitlines()[0]
        self.assertEqual(header, "from mlog import content, raw, sensor")
        fn_f = py.split("def f():")[1].split("\ny =")[0]
        self.assertIn('raw("@copper")', fn_f)
        self.assertNotIn("content.items.copper", fn_f)
        self.assertIn("content.items.lead", py)

    def test_module_level_content_shadowing_propagates_to_functions(self):
        # Module-level `content = 42` shadows `mlog.content` inside `g()` as well (Python LEGB)
        prog = FunctionProgram(
            functions=[
                FunctionDef(
                    name="g",
                    parameters=[],
                    body=[ReturnNode(CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@copper")]))],
                )
            ],
            global_statements=[
                AssignNode("content", ConstantExpr(42)),
                AssignNode("z", CallNode("g", [])),
            ],
        )
        self.assertTrue(is_content_shadowed(prog))
        py = prog.to_python(content_aware=True)
        self.assertNotIn("content.items.copper", py)
        self.assertIn('raw("@copper")', py)
        self.assertNotIn("from mlog import content", py.splitlines()[0])

    def test_module_level_def_content_shadows_program(self):
        src = (
            "from mlog import sensor, Items\n"
            "def content(x):\n"
            "    return x + 1\n"
            "y = content(5)\n"
            "c = sensor('vault1', Items.copper)\n"
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        py, _ = self._assert_roundtrip_and_parity(mlog_out, content_aware=True)
        header = py.splitlines()[0]
        self.assertIn("from mlog import raw, sensor", header)
        self.assertNotIn("content", header)
        self.assertNotIn("content.items.copper", py)

    def test_is_content_shadowed_ir_scopes_and_nested_functions(self):
        f_shadow = FunctionDef(
            name="f",
            parameters=["content"],
            body=[ReturnNode(CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@copper")]))],
        )
        g_clean = FunctionDef(
            name="g",
            parameters=[],
            body=[ReturnNode(CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@silicon")]))],
        )
        prog = FunctionProgram(
            functions=[f_shadow, g_clean],
            global_statements=[
                AssignNode("m", CallExpr("sensor", [ConstantExpr("core1"), ConstantExpr("@lead")])),
            ],
        )
        self.assertFalse(is_content_shadowed(prog))
        self.assertTrue(is_content_shadowed(f_shadow))
        self.assertFalse(is_content_shadowed(g_clean))

        py = prog.to_python(content_aware=True)
        self.assertEqual(py.splitlines()[0], "from mlog import content, raw, sensor")
        self.assertIn('raw("@copper")', py)
        self.assertIn("content.items.silicon", py)
        self.assertIn("content.items.lead", py)

        # Nested FunctionDef: outer clean, inner shadows -> outer stays content_aware
        nested_prog = FunctionProgram(
            functions=[
                FunctionDef(
                    name="outer",
                    parameters=[],
                    body=[
                        FunctionDef(
                            name="inner",
                            parameters=["content"],
                            body=[
                                ReturnNode(
                                    CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@copper")])
                                )
                            ],
                        ),
                        ReturnNode(
                            CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@silicon")])
                        ),
                    ],
                )
            ],
            global_statements=[],
        )
        self.assertFalse(is_content_shadowed(nested_prog))
        nested_py = nested_prog.to_python(content_aware=True)
        self.assertIn('raw("@copper")', nested_py)
        self.assertIn("content.items.silicon", nested_py)

        # Nested FunctionDef: outer shadows, inner clean -> inner inherits shadowing
        nested_outer_shadow = FunctionProgram(
            functions=[
                FunctionDef(
                    name="outer",
                    parameters=["content"],
                    body=[
                        FunctionDef(
                            name="inner",
                            parameters=[],
                            body=[
                                ReturnNode(
                                    CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@copper")])
                                )
                            ],
                        ),
                    ],
                )
            ],
            global_statements=[
                AssignNode("m", CallExpr("sensor", [ConstantExpr("core1"), ConstantExpr("@lead")])),
            ],
        )
        self.assertFalse(is_content_shadowed(nested_outer_shadow))
        nested_os_py = nested_outer_shadow.to_python(content_aware=True)
        inner_part = nested_os_py.split("def inner():")[1].split("\nm =")[0]
        self.assertIn('raw("@copper")', inner_part)
        self.assertNotIn("content.items.copper", inner_part)
        self.assertIn("content.items.lead", nested_os_py)

    def test_conservative_global_content_read_with_function_write(self):
        # If a function writes `content` and module scope reads `content` as a variable,
        # module scope must conservatively disable content_aware rather than mix MLOG var with mlog.content.
        prog = FunctionProgram(
            functions=[
                FunctionDef(
                    name="f",
                    parameters=[],
                    body=[AssignNode("content", ConstantExpr(42))],
                )
            ],
            global_statements=[
                ExprStmtNode(CallExpr("print", [VariableExpr("content")])),
                AssignNode("z", CallExpr("sensor", [ConstantExpr("vault1"), ConstantExpr("@copper")])),
            ],
        )
        self.assertTrue(is_content_shadowed(prog))
        py = prog.to_python(content_aware=True)
        self.assertNotIn("content.items.copper", py)

    def test_unstructured_and_instruction_node_content_binding(self):
        instrs = parse_mlog("set content 1\nsensor hp core1 @copper\n")
        set_content = instrs[0]
        prog_unstruct = StructuredProgram(
            body=[
                UnstructuredNode(
                    reason="test",
                    instructions=instrs,
                    defined_variables={"content", "hp"},
                )
            ],
            defined_variables={"content", "hp"},
        )
        self.assertTrue(is_content_shadowed(prog_unstruct))

        # UnstructuredNode inside a FunctionDef only shadows that FunctionDef, not module scope
        prog_fn_unstruct = FunctionProgram(
            functions=[
                FunctionDef(
                    name="f",
                    parameters=[],
                    body=[InstructionNode(instruction=set_content, defined_variables={"content"})],
                )
            ],
            global_statements=[
                AssignNode("m", CallExpr("sensor", [ConstantExpr("core1"), ConstantExpr("@lead")])),
            ],
        )
        self.assertFalse(is_content_shadowed(prog_fn_unstruct))
        py = prog_fn_unstruct.to_python(content_aware=True)
        self.assertIn("content.items.lead", py)


class TestMilestoneLLexicalScopeAST(unittest.TestCase):
    """Verify lexical-scope edge cases in _DSLSymbolASTVisitor."""

    def test_module_conditional_branch_isolation(self):
        # `raw` assigned in `if` branch must NOT shadow `raw` in mutually-exclusive `else` branch
        code_if_else = (
            "if cond:\n"
            "    raw = 1\n"
            "else:\n"
            '    x = raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_if_else), {"raw"})

        # `raw` assigned in BOTH branches shadows subsequent module reads
        code_both = (
            "if cond:\n"
            "    raw = 1\n"
            "else:\n"
            "    raw = 2\n"
            "x = raw + 1\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_both), set())

        # Conditional MLOG variable assignment in `if` without `else` followed by read must not emit bogus import
        code_cond_var = (
            "if cond != 0:\n"
            "    raw = 1\n"
            "x = raw + 1\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_cond_var), set())

    def test_module_try_except_branch_isolation(self):
        code_try = (
            "try:\n"
            "    raw = 1\n"
            "except Exception:\n"
            '    x = raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_try), {"raw"})

    def test_comprehension_named_expr_binds_enclosing_non_comp_scope(self):
        code_fn_walrus = (
            "def f():\n"
            "    vals = [raw := i for i in range(3)]\n"
            "    return raw + len(vals)\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_fn_walrus), set())

        # Walrus inside comprehension in f must NOT leak into module scope
        code_fn_walrus_mod = (
            "def f():\n"
            "    return [raw := i for i in range(3)]\n"
            't = raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_fn_walrus_mod), {"raw"})

        # Comprehension iter expression evaluated in enclosing scope; target in comp scope
        self.assertEqual(
            extract_dsl_symbols_from_ast('x = [raw + 1 for raw in raw("@time")]\n'),
            {"raw"},
        )
        self.assertEqual(
            extract_dsl_symbols_from_ast("x = [raw + 1 for raw in range(3)]\n"),
            set(),
        )
        self.assertEqual(
            extract_dsl_symbols_from_ast(
                'x = {raw: sensor for raw in range(3)}\ny = raw("@time")\n'
            ),
            {"raw", "sensor"},
        )

    def test_augassign_module_and_function_scopes(self):
        # In function scope, AugAssign makes name local
        self.assertEqual(extract_dsl_symbols_from_ast("def f():\n    raw += 1\n"), set())
        # At module level after assignment, no free symbol
        self.assertEqual(extract_dsl_symbols_from_ast("raw = 0\nraw += 1\n"), set())

    def test_nested_class_global_nonlocal_and_async_lambda(self):
        code = (
            "def outer(Items):\n"
            "    class Inner:\n"
            "        raw = 1\n"
            "        def method(self):\n"
            '            return raw("@time"), Items.copper\n'
            "    return Inner\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code), {"raw"})

        code_nonlocal = (
            "def outer():\n"
            "    raw = 1\n"
            "    def middle():\n"
            "        def inner():\n"
            "            nonlocal raw\n"
            "            raw = 2\n"
            "            return raw\n"
            "        return inner()\n"
            "    return middle()\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_nonlocal), set())

        code_global_bypass = (
            "def outer(raw):\n"
            "    def inner():\n"
            "        global raw\n"
            '        return raw("@time")\n'
            "    return inner()\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_global_bypass), {"raw"})

        code_lambda_async = (
            "async def af(x=sensor('v', Items.copper)):\n"
            "    fn = lambda raw: raw + 1\n"
            "    return fn(x)\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_lambda_async), {"Items", "sensor"})

    def test_visitor_traversal_handles_diverse_ast_nodes(self):
        sample = (
            "from mlog import print\n"
            "a = 1 + 2 * 3 - (-4)\n"
            "b = a > 0 and not (a == 5 or a != 6)\n"
            "c = (sensor('v', Items.copper) if b else raw('@time'))\n"
            "d = f'val={c:d}'\n"
            "e = [1, (2, 3), {4, 5}, {'k': Align.center}]\n"
            "f = e[0:2]\n"
            "def g(x: int = 0, *args, kw: str = 'a', **kwargs) -> int:\n"
            "    try:\n"
            "        with ctx() as content:\n"
            "            for i in range(3):\n"
            "                if i == 1:\n"
            "                    continue\n"
            "                elif i == 2:\n"
            "                    break\n"
            "                else:\n"
            "                    pass\n"
            "    except ValueError as err:\n"
            "        raise RuntimeError from err\n"
            "    finally:\n"
            "        assert True, 'ok'\n"
            "    return x\n"
        )
        tree = ast.parse(sample)
        visitor = _DSLSymbolASTVisitor()
        visitor.visit(tree)
        free = visitor.collect_free_names()
        self.assertTrue({"sensor", "Items", "raw", "Align", "ctx"}.issubset(free))
        self.assertNotIn("content", free)


if __name__ == "__main__":
    unittest.main()

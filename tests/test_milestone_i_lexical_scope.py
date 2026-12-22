"""Regression tests for Milestone I (lexical-scope-aware DSL symbols & SourceMap reuse)."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import decompile_program
from mlog.decompiler.dsl_symbols import (
    collect_used_dsl_symbols,
    extract_dsl_symbols_from_ast,
    get_required_dsl_imports,
)
from mlog.decompiler.expression import BinaryExpr, CallExpr, ConstantExpr, VariableExpr
from mlog.decompiler.function_ir import CallNode, FunctionDef, FunctionProgram, ReturnNode
from mlog.decompiler.structured_ir import AssignNode, ExprStmtNode, IfNode, WhileNode
from mlog.metadata import DSL_SYMBOLS, MLOG_EXPORTS


class TestMilestoneILexicalScopeResolution(unittest.TestCase):
    """Verify lexical-scope-aware DSL symbol resolution across AST, IR, and decompiler APIs."""

    def _assert_valid_and_recompilable(self, py_code: str) -> None:
        ast.parse(py_code)
        compile(py_code, "<milestone_i>", "exec")
        res = compile_py(py_code, allow_functions=True, validate=True)
        self.assertTrue(res.mlog.strip())

    def _assert_parity_and_sourcemap(
        self, mlog_text: str, *, content_aware: bool = False, debug: bool = False
    ):
        py = decompile(mlog_text, content_aware=content_aware, debug=debug)
        sm_py, sm = decompile_with_source_map(
            mlog_text, content_aware=content_aware, debug=debug
        )
        self.assertEqual(py, sm_py)
        self._assert_valid_and_recompilable(sm_py)
        n_instrs = len([line for line in mlog_text.strip().splitlines() if line.strip()])
        self.assertEqual(sm.missing_addresses(n_instrs, include_coarse=True), [])
        for addr in range(n_instrs):
            self.assertIsNotNone(sm.mlog_to_python(addr), f"Unmapped addr {addr}")
        return sm_py, sm

    def test_function_parameter_sharing_dsl_name_does_not_suppress_module_import(self):
        # Case A: parameter named `raw`, module-level `raw("@time")`
        src = (
            "from mlog import raw\n"
            "def f(raw):\n"
            "    return raw + 1\n"
            "y = f(5)\n"
            't = raw("@time")\n'
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        for content_aware in (False, True):
            for debug in (False, True):
                with self.subTest(case="param_raw", content_aware=content_aware, debug=debug):
                    sm_py, _ = self._assert_parity_and_sourcemap(
                        mlog_out, content_aware=content_aware, debug=debug
                    )
                    self.assertEqual(sm_py.splitlines()[0], "from mlog import raw")

        # Case B: parameter named `Items`, module-level `printchar @copper` (emits Items.copper when content_aware=False)
        mlog_items = (
            "jump 3 always 0 0\n"
            "op add __retval_f Items 1\n"
            "set @counter __ret_f\n"
            "set Items 5\n"
            "set __ret_f 6\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
            "printchar @copper\n"
        )
        sm_py0, _ = self._assert_parity_and_sourcemap(mlog_items, content_aware=False)
        self.assertEqual(sm_py0.splitlines()[0], "from mlog import Items, printchar")
        sm_py1, _ = self._assert_parity_and_sourcemap(mlog_items, content_aware=True)
        self.assertEqual(sm_py1.splitlines()[0], "from mlog import content, printchar")

    def test_ir_collection_does_not_leak_function_param_or_local_to_module(self):
        prog = FunctionProgram(
            functions=[
                FunctionDef(
                    name="f",
                    parameters=["Items", "null"],
                    body=[
                        AssignNode("sensor", ConstantExpr(1)),
                        ReturnNode(BinaryExpr("+", VariableExpr("Items"), VariableExpr("null"))),
                    ],
                )
            ],
            global_statements=[
                ExprStmtNode(CallExpr("sensor", [ConstantExpr("vault1"), VariableExpr("Items.copper")])),
                AssignNode("x", VariableExpr("null")),
            ],
        )
        self.assertEqual(collect_used_dsl_symbols(prog), {"Items", "null", "sensor"})
        self.assertEqual(
            get_required_dsl_imports(prog, rendered_body=prog.to_python()),
            {"Items", "null", "sensor"},
        )

    def test_local_variable_shadowing_inside_function(self):
        # Local `raw` inside f must not suppress module-level `raw("@time")`
        mlog_with_global = (
            "jump 5 always 0 0\n"
            "op add raw x 2\n"
            "op mul res raw 3\n"
            "set __retval_f res\n"
            "set @counter __ret_f\n"
            "set x 4\n"
            "set __ret_f 8\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
            "set t @time\n"
        )
        sm_py, _ = self._assert_parity_and_sourcemap(mlog_with_global, content_aware=False)
        self.assertEqual(sm_py.splitlines()[0], "from mlog import raw")

        # Local `raw` inside f WITHOUT module-level `raw(...)` must NOT emit import
        mlog_no_global = (
            "jump 5 always 0 0\n"
            "op add raw x 2\n"
            "op mul res raw 3\n"
            "set __retval_f res\n"
            "set @counter __ret_f\n"
            "set x 4\n"
            "set __ret_f 8\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
        )
        sm_py_none, _ = self._assert_parity_and_sourcemap(mlog_no_global, content_aware=False)
        self.assertNotIn("from mlog import", sm_py_none)

    def test_nested_function_lexical_scoping_ast_and_ir(self):
        # 1. Outer shadows `raw`, inner reads enclosing `raw` -> no import
        code_outer_shadow = (
            "def outer(raw):\n"
            "    def inner(y):\n"
            "        return raw + y\n"
            "    return inner(1)\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_outer_shadow), set())

        # 2. Inner shadows `raw`, outer calls `raw("@time")` -> imports `raw`
        code_inner_shadow = (
            "def outer():\n"
            "    def inner(raw):\n"
            "        return raw + 1\n"
            '    return inner(5) + raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_inner_shadow), {"raw"})

        # 3. Sibling shadows `sensor`, nested inner uses `sensor` & `Items` -> imports both
        code_sibling_shadow = (
            "def other(sensor, Items):\n"
            "    return sensor + Items\n"
            "def outer():\n"
            "    def inner():\n"
            '        return sensor("vault1", Items.copper)\n'
            "    return inner()\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_sibling_shadow), {"Items", "sensor"})

        # 4. Module-level `raw` assignment shadows `raw` inside nested function, even if assigned after def
        code_mod_shadow = (
            "def outer():\n"
            "    def inner():\n"
            "        return raw + 1\n"
            "    return inner()\n"
            "raw = 10\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_mod_shadow), set())

        # 5. Global declaration without assignment resolves to module scope; with assignment binds module scope
        code_global_read = (
            "def f():\n"
            "    global raw\n"
            '    return raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_global_read), {"raw"})

        code_global_write = (
            "def f():\n"
            "    global raw\n"
            "    raw = 5\n"
            "def g():\n"
            "    return raw + 1\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_global_write), set())

        # 6. Class body does NOT enclose nested function lexical scope
        code_class_non_enclosing = (
            "class C:\n"
            "    raw = 1\n"
            "    def m(self):\n"
            '        return raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(code_class_non_enclosing), {"raw"})

        # 7. Default argument evaluated in enclosing scope, before function binding
        code_default_arg = 'def raw(x=raw("@time")):\n    return x\n'
        self.assertEqual(extract_dsl_symbols_from_ast(code_default_arg), {"raw"})

        # 8. Module-level self-shadowing RHS evaluated before LHS binding
        code_self_assign = 'raw = raw("@time")\n'
        self.assertEqual(extract_dsl_symbols_from_ast(code_self_assign), {"raw"})

        # 9. Nested FunctionDef in IR
        nested_ir = FunctionProgram(
            functions=[
                FunctionDef(
                    name="outer",
                    parameters=["Items"],
                    body=[
                        FunctionDef(
                            name="inner",
                            parameters=["raw"],
                            body=[
                                ReturnNode(VariableExpr("Items.copper")),
                            ],
                        ),
                    ],
                )
            ],
            global_statements=[
                AssignNode("t", CallExpr("raw", [ConstantExpr("@time")])),
            ],
        )
        self.assertEqual(collect_used_dsl_symbols(nested_ir), {"raw"})

    def test_multiple_functions_with_different_shadowing_behavior(self):
        mlog_text = (
            # fn_a(raw): uses param `raw`
            "jump 10 always 0 0\n"
            "op add __retval_fn_a raw 1\n"
            "set @counter __ret_fn_a\n"
            # fn_b(x): uses raw("@time") and print
            "set t @time\n"
            "print t\n"
            "op add __retval_fn_b x 2\n"
            "set @counter __ret_fn_b\n"
            # fn_c(print): uses param `print`
            "op mul __retval_fn_c print 3\n"
            "set @counter __ret_fn_c\n"
            "set @counter __ret_fn_c\n"
            # global statements
            "set raw 4\n"
            "set __ret_fn_a 13\n"
            "jump 1 always 0 0\n"
            "set a __retval_fn_a\n"
            "set x 5\n"
            "set __ret_fn_b 17\n"
            "jump 3 always 0 0\n"
            "set b __retval_fn_b\n"
            "set print 6\n"
            "set __ret_fn_c 21\n"
            "jump 7 always 0 0\n"
            "set c __retval_fn_c\n"
            "printflush message1\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                sm_py, _ = self._assert_parity_and_sourcemap(
                    mlog_text, content_aware=content_aware
                )
                self.assertEqual(sm_py.splitlines()[0], "from mlog import print, printflush, raw")

    def test_nested_control_flow_shadowing_in_function_vs_module(self):
        # Nested if/while inside function shadows `raw` locally only; module still imports `raw`
        src = (
            "from mlog import raw\n"
            "def f(n):\n"
            "    acc = 0\n"
            "    i = 0\n"
            "    while i < n:\n"
            "        if i > 1:\n"
            "            raw = i * 2\n"
            "            acc += raw\n"
            "        i += 1\n"
            "    return acc\n"
            "res = f(4)\n"
            't = raw("@time")\n'
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        sm_py, _ = self._assert_parity_and_sourcemap(mlog_out, content_aware=False)
        self.assertEqual(sm_py.splitlines()[0], "from mlog import raw")

        # AST check for nested for/if inside function
        ast_code = (
            "def f(cond):\n"
            "    if cond:\n"
            "        for i in range(3):\n"
            "            if i == 1:\n"
            "                raw = i\n"
            "    return 0\n"
            't = raw("@time")\n'
        )
        self.assertEqual(extract_dsl_symbols_from_ast(ast_code), {"raw"})

        # Module-level nested if assigning `raw` before reading `raw` shadows it
        ast_mod_if = (
            "if cond:\n"
            "    raw = 1\n"
            "else:\n"
            "    raw = 2\n"
            "x = raw + 1\n"
        )
        self.assertEqual(extract_dsl_symbols_from_ast(ast_mod_if), set())

    def test_user_defined_functions_colliding_with_dsl_and_api_names(self):
        self.assertTrue(DSL_SYMBOLS.issubset(MLOG_EXPORTS))
        for fn_name in ("main", "compile_py", "sensor", "wait", "content", "null", "beta"):
            with self.subTest(fn_name=fn_name):
                mlog_out = compile_py(
                    f"def {fn_name}(x):\n    return x + 1\ny = {fn_name}(5)\n",
                    allow_functions=True,
                ).mlog
                sm_py, _ = self._assert_parity_and_sourcemap(mlog_out, content_aware=True)
                self.assertNotIn("from mlog import", sm_py)

        # User-defined `def sensor(x):` alongside `print` imports ONLY `print`, not `sensor`
        mlog_sensor_and_print = compile_py(
            "from mlog import print\n"
            "def sensor(x):\n"
            "    return x + 2\n"
            "z = sensor(5)\n"
            "print(z)\n",
            allow_functions=True,
        ).mlog
        sm_py, _ = self._assert_parity_and_sourcemap(mlog_sensor_and_print, content_aware=False)
        self.assertEqual(sm_py.splitlines()[0], "from mlog import print")

        # Decompiled MLOG function named `raw` alongside `print` imports ONLY `print`, not `raw`
        mlog_raw_fn = (
            "jump 5 always 0 0\n"
            "op add res x 2\n"
            "set __retval_raw res\n"
            "set @counter __ret_raw\n"
            "set @counter __ret_raw\n"
            "set x 5\n"
            "set __ret_raw 8\n"
            "jump 1 always 0 0\n"
            "set z __retval_raw\n"
            "print z\n"
        )
        py_raw = decompile(mlog_raw_fn)
        sm_py_raw, sm_raw = decompile_with_source_map(mlog_raw_fn)
        self.assertEqual(py_raw, sm_py_raw)
        ast.parse(sm_py_raw)
        self.assertIn("def raw(x):", sm_py_raw)
        self.assertEqual(sm_py_raw.splitlines()[0], "from mlog import print")
        self.assertEqual(sm_raw.missing_addresses(10, include_coarse=True), [])

    def test_sourcemap_single_render_preserves_empty_debug_and_unstructured(self):
        # Empty program
        sm_py_empty, sm_empty = decompile_with_source_map("")
        self.assertEqual(sm_py_empty, "pass\n")
        self.assertEqual(decompile(""), "pass\n")
        self.assertEqual(len(sm_empty.mappings), 1)
        self.assertEqual(sm_empty.mappings[0].node_type, "Pass")

        # Unstructured + raw + debug=True
        mlog_unstruct = (
            "set x 10\n"
            "jump 3 greaterThan x 5\n"
            'control config sorter1 "@copper" 0 0 0\n'
            "jump 5 always 0 0\n"
            "set y 2\n"
            "jump 2 lessThan y 10\n"
            "set z 3\n"
        )
        for content_aware in (False, True):
            for debug in (False, True):
                with self.subTest(content_aware=content_aware, debug=debug):
                    sm_py, sm = self._assert_parity_and_sourcemap(
                        mlog_unstruct, content_aware=content_aware, debug=debug
                    )
                    self.assertEqual(sm_py.splitlines()[0], "from mlog import control, jump, raw")
                    line_2 = sm.mlog_to_python(2)
                    self.assertIn("control.config", sm_py.splitlines()[line_2 - 1])
                    if debug:
                        self.assertIn("# mlog[2]", sm_py.splitlines()[line_2 - 2])


if __name__ == "__main__":
    unittest.main()

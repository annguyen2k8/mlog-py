"""Regression and SourceMap audit tests for Milestone H."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import decompile_program
from mlog.decompiler.structured_ir import (
    IfNode,
    InstructionNode,
    UnstructuredNode,
    WhileNode,
)
from mlog.metadata import DSL_SYMBOLS, MLOG_EXPORTS


def _collect_nodes(nodes):
    for node in nodes:
        yield node
        for attr in ("body", "then_body", "else_body"):
            sub = getattr(node, attr, None)
            if sub:
                yield from _collect_nodes(sub)


class TestMilestoneHSourcemapsAndImports(unittest.TestCase):
    """Verify DSL import propagation and SourceMap invariants across all emitter paths."""

    def _assert_valid_and_recompilable(self, py_code: str) -> None:
        ast.parse(py_code)
        compile(py_code, "<milestone_h>", "exec")
        res = compile_py(py_code, allow_functions=True, validate=True)
        self.assertTrue(res.mlog.strip())

    def _assert_full_sourcemap_coverage(self, mlog_text: str, sm) -> None:
        n_instrs = len([line for line in mlog_text.strip().splitlines() if line.strip()])
        summary = sm.coverage_summary(n_instrs)
        self.assertEqual(summary["address_missing"], [], f"Missing addresses: {summary}")
        for addr in range(n_instrs):
            self.assertIsNotNone(sm.mlog_to_python(addr), f"Unmapped addr {addr}")

    def test_raw_in_instruction_node_content_aware_false_and_true(self):
        cases = [
            ('control config sorter1 "@copper" 0 0 0\n', {"control", "raw"}),
            ("control color illuminator1 %ff00ff 0 0 0\n", {"control", "raw"}),
            ("control enabled switch1 1 00 0 0\n", {"control", "raw"}),
            ("set @counter 0\n", {"raw", "set"}),
        ]
        for mlog_text, expected_syms in cases:
            prog = decompile_program(mlog_text)
            self.assertTrue(any(isinstance(n, InstructionNode) for n in prog.body))
            for content_aware in (False, True):
                for debug in (False, True):
                    with self.subTest(mlog=mlog_text.strip(), content_aware=content_aware, debug=debug):
                        py = decompile(mlog_text, content_aware=content_aware, debug=debug)
                        sm_py, sm = decompile_with_source_map(
                            mlog_text, content_aware=content_aware, debug=debug
                        )
                        self.assertEqual(py, sm_py)
                        self._assert_valid_and_recompilable(sm_py)
                        self._assert_full_sourcemap_coverage(mlog_text, sm)
                        header = sm_py.splitlines()[0]
                        self.assertTrue(header.startswith("from mlog import "))
                        imported = [s.strip() for s in header.removeprefix("from mlog import ").split(",")]
                        self.assertEqual(imported, sorted(expected_syms))
                        self.assertEqual(compile_py(sm_py).mlog.strip(), mlog_text.strip())

    def test_printchar_in_instruction_node_imports_items(self):
        mlog_text = "printchar @copper\n"
        py0 = decompile(mlog_text, content_aware=False)
        sm_py0, sm0 = decompile_with_source_map(mlog_text, content_aware=False)
        self.assertEqual(py0, sm_py0)
        self.assertEqual(sm_py0.splitlines()[0], "from mlog import Items, printchar")
        self._assert_valid_and_recompilable(sm_py0)
        self._assert_full_sourcemap_coverage(mlog_text, sm0)

        py1 = decompile(mlog_text, content_aware=True)
        sm_py1, sm1 = decompile_with_source_map(mlog_text, content_aware=True)
        self.assertEqual(py1, sm_py1)
        self.assertEqual(sm_py1.splitlines()[0], "from mlog import content, printchar")
        self._assert_valid_and_recompilable(sm_py1)
        self._assert_full_sourcemap_coverage(mlog_text, sm1)

    def test_raw_in_unstructured_node_preserves_fallback_and_imports(self):
        mlog_text = (
            "set x 10\n"
            "jump 3 greaterThan x 5\n"
            'control config sorter1 "@copper" 0 0 0\n'
            "jump 5 always 0 0\n"
            "set y 2\n"
            "jump 2 lessThan y 10\n"
            "set z 3\n"
        )
        prog = decompile_program(mlog_text)
        unstructured_nodes = [n for n in _collect_nodes(prog.body) if isinstance(n, UnstructuredNode)]
        self.assertGreater(len(unstructured_nodes), 0)

        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_text, content_aware=content_aware)
                sm_py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
                self.assertEqual(py, sm_py)
                self._assert_valid_and_recompilable(sm_py)
                self._assert_full_sourcemap_coverage(mlog_text, sm)
                self.assertIn("# [UNSTRUCTURED REGION]:", sm_py)
                self.assertIn("jump(", sm_py)
                self.assertEqual(sm_py.splitlines()[0], "from mlog import control, jump, raw")
                # Addr 2 is the control instruction inside UnstructuredNode
                line_2 = sm.mlog_to_python(2)
                self.assertIsNotNone(line_2)
                self.assertEqual(sm.python_to_mlog(line_2), [2])
                self.assertIn("control.config", sm_py.splitlines()[line_2 - 1])

    def test_raw_nested_inside_if_and_while_nodes(self):
        mlog_text = (
            "set i 0\n"
            "jump 7 greaterThanEq i 5\n"
            "jump 5 equal i 2\n"
            'control config sorter1 "@copper" 0 0 0\n'
            "jump 6 always 0 0\n"
            "control color illuminator1 %ff00ff 0 0 0\n"
            "op add i i 1\n"
            "jump 1 always 0 0\n"
            "end\n"
        )
        prog = decompile_program(mlog_text)
        all_nodes = list(_collect_nodes(prog.body))
        self.assertTrue(any(isinstance(n, WhileNode) for n in all_nodes))
        self.assertTrue(any(isinstance(n, IfNode) for n in all_nodes))

        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_text, content_aware=content_aware)
                sm_py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
                self.assertEqual(py, sm_py)
                self._assert_valid_and_recompilable(sm_py)
                self._assert_full_sourcemap_coverage(mlog_text, sm)
                self.assertEqual(sm_py.splitlines()[0], "from mlog import control, end, raw")

                # Nested statements inside if/else inside while map to distinct lines after header
                line_if = sm.mlog_to_python(2)
                line_then = sm.mlog_to_python(3)
                line_else = sm.mlog_to_python(5)
                self.assertGreater(line_if, 2)
                self.assertGreater(line_then, line_if)
                self.assertGreater(line_else, line_then)

    def test_raw_inside_function_node_and_function_boundaries(self):
        mlog_text = (
            "jump 5 always 0 0\n"
            'control config sorter1 "@copper" 0 0 0\n'
            "op add res a 1\n"
            "set __retval_fn res\n"
            "set @counter __ret_fn\n"
            "set a 4\n"
            "set __ret_fn 8\n"
            "jump 1 always 0 0\n"
            "set out __retval_fn\n"
            "end\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_text, content_aware=content_aware)
                sm_py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
                self.assertEqual(py, sm_py)
                self._assert_valid_and_recompilable(sm_py)
                self._assert_full_sourcemap_coverage(mlog_text, sm)
                self.assertEqual(sm_py.splitlines()[0], "from mlog import control, end, raw")

                lines = sm_py.splitlines()
                # Line 1: import, Line 2: blank, Line 3: def fn(a):
                self.assertEqual(lines[2], "def fn(a):")
                # Address 0 (preamble jump) is coarse on line 3
                self.assertEqual(sm.mlog_to_python(0), 3)
                # Address 1 (raw instruction inside function) maps to line 4
                self.assertEqual(sm.mlog_to_python(1), 4)
                # Return addresses (2, 3, 4) map specifically to Return line, not FunctionDef
                ret_line = sm.mlog_to_python(4)
                self.assertIn("return ", lines[ret_line - 1])
                ret_mapping = sm.get_mapping_by_python_line(ret_line)
                self.assertEqual(ret_mapping.node_type, "Return")
                # Call site (5..8) maps to out = fn(4)
                call_line = sm.mlog_to_python(7)
                self.assertIn("out = fn(4)", lines[call_line - 1])

    def test_multiple_raw_instructions_no_duplicates_and_deterministic_order(self):
        mlog_text = (
            'control config sorter1 "@copper" 0 0 0\n'
            "control color illuminator1 %ff00ff 0 0 0\n"
            "sensor hp vault1 @health\n"
            "set x @time\n"
            "end\n"
        )
        py1, sm1 = decompile_with_source_map(mlog_text, content_aware=False)
        py2, sm2 = decompile_with_source_map(mlog_text, content_aware=False)
        self.assertEqual(py1, py2)
        self.assertEqual(sm1.to_json(), sm2.to_json())
        self.assertEqual(py1.splitlines()[0], "from mlog import control, end, raw, sensor")
        self.assertEqual(py1.splitlines()[0].count("raw"), 1)
        self._assert_valid_and_recompilable(py1)
        self._assert_full_sourcemap_coverage(mlog_text, sm1)

    def test_content_shadowed_with_raw_under_content_aware_true_and_false(self):
        mlog_text = (
            "set content 1\n"
            'control config sorter1 "@copper" 0 0 0\n'
            "print content\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_text, content_aware=content_aware)
                sm_py, sm = decompile_with_source_map(mlog_text, content_aware=content_aware)
                self.assertEqual(py, sm_py)
                self.assertEqual(sm_py.splitlines()[0], "from mlog import control, print, raw")
                self.assertNotIn("content.", sm_py)
                self._assert_valid_and_recompilable(sm_py)
                self._assert_full_sourcemap_coverage(mlog_text, sm)

    def test_user_defined_shadowing_and_dsl_exports_separation(self):
        self.assertTrue(DSL_SYMBOLS.issubset(MLOG_EXPORTS))
        self.assertNotIn("main", DSL_SYMBOLS)
        self.assertIn("raw", DSL_SYMBOLS)

        # User-defined function main + raw instruction
        src = (
            "from mlog import control, raw\n"
            "def main(x):\n"
            '    control.config("sorter1", raw(\'"@copper"\'))\n'
            "    return x + 1\n"
            "y = main(5)\n"
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_out, content_aware=content_aware)
                sm_py, sm = decompile_with_source_map(mlog_out, content_aware=content_aware)
                self.assertEqual(py, sm_py)
                header = sm_py.splitlines()[0]
                self.assertEqual(header, "from mlog import control, raw")
                self.assertNotIn("main", header)
                self._assert_valid_and_recompilable(sm_py)
                self._assert_full_sourcemap_coverage(mlog_out, sm)

        # User-defined functions shadowing API or DSL symbols must not emit bogus imports
        for fn_name in ("compile_py", "beta", "content", "null"):
            with self.subTest(fn_name=fn_name):
                mlog_fn = compile_py(
                    f"def {fn_name}(x):\n    return x + 1\ny = {fn_name}(5)\n",
                    allow_functions=True,
                ).mlog
                py_fn, sm_fn = decompile_with_source_map(mlog_fn)
                self.assertNotIn("from mlog import", py_fn)
                self._assert_valid_and_recompilable(py_fn)
                self._assert_full_sourcemap_coverage(mlog_fn, sm_fn)

        # Decompiled MLOG function named raw without raw() calls must not import raw
        mlog_fn_raw = (
            "jump 5 always 0 0\n"
            "op add res x 1\n"
            "set __retval_raw res\n"
            "set @counter __ret_raw\n"
            "set @counter __ret_raw\n"
            "set x 5\n"
            "set __ret_raw 8\n"
            "jump 1 always 0 0\n"
            "set y __retval_raw\n"
        )
        py_fn_raw, sm_fn_raw = decompile_with_source_map(mlog_fn_raw)
        ast.parse(py_fn_raw)
        self.assertIn("def raw(x):", py_fn_raw)
        self.assertNotIn("from mlog import", py_fn_raw)
        self._assert_full_sourcemap_coverage(mlog_fn_raw, sm_fn_raw)

        # User-defined variable named raw without raw() calls must not import raw
        mlog_var_raw = "set raw 5\nop add x raw 1\n"
        py_var_raw, sm_var_raw = decompile_with_source_map(mlog_var_raw)
        self.assertNotIn("from mlog import", py_var_raw)
        self._assert_valid_and_recompilable(py_var_raw)
        self._assert_full_sourcemap_coverage(mlog_var_raw, sm_var_raw)

    def test_programs_with_no_raw_instructions_do_not_import_raw(self):
        pure_mlog = "set a 10\nop add b a 5\n"
        py_pure, sm_pure = decompile_with_source_map(pure_mlog)
        self.assertNotIn("from mlog import", py_pure)
        self.assertEqual(sm_pure.mlog_to_python(0), 1)
        self.assertEqual(sm_pure.mlog_to_python(1), 2)
        self._assert_valid_and_recompilable(py_pure)
        self._assert_full_sourcemap_coverage(pure_mlog, sm_pure)

        print_mlog = "set a 10\nprint a\nprintflush message1\n"
        py_print, sm_print = decompile_with_source_map(print_mlog)
        self.assertEqual(py_print.splitlines()[0], "from mlog import print, printflush")
        self.assertNotIn("raw", py_print.splitlines()[0])
        self.assertEqual(sm_print.mlog_to_python(0), 3)
        self.assertEqual(sm_print.mlog_to_python(1), 4)
        self.assertEqual(sm_print.mlog_to_python(2), 5)
        self._assert_valid_and_recompilable(py_print)
        self._assert_full_sourcemap_coverage(print_mlog, sm_print)

    def test_multi_instruction_folding_and_debug_line_alignment(self):
        mlog_text = (
            "sensor hp vault1 @health\n"
            "op add __tmp0 hp 10\n"
            "op mul __tmp1 __tmp0 2\n"
            "op sub scaled __tmp1 1\n"
        )
        py, sm = decompile_with_source_map(mlog_text, content_aware=False)
        py_dbg, sm_dbg = decompile_with_source_map(mlog_text, debug=True, content_aware=False)
        self._assert_valid_and_recompilable(py)
        self._assert_valid_and_recompilable(py_dbg)
        self._assert_full_sourcemap_coverage(mlog_text, sm)
        self._assert_full_sourcemap_coverage(mlog_text, sm_dbg)

        self.assertEqual(py.splitlines()[0], "from mlog import raw, sensor")
        # Line 3: hp = ..., Line 4: scaled = ...
        self.assertEqual(sm.mlog_to_python(0), 3)
        self.assertEqual(sm.python_to_mlog(4), [1, 2, 3])
        for addr in (1, 2, 3):
            self.assertEqual(sm.mlog_to_python(addr), 4)
            dbg_line = sm_dbg.mlog_to_python(addr)
            self.assertIn("scaled =", py_dbg.splitlines()[dbg_line - 1])


if __name__ == "__main__":
    unittest.main()

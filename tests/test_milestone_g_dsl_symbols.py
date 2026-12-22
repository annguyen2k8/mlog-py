"""Regression tests for Milestone G2 (DSL symbol exports) and G3 (multi-latch fallback)."""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler.dsl_symbols import (
    collect_used_dsl_symbols,
    extract_dsl_symbols_from_ast,
    get_required_dsl_imports,
)
from mlog.decompiler.structured_ir import UnstructuredNode
from mlog.decompiler.structurer import CFGStructurer
from mlog.decompiler.cfg import build_cfg
from mlog.metadata import DSL_SYMBOLS, MLOG_EXPORTS


class TestG2DSLSymbolCorrectness(unittest.TestCase):
    """Verify non-DSL API exports and user-defined names never generate bogus imports."""

    def test_dsl_symbols_subset_of_mlog_exports_and_excludes_api_symbols(self):
        self.assertTrue(DSL_SYMBOLS.issubset(MLOG_EXPORTS))
        for non_dsl in (
            "main",
            "compile_py",
            "CompileResult",
            "decompile",
            "decompile_with_source_map",
            "AnalysisCache",
            "CacheStats",
            "__version__",
            "_OpCallable",
        ):
            self.assertIn(non_dsl, MLOG_EXPORTS)
            self.assertNotIn(non_dsl, DSL_SYMBOLS)

        for dsl in ("print", "sensor", "draw", "op", "read", "write", "Vars", "Items", "Align", "content", "beta", "Array", "null", "raw"):
            self.assertIn(dsl, DSL_SYMBOLS)

    def test_user_defined_main_function_does_not_emit_from_mlog_import_main(self):
        src = (
            "def main(x):\n"
            "    return x + 1\n"
            "y = main(5)\n"
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        py = decompile(mlog_out)
        sm_py, _ = decompile_with_source_map(mlog_out)

        self.assertNotIn("from mlog import main", py)
        self.assertNotIn("from mlog import", py)
        self.assertEqual(py, sm_py)
        ast.parse(py)

        # Round-trip recompile must succeed cleanly
        rt = compile_py(py, allow_functions=True, validate=True)
        self.assertTrue(rt.mlog.strip())

    def test_user_defined_main_with_real_dsl_intrinsics_imports_only_intrinsics(self):
        src = (
            "from mlog import print, printflush, sensor, Items\n"
            "def main(x):\n"
            "    val = sensor('vault1', Items.copper)\n"
            "    print(val + x)\n"
            "    return val + x\n"
            "res = main(3)\n"
            "printflush('message1')\n"
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py = decompile(mlog_out, content_aware=content_aware)
                sm_py, _ = decompile_with_source_map(mlog_out, content_aware=content_aware)
                header = py.splitlines()[0]
                self.assertTrue(header.startswith("from mlog import "))
                self.assertNotIn("main", header)
                self.assertIn("print", header)
                self.assertIn("printflush", header)
                self.assertIn("sensor", header)
                if content_aware:
                    self.assertIn("content", header)
                    self.assertEqual(py, sm_py)
                else:
                    self.assertNotIn("main", sm_py.splitlines()[0])
                compile_py(py, allow_functions=True, validate=True)

    def test_other_api_and_dsl_name_collisions(self):
        for fn_name in ("compile_py", "decompile", "beta", "content", "null"):
            with self.subTest(fn_name=fn_name):
                src = f"def {fn_name}(x):\n    return x + 1\ny = {fn_name}(5)\n"
                mlog_out = compile_py(src, allow_functions=True).mlog
                py = decompile(mlog_out)
                sm_py, _ = decompile_with_source_map(mlog_out)
                self.assertNotIn("from mlog import", py)
                self.assertEqual(py, sm_py)
                compile_py(py, allow_functions=True, validate=True)

    def test_uninitialized_and_shadowed_variables_do_not_emit_bogus_imports(self):
        # Uninitialized variable named main / compile_py / decompile
        for var_name in ("main", "compile_py", "decompile", "AnalysisCache"):
            with self.subTest(var_name=var_name):
                py = decompile(f"op add x {var_name} 1\n")
                self.assertNotIn("from mlog import", py)
                self.assertEqual(extract_dsl_symbols_from_ast(f"x = {var_name} + 1\n"), set())

        # User variables named raw / Align / null must not trigger bogus imports
        for var_name in ("raw", "Align", "null"):
            with self.subTest(shadowed_var=var_name):
                py = decompile(f"set {var_name} 5\nop add x {var_name} 1\n")
                self.assertNotIn("from mlog import", py)

    def test_content_shadowed_by_function_disables_content_import(self):
        src = (
            "from mlog import sensor, Items\n"
            "def content(x):\n"
            "    return x + 1\n"
            "y = content(5)\n"
            "c = sensor('vault1', Items.copper)\n"
        )
        mlog_out = compile_py(src, allow_functions=True).mlog
        py = decompile(mlog_out, content_aware=True)
        header = py.splitlines()[0]
        self.assertIn("from mlog import raw, sensor", header)
        self.assertNotIn("content", header)


class TestG3MultiLatchDynamicStepFallback(unittest.TestCase):
    """Document & verify G3: dynamic-step for-loop with nested continue preserves fallback & SourceMap."""

    def test_dynamic_step_for_with_nested_continue_preserves_unstructured_and_sourcemap(self):
        src = (
            "from mlog import stop\n"
            "step = 2\n"
            "acc = 0\n"
            "for i in range(0, 10, step):\n"
            "    if i > 1:\n"
            "        if i == 4:\n"
            "            continue\n"
            "        acc += 1\n"
            "    acc += i\n"
            "stop()\n"
        )
        mlog_out = compile_py(src).mlog
        cfg = build_cfg(mlog_out)
        structurer = CFGStructurer(cfg)
        self.assertEqual(len(structurer.loops), 1)
        self.assertEqual(len(structurer.loops[0].latches), 2)

        prog = structurer.structure()
        # Verify UnstructuredNode fallback is preserved rather than forced epilogue duplication
        def has_unstructured(nodes):
            for n in nodes:
                if isinstance(n, UnstructuredNode):
                    return True
                if hasattr(n, "then_body") and has_unstructured(n.then_body):
                    return True
                if hasattr(n, "else_body") and has_unstructured(n.else_body):
                    return True
                if hasattr(n, "body") and has_unstructured(n.body):
                    return True
            return False

        self.assertTrue(has_unstructured(prog.body))

        py, sm = decompile_with_source_map(mlog_out)
        self.assertIn("jump(12", py)
        n_instrs = len(mlog_out.strip().splitlines())
        for addr in range(n_instrs):
            self.assertIsNotNone(sm.mlog_to_python(addr), f"Missing SourceMap entry for addr {addr}")


if __name__ == "__main__":
    unittest.main()

"""Pure-Python regression tests for P2-3B decompiler round-trip edge cases.

Covers:
1. Single-sourced is_python_keyword() across semantics, structured_ir, and dataflow.
2. Static KEYWORD_OR_ENUM slots vs defined_variables collisions (message, cutscene,
   effect, makemarker, setmarker, control, draw, radar, fetch, getblock, setrule, query)
   while preserving variable reads in variable-capable slots (status, weathersense,
   weatherset, ubind, sensor).
3. Unpromoting function parameters that shadow callables invoked in the function body
   (especially ``raw`` shadowing ``raw("@unit")``), including RAW data-dependence safety
   and preserving non-shadowing ``def f(raw): return raw + 1``.
4. Zero-guessing UnstructuredNode fallback for invalid MLog cutscene actions
   (``get_hud``, ``set_hud``, unknown tokens) instead of silently healing them.
"""

import ast
import unittest

from mlog import compile_py, decompile, decompile_with_source_map
from mlog.decompiler import dataflow, decompile_program, semantics, structured_ir
from mlog.decompiler.structured_ir import UnstructuredNode


class TestDecompilerRoundtripEdgeCases(unittest.TestCase):
    """P2-3B decompiler cleanup and round-trip edge-case regressions."""

    def test_is_python_keyword_single_sourced(self):
        """structured_ir, dataflow, and expression share canonical is_python_keyword()."""
        import inspect

        from mlog.decompiler import expression

        self.assertIs(structured_ir.is_python_keyword, semantics.is_python_keyword)
        self.assertIs(dataflow.is_python_keyword, semantics.is_python_keyword)
        expr_src = inspect.getsource(expression.parse_operand_to_expr)
        self.assertIn("is_python_keyword", expr_src)
        self.assertNotIn("import keyword", expr_src)
        for kw in ("in", "from", "def", "class", "None", "True", "False"):
            self.assertTrue(semantics.is_python_keyword(kw))
        for ident in ("x", "announce", "raw", "unit"):
            self.assertFalse(semantics.is_python_keyword(ident))

    def test_message_and_cutscene_static_keyword_vs_defined_variable(self):
        """set announce 1; message announce 3 @wait renders string literal and round-trips."""
        mlog = (
            'print "hello"\n'
            "set announce 1\n"
            "message announce 3 @wait\n"
            "set notify 2\n"
            "message notify 5 ok\n"
            "set pan 3\n"
            "cutscene pan 10 20 0.06 0\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(8, include_coarse=True), [])
        self.assertIn("announce = 1", py)
        self.assertIn('message("announce")', py)
        self.assertIn("notify = 2", py)
        self.assertIn('ok = message("notify", 5)', py)
        self.assertIn("pan = 3", py)
        self.assertIn("cutscene.pan(10, 20)", py)

        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertEqual(rt.strip(), mlog.strip())

    def test_sibling_static_keyword_slots_ignore_colliding_variables(self):
        """All static Mindustry enum/keyword slots emit string literals even when shadowed by vars."""
        cases = [
            ("set warn 1\neffect warn 50 50 2 0 0\n", 'effect("warn", 50, 50, 2, 0, 0)'),
            ("set shape 1\nmakemarker shape 1 10 20 true\n", 'makemarker("shape", 1, 10, 20, True)'),
            ("set pos 1\nsetmarker pos 1 30 40 0\n", 'setmarker("pos", 1, 30, 40, 0)'),
            ("set enabled 1\ncontrol enabled switch1 1 0 0 0\n", 'control.enabled("switch1", 1)'),
            ("set clear 1\ndraw clear 0 0 0 0 0 0\n", "draw.clear(0, 0, 0)"),
            (
                "set enemy 1\nradar enemy any any distance turret1 1 res\n",
                'res = radar("enemy", "any", "any", "distance", "turret1", 1)',
            ),
            ("set unit 1\nfetch unit res @sharded 0 @flare\n", 'fetch("unit", res, "@sharded", 0, "@flare")'),
            ("set floor 1\ngetblock floor res 1 2\n", 'getblock("floor", res, 1, 2)'),
            ("set waveTimer 1\nsetrule waveTimer 1 0 0 0 0\n", 'setrule("waveTimer", 1, 0, 0, 0, 0)'),
            (
                "set circle 1\nquery circle unit @sharded 10 20 5 0\n",
                'query("circle", "unit", "@sharded", 10, 20, 5, 0)',
            ),
        ]
        for mlog, expected_py in cases:
            with self.subTest(expected_py=expected_py):
                py = decompile(mlog)
                ast.parse(py)
                self.assertIn(expected_py, py)
                rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
                self.assertEqual(rt.strip(), mlog.strip())

    def test_variable_capable_slots_preserve_defined_variables(self):
        """Runtime-variable-capable slots (status, weather, ubind, setprop, flag) preserve var refs."""
        mlog = (
            "set eff @status-burning\n"
            "status false eff u 10\n"
            "set w @rain\n"
            "weatherset w 1\n"
            "weathersense active w\n"
            "set ut @flare\n"
            "ubind ut\n"
            "set prop @health\n"
            "setprop prop u 50\n"
            "set flag_name \"boss\"\n"
            "setflag flag_name 1\n"
            "getflag res flag_name\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("status(False, eff, u, 10)", py)
        self.assertIn("weatherset(w, 1)", py)
        self.assertIn("weathersense(active, w)", py)
        self.assertIn("ubind(ut)", py)
        self.assertIn("setprop(prop, u, 50)", py)
        self.assertIn("setflag(flag_name, 1)", py)
        self.assertIn("getflag(res, flag_name)", py)

        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertEqual(rt.strip(), mlog.strip())

    def test_raw_parameter_shadowing_roundtrip(self):
        """Function with parameter register 'raw' using raw('@unit') unpromotes 'raw' and round-trips."""
        mlog = (
            "jump 4 always 0 0\n"
            "sensor hp @unit @health\n"
            "op add __retval_f hp raw\n"
            "set @counter __ret_f\n"
            "set raw 10\n"
            "set __ret_f 7\n"
            "jump 1 always 0 0\n"
            "set x __retval_f\n"
            "set raw 20\n"
            "set __ret_f 11\n"
            "jump 1 always 0 0\n"
            "set y __retval_f\n"
            "stop\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py, sm = decompile_with_source_map(mlog, content_aware=content_aware)
                ast.parse(py)
                self.assertEqual(sm.missing_addresses(13, include_coarse=True), [])
                self.assertIn("def f():", py)
                self.assertNotIn("def f(raw", py)
                self.assertIn("raw = 10", py)
                self.assertIn("raw = 20", py)
                rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
                self.assertEqual(rt.strip(), mlog.strip())

    def test_raw_parameter_without_raw_call_preserved(self):
        """When a function body does not invoke raw(...), parameter 'raw' stays a normal parameter."""
        mlog = (
            "jump 3 always 0 0\n"
            "op add __retval_f raw 1\n"
            "set @counter __ret_f\n"
            "set raw 10\n"
            "set __ret_f 6\n"
            "jump 1 always 0 0\n"
            "set x __retval_f\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("def f(raw):", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertEqual(rt.strip(), mlog.strip())

    def test_raw_parameter_shadowing_respects_raw_data_dependence(self):
        """Unpromoting 'raw' must not reorder an earlier parameter set that reads 'raw'."""
        mlog = (
            "jump 5 always 0 0\n"
            "sensor hp @unit @health\n"
            "op add __tmp0 hp raw\n"
            "op add __retval_f __tmp0 a\n"
            "set @counter __ret_f\n"
            "set raw 7\n"
            "set a raw\n"
            "set raw 10\n"
            "set __ret_f 10\n"
            "jump 1 always 0 0\n"
            "set out __retval_f\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertNotIn("def f(raw", py)
        # 'a = raw' (which captures 7) must precede 'raw = 10'
        self.assertLess(py.index("a = raw"), py.index("raw = 10"))
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("set a raw", rt)
        self.assertLess(rt.index("set a raw"), rt.index("set raw 10"))

    def test_other_callable_parameter_shadowing_unpromoted(self):
        """A parameter named 'sensor' inside a function calling sensor() is also kept unpromoted."""
        mlog = (
            "jump 4 always 0 0\n"
            "sensor hp reactor1 @heat\n"
            "op add __retval_g hp sensor\n"
            "set @counter __ret_g\n"
            "set sensor 5\n"
            "set __ret_g 7\n"
            "jump 1 always 0 0\n"
            "set out __retval_g\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("def g():", py)
        self.assertNotIn("def g(sensor", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertEqual(rt.strip(), mlog.strip())

    def test_invalid_cutscene_actions_fallback_to_unstructured_raw(self):
        """Invalid MLog cutscene actions (get_hud, set_hud, bogus) fall back to UnstructuredNode."""
        for bad_mlog, bad_action in [
            ("cutscene get_hud res 0 0 0\n", "get_hud"),
            ("cutscene set_hud 1 0 0 0\n", "set_hud"),
            ("cutscene bogus 0 0 0 0\n", "bogus"),
        ]:
            with self.subTest(bad_action=bad_action):
                prog = decompile_program(bad_mlog)
                self.assertFalse(prog.is_fully_structured)
                self.assertTrue(
                    any(isinstance(n, UnstructuredNode) for n in prog.global_statements),
                    f"Expected UnstructuredNode for {bad_mlog!r}",
                )
                self.assertTrue(any(bad_action in r for r in prog.unstructured_reasons))

                py, sm = decompile_with_source_map(bad_mlog)
                ast.parse(py)
                self.assertEqual(sm.missing_addresses(1, include_coarse=True), [])
                self.assertIn("# [UNSTRUCTURED REGION]:", py)
                self.assertIn(f'cutscene(raw("{bad_action}")', py)
                self.assertNotIn("cutscene.get_hud", py)
                self.assertNotIn("cutscene.set_hud", py)

                # Preserves exact invalid MLog instruction when compiled without validator
                rt = compile_py(py, validate=False).mlog.strip()
                self.assertEqual(rt, bad_mlog.strip())

        # Valid Mindustry v160.7 tokens still decompile cleanly as structured DSL
        for valid_mlog, expected_py in [
            ("cutscene getHud res 0 0 0\n", "res = cutscene.get_hud()"),
            ("cutscene setHud 1 0 0 0\n", "cutscene.set_hud(True)"),
        ]:
            with self.subTest(valid_mlog=valid_mlog):
                prog = decompile_program(valid_mlog)
                self.assertTrue(prog.is_fully_structured)
                py = prog.to_python()
                self.assertIn(expected_py, py)
                self.assertEqual(compile_py(py).mlog.strip(), valid_mlog.strip())

    def test_ret_raw_function_name_shadowing_self_body_roundtrip(self):
        """__ret_raw function whose body calls raw('@unit') renames to func_<addr> and compiles."""
        mlog = (
            "jump 4 always 0 0\n"
            "sensor hp @unit @health\n"
            "op add __retval_raw hp x\n"
            "set @counter __ret_raw\n"
            "set x 10\n"
            "set __ret_raw 7\n"
            "jump 1 always 0 0\n"
            "set r __retval_raw\n"
            "stop\n"
        )
        for content_aware in (False, True):
            with self.subTest(content_aware=content_aware):
                py, sm = decompile_with_source_map(mlog, content_aware=content_aware)
                ast.parse(py)
                self.assertEqual(sm.missing_addresses(9, include_coarse=True), [])
                self.assertNotIn("def raw(", py)
                self.assertIn("def func_1(x):", py)
                self.assertIn("r = func_1(10)", py)
                rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
                self.assertIn("sensor hp @unit @health", rt)
                self.assertIn("op add __retval_func_1 hp x", rt)
                self.assertIn("set @counter __ret_func_1", rt)

    def test_ret_raw_function_name_shadowing_global_scope_roundtrip(self):
        """__ret_raw function shadowed by global raw('@unit') renames so global raw() is not hijacked."""
        mlog = (
            "jump 3 always 0 0\n"
            "op add __retval_raw x 1\n"
            "set @counter __ret_raw\n"
            "set x 10\n"
            "set __ret_raw 6\n"
            "jump 1 always 0 0\n"
            "set r __retval_raw\n"
            "sensor hp @unit @health\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(9, include_coarse=True), [])
        self.assertNotIn("def raw(", py)
        self.assertIn("def func_1(x):", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("sensor hp @unit @health", rt)

    def test_ret_raw_function_name_without_raw_call_preserved(self):
        """When raw() is not invoked anywhere in the program, __ret_raw keeps def raw(x)."""
        mlog = (
            "jump 3 always 0 0\n"
            "op add __retval_raw x 1\n"
            "set @counter __ret_raw\n"
            "set x 10\n"
            "set __ret_raw 6\n"
            "jump 1 always 0 0\n"
            "set r __retval_raw\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("def raw(x):", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertEqual(rt.strip(), mlog.strip())

    def test_ret_raw_function_name_and_raw_param_combined_shadowing(self):
        """Both __ret_raw name and raw parameter shadowing raw('@unit') resolve together."""
        mlog = (
            "jump 4 always 0 0\n"
            "sensor hp @unit @health\n"
            "op add __retval_raw hp raw\n"
            "set @counter __ret_raw\n"
            "set raw 10\n"
            "set __ret_raw 7\n"
            "jump 1 always 0 0\n"
            "set r __retval_raw\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(9, include_coarse=True), [])
        self.assertIn("def func_1():", py)
        self.assertNotIn("def raw(", py)
        self.assertIn("raw = 10", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("sensor hp @unit @health", rt)
        self.assertIn("set raw 10", rt)

    def test_ret_sensor_function_name_shadowing_roundtrip(self):
        """__ret_sensor function whose body invokes sensor() renames to func_<addr>."""
        mlog = (
            "jump 4 always 0 0\n"
            "sensor hp reactor1 @heat\n"
            "op add __retval_sensor hp x\n"
            "set @counter __ret_sensor\n"
            "set x 5\n"
            "set __ret_sensor 7\n"
            "jump 1 always 0 0\n"
            "set r __retval_sensor\n"
            "stop\n"
        )
        py = decompile(mlog)
        ast.parse(py)
        self.assertIn("def func_1(x):", py)
        self.assertNotIn("def sensor(", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("sensor hp reactor1 @heat", rt)

    def test_duplicate_candidate_name_avoids_ret_label_collision(self):
        """Duplicate candidate names use non-numeric _alt<N> suffix to avoid __ret_<fn>_<N> collision."""
        mlog = (
            "jump 5 always 0 0\n"
            "op add __retval_func_3 x 1\n"
            "set @counter __ret_func_3\n"
            "op add __retval_ret y 2\n"
            "set @counter ret\n"
            "set x 10\n"
            "set __ret_func_3 8\n"
            "jump 1 always 0 0\n"
            "set r1 __retval_func_3\n"
            "set y 20\n"
            "set ret 12\n"
            "jump 3 always 0 0\n"
            "set r2 __retval_ret\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(14, include_coarse=True), [])
        self.assertIn("def func_3(x):", py)
        self.assertIn("def func_3_alt1(y):", py)
        self.assertNotIn("def func_3_1(", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertIn("set @counter __ret_func_3_alt1", rt)
        self.assertNotIn("set @counter 8", rt)

    def test_numeric_suffix_candidate_pair_avoids_ret_label_collision(self):
        """Functions named foo and foo_1 are disambiguated so __ret_foo_1 never collides."""
        mlog = (
            "jump 5 always 0 0\n"
            "op add __retval_foo x 1\n"
            "set @counter __ret_foo\n"
            "op add __retval_foo_1 y 2\n"
            "set @counter __ret_foo_1\n"
            "set x 10\n"
            "set __ret_foo 8\n"
            "jump 1 always 0 0\n"
            "set r1 __retval_foo\n"
            "set y 20\n"
            "set __ret_foo_1 12\n"
            "jump 3 always 0 0\n"
            "set r2 __retval_foo_1\n"
            "stop\n"
        )
        py, sm = decompile_with_source_map(mlog)
        ast.parse(py)
        self.assertEqual(sm.missing_addresses(14, include_coarse=True), [])
        self.assertIn("def foo(x):", py)
        self.assertNotIn("def foo_1(", py)
        rt = compile_py(py, allow_functions=True, optimize=False, validate=True).mlog
        self.assertNotIn("set @counter 8", rt)


if __name__ == "__main__":
    unittest.main()

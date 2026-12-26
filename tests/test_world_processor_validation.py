"""Compile-time validation regression tests for World Processor intrinsics (P1-6).

Covers:
- Group A (assembly-time static tokens): effect(), makemarker(), marker.make(), setmarker()
- Group B (runtime-variable-capable content operands): status(), status.apply(),
  status.clear(), weathersense(), weatherset()
- Shared _validate_static_enum_arg raw(...) tightening and @-prefix contract tests
  for message() / cutscene() and Group A intrinsics.
"""

import unittest

from mlog import compile_py
from mlog.errors import CompileError
from mlog.mlog_registry import (
    REG_LOGIC_FX,
    REG_MARKER_CONTROLS,
    REG_MARKER_TYPES,
    REG_STATUS_EFFECTS,
    REG_WEATHERS,
)


class TestGroupAStaticWorldProcessorValidation(unittest.TestCase):
    """Compile-time validation for static-only Group A opcodes (effect, makemarker, setmarker)."""

    def test_effect_all_ssot_tokens_and_aliases_valid(self):
        """Every SSOT LogicFx entry compiles via Fx enum, canonical string, alias, and @-prefix."""
        lines = ["from mlog import effect, Fx"]
        expected = []
        for entry in REG_LOGIC_FX.entries:
            lines.append(f"effect(Fx.{entry.source_name}, 10, 20)")
            expected.append(f"effect {entry.mlog_token} 10 20 0 0 0")
            lines.append(f"effect({entry.mlog_token!r}, 10, 20)")
            expected.append(f"effect {entry.mlog_token} 10 20 0 0 0")
        lines.extend([
            "effect('smoke_small', 1, 2, 3)",
            "effect('SMOKE_SMALL', 1, 2, 3)",
            "effect('@warn', 4, 5)",
            "effect('@smokeSmall', 4, 5)",
            "effect('wa' + 'rn', 6, 7)",
        ])
        expected.extend([
            "effect smokeSmall 1 2 3 0 0",
            "effect smokeSmall 1 2 3 0 0",
            "effect warn 4 5 0 0 0",
            "effect smokeSmall 4 5 0 0 0",
            "effect warn 6 7 0 0 0",
        ])
        mlog = compile_py("\n".join(lines) + "\n").mlog.strip().splitlines()
        self.assertEqual(mlog, expected)

    def test_makemarker_and_marker_make_all_ssot_tokens_valid(self):
        """Every SSOT MarkerType entry compiles via makemarker() and marker.make()."""
        lines = ["from mlog import makemarker, marker, MarkerType"]
        expected = []
        for entry in REG_MARKER_TYPES.entries:
            lines.append(f"makemarker(MarkerType.{entry.source_name}, 1, 10, 20)")
            expected.append(f"makemarker {entry.mlog_token} 1 10 20 true")
            lines.append(f"marker.make({entry.mlog_token!r}, 2, 30, 40, False)")
            expected.append(f"makemarker {entry.mlog_token} 2 30 40 false")
        lines.extend([
            "makemarker('shape_text', 3, 1, 2)",
            "marker.make('SHAPE_TEXT', 4, 1, 2)",
            "makemarker('@shape', 5, 1, 2)",
            "marker.make('@shapeText', 6, 1, 2)",
            "makemarker('sha' + 'pe', 7, 1, 2)",
        ])
        expected.extend([
            "makemarker shapeText 3 1 2 true",
            "makemarker shapeText 4 1 2 true",
            "makemarker shape 5 1 2 true",
            "makemarker shapeText 6 1 2 true",
            "makemarker shape 7 1 2 true",
        ])
        mlog = compile_py("\n".join(lines) + "\n").mlog.strip().splitlines()
        self.assertEqual(mlog, expected)

    def test_setmarker_all_ssot_tokens_valid(self):
        """Every SSOT MarkerControl entry compiles via enum, string, alias, and @-prefix."""
        lines = ["from mlog import setmarker, MarkerControl"]
        expected = []
        for entry in REG_MARKER_CONTROLS.entries:
            lines.append(f"setmarker(MarkerControl.{entry.source_name}, 1, 2)")
            expected.append(f"setmarker {entry.mlog_token} 1 2 0 0")
            lines.append(f"setmarker({entry.mlog_token!r}, 1)")
            expected.append(f"setmarker {entry.mlog_token} 1 0 0 0")
        lines.extend([
            "setmarker('end_pos', 1, 10, 20)",
            "setmarker('END_POS', 1, 10, 20)",
            "setmarker('@pos', 1, 5, 6)",
            "setmarker('@endPos', 1, 5, 6)",
            "setmarker('flush' + 'Text', 1, 1)",
        ])
        expected.extend([
            "setmarker endPos 1 10 20 0",
            "setmarker endPos 1 10 20 0",
            "setmarker pos 1 5 6 0",
            "setmarker endPos 1 5 6 0",
            "setmarker flushText 1 1 0 0",
        ])
        mlog = compile_py("\n".join(lines) + "\n").mlog.strip().splitlines()
        self.assertEqual(mlog, expected)

    def test_group_a_invalid_literals_and_typo_hints_rejected(self):
        """Invalid literals, empty strings, folded bad strings, and typos raise CompileError."""
        cases = [
            ("from mlog import effect\neffect('bogus_fx', 0, 0)\n", "unknown logic effect 'bogus_fx'", None),
            ("from mlog import effect\neffect('', 0, 0)\n", "unknown logic effect ''", None),
            ("from mlog import effect\neffect('war' + 'ng', 0, 0)\n", "unknown logic effect 'warng'", "warn"),
            ("from mlog import effect\neffect('smoke_smal', 0, 0)\n", "unknown logic effect 'smoke_smal'", "smokeSmall"),
            ("from mlog import effect\neffect('@WARN', 0, 0)\n", "unknown logic effect '@WARN'", "warn"),
            ("from mlog import makemarker\nmakemarker('bogus_type', 1, 0, 0)\n", "unknown marker type 'bogus_type'", None),
            ("from mlog import makemarker\nmakemarker('shpe', 1, 0, 0)\n", "unknown marker type 'shpe'", "shape"),
            ("from mlog import marker\nmarker.make('pont', 1, 0, 0)\n", "unknown marker type 'pont'", "point"),
            ("from mlog import marker\nmarker.make('@shape_text', 1, 0, 0)\n", "unknown marker type '@shape_text'", "shapeText"),
            ("from mlog import setmarker\nsetmarker('bogus_ctrl', 1, 0)\n", "unknown marker control 'bogus_ctrl'", None),
            ("from mlog import setmarker\nsetmarker('endPs', 1, 0)\n", "unknown marker control 'endPs'", "endPos"),
            ("from mlog import setmarker\nsetmarker('@END_POS', 1, 0)\n", "unknown marker control '@END_POS'", "endPos"),
        ]
        for source, expected_err, expected_hint in cases:
            with self.subTest(expected_err=expected_err):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source, filename="wp_group_a.py")
                err = str(ctx.exception)
                self.assertIn("wp_group_a.py:2:", err)
                self.assertIn(expected_err, err)
                if expected_hint is not None:
                    self.assertIn(f"Did you mean '{expected_hint}'?", err)

    def test_group_a_variables_rejected(self):
        """Group A opcodes reject runtime variables (including names matching valid tokens and null)."""
        cases = [
            ("from mlog import effect\nfx = 'warn'\neffect(fx, 0, 0)\n", "effect()", "fx", "Fx"),
            ("from mlog import effect\nwarn = 'cross'\neffect(warn, 0, 0)\n", "effect()", "warn", "Fx"),
            ("from mlog import effect, null\neffect(null, 0, 0)\n", "effect()", "null", "Fx"),
            ("from mlog import makemarker\nmt = 'shape'\nmakemarker(mt, 1, 0, 0)\n", "makemarker()", "mt", "MarkerType"),
            ("from mlog import makemarker\nshape = 'point'\nmakemarker(shape, 1, 0, 0)\n", "makemarker()", "shape", "MarkerType"),
            ("from mlog import marker\nmt = 'shape'\nmarker.make(mt, 1, 0, 0)\n", "marker.make()", "mt", "MarkerType"),
            ("from mlog import setmarker\nc = 'pos'\nsetmarker(c, 1, 0)\n", "setmarker()", "c", "MarkerControl"),
            ("from mlog import setmarker\npos = 'color'\nsetmarker(pos, 1, 0)\n", "setmarker()", "pos", "MarkerControl"),
        ]
        for source, fn_label, var_name, enum_name in cases:
            with self.subTest(fn=fn_label, var=var_name):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn(f"{fn_label} type must be a compile-time {enum_name} enum or string literal", err)
                self.assertIn(f"not variable '{var_name}'", err)
                self.assertIn("raw(...)", err)

    def test_group_a_dynamic_expressions_rejected(self):
        """Group A opcodes reject non-constant dynamic expressions."""
        cases = [
            ("from mlog import effect\nx = 'wa'\neffect(x + 'rn', 0, 0)\n", True),
            ("from mlog import effect\neffect('wa' + 'rn', 0, 0)\n", False),
            ("from mlog import makemarker, read\nmakemarker(read('cell1', 0), 1, 0, 0)\n", True),
            ("from mlog import marker\nf = 1\nmarker.make('shape' if f else 'point', 1, 0, 0)\n", True),
            ("from mlog import setmarker\nf = 1\nsetmarker('pos' if f else 'color', 1, 0)\n", True),
        ]
        for source, fold_constants in cases:
            with self.subTest(source=source, fold=fold_constants):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source, fold_constants=fold_constants)
                self.assertIn("not a dynamic expression", str(ctx.exception))

    def test_group_a_wrong_types_and_mismatched_enums_rejected(self):
        """Non-string constants, wrong DSL enums, Vars, IntEnum, and content refs are rejected."""
        const_cases = [
            ("from mlog import effect\neffect(123, 0, 0)\n", "got int (123)"),
            ("from mlog import effect\neffect(-5, 0, 0)\n", "got int (-5)"),
            ("from mlog import makemarker\nmakemarker(3.14, 1, 0, 0)\n", "got float (3.14)"),
            ("from mlog import marker\nmarker.make(True, 1, 0, 0)\n", "got bool (True)"),
            ("from mlog import setmarker\nsetmarker(None, 1, 0)\n", "got NoneType (None)"),
            (
                (
                    "from enum import IntEnum\nfrom mlog import effect\n"
                    "class E(IntEnum):\n    A = 1\neffect(E.A, 0, 0)\n"
                ),
                "got int (1)",
            ),
        ]
        for source, expected in const_cases:
            with self.subTest(expected=expected):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                self.assertIn(expected, str(ctx.exception))

        attr_cases = [
            ("from mlog import effect, MessageType\neffect(MessageType.ANNOUNCE, 0, 0)\n", "MessageType.ANNOUNCE"),
            ("from mlog import makemarker, MarkerControl\nmakemarker(MarkerControl.POS, 1, 0, 0)\n", "MarkerControl.POS"),
            ("from mlog import marker, Fx\nmarker.make(Fx.WARN, 1, 0, 0)\n", "Fx.WARN"),
            ("from mlog import setmarker, MarkerType\nsetmarker(MarkerType.SHAPE, 1, 0)\n", "MarkerType.SHAPE"),
            ("from mlog import setmarker, Vars\nsetmarker(Vars.time, 1, 0)\n", "Vars.time"),
            (
                (
                    "from mlog import effect\nfrom mlog.content import content\n"
                    "effect(content.status_effects.burning, 0, 0)\n"
                ),
                "content.status_effects.burning",
            ),
        ]
        for source, expected_attr in attr_cases:
            with self.subTest(attr=expected_attr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                self.assertIn(expected_attr, str(ctx.exception))

    def test_group_a_raw_escape_hatch_and_shadowing(self):
        """raw('...') bypasses Group A validation; shadowed or non-string raw() is rejected."""
        source = (
            "from mlog import effect, makemarker, marker, setmarker, raw\n"
            "effect(raw('customFx'), 1, 2)\n"
            "makemarker(raw('customMarker'), 1, 2, 3)\n"
            "marker.make(raw('customMarker2'), 2, 3, 4)\n"
            "setmarker(raw('customCtrl'), 1, 5)\n"
        )
        self.assertEqual(
            compile_py(source).mlog.strip().splitlines(),
            [
                "effect customFx 1 2 0 0 0",
                "makemarker customMarker 1 2 3 true",
                "makemarker customMarker2 2 3 4 true",
                "setmarker customCtrl 1 5 0 0",
            ],
        )

        # Shadowed by user function
        for stmt in [
            "effect(raw('warn'), 0, 0)",
            "makemarker(raw('shape'), 1, 0, 0)",
            "marker.make(raw('shape'), 1, 0, 0)",
            "setmarker(raw('pos'), 1, 0)",
            "cutscene(raw('stop'))",
        ]:
            with self.subTest(shadow_fn=stmt):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(
                        "from mlog import effect, makemarker, marker, setmarker, cutscene\n"
                        "def raw(x):\n    return x\n"
                        f"{stmt}\n",
                        allow_functions=True,
                    )
                self.assertIn("not a dynamic expression", str(ctx.exception))

        # Shadowed by parameter
        for stmt in [
            "effect(raw('warn'), 0, 0)",
            "setmarker(raw('pos'), 1, 0)",
            "cutscene(raw('stop'))",
        ]:
            with self.subTest(shadow_param=stmt):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(
                        "from mlog import effect, setmarker, cutscene\n"
                        f"def f(raw):\n    {stmt}\n"
                        "f(1)\n",
                        allow_functions=True,
                    )
                self.assertIn("cannot call parameter 'raw'", str(ctx.exception))

        # Non-string / wrong-arity raw() rejected cleanly across all static enum ops
        for bad_raw in [
            "from mlog import effect, raw\nx = 'warn'\neffect(raw(x), 0, 0)\n",
            "from mlog import setmarker, raw\nsetmarker(raw(123), 1, 0)\n",
            "from mlog import message, raw\nx = 'announce'\nmessage(raw(x), 3)\n",
            "from mlog import cutscene, raw\ncutscene(raw(123))\n",
            "from mlog import effect, raw\neffect(raw(), 0, 0)\n",
        ]:
            with self.subTest(bad_raw=bad_raw):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(bad_raw)
                self.assertIn("raw() expects", str(ctx.exception))

    def test_d1_at_prefix_contract_for_message_and_cutscene(self):
        """Canonical @-prefixed tokens normalize to @-free MLog; @-prefix case/snake variants reject."""
        source = (
            "from mlog import message, cutscene\n"
            "message('@announce', 3)\n"
            "cutscene('@pan', 10, 20, 0.5)\n"
            "h = cutscene('@getHud')\n"
        )
        self.assertEqual(
            compile_py(source).mlog.strip().splitlines(),
            [
                "message announce 3 @wait",
                "cutscene pan 10 20 0.5 0",
                "cutscene getHud h 0 0 0",
            ],
        )
        for bad in [
            "from mlog import message\nmessage('@ANNOUNCE', 3)\n",
            "from mlog import cutscene\ncutscene('@PAN', 1, 2)\n",
            "from mlog import cutscene\nh = cutscene('@get_hud')\n",
        ]:
            with self.subTest(bad=bad), self.assertRaises(CompileError):
                compile_py(bad)


class TestGroupBVariableCapableWorldProcessorValidation(unittest.TestCase):
    """Compile-time validation for variable-capable Group B opcodes (status, weathersense, weatherset)."""

    def test_status_all_ssot_tokens_and_forms_valid(self):
        """Every SSOT StatusEffect entry compiles across status(), status.apply(), status.clear()."""
        lines = ["from mlog import status, StatusEffects", "from mlog.content import content"]
        expected = []
        for entry in REG_STATUS_EFFECTS.entries:
            lines.append(f"status(False, StatusEffects.{entry.source_name}, u, 5)")
            expected.append(f"status false {entry.mlog_token} u 5")
            lines.append(f"status.apply(u, {entry.mlog_token!r}, 5)")
            expected.append(f"status false {entry.mlog_token} u 5")
            lines.append(f"status.clear(u, {entry.source_name.lower()!r})")
            expected.append(f"status true {entry.mlog_token} u 0")
        lines.extend([
            "status(False, 'BURNING', u, 10)",
            "status(False, 'status-burning', u, 10)",
            "status(False, '@status-' + 'wet', u, 4)",
            "status.apply(unit=u, effect='spore_slowed', duration=6)",
            "status.clear(unit=u, effect=content.status_effects.burning)",
        ])
        expected.extend([
            "status false @status-burning u 10",
            "status false @status-burning u 10",
            "status false @status-wet u 4",
            "status false @status-spore-slowed u 6",
            "status true @status-burning u 0",
        ])
        mlog = compile_py("\n".join(lines) + "\n").mlog.strip().splitlines()
        self.assertEqual(mlog, expected)

    def test_weather_all_ssot_tokens_and_forms_valid(self):
        """Every SSOT Weather entry compiles across weathersense() (all 3 forms) and weatherset()."""
        lines = ["from mlog import weathersense, weatherset, Weathers", "from mlog.content import content"]
        expected = []
        for entry in REG_WEATHERS.entries:
            lines.append(f"weatherset(Weathers.{entry.source_name}, True)")
            expected.append(f"weatherset {entry.mlog_token} 1")
            lines.append(f"r = weathersense({entry.mlog_token!r})")
            expected.append(f"weathersense r {entry.mlog_token}")
            lines.append(f"weathersense(out, {entry.source_name.lower()!r})")
            expected.append(f"weathersense out {entry.mlog_token}")
        lines.extend([
            "weatherset('RAIN', False)",
            "weatherset('suspend-particles', 1)",
            "weatherset('suspend_particles', 0)",
            "weatherset('@ra' + 'in', 1)",
            "a = weathersense(content.weathers.sandstorm)",
            "if weathersense('snow'):\n    x = 1",
        ])
        expected.extend([
            "weatherset @rain 0",
            "weatherset @suspend-particles 1",
            "weatherset @suspend-particles 0",
            "weatherset @rain 1",
            "weathersense a @sandstorm",
            "weathersense __tmp0 @snowing",
            "jump 7 equal __tmp0 0",
            "set x 1",
        ])
        mlog = compile_py("\n".join(lines) + "\n").mlog.strip().splitlines()
        # Check prefix and tail (jump target depends on line count)
        self.assertEqual(mlog[: len(expected) - 3], expected[:-3])
        self.assertEqual(mlog[-3], "weathersense __tmp0 @snowing")
        self.assertEqual(mlog[-1], "set x 1")

    def test_group_b_runtime_variables_and_expressions_preserved(self):
        """Runtime variables (including null) and dynamic expressions remain valid for Group B."""
        source = (
            "from mlog import status, weathersense, weatherset, StatusEffects, Weathers, null, read\n"
            "eff = StatusEffects.BURNING\n"
            "status(False, eff, u, 10)\n"
            "status.apply(u, eff, 5)\n"
            "status.clear(u, eff)\n"
            "status(False, null, u, 10)\n"
            "status(False, StatusEffects.BURNING if flag else StatusEffects.WET, u, 3)\n"
            "w = Weathers.RAIN\n"
            "weatherset(w, True)\n"
            "active = weathersense(w)\n"
            "weathersense(active2, w)\n"
            "weatherset(null, False)\n"
            "weatherset(Weathers.RAIN if flag else Weathers.FOG, True)\n"
            "weatherset(read('cell1', 0), True)\n"
        )
        mlog = compile_py(source).mlog
        self.assertIn("status false eff u 10", mlog)
        self.assertIn("status false eff u 5", mlog)
        self.assertIn("status true eff u 0", mlog)
        self.assertIn("status false null u 10", mlog)
        self.assertIn("weatherset w 1", mlog)
        self.assertIn("weathersense active w", mlog)
        self.assertIn("weathersense active2 w", mlog)
        self.assertIn("weatherset null 0", mlog)

        # Dynamic expression with fold_constants=False (optimizer_corpus compatibility)
        dyn_src = (
            "from mlog import weatherset\n"
            "w = 0\n"
            "weatherset(w + 0, True)\n"
        )
        dyn_mlog = compile_py(dyn_src, fold_constants=False).mlog
        self.assertIn("op add __tmp0 w 0", dyn_mlog)
        self.assertIn("weatherset __tmp0 1", dyn_mlog)

        # User helper function returning a weather/status object (including shadowed def raw)
        fn_src = (
            "from mlog import weatherset, status, Weathers, StatusEffects\n"
            "def raw(x):\n    return x\n"
            "weatherset(raw(Weathers.RAIN), True)\n"
            "status(False, raw(StatusEffects.WET), u, 4)\n"
        )
        fn_mlog = compile_py(fn_src, allow_functions=True).mlog
        self.assertIn("weatherset", fn_mlog)
        self.assertIn("status false", fn_mlog)

    def test_group_b_invalid_string_literals_and_hints_rejected(self):
        """Invalid string literals raise CompileError with deterministic difflib suggestions."""
        cases = [
            ("from mlog import status\nstatus(False, 'bogus_status', u, 10)\n", "unknown status effect 'bogus_status'", None),
            ("from mlog import status\nstatus(False, '', u, 10)\n", "unknown status effect ''", None),
            ("from mlog import status\nstatus(False, 'burnng', u, 10)\n", "unknown status effect 'burnng'", "@status-burning"),
            ("from mlog import status\nstatus(False, 'spore-slowed', u, 10)\n", "unknown status effect 'spore-slowed'", "@status-spore-slowed"),
            ("from mlog import status\nstatus(False, '@burning', u, 10)\n", "unknown status effect '@burning'", "@status-burning"),
            ("from mlog import status\nstatus.apply(u, 'burn' + 'ng', 5)\n", "unknown status effect 'burnng'", "@status-burning"),
            ("from mlog import status\nstatus.clear(u, 'bogus_clear')\n", "unknown status effect 'bogus_clear'", None),
            ("from mlog import status\nstatus.apply(unit=u, effect='bogus_kw')\n", "unknown status effect 'bogus_kw'", None),
            ("from mlog import weatherset\nweatherset('bogus_weather', 1)\n", "unknown weather 'bogus_weather'", None),
            ("from mlog import weatherset\nweatherset('sandstrm', 1)\n", "unknown weather 'sandstrm'", "@sandstorm"),
            ("from mlog import weathersense\nr = weathersense('rainy')\n", "unknown weather 'rainy'", "@rain"),
            ("from mlog import weathersense\nweathersense(r, '@ra' + 'iny')\n", "unknown weather '@rainy'", "@rain"),
            ("from mlog import weathersense\nif weathersense('bogus_expr'):\n    x = 1\n", "unknown weather 'bogus_expr'", None),
        ]
        for source, expected_err, expected_hint in cases:
            with self.subTest(expected_err=expected_err):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source, filename="wp_group_b.py")
                err = str(ctx.exception)
                self.assertIn("wp_group_b.py:2:", err)
                self.assertIn(expected_err, err)
                if expected_hint is not None:
                    self.assertIn(f"Did you mean '{expected_hint}'?", err)

        # Ensure @snowing is NOT duplicated in the valid weathers list
        with self.assertRaises(CompileError) as w_ctx:
            compile_py("from mlog import weatherset\nweatherset('bogus', 1)\n")
        self.assertEqual(str(w_ctx.exception).count("@snowing"), 1)

    def test_group_b_wrong_constants_and_mismatched_enums_rejected(self):
        """Non-string constants, wrong DSL enums, Vars, IntEnum, and wrong content refs reject."""
        cases = [
            ("from mlog import status\nstatus(False, 123, u, 10)\n", "got int (123)"),
            ("from mlog import status\nstatus(False, -5, u, 10)\n", "got int (-5)"),
            ("from mlog import status\nstatus.apply(u, 3.14, 5)\n", "got float (3.14)"),
            ("from mlog import status\nstatus.clear(u, True)\n", "got bool (True)"),
            ("from mlog import status\nstatus(False, None, u, 10)\n", "got NoneType (None)"),
            ("from mlog import weatherset\nweatherset(123, 1)\n", "got int (123)"),
            ("from mlog import weatherset\nweatherset(True, 1)\n", "got bool (True)"),
            ("from mlog import weathersense\nr = weathersense(None)\n", "got NoneType (None)"),
            ("from mlog import status, Weathers\nstatus(False, Weathers.RAIN, u, 10)\n", "Weathers.RAIN"),
            ("from mlog import status, Vars\nstatus.apply(u, Vars.time, 5)\n", "Vars.time"),
            ("from mlog import weatherset, StatusEffects\nweatherset(StatusEffects.BURNING, 1)\n", "StatusEffects.BURNING"),
            ("from mlog import weathersense, Units\nr = weathersense(Units.FLARE)\n", "Units.FLARE"),
            (
                (
                    "from mlog import weatherset\nfrom mlog.content import content\n"
                    "weatherset(content.items.copper, 1)\n"
                ),
                "incompatible content type 'item'",
            ),
            (
                (
                    "from mlog import weatherset\nfrom mlog.content import content\n"
                    "weatherset(content.blocks.duo.health, 1)\n"
                ),
                "content.blocks.duo.health",
            ),
            (
                (
                    "from mlog import weatherset\nfrom mlog.content import content\n"
                    "weatherset(content.weathers.rain.id, 1)\n"
                ),
                "unknown property 'id'",
            ),
            (
                (
                    "from enum import IntEnum\nfrom mlog import weatherset\n"
                    "class W(IntEnum):\n    A = 1\nweatherset(W.A, 1)\n"
                ),
                "got int (1)",
            ),
        ]
        for source, expected in cases:
            with self.subTest(expected=expected):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                self.assertIn(expected, str(ctx.exception))

    def test_group_b_raw_escape_hatch_and_validation(self):
        """Explicit raw('...') works for Group B; shadowed parameter or non-string raw() fails."""
        source = (
            "from mlog import status, weathersense, weatherset, raw\n"
            "status(False, raw('@status-custom'), u, 5)\n"
            "status.apply(u, raw('@status-custom2'), 3)\n"
            "status.clear(u, raw('@status-custom3'))\n"
            "weatherset(raw('@custom-weather'), 1)\n"
            "r = weathersense(raw('@custom-weather'))\n"
        )
        self.assertEqual(
            compile_py(source).mlog.strip().splitlines(),
            [
                "status false @status-custom u 5",
                "status false @status-custom2 u 3",
                "status true @status-custom3 u 0",
                "weatherset @custom-weather 1",
                "weathersense r @custom-weather",
            ],
        )

        with self.assertRaises(CompileError) as p_ctx:
            compile_py(
                "from mlog import weatherset\n"
                "def f(raw):\n    weatherset(raw('@rain'), 1)\n"
                "f(1)\n",
                allow_functions=True,
            )
        self.assertIn("cannot call parameter 'raw'", str(p_ctx.exception))

        for bad_raw in [
            "from mlog import status, raw\nx = '@status-burning'\nstatus(False, raw(x), u, 5)\n",
            "from mlog import weatherset, raw\nweatherset(raw(123), 1)\n",
        ]:
            with self.subTest(bad_raw=bad_raw):
                with self.assertRaises(CompileError) as r_ctx:
                    compile_py(bad_raw)
                self.assertIn("raw() expects", str(r_ctx.exception))

    def test_group_b_bytes_complex_and_unary_constants_rejected(self):
        """bytes, complex, Ellipsis, and unary constant expressions reject under both fold modes."""
        cases = [
            ("from mlog import weatherset\nweatherset(b'@rain', 1)\n", "got bytes (b'@rain')"),
            ("from mlog import weathersense\nr = weathersense(b'@rain')\n", "got bytes (b'@rain')"),
            ("from mlog import status\nstatus(False, b'@status-burning', u, 5)\n", "got bytes"),
            ("from mlog import weatherset\nweatherset(1j, 1)\n", "got complex (1j)"),
            ("from mlog import weatherset\nweatherset(-1j, 1)\n", "got complex ((-0-1j))"),
            ("from mlog import status\nstatus.apply(u, 2j, 5)\n", "got complex (2j)"),
            ("from mlog import status\nstatus(False, +True, u, 5)\n", "got int (1)"),
            ("from mlog import status\nstatus(False, -True, u, 5)\n", "got int (-1)"),
            ("from mlog import status\nstatus.clear(u, +False)\n", "got int (0)"),
            ("from mlog import status\nstatus(False, ~True, u, 5)\n", "got int (-2)"),
            ("from mlog import status\nstatus(False, not True, u, 5)\n", "got bool (False)"),
            ("from mlog import weatherset\nweatherset(+'@rain', 1)\n", "constant unary expression"),
            ("from mlog import weatherset\nweatherset(-'@rain', 1)\n", "constant unary expression"),
            ("from mlog import weatherset\nweatherset(~'@rain', 1)\n", "constant unary expression"),
            ("from mlog import weatherset\nweatherset(..., 1)\n", "Ellipsis (...)"),
            ("from mlog import effect\neffect(b'warn', 0, 0)\n", "got bytes (b'warn')"),
            ("from mlog import effect\neffect(1j, 0, 0)\n", "got complex (1j)"),
            ("from mlog import effect\neffect(+True, 0, 0)\n", "got int (1)"),
        ]
        for source, expected in cases:
            for fold_constants in (True, False):
                with self.subTest(expected=expected, fold_constants=fold_constants):
                    with self.assertRaises(CompileError) as ctx:
                        compile_py(source, fold_constants=fold_constants)
                    self.assertIn(expected, str(ctx.exception))

    def test_module_level_raw_var_preserves_raw_escape_hatch(self):
        """Module-level raw = ... preserves raw(...) escape hatch for P2-3B round-trip parity."""
        source = (
            "from mlog import effect, weatherset, raw\n"
            "raw = 10\n"
            "effect(raw('warn'), 0, 0)\n"
            "weatherset(raw('@rain'), 1)\n"
        )
        self.assertEqual(
            compile_py(source).mlog.strip().splitlines(),
            [
                "set raw 10",
                "effect warn 0 0 0 0 0",
                "weatherset @rain 1",
            ],
        )


if __name__ == "__main__":
    unittest.main()

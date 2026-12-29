"""Compile-time validation regression tests for message() and cutscene().

Covers all supported modes/actions, invalid literals, typo hints, dynamic
expressions, variables, wrong argument types, missing/extra arguments,
raw() forward-compatibility bypass, and diagnostic quality.
"""

import ast
import unittest

from mlog import CompileError, compile_py
from mlog.compiler import Compiler
from mlog.mlog_registry import REG_CUTSCENE_ACTIONS, REG_MESSAGE_TYPES


class TestMessageCompileTimeValidation(unittest.TestCase):
    """Pure-Python compile-time validation tests for message()."""

    def test_all_supported_message_modes_valid(self):
        """Every registry-backed MessageType compiles via enum and string literal."""
        expected_tokens = sorted(e.mlog_token for e in REG_MESSAGE_TYPES.entries)
        self.assertEqual(expected_tokens, ["announce", "mission", "notify", "toast"])

        source = (
            "from mlog import message, MessageType\n"
            "message(MessageType.ANNOUNCE, 4)\n"
            "message(MessageType.NOTIFY, 2)\n"
            "message(MessageType.TOAST, 5)\n"
            "message(MessageType.MISSION, 0)\n"
            "message('announce', 3)\n"
            "message('notify')\n"
            "message('toast', 2.5, out_ok)\n"
            "res = message('mission', 0)\n"
            "message('ANNOUNCE', 1)\n"
            "message('ann' + 'ounce', 6)\n"
            "message.announce(4)\n"
            "message.toast(5, out_t)\n"
            "ok = message.notify()\n"
        )
        mlog = compile_py(source).mlog.strip().splitlines()
        self.assertEqual(
            mlog,
            [
                "message announce 4 @wait",
                "message notify 2 @wait",
                "message toast 5 @wait",
                "message mission 0 @wait",
                "message announce 3 @wait",
                "message notify 3 @wait",
                "message toast 2.5 out_ok",
                "message mission 0 res",
                "message announce 1 @wait",
                "message announce 6 @wait",
                "message announce 4 @wait",
                "message toast 5 out_t",
                "message notify 3 ok",
            ],
        )

    def test_message_raw_escape_hatch(self):
        """Explicit raw(...) bypasses message type validation for forward compatibility."""
        source = (
            "from mlog import message, raw\n"
            "message(raw('custom_mode'), 3)\n"
        )
        self.assertEqual(compile_py(source).mlog.strip(), "message custom_mode 3 @wait")

    def test_message_invalid_literal_mode_rejected(self):
        """Invalid literal message mode raises CompileError with clear diagnostics."""
        with self.assertRaises(CompileError) as ctx:
            compile_py(
                "from mlog import message\nmessage('invalid_type', 3)\n",
                filename="test_msg.py",
            )
        err = str(ctx.exception)
        self.assertIn("test_msg.py:2:", err)
        self.assertIn("unknown message type 'invalid_type'", err)
        self.assertIn("announce, mission, notify, toast", err)
        self.assertNotIn("Did you mean", err)

    def test_message_typo_and_case_hints(self):
        """Close typos and wrong-case literals include deterministic suggestions."""
        cases = [
            ("annouce", "announce"),
            ("toats", "toast"),
            ("notif", "notify"),
            ("mision", "mission"),
            ("Announce", "announce"),
        ]
        for bad, expected_hint in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import message\nmessage({bad!r}, 3)\n")
                err = str(ctx.exception)
                self.assertIn(f"unknown message type {bad!r}", err)
                self.assertIn(f"Did you mean '{expected_hint}'?", err)

    def test_message_empty_and_folded_invalid_literal_rejected(self):
        """Empty strings and constant-folded invalid strings are rejected."""
        for expr, expected in [("''", ""), ("'in' + 'valid'", "invalid")]:
            with self.subTest(expr=expr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import message\nmessage({expr}, 3)\n")
                self.assertIn(f"unknown message type {expected!r}", str(ctx.exception))

    def test_message_invalid_enum_member_and_namespace_method(self):
        """Invalid MessageType member and unsupported message.<method> fail cleanly."""
        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import message, MessageType\nmessage(MessageType.BOGUS, 3)\n")
        self.assertIn("unknown MessageType attribute 'BOGUS'", str(ctx.exception))

        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import message\nmessage.mission()\n")
        self.assertIn("unknown message method: 'message.mission'", str(ctx.exception))

    def test_message_variables_rejected(self):
        """Runtime variables are rejected, including names matching valid keywords."""
        for source, var_name in [
            ("from mlog import message\nmode = 'announce'\nmessage(mode, 3)\n", "mode"),
            ("from mlog import message\nannounce = 'toast'\nmessage(announce, 3)\n", "announce"),
            ("from mlog import message, null\nmessage(null, 3)\n", "null"),
        ]:
            with self.subTest(var_name=var_name):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("must be a compile-time MessageType enum or string literal", err)
                self.assertIn(f"not variable '{var_name}'", err)
                self.assertIn("raw(...)", err)

    def test_message_dynamic_expressions_rejected(self):
        """Non-constant runtime expressions are rejected at compile time."""
        cases = [
            "from mlog import message\nx = 'ann'\nmessage(x + 'ounce', 3)\n",
            "from mlog import message, read\nmessage(read('cell1', 0), 3)\n",
            "from mlog import message\nflag = 1\nmessage('announce' if flag else 'toast', 3)\n",
        ]
        for source in cases:
            with self.subTest(source=source):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("must be a compile-time MessageType enum or string literal", err)
                self.assertIn("dynamic expression", err)

    def test_message_shadowed_raw_not_bypassed(self):
        """A user function or parameter named 'raw' does not bypass validation."""
        with self.assertRaises(CompileError) as fn_ctx:
            compile_py(
                "from mlog import message\n"
                "def raw(x):\n"
                "    return x\n"
                "message(raw('announce'), 3)\n",
                allow_functions=True,
            )
        self.assertIn("dynamic expression", str(fn_ctx.exception))

        with self.assertRaises(CompileError) as param_ctx:
            compile_py(
                "from mlog import message\n"
                "def f(raw):\n"
                "    message(raw('announce'), 3)\n"
                "f(1)\n",
                allow_functions=True,
            )
        self.assertIn("cannot call parameter 'raw'", str(param_ctx.exception))

    def test_message_wrong_argument_types_rejected(self):
        """Non-string constants, wrong DSL enums, Vars, and IntEnums are rejected."""
        literal_cases = [
            ("123", "int"),
            ("-5", "int"),
            ("3.14", "float"),
            ("True", "bool"),
            ("False", "bool"),
            ("None", "NoneType"),
        ]
        for expr, expected_type in literal_cases:
            with self.subTest(expr=expr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import message\nmessage({expr}, 3)\n")
                err = str(ctx.exception)
                self.assertIn("invalid message type for message()", err)
                self.assertIn(f"got {expected_type}", err)

        attr_cases = [
            (
                "from mlog import message, CutsceneAction\nmessage(CutsceneAction.PAN, 3)\n",
                "CutsceneAction.PAN",
            ),
            (
                "from mlog import message, Vars\nmessage(Vars.time, 3)\n",
                "Vars.time",
            ),
            (
                (
                    "from enum import IntEnum\nfrom mlog import message\n"
                    "class Mode(IntEnum):\n    A = 1\nmessage(Mode.A, 3)\n"
                ),
                "got int (1)",
            ),
        ]
        for source, expected_attr in attr_cases:
            with self.subTest(expected_attr=expected_attr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("invalid message type", err)
                self.assertIn(expected_attr, err)

    def test_message_missing_and_excess_arguments_rejected(self):
        """Missing required type or too many arguments fail with CompileError."""
        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import message\nmessage()\n")
        self.assertIn("missing required argument 'type'", str(ctx.exception))

        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import message\nmessage('announce', 3, '@wait', 1)\n")
        self.assertIn("too many arguments for message", str(ctx.exception))

        # Direct Compiler.compile(ast.Module) path with keyword type= also validates
        tree = ast.parse("message(type='invalid_type', duration=3)\n")
        with self.assertRaises(CompileError) as kw_ctx:
            Compiler().compile(tree)
        self.assertIn("unknown message type 'invalid_type'", str(kw_ctx.exception))


class TestCutsceneCompileTimeValidation(unittest.TestCase):
    """Pure-Python compile-time validation tests for cutscene()."""

    def test_all_supported_cutscene_actions_valid(self):
        """Every registry-backed CutsceneAction compiles via enum, string, and namespace."""
        expected_tokens = sorted(e.mlog_token for e in REG_CUTSCENE_ACTIONS.entries)
        self.assertEqual(
            expected_tokens,
            ["active", "getHud", "pan", "setHud", "shake", "stop", "zoom"],
        )

        source = (
            "from mlog import cutscene, CutsceneAction\n"
            "a1 = cutscene(CutsceneAction.ACTIVE)\n"
            "cutscene(CutsceneAction.PAN, 10, 20, 0.06)\n"
            "cutscene(CutsceneAction.ZOOM, 1.5)\n"
            "cutscene(CutsceneAction.STOP)\n"
            "cutscene(CutsceneAction.SHAKE, 5, 1)\n"
            "h1 = cutscene(CutsceneAction.GET_HUD)\n"
            "cutscene(CutsceneAction.SET_HUD, True)\n"
            "cutscene('active', a2)\n"
            "cutscene('pan', 30, 40, 0.08)\n"
            "cutscene('zoom', 0.8)\n"
            "cutscene('stop')\n"
            "cutscene('shake', 8, 2)\n"
            "h2 = cutscene('getHud')\n"
            "h3 = cutscene('get_hud')\n"
            "cutscene('setHud', False)\n"
            "cutscene('set_hud', True)\n"
            "cutscene('SET_HUD', False)\n"
            "h4 = cutscene('get' + 'Hud')\n"
            "a3 = cutscene.active()\n"
            "cutscene.pan(1, 2)\n"
            "cutscene.zoom(2)\n"
            "cutscene.stop()\n"
            "cutscene.shake(3, 4)\n"
            "h5 = cutscene.get_hud()\n"
            "cutscene.set_hud(False)\n"
        )
        mlog = compile_py(source).mlog.strip().splitlines()
        self.assertEqual(
            mlog,
            [
                "cutscene active a1 0 0 0",
                "cutscene pan 10 20 0.06 0",
                "cutscene zoom 1.5 0 0 0",
                "cutscene stop 0 0 0 0",
                "cutscene shake 5 1 0 0",
                "cutscene getHud h1 0 0 0",
                "cutscene setHud 1 0 0 0",
                "cutscene active a2 0 0 0",
                "cutscene pan 30 40 0.08 0",
                "cutscene zoom 0.8 0 0 0",
                "cutscene stop 0 0 0 0",
                "cutscene shake 8 2 0 0",
                "cutscene getHud h2 0 0 0",
                "cutscene getHud h3 0 0 0",
                "cutscene setHud 0 0 0 0",
                "cutscene setHud 1 0 0 0",
                "cutscene setHud 0 0 0 0",
                "cutscene getHud h4 0 0 0",
                "cutscene active a3 0 0 0",
                "cutscene pan 1 2 0.06 0",
                "cutscene zoom 2 0 0 0",
                "cutscene stop 0 0 0 0",
                "cutscene shake 3 4 0 0",
                "cutscene getHud h5 0 0 0",
                "cutscene setHud 0 0 0 0",
            ],
        )

    def test_cutscene_raw_escape_hatch(self):
        """Explicit raw(...) bypasses cutscene action validation for forward compatibility."""
        source = (
            "from mlog import cutscene, raw\n"
            "cutscene(raw('custom_action'), 1, 2)\n"
        )
        self.assertEqual(compile_py(source).mlog.strip(), "cutscene custom_action 1 2 0 0")

    def test_cutscene_invalid_literal_action_rejected(self):
        """Invalid literal cutscene action raises CompileError with clear diagnostics."""
        with self.assertRaises(CompileError) as ctx:
            compile_py(
                "from mlog import cutscene\ncutscene('nonexistent_action')\n",
                filename="test_cut.py",
            )
        err = str(ctx.exception)
        self.assertIn("test_cut.py:2:", err)
        self.assertIn("unknown cutscene action 'nonexistent_action'", err)
        self.assertIn("active, getHud, pan, setHud, shake, stop, zoom", err)
        self.assertNotIn("Did you mean", err)

    def test_cutscene_typo_and_case_hints(self):
        """Close typos and wrong-case literals include deterministic suggestions."""
        cases = [
            ("pna", "pan"),
            ("zom", "zoom"),
            ("stpo", "stop"),
            ("shke", "shake"),
            ("activ", "active"),
            ("gethud", "getHud"),
            ("sethud", "setHud"),
        ]
        for bad, expected_hint in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import cutscene\ncutscene({bad!r})\n")
                err = str(ctx.exception)
                self.assertIn(f"unknown cutscene action {bad!r}", err)
                self.assertIn(f"Did you mean '{expected_hint}'?", err)

    def test_cutscene_empty_and_folded_invalid_literal_rejected(self):
        """Empty strings and constant-folded invalid strings are rejected."""
        for expr, expected in [("''", ""), ("'bad_' + 'action'", "bad_action")]:
            with self.subTest(expr=expr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import cutscene\ncutscene({expr})\n")
                self.assertIn(f"unknown cutscene action {expected!r}", str(ctx.exception))

    def test_cutscene_invalid_enum_member_and_namespace_method(self):
        """Invalid CutsceneAction member and unknown cutscene.<method> fail cleanly."""
        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import cutscene, CutsceneAction\ncutscene(CutsceneAction.BOGUS)\n")
        self.assertIn("unknown CutsceneAction attribute 'BOGUS'", str(ctx.exception))

        with self.assertRaises(CompileError) as ctx:
            compile_py("from mlog import cutscene\ncutscene.fade()\n")
        self.assertIn("unknown cutscene method: 'cutscene.fade'", str(ctx.exception))

    def test_cutscene_variables_rejected(self):
        """Runtime variables are rejected, including names matching valid actions."""
        for source, var_name in [
            ("from mlog import cutscene\nact = 'pan'\ncutscene(act, 10, 20)\n", "act"),
            ("from mlog import cutscene\npan = 'zoom'\ncutscene(pan, 10)\n", "pan"),
            ("from mlog import cutscene, null\ncutscene(null)\n", "null"),
        ]:
            with self.subTest(var_name=var_name):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("must be a compile-time CutsceneAction enum or string literal", err)
                self.assertIn(f"not variable '{var_name}'", err)
                self.assertIn("raw(...)", err)

    def test_cutscene_dynamic_expressions_rejected(self):
        """Non-constant runtime expressions are rejected at compile time."""
        cases = [
            "from mlog import cutscene\nx = 'p'\ncutscene(x + 'an', 10, 20)\n",
            "from mlog import cutscene, read\ncutscene(read('cell1', 0))\n",
            "from mlog import cutscene\nflag = 1\ncutscene('pan' if flag else 'stop')\n",
        ]
        for source in cases:
            with self.subTest(source=source):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("must be a compile-time CutsceneAction enum or string literal", err)
                self.assertIn("dynamic expression", err)

    def test_cutscene_wrong_argument_types_rejected(self):
        """Non-string constants, wrong DSL enums (even with matching tokens), Vars, and IntEnums fail."""
        literal_cases = [
            ("123", "int"),
            ("-1", "int"),
            ("1.5", "float"),
            ("True", "bool"),
            ("False", "bool"),
            ("None", "NoneType"),
        ]
        for expr, expected_type in literal_cases:
            with self.subTest(expr=expr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(f"from mlog import cutscene\ncutscene({expr})\n")
                err = str(ctx.exception)
                self.assertIn("invalid cutscene action for cutscene()", err)
                self.assertIn(f"got {expected_type}", err)

        attr_cases = [
            (
                "from mlog import cutscene, MessageType\ncutscene(MessageType.ANNOUNCE)\n",
                "MessageType.ANNOUNCE",
            ),
            # UnitControl.STOP has token 'stop' which matches CutsceneAction.STOP,
            # but passing the wrong enum class must still be rejected.
            (
                "from mlog import cutscene, UnitControl\ncutscene(UnitControl.STOP)\n",
                "UnitControl.STOP",
            ),
            (
                "from mlog import cutscene, Vars\ncutscene(Vars.counter)\n",
                "Vars.counter",
            ),
            (
                (
                    "from enum import IntEnum\nfrom mlog import cutscene\n"
                    "class Act(IntEnum):\n    PAN = 1\ncutscene(Act.PAN)\n"
                ),
                "got int (1)",
            ),
        ]
        for source, expected_attr in attr_cases:
            with self.subTest(expected_attr=expected_attr):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(source)
                err = str(ctx.exception)
                self.assertIn("invalid cutscene action", err)
                self.assertIn(expected_attr, err)

    def test_cutscene_missing_and_excess_arguments_rejected(self):
        """Missing action, excess arguments, and missing query destination fail with CompileError."""
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene()\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene('pan', 1, 2, 3, 4, 5)\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene('active')\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene('getHud')\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene('get_hud')\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene.pan(10)\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene.shake(5)\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene.zoom()\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene.stop(1)\n")
        with self.assertRaises(CompileError):
            compile_py("from mlog import cutscene\ncutscene.set_hud()\n")


if __name__ == "__main__":
    unittest.main()

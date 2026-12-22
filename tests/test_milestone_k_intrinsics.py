"""Regression tests for Milestone K1/K2 intrinsic dispatch and user-function resolution."""

import unittest

from mlog import compile_py
from mlog.compiler import Compiler
from mlog.errors import CompileError


class TestMilestoneKIntrinsics(unittest.TestCase):
    """Verify safe, deterministic resolution between DSL intrinsics and user functions."""

    def test_user_defined_raw_function_all_call_contexts(self):
        src = (
            "from mlog import op, print, stop\n"
            "def raw(x):\n"
            "    return x * 2 + 1\n"
            "def helper(a):\n"
            "    return raw(a) + 3\n"
            "v1 = raw(5)\n"
            "v2 = raw(4) + 10\n"
            "v3 = helper(2)\n"
            "raw(7)\n"
            "v4 = op('add', raw(3), 1)\n"
            "print(raw(6))\n"
            "stop()\n"
        )
        res = compile_py(src, allow_functions=True, validate=True)
        self.assertIn("__retval_raw", res.mlog)
        self.assertIn("set @counter __ret_raw", res.mlog)
        self.assertIn("jump ", res.mlog)
        # print(raw(6)) must call __retval_raw and pass a temp, never literal 6
        self.assertNotIn("\nprint 6\n", res.mlog)

    def test_user_defined_raw_in_while_condition_not_treated_as_zero_cost(self):
        src = (
            "def raw(x):\n"
            "    return x - 1\n"
            "i = 3\n"
            "acc = 0\n"
            "while raw(i) > 0:\n"
            "    acc = acc + i\n"
            "    i = i - 1\n"
        )
        res = compile_py(src, allow_functions=True, validate=True)
        # Loop rotation must not duplicate the user function call in the condition
        self.assertEqual(res.mlog.count("set __ret_raw "), 1)

    def test_user_defined_raw_recursion_is_rejected(self):
        src = (
            "def raw(x):\n"
            "    if x <= 0:\n"
            "        return 0\n"
            "    return raw(x - 1)\n"
            "y = raw(3)\n"
        )
        with self.assertRaises(CompileError) as ctx:
            compile_py(src, allow_functions=True)
        self.assertIn("recursive user function call is not supported: raw -> raw", str(ctx.exception))

    def test_user_defined_raw_shadows_escape_hatch_deterministically(self):
        # Even if `from mlog import raw` is present, module-level `def raw` shadows it.
        # Passing raw("@heat") to sensor() therefore calls user function raw("@heat"),
        # yielding a runtime temp register rather than RawValue("@heat"), which sensor rejects.
        src = (
            "from mlog import raw, sensor\n"
            "def raw(x):\n"
            "    return x\n"
            'hp = sensor("reactor1", raw("@heat"))\n'
        )
        with self.assertRaises(CompileError):
            compile_py(src, allow_functions=True)

    def test_builtin_raw_preserved_when_not_shadowed(self):
        src = (
            "from mlog import control, op, raw, sensor, set\n"
            "t = raw('@time')\n"
            "c = raw('@counter') + 1\n"
            "set(raw('@counter'), 10)\n"
            "hp = sensor('reactor1', raw('@heat'))\n"
            "control.config('sorter1', raw('\"@copper\"'))\n"
            "op(raw('atan2'), res, y, x)\n"
            "raw('@tick')\n"
            "raw_var = raw('@time')\n"
        )
        res = compile_py(src, allow_functions=True, validate=True)
        self.assertIn("set t @time", res.mlog)
        self.assertIn("op add c @counter 1", res.mlog)
        self.assertIn("set @counter 10", res.mlog)
        self.assertIn("sensor hp reactor1 @heat", res.mlog)
        self.assertIn('control config sorter1 "@copper" 0 0 0', res.mlog)
        self.assertIn("op atan2 res y x", res.mlog)
        self.assertIn("set raw_var @time", res.mlog)

    def test_other_shadowed_intrinsics_and_len(self):
        src = (
            "def len(a, b):\n"
            "    return a + b\n"
            "def sensor(x):\n"
            "    return x + 10\n"
            "def min(x):\n"
            "    return x * 3\n"
            "def read(x):\n"
            "    return x - 1\n"
            "z = len(3, 4) + sensor(1) + min(2) + read(5)\n"
        )
        res = compile_py(src, allow_functions=True, validate=True)
        self.assertIn("__retval_len", res.mlog)
        self.assertIn("__retval_sensor", res.mlog)
        self.assertIn("__retval_min", res.mlog)
        self.assertIn("__retval_read", res.mlog)

        # User function shadowing keyword-capable intrinsic must still reject kwargs
        with self.assertRaises(CompileError) as ctx_kw:
            compile_py("def read(x):\n    return x\ny = read(dest=1)\n", allow_functions=True)
        self.assertIn("keyword arguments are not supported", str(ctx_kw.exception))

        # User function shadowing unpacking intrinsic must reject tuple unpacking
        with self.assertRaises(CompileError) as ctx_unp:
            compile_py("def unpackcolor(x):\n    return x\na, b, c, d = unpackcolor(1)\n", allow_functions=True)
        self.assertIn("tuple unpacking is not supported for user-defined function", str(ctx_unp.exception))

        # User function shadowing namespace must reject ns.method()
        with self.assertRaises(CompileError) as ctx_ns:
            compile_py("def draw(x):\n    return x\ndraw.clear(0, 0, 0)\n", allow_functions=True)
        self.assertIn("shadowed by a user-defined function", str(ctx_ns.exception))

    def test_nested_and_conditional_function_defs_rejected(self):
        nested_src = (
            "def outer(x):\n"
            "    def inner(y):\n"
            "        return y + 1\n"
            "    return inner(x)\n"
            "z = outer(5)\n"
        )
        with self.assertRaises(CompileError) as ctx1:
            compile_py(nested_src, allow_functions=True)
        self.assertIn("nested or conditional function definitions are not supported", str(ctx1.exception))

        cond_src = (
            "x = 1\n"
            "if x > 0:\n"
            "    def f(a):\n"
            "        return a\n"
        )
        with self.assertRaises(CompileError) as ctx2:
            compile_py(cond_src, allow_functions=True)
        self.assertIn("nested or conditional function definitions are not supported", str(ctx2.exception))

    def test_parameter_shadowing_call_rejected_while_value_use_preserved(self):
        # Valid: parameter named `raw` used as value, while module-level `raw()` works
        valid_src = (
            "from mlog import raw\n"
            "def f(raw):\n"
            "    return raw + 1\n"
            "a = f(5)\n"
            "t = raw('@time')\n"
        )
        res = compile_py(valid_src, allow_functions=True, validate=True)
        self.assertIn("set a __retval_f", res.mlog)
        self.assertIn("set t @time", res.mlog)

        bad_cases = [
            "from mlog import raw\ndef f(raw):\n    return raw('@time')\n",
            "from mlog import raw, sensor\ndef f(raw):\n    return sensor('r1', raw('@heat'))\n",
            "from mlog import sensor\ndef f(sensor):\n    return sensor('r1', '@heat')\n",
            "def g(x):\n    return x\ndef f(g):\n    return g(5)\n",
            "def f(op):\n    return op.add(1, 2)\n",
        ]
        for bad_src in bad_cases:
            with self.subTest(bad_src=bad_src.strip()):
                with self.assertRaises(CompileError):
                    compile_py(bad_src, allow_functions=True)

    def test_compiler_instance_reuse_clears_functions(self):
        import ast
        c = Compiler(allow_functions=True)
        c.compile(ast.parse("def raw(x):\n    return x + 1\ny = raw(5)\n"))
        ir2 = c.compile(ast.parse("t = raw('@time')\n"))
        self.assertEqual(str(ir2[0]), "set t @time")


if __name__ == "__main__":
    unittest.main()

"""Regression tests for Phase 3A+3B compiler ergonomics, diagnostics, and beta.Array typing."""

import os
import subprocess
import sys
import tempfile
import unittest

from mlog import compile_py, decompile
from mlog.errors import CompileError, SourceLocation
from tests._mypy_helper import mypy_cmd


class TestExhaustiveFunctionReturnElimination(unittest.TestCase):
    """Verify dead trailing return omission when all function paths terminate."""

    def test_exhaustive_if_else_omits_dead_trailing_return(self):
        src = (
            "def pick(x):\n"
            "    if x > 0:\n"
            "        return 1\n"
            "    else:\n"
            "        return 2\n"
            "y = pick(3)\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [line.strip() for line in res.mlog.strip().splitlines()]
        ret_jumps = [line for line in lines if line == "set @counter __ret_pick"]
        self.assertEqual(
            len(ret_jumps),
            2,
            f"Expected exactly 2 return jumps (no dead trailing return), got:\n{res.mlog}",
        )
        # Decompiler round-trip must still compile cleanly.
        py_back = decompile(res.mlog)
        recompiled = compile_py(py_back, allow_functions=True)
        self.assertTrue(recompiled.mlog.strip())

    def test_exhaustive_if_elif_else_omits_dead_trailing_return(self):
        src = (
            "def sign_val(x):\n"
            "    if x > 0:\n"
            "        return 1\n"
            "    elif x < 0:\n"
            "        return -1\n"
            "    else:\n"
            "        return 0\n"
            "r = sign_val(0)\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [line.strip() for line in res.mlog.strip().splitlines()]
        ret_jumps = [line for line in lines if line == "set @counter __ret_sign_val"]
        self.assertEqual(len(ret_jumps), 3, f"Unexpected trailing return in:\n{res.mlog}")

    def test_non_exhaustive_if_without_else_keeps_fallback_return(self):
        src = (
            "def maybe_ret(x):\n"
            "    if x > 0:\n"
            "        return 1\n"
            "y = maybe_ret(0)\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [line.strip() for line in res.mlog.strip().splitlines()]
        ret_jumps = [line for line in lines if line == "set @counter __ret_maybe_ret"]
        self.assertEqual(len(ret_jumps), 2, f"Expected fallback return in:\n{res.mlog}")

    def test_while_with_return_keeps_fallback_return(self):
        src = (
            "def loop_ret(x):\n"
            "    while x > 0:\n"
            "        return x\n"
            "y = loop_ret(0)\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [line.strip() for line in res.mlog.strip().splitlines()]
        ret_jumps = [line for line in lines if line == "set @counter __ret_loop_ret"]
        self.assertEqual(len(ret_jumps), 2, f"Expected fallback return after loop in:\n{res.mlog}")

    def test_stop_only_function_omits_unreachable_trailing_return(self):
        src = (
            "def halt_now():\n"
            "    stop()\n"
            "halt_now()\n"
        )
        res = compile_py(src, allow_functions=True)
        lines = [line.strip() for line in res.mlog.strip().splitlines()]
        self.assertNotIn("set @counter __ret_halt_now", lines)
        self.assertIn("stop", lines)


class TestCompileErrorFormatSnippet(unittest.TestCase):
    """Verify opt-in CompileError.format_snippet preserves str(CompileError)."""

    def test_str_contract_unchanged_and_snippet_points_to_error(self):
        src = "x = 1\ny = unknown_fn(x)\nz = 3\n"
        with self.assertRaises(CompileError) as ctx:
            compile_py(src, filename="demo.py")
        err = ctx.exception
        self.assertEqual(str(err), f"{err.loc}: {err.message}")
        snippet = err.format_snippet(src, context_lines=1)
        self.assertTrue(snippet.startswith(str(err)))
        self.assertIn("> 2 | y = unknown_fn(x)", snippet)
        self.assertIn("  1 | x = 1", snippet)
        self.assertIn("  3 | z = 3", snippet)
        self.assertIn("^", snippet)

    def test_snippet_span_and_tab_alignment(self):
        src = "\tbad = foo + bar\n"
        loc = SourceLocation(filename="t.py", line=1, col=8, end_line=1, end_col=11)
        err = CompileError("bad name", loc)
        snippet = err.format_snippet(src, context_lines=0)
        lines = snippet.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "t.py:1:8: bad name")
        self.assertEqual(lines[1], "> 1 | \tbad = foo + bar")
        self.assertEqual(lines[2], "    | \t      ^^^")

    def test_snippet_graceful_fallback_on_empty_or_out_of_range(self):
        err = CompileError("oops", SourceLocation("a.py", line=99, col=1))
        self.assertEqual(err.format_snippet(""), "a.py:99:1: oops")
        self.assertEqual(err.format_snippet("x = 1\n"), "a.py:99:1: oops")


class TestMessageTargetDestParity(unittest.TestCase):
    """Verify message() assignment with explicit out_success matches message.<method>()."""

    def test_message_functional_and_namespace_assignment_parity(self):
        src_fn = 'ok = message("announce", 3, out_success="flag")\n'
        src_ns = 'ok = message.announce(3, out_success="flag")\n'
        res_fn = compile_py(src_fn)
        res_ns = compile_py(src_ns)
        self.assertEqual(res_fn.mlog, res_ns.mlog)
        self.assertIn("message announce 3 flag", res_fn.mlog)
        self.assertIn("set ok flag", res_fn.mlog)

    def test_message_keyword_arguments_work_end_to_end(self):
        res = compile_py('message(type="toast", duration=5)\n')
        self.assertEqual(res.mlog.strip(), "message toast 5 @wait")
        with self.assertRaises(CompileError) as dup_ctx:
            compile_py('message("announce", 5, duration=10)\n')
        self.assertIn("duplicate argument 'duration'", str(dup_ctx.exception))
        with self.assertRaises(CompileError) as bad_ctx:
            compile_py('message("announce", unknown=1)\n')
        self.assertIn("unexpected keyword argument 'unknown'", str(bad_ctx.exception))


class TestBetaArrayOptimizerAndTyping(unittest.TestCase):
    """Verify mlog.beta arrays under -O and mypy overload edge-case fixes."""

    def test_local_and_block_array_compile_with_optimizer(self):
        src = (
            "from mlog.beta import Array, LocalArray, BlockArray\n"
            "a = LocalArray(3, default=0)\n"
            "b = BlockArray('cell1', 4)\n"
            "a[0] = 10\n"
            "a[1] = a[0] + 5\n"
            "i = 2\n"
            "b[i] = a[1]\n"
            "out = b[i] + len(a)\n"
        )
        res_unopt = compile_py(src, optimize=False)
        res_opt = compile_py(src, optimize=True)
        self.assertIn("write ", res_unopt.mlog)
        self.assertIn("read ", res_opt.mlog)
        self.assertIn("set a_0 10", res_opt.mlog)

    def test_beta_array_stub_rejects_two_edge_cases_in_mypy(self):
        code = (
            "from mlog.beta import Array, BlockArray, LocalArray\n"
            "ok_local: LocalArray[int] = Array(4, 0)\n"
            "ok_block: BlockArray[int] = Array('cell1', 10, int)\n"
            "ok_spec: BlockArray[float] = Array[float]('cell1', 4)\n"
            "bad_default = Array[float](size=2, block='cell1', default=1.0)\n"
            "bad_dtype: BlockArray[str] = Array('cell1', 10, int)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "check_beta_overloads.py")
            with open(sample, "w", encoding="utf-8") as fh:
                fh.write(code)
            cmd = mypy_cmd(
                sys.executable,
                "-m",
                "mypy",
                "--explicit-package-bases",
                sample,
            )
            env = os.environ.copy()
            env["MYPYPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, env=env)
            output = (proc.stdout or "") + "\n" + (proc.stderr or "")
            self.assertNotEqual(proc.returncode, 0, f"Expected mypy errors, got:\n{output}")
            self.assertIn("check_beta_overloads.py:5:", output)
            self.assertIn("check_beta_overloads.py:6:", output)
            self.assertNotIn("check_beta_overloads.py:2:", output)
            self.assertNotIn("check_beta_overloads.py:3:", output)
            self.assertNotIn("check_beta_overloads.py:4:", output)


if __name__ == "__main__":
    unittest.main()

"""Regression tests for Phase 3C (UnreachableCodeEliminationPass) and Phase 3D (CLI DX)."""

import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

import mlog
from mlog import compile_py, main
from mlog.ir import IRJump, IRLabel, IROp, IRRaw, IRSet
from mlog.optimizer import IROptimizerPipeline, UnreachableCodeEliminationPass
from mlog.validator import MAX_LINK_NAME_UTF8_BYTES, check_link_name_warnings


class TestUnreachableCodeEliminationPass(unittest.TestCase):
    """Verify safe unreachable instruction pruning under optimize=True."""

    def test_prunes_dead_instructions_after_stop_end_jump_and_counter_until_label(self):
        ir = [
            IRSet(to="a", from_="1"),
            IRRaw(opcode="stop", args=[]),
            IRSet(to="dead1", from_="2"),
            IROp(op="add", dest="dead2", a="a", b="1"),
            IRLabel(name="L1"),
            IRSet(to="b", from_="3"),
            IRJump(target="L2", cond="always", a="0", b="0"),
            IRSet(to="dead3", from_="4"),
            IRLabel(name="L2"),
            IRRaw(opcode="end", args=[]),
            IRSet(to="dead4", from_="5"),
            IRLabel(name="L_ret"),
            IRSet(to="@counter", from_="__ret_f"),
            IRSet(to="dead5", from_="6"),
        ]
        # Verify both IRSet(@counter) pruning and lazy-copy list identity on no-change.
        ir_with_ret_protocol = [
            IRSet(to="__ret_f", from_="L_ret"),
            *ir,
        ]
        out = UnreachableCodeEliminationPass().optimize(ir_with_ret_protocol)
        self.assertEqual(
            out,
            [
                IRSet(to="__ret_f", from_="L_ret"),
                IRSet(to="a", from_="1"),
                IRRaw(opcode="stop", args=[]),
                IRLabel(name="L1"),
                IRSet(to="b", from_="3"),
                IRJump(target="L2", cond="always", a="0", b="0"),
                IRLabel(name="L2"),
                IRRaw(opcode="end", args=[]),
                IRLabel(name="L_ret"),
                IRSet(to="@counter", from_="__ret_f"),
            ],
        )
        same_ir, changed = UnreachableCodeEliminationPass()._optimize_impl(out)
        self.assertFalse(changed)
        self.assertIs(same_ir, out)

    def test_preserves_code_after_conditional_jump_and_unsafe_numeric_jump(self):
        ir_cond = [
            IRJump(target="L1", cond="equal", a="x", b="0"),
            IRSet(to="y", from_="1"),
            IRLabel(name="L1"),
        ]
        self.assertEqual(UnreachableCodeEliminationPass().optimize(ir_cond), ir_cond)

        ir_unsafe = [
            IRJump(target="0", cond="always", a="0", b="0"),
            IRSet(to="kept_because_unsafe", from_="1"),
        ]
        self.assertEqual(UnreachableCodeEliminationPass().optimize(ir_unsafe), ir_unsafe)

    def test_pipeline_prunes_dead_code_after_return_while_default_preserves(self):
        src = (
            "def f(x):\n"
            "    return x + 1\n"
            "    y = 999\n"
            "    z = y + 1\n"
            "out = f(5)\n"
        )
        unopt = compile_py(src, allow_functions=True, optimize=False)
        opt = compile_py(src, allow_functions=True, optimize=True)
        self.assertIn("set y 999", unopt.mlog)
        self.assertNotIn("set y 999", opt.mlog)
        self.assertNotIn("set z", opt.mlog)
        self.assertIn("op add __retval_f x 1", opt.mlog)

    def test_pipeline_is_idempotent(self):
        ir = [
            IRSet(to="x", from_="1"),
            IRRaw(opcode="stop", args=[]),
            IRSet(to="__tmp0", from_="x"),
            IRSet(to="y", from_="2"),
        ]
        pipe = IROptimizerPipeline()
        once = pipe.optimize(ir)
        twice = pipe.optimize(once)
        self.assertEqual(once, twice)


class TestLinkNameWarnings(unittest.TestCase):
    """Verify non-fatal 64-byte UTF-8 LogicBlock link-name warnings."""

    def test_short_link_and_at_tokens_produce_no_warnings(self):
        res = compile_py('x = read("cell1", 0)\nhp = sensor("reactor1", "@health")\n')
        self.assertEqual(check_link_name_warnings(res.ir), [])

    def test_over_64_byte_link_emits_non_fatal_warning_and_still_compiles(self):
        long_link = "cell_" + ("a" * MAX_LINK_NAME_UTF8_BYTES)
        src = f'x = read("{long_link}", 0)\nwrite(x, "{long_link}", 1)\n'
        res = compile_py(src)
        warnings = check_link_name_warnings(res.ir)
        self.assertEqual(len(warnings), 1)
        self.assertIn(long_link, warnings[0])
        self.assertIn("64", warnings[0])

    def test_radar_turret_link_index_and_multibyte_utf8_byte_limit(self):
        long_turret = "turret_" + ("t" * 60)
        res = compile_py(
            f'e = radar("enemy", "any", "any", "distance", "{long_turret}", 1)\n'
        )
        warnings = check_link_name_warnings(res.ir)
        self.assertEqual(len(warnings), 1)
        self.assertIn(long_turret, warnings[0])

        # 22 x 3-byte UTF-8 chars = 66 UTF-8 bytes (< 64 chars, > 64 bytes)
        utf8_link = "\u2605" * 22
        ir_utf8 = [IRRaw(opcode="drawflush", args=[utf8_link])]
        utf8_warnings = check_link_name_warnings(ir_utf8)
        self.assertEqual(len(utf8_warnings), 1)
        self.assertIn("66 UTF-8 bytes", utf8_warnings[0])


class TestCliDxFeatures(unittest.TestCase):
    """Verify CLI --stats, --show-source, link warnings, and --watch."""

    def _run_cli(self, argv: list[str], stdin_data: str = "") -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        fake_stdin = io.StringIO(stdin_data)
        with (
            mock.patch.dict(os.environ, {"MLOG_NO_CLIPBOARD": "1"}),
            mock.patch.object(mlog.sys, "stdin", fake_stdin),
            contextlib.redirect_stdout(out_buf),
            contextlib.redirect_stderr(err_buf),
        ):
            rc = main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_cli_stats_and_optimize_savings(self):
        src = "def f(x):\n    return x + 1\n    dead = 42\ny = f(2)\n"
        rc, stdout, stderr = self._run_cli(["compile", "-", "--stats", "-O"], stdin_data=src)
        self.assertEqual(rc, 0)
        self.assertIn("op add", stdout)
        self.assertIn("[mlog-py] Stats:", stderr)
        self.assertIn("/ 1000 instructions", stderr)
        self.assertIn("/ 500 jumps", stderr)
        self.assertIn("saved", stderr)
        self.assertIn("with -O", stderr)

    def test_cli_stats_counts_lookup_dest_not_enum_keyword(self):
        res = compile_py('res = lookup("item", 0)\n')
        stats_line = mlog._compute_compile_stats(res)
        self.assertIn("1 variables (0 temps)", stats_line)

    def test_cli_watch_rejects_non_finite_or_non_positive_interval_and_stops_on_130(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_path = os.path.join(tmp, "p.py")
            with open(in_path, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")
            for bad in ("0", "-1", "nan", "inf"):
                rc, _out, err = self._run_cli(["compile", in_path, "--watch", "--watch-interval", bad])
                self.assertEqual(rc, 1)
                self.assertIn("positive finite number", err)

            parser = mlog._build_cli_parser()
            args = parser.parse_args(["compile", in_path, "--watch", "--no-clipboard"])
            err_buf = io.StringIO()
            with (
                mock.patch.object(mlog, "_cli_compile_once", return_value=130),
                contextlib.redirect_stderr(err_buf),
            ):
                rc = mlog._cli_compile_watch(args, in_path)
            self.assertEqual(rc, 0)
            self.assertIn("Watch stopped.", err_buf.getvalue())

    def test_cli_show_source_renders_snippet_while_default_stays_compact(self):
        src = "x = 1\ny = nope_func(x)\n"
        rc_default, _out1, err_default = self._run_cli(["compile", "-"], stdin_data=src)
        self.assertEqual(rc_default, 1)
        self.assertNotIn("> 2 |", err_default)

        rc_snip, _out2, err_snip = self._run_cli(["compile", "-", "--show-source"], stdin_data=src)
        self.assertEqual(rc_snip, 1)
        self.assertIn("> 2 | y = nope_func(x)", err_snip)
        self.assertIn("^", err_snip)

    def test_cli_warns_on_long_link_name_without_failing(self):
        long_link = "display_" + ("x" * 64)
        src = f'drawflush("{long_link}")\n'
        rc, stdout, stderr = self._run_cli(["compile", "-"], stdin_data=src)
        self.assertEqual(rc, 0)
        self.assertIn(f"drawflush {long_link}", stdout)
        self.assertIn("Warning:", stderr)
        self.assertIn(long_link, stderr)

    def test_cli_watch_rejects_stdin(self):
        rc, _stdout, stderr = self._run_cli(["compile", "-", "--watch"], stdin_data="x = 1\n")
        self.assertEqual(rc, 1)
        self.assertIn("--watch requires an input file path", stderr)

    def test_cli_watch_recompiles_on_file_change_and_handles_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_path = os.path.join(tmp, "prog.py")
            out_path = os.path.join(tmp, "prog.mlog")
            with open(in_path, "w", encoding="utf-8") as fh:
                fh.write("x = 1\n")

            step = {"n": 0}

            def fake_sleep(_sec: float) -> None:
                step["n"] += 1
                if step["n"] == 1:
                    # Write a syntax/compile error transiently; watch must survive
                    with open(in_path, "w", encoding="utf-8") as fh:
                        fh.write("x = unknown_bad_call()\n")
                    os.utime(in_path, ns=(10**18 + 100, 10**18 + 100))
                elif step["n"] == 2:
                    with open(in_path, "w", encoding="utf-8") as fh:
                        fh.write("x = 42\n")
                    os.utime(in_path, ns=(10**18 + 200, 10**18 + 200))
                else:
                    raise KeyboardInterrupt()

            parser = mlog._build_cli_parser()
            args = parser.parse_args(
                ["compile", in_path, "-o", out_path, "--watch", "--watch-interval", "0.01", "--no-clipboard"]
            )
            err_buf = io.StringIO()
            with (
                mock.patch.object(mlog.time, "sleep", side_effect=fake_sleep),
                contextlib.redirect_stderr(err_buf),
            ):
                rc = mlog._cli_compile_watch(args, in_path)

            self.assertEqual(rc, 0)
            self.assertIn("Watching", err_buf.getvalue())
            self.assertIn("Compilation error:", err_buf.getvalue())
            self.assertIn("Watch stopped.", err_buf.getvalue())
            with open(out_path, encoding="utf-8") as fh:
                self.assertEqual(fh.read().strip(), "set x 42")


if __name__ == "__main__":
    unittest.main()

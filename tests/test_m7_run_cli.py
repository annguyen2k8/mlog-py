"""Pure-Python unit tests for M7: ``mlog run`` CLI options, formatting, and graceful JVM-unavailable handling."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import mlog
from mlog.runner import (
    ExecutionReport,
    RunOptions,
    format_jvm_setup_instructions,
    run_source,
)


class TestRunOptionsAndGracefulErrors(unittest.TestCase):
    """Verify RunOptions validation, setup instructions, and graceful CLI errors."""

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = mlog.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_run_options_validation(self) -> None:
        with self.assertRaises(ValueError):
            RunOptions(ticks=0)
        with self.assertRaises(ValueError):
            RunOptions(ipt=0)
        with self.assertRaises(ValueError):
            RunOptions(max_steps=0)
        with self.assertRaises(ValueError):
            RunOptions(processor="quantum")
        with self.assertRaises(ValueError):
            RunOptions(timeout_sec=0)

        opts = RunOptions(ticks=5, processor="hyper")
        self.assertEqual(opts.effective_ipt, 25)
        self.assertEqual(opts.effective_max_steps, 1000)

        opts_custom = RunOptions(ticks=100, ipt=20)
        self.assertEqual(opts_custom.effective_ipt, 20)
        self.assertEqual(opts_custom.effective_max_steps, 4000)

    def test_format_jvm_setup_instructions_is_actionable(self) -> None:
        msg = format_jvm_setup_instructions("Java runtime not found in PATH")
        self.assertIn("Java runtime not found in PATH", msg)
        self.assertIn("MINDUSTRY_CORE_PATH", msg)
        self.assertIn("ARC_JARS_PATH", msg)
        self.assertIn("MINDUSTRY_ASSETS_PATH", msg)
        self.assertIn("python tools/build_harness.py", msg)

    def test_graceful_error_when_jvm_unavailable_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m7_nojvm_") as tmp:
            py_file = Path(tmp) / "hello.py"
            py_file.write_text("x = 1 + 2\n", encoding="utf-8")

            with patch(
                "mlog.runner.get_mindustry_unavailable_reason",
                return_value="Java runtime not found in PATH",
            ):
                rep = run_source("x = 1\n", filename="hello.py")
                self.assertFalse(rep.success)
                self.assertIsNotNone(rep.setup_instructions)
                assert rep.setup_instructions is not None
                self.assertIn("MINDUSTRY_CORE_PATH", rep.setup_instructions)

                rc_txt, out_txt, err_txt = self._run_cli(["run", str(py_file)])
                self.assertEqual(rc_txt, 1)
                self.assertEqual(out_txt, "")
                self.assertIn("Java runtime not found in PATH", err_txt)
                self.assertIn("python tools/build_harness.py", err_txt)

                rc_json, out_json, _ = self._run_cli(
                    ["run", str(py_file), "--format", "json"]
                )
                self.assertEqual(rc_json, 1)
                payload = json.loads(out_json)
                self.assertFalse(payload["success"])
                self.assertIn("setup_instructions", payload)
                self.assertIn("MINDUSTRY_CORE_PATH", payload["setup_instructions"])

    def test_compile_error_and_missing_file_errors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m7_err_") as tmp:
            root = Path(tmp)
            rc_missing, _, err_missing = self._run_cli(["run", str(root / "missing.py")])
            self.assertEqual(rc_missing, 1)
            self.assertIn("Error reading file", err_missing)

            bad_py = root / "bad.py"
            bad_py.write_text("def broken(:\n", encoding="utf-8")
            rc_bad, _, err_bad = self._run_cli(["run", str(bad_py)])
            self.assertEqual(rc_bad, 1)
            self.assertIn("Compilation error", err_bad)

            # Invalid CLI flag values
            good_py = root / "good.py"
            good_py.write_text("x = 1\n", encoding="utf-8")
            rc_ticks, _, _ = self._run_cli(["run", str(good_py), "--ticks", "0"])
            self.assertEqual(rc_ticks, 1)
            rc_def, _, _ = self._run_cli(["run", str(good_py), "-D", "99BAD=1"])
            self.assertEqual(rc_def, 1)

    def test_execution_report_text_rendering(self) -> None:
        rep = ExecutionReport(
            file="demo.py",
            source_kind="python",
            processor="logic",
            mindustry_version="v160.9",
            success=True,
            halted=True,
            steps=5,
            ticks=1,
            ipt=8,
            message="RUN_OK:5",
            text_buffer="hello",
            messages={"message1": "flushed!"},
            displays={"display1": {"commands": 1, "operations": 1}},
            draw_buffer_commands=("color(255, 0, 0, 255)",),
            display_draw_commands={"display1": ("rect(1, 2, 10, 10)",)},
            memory={"cell1": {0: 42.0}},
            vars={"x": 10.0},
        )
        txt = rep.to_text(dump_vars=True)
        self.assertIn("[mlog run] demo.py", txt)
        self.assertIn("textBuffer:", txt)
        self.assertIn("hello", txt)
        self.assertIn("message1: 'flushed!'", txt)
        self.assertIn("color(255, 0, 0, 255)", txt)
        self.assertIn("rect(1, 2, 10, 10)", txt)
        self.assertIn("x = 10", txt)
        self.assertIn("cell1: [0]=42", txt)


if __name__ == "__main__":
    unittest.main()

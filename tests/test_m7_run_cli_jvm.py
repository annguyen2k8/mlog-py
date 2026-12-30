"""End-to-end real Mindustry v160.9 JVM tests for M7: ``mlog run`` CLI and ``mlog.runner``."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import mlog
from mlog.mindustry_validator import is_mindustry_available
from mlog.runner import RunOptions, run_file, run_source


@unittest.skipUnless(is_mindustry_available(), "Mindustry JVM harness unavailable")
class TestM7RunCliJvm(unittest.TestCase):
    """End-to-end JVM verification of ``mlog run`` for .py and .mlog inputs."""

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = mlog.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_run_python_text_buffer_messages_and_dump_vars(self) -> None:
        src = (
            "from mlog import print, printflush\n"
            "LIMIT = 5\n"
            "total = 0\n"
            "for i in range(1, LIMIT + 1):\n"
            "    total += i\n"
            "print('sum=')\n"
            "print(total)\n"
            "printflush('message1')\n"
            "print('pending_buf')\n"
        )
        with tempfile.TemporaryDirectory(prefix="mlog_m7_py_") as tmp:
            py_file = Path(tmp) / "sum.py"
            py_file.write_text(src, encoding="utf-8")

            rc, out, err = self._run_cli(
                ["run", str(py_file), "--dump-vars", "-D", "LIMIT=6"]
            )
            self.assertEqual(rc, 0, f"stderr={err}")
            self.assertIn("halted", out)
            self.assertIn("pending_buf", out)
            self.assertIn("message1: 'sum=21'", out)
            self.assertIn("total = 21", out)

    def test_run_mlog_ticks_and_ipt_limits(self) -> None:
        # Infinite loop: each iteration executes 2 instructions (op add + jump)
        mlog_src = (
            "set counter 0\n"
            "op add counter counter 1\n"
            "jump 1 always 0 0\n"
        )
        with tempfile.TemporaryDirectory(prefix="mlog_m7_ticks_") as tmp:
            mlog_file = Path(tmp) / "loop.mlog"
            mlog_file.write_text(mlog_src, encoding="utf-8")

            # 3 ticks at ipt=4 -> 12 total instructions:
            # 1 init `set` + 5 full loop iterations (10 instrs) + 1 `op add` = counter == 6
            rc, out, err = self._run_cli(
                [
                    "run",
                    str(mlog_file),
                    "--ticks",
                    "3",
                    "--ipt",
                    "4",
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(rc, 0, f"stderr={err}")
            payload = json.loads(out)
            self.assertTrue(payload["success"])
            self.assertFalse(payload["halted"])
            self.assertEqual(payload["ticks"], 3)
            self.assertEqual(payload["ipt"], 4)
            self.assertEqual(payload["steps"], 12)
            self.assertEqual(payload["vars"]["counter"], 6.0)

    def test_watch_vars_and_json_trace(self) -> None:
        src = (
            "x = 10\n"
            "x = x + 5\n"
            "x = x * 2\n"
            "y = x - 3\n"
        )
        with tempfile.TemporaryDirectory(prefix="mlog_m7_watch_") as tmp:
            py_file = Path(tmp) / "watch.py"
            py_file.write_text(src, encoding="utf-8")

            rc, out, err = self._run_cli(
                [
                    "run",
                    str(py_file),
                    "--watch-vars",
                    "x,y",
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(rc, 0, f"stderr={err}")
            payload = json.loads(out)
            self.assertTrue(payload["success"])
            self.assertEqual(payload["watched_vars"]["x"], 30.0)
            self.assertEqual(payload["watched_vars"]["y"], 27.0)
            x_values = [ev["value"] for ev in payload["watch_events"] if ev["var"] == "x"]
            self.assertEqual(x_values, [10.0, 15.0, 30.0])
            self.assertGreater(len(payload["trace"]), 0)

            # Text output also includes watch trace
            rc_txt, out_txt, _ = self._run_cli(
                ["run", str(py_file), "--watch-vars", "x"]
            )
            self.assertEqual(rc_txt, 0)
            self.assertIn("Watch trace:", out_txt)
            self.assertIn("x = 10", out_txt)
            self.assertIn("x = 15", out_txt)
            self.assertIn("x = 30", out_txt)

    def test_draw_commands_flushed_and_pending(self) -> None:
        src = (
            "from mlog import draw, drawflush\n"
            "draw.clear(10, 20, 30)\n"
            "draw.color(255, 128, 0, 255)\n"
            "draw.rect(5, 6, 20, 15)\n"
            "drawflush('display1')\n"
            "draw.stroke(3)\n"
        )
        rep = run_source(src, filename="draw_demo.py")
        self.assertTrue(rep.success, rep.message)
        self.assertIn("display1", rep.display_draw_commands or {})
        assert rep.display_draw_commands is not None
        self.assertEqual(
            rep.display_draw_commands["display1"],
            (
                "clear(10, 20, 30)",
                "color(255, 128, 0, 255)",
                "rect(5, 6, 20, 15)",
            ),
        )
        self.assertEqual(rep.draw_buffer_commands, ("stroke(3)",))

        txt = rep.to_text()
        self.assertIn("Draw commands:", txt)
        self.assertIn("clear(10, 20, 30)", txt)
        self.assertIn("rect(5, 6, 20, 15)", txt)
        self.assertIn("stroke(3)", txt)

    def test_processor_variants_and_memory_output(self) -> None:
        src = (
            "from mlog import BlockArray\n"
            "arr = BlockArray('cell1', 4)\n"
            "arr[0] = 123\n"
            "arr[2] = 456\n"
        )
        with tempfile.TemporaryDirectory(prefix="mlog_m7_proc_") as tmp:
            py_file = Path(tmp) / "mem.py"
            py_file.write_text(src, encoding="utf-8")

            rep = run_file(py_file, options=RunOptions(processor="hyper", ticks=5))
            self.assertTrue(rep.success, rep.message)
            self.assertEqual(rep.ipt, 25)
            self.assertIsNotNone(rep.memory)
            assert rep.memory is not None
            self.assertEqual(rep.memory["cell1"][0], 123.0)
            self.assertEqual(rep.memory["cell1"][2], 456.0)


if __name__ == "__main__":
    unittest.main()

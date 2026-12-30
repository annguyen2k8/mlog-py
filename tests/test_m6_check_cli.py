"""Unit tests for M6: Unified ``mlog check`` command and ``mlog.checker`` API."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import mlog
from mlog.checker import (
    SARIF_SCHEMA_URI,
    SARIF_VERSION,
    CheckOptions,
    check_project,
    check_source,
)


class TestCheckSourceApi(unittest.TestCase):
    """Test in-memory check_source() behavior across compile, budget, and content checks."""

    def test_clean_python_passes_with_budget_stats(self) -> None:
        src = (
            "from mlog import content, print, printflush, sensor\n"
            "c = sensor('core1', content.items.copper)\n"
            "print(c)\n"
            "printflush('message1')\n"
        )
        rep = check_source(src, filename="clean.py")
        self.assertTrue(rep.passed)
        self.assertEqual(rep.exit_code, 0)
        self.assertEqual(rep.errors, ())
        self.assertEqual(rep.warnings, ())
        self.assertEqual(len(rep.budgets), 1)
        b = rep.budgets[0]
        self.assertTrue(b.compiled)
        self.assertIsNotNone(b.instructions)
        assert b.instructions is not None
        self.assertGreater(b.instructions, 0)
        self.assertEqual(b.max_instructions, 1000)
        self.assertEqual(b.max_jumps, 500)
        self.assertEqual(b.max_link_name_bytes, len("message1"))

    def test_compile_error_emits_e001_without_duplicate_c005(self) -> None:
        src = "def broken(:\n    pass\n"
        rep = check_source(src, filename="broken.py")
        self.assertFalse(rep.passed)
        self.assertEqual(rep.exit_code, 2)
        codes = [d.code for d in rep.diagnostics]
        self.assertIn("MLOG-E001", codes)
        self.assertNotIn("MLOG-C005", codes)
        self.assertFalse(rep.budgets[0].compiled)

    def test_mlog_syntax_error_emits_e002(self) -> None:
        src = "not_an_opcode foo bar\nset x 1\n"
        rep = check_source(src, mode="mlog", filename="bad.mlog")
        self.assertFalse(rep.passed)
        self.assertEqual(rep.exit_code, 2)
        e002 = [d for d in rep.diagnostics if d.code == "MLOG-E002"]
        self.assertEqual(len(e002), 1)
        self.assertEqual(e002[0].line, 1)

    def test_instruction_budget_exceeded_emits_b001(self) -> None:
        # 1005 simple set instructions exceeds the default 1,000 limit
        src = "\n".join(f"x = {i}" for i in range(1005)) + "\n"
        rep = check_source(src, filename="huge.py")
        self.assertFalse(rep.passed)
        self.assertEqual(rep.exit_code, 2)
        b001 = [d for d in rep.diagnostics if d.code == "MLOG-B001"]
        self.assertEqual(len(b001), 1)
        self.assertEqual(rep.budgets[0].instructions, 1005)

    def test_jump_budget_exceeded_emits_b002(self) -> None:
        # 501 unconditional jumps in raw .mlog exceeds the default 500 jump limit
        src = "jump 0 always 0 0\n" * 501
        rep = check_source(src, mode="mlog", filename="jumps.mlog")
        self.assertFalse(rep.passed)
        self.assertEqual(rep.exit_code, 2)
        b002 = [d for d in rep.diagnostics if d.code == "MLOG-B002"]
        self.assertEqual(len(b002), 1)
        self.assertEqual(rep.budgets[0].jumps, 501)

    def test_long_link_name_utf8_bytes_warning_and_strict_mode(self) -> None:
        # 22 3-byte UTF-8 chars = 66 UTF-8 bytes (> 64 bytes)
        long_link = "a" * 65
        src = f"from mlog import printflush\nprintflush('{long_link}')\n"

        rep_normal = check_source(src, filename="link.py", options=CheckOptions(strict=False))
        self.assertTrue(rep_normal.passed)
        self.assertEqual(rep_normal.exit_code, 0)
        b003 = [d for d in rep_normal.diagnostics if d.code == "MLOG-B003"]
        self.assertEqual(len(b003), 1)
        self.assertEqual(b003[0].line, 2)
        self.assertEqual(rep_normal.budgets[0].max_link_name_bytes, 65)

        rep_strict = check_source(src, filename="link.py", options=CheckOptions(strict=True))
        self.assertFalse(rep_strict.passed)
        self.assertEqual(rep_strict.exit_code, 2)

        # Also check multi-byte UTF-8 link on .mlog
        utf8_link = "đ" * 33  # 66 UTF-8 bytes (33 chars * 2 bytes)
        rep_mlog = check_source(
            f"printflush {utf8_link}\n",
            mode="mlog",
            filename="utf8.mlog",
            options=CheckOptions(strict=True),
        )
        self.assertFalse(rep_mlog.passed)
        self.assertEqual(rep_mlog.budgets[0].max_link_name_bytes, 66)
        self.assertEqual([d.code for d in rep_mlog.warnings], ["MLOG-B003"])

    def test_content_validation_integrated(self) -> None:
        # Category mismatch (MLOG-C001 error) + unknown modded token (MLOG-C010 warning)
        src = "ubind @copper\nsensor x core1 @custom-mod-item\n"
        rep = check_source(src, mode="mlog", filename="content.mlog")
        self.assertFalse(rep.passed)
        codes = {d.code for d in rep.diagnostics}
        self.assertIn("MLOG-C001", codes)
        self.assertIn("MLOG-C010", codes)

    def test_defines_and_static_assert_work_in_check(self) -> None:
        src = (
            "from mlog import static_assert\n"
            "DEBUG = 0\n"
            "static_assert(DEBUG == 1, 'debug must be enabled')\n"
            "x = 1\n"
        )
        rep_fail = check_source(src, filename="def.py")
        self.assertFalse(rep_fail.passed)
        self.assertEqual(rep_fail.errors[0].code, "MLOG-E001")

        rep_ok = check_source(src, filename="def.py", options=CheckOptions(defines={"DEBUG": 1}))
        self.assertTrue(rep_ok.passed)


class TestCheckCliFormatsCacheAndProject(unittest.TestCase):
    """Test ``mlog check`` CLI output formats, exit codes, caching, and directory scans."""

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = mlog.main(argv)
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_text_json_and_sarif_2_1_0_outputs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m6_formats_") as tmp:
            root = Path(tmp)
            good_py = root / "ok.py"
            good_py.write_text(
                "from mlog import content, sensor\nc = sensor('core1', content.items.copper)\n",
                encoding="utf-8",
            )
            warn_mlog = root / "warn.mlog"
            warn_mlog.write_text(
                "sensor x core1 @modded-token\nprintflush " + ("z" * 70) + "\n",
                encoding="utf-8",
            )

            # Text output (non-strict -> exit 0 despite warnings)
            rc_txt, out_txt, _ = self._run_cli(["check", str(root), "--format", "text"])
            self.assertEqual(rc_txt, 0)
            self.assertIn("MLOG-B003", out_txt)
            self.assertIn("MLOG-C010", out_txt)
            self.assertIn("Resource budgets:", out_txt)
            self.assertIn("mlog check PASS", out_txt)

            # Strict mode -> exit 2 on warnings
            rc_strict, out_strict, _ = self._run_cli(
                ["check", str(root), "--strict", "--format", "text"]
            )
            self.assertEqual(rc_strict, 2)
            self.assertIn("mlog check FAIL (strict)", out_strict)

            # JSON output
            rc_json, out_json, _ = self._run_cli(["check", str(root), "--format", "json"])
            self.assertEqual(rc_json, 0)
            payload = json.loads(out_json)
            self.assertEqual(payload["tool"], "mlog-py")
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["exit_code"], 0)
            self.assertEqual(payload["summary"]["files_checked"], 2)
            self.assertEqual(payload["summary"]["errors"], 0)
            self.assertGreaterEqual(payload["summary"]["warnings"], 2)
            self.assertEqual(len(payload["budgets"]), 2)

            # SARIF 2.1.0 output
            sarif_path = root / "report.sarif"
            rc_sarif, _, _ = self._run_cli(
                ["check", str(root), "--strict", "--format", "sarif", "-o", str(sarif_path)]
            )
            self.assertEqual(rc_sarif, 2)
            sarif = json.loads(sarif_path.read_text(encoding="utf-8"))
            self.assertEqual(sarif["$schema"], SARIF_SCHEMA_URI)
            self.assertEqual(sarif["version"], SARIF_VERSION)
            self.assertEqual(len(sarif["runs"]), 1)
            run = sarif["runs"][0]
            driver = run["tool"]["driver"]
            self.assertEqual(driver["name"], "mlog-py")
            rule_ids = {r["id"] for r in driver["rules"]}
            self.assertIn("MLOG-B003", rule_ids)
            self.assertIn("MLOG-C010", rule_ids)
            self.assertTrue(run["invocations"][0]["executionSuccessful"])
            self.assertEqual(run["invocations"][0]["exitCode"], 2)
            self.assertGreaterEqual(len(run["results"]), 2)
            for res in run["results"]:
                self.assertIn(res["level"], ("error", "warning", "note"))
                phys = res["locations"][0]["physicalLocation"]
                self.assertNotIn("\\", phys["artifactLocation"]["uri"])
                if "region" in phys:
                    self.assertGreaterEqual(phys["region"]["startLine"], 1)
                    if "startColumn" in phys["region"]:
                        self.assertGreaterEqual(phys["region"]["startColumn"], 1)

    def test_persistent_cache_reuse_invalidation_and_clear(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m6_cache_") as tmp:
            root = Path(tmp)
            cache_dir = root / ".my_cache"
            f1 = root / "a.py"
            f2 = root / "b.mlog"
            f1.write_text("x = 1 + 2\n", encoding="utf-8")
            f2.write_text("set y 42\n", encoding="utf-8")

            # Run 1: cold cache -> 2 compile misses, 0 hits
            rc1, out1, err1 = self._run_cli(
                [
                    "check",
                    str(root),
                    "--format",
                    "json",
                    "--cache",
                    "--cache-dir",
                    str(cache_dir),
                    "--cache-stats",
                ]
            )
            self.assertEqual(rc1, 0)
            p1 = json.loads(out1)
            self.assertEqual(p1["cache_stats"]["compile_hits"], 0)
            self.assertEqual(p1["cache_stats"]["compile_misses"], 2)
            self.assertIn("Check compile cache: hits=0 misses=2", err1)

            # Run 2: warm cache -> 2 compile hits, 0 misses, content cache hits too
            rc2, out2, _ = self._run_cli(
                [
                    "check",
                    str(root),
                    "--format",
                    "json",
                    "--cache",
                    "--cache-dir",
                    str(cache_dir),
                ]
            )
            self.assertEqual(rc2, 0)
            p2 = json.loads(out2)
            self.assertEqual(p2["cache_stats"]["compile_hits"], 2)
            self.assertEqual(p2["cache_stats"]["compile_misses"], 0)
            self.assertTrue(all(b["cached"] for b in p2["budgets"]))
            self.assertGreaterEqual(p2["cache_stats"]["content_cache"]["hits"], 2)

            # Run 3: modify f1 -> 1 hit (f2) + 1 miss (f1)
            f1.write_text("x = 99\n", encoding="utf-8")
            rc3, out3, _ = self._run_cli(
                [
                    "check",
                    str(root),
                    "--format",
                    "json",
                    "--cache",
                    "--cache-dir",
                    str(cache_dir),
                ]
            )
            self.assertEqual(rc3, 0)
            p3 = json.loads(out3)
            self.assertEqual(p3["cache_stats"]["compile_hits"], 1)
            self.assertEqual(p3["cache_stats"]["compile_misses"], 1)

            # Run 4: --clear-cache forces fresh misses
            rc4, out4, _ = self._run_cli(
                [
                    "check",
                    str(root),
                    "--format",
                    "json",
                    "--cache",
                    "--clear-cache",
                    "--cache-dir",
                    str(cache_dir),
                ]
            )
            self.assertEqual(rc4, 0)
            p4 = json.loads(out4)
            self.assertEqual(p4["cache_stats"]["compile_hits"], 0)
            self.assertEqual(p4["cache_stats"]["compile_misses"], 2)

    def test_recursive_and_no_recursive_directory_checks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m6_dir_") as tmp:
            root = Path(tmp)
            sub = root / "nested"
            sub.mkdir()
            (root / "top.py").write_text("a = 1\n", encoding="utf-8")
            (sub / "deep.py").write_text("def bad(:\n", encoding="utf-8")

            rep_no_rec = check_project(root, recursive=False)
            self.assertTrue(rep_no_rec.passed)
            self.assertEqual(rep_no_rec.files, ("top.py",))

            rep_rec = check_project(root, recursive=True)
            self.assertFalse(rep_rec.passed)
            self.assertEqual(rep_rec.files, ("nested/deep.py", "top.py"))
            self.assertEqual([d.code for d in rep_rec.errors], ["MLOG-E001"])

    def test_cli_invocation_errors_and_custom_thresholds(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_m6_err_") as tmp:
            root = Path(tmp)
            sample = root / "prog.py"
            sample.write_text("a = 1\nb = 2\nc = a + b\n", encoding="utf-8")

            # Missing path -> exit 1
            rc_missing, _, _ = self._run_cli(["check", str(root / "nope")])
            self.assertEqual(rc_missing, 1)

            # Invalid define -> exit 1
            rc_bad_def, _, _ = self._run_cli(["check", str(sample), "-D", "123BAD=1"])
            self.assertEqual(rc_bad_def, 1)

            # Invalid max-instructions -> exit 1
            rc_bad_max, _, _ = self._run_cli(
                ["check", str(sample), "--max-instructions", "0"]
            )
            self.assertEqual(rc_bad_max, 1)

            # Custom tight instruction budget triggers MLOG-B001 -> exit 2
            rc_tight, out_tight, _ = self._run_cli(
                ["check", str(sample), "--max-instructions", "2", "--format", "json"]
            )
            self.assertEqual(rc_tight, 2)
            ptight = json.loads(out_tight)
            self.assertEqual([d["code"] for d in ptight["diagnostics"]], ["MLOG-B001"])

            # Optimizer can bring code under a tight budget
            opt_file = root / "opt.py"
            opt_file.write_text(
                "x = 1\ny = x\nz = y\nprint_v = z\n",
                encoding="utf-8",
            )
            rc_opt, _, _ = self._run_cli(
                ["check", str(opt_file), "-O", "--max-instructions", "10"]
            )
            self.assertEqual(rc_opt, 0)


if __name__ == "__main__":
    unittest.main()

"""Automated parity checks for the mlog/ <-> src/ mirror and 7 protected .pyi stubs."""

import contextlib
import importlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mlog
import src
from tools import verify_ci_fast_hygiene

REPO_ROOT = Path(__file__).resolve().parent.parent
MLOG_DIR = REPO_ROOT / "mlog"
SRC_DIR = REPO_ROOT / "src"

EXPECTED_MLOG_ONLY = {"__init__.pyi", "__main__.py", "py.typed"}
EXPECTED_SRC_ONLY = {"mlog.pyi"}
EXPECTED_COMMON_DIFFS = {"__init__.py", "mlog.py"}


def _collect_package_files(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".pyi", ".typed"}
    }


class TestMirrorParity(unittest.TestCase):
    """Enforce mlog/ <-> src/ byte-for-byte mirror parity and forwarding completeness."""

    def test_file_inventory_parity(self):
        """mlog/ and src/ must contain the exact expected file sets."""
        mlog_files = _collect_package_files(MLOG_DIR)
        src_files = _collect_package_files(SRC_DIR)

        self.assertEqual(
            mlog_files - src_files,
            EXPECTED_MLOG_ONLY,
            "Unexpected file(s) present only in mlog/ (missing src/ mirror?)",
        )
        self.assertEqual(
            src_files - mlog_files,
            EXPECTED_SRC_ONLY,
            "Unexpected file(s) present only in src/ (stale mirror file?)",
        )

    def test_common_files_byte_identical(self):
        """All common mlog/ and src/ files except __init__.py and mlog.py must match byte-for-byte."""
        mlog_files = _collect_package_files(MLOG_DIR)
        src_files = _collect_package_files(SRC_DIR)
        common = sorted(mlog_files & src_files)

        mismatched = [
            rel
            for rel in common
            if (MLOG_DIR / rel).read_bytes() != (SRC_DIR / rel).read_bytes()
        ]
        self.assertEqual(
            set(mismatched),
            EXPECTED_COMMON_DIFFS,
            f"Mirror drift detected between mlog/ and src/: {mismatched}",
        )

    def test_entry_point_mirror_parity(self):
        """mlog/__init__.py must match src/mlog.py byte-for-byte."""
        self.assertEqual(
            (MLOG_DIR / "__init__.py").read_bytes(),
            (SRC_DIR / "mlog.py").read_bytes(),
            "mlog/__init__.py and src/mlog.py have diverged",
        )

    def test_seven_protected_stubs_parity(self):
        """All 7 protected generated .pyi stubs must exist and match across mirror copies."""
        root_stub = REPO_ROOT / "mlog.pyi"
        pkg_stub = MLOG_DIR / "__init__.pyi"
        src_stub = SRC_DIR / "mlog.pyi"
        reg_mlog = MLOG_DIR / "mlog_registry.pyi"
        reg_src = SRC_DIR / "mlog_registry.pyi"
        content_mlog = MLOG_DIR / "content" / "__init__.pyi"
        content_src = SRC_DIR / "content" / "__init__.pyi"

        for stub_path in (root_stub, pkg_stub, src_stub, reg_mlog, reg_src, content_mlog, content_src):
            self.assertTrue(stub_path.is_file(), f"Missing protected stub: {stub_path}")

        self.assertEqual(root_stub.read_bytes(), pkg_stub.read_bytes(), "mlog.pyi != mlog/__init__.pyi")
        self.assertEqual(root_stub.read_bytes(), src_stub.read_bytes(), "mlog.pyi != src/mlog.pyi")
        self.assertEqual(reg_mlog.read_bytes(), reg_src.read_bytes(), "mlog_registry.pyi mirror drift")
        self.assertEqual(content_mlog.read_bytes(), content_src.read_bytes(), "content/__init__.pyi mirror drift")

    def test_src_shim_submodule_forwarding_complete(self):
        """src/__init__.py must forward every top-level mlog submodule and decompiler submodule."""
        mlog_top = {
            p.stem
            for p in MLOG_DIR.iterdir()
            if not p.name.startswith("__")
            and (p.suffix == ".py" or p.is_dir())
            and p.name != "mlog.py"
        }
        decomp_top = {
            p.stem
            for p in (MLOG_DIR / "decompiler").glob("*.py")
            if not p.name.startswith("__")
        }

        self.assertEqual(
            set(src._SUBMODULES),
            mlog_top,
            "src._SUBMODULES is out of sync with mlog/ top-level modules",
        )
        self.assertEqual(
            set(src._DECOMP_SUBMODULES),
            decomp_top,
            "src._DECOMP_SUBMODULES is out of sync with mlog/decompiler/ modules",
        )

        self.assertIs(importlib.import_module("src.mlog"), mlog)
        for mod_name in src._SUBMODULES:
            self.assertIs(
                importlib.import_module(f"src.{mod_name}"),
                importlib.import_module(f"mlog.{mod_name}"),
                f"src.{mod_name} does not forward to mlog.{mod_name}",
            )
        for sub_name in src._DECOMP_SUBMODULES:
            self.assertIs(
                importlib.import_module(f"src.decompiler.{sub_name}"),
                importlib.import_module(f"mlog.decompiler.{sub_name}"),
                f"src.decompiler.{sub_name} does not forward to mlog.decompiler.{sub_name}",
            )


VERIFIER_SCRIPT = REPO_ROOT / "tools" / "verify_ci_fast_hygiene.py"


class TestCiFastHygieneGate(unittest.TestCase):
    """Regression and adversarial tests for the CI --fast hygiene gate (F-1 through F-9)."""

    @staticmethod
    def _expected_parity_methods() -> list[str]:
        return list(unittest.defaultTestLoader.getTestCaseNames(TestMirrorParity))

    @classmethod
    def _parity_passing_lines(
        cls, *, prefix: str = "", docstring: bool = False, legacy: bool = False
    ) -> list[str]:
        lines: list[str] = []
        for method in cls._expected_parity_methods():
            suffix = "" if legacy else f".{method}"
            header = f"{method} ({prefix}test_mirror_parity.TestMirrorParity{suffix})"
            if docstring:
                lines.append(header)
                lines.append(f"Verify {method}. ... ok")
            else:
                lines.append(f"{header} ... ok")
        return lines

    @staticmethod
    def _summary_line(
        ran: int,
        passed: int,
        skipped: int = 0,
        failures: int = 0,
        errors: int = 0,
        elapsed: str = "1.00",
    ) -> str:
        return (
            f"Completed in {elapsed}s | Ran: {ran} | Passed: {passed} "
            f"| Skipped: {skipped} | Failures: {failures} | Errors: {errors}"
        )

    @staticmethod
    def _run_verifier_subprocess(log_text: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "fast-suite.log"
            log_path.write_text(log_text, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(VERIFIER_SCRIPT), str(log_path)],
                text=True,
                capture_output=True,
                cwd=REPO_ROOT,
                check=False,
            )

    def _assert_rejected(self, log_text: str, expected_substring: str, **kwargs):
        with self.assertRaises(verify_ci_fast_hygiene.HygieneVerificationError) as ctx:
            verify_ci_fast_hygiene.verify_fast_suite_log(log_text, **kwargs)
        self.assertIn(expected_substring, str(ctx.exception))

    def test_ci_workflow_invocation_and_subprocess_end_to_end(self):
        """Verify ci.yml wires run_tests.py --fast -v to the verifier CLI and test it via subprocess."""
        ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn('python run_tests.py --fast -v 2>&1 | tee "$LOG_FILE"', ci_yml)
        self.assertIn('python tools/verify_ci_fast_hygiene.py "$LOG_FILE"', ci_yml)

        discovered = unittest.defaultTestLoader.discover(
            str(REPO_ROOT / "tests"), pattern="test_mirror_parity.py"
        )
        parity_only = unittest.TestSuite()

        def _collect(suite):
            for item in suite:
                if isinstance(item, unittest.TestSuite):
                    _collect(item)
                elif item.__class__.__name__ == "TestMirrorParity":
                    parity_only.addTest(item)

        _collect(discovered)
        buf = io.StringIO()
        result = unittest.TextTestRunner(stream=buf, verbosity=2).run(parity_only)
        self.assertTrue(result.wasSuccessful(), buf.getvalue())
        expected_n = len(self._expected_parity_methods())
        self.assertEqual(expected_n, 5)
        self.assertEqual(result.testsRun, expected_n)

        log_text = (
            f"=== Running FAST TIER (Pure Python: {expected_n} tests) ===\n"
            + buf.getvalue()
            + "\n"
            + self._summary_line(expected_n, expected_n, elapsed="0.05")
            + "\n"
        )
        proc = self._run_verifier_subprocess(log_text)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"({expected_n}/{expected_n} mirror parity)", proc.stdout)

        # Confirm real CLI exits non-zero with a clear diagnostic on failure.
        bad_log = (
            "test_other (test_other.TestOther.test_other) ... ok\n"
            + self._summary_line(1, 1)
            + "\n"
        )
        bad_proc = self._run_verifier_subprocess(bad_log)
        self.assertNotEqual(bad_proc.returncode, 0)
        self.assertIn("CI --fast hygiene verification failed", bad_proc.stderr)

    def test_accepts_prefixed_unprefixed_legacy_ansi_and_interleaved_stdout(self):
        """Accept legitimate tests./unprefixed/legacy formats, CRLF, ANSI codes, and interleaved stdout."""
        n = len(self._expected_parity_methods())
        summary = self._summary_line(n, n)

        variants = [
            "\n".join(self._parity_passing_lines(prefix="tests.", docstring=True)),
            "\n".join(self._parity_passing_lines(prefix="", docstring=False)),
            "\n".join(self._parity_passing_lines(prefix="", legacy=True)),
            "\n".join(self._parity_passing_lines(prefix="tests.", legacy=True)),
            "\r\n".join(self._parity_passing_lines(prefix="", docstring=True)),
            "\n".join(
                f"\x1b[32m{line}\x1b[0m"
                for line in self._parity_passing_lines(prefix="", docstring=False)
            ),
        ]
        for body in variants:
            res = verify_ci_fast_hygiene.verify_fast_suite_log(f"{body}\n{summary}\n")
            self.assertEqual(res.parity_passed, n)
            self.assertEqual(res.parity_expected, n)

        # Interleaved stdout/stderr printed mid-test before standalone "ok" (as CLI tests do).
        interleaved = "\n".join(
            [
                *self._parity_passing_lines(),
                "test_cli (test_public_api_contracts.TestCli.test_cli) ... Validation error: missing",
                "Compilation error: expected failure in fixture",
                "ok",
                self._summary_line(n + 1, n + 1),
            ]
        )
        res = verify_ci_fast_hygiene.verify_fast_suite_log(interleaved)
        self.assertEqual(res.passed, n + 1)

    def test_f1_rejects_multiline_docstring_leaked_skips(self):
        """F-1: Detect leaked Mindustry/JVM skips across complete multiline unittest records."""
        parity = self._parity_passing_lines()
        n = len(parity) + 1

        # BYPASS_2: Keyword appears only on header line 1; skip reason on line 2 is generic.
        bypass_2 = "\n".join(
            [
                *parity,
                "test_mindustry_runtime (test_mindustry_leak.TestMindustryLeak.test_mindustry_runtime)",
                "Verify runtime behavior. ... skipped 'not available in this env'",
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(bypass_2, "Mindustry-dependent test(s) leaked into --fast")

        # Multi-line docstring where prohibited keyword appears on a middle description line.
        multiline_doc = "\n".join(
            [
                *parity,
                "test_behavior (test_generic.TestGeneric.test_behavior)",
                "Requires JVM harness for verification.",
                "Continuation text. ... skipped 'unavailable'",
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(multiline_doc, "Mindustry-dependent test(s) leaked into --fast")

        # Keyword appears only in docstring line ("logicids.dat").
        doc_keyword = "\n".join(
            [
                *parity,
                "test_assets (test_generic.TestGeneric.test_assets)",
                "Checks logicids.dat table alignment. ... skipped 'missing asset'",
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(doc_keyword, "Mindustry-dependent test(s) leaked into --fast")

        # Live unittest.TextTestRunner(verbosity=2) output for a docstring-bearing skipped test.
        class TestMindustryLeakLive(unittest.TestCase):
            @unittest.skip("not available in this env")
            def test_mindustry_runtime(self):
                """Verify runtime behavior."""

        TestMindustryLeakLive.__module__ = "test_mindustry_leak"
        TestMindustryLeakLive.__qualname__ = "TestMindustryLeakLive"
        buf = io.StringIO()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestMindustryLeakLive)
        unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
        live_leaked = "\n".join(
            [
                *parity,
                buf.getvalue().split("\n\n---")[0].strip(),
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(live_leaked, "Mindustry-dependent test(s) leaked into --fast")

        # NEW-1: Docstring containing " ... " + stdout output before skipTest().
        class TestEllipsisDocWithPrintSkip(unittest.TestCase):
            def test_rt(self):
                """Checks A ... Mindustry JVM runtime."""
                print()
                self.skipTest("not available")

        TestEllipsisDocWithPrintSkip.__module__ = "test_generic"
        TestEllipsisDocWithPrintSkip.__qualname__ = "TestGeneric"
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            unittest.TextTestRunner(stream=buf2, verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(TestEllipsisDocWithPrintSkip)
            )
        live_ellipsis_skip = "\n".join(
            [
                *parity,
                buf2.getvalue().split("\n\n---")[0].strip(),
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(
            live_ellipsis_skip, "Mindustry-dependent test(s) leaked into --fast"
        )

    def test_f2_rejects_arbitrary_package_prefixes_and_mismatched_suffixes(self):
        """F-2: Reject arbitrary package prefixes and mismatched method suffixes."""
        methods = self._expected_parity_methods()
        n = len(methods)

        bad_prefixes = [
            "evil.fake.",
            "evil.",
            "tests.evil.",
            "pkg.sub.",
        ]
        for bad_prefix in bad_prefixes:
            with self.subTest(bad_prefix=bad_prefix):
                log = "\n".join(
                    [
                        *self._parity_passing_lines(prefix=bad_prefix),
                        self._summary_line(n, n),
                    ]
                )
                self._assert_rejected(log, "Disallowed or malformed test identifier(s)")

        # Legacy 3-part spoof with arbitrary prefix (evil.test_mirror_parity.TestMirrorParity).
        legacy_spoof = "\n".join(
            [
                *(
                    f"{m} (evil.test_mirror_parity.TestMirrorParity) ... ok"
                    for m in methods
                ),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(legacy_spoof, "Disallowed or malformed test identifier(s)")

        # Mismatched trailing method name in qualifier.
        mismatched_suffix = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.test_other) ... ok",
                *(
                    f"{m} (test_mirror_parity.TestMirrorParity.{m}) ... ok"
                    for m in methods[1:]
                ),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(mismatched_suffix, "Disallowed or malformed test identifier(s)")

        # Arbitrary prefix on a non-parity test must also be rejected.
        bad_non_parity = "\n".join(
            [
                *self._parity_passing_lines(),
                "test_extra (evil.pkg.test_other.TestOther.test_extra) ... ok",
                self._summary_line(n + 1, n + 1),
            ]
        )
        self._assert_rejected(bad_non_parity, "Disallowed or malformed test identifier(s)")

    def test_f3_anchored_summary_and_count_consistency(self):
        """F-3: Enforce anchored, unique, internally consistent, and record-matched summaries."""
        parity = self._parity_passing_lines()
        n = len(parity)

        # BYPASS_8: Embedded summary inside another line.
        embedded = "\n".join([*parity, f"INFO: {self._summary_line(n, n)}"])
        self._assert_rejected(embedded, "Could not parse anchored run_tests.py --fast summary line")

        # BYPASS_6: Spoofed passing summary appended after a real failing summary.
        duplicate_summary = "\n".join(
            [
                *parity,
                self._summary_line(n, n - 1, failures=1),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(duplicate_summary, "Expected exactly 1 summary line, found 2")

        # BYPASS_7: Arithmetic mismatch (Ran: 1 | Passed: 999).
        bad_math = "\n".join([*parity, self._summary_line(1, 999)])
        self._assert_rejected(bad_math, "fewer than expected mirror parity")

        bad_math_large = "\n".join([*parity, self._summary_line(10, 999)])
        self._assert_rejected(bad_math_large, "Inconsistent summary counts")

        # Fabricated success summary without corresponding passing records.
        fabricated = "\n".join([*parity, self._summary_line(1519, 1519)])
        self._assert_rejected(fabricated, "Parsed test records (5) do not match summary Ran count (1519)")

        # NEW-5: Unicode decimal digits (\u0665 = Arabic-Indic 5) must not parse as ASCII counts.
        unicode_digits = "\n".join(
            [
                *parity,
                "Completed in 1.00s | Ran: \u0665 | Passed: \u0665 | Skipped: 0 | Failures: 0 | Errors: 0",
            ]
        )
        self._assert_rejected(
            unicode_digits, "Could not parse anchored run_tests.py --fast summary line"
        )

        # NEW-4: OK (unexpected successes=1) footer must be rejected.
        ok_unexp = "\n".join(
            [
                *parity,
                "-" * 70,
                f"Ran {n} tests in 0.100s",
                "",
                "OK (unexpected successes=1)",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(ok_unexp, "unexpected successes (1)")

        # NEW-4: Missing unittest footer is rejected when require_unittest_footer=True (CLI mode).
        no_footer = "\n".join([*parity, self._summary_line(n, n)])
        self._assert_rejected(
            no_footer,
            "Missing required unittest 'Ran N tests in ...' footer",
            require_unittest_footer=True,
        )

        # Zero tests ran.
        zero_ran = self._summary_line(0, 0)
        self._assert_rejected(zero_ran, "Summary reported zero tests ran")

        # Non-zero failures/errors in summary.
        summary_fail = "\n".join([*parity, self._summary_line(n + 1, n, failures=1)])
        self._assert_rejected(summary_fail, "Summary reported non-zero failures/errors")

        # Discovered banner disagrees with summary Ran count.
        bad_banner = "\n".join(
            [
                f"=== Running FAST TIER (Pure Python: {n + 3} tests) ===",
                *parity,
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(bad_banner, "Discovered test count")

        # unittest "Ran N tests" line disagrees with summary Ran count.
        bad_ran = "\n".join(
            [
                *parity,
                "-" * 70,
                f"Ran {n + 2} tests in 0.100s",
                "",
                "OK",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(bad_ran, "does not match summary Ran count")

        # unittest "OK (skipped=2)" disagrees with summary Skipped: 0.
        bad_ok_skip = "\n".join(
            [
                *parity,
                "-" * 70,
                f"Ran {n} tests in 0.100s",
                "",
                "OK (skipped=2)",
                self._summary_line(n, n, skipped=0),
            ]
        )
        self._assert_rejected(bad_ok_skip, "unittest OK footer skipped count (2) does not match")

        # unittest FAILED footer.
        failed_footer = "\n".join(
            [
                *parity,
                "-" * 70,
                f"Ran {n} tests in 0.100s",
                "",
                "FAILED (failures=1)",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(failed_footer, "unittest reported FAILED footer")

        # Record appearing after Completed in ... summary line.
        trailing_record = "\n".join(
            [
                *parity[:-1],
                self._summary_line(n, n),
                parity[-1],
            ]
        )
        self._assert_rejected(trailing_record, "appeared after summary line")

    def test_f4_rejects_missing_duplicate_and_conflicting_parity_records(self):
        """F-4: Reject missing, partial, duplicated, skipped, failed, errored, or subtest-failed parity tests."""
        methods = self._expected_parity_methods()
        n = len(methods)

        # 1. Missing all mirror parity tests.
        missing_all = "\n".join(
            [
                *(
                    f"test_other_{i} (test_compiler.TestCompiler.test_other_{i}) ... ok"
                    for i in range(n)
                ),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(missing_all, "Mirror parity test(s) did not pass")

        # 2. Stray docstring mention must not satisfy parity requirement.
        spoofed_doc = "\n".join(
            [
                *(
                    f"test_other_{i} (test_other.TestOther.test_other_{i})\n"
                    f"mentions test_mirror_parity.TestMirrorParity.{methods[i]} ... ok"
                    for i in range(n)
                ),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(spoofed_doc, "Mirror parity test(s) did not pass")

        # 3. One parity test skipped instead of passing.
        skipped_one = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... skipped 'disabled'",
                *(
                    f"{m} (test_mirror_parity.TestMirrorParity.{m}) ... ok"
                    for m in methods[1:]
                ),
                self._summary_line(n, n - 1, skipped=1),
            ]
        )
        self._assert_rejected(skipped_one, "Conflicting non-passing mirror parity record(s)")

        # 4. BYPASS_5: Parity test skipped AND spoofed as ok.
        skip_and_ok = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... skipped 'disabled'",
                *self._parity_passing_lines(),
                self._summary_line(n + 1, n, skipped=1),
            ]
        )
        self._assert_rejected(skip_and_ok, "Conflicting non-passing mirror parity record(s)")

        # 5. BYPASS_10: Parity test ERROR AND spoofed as ok.
        err_and_ok = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... ERROR",
                *self._parity_passing_lines(),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(err_and_ok, "Failing, errored, or subtest-failed record(s)")

        # 6. Parity test FAIL AND spoofed as ok.
        fail_and_ok = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... FAIL",
                *self._parity_passing_lines(),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(fail_and_ok, "Failing, errored, or subtest-failed record(s)")

        # 7. BYPASS_12: Live unittest subTest failure on a parity-shaped test + spoofed ok.
        class TestSubFail(unittest.TestCase):
            def test_file_inventory_parity(self):
                with self.subTest(i=1):
                    self.fail("subtest failure")

        TestSubFail.__module__ = "test_mirror_parity"
        TestSubFail.__qualname__ = "TestMirrorParity"
        buf = io.StringIO()
        unittest.TextTestRunner(stream=buf, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(TestSubFail)
        )
        subtest_block = buf.getvalue().split("\n\n===")[0].strip()
        subtest_log = "\n".join(
            [
                subtest_block,
                *self._parity_passing_lines(),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(subtest_log, "Failing, errored, or subtest-failed record(s)")

        # 8. Duplicate passing mirror parity record.
        duplicate_parity = "\n".join(
            [
                *self._parity_passing_lines(),
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... ok",
                self._summary_line(n + 1, n + 1),
            ]
        )
        self._assert_rejected(duplicate_parity, "Duplicate mirror parity test record(s)")

        # 9. Parity test marked expected failure.
        xfail_parity = "\n".join(
            [
                f"{methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]}) ... expected failure",
                *(
                    f"{m} (test_mirror_parity.TestMirrorParity.{m}) ... ok"
                    for m in methods[1:]
                ),
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(xfail_parity, "Conflicting non-passing mirror parity record(s)")

        # 10. Error section header naming parity test.
        err_header = "\n".join(
            [
                *self._parity_passing_lines(),
                f"ERROR: {methods[0]} (test_mirror_parity.TestMirrorParity.{methods[0]})",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(err_header, "Error/failure section header(s) present")

    def test_f5_javascript_allowed_vs_standalone_java_and_javac_rejected(self):
        """F-5: Allow 'javascript' non-JVM skips while rejecting standalone 'java'/'javac'/'jvm'/'mindustry'/'logicids'."""
        parity = self._parity_passing_lines()
        n = len(parity) + 1

        # Legitimate non-JVM skip mentioning "javascript" (BYPASS_18 false-positive regression).
        for js_reason in ("javascript tool not installed", "JavaScript linter missing"):
            with self.subTest(js_reason=js_reason):
                js_log = "\n".join(
                    [
                        *parity,
                        f"test_js_lint (test_tools.TestTools.test_js_lint) ... skipped '{js_reason}'",
                        self._summary_line(n, len(parity), skipped=1),
                    ]
                )
                res = verify_ci_fast_hygiene.verify_fast_suite_log(js_log)
                self.assertEqual(res.skipped, 1)
                self.assertEqual(res.passed, len(parity))

        # Prohibited standalone Java/javac/JVM/Mindustry/logicids/JDK skips must be rejected.
        prohibited_cases = [
            "test_a (test_fake.TestFake.test_a) ... skipped 'java not available'",
            "test_b (test_fake.TestFake.test_b) ... skipped 'Java 21 required'",
            "test_c (test_fake.TestFake.test_c) ... skipped 'javac not available'",
            "test_d (test_fake.TestFake.test_d) ... skipped 'JAVAC missing'",
            "test_e (test_fake.TestFake.test_e) ... skipped 'java-21 unavailable'",
            "test_e2 (test_fake.TestFake.test_e2) ... skipped 'java21 unavailable'",
            "test_e3 (test_fake.TestFake.test_e3) ... skipped 'javac21 unavailable'",
            "test_e4 (test_fake.TestFake.test_e4) ... skipped 'openjdk not installed'",
            "test_e5 (test_fake.TestFake.test_e5) ... skipped 'JDK 21 missing'",
            "test_e6 (test_fake.TestFake.test_e6) ... skipped 'JRE unavailable'",
            "test_java_runtime (test_fake.TestFake.test_java_runtime) ... skipped 'not installed'",
            "test_f (test_fake.TestFake.test_f) ... skipped 'Mindustry JVM not available'",
            "test_g (test_fake.TestFake.test_g) ... skipped 'logicids.dat missing'",
            "test_h (test_fake.TestJvmBridge.test_h) ... skipped 'missing dependency'",
        ]
        for skip_line in prohibited_cases:
            with self.subTest(skip_line=skip_line):
                leaked = "\n".join(
                    [
                        *parity,
                        skip_line,
                        self._summary_line(n, len(parity), skipped=1),
                    ]
                )
                self._assert_rejected(leaked, "Mindustry-dependent test(s) leaked into --fast")

    def test_f6_accepts_test_names_without_underscores(self):
        """F-6: Accept valid unittest method names without underscores (live and synthetic)."""
        # Live unittest execution of method names without underscores.
        class TestNoUnderscoreLive(unittest.TestCase):
            def testnounderscore(self):
                """No underscore method."""

            def test1(self):
                pass

        TestNoUnderscoreLive.__module__ = "test_nounderscore"
        TestNoUnderscoreLive.__qualname__ = "TestNoUnderscoreLive"
        buf = io.StringIO()
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestNoUnderscoreLive)
        result = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(result.testsRun, 2)

        parity = self._parity_passing_lines()
        body = buf.getvalue().split("\n\n---")[0].strip()
        log_with_extra = "\n".join(
            [
                *parity,
                body,
                self._summary_line(len(parity) + 2, len(parity) + 2),
            ]
        )
        res = verify_ci_fast_hygiene.verify_fast_suite_log(log_with_extra)
        self.assertEqual(res.passed, len(parity) + 2)

        # Also accept underscore-free names inside expected_parity itself (prefixed and unprefixed).
        for prefix in ("", "tests."):
            with self.subTest(prefix=prefix):
                custom_log = "\n".join(
                    [
                        f"testnounderscore ({prefix}test_mirror_parity.TestMirrorParity.testnounderscore)",
                        "Checks parity without underscore. ... ok",
                        f"test1 ({prefix}test_mirror_parity.TestMirrorParity.test1) ... ok",
                        self._summary_line(2, 2),
                    ]
                )
                res_custom = verify_ci_fast_hygiene.verify_fast_suite_log(
                    custom_log,
                    expected_parity={"testnounderscore", "test1"},
                )
                self.assertEqual(res_custom.parity_passed, 2)

    def test_f7_rejects_generic_setup_class_and_setup_module_skips(self):
        """F-7: Reject generic setUpClass/setUpModule skips and JVM_TEST_MODULES skips even without keywords."""
        parity = self._parity_passing_lines()
        n = len(parity)

        fixture_skip_lines = [
            # BYPASS_4 & BYPASS_24 (JVM module names, generic skip reasons).
            "setUpClass (test_tier3_runtime.TestRuntime) ... skipped 'harness unavailable'",
            "setUpModule (test_tier4_world_state) ... skipped 'harness unavailable'",
            # Completely generic module/class names AND generic skip reasons.
            "setUpClass (test_generic.TestGeneric) ... skipped 'not ready'",
            "setUpModule (test_generic) ... skipped 'environment disabled'",
            "setUpClass (tests.test_generic.TestGeneric) ... skipped 'disabled'",
            "setUpModule (tests.test_generic) ... skipped 'disabled'",
        ]
        for fixture_line in fixture_skip_lines:
            with self.subTest(fixture_line=fixture_line):
                # Note: setUpClass/setUpModule skips increment Skipped without incrementing Ran.
                log = "\n".join(
                    [
                        *parity,
                        fixture_line,
                        self._summary_line(n + 1, n, skipped=1),
                    ]
                )
                self._assert_rejected(log, "Prohibited fixture-level skip/record(s)")

        # Live unittest setUpClass SkipTest output.
        class TestGenericFixtureSkip(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise unittest.SkipTest("not ready")

            def test_skipped(self):
                pass

        TestGenericFixtureSkip.__module__ = "test_generic_fixture"
        TestGenericFixtureSkip.__qualname__ = "TestGenericFixtureSkip"
        buf = io.StringIO()
        unittest.TextTestRunner(stream=buf, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(TestGenericFixtureSkip)
        )
        live_fixture_line = buf.getvalue().splitlines()[0]
        live_log = "\n".join(
            [
                *parity,
                live_fixture_line,
                self._summary_line(n + 1, n, skipped=1),
            ]
        )
        self._assert_rejected(live_log, "Prohibited fixture-level skip/record(s)")

        # Method-level skip in a JVM_TEST_MODULES module with generic reason.
        jvm_mod_generic_skip = "\n".join(
            [
                *parity,
                "test_behavior (test_tier3_runtime.TestRuntime.test_behavior) ... skipped 'unavailable'",
                self._summary_line(n + 1, n, skipped=1),
            ]
        )
        self._assert_rejected(
            jvm_mod_generic_skip, "Mindustry-dependent test(s) leaked into --fast"
        )

        # NEW-7: Even a passing record from JVM_TEST_MODULES or synthetic fixture ok is rejected.
        jvm_mod_passing = "\n".join(
            [
                *parity,
                "test_behavior (test_tier3_runtime.TestRuntime.test_behavior) ... ok",
                self._summary_line(n + 1, n + 1),
            ]
        )
        self._assert_rejected(
            jvm_mod_passing, "Mindustry-dependent test(s) leaked into --fast (JVM_TEST_MODULES)"
        )
        fixture_ok = "\n".join(
            [
                *parity,
                "setUpClass (test_generic.TestGeneric) ... ok",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(fixture_ok, "Prohibited fixture-level skip/record(s)")

        # NEW-3(b,c): Legitimate non-parity skipped subTest with bracketed label is accepted.
        class TestSubtestSkipLive(unittest.TestCase):
            def test_sub_skip(self):
                with self.subTest(msg="foo (bar)", i=1):
                    self.skipTest("Pyright not installed")

        TestSubtestSkipLive.__module__ = "test_subtest_benign"
        TestSubtestSkipLive.__qualname__ = "TestSubtestSkipLive"
        buf_sub = io.StringIO()
        unittest.TextTestRunner(stream=buf_sub, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(TestSubtestSkipLive)
        )
        sub_body = buf_sub.getvalue().split("\n\n---")[0].strip()
        benign_sub_log = "\n".join(
            [
                *parity,
                sub_body,
                "-" * 70,
                f"Ran {n + 1} tests in 0.010s",
                "",
                "OK (skipped=1)",
                self._summary_line(n + 1, n, skipped=1),
            ]
        )
        res_sub = verify_ci_fast_hygiene.verify_fast_suite_log(
            benign_sub_log, require_unittest_footer=True
        )
        self.assertEqual(res_sub.skipped, 1)
        self.assertEqual(res_sub.passed, n)

    def test_f8_case_insensitive_skip_detection(self):
        """F-8: Detect skipped outcomes regardless of case (SKIPPED, Skipped, sKiPpEd)."""
        parity = self._parity_passing_lines()
        n = len(parity) + 1

        # BYPASS_14 and case variants.
        for skip_token, reason in (
            ("SKIPPED", "'Mindustry JVM missing'"),
            ("Skipped", "'javac missing'"),
            ("sKiPpEd", "'java runtime unavailable'"),
        ):
            with self.subTest(skip_token=skip_token):
                log = "\n".join(
                    [
                        *parity,
                        f"test_leaked (test_fake.TestFake.test_leaked) ... {skip_token} {reason}",
                        self._summary_line(n, len(parity), skipped=1),
                    ]
                )
                self._assert_rejected(log, "Mindustry-dependent test(s) leaked into --fast")

        # Case-insensitive fixture skip.
        fixture_upper = "\n".join(
            [
                *parity,
                "setUpClass (test_generic.TestGeneric) ... SKIPPED 'not ready'",
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        self._assert_rejected(fixture_upper, "Prohibited fixture-level skip/record(s)")

        # Non-Mindustry uppercase SKIPPED is properly counted as skipped (not silently dropped).
        benign_upper = "\n".join(
            [
                *parity,
                "test_pyright (test_packaging_and_wheel.TestPkg.test_pyright) ... SKIPPED 'Pyright missing'",
                self._summary_line(n, len(parity), skipped=1),
            ]
        )
        res = verify_ci_fast_hygiene.verify_fast_suite_log(benign_upper)
        self.assertEqual(res.skipped, 1)

    def test_rejects_malformed_unterminated_and_spoofed_records(self):
        """Reject unterminated records, dangling skip lines, stdout-spoofed parity lines, and fake separators."""
        parity = self._parity_passing_lines()
        n = len(parity)

        # Unterminated docstring header before summary.
        unterminated_doc = "\n".join(
            [
                *parity,
                "test_dangling (test_other.TestOther.test_dangling)",
                "Docstring without outcome",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(unterminated_doc, "Malformed or unterminated test record(s)")

        # Unterminated record with interleaved noise and no final "ok".
        unterminated_noise = "\n".join(
            [
                *parity,
                "test_dangling (test_other.TestOther.test_dangling) ... printing noise",
                "still printing",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(unterminated_noise, "Malformed or unterminated test record(s)")

        # Spoofed parity pass inside another test's interleaved stdout noise.
        spoofed_in_stdout = "\n".join(
            [
                *parity[:-1],
                f"test_other (test_other.TestOther.test_other) ... {parity[-1]}",
                "ok",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(spoofed_in_stdout, "Mirror parity test(s) did not pass")

        # Dangling unattributed "... skipped" line.
        dangling_skip = "\n".join(
            [
                *parity,
                "stray text ... skipped 'Mindustry missing'",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(dangling_skip, "Malformed or unattributed skip line(s)")

        # Fake 70-char '=' separator trying to mask a failure or skip.
        fake_sep = "\n".join(
            [
                *parity,
                "=" * 70,
                "test_hidden (test_other.TestOther.test_hidden) ... FAIL",
                self._summary_line(n, n),
            ]
        )
        self._assert_rejected(fake_sep, "Error/failure section header(s) present")

        # Duplicate non-parity test record.
        dup_non_parity = "\n".join(
            [
                *parity,
                "test_dup (test_other.TestOther.test_dup) ... ok",
                "test_dup (test_other.TestOther.test_dup) ... ok",
                self._summary_line(n + 2, n + 2),
            ]
        )
        self._assert_rejected(dup_non_parity, "Duplicate test record(s) detected")

        # CLI main() error handling for missing file and invalid argument count.
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            self.assertEqual(verify_ci_fast_hygiene.main([]), 2)
            self.assertEqual(
                verify_ci_fast_hygiene.main(["/nonexistent/path/fast-suite.log"]), 1
            )
        self.assertIn("Usage:", stderr_buf.getvalue())
        self.assertIn("could not read", stderr_buf.getvalue())


if __name__ == "__main__":
    unittest.main()

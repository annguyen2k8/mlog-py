"""Automated parity checks for the mlog/ <-> src/ mirror and 7 protected .pyi stubs."""

import importlib
import io
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import mlog
import src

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


def _extract_ci_fast_hygiene_script() -> str:
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    match = re.search(
        r"python - \"\$LOG_FILE\" <<'PY'\n(.*?)\n([ \t]*)PY\b",
        ci_yml,
        re.DOTALL,
    )
    if not match:
        raise AssertionError(
            "Could not find --fast hygiene verification script in .github/workflows/ci.yml"
        )
    return textwrap.dedent(match.group(1))


class TestCiFastHygieneGate(unittest.TestCase):
    """Regression tests for the .github/workflows/ci.yml --fast hygiene gate."""

    @staticmethod
    def _run_gate(log_text: str) -> subprocess.CompletedProcess[str]:
        script = _extract_ci_fast_hygiene_script()
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "fast-suite.log"
            log_path.write_text(log_text, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-", str(log_path)],
                input=script,
                text=True,
                capture_output=True,
                cwd=REPO_ROOT,
                check=False,
            )

    @staticmethod
    def _expected_parity_methods() -> list[str]:
        return list(unittest.defaultTestLoader.getTestCaseNames(TestMirrorParity))

    def test_accepts_live_unittest_discover_output(self):
        """CI gate must accept real unittest.discover('tests') verbose output."""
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
        self.assertEqual(result.testsRun, len(self._expected_parity_methods()))

        log_text = (
            buf.getvalue()
            + f"\nCompleted in 0.05s | Ran: {result.testsRun} | Passed: {result.testsRun} "
            "| Skipped: 0 | Failures: 0 | Errors: 0\n"
        )
        proc = self._run_gate(log_text)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected_n = len(self._expected_parity_methods())
        self.assertIn(f"({expected_n}/{expected_n} mirror parity)", proc.stdout)

    def test_accepts_prefixed_and_unprefixed_unittest_formats(self):
        """CI gate must match unittest output with or without package prefixes/docstrings."""
        methods = self._expected_parity_methods()
        n = len(methods)
        summary = (
            f"\nCompleted in 1.00s | Ran: {n} | Passed: {n} "
            "| Skipped: 0 | Failures: 0 | Errors: 0\n"
        )

        variants = [
            # Package-prefixed with docstrings (e.g. python -m unittest tests.test_mirror_parity -v)
            "\n".join(
                f"{m} (tests.test_mirror_parity.TestMirrorParity.{m})\nDocstring line. ... ok"
                for m in methods
            ),
            # Unprefixed without docstrings
            "\n".join(
                f"{m} (test_mirror_parity.TestMirrorParity.{m}) ... ok" for m in methods
            ),
            # Legacy class-only suffix format
            "\n".join(
                f"{m} (test_mirror_parity.TestMirrorParity) ... ok" for m in methods
            ),
        ]
        for body in variants:
            proc = self._run_gate(body + summary)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_rejects_missing_partial_skipped_or_spoofed_mirror_parity(self):
        """CI gate must fail if mirror parity tests are missing, skipped, or only mentioned in text."""
        methods = self._expected_parity_methods()
        n = len(methods)

        # 1. Generic passing tests only, no mirror parity tests.
        missing_log = (
            "test_other (test_compiler.TestCompiler.test_other) ... ok\n"
            "Completed in 1.00s | Ran: 1510 | Passed: 1510 | Skipped: 0 | Failures: 0 | Errors: 0\n"
        )
        proc = self._run_gate(missing_log)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Mirror parity test(s) did not pass", proc.stderr)

        # 2. One mirror parity test skipped instead of ok.
        skipped_one = "\n".join(
            f"{m} (test_mirror_parity.TestMirrorParity.{m})\nDoc line. ... "
            + ("skipped 'disabled'" if i == 0 else "ok")
            for i, m in enumerate(methods)
        )
        skipped_log = (
            f"{skipped_one}\n"
            f"Completed in 1.00s | Ran: {n} | Passed: {n - 1} | Skipped: 1 | Failures: 0 | Errors: 0\n"
        )
        proc = self._run_gate(skipped_log)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(methods[0], proc.stderr)

        # 3. Stray substring mention in an unrelated test line must not satisfy the gate.
        spoofed_log = (
            "test_other (test_other.TestOther.test_other)\n"
            "mentions test_mirror_parity.TestMirrorParity in docstring ... ok\n"
            "Completed in 1.00s | Ran: 1 | Passed: 1 | Skipped: 0 | Failures: 0 | Errors: 0\n"
        )
        proc = self._run_gate(spoofed_log)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Mirror parity test(s) did not pass", proc.stderr)

    def test_rejects_leaked_jvm_and_javac_skips(self):
        """CI gate must fail when Mindustry/JVM/javac skips leak into --fast."""
        methods = self._expected_parity_methods()
        parity_body = "\n".join(
            f"{m} (test_mirror_parity.TestMirrorParity.{m}) ... ok" for m in methods
        )
        n = len(methods) + 1
        for reason in ("Mindustry JVM not available", "javac not available"):
            leaked_log = (
                f"{parity_body}\n"
                f"test_leaked (test_fake.TestFake.test_leaked) ... skipped '{reason}'\n"
                f"Completed in 1.00s | Ran: {n} | Passed: {len(methods)} "
                "| Skipped: 1 | Failures: 0 | Errors: 0\n"
            )
            proc = self._run_gate(leaked_log)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Mindustry-dependent test(s) leaked into --fast", proc.stderr)


if __name__ == "__main__":
    unittest.main()

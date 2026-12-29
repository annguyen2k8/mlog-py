"""Tests for tools/sync_src_mirror.py and M1 mirror/PEP 604 policies."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import sync_src_mirror

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = REPO_ROOT / "tools" / "sync_src_mirror.py"


def _make_mini_repo(root: Path) -> None:
    """Create a minimal valid mlog/ <-> src/ repository tree."""
    (root / "mlog" / "decompiler").mkdir(parents=True)
    (root / "src" / "decompiler").mkdir(parents=True)

    init_py = b'"""Package entrypoint."""\n__version__ = "0.13.0"\n'
    init_pyi = b"__version__: str\n"
    mod_a = b"def helper() -> int | None:\n    return 1\n"
    dec_a = b"def parse() -> str | None:\n    return None\n"
    shim = (
        '"""Shim."""\n'
        "_SUBMODULES = (\n"
        '    "alpha",\n'
        '    "decompiler",\n'
        ")\n"
        "_DECOMP_SUBMODULES = (\n"
        '    "parser",\n'
        ")\n"
    )

    (root / "mlog" / "__init__.py").write_bytes(init_py)
    (root / "mlog" / "__init__.pyi").write_bytes(init_pyi)
    (root / "mlog" / "__main__.py").write_bytes(b"print('hi')\n")
    (root / "mlog" / "py.typed").write_bytes(b"")
    (root / "mlog" / "mlog.py").write_bytes(b"from . import *\n")
    (root / "mlog" / "alpha.py").write_bytes(mod_a)
    (root / "mlog" / "decompiler" / "__init__.py").write_bytes(b"")
    (root / "mlog" / "decompiler" / "parser.py").write_bytes(dec_a)

    (root / "mlog.pyi").write_bytes(init_pyi)
    (root / "src" / "__init__.py").write_text(shim, encoding="utf-8")
    (root / "src" / "mlog.py").write_bytes(init_py)
    (root / "src" / "mlog.pyi").write_bytes(init_pyi)
    (root / "src" / "alpha.py").write_bytes(mod_a)
    (root / "src" / "decompiler" / "__init__.py").write_bytes(b"")
    (root / "src" / "decompiler" / "parser.py").write_bytes(dec_a)


class TestSyncSrcMirror(unittest.TestCase):
    """Verify --check and --write behaviors of tools/sync_src_mirror.py."""

    def test_real_repo_check_passes(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("Mirror parity OK", proc.stdout)

    def test_ci_wires_mirror_check_and_pyproject_has_no_up007_up045_ignores(
        self,
    ) -> None:
        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("python tools/sync_src_mirror.py --check", ci_text)
        self.assertIn("mypy mlog", ci_text)

        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertNotIn('"UP007"', pyproject_text)
        self.assertNotIn('"UP045"', pyproject_text)

    def test_check_passes_on_clean_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_mini_repo(root)
            report = sync_src_mirror.check_mirror(root)
            self.assertTrue(report.ok, report)

    def test_detects_and_fixes_drift_missing_stale_root_stub_and_shim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_mini_repo(root)

            # 1. Drift in a common module
            (root / "mlog" / "alpha.py").write_bytes(b"VALUE: int | None = 42\n")
            # 2. New module in mlog/ and decompiler/ (missing mirror + shim drift)
            (root / "mlog" / "beta_mod.py").write_bytes(b"X = 1\n")
            (root / "mlog" / "decompiler" / "helper.py").write_bytes(b"Y = 2\n")
            # 3. Root stub and entry-point drift
            (root / "mlog" / "__init__.py").write_bytes(b'__version__ = "0.13.1"\n')
            (root / "mlog" / "__init__.pyi").write_bytes(b"__version__: str\nX: int\n")
            # 4. Stale orphan file in src/
            (root / "src" / "orphan" / "old.py").parent.mkdir(parents=True)
            (root / "src" / "orphan" / "old.py").write_bytes(b"OLD = True\n")

            before = sync_src_mirror.check_mirror(root)
            self.assertFalse(before.ok)
            self.assertTrue(any("src/alpha.py" in item for item in before.drifted))
            self.assertTrue(any("src/mlog.py" in item for item in before.drifted))
            self.assertTrue(any("mlog.pyi" in item for item in before.drifted))
            self.assertTrue(any("src/beta_mod.py" in item for item in before.missing))
            self.assertTrue(
                any("src/decompiler/helper.py" in item for item in before.missing)
            )
            self.assertIn("src/orphan/old.py", before.stale)
            self.assertEqual(len(before.shim_issues), 2)

            # CLI --check should exit non-zero
            rc_check = sync_src_mirror.main(["--check", "--root", str(root)])
            self.assertEqual(rc_check, 1)

            # CLI --write should repair everything
            rc_write = sync_src_mirror.main(["--write", "--root", str(root)])
            self.assertEqual(rc_write, 0)

            after = sync_src_mirror.check_mirror(root)
            self.assertTrue(after.ok, after)
            self.assertFalse((root / "src" / "orphan" / "old.py").exists())
            self.assertFalse((root / "src" / "orphan").exists())
            self.assertEqual(
                (root / "mlog.pyi").read_bytes(),
                (root / "mlog" / "__init__.pyi").read_bytes(),
            )
            shim_text = (root / "src" / "__init__.py").read_text(encoding="utf-8")
            self.assertIn('"beta_mod"', shim_text)
            self.assertIn('"helper"', shim_text)


if __name__ == "__main__":
    unittest.main()

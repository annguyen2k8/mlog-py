"""Automated parity checks for the mlog/ <-> src/ mirror and 7 protected .pyi stubs."""

import importlib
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


if __name__ == "__main__":
    unittest.main()

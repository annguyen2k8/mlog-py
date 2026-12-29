"""Differential JVM runtime fixture for Milestone AL (Mindustry v160.7 vs v160.9).

Verifies:
1. UnitAssembler block setup, linking, and @size/@type/@team sensing.
2. `sensor(..., @config)` runtime behavior across tier 0 and tier 1 plans:
   - v160.9 (default baseline): returns target UnitType name
     (`vanquish`/`quell`/`tecta` for tier 0; `conquer`/`disrupt`/`collaris` for tier 1).
   - v160.7 (`MLOG_MINDUSTRY_VERSION=v160.7` or auto-detected `v160.7` checkout): returns `null`.
3. mlog-py compiles `SensorProperty.CONFIG` and `"@config"` identically and
   LAssembler accepts the emitted program cleanly on both versions.
"""

import os
import subprocess
import unittest
from pathlib import Path

from mlog import compile_py
from mlog.content import MINDUSTRY_VERSION
from mlog.mindustry_discovery import discover
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
    validate_with_mindustry,
)

_EXPECTED_CONFIG_BY_VERSION = {
    "v160.7": {
        "tier0": {"t0": "null", "s0": "null", "m0": "null"},
        "tier1": {"t1": "null", "s1": "null", "m1": "null"},
    },
    "v160.9": {
        "tier0": {"t0": "vanquish", "s0": "quell", "m0": "tecta"},
        "tier1": {"t1": "conquer", "s1": "disrupt", "m1": "collaris"},
    },
}


_KNOWN_MINDUSTRY_SHAS = {
    "17012d61d9e4c3cbd9820d87e81c24495486ac53": "v160.7",
    "160c049424cf6f5e78b7876b3be70c1ae336b544": "v160.9",
}


def _detect_discovered_mindustry_version() -> str:
    """Detect the version of the discovered Mindustry checkout when env is unset."""
    info = discover()
    if info.core_path:
        cur = Path(info.core_path).resolve()
        for parent in (cur, *cur.parents):
            has_markers = (parent / "core" / "assets" / "logicids.dat").is_file() and (
                parent / "gradle.properties"
            ).is_file()
            if has_markers and (parent / ".git").exists():
                try:
                    proc = subprocess.run(
                        ["git", "-C", str(parent), "describe", "--tags", "--exact-match", "HEAD"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    tag = proc.stdout.strip()
                    if proc.returncode == 0 and tag in _EXPECTED_CONFIG_BY_VERSION:
                        return tag
                    sha_proc = subprocess.run(
                        ["git", "-C", str(parent), "rev-parse", "HEAD"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    sha = sha_proc.stdout.strip()
                    if sha_proc.returncode == 0 and sha in _KNOWN_MINDUSTRY_SHAS:
                        return _KNOWN_MINDUSTRY_SHAS[sha]
                except OSError:
                    break
                break
    return MINDUSTRY_VERSION


class TestMilestoneALUnitAssemblerJVM(unittest.TestCase):
    """Live JVM runtime tests for UnitAssembler linking and @config sensing."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())
        cls.expected_version = os.environ.get("MLOG_MINDUSTRY_VERSION") or _detect_discovered_mindustry_version()
        if cls.expected_version not in _EXPECTED_CONFIG_BY_VERSION:
            raise ValueError(
                f"Unsupported MLOG_MINDUSTRY_VERSION={cls.expected_version!r}; "
                f"expected one of {sorted(_EXPECTED_CONFIG_BY_VERSION)}"
            )

    def test_unit_assembler_config_tier0_and_tier1_jvm(self):
        py_tier0 = """
from mlog import sensor, SensorProperty, stop
t0 = sensor(tankassembler1, SensorProperty.CONFIG)
s0 = sensor(shipassembler1, "@config")
m0 = sensor(mechassembler1, "config")
ts = sensor(tankassembler1, "@size")
tt = sensor(tankassembler1, "@type")
stop()
"""
        py_tier1 = """
from mlog import sensor, SensorProperty, stop
t1 = sensor(tankassembler1, SensorProperty.CONFIG)
s1 = sensor(shipassembler1, "@config")
m1 = sensor(mechassembler1, "config")
ss = sensor(shipassembler1, "@size")
st = sensor(shipassembler1, "@type")
stop()
"""
        comp0 = compile_py(py_tier0)
        comp1 = compile_py(py_tier1)

        self.assertIn("sensor t0 tankassembler1 @config", comp0.mlog)
        self.assertIn("sensor s0 shipassembler1 @config", comp0.mlog)
        self.assertIn("sensor m0 mechassembler1 @config", comp0.mlog)
        self.assertIn("sensor t1 tankassembler1 @config", comp1.mlog)
        self.assertIn("sensor s1 shipassembler1 @config", comp1.mlog)
        self.assertIn("sensor m1 mechassembler1 @config", comp1.mlog)

        header0 = "# links: tankassembler1 shipassembler1 mechassembler1\n"
        header1 = (
            "# links: tankassembler1 shipassembler1 mechassembler1\n"
            "#assembler_tier: 1\n"
        )
        mlog0 = header0 + comp0.mlog
        mlog1 = header1 + comp1.mlog

        ok_v0, msg_v0, _ = validate_with_mindustry(mlog0)
        ok_v1, msg_v1, _ = validate_with_mindustry(mlog1)
        self.assertTrue(ok_v0, f"LAssembler rejected tier0 program: {msg_v0}")
        self.assertTrue(ok_v1, f"LAssembler rejected tier1 program: {msg_v1}")

        res0 = run_with_mindustry(mlog0, max_steps=100)
        res1 = run_with_mindustry(mlog1, max_steps=100)
        self.assertTrue(res0.success, res0.message)
        self.assertTrue(res1.success, res1.message)

        # Verify blocks are actually instantiated and linked on both versions.
        for res in (res0, res1):
            self.assertEqual(res.vars.get("tankassembler1"), "tank-assembler")
            self.assertEqual(res.vars.get("shipassembler1"), "ship-assembler")
            self.assertEqual(res.vars.get("mechassembler1"), "mech-assembler")
        self.assertEqual(res0.vars.get("ts"), 5.0)
        self.assertEqual(res0.vars.get("tt"), "tank-assembler")
        self.assertEqual(res1.vars.get("ss"), 5.0)
        self.assertEqual(res1.vars.get("st"), "ship-assembler")

        expected = _EXPECTED_CONFIG_BY_VERSION[self.expected_version]
        for key, value in expected["tier0"].items():
            with self.subTest(version=self.expected_version, tier=0, var=key):
                self.assertEqual(res0.vars.get(key), value)
        for key, value in expected["tier1"].items():
            with self.subTest(version=self.expected_version, tier=1, var=key):
                self.assertEqual(res1.vars.get(key), value)


if __name__ == "__main__":
    unittest.main()

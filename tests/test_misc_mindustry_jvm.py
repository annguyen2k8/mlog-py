"""Mindustry v160.7 JVM & checkout-dependent tests extracted from pure-Python suites."""

import os
import struct
import unittest

from mlog import compile_py
from mlog.content import ContentType, by_logic_id
from mlog.mindustry_discovery import discover
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


def _find_logicids_dat() -> str | None:
    """Locate Mindustry v160.7 core/assets/logicids.dat in CI or local checkout."""
    candidates: list[str] = []
    env_assets = os.environ.get("MINDUSTRY_ASSETS_PATH")
    if env_assets:
        candidates.append(os.path.join(env_assets, "logicids.dat"))
    discovered = discover()
    if discovered.assets_path:
        candidates.append(os.path.join(discovered.assets_path, "logicids.dat"))
    candidates.append(
        os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "Mindustry", "core", "assets", "logicids.dat")
        )
    )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


class TestMiscMindustryJvm(unittest.TestCase):
    """Mindustry JVM and engine-asset tests belonging to the JVM test tier."""

    def test_crit01_power_runtime_jvm(self):
        """CRIT-01: Verify runtime values of parenthesized power in Mindustry JVM."""
        if not is_mindustry_available():
            self.skipTest(get_mindustry_unavailable_reason() or "Mindustry JVM harness unavailable")
        # In Python: (2 ** 3) ** 2 = 8 ** 2 = 64
        mlog_code = compile_py("res = (2 ** 3) ** 2\n").mlog
        state = run_with_mindustry(mlog_code, max_steps=50)
        self.assertTrue(state.success, state.message)
        self.assertEqual(state.vars.get("res"), 64.0)

        # In Python: 2 ** (3 ** 2) = 2 ** 9 = 512
        mlog_code2 = compile_py("res = 2 ** (3 ** 2)\n").mlog
        state2 = run_with_mindustry(mlog_code2, max_steps=50)
        self.assertTrue(state2.success, state2.message)
        self.assertEqual(state2.vars.get("res"), 512.0)

    def test_crit02_op_land_runtime_jvm(self):
        """CRIT-02: Verify Mindustry JVM runtime evaluates land to 1.0, unlike Python 'and'."""
        if not is_mindustry_available():
            self.skipTest(get_mindustry_unavailable_reason() or "Mindustry JVM harness unavailable")
        mlog = """set a 10
set b 20
op land res a b
"""
        state = run_with_mindustry(mlog, max_steps=50)
        self.assertTrue(state.success, state.message)
        # Mindustry LExecutor: 10 != 0 && 20 != 0 -> 1.0 (Python '10 and 20' would return 20)
        self.assertEqual(state.vars.get("res"), 1.0)

    def test_runtime_execution_in_mindustry(self):
        """Verify IntEnum constants compile and execute identically on Mindustry JVM."""
        if not is_mindustry_available():
            self.skipTest("Mindustry Java runtime not available in this environment")

        code = """
from enum import IntEnum

class Counter(IntEnum):
    START = 5
    STEP = 2

c = Counter.START
c += Counter.STEP
print(c)
"""
        res = compile_py(code)
        run_res = run_with_mindustry(res.mlog)
        self.assertTrue(run_res.success, f"Mindustry execution failed: {run_res.message}")
        self.assertEqual(run_res.vars.get("c"), 7.0)
        self.assertEqual(run_res.text_buffer.strip(), "7")

    def test_logicids_dat_integrity_if_present(self):
        """Verify static content DB logic_ids match Mindustry v160.7 logicids.dat."""
        logicids_path = _find_logicids_dat()
        if logicids_path is None:
            self.skipTest("Mindustry logicids.dat asset not present")

        with open(logicids_path, "rb") as f:
            expected = {}
            for ctype in (ContentType.BLOCK, ContentType.UNIT, ContentType.ITEM, ContentType.LIQUID):
                amount = struct.unpack(">h", f.read(2))[0]
                expected[ctype] = [
                    f.read(struct.unpack(">H", f.read(2))[0]).decode("utf-8")
                    for _ in range(amount)
                ]

        for ctype, names in expected.items():
            for idx, name in enumerate(names):
                obj = by_logic_id(ctype, idx)
                self.assertIsNotNone(obj, f"Missing {ctype.value} logic_id={idx} ({name})")
                self.assertEqual(obj.name, name)  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()

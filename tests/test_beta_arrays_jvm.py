"""Mindustry v160.7 JVM execution tests for mlog.beta arrays (LocalArray, BlockArray, Array)."""

import unittest

from mlog import compile_py
from mlog.mindustry_validator import is_mindustry_available, validate_with_mindustry


class TestBetaArraysJvm(unittest.TestCase):
    """Tests executing generated mlog.beta array MLog code on Mindustry v160.7 engine."""

    def test_jvm_multi_array_execution(self):
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.7 engine not available")

        code = """
from mlog.beta import BlockArray
buf1 = BlockArray("cell1", 10, dtype=float)
buf2 = BlockArray("cell1", 20, dtype=float)

buf1[0] = 12.5
buf1[1] = 25.0
buf2[0] = buf1[0] + buf1[1]
val = buf2[0]
"""
        res = compile_py(code)
        valid, msg, _count = validate_with_mindustry(res.mlog)
        self.assertTrue(valid, f"Mindustry assembly error: {msg}")

    def test_jvm_dynamic_loop_execution(self):
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.7 engine not available")

        code = """
from mlog.beta import BlockArray
arr = BlockArray("cell1", 16)
for i in range(16):
    arr[i] = i * 3
total = 0
for i in range(16):
    total += arr[i]
"""
        res = compile_py(code)
        valid, msg, _count = validate_with_mindustry(res.mlog)
        self.assertTrue(valid, f"Mindustry assembly error: {msg}")

    def test_mindustry_jvm_execution_fidelity(self):
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.7 engine not available")

        code = """
from mlog.beta import LocalArray
arr = LocalArray(4, default=0)
arr[0] = 10
arr[1] = 25
arr[2] = arr[0] + arr[1]
arr[3] = arr[2] * 2
final_val = arr[3]
"""
        res = compile_py(code)
        valid, msg, _count = validate_with_mindustry(res.mlog)
        self.assertTrue(valid, f"Mindustry assembly error: {msg}")

    def test_jvm_unified_array_execution(self):
        """Verify unified Array compiles and passes Mindustry v160.7 engine verification."""
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.7 engine not available")

        code = """
from mlog.beta import Array
loc = Array(4, default=10)
loc[0] += 5
blk = Array("cell1", 16)
for i in range(16):
    blk[i] = loc[0] * i
"""
        res = compile_py(code)
        valid, msg, _count = validate_with_mindustry(res.mlog)
        self.assertTrue(valid, f"Mindustry assembly error: {msg}")

    def test_jvm_legacy_and_beta_coexistence(self):
        """Verify coexistence of LegacyArray and BetaArray on JVM."""
        if not is_mindustry_available():
            self.skipTest("Mindustry v160.7 engine not available")

        code = """
from mlog import Array as LegacyArray
from mlog.beta import Array as BetaArray

leg = LegacyArray("cell1", 10)
beta_loc = BetaArray(4)
beta_blk = BetaArray("cell1", 10)

leg[0] = 111
beta_loc[0] = 222
beta_blk[0] = 333
"""
        res = compile_py(code)
        valid, msg, _count = validate_with_mindustry(res.mlog)
        self.assertTrue(valid, f"Mindustry assembly error: {msg}")


if __name__ == "__main__":
    unittest.main()

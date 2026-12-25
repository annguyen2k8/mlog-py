"""Mindustry v160.7 JVM differential tests for native chained comparisons."""

import unittest

from mlog import compile_py
from mlog.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


class TestChainedComparisonsJVM(unittest.TestCase):
    """Validate chained-comparison semantics against Python and Mindustry v160.7 JVM."""

    @classmethod
    def setUpClass(cls):
        if not is_mindustry_available():
            raise unittest.SkipTest(get_mindustry_unavailable_reason())

    def _run_both_modes(self, source: str, *, allow_functions: bool = False, max_steps: int = 500):
        results = {}
        for fold in (False, True):
            for opt in (False, True):
                compiled = compile_py(
                    source,
                    optimize=opt,
                    fold_constants=fold,
                    allow_functions=allow_functions,
                )
                run = run_with_mindustry(compiled.mlog, max_steps=max_steps)
                self.assertTrue(
                    run.success,
                    f"fold={fold} opt={opt} failed: {run.message}\n{compiled.mlog}",
                )
                results[(fold, opt)] = run
        return results

    def test_differential_all_basic_and_mixed_chains(self):
        cases = [
            (1, 2, 3, 4),
            (1, 1, 2, 3),
            (1, 2, 2, 2),
            (3, 2, 1, 0),
            (2, 2, 2, 2),
            (1, 3, 2, 4),
            (-5, 0, 5, 5),
            (1, 2, 3, 2),
        ]
        for a, b, c, d in cases:
            with self.subTest(a=a, b=b, c=c, d=d):
                src = (
                    f"a = {a}\nb = {b}\nc = {c}\nd = {d}\n"
                    "v_lt = a < b < c\n"
                    "v_le_lt = a <= b < c\n"
                    "v_lt_eq = a < b == c\n"
                    "v_4 = a < b < c < d\n"
                    "v_mix = a <= b < c == d\n"
                    "v_gt = d > c >= b > a\n"
                    "v_ne = a != b != c\n"
                    "v_eq = a == b == c\n"
                    "if a < b < c:\n    c_lt = 1\nelse:\n    c_lt = 0\n"
                    "if not (a < b < c):\n    c_not = 1\nelse:\n    c_not = 0\n"
                    "if (a < b < c) or (c < d == 4):\n    c_or = 1\nelse:\n    c_or = -1\n"
                    "t_val = 11 if a <= b < c else 22\n"
                    "b_and = (a < b < c) and 7\n"
                    "b_or = (a < b < c) or 9\n"
                )
                expected = {
                    "v_lt": float(a < b < c),
                    "v_le_lt": float(a <= b < c),
                    "v_lt_eq": float(a < b == c),
                    "v_4": float(a < b < c < d),
                    "v_mix": float(a <= b < c == d),
                    "v_gt": float(d > c >= b > a),
                    "v_ne": float(a != b != c),
                    "v_eq": float(a == b == c),
                    "c_lt": 1.0 if (a < b < c) else 0.0,
                    "c_not": 1.0 if not (a < b < c) else 0.0,
                    "c_or": 1.0 if ((a < b < c) or (c < d == 4)) else -1.0,
                    "t_val": 11.0 if (a <= b < c) else 22.0,
                    "b_and": 7.0 if (a < b < c) else 0.0,
                    "b_or": 1.0 if (a < b < c) else 9.0,
                }
                for mode, run in self._run_both_modes(src).items():
                    for k, exp in expected.items():
                        self.assertEqual(
                            run.vars.get(k),
                            exp,
                            f"mode={mode} var={k} for {(a, b, c, d)}",
                        )

    def test_side_effects_order_exactly_once_and_short_circuit_jvm(self):
        # Case 1: all links true -> all 4 operands evaluated strictly left-to-right, once each.
        src_all = (
            "trace = 0\n"
            "def f1():\n    trace = trace * 10 + 1\n    return 1\n"
            "def f2():\n    trace = trace * 10 + 2\n    return 2\n"
            "def f3():\n    trace = trace * 10 + 3\n    return 3\n"
            "def f4():\n    trace = trace * 10 + 4\n    return 4\n"
            "res = f1() < f2() < f3() < f4()\n"
        )
        for mode, run in self._run_both_modes(src_all, allow_functions=True).items():
            self.assertEqual(run.vars.get("res"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("trace"), 1234.0, f"mode={mode}")

        # Case 2: first link fails -> f3 and f4 must NOT run.
        src_sc1 = (
            "trace = 0\n"
            "def f1():\n    trace = trace * 10 + 1\n    return 5\n"
            "def f2():\n    trace = trace * 10 + 2\n    return 2\n"
            "def f3():\n    trace = trace * 10 + 3\n    return 3\n"
            "def f4():\n    trace = trace * 10 + 4\n    return 4\n"
            "res = f1() < f2() < f3() < f4()\n"
        )
        for mode, run in self._run_both_modes(src_sc1, allow_functions=True).items():
            self.assertEqual(run.vars.get("res"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("trace"), 12.0, f"mode={mode}")

        # Case 3: second link fails -> f4 must NOT run.
        src_sc2 = (
            "trace = 0\n"
            "def f1():\n    trace = trace * 10 + 1\n    return 1\n"
            "def f2():\n    trace = trace * 10 + 2\n    return 5\n"
            "def f3():\n    trace = trace * 10 + 3\n    return 3\n"
            "def f4():\n    trace = trace * 10 + 4\n    return 4\n"
            "if f1() < f2() < f3() < f4():\n    res = 1\nelse:\n    res = 0\n"
        )
        for mode, run in self._run_both_modes(src_sc2, allow_functions=True).items():
            self.assertEqual(run.vars.get("res"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("trace"), 123.0, f"mode={mode}")

        # Case 4: constant false prefix short-circuits later call even with fold_constants=True.
        src_sc_const = (
            "called = 0\n"
            "def f():\n    called += 1\n    return 10\n"
            "if 5 < 2 < f():\n    res = 1\nelse:\n    res = 0\n"
        )
        for mode, run in self._run_both_modes(src_sc_const, allow_functions=True).items():
            self.assertEqual(run.vars.get("res"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("called"), 0.0, f"mode={mode}")

    def test_mutation_snapshot_preserves_python_semantics_jvm(self):
        # Middle operand `b` mutated by third operand `bump()`.
        src_mid = (
            "a = 1\n"
            "b = 2\n"
            "def bump():\n"
            "    b = 100\n"
            "    return 50\n"
            "res_val = a < b < bump()\n"
            "b_after = b\n"
        )
        for mode, run in self._run_both_modes(src_mid, allow_functions=True).items():
            self.assertEqual(run.vars.get("res_val"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("b_after"), 100.0, f"mode={mode}")

        # Left operand `a` mutated by middle operand `bump()`.
        src_left = (
            "a = 1\n"
            "c = 10\n"
            "def bump():\n"
            "    a = 100\n"
            "    return 5\n"
            "if a < bump() < c:\n    res_cond = 1\nelse:\n    res_cond = 0\n"
            "a_after = a\n"
        )
        for mode, run in self._run_both_modes(src_left, allow_functions=True).items():
            self.assertEqual(run.vars.get("res_cond"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("a_after"), 100.0, f"mode={mode}")

    def test_is_and_is_not_null_zero_semantics_jvm(self):
        src = (
            "z = 0\n"
            "n = None\n"
            "v1 = z is not n is not z\n"
            "v2 = z is n is None\n"
            "v3 = n is None is n\n"
            "v4 = 0 < 1 is not None\n"
            "if z is not n is not z:\n    c1 = 1\nelse:\n    c1 = 0\n"
            "if not (z is not n is not z):\n    c2 = 1\nelse:\n    c2 = 0\n"
            "if z is n is None:\n    c3 = 1\nelse:\n    c3 = 0\n"
            "if not (z is n is None):\n    c4 = 1\nelse:\n    c4 = 0\n"
        )
        for mode, run in self._run_both_modes(src).items():
            self.assertEqual(run.vars.get("v1"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("v2"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("v3"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("v4"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("c1"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("c2"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("c3"), 0.0, f"mode={mode}")
            self.assertEqual(run.vars.get("c4"), 1.0, f"mode={mode}")

    def test_target_aliasing_and_while_loop_jvm(self):
        src = (
            "a = 1\nb = 2\nc = 3\n"
            "b = a < b < c\n"
            "x = 1\ny = 2\nz = 3\n"
            "x = x < y < z\n"
            "i = 0\ncount = 0\n"
            "while 0 <= i < 4:\n"
            "    count += 1\n"
            "    i += 1\n"
            "flag = 0\n"
            "if (1 < 2 < 3) or (3 < 4 == 4):\n"
            "    flag = 1\n"
            "else:\n"
            "    flag = -1\n"
        )
        for mode, run in self._run_both_modes(src).items():
            self.assertEqual(run.vars.get("b"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("x"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("count"), 4.0, f"mode={mode}")
            self.assertEqual(run.vars.get("i"), 4.0, f"mode={mode}")
            self.assertEqual(run.vars.get("flag"), 1.0, f"mode={mode}")

    def test_block_array_and_bool_array_jvm(self):
        src = (
            "from mlog.beta import BlockArray\n"
            "arr = BlockArray('cell1', 4)\n"
            "arr[0] = 2\narr[1] = 5\narr[2] = 9\n"
            "flags = BlockArray('cell2', 2, dtype='bool')\n"
            "flags[0] = arr[0] < arr[1] < arr[2]\n"
            "flags[1] = arr[0] < arr[2] < arr[1]\n"
            "f0 = flags[0]\nf1 = flags[1]\n"
        )
        for mode, run in self._run_both_modes(src).items():
            self.assertEqual(run.vars.get("f0"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("f1"), 0.0, f"mode={mode}")

    def test_short_circuit_ladder_corpus_file_jvm(self):
        with open("tests/corpus/control_flow/short_circuit_ladder.py", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("(a < b < c)", src)
        for mode, run in self._run_both_modes(src).items():
            self.assertEqual(run.vars.get("flag"), 1.0, f"mode={mode}")
        variant = src.replace("a = 1", "a = 5").replace("d = 4", "d = 5")
        for mode, run in self._run_both_modes(variant).items():
            self.assertEqual(run.vars.get("flag"), -1.0, f"mode={mode}")

    def test_volatile_intermediate_operands_jvm(self):
        """Prove on Mindustry v160.7 JVM that volatile @* intermediates are read once."""
        # @counter increments by 1 every instruction:
        #   pc=0: set a @counter        -> a = 1
        #   pc=1: op add target a 2     -> target = 3
        #   pc=2: set __tmp0 @counter   -> __tmp0 = 3 (read ONCE before both jumps)
        # Without the B6.1 snapshot fix, link 0 reads @counter=3 and link 1 reads @counter=4,
        # falsely returning 0.0 instead of 1.0.
        src_counter_val = (
            "from mlog import Vars\n"
            "a = Vars.counter\n"
            "target = a + 2\n"
            "r_eq = target == Vars.counter == target\n"
        )
        for mode, run in self._run_both_modes(src_counter_val).items():
            self.assertEqual(run.vars.get("r_eq"), 1.0, f"value mode={mode} vars={run.vars}")

        src_counter_cond = (
            "from mlog import Vars\n"
            "a = Vars.counter\n"
            "target = a + 2\n"
            "if target == Vars.counter == target:\n"
            "    c_eq = 1\n"
            "else:\n"
            "    c_eq = 0\n"
        )
        for mode, run in self._run_both_modes(src_counter_cond).items():
            self.assertEqual(run.vars.get("c_eq"), 1.0, f"cond mode={mode} vars={run.vars}")

        # Verify Vars.time, Vars.tick, Vars.unit, and multiple volatile intermediates execute cleanly.
        src_multi = (
            "from mlog import Vars\n"
            "r_time = 0 < Vars.time < 1e18\n"
            "r_time_ge = 0 <= Vars.time < 1e18\n"
            "r_tick = 0 <= Vars.tick < 1e18\n"
            "r_multi = -1 <= Vars.tick <= Vars.time < 1e18\n"
            "r_unit = None is not Vars.unit is not None\n"
            "if 0 <= Vars.time < 1e18:\n"
            "    c_time = 1\n"
            "else:\n"
            "    c_time = 0\n"
        )
        for mode, run in self._run_both_modes(src_multi).items():
            self.assertEqual(run.vars.get("r_time"), 0.0, f"mode={mode}")  # time == 0.0 at step 0
            self.assertEqual(run.vars.get("r_time_ge"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("r_tick"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("r_multi"), 1.0, f"mode={mode}")
            self.assertEqual(run.vars.get("r_unit"), 0.0, f"mode={mode}")  # @unit is null
            self.assertEqual(run.vars.get("c_time"), 1.0, f"mode={mode}")


if __name__ == "__main__":
    unittest.main()

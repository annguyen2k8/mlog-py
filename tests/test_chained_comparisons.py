"""Pure-Python compiler, IR, and error-reporting tests for native chained comparisons."""

import ast
import unittest

from mlog import compile_py
from mlog.compiler import Compiler
from mlog.emitter import Emitter
from mlog.errors import CompileError


class TestChainedComparisons(unittest.TestCase):
    """Verify native AST Compare chain lowering, guards, and binary regressions."""

    def _compile_both(self, source: str, *, allow_functions: bool = False):
        """Compile under both optimize=False and optimize=True (and both fold modes)."""
        results = {}
        for fold in (False, True):
            for opt in (False, True):
                res = compile_py(
                    source,
                    optimize=opt,
                    fold_constants=fold,
                    allow_functions=allow_functions,
                )
                results[(fold, opt)] = res
        return results

    def test_basic_chains_compile_in_condition_and_value_contexts(self):
        cases = [
            "a = 1\nb = 2\nc = 3\nif a < b < c:\n    r = 1\nelse:\n    r = 0\n",
            "a = 1\nb = 1\nc = 2\nif a <= b < c:\n    r = 1\nelse:\n    r = 0\n",
            "a = 1\nb = 2\nc = 2\nif a < b == c:\n    r = 1\nelse:\n    r = 0\n",
            "a = 1\nb = 2\nc = 3\nd = 4\nif a < b < c < d:\n    r = 1\nelse:\n    r = 0\n",
            "a = 1\nb = 2\nc = 3\nr = a < b < c\n",
            "a = 1\nb = 2\nc = 2\nr = a < b == c\n",
            "a = 1\nb = 2\nc = 3\nd = 4\nr = a <= b < c <= d\n",
        ]
        for src in cases:
            with self.subTest(src=src.splitlines()[-1]):
                results = self._compile_both(src)
                for res in results.values():
                    self.assertTrue(res.mlog.strip())

    def test_all_eight_operators_and_mixed_chains(self):
        src = (
            "a = 1\nb = 2\nc = 3\nd = 3\ne = 4\n"
            "r1 = a == b == c\n"
            "r2 = a != b != c\n"
            "r3 = a < b < c\n"
            "r4 = a <= b <= c\n"
            "r5 = c > b > a\n"
            "r6 = d >= c >= b\n"
            "r7 = a is b is c\n"
            "r8 = a is not b is not c\n"
            "r9 = a < b <= c == d != e > a >= a\n"
            "r10 = a < b is not None\n"
            "r11 = None is a is b\n"
        )
        results = self._compile_both(src)
        for key, res in results.items():
            with self.subTest(mode=key):
                self.assertIn("strictEqual", res.mlog)

    def test_is_and_is_not_chains_never_emit_not_equal(self):
        for src in (
            "x = 0\ny = None\nif x is not y is not x:\n    r = 1\n",
            "x = 0\ny = None\nif not (x is not y is not x):\n    r = 1\n",
            "x = 0\ny = None\nif x is y is None:\n    r = 1\n",
            "x = 0\ny = None\nif not (x is y is None):\n    r = 1\n",
            "x = 0\ny = None\nr = x is not y is not x\n",
            "x = 0\ny = None\nr = x is y is None\n",
        ):
            with self.subTest(src=src):
                for res in self._compile_both(src).values():
                    self.assertNotIn("notEqual", res.mlog)
                    self.assertIn("strictEqual", res.mlog)

    def test_exactly_once_middle_operand_and_short_circuit_ir(self):
        src = (
            "def f():\n"
            "    return 1\n"
            "def g():\n"
            "    return 2\n"
            "def h():\n"
            "    return 3\n"
            "r = f() < g() < h()\n"
        )
        res = compile_py(src, allow_functions=True, optimize=False, fold_constants=False)
        # Count call-site jumps (unconditional jumps inside main before stop/functions).
        lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
        # Each function call saves __ret_<name> exactly once.
        self.assertEqual(sum(1 for ln in lines if ln.startswith("set __ret_f ")), 1)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("set __ret_g ")), 1)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("set __ret_h ")), 1)
        # Ensure short-circuit jump appears between call to g() and call to h().
        g_idx = next(i for i, ln in enumerate(lines) if ln.startswith("set __ret_g "))
        h_idx = next(i for i, ln in enumerate(lines) if ln.startswith("set __ret_h "))
        between = lines[g_idx:h_idx]
        self.assertTrue(
            any(ln.startswith("jump ") and "greaterThanEq" in ln for ln in between),
            f"Expected short-circuit jump between g() and h(), got: {between}",
        )

    def test_mutable_operand_snapshot_before_mutating_call(self):
        src = (
            "a = 1\n"
            "b = 2\n"
            "def bump():\n"
            "    b = 100\n"
            "    return 50\n"
            "if a < b < bump():\n"
            "    r = 1\n"
            "else:\n"
            "    r = 0\n"
        )
        res = compile_py(src, allow_functions=True, optimize=False, fold_constants=False)
        lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
        bump_idx = next(i for i, ln in enumerate(lines) if ln.startswith("set __ret_bump "))
        before_bump = lines[:bump_idx]
        # `b` must be snapshotted into a compiler temporary before calling bump().
        self.assertTrue(
            any(ln.startswith("set __tmp") and ln.endswith(" b") for ln in before_bump),
            f"Expected snapshot of b before bump(), got: {before_bump}",
        )

    def test_conditions_boolops_ternary_while_and_nested(self):
        cases = [
            "a = 1\nb = 2\nc = 3\nd = 4\nif (a < b < c) or (c < d == 4):\n    r = 1\nelse:\n    r = -1\n",
            "a = 1\nb = 2\nc = 3\nd = 4\nif not (a < b < c) and (b < c < d):\n    r = 1\nelse:\n    r = 0\n",
            "a = 1\nb = 2\nc = 3\nr = 10 if a < b < c else 20\n",
            "a = 1\nb = 2\nc = 3\nr = (a < b < c) and 42\n",
            "a = 1\nb = 5\nc = 3\nr = (a < b < c) or 42\n",
            "i = 0\ncount = 0\nwhile 0 <= i < 3:\n    count += 1\n    i += 1\n",
            "a = 1\nb = 2\nc = 3\nd = 4\nif a < b < c:\n    if b < c < d:\n        r = 1\n    else:\n        r = 2\nelse:\n    r = 3\n",
            "a = 1\nb = 2\nc = 3\nif (a < b < c) == True:\n    r = 1\n",
            "a = 1\nb = 2\nc = 3\na < b < c\n",
        ]
        for src in cases:
            with self.subTest(src=src.replace("\n", " / ")):
                for res in self._compile_both(src).values():
                    self.assertTrue(res.mlog.strip())

    def test_target_aliasing_in_value_context(self):
        for src in (
            "a = 1\nb = 2\nc = 3\na = a < b < c\n",
            "a = 1\nb = 2\nc = 3\nb = a < b < c\n",
            "a = 1\nb = 2\nc = 3\nc = a < b < c\n",
        ):
            with self.subTest(src=src.strip()):
                res = compile_py(src, optimize=False, fold_constants=False)
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                target = src.splitlines()[-1].split("=")[0].strip()
                # Target must only be reassigned at the two materialization points
                # after all jumps have evaluated the original operand value.
                assign_indices = [i for i, ln in enumerate(lines) if ln.startswith(f"set {target} ")]
                self.assertEqual(len(assign_indices), 3)  # initial + true + false
                jump_indices = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and "always" not in ln]
                self.assertTrue(all(j < assign_indices[1] for j in jump_indices))

    def test_binary_compare_codegen_regression(self):
        src = "a = 1\nb = 2\nr = a < b\nif a == b:\n    x = 1\n"
        res_unopt = compile_py(src, optimize=False, fold_constants=False)
        self.assertEqual(
            res_unopt.mlog.splitlines(),
            [
                "set a 1",
                "set b 2",
                "op lessThan r a b",
                "jump 5 notEqual a b",
                "set x 1",
            ],
        )

    def test_constant_subexpressions_fold_but_chain_stays_sound(self):
        src = (
            "def f():\n"
            "    return 1\n"
            "r = (1 + 1) < (2 + 2) < (f() + 5)\n"
        )
        folded = compile_py(src, allow_functions=True, fold_constants=True, optimize=False)
        unfolded = compile_py(src, allow_functions=True, fold_constants=False, optimize=False)
        self.assertIn("greaterThanEq 2 4", folded.mlog)
        self.assertNotIn("op add", folded.mlog.split("f:")[0].split("jump")[0])
        self.assertIn("op add", unfolded.mlog)

    def test_local_and_block_array_operands_and_bool_array_assign(self):
        src = (
            "from mlog.beta import BlockArray, LocalArray\n"
            "la = LocalArray(3)\n"
            "la[0] = 1\nla[1] = 2\nla[2] = 3\n"
            "ba = BlockArray('cell1', 4)\n"
            "ba[0] = 1\nba[1] = 2\nba[2] = 3\n"
            "flags = BlockArray('cell2', 2, dtype='bool')\n"
            "r1 = la[0] < la[1] < la[2]\n"
            "r2 = ba[0] < ba[1] < ba[2]\n"
            "flags[0] = la[0] < ba[1] < la[2]\n"
        )
        for res in self._compile_both(src).values():
            self.assertTrue(res.mlog.strip())

    def test_unsupported_operators_fstrings_and_malformed_ast(self):
        for bad_src, substr in (
            ("a = 1\nb = 2\nc = 3\nif a < b in c:\n    r = 1\n", "unsupported Python feature: In"),
            ("a = 1\nb = 2\nc = 3\nif a < b not in c:\n    r = 1\n", "unsupported Python feature: NotIn"),
            ("a = 1\nb = 2\nif a < f'{b}' < 3:\n    r = 1\n", "f-strings"),
            ("a = 1\nb = 2\nif f'{a}' < b < 3:\n    r = 1\n", "f-strings"),
        ):
            with self.subTest(src=bad_src):
                with self.assertRaises(CompileError) as ctx:
                    compile_py(bad_src)
                self.assertIn(substr, str(ctx.exception))

        # Direct compiler guard on malformed ast.Compare (empty ops / mismatched lengths)
        for bad_cmp in (
            ast.Compare(left=ast.Constant(1), ops=[], comparators=[]),
            ast.Compare(left=ast.Constant(1), ops=[ast.Lt(), ast.Lt()], comparators=[ast.Constant(2)]),
        ):
            ast.fix_missing_locations(bad_cmp)
            with self.subTest(bad_cmp=ast.dump(bad_cmp)):
                comp = Compiler("<test>")
                with self.assertRaises(CompileError) as ctx:
                    comp.compile_expr(bad_cmp)
                self.assertIn("malformed comparison", str(ctx.exception))

                comp2 = Compiler("<test>")
                with self.assertRaises(CompileError) as ctx2:
                    comp2.compile_condition(bad_cmp, true_label="t", false_label=None)
                self.assertIn("malformed comparison", str(ctx2.exception))

        # Direct compiler guard on unsupported cmpop inside a chain
        bad_op_cmp = ast.Compare(
            left=ast.Constant(1),
            ops=[ast.Lt(), ast.In()],
            comparators=[ast.Constant(2), ast.Constant(3)],
        )
        ast.fix_missing_locations(bad_op_cmp)
        comp3 = Compiler("<test>")
        with self.assertRaises(CompileError) as ctx3:
            comp3.compile_expr(bad_op_cmp)
        self.assertIn("unsupported comparison operator", str(ctx3.exception))

        # Emitter check ensures no dangling labels on complex chains
        c = Compiler("<test>")
        tree = ast.parse("a = 1\nb = 2\nc = 3\nif (a < b < c) and not (b > c > a):\n    r = 1\n")
        ir = c.compile(tree)
        out, _ = Emitter(ir).emit()
        self.assertTrue(out.strip())

    def test_volatile_intermediate_operand_single_read_b7_1(self):
        """B7-1: 0 < Vars.time < 1e18 must snapshot @time once before its first jump."""
        for src, label in (
            ("from mlog import Vars\nr = 0 < Vars.time < 1e18\n", "value"),
            ("from mlog import Vars\nif 0 < Vars.time < 1e18:\n    r = 1\n", "condition"),
            ("from mlog import Vars\nif not (0 < Vars.time < 1e18):\n    r = 1\n", "negated_condition"),
            ("from mlog import raw\nr = 0 < raw('@time') < 1e18\n", "raw_value"),
            ("from mlog import raw\nif 0 < raw('@time') < 1e18:\n    r = 1\n", "raw_condition"),
        ):
            for mode, res in self._compile_both(src).items():
                with self.subTest(context=label, mode=mode):
                    lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                    time_lines = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                    self.assertEqual(
                        len(time_lines),
                        1,
                        f"Expected exactly 1 read of @time, got {time_lines} in:\n{res.mlog}",
                    )
                    snap_idx, snap_line = time_lines[0]
                    parts = snap_line.split()
                    self.assertEqual(parts[0], "set", f"Expected snapshot set, got: {snap_line}")
                    self.assertTrue(parts[1].startswith("__tmp"), f"Expected temp target, got: {snap_line}")
                    self.assertEqual(parts[2], "@time")
                    snap_tmp = parts[1]

                    jump_indices = [
                        i for i, ln in enumerate(lines)
                        if ln.startswith("jump ") and " always " not in ln
                    ]
                    self.assertEqual(len(jump_indices), 2, f"Expected 2 comparison jumps:\n{res.mlog}")
                    self.assertLess(
                        snap_idx,
                        jump_indices[0],
                        f"Snapshot must precede first comparison jump:\n{res.mlog}",
                    )
                    for j_idx in jump_indices:
                        self.assertIn(
                            snap_tmp,
                            lines[j_idx].split(),
                            f"Expected jump to reuse {snap_tmp}, got: {lines[j_idx]}",
                        )
                        self.assertNotIn("@time", lines[j_idx])

    def test_volatile_intermediate_longer_chains_and_multiple_operands(self):
        """Longer chains and multiple volatile @* intermediates snapshot left-to-right once each."""
        # Two volatile intermediates: 0 < Vars.tick < Vars.time < 1e18
        for src in (
            "from mlog import Vars\nr = 0 < Vars.tick < Vars.time < 1e18\n",
            "from mlog import Vars\nif 0 < Vars.tick < Vars.time < 1e18:\n    r = 1\n",
        ):
            for mode, res in self._compile_both(src).items():
                with self.subTest(src=src.splitlines()[-1], mode=mode):
                    lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                    tick_reads = [(i, ln) for i, ln in enumerate(lines) if "@tick" in ln]
                    time_reads = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                    self.assertEqual(len(tick_reads), 1, res.mlog)
                    self.assertEqual(len(time_reads), 1, res.mlog)
                    tick_idx, tick_ln = tick_reads[0]
                    time_idx, time_ln = time_reads[0]
                    tick_tmp = tick_ln.split()[1]
                    time_tmp = time_ln.split()[1]
                    self.assertTrue(tick_tmp.startswith("__tmp"))
                    self.assertTrue(time_tmp.startswith("__tmp"))
                    self.assertNotEqual(tick_tmp, time_tmp)
                    jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " always " not in ln]
                    self.assertEqual(len(jumps), 3, res.mlog)
                    # Snapshot ordering & short-circuiting: @tick before j0, @time strictly between j0 and j1.
                    self.assertLess(tick_idx, jumps[0])
                    self.assertLess(jumps[0], time_idx)
                    self.assertLess(time_idx, jumps[1])
                    self.assertIn(tick_tmp, lines[jumps[0]].split())
                    self.assertIn(tick_tmp, lines[jumps[1]].split())
                    self.assertIn(time_tmp, lines[jumps[1]].split())
                    self.assertIn(time_tmp, lines[jumps[2]].split())

        # Three volatile intermediates: -1 < Vars.tick < Vars.time < Vars.counter < 1e18
        src_long = "from mlog import Vars\nr = -1 < Vars.tick < Vars.time < Vars.counter < 1e18\n"
        for mode, res in self._compile_both(src_long).items():
            with self.subTest(case="three_intermediates", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " always " not in ln]
                self.assertEqual(len(jumps), 4, res.mlog)
                snaps = {}
                for tok in ("@tick", "@time", "@counter"):
                    hits = [(i, ln) for i, ln in enumerate(lines) if tok in ln]
                    self.assertEqual(len(hits), 1, f"{tok} in:\n{res.mlog}")
                    idx, ln = hits[0]
                    self.assertEqual(ln.split()[0], "set")
                    snaps[tok] = (idx, ln.split()[1])
                self.assertLess(snaps["@tick"][0], jumps[0])
                self.assertLess(jumps[0], snaps["@time"][0])
                self.assertLess(snaps["@time"][0], jumps[1])
                self.assertLess(jumps[1], snaps["@counter"][0])
                self.assertLess(snaps["@counter"][0], jumps[2])
                self.assertIn(snaps["@tick"][1], lines[jumps[0]].split())
                self.assertIn(snaps["@tick"][1], lines[jumps[1]].split())
                self.assertIn(snaps["@time"][1], lines[jumps[1]].split())
                self.assertIn(snaps["@time"][1], lines[jumps[2]].split())
                self.assertIn(snaps["@counter"][1], lines[jumps[2]].split())
                self.assertIn(snaps["@counter"][1], lines[jumps[3]].split())

        # Strict is not with volatile intermediate: None is not Vars.unit is not None
        src_unit = "from mlog import Vars\nr = None is not Vars.unit is not None\n"
        for mode, res in self._compile_both(src_unit).items():
            with self.subTest(case="is_not_unit", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                self.assertNotIn("notEqual", res.mlog)
                unit_hits = [(i, ln) for i, ln in enumerate(lines) if "@unit" in ln]
                self.assertEqual(len(unit_hits), 1, res.mlog)
                snap_idx, snap_ln = unit_hits[0]
                snap_tmp = snap_ln.split()[1]
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " strictEqual " in ln]
                self.assertEqual(len(jumps), 2, res.mlog)
                self.assertLess(snap_idx, jumps[0])
                for j_idx in jumps:
                    self.assertIn(snap_tmp, lines[j_idx].split())

        # Volatile intermediate followed by mutating call: read @time once before first jump and call.
        src_mut = (
            "from mlog import Vars\n"
            "def f():\n"
            "    return 100\n"
            "r = 0 < Vars.time < f()\n"
        )
        for mode, res in self._compile_both(src_mut, allow_functions=True).items():
            with self.subTest(case="vol_then_call", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                time_hits = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                self.assertEqual(len(time_hits), 1, res.mlog)
                snap_idx, snap_ln = time_hits[0]
                snap_tmp = snap_ln.split()[1]
                call_idx = next(i for i, ln in enumerate(lines) if ln.startswith("set __ret_f "))
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and "greaterThanEq" in ln]
                self.assertEqual(len(jumps), 2, res.mlog)
                self.assertLess(snap_idx, jumps[0])
                self.assertLess(jumps[0], call_idx)
                self.assertLess(call_idx, jumps[1])
                self.assertIn(snap_tmp, lines[jumps[0]].split())
                self.assertIn(snap_tmp, lines[jumps[1]].split())
                # Only one snapshot of @time (no redundant re-snapshot before f()).
                self.assertEqual(sum(1 for ln in lines if ln == f"set {snap_tmp} @time"), 1)

        # Same volatile register in intermediate and final positions.
        src_dup = "from mlog import Vars\nr = 0 < Vars.time < Vars.time\n"
        for mode, res in self._compile_both(src_dup).items():
            with self.subTest(case="same_vol_mid_and_last", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " always " not in ln]
                self.assertEqual(len(jumps), 2, res.mlog)
                time_hits = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                self.assertEqual(len(time_hits), 2, res.mlog)
                # First @time is the snapshotted intermediate used in both jumps.
                snap_idx, snap_ln = time_hits[0]
                self.assertEqual(snap_ln.split()[0], "set")
                snap_tmp = snap_ln.split()[1]
                self.assertLess(snap_idx, jumps[0])
                self.assertIn(snap_tmp, lines[jumps[0]].split())
                self.assertNotIn("@time", lines[jumps[0]])
                # Second @time is the final operand read once directly in the final jump.
                self.assertEqual(time_hits[1][0], jumps[1])
                self.assertIn(snap_tmp, lines[jumps[1]].split())

        # Same volatile register in all 3 positions: Vars.time <= Vars.time <= Vars.time.
        src_all = "from mlog import Vars\nr = Vars.time <= Vars.time <= Vars.time\n"
        for mode, res in self._compile_both(src_all).items():
            with self.subTest(case="same_vol_all_three", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " always " not in ln]
                self.assertEqual(len(jumps), 2, res.mlog)
                time_hits = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                self.assertEqual(len(time_hits), 3, res.mlog)
                left_idx, left_ln = time_hits[0]
                mid_idx, mid_ln = time_hits[1]
                self.assertEqual(left_ln.split()[0], "set")
                self.assertEqual(mid_ln.split()[0], "set")
                left_tmp = left_ln.split()[1]
                mid_tmp = mid_ln.split()[1]
                self.assertLess(left_idx, mid_idx)
                self.assertLess(mid_idx, jumps[0])
                self.assertIn(left_tmp, lines[jumps[0]].split())
                self.assertIn(mid_tmp, lines[jumps[0]].split())
                self.assertIn(mid_tmp, lines[jumps[1]].split())
                self.assertEqual(time_hits[2][0], jumps[1])

        # Volatile intermediate in a while loop samples once per iteration.
        src_while = "from mlog import Vars\nc = 0\nwhile 0 <= Vars.tick < 10:\n    c += 1\n"
        for mode, res in self._compile_both(src_while).items():
            with self.subTest(case="while_volatile", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                tick_hits = [(i, ln) for i, ln in enumerate(lines) if "@tick" in ln]
                self.assertEqual(len(tick_hits), 1, res.mlog)
                snap_idx, snap_ln = tick_hits[0]
                snap_tmp = snap_ln.split()[1]
                jumps = [i for i, ln in enumerate(lines) if ln.startswith("jump ") and " always " not in ln]
                self.assertEqual(len(jumps), 2, res.mlog)
                self.assertLess(snap_idx, jumps[0])
                for j_idx in jumps:
                    self.assertIn(snap_tmp, lines[j_idx].split())

    def test_no_unnecessary_snapshots_for_ordinary_and_edge_volatile_chains(self):
        """Ordinary chains and non-intermediate volatile endpoints do not emit extra snapshots."""
        # Ordinary chain: zero temporary snapshots.
        for mode, res in self._compile_both("a = 1\nb = 2\nc = 3\nr = a < b < c\n").items():
            with self.subTest(case="ordinary", mode=mode):
                self.assertNotIn("set __tmp", res.mlog)

        # Volatile only in final position: zero snapshots, single read in final jump.
        for mode, res in self._compile_both("from mlog import Vars\na = 0\nb = 5\nr = a < b < Vars.time\n").items():
            with self.subTest(case="vol_last", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                self.assertNotIn("set __tmp", res.mlog)
                time_hits = [(i, ln) for i, ln in enumerate(lines) if "@time" in ln]
                self.assertEqual(len(time_hits), 1, res.mlog)
                self.assertTrue(time_hits[0][1].startswith("jump "))

        # Volatile only in first position: @time snapshotted once, middle `b` NOT snapshotted.
        for mode, res in self._compile_both("from mlog import Vars\nb = 5\nc = 10\nr = Vars.time < b < c\n").items():
            with self.subTest(case="vol_first", mode=mode):
                lines = [ln.strip() for ln in res.mlog.splitlines() if ln.strip()]
                time_hits = [ln for ln in lines if "@time" in ln]
                self.assertEqual(len(time_hits), 1, res.mlog)
                self.assertTrue(time_hits[0].startswith("set __tmp"))
                self.assertFalse(any(ln.startswith("set __tmp") and ln.endswith(" b") for ln in lines))


if __name__ == "__main__":
    unittest.main()

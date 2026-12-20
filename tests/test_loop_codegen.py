"""Comprehensive regression, equivalence, instruction-count, and benchmark tests
for refactored ``for`` and ``while`` loop code generation.

Covers:
- Zero iterations, one iteration, and multiple iterations (for & while)
- Static bounds (pure post-test), dynamic bounds (guarded post-test),
  negative steps, dynamic steps, expression bounds
- Changing while conditions (comparisons, truthiness, not, and/or, arithmetic,
  strict identity, non-rotatable side-effecting / function-call conditions)
- break and continue semantics (including for-latch increment before re-test
  and while/for else clauses)
- Nested loops (for-in-for, while-in-while, mixed for/while, 3-level nesting)
- Static and dynamic Mindustry v160.7 instruction count verification
- Decompiler round-trip symmetry for rotated while loops
- Runtime equivalence and benchmark comparing pre-test vs rotated loop layouts
"""

import math
import time
import unittest
from typing import Any, Dict, List, Optional, Tuple

from mlog import compile_py, decompile
from mlog.metadata import _eval_condition_op
from mlog.mindustry_validator import is_mindustry_available, run_with_mindustry


def _parse_operand(tok: str, env: Dict[str, Any]) -> Any:
    """Resolve an MLOG operand token to its Mindustry runtime value."""
    if tok == "true":
        return 1.0
    if tok == "false":
        return 0.0
    if tok == "null":
        return None
    if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
        return tok[1:-1]
    if tok in env:
        return env[tok]
    try:
        return float(tok)
    except ValueError:
        return 0.0


def run_mlog_vm(
    mlog_text: str,
    init_vars: Optional[Dict[str, Any]] = None,
    *,
    max_steps: int = 50_000,
    sensor_seq: Optional[List[float]] = None,
) -> Tuple[Dict[str, Any], int, List[str]]:
    """Minimal Mindustry v160.7 semantics VM for loop verification & benchmarking.

    Returns ``(vars_dict, executed_instruction_count, printed_tokens)``.
    Uses ``mlog.metadata._eval_condition_op`` so jump comparisons match
    Mindustry v160.7 ``ConditionOp`` exactly.
    """
    lines = [line.strip() for line in mlog_text.strip().splitlines() if line.strip()]
    n_lines = len(lines)
    env: Dict[str, Any] = dict(init_vars) if init_vars else {}
    printed: List[str] = []
    mem: Dict[Tuple[str, int], Any] = {}
    sensor_idx = 0
    pc = 0
    steps = 0

    while 0 <= pc < n_lines:
        if steps >= max_steps:
            raise RuntimeError(f"MLOG VM exceeded max_steps={max_steps} at pc={pc}: {lines[pc]}")
        steps += 1
        line = lines[pc]
        tokens = line.split()
        op = tokens[0]

        if op == "jump":
            target = int(tokens[1])
            cond = tokens[2]
            if cond == "always":
                pc = target
                continue
            v0 = _parse_operand(tokens[3], env)
            v1 = _parse_operand(tokens[4], env)
            if _eval_condition_op(cond, v0, v1):
                pc = target
                continue
            pc += 1
            continue

        if op == "set":
            dest = tokens[1]
            val = _parse_operand(tokens[2], env)
            if dest == "@counter":
                pc = int(val)
                continue
            env[dest] = val
            pc += 1
            continue

        if op == "op":
            sub = tokens[1]
            dest = tokens[2]
            a = float(_parse_operand(tokens[3], env) or 0.0)
            b = float(_parse_operand(tokens[4], env) or 0.0) if len(tokens) > 4 else 0.0
            res: Optional[float]
            if sub == "add":
                res = a + b
            elif sub == "sub":
                res = a - b
            elif sub == "mul":
                res = a * b
            elif sub == "div":
                res = a / b if b != 0 else None
            elif sub == "idiv":
                res = float(math.floor(a / b)) if b != 0 else None
            elif sub == "mod":
                res = math.fmod(a, b) if b != 0 else None
            elif sub == "emod":
                res = ((a % b) + b) % b if b != 0 else None
            elif sub == "equal":
                res = 1.0 if _eval_condition_op("equal", a, b) else 0.0
            elif sub == "notEqual":
                res = 1.0 if _eval_condition_op("notEqual", a, b) else 0.0
            elif sub == "lessThan":
                res = 1.0 if a < b else 0.0
            elif sub == "lessThanEq":
                res = 1.0 if a <= b else 0.0
            elif sub == "greaterThan":
                res = 1.0 if a > b else 0.0
            elif sub == "greaterThanEq":
                res = 1.0 if a >= b else 0.0
            else:
                raise NotImplementedError(f"Unsupported op '{sub}' in test VM")
            env[dest] = res
            pc += 1
            continue

        if op == "print":
            val = _parse_operand(tokens[1], env)
            printed.append(str(val))
            pc += 1
            continue

        if op == "sensor":
            dest = tokens[1]
            if sensor_seq is not None and sensor_idx < len(sensor_seq):
                env[dest] = float(sensor_seq[sensor_idx])
                sensor_idx += 1
            else:
                env[dest] = 0.0
            pc += 1
            continue

        if op == "write":
            val = _parse_operand(tokens[1], env)
            cell = tokens[2]
            idx = int(float(_parse_operand(tokens[3], env) or 0.0))
            mem[(cell, idx)] = val
            pc += 1
            continue

        if op == "read":
            dest = tokens[1]
            cell = tokens[2]
            idx = int(float(_parse_operand(tokens[3], env) or 0.0))
            env[dest] = mem.get((cell, idx), 0.0)
            pc += 1
            continue

        if op in ("end", "stop"):
            break

        raise NotImplementedError(f"Unsupported opcode '{op}' in test VM: {line}")

    return env, steps, printed


def _lines(mlog_text: str) -> List[str]:
    return [line.strip() for line in mlog_text.strip().splitlines() if line.strip()]


class TestLoopCodegenSemantics(unittest.TestCase):
    """Verify exact semantics for all refactored for/while loop cases."""

    def _run(
        self,
        code: str,
        init_vars: Optional[Dict[str, Any]] = None,
        *,
        allow_functions: bool = False,
        sensor_seq: Optional[List[float]] = None,
    ) -> Tuple[str, Dict[str, Any], int, List[str]]:
        res = compile_py(code, allow_functions=allow_functions, validate=True)
        env, steps, printed = run_mlog_vm(
            res.mlog, init_vars=init_vars, sensor_seq=sensor_seq
        )
        if is_mindustry_available() and init_vars is None and sensor_seq is None:
            ok, jvm_vars, msg = run_with_mindustry(res.mlog + "\nend")
            self.assertTrue(ok, f"JVM runtime failed: {msg}\nMLOG:\n{res.mlog}")
            for k, v in env.items():
                if not k.startswith("__") and isinstance(v, (int, float)):
                    self.assertAlmostEqual(jvm_vars.get(k), float(v), places=5)
        return res.mlog, env, steps, printed

    # ------------------------------------------------------------------
    # 1. Zero iterations
    # ------------------------------------------------------------------

    def test_for_zero_iterations_static(self):
        cases = [
            "s = 0\nfor i in range(0):\n    s = s + 1\n",
            "s = 0\nfor i in range(5, 5):\n    s = s + 1\n",
            "s = 0\nfor i in range(5, 2):\n    s = s + 1\n",
            "s = 0\nfor i in range(1, 5, -1):\n    s = s + 1\n",
            "s = 0\nfor i in range(5, 5, -2):\n    s = s + 1\n",
        ]
        for code in cases:
            with self.subTest(code=code):
                _, env, _, _ = self._run(code)
                self.assertEqual(env["s"], 0.0)

    def test_for_zero_iterations_dynamic_bounds_and_step(self):
        code_dyn_stop = """
n = 0
s = 0
for i in range(n):
    s = s + 1
"""
        _, env, _, _ = self._run(code_dyn_stop)
        self.assertEqual(env["s"], 0.0)
        self.assertEqual(env["i"], 0.0)

        code_neg_n = """
n = -5
s = 0
for i in range(n):
    s = s + 1
"""
        _, env, _, _ = self._run(code_neg_n)
        self.assertEqual(env["s"], 0.0)

        code_dyn_step_pos = """
start = 10
stop = 5
step = 2
s = 0
for i in range(start, stop, step):
    s = s + 1
"""
        _, env, _, _ = self._run(code_dyn_step_pos)
        self.assertEqual(env["s"], 0.0)

        code_dyn_step_neg = """
start = 1
stop = 5
step = -2
s = 0
for i in range(start, stop, step):
    s = s + 1
"""
        _, env, _, _ = self._run(code_dyn_step_neg)
        self.assertEqual(env["s"], 0.0)

    def test_while_zero_iterations(self):
        code = """
i = 10
s = 0
while i < 10:
    s = s + 1
    i = i + 1
"""
        _, env, _, _ = self._run(code)
        self.assertEqual(env["s"], 0.0)
        self.assertEqual(env["i"], 10.0)

    def test_zero_iterations_executes_else_clause(self):
        for_else = """
ran_body = 0
ran_else = 0
for i in range(0):
    ran_body = 1
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(for_else)
        self.assertEqual(env["ran_body"], 0.0)
        self.assertEqual(env["ran_else"], 1.0)

        while_else = """
x = 5
ran_body = 0
ran_else = 0
while x < 5:
    ran_body = 1
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(while_else)
        self.assertEqual(env["ran_body"], 0.0)
        self.assertEqual(env["ran_else"], 1.0)

    # ------------------------------------------------------------------
    # 2. One iteration
    # ------------------------------------------------------------------

    def test_for_one_iteration(self):
        cases = [
            ("s = 0\nfor i in range(1):\n    s = s + 10\n", 10.0, 1.0),
            ("s = 0\nfor i in range(5, 6):\n    s = s + i\n", 5.0, 6.0),
            ("s = 0\nfor i in range(10, 9, -1):\n    s = s + i\n", 10.0, 9.0),
            ("s = 0\nfor i in range(0, 1, 5):\n    s = s + 1\n", 1.0, 5.0),
            ("n = 1\ns = 0\nfor i in range(n):\n    s = s + 7\n", 7.0, 1.0),
        ]
        for code, exp_s, exp_i in cases:
            with self.subTest(code=code):
                _, env, _, _ = self._run(code)
                self.assertEqual(env["s"], exp_s)
                self.assertEqual(env["i"], exp_i)

    def test_while_one_iteration(self):
        code = """
i = 0
s = 0
while i < 1:
    s = s + 42
    i = i + 1
"""
        _, env, _, _ = self._run(code)
        self.assertEqual(env["s"], 42.0)
        self.assertEqual(env["i"], 1.0)

        code_truthy = """
flag = 1
s = 0
while flag:
    s = s + 1
    flag = 0
"""
        _, env, _, _ = self._run(code_truthy)
        self.assertEqual(env["s"], 1.0)
        self.assertEqual(env["flag"], 0.0)

    # ------------------------------------------------------------------
    # 3. Multiple iterations & update expressions
    # ------------------------------------------------------------------

    def test_for_multiple_iterations_and_steps(self):
        cases = [
            ("s = 0\nfor i in range(101):\n    s = s + 1\n", 101.0, 101.0),
            ("s = 0\nfor i in range(2, 15, 3):\n    s = s + i\n", 40.0, 17.0),  # 2+5+8+11+14
            ("s = 0\nfor i in range(15, 2, -3):\n    s = s + i\n", 45.0, 0.0),  # 15+12+9+6+3
            ("a = 1\nb = 4\ns = 0\nfor i in range(a + 1, b * 2):\n    s = s + i\n", 27.0, 8.0),  # 2+3+4+5+6+7
        ]
        for code, exp_s, exp_i in cases:
            with self.subTest(code=code):
                _, env, _, _ = self._run(code)
                self.assertEqual(env["s"], exp_s)
                self.assertEqual(env["i"], exp_i)

    def test_for_dynamic_step_positive_and_negative(self):
        code_pos = """
start = 1
stop = 10
step = 2
s = 0
for i in range(start, stop, step):
    s = s + i
"""
        _, env, _, _ = self._run(code_pos)
        self.assertEqual(env["s"], 25.0)  # 1+3+5+7+9
        self.assertEqual(env["i"], 11.0)

        code_neg = """
start = 10
stop = 1
step = -3
s = 0
for i in range(start, stop, step):
    s = s + i
"""
        _, env, _, _ = self._run(code_neg)
        self.assertEqual(env["s"], 21.0)  # 10+7+4
        self.assertEqual(env["i"], 1.0)

    def test_for_init_executes_once(self):
        code = """
a = 2
b = 6
s = 0
for i in range(a, b):
    a = 999
    s = s + i
"""
        mlog, env, _, _ = self._run(code)
        self.assertEqual(env["s"], 14.0)  # 2+3+4+5 (a=999 does not re-init i)
        self.assertEqual(mlog.count("set i a"), 1)

    def test_while_changing_conditions(self):
        # Arithmetic condition
        code_arith = """
i = 0
s = 0
while i + 1 < 6:
    s = s + i
    i = i + 1
"""
        _, env, _, _ = self._run(code_arith)
        self.assertEqual(env["s"], 10.0)  # 0+1+2+3+4
        self.assertEqual(env["i"], 5.0)

        # Compound 'and' condition
        code_and = """
a = 0
b = 10
s = 0
while a < 5 and b > 7:
    s = s + 1
    a = a + 1
    b = b - 1
"""
        _, env, _, _ = self._run(code_and)
        self.assertEqual(env["s"], 3.0)
        self.assertEqual(env["a"], 3.0)
        self.assertEqual(env["b"], 7.0)

        # Compound 'or' condition
        code_or = """
a = 0
b = 0
s = 0
while a < 2 or b < 4:
    s = s + 1
    a = a + 1
    b = b + 1
"""
        _, env, _, _ = self._run(code_or)
        self.assertEqual(env["s"], 4.0)

        # Negated condition
        code_not = """
done = 0
n = 0
while not done:
    n = n + 1
    if n == 4:
        done = 1
"""
        _, env, _, _ = self._run(code_not)
        self.assertEqual(env["n"], 4.0)

        # Strict identity: 'is' (rotatable) and 'is not' (non-rotatable fallback)
        code_is = """
x = 1
n = 0
while x is 1:
    n = n + 1
    if n == 3:
        x = 2
"""
        mlog_is, env, _, _ = self._run(code_is)
        self.assertEqual(env["n"], 3.0)
        # Bottom latch uses single strictEqual jump
        self.assertTrue(_lines(mlog_is)[-1].startswith("jump "))
        self.assertIn("strictEqual", _lines(mlog_is)[-1])

        code_is_not = """
x = 0
n = 0
while x is not 3:
    n = n + 1
    x = x + 1
"""
        mlog_is_not, env, _, _ = self._run(code_is_not)
        self.assertEqual(env["n"], 3.0)
        # is not keeps pre-test (does not duplicate strictEqual)
        self.assertEqual(mlog_is_not.count("strictEqual"), 1)

    def test_while_side_effecting_condition_not_duplicated(self):
        code = """
from mlog import sensor
n = 0
while sensor("reactor1", "@heat") < 50:
    n = n + 1
"""
        mlog, env, _, _ = self._run(code, sensor_seq=[10.0, 25.0, 49.0, 50.0])
        self.assertEqual(env["n"], 3.0)
        self.assertEqual(mlog.count("sensor "), 1, "Side-effecting sensor() must not be duplicated")

    def test_while_function_call_condition_not_duplicated(self):
        code = """
x = 0
def keep_going():
    return x < 4

s = 0
while keep_going():
    s = s + x
    x = x + 1
"""
        mlog, env, _, _ = self._run(code, allow_functions=True)
        self.assertEqual(env["s"], 6.0)  # 0+1+2+3
        self.assertEqual(mlog.count("__ret_keep_going"), 2)  # 1 set at call site + 1 return

    # ------------------------------------------------------------------
    # 4. break and continue
    # ------------------------------------------------------------------

    def test_for_continue_executes_increment_before_check(self):
        # Static non-empty range
        code_static = """
s = 0
for i in range(1, 10, 2):
    if i == 5:
        continue
    if i == 9:
        continue
    s = s + i
"""
        _, env, _, _ = self._run(code_static)
        self.assertEqual(env["s"], 11.0)  # 1+3+7 (5 skipped; 9 continues -> i=11 >= 10 -> exits!)
        self.assertEqual(env["i"], 11.0)

        # Dynamic bound range
        code_dyn = """
n = 6
s = 0
for i in range(n):
    if i == 2:
        continue
    if i == 5:
        continue
    s = s + i
"""
        _, env, _, _ = self._run(code_dyn)
        self.assertEqual(env["s"], 8.0)  # 0+1+3+4
        self.assertEqual(env["i"], 6.0)

        # Dynamic step
        code_dyn_step = """
start = 10
stop = 0
step = -2
s = 0
for i in range(start, stop, step):
    if i == 6:
        continue
    s = s + i
"""
        _, env, _, _ = self._run(code_dyn_step)
        self.assertEqual(env["s"], 24.0)  # 10+8+4+2
        self.assertEqual(env["i"], 0.0)

    def test_while_continue_rechecks_condition_and_exits_cleanly(self):
        code = """
i = 0
s = 0
while i < 5:
    i = i + 1
    if i == 5:
        continue
    s = s + i
"""
        _, env, _, _ = self._run(code)
        self.assertEqual(env["s"], 10.0)  # 1+2+3+4; on i==5 continue re-checks i<5 -> exits!
        self.assertEqual(env["i"], 5.0)

    def test_break_and_else_semantics(self):
        for_break = """
ran_else = 0
s = 0
for i in range(10):
    if i == 4:
        break
    s = s + i
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(for_break)
        self.assertEqual(env["s"], 6.0)
        self.assertEqual(env["i"], 4.0)
        self.assertEqual(env["ran_else"], 0.0)

        for_normal = """
ran_else = 0
s = 0
for i in range(4):
    s = s + i
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(for_normal)
        self.assertEqual(env["s"], 6.0)
        self.assertEqual(env["i"], 4.0)
        self.assertEqual(env["ran_else"], 1.0)

        while_break = """
i = 0
ran_else = 0
while i < 5:
    if i == 3:
        break
    i = i + 1
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(while_break)
        self.assertEqual(env["i"], 3.0)
        self.assertEqual(env["ran_else"], 0.0)

        while_normal = """
i = 0
ran_else = 0
while i < 5:
    i = i + 1
else:
    ran_else = 1
"""
        _, env, _, _ = self._run(while_normal)
        self.assertEqual(env["i"], 5.0)
        self.assertEqual(env["ran_else"], 1.0)

    # ------------------------------------------------------------------
    # 5. Nested loops
    # ------------------------------------------------------------------

    def test_nested_for_and_while_isolation(self):
        code = """
total = 0
for i in range(4):
    if i == 1:
        continue
    j = 0
    while j < 5:
        j = j + 1
        if j == 2:
            continue
        if j == 4:
            break
        total = total + i * 10 + j
"""
        # i in {0, 2, 3}; for each i, j executes body for j=1 and j=3 (j=2 continues, j=4 breaks)
        # i=0: 1 + 3 = 4
        # i=2: 21 + 23 = 44
        # i=3: 31 + 33 = 64
        # total = 112
        _, env, _, _ = self._run(code)
        self.assertEqual(env["total"], 112.0)

    def test_nested_three_level_loops(self):
        code = """
count = 0
for i in range(3):
    for j in range(4):
        k = 0
        while k < 2:
            count = count + 1
            k = k + 1
"""
        _, env, _, _ = self._run(code)
        self.assertEqual(env["count"], 24.0)

    def test_nested_loop_outer_break_and_inner_zero_iter(self):
        code = """
total = 0
for i in range(5):
    for j in range(i):
        total = total + 1
    if i == 3:
        break
"""
        # i=0: 0 iters; i=1: 1; i=2: 2; i=3: 3 then break -> total = 6
        _, env, _, _ = self._run(code)
        self.assertEqual(env["total"], 6.0)
        self.assertEqual(env["i"], 3.0)

    # ------------------------------------------------------------------
    # 6. Round-trip symmetry
    # ------------------------------------------------------------------

    def test_rotated_while_roundtrip_byte_identical(self):
        cases = [
            "i = 0\nwhile i < 10:\n    i = i + 1\n",
            "i = 0\ns = 0\nwhile i < 10:\n    if i == 3:\n        continue\n    if i == 7:\n        break\n    s = s + i\n    i = i + 1\n",
            "i = 0\nwhile i < 4:\n    j = 0\n    while j < 3:\n        j = j + 1\n    i = i + 1\n",
        ]
        for src in cases:
            with self.subTest(src=src):
                mlog_1 = compile_py(src).mlog.strip()
                py_dec = decompile(mlog_1)
                mlog_2 = compile_py(py_dec).mlog.strip()
                self.assertEqual(mlog_1, mlog_2)

    # ------------------------------------------------------------------
    # 7. Instruction counts & runtime benchmark vs pre-test baseline
    # ------------------------------------------------------------------

    def test_static_and_dynamic_instruction_counts_101_increment(self):
        # 1) Static-bound for loop: for i in range(101): s += 1
        for_src = "s = 0\nfor i in range(101):\n    s = s + 1\n"
        for_mlog = compile_py(for_src).mlog
        for_lines = _lines(for_mlog)

        old_for_mlog = "\n".join([
            "set s 0",
            "set i 0",
            "jump 6 greaterThanEq i 101",
            "op add s s 1",
            "op add i i 1",
            "jump 2 always 0 0",
        ])

        # Static: 5 instructions (down from 6), zero unconditional jumps
        self.assertEqual(len(for_lines), 5)
        self.assertFalse(any(" always " in line for line in for_lines))

        new_env, new_steps, _ = run_mlog_vm(for_mlog)
        old_env, old_steps, _ = run_mlog_vm(old_for_mlog)
        self.assertEqual(new_env["s"], old_env["s"])
        self.assertEqual(new_env["i"], old_env["i"])
        self.assertEqual(old_steps, 407)
        self.assertEqual(new_steps, 305)
        self.assertLess(new_steps, old_steps)
        # ~25.06% fewer dynamic instructions
        reduction_pct = (old_steps - new_steps) / old_steps * 100.0
        self.assertGreater(reduction_pct, 24.0)

        # 2) While loop: i = 0; while i < 101: i += 1
        while_src = "i = 0\nwhile i < 101:\n    i = i + 1\n"
        while_mlog = compile_py(while_src).mlog
        while_lines = _lines(while_mlog)

        old_while_mlog = "\n".join([
            "set i 0",
            "jump 4 greaterThanEq i 101",
            "op add i i 1",
            "jump 1 always 0 0",
        ])

        # Static: 4 instructions (zero bloat), zero unconditional jumps
        self.assertEqual(len(while_lines), 4)
        self.assertFalse(any(" always " in line for line in while_lines))

        new_w_env, new_w_steps, _ = run_mlog_vm(while_mlog)
        old_w_env, old_w_steps, _ = run_mlog_vm(old_while_mlog)
        self.assertEqual(new_w_env["i"], old_w_env["i"])
        self.assertEqual(old_w_steps, 305)
        self.assertEqual(new_w_steps, 204)
        # ~33.11% fewer dynamic instructions
        w_reduction_pct = (old_w_steps - new_w_steps) / old_w_steps * 100.0
        self.assertGreater(w_reduction_pct, 32.0)

        # 3) Dynamic-bound for loop: n = 101; s = 0; for i in range(n): s += 1
        dyn_src = "n = 101\ns = 0\nfor i in range(n):\n    s = s + 1\n"
        dyn_mlog = compile_py(dyn_src).mlog
        dyn_lines = _lines(dyn_mlog)
        old_dyn_mlog = "\n".join([
            "set n 101",
            "set s 0",
            "set i 0",
            "jump 7 greaterThanEq i n",
            "op add s s 1",
            "op add i i 1",
            "jump 3 always 0 0",
        ])
        self.assertEqual(len(dyn_lines), 7)
        self.assertFalse(any(" always " in line for line in dyn_lines))
        new_d_env, new_d_steps, _ = run_mlog_vm(dyn_mlog)
        old_d_env, old_d_steps, _ = run_mlog_vm(old_dyn_mlog)
        self.assertEqual(new_d_env["s"], old_d_env["s"])
        self.assertEqual(old_d_steps, 408)
        self.assertEqual(new_d_steps, 307)

    def test_runtime_benchmark_rotated_faster_than_pretest(self):
        """Benchmark old pre-test vs new post-test 101-increment loops in MLOG VM."""
        new_mlog = compile_py("s = 0\nfor i in range(101):\n    s = s + 1\n").mlog
        old_mlog = "\n".join([
            "set s 0",
            "set i 0",
            "jump 6 greaterThanEq i 101",
            "op add s s 1",
            "op add i i 1",
            "jump 2 always 0 0",
        ])

        trials = 50
        t0 = time.perf_counter()
        old_total_steps = 0
        for _ in range(trials):
            env_old, steps_old, _ = run_mlog_vm(old_mlog)
            old_total_steps += steps_old
        t_old = time.perf_counter() - t0

        t0 = time.perf_counter()
        new_total_steps = 0
        for _ in range(trials):
            env_new, steps_new, _ = run_mlog_vm(new_mlog)
            new_total_steps += steps_new
        t_new = time.perf_counter() - t0

        self.assertEqual(env_old["s"], 101.0)
        self.assertEqual(env_new["s"], 101.0)
        self.assertEqual(old_total_steps, 407 * trials)
        self.assertEqual(new_total_steps, 305 * trials)
        self.assertLess(new_total_steps, old_total_steps)
        # Wall-clock sanity (new does 25% fewer VM steps)
        self.assertGreater(t_old, 0.0)
        self.assertGreater(t_new, 0.0)


if __name__ == "__main__":
    unittest.main()

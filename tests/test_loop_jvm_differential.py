"""Differential semantic verification for refactored ``for`` / ``while`` loops.

Executes identical compiled mlog programs on both:
1. A faithful pure-Python Mindustry v160.7 semantics VM, and
2. The real Mindustry v160.7 JVM engine (``LExecutor`` via ``MindustryHarness``).

Compares across five observable semantic dimensions without using execution time
as a correctness criterion:
- Final variable states (numbers, null/None, strings)
- Memory cell/bank and array contents (``cell1``, ``bank1``, ``LocalArray``, ``BlockArray``)
- Observable instruction outputs (``print`` text buffer and ``printflush`` messages)
- Termination behavior (clean halt vs step-budget exhaustion)
- Control-flow outcomes (``break``, ``continue``, ``for/while ... else``, nesting,
  pure post-test vs guarded post-test vs pre-test fallback, mutable loop vars,
  floating-point / epsilon / ``strictEqual`` comparisons, and decompiler round-trips)
"""

import dataclasses
import math
import unittest
from typing import Any, Dict, List, Optional

from mlog import compile_py, decompile
from mlog.metadata import _eval_condition_op
from src.mindustry_validator import (
    get_mindustry_unavailable_reason,
    is_mindustry_available,
    run_with_mindustry,
)


_LINK_NAMES = frozenset(
    {
        "cell1",
        "cell2",
        "bank1",
        "bank2",
        "message1",
        "message2",
        "display1",
        "switch1",
    }
)


@dataclasses.dataclass
class VMRunResult:
    """Observable execution result from the pure-Python Mindustry v160.7 VM."""

    vars: Dict[str, Any]
    memory: Dict[str, Dict[int, Any]]
    text_buffer: str
    messages: Dict[str, str]
    halted: bool
    steps: int


def _parse_vm_operand(tok: str, env: Dict[str, Any]) -> Any:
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


def _vm_num(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        f = float(val)
        return 0.0 if (math.isnan(f) or math.isinf(f)) else f
    return 1.0


def _vm_sanitize_num(val: Optional[float]) -> Any:
    """Match Mindustry LVar.setnum: NaN and +/-Infinity become null (None)."""
    if val is None:
        return None
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _vm_format_print(val: Any) -> str:
    """Match Mindustry LExecutor.PrintI string formatting."""
    if val is None:
        return "null"
    if isinstance(val, str):
        return val
    f = float(val)
    if abs(f - round(f)) < 1e-12 and abs(f) < 1e15:
        return str(int(round(f)))
    return str(f)


def _tokenize_mlog_line(line: str) -> List[str]:
    """Tokenize an mlog instruction line while preserving quoted string tokens."""
    tokens: List[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in " \t":
            i += 1
        if i >= n or line[i] == "#":
            break
        if line[i] == '"':
            start = i
            i += 1
            while i < n and line[i] != '"':
                if line[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                i += 1
            if i < n and line[i] == '"':
                i += 1
            tokens.append(line[start:i])
        else:
            start = i
            while i < n and line[i] not in " \t#":
                i += 1
            tokens.append(line[start:i])
    return tokens


def run_mlog_vm_full(
    mlog_text: str,
    *,
    max_steps: int = 10_000,
) -> VMRunResult:
    """Execute mlog on a faithful pure-Python Mindustry v160.7 semantics VM."""
    lines = [
        line.strip()
        for line in mlog_text.strip().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    n_lines = len(lines)
    env: Dict[str, Any] = {}
    memory: Dict[str, Dict[int, Any]] = {}
    text_buf: List[str] = []
    messages: Dict[str, str] = {}
    pc = 0
    steps = 0
    halted = False

    while 0 <= pc < n_lines:
        if steps >= max_steps:
            break
        steps += 1
        tokens = _tokenize_mlog_line(lines[pc])
        if not tokens:
            pc += 1
            continue
        op = tokens[0]

        if op == "jump":
            target = int(tokens[1])
            cond = tokens[2]
            if cond == "always":
                pc = target
                continue
            v0 = _parse_vm_operand(tokens[3], env)
            v1 = _parse_vm_operand(tokens[4], env)
            if _eval_condition_op(cond, v0, v1):
                pc = target
                continue
            pc += 1
            continue

        if op == "set":
            dest = tokens[1]
            val = _parse_vm_operand(tokens[2], env)
            if dest == "@counter":
                pc = int(_vm_num(val))
                continue
            env[dest] = val
            pc += 1
            continue

        if op == "op":
            sub = tokens[1]
            dest = tokens[2]
            raw_a = _parse_vm_operand(tokens[3], env)
            raw_b = _parse_vm_operand(tokens[4], env) if len(tokens) > 4 else 0.0
            a = _vm_num(raw_a)
            b = _vm_num(raw_b)
            res: Any
            if sub == "add":
                res = _vm_sanitize_num(a + b)
            elif sub == "sub":
                res = _vm_sanitize_num(a - b)
            elif sub == "mul":
                res = _vm_sanitize_num(a * b)
            elif sub == "div":
                res = _vm_sanitize_num(a / b) if b != 0 else None
            elif sub == "idiv":
                res = _vm_sanitize_num(math.floor(a / b)) if b != 0 else None
            elif sub == "mod":
                res = _vm_sanitize_num(math.fmod(a, b)) if b != 0 else None
            elif sub == "emod":
                res = _vm_sanitize_num(((a % b) + b) % b) if b != 0 else None
            elif sub == "pow":
                res = _vm_sanitize_num(math.pow(a, b))
            elif sub == "equal":
                res = 1.0 if _eval_condition_op("equal", raw_a, raw_b) else 0.0
            elif sub == "notEqual":
                res = 1.0 if _eval_condition_op("notEqual", raw_a, raw_b) else 0.0
            elif sub == "strictEqual":
                res = 1.0 if _eval_condition_op("strictEqual", raw_a, raw_b) else 0.0
            elif sub == "lessThan":
                res = 1.0 if a < b else 0.0
            elif sub == "lessThanEq":
                res = 1.0 if a <= b else 0.0
            elif sub == "greaterThan":
                res = 1.0 if a > b else 0.0
            elif sub == "greaterThanEq":
                res = 1.0 if a >= b else 0.0
            elif sub == "land":
                res = 1.0 if (a != 0.0 and b != 0.0) else 0.0
            elif sub == "abs":
                res = abs(a)
            elif sub == "floor":
                res = float(math.floor(a))
            elif sub == "ceil":
                res = float(math.ceil(a))
            elif sub == "sqrt":
                res = _vm_sanitize_num(math.sqrt(a)) if a >= 0 else None
            elif sub == "min":
                res = min(a, b)
            elif sub == "max":
                res = max(a, b)
            else:
                raise NotImplementedError(f"Unsupported op '{sub}' in differential VM")
            env[dest] = res
            pc += 1
            continue

        if op == "print":
            val = _parse_vm_operand(tokens[1], env)
            text_buf.append(_vm_format_print(val))
            pc += 1
            continue

        if op == "printflush":
            target_blk = tokens[1]
            messages[target_blk] = "".join(text_buf)
            text_buf.clear()
            pc += 1
            continue

        if op == "write":
            val = _parse_vm_operand(tokens[1], env)
            cell = tokens[2]
            idx = int(_vm_num(_parse_vm_operand(tokens[3], env)))
            cap = 512 if cell.startswith("bank") else 64
            if 0 <= idx < cap:
                slots = memory.setdefault(cell, {})
                if isinstance(val, (int, float)) and float(val) == 0.0:
                    slots.pop(idx, None)
                else:
                    slots[idx] = val
            pc += 1
            continue

        if op == "read":
            dest = tokens[1]
            cell = tokens[2]
            idx = int(_vm_num(_parse_vm_operand(tokens[3], env)))
            cap = 512 if cell.startswith("bank") else 64
            if 0 <= idx < cap:
                env[dest] = memory.get(cell, {}).get(idx, 0.0)
            else:
                env[dest] = None
            pc += 1
            continue

        if op == "noop":
            pc += 1
            continue

        if op in ("end", "stop"):
            halted = True
            break

        raise NotImplementedError(f"Unsupported opcode '{op}' in differential VM: {lines[pc]}")
    else:
        halted = True

    cleaned_memory = {k: v for k, v in memory.items() if v}
    return VMRunResult(
        vars=env,
        memory=cleaned_memory,
        text_buffer="".join(text_buf),
        messages=messages,
        halted=halted,
        steps=steps,
    )


def _mlog_lines(mlog_text: str) -> List[str]:
    return [line.strip() for line in mlog_text.strip().splitlines() if line.strip()]


class TestLoopJvmDifferential(unittest.TestCase):
    """Differential Python VM vs Mindustry v160.7 JVM verification for loops."""

    def setUp(self):
        reason = get_mindustry_unavailable_reason()
        if reason:
            self.skipTest(f"Mindustry v160.7 JVM harness unavailable: {reason}")

    def _assert_val_equal(self, name: str, vm_val: Any, jvm_val: Any, context: str = ""):
        if vm_val is None:
            self.assertEqual(jvm_val, "null", f"{context} var {name}: VM=None vs JVM={jvm_val!r}")
        elif isinstance(vm_val, (int, float)):
            self.assertIsInstance(
                jvm_val,
                (int, float),
                f"{context} var {name}: VM={vm_val!r} vs JVM={jvm_val!r}",
            )
            self.assertTrue(
                math.isclose(float(vm_val), float(jvm_val), rel_tol=1e-9, abs_tol=1e-12),
                f"{context} var {name}: VM={vm_val!r} vs JVM={jvm_val!r}",
            )
        else:
            self.assertEqual(
                str(vm_val),
                str(jvm_val),
                f"{context} var {name}: VM={vm_val!r} vs JVM={jvm_val!r}",
            )

    def _assert_vm_jvm_equal(
        self,
        mlog_text: str,
        *,
        max_steps: int = 10_000,
        expect_halted: bool = True,
        label: str = "",
    ):
        vm = run_mlog_vm_full(mlog_text, max_steps=max_steps)
        jvm = run_with_mindustry(mlog_text, max_steps=max_steps)
        self.assertTrue(jvm.success, f"[{label}] JVM failed: {jvm.message}\nMLOG:\n{mlog_text}")

        # 1. Termination behavior
        self.assertEqual(
            vm.halted,
            expect_halted,
            f"[{label}] VM halted={vm.halted}, expected {expect_halted}",
        )
        self.assertEqual(
            jvm.halted,
            expect_halted,
            f"[{label}] JVM halted={jvm.halted}, expected {expect_halted}",
        )

        # 2. Final variable states (all user-visible variables)
        vm_user_vars = {
            k: v for k, v in vm.vars.items() if not k.startswith("__") and k not in _LINK_NAMES
        }
        jvm_user_vars = {
            k: v
            for k, v in jvm.vars.items()
            if not k.startswith("__")
            and k not in _LINK_NAMES
            and k not in ("@counter", "@time", "@tick")
        }
        for k, v in vm_user_vars.items():
            self.assertIn(k, jvm_user_vars, f"[{label}] JVM missing variable '{k}'")
            self._assert_val_equal(k, v, jvm_user_vars[k], context=f"[{label}]")
        for k, jv in jvm_user_vars.items():
            if k not in vm_user_vars:
                # Variables declared in untaken branches default to 0.0 on Mindustry LExecutor
                self.assertEqual(
                    jv,
                    0.0,
                    f"[{label}] Unexpected JVM-only non-zero variable {k}={jv!r}",
                )

        # 3. Memory cell / bank contents
        self.assertEqual(
            set(vm.memory.keys()),
            set(jvm.memory.keys()),
            f"[{label}] Memory block keys mismatch: VM={vm.memory} vs JVM={jvm.memory}",
        )
        for blk_name, vm_slots in vm.memory.items():
            jvm_slots = jvm.memory.get(blk_name, {})
            self.assertEqual(
                set(vm_slots.keys()),
                set(jvm_slots.keys()),
                f"[{label}] Memory '{blk_name}' slot indices mismatch: VM={vm_slots} vs JVM={jvm_slots}",
            )
            for idx, vm_slot_val in vm_slots.items():
                self._assert_val_equal(
                    f"{blk_name}[{idx}]",
                    vm_slot_val,
                    jvm_slots[idx],
                    context=f"[{label}]",
                )

        # 4. Observable print buffer and flushed message blocks
        self.assertEqual(
            vm.text_buffer,
            jvm.text_buffer,
            f"[{label}] text_buffer mismatch: VM={vm.text_buffer!r} vs JVM={jvm.text_buffer!r}",
        )
        self.assertEqual(
            vm.messages,
            jvm.messages,
            f"[{label}] messages mismatch: VM={vm.messages!r} vs JVM={jvm.messages!r}",
        )
        return vm, jvm

    def _compile_and_verify(
        self,
        code: str,
        *,
        label: str = "",
        allow_functions: bool = False,
        max_steps: int = 10_000,
        expect_halted: bool = True,
        check_vars: Optional[Dict[str, Any]] = None,
        check_memory: Optional[Dict[str, Dict[int, Any]]] = None,
        check_messages: Optional[Dict[str, str]] = None,
    ):
        res = compile_py(code, allow_functions=allow_functions, validate=True)
        vm, jvm = self._assert_vm_jvm_equal(
            res.mlog,
            max_steps=max_steps,
            expect_halted=expect_halted,
            label=label,
        )
        if check_vars:
            for k, expected in check_vars.items():
                self._assert_val_equal(k, expected, jvm.vars.get(k), context=f"[{label} expected]")
        if check_memory is not None:
            self.assertEqual(jvm.memory, check_memory, f"[{label}] expected memory mismatch")
        if check_messages is not None:
            self.assertEqual(jvm.messages, check_messages, f"[{label}] expected messages mismatch")
        return res.mlog, vm, jvm

    # ------------------------------------------------------------------
    # 1. Static & dynamic range() bounds, positive & negative steps
    # ------------------------------------------------------------------

    def test_for_static_and_dynamic_bounds_positive_and_negative_steps(self):
        cases = [
            ("static_1arg", "s = 0\nfor i in range(10):\n    s = s + i\n", {"s": 45.0, "i": 10.0}),
            ("static_2arg", "s = 0\nfor i in range(3, 9):\n    s = s + i\n", {"s": 33.0, "i": 9.0}),
            ("static_pos_step", "s = 0\nfor i in range(2, 15, 3):\n    s = s + i\n", {"s": 40.0, "i": 17.0}),
            ("static_neg_step", "s = 0\nfor i in range(15, 2, -3):\n    s = s + i\n", {"s": 45.0, "i": 0.0}),
            ("static_neg_bounds_pos_step", "s = 0\nfor i in range(-10, -2, 3):\n    s = s + i\n", {"s": -21.0, "i": -1.0}),
            ("static_neg_bounds_neg_step", "s = 0\nfor i in range(-2, -10, -3):\n    s = s + i\n", {"s": -15.0, "i": -11.0}),
            ("static_step_larger_than_span", "s = 0\nfor i in range(0, 3, 10):\n    s = s + 1\n", {"s": 1.0, "i": 10.0}),
            ("dynamic_stop", "n = 8\ns = 0\nfor i in range(n):\n    s = s + i\n", {"s": 28.0, "i": 8.0}),
            ("dynamic_expr_bounds", "a = 2\nb = 5\ns = 0\nfor i in range(a + 1, b * 2):\n    s = s + i\n", {"s": 42.0, "i": 10.0}),
            ("dynamic_step_pos", "a = 1\nb = 10\nc = 2\ns = 0\nfor i in range(a, b, c):\n    s = s + i\n", {"s": 25.0, "i": 11.0}),
            ("dynamic_step_neg", "a = 10\nb = 1\nc = -3\ns = 0\nfor i in range(a, b, c):\n    s = s + i\n", {"s": 21.0, "i": 1.0}),
        ]
        for label, code, expected in cases:
            with self.subTest(label=label):
                self._compile_and_verify(code, label=label, check_vars=expected)

    # ------------------------------------------------------------------
    # 2. Zero-iteration vs guaranteed-nonempty layouts
    # ------------------------------------------------------------------

    def test_zero_iteration_and_guaranteed_nonempty_layouts(self):
        # Pure post-test layout (no entry guard, no unconditional backward jump)
        pure_mlog, _, _ = self._compile_and_verify(
            "s = 0\nfor i in range(5):\n    s = s + 1\n",
            label="pure_post_test_for",
            check_vars={"s": 5.0, "i": 5.0},
        )
        pure_lines = _mlog_lines(pure_mlog)
        self.assertEqual(len(pure_lines), 5)
        self.assertEqual(pure_lines[-1], "jump 2 lessThan i 5")
        self.assertFalse(any(" always " in line for line in pure_lines))

        # Guarded post-test layout for zero-iteration static and dynamic ranges
        zero_cases = [
            ("for_0", "s = 0\nfor i in range(0):\n    s = s + 1\n", {"s": 0.0, "i": 0.0}),
            ("for_neg", "s = 0\nfor i in range(-5):\n    s = s + 1\n", {"s": 0.0, "i": 0.0}),
            ("for_eq_bounds", "s = 0\nfor i in range(5, 5):\n    s = s + 1\n", {"s": 0.0, "i": 5.0}),
            ("for_inverted_pos", "s = 0\nfor i in range(5, 2):\n    s = s + 1\n", {"s": 0.0, "i": 5.0}),
            ("for_inverted_neg", "s = 0\nfor i in range(1, 5, -1):\n    s = s + 1\n", {"s": 0.0, "i": 1.0}),
            ("for_dyn_0", "n = 0\ns = 0\nfor i in range(n):\n    s = s + 1\n", {"s": 0.0, "i": 0.0}),
            ("for_dyn_step_0iter_pos", "a = 10\nb = 5\nc = 2\ns = 0\nfor i in range(a, b, c):\n    s = s + 1\n", {"s": 0.0, "i": 10.0}),
            ("for_dyn_step_0iter_neg", "a = 1\nb = 5\nc = -2\ns = 0\nfor i in range(a, b, c):\n    s = s + 1\n", {"s": 0.0, "i": 1.0}),
            ("while_0iter", "i = 10\ns = 0\nwhile i < 10:\n    s = s + 1\n    i = i + 1\n", {"s": 0.0, "i": 10.0}),
        ]
        for label, code, expected in zero_cases:
            with self.subTest(label=label):
                mlog, _, _ = self._compile_and_verify(code, label=label, check_vars=expected)
                lines = _mlog_lines(mlog)
                self.assertTrue(
                    any(line.startswith("jump ") for line in lines),
                    f"[{label}] expected guard jump",
                )

        # Constant-false while loop folds away completely when fold_constants=True
        wf_mlog, _, _ = self._compile_and_verify(
            "s = 5\nwhile False:\n    s = 99\n",
            label="while_false",
            check_vars={"s": 5.0},
        )
        self.assertEqual(_mlog_lines(wf_mlog), ["set s 5"])

    # ------------------------------------------------------------------
    # 3. Guarded post-test vs pre-test fallback layouts for while
    # ------------------------------------------------------------------

    def test_while_guarded_post_test_and_pre_test_fallback_layouts(self):
        # Rotated guarded post-test: pure simple comparison
        rot_mlog, _, _ = self._compile_and_verify(
            "i = 0\ns = 0\nwhile i < 7:\n    s = s + i\n    i = i + 1\n",
            label="while_rotated_simple",
            check_vars={"i": 7.0, "s": 21.0},
        )
        rot_lines = _mlog_lines(rot_mlog)
        self.assertFalse(any(" always " in line for line in rot_lines))
        self.assertTrue(rot_lines[-1].startswith("jump "))
        self.assertIn("lessThan i 7", rot_lines[-1])

        # Pre-test fallback: 'is not' avoids duplicating strictEqual
        pre_mlog, _, _ = self._compile_and_verify(
            "x = 0\nn = 0\nwhile x is not 4:\n    n = n + 1\n    x = x + 1\n",
            label="while_pretest_is_not",
            check_vars={"x": 4.0, "n": 4.0},
        )
        self.assertEqual(pre_mlog.count("strictEqual"), 1)
        self.assertTrue(_mlog_lines(pre_mlog)[-1].endswith(" always 0 0"))

        # Pre-test fallback: user function call must not duplicate call site
        fn_code = """
x = 0
calls = 0
def keep_going():
    calls = calls + 1
    return x < 4

s = 0
while keep_going():
    s = s + x
    x = x + 1
"""
        fn_mlog, _, _ = self._compile_and_verify(
            fn_code,
            label="while_pretest_func_call",
            allow_functions=True,
            check_vars={"s": 6.0, "x": 4.0, "calls": 5.0},
        )
        self.assertEqual(fn_mlog.count("__ret_keep_going"), 2)

        # Pre-test fallback: memory read in while condition must not duplicate read
        read_code = """
from mlog import write, read
write(1, "cell1", 0)
write(1, "cell1", 1)
write(1, "cell1", 2)
write(0, "cell1", 3)
i = 0
s = 0
while read("cell1", i) != 0:
    s = s + 10
    i = i + 1
"""
        read_mlog, _, _ = self._compile_and_verify(
            read_code,
            label="while_pretest_read_mem",
            check_vars={"i": 3.0, "s": 30.0},
            check_memory={"cell1": {0: 1.0, 1: 1.0, 2: 1.0}},
        )
        self.assertEqual(read_mlog.count("read "), 1)

    # ------------------------------------------------------------------
    # 4. break, continue, and for/while ... else
    # ------------------------------------------------------------------

    def test_break_continue_and_else_semantics(self):
        cases = [
            (
                "for_static_continue_last_executes_else",
                """
s = 0
e = 0
for i in range(1, 10, 2):
    if i == 5:
        continue
    if i == 9:
        continue
    s = s + i
else:
    e = 1
""",
                {"s": 11.0, "i": 11.0, "e": 1.0},
            ),
            (
                "for_static_break_skips_else",
                """
s = 0
e = 0
for i in range(1, 10, 2):
    if i == 5:
        continue
    if i == 7:
        break
    s = s + i
else:
    e = 1
""",
                {"s": 4.0, "i": 7.0, "e": 0.0},
            ),
            (
                "for_zero_iter_executes_else",
                """
b = 0
e = 0
for i in range(0):
    b = 1
else:
    e = 1
""",
                {"b": 0.0, "e": 1.0, "i": 0.0},
            ),
            (
                "for_dyn_step_continue_and_else",
                """
start = 10
stop = 0
step = -2
s = 0
e = 0
for i in range(start, stop, step):
    if i == 6:
        continue
    if i == 2:
        continue
    s = s + i
else:
    e = 1
""",
                {"s": 22.0, "i": 0.0, "e": 1.0},
            ),
            (
                "while_zero_iter_executes_else",
                """
x = 5
b = 0
e = 0
while x < 5:
    b = 1
else:
    e = 1
""",
                {"b": 0.0, "e": 1.0, "x": 5.0},
            ),
            (
                "while_continue_at_exit_executes_else",
                """
i = 0
s = 0
e = 0
while i < 5:
    i = i + 1
    if i == 5:
        continue
    s = s + i
else:
    e = 1
""",
                {"i": 5.0, "s": 10.0, "e": 1.0},
            ),
            (
                "while_break_skips_else",
                """
i = 0
s = 0
e = 0
while i < 5:
    if i == 3:
        break
    s = s + i
    i = i + 1
else:
    e = 1
""",
                {"i": 3.0, "s": 3.0, "e": 0.0},
            ),
            (
                "while_true_break_skips_else",
                """
i = 0
e = 0
while True:
    i = i + 1
    if i == 4:
        break
else:
    e = 1
""",
                {"i": 4.0, "e": 0.0},
            ),
        ]
        for label, code, expected in cases:
            with self.subTest(label=label):
                self._compile_and_verify(code, label=label, check_vars=expected)

    # ------------------------------------------------------------------
    # 5. Nested loops
    # ------------------------------------------------------------------

    def test_nested_loops_mixed_break_continue_and_else(self):
        code = """
total = 0
outer_else = 0
inner_else_count = 0
for i in range(4):
    if i == 1:
        continue
    j = 0
    while j < 4:
        j = j + 1
        if j == 2:
            continue
        if i == 3 and j == 3:
            break
        for k in range(j):
            total = total + i * 10 + k
    else:
        inner_else_count = inner_else_count + 1
else:
    outer_else = 1
"""
        # i=0: j=1 (k=0 -> +0), j=3 (k=0,1,2 -> +0+1+2=3), j=4 (k=0..3 -> +6) -> 9, inner_else++
        # i=1: continue
        # i=2: j=1 (k=0 -> +20), j=3 (k=0,1,2 -> +20+21+22=63), j=4 (k=0..3 -> +20+21+22+23=86) -> 169, inner_else++
        # i=3: j=1 (k=0 -> +30), j=2 continue, j=3 break -> 30, inner_else skipped
        # total = 9 + 169 + 30 = 208
        self._compile_and_verify(
            code,
            label="nested_3level_mixed_else",
            check_vars={"total": 208.0, "outer_else": 1.0, "inner_else_count": 2.0},
        )

    # ------------------------------------------------------------------
    # 6. Loop conditions involving mutable variables
    # ------------------------------------------------------------------

    def test_mutable_loop_variables_and_compound_conditions(self):
        cases = [
            (
                "for_mutate_stop_shrink",
                "n = 10\ns = 0\nfor i in range(n):\n    s = s + 1\n    if i == 3:\n        n = 4\n",
                {"n": 4.0, "s": 4.0, "i": 4.0},
            ),
            (
                "for_mutate_stop_grow",
                "n = 3\ns = 0\nfor i in range(n):\n    s = s + 1\n    if i == 1:\n        n = 5\n",
                {"n": 5.0, "s": 5.0, "i": 5.0},
            ),
            (
                "for_mutate_loop_var",
                "s = 0\nfor i in range(10):\n    s = s + i\n    if i == 2:\n        i = 7\n",
                {"s": 20.0, "i": 10.0},
            ),
            (
                "for_mutate_dynamic_step",
                "start = 0\nstop = 10\nstep = 1\ns = 0\nfor i in range(start, stop, step):\n    s = s + i\n    if i == 2:\n        step = 3\n",
                {"s": 16.0, "i": 11.0, "step": 3.0},
            ),
            (
                "while_compound_and_or",
                "a = 0\nb = 0\nc = 0\nn = 0\nwhile a < 4 and (b < 2 or c < 3):\n    n = n + 1\n    a = a + 1\n    b = b + 1\n    c = c + 1\n",
                {"a": 3.0, "b": 3.0, "c": 3.0, "n": 3.0},
            ),
            (
                "while_not_and",
                "a = 0\nb = 0\nn = 0\nwhile not (a >= 3 and b >= 2):\n    n = n + 1\n    a = a + 1\n    if a > 1:\n        b = b + 1\n",
                {"a": 3.0, "b": 2.0, "n": 3.0},
            ),
            (
                "while_not_or",
                "a = 0\nb = 0\nn = 0\nwhile not (a >= 3 or b >= 2):\n    n = n + 1\n    a = a + 1\n    if a == 2:\n        b = 2\n",
                {"a": 2.0, "b": 2.0, "n": 2.0},
            ),
            (
                "while_arith_expr_cond",
                "i = 0\nlimit = 11\ns = 0\nwhile i * 2 + 1 < limit:\n    s = s + i\n    i = i + 1\n",
                {"i": 5.0, "s": 10.0},
            ),
        ]
        for label, code, expected in cases:
            with self.subTest(label=label):
                self._compile_and_verify(code, label=label, check_vars=expected)

    # ------------------------------------------------------------------
    # 7. Floating-point comparison, epsilon, strictEqual, and null semantics
    # ------------------------------------------------------------------

    def test_floating_point_comparison_and_epsilon_semantics(self):
        cases = [
            (
                "float_exact_quarter",
                "x = 0.0\nn = 0\nwhile x < 1.0:\n    n = n + 1\n    x = x + 0.25\n",
                {"n": 4.0, "x": 1.0},
            ),
            (
                "float_0_1_ieee754_accum",
                "x = 0.0\nn = 0\nwhile x < 1.0:\n    n = n + 1\n    x = x + 0.1\n",
                {"n": 11.0},
            ),
            (
                "float_epsilon_eq_within_1e6",
                "x = 1.0000005\nn = 0\nwhile x == 1.0:\n    n = n + 1\n    x = x + 0.000001\n",
                {"n": 1.0},
            ),
            (
                "float_epsilon_eq_outside_1e6",
                "x = 1.000002\nn = 0\nwhile x == 1.0:\n    n = n + 1\n    x = 2.0\n",
                {"n": 0.0},
            ),
            (
                "float_epsilon_neq_0_3",
                "x = 0.0\nn = 0\nwhile x != 0.3:\n    n = n + 1\n    x = x + 0.1\n    if n >= 10:\n        break\n",
                {"n": 3.0},
            ),
            (
                "float_strict_is_rejects_epsilon",
                "x = 1.0000005\nn = 0\nwhile x is 1.0:\n    n = n + 1\n    x = 2.0\n",
                {"n": 0.0},
            ),
            (
                "float_strict_is_exact_then_epsilon_exit",
                "x = 1.0\nn = 0\nwhile x is 1.0:\n    n = n + 1\n    x = 1.0000005\n",
                {"n": 1.0},
            ),
            (
                "float_strict_is_not_epsilon",
                "x = 1.0000005\nn = 0\nwhile x is not 1.0:\n    n = n + 1\n    x = 1.0\n",
                {"n": 1.0},
            ),
            (
                "not_is_and_not_is_not",
                "x = 0\na = 0\nwhile not (x is 3):\n    a = a + 1\n    x = x + 1\ny = 1\nb = 0\nwhile not (y is not 1):\n    b = b + 1\n    if b == 2:\n        y = 2\n",
                {"a": 3.0, "b": 2.0},
            ),
            (
                "null_eq_zero_true_but_is_zero_false",
                "x = None\na = 0\nwhile x == 0:\n    a = a + 1\n    x = 1\ny = None\nb = 0\nwhile y is 0:\n    b = b + 1\n    y = 1\n",
                {"a": 1.0, "b": 0.0, "y": None},
            ),
            (
                "div_zero_produces_null_num_zero",
                "x = 1 / 0\nn = 0\nwhile x < 1:\n    n = n + 1\n    x = 2\n",
                {"n": 1.0, "x": 2.0},
            ),
            (
                "truthy_float_below_and_above_1e6",
                "x = 0.0000005\na = 0\nwhile x:\n    a = a + 1\n    x = 0\ny = 0.000002\nb = 0\nwhile y:\n    b = b + 1\n    y = 0\n",
                {"a": 0.0, "b": 1.0},
            ),
            (
                "large_int_2_53_precision_empty_and_step2",
                "s1 = 0\nfor i in range(9007199254740992, 9007199254740993):\n    s1 = s1 + 1\ns2 = 0\nfor j in range(9007199254740992, 9007199254740996, 2):\n    s2 = s2 + 1\n",
                {"s1": 0.0, "s2": 2.0},
            ),
        ]
        for label, code, expected in cases:
            with self.subTest(label=label):
                self._compile_and_verify(code, label=label, check_vars=expected)

    # ------------------------------------------------------------------
    # 8. Memory cells, banks, LocalArray, BlockArray, and print traces
    # ------------------------------------------------------------------

    def test_memory_and_array_contents_differential(self):
        # Raw cell1 + bank1 write/read inside nested/rotated loops
        mem_code = """
from mlog import write, read
for i in range(6):
    write((i + 1) * (i + 1), "cell1", i)
total = 0
j = 5
while j >= 0:
    v = read("cell1", j)
    write(v * 2, "bank1", 5 - j)
    total = total + v
    j = j - 1
"""
        self._compile_and_verify(
            mem_code,
            label="raw_cell_and_bank_loops",
            check_vars={"total": 91.0, "j": -1.0},
            check_memory={
                "cell1": {0: 1.0, 1: 4.0, 2: 9.0, 3: 16.0, 4: 25.0, 5: 36.0},
                "bank1": {0: 72.0, 1: 50.0, 2: 32.0, 3: 18.0, 4: 8.0, 5: 2.0},
            },
        )

        # BlockArray backed by cell1
        block_arr_code = """
from mlog.beta import Array
arr = Array[int]("cell1", 5)
arr.fill(0)
for i in range(5):
    if i == 2:
        continue
    arr[i] = (i + 1) * 10
s = 0
for i in range(4, -1, -1):
    s = s + arr[i]
"""
        self._compile_and_verify(
            block_arr_code,
            label="block_array_loops",
            check_vars={"s": 120.0},
            check_memory={"cell1": {0: 10.0, 1: 20.0, 3: 40.0, 4: 50.0}},
        )

        # LocalArray updated in loops
        local_arr_code = """
from mlog.beta import Array
arr = Array[int](3)
arr[0] = 1
arr[1] = 2
arr[2] = 0
for i in range(4):
    arr[0] = arr[0] + i
    arr[1] = arr[1] * 2
arr[2] = arr[0] + arr[1]
r0 = arr[0]
r1 = arr[1]
r2 = arr[2]
"""
        self._compile_and_verify(
            local_arr_code,
            label="local_array_loops",
            check_vars={"r0": 7.0, "r1": 32.0, "r2": 39.0},
        )

    def test_observable_print_and_message_trace_differential(self):
        cases = [
            (
                "for_continue_else_trace",
                """
from mlog import printflush
for i in range(1, 8, 2):
    if i == 5:
        continue
    print(i)
    print(",")
else:
    print("done")
printflush("message1")
""",
                {"message1": "1,3,7,done"},
            ),
            (
                "while_break_skips_else_trace",
                """
from mlog import printflush
i = 0
while i < 5:
    i = i + 1
    if i == 2:
        continue
    if i == 4:
        break
    print(i)
else:
    print("E")
printflush("message1")
""",
                {"message1": "13"},
            ),
            (
                "nested_trace_order",
                """
from mlog import printflush
for i in range(3):
    for j in range(i + 1):
        print(i)
        print(j)
        print(" ")
printflush("message1")
""",
                {"message1": "00 10 11 20 21 22 "},
            ),
        ]
        for label, code, expected_msgs in cases:
            with self.subTest(label=label):
                self._compile_and_verify(code, label=label, check_messages=expected_msgs)

    # ------------------------------------------------------------------
    # 9. Termination behavior (halting vs non-terminating)
    # ------------------------------------------------------------------

    def test_termination_behavior_halting_vs_non_terminating(self):
        # Cleanly terminating loop
        self._compile_and_verify(
            "s = 0\nfor i in range(5):\n    s = s + i\n",
            label="terminating_for",
            max_steps=500,
            expect_halted=True,
            check_vars={"s": 10.0, "i": 5.0},
        )

        # Non-terminating while True: hits step budget identically on VM and JVM
        self._compile_and_verify(
            "x = 0\nwhile True:\n    x = x + 1\n",
            label="non_terminating_while_true",
            max_steps=50,
            expect_halted=False,
        )

    # ------------------------------------------------------------------
    # 10. Pre-test baseline vs rotated post-test semantic parity on JVM
    # ------------------------------------------------------------------

    def test_pretest_baseline_vs_rotated_parity_on_jvm(self):
        """Compare pre-test mlog vs refactored rotated mlog directly on Mindustry JVM."""
        pairs = [
            (
                "for_101",
                "s = 0\nfor i in range(101):\n    s = s + 1\n",
                "\n".join(
                    [
                        "set s 0",
                        "set i 0",
                        "jump 6 greaterThanEq i 101",
                        "op add s s 1",
                        "op add i i 1",
                        "jump 2 always 0 0",
                    ]
                ),
            ),
            (
                "while_101",
                "i = 0\ns = 0\nwhile i < 101:\n    s = s + i\n    i = i + 1\n",
                "\n".join(
                    [
                        "set i 0",
                        "set s 0",
                        "jump 6 greaterThanEq i 101",
                        "op add s s i",
                        "op add i i 1",
                        "jump 2 always 0 0",
                    ]
                ),
            ),
            (
                "for_zero_iter",
                "s = 0\nfor i in range(0):\n    s = s + 1\n",
                "\n".join(
                    [
                        "set s 0",
                        "set i 0",
                        "jump 6 greaterThanEq i 0",
                        "op add s s 1",
                        "op add i i 1",
                        "jump 2 always 0 0",
                    ]
                ),
            ),
        ]
        for label, py_code, pretest_mlog in pairs:
            with self.subTest(label=label):
                rotated_mlog = compile_py(py_code, validate=True).mlog
                r_old = run_with_mindustry(pretest_mlog, max_steps=10_000)
                r_new = run_with_mindustry(rotated_mlog, max_steps=10_000)
                self.assertTrue(r_old.success, r_old.message)
                self.assertTrue(r_new.success, r_new.message)
                self.assertEqual(r_old.halted, True)
                self.assertEqual(r_new.halted, True)
                self.assertEqual(r_old.vars, r_new.vars)
                self.assertEqual(r_old.memory, r_new.memory)
                self.assertEqual(r_old.messages, r_new.messages)
                self.assertEqual(r_old.text_buffer, r_new.text_buffer)

    # ------------------------------------------------------------------
    # 11. Decompiler round-trip semantic parity on JVM
    # ------------------------------------------------------------------

    def test_decompiler_roundtrip_jvm_semantic_parity(self):
        cases = [
            "i = 0\ns = 0\nwhile i < 8:\n    if i == 3:\n        i = i + 1\n        continue\n    s = s + i\n    i = i + 1\n",
            "s = 0\ne = 0\nfor i in range(1, 10, 2):\n    if i == 5:\n        continue\n    if i == 9:\n        break\n    s = s + i\nelse:\n    e = 1\n",
            "n = 6\ns = 0\nfor i in range(n):\n    if i == 2:\n        continue\n    s = s + i\n",
            "a = 0\nb = 0\ns = 0\nwhile a < 4 and b < 3:\n    j = 0\n    while j < 3:\n        s = s + a * 10 + j\n        j = j + 1\n    a = a + 1\n    b = b + 1\n",
        ]
        for idx, code in enumerate(cases):
            with self.subTest(case=idx):
                m1 = compile_py(code, validate=True).mlog
                py_dec = decompile(m1)
                m2 = compile_py(py_dec, allow_functions=True, validate=True).mlog
                r1 = run_with_mindustry(m1, max_steps=10_000)
                r2 = run_with_mindustry(m2, max_steps=10_000)
                self.assertTrue(r1.success, r1.message)
                self.assertTrue(r2.success, r2.message)
                self.assertEqual(r1.halted, r2.halted)
                v1 = {k: v for k, v in r1.vars.items() if not k.startswith("__")}
                v2 = {k: v for k, v in r2.vars.items() if not k.startswith("__") and not k.startswith("tmp_val_")}
                self.assertEqual(v1, v2)
                self.assertEqual(r1.memory, r2.memory)
                self.assertEqual(r1.messages, r2.messages)
                self.assertEqual(r1.text_buffer, r2.text_buffer)


if __name__ == "__main__":
    unittest.main()

"""Curated and deterministic seeded differential corpus for Milestone R.

Every case specifies (name, category, source, options). Deterministic generated
cases record their explicit PRNG seed so every failure is 100% reproducible.
"""

import dataclasses
import random
from typing import List, Optional


@dataclasses.dataclass(frozen=True)
class CorpusCase:
    name: str
    category: str
    source: str
    seed: Optional[int] = None
    allow_functions: bool = True
    fold_constants: bool = True
    max_steps: int = 400
    sample_steps: bool = True
    check_observable_checkpoints: bool = True
    check_io_checkpoints: bool = True
    world_processor: bool = False
    note: str = ""


def _build_curated_cases() -> List[CorpusCase]:
    return [
        # --- 1. Arithmetic & constant folding ---
        CorpusCase(
            name="arith_folded_chain",
            category="arithmetic_folding",
            source=(
                "from mlog import print, stop\n"
                "a = (1 + 2) * (3 + 4) - 5\n"
                "b = (10 // 3) + (10 % 3) + (2 ** 5)\n"
                "c = (a + 7) * (b - 3) + (a ^ b)\n"
                "d = ((a & 15) | (b << 1)) - (c >> 2)\n"
                "print(c)\n"
                "print(':')\n"
                "print(d)\n"
                "stop()\n"
            ),
            fold_constants=True,
        ),
        CorpusCase(
            name="arith_unfolded_chain",
            category="arithmetic_folding",
            source=(
                "from mlog import print, stop\n"
                "a = (1 + 2) * (3 + 4) - 5\n"
                "b = (10 // 3) + (10 % 3) + (2 ** 5)\n"
                "c = (a + 7) * (b - 3) + (a ^ b)\n"
                "d = ((a & 15) | (b << 1)) - (c >> 2)\n"
                "print(c)\n"
                "print(':')\n"
                "print(d)\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="arith_deep_temps_and_self_copy",
            category="arithmetic_folding",
            source=(
                "from mlog import stop\n"
                "x = 3\n"
                "y = 5\n"
                "z = 7\n"
                "x = x\n"
                "r = ((x + y) * (y + z) - (x * z)) + ((x + 1) * (y + 2) + (z + 3))\n"
                "s = (r + x) * (r - y) + (z * 2)\n"
                "t = s + 0\n"
                "u = t\n"
                "u = u\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        # --- 2. Branches & nested control flow ---
        CorpusCase(
            name="branch_nested_empty_else",
            category="branches",
            source=(
                "from mlog import print, stop\n"
                "a = 4\n"
                "b = -2\n"
                "out = 0\n"
                "if a > 0:\n"
                "    if b > 0:\n"
                "        out = 1\n"
                "    elif b == -2:\n"
                "        out = 2\n"
                "    else:\n"
                "        pass\n"
                "else:\n"
                "    pass\n"
                "if out == 2:\n"
                "    if a < 10:\n"
                "        out += 10\n"
                "    else:\n"
                "        pass\n"
                "print(out)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="branch_short_circuit_and_ternary",
            category="branches",
            source=(
                "from mlog import print, stop\n"
                "x = 3\n"
                "y = 0\n"
                "z = 9\n"
                "r = 0\n"
                "if x > 0 and (y != 0 or z > 5):\n"
                "    r = 1 if (x + z) > 10 else 2\n"
                "else:\n"
                "    r = 3\n"
                "w = (x + 1) if (r == 1 and not (y > 0)) else (z - 1)\n"
                "print(r)\n"
                "print(',')\n"
                "print(w)\n"
                "stop()\n"
            ),
        ),
        # --- 3. while/for loops, break, continue, loop else ---
        CorpusCase(
            name="loop_for_break_continue_else_completed",
            category="loops",
            source=(
                "from mlog import print, stop\n"
                "acc = 0\n"
                "hit = 0\n"
                "for i in range(7):\n"
                "    if i % 2 == 0:\n"
                "        continue\n"
                "    acc += i * 2\n"
                "else:\n"
                "    hit = 1\n"
                "print(acc)\n"
                "print(':')\n"
                "print(hit)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="loop_for_break_skips_else",
            category="loops",
            source=(
                "from mlog import print, stop\n"
                "acc = 0\n"
                "hit = 0\n"
                "for i in range(8):\n"
                "    if i == 4:\n"
                "        break\n"
                "    acc += i\n"
                "else:\n"
                "    hit = 99\n"
                "print(acc)\n"
                "print(':')\n"
                "print(hit)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="loop_while_break_continue_else",
            category="loops",
            source=(
                "from mlog import print, stop\n"
                "i = 0\n"
                "s1 = 0\n"
                "e1 = 0\n"
                "while i < 6:\n"
                "    i += 1\n"
                "    if i == 3:\n"
                "        continue\n"
                "    s1 += i\n"
                "else:\n"
                "    e1 = 7\n"
                "j = 0\n"
                "s2 = 0\n"
                "e2 = 0\n"
                "while j < 10:\n"
                "    j += 1\n"
                "    if j == 5:\n"
                "        break\n"
                "    s2 += j\n"
                "else:\n"
                "    e2 = 9\n"
                "print(s1 + e1 + s2 + e2)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="loop_nested_dynamic_range_bound",
            category="loops",
            source=(
                "from mlog import stop\n"
                "n = 4\n"
                "acc = 0\n"
                "for i in range(0, n + 1):\n"
                "    for j in range(1, i + 2, 1):\n"
                "        if j == 3:\n"
                "            continue\n"
                "        acc += (i + 1) * j\n"
                "stop()\n"
            ),
        ),
        # --- 4. Functions & nested calls ---
        CorpusCase(
            name="func_nested_calls_live_temps",
            category="functions",
            source=(
                "from mlog import print, stop\n"
                "def add2(a, b):\n"
                "    t = a + b\n"
                "    return t\n"
                "def mul_add(x, y, z):\n"
                "    p = add2(x, 1) * add2(y, 2)\n"
                "    if p > 10:\n"
                "        return p + add2(z, 3)\n"
                "    return p - z\n"
                "r1 = mul_add(2, 3, 4) + mul_add(1, 1, 2)\n"
                "r2 = add2(r1, mul_add(3, 2, 1))\n"
                "print(r1)\n"
                "print(':')\n"
                "print(r2)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="func_multi_site_distinct_live_temps",
            category="functions",
            source=(
                "from mlog import stop\n"
                "def helper(v):\n"
                "    t1 = (v + 1) * (v + 2)\n"
                "    t2 = (v + 3) * (v + 4)\n"
                "    return t1 + t2\n"
                "a = 2\n"
                "b = 3\n"
                "c = 4\n"
                "x = ((a + b) * (c + 1)) + helper(a) + ((b + 2) * (c + 3))\n"
                "y = ((a + 5) * (b + 6)) + helper(b + 1)\n"
                "z = helper(helper(1))\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="func_early_return_and_empty_else",
            category="functions",
            source=(
                "from mlog import stop\n"
                "def classify(n):\n"
                "    if n < 0:\n"
                "        return -1\n"
                "    elif n == 0:\n"
                "        return 0\n"
                "    else:\n"
                "        pass\n"
                "    if n > 10:\n"
                "        return 2\n"
                "    return 1\n"
                "r = classify(-3) * 1000 + classify(0) * 100 + classify(5) * 10 + classify(20)\n"
                "stop()\n"
            ),
        ),
        # --- 5. Arrays, memory & aliases ---
        CorpusCase(
            name="array_block_fill_alias_rw",
            category="arrays_memory",
            source=(
                "from mlog import read, write, stop\n"
                "from mlog.beta import BlockArray\n"
                "arr = BlockArray('cell1', 12, dtype=int)\n"
                "arr.fill(3)\n"
                "i = 0\n"
                "s = 0\n"
                "while i < 6:\n"
                "    prev = arr[i]\n"
                "    arr[i] = prev * 2 + i\n"
                "    s += arr[i]\n"
                "    i += 1\n"
                "write(s, 'cell1', 15)\n"
                "check = read('cell1', 15) + read('cell1', 2)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="array_local_and_alias_overwrite",
            category="arrays_memory",
            source=(
                "from mlog import read, write, stop\n"
                "idx = 1\n"
                "write(10, 'cell1', idx)\n"
                "a = read('cell1', idx)\n"
                "write(99, 'cell1', idx)\n"
                "b = read('cell1', idx)\n"
                "x = 5\n"
                "y = x\n"
                "x = 42\n"
                "z = y + x + a + b\n"
                "stop()\n"
            ),
        ),
        # --- 6. @counter, labels & jumps ---
        CorpusCase(
            name="counter_explicit_read_bailout",
            category="counter_jumps",
            source=(
                "from mlog import raw, set, stop\n"
                "saved = raw('@counter')\n"
                "if saved >= 0:\n"
                "    x = 1 + 2\n"
                "else:\n"
                "    pass\n"
                "y = x + 3\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="counter_numeric_jump_bailout",
            category="counter_jumps",
            source=(
                "from mlog import jump, stop\n"
                "x = 1\n"
                "jump(3, 'always', 0, 0)\n"
                "x = 999\n"
                "y = x + 5\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="counter_label_and_jump",
            category="counter_jumps",
            source=(
                "from mlog import jump, stop\n"
                "x = 0\n"
                "while x < 5:\n"
                "    x += 1\n"
                "jump(0, 'lessThan', x, 0)\n"
                "y = (x + 1) * (x + 2)\n"
                "stop()\n"
            ),
            note="Numeric jump triggers conservative _check_safe_layout bailout.",
        ),
        # --- 7. Raw MLOG & mixed Python/MLOG ---
        CorpusCase(
            name="raw_pack_unpack_select_lookup",
            category="raw_mixed",
            source=(
                "from mlog import lookup, packcolor, print, select, unpackcolor, stop\n"
                "c = packcolor(0.25, 0.5, 0.75, 1.0)\n"
                "r, g, b, a = unpackcolor(c)\n"
                "it = lookup('item', 0)\n"
                "flag = 1\n"
                "picked = select(flag == 1, r + g, b + a)\n"
                "print(picked)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="raw_radar_sort_order_temp",
            category="raw_mixed",
            source=(
                "from mlog import print, radar, stop\n"
                "order = 1\n"
                "t = radar('enemy', 'any', 'any', 'distance', 'turret1', order + 0)\n"
                "print(t)\n"
                "stop()\n"
            ),
            fold_constants=False,
            note="Exposes R1 defect #3: _RAW_KEYWORD_INDICES['radar'] wrongly includes arg 5 (sortOrder).",
        ),
        CorpusCase(
            name="raw_ubind_temp_arg",
            category="raw_mixed",
            source=(
                "from mlog import print, raw, spawn, ubind, stop\n"
                "u0 = spawn('@flare', 10, 10, 0, '@sharded', True)\n"
                "t = 0\n"
                "ubind(t + 0)\n"
                "print(raw('@unit'))\n"
                "stop()\n"
            ),
            fold_constants=False,
            world_processor=True,
            note="Regression for R1 defect #1: _RAW_KEYWORD_INDICES['ubind'] wrongly included arg 0 (type).",
        ),
        CorpusCase(
            name="raw_spawn_temp_arg",
            category="raw_mixed",
            source=(
                "from mlog import print, spawn, stop\n"
                "t = 1\n"
                "u = spawn(t + 0, 10, 10, 0, '@sharded', True)\n"
                "print(u)\n"
                "stop()\n"
            ),
            fold_constants=False,
            world_processor=True,
            note="Regression for R1 defect #2: _RAW_KEYWORD_INDICES['spawn'] wrongly included arg 0 (type).",
        ),
        CorpusCase(
            name="raw_setprop_temp_arg",
            category="raw_mixed",
            source=(
                "from mlog import print, setprop, spawn, stop\n"
                "u = spawn('@flare', 10, 10, 0, '@sharded', True)\n"
                "v = 0\n"
                "setprop(v + 0, u, 50)\n"
                "print(u)\n"
                "stop()\n"
            ),
            fold_constants=False,
            world_processor=True,
            note="Regression for R1 defect #4: _RAW_KEYWORD_INDICES['setprop'] wrongly included arg 0 (type).",
        ),
        CorpusCase(
            name="raw_weatherset_temp_arg",
            category="raw_mixed",
            source=(
                "from mlog import print, weathersense, weatherset, stop\n"
                "w = 0\n"
                "weatherset(w + 0, True)\n"
                "print(weathersense('@rain'))\n"
                "stop()\n"
            ),
            fold_constants=False,
            world_processor=True,
            note="Regression for R1 defect #5: _RAW_KEYWORD_INDICES['weatherset'] wrongly included arg 0 (weather).",
        ),
        CorpusCase(
            name="raw_print_format_flush",
            category="raw_mixed",
            source=(
                "from mlog import format, print, printchar, printflush, stop\n"
                "x = 12\n"
                "print('v={0}')\n"
                "format(x + 3)\n"
                "printchar(33)\n"
                "printflush('message1')\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="raw_sensor_getlink_draw",
            category="raw_mixed",
            source=(
                "from mlog import draw, drawflush, getlink, sensor, stop\n"
                "blk = getlink(0)\n"
                "hp = sensor(blk, '@health')\n"
                "draw('clear', 0, 0, 0, 0, 0, 0)\n"
                "draw('color', 255, 128, 0, 255, 0, 0)\n"
                "draw('rect', 0, 0, 10 + 5, 20, 0, 0)\n"
                "drawflush('display1')\n"
                "stop()\n"
            ),
        ),
        # --- 8. Content-aware & SourceMap (tested explicitly in TestMilestoneRJVM too) ---
        CorpusCase(
            name="content_copper_and_flare_literals",
            category="content_sourcemap",
            source=(
                "from mlog import print, raw, stop\n"
                "item = raw('@copper')\n"
                "unit_t = raw('@flare')\n"
                "x = 5\n"
                "if x > 2:\n"
                "    print(item)\n"
                "    print(':')\n"
                "    print(unit_t)\n"
                "else:\n"
                "    pass\n"
                "stop()\n"
            ),
        ),
        # --- 9. Boundary values, negative numbers, floats & overflow ---
        CorpusCase(
            name="boundary_neg_mod_floordiv_divzero",
            category="boundaries",
            source=(
                "from mlog import stop\n"
                "a = -7\n"
                "b = 3\n"
                "c = 0\n"
                "m1 = a % b\n"
                "m2 = 7 % -3\n"
                "m3 = -7 % -3\n"
                "fd1 = a // b\n"
                "fd2 = 7 // -3\n"
                "dz = a / c\n"
                "fz = a // c\n"
                "neg0 = -0.0\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="boundary_large_ints_and_int64_min",
            category="boundaries",
            source=(
                "from mlog import stop\n"
                "max_safe = 9007199254740991\n"
                "min_safe = -9007199254740991\n"
                "over = max_safe + 10\n"
                "under = min_safe - 10\n"
                "i64_min = -9223372036854775808\n"
                "f_tiny = 1e-10\n"
                "f_big = 1e20\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        # --- 10. Side effects, random & instruction ordering ---
        CorpusCase(
            name="order_print_and_write_interleaved",
            category="side_effects_order",
            source=(
                "from mlog import print, printflush, read, write, stop\n"
                "write(1, 'cell1', 0)\n"
                "a = read('cell1', 0)\n"
                "print(a)\n"
                "write(2, 'cell1', 0)\n"
                "b = read('cell1', 0)\n"
                "print(',')\n"
                "print(b)\n"
                "printflush('message1')\n"
                "write(a + b, 'cell1', 1)\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="order_special_time_tick_reads",
            category="side_effects_order",
            source=(
                "from mlog import raw, wait, stop\n"
                "t0 = raw('@tick')\n"
                "ms0 = raw('@time')\n"
                "t1 = raw('@tick')\n"
                "ms1 = raw('@time')\n"
                "dt = t1 - t0\n"
                "dms = ms1 - ms0\n"
                "stop()\n"
            ),
        ),
        CorpusCase(
            name="order_direct_dest_fold_across_assign",
            category="side_effects_order",
            source=(
                "from mlog import op, raw, set, stop\n"
                "a = 2\n"
                "b = 3\n"
                "x = 0\n"
                "z = 0\n"
                "op('add', '__tmp0', a, b)\n"
                "set('z', 10)\n"
                "set('x', raw('__tmp0'))\n"
                "stop()\n"
            ),
            note="Regression for R1 finding #10: Rule 3 direct-dest folding must not reorder user var x vs z.",
        ),
    ]


def _gen_expr(rng: random.Random, vars_pool: List[str], depth: int = 0) -> str:
    if depth >= 2 or rng.random() < 0.35:
        if rng.random() < 0.55 and vars_pool:
            return rng.choice(vars_pool)
        return str(rng.choice([-7, -3, -1, 0, 1, 2, 3, 5, 8, 13]))
    kind = rng.choice(["bin", "bit", "tern"])
    left = _gen_expr(rng, vars_pool, depth + 1)
    right = _gen_expr(rng, vars_pool, depth + 1)
    if kind == "bin":
        op = rng.choice(["+", "-", "*"])
        return f"({left} {op} {right})"
    if kind == "bit":
        op = rng.choice(["&", "|", "^"])
        return f"({left} {op} {right})"
    cond = f"({rng.choice(vars_pool)} {rng.choice(['<', '<=', '>', '>=', '==', '!='])} {rng.choice([-2, 0, 2, 5])})"
    return f"({left} if {cond} else {right})"


def _gen_seeded_program(seed: int) -> CorpusCase:
    rng = random.Random(seed)
    lines: List[str] = [
        "from mlog import print, printflush, read, write, stop",
    ]
    vars_pool = ["a", "b", "c", "acc"]
    for v in vars_pool:
        lines.append(f"{v} = {rng.randint(-5, 9)}")

    # Optionally emit 1-2 helper functions
    fn_names: List[str] = []
    if rng.random() < 0.65:
        n_fns = rng.randint(1, 2)
        for fi in range(n_fns):
            fn = f"fn_{fi}"
            fn_names.append(fn)
            lines.append(f"def {fn}(p, q):")
            lines.append(f"    t = ({rng.choice(['p', 'q'])} + {rng.randint(1, 4)}) * ({rng.choice(['p', 'q'])} - {rng.randint(-2, 3)})")
            if rng.random() < 0.5:
                lines.append("    if t > 5:")
                lines.append(f"        return t + {rng.randint(1, 5)}")
            lines.append(f"    return t + {rng.randint(-3, 3)}")

    n_stmts = rng.randint(4, 7)
    for si in range(n_stmts):
        kind = rng.choice(["assign", "if", "for", "while", "mem", "call"])
        if kind == "assign":
            tgt = rng.choice(vars_pool)
            lines.append(f"{tgt} = {_gen_expr(rng, vars_pool)}")
        elif kind == "if":
            cv = rng.choice(vars_pool)
            cmp_op = rng.choice(["<", "<=", ">", ">=", "==", "!="])
            rhs = rng.randint(-4, 8)
            lines.append(f"if {cv} {cmp_op} {rhs}:")
            lines.append(f"    {rng.choice(vars_pool)} = {_gen_expr(rng, vars_pool)}")
            if rng.random() < 0.5:
                lines.append("    if acc != 0:")
                lines.append(f"        acc += {rng.randint(1, 5)}")
            if rng.random() < 0.4:
                lines.append("else:")
                lines.append("    pass")
            elif rng.random() < 0.7:
                lines.append("else:")
                lines.append(f"    {rng.choice(vars_pool)} = {_gen_expr(rng, vars_pool)}")
        elif kind == "for":
            lv = f"i_{si}"
            bound = rng.randint(2, 5)
            lines.append(f"for {lv} in range({bound}):")
            if rng.random() < 0.35:
                lines.append(f"    if {lv} == 1:")
                lines.append("        continue")
            if rng.random() < 0.35:
                lines.append(f"    if {lv} == {bound - 1}:")
                lines.append("        break")
            lines.append(f"    acc += {lv} + {rng.choice(vars_pool)}")
            if rng.random() < 0.45:
                lines.append("else:")
                lines.append(f"    acc += {rng.randint(10, 20)}")
        elif kind == "while":
            cv = f"w_{si}"
            limit = rng.randint(2, 4)
            lines.append(f"{cv} = 0")
            lines.append(f"while {cv} < {limit}:")
            lines.append(f"    {cv} += 1")
            if rng.random() < 0.4:
                lines.append(f"    if {cv} == 2:")
                lines.append("        continue")
            lines.append(f"    acc = (acc + {cv}) ^ {rng.randint(1, 7)}")
            if rng.random() < 0.4:
                lines.append("else:")
                lines.append(f"    c += {rng.randint(1, 4)}")
        elif kind == "mem":
            slot = rng.randint(0, 7)
            lines.append(f"write({_gen_expr(rng, vars_pool)}, 'cell1', {slot})")
            lines.append(f"{rng.choice(vars_pool)} = read('cell1', {slot}) + {rng.randint(-2, 5)}")
        elif kind == "call" and fn_names:
            fn = rng.choice(fn_names)
            e1 = _gen_expr(rng, vars_pool, depth=1)
            e2 = _gen_expr(rng, vars_pool, depth=1)
            lines.append(f"acc = {fn}({e1}, {e2}) + {rng.choice(vars_pool)}")
        else:
            lines.append(f"acc += {_gen_expr(rng, vars_pool)}")

    lines.append("print(acc)")
    lines.append("printflush('message1')")
    lines.append("stop()")

    return CorpusCase(
        name=f"seeded_{seed}",
        category="seeded_generated",
        source="\n".join(lines) + "\n",
        seed=seed,
        fold_constants=(seed % 2 == 0),
        max_steps=800,
    )


def build_cross_feature_cases() -> List[CorpusCase]:
    """Curated cross-feature programs where multiple optimizer passes interact."""
    return [
        CorpusCase(
            name="cross_loops_calls_early_return_temps",
            category="cross_feature",
            source=(
                "from mlog import print, printflush, stop\n"
                "def score(x, y):\n"
                "    t = (x + 1) * (y + 2)\n"
                "    if t < 10:\n"
                "        return t + 5\n"
                "    elif t == 12:\n"
                "        return t * 2\n"
                "    else:\n"
                "        pass\n"
                "    return t - 3\n"
                "acc = 0\n"
                "for i in range(6):\n"
                "    if i == 1:\n"
                "        continue\n"
                "    if i == 5:\n"
                "        break\n"
                "    j = 0\n"
                "    while j < 3:\n"
                "        j += 1\n"
                "        if j == 2 and i == 3:\n"
                "            continue\n"
                "        acc += score(i + 0, j + 1) + ((i + j) * 2)\n"
                "    else:\n"
                "        acc += 1\n"
                "else:\n"
                "    acc += 100\n"
                "print(acc)\n"
                "printflush('message1')\n"
                "stop()\n"
            ),
            fold_constants=False,
            max_steps=800,
        ),
        CorpusCase(
            name="cross_branch_empty_else_self_copy_chain",
            category="cross_feature",
            source=(
                "from mlog import print, stop\n"
                "a = 3\n"
                "b = 5\n"
                "c = 0\n"
                "a = a\n"
                "if a > 0:\n"
                "    if b > 4:\n"
                "        if a + b > 7:\n"
                "            c = (a + 1) * (b + 2)\n"
                "        else:\n"
                "            pass\n"
                "    else:\n"
                "        pass\n"
                "else:\n"
                "    pass\n"
                "d = c + 0\n"
                "d = d\n"
                "e = d if (a < b and c > 0) else (b - a)\n"
                "print(e)\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="cross_block_array_loop_funcs_raw",
            category="cross_feature",
            source=(
                "from mlog import print, printflush, read, raw, write, stop\n"
                "from mlog.beta import BlockArray\n"
                "def mix(v, k):\n"
                "    return (v * 3 + k) ^ (k + 1)\n"
                "arr = BlockArray('cell1', 8, dtype=int)\n"
                "arr.fill(2)\n"
                "total = 0\n"
                "for idx in range(6):\n"
                "    if idx == 2:\n"
                "        continue\n"
                "    cur = arr[idx]\n"
                "    arr[idx] = mix(cur + 0, idx + 1)\n"
                "    total += arr[idx]\n"
                "    if total > 40:\n"
                "        break\n"
                "else:\n"
                "    total += 7\n"
                "write(total, 'cell1', 10)\n"
                "snap = read('cell1', 10) + read('cell1', 0)\n"
                "print(snap)\n"
                "printflush('message1')\n"
                "stop()\n"
            ),
            fold_constants=False,
            max_steps=800,
        ),
        CorpusCase(
            name="cross_content_aware_branch_func_temps",
            category="cross_feature",
            source=(
                "from mlog import print, printflush, raw, stop\n"
                "def pick(flag):\n"
                "    it_a = raw('@copper')\n"
                "    it_b = raw('@lead')\n"
                "    if flag > 0:\n"
                "        return it_a\n"
                "    else:\n"
                "        pass\n"
                "    return it_b\n"
                "a = pick(1)\n"
                "b = pick(0)\n"
                "print(a)\n"
                "print(':')\n"
                "print(b)\n"
                "printflush('message1')\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="cross_raw_barrier_mixed_temps_jumps",
            category="cross_feature",
            source=(
                "from mlog import op, print, read, raw, set, write, stop\n"
                "x = 4\n"
                "y = 6\n"
                "t = (x + 1) * (y + 2)\n"
                "write(t, 'cell1', 0)\n"
                "raw('sync x')\n"
                "v = read('cell1', 0)\n"
                "if v > 10:\n"
                "    u = (v + x) * (y + 0)\n"
                "    print(u)\n"
                "else:\n"
                "    pass\n"
                "raw('sync y')\n"
                "z = (v + 3) + (x + y)\n"
                "z = z\n"
                "print(z)\n"
                "stop()\n"
            ),
            fold_constants=False,
        ),
        CorpusCase(
            name="cross_counter_and_temp_bailout_with_funcs",
            category="cross_feature",
            source=(
                "from mlog import print, raw, stop\n"
                "def dbl(n):\n"
                "    return (n + 0) * 2\n"
                "pc = raw('@counter')\n"
                "res = 0\n"
                "if pc >= 0:\n"
                "    res = dbl(5 + 1)\n"
                "else:\n"
                "    pass\n"
                "print(res)\n"
                "stop()\n"
            ),
            fold_constants=False,
            note="Non-protocol @counter read triggers conservative whole-pipeline bailout even with functions.",
        ),
    ]


def build_corpus(*, num_generated: int = 40, base_seed: int = 20261223) -> List[CorpusCase]:
    cases = _build_curated_cases()
    for offset in range(num_generated):
        cases.append(_gen_seeded_program(base_seed + offset))
    return cases

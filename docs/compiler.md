# Python → MLog Compiler

This document details the architecture and operational passes of the `mlog-py` compiler subsystem.

---

## 1. Supported Language Subset

The compiler targets a strict, strongly-typed subset of Python designed for Mindustry processor execution:

| Feature | Supported Syntax | Output MLog Example |
| :--- | :--- | :--- |
| **Assignments** | `x = 10`, `b = a` | `set x 10`, `set b a` |
| **Arithmetic** | `+`, `-`, `*`, `/`, `//`, `%`, `**` | `op add`, `op sub`, `op mul`, `op div`, `op idiv`, `op emod`, `op pow` |
| **Bitwise Operators** | `&`, `\|`, `^`, `~`, `<<`, `>>` | `op and`, `op or`, `op xor`, `op not`, `op shl`, `op shr` |
| **Math Functions** | `min(a, b)`, `max(a, b)`, `abs(x)`, `math.*` (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log`, `log10`) | `op min`, `op max`, `op abs`, `op floor`, `op len`, `op angle`, etc. |
| **Comparisons** | `==`, `!=`, `<`, `<=`, `>`, `>=` | `op equal`, `op notEqual`, `op lessThan`, `op lessThanEq` |
| **Boolean Logic** | `and`, `or`, `not` | Short-circuit conditional jumps |
| **Ternary Operator** | `a if cond else b`, `select(...)` | `select dest op comp0 comp1 a b` or short-circuit jumps |
| **Color Operations** | `packcolor(r, g, b, a)`, `unpackcolor(r, g, b, a, col)`, `r, g, b, a = unpackcolor(col)` | `packcolor dest r g b a`, `unpackcolor r g b a col` |
| **Output & Formatting** | `printchar(val)`, `format(val)`, `f"..."` | `printchar val`, `format val`, `print "template"` |
| **Rate Control** | `setrate(ipt)` | `setrate ipt` |
| **Control Flow** | `if`, `elif`, `else`, `while`, `for ... in range(...)`, `break`, `continue` | Forward and backward numeric jumps |
| **Built-in Registers** | `@counter`, `@time`, `@tick`, `@unit` | Runtime processor registers |
| **Intrinsics** | `sensor()`, `control()`, `draw()`, `read()`, `write()`, etc. | Canonical Mindustry Logic instructions |
| **Typed Arrays** | `Array(...)`, `LocalArray[T](N)`, `BlockArray[T](blk, N)`, `arr[i]`, `len(arr)` | Processor registers or `read`/`write` (+ `logic_id` encode/decode) |
| **Augmented Assignments** | `x += 1`, `arr[i] += 5`, `x *= 2`, `flags[i] &= True` | In-place update `op add x x 1`, single-offset `read -> op -> write` |
| **Named Constants (`IntEnum`, `IntFlag`)** | `class State(IntEnum): ...`, `class Flags(IntFlag): A = auto()` | Compile-time constant & bitmask substitution (zero runtime overhead) |
| **Constant Tuples (`ConstTable`)** | `ORES = (items.copper, items.lead)`, `for ore in ORES:`, `ORES[k]` | Zero-register-init unrolled loops & constant-folded indexing |
| **Compile-Time Flags & Assertions** | `-D KEY=VAL` / `--define`, `if DEBUG: ...`, `static_assert(cond, msg)` | Compile-time constant overrides, dead-branch pruning & invariant checks |

### Explicitly Rejected Constructs

Features incompatible with Mindustry's flat processor memory model are rejected during AST validation:

- **Classes & Objects**: `class` (except `IntEnum` and `IntFlag` subclasses for compile-time constants/bitmasks), inheritance, methods
- **Dynamic Data Collections**: Lists (`[]`), Dictionaries (`{}`), Sets, and dynamic/mutable Tuples (use fixed-size `Array`/`LocalArray`/`BlockArray` or read-only compile-time constant tuples `ConstTable` instead)
- **Dynamic Container Iteration**: `for ... in <dynamic collection>` (only `range(...)` and compile-time constant tuples are supported), list comprehensions, generator expressions
- **Exceptions**: `try/except`, `raise`, `finally`
- **Asynchronous Code**: `async def`, `await`

### Static Memory Allocation & Array API

The compiler provides a high-level `Array` abstraction backed by hardware Memory Cells and Memory Banks:

```python
from mlog import Array

# Allocate array of 10 integers on cell1 (default dtype=int)
arr_int = Array("cell1", size=10)
arr_int[0] = 42

# Allocate array of 10 floating-point numbers on cell1 (dtype=float)
arr_float = Array("cell1", size=10, dtype=float)
arr_float[0] = 3.14159

# Allocate array of 10 booleans on cell1 (dtype=bool)
arr_bool = Array("cell1", size=10, dtype=bool)
arr_bool[0] = True
```

- **Hardware Capacities & Naming**:
  - Memory Cell (`cell`, `cell1`, `cell2`, ... matching `^cell\d*$`): maximum 64 slots (indices `0..63`).
  - Memory Bank (`bank`, `bank1`, `bank2`, ... matching `^bank\d*$`): maximum 512 slots (indices `0..511`).
  - Block names are normalized case-insensitively (`cell1` and `Cell1` reference the same physical block).
- **Data Types (`dtype`)**:
  - `dtype=int` (default): stores integers. Literal float, string, and boolean assignments are strictly rejected at compile time.
  - `dtype=float`: stores 64-bit IEEE 754 floating-point numbers. Supports float literals, integer literals, and runtime numeric expressions (e.g. `sensor(...)`). String and boolean literals are rejected.
  - `dtype=bool`: stores boolean flags encoded strictly as `False = 0`, `True = 1` (`0.0` and `1.0` in Mindustry double registers).
    - **Literal assignment**: only `True` and `False` are permitted; integer (`0`, `1`), float, and string literals are strictly rejected at compile time and runtime.
    - **Dynamic expression policy**: comparisons (`x > y`) and boolean operations (`not x`) write `0` or `1` directly. General dynamic expressions are automatically normalized via `op notEqual __bool_val expr 0` to preserve the `0`/`1` memory invariant.
    - **NaN / Infinity truthiness nuance**: in Mindustry Logic VM, `LVar.setnum` converts `NaN` and `Infinity` to object `null` (treated as `0.0` in numeric operations), so `op notEqual` normalizes them to `0` (False). In contrast, native Python evaluates `bool(float('nan'))` and `bool(float('inf'))` as `True`.
    - **Reading policy & foreign data divergence**:
      - In runtime Python emulation, reading an element returns `bool` (`True` or `False`). If memory contains a value other than `0` or `1` (e.g. from foreign processor memory corruption or raw `write`), runtime emulation strictly raises `ValueError`.
      - In compiled MLog, reading emits zero-overhead `read dest cell addr` without redundant normalization. If foreign data like `42` exists in the cell, MLog truthiness (`if arr[i]:` testing `!= 0`) evaluates to true, while exact equality (`if arr[i] == True:` testing `== 1`) evaluates to false.
  - Array indices (`arr[i]`): must always be integer slots (`0 <= i < size`) regardless of `dtype`.
- **Static Allocator (`mlog/allocator.py`)**:
  - Allocates non-overlapping contiguous slices in independent address spaces per block.
  - Slices are packed starting at offset `0`. Subsequent arrays on the same block advance the offset.
  - Enforces total allocated size $\le$ block capacity; raises compile-time errors if capacity is exceeded.
  - Top-level arrays are registered in a compiler pre-pass, ensuring full visibility inside procedures (`allow_functions=True`).
- **Index Bounds & Type Safety Limits**:
  - **Static bounds checking**: Literal indices outside `[0, size - 1]` trigger compile-time `CompileError`. Literal negative indices, floats, strings, and booleans are strictly rejected at compile time.
  - **Unchecked dynamic bounds**: For dynamic indices (`arr[i]` where `i` is a variable or runtime expression), bounds checking is not emitted by default to preserve processor instruction budget (1000 instruction limit). If a dynamic index exceeds `size` on a shared block, it may access or overwrite adjacent arrays on that block.
  - **Type enforcement limits**: Array elements must match the array's `dtype`. Dynamic expressions write their computed runtime value directly to the underlying memory block.
  - **Constant length**: `len(arr)` resolves at compile time to the static integer size.
- **Base Offset Optimization**:
  - When `base_offset == 0`, dynamic index reads/writes directly reference the index operand without an extra addition instruction.
  - When `base_offset > 0`, the compiler emits `op add __tmp index base_offset` before `read`/`write`.

#### Shared Memory Protocol & Header Pattern (Inter-Processor Communication)

To safely store metadata/scalar variables alongside contiguous data on a shared Memory Bank (512 slots) or Memory Cell (64 slots), follow the **Header Protocol** pattern.

##### 1. Layout Convention
- **Header Slots `0..2`**: Reserved for 3 scalar variables (e.g. status flag, record count, timestamp/checksum).
- **Data Slots `3..511`**: Allocated contiguously for the main data array (up to 509 elements on a Memory Bank, or 61 elements on a Memory Cell).

```text
Memory Bank Slot Layout:
[0]         [1]        [2]         │ [3]      [4]     ...    [N+2]   │ [N+3 ... 511]
┌───────────┬──────────┬───────────┼──────────┬───────┬──────┬───────┼───────────────┐
│ scalar_0  │ scalar_1 │ scalar_2  │ data[0]  │data[1]│ ...  │data[N]│   Available   │
└───────────┴──────────┴───────────┴──────────┴───────┴──────┴───────┴───────────────┘
▲                                  ▲
└── Base Offset = 0                └── Base Offset = 3 (Data Array)
```

##### 2. Idiomatic Implementation in `mlog-py`

```python
from mlog import Array

# Header Block (Slots 0..2): 3 scalar variables
header = Array("bank1", size=3, dtype="float")

# Data Block (Slots 3..511): Data array (max 509 elements)
data = Array("bank1", size=509, dtype="float")

# Writing / reading scalars
header[0] = 1.0     # Status flag (0 = writing, 1 = ready)
header[1] = 100.0   # Payload item count
header[2] = 999.0   # Checksum / heartbeat

# Writing / reading data array
data[0] = 42.0      # Compiles to: write 42.0 bank1 3
data[i] = val       # Compiles to: op add __tmp i 3 -> write val bank1 __tmp
```

Alternatively, 3 separate 1-element arrays can be declared:
```python
status = Array("bank1", size=1, dtype="float")  # Slot 0
count  = Array("bank1", size=1, dtype="float")  # Slot 1
seq    = Array("bank1", size=1, dtype="float")  # Slot 2
data   = Array("bank1", size=509, dtype="float") # Slots 3..511
```

##### 3. Capacity Enforcement & Overflow Prevention
- Memory Bank capacity is strictly 512 slots (`0..511`).
- The static allocator tracks the cumulative offset: `3 (header) + 509 (data) = 512` slots.
- Requesting `size > 509` (e.g. `Array("bank1", size=510)`) triggers a compile-time error:
  `CompileError: out of memory on block 'bank1': requested 510 slots (starting at offset 3), but capacity is 512 (available: 509)`.
- Multiple arrays allocated after the header are packed contiguously without overlapping (`header` at offset 0, `arr1` at offset 3, `arr2` at offset $3 + \text{size}_1$, etc.).

##### 4. Inter-Processor Protocol (Reading from External Processors)
When another Mindustry logic processor reads from the shared `bank1`:
```mlog
# 1. Read header scalars from slots 0, 1, 2
read ready_flag bank1 0
read data_count bank1 1
read heartbeat  bank1 2

# 2. Read element i of data array (offset 3)
op add addr i 3
read item bank1 addr
```

> [!WARNING]
> **Low-Level `read` / `write` vs Allocator Protection**:
> The low-level intrinsics `write(val, block, addr)` and `read(dest, block, addr)` emit raw Mindustry memory instructions and **bypass `MemoryBlockAllocator` entirely**.
> - Calling `write(x, "bank1", 0)` without declaring a header `Array` will silently collide with any `Array` that starts at offset 0.
> - The allocator only tracks and protects memory regions declared via `Array(...)`. Always declare memory regions with `Array` to ensure compile-time collision prevention and capacity bounds checking.

### Unified & Hardware-Honest Typed Array Architecture (ADR-007)

Formalized in [ADR-005](adr/0005-p9-p12-hybrid-array-architecture.md) and promoted to top-level `mlog` in [ADR-007](adr/0007-hardware-honest-in-game-typed-arrays.md) (`v0.13.0`), `mlog-py` provides a unified, hardware-honest typed array architecture covering both processor registers and physical memory blocks (`mlog.beta` remains an exact backward-compatible alias):

```python
from mlog import Array, BlockArray, Color, Item, LocalArray, Unit
from mlog.content import items

# 1. Register-backed LocalArray: Zero hardware memory cells required!
# Natively stores primitives and all 10 in-game types in processor registers.
coords = Array[float](2)
coords[0] = 120.0
coords[1] = 45.5
coords[0] += 15.0

squad = LocalArray[Unit](4)              # Live @unit handles (register-only)
ore_slots = LocalArray[Item](2, default=items.copper)

# 2. Hardware block-backed BlockArray: Single physical block (Cell/Bank)
# Direct 64-bit IEEE-754 double storage for int/float/bool/Color/Any:
buffer = Array[int]("bank1", 64)
buffer.fill(0)
for i in range(10):
    buffer[i] = i * 5

palette = BlockArray[Color]("cell1", 8)  # Packed RGBA doubles directly

# Automatic native 0-based logic_id encode/decode for Item/Liquid/Block/UnitType:
saved_items = BlockArray[Item]("cell2", 16)
saved_items[0] = items.copper            # Emits: write 0 cell2 0 (static logic_id)
saved_items[i] = runtime_item            # Emits: sensor __tmp runtime_item @id -> write
recovered = saved_items[i]               # Emits: read __tmp cell2 i -> lookup item recovered __tmp
```

#### Dual Backend Model

| Backend | Class | Instantiation | Storage | Dynamic Indexing (`arr[i]`) | Max Size | Physical Block |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Register** | `LocalArray` | `Array(size)` or `Array[T](size)` | CPU Registers (`arr_0`, `arr_1`, ...) | No (Static constants only) | 64 | None (0 blocks) |
| **Hardware** | `BlockArray` | `Array(block, size)` or `Array[T](block, size)` | Memory Cell (64) / Bank (512) | Yes (Mlog `read`/`write`) | Block capacity | Linked block |

#### Hardware-Honest Element Types (ADR-007)

Top-level `mlog` exports ten first-class in-game type tokens usable both as generic subscripts (`Array[Item](4)`) and string `dtype` (`dtype="item"`):

- **Static Content Types**: `Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`.
- **Runtime Entity / Value Types**: `Building`, `Unit`, `Color` (64-bit packed RGBA double), alongside `int`, `float`, `bool`, `str`, `Any`.
- **`LocalArray[T]`** natively supports all 15 element types with compile-time assignment, `default`, and `.fill()` type checking.
- **`BlockArray[T]`**:
  - Stores `int`, `float`, `bool`, `Color`, and `Any` directly via `read`/`write`.
  - Encodes/decodes `Item`, `Liquid`, `Block`, and `UnitType` via native 0-based `logic_id` (`write <id>` for static literals, `sensor @id` + `write` for runtime variables, `read` + `lookup <cat>` on reads), rejecting content entries without a valid `logic_id` (such as `blocks.air`).
  - Rejects non-storable live references and non-lookup content (`Unit`, `Building`, `str`, `StatusEffect`, `Team`, `Weather`) at compile time with an actionable diagnostic recommending `LocalArray[T]`.

#### Key Invariants and Platform Constraints

1. **Zero-Block Register Optimization**: `LocalArray` allows scripts to allocate fixed-size array structures (e.g. 2D/3D vectors, lookup tables, intermediate state buffers) with zero hardware memory blocks linked to the processor.
2. **Static Indexing Constraint on `LocalArray`**: Because Mindustry processor registers are statically named in instruction text and cannot be computed via dynamic pointer indirection, expressions like `coords[i]` where `i` is a variable or runtime expression are rejected at compile time with `CompileError`. For dynamic variable indexing, developers must use `BlockArray`.
3. **Capacity Constraints**: `LocalArray` size is restricted to $1 \le \text{size} \le 64$ to avoid exhausting the processor register pool. `BlockArray` capacity is strictly bound by the linked block type (64 for Memory Cell, 512 for Memory Bank).
4. **No `.block` Attribute on `LocalArray`**: Because `LocalArray` exists entirely within processor registers, accessing `.block` raises `AttributeError` at runtime and a compile-time error during compilation.
5. **Backward Compatibility**: `from mlog import Array` preserves all existing `Array("cell1", size=10)` packing/slicing programs verbatim, and `from mlog.beta import Array, LocalArray, BlockArray` remains an exact alias (`mlog.beta.Array is mlog.Array`).

### Augmented Assignment & Single-Evaluation Semantics

The compiler fully supports in-place augmented assignments on scalar variables and array elements:

```python
x += 1
total *= 2
arr[i] += 10
flags[0] ^= True
```

- **Supported Operators (12 total)**:
  - Arithmetic: `+=` (`add`), `-=` (`sub`), `*=` (`mul`), `/=` (`div`), `//=` (`idiv`), `%=` (`emod`), `**=` (`pow`)
  - Bitwise: `&=` (`and`), `|=` (`or`), `^=` (`xor`), `<<=` (`shl`), `>>=` (`shr`)
- **Unsupported Operators**:
  - Matrix multiplication `@=` (`ast.MatMult`) has no Mindustry Logic semantics and is strictly rejected at compile time (`CompileError: unsupported augmented assignment operator: '@='`).
- **Scalar Variables**:
  - Lowered directly to `op <opcode> <target> <target> <rhs_value>` without allocating unnecessary intermediate destination registers.
  - The right-hand side expression is evaluated first, preventing any clobbering of the target variable.
- **Array Elements (`arr[i] op= val`) & Single-Evaluation Guarantee**:
  - **Single Address Calculation**: When targeting array elements (`arr[expr] += val`), the index expression `expr` and physical base offset (`base_offset`) are evaluated **exactly once**.
  - **Shared Address Register**: The resolved address register is stored in a temporary variable and reused for both the initial `read` instruction and the subsequent `write` instruction. Subscript expressions with complex calculations or side effects are never recomputed.
  - **Dtype Type Safety Rules**:
    - `dtype=int`: supports all 12 operators; strictly rejects float, string, and boolean literal operands.
    - `dtype=float`: supports arithmetic operators; bitwise operators (`&=`, `|=`, `^=`, `<<=`, `>>=`) are rejected.
    - `dtype=bool`: supports boolean bitwise operators (`&=`, `|=`, `^=`); arithmetic operators (`+=`, etc.) and non-boolean literals are rejected. Dynamic RHS expressions are automatically normalized to boolean (0 or 1) via `op notEqual` before applying the bitwise operation.

### Modulo Semantics (`%`, `%=`) & Low-Level `op("mod", ...)`

Following [ADR-001](adr/0001-modulo-semantics.md) targeting Mindustry v8 (`v160.9` baseline):

- **Python Floored Modulo (`%`, `%=`)**:
  - Lowered canonically to Mindustry v8 `op emod` (`%%` in processor UI).
  - Implements floored division modulo (`((a % b) + b) % b`), preserving exact mathematical sign and value compatibility with Python across negative dividends and divisors:
    ```python
    x = 7 % 3    # Emits: op emod x 7 3    (Runtime: 1.0)
    y = -7 % 3   # Emits: op emod y -7 3   (Runtime: 2.0)
    z = 7 % -3   # Emits: op emod z 7 -3   (Runtime: -2.0)
    w = -7 % -3  # Emits: op emod w -7 -3  (Runtime: -1.0)
    x %= 5       # Emits: op emod x x 5
    ```
- **C / Java Truncated Modulo (`op("mod", ...)` Intrinsic)**:
  - If legacy truncated remainder semantics (where sign follows dividend: `-7 % 3 == -1`) are explicitly required, use the low-level `op("mod", ...)` intrinsic:
    ```python
    from mlog import op
    d = op("mod", a, b)        # Emits: op mod d a b
    op("mod", d, a, b)         # Emits: op mod d a b
    ```
  - The decompiler preserves vanilla `op mod` instructions as `op("mod", ...)` to prevent unintended semantic migration to `emod`.

### Division by Zero Semantics (`/`, `//`, `/=`, `//=`, `op("div", ...)`, `op("idiv", ...)`)

In standard Python, dividing by zero raises a `ZeroDivisionError` at runtime. However, when compiling to Mindustry Logic:
- Mindustry executes division via Java's floating-point arithmetic (`a / b`) in `LExecutor.java`.
- When dividing by zero in floating point, Java evaluates `x / 0.0` to `Infinity` or `NaN`.
- In Mindustry's `LVar.setnum(double val)`, if `Double.isNaN(val)` or `Double.isInfinite(val)` is true, the register is set to `null` (`null` object in `LVar.setobj(null)`).
- Therefore, in compiled Mindustry bytecode, division by zero (`x / 0` or `x // 0`) evaluates to `null` at runtime without halting processor execution or raising an error.
- Low-level `op("div", ...)` and `op("idiv", ...)` follow identical Mindustry runtime behavior.

### Mindustry Built-in Variables & Registers (`Vars` API)

Mindustry processor runtime registers and global variables are directly accessible via the canonical `Vars` namespace, preserving original Mindustry variable names and capitalization:

```python
from mlog import Vars, print, lookup, LookupType

# Access built-in variables across all 5 groups
t = Vars.tick                   # Emits: set t @tick
w = Vars.waveNumber             # Emits: set w @waveNumber
name = Vars.clientName          # Emits: set name @clientName
b_count = Vars.blockCount       # Emits: set b_count @blockCount

# Expressions and conditionals
next_wave = Vars.waveTime + 30  # Emits: op add next_wave @waveTime 30
if Vars.unit == None:           # Emits: jump ... equal @unit null
    Vars.counter = 0

# Intrinsic usage
print(Vars.clientName)          # Emits: print @clientName
first_block = lookup(LookupType.BLOCK, Vars.blockCount)
```

#### Supported Variable Groups (37 Tokens)

Audited directly from Mindustry source (`v160.9`, `GlobalVars.java`, `LAssembler.java`, `LExecutor.java`):

| Group | Members | Description | Read/Write |
| :--- | :--- | :--- | :--- |
| **Processor** | `Vars.this`, `Vars.thisx`, `Vars.thisy`, `Vars.links`, `Vars.ipt`, `Vars.counter`, `Vars.unit` | Processor block, execution metrics, and instruction counter | `Vars.counter` is **Read-Write**; all others **Read-Only** |
| **General** | `Vars.pi`, `Vars.e`, `Vars.degToRad`, `Vars.radToDeg`, `Vars.ctrlProcessor`, `Vars.ctrlPlayer`, `Vars.ctrlCommand` | Math constants and unit controller enums | **Read-Only** |
| **Map** | `Vars.time`, `Vars.tick`, `Vars.second`, `Vars.minute`, `Vars.waveNumber`, `Vars.waveTime`, `Vars.mapw`, `Vars.maph`, `Vars.wait`, `Vars.queries` | Playtime, countdown timers, map boundaries, wait marker, spatial query results buffer | **Read-Only** |
| **Network / Clientside** | `Vars.server`, `Vars.client`, `Vars.clientLocale`, `Vars.clientUnit`, `Vars.clientName`, `Vars.clientTeam`, `Vars.clientMobile`, `Vars.clientMusicPlaying`, `Vars.clientCurrentMusic` | Server/client status, player locale/name/team/unit (World Processor) | **Read-Only** |
| **Lookup** | `Vars.blockCount`, `Vars.unitCount`, `Vars.itemCount`, `Vars.liquidCount` | Content counts for lookup instructions | **Read-Only** |

> [!NOTE]
> **About `@wait` and `@queries`**:
> - In Mindustry `GlobalVars.java:77`, `varWait = put("@wait", null, true, true)` is located structurally within `sectionMap`, but is defined with `privileged = true` and `hidden = true`. It does not appear in `bundle.properties` (`lglobal.@wait` does not exist) or in the in-game Variable picker. In practice, `@wait` is an internal message flush synchronization sentinel for World Processors (`LStatements.FlushMessageStatement`). In regular logic processors, reading `@wait` evaluates to `null`.
> - In Mindustry `LExecutor.java:139`, `if(builder.privileged) queryResult = builder.putConst("@queries", null)` creates a read-only privileged constant buffer populated by `query` (`query.circle` / `query.rect`). Use `sensor(Vars.queries, SensorProperty.SIZE)` and `read(Vars.queries, index)` to inspect results on World Processors; on regular logic processors, `@queries` evaluates to `null`.

#### Read / Write Semantics & Runtime Behavior

- **Writable Register (`Vars.counter`)**:
  - Direct assignment (`Vars.counter = 10`) compiles to `set @counter 10`.
  - In-place augmented assignment (`Vars.counter += 1`, `Vars.counter *= 2`) compiles to `op add @counter @counter 1`, etc.
  - **Runtime Jump Mechanics**: In Mindustry's engine (`LExecutor.java`), the instruction loop post-increments `@counter` *before* the instruction body executes:
    - `Vars.counter = N`: Absolute jump to instruction address `N`.
    - `Vars.counter += N`: Relative jump. Because `@counter` has already been incremented to `address + 1`, `Vars.counter += 1` targets `(address + 1) + 1` (skipping exactly 1 instruction); `Vars.counter += 2` targets `(address + 1) + 2` (skipping 2 instructions).
- **Read-Only Protection**:
  - Assigning to any read-only variable (e.g. `Vars.tick = 10`, `Vars.waveNumber += 1`, `Vars.unit = u`) is strictly rejected at compile time with `CompileError: cannot assign to read-only built-in variable 'Vars.<name>' ('@<name>')`.
  - In native Python runtime emulation, modifying read-only variables raises `AttributeError`.

#### String Literal Disambiguation

The compiler strictly separates string literals from built-in tokens:

```python
msg = "@tick"        # String literal -> Emits: set msg "@tick"
t = Vars.tick        # Built-in token -> Emits: set t @tick

print("@clientName") # String literal -> Emits: print "@clientName"
print(Vars.clientName) # Built-in token -> Emits: print @clientName
```

#### Built-in Variables API

All access to Mindustry built-in registers and variables is performed through the canonical `Vars` namespace (`Vars.tick`, `Vars.waveNumber`, `Vars.unit`, `Vars.counter`, etc.). Attributes on `Vars` provide typed `BuiltinVarToken` objects, enabling IDE autocompletion, static type validation, and compile-time protection against assigning to read-only variables.

### Sensor Properties & Hardware Attributes

The compiler supports all Mindustry `LAccess` properties via the `SensorProperty` registry enum and canonical string/identifier tokens:

```python
from mlog import sensor, SensorProperty

# Enum access (Recommended, fully typed)
hp = sensor(vault1, SensorProperty.HEALTH)
is_on = sensor(switch1, SensorProperty.ENABLED)
cfg = sensor(sorter1, SensorProperty.CONFIG)

# Canonical string token access
hp = sensor(vault1, "@health")
is_on = sensor(switch1, "@enabled")

# Statement form
sensor(hp, vault1, SensorProperty.HEALTH)
```

- **Dual-Purpose Controllable & Senseable Properties**:
  - Properties with parameter length $\le 1$ in Mindustry's engine (`@enabled`, `@config`, `@color`) are both controllable and senseable. The compiler fully recognizes them in both `sensor()` and `control()` contexts.
- **Supported Property Registry**:
  - Full set of item, liquid, block, unit, and world attributes (e.g. `@health`, `@maxHealth`, `@efficiency`, `@progress`, `@totalItems`, `@firstItem`, `@copper`, `@lead`, `@water`, `@cryofluid`, etc.).

### Conditional Selection & Python Ternary (`select` & `a if cond else b`)

Mindustry Logic v7+ provides the specialized opcode `select dest op comp0 comp1 a b` (6 arguments) which conditionally assigns `a` (when `op.test(comp0, comp1)` is true) or `b` (when false) in a single instruction without jumps.

#### Pure vs Impure Ternary Expressions

The compiler automatically analyzes the purity of ternary sub-expressions:

1. **Pure Ternary Expressions (`select` Lowering)**:
   - When the condition and both branches are pure expressions (names, constants, safe arithmetic, comparisons, unary operators without side effects or runtime crash risks), the ternary expression compiles directly to `select`:
     ```python
     # Python ternary
     x = 10 if health > 50 else 20
     # Emits single instruction:
     # select x greaterThan health 50 10 20

     # Truthiness condition
     y = a if flag else b
     # Emits: select y notEqual flag 0 a b

     # Inverted truthiness condition
     z = a if not flag else b
     # Emits: select z equal flag 0 a b
     ```
2. **Impure Ternary Expressions (Jump Lowering with Strict Short-Circuiting)**:
   - If any expression involves function calls, hardware I/O (e.g. `print()`, `sensor()`), memory access (`arr[i]`), division/modulo by variables (`100 / x`), or compound boolean operations (`and`, `or`), lowering to `select` would break Python's short-circuit guarantee.
   - In these cases, the compiler lowers the expression to jump branching:
     ```python
     # Guarded division: division branch must NEVER execute when x == 0
     val = 100 / x if x != 0 else 0
     # Emits conditional jump:
     # jump 3 equal x 0
     # op div val 100 x
     # jump 4 always 0 0
     # set val 0
     ```

#### Intrinsic `select()` API

The intrinsic `select()` function supports 4 call signatures:
```python
from mlog import select

# 1. Expression form with explicit condition operator (5 args)
res = select("lessThan", a, 10, 1, 2)       # Emits: select res lessThan a 10 1 2

# 2. Statement form with explicit condition operator (6 args)
select(res, "greaterThan", a, 10, 1, 2)     # Emits: select res greaterThan a 10 1 2

# 3. Expression form with truthiness condition (3 args)
res = select(flag, 1, 2)                    # Emits: select res notEqual flag 0 1 2

# 4. Statement form with truthiness condition (4 args)
select(res, flag, 1, 2)                     # Emits: select res notEqual flag 0 1 2
```

#### Important Semantic Nuance: Python `is` vs Mindustry `strictEqual`

- **Mindustry Engine Semantics (`ConditionOp.java:31-40`)**:
  - `strictEqual` (`===`) separates numeric types (`!isobj`) from object types (`isobj`, including `null`, strings, buildings, units).
  - Comparing a number with an object (e.g. `0 === null`) always returns `false`.
  - For numbers, `strictEqual` performs exact double equality (`va.numval == vb.numval`) **without** the $10^{-6}$ epsilon tolerance used by `equal` (`==`).
  - Mindustry has no native boolean type; `true` and `false` are numeric `1.0` and `0.0`.
- **Handling `is not` (`ast.IsNot`) Across All Contexts**:
  - Mindustry does **not** provide a `strictNotEqual` opcode.
  - Furthermore, Mindustry's `notEqual` (`not`) has a known engine quirk: when comparing a number with an object, it falls back to numeric comparison where `null.num() == 0.0`. Therefore, `notEqual 0 null` evaluates to `false` in Mindustry JVM runtime!
  - To prevent this bug, `mlog-py` strictly avoids `notEqual` for identity checks across all AST contexts:
    - **Ternary (`select`)**: Inverts branch operands: `select dest strictEqual x y b a`.
    - **Assignment / Binary Ops**: Emits `op strictEqual tmp x y` followed by `op equal dest tmp 0`.
    - **Control Flow (`if`, `while`)**: Emits `jump false_target strictEqual x y` for false branches, and skip jumps for true branches in compound boolean conditions (`and`/`or`).
  - **No Absolute Python Equivalence**: Mindustry Logic has no Python object heap. While `is`/`is not` correctly differentiates null/objects from numbers and tests exact number values, identity checks do not reflect Python memory addresses or CPython object identity.

### Color Operations (`packcolor`, `unpackcolor`)

Mindustry Logic v7+ supports packing and unpacking 64-bit RGBA colors:

```python
from mlog import draw, packcolor, unpackcolor

# Pack RGBA channels in [0, 1] into a 64-bit packed double color
col = packcolor(1.0, 0.5, 0.0, 1.0)           # Emits: packcolor col 1.0 0.5 0.0 1.0

# packcolor can be nested directly in expressions and hardware calls
draw.col(packcolor(1, 0, 0, 1))               # Emits: draw col __tmp0 0 0 0 0 0

# Unpack a packed double color into 4 destination variables
unpackcolor(r, g, b, a, col)                  # Emits: unpackcolor r g b a col

# Equivalent tuple unpacking form (exactly 4 distinct targets required)
r, g, b, a = unpackcolor(col)                  # Emits: unpackcolor r g b a col
```

Both call conventions lower to the same single Mindustry instruction
(`LStatements.UnpackColorStatement`), which always declares 4 destinations in RGBA order
followed by the source operand. `LExecutor.UnpackColorI` reads the source value into a
local before writing the destinations, so the source variable may safely be reused as one
of the targets. The compiler rejects a target count other than 4, duplicate target names,
keyword arguments, and non-name targets.

In plain CPython (outside the compiler), `unpackcolor(value)` returns a `ColorChannels`
named tuple so the unpacking form runs as ordinary Python, while the 5-argument statement
form remains a no-op because Python cannot write through call arguments.

### Draw API & Callable Namespace Object (`draw.<method>`)

The compiler implements a **Callable Namespace Object** pattern for logic display rendering. The `draw` symbol is both directly callable (backward compatible) and an object with typed sub-command methods:

```python
from mlog import draw

# 1. Modern method syntax with IDE autocomplete
draw.clear()                                # Emits: draw clear 0 0 0 0 0 0 (default black: r=0, g=0, b=0)
draw.clear(0, 0, 0)                          # Emits: draw clear 0 0 0 0 0 0
draw.clear(255, 0, 0)                        # Emits: draw clear 255 0 0 0 0 0 (RGB color; alpha is not supported in Mindustry v160.9)
draw.color(255, 128, 0)                      # Emits: draw color 255 128 0 255 0 0 (default alpha=255)
draw.color(255, 128, 0, a=128)               # Emits: draw color 255 128 0 128 0 0
draw.stroke(2)                               # Emits: draw stroke 2 0 0 0 0
draw.line(0, 0, 80, 80)                      # Emits: draw line 0 0 80 80 0 0
draw.rect(10, 10, 40, 40)                    # Emits: draw rect 10 10 40 40 0 0
draw.line_rect(10, 10, 40, 40)               # Emits: draw lineRect 10 10 40 40 0 0 (alias: lineRect)
draw.poly(40, 40, 6, 15)                     # Emits: draw poly 40 40 6 15 0 0 (default rotation=0)
draw.poly(40, 40, 6, 15, rotation=45)        # Emits: draw poly 40 40 6 15 45 0
draw.triangle(0, 0, 20, 40, 40, 0)           # Emits: draw triangle 0 0 20 40 40 0
draw.image(50, 50, "@copper", size=32)       # Emits: draw image 50 50 @copper 32 0 0
draw.print(10, 20, align=0)                  # Emits: draw print 10 20 0 0 0 0
draw.translate(5, 10)                        # Emits: draw translate 5 10 0 0 0 0
draw.scale(2, 2)                             # Emits: draw scale 2 2 0 0 0 0
draw.rotate(45)                              # Emits: draw rotate 0 0 45 0 0 0 (Mindustry v160.9 p1 mapping)
draw.reset()                                 # Emits: draw reset 0 0 0 0 0 0
draw.flush("display1")                       # Emits: drawflush display1 (convenience method)

# 2. Legacy function-call syntax (100% backward compatible)
draw("clear", 0, 0, 0)
draw("line", 0, 0, 80, 80)
```

#### Mindustry v160.9 Draw Command Mapping Reference

| Method | Parameters & Defaults | Emitted MLog Opcode | Notes |
| :--- | :--- | :--- | :--- |
| `draw.clear(r=0, g=0, b=0)` | `[r=0], [g=0], [b=0]` | `draw clear r g b 0 0 0` | Clears canvas. Operates strictly on RGB channels (0..3 args); Mindustry v160.9 `draw clear` does not have an alpha operand. |
| `draw.color(r, g, b, a=255)` | `r, g, b, [a=255]` | `draw color r g b a 0 0` | RGBA color (0..255) |
| `draw.col(color)` | `color` | `draw col color 0 0 0 0` | Packed color number |
| `draw.stroke(width)` | `width` | `draw stroke width 0 0 0 0` | Stroke line width |
| `draw.line(x1, y1, x2, y2)` | `x1, y1, x2, y2` | `draw line x1 y1 x2 y2 0 0` | Line segment |
| `draw.rect(x, y, w, h)` | `x, y, width, height` | `draw rect x y w h 0 0` | Filled rectangle |
| `draw.line_rect(...)` / `lineRect(...)` | `x, y, width, height` | `draw lineRect x y w h 0 0` | Outlined rectangle |
| `draw.poly(x, y, sides, r, rot=0)` | `x, y, sides, radius, [rot=0]` | `draw poly x y sides r rot 0` | Regular polygon |
| `draw.line_poly(...)` / `linePoly(...)` | `x, y, sides, radius, [rot=0]` | `draw linePoly x y sides r rot 0` | Outlined polygon |
| `draw.triangle(x1, y1, x2, y2, x3, y3)` | 6 vertex coords | `draw triangle x1 y1 x2 y2 x3 y3` | Filled triangle |
| `draw.image(x, y, img, size=32, rot=0)` | `x, y, image, [size=32], [rot=0]` | `draw image x y img size rot 0` | Content icon |
| `draw.print(x, y, align=0)` | `x, y, [align=0]` | `draw print x y align 0 0 0` | Draw print buffer text |
| `draw.translate(x, y)` | `x, y` | `draw translate x y 0 0 0 0` | Transform translate |
| `draw.scale(x, y)` | `x, y` | `draw scale x y 0 0 0 0` | Transform scale |
| `draw.rotate(degrees)` | `degrees` | `draw rotate 0 0 deg 0 0 0` | **Angle mapped to `p1`**, `x=0, y=0` |
| `draw.reset()` | (no args) | `draw reset 0 0 0 0 0 0` | Reset transforms |
| `draw.flush(display)` | `display` | `drawflush display` | Convenience alias for `drawflush` |

### Unit Control & Unit Locate Callable Namespace Objects (`ucontrol`, `ulocate`)

Similar to the Draw API, `ucontrol` and `ulocate` provide **Callable Namespace Objects** that maintain 100% backward compatibility with legacy positional calls while offering fully typed, autocompleted methods with automatic dummy argument injection:

```python
from mlog import ucontrol, ulocate

# 1. Unit Control (ucontrol)
ucontrol.move(10, 20)                        # Emits: ucontrol move 10 20 0 0 0
ucontrol.approach(15, 25, 4)                 # Emits: ucontrol approach 15 25 4 0 0
ucontrol.pathfind(30, 40)                    # Emits: ucontrol pathfind 30 40 0 0 0
ucontrol.auto_pathfind()                     # Emits: ucontrol autoPathfind 0 0 0 0 0
ucontrol.boost(True)                         # Emits: ucontrol boost true 0 0 0 0
ucontrol.target(50, 60, 1)                   # Emits: ucontrol target 50 60 1 0 0
ucontrol.targetp(enemy, 1)                   # Emits: ucontrol targetp enemy 1 0 0 0
ucontrol.item_drop(core, 50)                 # Emits: ucontrol itemDrop core 50 0 0 0
ucontrol.item_take(core, "@copper", 30)      # Emits: ucontrol itemTake core @copper 30 0 0
ucontrol.pay_drop()                          # Emits: ucontrol payDrop 0 0 0 0 0
ucontrol.pay_take(1)                         # Emits: ucontrol payTake 1 0 0 0 0
ucontrol.pay_enter()                         # Emits: ucontrol payEnter 0 0 0 0 0
ucontrol.mine(12, 34)                        # Emits: ucontrol mine 12 34 0 0 0
ucontrol.flag(999)                           # Emits: ucontrol flag 999 0 0 0 0
ucontrol.build(10, 20, "@router", 0, 0)      # Emits: ucontrol build 10 20 @router 0 0
ucontrol.deconstruct(10, 20)                 # Emits: ucontrol deconstruct 10 20 0 0 0
# Pythonic tuple unpacking syntax (3 target variables: type, building, floor):
b_type, b_build, b_floor = ucontrol.get_block(10, 20) # Emits: ucontrol getBlock 10 20 b_type b_build b_floor
ucontrol.get_block(10, 20, t, b, f)          # Emits: ucontrol getBlock 10 20 t b f

# Expression form (binds directly to target variable or condition):
in_range = ucontrol.within(10, 20, 5)        # Emits: ucontrol within 10 20 5 in_range 0
ucontrol.within(10, 20, 5, res)              # Emits: ucontrol within 10 20 5 res 0
ucontrol.idle()                              # Emits: ucontrol idle 0 0 0 0 0
ucontrol.stop()                              # Emits: ucontrol stop 0 0 0 0 0
ucontrol.unbind()                            # Emits: ucontrol unbind 0 0 0 0 0

# 2. Unit Locate (ulocate)
# Modern Pythonic tuple unpacking syntax (supports 3 or 4 target variables, positional or keyword arguments):
core_x, core_y, found_core, core_build = ulocate.building("core", False) # Emits: ulocate building core false @copper core_x core_y found_core core_build
core_x, core_y, found_core, core_build = ulocate.building(group="core", enemy=False) # Supports keywords
ore_x, ore_y, found_ore = ulocate.ore("@copper")                         # Emits: ulocate ore core true @copper ore_x ore_y found_ore __tmp0
ore_x, ore_y, found_ore = ulocate.ore(ore="@copper")                     # Supports keywords
spawn_x, spawn_y, found_spawn, spawn_build = ulocate.spawn()             # Emits: ulocate spawn core true @copper spawn_x spawn_y found_spawn spawn_build
dmg_x, dmg_y, found_dmg, dmg_build = ulocate.damaged()                   # Emits: ulocate damaged core true @copper dmg_x dmg_y found_dmg dmg_build

# Legacy positional statement syntax (also fully supported):
ulocate.ore("@copper", outX, outY, found)                                # Emits: ulocate ore core true @copper outX outY found __tmp0
ulocate.building("core", True, outX, outY, found, b)                     # Emits: ulocate building core true @copper outX outY found b
ulocate.spawn(outX, outY, found)                                         # Emits: ulocate spawn core true @copper outX outY found __tmp0
ulocate.damaged(outX, outY, found, b)                                    # Emits: ulocate damaged core true @copper outX outY found b
```

### Unit Radar with Ergonomic Defaults (`uradar`)

The bound unit radar intrinsic `uradar` supports optional arguments matching upstream Mindustry v160.9 statement defaults (`target1='enemy'`, `target2='any'`, `target3='any'`, `sort='distance'`, `sort_order=1`):

```python
from mlog import uradar, RadarTarget, RadarSort

# All trailing parameters default to standard scanning criteria:
enemy = uradar()                                                 # Emits: uradar enemy any any distance 0 1 enemy
closest_attacker = uradar(RadarTarget.ENEMY, RadarTarget.ATTACKER) # Emits: uradar enemy attacker any distance 0 1 closest_attacker
boss = uradar("enemy", "boss", "any", RadarSort.MAX_HEALTH, 0)   # Emits: uradar enemy boss any maxHealth 0 0 boss

# Keyword destination syntax (out= / dest=):
uradar(RadarTarget.ENEMY, out=target)                            # Emits: uradar enemy any any distance 0 1 target
uradar(RadarTarget.ENEMY, RadarTarget.ANY, RadarTarget.ANY, dest=target) # Emits: uradar enemy any any distance 0 1 target

# Legacy positional statements (6 and 7 operands) are 100% backward-compatible:
uradar(RadarTarget.ENEMY, RadarTarget.ANY, RadarTarget.ANY, RadarSort.DISTANCE, 1, out_unit)
```

### Status Effect Helpers (`status.apply`, `status.clear`)

The `status` callable namespace provides modern helpers for applying or clearing unit status effects with automatic literal boolean emission (`true`/`false`):

```python
from mlog import status, StatusEffects

status.apply(my_unit, StatusEffects.BURNING)             # Emits: status false @status-burning my_unit 0
status.apply(my_unit, "@status-freezing", 10)           # Emits: status false @status-freezing my_unit 10
status.clear(my_unit, StatusEffects.BURNING)             # Emits: status true @status-burning my_unit 0

# Legacy function-call syntax is 100% preserved:
status(False, StatusEffects.BURNING, my_unit, 10)       # Emits: status false @status-burning my_unit 10
status(True, "@status-burning", my_unit)                # Emits: status true @status-burning my_unit 0
```

### Entity Query Callable Namespace (`fetch.<method>`)

The `fetch` callable namespace provides dedicated methods for world entity and entity count queries with automatic dummy operand filling:

```python
from mlog import fetch, Teams, Units, FetchType

# Expression form:
unit = fetch.unit(Teams.SHARDED, 0, Units.DAGGER)       # Emits: fetch unit unit @sharded 0 @dagger
dagger_count = fetch.unit_count(Teams.SHARDED, Units.DAGGER) # Emits: fetch unitCount dagger_count @sharded 0 @dagger
my_core = fetch.core(Teams.SHARDED, 0)                  # Emits: fetch core my_core @sharded 0 0
core_count = fetch.core_count(Teams.SHARDED)            # Emits: fetch coreCount core_count @sharded 0 0
player = fetch.player(Teams.SHARDED, 0)                 # Emits: fetch player player @sharded 0 0
player_count = fetch.player_count(Teams.SHARDED)        # Emits: fetch playerCount player_count @sharded 0 0
router = fetch.build(Teams.SHARDED, 0, "@router")       # Emits: fetch build router @sharded 0 @router
router_count = fetch.build_count(Teams.SHARDED, "@router") # Emits: fetch buildCount router_count @sharded 0 @router

# Legacy function-call syntax is 100% preserved:
res = fetch(FetchType.UNIT, Teams.SHARDED, 0, Units.DAGGER)
fetch(FetchType.CORE, res, Teams.SHARDED)
```

### Content Lookup Namespace (`lookup.<method>`)

The `lookup` callable namespace provides dedicated methods for content lookups across the five Mindustry content registries (`item`, `block`, `unit`, `liquid`, `team`):

```python
from mlog import lookup, LookupType

# Expression form:
lead = lookup.item(1)              # Emits: lookup item lead 1
router = lookup.block(5)           # Emits: lookup block router 5
flare = lookup.unit(0)             # Emits: lookup flare unit 0
water = lookup.liquid(0)           # Emits: lookup liquid water 0
sharded = lookup.team(1)           # Emits: lookup team sharded 1

# Statement form with explicit target destination:
lookup.item(1, out_item)           # Emits: lookup item out_item 1

# Legacy function-call syntax is 100% preserved:
item = lookup(LookupType.ITEM, 0)
lookup(LookupType.BLOCK, out_block, 0)
```

### Spatial Query Namespace (`query.<method>`)

The `query` callable namespace provides dedicated methods for World Processor spatial queries:

```python
from mlog import query, QueryType, Teams, QueryShape

# Circle query (automatically fills trailing dummy height operand '0'):
query.circle(QueryType.UNIT, Teams.SHARDED, x, y, radius)
# Emits: query circle unit @sharded x y radius 0

# Rectangular spatial query:
query.rect(QueryType.BUILDING, Teams.CRUX, x, y, width, height)
# Emits: query rect building @crux x y width height

# Legacy 7-operand function syntax is 100% preserved:
query(QueryShape.CIRCLE, QueryType.UNIT, Teams.SHARDED, x, y, radius, 0)
```

### Message Flush Namespace (`message.<method>`)

The `message` callable namespace provides dedicated methods for flushing the processor text buffer to player announcements, HUD notifications, and info toasts on World Processors:

```python
from mlog import message, MessageType

# Statement form (defaults to duration=3, out_success='@wait'):
message.announce(5)                       # Emits: message announce 5 @wait
message.toast(3)                          # Emits: message toast 3 @wait
message.notify()                          # Emits: message notify 3 @wait

# Expression form:
success = message.announce(duration=5)    # Emits: message announce 5 success
success = message.toast(2)                # Emits: message toast 2 success

# Legacy function-call syntax is 100% preserved:
message(MessageType.ANNOUNCE, 3, "@wait")
```
> [!NOTE]
> Per Mindustry upstream semantics (`LStatements.FlushMessageStatement`), `mission` sets scenario rules rather than triggering a HUD popup; use game rule configuration instead. `message.mission` is intentionally not mapped.

### Building Control Callable Namespace Object (`control.<method>`)

Mindustry v160.9 exposes exactly five building-control modes from `LAccess`: `enabled`, `shoot`, `shootp`, `config`, and `color`. The `control` symbol is both directly callable (legacy generic form) and an object with typed methods. Each method injects the trailing dummy operands required by the six-operand `control` instruction:

```python
from mlog import control, Items, packcolor, raw

control.enabled(reactor1, 1)                # Emits: control enabled reactor1 1 0 0 0
control.enabled(reactor1, False)            # Emits: control enabled reactor1 false 0 0 0
control.shoot(turret1, 100, 200, 1)         # Emits: control shoot turret1 100 200 1 0
control.shootp(turret1, "@unit", 1)         # Emits: control shootp turret1 @unit 1 0 0
control.shootp(turret1, unit1, 1)           # Emits: control shootp turret1 unit1 1 0 0
control.config(sorter1, "@copper")          # Emits: control config sorter1 @copper 0 0 0
control.config(sorter1, Items.COPPER)       # Emits: control config sorter1 @copper 0 0 0
control.config(sorter1, 3)                  # Compiles, but the engine ignores numeric config
white = packcolor(1, 1, 1, 1)
control.color(light1, white)                # Emits: control color light1 white 0 0 0
control.color(light1, raw("%ffffffff"))     # Emits: control color light1 %ffffffff 0 0 0

# Legacy generic form remains fully supported:
control("enabled", reactor1, 1)             # Emits: control enabled reactor1 1 0 0 0
control("shootp", turret1, "@unit", 1)      # Emits: control shootp turret1 @unit 1 0 0
```

#### Mindustry v160.9 Control Mode Mapping Reference

| Method | Arguments | Emitted MLog | Engine Semantics |
| :--- | :--- | :--- | :--- |
| `control.enabled(target, value)` | `target, value` | `control enabled target value 0 0 0` | Uses `p1.bool()` to enable/disable the block. |
| `control.shoot(target, x, y, shoot)` | `target, x, y, shoot` | `control shoot target x y shoot 0` | Numeric path: aims at world coordinates and sets the shooting flag (turret-specific). |
| `control.shootp(target, unit, shoot)` | `target, unit, shoot` | `control shootp target unit shoot 0 0` | Object path when `unit` is an object (unit/building reference); aims at that position and sets the shooting flag. |
| `control.config(target, value)` | `target, value` | `control config target value 0 0 0` | Object-capable configuration; the engine applies it only for `logicConfigurable` blocks and ignores `LogicBuild` values. Numeric values compile but are ignored by the engine. |
| `control.color(target, value)` | `target, value` | `control color target value 0 0 0` | Color value from `packcolor(...)` or an MLog color literal (`%RRGGBB` / `%RRGGBBAA`, e.g. via `raw`). The engine reads the double bit pattern; a raw integer such as `0xFFFFFFFF` is not packed RGBA. |

- **Target resolution**: `target` may be a hardware link name (`"reactor1"`), a dynamic variable (`b = getlink(0)`), or `"@this"`. The engine only applies the control when the target is a valid linked building, or when the processor is privileged (world processor).
- **Object-capable modes**: `shootp` and `config` are `LAccess` object-capable modes (`isObj=true`). `enabled`, `shoot`, and `color` use the numeric path. For `config`, pass an item/liquid/block content token (e.g. `"@copper"`, `Items.COPPER`); a numeric value compiles but is ignored by the engine.
- **Content tokens vs strings**: any string literal starting with `@` (for example `"@copper"`, `"@unit"`, `"@router"`) is emitted as a bare mlog token. Other string literals stay quoted, so `control.config(message1, "hello")` emits `control config message1 "hello" 0 0 0`. This rule applies to both namespace methods and the legacy generic form. To preserve a literal string that begins with `@`, wrap it in `raw('"@unit"')`; the decompiler emits this form automatically for control operands.
- **Strict arity**: each namespace method accepts only its documented positional arguments. Keyword arguments, missing arguments, extra arguments, and unknown method names are rejected with a `CompileError`.
- **Decompiler output**: canonical six-operand instructions whose trailing dummy operands are exactly `0` decompile to the modern `control.<method>(...)` form. Noncanonical dummy spellings (for example `0.0` or `0e0`) and nonzero dummy operands use the generic `control("mode", target, ...)` form so their tokens are preserved. Both forms are semantically equivalent; token-identical output is guaranteed for canonical operands and quoted `@` strings, while exotic numeric spellings in non-dummy operands may normalize.

### Operation Callable Namespace Object (`op.<method>`)

The compiler implements a **Callable Namespace Object** pattern for Mindustry operations (`op`). The `op` symbol is both callable as a legacy function (supporting all 45 Mindustry v160.9 logic operations) and equipped with methods corresponding to 42 operations (excluding Python keywords `not`, `and`, `or` which remain fully supported via legacy `op(...)` and Python infix operators):

```python
from mlog import op

# 1. Binary Operations - Expression & Statement Forms
sum_val = op.add(a, b)                       # Emits: op add sum_val a b
op.add(dest_var, a, b)                       # Emits: op add dest_var a b
rem = op.mod(a, b)                           # Emits: op mod rem a b (C/Java truncated)
erem = op.emod(a, b)                         # Emits: op emod erem a b (Euclidean modulo)

# 2. Unary Operations - Expression & Statement Forms
s = op.sin(deg)                              # Emits: op sin s deg 0
op.sin(dest_sin, deg)                        # Emits: op sin dest_sin deg 0
r = op.rand(100)                             # Emits: op rand r 100 0
fl = op.floor(val)                           # Emits: op floor fl val 0

# 3. Naming Aliases (snake_case and camelCase)
diff = op.angle_diff(a1, a2)                 # Emits: op angleDiff diff a1 a2 (alias: angleDiff)
hypot = op.len(dx, dy)                       # Emits: op len hypot dx dy (alias: length)
l10 = op.log10(val)                          # Emits: op log10 l10 val 0 (alias: log_10)
neq = op.not_equal(a, b)                     # Emits: op notEqual neq a b (alias: notEqual)
lte = op.less_than_eq(a, b)                  # Emits: op lessThanEq lte a b (alias: lessThanEq)

# 4. Seamless Interplay with Infix Expressions
res = op.add(a, b) * 2 + op.sin(deg)         # Automatically allocates temps for subexpressions

# 5. Legacy Function-Call Backward Compatibility (100% Preserved, All 45 Ops)
legacy1 = op("add", a, b)                    # Emits: op add legacy1 a b
op("sin", out_sin, deg)                      # Emits: op sin out_sin deg 0
op("not", out_not, flag)                     # Emits: op not out_not flag 0
res_and = op("and", a, b)                    # Emits: op and res_and a b
res_or = op("or", a, b)                      # Emits: op or res_or a b
```

### Character Output, Formatting & f-Strings (`printchar`, `format`, f-strings)

```python
from mlog import printchar, format, print, printflush

# 1. Character and emoji output (printchar)
printchar(65)                                # Emits: printchar 65 (appends 'A')
printchar(Items.copper)                      # Emits: printchar @copper (appends copper icon)

# 2. Print buffer placeholder replacement (format)
print("Items: {0}, Energy: {1}")
format(42)                                   # Replaces {0} with 42
format(100)                                  # Replaces {1} with 100
printflush("message1")

# 3. Python f-Strings (ast.JoinedStr)
# Automatically compiled into optimized print template and format sequences:
item_count = 100
print(f"Current stock: {item_count}")
# Emits:
# print "Current stock: {0}"
# format item_count
```

- **Evaluation Order Guarantee**: Expression evaluations in f-string placeholders strictly preserve Python left-to-right evaluation order.
- **Literal Brace Escaping**: Double braces `{{` and `}}` are accurately preserved as literal `{` and `}` without generating bogus placeholders.

### Processor Execution Rate (`setrate`)

```python
from mlog import setrate

# Configure processor execution speed to 120 instructions per tick (IPT)
setrate(120)                                 # Emits: setrate 120
```

### Named Constants (`enum.IntEnum`)

The compiler supports declaring typed integer named constants via Python's standard `enum.IntEnum`:

```python
from enum import IntEnum

class State(IntEnum):
    IDLE = 0
    SEARCHING = 1
    MINING = 2

state = State.IDLE
if state == State.MINING:
    print("Mining active")
```

- **Compile-Time Substitution**:
  - Member accesses like `State.MINING` are resolved statically during AST validation and substituted with integer literal values (`2`).
  - No runtime enum objects, classes, or helper functions are emitted into MLog bytecode, incurring **zero execution or instruction overhead**.
- **Supported Declaration Formats**:
  - `from enum import IntEnum` or `import enum` (with `class MyEnum(enum.IntEnum)`).
  - Explicit integer values (`IDLE = 0`, `ERROR = -1`).
  - Static compile-time constant expressions (`NEXT = BASE + 1`, bitwise flags `FLAG_A = 1 << 0`).
- **Validation & Safety Invariants**:
  - `IntEnum` and `IntFlag` subclasses are permitted; general classes, `enum.Enum`, `Flag`, `StrEnum`, or custom methods/attributes are strictly rejected at compile time.
  - Member values must evaluate statically to integers (floats, strings, or dynamic expressions are rejected).
  - Undefined member references (e.g. `State.UNKNOWN`) trigger compile-time `CompileError`.
  - Duplicate member names within the same enum raise compile-time validation errors.

### Bitmask Flags (`enum.IntFlag` & `auto()`)

Compile-time bitmask flags are supported via `from enum import IntFlag, auto`:

```python
from enum import IntFlag, auto

class Mode(IntFlag):
    NONE = 0
    MINE = auto()      # 1
    HAUL = auto()      # 2
    DEFEND = auto()    # 4
    ACTIVE = MINE | HAUL

mode = Mode.ACTIVE
if mode & Mode.MINE:
    print("Mining enabled")
```

- `auto()` assigns sequential powers of two (`1, 2, 4, 8, ...`).
- Bitwise composition (`|`, `&`, `^`, `~`) on `IntFlag` constants folds at compile time with zero runtime overhead, while plain integer `~x` preserves native `op not` lowering.

### Compile-Time Constant Tuples (`ConstTable`)

Read-only module or local tuples of compile-time constants (`int`, `float`, `bool`, `str`, `IntEnum`/`IntFlag`, `mlog.content.*` tokens) act as zero-overhead constant tables:

```python
from mlog import sensor
from mlog.content import items

ORES = (items.copper, items.lead, items.titanium)
first = ORES[0]        # Constant-folded (0 extra instructions)
count = len(ORES)      # Constant-folded to 3

for ore in ORES:       # Unrolled at compile time (supports break/continue/else)
    amt = sensor("core1", ore)
```

### Python Math Built-ins (`abs` & `math.*`)

Built-in `abs(x)` and a verified `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log` 1/2-arg, `log10`, plus constants `math.pi`, `math.e`, `math.tau`) lower directly to native Mindustry `op` instructions (`op abs`, `op floor`, `op ceil`, `op sqrt`, `op sin`, `op cos`, `op angle`, `op len`, `op log`, `op log10`):

> [!NOTE]
> Mindustry's native `op sin`, `op cos`, and `op angle` operate in **degrees** (`[0, 360)`), not radians.

### Compile-Time Flags (`-D` / `--define`) & `static_assert`

Compile-time constants can be overridden from the CLI (`-D KEY=VAL` / `--define KEY=VAL`) or `compile_py(..., defines={"DEBUG": False})`. When a top-level constant is overridden, dead `if`/`elif`/`else` branches are pruned cleanly with `0` emitted instructions, and `static_assert(cond[, msg])` enforces compile-time invariants with zero runtime cost:

```python
from mlog import static_assert

DEBUG = False
LIMIT = 16
static_assert(LIMIT > 0, "limit must be positive")

if DEBUG:
    print("debug trace")  # Pruned completely when DEBUG is False
```

---

## 2. Compilation Pipeline Passes

```text
Python Source (.py)
       │
       ▼
 [parser.py]          AST Validation & Whitelisting
       │
       ▼
 [compiler.py]        Compile-Time Constant Folding (AST Pass)
       │
       ▼
 [compiler.py]        AST Lowering to Symbolic IR & Temporary Variable Generation
       │
       ▼
 [optimizer.py]       Opt-In IR Optimizer (-O / optimize=True; default False)
       │
       ▼
 [emitter.py]         Two-Pass Address Resolution (Labels -> Numeric Line Targets)
       │
       ▼
 [validator.py]       Static Grammar, 64-Byte Link Names & Processor Limits
       │
       ▼
 [Mindustry Harness]  Live Mindustry v160.9 Engine Assembly (LParser & LAssembler)
       │
       ▼
Vanilla MLog (.mlog)
```

### Pass 1: AST Parsing & Whitelisting (`mlog/parser.py`)

Validates that every AST node belongs to the supported subset. Reports syntax errors with precise source coordinates (`filename:line:col`).

### Pass 2: Compile-Time Constant Folding & Symbolic IR Lowering (`mlog/compiler.py`, `mlog/_compiler_*.py`)

#### Compile-Time Constant Folding (`ConstantFolder`)

Before lowering to IR, pure compile-time constant expressions are recursively evaluated:

- **Supported Operations**:
  - Arithmetic: `+`, `-`, `*`, `/`, `//`, `%`, `**`
  - Bitwise: `&`, `|`, `^`, `<<`, `>>`
  - Comparisons: `==`, `!=`, `<`, `<=`, `>`, `>=`
  - Boolean: `and`, `or`, `not`
  - String concatenation: `+` on string literals
- **Semantic Preservation (Mindustry & Python Fidelity)**:
  - **Safe Integer Limits**: Restricted to IEEE-754 double precision bounds `[-9007199254740991, 9007199254740991]` (`2^53 - 1`). Larger operations defer to runtime to preserve exact Mindustry engine precision behaviors.
  - **Modulo (`%`)**:
    - **Integers**: Evaluated statically using Python floored modulo across all signs (positive and negative) within safe IEEE-754 integer bounds `[-9007199254740991, 9007199254740991]` (`2^53 - 1`). Exceeding safe integer bounds defers to runtime `op emod` to preserve exact engine precision.
    - **Floats**: Statically folded only when bitwise and sign equivalence is proven against the engine's exact runtime formula `((math.fmod(v1, v2) + v2) % v2)`. Divergent or sensitive floating-point cases (such as subnormals `1e-17 % 1.0` or numbers near multiples `-(2.0**-54) % 1.0`) are not folded and defer to runtime `op emod`. Signed zeros (`0.0`, `-0.0`) fold matching the sign of the divisor.
    - **Non-Finite Floats**: Operands with `inf`, `-inf`, or `nan` (e.g. `1e309 % 2.0`) are never folded statically, preserving the AST node without crashing the compiler. (In Mindustry v8 runtime, non-finite float tokens assemble as uninitialized variables with value `null`, coerced to `0.0` in numeric contexts).
    - **Division by Zero**: Modulo by literal zero (`v2 == 0`) strictly raises `CompileError("modulo by zero")` at compile time, matching Python static analysis.
  - **Division by Zero**: Skipped at compile time and emitted as `op div`/`op idiv` so Mindustry handles IEEE-754 `Infinity`/`NaN` at runtime.
  - **Shift Bounds**: Shift counts `< 0` or `>= 64` are left unfolded to allow standard compiler error validation.
  - **Intrinsics**: `min()` and `max()` function calls are never folded, preserving native `op min` and `op max` instruction dispatch.
  - **Standalone Literals**: Standalone negative numbers (`-5`) and bitwise inverts (`~5`) preserve native lowering (`op sub 0 5` and `op not 5 0`).
- **Array Static Resolution**:
  - `Array("cell1", size=2 * 8)`: Resolves array size statically to 16 before memory allocation.
  - `arr[1 + 2] = 42`: Folds index offset statically to slot 3, eliminating temporary variable creation and enabling static bounds checking.
- **Strictly No Dead Code Elimination**: Control flow structures (`If`, `While`, `For`) and dead branches are never stripped or pruned; conditional jumps and dead branch bodies remain fully preserved.

#### Symbolic IR Lowering

Lowers AST statements and expressions into symbolic IR nodes (`IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`):

- **Temporary Generation**: Deterministic naming (`__tmp0`, `__tmp1`, ...) for nested expression intermediate values.
- **Short-Circuit Evaluation**: Translates `and` / `or` chains into conditional branch ladders:
  - `a and b`: if `a` is false, jumps immediately to end without evaluating `b`.
  - `a or b`: if `a` is true, jumps immediately to then-branch without evaluating `b`.
- **Loop Scoping**: Maintains loop context stacks so `break` and `continue` jump accurately to the loop's exit label and latch label respectively.

### Pass 3: Opt-In Optimization Pass (`mlog/optimizer.py`)

By default (`optimize=False`), `PassThroughOptimizer` preserves exact instruction ordering and register assignments. When opted in via `optimize=True` (`-O`), `IROptimizerPipeline` runs safe IR passes (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `JumpThreadingPass`, `FallthroughJumpEliminationPass`, `UnreachableCodeEliminationPass`, and bitset-backed `TempRegisterReusePass`).

### Pass 4: Two-Pass Address Resolution (`mlog/emitter.py`)

MLog jump instructions require 0-indexed numeric line numbers, whereas labels occupy 0 slots in the final output:

1. **Pass 1 (Label Table Construction)**: Scans all IR nodes. When encountering an `IRLabel`, records its symbolic name mapped to the current instruction index without incrementing the instruction pointer.
2. **Pass 2 (Address Substitution)**: Iterates over non-label instructions. Replaces all symbolic jump targets with their resolved integer line targets.

### Pass 5: Static Validation (`mlog/validator.py`)

Validates the emitted MLog against vanilla Mindustry `v160.9` processor constraints:

- Maximum 1,000 instructions per processor.
- Maximum 500 jump instructions per processor.
- Maximum 16 arguments/tokens per instruction.
- Non-fatal warning when hardware link names exceed Mindustry's 64-byte UTF-8 LogicBlock binary limit.
- Opcode and argument validity checks.

---

## 3. Compiler CLI & API

### Command Line Interface

```bash
# Compile Python file to stdout (auto-copies to clipboard by default)
mlog-py compile input.py

# Compile Python file to output mlog (also auto-copies to clipboard)
mlog-py compile input.py -o output.mlog

# Disable automatic clipboard copying
mlog-py compile input.py --no-clipboard

# Inspect IR instructions and resolved label table
mlog-py compile input.py --debug

# Disable compile-time constant folding
mlog-py compile input.py -o output.mlog --no-fold-constants

# Convert Python '# comments' into Mindustry 'print' statements
mlog-py compile input.py --comments-to-print

# Reject 'def' definitions and 'return' statements (functions are allowed by default)
mlog-py compile input.py --no-functions

# Compile with opt-in IR optimizer, resource stats, and compile-time defines
mlog compile input.py -O --stats -D DEBUG=False

# Show rich caret source snippets on compile errors or watch for edits
mlog compile input.py --show-source
mlog compile input.py -o output.mlog --watch

# Export directly to a Mindustry .msch schematic
mlog compile input.py --msch -o out.msch --processor logic-processor

# Validate with official Mindustry engine (requires Java)
mlog compile input.py --mindustry

# Unified project check (compilation, content validation, budgets, SARIF 2.1.0)
mlog check src/ --strict --cache --format sarif

# Execute on the real Mindustry v160.9 JVM engine with variable watch/trace
mlog run input.py --ticks 20 --watch-vars x,y --dump-vars

# Build .msch or clipboard-ready Base64 schematic from .py or .mlog
mlog schematic input.py -o processor.msch
mlog schematic input.py --base64 --clipboard
```

User-defined functions are enabled by default so that every program in the documented
Python subset, including `examples/compiler/functions.py`, compiles through the CLI. The
Python API keeps the stricter default (`compile_py(..., allow_functions=False)`); pass
`allow_functions=True` there to opt in.

#### User-Defined Functions and Recursion

`def` / `return` lower to an inline calling convention:

- Argument values are copied into the parameter registers, the return address is stored
  in `__ret_<fn>`, and control jumps to `__fn_<fn>`.
- Return values are written to `__retval_<fn>`. When a call is used as a value (an
  assignment target, an operand such as `inc(x) + 1`, or `return inc(x)`), the compiler
  captures that register into the destination or a fresh `__tmpN`. A call used only as a
  statement does not allocate a capture register.

Recursion is rejected with a `CompileError` until the code generator gains a software
call stack. The convention has exactly one scalar return-address register per function,
so a recursive invocation would overwrite the caller's return address and loop forever.
Direct and indirect cycles are detected on the post-constant-folding call graph and
reported with the complete cycle path:

```text
recursive user function call is not supported: ping -> pong -> ping
(mlog has no call stack; recursion would overwrite the return address)
```

Nested non-recursive calls remain fully supported.

#### Automatic Clipboard Copying

Upon successful compilation, the full MLog output is automatically copied to your system clipboard ready to paste directly into Mindustry processors:
- **Supported Backends**: Auto-detects `termux-clipboard-set` (Termux on Android), `wl-copy` (Wayland), `xclip`/`xsel` (X11), `pbcopy` (macOS), and `clip.exe` (Windows).
- **Pipe & Redirection Safety**: Clipboard notifications and diagnostic warnings are always emitted to `stderr`. When piping (`|`) or redirecting (`>`), `stdout` contains 100% clean MLog instructions.
- **Graceful Fallback**: If no clipboard utility is installed, clear installation instructions are printed to `stderr` without causing compilation to fail or losing any output.
- **Opt-out**: Use `--no-clipboard` flag or set `MLOG_NO_CLIPBOARD=1` environment variable to disable clipboard copying.

### Python API

```python
from mlog import compile_py

python_source = """
from mlog import printflush
# Compute and print message
x = (10 + 20) * 2
print(x)
printflush("message1")
"""

# Standard compilation (with constant folding enabled by default)
result = compile_py(python_source, filename="example.py")
print(result.mlog)
# Output:
# set x 60
# print x
# printflush message1

# Disable constant folding
result_unfolded = compile_py(python_source, fold_constants=False)

# Compilation with functions enabled
result_fn = compile_py(python_source, allow_functions=True)

# Compilation with comments translated to print instructions
result_comments = compile_py(python_source, comments_to_print=True)
```

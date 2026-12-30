# ADR-007: Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization

- **Status**: Accepted
- **Date**: 2026-12-29
- **Deciders**: mlog-py Compiler Team
- **Amends**: [ADR-005](0005-p9-p12-hybrid-array-architecture.md)
- **Target Engine**: Mindustry v8 (`v160.9` baseline)

---

## 1. Context

[ADR-005](0005-p9-p12-hybrid-array-architecture.md) introduced the dual-backend Hybrid Array architecture (`LocalArray` for in-register static arrays and `BlockArray` for Memory Cell / Memory Bank arrays) behind `mlog.beta`, keeping `mlog.Array` isolated as a legacy memory-block-only API with primitive dtypes (`int`, `float`, `bool`).

After validating the hybrid architecture in production tests and examples, three limitations remained:

1. **Fragmented namespace**: Users had to choose between legacy `from mlog import Array` and `from mlog.beta import Array, LocalArray, BlockArray`.
2. **Untyped or hardware-dishonest in-game elements**: Mindustry logic programs frequently manage collections of content tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`) and runtime entities/values (`Building`, `Unit`, `Color`). Previously, `LocalArray` rejected in-game dtypes while `BlockArray` accepted `dtype="unit"` and `dtype="str"` without hardware-honest lowering or live-reference checks.
3. **Memory-bank interoperability**: Vanilla Mindustry memory-bank protocols exchange content identifiers as 0-based numeric `logic_id` values (`read`/`write` + `lookup <category>`) and packed 64-bit IEEE-754 RGBA doubles (`packcolor`/`unpackcolor`). Writing raw live entity handles (`@unit`, `@this`) or strings into a memory block is non-portable across vanilla memory-bank protocols and silently breaks or loses identity in numeric memory protocols.

---

## 2. Decision

### 2.1 Promote Hybrid Arrays to Top-Level `mlog` and Stabilize `mlog.beta`

- Promote `LocalArray` and `BlockArray` directly into the top-level `mlog` namespace (`from mlog import Array, LocalArray, BlockArray`).
- Upgrade `mlog.Array` into the 100% backward-compatible unified factory:
  - `Array("cell1", 10)` / `Array("cell1", size=10, dtype=...)` -> `BlockArray` (preserves all existing legacy `from mlog import Array` programs verbatim).
  - `Array(4)` / `Array(size=4, default=..., dtype=...)` -> `LocalArray`.
  - `Array[T](...)` -> generic subscript specialization for both backends.
- Preserve `mlog.beta` as a zero-overhead compatibility alias (`mlog.beta.Array is mlog.Array`, `mlog.beta.LocalArray is mlog.LocalArray`, `mlog.beta.BlockArray is mlog.BlockArray`).
- Keep `mlog.metadata.Array` available internally for legacy runtime-emulation compatibility until `v1.0.0`.

### 2.2 First-Class In-Game Element Type Tokens

Export ten first-class Mindustry type tokens from top-level `mlog` (defined in `mlog/arrays.py` and reflected in regenerated `.pyi` stubs), usable both via generic subscripts (`Array[Item](4)`) and canonical string `dtype` (`dtype="item"`):

| Category | Type Token | Canonical `dtype` | Accepted Aliases |
| --- | --- | --- | --- |
| Static Content | `Item` | `"item"` | `"item"` |
| Static Content | `Liquid` | `"liquid"` | `"liquid"` |
| Static Content | `Block` | `"block"` | `"block"` |
| Static Content | `UnitType` | `"unit_type"` | `"unit_type"`, `"unittype"` |
| Static Content | `StatusEffect` | `"status_effect"` | `"status_effect"`, `"statuseffect"`, `"status"` |
| Static Content | `Team` | `"team"` | `"team"` |
| Static Content | `Weather` | `"weather"` | `"weather"` |
| Runtime Entity / Value | `Building` | `"building"` | `"building"` |
| Runtime Entity / Value | `Unit` | `"unit"` | `"unit"` |
| Runtime Entity / Value | `Color` | `"color"` | `"color"` |
| Primitive / Untyped | `int`, `float`, `bool`, `str`, `Any` | `"int"`, `"float"`, `"bool"`, `"str"`, `"any"` | — |

### 2.3 Hardware-Honest Backend Semantics

#### `LocalArray[T]` (Processor Registers: `<name>_0 .. <name>_{N-1}`)
- Natively supports **all** 15 element types (primitives + all 7 static content types + all 3 runtime types) with zero runtime encoding overhead.
- Enforces compile-time type validation on element assignments (`arr[k] = val`), `default=...` initialization, and `arr.fill(val)`:
  - Rejects statically mismatched literals, content tokens, registry enums, `Vars.*` handles, and known intrinsic results (e.g., assigning `units.dagger` to `LocalArray[Item]` or `units.dagger` to `LocalArray[Unit]` raises `CompileError`).
  - Allows `null`/`None` for object/content/string types and allows opaque dynamic expressions without false positives.
  - Rejects arithmetic/bitwise augmented assignments (`+=`, etc.) on non-numeric in-game types.

#### `BlockArray[T]` (Hardware Memory Cell / Memory Bank)
- **Direct 64-bit IEEE-754 double storage**: `int`, `float`, `bool`, `Color`, and untyped `Any` lower directly to `read` / `write` with zero extra instructions (`bool` preserves existing `notEqual val 0` dynamic normalization).
- **Portable `logic_id` encode/decode for lookup-backed content types (`Item`, `Liquid`, `Block`, `UnitType`)**:
  - **Static content literal write** (e.g. `arr[i] = items.copper`, `Items.COPPER`, `raw("@copper")`):
    - Looks up `logic_id` from `mlog.content` at compile time.
    - If `logic_id` is an integer, emits a single `write <logic_id> <block> <addr>` instruction (zero runtime `sensor` cost).
    - If `logic_id is None` (e.g. environment/internal blocks such as `blocks.air` or hidden items such as `items.fissile_matter` where Mindustry `sensor @id` returns `0` and `lookup` would decode the wrong content), raises `CompileError` recommending `LocalArray`.
  - **Dynamic runtime variable/expression write**:
    - Emits `sensor __tmp val @id` followed by `write __tmp <block> <addr>`.
  - **Read** (`x = arr[i]`):
    - Emits `read __tmp <block> <addr>` followed by `lookup <cat> <dest> __tmp`, where `<cat>` is `item`, `liquid`, `block`, or `unit`.
  - **`.fill(val)`**:
    - Validates `val` against `dtype`, encodes static `logic_id` or computes `sensor __tmp val @id` **once** before the unrolled writes or loop.
- **Compile-time rejection of non-storable types on `BlockArray`**:
  - Rejects live object references and strings (`Unit`, `Building`, `str`) at compile time with an actionable diagnostic recommending `LocalArray[T]` (and hinting `UnitType`/`Block` when applicable).
  - Rejects non-`logic_id` content types (`StatusEffect`, `Weather`, `Team`) at compile time with an actionable diagnostic recommending `LocalArray[T]` because Mindustry lacks portable `logic_id` round-trip coverage for them (`StatusEffect`/`Weather` have no `lookup` category; `Team` lacks `@id` for non-base teams such as `@neoplastic`).

---

## 3. Consequences

### Positive
- Single ergonomic top-level API (`from mlog import Array, LocalArray, BlockArray, Item, ...`) with zero breaking changes for existing `from mlog import Array("cell1", N)` and `from mlog.beta import ...` users.
- Strong compile-time catching of content/entity mismatches (`Item` vs `UnitType`, `Unit` vs `UnitType`, `Building` vs `Block`).
- Hardware-honest `BlockArray` persistence: `Item`/`Liquid`/`Block`/`UnitType` store 0-based native `logic_id` integers interoperable with vanilla Mindustry memory-bank protocols, and `Color` stores native packed RGBA doubles directly.
- Prevents silent runtime corruption on content entries without a Mindustry `logic_id` (e.g. `blocks.air`).

### Negative / Tradeoffs
- Previous beta tests that declared `BlockArray(..., dtype="unit")` or `BlockArray(..., dtype=str)` under pre-stabilization `mlog.beta` semantics are superseded by hardware-honest rejection (`LocalArray[Unit]` / `LocalArray[str]` or `BlockArray[UnitType]`).
- Reading a `logic_id`-typed `BlockArray` emits 2 instructions (`read` + `lookup`) instead of 1, and writing a dynamic content variable emits 2 instructions (`sensor @id` + `write`); static content writes remain 1 instruction.

---

## 4. Verification Evidence

- Pure-Python unit tests covering all 15 dtypes on `LocalArray`, direct and `logic_id`-encoded `BlockArray` operations, compile-time mismatch diagnostics, `default`/`fill` validation, legacy `from mlog import Array` compatibility, `mlog.beta` alias parity, and `mypy` stub verification.
- Real Mindustry `v160.9` JVM execution tests verifying every supported in-game type on `LocalArray` and end-to-end round-trip persistence (`Item`, `Liquid`, `Block`, `UnitType`, `Color`) on `BlockArray`.

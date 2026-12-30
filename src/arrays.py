"""Hardware-honest typed arrays and in-game type tokens for Mindustry Logic (ADR-007).

Provides:
- First-class Mindustry element type tokens:
  - Static content types: Item, Liquid, Block, UnitType, StatusEffect, Team, Weather
  - Runtime Mindustry types: Building, Unit, Color
- Dual-backend typed arrays:
  - LocalArray[T]: compile-time in-register fixed-size array (0 memory blocks).
  - BlockArray[T]: runtime Memory Cell (64) / Memory Bank (512) array with
    hardware-honest IEEE-754 double and portable logic_id persistence.
  - Array[T]: unified factory dispatching to LocalArray or BlockArray.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, ClassVar, Generic, TypeVar

T = TypeVar("T")


# ---------------------------------------------------------------------------
# First-Class Mindustry In-Game Type Tokens
# ---------------------------------------------------------------------------


class _MlogTypeToken:
    """Base marker class for Mindustry Logic element type tokens."""

    dtype_name: ClassVar[str]

    def __init__(self) -> None:
        raise TypeError(
            f"{type(self).__name__} is a compile-time Mindustry type token and cannot be instantiated"
        )


class Item(_MlogTypeToken):
    """Mindustry static item content type (e.g. ``items.copper``, ``Items.COPPER``)."""

    dtype_name: ClassVar[str] = "item"


class Liquid(_MlogTypeToken):
    """Mindustry static liquid content type (e.g. ``liquids.water``, ``Liquids.WATER``)."""

    dtype_name: ClassVar[str] = "liquid"


class Block(_MlogTypeToken):
    """Mindustry static block content type (e.g. ``blocks.duo``, ``blocks.router``)."""

    dtype_name: ClassVar[str] = "block"


class UnitType(_MlogTypeToken):
    """Mindustry static unit type content (e.g. ``units.dagger``, ``Units.FLARE``)."""

    dtype_name: ClassVar[str] = "unit_type"


class StatusEffect(_MlogTypeToken):
    """Mindustry static status effect content type (e.g. ``status_effects.burning``)."""

    dtype_name: ClassVar[str] = "status_effect"


class Team(_MlogTypeToken):
    """Mindustry team content type (e.g. ``teams.sharded``, ``Teams.CRUX``)."""

    dtype_name: ClassVar[str] = "team"


class Weather(_MlogTypeToken):
    """Mindustry weather content type (e.g. ``weathers.rain``, ``Weathers.SNOWING``)."""

    dtype_name: ClassVar[str] = "weather"


class Building(_MlogTypeToken):
    """Mindustry runtime building entity handle (e.g. ``Vars.this``, ``getlink(0)``)."""

    dtype_name: ClassVar[str] = "building"


class Unit(_MlogTypeToken):
    """Mindustry runtime unit entity handle (e.g. ``Vars.unit``, ``radar(...)``)."""

    dtype_name: ClassVar[str] = "unit"


class Color(_MlogTypeToken):
    """Mindustry 64-bit packed RGBA color double (e.g. ``packcolor(r, g, b, a)``)."""

    dtype_name: ClassVar[str] = "color"


# ---------------------------------------------------------------------------
# SSOT Dtype Metadata & Validation Helpers
# ---------------------------------------------------------------------------

IN_GAME_TYPE_TOKENS: tuple[type[_MlogTypeToken], ...] = (
    Item,
    Liquid,
    Block,
    UnitType,
    StatusEffect,
    Team,
    Weather,
    Building,
    Unit,
    Color,
)

IN_GAME_TYPE_TOKEN_NAMES: frozenset[str] = frozenset(cls.__name__ for cls in IN_GAME_TYPE_TOKENS)

TYPE_OBJECT_TO_DTYPE: dict[type, str] = {
    int: "int",
    float: "float",
    bool: "bool",
    str: "str",
    object: "any",
    Item: "item",
    Liquid: "liquid",
    Block: "block",
    UnitType: "unit_type",
    StatusEffect: "status_effect",
    Team: "team",
    Weather: "weather",
    Building: "building",
    Unit: "unit",
    Color: "color",
}

NAME_TO_DTYPE: dict[str, str] = {
    "int": "int",
    "float": "float",
    "bool": "bool",
    "str": "str",
    "any": "any",
    "object": "any",
    "item": "item",
    "liquid": "liquid",
    "block": "block",
    "unit_type": "unit_type",
    "unittype": "unit_type",
    "status_effect": "status_effect",
    "statuseffect": "status_effect",
    "status": "status_effect",
    "team": "team",
    "weather": "weather",
    "building": "building",
    "unit": "unit",
    "color": "color",
}

DTYPE_DISPLAY_NAME: dict[str, str] = {
    "int": "int",
    "float": "float",
    "bool": "bool",
    "str": "str",
    "any": "Any",
    "item": "Item",
    "liquid": "Liquid",
    "block": "Block",
    "unit_type": "UnitType",
    "status_effect": "StatusEffect",
    "team": "Team",
    "weather": "Weather",
    "building": "Building",
    "unit": "Unit",
    "color": "Color",
}

LOCAL_ARRAY_DTYPES: tuple[str, ...] = (
    "int",
    "float",
    "bool",
    "str",
    "item",
    "liquid",
    "block",
    "unit_type",
    "status_effect",
    "team",
    "weather",
    "building",
    "unit",
    "color",
    "any",
)

BLOCK_ARRAY_DIRECT_DTYPES: tuple[str, ...] = (
    "int",
    "float",
    "bool",
    "color",
    "any",
)

BLOCK_ARRAY_LOGIC_ID_LOOKUP: dict[str, str] = {
    "item": "item",
    "liquid": "liquid",
    "block": "block",
    "unit_type": "unit",
}

BLOCK_ARRAY_DTYPES: tuple[str, ...] = (
    "int",
    "float",
    "bool",
    "color",
    "item",
    "liquid",
    "block",
    "unit_type",
    "any",
)

BLOCK_ARRAY_REJECTED_REFERENCE_DTYPES: dict[str, str] = {
    "unit": "Unit",
    "building": "Building",
    "str": "str",
}

BLOCK_ARRAY_REJECTED_NO_LOOKUP_DTYPES: dict[str, str] = {
    "status_effect": "StatusEffect",
    "team": "Team",
    "weather": "Weather",
}

NON_NUMERIC_AUGASSIGN_DTYPES: frozenset[str] = frozenset(
    {
        "item",
        "liquid",
        "block",
        "unit_type",
        "status_effect",
        "team",
        "weather",
        "building",
        "unit",
        "color",
    }
)


def normalize_dtype_name(raw: str) -> str | None:
    """Normalize a dtype name or string literal to its canonical dtype identifier."""
    return NAME_TO_DTYPE.get(raw.strip().lower())


def normalize_runtime_dtype(dtype: Any, caller_name: str) -> tuple[str | None, str]:
    """Validate and normalize a runtime dtype argument to ``(canonical_or_none, display)``.

    Raises ``TypeError`` if ``dtype`` is not a ``type``, ``str``, or ``typing.Any``.
    """
    if dtype is Any or (hasattr(dtype, "_name") and dtype._name == "Any"):
        return "any", "Any"
    if isinstance(dtype, type):
        canonical = TYPE_OBJECT_TO_DTYPE.get(dtype)
        return canonical, dtype.__name__
    if isinstance(dtype, str):
        canonical = normalize_dtype_name(dtype)
        return canonical, dtype
    raise TypeError(f"{caller_name} dtype must be a type or string, got {type(dtype).__name__}")


def format_local_array_dtype_error(caller_name: str, raw_dtype: Any) -> str:
    """Format an actionable error message for an unsupported LocalArray dtype."""
    return (
        f"unsupported {caller_name} dtype '{raw_dtype}': expected one of "
        f"{', '.join(LOCAL_ARRAY_DTYPES)}"
    )


def format_block_array_dtype_error(
    caller_name: str,
    raw_dtype: Any,
    canonical: str | None = None,
) -> str:
    """Format an actionable hardware-honest error message for an unsupported BlockArray dtype."""
    eff = canonical if canonical is not None else (
        normalize_dtype_name(raw_dtype) if isinstance(raw_dtype, str) else None
    )
    if eff == "unit":
        return (
            f"unsupported {caller_name} dtype 'unit': BlockArray (Memory Cell/Bank) cannot "
            "store live Unit references in double[] memory; use LocalArray[Unit] for live "
            "units or BlockArray[UnitType] for unit types"
        )
    if eff == "building":
        return (
            f"unsupported {caller_name} dtype 'building': BlockArray (Memory Cell/Bank) cannot "
            "store live Building references in double[] memory; use LocalArray[Building] for "
            "live buildings or BlockArray[Block] for block types"
        )
    if eff == "str":
        return (
            f"unsupported {caller_name} dtype 'str': BlockArray (Memory Cell/Bank) cannot "
            "portably store strings in double[] memory; use LocalArray[str] instead"
        )
    if eff in BLOCK_ARRAY_REJECTED_NO_LOOKUP_DTYPES:
        disp = BLOCK_ARRAY_REJECTED_NO_LOOKUP_DTYPES[eff]
        return (
            f"unsupported {caller_name} dtype '{eff}': Mindustry content type '{disp}' "
            f"has no portable logic_id lookup table for BlockArray; use LocalArray[{disp}] instead"
        )
    return (
        f"unsupported {caller_name} dtype '{raw_dtype}': expected one of "
        f"{', '.join(BLOCK_ARRAY_DTYPES)}"
    )


# ---------------------------------------------------------------------------
# Array Runtime Classes (Unified Factory + Specialized Backends)
# ---------------------------------------------------------------------------


class Array(Generic[T]):
    """Unified Array factory for Mindustry Logic.

    Dispatches to:
    - ``LocalArray``: when instantiated with size only (e.g. ``Array(4)``, ``Array(size=4)``),
      creating a compile-time in-register array requiring 0 external memory blocks.
    - ``BlockArray``: when instantiated with a block name (e.g. ``Array("cell1", 10)``,
      ``Array(block="cell1", size=10)``), backed by a physical Memory Cell or Memory Bank.
    """

    _generic_dtype: Any = None

    @classmethod
    def __class_getitem__(cls, item: Any) -> Any:
        if isinstance(item, TypeVar):
            return super().__class_getitem__(item)

        class _SpecializedArray(cls):  # type: ignore[valid-type, misc]
            _generic_dtype = item

        _SpecializedArray.__name__ = f"{cls.__name__}[{getattr(item, '__name__', repr(item))}]"
        _SpecializedArray.__qualname__ = _SpecializedArray.__name__
        return _SpecializedArray

    def __new__(
        cls,
        *args: Any,
        **kwargs: Any,
    ) -> LocalArray[Any] | BlockArray[Any]:
        valid_kwargs = {"block", "size", "dtype", "default"}
        for k in kwargs:
            if k not in valid_kwargs:
                raise TypeError(f"Array() got an unexpected keyword argument {k!r}")

        block = kwargs.get("block")
        size = kwargs.get("size")
        dtype = kwargs.get("dtype")
        default = kwargs.get("default")

        if dtype is None and cls._generic_dtype is not None:
            dtype = cls._generic_dtype

        num_args = len(args)
        if num_args > 3:
            raise TypeError(f"Array() takes at most 3 positional arguments ({num_args} given)")

        if num_args == 0:
            if size is None:
                raise TypeError("Array() missing required argument: 'size'")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise ValueError(f"Array size must be a positive integer, got {size!r}")
            if block is not None:
                if "default" in kwargs and default is not None:
                    raise ValueError(
                        "argument 'default' is only supported for in-register LocalArray, not BlockArray; "
                        "use .fill() for BlockArray"
                    )
                return BlockArray(block=block, size=size, dtype=dtype)
            return LocalArray(size=size, default=default, dtype=dtype)

        first_arg = args[0]
        if isinstance(first_arg, bool):
            raise ValueError(f"Array size must be a positive integer, got {first_arg!r}")  # noqa: TRY004 - preserve ValueError API contract matching size validation

        if isinstance(first_arg, str):
            if "block" in kwargs:
                raise TypeError("Array() got multiple values for argument 'block'")
            block = first_arg

            if num_args >= 2:
                if "size" in kwargs:
                    raise TypeError("Array() got multiple values for argument 'size'")
                size = args[1]

            if num_args == 3:
                if "dtype" in kwargs:
                    raise TypeError("Array() got multiple values for argument 'dtype'")
                dtype = args[2]

            if size is None:
                raise TypeError("Array() missing required argument: 'size'")
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                raise ValueError(f"Array size must be a positive integer, got {size!r}")

            if "default" in kwargs and default is not None:
                raise ValueError(
                    "argument 'default' is only supported for in-register LocalArray, not BlockArray; "
                    "use .fill() for BlockArray"
                )

            return BlockArray(block=block, size=size, dtype=dtype)

        if isinstance(first_arg, int):
            if "size" in kwargs:
                raise TypeError("Array() got multiple values for argument 'size'")
            size = first_arg

            if isinstance(size, bool) or size <= 0:
                raise ValueError(f"Array size must be a positive integer, got {size!r}")

            if num_args >= 2:
                if "default" in kwargs:
                    raise TypeError("Array() got multiple values for argument 'default'")
                default = args[1]

            if num_args == 3:
                if "dtype" in kwargs:
                    raise TypeError("Array() got multiple values for argument 'dtype'")
                dtype = args[2]

            if "block" in kwargs and block is not None:
                raise TypeError("Array() received unexpected 'block' argument when size is passed positionally")

            return LocalArray(size=size, default=default, dtype=dtype)

        raise TypeError(
            f"Array() first argument must be a string (block name) or integer (size), got {type(first_arg).__name__}"
        )


class LocalArray(Array[T]):
    """Compile-time, in-register fixed-size array for Mindustry Logic.

    Mapped directly to processor registers (``arr_0``, ``arr_1``, ...).
    Does NOT require a physical Memory Cell or Memory Bank.
    Natively stores all primitive, static content, and runtime Mindustry types.
    """

    _generic_dtype: Any = None

    def __new__(cls, *args: Any, **kwargs: Any) -> LocalArray[T]:
        return object.__new__(cls)

    def __init__(
        self,
        size: int,
        default: T | None = None,
        dtype: type | str | None = None,
    ) -> None:
        if dtype is None and type(self)._generic_dtype is not None:
            dtype = type(self)._generic_dtype

        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ValueError(f"LocalArray size must be a positive integer, got {size!r}")
        if size > 64:
            raise ValueError(f"LocalArray size {size} exceeds maximum register capacity (64)")

        if dtype is not None:
            canonical, display = normalize_runtime_dtype(dtype, "LocalArray")
            if canonical is None or canonical not in LOCAL_ARRAY_DTYPES:
                raise ValueError(format_local_array_dtype_error("LocalArray", display))

        self._size = size
        self._default = default
        self._dtype = dtype
        self._elements: list[Any] = [default] * size

    @property
    def size(self) -> int:
        """Return the fixed capacity of the LocalArray."""
        return self._size

    @property
    def capacity(self) -> int:
        """Return the register capacity of the LocalArray (equals size)."""
        return self._size

    @property
    def dtype(self) -> type | str | None:
        """Return the element dtype of the LocalArray."""
        return self._dtype

    def __len__(self) -> int:
        return self._size

    def __getitem__(self, index: int) -> T:
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"LocalArray index must be an integer, got {type(index).__name__}")
        if index < 0 or index >= self._size:
            raise IndexError(f"LocalArray index out of range: {index} not in [0, {self._size})")
        return self._elements[index]

    def __setitem__(self, index: int, value: T) -> None:
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"LocalArray index must be an integer, got {type(index).__name__}")
        if index < 0 or index >= self._size:
            raise IndexError(f"LocalArray index out of range: {index} not in [0, {self._size})")
        self._elements[index] = value

    def __iter__(self) -> Iterator[T]:
        return iter(self._elements)

    def fill(self, value: T) -> None:
        """Fill all elements in the array with value."""
        for i in range(self._size):
            self._elements[i] = value

    def __repr__(self) -> str:
        return f"LocalArray(size={self._size}, elements={self._elements!r})"


class BlockArray(Array[T]):
    """Runtime array backed by a Mindustry Memory Cell (64) or Memory Bank (512).

    Supports O(1) dynamic indexing at runtime via native ``read`` and ``write`` opcodes.
    Stores numeric values and ``Color`` directly as 64-bit IEEE-754 doubles, and
    encodes/decodes ``Item``, ``Liquid``, ``Block``, and ``UnitType`` via portable
    0-based ``logic_id`` integers.
    """

    CELL_CAPACITY = 64
    BANK_CAPACITY = 512
    _generic_dtype: Any = None

    def __new__(cls, *args: Any, **kwargs: Any) -> BlockArray[T]:
        return object.__new__(cls)

    def __init__(
        self,
        block: str,
        size: int,
        dtype: type | str | None = None,
    ) -> None:
        if dtype is None and type(self)._generic_dtype is not None:
            dtype = type(self)._generic_dtype

        if not isinstance(block, str) or not block:
            raise ValueError(f"BlockArray block must be a non-empty string, got {block!r}")

        canonical_block = block.lower()
        if re.match(r"^cell\d*$", canonical_block):
            self._capacity = self.CELL_CAPACITY
        elif re.match(r"^bank\d*$", canonical_block):
            self._capacity = self.BANK_CAPACITY
        else:
            raise ValueError(
                f"invalid memory block '{block}': BlockArray only supports memory cells (capacity {self.CELL_CAPACITY}) "
                f"or memory banks (capacity {self.BANK_CAPACITY})"
            )

        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ValueError(f"BlockArray size must be a positive integer, got {size!r}")
        if size > self._capacity:
            raise ValueError(
                f"BlockArray size {size} exceeds physical block '{canonical_block}' capacity ({self._capacity})"
            )

        if dtype is not None:
            canonical_dt, display = normalize_runtime_dtype(dtype, "BlockArray")
            if canonical_dt is None or canonical_dt not in BLOCK_ARRAY_DTYPES:
                raise ValueError(format_block_array_dtype_error("BlockArray", display, canonical_dt))

        self._block = canonical_block
        self._size = size
        self._dtype = dtype
        self._elements: list[Any] = [0.0] * size

    @property
    def block(self) -> str:
        """Return the target hardware memory block name (e.g. 'cell1')."""
        return self._block

    @property
    def size(self) -> int:
        """Return the fixed allocated size of the BlockArray."""
        return self._size

    @property
    def capacity(self) -> int:
        """Return the maximum physical capacity of the backing block."""
        return self._capacity

    @property
    def dtype(self) -> type | str | None:
        """Return the element dtype of the BlockArray."""
        return self._dtype

    def __len__(self) -> int:
        return self._size

    def __getitem__(self, index: int) -> T:
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"BlockArray index must be an integer, got {type(index).__name__}")
        if index < 0 or index >= self._size:
            raise IndexError(f"BlockArray index out of range: {index} not in [0, {self._size})")
        return self._elements[index]

    def __setitem__(self, index: int, value: T) -> None:
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"BlockArray index must be an integer, got {type(index).__name__}")
        if index < 0 or index >= self._size:
            raise IndexError(f"BlockArray index out of range: {index} not in [0, {self._size})")
        self._elements[index] = value

    def __iter__(self) -> Iterator[T]:
        return iter(self._elements)

    def fill(self, value: T) -> None:
        """Fill all elements in the array with value."""
        for i in range(self._size):
            self._elements[i] = value

    def __repr__(self) -> str:
        return f"BlockArray(block='{self._block}', size={self._size}, elements={self._elements!r})"


__all__ = [
    "Array",
    "Block",
    "BlockArray",
    "Building",
    "Color",
    "Item",
    "Liquid",
    "LocalArray",
    "StatusEffect",
    "Team",
    "Unit",
    "UnitType",
    "Weather",
]

"""Typing stub for mlog.arrays (ADR-007 hardware-honest typed arrays & in-game type tokens)."""

from collections.abc import Iterator
from typing import Any, ClassVar, Generic, TypeVar, overload

_T = TypeVar("_T")

class _MlogTypeToken:
    dtype_name: ClassVar[str]

class Item(_MlogTypeToken): ...
class Liquid(_MlogTypeToken): ...
class Block(_MlogTypeToken): ...
class UnitType(_MlogTypeToken): ...
class StatusEffect(_MlogTypeToken): ...
class Team(_MlogTypeToken): ...
class Weather(_MlogTypeToken): ...
class Building(_MlogTypeToken): ...
class Unit(_MlogTypeToken): ...
class Color(_MlogTypeToken): ...

IN_GAME_TYPE_TOKENS: tuple[type[_MlogTypeToken], ...]
IN_GAME_TYPE_TOKEN_NAMES: frozenset[str]
TYPE_OBJECT_TO_DTYPE: dict[type, str]
NAME_TO_DTYPE: dict[str, str]
DTYPE_DISPLAY_NAME: dict[str, str]
LOCAL_ARRAY_DTYPES: tuple[str, ...]
BLOCK_ARRAY_DIRECT_DTYPES: tuple[str, ...]
BLOCK_ARRAY_LOGIC_ID_LOOKUP: dict[str, str]
BLOCK_ARRAY_DTYPES: tuple[str, ...]
BLOCK_ARRAY_REJECTED_REFERENCE_DTYPES: dict[str, str]
BLOCK_ARRAY_REJECTED_NO_LOOKUP_DTYPES: dict[str, str]
NON_NUMERIC_AUGASSIGN_DTYPES: frozenset[str]

def normalize_dtype_name(raw: str) -> str | None: ...
def normalize_runtime_dtype(dtype: Any, caller_name: str) -> tuple[str | None, str]: ...
def format_local_array_dtype_error(caller_name: str, raw_dtype: Any) -> str: ...
def format_block_array_dtype_error(
    caller_name: str,
    raw_dtype: Any,
    canonical: str | None = None,
) -> str: ...

class _SpecializedArray(Generic[_T]):
    """Specialized callable factory produced by ``Array[T]``."""

    @overload
    def __call__(
        self,
        size: int,
        default: _T | None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        block: str,
        size: int,
        dtype: type | str | None = None,
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: _T | None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str,
        dtype: type | str | None = None,
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str | None = None,
        default: None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[_T] | BlockArray[_T]: ...

class _ArrayMeta(type):
    def __getitem__(cls, item: type[_T]) -> _SpecializedArray[_T]: ...

class Array(metaclass=_ArrayMeta):
    """Unified Array factory for Mindustry Logic (LocalArray / BlockArray)."""

    # Positional LocalArray
    @overload
    def __new__(
        cls,
        size: int,
        default: _T,
        dtype: type | str | None = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __new__(
        cls,
        size: int,
        default: None = None,
        *,
        dtype: type[_T],
    ) -> LocalArray[_T]: ...
    @overload
    def __new__(
        cls,
        size: int,
        default: None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[Any]: ...
    # Positional BlockArray
    @overload
    def __new__(
        cls,
        block: str,
        size: int,
        dtype: type[_T],
    ) -> BlockArray[_T]: ...
    @overload
    def __new__(
        cls,
        block: str,
        size: int,
        dtype: str | None = None,
    ) -> BlockArray[Any]: ...
    # Keyword LocalArray (block omitted or None)
    @overload
    def __new__(
        cls,
        *,
        size: int,
        block: None = None,
        default: _T,
        dtype: type | str | None = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __new__(
        cls,
        *,
        size: int,
        block: None = None,
        default: None = None,
        dtype: type[_T],
    ) -> LocalArray[_T]: ...
    @overload
    def __new__(
        cls,
        *,
        size: int,
        block: None = None,
        default: None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[Any]: ...
    # Keyword BlockArray
    @overload
    def __new__(
        cls,
        *,
        size: int,
        block: str,
        dtype: type[_T],
    ) -> BlockArray[_T]: ...
    @overload
    def __new__(
        cls,
        *,
        size: int,
        block: str,
        dtype: str | None = None,
    ) -> BlockArray[Any]: ...
    # Keyword dynamic optional block
    @overload
    def __new__(  # type: ignore[misc]
        cls,
        *,
        size: int,
        block: str | None = None,
        default: _T,
        dtype: type | str | None = None,
    ) -> LocalArray[_T] | BlockArray[_T]: ...
    @overload
    def __new__(  # type: ignore[misc]
        cls,
        *,
        size: int,
        block: str | None = None,
        default: None = None,
        dtype: type[_T],
    ) -> LocalArray[_T] | BlockArray[_T]: ...
    @overload
    def __new__(  # type: ignore[misc]
        cls,
        *,
        size: int,
        block: str | None = None,
        default: None = None,
        dtype: str | None = None,
    ) -> LocalArray[Any] | BlockArray[Any]: ...
    @property
    def size(self) -> int: ...
    @property
    def capacity(self) -> int: ...
    @property
    def dtype(self) -> type | str | None: ...
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> Any: ...
    def __setitem__(self, index: int, value: Any) -> None: ...
    def __iter__(self) -> Iterator[Any]: ...
    def fill(self, value: Any) -> None: ...

class LocalArray(Array, Generic[_T]):
    """Compile-time, in-register fixed-size array."""

    def __new__(
        cls,
        size: int,
        default: _T | None = None,
        dtype: type | str | None = None,
    ) -> LocalArray[_T]: ...
    def __init__(
        self,
        size: int,
        default: _T | None = None,
        dtype: type | str | None = None,
    ) -> None: ...
    def __getitem__(self, index: int) -> _T: ...
    def __setitem__(self, index: int, value: _T) -> None: ...
    def __iter__(self) -> Iterator[_T]: ...
    def fill(self, value: _T) -> None: ...

class BlockArray(Array, Generic[_T]):
    """Runtime array backed by a Mindustry Memory Cell (64) or Memory Bank (512)."""

    CELL_CAPACITY: int = 64
    BANK_CAPACITY: int = 512

    def __new__(
        cls,
        block: str,
        size: int,
        dtype: type | str | None = None,
    ) -> BlockArray[_T]: ...
    def __init__(
        self,
        block: str,
        size: int,
        dtype: type | str | None = None,
    ) -> None: ...
    @property
    def block(self) -> str: ...
    def __getitem__(self, index: int) -> _T: ...
    def __setitem__(self, index: int, value: _T) -> None: ...
    def __iter__(self) -> Iterator[_T]: ...
    def fill(self, value: _T) -> None: ...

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

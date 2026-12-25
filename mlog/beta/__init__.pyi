from collections.abc import Iterator
from typing import Any, Generic, Optional, TypeVar, Union, overload

_T = TypeVar("_T")

class LocalArray(Generic[_T]):
    """Compile-time, in-register fixed-size array in mlog.beta."""

    def __init__(
        self,
        size: int,
        default: Optional[_T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> None: ...
    @property
    def size(self) -> int: ...
    @property
    def capacity(self) -> int: ...
    @property
    def dtype(self) -> Optional[Union[type, str]]: ...
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> _T: ...
    def __setitem__(self, index: int, value: _T) -> None: ...
    def __iter__(self) -> Iterator[_T]: ...
    def fill(self, value: _T) -> None: ...

class BlockArray(Generic[_T]):
    """Runtime array backed by a Mindustry Memory Cell (64) or Memory Bank (512)."""

    CELL_CAPACITY: int = 64
    BANK_CAPACITY: int = 512

    def __init__(
        self,
        block: str,
        size: int,
        dtype: Optional[Union[type, str]] = None,
    ) -> None: ...
    @property
    def block(self) -> str: ...
    @property
    def size(self) -> int: ...
    @property
    def capacity(self) -> int: ...
    @property
    def dtype(self) -> Optional[Union[type, str]]: ...
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> _T: ...
    def __setitem__(self, index: int, value: _T) -> None: ...
    def __iter__(self) -> Iterator[_T]: ...
    def fill(self, value: _T) -> None: ...

class _SpecializedArray(Generic[_T]):
    """Specialized callable factory produced by ``Array[T]``."""

    @overload
    def __call__(
        self,
        size: int,
        default: Optional[_T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        block: str,
        size: int,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: Optional[_T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: Optional[_T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> Union[LocalArray[_T], BlockArray[_T]]: ...

class _ArrayFactory:
    """Unified Array factory for mlog.beta."""

    def __getitem__(self, item: type[_T]) -> _SpecializedArray[_T]: ...
    # Positional LocalArray
    @overload
    def __call__(
        self,
        size: int,
        default: _T,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        size: int,
        default: None = None,
        *,
        dtype: type[_T],
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        size: int,
        default: None = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[Any]: ...
    # Positional BlockArray
    @overload
    def __call__(
        self,
        block: str,
        size: int,
        dtype: type[_T],
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        block: str,
        size: int,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[Any]: ...
    # Keyword LocalArray (block omitted or None)
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: _T,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: None = None,
        dtype: type[_T],
    ) -> LocalArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: None = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[Any]: ...
    # Keyword BlockArray
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str,
        dtype: type[_T],
    ) -> BlockArray[_T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[Any]: ...
    # Keyword dynamic optional block
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: _T,
        dtype: Optional[Union[type, str]] = None,
    ) -> Union[LocalArray[_T], BlockArray[_T]]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: None = None,
        dtype: type[_T],
    ) -> Union[LocalArray[_T], BlockArray[_T]]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: None = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> Union[LocalArray[Any], BlockArray[Any]]: ...

Array: _ArrayFactory

__all__ = ["Array", "BlockArray", "LocalArray"]

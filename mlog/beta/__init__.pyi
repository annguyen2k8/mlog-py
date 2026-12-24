from typing import Any, Generic, Iterator, Optional, Type, TypeVar, Union, overload

T = TypeVar("T")

class LocalArray(Generic[T]):
    """Compile-time, in-register fixed-size array in mlog.beta."""

    def __init__(
        self,
        size: int,
        default: Optional[T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> None: ...
    @property
    def size(self) -> int: ...
    @property
    def capacity(self) -> int: ...
    @property
    def dtype(self) -> Optional[Union[type, str]]: ...
    def __len__(self) -> int: ...
    def __getitem__(self, index: int) -> T: ...
    def __setitem__(self, index: int, value: T) -> None: ...
    def __iter__(self) -> Iterator[T]: ...
    def fill(self, value: T) -> None: ...
    def __repr__(self) -> str: ...

class BlockArray(Generic[T]):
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
    def __getitem__(self, index: int) -> T: ...
    def __setitem__(self, index: int, value: T) -> None: ...
    def __iter__(self) -> Iterator[T]: ...
    def fill(self, value: T) -> None: ...
    def __repr__(self) -> str: ...

class _SpecializedArray(Generic[T]):
    """Specialized callable factory produced by ``Array[T]``."""

    @overload
    def __call__(
        self,
        size: int,
        default: Optional[T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[T]: ...
    @overload
    def __call__(
        self,
        block: str,
        size: int,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: Optional[T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: str,
        dtype: Optional[Union[type, str]] = None,
    ) -> BlockArray[T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: Optional[T] = None,
        dtype: Optional[Union[type, str]] = None,
    ) -> Union[LocalArray[T], BlockArray[T]]: ...

class _ArrayFactory:
    """Unified Array factory for mlog.beta."""

    def __getitem__(self, item: Type[T]) -> _SpecializedArray[T]: ...
    # Positional LocalArray
    @overload
    def __call__(
        self,
        size: int,
        default: T,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[T]: ...
    @overload
    def __call__(
        self,
        size: int,
        default: None = None,
        *,
        dtype: Type[T],
    ) -> LocalArray[T]: ...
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
        dtype: Type[T],
    ) -> BlockArray[T]: ...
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
        default: T,
        dtype: Optional[Union[type, str]] = None,
    ) -> LocalArray[T]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: None = None,
        default: None = None,
        dtype: Type[T],
    ) -> LocalArray[T]: ...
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
        dtype: Type[T],
    ) -> BlockArray[T]: ...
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
        default: T,
        dtype: Optional[Union[type, str]] = None,
    ) -> Union[LocalArray[T], BlockArray[T]]: ...
    @overload
    def __call__(
        self,
        *,
        size: int,
        block: Optional[str] = None,
        default: None = None,
        dtype: Type[T],
    ) -> Union[LocalArray[T], BlockArray[T]]: ...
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

__all__ = ["LocalArray", "BlockArray", "Array"]

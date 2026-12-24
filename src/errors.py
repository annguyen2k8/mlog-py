"""Error definitions and source location tracking for Python-to-mlog compiler."""

from dataclasses import dataclass
import sys
from typing import Dict, Optional

_SLOTS_KWARGS: Dict[str, bool] = {"slots": True} if sys.version_info >= (3, 10) else {}


@dataclass(frozen=True, **_SLOTS_KWARGS)
class SourceLocation:
    filename: str = "<stdin>"
    line: int = 1
    col: int = 1
    end_line: Optional[int] = None
    end_col: Optional[int] = None

    def __str__(self) -> str:
        return f"{self.filename}:{self.line}:{self.col}"


class CompileError(Exception):
    """Exception raised for compilation errors with exact source location."""

    def __init__(self, message: str, loc: Optional[SourceLocation] = None):
        self.message = message
        self.loc = loc or SourceLocation()
        super().__init__(f"{self.loc}: {self.message}")

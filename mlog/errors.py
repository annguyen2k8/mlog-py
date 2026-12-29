"""Error definitions and source location tracking for Python-to-mlog compiler."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True, slots=True)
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

    def format_snippet(self, source: str, context_lines: int = 1) -> str:
        """Render the diagnostic with source context lines and a caret pointer.

        Preserves ``str(self)`` unchanged; callers opt into rich snippet output
        explicitly.
        """
        header = str(self)
        if not source:
            return header
        lines = source.splitlines()
        line_no = self.loc.line
        if line_no < 1 or line_no > len(lines):
            return header

        ctx = max(0, int(context_lines))
        start_line = max(1, line_no - ctx)
        end_line = min(len(lines), line_no + ctx)
        gutter_w = len(str(end_line))

        out: list[str] = [header]
        for cur in range(start_line, end_line + 1):
            src_line = lines[cur - 1]
            marker = ">" if cur == line_no else " "
            out.append(f"{marker} {cur:>{gutter_w}} | {src_line}")
            if cur == line_no:
                eff_col = max(1, self.loc.col)
                col_idx = eff_col - 1
                prefix = src_line[: min(col_idx, len(src_line))]
                indent = "".join("\t" if ch == "\t" else " " for ch in prefix)
                if col_idx > len(src_line):
                    indent += " " * (col_idx - len(src_line))
                span = 1
                if (
                    self.loc.end_line == line_no
                    and self.loc.end_col is not None
                    and self.loc.end_col > eff_col
                ):
                    span = self.loc.end_col - eff_col
                out.append(f"  {' ' * gutter_w} | {indent}{'^' * span}")
        return "\n".join(out)

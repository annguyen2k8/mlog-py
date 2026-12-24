"""Shared mypy CLI compatibility helper for tests."""

from functools import lru_cache
import subprocess
from typing import List, Tuple


@lru_cache(maxsize=8)
def _supports_no_native_parser(cmd: Tuple[str, ...]) -> bool:
    proc = subprocess.run(
        [*cmd, "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "--no-native-parser" in (proc.stdout + proc.stderr)


def mypy_cmd(*base_cmd: str) -> List[str]:
    """Return mypy command with ``--no-native-parser`` only when supported.

    mypy 1.19.x (the last release supporting Python 3.9) predates the
    ``--no-native-parser`` flag introduced in mypy 1.20.0. Newer uncompiled
    mypy builds (for example 2.4.x on Termux) require ``--no-native-parser``
    to avoid an internal error.
    """
    cmd = list(base_cmd)
    if _supports_no_native_parser(tuple(base_cmd)):
        cmd.append("--no-native-parser")
    return cmd

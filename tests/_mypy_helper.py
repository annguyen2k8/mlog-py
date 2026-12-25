"""Shared mypy CLI compatibility helper for tests."""

import subprocess
from functools import lru_cache


@lru_cache(maxsize=8)
def _supports_no_native_parser(cmd: tuple[str, ...]) -> bool:
    proc = subprocess.run(
        [*cmd, "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "--no-native-parser" in (proc.stdout + proc.stderr)


def mypy_cmd(*base_cmd: str) -> list[str]:
    """Return mypy command with ``--no-native-parser`` only when supported.

    Uncompiled mypy builds (for example 2.4.x on Termux) require
    ``--no-native-parser`` to avoid an internal error, while older mypy
    releases predate the flag.
    """
    cmd = list(base_cmd)
    if _supports_no_native_parser(tuple(base_cmd)):
        cmd.append("--no-native-parser")
    return cmd

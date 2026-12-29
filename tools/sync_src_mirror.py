#!/usr/bin/env python3
"""Synchronize and verify byte-for-byte parity between ``mlog/`` and ``src/``.

Canonical sources live under ``mlog/``. The legacy ``src/`` directory mirrors
``mlog/`` with a small, explicit set of structural mappings:

- ``mlog/__init__.py``  -> ``src/mlog.py``
- ``mlog/__init__.pyi`` -> ``src/mlog.pyi`` and ``mlog.pyi`` (repo root stub)
- ``mlog/<rel>``        -> ``src/<rel>`` for every other tracked ``.py``/``.pyi``
- ``mlog/__main__.py``, ``mlog/py.typed``, ``mlog/mlog.py`` are ``mlog/``-only
- ``src/__init__.py`` is the compatibility shim forwarding ``_SUBMODULES`` and
  ``_DECOMP_SUBMODULES`` to ``mlog.*``

Usage:
    python tools/sync_src_mirror.py --check
    python tools/sync_src_mirror.py --write
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

TRACKED_SUFFIXES = frozenset({".py", ".pyi", ".typed"})
MLOG_ONLY_FILES = frozenset({"__init__.pyi", "__main__.py", "py.typed", "mlog.py"})
DIRECT_SKIP_FROM_COMMON = frozenset(
    {"__init__.py", "__init__.pyi", "__main__.py", "py.typed", "mlog.py"}
)
SRC_SHIM_FILE = "__init__.py"


@dataclass
class MirrorReport:
    """Structured result of checking or synchronizing the ``mlog/`` -> ``src/`` mirror."""

    missing: list[str] = field(default_factory=list)
    drifted: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    shim_issues: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing or self.drifted or self.stale or self.shim_issues)


def _collect_tracked_files(root: Path) -> set[str]:
    if not root.is_dir():
        return set()
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and p.suffix in TRACKED_SUFFIXES
    }


def _discover_expected_submodules(mlog_dir: Path) -> tuple[list[str], list[str]]:
    top_level = sorted(
        p.stem
        for p in mlog_dir.iterdir()
        if not p.name.startswith("__")
        and (p.suffix == ".py" or p.is_dir())
        and p.name != "mlog.py"
    )
    decomp_dir = mlog_dir / "decompiler"
    decomp_mods = (
        sorted(
            p.stem
            for p in decomp_dir.glob("*.py")
            if not p.name.startswith("__")
        )
        if decomp_dir.is_dir()
        else []
    )
    return top_level, decomp_mods


def _parse_shim_tuples(shim_path: Path) -> tuple[list[str] | None, list[str] | None]:
    if not shim_path.is_file():
        return None, None
    tree = ast.parse(shim_path.read_text(encoding="utf-8"), filename=str(shim_path))
    submodules: list[str] | None = None
    decomp_submodules: list[str] | None = None
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        if target.id not in {"_SUBMODULES", "_DECOMP_SUBMODULES"}:
            continue
        if not isinstance(node.value, (ast.Tuple, ast.List)):
            continue
        values: list[str] = []
        valid = True
        for elt in node.value.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                values.append(elt.value)
            else:
                valid = False
                break
        if not valid:
            continue
        if target.id == "_SUBMODULES":
            submodules = values
        else:
            decomp_submodules = values
    return submodules, decomp_submodules


def _format_tuple_assignment(name: str, items: list[str]) -> str:
    body = "\n".join(f'    "{item}",' for item in items)
    return f"{name} = (\n{body}\n)"


def _update_shim_tuples(
    shim_path: Path,
    expected_top: list[str],
    expected_decomp: list[str],
) -> bool:
    original = shim_path.read_text(encoding="utf-8")
    updated = original
    for var_name, items in (
        ("_SUBMODULES", expected_top),
        ("_DECOMP_SUBMODULES", expected_decomp),
    ):
        pattern = re.compile(
            rf"^{re.escape(var_name)}\s*=\s*\(.*?\n\)",
            re.MULTILINE | re.DOTALL,
        )
        replacement = _format_tuple_assignment(var_name, items)
        new_text, count = pattern.subn(replacement, updated, count=1)
        if count != 1:
            raise RuntimeError(
                f"Unable to locate {var_name} tuple assignment in {shim_path}"
            )
        updated = new_text
    if updated != original:
        shim_path.write_text(updated, encoding="utf-8")
        return True
    return False


def _build_copy_pairs(repo_root: Path) -> tuple[list[tuple[Path, Path]], set[str]]:
    mlog_dir = repo_root / "mlog"
    src_dir = repo_root / "src"
    mlog_files = _collect_tracked_files(mlog_dir)

    pairs: list[tuple[Path, Path]] = []
    expected_src_files: set[str] = {SRC_SHIM_FILE}

    if "__init__.py" in mlog_files:
        pairs.append((mlog_dir / "__init__.py", src_dir / "mlog.py"))
        expected_src_files.add("mlog.py")

    if "__init__.pyi" in mlog_files:
        pairs.append((mlog_dir / "__init__.pyi", src_dir / "mlog.pyi"))
        pairs.append((mlog_dir / "__init__.pyi", repo_root / "mlog.pyi"))
        expected_src_files.add("mlog.pyi")

    for rel in sorted(mlog_files):
        if rel in DIRECT_SKIP_FROM_COMMON:
            continue
        pairs.append((mlog_dir / rel, src_dir / rel))
        expected_src_files.add(rel)

    return pairs, expected_src_files


def _prune_empty_dirs(root: Path) -> None:
    if not root.is_dir():
        return
    for directory in sorted(
        (p for p in root.rglob("*") if p.is_dir() and p.name != "__pycache__"),
        key=lambda p: len(p.parts),
        reverse=True,
    ):
        try:
            next(directory.iterdir())
        except StopIteration:
            directory.rmdir()


def check_mirror(repo_root: Path = REPO_ROOT) -> MirrorReport:
    """Verify byte-for-byte mirror parity and shim forwarding without modifying files."""
    report = MirrorReport()
    mlog_dir = repo_root / "mlog"
    src_dir = repo_root / "src"

    if not mlog_dir.is_dir():
        report.missing.append("mlog/ directory is missing")
        return report

    pairs, expected_src_files = _build_copy_pairs(repo_root)
    for src_path, dst_path in pairs:
        rel_src = src_path.relative_to(repo_root).as_posix()
        rel_dst = dst_path.relative_to(repo_root).as_posix()
        if not dst_path.is_file():
            report.missing.append(f"{rel_dst} (from {rel_src})")
        elif src_path.read_bytes() != dst_path.read_bytes():
            report.drifted.append(f"{rel_dst} != {rel_src}")

    actual_src_files = _collect_tracked_files(src_dir)
    for rel in sorted(actual_src_files - expected_src_files):
        report.stale.append(f"src/{rel}")

    shim_path = src_dir / SRC_SHIM_FILE
    if not shim_path.is_file():
        report.shim_issues.append("src/__init__.py is missing")
    else:
        expected_top, expected_decomp = _discover_expected_submodules(mlog_dir)
        actual_top, actual_decomp = _parse_shim_tuples(shim_path)
        if actual_top is None:
            report.shim_issues.append("src/__init__.py missing _SUBMODULES tuple")
        elif set(actual_top) != set(expected_top):
            missing_top = sorted(set(expected_top) - set(actual_top))
            extra_top = sorted(set(actual_top) - set(expected_top))
            report.shim_issues.append(
                f"src/__init__.py _SUBMODULES drift (missing={missing_top}, extra={extra_top})"
            )
        if actual_decomp is None:
            report.shim_issues.append(
                "src/__init__.py missing _DECOMP_SUBMODULES tuple"
            )
        elif set(actual_decomp) != set(expected_decomp):
            missing_dec = sorted(set(expected_decomp) - set(actual_decomp))
            extra_dec = sorted(set(actual_decomp) - set(expected_decomp))
            report.shim_issues.append(
                f"src/__init__.py _DECOMP_SUBMODULES drift (missing={missing_dec}, extra={extra_dec})"
            )

    return report


def sync_mirror(repo_root: Path = REPO_ROOT) -> MirrorReport:
    """Synchronize ``src/`` and ``mlog.pyi`` from canonical ``mlog/`` sources."""
    mlog_dir = repo_root / "mlog"
    src_dir = repo_root / "src"
    actions: list[str] = []

    pairs, expected_src_files = _build_copy_pairs(repo_root)
    for src_path, dst_path in pairs:
        src_bytes = src_path.read_bytes()
        rel_src = src_path.relative_to(repo_root).as_posix()
        rel_dst = dst_path.relative_to(repo_root).as_posix()
        if not dst_path.is_file() or dst_path.read_bytes() != src_bytes:
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            dst_path.write_bytes(src_bytes)
            actions.append(f"SYNC {rel_src} -> {rel_dst}")

    actual_src_files = _collect_tracked_files(src_dir)
    for rel in sorted(actual_src_files - expected_src_files):
        stale_path = src_dir / rel
        stale_path.unlink()
        actions.append(f"DELETE src/{rel}")
    _prune_empty_dirs(src_dir)

    shim_path = src_dir / SRC_SHIM_FILE
    if shim_path.is_file():
        expected_top, expected_decomp = _discover_expected_submodules(mlog_dir)
        actual_top, actual_decomp = _parse_shim_tuples(shim_path)
        if actual_top is None or actual_decomp is None:
            raise RuntimeError(
                "src/__init__.py must define _SUBMODULES and _DECOMP_SUBMODULES tuples"
            )
        if (
            set(actual_top) != set(expected_top)
            or set(actual_decomp) != set(expected_decomp)
        ) and _update_shim_tuples(shim_path, expected_top, expected_decomp):
            actions.append("UPDATE src/__init__.py (_SUBMODULES/_DECOMP_SUBMODULES)")

    report = check_mirror(repo_root)
    report.actions = actions
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify or synchronize the mlog/ -> src/ mirror."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify parity and exit non-zero on drift (default).",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Synchronize src/ and mlog.pyi from mlog/.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (defaults to project root).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print detailed sync actions or file counts.",
    )
    args = parser.parse_args(argv)

    repo_root = args.root.resolve()
    if args.write:
        report = sync_mirror(repo_root)
        if args.verbose or report.actions:
            for action in report.actions:
                print(action)
        if not report.ok:
            _print_issues(report)
            return 1
        print(
            f"Mirror synchronized ({len(report.actions)} change(s)); parity verified."
        )
        return 0

    report = check_mirror(repo_root)
    if report.ok:
        pairs, _ = _build_copy_pairs(repo_root)
        print(f"Mirror parity OK ({len(pairs)} mirrored targets + src/__init__.py shim).")
        return 0

    _print_issues(report)
    print("Run: python tools/sync_src_mirror.py --write", file=sys.stderr)
    return 1


def _print_issues(report: MirrorReport) -> None:
    for item in report.missing:
        print(f"MISSING: {item}", file=sys.stderr)
    for item in report.drifted:
        print(f"DRIFT:   {item}", file=sys.stderr)
    for item in report.stale:
        print(f"STALE:   {item}", file=sys.stderr)
    for item in report.shim_issues:
        print(f"SHIM:    {item}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())

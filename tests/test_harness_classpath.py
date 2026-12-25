"""Regression tests for JVM harness discovery and classpath construction.

Java requires the platform-specific classpath separator (``;`` on Windows,
``:`` elsewhere). Both the validator and the harness build script must use
``os.pathsep`` rather than a hard-coded POSIX colon.

The discovery tests build synthetic Mindustry/Arc checkouts so they do not
depend on the machine's real checkout layout.
"""

import importlib.util
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

from src import mindustry_discovery, mindustry_validator

_TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
_SPEC = importlib.util.spec_from_file_location(
    "mlog_build_harness", _TOOLS_DIR / "build_harness.py"
)
assert _SPEC is not None and _SPEC.loader is not None
build_harness = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build_harness)

_DISCOVERY_ENV_KEYS = (
    "MINDUSTRY_CORE_PATH",
    "ARC_JARS_PATH",
    "MINDUSTRY_HARNESS_BUILD",
    "MINDUSTRY_ASSETS_PATH",
    "MLOG_MINDUSTRY_CONFIG",
)


def _write_file(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_jar(path: Path, entries) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for entry in entries:
            archive.writestr(entry, b"")
    return path


_CORE_CLASS_FILES = tuple(
    "/".join(parts) for parts in mindustry_discovery._CORE_REQUIRED_CLASSES
)
_ARC_CLASS_FILES = tuple(
    "/".join(parts) for parts in mindustry_discovery._ARC_REQUIRED_CLASSES
)
_ARC_EXTENSION_CLASSES = {
    "g3d": ("arc/math/geom/Mat3D.class",),
    "freetype": ("arc/freetype/FreeType.class",),
}
_ARC_EXTENSION_CLASS_FILES = {
    entry
    for entries in _ARC_EXTENSION_CLASSES.values()
    for entry in entries
}
_ARC_CORE_CLASSES = tuple(
    name for name in _ARC_CLASS_FILES if name not in _ARC_EXTENSION_CLASS_FILES
)


def _make_core(checkout: Path, omit=()) -> Path:
    core = checkout / "core" / "build" / "classes" / "java" / "main"
    omitted = set(omit)
    for name in _CORE_CLASS_FILES:
        if name not in omitted:
            _write_file(core.joinpath(*name.split("/")))
    return core


def _make_assets(checkout: Path) -> Path:
    assets = checkout / "core" / "assets"
    _write_file(assets / "logicids.dat", b"\x00\x01")
    return assets


def _make_arc(checkout: Path, omit=()):
    omitted = set(omit)
    modules = {
        "arc-core": _ARC_CORE_CLASSES,
        "g3d": _ARC_EXTENSION_CLASSES["g3d"],
        "freetype": _ARC_EXTENSION_CLASSES["freetype"],
    }
    return [
        _make_jar(
            checkout / "arc-core" / "build" / "libs" / "arc-core-1.0.jar",
            [name for name in modules["arc-core"] if name not in omitted],
        ),
        _make_jar(
            checkout / "extensions" / "g3d" / "build" / "libs" / "g3d-1.0.jar",
            [name for name in modules["g3d"] if name not in omitted],
        ),
        _make_jar(
            checkout / "extensions" / "freetype" / "build" / "libs" / "freetype-1.0.jar",
            [name for name in modules["freetype"] if name not in omitted],
        ),
    ]


def _make_harness(repo: Path) -> Path:
    harness = repo / "build" / "mindustry" / "test" / "MindustryHarness.class"
    _write_file(harness)
    return harness.parents[2]


def _empty_discovery_env(**overrides) -> dict:
    env = {key: "" for key in _DISCOVERY_ENV_KEYS}
    env.update(overrides)
    return env


@contextmanager
def _isolated_discovery(tmp: str):
    """Keep discovery away from the real user/home checkouts during a test."""
    root = Path(tmp)
    repo = root / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    with patch.object(mindustry_discovery.Path, "home", return_value=root), \
         patch.object(mindustry_discovery.Path, "cwd", return_value=repo):
        yield repo


class TestHarnessClasspath(unittest.TestCase):
    """The harness classpath must use the host platform's separator."""

    def test_find_classpath_uses_os_pathsep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            checkout = root / "Mindustry-source"
            core = _make_core(checkout)
            assets = _make_assets(checkout)
            arc_jars = _make_arc(root / "Arc")
            harness = _make_harness(root / "repo")

            env = _empty_discovery_env(
                MINDUSTRY_CORE_PATH=str(core),
                ARC_JARS_PATH=str(root / "Arc"),
                MINDUSTRY_HARNESS_BUILD=str(harness),
                MINDUSTRY_ASSETS_PATH=str(assets),
            )
            # Use a sentinel so the assertion also catches a hard-coded
            # colon when the tests run on POSIX.
            with patch.dict(os.environ, env, clear=False), \
                 patch.object(mindustry_validator.os, "pathsep", "|"):
                classpath = mindustry_validator._find_classpath()

        self.assertIsNotNone(classpath)
        entries = classpath.split("|")
        self.assertEqual(entries[-2:], [str(core), str(harness)])
        self.assertEqual(sorted(entries[:-2]), sorted(str(path) for path in arc_jars))

    def test_build_harness_uses_os_pathsep(self):
        # Keep the temporary output on the repository's drive: build_harness.py
        # prints a relative path, and os.path.relpath cannot cross Windows drives.
        with tempfile.TemporaryDirectory(dir=str(_TOOLS_DIR)) as tmp:
            root = Path(tmp)
            core = _make_core(root / "Mindustry-source")
            arc_jars = _make_arc(root / "Arc")
            output = root / "build"

            env = _empty_discovery_env(
                MINDUSTRY_CORE_PATH=str(core),
                ARC_JARS_PATH=str(root / "Arc"),
            )
            with patch.dict(os.environ, env, clear=False), \
                 patch.object(build_harness.shutil, "which", return_value="javac"), \
                 patch.object(build_harness.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess(
                    args=[], returncode=0
                )
                with patch.object(build_harness.os, "pathsep", "|"):
                    ok = build_harness.build_harness(output_dir=str(output))

        self.assertTrue(ok)
        cmd = run.call_args.args[0]
        classpath = cmd[cmd.index("-cp") + 1]
        entries = classpath.split("|")
        self.assertEqual(entries[-1], str(core))
        self.assertEqual(sorted(entries[:-1]), sorted(str(path) for path in arc_jars))


class TestMindustryDaemonProtocol(unittest.TestCase):
    """The daemon protocol must tolerate CRLF emitted by the Windows JVM."""

    def test_daemon_accepts_crlf_ready_and_result_sentinel(self):
        client = mindustry_validator._MindustryDaemonClient()
        read_fd, write_fd = os.pipe()
        stream = os.fdopen(read_fd, "rb", buffering=0)

        class FakeProcess:
            def __init__(self):
                self.stdin = io.BytesIO()
                self.stdout = stream
                self.stderr = None

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        proc = FakeProcess()

        def write_all():
            try:
                os.write(
                    write_fd,
                    b"READY\r\nRESULT:OK\r\n<<<END_RESULT>>>\r\n",
                )
            finally:
                os.close(write_fd)

        writer = threading.Thread(target=write_all, daemon=True)
        writer.start()

        with patch.object(mindustry_validator, "get_classpath", return_value="cp"), \
             patch.object(mindustry_validator.shutil, "which", return_value="java"), \
             patch.object(
                 mindustry_validator,
                 "_java_command",
                 return_value=["java", "--daemon"],
             ), \
             patch.object(
                 mindustry_validator.subprocess, "Popen", return_value=proc
             ):
            try:
                self.assertTrue(client._ensure_started())
                lines, timed_out = client._read_response(1.0)
            finally:
                client._stop()
                writer.join(timeout=1.0)

        self.assertFalse(timed_out)
        self.assertEqual(lines, ["RESULT:OK"])

    def test_daemon_stop_reaps_after_terminate_timeout(self):
        client = mindustry_validator._MindustryDaemonClient()

        class FakeProcess:
            def __init__(self):
                self.stdin = io.BytesIO()
                self.stdout = None
                self.stderr = None
                self.terminated = False
                self.killed = False
                self.wait_calls = 0

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=None):
                self.wait_calls += 1
                if self.wait_calls == 1:
                    raise subprocess.TimeoutExpired("java", timeout or 1.0)
                return 0

            def kill(self):
                self.killed = True

        proc = FakeProcess()
        client._proc = proc
        client._stop()

        self.assertTrue(proc.terminated)
        self.assertTrue(proc.killed)
        self.assertEqual(proc.wait_calls, 2)

    def test_daemon_cleans_dead_process_before_restart(self):
        client = mindustry_validator._MindustryDaemonClient()
        old_proc = MagicMock()
        old_proc.poll.return_value = 1
        old_proc.stdin = MagicMock()
        old_proc.stdout = MagicMock()
        old_proc.stderr = MagicMock()
        client._proc = old_proc

        read_fd, write_fd = os.pipe()
        stream = os.fdopen(read_fd, "rb", buffering=0)

        class FakeProcess:
            def __init__(self):
                self.stdin = io.BytesIO()
                self.stdout = stream
                self.stderr = None

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        proc = FakeProcess()

        def write_ready():
            try:
                os.write(write_fd, b"READY\n")
            finally:
                os.close(write_fd)

        writer = threading.Thread(target=write_ready, daemon=True)
        writer.start()

        with patch.object(mindustry_validator, "get_classpath", return_value="cp"), \
             patch.object(mindustry_validator.shutil, "which", return_value="java"), \
             patch.object(
                 mindustry_validator,
                 "_java_command",
                 return_value=["java", "--daemon"],
             ), \
             patch.object(
                 mindustry_validator.subprocess, "Popen", return_value=proc
             ):
            try:
                self.assertTrue(client._ensure_started())
            finally:
                client._stop()
                writer.join(timeout=1.0)

        old_proc.stdin.close.assert_called_once()
        old_proc.stdout.close.assert_called_once()
        old_proc.stderr.close.assert_called_once()


class TestMindustryDiscovery(unittest.TestCase):
    """Validated discovery from environment, config, and sibling checkouts."""

    def test_discovers_sibling_checkouts_without_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                arc_jars = _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)

                with patch.dict(os.environ, _empty_discovery_env(), clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(result.core_path, str(core))
            self.assertEqual(result.assets_path, str(assets))
            self.assertEqual(result.harness_build, str(harness))
            self.assertEqual(
                sorted(result.arc_entries), sorted(str(path) for path in arc_jars)
            )

    def test_environment_core_checkout_derives_classes_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(checkout),
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(result.core_path, str(core))
            self.assertEqual(result.assets_path, str(assets))

    def test_config_file_relative_paths_are_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "custom-mindustry"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                arc_jars = _make_arc(Path(tmp) / "custom-arc")
                harness = _make_harness(Path(tmp) / "custom-build")

                config = {
                    "core_path": os.path.relpath(core, repo),
                    "arc_path": os.path.relpath(Path(tmp) / "custom-arc", repo),
                    "harness_build": os.path.relpath(harness, repo),
                    "assets_path": os.path.relpath(assets, repo),
                }
                (repo / ".mindustry.json").write_text(
                    json.dumps(config), encoding="utf-8"
                )

                with patch.dict(os.environ, _empty_discovery_env(), clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(result.core_path, str(core))
            self.assertEqual(result.assets_path, str(assets))
            self.assertEqual(result.harness_build, str(harness))
            self.assertEqual(
                sorted(result.arc_entries), sorted(str(path) for path in arc_jars)
            )

    def test_environment_takes_precedence_over_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                env_checkout = Path(tmp) / "env-mindustry"
                env_core = _make_core(env_checkout)
                config_checkout = Path(tmp) / "config-mindustry"
                config_core = _make_core(config_checkout)
                _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)
                assets = _make_assets(env_checkout)

                (repo / ".mindustry.json").write_text(
                    json.dumps({"core_path": str(config_core)}), encoding="utf-8"
                )
                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(env_core),
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertEqual(result.core_path, str(env_core))

    def test_missing_assets_reports_logicids_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)  # deliberately no assets
                # A different checkout has assets; they must not be mixed in.
                _make_assets(Path(tmp) / "Mindustry")
                _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIn("logicids.dat", result.error)
            self.assertIn(str(checkout / "core" / "assets"), result.error)

    def test_missing_harness_reports_build_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                _make_arc(Path(tmp) / "Arc")

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIn("harness is not built", result.error)
            self.assertIn("tools/build_harness.py", result.error)

    def test_missing_core_reports_core_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                assets = _make_assets(checkout)
                _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIn("Mindustry core classes not found", result.error)

    def test_broken_arc_reports_missing_required_class(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                harness = _make_harness(repo)
                broken_arc = Path(tmp) / "broken-arc"
                _make_arc(
                    broken_arc,
                    omit=(
                        "arc/math/geom/Mat3D.class",
                        "arc/freetype/FreeType.class",
                    ),
                )

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(broken_arc),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIn("Mat3D", result.error)
            self.assertIn("FreeType", result.error)

    def test_incomplete_core_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(
                    checkout, omit=("mindustry/logic/LExecutor.class",)
                )
                assets = _make_assets(checkout)
                _make_arc(Path(tmp) / "Arc")
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(Path(tmp) / "Arc"),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIsNone(result.core_path)
            self.assertIn("LExecutor.class", result.error)
            self.assertIn(str(core), result.error)

    def test_incomplete_arc_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                arc = Path(tmp) / "Arc"
                _make_arc(arc, omit=("arc/mock/MockFiles.class",))
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(arc),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertEqual(result.arc_entries, ())
            self.assertIn("arc/mock/MockFiles.class", result.error)
            self.assertIn(str(arc), result.error)

    def test_arc_checkout_combines_jars_and_class_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                arc = Path(tmp) / "Arc"
                core_jar = _make_jar(
                    arc / "arc-core" / "build" / "libs" / "arc-core-1.0.jar",
                    _ARC_CORE_CLASSES,
                )
                g3d_dir = (
                    arc / "extensions" / "g3d" / "build" / "classes" / "java" / "main"
                )
                freetype_dir = (
                    arc
                    / "extensions"
                    / "freetype"
                    / "build"
                    / "classes"
                    / "java"
                    / "main"
                )
                _write_file(
                    g3d_dir.joinpath(*_ARC_EXTENSION_CLASSES["g3d"][0].split("/"))
                )
                _write_file(
                    freetype_dir.joinpath(
                        *_ARC_EXTENSION_CLASSES["freetype"][0].split("/")
                    )
                )
                harness = _make_harness(repo)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(arc),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(
                sorted(result.arc_entries),
                sorted((str(core_jar), str(g3d_dir), str(freetype_dir))),
            )

    def test_invalid_explicit_paths_do_not_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp, _isolated_discovery(tmp) as repo:
            checkout = Path(tmp) / "Mindustry-source"
            core = _make_core(checkout)
            assets = _make_assets(checkout)
            arc = Path(tmp) / "Arc"
            _make_arc(arc)
            harness = _make_harness(repo)
            bad = Path(tmp) / "bad"
            bad.mkdir()
            base_env = {
                "MINDUSTRY_CORE_PATH": str(core),
                "ARC_JARS_PATH": str(arc),
                "MINDUSTRY_HARNESS_BUILD": str(harness),
                "MINDUSTRY_ASSETS_PATH": str(assets),
            }

            for key, attr in (
                ("MINDUSTRY_CORE_PATH", "core_path"),
                ("ARC_JARS_PATH", "arc_entries"),
                ("MINDUSTRY_HARNESS_BUILD", "harness_build"),
                ("MINDUSTRY_ASSETS_PATH", "assets_path"),
            ):
                env = _empty_discovery_env(**base_env)
                env[key] = str(bad)
                with self.subTest(key=key):
                    with patch.dict(os.environ, env, clear=False):
                        result = mindustry_discovery.discover(repo)
                    self.assertFalse(result.available, result.error)
                    self.assertIn(key, result.error)
                    self.assertIn(str(bad), result.error)
                    self.assertFalse(getattr(result, attr), result.error)

    def test_invalid_configured_paths_do_not_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp, _isolated_discovery(tmp) as repo:
            checkout = Path(tmp) / "Mindustry-source"
            _make_core(checkout)
            _make_assets(checkout)
            _make_arc(Path(tmp) / "Arc")
            _make_harness(repo)
            bad = Path(tmp) / "bad"
            bad.mkdir()

            for key, attr in (
                ("core_path", "core_path"),
                ("arc_path", "arc_entries"),
                ("harness_build", "harness_build"),
                ("assets_path", "assets_path"),
            ):
                (repo / ".mindustry.json").write_text(
                    json.dumps({key: str(bad)}), encoding="utf-8"
                )
                with self.subTest(key=key):
                    with patch.dict(
                        os.environ, _empty_discovery_env(), clear=False
                    ):
                        result = mindustry_discovery.discover(repo)
                    self.assertFalse(result.available, result.error)
                    self.assertIn(key, result.error)
                    self.assertIn(str(bad), result.error)
                    self.assertFalse(getattr(result, attr), result.error)

    def test_missing_explicit_config_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                arc = Path(tmp) / "Arc"
                _make_arc(arc)
                harness = _make_harness(repo)
                missing = Path(tmp) / "missing.json"

                env = _empty_discovery_env(
                    MLOG_MINDUSTRY_CONFIG=str(missing),
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(arc),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertIn("MLOG_MINDUSTRY_CONFIG", result.error)
            self.assertIn(str(missing), result.error)

    def test_gradle_cache_combines_required_arc_jars(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                harness = _make_harness(repo)

                cache = (
                    Path(tmp)
                    / ".gradle"
                    / "caches"
                    / "modules-2"
                    / "files-2.1"
                    / "com.github.Anuken.Arc"
                )
                cache_jars = [
                    _make_jar(
                        cache / "arc-core" / "1.0" / "abc" / "arc-core-1.0.jar",
                        _ARC_CORE_CLASSES,
                    ),
                    _make_jar(
                        cache / "g3d" / "1.0" / "def" / "g3d-1.0.jar",
                        _ARC_EXTENSION_CLASSES["g3d"],
                    ),
                    _make_jar(
                        cache / "freetype" / "1.0" / "ghi" / "freetype-1.0.jar",
                        _ARC_EXTENSION_CLASSES["freetype"],
                    ),
                ]

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(
                sorted(result.arc_entries), sorted(str(path) for path in cache_jars)
            )

    def test_arc_jars_path_accepts_gradle_cache_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                harness = _make_harness(repo)

                cache = (
                    Path(tmp)
                    / "isolated-gradle-home"
                    / "caches"
                    / "modules-2"
                    / "files-2.1"
                    / "com.github.Anuken.Arc"
                )
                cache_jars = [
                    _make_jar(
                        cache / "arc-core" / "2f367c8906" / "abc" / "arc-core-2f367c8906.jar",
                        _ARC_CORE_CLASSES,
                    ),
                    _make_jar(
                        cache / "g3d" / "2f367c8906" / "def" / "g3d-2f367c8906.jar",
                        _ARC_EXTENSION_CLASSES["g3d"],
                    ),
                    _make_jar(
                        cache / "freetype" / "2f367c8906" / "ghi" / "freetype-2f367c8906.jar",
                        _ARC_EXTENSION_CLASSES["freetype"],
                    ),
                ]
                # Non-runtime JARs in cache layout must still be ignored.
                _make_jar(
                    cache / "arc-core" / "2f367c8906" / "src" / "arc-core-2f367c8906-sources.jar",
                    (),
                )

                self.assertFalse(mindustry_discovery._looks_like_arc_checkout(cache))

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(cache),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(
                sorted(result.arc_entries), sorted(str(path) for path in cache_jars)
            )

    def test_arc_jars_path_incomplete_gradle_cache_fails_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                harness = _make_harness(repo)
                _make_arc(Path(tmp) / "Arc")

                incomplete_cache = Path(tmp) / "com.github.Anuken.Arc"
                _make_jar(
                    incomplete_cache / "arc-core" / "1.0" / "abc" / "arc-core-1.0.jar",
                    _ARC_CORE_CLASSES,
                )

                self.assertFalse(
                    mindustry_discovery._looks_like_arc_checkout(incomplete_cache)
                )

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=str(incomplete_cache),
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertFalse(result.available)
            self.assertEqual(result.arc_entries, ())
            self.assertIn("ARC_JARS_PATH", result.error)
            self.assertIn("FreeType.class", result.error)

    def test_looks_like_arc_checkout_distinguishes_source_markers_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            gradle_cache = root / "com.github.Anuken.Arc"
            _make_jar(
                gradle_cache / "arc-core" / "7445105cd2" / "sha1" / "arc-core-7445105cd2.jar",
                _ARC_CORE_CLASSES,
            )
            self.assertFalse(mindustry_discovery._looks_like_arc_checkout(gradle_cache))

            settings_groovy = root / "arc-settings-groovy"
            _write_file(settings_groovy / "settings.gradle", b"")
            self.assertTrue(mindustry_discovery._looks_like_arc_checkout(settings_groovy))

            settings_kts = root / "arc-settings-kts"
            _write_file(settings_kts / "settings.gradle.kts", b"")
            self.assertTrue(mindustry_discovery._looks_like_arc_checkout(settings_kts))

            arc_src = root / "arc-with-src"
            (arc_src / "arc-core" / "src").mkdir(parents=True)
            # Stray non-build/libs JAR inside a genuine source checkout must be ignored.
            _make_jar(arc_src / "arc-core" / "libs" / "stray.jar", _ARC_CORE_CLASSES)
            self.assertTrue(mindustry_discovery._looks_like_arc_checkout(arc_src))
            self.assertEqual(mindustry_discovery._arc_entries_from_root(arc_src), [])

            arc_build = root / "arc-with-build"
            (arc_build / "arc-core" / "build").mkdir(parents=True)
            self.assertTrue(mindustry_discovery._looks_like_arc_checkout(arc_build))

            arc_module_gradle = root / "arc-with-module-gradle"
            _write_file(arc_module_gradle / "arc-core" / "build.gradle", b"")
            self.assertTrue(
                mindustry_discovery._looks_like_arc_checkout(arc_module_gradle)
            )

            arc_module_kts = root / "arc-with-module-kts"
            _write_file(arc_module_kts / "arc-core" / "build.gradle.kts", b"")
            self.assertTrue(mindustry_discovery._looks_like_arc_checkout(arc_module_kts))

    def test_arc_jars_path_explicit_jar_list_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolated_discovery(tmp) as repo:
                checkout = Path(tmp) / "Mindustry-source"
                core = _make_core(checkout)
                assets = _make_assets(checkout)
                harness = _make_harness(repo)

                cache = Path(tmp) / "com.github.Anuken.Arc"
                cache_jars = [
                    _make_jar(
                        cache / "arc-core" / "1.0" / "abc" / "arc-core-1.0.jar",
                        _ARC_CORE_CLASSES,
                    ),
                    _make_jar(
                        cache / "g3d" / "1.0" / "def" / "g3d-1.0.jar",
                        _ARC_EXTENSION_CLASSES["g3d"],
                    ),
                    _make_jar(
                        cache / "freetype" / "1.0" / "ghi" / "freetype-1.0.jar",
                        _ARC_EXTENSION_CLASSES["freetype"],
                    ),
                ]
                explicit_list = os.pathsep.join(str(jar) for jar in cache_jars)

                env = _empty_discovery_env(
                    MINDUSTRY_CORE_PATH=str(core),
                    ARC_JARS_PATH=explicit_list,
                    MINDUSTRY_HARNESS_BUILD=str(harness),
                    MINDUSTRY_ASSETS_PATH=str(assets),
                )
                with patch.dict(os.environ, env, clear=False):
                    result = mindustry_discovery.discover(repo)

            self.assertTrue(result.available, result.error)
            self.assertEqual(
                sorted(result.arc_entries), sorted(str(path) for path in cache_jars)
            )

    def test_java_command_injects_discovered_assets(self):
        discovery = mindustry_discovery.MindustryDiscovery(
            core_path="core",
            arc_entries=("arc.jar",),
            harness_build="harness",
            assets_path=os.path.join("assets", "core"),
            error=None,
        )
        with patch.object(mindustry_validator, "_get_discovery", return_value=discovery):
            command = mindustry_validator._java_command("java", "classpath", "--daemon")

        self.assertEqual(
            command,
            [
                "java",
                f"-Dmindustry.assets={os.path.join('assets', 'core')}",
                "-cp",
                "classpath",
                "mindustry.test.MindustryHarness",
                "--daemon",
            ],
        )

    def test_unavailable_reason_is_specific(self):
        with patch.object(mindustry_validator.shutil, "which", return_value=None):
            reason = mindustry_validator.get_mindustry_unavailable_reason()
        self.assertIn("Java runtime not found", reason)

    def test_build_harness_missing_runtime_and_compile_failure_scenarios(self):
        """build_harness and test_harness fail cleanly with diagnostics on missing tools/deps."""
        err_buf = io.StringIO()
        with (
            patch.object(build_harness.shutil, "which", return_value=None),
            patch.object(build_harness.sys, "stderr", err_buf),
        ):
            self.assertFalse(build_harness.build_harness(output_dir="build"))
        self.assertIn("javac", err_buf.getvalue())

        err_buf = io.StringIO()
        with (
            patch.object(build_harness.shutil, "which", return_value="javac"),
            patch.object(
                build_harness, "find_mindustry_core", return_value=(None, "core missing")
            ),
            patch.object(build_harness.sys, "stderr", err_buf),
        ):
            self.assertFalse(build_harness.build_harness(output_dir="build"))
        self.assertIn("core missing", err_buf.getvalue())

        err_buf = io.StringIO()
        with (
            patch.object(build_harness.shutil, "which", return_value="javac"),
            patch.object(
                build_harness, "find_mindustry_core", return_value=("/fake/core", None)
            ),
            patch.object(
                build_harness, "find_arc_entries", return_value=((), "arc missing")
            ),
            patch.object(build_harness.sys, "stderr", err_buf),
        ):
            self.assertFalse(build_harness.build_harness(output_dir="build"))
        self.assertIn("arc missing", err_buf.getvalue())

        with tempfile.TemporaryDirectory(dir=str(_TOOLS_DIR)) as tmp:
            err_buf = io.StringIO()
            with (
                patch.object(build_harness.shutil, "which", return_value="javac"),
                patch.object(
                    build_harness, "find_mindustry_core", return_value=("/fake/core", None)
                ),
                patch.object(
                    build_harness,
                    "find_arc_entries",
                    return_value=(("/fake/arc.jar",), None),
                ),
                patch.object(
                    build_harness.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(args=[], returncode=2),
                ),
                patch.object(build_harness.sys, "stderr", err_buf),
            ):
                self.assertFalse(build_harness.build_harness(output_dir=tmp))
            self.assertIn("exit code 2", err_buf.getvalue())

        err_buf = io.StringIO()
        with (
            patch.object(
                mindustry_validator,
                "get_mindustry_unavailable_reason",
                return_value="Java runtime not found",
            ),
            patch.object(build_harness.sys, "stderr", err_buf),
        ):
            self.assertFalse(build_harness.test_harness(output_dir="build"))
        self.assertIn("Java runtime not found", err_buf.getvalue())

    def test_run_and_validate_fail_cleanly_when_runtime_unavailable(self):
        """run_with_mindustry and validate_with_mindustry return structured failures when Java is absent."""
        with patch.object(mindustry_validator.shutil, "which", return_value=None):
            ok, msg, count = mindustry_validator.validate_with_mindustry("set x 1\n")
            self.assertFalse(ok)
            self.assertIn("Java runtime not found", msg)
            self.assertEqual(count, -1)

            res = mindustry_validator.run_with_mindustry("set x 1\n")
            self.assertFalse(res.success)
            self.assertIn("Java runtime not found", res.message)


if __name__ == "__main__":
    unittest.main()

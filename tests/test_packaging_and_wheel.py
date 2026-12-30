"""End-to-end packaging and distribution tests for mlog-py.

Verifies:
1. Clean wheel build containing PEP 561 marker (py.typed) and typing stubs (*.pyi).
2. Elimination of the internal 'src' namespace from distribution wheel.
3. Clean virtualenv installation and execution of CLI entrypoints ('mlog', 'mlog-py').
4. Full runtime API imports ('from mlog import ...', 'from mlog.decompiler import ...').
5. Resilience against local 'src/' directory name shadowing collisions.
"""

import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

import mlog
import src

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _host_has_build_backend() -> bool:
    """Return True if the host interpreter can run `python -m build --no-isolation`."""
    if importlib.util.find_spec("setuptools") is None:
        return False
    if importlib.util.find_spec("setuptools.build_meta") is None:
        return False
    try:
        version_str = importlib.metadata.version("setuptools")
        parts = tuple(int(p) for p in version_str.split(".")[:2])
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return False
    if parts < (61, 0):
        return False
    return parts >= (70, 1) or importlib.util.find_spec("wheel") is not None


class TestPackagingAndWheel(unittest.TestCase):
    """Verifies that mlog-py packages cleanly without polluting global namespaces."""

    @classmethod
    def setUpClass(cls):
        """Build both wheel and sdist once and install each in an isolated virtualenv."""
        cls.temp_dir = tempfile.mkdtemp(prefix="mlog_pkg_test_")
        cls.dist_dir = os.path.join(cls.temp_dir, "dist")
        cls.venv_dir = os.path.join(cls.temp_dir, "venv_wheel")
        cls.sdist_venv_dir = os.path.join(cls.temp_dir, "venv_sdist")
        os.makedirs(cls.dist_dir, exist_ok=True)

        # Use --no-isolation only when the host interpreter provides setuptools>=61.0
        # (enabling offline builds); otherwise let `build` provision an isolated env
        # (required on Python 3.12+ where setuptools is not bundled by default).
        isolation_args = ["--no-isolation"] if _host_has_build_backend() else []

        proc = subprocess.run(
            [sys.executable, "-m", "build", *isolation_args, "--outdir", cls.dist_dir, REPO_ROOT],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Distribution build failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

        wheels = [f for f in os.listdir(cls.dist_dir) if f.endswith(".whl")]
        sdists = [f for f in os.listdir(cls.dist_dir) if f.endswith(".tar.gz")]
        if not wheels or not sdists:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Expected both .whl and .tar.gz artifacts; found wheels={wheels}, sdists={sdists}")

        cls.wheel_path = os.path.join(cls.dist_dir, wheels[0])
        cls.sdist_path = os.path.join(cls.dist_dir, sdists[0])

        # Create clean virtualenvs for wheel and sdist independently
        subprocess.run(
            [sys.executable, "-m", "venv", cls.venv_dir],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [sys.executable, "-m", "venv", cls.sdist_venv_dir],
            check=True,
            capture_output=True,
        )

        # Locate venv python and pip binaries
        if sys.platform == "win32":
            cls.venv_python = os.path.join(cls.venv_dir, "Scripts", "python.exe")
            cls.venv_pip = os.path.join(cls.venv_dir, "Scripts", "pip.exe")
            cls.venv_scripts_dir = os.path.join(cls.venv_dir, "Scripts")
            cls.sdist_venv_python = os.path.join(cls.sdist_venv_dir, "Scripts", "python.exe")
            cls.sdist_venv_pip = os.path.join(cls.sdist_venv_dir, "Scripts", "pip.exe")
            cls.sdist_venv_scripts_dir = os.path.join(cls.sdist_venv_dir, "Scripts")
        else:
            cls.venv_python = os.path.join(cls.venv_dir, "bin", "python")
            cls.venv_pip = os.path.join(cls.venv_dir, "bin", "pip")
            cls.venv_scripts_dir = os.path.join(cls.venv_dir, "bin")
            cls.sdist_venv_python = os.path.join(cls.sdist_venv_dir, "bin", "python")
            cls.sdist_venv_pip = os.path.join(cls.sdist_venv_dir, "bin", "pip")
            cls.sdist_venv_scripts_dir = os.path.join(cls.sdist_venv_dir, "bin")

        # Install wheel into clean virtualenv
        install_proc = subprocess.run(
            [cls.venv_pip, "install", "--no-deps", cls.wheel_path],
            capture_output=True,
            text=True,
            check=False,
        )
        if install_proc.returncode != 0:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Wheel pip install failed:\n{install_proc.stderr}")

        # Build a wheel from the extracted sdist (offline-friendly when host backend
        # is available; isolated build otherwise) and install into independent sdist venv.
        sdist_extract_dir = os.path.join(cls.temp_dir, "sdist_src")
        sdist_wheel_dir = os.path.join(cls.temp_dir, "sdist_wheel")
        os.makedirs(sdist_extract_dir, exist_ok=True)
        os.makedirs(sdist_wheel_dir, exist_ok=True)
        with tarfile.open(cls.sdist_path, "r:gz") as tf:
            tf.extractall(sdist_extract_dir, filter="data")
        extracted_roots = [
            os.path.join(sdist_extract_dir, name)
            for name in os.listdir(sdist_extract_dir)
            if os.path.isdir(os.path.join(sdist_extract_dir, name))
        ]
        if len(extracted_roots) != 1:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Unexpected sdist root layout: {extracted_roots}")
        sdist_build_proc = subprocess.run(
            [sys.executable, "-m", "build", "--wheel", *isolation_args, "--outdir", sdist_wheel_dir, extracted_roots[0]],
            capture_output=True,
            text=True,
            check=False,
        )
        if sdist_build_proc.returncode != 0:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Wheel-from-sdist build failed:\nSTDOUT:\n{sdist_build_proc.stdout}\nSTDERR:\n{sdist_build_proc.stderr}")
        rebuilt_wheels = [f for f in os.listdir(sdist_wheel_dir) if f.endswith(".whl")]
        if not rebuilt_wheels:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError("No wheel produced when building from sdist")
        sdist_install_proc = subprocess.run(
            [cls.sdist_venv_pip, "install", "--no-deps", os.path.join(sdist_wheel_dir, rebuilt_wheels[0])],
            capture_output=True,
            text=True,
            check=False,
        )
        if sdist_install_proc.returncode != 0:
            shutil.rmtree(cls.temp_dir, ignore_errors=True)
            raise RuntimeError(f"Sdist pip install failed:\n{sdist_install_proc.stderr}")

    @classmethod
    def tearDownClass(cls):
        """Clean up temporary test virtualenv and wheel artifacts."""
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_wheel_contents_and_pep561_assets(self):
        """Wheel must contain PEP 561 py.typed, typing stubs, and no 'src/' prefix."""
        with zipfile.ZipFile(self.wheel_path, "r") as zf:
            namelist = zf.namelist()

        # 1. Must contain proper package files
        self.assertIn("mlog/__init__.py", namelist)
        self.assertIn("mlog/__main__.py", namelist)

        # 2. Must contain PEP 561 marker and canonical typing stubs (no duplicate)
        self.assertIn("mlog/py.typed", namelist)
        self.assertIn("mlog/__init__.pyi", namelist)
        self.assertIn("mlog/arrays.pyi", namelist)
        self.assertIn("mlog/mlog_registry.pyi", namelist)
        self.assertIn("mlog/beta/__init__.pyi", namelist)
        self.assertIn("mlog/decompiler/__init__.pyi", namelist)
        self.assertNotIn("mlog/mlog.pyi", namelist)

        # 3. Must NOT contain top-level 'src/' directory
        src_files = [f for f in namelist if f.startswith("src/")]
        self.assertEqual(
            src_files,
            [],
            f"Wheel should not package internal 'src/' directory into site-packages: {src_files}",
        )

        # 4. Must NOT package root compiler.py or mlog.py as loose modules
        self.assertNotIn("compiler.py", namelist)
        self.assertNotIn("mlog.py", namelist)

    def test_sdist_contents_hygiene(self):
        """Sdist must ship zero src/ paths while including mlog/, stubs, py.typed, and CHANGELOG.md."""
        with tarfile.open(self.sdist_path, "r:gz") as tf:
            members = [m.name.split("/", 1)[1] for m in tf.getmembers() if "/" in m.name]

        src_entries = [m for m in members if m == "src" or m.startswith("src/")]
        self.assertEqual(
            src_entries,
            [],
            f"Sdist must not include internal 'src/' files: {src_entries}",
        )

        for required in (
            "mlog/__init__.py",
            "mlog/__main__.py",
            "mlog/py.typed",
            "mlog/__init__.pyi",
            "mlog/arrays.pyi",
            "mlog/mlog_registry.pyi",
            "mlog/content/__init__.pyi",
            "mlog/beta/__init__.pyi",
            "mlog/decompiler/__init__.pyi",
            "mlog.pyi",
            "CHANGELOG.md",
            "LICENSE",
            "README.md",
            "pyproject.toml",
        ):
            self.assertIn(required, members, f"Sdist missing expected file: {required}")

    def test_sdist_clean_venv_smoke_and_isolation(self):
        """Sdist-built installation must match wheel runtime API, CLI entrypoints, and src isolation."""
        mlog_cmd = os.path.join(self.sdist_venv_scripts_dir, "mlog")
        mlog_py_cmd = os.path.join(self.sdist_venv_scripts_dir, "mlog-py")

        with tempfile.TemporaryDirectory(prefix="sdist_smoke_") as empty_dir:
            for cmd in (
                [self.sdist_venv_python, "-m", "mlog", "--version"],
                [mlog_cmd, "--version"],
                [mlog_py_cmd, "--version"],
            ):
                proc = subprocess.run(cmd, cwd=empty_dir, capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn(mlog.__version__, proc.stdout + proc.stderr)

            smoke_code = (
                "import importlib.metadata, importlib.util\n"
                "import mlog\n"
                "from mlog import Vars, compile_py, decompile, decompile_with_source_map\n"
                "assert importlib.util.find_spec('src') is None, 'src leaked into sdist install'\n"
                "assert mlog.__version__ == importlib.metadata.version('mlog-py')\n"
                "assert Vars.tick is not None\n"
                "res = compile_py('x = 1 + 2\\nprint(x)\\n')\n"
                "assert 'set x 3' in res.mlog\n"
                "py_back = decompile(res.mlog)\n"
                "_, smap = decompile_with_source_map(res.mlog)\n"
                "assert py_back.strip() and smap.version == '1.0'\n"
                "print('SDIST_SMOKE_OK')\n"
            )
            proc = subprocess.run(
                [self.sdist_venv_python, "-c", smoke_code],
                cwd=empty_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"Sdist smoke test failed:\n{proc.stderr}")
            self.assertIn("SDIST_SMOKE_OK", proc.stdout)

    def test_version_consistency_across_pyproject_runtime_and_distributions(self):
        """pyproject.toml, mlog.__version__, src.__version__, wheel, and sdist metadata must agree."""
        pyproject = tomllib.loads((Path(REPO_ROOT) / "pyproject.toml").read_text(encoding="utf-8"))
        expected = pyproject["project"]["version"]
        self.assertEqual(mlog.__version__, expected)
        self.assertEqual(src.__version__, expected)
        self.assertIn(f"mlog_py-{expected}-", os.path.basename(self.wheel_path))
        self.assertEqual(os.path.basename(self.sdist_path), f"mlog_py-{expected}.tar.gz")

        with zipfile.ZipFile(self.wheel_path, "r") as zf:
            meta_name = next(n for n in zf.namelist() if n.endswith(".dist-info/METADATA"))
            meta_text = zf.read(meta_name).decode("utf-8")
        self.assertIn(f"Version: {expected}\n", meta_text)

        with tarfile.open(self.sdist_path, "r:gz") as tf:
            pkg_info_name = f"mlog_py-{expected}/PKG-INFO"
            pkg_info_member = tf.extractfile(pkg_info_name)
            self.assertIsNotNone(pkg_info_member)
            assert pkg_info_member is not None
            pkg_info_text = pkg_info_member.read().decode("utf-8")
        self.assertIn(f"Version: {expected}\n", pkg_info_text)

    def test_clean_site_packages_has_no_src_directory(self):
        """Site-packages must not contain any 'src' folder after installation."""
        check_code = (
            "import sys, os\n"
            "site_packages = [p for p in sys.path if 'site-packages' in p][0]\n"
            "src_path = os.path.join(site_packages, 'src')\n"
            "print('EXISTS' if os.path.exists(src_path) else 'CLEAN')\n"
        )
        proc = subprocess.run(
            [self.venv_python, "-c", check_code],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "CLEAN")

    def test_outside_project_cannot_import_internal_src(self):
        """In an outside project, 'import src' fails because 'src' is never installed."""
        with tempfile.TemporaryDirectory(prefix="empty_project_") as proj_dir:
            test_script = (
                "import sys\n"
                "try:\n"
                "    import src\n"
                "    print('UNEXPECTED_SRC_FOUND')\n"
                "except ModuleNotFoundError:\n"
                "    print('SRC_NOT_FOUND_AS_EXPECTED')\n"
            )
            proc = subprocess.run(
                [self.venv_python, "-c", test_script],
                cwd=proj_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertIn("SRC_NOT_FOUND_AS_EXPECTED", proc.stdout)

    def test_clean_venv_public_api_imports(self):
        """Verify official public APIs import cleanly from installed wheel."""
        check_code = (
            "import mlog\n"
            "from mlog import compile_py, decompile, decompile_with_source_map, sensor, control, wait\n"
            "from mlog.compiler import Compiler\n"
            "from mlog.decompiler import decompile as decomp_direct\n"
            "# Run basic compilation and decompilation\n"
            "comp_res = compile_py('x = 10\\n')\n"
            "assert 'set x 10' in comp_res.mlog\n"
            "decomp_code = decompile('set y 20\\n')\n"
            "assert 'y = 20' in decomp_code\n"
        )
        proc = subprocess.run(
            [self.venv_python, "-c", check_code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Public API test failed:\n{proc.stderr}")

    def test_clean_venv_cli_entrypoints(self):
        """Both 'mlog' and 'mlog-py' executable scripts and 'python -m mlog' must work."""
        mlog_cmd = os.path.join(self.venv_scripts_dir, "mlog")
        mlog_py_cmd = os.path.join(self.venv_scripts_dir, "mlog-py")

        # 1. python -m mlog --version
        proc_mod = subprocess.run(
            [self.venv_python, "-m", "mlog", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_mod.returncode, 0)
        self.assertIn(mlog.__version__, proc_mod.stdout + proc_mod.stderr)

        # 2. mlog-py --help
        proc_py = subprocess.run(
            [mlog_py_cmd, "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_py.returncode, 0)
        self.assertIn("usage:", proc_py.stdout)

        # 3. mlog alias --help
        proc_alias = subprocess.run(
            [mlog_cmd, "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_alias.returncode, 0)
        self.assertIn("usage:", proc_alias.stdout)

    def test_shadowing_resilience_in_user_project_with_src(self):
        """A user repo with a local 'src/' folder must never break mlog imports or decompiler."""
        with tempfile.TemporaryDirectory(prefix="user_project_") as proj_dir:
            user_src = os.path.join(proj_dir, "src")
            os.makedirs(user_src)
            with open(os.path.join(user_src, "__init__.py"), "w") as f:
                f.write("# User own project source code\n")
            with open(os.path.join(user_src, "main.py"), "w") as f:
                f.write("print('user project')\n")

            test_script = (
                "import sys\n"
                "# In user project with local src/\n"
                "from mlog import compile_py, decompile\n"
                "res = compile_py('x = 42\\n')\n"
                "assert 'set x 42' in res.mlog\n"
                "py_out = decompile('set a 100\\n')\n"
                "assert 'a = 100' in py_out\n"
                "print('SHADOWING_TEST_PASS')\n"
            )

            proc = subprocess.run(
                [self.venv_python, "-c", test_script],
                cwd=proj_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Failed inside user project with local src/:\n{proc.stderr}",
            )
            self.assertIn("SHADOWING_TEST_PASS", proc.stdout)

    def test_pyright_clean_wheel_typing_verification(self):
        """Verify installed wheel typing stubs using Pyright if available."""
        # Find pyright binary or node runner
        pyright_cmd = None
        cli = shutil.which("pyright")
        if cli:
            pyright_cmd = [cli]
        else:
            node = shutil.which("node")
            if node:
                npm_npx = os.path.expanduser("~/.npm/_npx")
                if os.path.isdir(npm_npx):
                    for root, dirs, files in os.walk(npm_npx):
                        if "index.js" in files and os.path.basename(root) == "pyright":
                            pyright_cmd = [node, os.path.join(root, "index.js")]
                            break

        if not pyright_cmd:
            self.skipTest("Pyright type checker is not installed in the environment.")

        with tempfile.TemporaryDirectory(prefix="pyright_run_") as run_dir:
            test_file = os.path.join(run_dir, "type_test.py")
            with open(test_file, "w", encoding="utf-8") as f:
                f.write(
                    "from typing import Any, Tuple\n"
                    "import mlog\n"
                    "from mlog.errors import CompileError, SourceLocation\n"
                    "from mlog import (\n"
                    "    compile_py,\n"
                    "    decompile,\n"
                    "    decompile_with_source_map,\n"
                    "    CompileResult,\n"
                    "    null,\n"
                    "    Vars,\n"
                    "    draw,\n"
                    "    control,\n"
                    "    ucontrol,\n"
                    "    ulocate,\n"
                    "    op,\n"
                    "    read,\n"
                    "    write,\n"
                    "    sensor,\n"
                    "    wait,\n"
                    "    stop,\n"
                    "    end,\n"
                    "    packcolor,\n"
                    "    unpackcolor,\n"
                    "    Array,\n"
                    "    Items,\n"
                    "    Liquids,\n"
                    "    Units,\n"
                    "    SensorProperty,\n"
                    "    ControlProperty,\n"
                    "    UnitControl,\n"
                    "    DrawType,\n"
                    "    LogicOp,\n"
                    "    Condition,\n"
                    "    RadarTarget,\n"
                    "    RadarSort,\n"
                    "    LookupType,\n"
                    "    Align,\n"
                    "    IntEnum,\n"
                    ")\n"
                    "\n"
                    "# 1. Compile API\n"
                    "res: CompileResult = compile_py('x = 10', filename='test.py', validate=True, allow_functions=True)\n"
                    "mlog_code: str = res.mlog\n"
                    "\n"
                    "# 2. Decompile API with overload resolution\n"
                    "py_code: str = decompile(mlog_code, filename='test.mlog', debug=False)\n"
                    "source_map_res: Tuple[str, Any] = decompile_with_source_map(mlog_code)\n"
                    "tuple_res: Tuple[str, Any] = decompile(mlog_code, return_source_map=True)\n"
                    "\n"
                    "# 3. Enum re-exports and sub-classing\n"
                    "class CustomEnum(IntEnum):\n"
                    "    ALPHA = 1\n"
                    "    BETA = 2\n"
                    "\n"
                    "item_coal: Items = Items.COAL\n"
                    "prop_hp: SensorProperty = SensorProperty.HEALTH\n"
                    "\n"
                    "# 4. Typed intrinsics\n"
                    "r_val: Any = read('cell1', 0)\n"
                    "write(r_val, 'cell1', 0)\n"
                    "wait(0.5)\n"
                    "stop()\n"
                    "end()\n"
                    "\n"
                    "# 5. Array API\n"
                    "arr: Array = Array('cell1', size=64, dtype=int)\n"
                    "first_item: Any = arr[0]\n"
                    "arr[1] = 42\n"
                    "count: int = len(arr)\n"
                    "\n"
                    "# 6. Null and Vars\n"
                    "null_val: Any = null\n"
                    "var_this: Any = Vars.this\n"
                    "\n"
                    "# 7. Errors\n"
                    "err: CompileError = CompileError('test error', SourceLocation('test.py', 1, 1))\n"
                )

            config_file = os.path.join(run_dir, "pyrightconfig.json")
            venv_parent = os.path.dirname(self.venv_dir)
            venv_name = os.path.basename(self.venv_dir)
            with open(config_file, "w", encoding="utf-8") as f:
                f.write(
                    f'{{\n'
                    f'  "include": ["type_test.py"],\n'
                    f'  "venvPath": "{venv_parent}",\n'
                    f'  "venv": "{venv_name}",\n'
                    f'  "pythonVersion": "3.11"\n'
                    f'}}\n'
                )

            proc = subprocess.run(
                pyright_cmd + ["--project", run_dir],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Pyright typing verification failed on clean wheel installation:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )


if __name__ == "__main__":
    unittest.main()

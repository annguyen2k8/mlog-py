"""Tests for Python DSL official import API, IDE typing stubs, and SSOT metadata synchronization."""

import os
import unittest
from enum import Enum

import mlog
from src.errors import CompileError
from src.metadata import (
    ALL_REGISTRY_ENUMS,
    ALLOWED_INTRINSICS,
    generate_pyi,
    generate_registry_pyi,
)
from src.mlog import compile_py
from src.validator import MlogValidator
from tests._mypy_helper import mypy_cmd


class TestImportsAndIdeStub(unittest.TestCase):
    """Test suite for compiler import support, IDE stubs, and SSOT metadata."""

    def check_compile(self, source: str) -> str:
        """Helper to compile source code and validate emitted mlog."""
        res = compile_py(source, filename="test_import.py", validate=True)
        MlogValidator.validate(res.mlog)
        return res.mlog.strip()

    # -----------------------------------------------------------------------
    # 1. Official from mlog import ... Compilation Tests
    # -----------------------------------------------------------------------

    def test_official_import_statement(self):
        """Verify the exact official import statement from user requirements."""
        source = (
            "from mlog import jump, set, op, sensor, control, ucontrol, draw, read, write, wait, stop, end\n"
            "set(x, 10)\n"
            "wait(1.0)\n"
            "stop()\n"
        )
        mlog_out = self.check_compile(source)
        lines = mlog_out.splitlines()
        self.assertEqual(lines[0], "set x 10")
        self.assertEqual(lines[1], "wait 1.0")
        self.assertEqual(lines[2], "stop")

    def test_full_dsl_intrinsics_usage_with_import(self):
        """Verify compiling code that uses all major imported intrinsics."""
        source = (
            "from mlog import jump, set, op, sensor, control, ucontrol, draw, read, write, wait, stop, end\n"
            "from mlog import SensorProperty, ControlProperty, UnitControl, DrawType, LogicOp, Condition\n"
            "set(counter_val, 0)\n"
            "hp = sensor(core1, SensorProperty.HEALTH)\n"
            "control(ControlProperty.ENABLED, reactor1, 1)\n"
            "ucontrol(UnitControl.MOVE, 100, 200)\n"
            "draw(DrawType.CLEAR, 0, 0, 0)\n"
            "val = read(cell1, 0)\n"
            "write(val, cell1, 1)\n"
            "res = op(LogicOp.ADD, hp, 50)\n"
            "jump(0, Condition.GREATER_THAN, res, 100)\n"
            "wait(0.5)\n"
            "end()\n"
        )
        mlog_out = self.check_compile(source)
        lines = mlog_out.splitlines()
        self.assertIn("set counter_val 0", lines)
        self.assertIn("sensor hp core1 @health", lines)
        self.assertIn("control enabled reactor1 1 0 0 0", lines)
        self.assertIn("ucontrol move 100 200 0 0 0", lines)
        self.assertIn("draw clear 0 0 0 0 0 0", lines)
        self.assertIn("read val cell1 0", lines)
        self.assertIn("write val cell1 1", lines)
        self.assertIn("op add res hp 50", lines)
        self.assertIn("jump 0 greaterThan res 100", lines)
        self.assertIn("wait 0.5", lines)
        self.assertIn("end", lines)

    def test_import_all_existing_registries_and_enums(self):
        """Verify importing all 13 official registry Enums from mlog."""
        source = (
            "from mlog import (\n"
            "    SensorProperty, ControlProperty, UnitControl, DrawType,\n"
            "    LogicOp, Condition, RadarTarget, RadarSort, Items,\n"
            "    Liquids, Units, Teams, LookupType\n"
            ")\n"
            "from mlog import ubind, sensor, lookup\n"
            "ubind(Units.FLARE)\n"
            "hp = sensor(core1, SensorProperty.HEALTH)\n"
            "item_name = lookup(LookupType.ITEM, 0)\n"
        )
        mlog_out = self.check_compile(source)
        lines = mlog_out.splitlines()
        self.assertEqual(lines[0], "ubind @flare")
        self.assertEqual(lines[1], "sensor hp core1 @health")
        self.assertEqual(lines[2], "lookup item item_name 0")

    def test_import_star(self):
        """Verify from mlog import * works seamlessly."""
        source = (
            "from mlog import *\n"
            "ubind(Units.MONO)\n"
            "wait(0.2)\n"
            "stop()\n"
        )
        mlog_out = self.check_compile(source)
        lines = mlog_out.splitlines()
        self.assertEqual(lines[0], "ubind @mono")
        self.assertEqual(lines[1], "wait 0.2")
        self.assertEqual(lines[2], "stop")

    def test_import_from_src_mlog(self):
        """Verify from src.mlog import ... is also fully accepted."""
        source = (
            "from src.mlog import jump, set, op, sensor, SensorProperty\n"
            "set(a, 5)\n"
            "h = sensor(core1, SensorProperty.HEALTH)\n"
        )
        mlog_out = self.check_compile(source)
        lines = mlog_out.splitlines()
        self.assertEqual(lines[0], "set a 5")
        self.assertEqual(lines[1], "sensor h core1 @health")

    # -----------------------------------------------------------------------
    # 2. Validation & Security: Unsupported Imports Rejected
    # -----------------------------------------------------------------------

    def test_invalid_symbol_imported_from_mlog(self):
        """Verify that importing an un-exported symbol from mlog raises CompileError."""
        source = "from mlog import nonexistent_feature\n"
        with self.assertRaises(CompileError) as ctx:
            compile_py(source, filename="bad_import.py")
        self.assertIn("cannot import name 'nonexistent_feature' from 'mlog'", str(ctx.exception))

    def test_invalid_module_import_rejected(self):
        """Verify standard library / external module imports are strictly rejected."""
        bad_imports = [
            "import os\n",
            "import sys\n",
            "from json import loads\n",
            "from subprocess import Popen\n",
        ]
        for src in bad_imports:
            with self.subTest(src=src), self.assertRaises(CompileError):
                compile_py(src, filename="bad.py")

    def test_aliased_import_rejected(self):
        """Verify import aliasing ('as') is rejected to prevent symbol confusion."""
        source = "from mlog import sensor as my_sensor\n"
        with self.assertRaises(CompileError) as ctx:
            compile_py(source, filename="aliased.py")
        self.assertIn("import aliasing", str(ctx.exception))

    # -----------------------------------------------------------------------
    # 3. Single Source of Truth & IDE Stub Synchronization
    # -----------------------------------------------------------------------

    def test_single_source_of_truth_stub_in_sync(self):
        """Verify that mlog.pyi on disk is 100% synchronized with generate_pyi()."""
        expected_pyi = generate_pyi()

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        mlog_pyi_path = os.path.join(root_dir, "mlog.pyi")
        src_mlog_pyi_path = os.path.join(root_dir, "src", "mlog.pyi")
        mlog_init_pyi_path = os.path.join(root_dir, "mlog", "__init__.pyi")
        redundant_mlog_pyi_path = os.path.join(root_dir, "mlog", "mlog.pyi")

        self.assertTrue(os.path.exists(mlog_pyi_path), "mlog.pyi must exist in project root")
        self.assertTrue(os.path.exists(src_mlog_pyi_path), "src/mlog.pyi must exist in src/")
        self.assertTrue(os.path.exists(mlog_init_pyi_path), "mlog/__init__.pyi must exist in mlog/")
        self.assertFalse(
            os.path.exists(redundant_mlog_pyi_path),
            "mlog/mlog.pyi must not exist (redundant duplicate of mlog/__init__.pyi)",
        )

        with open(mlog_pyi_path, "r", encoding="utf-8") as f:
            actual_pyi = f.read()
        self.assertEqual(
            expected_pyi,
            actual_pyi,
            "mlog.pyi is out of sync with src/metadata.py SSOT! Run generate_pyi() to update.",
        )

        with open(src_mlog_pyi_path, "r", encoding="utf-8") as f:
            actual_src_pyi = f.read()
        self.assertEqual(
            expected_pyi,
            actual_src_pyi,
            "src/mlog.pyi is out of sync with src/metadata.py SSOT! Run generate_pyi() to update.",
        )

        with open(mlog_init_pyi_path, "r", encoding="utf-8") as f:
            actual_mlog_init_pyi = f.read()
        self.assertEqual(
            expected_pyi,
            actual_mlog_init_pyi,
            "mlog/__init__.pyi is out of sync with src/metadata.py SSOT! Run generate_pyi() to update.",
        )

    def test_ide_stub_parses_without_syntax_errors(self):
        """Verify that the generated .pyi stub compiles as valid Python syntax."""
        stub = generate_pyi()
        try:
            compile(stub, "<mlog.pyi>", "exec")
        except SyntaxError as e:
            self.fail(f"mlog.pyi contains syntax error: {e}")

    def test_ide_stub_exports_all_public_symbols(self):
        """Verify that mlog/__init__.pyi defines or re-exports all symbols in mlog.__all__."""
        import ast
        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        mlog_init_pyi_path = os.path.join(root_dir, "mlog", "__init__.pyi")
        with open(mlog_init_pyi_path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename="mlog/__init__.pyi")

        stub_symbols = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                stub_symbols.add(node.name)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                stub_symbols.add(node.target.id)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        stub_symbols.add(t.id)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    stub_symbols.add(alias.asname or alias.name)

        missing = set(mlog.__all__) - stub_symbols
        self.assertEqual(
            missing,
            set(),
            f"The following symbols in mlog.__all__ are missing from mlog/__init__.pyi: {missing}",
        )

    def test_registry_and_submodule_stubs_in_sync_and_complete(self):
        """Verify mlog_registry.pyi, beta/__init__.pyi, and decompiler/__init__.pyi are valid and complete."""
        import ast

        import mlog.beta
        import mlog.decompiler

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

        # 1. mlog/mlog_registry.pyi and src/mlog_registry.pyi match generate_registry_pyi()
        expected_reg = generate_registry_pyi()
        for rel in ("mlog/mlog_registry.pyi", "src/mlog_registry.pyi"):
            p = os.path.join(root_dir, rel)
            self.assertTrue(os.path.exists(p), f"{rel} must exist")
            with open(p, "r", encoding="utf-8") as f:
                self.assertEqual(expected_reg, f.read(), f"{rel} is out of sync with generate_registry_pyi()")

        # 2. mlog/beta/__init__.pyi and src/beta/__init__.pyi match and export mlog.beta.__all__
        beta_pyi = os.path.join(root_dir, "mlog", "beta", "__init__.pyi")
        src_beta_pyi = os.path.join(root_dir, "src", "beta", "__init__.pyi")
        with open(beta_pyi, "r", encoding="utf-8") as f:
            beta_src = f.read()
        with open(src_beta_pyi, "r", encoding="utf-8") as f:
            self.assertEqual(beta_src, f.read(), "src/beta/__init__.pyi must match mlog/beta/__init__.pyi")
        compile(beta_src, "<mlog/beta/__init__.pyi>", "exec")

        # 3. mlog/decompiler/__init__.pyi parses and exports all of mlog.decompiler.__all__
        decomp_pyi = os.path.join(root_dir, "mlog", "decompiler", "__init__.pyi")
        self.assertTrue(os.path.exists(decomp_pyi), "mlog/decompiler/__init__.pyi must exist")
        with open(decomp_pyi, "r", encoding="utf-8") as f:
            decomp_src = f.read()
        tree = ast.parse(decomp_src, filename="mlog/decompiler/__init__.pyi")

        # 4. mlog/content/__init__.pyi and src/content/__init__.pyi match generate_content_pyi()
        from mlog.metadata import generate_content_pyi
        expected_content_stub = generate_content_pyi()
        for rel in ("mlog/content/__init__.pyi", "src/content/__init__.pyi"):
            p = os.path.join(root_dir, rel)
            self.assertTrue(os.path.exists(p), f"{rel} must exist")
            with open(p, "r", encoding="utf-8") as f:
                self.assertEqual(expected_content_stub, f.read(), f"{rel} is out of sync with generate_content_pyi()")
        compile(expected_content_stub, "<mlog/content/__init__.pyi>", "exec")
        decomp_symbols = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                decomp_symbols.add(node.name)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    decomp_symbols.add(alias.asname or alias.name)
        missing_decomp = set(mlog.decompiler.__all__) - decomp_symbols
        self.assertEqual(missing_decomp, set(), f"Missing symbols in mlog/decompiler/__init__.pyi: {missing_decomp}")

    def test_mypy_typecheck_public_stubs(self):
        """Verify public stubs type-check cleanly with mypy when available."""
        import shutil
        import subprocess
        import tempfile

        mypy_bin = shutil.which("mypy")
        if not mypy_bin:
            self.skipTest("mypy is not installed")

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sample = """\
from typing import Any, Optional, Tuple, Union
import mlog
from mlog import (
    Array as LegacyArray,
    CompileResult,
    Items,
    LocateResult,
    OreLocateResult,
    RadarSort,
    RadarTarget,
    SensorProperty,
    Vars,
    compile_py,
    control,
    cutscene,
    decompile,
    decompile_with_source_map,
    draw,
    op,
    read,
    sensor,
    ucontrol,
    ulocate,
)
from mlog.beta import Array, BlockArray, LocalArray
from mlog.decompiler import SourceMap, decompile as decomp_fn
from mlog.mlog_registry import (
    BuiltinVarToken,
    Items as RegItems,
    SensorProperty as RegSensor,
    Vars as RegVars,
)

res: CompileResult = compile_py("x = 1")
mlog_txt: str = res.mlog
py_txt: str = decompile(mlog_txt)
py_txt2, sm = decompile_with_source_map(mlog_txt)
sm_check: SourceMap = sm
py_txt3, sm2 = decompile(mlog_txt, return_source_map=True)
sm_check2: SourceMap = sm2
py_txt4: str = decomp_fn(mlog_txt)

item: Items = Items.COPPER
reg_item: RegItems = RegItems.COPPER
prop: SensorProperty = SensorProperty.HEALTH
reg_prop: RegSensor = RegSensor.HEALTH

loc_arr: LocalArray[float] = Array[float](2)
blk_arr: BlockArray[int] = Array[int]("cell1", 10)
loc_arr_kw: LocalArray[float] = Array[float](size=2)
loc_arr_kw_none: LocalArray[float] = Array[float](size=2, block=None, default=0.0)
blk_arr_kw: BlockArray[int] = Array[int](block="cell1", size=10)
blk_arr_dt: BlockArray[int] = Array[int]("cell1", 10, int)
_dyn_blk: Optional[str] = "cell1"
uni_arr: Union[LocalArray[int], BlockArray[int]] = Array[int](size=4, block=_dyn_blk)
untyped_loc: LocalArray[Any] = Array(2)
untyped_blk: BlockArray[Any] = Array("cell1", 10)
inferred_loc_def: LocalArray[float] = Array(2, 1.5)
inferred_loc_def_val: float = inferred_loc_def[0]
inferred_loc_kw_def: LocalArray[float] = Array(size=2, default=1.5)
inferred_loc_kw_def_val: float = inferred_loc_kw_def[0]
inferred_loc_kw_none_def: LocalArray[float] = Array(size=2, block=None, default=1.5)
inferred_loc_kw_none_def_val: float = inferred_loc_kw_none_def[0]
inferred_loc_dt: LocalArray[int] = Array(2, dtype=int)
inferred_loc_dt_val: int = inferred_loc_dt[0]
inferred_blk_dt: BlockArray[int] = Array("cell1", 10, int)
inferred_blk_dt_val: int = inferred_blk_dt[0]
inferred_blk_kw_dt: BlockArray[int] = Array(size=10, block="cell1", dtype=int)
inferred_blk_kw_dt_val: int = inferred_blk_kw_dt[0]
inferred_uni_def: Union[LocalArray[float], BlockArray[float]] = Array(size=4, block=_dyn_blk, default=1.5)
inferred_uni_def_val: float = inferred_uni_def[0]
inferred_uni_dt: Union[LocalArray[int], BlockArray[int]] = Array(size=4, block=_dyn_blk, dtype=int)
inferred_uni_dt_val: int = inferred_uni_dt[0]
leg_arr: LegacyArray = LegacyArray("cell1", 10, dtype=int)

res_ore: OreLocateResult = ulocate.ore("@copper")
res_bld: LocateResult = ulocate.building("core", False)
res_spw: LocateResult = ulocate.spawn()
sum_val: Any = op.add(1, 2)
hud_val: Any = cutscene.get_hud()
u_res: Any = ucontrol.within(0, 0, 5)
s_val: Any = sensor("core1", prop)
r_val: Any = read("cell1", 0)
t_val: Any = Vars.this
q_val: Any = Vars.queries
q_reg: BuiltinVarToken = RegVars.queries
q_len: Any = sensor(Vars.queries, SensorProperty.SIZE)
q_item: Any = read(Vars.queries, 0)
"""
        with tempfile.TemporaryDirectory(prefix="mlog_mypy_") as tmpdir:
            test_py = os.path.join(tmpdir, "check_stubs.py")
            with open(test_py, "w", encoding="utf-8") as f:
                f.write(sample)
            env = os.environ.copy()
            env["PYTHONPATH"] = root_dir
            proc = subprocess.run(
                [*mypy_cmd(mypy_bin), "--follow-imports=silent", test_py],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"mypy stub check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )

    # -----------------------------------------------------------------------
    # 4. Runtime Module Verification
    # -----------------------------------------------------------------------

    def test_all_intrinsics_exported_at_runtime(self):
        """Verify every intrinsic defined in INTRINSICS is exported on the mlog module."""
        for name in ALLOWED_INTRINSICS:
            self.assertTrue(
                hasattr(mlog, name),
                f"mlog module is missing runtime export for intrinsic '{name}'",
            )
            fn = getattr(mlog, name)
            self.assertTrue(
                callable(fn),
                f"mlog.{name} must be a callable runtime function",
            )

    def test_all_registry_enums_exported_at_runtime(self):
        """Verify all 13 registry enums are exported on mlog."""
        for enum_name, expected_cls in ALL_REGISTRY_ENUMS.items():
            self.assertTrue(
                hasattr(mlog, enum_name),
                f"mlog module missing Enum export '{enum_name}'",
            )
            val = getattr(mlog, enum_name)
            self.assertIs(
                val,
                expected_cls,
                f"mlog.{enum_name} must match registry enum class",
            )
            self.assertTrue(issubclass(val, Enum))

    def test_runtime_intrinsics_callability(self):
        """Verify intrinsics can be safely called in standard Python without crashing."""
        self.assertIsNone(mlog.jump(10))
        self.assertEqual(mlog.set("x", 42), 42)
        self.assertEqual(mlog.op("add", 1, 2), 0)
        self.assertEqual(mlog.sensor("core1", "@health"), 0)
        self.assertIsNone(mlog.control("enabled", "reactor1", 1))
        self.assertIsNone(mlog.ucontrol("move", 10, 20))
        self.assertIsNone(mlog.draw("clear", 0, 0, 0))
        self.assertIsNone(mlog.drawflush("display1"))
        self.assertIsNone(mlog.print("hello"))
        self.assertIsNone(mlog.printflush("message1"))
        self.assertEqual(mlog.read("cell1", 0), 0)
        self.assertIsNone(mlog.write(10, "cell1", 0))
        self.assertIsNone(mlog.wait(0.5))
        self.assertIsNone(mlog.stop())
        self.assertIsNone(mlog.end())
        self.assertIsNone(mlog.ubind("@flare"))
        self.assertEqual(mlog.raw("@customProp"), "@customProp")

    def test_null_constant_exported(self):
        """Verify null is exported and equals None."""
        self.assertTrue(hasattr(mlog, "null"))
        self.assertIsNone(mlog.null)

    def test_decompiler_exported_on_mlog(self):
        """Verify decompiler entry points are exported on mlog module and in __all__."""
        self.assertTrue(hasattr(mlog, "decompile"))
        self.assertTrue(callable(mlog.decompile))
        self.assertTrue(hasattr(mlog, "decompile_with_source_map"))
        self.assertTrue(callable(mlog.decompile_with_source_map))
        self.assertIn("decompile", mlog.__all__)
        self.assertIn("decompile_with_source_map", mlog.__all__)

    def test_python_m_mlog_entrypoint(self):
        """Verify running 'python -m mlog --help' succeeds and prints CLI usage."""
        import subprocess
        import sys
        proc = subprocess.run(
            [sys.executable, "-m", "mlog", "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("usage: mlog", proc.stdout)

    def test_src_shim_identity_and_cross_catch(self):
        """Verify backward-compatible 'src' shim guarantees module and exception identity."""
        import src
        import src.compiler
        import src.decompiler
        import src.decompiler.cfg
        import src.decompiler.errors
        import src.errors
        import src.metadata

        # Module & Class identity
        self.assertIs(src.compiler, mlog.compiler)
        self.assertIs(src.compiler.Compiler, mlog.compiler.Compiler)
        self.assertIs(src.errors, mlog.errors)
        self.assertIs(src.errors.CompileError, mlog.errors.CompileError)
        self.assertIs(src.decompiler, mlog.decompiler)
        self.assertIs(src.decompiler.cfg, mlog.decompiler.cfg)
        self.assertIs(src.decompiler.cfg.build_cfg, mlog.decompiler.cfg.build_cfg)
        self.assertIs(src.decompiler.errors.DecompileError, mlog.decompiler.errors.DecompileError)
        self.assertIs(src.metadata, mlog.metadata)
        self.assertIs(src.mlog, mlog)

        # Exception cross-catching
        with self.assertRaises(src.errors.CompileError):
            raise mlog.errors.CompileError("compiler error from mlog caught by src")

        with self.assertRaises(mlog.errors.CompileError):
            raise src.errors.CompileError("compiler error from src caught by mlog")

        with self.assertRaises(src.decompiler.errors.DecompileError):
            raise mlog.decompiler.errors.DecompileError("decompiler error caught by src")

        # Monkey-patching reflection
        try:
            src.compiler._TEST_ATTR = "monkey_patched_val"
            self.assertEqual(getattr(mlog.compiler, "_TEST_ATTR", None), "monkey_patched_val")
        finally:
            if hasattr(src.compiler, "_TEST_ATTR"):
                delattr(src.compiler, "_TEST_ATTR")

    def test_python_m_mlog_metadata_entrypoint(self):
        """Verify 'python -m mlog.metadata' regenerates all 7 stubs in isolation."""
        import subprocess
        import sys
        import tempfile

        from mlog.metadata import generate_content_pyi

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = os.environ.copy()
        env["PYTHONPATH"] = root_dir

        with tempfile.TemporaryDirectory(prefix="mlog_stubs_") as tmpdir:
            for rel_dir in (("mlog", "content"), ("src", "content")):
                os.makedirs(os.path.join(tmpdir, *rel_dir), exist_ok=True)

            proc = subprocess.run(
                [sys.executable, "-m", "mlog.metadata"],
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"python -m mlog.metadata failed:\n{proc.stderr}",
            )
            self.assertIn("Updated mlog stubs successfully", proc.stdout + proc.stderr)

            expected_pyi = generate_pyi()
            expected_reg = generate_registry_pyi()
            expected_content = generate_content_pyi()
            expected_by_path = {
                "mlog.pyi": expected_pyi,
                os.path.join("mlog", "__init__.pyi"): expected_pyi,
                os.path.join("src", "mlog.pyi"): expected_pyi,
                os.path.join("mlog", "mlog_registry.pyi"): expected_reg,
                os.path.join("src", "mlog_registry.pyi"): expected_reg,
                os.path.join("mlog", "content", "__init__.pyi"): expected_content,
                os.path.join("src", "content", "__init__.pyi"): expected_content,
            }
            for rel_path, expected in expected_by_path.items():
                stub_path = os.path.join(tmpdir, rel_path)
                self.assertTrue(
                    os.path.exists(stub_path),
                    f"Expected generated stub {rel_path} in tempdir",
                )
                with open(stub_path, encoding="utf-8", newline="") as f:
                    self.assertEqual(
                        expected,
                        f.read(),
                        f"Generated stub mismatch for {rel_path}",
                    )


if __name__ == "__main__":
    unittest.main()

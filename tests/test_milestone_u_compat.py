"""Milestone U — Public API, typing, introspection, and compatibility regression suite."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mlog
import mlog.beta
import mlog.content
import mlog.decompiler
import mlog.emitter
import mlog.errors
import mlog.ir
import mlog.metadata
import mlog.optimizer
import mlog.validator

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestMilestoneUSignaturesAndExports(unittest.TestCase):
    """Verify public signatures, defaults, exports, and canonical import paths."""

    def test_compile_py_signature_and_optimize_default(self) -> None:
        sig = inspect.signature(mlog.compile_py)
        params = list(sig.parameters.values())
        self.assertEqual(
            [p.name for p in params],
            [
                "source",
                "filename",
                "optimize",
                "validate",
                "allow_functions",
                "fold_constants",
                "comments_to_print",
            ],
        )
        self.assertIs(sig.parameters["optimize"].default, False)
        self.assertIs(sig.parameters["validate"].default, True)
        self.assertIs(sig.parameters["allow_functions"].default, False)
        self.assertIs(sig.parameters["fold_constants"].default, True)
        self.assertIs(sig.parameters["comments_to_print"].default, False)
        self.assertEqual(sig.parameters["filename"].default, "<stdin>")
        self.assertNotIn("PassThrough in Phase 1", mlog.compile_py.__doc__ or "")

    def test_decompile_signatures_and_keyword_only_flags(self) -> None:
        for fn in (mlog.decompile, mlog.decompiler.decompile):
            sig = inspect.signature(fn)
            self.assertEqual(sig.parameters["filename"].default, "<stdin>")
            for kw in ("debug", "return_source_map", "content_aware"):
                self.assertEqual(sig.parameters[kw].kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertIs(sig.parameters[kw].default, False)

        for fn in (mlog.decompile_with_source_map, mlog.decompiler.decompile_with_source_map):
            sig = inspect.signature(fn)
            self.assertEqual(sig.parameters["filename"].default, "<stdin>")
            for kw in ("debug", "content_aware"):
                self.assertEqual(sig.parameters[kw].kind, inspect.Parameter.KEYWORD_ONLY)
                self.assertIs(sig.parameters[kw].default, False)

        self.assertIs(mlog.decompile, mlog.decompiler.decompile)
        self.assertIs(mlog.decompile_with_source_map, mlog.decompiler.decompile_with_source_map)

    def test_parser_validator_optimizer_and_error_import_paths(self) -> None:
        self.assertTrue(hasattr(mlog.errors, "SourceLocation"))
        self.assertTrue(hasattr(mlog.errors, "CompileError"))
        self.assertTrue(hasattr(mlog.decompiler, "SourceMap"))
        self.assertTrue(hasattr(mlog.decompiler, "SourceMapping"))
        self.assertTrue(hasattr(mlog.decompiler, "MlogSourceLocation"))
        self.assertTrue(hasattr(mlog.decompiler, "MlogParser"))
        self.assertIs(mlog.MlogValidator, mlog.validator.MlogValidator)
        self.assertIs(mlog.IROptimizerPipeline, mlog.optimizer.IROptimizerPipeline)
        self.assertIs(mlog.PassThroughOptimizer, mlog.optimizer.PassThroughOptimizer)
        self.assertIs(mlog.IRNode, mlog.ir.IRNode)

        for sym in mlog.__all__:
            self.assertTrue(hasattr(mlog, sym), f"Missing exported symbol mlog.{sym}")
        for sym in mlog.decompiler.__all__:
            self.assertTrue(
                hasattr(mlog.decompiler, sym),
                f"Missing exported symbol mlog.decompiler.{sym}",
            )
        for sym in mlog.optimizer.__all__:
            self.assertTrue(
                hasattr(mlog.optimizer, sym),
                f"Missing exported symbol mlog.optimizer.{sym}",
            )


class TestMilestoneUStubAndPython39Compatibility(unittest.TestCase):
    """Verify generated stub freshness, parity, and Python 3.9 syntax/API safety."""

    def test_generated_stubs_match_metadata_and_mirrors(self) -> None:
        pyi_main = mlog.metadata.generate_pyi()
        pyi_reg = mlog.metadata.generate_registry_pyi()
        pyi_content = mlog.metadata.generate_content_pyi()

        self.assertEqual(pyi_main, (REPO_ROOT / "mlog.pyi").read_text(encoding="utf-8"))
        self.assertEqual(pyi_main, (REPO_ROOT / "mlog" / "__init__.pyi").read_text(encoding="utf-8"))
        self.assertEqual(pyi_main, (REPO_ROOT / "src" / "mlog.pyi").read_text(encoding="utf-8"))
        self.assertEqual(
            pyi_reg,
            (REPO_ROOT / "mlog" / "mlog_registry.pyi").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            pyi_reg,
            (REPO_ROOT / "src" / "mlog_registry.pyi").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            pyi_content,
            (REPO_ROOT / "mlog" / "content" / "__init__.pyi").read_text(encoding="utf-8"),
        )

    def test_stub_all_matches_runtime_all(self) -> None:
        def _stub_all_and_defs(path: Path) -> tuple[set[str], set[str]]:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            defs: set[str] = set()
            exported: set[str] = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defs.add(node.name)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    defs.add(node.target.id)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            defs.add(target.id)
                            if target.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                                exported.update(
                                    e.value for e in node.value.elts if isinstance(e, ast.Constant)
                                )
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for alias in node.names:
                        defs.add(alias.asname or alias.name.split(".")[0])
            return defs, exported

        for mod, stub_rel in (
            (mlog, Path("mlog") / "__init__.pyi"),
            (mlog.decompiler, Path("mlog") / "decompiler" / "__init__.pyi"),
            (mlog.beta, Path("mlog") / "beta" / "__init__.pyi"),
        ):
            with self.subTest(module=mod.__name__):
                defs, exported = _stub_all_and_defs(REPO_ROOT / stub_rel)
                runtime_all = set(mod.__all__)
                self.assertEqual(exported, runtime_all)
                self.assertEqual(runtime_all - defs, set())

    def test_no_pep604_runtime_annotations_without_future_annotations(self) -> None:
        mlog_dir = REPO_ROOT / "mlog"
        violations: list[tuple[str, int, str]] = []
        for py_file in sorted(mlog_dir.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            has_future = any(
                isinstance(n, ast.ImportFrom)
                and n.module == "__future__"
                and any(a.name == "annotations" for a in n.names)
                for n in tree.body
            )
            if has_future:
                continue
            for node in ast.walk(tree):
                ann = None
                if isinstance(node, (ast.AnnAssign, ast.arg)):
                    ann = node.annotation
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    ann = node.returns
                if ann is not None:
                    for sub in ast.walk(ann):
                        if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                            violations.append((py_file.name, sub.lineno, ast.unparse(ann)))
                            break
        self.assertEqual(violations, [], f"PEP 604 runtime annotations break Python 3.9: {violations}")

    def test_no_unconditional_dataclass_slots_kwarg(self) -> None:
        mlog_dir = REPO_ROOT / "mlog"
        violations: list[tuple[str, int]] = []
        for py_file in sorted(mlog_dir.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "dataclass"
                    and any(kw.arg == "slots" for kw in node.keywords)
                ):
                    violations.append((py_file.name, node.lineno))
        self.assertEqual(violations, [], f"Unconditional slots= breaks Python 3.9: {violations}")


class TestMilestoneUIRIntrospectionAndSubclassing(unittest.TestCase):
    """Verify dataclass contracts and custom IR subclass compatibility."""

    def test_source_location_and_ir_dataclass_contracts(self) -> None:
        loc1 = mlog.errors.SourceLocation("a.py", 10, 4, 10, 9)
        loc2 = mlog.errors.SourceLocation("a.py", 10, 4, 10, 9)
        self.assertEqual(loc1, loc2)
        self.assertEqual(str(loc1), "a.py:10:4")
        self.assertIn("SourceLocation(", repr(loc1))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            loc1.line = 20  # type: ignore[misc]

        for cls in (
            mlog.ir.IRNode,
            mlog.ir.IRLabel,
            mlog.ir.IRSet,
            mlog.ir.IROp,
            mlog.ir.IRJump,
            mlog.ir.IRRaw,
            mlog.optimizer.IRBasicBlock,
            mlog.optimizer.IRCFG,
            mlog.optimizer.LivenessResult,
        ):
            self.assertTrue(dataclasses.is_dataclass(cls))
            if sys.version_info >= (3, 10):
                self.assertTrue(hasattr(cls, "__slots__"), f"{cls.__name__} missing __slots__")

        # Value equality & repr for IR nodes
        s1 = mlog.ir.IRSet(to="x", from_="1")
        s2 = mlog.ir.IRSet(to="x", from_="1")
        self.assertEqual(s1, s2)
        self.assertIn("IRSet(", repr(s1))

    def test_custom_ir_subclasses_in_emitter_validator_and_optimizer(self) -> None:
        @dataclasses.dataclass
        class CustomLabel(mlog.ir.IRLabel):
            tag: str = "lbl"

        @dataclasses.dataclass
        class CustomSet(mlog.ir.IRSet):
            tag: str = "set"

        @dataclasses.dataclass
        class CustomJump(mlog.ir.IRJump):
            tag: str = "jmp"

        @dataclasses.dataclass
        class CustomNode(mlog.ir.IRNode):
            text: str = "noop"

            def emit_vanilla(self) -> str:
                return self.text

        ir = [
            CustomSet(to="ret", from_="L_END"),
            CustomJump(target="L_END", cond="always", a="0", b="0"),
            CustomLabel(name="L_END"),
            CustomNode(text="noop"),
        ]

        emitted, labels = mlog.emitter.Emitter(ir).emit()
        self.assertEqual(labels, {"L_END": 2})
        self.assertEqual(emitted, "set ret 2\njump 2 always 0 0\nnoop\n")

        # Validator accepts the same subclassed IR (both with explicit and inferred labels)
        mlog.validator.MlogValidator.validate_ir(ir, labels)
        mlog.validator.MlogValidator.validate_ir(ir, None)

        # Validator rejects invalid custom jump even with multiline fallback
        bad_ir = ir + [CustomJump(target="0", cond="bogus", a="0", b="0")]
        with self.assertRaises(mlog.validator.ValidationError):
            mlog.validator.MlogValidator.validate_ir(bad_ir)

        # Optimizer conservatively preserves IR containing custom IR subclasses (no unsound rewrite)
        unsafe_ir = [
            mlog.ir.IRSet(to="a", from_="1"),
            mlog.ir.IRSet(to="a", from_="a"),
            CustomSet(to="@counter", from_="0"),
        ]
        self.assertTrue(mlog.optimizer._has_unsafe_layout_dependencies(unsafe_ir))
        self.assertEqual(mlog.optimizer.IROptimizerPipeline().optimize(unsafe_ir), unsafe_ir)


class TestMilestoneUSourceMapAndCLI(unittest.TestCase):
    """Verify SourceMap round-trips, CLI contracts, and package metadata."""

    def test_source_map_json_and_dict_roundtrip_deterministic(self) -> None:
        code = (
            "set x 10\n"
            "op add y x 5\n"
            "jump 4 greaterThan y 12\n"
            "print \"low\"\n"
            "printflush message1\n"
        )
        py_code, sm = mlog.decompile_with_source_map(code)
        self.assertIsInstance(py_code, str)
        self.assertIsInstance(sm, mlog.decompiler.SourceMap)
        self.assertEqual(sm.version, "1.0")

        d1 = sm.to_dict()
        j1 = sm.to_json()
        sm_restored = mlog.decompiler.SourceMap.from_json(j1)
        self.assertEqual(sm_restored.to_dict(), d1)
        self.assertEqual(sm_restored.to_json(), j1)
        self.assertEqual(sm_restored.version, "1.0")

        # Bidirectional lookups agree across original and restored maps
        for addr in sm.mapped_addresses(include_coarse=True):
            self.assertEqual(sm_restored.mlog_to_python(addr), sm.mlog_to_python(addr))
        for line in range(1, len(py_code.splitlines()) + 1):
            self.assertEqual(sm_restored.python_to_mlog(line), sm.python_to_mlog(line))

        # Summary coverage keys remain stable
        cov = sm.coverage_summary(5)
        self.assertEqual(
            set(cov.keys()),
            {
                "total_instructions",
                "address_mapped",
                "address_missing",
                "address_coverage",
                "statement_mapped",
                "statement_missing",
                "statement_coverage",
            },
        )

    def test_cli_stdin_and_optimize_flag_compatibility(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_u_cli_") as td:
            src_py = Path(td) / "prog.py"
            out_default = Path(td) / "default.mlog"
            out_opt = Path(td) / "opt.mlog"
            src_py.write_text("x = 1 + 2\ny = x + 3\nprint(y)\n", encoding="utf-8")

            rc1 = mlog.main(["compile", str(src_py), "-o", str(out_default), "--no-clipboard"])
            rc2 = mlog.main(["compile", str(src_py), "-O", "-o", str(out_opt), "--no-clipboard"])
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            self.assertTrue(out_default.read_text(encoding="utf-8").strip())
            self.assertTrue(out_opt.read_text(encoding="utf-8").strip())

            # Legacy implicit compile (no subcommand) still works
            proc = subprocess.run(
                [sys.executable, "-m", "mlog", str(src_py), "--no-clipboard"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, out_default.read_text(encoding="utf-8"))

    def test_pyproject_metadata_and_src_mlog_mirror_sync(self) -> None:
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('requires-python = ">=3.9"', pyproject_text)
        self.assertIn('mlog = "mlog:main"', pyproject_text)
        self.assertIn('mlog-py = "mlog:main"', pyproject_text)
        self.assertIn('"py.typed"', pyproject_text)

        skip_names = {"__init__.py", "__init__.pyi", "__main__.py", "mlog.py", "py.typed"}
        mlog_dir = REPO_ROOT / "mlog"
        src_dir = REPO_ROOT / "src"
        for py_file in sorted(mlog_dir.rglob("*.py")):
            rel = py_file.relative_to(mlog_dir)
            if rel.as_posix() in skip_names:
                continue
            mirror = src_dir / rel
            self.assertTrue(mirror.exists(), f"Missing mirror file: src/{rel}")
            self.assertEqual(
                py_file.read_bytes(),
                mirror.read_bytes(),
                f"Mirror mismatch: mlog/{rel} vs src/{rel}",
            )
        self.assertEqual(
            (mlog_dir / "__init__.py").read_bytes(),
            (src_dir / "mlog.py").read_bytes(),
            "Mirror mismatch: mlog/__init__.py vs src/mlog.py",
        )


if __name__ == "__main__":
    unittest.main()

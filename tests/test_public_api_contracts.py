"""Long-lived public API, signature, CLI, typing, and compatibility contract tests."""

from __future__ import annotations

import ast
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mlog
import mlog.beta
import mlog.content
import mlog.content_analyzer
import mlog.content_cache
import mlog.content_dataflow
import mlog.content_explain
import mlog.content_validator
import mlog.decompiler
from tests._mypy_helper import mypy_cmd


class TestPublicApiInventoryAndExports(unittest.TestCase):
    """Verify package root and submodule __all__ exports and shim identity."""

    def test_all_exports_resolve_on_public_modules(self) -> None:
        modules = (
            mlog,
            mlog.content,
            mlog.beta,
            mlog.decompiler,
            mlog.content_analyzer,
            mlog.content_validator,
            mlog.content_cache,
            mlog.content_explain,
        )
        for mod in modules:
            with self.subTest(module=mod.__name__):
                exported = getattr(mod, "__all__", None)
                assert isinstance(exported, list)
                self.assertGreater(len(exported), 0)
                for sym in exported:
                    self.assertTrue(
                        hasattr(mod, sym),
                        f"{mod.__name__}.__all__ lists {sym!r} which does not exist at runtime",
                    )

    def test_version_matches_pyproject(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        pyproject = repo_root / "pyproject.toml"
        expected_version = None
        for line in pyproject.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("version ="):
                expected_version = s.split("=", 1)[1].strip().strip('"').strip("'")
                break
        self.assertIsNotNone(expected_version)
        self.assertEqual(mlog.__version__, expected_version)

    def test_src_backward_compatibility_shim_identity(self) -> None:
        import src
        import src.content
        import src.content_analyzer
        import src.content_cache
        import src.content_dataflow
        import src.content_explain
        import src.content_validator
        import src.decompiler
        import src.decompiler.content_resolver
        import src.mlog

        self.assertIs(src.mlog, mlog)
        self.assertIs(src.content, mlog.content)
        self.assertIs(src.content_analyzer, mlog.content_analyzer)
        self.assertIs(src.content_cache, mlog.content_cache)
        self.assertIs(src.content_dataflow, mlog.content_dataflow)
        self.assertIs(src.content_explain, mlog.content_explain)
        self.assertIs(src.content_validator, mlog.content_validator)
        self.assertIs(src.decompiler, mlog.decompiler)
        self.assertIs(
            src.decompiler.content_resolver,
            mlog.decompiler.content_resolver,
        )
        self.assertIs(src.content.UnknownContentError, mlog.content.UnknownContentError)
        self.assertIs(src.content_cache.CacheOptions, mlog.CacheOptions)
        self.assertIs(src.content_validator.ContentDiagnostic, mlog.ContentDiagnostic)


class TestSignaturesAndDefaults(unittest.TestCase):
    """Verify stable function signatures and default parameter values."""

    def _defaults(self, fn: object) -> dict[str, object]:
        sig = inspect.signature(fn)  # type: ignore[arg-type]
        return {
            name: param.default
            for name, param in sig.parameters.items()
            if param.default is not inspect.Parameter.empty
        }

    def test_compiler_and_decompiler_defaults(self) -> None:
        self.assertEqual(
            self._defaults(mlog.compile_py),
            {
                "filename": "<stdin>",
                "optimize": False,
                "validate": True,
                "allow_functions": False,
                "fold_constants": True,
                "comments_to_print": False,
            },
        )
        self.assertEqual(
            self._defaults(mlog.decompile),
            {
                "filename": "<stdin>",
                "debug": False,
                "return_source_map": False,
                "content_aware": False,
            },
        )
        self.assertEqual(
            self._defaults(mlog.decompile_with_source_map),
            {
                "filename": "<stdin>",
                "debug": False,
                "content_aware": False,
            },
        )

    def test_analysis_validation_and_cache_defaults(self) -> None:
        self.assertEqual(
            self._defaults(mlog.analyze_content),
            {
                "mode": "auto",
                "filename": "<stdin>",
                "dataflow": False,
                "options": None,
                "interprocedural": False,
            },
        )
        self.assertEqual(
            self._defaults(mlog.validate_content),
            {
                "mode": "auto",
                "filename": "<stdin>",
                "dataflow": False,
                "options": None,
                "interprocedural": False,
            },
        )
        self.assertEqual(
            self._defaults(mlog.analyze_project),
            {
                "recursive": True,
                "exclude_dirs": None,
                "extensions": (".py", ".mlog"),
                "dataflow": False,
                "options": None,
                "cache": None,
                "interprocedural": False,
            },
        )
        self.assertEqual(
            self._defaults(mlog.validate_project),
            {
                "recursive": True,
                "exclude_dirs": None,
                "extensions": (".py", ".mlog"),
                "dataflow": False,
                "options": None,
                "cache": None,
                "interprocedural": False,
            },
        )
        opts = mlog.AnalysisOptions()
        self.assertFalse(opts.dataflow)
        self.assertFalse(opts.explain)
        self.assertFalse(opts.interprocedural)

        copts = mlog.CacheOptions()
        self.assertTrue(copts.enabled)
        self.assertFalse(copts.persist)
        self.assertIsNone(copts.cache_dir)
        self.assertEqual(copts.max_entries, 2048)
        self.assertEqual(copts.max_disk_entries, 4096)
        self.assertEqual(copts.backend, "json")
        self.assertEqual(copts.lock_timeout, 10.0)


class TestDefaultOptInBehaviorAndReportContracts(unittest.TestCase):
    """Verify opt-in defaults, return structures, and None/unresolved/ambiguous semantics."""

    def test_default_analysis_keeps_opt_in_features_off(self) -> None:
        src = (
            "from mlog import content, ubind\n"
            "def pick(x):\n"
            "    return x\n"
            "u = pick(content.units.flare)\n"
            "ubind(u)\n"
        )
        rep = mlog.analyze_content(src, filename="sample.py")
        self.assertIsInstance(rep, mlog.ContentDependencyReport)
        self.assertFalse(rep.dataflow_enabled)
        self.assertEqual(rep.inference_records, ())
        self.assertIsNone(rep.interprocedural_stats)
        d = rep.to_dict()
        self.assertNotIn("explanations", d)

        df_rep = mlog.analyze_content(src, filename="sample.py", dataflow=True)
        self.assertTrue(df_rep.dataflow_enabled)
        self.assertIsNone(df_rep.interprocedural_stats)
        # Interprocedural is off, so pick(...) result is conservatively unresolved, not inferred
        self.assertGreaterEqual(df_rep.total_unresolved, 1)
        self.assertEqual(df_rep.total_dependencies, 1)

        ip_rep = mlog.analyze_content(src, filename="sample.py", interprocedural=True)
        self.assertTrue(ip_rep.dataflow_enabled)
        self.assertIsNotNone(ip_rep.interprocedural_stats)
        self.assertEqual(ip_rep.total_unresolved, 0)
        self.assertIn("explanations", ip_rep.to_dict(include_explanations=True))

    def test_decompile_default_versus_content_aware_and_source_map(self) -> None:
        code = "sensor c core1 @copper\n"
        plain = mlog.decompile(code)
        self.assertIsInstance(plain, str)
        self.assertIn("@copper", plain)
        self.assertNotIn("content.items.copper", plain)

        ca = mlog.decompile(code, content_aware=True)
        self.assertIsInstance(ca, str)
        self.assertIn("content.items.copper", ca)

        text_sm, sm = mlog.decompile(code, return_source_map=True)
        self.assertIsInstance(text_sm, str)
        self.assertIsInstance(sm, mlog.decompiler.SourceMap)
        text_sm2, sm2 = mlog.decompile_with_source_map(code)
        self.assertEqual(text_sm, text_sm2)
        self.assertEqual(len(sm.mappings), len(sm2.mappings))

    def test_content_get_none_vs_require_exception_and_inference_statuses(self) -> None:
        self.assertIsNone(mlog.content.get("definitely-not-a-content-name"))
        with self.assertRaises(mlog.content.UnknownContentError):
            mlog.content.require("definitely-not-a-content-name")
        self.assertTrue(issubclass(mlog.content.UnknownContentError, KeyError))

        # Distinguish RESOLVED vs AMBIGUOUS vs UNRESOLVED in dataflow records
        src = (
            "from mlog import content, ubind\n"
            "a = content.units.flare\n"
            "ubind(a)\n"
            "if '@flag':\n"
            "    b = content.units.dagger\n"
            "else:\n"
            "    b = content.units.nova\n"
            "ubind(b)\n"
            "c = unknown_runtime_var\n"
            "ubind(c)\n"
        )
        rep = mlog.analyze_content(src, filename="statuses.py", dataflow=True)
        statuses = {rec.status for rec in rep.inference_records}
        self.assertEqual(
            statuses,
            {
                mlog.InferenceStatus.RESOLVED,
                mlog.InferenceStatus.AMBIGUOUS,
                mlog.InferenceStatus.UNRESOLVED,
            },
        )
        ubind_records = [r for r in rep.inference_records if r.location.opcode == "ubind"]
        self.assertEqual(len(ubind_records), 3)
        self.assertEqual(ubind_records[0].status, mlog.InferenceStatus.RESOLVED)
        self.assertEqual(ubind_records[1].status, mlog.InferenceStatus.AMBIGUOUS)
        self.assertEqual(ubind_records[2].status, mlog.InferenceStatus.UNRESOLVED)

    def test_validation_report_and_explain_structures(self) -> None:
        val = mlog.validate_content("ubind @copper\nsensor x core1 @modded-token\n", filename="v.mlog")
        self.assertIsInstance(val, mlog.ContentValidationReport)
        self.assertFalse(val.is_valid)
        self.assertTrue(val.has_errors)
        self.assertEqual([d.code for d in val.errors], ["MLOG-C001"])
        self.assertEqual([d.code for d in val.warnings], ["MLOG-C010"])
        parsed_json = json.loads(val.to_json(include_explanations=True))
        self.assertIn("summary", parsed_json)
        self.assertIn("diagnostics", parsed_json)
        self.assertIn("explanations", parsed_json)
        md = val.to_markdown(include_explanations=True)
        self.assertIn("MLOG-C001", md)
        self.assertIn("## Explanations", md)

        trace = val.trace()
        self.assertIsInstance(trace, mlog.AnalysisTrace)
        self.assertEqual(len(trace.diagnostic_explanations), len(val.diagnostics))

    def test_invalid_inputs_and_cache_options_raise_expected_exceptions(self) -> None:
        with self.assertRaises(ValueError):
            mlog.analyze_content("x = 1", mode="invalid_mode")
        with self.assertRaises(ValueError):
            mlog.validate_content("x = 1", mode="invalid_mode")
        with self.assertRaises(ValueError):
            mlog.CacheOptions(backend="unknown")
        with self.assertRaises(ValueError):
            mlog.CacheOptions(lock_timeout=-1.0)
        with self.assertRaises(TypeError):
            mlog.content_cache.resolve_cache_arg("bad")  # type: ignore[arg-type]


class TestCliContracts(unittest.TestCase):
    """Verify CLI subcommands, arguments, exit codes, and JSON/Markdown output."""

    def test_cli_help_lists_all_four_subcommands(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "mlog", "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("{compile, decompile, analyze, validate}", proc.stdout)
        for cmd in ("compile", "decompile", "analyze", "validate"):
            self.assertIn(cmd, proc.stdout)

    def test_cli_exit_codes_and_output_formats(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mlog_cli_contract_") as tmp:
            root = Path(tmp)
            good_py = root / "good.py"
            good_py.write_text(
                "from mlog import content, ubind\nubind(content.units.flare)\n",
                encoding="utf-8",
            )
            bad_mlog = root / "bad.mlog"
            bad_mlog.write_text("ubind @copper\n", encoding="utf-8")

            # analyze: normal -> 0, json valid
            good_json = root / "good.json"
            rc_ok = mlog.main(["analyze", str(good_py), "--format", "json", "-o", str(good_json)])
            self.assertEqual(rc_ok, 0)
            self.assertIn("dependencies", json.loads(good_json.read_text(encoding="utf-8")))

            # analyze with --fail-on-unknown on mismatch -> 2
            out_json = root / "analyze.json"
            rc_unk = mlog.main([
                "analyze",
                str(bad_mlog),
                "--format",
                "json",
                "--fail-on-unknown",
                "-o",
                str(out_json),
            ])
            self.assertEqual(rc_unk, 2)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertIn("summary", payload)
            self.assertIn("dependencies", payload)
            self.assertIn("unknown_by_file", payload)

            # validate with --fail-on error -> 2, --fail-on none -> 0
            out_val = root / "validate.json"
            rc_err = mlog.main([
                "validate",
                str(bad_mlog),
                "--format",
                "json",
                "--explain",
                "--cache",
                "--cache-dir",
                str(root / ".cache"),
                "--fail-on",
                "error",
                "-o",
                str(out_val),
            ])
            self.assertEqual(rc_err, 2)
            vpayload = json.loads(out_val.read_text(encoding="utf-8"))
            self.assertIn("diagnostics", vpayload)
            self.assertIn("explanations", vpayload)
            self.assertEqual(vpayload["diagnostics"][0]["code"], "MLOG-C001")

            rc_none = mlog.main([
                "validate",
                str(bad_mlog),
                "--fail-on",
                "none",
                "-o",
                str(root / "validate_none.md"),
            ])
            self.assertEqual(rc_none, 0)

            # missing target -> exit 1
            self.assertEqual(mlog.main(["analyze", str(root / "missing")]), 1)
            self.assertEqual(mlog.main(["validate", str(root / "missing")]), 1)

            # compile & decompile error -> exit 1
            self.assertEqual(mlog.main(["compile", str(root / "missing.py"), "--no-clipboard"]), 1)
            self.assertEqual(mlog.main(["decompile", str(root / "missing.mlog")]), 1)

            # compile --no-functions rejects def -> exit 1
            fn_py = root / "fn.py"
            fn_py.write_text("def f(x):\n    return x + 1\ny = f(2)\n", encoding="utf-8")
            self.assertEqual(mlog.main(["compile", str(fn_py), "--no-clipboard"]), 0)
            self.assertEqual(mlog.main(["compile", str(fn_py), "--no-functions", "--no-clipboard"]), 1)


class TestPython39AstCompatibility(unittest.TestCase):
    """Verify AST handling guards against Python 3.9/3.10 missing node types."""

    def test_no_unguarded_python310_ast_attributes_in_mlog_package(self) -> None:
        mlog_dir = Path(__file__).resolve().parent.parent / "mlog"
        py310_only_attrs = {
            "Match",
            "match_case",
            "MatchValue",
            "MatchSingleton",
            "MatchSequence",
            "MatchMapping",
            "MatchClass",
            "MatchStar",
            "MatchAs",
            "MatchOr",
            "TryStar",
            "TypeAlias",
        }
        violations = []

        def _is_hasattr_guard(test_node: ast.AST, attr_name: str) -> bool:
            for sub in ast.walk(test_node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id == "hasattr"
                    and len(sub.args) == 2
                    and isinstance(sub.args[0], ast.Name)
                    and sub.args[0].id == "ast"
                    and isinstance(sub.args[1], ast.Constant)
                    and sub.args[1].value == attr_name
                ):
                    return True
            return False

        def _scan(node: ast.AST, file_path: Path, guarded: frozenset[str]) -> None:
            if isinstance(node, ast.If):
                extra = {
                    attr
                    for attr in py310_only_attrs
                    if _is_hasattr_guard(node.test, attr)
                }
                for child_stmt in node.body:
                    _scan(child_stmt, file_path, guarded | extra)
                for child_stmt in node.orelse:
                    _scan(child_stmt, file_path, guarded)
                return
            if isinstance(node, ast.IfExp):
                extra = {
                    attr
                    for attr in py310_only_attrs
                    if _is_hasattr_guard(node.test, attr)
                }
                _scan(node.body, file_path, guarded | extra)
                _scan(node.orelse, file_path, guarded)
                return
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "ast"
                and node.attr in py310_only_attrs
                and node.attr not in guarded
            ):
                violations.append((str(file_path), node.lineno, node.attr))
            for child_node in ast.iter_child_nodes(node):
                _scan(child_node, file_path, guarded)

        for py_file in sorted(mlog_dir.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            _scan(tree, py_file, frozenset())
        self.assertEqual(violations, [], f"Found unguarded Python 3.10+ ast attrs: {violations}")


class TestTypingContractForNewPublicApis(unittest.TestCase):
    """Verify mypy accepts all public content, analyzer, validator, explain, and cache APIs."""

    def test_mypy_accepts_all_public_apis(self) -> None:
        mypy_bin = shutil.which("mypy")
        if not mypy_bin:
            self.skipTest("mypy is not installed")

        repo_root = str(Path(__file__).resolve().parent.parent)
        sample = """\
from pathlib import Path
from typing import Dict, Tuple
import mlog
from mlog import (
    AnalysisCache,
    AnalysisOptions,
    AnalysisTrace,
    CacheOptions,
    CacheStats,
    CallGraph,
    ContentDependencyReport,
    ContentDiagnostic,
    ContentValidationReport,
    DiagnosticExplanation,
    DiagnosticSeverity,
    InferenceExplanation,
    ProjectContentReport,
    ProjectValidationReport,
    analyze_content,
    analyze_project,
    build_analysis_trace,
    build_call_graph,
    build_project_call_graph,
    compile_py,
    content,
    decompile,
    decompile_with_source_map,
    explain_diagnostic,
    explain_inference,
    validate_content,
    validate_project,
)
from mlog.content import BlockDef, ItemDef, UnitDef, blocks, items, units

rep: ContentDependencyReport = analyze_content("sensor x core1 @copper", dataflow=True)
proj: ProjectContentReport = analyze_project(
    Path("."),
    options=AnalysisOptions(dataflow=True, explain=True, interprocedural=True),
    cache=CacheOptions(persist=False),
)
val: ContentValidationReport = validate_content("ubind @copper")
pval: ProjectValidationReport = validate_project(".", cache=AnalysisCache(persist=False))
cg: CallGraph = build_call_graph("def f():\\n    pass\\n")
pcg: CallGraph = build_project_call_graph({"a.py": "def f():\\n    pass\\n"})
trace: AnalysisTrace = build_analysis_trace(pval)
if rep.inference_records:
    ie: InferenceExplanation = explain_inference(rep.inference_records[0])
if val.diagnostics:
    de: DiagnosticExplanation = explain_diagnostic(val.diagnostics[0], val)
    sev: DiagnosticSeverity = val.diagnostics[0].severity
copper: ItemDef = items.copper
duo: BlockDef = blocks.turret.duo
flare: UnitDef = units.air.flare
"""
        with tempfile.TemporaryDirectory(prefix="mlog_api_mypy_") as tmpdir:
            test_py = os.path.join(tmpdir, "check_public_apis.py")
            with open(test_py, "w", encoding="utf-8") as f:
                f.write(sample)
            env = os.environ.copy()
            env["PYTHONPATH"] = repo_root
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
                f"mypy public API check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )


if __name__ == "__main__":
    unittest.main()

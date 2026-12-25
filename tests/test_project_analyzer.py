"""Tests for project-wide Content Dependency Analysis and CLI 'analyze'."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mlog.content_analyzer as content_analyzer_mod
from mlog import (
    AnalysisCache,
    ProjectContentReport,
    ProjectDependencyGraph,
    analyze_project,
    validate_project,
)
from mlog.content import ContentType, content
from tests._mypy_helper import mypy_cmd


class TestProjectContentAnalyzer(unittest.TestCase):
    """Verify project discovery, aggregation, dependency graph, CLI, and typing."""

    def _create_sample_project(self, root: Path) -> None:
        (root / "miner.py").write_text(
            "from mlog import sensor, ubind, ulocate\n"
            "from mlog.content import items, units\n"
            "ubind(units.air.flare)\n"
            'c = sensor("core1", items.copper)\n'
            "ox, oy, f = ulocate.ore(items.copper)\n",
            encoding="utf-8",
        )
        sub = root / "turrets"
        sub.mkdir()
        (sub / "defense.mlog").write_text(
            "setblock block @duo 10 20 @sharded 0\n"
            "sensor c core1 @copper\n"
            "set custom @modded-turret\n",
            encoding="utf-8",
        )
        # Excluded directories must be ignored
        for ignored in ("__pycache__", ".git", "build", "dist", "node_modules"):
            d = root / ignored
            d.mkdir()
            (d / "ignored.py").write_text("from mlog import ubind\nfrom mlog.content import units\nubind(units.ground.dagger)\n", encoding="utf-8")
        # Non-mlog / unrelated text file must be ignored by directory scan
        (root / "notes.txt").write_text("@silicon @thorium\n", encoding="utf-8")

    def test_recursive_mixed_project_aggregation_and_graph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_project(root)

            report = analyze_project(root)
            self.assertIsInstance(report, ProjectContentReport)
            self.assertEqual(report.total_files, 2)
            self.assertEqual(set(report.files), {"miner.py", "turrets/defense.mlog"})
            self.assertEqual(report.total_skipped, 0)

            # Shared dependency: copper is in both miner.py (2x) and turrets/defense.mlog (1x)
            shared = report.shared_dependencies
            self.assertEqual(len(shared), 1)
            self.assertEqual(shared[0].name, "copper")
            self.assertEqual(shared[0].file_count, 2)
            self.assertEqual(shared[0].total_count, 3)
            self.assertTrue(shared[0].is_shared)
            self.assertEqual(shared[0].files, ("miner.py", "turrets/defense.mlog"))

            # Unknown grouped by file
            self.assertEqual(set(report.unknown_by_file.keys()), {"turrets/defense.mlog"})
            self.assertEqual(report.unknown_by_file["turrets/defense.mlog"][0].token, "@modded-turret")

            # Graph queries
            graph = report.graph
            self.assertIsInstance(graph, ProjectDependencyGraph)
            self.assertEqual(report.files_using(content.items.copper), ("miner.py", "turrets/defense.mlog"))
            self.assertEqual(report.files_using("@duo"), ("turrets/defense.mlog",))
            self.assertEqual(report.files_using("flare", category=ContentType.UNIT), ("miner.py",))
            self.assertEqual({c.name for c in graph.contents_for_file("miner.py")}, {"copper", "flare"})
            self.assertEqual(len(graph.unknowns_for_file("turrets/defense.mlog")), 1)
            self.assertEqual({c.name for c in graph.contents_in_category(ContentType.BLOCK)}, {"duo"})

            # Ignored dirs did not leak dagger
            self.assertEqual(report.files_using("dagger"), ())

            # Serialization
            parsed = json.loads(report.to_json())
            self.assertEqual(parsed["summary"]["total_files"], 2)
            self.assertEqual(parsed["summary"]["total_shared_dependencies"], 1)
            self.assertIn("copper", parsed["shared_dependencies"])
            md = report.to_markdown()
            self.assertIn("# Project Content Dependency Report", md)
            self.assertIn("`copper`", md)
            self.assertIn("`@modded-turret`", md)

    def test_non_recursive_and_explicit_collection_and_skipped_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_project(root)
            bad_py = root / "broken.py"
            bad_py.write_text("def broken(:\n", encoding="utf-8")
            unsupported = root / "readme.md"
            unsupported.write_text("# hi\n", encoding="utf-8")

            non_rec = analyze_project(root, recursive=False)
            self.assertEqual(non_rec.files, ("miner.py",))
            self.assertEqual(non_rec.total_skipped, 1)
            self.assertEqual(non_rec.skipped_files[0].reason, "parse_error")

            # Explicit collection with missing, unsupported, and valid files
            explicit = analyze_project([root / "miner.py", root / "turrets" / "defense.mlog", unsupported, root / "missing.py"])
            self.assertEqual(explicit.total_files, 2)
            self.assertEqual(explicit.total_skipped, 2)
            reasons = {sf.reason for sf in explicit.skipped_files}
            self.assertEqual(reasons, {"unsupported_extension", "not_found"})

    def test_empty_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rep = analyze_project(tmp)
            self.assertEqual(rep.total_files, 0)
            self.assertEqual(rep.total_dependencies, 0)
            self.assertEqual(rep.total_unknown, 0)
            self.assertEqual(rep.total_skipped, 0)
            self.assertEqual(json.loads(rep.to_json())["summary"]["total_files"], 0)

    def test_cli_analyze_subcommand(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_sample_project(root)
            out_json = root / "report.json"

            # JSON output + fail-on-unknown exit code 2
            res_fail = subprocess.run(
                [sys.executable, "-m", "mlog", "analyze", str(root), "--format", "json", "-o", str(out_json), "--fail-on-unknown"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_fail.returncode, 2, res_fail.stderr)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["summary"]["total_unknown"], 1)

            # Non-recursive (no turrets/defense.mlog, so 0 unknown -> exit 0)
            res_ok = subprocess.run(
                [sys.executable, "-m", "mlog", "analyze", str(root), "--no-recursive", "--fail-on-unknown"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertIn("# Project Content Dependency Report", res_ok.stdout)

            # Missing target -> exit 1
            res_missing = subprocess.run(
                [sys.executable, "-m", "mlog", "analyze", str(root / "does_not_exist")],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_missing.returncode, 1)

    def test_skipped_file_distinguishes_parse_error_from_analysis_error(self) -> None:
        """Syntax/MLog parse failures use 'parse_error'; internal analyzer errors use 'analysis_error'."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "good.py").write_text(
                'from mlog import sensor\nx = sensor("core1", "@copper")\n',
                encoding="utf-8",
            )
            (root / "bad_py.py").write_text("def broken(:\n", encoding="utf-8")
            (root / "bad_mlog.mlog").write_text('print "unterminated\n', encoding="utf-8")
            (root / "boom.mlog").write_text("sensor x core1 @lead\n", encoding="utf-8")

            orig_analyze = content_analyzer_mod.analyze_content

            def _flaky_analyze(source: str, **kwargs):
                if str(kwargs.get("filename", "")).endswith("boom.mlog"):
                    raise RuntimeError("simulated internal analyzer failure")
                return orig_analyze(source, **kwargs)

            with mock.patch.object(
                content_analyzer_mod, "analyze_content", side_effect=_flaky_analyze
            ):
                combos = [
                    ("plain", analyze_project(root)),
                    ("cached", analyze_project(root, cache=AnalysisCache(persist=False))),
                    ("interproc", analyze_project(root, interprocedural=True)),
                    (
                        "interproc_cached",
                        analyze_project(
                            root,
                            interprocedural=True,
                            cache=AnalysisCache(persist=False),
                        ),
                    ),
                ]
                val_report = validate_project(root)

            for label, report in combos:
                with self.subTest(mode=label):
                    self.assertEqual(report.files, ("good.py",))
                    by_path = {sf.path: sf for sf in report.skipped_files}
                    self.assertEqual(set(by_path.keys()), {"bad_py.py", "bad_mlog.mlog", "boom.mlog"})
                    self.assertEqual(by_path["bad_py.py"].reason, "parse_error")
                    self.assertEqual(by_path["bad_mlog.mlog"].reason, "parse_error")
                    self.assertEqual(by_path["boom.mlog"].reason, "analysis_error")
                    self.assertIn("RuntimeError", by_path["boom.mlog"].message)
                    self.assertIn("simulated internal analyzer failure", by_path["boom.mlog"].message)

            val_by_path = {sf.path: sf for sf in val_report.project_report.skipped_files}
            self.assertEqual(val_by_path["bad_py.py"].reason, "parse_error")
            self.assertEqual(val_by_path["bad_mlog.mlog"].reason, "parse_error")
            self.assertEqual(val_by_path["boom.mlog"].reason, "analysis_error")

    def test_mypy_and_pyright_project_analyzer_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        sample = """\
from mlog import ProjectContentReport, analyze_project

rep: ProjectContentReport = analyze_project(".")
shared = rep.shared_dependencies
files = rep.files_using("copper")
md: str = rep.to_markdown()
js: str = rep.to_json()
"""
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "check_proj.py"
            f.write_text(sample, encoding="utf-8")

            mypy_res = subprocess.run(
                [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", str(f)],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

            pyright_bin = shutil.which("pyright")
            if pyright_bin:
                pr_res = subprocess.run(
                    [pyright_bin, str(f)],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(pr_res.returncode, 0, pr_res.stdout + pr_res.stderr)


if __name__ == "__main__":
    unittest.main()

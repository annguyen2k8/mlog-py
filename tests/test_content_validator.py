"""Tests for static Content Intelligence & Validation (mlog.content_validator and CLI)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import (
    ContentValidationReport,
    DiagnosticSeverity,
    ProjectValidationReport,
    analyze_content,
    analyze_project,
    main as cli_main,
    validate_content,
    validate_project,
)
from tests._mypy_helper import mypy_cmd


class TestContentValidator(unittest.TestCase):
    def test_definite_invalid_dsl_references_and_categories(self) -> None:
        source = """\
from mlog import Items, content, ubind

ubind(content.items.not_a_real_item)
x = Items.NONEXISTENT
y = content.not_a_category.copper
"""
        report = validate_content(source, filename="bad_dsl.py")
        self.assertIsInstance(report, ContentValidationReport)
        self.assertFalse(report.is_valid)
        self.assertTrue(report.has_errors)

        c003 = report.by_code("MLOG-C003")
        c002 = report.by_code("MLOG-C002")
        self.assertEqual(len(c003), 2)
        self.assertEqual(len(c002), 1)
        self.assertEqual(c003[0].line, 3)
        self.assertEqual(c003[1].line, 4)
        self.assertEqual(c002[0].line, 5)
        self.assertEqual(c002[0].severity, DiagnosticSeverity.ERROR)

    def test_category_mismatch_python_and_mlog(self) -> None:
        py_src = """\
from mlog import content, status, ubind

ubind(content.items.copper)
status.apply("@unit", content.items.coal, 5)
"""
        py_rep = validate_content(py_src, filename="mismatch.py")
        self.assertFalse(py_rep.is_valid)
        mismatches = py_rep.by_code("MLOG-C001")
        self.assertEqual(len(mismatches), 2)
        self.assertEqual(mismatches[0].line, 3)
        self.assertEqual(mismatches[0].location.opcode, "ubind")
        self.assertEqual(mismatches[1].line, 4)

        mlog_src = """\
ubind @copper
lookup bad_cat out 0
"""
        mlog_rep = validate_content(mlog_src, filename="mismatch.mlog")
        self.assertFalse(mlog_rep.is_valid)
        self.assertEqual(len(mlog_rep.by_code("MLOG-C001")), 1)
        self.assertEqual(mlog_rep.by_code("MLOG-C001")[0].location.address, 0)
        self.assertEqual(len(mlog_rep.by_code("MLOG-C002")), 1)
        self.assertEqual(mlog_rep.by_code("MLOG-C002")[0].location.address, 1)

    def test_unknown_and_modded_tokens_are_warnings_not_errors(self) -> None:
        mlog_src = """\
ubind @modded-custom-drone
sensor x cell1 @coppr
"""
        report = validate_content(mlog_src, filename="modded.mlog")
        self.assertTrue(report.is_valid)
        self.assertEqual(len(report.errors), 0)
        warnings = report.by_code("MLOG-C010")
        self.assertEqual(len(warnings), 2)
        self.assertEqual(warnings[0].severity, DiagnosticSeverity.WARNING)
        self.assertIn("@copper", warnings[1].suggestion or "")

    def test_relationship_aware_warnings_and_info(self) -> None:
        src = """\
from mlog import content, status, ubind, ucontrol

ubind(content.units.flare)
status.apply("@unit", content.status_effects.burning, 5)
status.apply("@unit", content.status_effects.wet, 5)
status.apply("@unit", content.status_effects.tarred, 5)
ucontrol.build(10, 10, content.blocks.world_processor, 0, 0)
x = content.liquids.water
y = content.blocks.duo
z = content.items.copper
w = content.blocks.scatter
"""
        report = validate_content(src, filename="rels.py")
        # No definite errors, only warnings + informational relationship notes
        self.assertTrue(report.is_valid)
        self.assertEqual(len(report.by_code("MLOG-C011")), 1)  # ucontrol.build world-processor
        self.assertEqual(len(report.by_code("MLOG-C012")), 1)  # burning + wet opposites
        self.assertGreaterEqual(len(report.by_code("MLOG-C020")), 1)  # burning + tarred affinity
        self.assertGreaterEqual(len(report.by_code("MLOG-C021")), 1)  # water -> wet
        self.assertGreaterEqual(len(report.by_code("MLOG-C022")), 1)  # duo requires copper
        self.assertGreaterEqual(len(report.by_code("MLOG-C023")), 1)  # duo -> scatter tech tree

    def test_no_false_positive_on_setblock_environment_or_same_planet(self) -> None:
        src = """\
from mlog import content, setblock

setblock(1, content.blocks.air, 0, 0, content.teams.sharded, 0)
x = content.items.copper
y = content.items.graphite
z = content.blocks.duo
"""
        report = validate_content(src, filename="clean.py")
        self.assertTrue(report.is_valid)
        self.assertEqual(len(report.errors), 0)
        self.assertEqual(len(report.warnings), 0)

    def test_mixed_planet_warning_single_file_and_project(self) -> None:
        mixed_src = """\
from mlog import content
a = content.items.copper
b = content.items.beryllium
"""
        rep = validate_content(mixed_src, filename="mixed.py")
        self.assertTrue(rep.is_valid)
        self.assertEqual(len(rep.by_code("MLOG-C013")), 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "serpulo.py").write_text("from mlog import content\na = content.items.copper\n", encoding="utf-8")
            (root / "erekir.py").write_text("from mlog import content\nb = content.items.beryllium\n", encoding="utf-8")
            proj_rep = validate_project(root)
            self.assertIsInstance(proj_rep, ProjectValidationReport)
            self.assertTrue(proj_rep.is_valid)
            self.assertEqual(len(proj_rep.by_code("MLOG-C015")), 1)

    def test_filtering_and_serialization(self) -> None:
        src = """\
from mlog import content, ubind
ubind(content.items.copper)
x = content.items.copper
y = content.blocks.duo
"""
        rep = validate_content(src, filename="filter.py")
        self.assertGreaterEqual(len(rep.filter(min_severity="error")), 1)
        self.assertEqual(
            len(rep.filter(min_severity=DiagnosticSeverity.INFO)),
            len(rep.diagnostics),
        )
        parsed = json.loads(rep.to_json(min_severity="error"))
        self.assertEqual(len(parsed["diagnostics"]), len(rep.errors))
        md = rep.to_markdown()
        self.assertIn("Content Validation Report", md)
        self.assertIn("MLOG-C001", md)

    def test_existing_analyzer_compatibility(self) -> None:
        src = "ubind @copper\n"
        dep_rep = analyze_content(src, filename="compat.mlog")
        val_rep = validate_content(src, filename="compat.mlog")
        self.assertEqual(dep_rep.total_unknown, val_rep.dependency_report.total_unknown)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.mlog"
            p.write_text(src, encoding="utf-8")
            proj_dep = analyze_project(tmp)
            proj_val = validate_project(tmp)
            self.assertEqual(proj_dep.total_files, proj_val.project_report.total_files)

    def test_cli_validate_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "err.mlog").write_text("ubind @copper\n", encoding="utf-8")
            (root / "warn.mlog").write_text("ubind @modded-unit\n", encoding="utf-8")
            out_json = root / "report.json"

            # Default --fail-on error -> exit 2 on err.mlog
            rc_err = cli_main(["validate", str(root), "--format", "json", "-o", str(out_json)])
            self.assertEqual(rc_err, 2)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(data["summary"]["is_valid"])

            # --fail-on none -> exit 0
            rc_none = cli_main(["validate", str(root), "--fail-on", "none", "--severity", "warning"])
            self.assertEqual(rc_none, 0)

            # warn.mlog only: --fail-on error -> 0, --fail-on warning -> 2
            rc_w_ok = cli_main(["validate", str(root / "warn.mlog"), "--fail-on", "error"])
            self.assertEqual(rc_w_ok, 0)
            rc_w_fail = cli_main(["validate", str(root / "warn.mlog"), "--fail-on", "warning"])
            self.assertEqual(rc_w_fail, 2)

            # Missing target -> exit 1
            rc_missing = cli_main(["validate", str(root / "does_not_exist")])
            self.assertEqual(rc_missing, 1)

    def test_mypy_and_pyright_content_validator_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        targets = [
            repo_root / "mlog" / "content_validator.py",
            repo_root / "examples" / "content_validation.py",
        ]
        for f in targets:
            mypy_res = subprocess.run(
                [*mypy_cmd(sys.executable, "-m", "mypy"), "--follow-imports=silent", str(f)],
                capture_output=True,
                text=True,
                cwd=str(repo_root),
                check=False,
            )
            self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

            pyright_bin = shutil.which("pyright")
            if pyright_bin:
                pr_res = subprocess.run(
                    [pyright_bin, str(f)],
                    capture_output=True,
                    text=True,
                    cwd=str(repo_root),
                    check=False,
                )
                self.assertEqual(pr_res.returncode, 0, pr_res.stdout + pr_res.stderr)


if __name__ == "__main__":
    unittest.main()

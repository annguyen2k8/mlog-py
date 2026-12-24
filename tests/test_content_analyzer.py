"""Tests for the static Mindustry Content Dependency Analyzer."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mlog import (
    ContentDependency,
    ContentDependencyReport,
    ContentReferenceLocation,
    UnknownContentReference,
    analyze_content,
    compile_py,
)
from mlog.content import ContentType
from tests._mypy_helper import mypy_cmd


class TestContentDependencyAnalyzer(unittest.TestCase):
    """Verify Python DSL and .mlog content dependency discovery, diagnostics, and serialization."""

    def test_python_dsl_analysis_all_categories_and_duplicates(self) -> None:
        source = """\
from mlog import (
    sensor, ubind, ucontrol, ulocate, setblock, spawn, status, weathersense,
    TileLayer, Items,
)
from mlog.content import content, items, blocks, units

ubind(units.air.flare)
c1 = sensor("core1", items.copper)
c2 = sensor("core2", Items.COPPER)
l1 = sensor("tank1", content.liquids.water)
setblock(TileLayer.BLOCK, blocks.turret.duo, 10, 20, content.teams.sharded)
u = spawn(content.units.ground.dagger, 1, 2, 0, content.teams.crux)
status.apply(u, content.status_effects.burning, 5)
r = weathersense(content.weathers.rain)
ox, oy, found = ulocate.ore(content.items.copper)
ucontrol.build(ox, oy, blocks.distribution.conveyor, 0, content.items.silicon)
"""
        report = analyze_content(source, filename="sample.py")
        self.assertIsInstance(report, ContentDependencyReport)
        self.assertEqual(report.source_kind, "python")
        self.assertEqual(report.total_unknown, 0)

        # Duplicate references to copper: lines 9, 10, 15 -> count 3
        copper_deps = [d for d in report.items if d.name == "copper"]
        self.assertEqual(len(copper_deps), 1)
        self.assertEqual(copper_deps[0].count, 3)
        self.assertEqual(copper_deps[0].token, "@copper")
        self.assertEqual(copper_deps[0].logic_id, 0)
        self.assertEqual([loc.line for loc in copper_deps[0].locations], [8, 9, 15])

        self.assertEqual({d.name for d in report.items}, {"copper", "silicon"})
        self.assertEqual({d.name for d in report.blocks}, {"duo", "conveyor"})
        self.assertEqual({d.name for d in report.units}, {"flare", "dagger"})
        self.assertEqual({d.name for d in report.liquids}, {"water"})
        self.assertEqual({d.name for d in report.status_effects}, {"burning"})
        self.assertEqual({d.name for d in report.teams}, {"sharded", "crux"})
        self.assertEqual({d.name for d in report.weathers}, {"rain"})
        self.assertEqual(report.total_dependencies, 11)
        self.assertEqual(report.total_references, 13)

    def test_mlog_analysis_and_source_locations(self) -> None:
        mlog_text = (
            "# Header comment with @copper @duo\n"
            "ubind @flare\n"
            "sensor hp core1 @copper\n"
            "sensor liq tank1 @water\n"
            "setblock block @duo 10 20 @sharded 0\n"
            "status false @status-burning u 5\n"
            "weathersense raining @rain\n"
            "sensor total core1 @copper\n"
        )
        report = analyze_content(mlog_text, filename="turret.mlog")
        self.assertEqual(report.source_kind, "mlog")
        self.assertEqual(report.total_unknown, 0)

        copper = next(d for d in report.items if d.name == "copper")
        self.assertEqual(copper.count, 2)
        self.assertEqual([loc.line for loc in copper.locations], [3, 8])
        self.assertEqual([loc.address for loc in copper.locations], [1, 6])
        self.assertEqual([loc.opcode for loc in copper.locations], ["sensor", "sensor"])

        self.assertEqual(len(report.blocks), 1)
        self.assertEqual(report.blocks[0].name, "duo")
        self.assertEqual(len(report.units), 1)
        self.assertEqual(report.units[0].name, "flare")
        self.assertEqual(len(report.teams), 1)
        self.assertEqual(report.teams[0].name, "sharded")
        self.assertEqual(len(report.liquids), 1)
        self.assertEqual(len(report.status_effects), 1)
        self.assertEqual(len(report.weathers), 1)

    def test_string_literal_and_builtin_false_positives_excluded(self) -> None:
        mlog_text = (
            'print "@copper"\n'
            'print "Items.COPPER"\n'
            'control config sorter1 "@duo" 0 0 0\n'
            'sensor hp @this @health\n'
            'sensor items @unit @totalItems\n'
            'draw print 10 10 @center 0 0 0\n'
        )
        mlog_report = analyze_content(mlog_text, mode="mlog")
        self.assertEqual(mlog_report.total_dependencies, 0)
        self.assertEqual(mlog_report.total_unknown, 0)

        py_text = """\
from mlog import print, sensor, Vars
# @copper @flare
msg = "@copper"
print("@duo")
hp = sensor(Vars.this, "@health")
"""
        py_report = analyze_content(py_text, mode="python")
        self.assertEqual(py_report.total_dependencies, 0)
        self.assertEqual(py_report.total_unknown, 0)

    def test_unknown_modded_mismatched_and_ambiguous_tokens(self) -> None:
        mlog_text = (
            "ubind @modded-drone\n"
            "sensor x core1 @modded-drone\n"
            "ubind @copper\n"
        )
        report = analyze_content(mlog_text, mode="mlog")
        self.assertEqual(report.total_dependencies, 0)
        self.assertEqual(report.total_unknown, 2)

        by_tok = {u.token: u for u in report.unknown_references}
        self.assertEqual(by_tok["@modded-drone"].reason, "unknown_token")
        self.assertEqual(by_tok["@modded-drone"].count, 2)
        self.assertEqual(by_tok["@copper"].reason, "category_mismatch")
        self.assertEqual(by_tok["@copper"].count, 1)

        with patch(
            "mlog.content_analyzer._get_token_index",
            return_value={"@ambig": (
                analyze_content("ubind @flare\n", mode="mlog").units[0].content,
                analyze_content("sensor x c @copper\n", mode="mlog").items[0].content,
            )},
        ):
            ambig_report = analyze_content("set x @ambig\n", mode="mlog")
            self.assertEqual(ambig_report.total_unknown, 1)
            self.assertEqual(ambig_report.unknown_references[0].reason, "ambiguous_token")
            self.assertEqual(len(ambig_report.unknown_references[0].candidates), 2)

    def test_python_and_compiled_mlog_consistency(self) -> None:
        py_source = """\
from mlog import sensor, ubind, control
from mlog.content import content

ubind(content.units.air.flare)
c = sensor("core1", content.items.copper)
control.config("sorter1", content.items.silicon)
"""
        compiled_mlog = compile_py(py_source).mlog
        py_report = analyze_content(py_source, mode="python")
        mlog_report = analyze_content(compiled_mlog, mode="mlog")

        self.assertEqual(
            {(d.category, d.name, d.count) for d in py_report.dependencies},
            {(d.category, d.name, d.count) for d in mlog_report.dependencies},
        )

    def test_json_and_markdown_serialization(self) -> None:
        report = analyze_content("ubind @flare\nsensor x core1 @copper\nset y @custom-ore\n", mode="mlog")
        payload = json.loads(report.to_json())
        self.assertEqual(payload["summary"]["source_kind"], "mlog")
        self.assertEqual(payload["summary"]["total_dependencies"], 2)
        self.assertEqual(payload["summary"]["total_unknown"], 1)

        md = report.to_markdown()
        self.assertIn("# Content Dependency Report", md)
        self.assertIn("`copper`", md)
        self.assertIn("`@custom-ore`", md)

    def test_mypy_and_pyright_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        sample = """\
from mlog import ContentDependencyReport, analyze_content

report: ContentDependencyReport = analyze_content("ubind @flare\\n", mode="mlog")
items = report.items
summary = report.summary
md: str = report.to_markdown()
js: str = report.to_json()
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "check_analyzer.py"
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

"""Tests for dataflow-aware static Content Analysis and Validation."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import (
    AnalysisOptions,
    analyze_content,
    analyze_project,
    main as cli_main,
    validate_content,
    validate_project,
)
from tests._mypy_helper import mypy_cmd


class TestDataflowContentAnalysis(unittest.TestCase):
    def test_direct_assignment_alias_chain_and_backward_compat(self) -> None:
        src = """\
from mlog import Items, content, sensor, ubind

u = content.units.flare
alias_u = u
ubind(alias_u)
item_ref = Items.COPPER
sensor("core1", item_ref)
"""
        # Default (dataflow=False) preserves exact legacy behavior: only direct attrs count once
        legacy_dep = analyze_content(src, filename="alias.py")
        self.assertFalse(legacy_dep.dataflow_enabled)
        self.assertEqual(legacy_dep.total_unresolved, 0)
        flare_legacy = next(d for d in legacy_dep.units if d.name == "flare")
        self.assertEqual(flare_legacy.count, 1)

        # Dataflow enabled: resolves alias_u at ubind(alias_u) and item_ref at sensor(...)
        df_dep = analyze_content(src, filename="alias.py", dataflow=True)
        self.assertTrue(df_dep.dataflow_enabled)
        flare_df = next(d for d in df_dep.units if d.name == "flare")
        copper_df = next(d for d in df_dep.items if d.name == "copper")
        self.assertEqual([loc.line for loc in flare_df.locations], [3, 5])
        self.assertEqual([loc.line for loc in copper_df.locations], [6, 7])
        self.assertGreaterEqual(len(df_dep.resolved_inferences), 2)

    def test_order_sensitivity_no_use_before_assign_or_after_overwrite(self) -> None:
        src = """\
from mlog import content, sensor, ubind

ubind(u)  # line 3: u is NOT assigned yet -> must be UNRESOLVED
u = content.units.flare
ubind(u)  # line 5: u is flare -> RESOLVED
u = content.items.copper
ubind(u)  # line 7: u reassigned to copper -> category_mismatch!
u = sensor("core1", content.items.lead)
ubind(u)  # line 9: u overwritten by dynamic expr -> must be UNRESOLVED, NOT copper/flare!
"""
        dep = analyze_content(src, filename="order.py", options=AnalysisOptions(dataflow=True))
        # Lines 3 and 9 must be unresolved
        unresolved_lines = sorted(r.location.line for r in dep.unresolved_references)
        self.assertEqual(unresolved_lines, [3, 9])

        # Line 7 must be category_mismatch, and line 9 must NOT trigger category_mismatch
        mismatches = [u for u in dep.unknown_references if u.reason == "category_mismatch"]
        self.assertEqual(len(mismatches), 1)
        self.assertEqual([loc.line for loc in mismatches[0].locations], [7])

        # Validation: unresolved lines do NOT become errors; line 7 is MLOG-C001 error
        val = validate_content(src, filename="order.py", dataflow=True)
        self.assertEqual(len(val.errors), 1)
        self.assertEqual(val.errors[0].code, "MLOG-C001")
        self.assertEqual(val.errors[0].line, 7)

    def test_lexical_scoping_and_function_calls(self) -> None:
        src = """\
from mlog import content, ubind

def bind_target(unit_arg):
    local_tmp = unit_arg
    ubind(local_tmp)

bind_target(content.units.dagger)
bind_target(content.items.copper)
ubind(local_tmp)  # local_tmp must not leak out of bind_target
"""
        val = validate_content(src, filename="scope.py", dataflow=True)
        # bind_target(content.items.copper) triggers MLOG-C001 inside bind_target
        c001 = val.by_code("MLOG-C001")
        self.assertEqual(len(c001), 1)
        self.assertEqual(c001[0].line, 5)
        # local_tmp outside function is unresolved, NOT resolved to dagger/copper
        unresolved_exprs = [r.expression for r in val.dependency_report.unresolved_references]
        self.assertIn("local_tmp", unresolved_exprs)

    def test_integer_and_string_lookups(self) -> None:
        src = """\
from mlog import content, lookup, ubind, ulocate

idx = 0
it = lookup.item(idx)
ulocate.ore(it)

lookup.unit(0, bound_u)
ubind(bound_u)

tm = lookup.team(1)
c_str = content.get("silicon")
ulocate.ore(c_str)

bad_idx = lookup.item(999)
ulocate.ore(bad_idx)
"""
        dep = analyze_content(src, filename="lookups.py", dataflow=True)
        item_names = {d.name for d in dep.items}
        unit_names = {d.name for d in dep.units}
        team_names = {d.name for d in dep.teams}
        self.assertIn("copper", item_names)
        self.assertIn("silicon", item_names)
        self.assertIn("dagger", unit_names)
        self.assertIn("sharded", team_names)

        # Out-of-range lookup is UNRESOLVED, never an Error
        self.assertTrue(any(r.reason == "lookup_out_of_range" for r in dep.unresolved_references))
        val = validate_content(src, filename="lookups.py", dataflow=True)
        self.assertTrue(val.is_valid)

    def test_static_collections_and_mutation_kill(self) -> None:
        src = """\
from mlog import content, ubind, ulocate

pair = (content.items.copper, content.units.flare)
a, b = pair
ulocate.ore(a)
ubind(b)

cfg = {"ore": content.items.lead}
ulocate.ore(cfg["ore"])

arr = [content.units.dagger, content.units.mace]
ubind(arr[1])
arr.append(content.units.reign)
ubind(arr[0])  # mutated list -> must be UNRESOLVED
"""
        dep = analyze_content(src, filename="collections.py", dataflow=True)
        self.assertIn("copper", {d.name for d in dep.items})
        self.assertIn("lead", {d.name for d in dep.items})
        self.assertIn("flare", {d.name for d in dep.units})
        self.assertIn("mace", {d.name for d in dep.units})
        # arr[0] after arr.append(...) is killed -> unresolved at line 14
        self.assertTrue(
            any(r.location.line == 14 and r.expression == "arr[0]" for r in dep.unresolved_references)
        )

    def test_branching_ambiguous_vs_unresolved_and_loops(self) -> None:
        src = """\
from mlog import content, ubind

if "@cond":
    u1 = content.units.dagger
else:
    u1 = content.units.flare
ubind(u1)  # Ambiguous (both valid units) -> INFO MLOG-C025

if "@cond":
    u2 = content.units.dagger
else:
    u2 = content.items.copper
ubind(u2)  # Ambiguous (one incompatible!) -> WARNING MLOG-C016

if "@cond":
    u3 = content.units.dagger
ubind(u3)  # Only one branch assigned -> UNRESOLVED (not Error)

u4 = content.units.flare
while "@cond":
    u4 = content.units.mace
ubind(u4)  # Reassigned inside loop -> killed to UNRESOLVED
"""
        val = validate_content(src, filename="branch.py", dataflow=True)
        self.assertTrue(val.is_valid)
        self.assertEqual(len(val.by_code("MLOG-C025")), 1)
        self.assertEqual(len(val.by_code("MLOG-C016")), 1)
        unresolved_exprs = {r.expression for r in val.dependency_report.unresolved_references}
        self.assertIn("u3", unresolved_exprs)
        self.assertIn("u4", unresolved_exprs)

    def test_dataflow_relationship_validation_and_modded_tokens(self) -> None:
        src = """\
from mlog import content, status, ubind, ucontrol

s1 = content.status_effects.burning
s2 = content.status_effects.wet
status.apply("@unit", s1, 5)
status.apply("@unit", s2, 5)

blk = content.blocks.world_processor
ucontrol.build(10, 10, blk, 0, 0)

modded = "@modded-super-unit"
ubind(modded)
"""
        val = validate_content(src, filename="rel_df.py", dataflow=True)
        self.assertTrue(val.is_valid)  # Modded token and warnings are NOT errors
        self.assertEqual(len(val.by_code("MLOG-C012")), 1)
        self.assertEqual(len(val.by_code("MLOG-C011")), 1)
        self.assertEqual(len(val.by_code("MLOG-C010")), 1)

    def test_mlog_dataflow_aliases_lookup_kills_and_branches(self) -> None:
        mlog_src = """\
set u @flare
set alias_u u
ubind alias_u
lookup item it 0
ulocate ore core true it ox oy found ob
set bad @copper
ubind bad
set k @flare
op add k 1 2
ubind k
jump 13 equal flag 1
set b @dagger
jump 14 always 0 0
set b @flare
ubind b
"""
        val = validate_content(mlog_src, mode="mlog", filename="flow.mlog", dataflow=True)
        dep = val.dependency_report
        self.assertIn("flare", {d.name for d in dep.units})
        self.assertIn("copper", {d.name for d in dep.items})
        # bad=@copper passed to ubind -> MLOG-C001 error
        self.assertEqual(len(val.by_code("MLOG-C001")), 1)
        # k overwritten by op add -> UNRESOLVED
        self.assertTrue(any(r.expression == "k" for r in dep.unresolved_references))
        # b merged across jump branches -> AMBIGUOUS (dagger, flare)
        self.assertEqual(len(dep.ambiguous_references), 1)
        self.assertEqual(
            {c.name for c in dep.ambiguous_references[0].candidates},
            {"dagger", "flare"},
        )

    def test_false_positive_regression_string_and_scalar_props(self) -> None:
        src = """\
from mlog import content, print, ucontrol

msg = "@copper"
print(msg)

lid = content.items.copper.logic_id
ucontrol.build(lid, 10, content.blocks.conveyor, 0, 0)
"""
        val = validate_content(src, filename="no_fp.py", dataflow=True)
        self.assertTrue(val.is_valid)
        self.assertEqual(len(val.errors), 0)
        self.assertEqual(len(val.warnings), 0)
        # msg = "@copper" followed by print(msg) must NOT register copper as a content dep
        self.assertEqual(len(val.dependency_report.items), 1)  # only line 6 content.items.copper.logic_id

    def test_cli_dataflow_flag_and_project_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "script.py").write_text(
                "from mlog import content, ubind\nx = content.items.copper\nubind(x)\n",
                encoding="utf-8",
            )
            # Default CLI (without --dataflow) preserves legacy behavior -> exit 0
            rc_default_val = cli_main(["validate", str(root)])
            self.assertEqual(rc_default_val, 0)

            # With --dataflow -> detects x=copper in ubind(x) -> exit 2
            out_json = root / "val_df.json"
            rc_df_val = cli_main(["validate", str(root), "--dataflow", "--format", "json", "-o", str(out_json)])
            self.assertEqual(rc_df_val, 2)
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(payload["summary"]["is_valid"])
            self.assertEqual(payload["diagnostics"][0]["code"], "MLOG-C001")

            # analyze --dataflow
            ana_json = root / "ana_df.json"
            rc_df_ana = cli_main(["analyze", str(root), "--dataflow", "--format", "json", "-o", str(ana_json)])
            self.assertEqual(rc_df_ana, 0)
            ana_payload = json.loads(ana_json.read_text(encoding="utf-8"))
            self.assertEqual(ana_payload["summary"]["total_unknown"], 1)

            # Project Python APIs
            p_rep = analyze_project(root, dataflow=True)
            self.assertEqual(p_rep.total_unknown, 1)
            pv_rep = validate_project(root, dataflow=True)
            self.assertFalse(pv_rep.is_valid)

    def test_mypy_and_pyright_dataflow_example_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        targets = [
            repo_root / "mlog" / "content_dataflow.py",
            repo_root / "examples" / "dataflow_content_analysis.py",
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

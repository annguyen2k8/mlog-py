"""Tests for Analysis Provenance & Explainability (content_explain, dataflow, validator, CLI)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mlog import (
    AnalysisOptions,
    AnalysisTrace,
    InferenceStatus,
    ProvenanceKind,
    analyze_content,
    analyze_project,
    build_analysis_trace,
    explain_diagnostic,
    explain_inference,
    main as cli_main,
    validate_content,
    validate_project,
)
from tests._mypy_helper import mypy_cmd


class TestAnalysisExplainability(unittest.TestCase):
    def test_direct_reference_and_multi_level_alias_provenance(self) -> None:
        src = """\
from mlog import content, ulocate

a = content.items.copper
b = a
c = b
ulocate.ore(c)
"""
        rep = analyze_content(src, filename="alias.py", dataflow=True)
        ore_rec = next(
            r for r in rep.resolved_inferences if r.location.opcode == "ulocate.ore"
        )
        exp = explain_inference(ore_rec)
        self.assertEqual(exp.status, InferenceStatus.RESOLVED)
        kinds = [s.kind for s in exp.steps]
        self.assertEqual(
            kinds,
            [
                ProvenanceKind.DIRECT_REFERENCE,
                ProvenanceKind.ASSIGNMENT,
                ProvenanceKind.ALIAS,
                ProvenanceKind.ALIAS,
                ProvenanceKind.CALL_ARGUMENT,
            ],
        )
        self.assertEqual([s.location.line for s in exp.steps], [3, 3, 4, 5, 6])
        self.assertIsNotNone(exp.location.end_line)
        self.assertIsNotNone(exp.location.end_column)

    def test_provenance_does_not_fabricate_unexecuted_steps(self) -> None:
        # No alias statement exists -> must NOT contain any ALIAS step
        src_simple = """\
from mlog import content, ulocate

a = content.items.copper
ulocate.ore(a)
"""
        rep1 = analyze_content(src_simple, filename="simple.py", dataflow=True)
        rec1 = next(r for r in rep1.resolved_inferences if r.location.opcode == "ulocate.ore")
        exp1 = explain_inference(rec1)
        self.assertNotIn(ProvenanceKind.ALIAS, [s.kind for s in exp1.steps])
        self.assertEqual(
            [s.kind for s in exp1.steps],
            [ProvenanceKind.DIRECT_REFERENCE, ProvenanceKind.ASSIGNMENT, ProvenanceKind.CALL_ARGUMENT],
        )

        # One-sided if without else -> alternative path must report unassigned_on_branch, not fabricated assign
        src_partial = """\
from mlog import content, ubind

if "@cond":
    u = content.units.dagger
ubind(u)
"""
        rep2 = analyze_content(src_partial, filename="partial.py", dataflow=True)
        rec2 = rep2.unresolved_references[0]
        exp2 = explain_inference(rec2)
        self.assertEqual(exp2.reason_code, "partial_branch")
        self.assertTrue(any(s.kind == ProvenanceKind.UNINITIALIZED for s in exp2.steps))

    def test_reassignment_mutation_and_loop_kill_provenance(self) -> None:
        src = """\
from mlog import content, sensor, ubind

u = content.units.flare
u = sensor("core1", content.items.copper)
ubind(u)

arr = [content.units.dagger]
arr.append(content.units.mace)
ubind(arr[0])

w = content.units.nova
while "@cond":
    w = content.units.pulsar
ubind(w)
"""
        rep = analyze_content(src, filename="kills.py", dataflow=True)
        by_expr = {r.expression: r for r in rep.unresolved_references}

        exp_u = explain_inference(by_expr["u"])
        self.assertEqual(exp_u.reason_code, "dynamic_call")
        self.assertTrue(any(s.kind == ProvenanceKind.DYNAMIC_EXPRESSION and s.location.line == 4 for s in exp_u.steps))

        exp_arr = explain_inference(by_expr["arr[0]"])
        self.assertEqual(exp_arr.reason_code, "mutation_kill")
        self.assertTrue(any(s.kind == ProvenanceKind.MUTATION_KILL and s.location.line == 8 for s in exp_arr.steps))

        exp_w = explain_inference(by_expr["w"])
        self.assertEqual(exp_w.reason_code, "loop_kill")
        self.assertTrue(any(s.kind == ProvenanceKind.LOOP_KILL and s.location.line == 12 for s in exp_w.steps))

    def test_lookup_and_function_argument_propagation_provenance(self) -> None:
        src = """\
from mlog import content, lookup, ubind

def bind_it(target):
    ubind(target)

u = lookup.unit(0)
bind_it(u)
"""
        rep = analyze_content(src, filename="fn.py", dataflow=True)
        ubind_rec = next(r for r in rep.resolved_inferences if r.location.opcode == "ubind")
        exp = explain_inference(ubind_rec)
        kinds = [s.kind for s in exp.steps]
        self.assertIn(ProvenanceKind.LOOKUP, kinds)
        self.assertIn(ProvenanceKind.ARGUMENT_PROPAGATION, kinds)
        self.assertIn(ProvenanceKind.CALL_ARGUMENT, kinds)

    def test_branch_join_ambiguous_candidate_origins(self) -> None:
        src = """\
from mlog import content, ubind

if "@flag":
    u = content.units.dagger
else:
    u = content.units.flare
ubind(u)
"""
        rep = analyze_content(src, filename="ambig.py", dataflow=True)
        self.assertEqual(len(rep.ambiguous_references), 1)
        exp = explain_inference(rep.ambiguous_references[0])
        self.assertEqual(exp.status, InferenceStatus.AMBIGUOUS)
        self.assertEqual(len(exp.candidate_origins), 2)
        origins_map = {cand: steps for cand, steps in exp.candidate_origins}
        self.assertTrue(any(s.location.line == 4 for s in origins_map["unit:dagger (@dagger)"]))
        self.assertTrue(any(s.location.line == 6 for s in origins_map["unit:flare (@flare)"]))

    def test_mlog_register_propagation_and_jump_provenance(self) -> None:
        mlog_src = """\
set a @flare
set b a
ubind b
jump 6 equal flag 1
set c @dagger
jump 7 always 0 0
set c @nova
ubind c
"""
        rep = analyze_content(mlog_src, mode="mlog", filename="flow.mlog", dataflow=True)
        ubind_b = next(r for r in rep.resolved_inferences if r.location.line == 3)
        exp_b = explain_inference(ubind_b)
        self.assertEqual(
            [s.kind for s in exp_b.steps],
            [ProvenanceKind.TOKEN_LITERAL, ProvenanceKind.MLOG_SET, ProvenanceKind.ALIAS, ProvenanceKind.CALL_ARGUMENT],
        )

        exp_c = explain_inference(rep.ambiguous_references[0])
        self.assertEqual(len(exp_c.candidate_origins), 2)
        origins_map = {cand: steps for cand, steps in exp_c.candidate_origins}
        self.assertTrue(any(s.location.line == 5 for s in origins_map["unit:dagger (@dagger)"]))
        self.assertTrue(any(s.location.line == 7 for s in origins_map["unit:nova (@nova)"]))

    def test_diagnostic_links_and_no_reparse(self) -> None:
        src = """\
from mlog import content, ubind

item_a = content.items.copper
alias_b = item_a
ubind(alias_b)
"""
        val = validate_content(
            src,
            filename="diag.py",
            options=AnalysisOptions(dataflow=True, explain=True),
        )
        c001 = val.by_code("MLOG-C001")[0]
        self.assertEqual(len(c001.inference_records), 1)

        # Ensure explain_diagnostic and trace() never re-run ast.parse or analyze_content
        with patch("mlog.content_analyzer.analyze_content", side_effect=AssertionError("must not re-analyze")):
            d_exp = explain_diagnostic(c001, val)
            self.assertEqual(d_exp.rule_reason, "category_mismatch")
            self.assertEqual(len(d_exp.linked_inferences), 1)
            steps = d_exp.linked_inferences[0].steps
            self.assertEqual([s.location.line for s in steps], [3, 3, 4, 5])
            trace = val.trace()
            self.assertIsInstance(trace, AnalysisTrace)
            self.assertEqual(len(trace.diagnostic_explanations), 1)

    def test_deterministic_output_and_backward_compatibility(self) -> None:
        src = """\
from mlog import content, ubind
a = content.items.copper
b = a
ubind(b)
"""
        # Default serialization unchanged (no 'explanations' key)
        dep_default = analyze_content(src, filename="compat.py")
        self.assertNotIn("explanations", json.loads(dep_default.to_json()))
        self.assertNotIn("## Explanations", dep_default.to_markdown())

        val_default = validate_content(src, filename="compat.py")
        self.assertNotIn("explanations", json.loads(val_default.to_json()))
        self.assertNotIn("## Explanations", val_default.to_markdown())

        # Deterministic output across repeated runs
        r1 = validate_content(src, filename="det.py", dataflow=True).to_json(include_explanations=True)
        r2 = validate_content(src, filename="det.py", dataflow=True).to_json(include_explanations=True)
        self.assertEqual(r1, r2)

        # Shared DAG node reference reuse (no full chain copying across aliases)
        dep_df = analyze_content(src, filename="dag.py", dataflow=True)
        ubind_rec = next(r for r in dep_df.resolved_inferences if r.location.opcode == "ubind")
        assert ubind_rec.provenance is not None
        self.assertEqual(len(ubind_rec.provenance.inputs), 1)

    def test_cli_explain_flag_for_analyze_and_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "prog.py").write_text(
                "from mlog import content, ubind\na = content.items.copper\nb = a\nubind(b)\n",
                encoding="utf-8",
            )
            ana_no_exp = root / "ana_plain.json"
            self.assertEqual(cli_main(["analyze", str(root), "--format", "json", "-o", str(ana_no_exp)]), 0)
            self.assertNotIn("explanations", json.loads(ana_no_exp.read_text(encoding="utf-8")))

            ana_exp = root / "ana_exp.json"
            self.assertEqual(
                cli_main(["analyze", str(root), "--explain", "--format", "json", "-o", str(ana_exp)]),
                0,
            )
            ana_payload = json.loads(ana_exp.read_text(encoding="utf-8"))
            self.assertIn("explanations", ana_payload)
            self.assertGreaterEqual(len(ana_payload["explanations"]), 2)

            val_exp = root / "val_exp.json"
            self.assertEqual(
                cli_main(["validate", str(root), "--explain", "--format", "json", "-o", str(val_exp)]),
                2,
            )
            val_payload = json.loads(val_exp.read_text(encoding="utf-8"))
            self.assertIn("explanations", val_payload)
            self.assertEqual(val_payload["explanations"][0]["code"], "MLOG-C001")
            self.assertGreaterEqual(len(val_payload["explanations"][0]["linked_inferences"]), 1)

    def test_build_analysis_trace_all_report_variants(self) -> None:
        src = (
            "from mlog import content, ubind\n"
            "item_a = content.items.copper\n"
            "ubind(item_a)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(src, encoding="utf-8")

            dep_rep = analyze_content(src, filename="a.py", dataflow=True)
            val_rep = validate_content(
                src,
                filename="a.py",
                options=AnalysisOptions(dataflow=True, explain=True),
            )
            proj_dep = analyze_project(root, dataflow=True)
            proj_val = validate_project(
                root,
                options=AnalysisOptions(dataflow=True, explain=True),
            )

            t_dep = build_analysis_trace(dep_rep)
            self.assertEqual(len(t_dep.inference_explanations), len(dep_rep.inference_records))
            self.assertEqual(t_dep.diagnostic_explanations, ())
            self.assertEqual(t_dep.to_dict(), dep_rep.trace().to_dict())

            t_val = build_analysis_trace(val_rep)
            self.assertEqual(
                len(t_val.inference_explanations),
                len(val_rep.dependency_report.inference_records),
            )
            self.assertEqual(len(t_val.diagnostic_explanations), len(val_rep.diagnostics))
            self.assertEqual(t_val.diagnostic_explanations[0].diagnostic.code, "MLOG-C001")
            self.assertEqual(t_val.to_dict(), val_rep.trace().to_dict())

            t_proj_dep = build_analysis_trace(proj_dep)
            expected_proj_infs = sum(
                len(f_rep.inference_records) for f_rep in proj_dep.file_reports.values()
            )
            self.assertEqual(len(t_proj_dep.inference_explanations), expected_proj_infs)
            self.assertEqual(t_proj_dep.diagnostic_explanations, ())
            self.assertEqual(t_proj_dep.to_dict(), proj_dep.trace().to_dict())

            t_proj_val = build_analysis_trace(proj_val)
            expected_pval_infs = sum(
                len(f_rep.dependency_report.inference_records)
                for f_rep in proj_val.file_reports.values()
            )
            self.assertEqual(len(t_proj_val.inference_explanations), expected_pval_infs)
            self.assertEqual(len(t_proj_val.diagnostic_explanations), len(proj_val.diagnostics))
            self.assertEqual(t_proj_val.diagnostic_explanations[0].diagnostic.code, "MLOG-C001")
            self.assertEqual(t_proj_val.to_dict(), proj_val.trace().to_dict())

    def test_mypy_and_pyright_explainability_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        targets = [
            repo_root / "mlog" / "content_explain.py",
            repo_root / "examples" / "explainable_analysis.py",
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

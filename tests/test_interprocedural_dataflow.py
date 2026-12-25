"""Comprehensive unit & integration tests for intra-module interprocedural dataflow analysis."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    InferenceStatus,
    ProvenanceKind,
    analyze_content,
    analyze_project,
    build_analysis_trace,
    build_call_graph,
    explain_diagnostic,
    explain_inference,
    validate_content,
    validate_project,
)


class TestInterproceduralDataflow(unittest.TestCase):
    def test_parameter_to_return_and_sink_propagation(self) -> None:
        src = """
from mlog import content, ucontrol

def pick_block(b):
    local = b
    return local

chosen = pick_block(content.blocks.duo)
ucontrol.build(1, 2, chosen, 0, 0)
"""
        # Off by default: return value of helper is opaque dynamic_call
        rep_off = analyze_content(src, mode="python", dataflow=True)
        resolved_off = [
            r
            for r in rep_off.inference_records
            if r.status == InferenceStatus.RESOLVED and r.location.opcode == "ucontrol.build"
        ]
        self.assertEqual(resolved_off, [])

        # Interprocedural enabled: resolves content.blocks.duo across call & assignment
        rep_on = analyze_content(src, mode="python", interprocedural=True)
        self.assertTrue(rep_on.dataflow_enabled)
        self.assertIsNotNone(rep_on.interprocedural_stats)
        assert rep_on.interprocedural_stats is not None
        self.assertEqual(rep_on.interprocedural_stats.summary_count, 1)
        self.assertEqual(rep_on.interprocedural_stats.resolved_edges, 1)
        self.assertEqual([d.name for d in rep_on.blocks], ["duo"])
        resolved = [
            r
            for r in rep_on.inference_records
            if r.status == InferenceStatus.RESOLVED and r.location.opcode == "ucontrol.build"
        ]
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0].resolved.name, "duo")  # type: ignore[union-attr]

    def test_multiple_arguments_and_call_sites_isolated(self) -> None:
        src = """
from mlog import content, ucontrol

def second_arg(a, b):
    return b

def place_block(blk):
    ucontrol.build(0, 0, blk, 0, 0)

x = second_arg(content.items.copper, content.blocks.scatter)
y = second_arg(content.items.lead, content.blocks.cyclone)
place_block(x)
place_block(y)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        self.assertEqual(sorted(d.name for d in rep.blocks), ["cyclone", "scatter"])
        resolved_names = sorted(
            r.resolved.name
            for r in rep.inference_records
            if r.status == InferenceStatus.RESOLVED
            and r.location.opcode == "ucontrol.build"
            and r.resolved is not None
        )
        self.assertEqual(resolved_names, ["cyclone", "scatter"])
        self.assertEqual(rep.unknown_references, ())

    def test_multi_hop_call_chains(self) -> None:
        src = """
from mlog import content, ucontrol

def leaf(x):
    return x

def middle(y):
    res = leaf(y)
    return res

def top(z):
    return middle(z)

def build_wrapper(b):
    ucontrol.build(10, 20, b, 0, 0)

target = top(content.blocks.ripple)
build_wrapper(target)
"""
        rep = analyze_content(src, mode="python", options=AnalysisOptions(interprocedural=True, explain=True))
        self.assertEqual([d.name for d in rep.blocks], ["ripple"])
        self.assertEqual(rep.unknown_references, ())
        resolved = [
            r
            for r in rep.inference_records
            if r.status == InferenceStatus.RESOLVED and r.location.opcode == "ucontrol.build"
        ]
        self.assertEqual(len(resolved), 1)
        exp = explain_inference(resolved[0])
        kinds = [s.kind for s in exp.steps]
        self.assertIn(ProvenanceKind.ARGUMENT_PROPAGATION, kinds)
        self.assertIn(ProvenanceKind.FUNCTION_RETURN, kinds)
        self.assertIn(ProvenanceKind.CALL_RETURN, kinds)
        self.assertIn(ProvenanceKind.CALL_ARGUMENT, kinds)

    def test_definition_order_independent_calls(self) -> None:
        src = """
from mlog import content, ucontrol

def outer():
    return inner(content.blocks.salvo)

def inner(b):
    return b

ucontrol.build(0, 0, outer(), 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        self.assertEqual([d.name for d in rep.blocks], ["salvo"])

    def test_function_without_content_and_no_return(self) -> None:
        src = """
def add_nums(a, b):
    print(a)
    return 42

def void_helper(x):
    msg = x

v = add_nums(1, 2)
void_helper(v)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        self.assertEqual(rep.dependencies, ())
        self.assertEqual(rep.unknown_references, ())
        assert rep.interprocedural_stats is not None
        self.assertEqual(rep.interprocedural_stats.summary_count, 2)

    def test_unknown_arguments_and_unresolved_calls_remain_conservative(self) -> None:
        src = """
from mlog import content, ucontrol

def pass_through(x):
    return x

def call_unknown(fn, b):
    return fn(b)

dyn_b = sensor_read_unknown()
r1 = pass_through(dyn_b)
r2 = pass_through(content.blocks.duo)
r3 = call_unknown(dynamic_fn, content.blocks.scatter)
ucontrol.build(0, 0, r1, 0, 0)
ucontrol.build(1, 1, r2, 0, 0)
ucontrol.build(2, 2, r3, 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        cg = build_call_graph(src)
        self.assertTrue(any(not e.resolved for e in cg.edges))
        build_recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        statuses = [r.status for r in build_recs]
        self.assertEqual(statuses.count(InferenceStatus.RESOLVED), 1)
        self.assertEqual(statuses.count(InferenceStatus.UNRESOLVED), 2)
        resolved = [r for r in build_recs if r.status == InferenceStatus.RESOLVED]
        self.assertEqual([r.resolved.name for r in resolved if r.resolved], ["duo"])

    def test_branches_convergent_ambiguous_and_early_return(self) -> None:
        src = """
from mlog import content, ucontrol

def pick_branch(flag, a, b):
    if flag:
        return a
    return b

same = pick_branch(cond1, content.blocks.duo, content.blocks.duo)
diff = pick_branch(cond2, content.blocks.duo, content.blocks.scatter)
partial = pick_branch(cond3, content.blocks.duo, unk_var)

ucontrol.build(0, 0, same, 0, 0)
ucontrol.build(1, 1, diff, 0, 0)
ucontrol.build(2, 2, partial, 0, 0)
"""
        rep = analyze_content(src, mode="python", options=AnalysisOptions(interprocedural=True, explain=True))
        recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        self.assertEqual(len(recs), 3)
        self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
        self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
        self.assertEqual(recs[1].status, InferenceStatus.AMBIGUOUS)
        self.assertEqual(sorted(c.name for c in recs[1].candidates), ["duo", "scatter"])
        self.assertEqual(recs[2].status, InferenceStatus.UNRESOLVED)

    def test_direct_and_mutual_recursion_and_non_terminating_safety(self) -> None:
        src = """
from mlog import content, ucontrol

def rec_const(n):
    if n <= 0:
        return content.blocks.duo
    return rec_const(n - 1)

def even_blk(n):
    if n <= 0:
        return content.blocks.scatter
    return odd_blk(n - 1)

def odd_blk(n):
    if n <= 0:
        return content.blocks.cyclone
    return even_blk(n - 1)

def inf_loop(x):
    return inf_loop(x)

ucontrol.build(0, 0, rec_const(3), 0, 0)
ucontrol.build(1, 1, even_blk(4), 0, 0)
ucontrol.build(2, 2, inf_loop(content.blocks.duo), 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        cg = build_call_graph(src)
        self.assertEqual(
            sorted(cg.recursive_functions),
            ["even_blk", "inf_loop", "odd_blk", "rec_const"],
        )
        assert rep.interprocedural_stats is not None
        self.assertEqual(rep.interprocedural_stats.recursive_functions, 4)
        self.assertGreaterEqual(rep.interprocedural_stats.total_iterations, 4)

        recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
        self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
        self.assertEqual(recs[1].status, InferenceStatus.AMBIGUOUS)
        self.assertEqual(sorted(c.name for c in recs[1].candidates), ["cyclone", "scatter"])
        self.assertEqual(recs[2].status, InferenceStatus.UNRESOLVED)

    def test_closures_shadowing_and_dynamic_calls_conservative(self) -> None:
        src = """
from mlog import content, ucontrol

def helper():
    return content.blocks.duo

def with_closure():
    def inner():
        ucontrol.build(0, 0, content.blocks.titanium_wall, 0, 0)
        return content.blocks.scatter
    return helper()

def with_shadow(helper):
    return helper()

def with_unpacking(*args):
    return pass_through(*args)

def pass_through(x):
    return x

ucontrol.build(1, 1, with_closure(), 0, 0)
ucontrol.build(2, 2, with_shadow(unknown_fn), 0, 0)
ucontrol.build(3, 3, with_unpacking(content.blocks.duo), 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        # titanium-wall inside closure was seen statically, duo via with_closure -> helper resolved,
        # scatter inside unexecuted closure did NOT pollute with_closure return!
        self.assertIn("duo", [d.name for d in rep.blocks])
        self.assertIn("titanium-wall", [d.name for d in rep.blocks])

        build_recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        resolved_build = [r for r in build_recs if r.status == InferenceStatus.RESOLVED]
        unresolved_build = [r for r in build_recs if r.status == InferenceStatus.UNRESOLVED]
        self.assertEqual(
            [r.resolved.name for r in resolved_build if r.resolved],
            ["titanium-wall", "duo"],
        )
        self.assertEqual(len(unresolved_build), 2)

    def test_diagnostic_locations_and_validation_explanations(self) -> None:
        src = """
from mlog import content, status, ucontrol

def build_thing(blk):
    ucontrol.build(0, 0, blk, 0, 0)

def get_status(flag):
    if flag:
        return content.status_effects.burning
    return content.status_effects.burning

def apply_wet(unit_ref):
    status.apply(unit_ref, content.status_effects.wet)

build_thing(content.items.copper)
eff = get_status(True)
status.apply(u, eff)
apply_wet(u)
"""
        val = validate_content(
            src,
            mode="python",
            filename="turret.py",
            options=AnalysisOptions(interprocedural=True, explain=True),
        )
        codes = [d.code for d in val.diagnostics]
        # items.copper passed to build_thing -> ucontrol.build expects block (MLOG-C001)
        self.assertIn("MLOG-C001", codes)
        # burning + wet opposite status effects applied (MLOG-C012)
        self.assertIn("MLOG-C012", codes)

        c001 = next(d for d in val.diagnostics if d.code == "MLOG-C001")
        self.assertIsNotNone(c001.location)
        assert c001.location is not None
        self.assertEqual(c001.location.line, 5)
        exp = explain_diagnostic(c001)
        self.assertGreaterEqual(len(exp.linked_inferences), 1)
        self.assertIn("build_thing", json.dumps(exp.to_dict()))

    def test_provenance_deterministic_output(self) -> None:
        src = """
from mlog import content, ucontrol

def choose(flag, a, b):
    return a if flag else b

def forward(x):
    return x

r = choose(c, forward(content.blocks.duo), forward(content.blocks.scatter))
ucontrol.build(0, 0, r, 0, 0)
"""
        opts = AnalysisOptions(interprocedural=True, explain=True)
        r1 = analyze_content(src, mode="python", options=opts)
        r2 = analyze_content(src, mode="python", options=opts)
        self.assertEqual(r1.to_json(include_explanations=True), r2.to_json(include_explanations=True))
        t1 = build_analysis_trace(r1)
        t2 = build_analysis_trace(r2)
        self.assertEqual(t1.to_dict(), t2.to_dict())

    def test_no_source_code_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            marker = Path(tmpdir) / "executed.txt"
            src = f"""
from mlog import content, ucontrol

def dangerous(b):
    open({str(marker)!r}, "w").write("executed")
    return b

ucontrol.build(0, 0, dangerous(content.blocks.duo), 0, 0)
"""
            rep = analyze_content(src, mode="python", interprocedural=True)
            self.assertFalse(marker.exists())
            self.assertEqual([d.name for d in rep.blocks], ["duo"])

    def test_cache_isolation_and_consistency(self) -> None:
        src = """
from mlog import content, ucontrol

def get_b():
    return content.blocks.duo

ucontrol.build(0, 0, get_b(), 0, 0)
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "proj"
            root.mkdir()
            (root / "a.py").write_text(src, encoding="utf-8")

            for backend in ("json", "sqlite"):
                cdir = Path(tmpdir) / f"cache_{backend}"
                cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))

                # First run with interprocedural=False: ucontrol.build record is UNRESOLVED
                r_off_1 = analyze_project(root, dataflow=True, interprocedural=False, cache=cache)
                assert r_off_1.cache_stats is not None
                self.assertEqual(r_off_1.cache_stats.misses, 1)
                off_build = [
                    r
                    for r in r_off_1.file_reports["a.py"].inference_records
                    if r.location.opcode == "ucontrol.build"
                ]
                self.assertEqual(len(off_build), 1)
                self.assertEqual(off_build[0].status, InferenceStatus.UNRESOLVED)

                # Second run with interprocedural=True MUST miss (isolated key) & resolve duo
                r_on_1 = analyze_project(root, interprocedural=True, cache=cache)
                assert r_on_1.cache_stats is not None
                self.assertEqual(r_on_1.cache_stats.misses, 1)
                self.assertEqual(r_on_1.cache_stats.hits, 0)
                on_build = [
                    r
                    for r in r_on_1.file_reports["a.py"].inference_records
                    if r.location.opcode == "ucontrol.build"
                ]
                self.assertEqual(len(on_build), 1)
                self.assertEqual(on_build[0].status, InferenceStatus.RESOLVED)
                self.assertEqual(on_build[0].resolved.name, "duo")  # type: ignore[union-attr]

                # Third run with interprocedural=True MUST hit cache and match exact output
                r_on_2 = analyze_project(root, interprocedural=True, cache=cache)
                assert r_on_2.cache_stats is not None
                self.assertEqual(r_on_2.cache_stats.hits, 1)
                self.assertEqual(r_on_1.to_json(), r_on_2.to_json())

                # Validation caching isolation too
                v_off = validate_project(root, dataflow=True, interprocedural=False, cache=cache)
                v_on = validate_project(root, interprocedural=True, cache=cache)
                self.assertEqual(v_on.to_json(), validate_project(root, interprocedural=True, cache=cache).to_json())
                self.assertIsNotNone(v_off.cache_stats)

    def test_cli_interprocedural_flag(self) -> None:
        src = """
from mlog import content, ucontrol

def pick():
    return content.items.copper

ucontrol.build(0, 0, pick(), 0, 0)
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "prog.py"
            f.write_text(src, encoding="utf-8")

            res_off = subprocess.run(
                [sys.executable, "-m", "mlog", "analyze", "--dataflow", "--explain", "--format", "json", str(f)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            data_off = json.loads(res_off.stdout)
            off_traces = data_off.get("explanations", [])
            self.assertTrue(
                any(t.get("status") == "unresolved" for t in off_traces),
                off_traces,
            )

            res_on = subprocess.run(
                [sys.executable, "-m", "mlog", "analyze", "--interprocedural", "--explain", "--format", "json", str(f)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_on.returncode, 0, res_on.stderr)
            data_on = json.loads(res_on.stdout)
            on_traces = data_on.get("explanations", [])
            self.assertTrue(
                any(
                    t.get("status") == "resolved"
                    and "copper" in json.dumps(t)
                    for t in on_traces
                ),
                on_traces,
            )

            val_on = subprocess.run(
                [sys.executable, "-m", "mlog", "validate", "--interprocedural", "--format", "json", str(f)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(val_on.returncode, 2, val_on.stderr)
            vdata = json.loads(val_on.stdout)
            self.assertTrue(any(d["code"] == "MLOG-C001" for d in vdata["diagnostics"]))

    def test_module_constant_vs_reassigned_and_global_mutation(self) -> None:
        src = """
from mlog import content, ucontrol

CONST_BLK = content.blocks.duo
REBOUND_BLK = content.blocks.scatter
REBOUND_BLK = content.blocks.cyclone
g_blk = content.blocks.salvo

def use_const():
    return CONST_BLK

def use_rebound():
    return REBOUND_BLK

def mut_global():
    global g_blk
    g_blk = content.blocks.ripple

ucontrol.build(0, 0, use_const(), 0, 0)
ucontrol.build(1, 1, use_rebound(), 0, 0)
mut_global()
ucontrol.build(2, 2, g_blk, 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        self.assertEqual(len(recs), 3)
        # Immutable single-assign module const resolves
        self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
        self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
        # Multi-assigned module var stays conservative inside function
        self.assertEqual(recs[1].status, InferenceStatus.UNRESOLVED)
        # Global mutated inside helper kills module var after call
        self.assertEqual(recs[2].status, InferenceStatus.UNRESOLVED)

    def test_recursive_param_swap_converges_conservatively(self) -> None:
        src = """
from mlog import content, ucontrol

def swap_rec(n, a, b):
    if n <= 0:
        return a
    return swap_rec(n - 1, b, a)

same = swap_rec(3, content.blocks.duo, content.blocks.duo)
swapped = swap_rec(3, content.blocks.duo, content.blocks.scatter)
ucontrol.build(0, 0, same, 0, 0)
ucontrol.build(1, 1, swapped, 0, 0)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
        self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
        self.assertEqual(recs[1].status, InferenceStatus.AMBIGUOUS)
        self.assertEqual(sorted(c.name for c in recs[1].candidates), ["duo", "scatter"])


if __name__ == "__main__":
    unittest.main()

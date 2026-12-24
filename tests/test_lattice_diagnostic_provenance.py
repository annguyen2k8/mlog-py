"""Tests for Abstract-Value Lattice & Fixpoint Audit, Diagnostic Matrix, and Provenance Integrity."""

from __future__ import annotations

import itertools
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    ContentReferenceLocation,
    DiagnosticSeverity,
    ExplanationStep,
    InferenceStatus,
    ProvenanceKind,
    analyze_content,
    analyze_project,
    content,
    explain_diagnostic,
    explain_inference,
    validate_content,
    validate_project,
)
from mlog.content_dataflow import (
    BOTTOM_VAL,
    UNKNOWN_VAL,
    _AmbiguousVal,
    _BottomVal,
    _ContentVal,
    _DictVal,
    _ParamVal,
    _ScalarVal,
    _SequenceVal,
    _SummaryBranchVal,
    _UnknownVal,
    _same_semantic_value,
    join_values,
)
from tests.content_verification_harness import (
    sync_project_files,
    verify_provenance_dag_integrity,
)


class TestLatticeAndFixpointAudit(unittest.TestCase):
    """Verify algebraic properties, soundness, and documented widening limits of the lattice."""

    def _sample_lattice_values(self) -> list:
        loc = ContentReferenceLocation("test.py", 1, 0)
        duo = _ContentVal(content.blocks.duo, prov=ExplanationStep(ProvenanceKind.DIRECT_REFERENCE, loc, "duo", "duo"))
        scat = _ContentVal(content.blocks.scatter, prov=ExplanationStep(ProvenanceKind.DIRECT_REFERENCE, loc, "scatter", "scatter"))
        cop = _ContentVal(content.items.copper)
        amb = _AmbiguousVal((content.blocks.duo, content.blocks.scatter))
        p0 = _ParamVal(0, "a")
        p1 = _ParamVal(1, "b")
        sb = _SummaryBranchVal((p0, duo))
        sc1 = _ScalarVal(1)
        sc_true = _ScalarVal(True)
        seq = _SequenceVal((duo, cop), "tuple")
        dct = _DictVal((("k", duo),))
        unk = _UnknownVal("dyn")
        return [BOTTOM_VAL, duo, scat, cop, amb, p0, p1, sb, sc1, sc_true, seq, dct, unk]

    def test_lattice_bottom_identity_unknown_absorption_idempotence_and_commutativity(self) -> None:
        vals = self._sample_lattice_values()
        for v in vals:
            # Bottom is identity
            self.assertTrue(_same_semantic_value(join_values(BOTTOM_VAL, v), v))
            self.assertTrue(_same_semantic_value(join_values(v, BOTTOM_VAL), v))
            # Idempotence
            self.assertTrue(_same_semantic_value(join_values(v, v), v))
            # Unknown absorbs everything except Bottom (Wait: Bottom joined with Unknown is Unknown)
            ju1 = join_values(UNKNOWN_VAL, v)
            ju2 = join_values(v, UNKNOWN_VAL)
            self.assertIsInstance(ju1, _UnknownVal)
            self.assertIsInstance(ju2, _UnknownVal)

        # Commutativity across all pairs (ignoring provenance)
        for v1, v2 in itertools.product(vals, vals):
            j12 = join_values(v1, v2)
            j21 = join_values(v2, v1)
            self.assertTrue(
                _same_semantic_value(j12, j21),
                f"Non-commutative join for {v1!r} and {v2!r}: {j12!r} vs {j21!r}",
            )

        # Distinct Python types with equal == (1 vs True) must NOT collapse
        self.assertFalse(_same_semantic_value(_ScalarVal(1), _ScalarVal(True)))
        self.assertIsInstance(join_values(_ScalarVal(1), _ScalarVal(True)), _UnknownVal)

    def test_lattice_branch_merge_preserves_candidates_and_unknown_never_narrows(self) -> None:
        duo = _ContentVal(content.blocks.duo)
        scat = _ContentVal(content.blocks.scatter)
        cyc = _ContentVal(content.blocks.cyclone)

        ab = join_values(duo, scat)
        self.assertIsInstance(ab, _AmbiguousVal)
        assert isinstance(ab, _AmbiguousVal)
        self.assertEqual({c.name for c in ab.candidates}, {"duo", "scatter"})

        abc = join_values(ab, cyc)
        self.assertIsInstance(abc, _AmbiguousVal)
        assert isinstance(abc, _AmbiguousVal)
        self.assertEqual({c.name for c in abc.candidates}, {"duo", "scatter", "cyclone"})

        # Joining with Unknown never narrows back to concrete or ambiguous
        self.assertIsInstance(join_values(abc, UNKNOWN_VAL), _UnknownVal)
        self.assertIsInstance(join_values(_ParamVal(0, "x"), UNKNOWN_VAL), _UnknownVal)

    def test_documented_widening_limit_over_16_summary_branches(self) -> None:
        # Documented finite-height limit: >16 distinct options in _SummaryBranchVal widens to UNKNOWN_VAL
        opts = [_ParamVal(i, f"p{i}") for i in range(17)]
        acc: Any = opts[0]
        for o in opts[1:]:
            acc = join_values(acc, o)
        self.assertIsInstance(acc, _UnknownVal)

    def test_scc_non_convergent_param_sink_widens_soundly(self) -> None:
        # Regression test: 9-parameter cyclic rotation exceeds _MAX_SCC_ITERATIONS=8;
        # sink MUST widen to UNRESOLVED instead of falsely resolving to a1..a8!
        src = """
from mlog import content, ucontrol

def rot9(n, a1, a2, a3, a4, a5, a6, a7, a8, a9):
    ucontrol.build(0, 0, a1, 0, 0)
    if n <= 0:
        return a1
    return rot9(n - 1, a2, a3, a4, a5, a6, a7, a8, a9, a1)

rot9(
    10,
    content.blocks.duo, content.blocks.duo, content.blocks.duo,
    content.blocks.duo, content.blocks.duo, content.blocks.duo,
    content.blocks.duo, content.blocks.duo, content.items.copper,
)
"""
        rep = analyze_content(src, mode="python", interprocedural=True)
        recs = [r for r in rep.inference_records if r.location.opcode == "ucontrol.build"]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].status, InferenceStatus.UNRESOLVED)
        self.assertEqual(recs[0].reason, "recursion_iteration_limit")

    def test_try_except_with_match_walrus_nonlocal_and_cond_import_soundness(self) -> None:
        # 1. try/except with early return must still consider except path
        src_try = """
from mlog import content, ucontrol
def f():
    try:
        x = content.blocks.duo
        return x
    except Exception:
        x = content.items.copper
    return x
ucontrol.build(0, 0, f(), 0, 0)
"""
        v_try = validate_content(src_try, interprocedural=True)
        self.assertEqual(len(v_try.by_code("MLOG-C016")), 1)

        # 2. with-as must kill shadowed outer content variable
        src_with = """
from mlog import content, ubind
u = content.units.flare
with ctx() as u:
    ubind(u)
"""
        r_with = analyze_content(src_with, dataflow=True)
        self.assertEqual(r_with.unresolved_references[0].expression, "u")

        # 3. match/case partial vs exhaustive (Python 3.10+ syntax)
        if sys.version_info >= (3, 10):
            src_match = """
from mlog import content, ubind
u = content.units.flare
match mode:
    case 1:
        u = content.items.copper
ubind(u)
"""
            v_match = validate_content(src_match, dataflow=True)
            self.assertEqual(len(v_match.by_code("MLOG-C016")), 1)

        # 4. walrus inside if & comprehension, plus nonlocal mutation
        src_mut = """
from mlog import content, ubind
u = content.units.flare
if (u := content.items.copper):
    pass
ubind(u)

v = content.units.flare
_ = [v := content.items.copper for _ in items_seq]
ubind(v)

def outer():
    w = content.units.flare
    def inner():
        nonlocal w
        w = content.items.copper
    inner()
    ubind(w)
outer()
"""
        v_mut = validate_content(src_mut, interprocedural=True)
        self.assertEqual(len(v_mut.by_code("MLOG-C001")), 1)
        ubind_recs = [r for r in v_mut.dependency_report.inference_records if r.location.opcode == "ubind"]
        self.assertEqual(ubind_recs[0].resolved.name, "copper")  # type: ignore[union-attr]
        self.assertEqual(ubind_recs[1].status, InferenceStatus.UNRESOLVED)
        self.assertEqual(ubind_recs[2].status, InferenceStatus.UNRESOLVED)

        # 5. Conditional import rebinding top-level name invalidates module-scope assumption in functions
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_project_files(
                root,
                {
                    "a.py": "from mlog import content\ndef pick(): return content.blocks.duo\n",
                    "b.py": "from mlog import content\ndef pick(): return content.blocks.scatter\n",
                    "main.py": (
                        "from mlog import ucontrol\n"
                        "from a import pick\n"
                        "if cond:\n"
                        "    from b import pick\n"
                        "def f():\n"
                        "    return pick()\n"
                        "ucontrol.build(0, 0, f(), 0, 0)\n"
                    ),
                },
            )
            rep = analyze_project(root, interprocedural=True)
            rec = [r for r in rep.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"][0]
            self.assertEqual(rec.status, InferenceStatus.UNRESOLVED)


class TestDiagnosticSoundnessMatrix(unittest.TestCase):
    """Test matrix covering MLOG-C001..C005, C010..C013, C015..C016, C020..C025."""

    def test_all_diagnostic_rules_positive_and_negative(self) -> None:
        # C001, C002, C003, C010, C011, C012, C013, C016, C020, C021, C022, C023, C024, C025
        src_py = """
from mlog import content, status, ubind, ucontrol, setblock, TileLayer, Items

# C001: category mismatch (direct & dataflow)
ubind(content.items.copper)

# C002: invalid content collection
x = content.invalid_collection.copper

# C003: unknown DSL member in v160.7
y = content.items.does_not_exist
z = Items.NO_SUCH_ITEM

# C010: unknown/modded @token
ubind("@modded-drone-xyz")

# C011: ucontrol.build privileged/non-buildable block
ucontrol.build(0, 0, content.blocks.world_processor, 0, 0)

# C012: opposite status effects (burning + wet)
status.apply("@unit", content.status_effects.burning, 5)
status.apply("@unit", content.status_effects.wet, 5)

# C013: mixed exclusive planets (copper=serpulo, beryllium=erekir)
b = content.items.beryllium

# C016: ambiguous branch with incompatible candidate
if flag1:
    bad_or_good = content.blocks.duo
else:
    bad_or_good = content.items.copper
ucontrol.build(1, 1, bad_or_good, 0, 0)

# C020: status affinity (burning + tarred)
status.apply("@unit", content.status_effects.tarred, 5)

# C021: liquid/weather -> status link (water -> wet)
w = content.liquids.water

# C022: block requirements match (duo uses copper) & C023: tech parent/child (duo -> scatter)
d1 = content.blocks.duo
d2 = content.blocks.scatter

# C024: privileged block NOT passed to ucontrol.build
setblock(TileLayer.BLOCK, content.blocks.air, 0, 0, content.teams.sharded, 0)
priv_ref = content.blocks.world_message

# C025: ambiguous branch where all candidates are valid
if flag2:
    both_blocks = content.blocks.duo
else:
    both_blocks = content.blocks.scatter
ucontrol.build(2, 2, both_blocks, 0, 0)
"""
        val = validate_content(src_py, filename="matrix.py", options=AnalysisOptions(dataflow=True, explain=True))
        found_codes = {d.code for d in val.diagnostics}
        expected_codes = {
            "MLOG-C001", "MLOG-C002", "MLOG-C003", "MLOG-C010",
            "MLOG-C011", "MLOG-C012", "MLOG-C013", "MLOG-C016",
            "MLOG-C020", "MLOG-C021", "MLOG-C022", "MLOG-C023",
            "MLOG-C024", "MLOG-C025",
        }
        self.assertTrue(expected_codes.issubset(found_codes), f"Missing: {expected_codes - found_codes}")

        # C004: ambiguous_token from token index
        with patch(
            "mlog.content_analyzer._get_token_index",
            return_value={
                "@ambig": (content.units.flare, content.items.copper),
            },
        ):
            v_c004 = validate_content("set x @ambig\n", mode="mlog", filename="c004.mlog")
            self.assertEqual([d.code for d in v_c004.diagnostics], ["MLOG-C004"])

        # C005 (skipped file) and C015 (project-level planet exclusivity)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_project_files(
                root,
                {
                    "serpulo.py": "from mlog import content\na = content.items.copper\n",
                    "erekir.py": "from mlog import content\nb = content.items.beryllium\n",
                    "broken.py": "def bad(:\n",
                },
            )
            vp = validate_project(root, interprocedural=True)
            proj_codes = {d.code for d in vp.diagnostics}
            self.assertIn("MLOG-C005", proj_codes)
            self.assertIn("MLOG-C015", proj_codes)

    def test_no_false_positives_on_unresolved_imports_and_unknown_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_project_files(
                root,
                {
                    "ambig.py": "from mlog import content\ndef f(): return content.items.copper\n",
                    "ambig/__init__.py": "from mlog import content\ndef f(): return content.items.copper\n",
                    "main.py": (
                        "from mlog import content, ucontrol, ubind\n"
                        "from missing_module import unknown_fn\n"
                        "from ambig import f as ambig_f\n"
                        "import importlib\n"
                        "dyn = importlib.import_module('ambig')\n"
                        "ubind(unknown_fn())\n"
                        "ucontrol.build(0, 0, ambig_f(), 0, 0)\n"
                        "ucontrol.build(1, 1, dyn.f(), 0, 0)\n"
                        "ucontrol.build(2, 2, dynamic_runtime_var, 0, 0)\n"
                    ),
                },
            )
            vp = validate_project(root, options=AnalysisOptions(interprocedural=True, explain=True))
            self.assertTrue(vp.is_valid, f"Unexpected errors: {vp.errors}")
            self.assertEqual(vp.by_code("MLOG-C001"), ())
            self.assertEqual(vp.by_code("MLOG-C016"), ())


class TestProvenanceIntegrity(unittest.TestCase):
    """Verify provenance DAG topology, sharing, lazy reconstruction, and attribution."""

    def test_cross_module_provenance_origins_and_multi_caller_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_project_files(
                root,
                {
                    "leaf.py": (
                        "from mlog import content\n"
                        "def provide(flag):\n"
                        "    if flag:\n"
                        "        return content.items.copper\n"
                        "    return content.blocks.duo\n"
                    ),
                    "sinks.py": (
                        "from mlog import ucontrol\n"
                        "def sink_fn(b):\n"
                        "    ucontrol.build(0, 0, b, 0, 0)\n"
                    ),
                    "caller_a.py": (
                        "from mlog import content\n"
                        "from sinks import sink_fn\n"
                        "sink_fn(content.items.copper)\n"
                    ),
                    "caller_b.py": (
                        "from mlog import content\n"
                        "from sinks import sink_fn\n"
                        "sink_fn(content.items.lead)\n"
                    ),
                    "main.py": (
                        "from mlog import ucontrol\n"
                        "from leaf import provide\n"
                        "res = provide(True)\n"
                        "ucontrol.build(0, 0, res, 0, 0)\n"
                    ),
                },
            )
            opts = AnalysisOptions(interprocedural=True, explain=True)
            jdir = Path(tmp) / "jcache"
            sdir = Path(tmp) / "scache"

            full_v = validate_project(root, options=opts)
            verify_provenance_dag_integrity(full_v.project_report)

            # Multi-caller diagnostic attribution: copper diagnostic links ONLY to caller_a's copper,
            # lead diagnostic links ONLY to caller_b's lead!
            c001s = [d for d in full_v.by_code("MLOG-C001") if d.file == "sinks.py"]
            self.assertEqual(len(c001s), 2)
            by_tok = {d.related_contents[0]: d for d in c001s}
            exp_cop = explain_diagnostic(by_tok["@copper"], full_v)
            exp_lead = explain_diagnostic(by_tok["@lead"], full_v)
            self.assertEqual(len(exp_cop.linked_inferences), 1)
            self.assertEqual(exp_cop.linked_inferences[0].steps[0].location.filename, "caller_a.py")
            self.assertEqual(len(exp_lead.linked_inferences), 1)
            self.assertEqual(exp_lead.linked_inferences[0].steps[0].location.filename, "caller_b.py")

            # Verify JSON & SQLite lazy provenance preserves structural DAG & exact explanation
            for backend, cdir in (("json", jdir), ("sqlite", sdir)):
                cold = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                validate_project(root, options=opts, cache=cold)
                warm = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                warm_v = validate_project(root, options=opts, cache=warm)
                self.assertEqual(warm_v.to_json(include_explanations=True), full_v.to_json(include_explanations=True))

    def test_deep_dag_and_shared_ancestor_identity_preservation(self) -> None:
        # >300 alias hops + shared diamond ancestor across lazy cache reload
        lines = [
            "from mlog import content, ubind, ulocate",
            "root_item = content.items.copper",
        ]
        prev = "root_item"
        for i in range(1, 350):
            cur = f"alias_{i}"
            lines.append(f"{cur} = {prev}")
            prev = cur
        lines.append(f"left = {prev}")
        lines.append(f"right = {prev}")
        lines.append("ulocate.ore(left)")
        lines.append("ubind(right)")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "deep_dag.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
            opts = AnalysisOptions(dataflow=True, explain=True)
            cdir = Path(tmp) / "cache"
            validate_project(root, options=opts, cache=AnalysisCache(CacheOptions(persist=True, cache_dir=cdir)))
            warm = validate_project(
                root,
                options=opts,
                cache=AnalysisCache(CacheOptions(persist=True, cache_dir=cdir)),
            )
            recs = warm.project_report.file_reports["deep_dag.py"].inference_records
            rec_left = next(r for r in recs if r.expression == "left")
            rec_right = next(r for r in recs if r.expression == "right")
            p_left = rec_left.provenance
            p_right = rec_right.provenance
            assert p_left is not None and p_right is not None
            # Direct shared ancestor ('alias_349') must be identical object in memory!
            self.assertIs(p_left.inputs[0].inputs[0], p_right.inputs[0].inputs[0])
            exp_r = explain_inference(rec_right)
            self.assertGreaterEqual(len(exp_r.steps), 350)
            self.assertEqual(exp_r.steps[0].kind, ProvenanceKind.DIRECT_REFERENCE)


if __name__ == "__main__":
    unittest.main()

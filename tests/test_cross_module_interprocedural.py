"""Comprehensive tests for cross-module interprocedural dataflow analysis & validation."""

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
    build_project_call_graph,
    explain_diagnostic,
    explain_inference,
    validate_project,
)


def _write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        fpath = root / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")


class TestCrossModuleInterprocedural(unittest.TestCase):
    def test_direct_aliased_and_from_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "helpers.py": """
from mlog import content
def pick_block(flag):
    if flag:
        return content.blocks.duo
    return content.blocks.duo
""",
                    "pkg/__init__.py": "",
                    "pkg/tools.py": """
def id_fn(v):
    return v
""",
                    "pkg/sub/deep.py": """
from mlog import content
def deep_block():
    return content.blocks.scatter
""",
                    "pkg/sub/__init__.py": "",
                    "main.py": """
from mlog import ucontrol
import helpers
import pkg.tools as pt
import pkg.sub.deep
from helpers import pick_block as pb

b1 = helpers.pick_block(True)
b2 = pt.id_fn(pb(False))
b3 = pkg.sub.deep.deep_block()
ucontrol.build(0, 0, b1, 0, 0)
ucontrol.build(1, 1, b2, 0, 0)
ucontrol.build(2, 2, b3, 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["main.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(len(recs), 3)
            self.assertEqual([r.resolved.name for r in recs if r.resolved], ["duo", "duo", "scatter"])
            assert rep.call_graph is not None
            self.assertGreaterEqual(rep.interprocedural_stats.cross_module_edges, 4)  # type: ignore[union-attr]

    def test_relative_imports_and_package_init_reexports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "pkg/__init__.py": """
from .leaf import get_turret, TURRET_CONST
from . import submod
""",
                    "pkg/leaf.py": """
from mlog import content
TURRET_CONST = content.blocks.cyclone
def get_turret(x):
    return x
""",
                    "pkg/submod/__init__.py": "",
                    "pkg/submod/impl.py": """
from ..leaf import get_turret
def via_parent(b):
    return get_turret(b)
""",
                    "pkg/submod/caller.py": """
from mlog import content, ucontrol
from .. import get_turret, TURRET_CONST
from . import impl

r1 = get_turret(TURRET_CONST)
r2 = impl.via_parent(content.blocks.ripple)
ucontrol.build(0, 0, r1, 0, 0)
ucontrol.build(1, 1, r2, 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["pkg/submod/caller.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual([r.resolved.name for r in recs if r.resolved], ["cyclone", "ripple"])

    def test_same_basename_and_same_function_name_zero_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "a/__init__.py": "",
                    "b/__init__.py": "",
                    "a/helper.py": """
from mlog import content
def select_blk():
    return content.blocks.duo
""",
                    "b/helper.py": """
from mlog import content
def select_blk():
    return content.blocks.lancer
""",
                    "main.py": """
from mlog import ucontrol
from a.helper import select_blk as sel_a
from b.helper import select_blk as sel_b
import a.helper
import b.helper

ucontrol.build(0, 0, sel_a(), 0, 0)
ucontrol.build(1, 1, sel_b(), 0, 0)
ucontrol.build(2, 2, a.helper.select_blk(), 0, 0)
ucontrol.build(3, 3, b.helper.select_blk(), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["main.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(
                [r.resolved.name for r in recs if r.resolved],
                ["duo", "lancer", "duo", "lancer"],
            )

    def test_multi_level_chain_and_multiple_callers_sharing_helper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "leaf.py": """
def forward(v):
    return v
""",
                    "mid.py": """
from leaf import forward
def bridge(b):
    return forward(b)
""",
                    "caller_a.py": """
from mlog import content, ucontrol
from mid import bridge
ucontrol.build(0, 0, bridge(content.blocks.duo), 0, 0)
""",
                    "caller_b.py": """
from mlog import content, ucontrol
from mid import bridge
ucontrol.build(0, 0, bridge(content.blocks.salvo), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            rec_a = [
                r for r in rep.file_reports["caller_a.py"].inference_records if r.location.opcode == "ucontrol.build"
            ][0]
            rec_b = [
                r for r in rep.file_reports["caller_b.py"].inference_records if r.location.opcode == "ucontrol.build"
            ][0]
            self.assertEqual(rec_a.resolved.name, "duo")  # type: ignore[union-attr]
            self.assertEqual(rec_b.resolved.name, "salvo")  # type: ignore[union-attr]
            # Callers remain completely isolated (not merged to ambiguous)
            self.assertEqual(rec_a.status, InferenceStatus.RESOLVED)
            self.assertEqual(rec_b.status, InferenceStatus.RESOLVED)

    def test_module_constants_and_module_scoped_global_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "cfg.py": """
from mlog import content
SHARED_TURRET = content.blocks.spectre
state = content.blocks.duo

def mutate_cfg_state():
    global state
    state = content.blocks.scatter
""",
                    "main.py": """
from mlog import content, ucontrol
import cfg
from cfg import SHARED_TURRET

state = content.blocks.duo
cfg.mutate_cfg_state()

# main.state must NOT be killed by cfg.mutate_cfg_state() rewriting cfg.state!
ucontrol.build(0, 0, state, 0, 0)
ucontrol.build(1, 1, SHARED_TURRET, 0, 0)
ucontrol.build(2, 2, cfg.SHARED_TURRET, 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r for r in rep.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(
                [r.resolved.name for r in recs if r.resolved],
                ["duo", "spectre", "spectre"],
            )

    def test_circular_imports_and_cross_module_mutual_recursion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "mod_a.py": """
from mlog import content
import mod_b

def ping(n):
    if n <= 0:
        return content.blocks.duo
    return mod_b.pong(n - 1)
""",
                    "mod_b.py": """
from mlog import content
import mod_a

def pong(n):
    if n <= 0:
        return content.blocks.scatter
    return mod_a.ping(n - 1)

def inf_a(x):
    return mod_a.inf_b(x)
""",
                    "mod_c.py": """
from mlog import content, ucontrol
from mod_a import ping

ucontrol.build(0, 0, ping(4), 0, 0)
""",
                },
            )
            # Extend mod_a to also test cross-module inf cycle? Add directly:
            _write_files(
                root,
                {
                    "mod_a.py": """
from mlog import content
import mod_b

def ping(n):
    if n <= 0:
        return content.blocks.duo
    return mod_b.pong(n - 1)

def inf_b(x):
    return mod_b.inf_a(x)
""",
                    "mod_c.py": """
from mlog import content, ucontrol
from mod_a import ping, inf_b

ucontrol.build(0, 0, ping(4), 0, 0)
ucontrol.build(1, 1, inf_b(content.blocks.duo), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            assert rep.call_graph is not None
            self.assertEqual(
                sorted(rep.call_graph.recursive_functions),
                ["mod_a:inf_b", "mod_a:ping", "mod_b:inf_a", "mod_b:pong"],
            )
            recs = [
                r for r in rep.file_reports["mod_c.py"].inference_records if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(recs[0].status, InferenceStatus.AMBIGUOUS)
            self.assertEqual(sorted(c.name for c in recs[0].candidates), ["duo", "scatter"])
            self.assertEqual(recs[1].status, InferenceStatus.UNRESOLVED)

    def test_missing_external_dynamic_shadowing_and_unresolved_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "helpers.py": """
from mlog import content
def ok():
    return content.blocks.duo
""",
                    "main.py": """
from mlog import content, ucontrol
import math
import importlib
from missing_mod import nope
from helpers import missing_sym, ok
from helpers import *
from ..outside import escape_fn

dyn_mod = importlib.import_module("helpers")
ucontrol.build(0, 0, ok(), 0, 0)
ucontrol.build(1, 1, nope(), 0, 0)
ucontrol.build(2, 2, missing_sym(), 0, 0)
ucontrol.build(3, 3, dyn_mod.ok(), 0, 0)
ucontrol.build(4, 4, math.sqrt(4), 0, 0)

# Rebound / shadowed import after line 11 becomes unresolved
ok = dynamic_fn
ucontrol.build(5, 5, ok(), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            assert rep.call_graph is not None
            reasons = {e.reason for e in rep.call_graph.import_edges if not e.resolved}
            self.assertIn("external_module", reasons)
            self.assertIn("missing_or_external_module", reasons)
            self.assertIn("missing_symbol", reasons)
            self.assertIn("wildcard_import", reasons)
            self.assertIn("dynamic_import", reasons)
            self.assertIn("out_of_project", reasons)

            recs = [
                r for r in rep.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
            for r in recs[1:]:
                self.assertEqual(r.status, InferenceStatus.UNRESOLVED)

    def test_cross_module_provenance_and_sink_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "sinks.py": """
from mlog import ucontrol
def build_at_helper(blk):
    ucontrol.build(0, 0, blk, 0, 0)
""",
                    "main.py": """
from mlog import content
import sinks

bad_item = content.items.copper
sinks.build_at_helper(bad_item)
""",
                },
            )
            val = validate_project(
                root,
                options=AnalysisOptions(interprocedural=True, explain=True),
            )
            c001 = [d for d in val.diagnostics if d.code == "MLOG-C001"]
            self.assertEqual(len(c001), 1)
            diag = c001[0]
            # Sink diagnostic MUST report exact sink file and line in sinks.py
            self.assertEqual(diag.file, "sinks.py")
            assert diag.location is not None
            self.assertEqual(diag.location.filename, "sinks.py")
            self.assertEqual(diag.location.line, 4)

            d_exp = explain_diagnostic(diag, val)
            self.assertEqual(len(d_exp.linked_inferences), 1)
            steps = d_exp.linked_inferences[0].steps
            kinds = [s.kind for s in steps]
            self.assertIn(ProvenanceKind.DIRECT_REFERENCE, kinds)
            self.assertIn(ProvenanceKind.IMPORT_BINDING, kinds)
            self.assertIn(ProvenanceKind.ARGUMENT_PROPAGATION, kinds)
            self.assertIn(ProvenanceKind.CALL_ARGUMENT, kinds)
            step_files = {s.location.filename for s in steps}
            self.assertIn("main.py", step_files)
            self.assertIn("sinks.py", step_files)

    def test_dependency_cache_invalidation_rename_delete_and_unrelated_hits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _write_files(
                root,
                {
                    "helpers.py": """
from mlog import content
def pick():
    return content.blocks.duo
""",
                    "main.py": """
from mlog import ucontrol
from helpers import pick
ucontrol.build(0, 0, pick(), 0, 0)
""",
                    "unrelated.py": """
from mlog import content, ucontrol
ucontrol.build(0, 0, content.blocks.scatter, 0, 0)
""",
                },
            )
            for backend in ("json", "sqlite"):
                cdir = Path(tmp) / f"cache_{backend}"
                cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))

                # 1. Cold run: all 3 miss
                r1 = analyze_project(
                    root,
                    options=AnalysisOptions(interprocedural=True, explain=True),
                    cache=cache,
                )
                assert r1.cache_stats is not None
                self.assertEqual(r1.cache_stats.misses, 3)
                self.assertEqual(
                    [r.resolved.name for r in r1.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build" and r.resolved],
                    ["duo"],
                )

                # 2. Warm run: 3 hits, identical JSON
                r2 = analyze_project(
                    root,
                    options=AnalysisOptions(interprocedural=True, explain=True),
                    cache=cache,
                )
                assert r2.cache_stats is not None
                self.assertEqual(r2.cache_stats.hits, 3)
                self.assertEqual(r2.cache_stats.misses, 0)
                self.assertEqual(
                    r1.to_json(include_explanations=True),
                    r2.to_json(include_explanations=True),
                )

                # Validation round-trip hit
                v1 = validate_project(root, interprocedural=True, cache=cache)
                v2 = validate_project(root, interprocedural=True, cache=cache)
                assert v2.cache_stats is not None
                self.assertEqual(v2.cache_stats.validation_hits, 3)
                self.assertEqual(v1.to_json(), v2.to_json())

                # 3. Edit ONLY helpers.py -> BOTH helpers.py & main.py miss (2), unrelated.py MUST HIT (1)!
                _write_files(
                    root,
                    {
                        "helpers.py": """
from mlog import content
def pick():
    return content.blocks.cyclone
""",
                    },
                )
                r3 = analyze_project(
                    root,
                    options=AnalysisOptions(interprocedural=True, explain=True),
                    cache=cache,
                )
                assert r3.cache_stats is not None
                self.assertEqual(r3.cache_stats.hits, 1)  # unrelated.py kept cache hit!
                self.assertEqual(r3.cache_stats.misses, 2)  # helpers.py + main.py re-analyzed!
                self.assertEqual(
                    [r.resolved.name for r in r3.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build" and r.resolved],
                    ["cyclone"],
                )

                # 4. Delete/rename helpers.py -> utils.py: main.py invalidates stale refs cleanly!
                (root / "helpers.py").rename(root / "utils.py")
                r4 = analyze_project(root, interprocedural=True, cache=cache)
                assert r4.cache_stats is not None
                self.assertIn("utils.py", r4.file_reports)
                self.assertNotIn("helpers.py", r4.file_reports)
                main_rec = [
                    r for r in r4.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"
                ][0]
                self.assertEqual(main_rec.status, InferenceStatus.UNRESOLVED)

                # Restore helpers.py for next backend loop cleanly
                (root / "utils.py").unlink()
                _write_files(
                    root,
                    {
                        "helpers.py": """
from mlog import content
def pick():
    return content.blocks.duo
""",
                    },
                )

    def test_no_execution_determinism_and_backward_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = Path(tmp) / "pwned.txt"
            _write_files(
                root,
                {
                    "danger.py": f"""
from mlog import content
open({str(marker)!r}, "w").write("boom")
def get_b():
    open({str(marker)!r}, "w").write("boom2")
    return content.blocks.duo
""",
                    "main.py": """
from mlog import ucontrol
from danger import get_b
ucontrol.build(0, 0, get_b(), 0, 0)
""",
                },
            )
            # Standalone analyze_content does NOT look for external files on disk
            single = analyze_content((root / "main.py").read_text(encoding="utf-8"), mode="python", interprocedural=True)
            single_rec = [r for r in single.inference_records if r.location.opcode == "ucontrol.build"][0]
            self.assertEqual(single_rec.status, InferenceStatus.UNRESOLVED)

            # interprocedural=False default leaves cross-module unresolved
            off = analyze_project(root, dataflow=True, interprocedural=False)
            off_rec = [r for r in off.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"][0]
            self.assertEqual(off_rec.status, InferenceStatus.UNRESOLVED)

            # interprocedural=True resolves deterministically without executing source
            on1 = analyze_project(root, options=AnalysisOptions(interprocedural=True, explain=True))
            on2 = analyze_project(root, options=AnalysisOptions(interprocedural=True, explain=True))
            self.assertFalse(marker.exists())
            self.assertEqual(
                on1.to_json(include_explanations=True),
                on2.to_json(include_explanations=True),
            )
            on_rec = [r for r in on1.file_reports["main.py"].inference_records if r.location.opcode == "ucontrol.build"][0]
            self.assertEqual(on_rec.status, InferenceStatus.RESOLVED)
            self.assertEqual(on_rec.resolved.name, "duo")  # type: ignore[union-attr]

    def test_cli_cross_module_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "helpers.py": """
from mlog import content
def give_item():
    return content.items.copper
""",
                    "main.py": """
from mlog import ucontrol
from helpers import give_item
ucontrol.build(0, 0, give_item(), 0, 0)
""",
                },
            )
            res = subprocess.run(
                [sys.executable, "-m", "mlog", "validate", "--interprocedural", "--explain", "--format", "json", str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 2, res.stderr)
            vdata = json.loads(res.stdout)
            c001 = [d for d in vdata["diagnostics"] if d["code"] == "MLOG-C001"]
            self.assertEqual(len(c001), 1)
            self.assertEqual(c001[0]["file"], "main.py")

    def test_empty_init_attribute_conservative_and_concurrent_cross_module_cache(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _write_files(
                root,
                {
                    "pkg/__init__.py": "",
                    "pkg/sub.py": """
from mlog import content
def ok():
    return content.blocks.duo
""",
                    "bad_attr.py": """
from mlog import ucontrol
import pkg
# pkg/__init__.py did NOT import sub, so pkg.sub is NOT bound by plain `import pkg`
ucontrol.build(0, 0, pkg.sub.ok(), 0, 0)
""",
                    "good_from.py": """
from mlog import ucontrol
from pkg import sub
ucontrol.build(0, 0, sub.ok(), 0, 0)
""",
                },
            )
            cg = build_project_call_graph(
                {
                    p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
                    for p in sorted(root.rglob("*.py"))
                }
            )
            self.assertIn("pkg.sub:ok", cg.functions)

            cache = AnalysisCache(CacheOptions(persist=True, cache_dir=Path(tmp) / "cdir", backend="json"))

            def _run() -> str:
                r = analyze_project(root, interprocedural=True, cache=cache)
                return r.to_json()

            with ThreadPoolExecutor(max_workers=4) as pool:
                outs = list(pool.map(lambda _: _run(), range(6)))
            for out in outs[1:]:
                self.assertEqual(out, outs[0])

            rep = analyze_project(root, interprocedural=True, cache=cache)
            bad_rec = [r for r in rep.file_reports["bad_attr.py"].inference_records if r.location.opcode == "ucontrol.build"][0]
            good_rec = [r for r in rep.file_reports["good_from.py"].inference_records if r.location.opcode == "ucontrol.build"][0]
            self.assertEqual(bad_rec.status, InferenceStatus.UNRESOLVED)
            self.assertEqual(good_rec.status, InferenceStatus.RESOLVED)
            self.assertEqual(good_rec.resolved.name, "duo")  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()

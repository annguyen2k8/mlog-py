"""Comprehensive tests for cross-module interprocedural dataflow analysis & validation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_static_all_and_wildcard_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "mod_list.py": """
from mlog import content
__all__ = ["fn_a", "CONST_A"]
CONST_A = content.blocks.duo
def fn_a(x):
    return x
def secret_fn():
    return content.blocks.scatter
""",
                    "mod_tuple.py": """
from mlog import content
__all__ = ("fn_b",)
def fn_b():
    return content.blocks.cyclone
""",
                    "empty_all.py": """
from mlog import content
__all__ = []
def hidden():
    return content.blocks.ripple
""",
                    "dyn_all.py": """
from mlog import content
__all__ = ["dyn_ok"]
__all__.append("extra")
def dyn_ok():
    return content.blocks.salvo
""",
                    "no_all.py": """
from mlog import content
def no_all_fn():
    return content.blocks.lancer
""",
                    "pkg/__init__.py": """
from .inner import *
__all__ = ["inner_fn"]
""",
                    "pkg/inner.py": """
from mlog import content
__all__ = ["inner_fn"]
def inner_fn():
    return content.blocks.titanium_wall
""",
                    "conflict_1.py": """
from mlog import content
__all__ = ["dup"]
def dup():
    return content.blocks.duo
""",
                    "conflict_2.py": """
from mlog import content
__all__ = ["dup"]
def dup():
    return content.blocks.scatter
""",
                    "main.py": """
from mlog import ucontrol
from mod_list import *
from mod_tuple import *
from empty_all import *
from dyn_all import *
from no_all import *
from pkg import *
from conflict_1 import *
from conflict_2 import *

ucontrol.build(0, 0, fn_a(CONST_A), 0, 0)
ucontrol.build(1, 1, fn_b(), 0, 0)
ucontrol.build(2, 2, inner_fn(), 0, 0)
ucontrol.build(3, 3, secret_fn(), 0, 0)
ucontrol.build(4, 4, hidden(), 0, 0)
ucontrol.build(5, 5, dyn_ok(), 0, 0)
ucontrol.build(6, 6, no_all_fn(), 0, 0)
ucontrol.build(7, 7, dup(), 0, 0)

def use_rebound_wildcard():
    return dup()

ucontrol.build(8, 8, use_rebound_wildcard(), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["main.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(len(recs), 9)
            self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
            self.assertEqual(recs[1].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[1].resolved.name, "cyclone")  # type: ignore[union-attr]
            self.assertEqual(recs[2].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[2].resolved.name, "titanium-wall")  # type: ignore[union-attr]
            for r in recs[3:7]:
                self.assertEqual(r.status, InferenceStatus.UNRESOLVED)
            # Sequential top-level wildcard rebinding resolves to the later import (conflict_2)
            self.assertEqual(recs[7].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[7].resolved.name, "scatter")  # type: ignore[union-attr]
            # Inside a function, wildcard-rebound symbol stays conservatively unresolved
            self.assertEqual(recs[8].status, InferenceStatus.UNRESOLVED)

            assert rep.call_graph is not None
            wild_unresolved = [
                e for e in rep.call_graph.import_edges
                if not e.resolved and e.reason == "wildcard_import"
            ]
            self.assertEqual({e.callee for e in wild_unresolved}, {"dyn_all.*", "no_all.*"})

    def test_conditional_imports_and_type_checking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "a.py": """
from mlog import content
def pick():
    return content.blocks.duo
def same_fn():
    return content.blocks.ripple
""",
                    "b.py": """
from mlog import content
def pick():
    return content.blocks.scatter
def same_fn():
    return content.blocks.ripple
""",
                    "tc_only.py": """
from mlog import content
def tc_fn():
    return content.blocks.salvo
""",
                    "main.py": """
from typing import TYPE_CHECKING
from mlog import ucontrol

if TYPE_CHECKING:
    from tc_only import tc_fn

if True:
    from a import pick as always_a

if False:
    from b import pick as never_b

if cond1:
    from a import pick as one_branch
    ucontrol.build(0, 0, one_branch(), 0, 0)

# Outside one-branch `if`, one_branch is conditionally unbound!
ucontrol.build(1, 1, one_branch(), 0, 0)

if cond2:
    from a import pick as two_branch, same_fn as merged_same
else:
    from b import pick as two_branch, same_fn as merged_same

ucontrol.build(2, 2, two_branch(), 0, 0)
ucontrol.build(3, 3, merged_same(), 0, 0)
ucontrol.build(4, 4, always_a(), 0, 0)
ucontrol.build(5, 5, never_b(), 0, 0)
ucontrol.build(6, 6, tc_fn(), 0, 0)

def fn_cond(flag):
    if flag:
        from a import pick as local_pick
        return local_pick()
    return always_a()

ucontrol.build(7, 7, fn_cond(True), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["main.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(len(recs), 8)
            # 0: inside `if cond1:` -> duo
            self.assertEqual(recs[0].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[0].resolved.name, "duo")  # type: ignore[union-attr]
            # 1: after `if cond1:` -> unresolved
            self.assertEqual(recs[1].status, InferenceStatus.UNRESOLVED)
            # 2: two-branch different targets -> ambiguous (duo, scatter)
            self.assertEqual(recs[2].status, InferenceStatus.AMBIGUOUS)
            self.assertEqual(sorted(c.name for c in recs[2].candidates), ["duo", "scatter"])
            # 3: two-branch convergent -> ripple
            self.assertEqual(recs[3].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[3].resolved.name, "ripple")  # type: ignore[union-attr]
            # 4: `if True:` -> duo
            self.assertEqual(recs[4].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[4].resolved.name, "duo")  # type: ignore[union-attr]
            # 5, 6: `if False:` and `if TYPE_CHECKING:` -> unresolved
            self.assertEqual(recs[5].status, InferenceStatus.UNRESOLVED)
            self.assertEqual(recs[6].status, InferenceStatus.UNRESOLVED)
            # 7: fn_cond returns duo on both paths -> duo
            self.assertEqual(recs[7].status, InferenceStatus.RESOLVED)
            self.assertEqual(recs[7].resolved.name, "duo")  # type: ignore[union-attr]

            assert rep.call_graph is not None
            self.assertTrue(
                any(e.reason == "type_checking_import" for e in rep.call_graph.import_edges)
            )

    def test_nested_package_reexports_namespace_and_circular_packages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "pkg/__init__.py": """
from .mid import mid_fn, MID_CONST
""",
                    "pkg/mid/__init__.py": """
from .leaf import leaf_fn as mid_fn, LEAF_CONST as MID_CONST
def sub_init_fn():
    return MID_CONST
""",
                    "pkg/mid/leaf.py": """
from mlog import content
LEAF_CONST = content.blocks.duo
def leaf_fn(x):
    return x
""",
                    "ns/sub.py": """
from mlog import content
def ns_fn():
    return content.blocks.scatter
""",
                    "cyc1/__init__.py": """
from mlog import content
from cyc2 import cyc2_fn
from cyc2 import missing_cycle
def cyc1_fn():
    return content.blocks.cyclone
""",
                    "cyc2/__init__.py": """
from mlog import content
from cyc1 import cyc1_fn
from cyc1 import missing_cycle
def cyc2_fn():
    return content.blocks.ripple
""",
                    "main.py": """
from mlog import ucontrol
import pkg.mid.leaf
from pkg import mid_fn, MID_CONST
from ns import sub
from cyc1 import cyc2_fn, cyc1_fn, missing_cycle

ucontrol.build(0, 0, mid_fn(MID_CONST), 0, 0)
ucontrol.build(1, 1, pkg.mid.sub_init_fn(), 0, 0)
ucontrol.build(2, 2, sub.ns_fn(), 0, 0)
ucontrol.build(3, 3, cyc2_fn(), 0, 0)
ucontrol.build(4, 4, cyc1_fn(), 0, 0)
ucontrol.build(5, 5, missing_cycle(), 0, 0)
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
                [r.resolved.name if r.resolved else None for r in recs],
                ["duo", "duo", "scatter", "ripple", "cyclone", None],
            )
            self.assertEqual(recs[5].status, InferenceStatus.UNRESOLVED)

            # Path normalization with ./ prefixes in build_project_call_graph
            cg = build_project_call_graph(
                {
                    "./pkg/__init__.py": "from .mid import mid_fn",
                    "./pkg/mid/__init__.py": "from .leaf import leaf_fn as mid_fn",
                    "./pkg/mid/leaf.py": "def leaf_fn(): return 1",
                    "./main.py": "from pkg import mid_fn\nmid_fn()\n",
                }
            )
            self.assertIn("pkg.mid.leaf:leaf_fn", cg.functions)
            self.assertTrue(any(e.resolved and e.callee == "pkg.mid.leaf:leaf_fn" for e in cg.edges))

    def test_collisions_shadowing_sequential_rebinding_and_user_content_mod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_files(
                root,
                {
                    "dup.py": """
from mlog import content
def f():
    return content.blocks.duo
""",
                    "dup/__init__.py": """
from mlog import content
def f():
    return content.blocks.scatter
""",
                    "other.py": """
from mlog import content
CONST = content.blocks.cyclone
def fn():
    return content.blocks.ripple
""",
                    "content.py": """
from mlog import content as mc
def user_helper():
    return mc.blocks.salvo
""",
                    "pkg/__init__.py": "",
                    "pkg/child.py": """
from ..outside import escape_fn
""",
                    "main.py": """
from mlog import content as mc, ucontrol
from dup import f as dup_f
from content import user_helper

CONST = mc.blocks.duo
def fn():
    return mc.blocks.scatter

def local_shadow_fn():
    from other import fn, CONST
    ucontrol.build(0, 0, fn(), 0, 0)
    ucontrol.build(1, 1, CONST, 0, 0)

local_shadow_fn()

# Sequential rebinding at top level
x = mc.blocks.duo
from other import fn as x
ucontrol.build(2, 2, x(), 0, 0)
x = dynamic_var
ucontrol.build(3, 3, x(), 0, 0)

ucontrol.build(4, 4, dup_f(), 0, 0)
ucontrol.build(5, 5, user_helper(), 0, 0)
""",
                },
            )
            rep = analyze_project(root, interprocedural=True)
            recs = [
                r
                for r in rep.file_reports["main.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(len(recs), 6)
            self.assertEqual(recs[0].resolved.name, "ripple")  # type: ignore[union-attr]
            self.assertEqual(recs[1].resolved.name, "cyclone")  # type: ignore[union-attr]
            self.assertEqual(recs[2].resolved.name, "ripple")  # type: ignore[union-attr]
            self.assertEqual(recs[3].status, InferenceStatus.UNRESOLVED)
            self.assertEqual(recs[4].status, InferenceStatus.UNRESOLVED)
            self.assertEqual(recs[5].resolved.name, "salvo")  # type: ignore[union-attr]

            assert rep.call_graph is not None
            self.assertTrue(
                any(e.reason == "ambiguous_module" and e.callee == "dup" for e in rep.call_graph.import_edges)
            )
            self.assertTrue(
                any(
                    e.caller_module == "pkg.child" and e.reason == "out_of_project"
                    for e in rep.call_graph.import_edges
                )
            )

    def test_multi_hop_caller_closure_const_chain_and_graph_only_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _write_files(
                root,
                {
                    "sinks.py": """
from mlog import ucontrol
def sink_fn(blk):
    ucontrol.build(0, 0, blk, 0, 0)
""",
                    "mid.py": """
from sinks import sink_fn
def bridge(x):
    sink_fn(x)
""",
                    "entry.py": """
from mlog import content
from mid import bridge
bridge(content.items.copper)
""",
                    "c0.py": """
from mlog import content
C0 = content.blocks.duo
""",
                    "c1.py": "from c0 import C0\nC1 = C0\n",
                    "c2.py": "from c1 import C1\nC2 = C1\n",
                    "c3.py": "from c2 import C2\nC3 = C2\n",
                    "c_user.py": """
from mlog import ucontrol
from c3 import C3
def use_c():
    return C3
ucontrol.build(0, 0, use_c(), 0, 0)
""",
                    "pkg/__init__.py": "from .impl_a import pick\n",
                    "pkg/impl_a.py": "from mlog import content\ndef pick(): return content.blocks.duo\n",
                    "pkg/impl_b.py": "from mlog import content\ndef pick(): return content.blocks.cyclone\n",
                    "pkg_user.py": "from mlog import ucontrol\nfrom pkg import pick\nucontrol.build(0, 0, pick(), 0, 0)\n",
                    "exports.py": "from mlog import content\n__all__ = []\ndef exp_fn(): return content.blocks.salvo\n",
                    "wild_user.py": "from mlog import ucontrol\nfrom exports import *\nucontrol.build(0, 0, exp_fn(), 0, 0)\n",
                    "ghost_user.py": "from mlog import ucontrol\nfrom ghost import g_fn\nucontrol.build(0, 0, g_fn(), 0, 0)\n",
                    "unrelated.py": "from mlog import content, ucontrol\nucontrol.build(0, 0, content.blocks.scatter, 0, 0)\n",
                },
            )
            for backend in ("json", "sqlite"):
                cdir = Path(tmp) / f"cache_{backend}"
                cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                opts = AnalysisOptions(interprocedural=True, explain=True)

                # 1. Cold validation -> sinks.py has MLOG-C001 from entry -> mid -> sinks!
                v1 = validate_project(root, options=opts, cache=cache)
                self.assertEqual(
                    [d.file for d in v1.diagnostics if d.code == "MLOG-C001"],
                    ["sinks.py"],
                )
                c_rec = [
                    r for r in v1.file_reports["c_user.py"].dependency_report.inference_records
                    if r.location.opcode == "ucontrol.build"
                ][0]
                self.assertEqual(c_rec.resolved.name, "duo")  # type: ignore[union-attr]

                # 2. Edit entry.py (2 hops away from sinks.py!) -> invalidates entry, mid, sinks; unrelated hits!
                _write_files(
                    root,
                    {
                        "entry.py": """
from mlog import content
from mid import bridge
bridge(content.blocks.duo)
""",
                    },
                )
                v2 = validate_project(root, options=opts, cache=cache)
                assert v2.cache_stats is not None
                self.assertEqual([d for d in v2.diagnostics if d.code == "MLOG-C001"], [])
                # entry.py + sinks.py miss; mid.py has no sink so its own report stays cached (14 hits)
                self.assertEqual(v2.cache_stats.misses, 2)
                self.assertEqual(v2.cache_stats.hits, 14)
                # Equivalence with fresh uncached run
                v2_full = validate_project(root, options=opts)
                self.assertEqual(v2.to_json(include_explanations=True), v2_full.to_json(include_explanations=True))

                # 3. Edit c0.py (4-hop constant chain) -> invalidates c0..c3 + c_user (5 misses)
                _write_files(root, {"c0.py": "from mlog import content\nC0 = content.blocks.ripple\n"})
                r3 = analyze_project(root, options=opts, cache=cache)
                assert r3.cache_stats is not None
                self.assertEqual(r3.cache_stats.misses, 5)
                c_rec3 = [
                    r for r in r3.file_reports["c_user.py"].inference_records
                    if r.location.opcode == "ucontrol.build"
                ][0]
                self.assertEqual(c_rec3.resolved.name, "ripple")  # type: ignore[union-attr]

                # 4. Edit pkg/__init__.py re-export & exports.py __all__
                _write_files(
                    root,
                    {
                        "pkg/__init__.py": "from .impl_b import pick\n",
                        "exports.py": "from mlog import content\n__all__ = ['exp_fn']\ndef exp_fn(): return content.blocks.salvo\n",
                    },
                )
                r4 = analyze_project(root, options=opts, cache=cache)
                self.assertEqual(
                    [r.resolved.name for r in r4.file_reports["pkg_user.py"].inference_records if r.location.opcode == "ucontrol.build" and r.resolved],
                    ["cyclone"],
                )
                self.assertEqual(
                    [r.resolved.name for r in r4.file_reports["wild_user.py"].inference_records if r.location.opcode == "ucontrol.build" and r.resolved],
                    ["salvo"],
                )

                # 5. Missing module ghost.py appears -> ghost_user.py invalidates & resolves
                _write_files(root, {"ghost.py": "from mlog import content\ndef g_fn(): return content.blocks.lancer\n"})
                r5 = analyze_project(root, options=opts, cache=cache)
                self.assertEqual(
                    [r.resolved.name for r in r5.file_reports["ghost_user.py"].inference_records if r.location.opcode == "ucontrol.build" and r.resolved],
                    ["lancer"],
                )

                # 6. Graph-only change without modifying pkg_user.py or pkg/__init__.py: create colliding pkg.py!
                _write_files(root, {"pkg.py": "def pick(): return 1\n"})
                r6 = analyze_project(root, options=opts, cache=cache)
                pkg_rec6 = [
                    r for r in r6.file_reports["pkg_user.py"].inference_records if r.location.opcode == "ucontrol.build"
                ][0]
                self.assertEqual(pkg_rec6.status, InferenceStatus.UNRESOLVED)
                r6_full = analyze_project(root, options=opts)
                self.assertEqual(r6.to_json(include_explanations=True), r6_full.to_json(include_explanations=True))

                # Persistent reload & corrupt cache resilience
                (root / "pkg.py").unlink()
                (root / "ghost.py").unlink()
                _write_files(
                    root,
                    {
                        "entry.py": "from mlog import content\nfrom mid import bridge\nbridge(content.items.copper)\n",
                        "c0.py": "from mlog import content\nC0 = content.blocks.duo\n",
                        "pkg/__init__.py": "from .impl_a import pick\n",
                        "exports.py": "from mlog import content\n__all__ = []\ndef exp_fn(): return content.blocks.salvo\n",
                    },
                )
                reloaded = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                r_rel = analyze_project(root, options=opts, cache=reloaded)
                r_rel_warm = analyze_project(
                    root,
                    options=opts,
                    cache=AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend)),
                )
                assert r_rel_warm.cache_stats is not None
                self.assertEqual(r_rel_warm.cache_stats.misses, 0)
                self.assertEqual(r_rel.to_json(include_explanations=True), r_rel_warm.to_json(include_explanations=True))

                if backend == "json":
                    reloaded.clear()
                    r_rel = analyze_project(root, options=opts, cache=reloaded)
                    entry_files = list((cdir / "entries").glob("*.json"))
                    self.assertTrue(entry_files)
                    entry_files[0].write_bytes(b"{corrupt json")
                    corrupt_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="json"))
                    r_rec = analyze_project(root, options=opts, cache=corrupt_cache)
                    assert r_rec.cache_stats is not None
                    self.assertGreaterEqual(r_rec.cache_stats.corrupt_entries_ignored, 1)
                    self.assertEqual(r_rec.to_json(include_explanations=True), r_rel.to_json(include_explanations=True))
                else:
                    (cdir / "cache.sqlite3").write_bytes(b"not a sqlite database")
                    corrupt_sq = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="sqlite"))
                    r_rec = analyze_project(root, options=opts, cache=corrupt_sq)
                    self.assertEqual(r_rec.to_json(include_explanations=True), r_rel.to_json(include_explanations=True))

    def test_stdlib_module_detection_and_py39_fallback(self) -> None:
        from mlog import content_dataflow as cd

        # Active detector (native sys.stdlib_module_names on 3.10+, fallback on 3.9)
        active = cd._discover_stdlib_modules()
        # Direct filesystem fallback (always exercised even on Python 3.10+)
        fallback = cd._discover_stdlib_modules_from_filesystem()

        representative_stdlib = (
            "math",
            "os",
            "sys",
            "json",
            "collections",
            "pathlib",
            "re",
            "functools",
            "typing",
            "importlib",
            "urllib",
        )
        for mod_set_name, mod_set in (("active", active), ("fallback", fallback)):
            for mod in representative_stdlib:
                self.assertIn(mod, mod_set, f"{mod_set_name} missing stdlib module {mod!r}")
            for non_stdlib in ("missing_mod_xyz", "totally_external_pkg", "mlog"):
                self.assertNotIn(non_stdlib, mod_set, f"{mod_set_name} falsely classified {non_stdlib!r}")

        # Simulated Python 3.9 runtime where sys.stdlib_module_names is absent
        with patch.object(cd.sys, "stdlib_module_names", None, create=True):
            fallback_via_dispatch = cd._discover_stdlib_modules()
        self.assertEqual(fallback_via_dispatch, fallback)

        # Synthetic stdlib layout verifying site-packages/dist-packages exclusion,
        # packages, sourceless .pyc modules, lib-dynload extensions, and Windows DLLs.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stdlib_dir = base / "lib" / "python3.9"
            platstdlib_dir = base / "lib64" / "python3.9"
            dynload_dir = platstdlib_dir / "lib-dynload"
            dlls_dir = base / "DLLs"
            site_dir = stdlib_dir / "site-packages"
            dist_dir = stdlib_dir / "dist-packages"
            for d in (stdlib_dir, platstdlib_dir, dynload_dir, dlls_dir, site_dir, dist_dir):
                d.mkdir(parents=True)

            (stdlib_dir / "fake_stdlib_py.py").write_text("", encoding="utf-8")
            (stdlib_dir / "fake_stdlib_pyc.pyc").write_bytes(b"")
            (stdlib_dir / "fake_pkg").mkdir()
            (stdlib_dir / "fake_pkg" / "__init__.py").write_text("", encoding="utf-8")
            (dynload_dir / "math.cpython-39-x86_64-linux-gnu.so").write_bytes(b"")
            (dlls_dir / "fake_winreg.pyd").write_bytes(b"")
            (site_dir / "third_party_pkg").mkdir()
            (site_dir / "third_party_pkg" / "__init__.py").write_text("", encoding="utf-8")
            (site_dir / "third_party_mod.py").write_text("", encoding="utf-8")
            (dist_dir / "distro_ext.py").write_text("", encoding="utf-8")
            # Directories without __init__.py/pyc must not be treated as packages
            (stdlib_dir / "not_a_pkg").mkdir()

            def _fake_get_path(name: str) -> str:
                return {
                    "stdlib": str(stdlib_dir),
                    "platstdlib": str(platstdlib_dir),
                    "purelib": str(site_dir),
                    "platlib": str(dist_dir),
                }.get(name, "")

            with (
                patch.object(cd.sys, "builtin_module_names", ("sys", "builtins")),
                patch.object(cd.sys, "prefix", str(base)),
                patch.object(cd.sys, "base_prefix", str(base), create=True),
                patch.object(cd.sysconfig, "get_path", side_effect=_fake_get_path),
                patch.object(
                    cd.importlib.machinery,
                    "EXTENSION_SUFFIXES",
                    [".cpython-39-x86_64-linux-gnu.so", ".pyd"],
                ),
            ):
                synthetic = cd._discover_stdlib_modules_from_filesystem()

            for expected in ("sys", "builtins", "fake_stdlib_py", "fake_stdlib_pyc", "fake_pkg", "math", "fake_winreg"):
                self.assertIn(expected, synthetic)
            for excluded in ("third_party_pkg", "third_party_mod", "distro_ext", "site-packages", "dist-packages", "lib-dynload", "not_a_pkg"):
                self.assertNotIn(excluded, synthetic)

            # Symlink alias to purelib under a non-standard name must be excluded,
            # and a symlink loop / unreadable entry must not abort scanning siblings.
            alias_link = stdlib_dir / "vendor_alias"
            loop_link = stdlib_dir / "aaa_loop.py"
            ext_loop_link = dynload_dir / "aaa_bad.cpython-39-x86_64-linux-gnu.so"
            try:
                alias_link.symlink_to(site_dir, target_is_directory=True)
                loop_link.symlink_to(loop_link)
                ext_loop_link.symlink_to(ext_loop_link)
                symlinks_supported = True
            except (NotImplementedError, OSError):
                symlinks_supported = False

            if symlinks_supported:
                with (
                    patch.object(cd.sys, "builtin_module_names", ("sys", "builtins")),
                    patch.object(cd.sys, "prefix", str(base)),
                    patch.object(cd.sys, "base_prefix", str(base), create=True),
                    patch.object(cd.sysconfig, "get_path", side_effect=_fake_get_path),
                    patch.object(
                        cd.importlib.machinery,
                        "EXTENSION_SUFFIXES",
                        [".cpython-39-x86_64-linux-gnu.so", ".pyd"],
                    ),
                ):
                    with_symlinks = cd._discover_stdlib_modules_from_filesystem()
                self.assertNotIn("vendor_alias", with_symlinks)
                self.assertNotIn("aaa_loop", with_symlinks)
                self.assertNotIn("aaa_bad", with_symlinks)
                self.assertIn("fake_stdlib_py", with_symlinks)
                self.assertIn("math", with_symlinks)

            # Missing/non-existent stdlib directories degrade gracefully to builtins
            missing_dir = base / "does_not_exist"
            with (
                patch.object(cd.sys, "builtin_module_names", ("sys", "builtins")),
                patch.object(cd.sys, "prefix", str(missing_dir)),
                patch.object(cd.sys, "base_prefix", str(missing_dir), create=True),
                patch.object(cd.sysconfig, "get_path", return_value=str(missing_dir)),
            ):
                degraded = cd._discover_stdlib_modules_from_filesystem()
            self.assertEqual(degraded, frozenset({"sys", "builtins"}))

        # Verify _classify_import_target preserves external_module vs missing_or_external_module
        dummy_info = cd._ModuleStaticInfo(
            module_id="main",
            rel_path="main.py",
            tree=None,
            is_package=False,
            pkg_parts=(),
            unique_fns={},
            const_candidates=set(),
            rebound_names=set(),
            name_bindings={},
            prefix_bindings={},
            import_edges=[],
            local_import_scopes={},
        )
        for mod_name in ("math", "json", "urllib.parse", "os.path"):
            self.assertEqual(
                cd._classify_import_target(dummy_info, mod_name, 0, {}, set()),
                (mod_name, "external_module"),
            )
        # Importable third-party packages (e.g. pip/setuptools) and missing modules
        # must both remain classified as missing_or_external_module.
        for mod_name in ("pip", "setuptools", "definitely_missing_mod_xyz"):
            self.assertEqual(
                cd._classify_import_target(dummy_info, mod_name, 0, {}, set()),
                (mod_name, "missing_or_external_module"),
            )

    def test_shared_helper_caller_changes_and_callee_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _write_files(
                root,
                {
                    "pure_helper.py": "def id_fn(x):\n    return x\n",
                    "sink_helper.py": "from mlog import ucontrol\ndef sink_fn(b):\n    ucontrol.build(0, 0, b, 0, 0)\n",
                    "caller_a.py": "from mlog import content, ucontrol\nfrom pure_helper import id_fn\nfrom sink_helper import sink_fn\nucontrol.build(0, 0, id_fn(content.blocks.duo), 0, 0)\nsink_fn(content.blocks.duo)\n",
                    "caller_b.py": "from mlog import content, ucontrol\nfrom pure_helper import id_fn\nfrom sink_helper import sink_fn\nucontrol.build(0, 0, id_fn(content.blocks.scatter), 0, 0)\nsink_fn(content.blocks.scatter)\n",
                },
            )
            cache = AnalysisCache(CacheOptions(persist=False))
            r1 = analyze_project(root, interprocedural=True, cache=cache)
            assert r1.cache_stats is not None
            self.assertEqual(r1.cache_stats.misses, 4)

            # Edit only caller_a.py -> caller_a & sink_helper miss, pure_helper & caller_b MUST hit!
            _write_files(
                root,
                {
                    "caller_a.py": "from mlog import content, ucontrol\nfrom pure_helper import id_fn\nfrom sink_helper import sink_fn\nucontrol.build(0, 0, id_fn(content.blocks.cyclone), 0, 0)\nsink_fn(content.blocks.cyclone)\n",
                },
            )
            r2 = analyze_project(root, interprocedural=True, cache=cache)
            assert r2.cache_stats is not None
            self.assertEqual(r2.cache_stats.hits, 2)  # pure_helper.py + caller_b.py
            self.assertEqual(r2.cache_stats.misses, 2)  # caller_a.py + sink_helper.py
            self.assertEqual(
                r2.to_json(include_explanations=True),
                analyze_project(root, interprocedural=True).to_json(include_explanations=True),
            )


if __name__ == "__main__":
    unittest.main()

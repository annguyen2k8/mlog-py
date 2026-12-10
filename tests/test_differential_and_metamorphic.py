"""Differential verification and metamorphic testing for static Content Analysis."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    InferenceStatus,
    analyze_project,
    validate_project,
)
from tests.content_verification_harness import (
    normalize_analysis_report,
    normalize_call_graph,
    normalize_validation_report,
    sync_project_files,
    verify_differential_step,
    verify_provenance_dag_integrity,
)


def _semantic_signature(root: Path, opts: AnalysisOptions) -> Dict[str, Any]:
    """Semantic signature ignoring exact line numbers, local alias names, and call-hop depth."""
    val = validate_project(root, options=opts)
    rep = val.project_report
    return {
        "dependencies": sorted(
            (d.category.value, d.name, d.token, sorted(d.files))
            for d in rep.dependencies
        ),
        "unknowns_by_file": {
            f: sorted((u.token, u.reason) for u in unks)
            for f, unks in sorted(rep.unknown_by_file.items())
        },
        "diagnostics": sorted(
            (
                d.code,
                d.severity.value,
                d.file,
                tuple(sorted(d.related_contents)),
            )
            for d in val.diagnostics
        ),
        "sink_outcomes_by_file": {
            f: sorted(
                (
                    r.location.opcode or "",
                    r.status.value,
                    r.resolved.name if r.resolved else "",
                    tuple(sorted(c.name for c in r.candidates)),
                )
                for r in frep.inference_records
            )
            for f, frep in sorted(rep.file_reports.items())
        },
    }


class TestDifferentialVerification(unittest.TestCase):
    """Multi-step differential verification across uncached, Memory, JSON, and SQLite caches."""

    def test_multi_step_mutation_sequence_differential_equivalence(self) -> None:
        opts = AnalysisOptions(interprocedural=True, explain=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            mem_cache = AnalysisCache(CacheOptions(persist=False))
            jdir = Path(tmp) / "jcache"
            sdir = Path(tmp) / "scache"
            json_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=jdir, backend="json"))
            sqlite_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=sdir, backend="sqlite"))

            files: Dict[str, str] = {
                "pkg/__init__.py": (
                    "from .impl_a import pick_blk, CONST_BLK\n"
                    "__all__ = ['pick_blk', 'CONST_BLK']\n"
                ),
                "pkg/impl_a.py": (
                    "from mlog import content\n"
                    "CONST_BLK = content.blocks.duo\n"
                    "def pick_blk(flag):\n"
                    "    if flag:\n"
                    "        return CONST_BLK\n"
                    "    return content.blocks.scatter\n"
                ),
                "pkg/impl_b.py": (
                    "from mlog import content\n"
                    "CONST_BLK = content.items.copper\n"
                    "def pick_blk(flag):\n"
                    "    return CONST_BLK\n"
                ),
                "sinks.py": (
                    "from mlog import ucontrol\n"
                    "def build_it(b):\n"
                    "    ucontrol.build(0, 0, b, 0, 0)\n"
                ),
                "mid.py": (
                    "from sinks import build_it\n"
                    "def bridge(v):\n"
                    "    build_it(v)\n"
                ),
                "entry.py": (
                    "from mlog import ucontrol\n"
                    "from pkg import pick_blk\n"
                    "from mid import bridge\n"
                    "import missing_mod\n"
                    "bridge(pick_blk(True))\n"
                    "ucontrol.build(0, 0, missing_mod.get_blk(), 0, 0)\n"
                ),
                "unrelated.py": (
                    "from mlog import content, ubind\n"
                    "ubind(content.units.flare)\n"
                ),
            }

            def _check_step() -> Tuple[Any, Any]:
                sync_project_files(root, files)
                rep_a, rep_v = verify_differential_step(
                    root,
                    opts,
                    mem_cache=mem_cache,
                    json_cache_dir=jdir,
                    sqlite_cache_dir=sdir,
                    json_cache=json_cache,
                    sqlite_cache=sqlite_cache,
                )
                verify_provenance_dag_integrity(rep_a)
                return rep_a, rep_v

            # Step 0: Initial cold baseline
            _a0, v0 = _check_step()
            self.assertTrue(v0.is_valid)
            self.assertEqual(len(v0.by_code("MLOG-C025")), 1)

            # Step 1: Change re-export in pkg/__init__.py (impl_a -> impl_b introduces copper -> MLOG-C001 at sinks.py!)
            files["pkg/__init__.py"] = (
                "from .impl_b import pick_blk, CONST_BLK\n"
                "__all__ = ['pick_blk', 'CONST_BLK']\n"
            )
            _a1, v1 = _check_step()
            self.assertFalse(v1.is_valid)
            c001 = v1.by_code("MLOG-C001")
            self.assertEqual(len(c001), 1)
            self.assertEqual(c001[0].file, "sinks.py")

            # Step 2: Change __all__ to empty + switch entry to wildcard import
            files["pkg/__init__.py"] = (
                "from .impl_a import pick_blk, CONST_BLK\n"
                "__all__ = []\n"
            )
            files["entry.py"] = (
                "from mlog import ucontrol\n"
                "from pkg import *\n"
                "from mid import bridge\n"
                "import missing_mod\n"
                "bridge(pick_blk(True))\n"
                "ucontrol.build(0, 0, missing_mod.get_blk(), 0, 0)\n"
            )
            _a2, v2 = _check_step()
            self.assertTrue(v2.is_valid)
            self.assertEqual(v2.by_code("MLOG-C001"), ())

            # Step 3: Restore __all__ & change import alias + modify unrelated.py
            files["pkg/__init__.py"] = (
                "from .impl_a import pick_blk, CONST_BLK\n"
                "__all__ = ['pick_blk', 'CONST_BLK']\n"
            )
            files["entry.py"] = (
                "from mlog import ucontrol\n"
                "from pkg import pick_blk as pb_alias\n"
                "from mid import bridge as br_alias\n"
                "import missing_mod as mm\n"
                "br_alias(pb_alias(True))\n"
                "ucontrol.build(0, 0, mm.get_blk(), 0, 0)\n"
            )
            files["unrelated.py"] = (
                "from mlog import content, ubind\n"
                "ubind(content.units.dagger)\n"
            )
            _check_step()

            # Step 4: Introduce missing_mod.py (missing -> present!)
            files["missing_mod.py"] = (
                "from mlog import content\n"
                "def get_blk():\n"
                "    return content.items.lead\n"
            )
            _a4, v4 = _check_step()
            self.assertFalse(v4.is_valid)
            self.assertEqual(v4.by_code("MLOG-C001")[0].file, "entry.py")

            # Step 5: Rename missing_mod.py -> found_mod.py (missing module disappears again!)
            files["found_mod.py"] = files.pop("missing_mod.py")
            _a5, v5 = _check_step()
            self.assertTrue(v5.is_valid)

            # Step 6: Change caller/callee relationship (mid.py stops calling sinks.py, calls found_mod instead)
            files["mid.py"] = (
                "from found_mod import get_blk\n"
                "def bridge(v):\n"
                "    return get_blk()\n"
            )
            _check_step()

            # Step 7: Change package structure: add colliding pkg.py alongside pkg/__init__.py
            files["pkg.py"] = "def pick_blk(f): return 1\n"
            _a7, _v7 = _check_step()
            assert _a7.call_graph is not None
            self.assertTrue(any(e.reason == "ambiguous_module" for e in _a7.call_graph.import_edges))

            # Step 8: Delete pkg.py AND delete pkg/__init__.py -> PEP 420 namespace package!
            del files["pkg.py"]
            del files["pkg/__init__.py"]
            files["entry.py"] = (
                "from mlog import ucontrol\n"
                "from pkg import impl_a\n"
                "ucontrol.build(0, 0, impl_a.CONST_BLK, 0, 0)\n"
            )
            _a8, _v8 = _check_step()
            entry_recs = [
                r
                for r in _a8.file_reports["entry.py"].inference_records
                if r.location.opcode == "ucontrol.build"
            ]
            self.assertEqual(entry_recs[0].status, InferenceStatus.RESOLVED)
            self.assertEqual(entry_recs[0].resolved.name, "duo")  # type: ignore[union-attr]

            # Step 9: Recreate regular pkg.py replacing namespace pkg (delete pkg/impl_a.py & pkg/impl_b.py)
            del files["pkg/impl_a.py"]
            del files["pkg/impl_b.py"]
            files["pkg.py"] = (
                "from mlog import content\n"
                "class impl_a:\n"
                "    pass\n"
                "def get_new():\n"
                "    return content.blocks.cyclone\n"
            )
            _check_step()

            # Step 10: Edit + create new .mlog file alongside Python
            files["turret.mlog"] = "set u @flare\nubind u\nset b @copper\nubind b\n"
            _a10, v10 = _check_step()
            self.assertFalse(v10.is_valid)
            self.assertEqual(v10.by_code("MLOG-C001")[0].file, "turret.mlog")


class TestMetamorphicInvariants(unittest.TestCase):
    """Metamorphic transformations with explicit semantic invariants."""

    def _base_project(self) -> Dict[str, str]:
        return {
            "pkg/__init__.py": "",
            "pkg/helpers.py": (
                "from mlog import content, ucontrol\n"
                "DEFAULT_TURRET = content.blocks.duo\n"
                "def choose_turret(flag):\n"
                "    local_choice = DEFAULT_TURRET if flag else content.blocks.scatter\n"
                "    return local_choice\n"
                "def build_turret(blk):\n"
                "    ucontrol.build(0, 0, blk, 0, 0)\n"
            ),
            "main.py": (
                "from mlog import content\n"
                "from pkg.helpers import choose_turret, build_turret\n"
                "def helper_alpha():\n"
                "    return content.blocks.cyclone\n"
                "def helper_beta():\n"
                "    return content.items.copper\n"
                "chosen = choose_turret(cond)\n"
                "build_turret(chosen)\n"
                "build_turret(helper_alpha())\n"
                "build_turret(helper_beta())\n"
            ),
        }

    def _run_sig(self, files: Dict[str, str]) -> Dict[str, Any]:
        opts = AnalysisOptions(interprocedural=True, explain=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_project_files(root, files)
            return _semantic_signature(root, opts)

    def test_metamorphic_local_var_rename_and_comments_blank_lines(self) -> None:
        base = self._base_project()
        base_sig = self._run_sig(base)

        # 1. Rename unrelated local variable
        renamed_var = dict(base)
        renamed_var["pkg/helpers.py"] = renamed_var["pkg/helpers.py"].replace(
            "local_choice", "renamed_local_slot"
        )
        self.assertEqual(self._run_sig(renamed_var), base_sig)

        # 2. Add comments and blank lines
        commented = dict(base)
        commented["main.py"] = "# header comment\n\n" + base["main.py"] + "\n# trailing comment\n"
        commented["pkg/helpers.py"] = base["pkg/helpers.py"].replace(
            "def choose_turret", "# choose\n\ndef choose_turret"
        )
        self.assertEqual(self._run_sig(commented), base_sig)

    def test_metamorphic_import_alias_and_const_alias(self) -> None:
        base = self._base_project()
        base_sig = self._run_sig(base)

        # 3. Change import alias preserving target symbol
        aliased = dict(base)
        aliased["main.py"] = (
            "from mlog import content\n"
            "from pkg.helpers import choose_turret as ct, build_turret as bt\n"
            "def helper_alpha():\n"
            "    return content.blocks.cyclone\n"
            "def helper_beta():\n"
            "    return content.items.copper\n"
            "chosen = ct(cond)\n"
            "bt(chosen)\n"
            "bt(helper_alpha())\n"
            "bt(helper_beta())\n"
        )
        self.assertEqual(self._run_sig(aliased), base_sig)

        # 5. Convert constant to immutable alias chain
        const_aliased = dict(base)
        const_aliased["pkg/helpers.py"] = (
            "from mlog import content, ucontrol\n"
            "_RAW_TURRET = content.blocks.duo\n"
            "DEFAULT_TURRET = _RAW_TURRET\n"
            "def choose_turret(flag):\n"
            "    local_choice = DEFAULT_TURRET if flag else content.blocks.scatter\n"
            "    return local_choice\n"
            "def build_turret(blk):\n"
            "    ucontrol.build(0, 0, blk, 0, 0)\n"
        )
        const_sig = self._run_sig(const_aliased)
        self.assertEqual(const_sig["diagnostics"], base_sig["diagnostics"])
        self.assertEqual(const_sig["sink_outcomes_by_file"], base_sig["sink_outcomes_by_file"])
        self.assertEqual(const_sig["unknowns_by_file"], base_sig["unknowns_by_file"])

    def test_metamorphic_extract_intermediate_helper_and_reorder_functions(self) -> None:
        base = self._base_project()
        base_sig = self._run_sig(base)

        # 4. Extract helper into equivalent intermediate function
        extracted = dict(base)
        extracted["main.py"] = (
            "from mlog import content\n"
            "from pkg.helpers import choose_turret, build_turret\n"
            "def _wrap_alpha():\n"
            "    return content.blocks.cyclone\n"
            "def helper_alpha():\n"
            "    return _wrap_alpha()\n"
            "def helper_beta():\n"
            "    return content.items.copper\n"
            "chosen = choose_turret(cond)\n"
            "build_turret(chosen)\n"
            "build_turret(helper_alpha())\n"
            "build_turret(helper_beta())\n"
        )
        self.assertEqual(self._run_sig(extracted), base_sig)

        # 6. Reorder independent function declarations
        reordered = dict(base)
        reordered["main.py"] = (
            "from mlog import content\n"
            "from pkg.helpers import choose_turret, build_turret\n"
            "def helper_beta():\n"
            "    return content.items.copper\n"
            "def helper_alpha():\n"
            "    return content.blocks.cyclone\n"
            "chosen = choose_turret(cond)\n"
            "build_turret(chosen)\n"
            "build_turret(helper_alpha())\n"
            "build_turret(helper_beta())\n"
        )
        self.assertEqual(self._run_sig(reordered), base_sig)

    def test_metamorphic_add_unrelated_module_and_package_reexport(self) -> None:
        base = self._base_project()
        base_sig = self._run_sig(base)

        # 7. Add unrelated module: existing files' diagnostics, unknowns, and sink outcomes must stay identical
        with_unrel = dict(base)
        with_unrel["unrelated_extra.py"] = (
            "from mlog import content, ubind\n"
            "ubind(content.units.flare)\n"
        )
        unrel_sig = self._run_sig(with_unrel)
        for fname in base:
            self.assertEqual(
                unrel_sig["sink_outcomes_by_file"][fname],
                base_sig["sink_outcomes_by_file"][fname],
            )
            self.assertEqual(
                unrel_sig["unknowns_by_file"].get(fname, []),
                base_sig["unknowns_by_file"].get(fname, []),
            )
        self.assertEqual(
            [d for d in unrel_sig["diagnostics"] if d[2] != "unrelated_extra.py"],
            base_sig["diagnostics"],
        )

        # 8. Convert direct import `from pkg.helpers import ...` to package re-export `from pkg import ...`
        reexp = dict(base)
        reexp["pkg/__init__.py"] = "from .helpers import choose_turret, build_turret\n"
        reexp["main.py"] = base["main.py"].replace("from pkg.helpers import", "from pkg import")
        self.assertEqual(self._run_sig(reexp), base_sig)

        # 9. Negative control: actual semantic change (copper -> duo) MUST change diagnostics!
        fixed = dict(base)
        fixed["main.py"] = fixed["main.py"].replace("content.items.copper", "content.blocks.duo")
        fixed_sig = self._run_sig(fixed)
        self.assertNotEqual(fixed_sig["diagnostics"], base_sig["diagnostics"])


if __name__ == "__main__":
    unittest.main()

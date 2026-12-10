"""Deterministic property-based project tests and cache equivalence verification."""

from __future__ import annotations

import random
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    InferenceStatus,
    analyze_project,
    validate_project,
)
from tests.content_verification_harness import (
    generate_random_project,
    mutate_random_project,
    shrink_failing_project,
    sync_project_files,
    verify_differential_step,
    verify_provenance_dag_integrity,
)


class TestPropertyBasedProjects(unittest.TestCase):
    """Deterministic seeded property-based differential & soundness tests."""

    def test_seeded_random_projects_and_mutations_differential_soundness(self) -> None:
        opts = AnalysisOptions(interprocedural=True, explain=True)
        for seed in range(12):
            rng = random.Random(seed)
            files = generate_random_project(rng, n_modules=5, include_cycles=True)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "proj"
                root.mkdir()
                mem_cache = AnalysisCache(CacheOptions(persist=False))
                jdir = Path(tmp) / "jcache"
                sdir = Path(tmp) / "scache"
                json_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=jdir, backend="json"))
                sqlite_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=sdir, backend="sqlite"))

                for step in range(4):
                    if step > 0:
                        files = mutate_random_project(rng, files)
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
                    # Soundness invariant: all file_reports keys match analyzed files
                    self.assertEqual(set(rep_a.file_reports.keys()), set(rep_a.files))
                    self.assertEqual(set(rep_v.file_reports.keys()), set(rep_v.project_report.files))
                    # Soundness invariant: every RESOLVED record has non-None ContentDef
                    for frep in rep_a.file_reports.values():
                        for rec in frep.inference_records:
                            if rec.status == InferenceStatus.RESOLVED:
                                self.assertIsNotNone(rec.resolved)
                            elif rec.status == InferenceStatus.AMBIGUOUS:
                                self.assertGreater(len(rec.candidates), 1)

    def test_delta_debugging_shrinker_minimizes_counterexample(self) -> None:
        files: Dict[str, str] = {
            "unused_a.py": "from mlog import content\nx = content.items.copper\n",
            "unused_b.py": "from mlog import content\ny = content.items.lead\n",
            "target.py": (
                "from mlog import content, ucontrol\n"
                "a = content.blocks.duo\n"
                "b = content.items.copper\n"
                "ucontrol.build(0, 0, b, 0, 0)\n"
            ),
        }

        def _has_c001(candidate: Dict[str, str]) -> bool:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sync_project_files(root, candidate)
                val = validate_project(root, interprocedural=True)
                return len(val.by_code("MLOG-C001")) > 0

        minimized = shrink_failing_project(files, _has_c001)
        self.assertEqual(list(minimized.keys()), ["target.py"])
        self.assertNotIn("unused_a.py", minimized)
        self.assertNotIn("a = content.blocks.duo", minimized["target.py"])
        self.assertTrue(_has_c001(minimized))


class TestCacheAndIncrementalVerification(unittest.TestCase):
    """Comprehensive cache backend equivalence, invalidation, concurrency, and recovery."""

    def test_structural_graph_changes_and_unrelated_preservation(self) -> None:
        opts = AnalysisOptions(interprocedural=True, explain=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            files: Dict[str, str] = {
                "pkg/__init__.py": "from .a import fn\n",
                "pkg/a.py": "from mlog import content\ndef fn(): return content.blocks.duo\n",
                "pkg/b.py": "from mlog import content\ndef fn(): return content.items.copper\n",
                "caller.py": "from mlog import ucontrol\nfrom pkg import fn\nucontrol.build(0, 0, fn(), 0, 0)\n",
                "unrel_0.py": "from mlog import content, ubind\nubind(content.units.flare)\n",
                "unrel_1.py": "from mlog import content, ubind\nubind(content.units.dagger)\n",
            }
            sync_project_files(root, files)

            for backend in ("json", "sqlite"):
                cdir = Path(tmp) / f"cache_{backend}"
                cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))

                v0 = validate_project(root, options=opts, cache=cache)
                self.assertTrue(v0.is_valid)

                # Unrelated files stay cached when pkg/__init__.py changes re-export to pkg.b
                files["pkg/__init__.py"] = "from .b import fn\n"
                sync_project_files(root, files)
                v1 = validate_project(root, options=opts, cache=cache)
                assert v1.cache_stats is not None
                self.assertEqual(v1.cache_stats.hits, 4)  # pkg/a, pkg/b, unrel_0, unrel_1
                self.assertEqual(v1.cache_stats.misses, 2)  # pkg/__init__, caller
                self.assertFalse(v1.is_valid)
                self.assertEqual(v1.to_json(include_explanations=True), validate_project(root, options=opts).to_json(include_explanations=True))

                # Graph-only change (create colliding pkg.py without editing existing files)
                files["pkg.py"] = "def fn(): return 1\n"
                sync_project_files(root, files)
                v2 = validate_project(root, options=opts, cache=cache)
                assert v2.cache_stats is not None
                self.assertTrue(v2.is_valid)
                self.assertGreaterEqual(v2.cache_stats.hits, 2)  # unrel_0, unrel_1 still hit!
                self.assertEqual(v2.to_json(include_explanations=True), validate_project(root, options=opts).to_json(include_explanations=True))

                # Concurrent readers against warm cache
                def _read_worker(_idx: int) -> str:
                    c = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                    return validate_project(root, options=opts, cache=c).to_json(include_explanations=True)

                with ThreadPoolExecutor(max_workers=4) as pool:
                    outs = list(pool.map(_read_worker, range(4)))
                for o in outs:
                    self.assertEqual(o, v2.to_json(include_explanations=True))

                # Corrupt recovery
                if backend == "json":
                    for ef in (cdir / "entries").glob("*.json"):
                        ef.write_bytes(b"{corrupt")
                        break
                else:
                    (cdir / "cache.sqlite3").write_bytes(b"corrupted sqlite")
                c_rec = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend=backend))
                v_rec = validate_project(root, options=opts, cache=c_rec)
                self.assertEqual(v_rec.to_json(include_explanations=True), v2.to_json(include_explanations=True))

                # Restore initial state for next backend iteration
                del files["pkg.py"]
                files["pkg/__init__.py"] = "from .a import fn\n"
                sync_project_files(root, files)


if __name__ == "__main__":
    unittest.main()

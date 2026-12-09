"""Tests for incremental project analysis, validation, and layered caching."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    analyze_project,
    explain_diagnostic,
    explain_inference,
    main as cli_main,
    validate_project,
)


def _create_sample_project(root: Path) -> None:
    (root / "a.py").write_text(
        "from mlog import content, ulocate\nore = content.items.lead\nulocate.ore(ore)\n",
        encoding="utf-8",
    )
    (root / "b.mlog").write_text(
        "set u @flare\nubind u\nsensor c core1 @coal\n",
        encoding="utf-8",
    )


class TestIncrementalAnalysisCache(unittest.TestCase):
    def test_first_run_miss_and_second_run_hit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_project(root)
            cache = AnalysisCache()

            rep1 = analyze_project(root, dataflow=True, cache=cache)
            assert rep1.cache_stats is not None
            self.assertEqual(rep1.cache_stats.hits, 0)
            self.assertEqual(rep1.cache_stats.misses, 2)
            self.assertEqual(rep1.cache_stats.added_files, ("a.py", "b.mlog"))

            rep2 = analyze_project(root, dataflow=True, cache=cache)
            assert rep2.cache_stats is not None
            self.assertEqual(rep2.cache_stats.hits, 2)
            self.assertEqual(rep2.cache_stats.misses, 0)
            self.assertEqual(rep2.cache_stats.unchanged_files, ("a.py", "b.mlog"))

            # Exact equivalence with full non-cached analysis
            full = analyze_project(root, dataflow=True)
            self.assertEqual(rep2.to_json(), full.to_json())

    def test_same_size_edit_add_delete_and_rename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_project(root)
            cache = AnalysisCache()
            opts = AnalysisOptions(dataflow=True, explain=True)

            validate_project(root, options=opts, cache=cache)

            # Same byte length edit: "lead" (4 chars) -> "coal" (4 chars)
            old_bytes = (root / "a.py").read_bytes()
            new_text = "from mlog import content, ulocate\nore = content.items.coal\nulocate.ore(ore)\n"
            self.assertEqual(len(new_text.encode("utf-8")), len(old_bytes))
            (root / "a.py").write_text(new_text, encoding="utf-8")

            val_mod = validate_project(root, options=opts, cache=cache)
            assert val_mod.cache_stats is not None
            self.assertEqual(val_mod.cache_stats.modified_files, ("a.py",))
            self.assertEqual(val_mod.cache_stats.unchanged_files, ("b.mlog",))
            self.assertEqual(val_mod.cache_stats.hits, 1)
            self.assertEqual(val_mod.cache_stats.misses, 1)
            self.assertEqual(val_mod.cache_stats.validation_hits, 1)
            self.assertEqual(val_mod.cache_stats.validation_misses, 1)
            self.assertEqual(
                val_mod.to_json(include_explanations=True),
                validate_project(root, options=opts).to_json(include_explanations=True),
            )

            # Add new file with an error, rename b.mlog -> c.mlog, delete a.py
            (root / "bad.py").write_text(
                "from mlog import content, ubind\nx = content.items.copper\nubind(x)\n",
                encoding="utf-8",
            )
            (root / "b.mlog").rename(root / "c.mlog")
            (root / "a.py").unlink()

            val_changed = validate_project(root, options=opts, cache=cache)
            assert val_changed.cache_stats is not None
            self.assertEqual(val_changed.cache_stats.added_files, ("bad.py", "c.mlog"))
            self.assertEqual(val_changed.cache_stats.removed_files, ("a.py", "b.mlog"))
            self.assertFalse(val_changed.is_valid)
            self.assertNotIn("a.py", val_changed.file_reports)
            self.assertNotIn("b.mlog", val_changed.file_reports)
            self.assertIn("c.mlog", val_changed.file_reports)
            self.assertEqual(
                val_changed.to_json(include_explanations=True),
                validate_project(root, options=opts).to_json(include_explanations=True),
            )

            # Fix bad.py -> stale error diagnostic must disappear completely
            (root / "bad.py").write_text(
                "from mlog import content, ubind\nx = content.units.flare\nubind(x)\n",
                encoding="utf-8",
            )
            val_fixed = validate_project(root, options=opts, cache=cache)
            self.assertTrue(val_fixed.is_valid)
            self.assertEqual(len(val_fixed.errors), 0)

    def test_options_and_registry_fingerprint_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "flow.py").write_text(
                "from mlog import content, ubind\nx = content.items.copper\nubind(x)\n",
                encoding="utf-8",
            )
            fp_box = ["fp-v1"]
            cache = AnalysisCache(registry_fingerprint_fn=lambda: fp_box[0])

            # dataflow=False -> legacy (0 errors)
            rep_no_df = validate_project(root, dataflow=False, cache=cache)
            self.assertTrue(rep_no_df.is_valid)

            # dataflow=True -> must NOT hit dataflow=False entry! Must detect MLOG-C001
            rep_df = validate_project(root, dataflow=True, cache=cache)
            assert rep_df.cache_stats is not None
            self.assertEqual(rep_df.cache_stats.hits, 0)
            self.assertEqual(rep_df.cache_stats.misses, 1)
            self.assertFalse(rep_df.is_valid)

            # explain=True has distinct key from explain=False
            rep_exp = validate_project(root, options=AnalysisOptions(dataflow=True, explain=True), cache=cache)
            assert rep_exp.cache_stats is not None
            self.assertEqual(rep_exp.cache_stats.hits, 0)

            # Registry fingerprint changes -> must miss and re-analyze
            fp_box[0] = "fp-v2"
            rep_fp2 = validate_project(root, options=AnalysisOptions(dataflow=True, explain=True), cache=cache)
            assert rep_fp2.cache_stats is not None
            self.assertEqual(rep_fp2.cache_stats.hits, 0)
            self.assertEqual(rep_fp2.cache_stats.misses, 1)

    def test_persistent_cache_across_processes_corrupt_recovery_and_eviction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "cache_store"
            (root / "p.py").write_text(
                "from mlog import content, ubind\na = content.items.copper\nb = a\nubind(b)\n",
                encoding="utf-8",
            )

            # Subprocess 1: cold persistent run
            repo_root = Path(__file__).resolve().parent.parent
            sub1 = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from mlog import AnalysisCache, AnalysisOptions, CacheOptions, validate_project\n"
                        f"c = AnalysisCache(CacheOptions(persist=True, cache_dir={str(cache_dir)!r}))\n"
                        f"r = validate_project({str(root)!r}, options=AnalysisOptions(dataflow=True, explain=True), cache=c)\n"
                        "assert r.cache_stats.misses == 1 and r.cache_stats.hits == 0\n"
                    ),
                ],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
            )
            self.assertEqual(sub1.returncode, 0, sub1.stdout + sub1.stderr)

            # Subprocess 2: fresh process warms from disk and preserves provenance DAG
            sub2 = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from mlog import AnalysisCache, AnalysisOptions, CacheOptions, explain_diagnostic, validate_project\n"
                        f"c = AnalysisCache(CacheOptions(persist=True, cache_dir={str(cache_dir)!r}))\n"
                        f"r = validate_project({str(root)!r}, options=AnalysisOptions(dataflow=True, explain=True), cache=c)\n"
                        "assert r.cache_stats.hits == 1 and r.cache_stats.misses == 0\n"
                        "assert r.cache_stats.validation_hits == 1\n"
                        "d_exp = explain_diagnostic(r.errors[0], r)\n"
                        "assert [s.location.line for s in d_exp.linked_inferences[0].steps] == [2, 2, 3, 4]\n"
                    ),
                ],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
            )
            self.assertEqual(sub2.returncode, 0, sub2.stdout + sub2.stderr)

            # Corrupt every cached JSON entry on disk -> must recover cleanly without crashing
            entries_dir = cache_dir / "entries"
            entry_files = list(entries_dir.glob("*.json"))
            self.assertGreaterEqual(len(entry_files), 2)
            for ef in entry_files:
                ef.write_text("{corrupt json!!!", encoding="utf-8")

            c_recover = AnalysisCache(CacheOptions(persist=True, cache_dir=cache_dir))
            rep_rec = validate_project(
                root,
                options=AnalysisOptions(dataflow=True, explain=True),
                cache=c_recover,
            )
            assert rep_rec.cache_stats is not None
            self.assertEqual(rep_rec.cache_stats.misses, 1)
            self.assertFalse(rep_rec.is_valid)

            # Eviction limit on disk & clear() does not delete user project files
            c_small = AnalysisCache(
                CacheOptions(persist=True, cache_dir=cache_dir, max_entries=1, max_disk_entries=1)
            )
            (root / "q.py").write_text("from mlog import content\nx = content.items.lead\n", encoding="utf-8")
            analyze_project(root, cache=c_small)
            self.assertLessEqual(len(list(entries_dir.glob("*.json"))), 1)
            c_small.clear()
            self.assertTrue((root / "p.py").exists())
            self.assertTrue((root / "q.py").exists())

    def test_cli_cache_flags_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_sample_project(root)
            cdir = root / "my_cache"

            # Default CLI (no --cache): does not create cache dir
            self.assertEqual(cli_main(["analyze", str(root)]), 0)
            self.assertFalse((root / ".mlog_cache").exists())

            # With --cache --cache-dir --cache-stats
            self.assertEqual(
                cli_main(["validate", str(root), "--cache", "--cache-dir", str(cdir), "--cache-stats"]),
                0,
            )
            self.assertTrue(cdir.exists())

            # --no-cache overrides --cache-dir
            self.assertEqual(
                cli_main(["analyze", str(root), "--no-cache", "--cache-dir", str(cdir)]),
                0,
            )

            # --clear-cache clears existing cache and still runs cleanly
            self.assertEqual(
                cli_main(["validate", str(root), "--clear-cache", "--cache", "--cache-dir", str(cdir)]),
                0,
            )

    def test_mypy_and_pyright_cache_typing(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        targets = [
            repo_root / "mlog" / "content_cache.py",
            repo_root / "examples" / "incremental_analysis.py",
        ]
        for f in targets:
            mypy_res = subprocess.run(
                [sys.executable, "-m", "mypy", "--no-native-parser", "--follow-imports=silent", str(f)],
                capture_output=True,
                text=True,
                cwd=str(repo_root),
            )
            self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

            pyright_bin = shutil.which("pyright")
            if pyright_bin:
                pr_res = subprocess.run(
                    [pyright_bin, str(f)],
                    capture_output=True,
                    text=True,
                    cwd=str(repo_root),
                )
                self.assertEqual(pr_res.returncode, 0, pr_res.stdout + pr_res.stderr)


if __name__ == "__main__":
    unittest.main()

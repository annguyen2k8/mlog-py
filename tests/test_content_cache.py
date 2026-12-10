"""Tests for incremental project analysis, validation, concurrency, and crash recovery."""

from __future__ import annotations

import errno
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    analyze_project,
    build_analysis_trace,
    explain_diagnostic,
    explain_inference,
    main as cli_main,
    validate_project,
)
from mlog import content_cache as _cc


REPO_ROOT = Path(__file__).resolve().parent.parent


def _create_sample_project(root: Path) -> None:
    (root / "a.py").write_text(
        "from mlog import content, ulocate\nore = content.items.lead\nulocate.ore(ore)\n",
        encoding="utf-8",
    )
    (root / "b.mlog").write_text(
        "set u @flare\nubind u\nsensor c core1 @coal\n",
        encoding="utf-8",
    )


def _worker_validate_project(args: tuple[str, str, str]) -> tuple[int, int, int, int, str]:
    proj_dir, cache_dir, backend = args
    opts = AnalysisOptions(dataflow=True, explain=True)
    cache = AnalysisCache(
        CacheOptions(enabled=True, persist=True, cache_dir=cache_dir, backend=backend)
    )
    rep = validate_project(proj_dir, options=opts, cache=cache)
    assert rep.cache_stats is not None
    return (
        rep.cache_stats.hits,
        rep.cache_stats.misses,
        rep.cache_stats.validation_hits,
        rep.cache_stats.disk_errors,
        rep.to_json(include_explanations=True),
    )


def _worker_put_distinct(args: tuple[str, str, str, int]) -> int:
    proj_dir, cache_dir, backend, worker_id = args
    opts = AnalysisOptions(dataflow=True, explain=True)
    cache = AnalysisCache(
        CacheOptions(enabled=True, persist=True, cache_dir=cache_dir, backend=backend)
    )
    rep = validate_project(proj_dir, options=opts, cache=cache)
    assert rep.cache_stats is not None
    return len(rep.file_reports) + worker_id * 0


def _worker_clear_loop(args: tuple[str, str, int]) -> int:
    cache_dir, backend, iterations = args
    cache = AnalysisCache(
        CacheOptions(enabled=True, persist=True, cache_dir=cache_dir, backend=backend)
    )
    for i in range(iterations):
        if i % 2 == 0:
            cache.clear()
        else:
            cache.invalidate("a.py")
    return iterations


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

            rep_no_df = validate_project(root, dataflow=False, cache=cache)
            self.assertTrue(rep_no_df.is_valid)

            rep_df = validate_project(root, dataflow=True, cache=cache)
            assert rep_df.cache_stats is not None
            self.assertEqual(rep_df.cache_stats.hits, 0)
            self.assertEqual(rep_df.cache_stats.misses, 1)
            self.assertFalse(rep_df.is_valid)

            rep_exp = validate_project(
                root, options=AnalysisOptions(dataflow=True, explain=True), cache=cache
            )
            assert rep_exp.cache_stats is not None
            self.assertEqual(rep_exp.cache_stats.hits, 0)

            fp_box[0] = "fp-v2"
            rep_fp2 = validate_project(
                root, options=AnalysisOptions(dataflow=True, explain=True), cache=cache
            )
            assert rep_fp2.cache_stats is not None
            self.assertEqual(rep_fp2.cache_stats.hits, 0)
            self.assertEqual(rep_fp2.cache_stats.misses, 1)

    def test_persistent_cache_across_processes_corrupt_recovery_and_eviction(self) -> None:
        for backend in ("json", "sqlite"):
            with self.subTest(backend=backend):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp) / "proj"
                    root.mkdir()
                    cache_dir = Path(tmp) / "cache_store"
                    (root / "p.py").write_text(
                        "from mlog import content, ubind\n"
                        "a = content.items.copper\n"
                        "b = a\n"
                        "ubind(b)\n",
                        encoding="utf-8",
                    )

                    sub1 = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            (
                                "from mlog import AnalysisCache, AnalysisOptions, CacheOptions, validate_project\n"
                                f"c = AnalysisCache(CacheOptions(persist=True, cache_dir={str(cache_dir)!r}, backend={backend!r}))\n"
                                f"r = validate_project({str(root)!r}, options=AnalysisOptions(dataflow=True, explain=True), cache=c)\n"
                                "assert r.cache_stats.misses == 1 and r.cache_stats.hits == 0\n"
                            ),
                        ],
                        cwd=str(REPO_ROOT),
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(sub1.returncode, 0, sub1.stdout + sub1.stderr)

                    sub2 = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            (
                                "from mlog import AnalysisCache, AnalysisOptions, CacheOptions, explain_diagnostic, validate_project\n"
                                f"c = AnalysisCache(CacheOptions(persist=True, cache_dir={str(cache_dir)!r}, backend={backend!r}))\n"
                                f"r = validate_project({str(root)!r}, options=AnalysisOptions(dataflow=True, explain=True), cache=c)\n"
                                "assert r.cache_stats.hits == 1 and r.cache_stats.misses == 0\n"
                                "assert r.cache_stats.validation_hits == 1\n"
                                "d_exp = explain_diagnostic(r.errors[0], r)\n"
                                "assert [s.location.line for s in d_exp.linked_inferences[0].steps] == [2, 2, 3, 4]\n"
                            ),
                        ],
                        cwd=str(REPO_ROOT),
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(sub2.returncode, 0, sub2.stdout + sub2.stderr)

                    if backend == "json":
                        entries_dir = cache_dir / "entries"
                        entry_files = list(entries_dir.glob("*.json"))
                        self.assertGreaterEqual(len(entry_files), 2)
                        for ef in entry_files:
                            ef.write_text("{corrupt json!!!", encoding="utf-8")
                    else:
                        (cache_dir / "cache.sqlite3").write_bytes(b"NOT A SQLITE DB" * 16)

                    c_recover = AnalysisCache(
                        CacheOptions(persist=True, cache_dir=cache_dir, backend=backend)
                    )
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
                        CacheOptions(
                            persist=True,
                            cache_dir=cache_dir,
                            backend=backend,
                            max_entries=1,
                            max_disk_entries=1,
                        )
                    )
                    (root / "q.py").write_text(
                        "from mlog import content\nx = content.items.lead\n",
                        encoding="utf-8",
                    )
                    analyze_project(root, cache=c_small)
                    if backend == "json":
                        self.assertLessEqual(len(list((cache_dir / "entries").glob("*.json"))), 1)
                    else:
                        con = sqlite3.connect(str(cache_dir / "cache.sqlite3"))
                        cnt = con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
                        con.close()
                        self.assertLessEqual(cnt, 1)
                    c_small.clear()
                    self.assertTrue((root / "p.py").exists())
                    self.assertTrue((root / "q.py").exists())

    def test_checksum_tampering_schema_corruption_and_version_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            cdir = Path(tmp) / "cache"
            (root / "m.py").write_text(
                "from mlog import content, ubind\nx = content.items.copper\nubind(x)\n",
                encoding="utf-8",
            )
            opts = AnalysisOptions(dataflow=True, explain=True)
            cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="json"))
            full = validate_project(root, options=opts, cache=cache)
            expected_json = full.to_json(include_explanations=True)

            # 1. Valid JSON syntax with tampered data field (copper -> lead) must fail checksum!
            entries_dir = cdir / "entries"
            for ef in entries_dir.glob("*.json"):
                obj = json.loads(ef.read_text(encoding="utf-8"))
                if obj["kind"] == "analysis":
                    obj["data"]["source_kind"] = "mlog"  # tamper without updating payload_sha256
                    ef.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")

            c2 = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="json"))
            rec = validate_project(root, options=opts, cache=c2)
            assert rec.cache_stats is not None
            self.assertGreaterEqual(rec.cache_stats.corrupt_entries_ignored, 1)
            self.assertEqual(rec.cache_stats.misses, 1)
            self.assertEqual(rec.to_json(include_explanations=True), expected_json)

            # 2. Schema-invalid payload with matching checksum (negative step index / cycle trick)
            for ef in entries_dir.glob("*.json"):
                obj = json.loads(ef.read_text(encoding="utf-8"))
                if obj["kind"] == "analysis" and obj["data"]["step_table"]:
                    obj["data"]["step_table"][0]["inputs"] = [-1]
                    data_bytes = json.dumps(obj["data"], separators=(",", ":")).encode("utf-8")
                    obj["payload_sha256"] = _cc._entry_checksum(
                        "analysis", obj["digest"], obj["file_key"], data_bytes
                    )
                    ef.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")

            c3 = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="json"))
            rec3 = validate_project(root, options=opts, cache=c3)
            assert rec3.cache_stats is not None
            self.assertGreaterEqual(rec3.cache_stats.corrupt_entries_ignored, 1)
            self.assertEqual(rec3.to_json(include_explanations=True), expected_json)

            # 3. Incompatible v1 schema version & truncated index.json & dead index ref
            (cdir / "index.json").write_text('{"schema_version": 1, "entries": {"dead": {"file_key": "x"}}}', encoding="utf-8")
            for ef in entries_dir.glob("*.json"):
                obj = json.loads(ef.read_text(encoding="utf-8"))
                obj["schema_version"] = 1
                ef.write_text(json.dumps(obj), encoding="utf-8")
            c4 = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir, backend="json"))
            rec4 = validate_project(root, options=opts, cache=c4)
            assert rec4.cache_stats is not None
            self.assertEqual(rec4.cache_stats.misses, 1)
            self.assertEqual(rec4.to_json(include_explanations=True), expected_json)

            # 4. SQLite checksum tampering
            sdir = Path(tmp) / "scache"
            sc = AnalysisCache(CacheOptions(persist=True, cache_dir=sdir, backend="sqlite"))
            validate_project(root, options=opts, cache=sc)
            con = sqlite3.connect(str(sdir / "cache.sqlite3"))
            con.execute("UPDATE entries SET data = replace(data, '\"python\"', '\"mlog\"')")
            con.commit()
            con.close()
            sc2 = AnalysisCache(CacheOptions(persist=True, cache_dir=sdir, backend="sqlite"))
            srec = validate_project(root, options=opts, cache=sc2)
            assert srec.cache_stats is not None
            self.assertGreaterEqual(srec.cache_stats.corrupt_entries_ignored, 1)
            self.assertEqual(srec.to_json(include_explanations=True), expected_json)

    def test_crash_artifacts_orphan_tmp_and_clear_scope_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            cdir = Path(tmp) / "cache"
            cdir.mkdir()
            (root / "a.py").write_text(
                "from mlog import content\nx = content.items.lead\n", encoding="utf-8"
            )

            # Unrelated user files inside cache_dir must NEVER be deleted by clear()
            user_json = cdir / "custom_config.json"
            user_json.write_text('{"keep": true}', encoding="utf-8")
            (cdir / "entries").mkdir(parents=True, exist_ok=True)
            user_entry_json = cdir / "entries" / "not_a_cache_digest.json"
            user_entry_json.write_text('{"keep": true}', encoding="utf-8")

            # Leftover truncated temp files from simulated SIGKILL before os.replace
            orphan_tmp1 = cdir / "entries" / ".deadbeef.json.tmp.99999.0.part"
            orphan_tmp1.write_text('{"partial": ', encoding="utf-8")
            orphan_tmp2 = cdir / ".index.json.tmp.99999.1.part"
            orphan_tmp2.write_text('{"partial": ', encoding="utf-8")

            # Corrupt index.json with nonexistent entry ref
            (cdir / "index.json").write_text("{truncated", encoding="utf-8")

            cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir))
            rep = analyze_project(root, dataflow=True, cache=cache)
            self.assertEqual(len(rep.files), 1)
            # Orphan temp files cleaned up under exclusive flush lock
            self.assertFalse(orphan_tmp1.exists())
            self.assertFalse(orphan_tmp2.exists())

            # clear() removes managed cache entries while keeping user files intact
            cache.clear()
            self.assertTrue(user_json.exists())
            self.assertTrue(user_entry_json.exists())
            self.assertEqual(
                [p for p in (cdir / "entries").glob("*.json") if p.name != "not_a_cache_digest.json"],
                [],
            )

    def test_readonly_disk_full_timeout_and_unsupported_lock_graceful_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _create_sample_project(root)
            cdir = Path(tmp) / "ro_cache"
            opts = AnalysisOptions(dataflow=True, explain=True)
            expected = validate_project(root, options=opts).to_json(include_explanations=True)

            # Warm the cache first, then make cache_dir read-only
            for backend in ("json", "sqlite"):
                bdir = Path(tmp) / f"ro_{backend}"
                warm_c = AnalysisCache(CacheOptions(persist=True, cache_dir=bdir, backend=backend))
                validate_project(root, options=opts, cache=warm_c)

                # Simulate read-only directory (skip chmod check only if running as root)
                if hasattr(os, "geteuid") and os.geteuid() != 0:
                    os.chmod(bdir, 0o555)
                    try:
                        ro_reader = AnalysisCache(
                            CacheOptions(persist=True, cache_dir=bdir, backend=backend)
                        )
                        ro_rep = validate_project(root, options=opts, cache=ro_reader)
                        self.assertEqual(ro_rep.to_json(include_explanations=True), expected)
                        self.assertEqual(ro_rep.cache_stats.hits, 2)  # type: ignore[union-attr]

                        # Modify a file -> write fails gracefully without crashing analyzer!
                        (root / "a.py").write_text(
                            "from mlog import content, ulocate\nore = content.items.coal\nulocate.ore(ore)\n",
                            encoding="utf-8",
                        )
                        ro_writer = AnalysisCache(
                            CacheOptions(persist=True, cache_dir=bdir, backend=backend)
                        )
                        ro_mod = validate_project(root, options=opts, cache=ro_writer)
                        self.assertEqual(
                            ro_mod.to_json(include_explanations=True),
                            validate_project(root, options=opts).to_json(include_explanations=True),
                        )
                        self.assertGreaterEqual(ro_writer.disk_errors, 1)
                    finally:
                        os.chmod(bdir, 0o755)
                        _create_sample_project(root)

            # Simulated ENOSPC during disk write
            with mock.patch.object(
                _cc, "_atomic_write_bytes", side_effect=OSError(errno.ENOSPC, "No space left")
            ):
                full_disk_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir))
                rep = validate_project(root, options=opts, cache=full_disk_cache)
                self.assertEqual(rep.to_json(include_explanations=True), expected)
                self.assertGreaterEqual(full_disk_cache.disk_errors, 1)

            # Simulated lock timeout while another process holds exclusive lock on .mlog_cache.lock
            lock_dir = Path(tmp) / "locked_cache"
            lock_dir.mkdir()
            lock_file = lock_dir / _cc.LOCK_FILENAME
            holder = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        "import fcntl, sys, time\n"
                        f"f = open({str(lock_file)!r}, 'a+b')\n"
                        "fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n"
                        "print('LOCKED', flush=True)\n"
                        "time.sleep(5)\n"
                    ),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert holder.stdout is not None
                ready = holder.stdout.readline().strip()
                self.assertEqual(ready, "LOCKED")
                timeout_cache = AnalysisCache(
                    CacheOptions(persist=True, cache_dir=lock_dir, lock_timeout=0.05)
                )
                rep_to = validate_project(root, options=opts, cache=timeout_cache)
                self.assertEqual(rep_to.to_json(include_explanations=True), expected)
                self.assertGreaterEqual(timeout_cache.disk_errors, 1)
            finally:
                holder.kill()
                holder.wait(timeout=5)
                if holder.stdout is not None:
                    holder.stdout.close()
                if holder.stderr is not None:
                    holder.stderr.close()

            # Simulated unsupported OS locking fallback
            with mock.patch.object(_cc, "_fcntl", None), mock.patch.object(_cc, "_msvcrt", None):
                fb_dir = Path(tmp) / "fallback_cache"
                fb_cache = AnalysisCache(CacheOptions(persist=True, cache_dir=fb_dir))
                rep_fb = validate_project(root, options=opts, cache=fb_cache)
                self.assertFalse(fb_cache.locking_supported)
                self.assertEqual(rep_fb.to_json(include_explanations=True), expected)

    def test_multiprocess_concurrent_reads_writes_and_clear(self) -> None:
        for backend in ("json", "sqlite"):
            with self.subTest(backend=backend):
                with tempfile.TemporaryDirectory() as tmp:
                    cdir = Path(tmp) / f"shared_{backend}"
                    proj_main = Path(tmp) / "main_proj"
                    proj_main.mkdir()
                    _create_sample_project(proj_main)
                    expected_main = validate_project(
                        proj_main, options=AnalysisOptions(dataflow=True, explain=True)
                    ).to_json(include_explanations=True)

                    # 1. Concurrent writes to SAME key from 4 processes
                    with ProcessPoolExecutor(max_workers=4) as ex:
                        same_res = list(
                            ex.map(
                                _worker_validate_project,
                                [(str(proj_main), str(cdir), backend)] * 4,
                            )
                        )
                    for _h, _m, _vh, d_err, out_json in same_res:
                        self.assertEqual(d_err, 0)
                        self.assertEqual(out_json, expected_main)

                    # 2. Concurrent reads from 4 processes -> all hits!
                    with ProcessPoolExecutor(max_workers=4) as ex:
                        read_res = list(
                            ex.map(
                                _worker_validate_project,
                                [(str(proj_main), str(cdir), backend)] * 4,
                            )
                        )
                    for hits, misses, vhits, d_err, out_json in read_res:
                        self.assertEqual(hits, 2)
                        self.assertEqual(misses, 0)
                        self.assertEqual(vhits, 2)
                        self.assertEqual(d_err, 0)
                        self.assertEqual(out_json, expected_main)

                    # 3. Concurrent writes to DISTINCT keys from 4 processes -> zero lost updates!
                    cdir_distinct = Path(tmp) / f"distinct_{backend}"
                    shards = []
                    for w in range(4):
                        sp = Path(tmp) / f"shard_{w}"
                        sp.mkdir()
                        (sp / f"mod_{w}.py").write_text(
                            f"from mlog import content, ubind\nx = content.items.copper\nubind(x)\n# w{w}\n",
                            encoding="utf-8",
                        )
                        shards.append(sp)

                    with ProcessPoolExecutor(max_workers=4) as ex:
                        list(
                            ex.map(
                                _worker_put_distinct,
                                [(str(sp), str(cdir_distinct), backend, idx) for idx, sp in enumerate(shards)],
                            )
                        )
                    # Every shard must now hit cleanly in a fresh process!
                    for sp in shards:
                        c_check = AnalysisCache(
                            CacheOptions(persist=True, cache_dir=cdir_distinct, backend=backend)
                        )
                        r_check = validate_project(
                            sp,
                            options=AnalysisOptions(dataflow=True, explain=True),
                            cache=c_check,
                        )
                        assert r_check.cache_stats is not None
                        self.assertEqual(r_check.cache_stats.hits, 1)
                        self.assertEqual(r_check.cache_stats.misses, 0)
                        self.assertEqual(r_check.cache_stats.validation_hits, 1)

                    # 4. Concurrent clear/invalidate alongside concurrent read/write
                    with ProcessPoolExecutor(max_workers=4) as ex:
                        f_clear = ex.submit(_worker_clear_loop, (str(cdir), backend, 6))
                        f_rw = [
                            ex.submit(_worker_validate_project, (str(proj_main), str(cdir), backend))
                            for _ in range(3)
                        ]
                        self.assertEqual(f_clear.result(), 6)
                        for fut in f_rw:
                            _h, _m, _vh, _d_err, out_json = fut.result()
                            self.assertEqual(out_json, expected_main)

    def test_repeated_incremental_cycles_and_provenance_dag_fidelity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            cdir = Path(tmp) / "cache"
            opts = AnalysisOptions(dataflow=True, explain=True)
            cache = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir))

            # Diamond alias provenance DAG in Python DSL
            (root / "dag.py").write_text(
                "from mlog import content, ubind\n"
                "src = content.items.copper\n"
                "left = src\n"
                "right = left\n"
                "ubind(right)\n",
                encoding="utf-8",
            )
            r0 = validate_project(root, options=opts, cache=cache)
            full0 = validate_project(root, options=opts)
            self.assertEqual(r0.to_json(include_explanations=True), full0.to_json(include_explanations=True))

            # Fresh cache instance checks trace & diagnostic explanation fidelity
            cache_warm = AnalysisCache(CacheOptions(persist=True, cache_dir=cdir))
            r_warm = validate_project(root, options=opts, cache=cache_warm)
            self.assertEqual(r_warm.to_json(include_explanations=True), full0.to_json(include_explanations=True))
            t_warm = build_analysis_trace(r_warm)
            t_full = build_analysis_trace(full0)
            self.assertEqual(t_warm.to_json(), t_full.to_json())
            self.assertEqual(
                explain_inference(r_warm.file_reports["dag.py"].dependency_report.inference_records[-1]).to_dict(),
                explain_inference(full0.file_reports["dag.py"].dependency_report.inference_records[-1]).to_dict(),
            )

            # 6 incremental add/modify/remove cycles verified differentially against uncached
            for step in range(6):
                if step % 3 == 0:
                    (root / f"extra_{step}.mlog").write_text(
                        f"set u @flare\nubind u\nsensor x core1 @lead\n# step {step}\n",
                        encoding="utf-8",
                    )
                elif step % 3 == 1:
                    (root / "dag.py").write_text(
                        "from mlog import content, ubind\n"
                        f"src = content.units.flare\n"
                        "left = src\n"
                        "right = left\n"
                        "ubind(right)\n",
                        encoding="utf-8",
                    )
                else:
                    old = root / f"extra_{step - 2}.mlog"
                    if old.exists():
                        old.unlink()

                inc_rep = validate_project(
                    root,
                    options=opts,
                    cache=AnalysisCache(CacheOptions(persist=True, cache_dir=cdir)),
                )
                ref_rep = validate_project(root, options=opts)
                self.assertEqual(
                    inc_rep.to_json(include_explanations=True),
                    ref_rep.to_json(include_explanations=True),
                )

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

            # Opt-in --cache-backend sqlite
            sdir = root / "my_sqlite_cache"
            self.assertEqual(
                cli_main(
                    [
                        "validate",
                        str(root),
                        "--cache",
                        "--cache-dir",
                        str(sdir),
                        "--cache-backend",
                        "sqlite",
                        "--cache-stats",
                    ]
                ),
                0,
            )
            self.assertTrue((sdir / "cache.sqlite3").exists())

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
        targets = [
            REPO_ROOT / "mlog" / "content_cache.py",
            REPO_ROOT / "examples" / "incremental_analysis.py",
        ]
        for f in targets:
            mypy_res = subprocess.run(
                [sys.executable, "-m", "mypy", "--no-native-parser", "--follow-imports=silent", str(f)],
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
            )
            self.assertEqual(mypy_res.returncode, 0, mypy_res.stdout + mypy_res.stderr)

            pyright_bin = shutil.which("pyright")
            if pyright_bin:
                pr_res = subprocess.run(
                    [pyright_bin, str(f)],
                    capture_output=True,
                    text=True,
                    cwd=str(REPO_ROOT),
                )
                self.assertEqual(pr_res.returncode, 0, pr_res.stdout + pr_res.stderr)


if __name__ == "__main__":
    unittest.main()

"""Example: Incremental Project Analysis & Validation with AnalysisCache."""

import tempfile
from pathlib import Path

from mlog import (
    AnalysisCache,
    AnalysisOptions,
    CacheOptions,
    analyze_project,
    validate_project,
)

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "miner.py").write_text(
            "from mlog import content, ulocate\nore = content.items.copper\nulocate.ore(ore)\n",
            encoding="utf-8",
        )
        (root / "turret.mlog").write_text(
            "set u @flare\nubind u\nsensor ammo duo1 @copper\n",
            encoding="utf-8",
        )

        cache = AnalysisCache(CacheOptions(persist=True, cache_dir=root / ".mlog_cache"))
        opts = AnalysisOptions(dataflow=True, explain=True)

        # 1. Cold run: all files analyzed (misses)
        val1 = validate_project(root, options=opts, cache=cache)
        print("Cold run stats:", val1.cache_stats.to_dict() if val1.cache_stats else None)

        # 2. Warm run: 100% cache hit
        val2 = validate_project(root, options=opts, cache=cache)
        print("Warm run stats:", val2.cache_stats.to_dict() if val2.cache_stats else None)

        # 3. Modify one file (same byte length: "copper" -> "lead")
        (root / "miner.py").write_text(
            "from mlog import content, ulocate\nore = content.items.lead\nulocate.ore(ore)\n",
            encoding="utf-8",
        )
        dep3 = analyze_project(root, options=opts, cache=cache)
        print("After modifying miner.py:", dep3.cache_stats.to_dict() if dep3.cache_stats else None)

        # 4. Opt-in SQLite WAL backend (recommended for multi-process concurrent writers)
        sqlite_cache = AnalysisCache(
            CacheOptions(persist=True, cache_dir=root / ".mlog_cache_sqlite", backend="sqlite")
        )
        val_sq = validate_project(root, options=opts, cache=sqlite_cache)
        print("SQLite cold stats:", val_sq.cache_stats.to_dict() if val_sq.cache_stats else None)

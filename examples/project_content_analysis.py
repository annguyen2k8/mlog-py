"""Project-wide Mindustry content dependency analysis example."""

import tempfile
from pathlib import Path

from mlog import analyze_project

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "miner.py").write_text(
        "from mlog import sensor, ubind\n"
        "from mlog.content import items, units\n"
        "ubind(units.air.flare)\n"
        'c = sensor("core1", items.copper)\n',
        encoding="utf-8",
    )
    (root / "turret.mlog").write_text(
        "sensor c core1 @copper\n"
        "setblock block @duo 10 20 @sharded 0\n",
        encoding="utf-8",
    )

    report = analyze_project(root)
    print("=== Project Summary ===")
    print(report.summary)
    print("\n=== Shared Dependencies ===")
    print([d.name for d in report.shared_dependencies])
    print("\n=== Files Using 'copper' ===")
    print(report.files_using("copper"))
    print("\n=== Markdown Report ===")
    print(report.to_markdown())

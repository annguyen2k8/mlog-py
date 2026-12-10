"""Example: Cross-module Interprocedural Dataflow Analysis & Validation."""

from __future__ import annotations

import tempfile
from pathlib import Path

from mlog import (
    AnalysisOptions,
    analyze_project,
    explain_diagnostic,
    explain_inference,
    validate_project,
)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pkg").mkdir()
        (root / "pkg" / "__init__.py").write_text(
            "from .helpers import build_at_origin, pick_turret\n",
            encoding="utf-8",
        )
        (root / "pkg" / "helpers.py").write_text(
            "from mlog import ucontrol\n"
            "\n"
            "def pick_turret(flag, a, b):\n"
            "    return b if flag else a\n"
            "\n"
            "def build_at_origin(blk):\n"
            "    ucontrol.build(0, 0, blk, 0, 0)\n",
            encoding="utf-8",
        )
        (root / "main.py").write_text(
            "from mlog import content, ucontrol\n"
            "from pkg import pick_turret, build_at_origin\n"
            "\n"
            "chosen = pick_turret(False, content.blocks.duo, content.blocks.scatter)\n"
            "build_at_origin(chosen)\n"
            "\n"
            "# Cross-module category mismatch caught at sink inside pkg/helpers.py!\n"
            "build_at_origin(content.items.copper)\n",
            encoding="utf-8",
        )

        opts = AnalysisOptions(interprocedural=True, explain=True)
        proj = analyze_project(root, options=opts)
        print("=== Cross-Module Interprocedural Stats ===")
        print(proj.interprocedural_stats)
        if proj.call_graph is not None:
            print("Functions:", proj.call_graph.functions)
            print("Import edges:", [(e.caller, e.callee, e.resolved) for e in proj.call_graph.import_edges])

        for rec in proj.file_reports["pkg/helpers.py"].inference_records:
            exp = explain_inference(rec)
            print(f"pkg/helpers.py L{rec.location.line} [{rec.status.value}]: {exp.summary}")

        val = validate_project(root, options=opts)
        print("\n=== Cross-Module Diagnostics ===")
        for diag in val.diagnostics:
            d_exp = explain_diagnostic(diag, val)
            print(f"[{diag.code}] {diag.file}:{diag.line} -> {d_exp.summary}")


if __name__ == "__main__":
    main()

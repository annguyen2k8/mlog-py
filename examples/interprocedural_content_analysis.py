"""Example: Intra-module Interprocedural Dataflow Analysis & Validation."""

from mlog import (
    AnalysisOptions,
    analyze_content,
    build_call_graph,
    explain_inference,
    validate_content,
)

PYTHON_PROGRAM = """\
from mlog import content, ucontrol

def pick_turret(upgrade, base_block, alt_block):
    if upgrade:
        return alt_block
    return base_block

def build_at_origin(blk):
    ucontrol.build(0, 0, blk, 0, 0)

def choose_recursive(steps, blk):
    if steps <= 0:
        return blk
    return choose_recursive(steps - 1, blk)

# Resolved across multi-hop parameter/return propagation & call-graph SCC fixpoint
chosen = pick_turret(False, content.blocks.duo, content.blocks.duo)
stable = choose_recursive(4, chosen)
build_at_origin(stable)

# Parameter mismatch inside helper detected at call site with full provenance
build_at_origin(content.items.copper)
"""

if __name__ == "__main__":
    cg = build_call_graph(PYTHON_PROGRAM)
    print("=== Static Call Graph ===")
    print("Functions:", cg.functions)
    print("Recursive:", cg.recursive_functions)
    print("Edges:", [(e.caller, e.callee, e.line, e.resolved) for e in cg.edges])

    opts = AnalysisOptions(interprocedural=True, explain=True)
    dep_report = analyze_content(PYTHON_PROGRAM, filename="interproc_demo.py", options=opts)
    print("\n=== Interprocedural Dependency Analysis ===")
    print("Stats:", dep_report.interprocedural_stats)
    print("Summary:", dep_report.summary)
    for rec in dep_report.inference_records:
        if rec.location.opcode == "ucontrol.build":
            exp = explain_inference(rec)
            print(f"  L{rec.location.line} [{rec.status.value}] -> {exp.summary}")

    val_report = validate_content(PYTHON_PROGRAM, filename="interproc_demo.py", options=opts)
    print("\n=== Interprocedural Validation ===")
    for diag in val_report.diagnostics:
        print(f"  [{diag.severity.value.upper()}] {diag.code} L{diag.line}: {diag.message}")

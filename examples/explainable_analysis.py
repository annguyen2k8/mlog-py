"""Example: Analysis Provenance & Explainability for mlog-py."""

from mlog import (
    AnalysisOptions,
    analyze_content,
    explain_diagnostic,
    explain_inference,
    validate_content,
)

SOURCE = """\
from mlog import content, lookup, ubind, ulocate

# Multi-level alias chain leading to a category mismatch
ore_item = lookup.item(0)
selected = ore_item
ubind(selected)

# Control-flow merge producing an ambiguous unit choice
if "@flag":
    chosen = content.units.dagger
else:
    chosen = content.units.flare
ubind(chosen)

# Reassignment to dynamic expression kills prior static value
chosen = ulocate.ore(selected)
ubind(chosen)
"""

if __name__ == "__main__":
    opts = AnalysisOptions(dataflow=True, explain=True)
    dep_report = analyze_content(SOURCE, filename="explain_demo.py", options=opts)
    print("=== Inference Explanations ===")
    for rec in dep_report.inference_records:
        if rec.location.opcode == "ubind":
            exp = explain_inference(rec)
            print(exp.to_markdown())

    val_report = validate_content(SOURCE, filename="explain_demo.py", options=opts)
    print("=== Diagnostic Explanations ===")
    for diag in val_report.diagnostics:
        d_exp = explain_diagnostic(diag, val_report)
        print(d_exp.to_markdown())

"""Example: Dataflow-aware Static Content Analysis & Validation."""

from mlog import (
    AnalysisOptions,
    analyze_content,
    validate_content,
)

PYTHON_PROGRAM = """\
from mlog import content, lookup, status, ubind, ulocate

# Direct assignment & alias chain
unit_type = content.units.flare
active_unit = unit_type
ubind(active_unit)

# Literal integer lookup & static list indexing
copper_item = lookup.item(0)
ores = [copper_item, content.items.lead]
ulocate.ore(ores[1])

# Branching merge -> ambiguous between two valid status effects
if "@flag":
    eff = content.status_effects.burning
else:
    eff = content.status_effects.wet
status.apply("@unit", eff, 5)

# Reassignment to incompatible category detected by dataflow validation
active_unit = content.items.titanium
ubind(active_unit)
"""

if __name__ == "__main__":
    opts = AnalysisOptions(dataflow=True)
    dep_report = analyze_content(PYTHON_PROGRAM, filename="flow_demo.py", options=opts)
    print("=== Dataflow Dependency Analysis ===")
    print("Summary:", dep_report.summary)
    for dep in dep_report.dependencies:
        print(f"  {dep.category.value}:{dep.name} -> count={dep.count}, lines={[l.line for l in dep.locations]}")
    for amb in dep_report.ambiguous_references:
        print(f"  [AMBIGUOUS] {amb.expression} L{amb.location.line}: {[c.name for c in amb.candidates]}")

    val_report = validate_content(PYTHON_PROGRAM, filename="flow_demo.py", dataflow=True)
    print("\n=== Dataflow Validation ===")
    print("Valid:", val_report.is_valid, "Summary:", val_report.summary)
    for diag in val_report.diagnostics:
        print(f"  [{diag.severity.value.upper()}] {diag.code} L{diag.line}: {diag.message}")

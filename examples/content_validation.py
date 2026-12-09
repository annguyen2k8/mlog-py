"""Example: Static Content Intelligence & Validation for Python DSL and .mlog."""

from mlog import (
    DiagnosticSeverity,
    validate_content,
)

PYTHON_SCRIPT = """\
from mlog import content, status, ubind, ucontrol

ubind(content.items.copper)
status.apply("@unit", content.status_effects.burning, 5)
status.apply("@unit", content.status_effects.wet, 5)
ucontrol.build(10, 10, content.blocks.duo, 0, content.items.copper)
"""

MLOG_SCRIPT = """\
ubind @copper
lookup invalid_cat out 0
sensor x cell1 @modded-custom-ore
"""

if __name__ == "__main__":
    py_report = validate_content(PYTHON_SCRIPT, filename="demo.py")
    print("=== Python DSL Validation ===")
    print("Valid:", py_report.is_valid, "Summary:", py_report.summary)
    for diag in py_report.diagnostics:
        print(f"  [{diag.severity.value.upper()}] {diag.code} L{diag.line}: {diag.message}")

    mlog_report = validate_content(MLOG_SCRIPT, filename="demo.mlog")
    print("\n=== .mlog Validation ===")
    print("Valid:", mlog_report.is_valid, "Errors:", len(mlog_report.errors), "Warnings:", len(mlog_report.warnings))
    for diag in mlog_report.filter(min_severity=DiagnosticSeverity.WARNING):
        print(f"  [{diag.severity.value.upper()}] {diag.code} L{diag.line}: {diag.message}")

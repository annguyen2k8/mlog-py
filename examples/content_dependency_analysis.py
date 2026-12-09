"""Analyze Mindustry content dependencies in Python DSL and compiled .mlog."""

from mlog import analyze_content, compile_py

PYTHON_DSL = """\
from mlog import control, sensor, ubind, ulocate
from mlog.content import blocks, items, units

ubind(units.air.flare)
copper = sensor("core1", items.copper)
if copper < 100:
    ox, oy, found = ulocate.ore(items.copper)
    if found:
        control.config("sorter1", items.copper)
"""

MLOG_WITH_MOD = """\
ubind @dagger
sensor x core1 @copper
setblock block @duo 10 20 @sharded 0
set custom @modded-alloy
"""

py_report = analyze_content(PYTHON_DSL, mode="python", filename="miner.py")
print("=== Python DSL Dependency Summary ===")
print(py_report.summary)

compiled = compile_py(PYTHON_DSL).mlog
mlog_report = analyze_content(compiled, mode="mlog", filename="miner.mlog")
assert py_report.total_dependencies == mlog_report.total_dependencies

mod_report = analyze_content(MLOG_WITH_MOD, mode="mlog", filename="modded.mlog")
print("\n=== Markdown Report (with unknown/modded token) ===")
print(mod_report.to_markdown())
print("=== JSON Report ===")
print(mod_report.to_json())

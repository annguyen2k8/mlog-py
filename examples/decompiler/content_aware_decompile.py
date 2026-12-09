"""Compare ordinary vs content-aware decompilation using mlog.content."""

from mlog import compile_py, decompile

MLOG_PROGRAM = """\
ubind @dagger
sensor copper core1 @copper
jump 5 greaterThanEq copper 200
ulocate ore core true @copper ox oy found ob
jump 5 equal found 0
ucontrol itemTake core1 @copper 10 0 0
ucontrol build ox oy @conveyor 0 0
control config sorter1 @silicon 0 0 0
setblock block @duo 10 20 @sharded 0
"""

ordinary_py = decompile(MLOG_PROGRAM)
content_aware_py = decompile(MLOG_PROGRAM, content_aware=True)

print("=== Ordinary Decompilation (default) ===")
print(ordinary_py)

print("=== Content-Aware Decompilation (content_aware=True) ===")
print(content_aware_py)

# Verify both recompile to identical Mindustry Logic
assert compile_py(ordinary_py).mlog.strip() == MLOG_PROGRAM.strip()
assert compile_py(content_aware_py).mlog.strip() == MLOG_PROGRAM.strip()
print("Semantic roundtrip verified!")

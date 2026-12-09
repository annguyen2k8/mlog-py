"""Content-aware Mindustry Logic DSL example using mlog.content."""

from mlog import control, lookup, print, printflush, sensor, ubind, ucontrol, ulocate
from mlog.content import blocks, content, items, units

# Bind a Flare unit using a typed UnitDef from mlog.content
ubind(units.flare)

# Sense copper stored in core1 using an ItemDef
copper_count = sensor("core1", items.copper)

# Look up an item by its authoritative v160.7 logic_id
copper_ref = lookup.item(items.copper.logic_id)

# Locate copper ore and build a conveyor if core reserves are low
if copper_count < 200:
    ore_x, ore_y, found = ulocate.ore(items.copper)
    if found:
        ucontrol.item_take("core1", items.copper, 10)
        ucontrol.build(ore_x, ore_y, blocks.conveyor, 0, 0)

# Configure sorter1 to filter silicon using content.items.silicon
control.config("sorter1", content.items.silicon)

# Print static metadata alongside runtime values
print(content.items.copper.localized_name)
print(": ")
print(copper_count)
printflush("message1")

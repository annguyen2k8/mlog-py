"""Practical example: Discovering and inspecting Mindustry v160.7 content.

Demonstrates how to use ``mlog.content`` to explore Items, Blocks, Units,
Liquids, Status Effects, Sectors, Planets, and their relationships without
memorizing internal Mindustry IDs or token names.

Run with:
    python examples/content_discovery.py
"""

from mlog import content
from mlog.content import BlockCategory, ContentType


def main() -> None:
    print(f"Mindustry Content Database ({content.version})")
    print(
        f"Totals -> Items: {len(content.items)}, "
        f"Blocks: {len(content.blocks)}, "
        f"Units: {len(content.units)}, "
        f"Liquids: {len(content.liquids)}, "
        f"Status Effects: {len(content.status_effects)}, "
        f"Sectors: {len(content.sectors)}"
    )
    print()

    # 1. Namespace attribute access & metadata inspection
    duo = content.blocks.turret.duo
    print(f"[Block] {duo.localized_name} ({duo.name})")
    print(f"  Category: {duo.category.value}, Size: {duo.size}x{duo.size}, Token: {duo.mlog_token}, Logic ID: {duo.logic_id}")
    print("  Requirements:", [(item.name, amt) for item, amt in content.requirements_for(duo)])
    print("  Tech children:", [c.name for c in content.tech_children(duo)])
    print()

    # 2. Exploring block categories (including Utility / Logic / Distribution)
    print("[Block Categories]")
    for cat in (
        BlockCategory.DISTRIBUTION,
        BlockCategory.CRAFTING,
        BlockCategory.DEFENSE,
        BlockCategory.UTILITY,
        BlockCategory.LIQUID,
        BlockCategory.POWER,
        BlockCategory.PRODUCTION,
        BlockCategory.TURRET,
        BlockCategory.UNITS,
        BlockCategory.LOGIC,
    ):
        col = content.blocks.by_category(cat)
        sample = ", ".join(col.names()[:4])
        print(f"  {cat.name.lower():12s} ({len(col):2d}): {sample}...")
    print()

    # 3. Exploring units by mobility category (Ground, Air, Naval)
    print("[Units by Category]")
    print(f"  Ground ({len(content.units.ground)}): {content.units.ground.dagger.name}, {content.units.ground.stell.name}, ...")
    print(f"  Air    ({len(content.units.air)}): {content.units.air.flare.name}, {content.units.air.quad.name}, ...")
    print(f"  Naval  ({len(content.units.naval)}): {content.units.naval.risso.name}, {content.units.naval.omura.name}, ...")
    print()

    # 4. Discovering relationships across content types
    cryo = content.liquids.cryofluid
    cryo_status = content.status_for_liquid(cryo)
    print(f"[Liquid -> Status] {cryo.name} applies {cryo_status.name if cryo_status else None}")
    if cryo_status:
        print("  Opposites:", [s.name for s in content.status_opposites(cryo_status)])

    surge_blocks = content.blocks_using_item(content.items.surge_alloy)
    print(f"[Item -> Blocks] {len(surge_blocks)} blocks require surge-alloy: {[b.name for b in surge_blocks[:5]]}")

    # 5. Filtering & searching
    logic_blocks = content.blocks.logic.names()
    print(f"[Logic Blocks] {len(logic_blocks)}: {logic_blocks[:6]}...")
    serpulo_sectors = content.sectors_on_planet("serpulo")
    print(f"[Sectors] Serpulo has {len(serpulo_sectors)} sectors; first: {serpulo_sectors[0].localized_name}")

    # 6. Token & logic ID resolution
    resolved = content.by_token("@status-burning")
    looked_up = content.by_logic_id(ContentType.BLOCK, 0)
    print(f"[Resolution] @status-burning -> {resolved.name if resolved else None}, block#0 -> {looked_up.name if looked_up else None}")


if __name__ == "__main__":
    main()

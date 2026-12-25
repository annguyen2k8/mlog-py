"""Mindustry v160.7 static content discovery and inspection API.

Provides typed, immutable definitions for Mindustry Core Database content
(Items, Blocks, Units, Liquids, Status Effects, Sectors, Planets, Weathers,
Teams, Unit Commands, and Unit Stances), distinct from mlog instructions and
runtime game entities.
"""

from __future__ import annotations

from .data import MINDUSTRY_VERSION
from .models import (
    BlockCategory,
    BlockDef,
    ContentDef,
    ContentType,
    ItemDef,
    ItemStack,
    LiquidDef,
    PlanetDef,
    SectorDef,
    StatusEffectDef,
    TeamDef,
    UnitCategory,
    UnitCommandDef,
    UnitDef,
    UnitStanceDef,
    WeatherDef,
)
from .registry import (
    BlockCollection,
    ContentCollection,
    ContentDatabase,
    UnitCollection,
    UnknownContentError,
    content,
    normalize_content_attr,
)

# Convenience module-level collection & helper bindings
version = MINDUSTRY_VERSION
items = content.items
liquids = content.liquids
blocks = content.blocks
units = content.units
status_effects = content.status_effects
sectors = content.sectors
planets = content.planets
weathers = content.weathers
teams = content.teams
unit_commands = content.unit_commands
unit_stances = content.unit_stances

collection = content.collection
all = content.all
get = content.get
require = content.require
by_token = content.by_token
by_logic_id = content.by_logic_id
search = content.search

blocks_using_item = content.blocks_using_item
requirements_for = content.requirements_for
status_for_liquid = content.status_for_liquid
liquids_causing_status = content.liquids_causing_status
status_for_weather = content.status_for_weather
status_opposites = content.status_opposites
status_affinities = content.status_affinities
sectors_on_planet = content.sectors_on_planet
planet_of_sector = content.planet_of_sector
tech_parent = content.tech_parent
tech_children = content.tech_children

# Preserves intentional API-category order matching module bindings above.
__all__ = [  # noqa: RUF022
    "MINDUSTRY_VERSION",
    "ContentType",
    "BlockCategory",
    "UnitCategory",
    "ItemStack",
    "ContentDef",
    "ItemDef",
    "LiquidDef",
    "BlockDef",
    "UnitDef",
    "StatusEffectDef",
    "SectorDef",
    "PlanetDef",
    "WeatherDef",
    "TeamDef",
    "UnitCommandDef",
    "UnitStanceDef",
    "UnknownContentError",
    "ContentCollection",
    "BlockCollection",
    "UnitCollection",
    "ContentDatabase",
    "content",
    "normalize_content_attr",
    "version",
    "items",
    "liquids",
    "blocks",
    "units",
    "status_effects",
    "sectors",
    "planets",
    "weathers",
    "teams",
    "unit_commands",
    "unit_stances",
    "collection",
    "all",
    "get",
    "require",
    "by_token",
    "by_logic_id",
    "search",
    "blocks_using_item",
    "requirements_for",
    "status_for_liquid",
    "liquids_causing_status",
    "status_for_weather",
    "status_opposites",
    "status_affinities",
    "sectors_on_planet",
    "planet_of_sector",
    "tech_parent",
    "tech_children",
]

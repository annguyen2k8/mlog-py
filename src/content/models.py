"""Typed, immutable Mindustry content models and category enums."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple


class ContentType(str, Enum):
    """Mindustry content types matching ``mindustry.ctype.ContentType``."""

    ITEM = "item"
    BLOCK = "block"
    LIQUID = "liquid"
    STATUS_EFFECT = "status"
    UNIT = "unit"
    WEATHER = "weather"
    SECTOR = "sector"
    PLANET = "planet"
    TEAM = "team"
    UNIT_COMMAND = "unitCommand"
    UNIT_STANCE = "unitStance"


class BlockCategory(str, Enum):
    """Mindustry block build categories matching ``mindustry.type.Category``."""

    TURRET = "turret"
    PRODUCTION = "production"
    DISTRIBUTION = "distribution"
    LIQUID = "liquid"
    POWER = "power"
    DEFENSE = "defense"
    CRAFTING = "crafting"
    UNITS = "units"
    EFFECT = "effect"
    UTILITY = "effect"  # Alias for Mindustry's Category.effect (storage/passive/utility)
    LOGIC = "logic"
    ENVIRONMENT = "environment"


class UnitCategory(str, Enum):
    """Mindustry unit classification matching ``UnitType.postInit()`` database tags."""

    GROUND = "ground"
    AIR = "air"
    NAVAL = "naval"


@dataclass(frozen=True)
class ItemStack:
    """Item requirement entry for a block."""

    item: str
    amount: int


@dataclass(frozen=True)
class ContentDef:
    """Base class for static Mindustry content definitions."""

    name: str
    content_type: ContentType
    localized_name: str
    description: Optional[str] = None
    mlog_token: Optional[str] = None
    logic_id: Optional[int] = None
    hidden: bool = False
    planets: Tuple[str, ...] = ()

    @property
    def in_database(self) -> bool:
        """Whether this content is visible in Mindustry's Core Database."""
        return not self.hidden


@dataclass(frozen=True)
class ItemDef(ContentDef):
    """Static definition of a Mindustry item (``mindustry.type.Item``)."""

    color: str = "#ffffff"
    explosiveness: float = 0.0
    flammability: float = 0.0
    radioactivity: float = 0.0
    charge: float = 0.0
    hardness: int = 0
    cost: float = 1.0
    health_scaling: float = 0.0
    low_priority: bool = False
    buildable: bool = True
    always_unlocked: bool = False


@dataclass(frozen=True)
class LiquidDef(ContentDef):
    """Static definition of a Mindustry liquid or gas (``mindustry.type.Liquid``)."""

    color: str = "#ffffff"
    flammability: float = 0.0
    temperature: float = 0.5
    heat_capacity: float = 0.5
    viscosity: float = 0.5
    explosiveness: float = 0.0
    boil_point: float = 2.0
    is_gas: bool = False
    coolant: bool = True
    effect: Optional[str] = None
    always_unlocked: bool = False


@dataclass(frozen=True)
class BlockDef(ContentDef):
    """Static definition of a Mindustry block (``mindustry.world.Block``)."""

    block_class: str = "Block"
    category: BlockCategory = BlockCategory.EFFECT
    size: int = 1
    health: int = -1
    solid: bool = False
    destructible: bool = False
    build_visibility: str = "shown"
    requirements: Tuple[ItemStack, ...] = ()
    has_items: bool = False
    item_capacity: int = 0
    has_liquids: bool = False
    liquid_capacity: float = 0.0
    has_power: bool = False
    consumes_power: bool = False
    outputs_power: bool = False
    privileged: bool = False

    @property
    def is_turret(self) -> bool:
        """Whether this block belongs to the turret category."""
        return self.category == BlockCategory.TURRET

    @property
    def is_logic(self) -> bool:
        """Whether this block belongs to the logic category."""
        return self.category == BlockCategory.LOGIC

    @property
    def is_environment(self) -> bool:
        """Whether this block is a non-buildable environment or legacy block."""
        return self.category == BlockCategory.ENVIRONMENT

    @property
    def is_buildable(self) -> bool:
        """Whether this block is a buildable (non-environment, non-hidden) block."""
        return not self.hidden and self.category != BlockCategory.ENVIRONMENT


@dataclass(frozen=True)
class UnitDef(ContentDef):
    """Static definition of a Mindustry unit type (``mindustry.type.UnitType``)."""

    unit_class: str = "UnitType"
    category: UnitCategory = UnitCategory.GROUND
    flying: bool = False
    naval: bool = False
    hovering: bool = False
    health: float = 200.0
    armor: float = 0.0
    speed: float = 1.1
    hit_size: float = 6.0
    item_capacity: int = 0
    mine_tier: int = -1
    mine_speed: float = 1.0
    build_speed: float = 0.0
    payload_capacity: float = 0.0
    can_boost: bool = False
    is_internal: bool = False
    weapons: Tuple[str, ...] = ()

    @property
    def is_air(self) -> bool:
        """Whether this unit is classified as an air unit."""
        return self.category == UnitCategory.AIR

    @property
    def is_ground(self) -> bool:
        """Whether this unit is classified as a ground unit."""
        return self.category == UnitCategory.GROUND

    @property
    def is_naval(self) -> bool:
        """Whether this unit is classified as a naval unit."""
        return self.category == UnitCategory.NAVAL


@dataclass(frozen=True)
class StatusEffectDef(ContentDef):
    """Static definition of a Mindustry status effect (``mindustry.type.StatusEffect``)."""

    color: str = "#ffffff"
    damage: float = 0.0
    damage_multiplier: float = 1.0
    health_multiplier: float = 1.0
    speed_multiplier: float = 1.0
    reload_multiplier: float = 1.0
    build_speed_multiplier: float = 1.0
    drag_multiplier: float = 1.0
    permanent: bool = False
    reactive: bool = False
    disarm: bool = False
    show: bool = True
    opposites: Tuple[str, ...] = ()
    affinities: Tuple[str, ...] = ()


@dataclass(frozen=True)
class SectorDef(ContentDef):
    """Static definition of a Mindustry campaign sector (``mindustry.type.SectorPreset``)."""

    planet: str = "serpulo"
    sector_id: int = 0
    difficulty: float = 0.0
    capture_wave: int = 0
    always_unlocked: bool = False
    is_last_sector: bool = False
    show_in_campaign: bool = True


@dataclass(frozen=True)
class PlanetDef(ContentDef):
    """Static definition of a Mindustry planet (``mindustry.type.Planet``)."""

    parent: Optional[str] = None
    radius: float = 1.0
    accessible: bool = True
    visible: bool = True
    default_core: Optional[str] = None
    start_sector: int = 0
    always_unlocked: bool = False


@dataclass(frozen=True)
class WeatherDef(ContentDef):
    """Static definition of a Mindustry weather type (``mindustry.type.Weather``)."""

    weather_class: str = "Weather"
    duration: float = 0.0
    status: Optional[str] = None


@dataclass(frozen=True)
class TeamDef(ContentDef):
    """Static definition of a Mindustry team/faction (``mindustry.game.Team``)."""

    team_id: int = 0
    color: str = "#ffffff"
    is_base_team: bool = True


@dataclass(frozen=True)
class UnitCommandDef(ContentDef):
    """Static definition of a Mindustry unit command (``mindustry.ai.UnitCommand``)."""


@dataclass(frozen=True)
class UnitStanceDef(ContentDef):
    """Static definition of a Mindustry unit stance (``mindustry.ai.UnitStance``)."""

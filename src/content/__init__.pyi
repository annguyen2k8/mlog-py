# Auto-generated stub for mlog.content - do not edit manually.
# Regenerate via: python -m mlog.metadata

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, Generic, Iterator, List, Optional, Sequence, Tuple, TypeVar, Union, overload

T = TypeVar('T', bound='ContentDef')
K = TypeVar('K')

MINDUSTRY_VERSION: str
version: str

class ContentType(str, Enum):
    ITEM = ...
    BLOCK = ...
    LIQUID = ...
    STATUS_EFFECT = ...
    UNIT = ...
    WEATHER = ...
    SECTOR = ...
    PLANET = ...
    TEAM = ...
    UNIT_COMMAND = ...
    UNIT_STANCE = ...

class BlockCategory(str, Enum):
    TURRET = ...
    PRODUCTION = ...
    DISTRIBUTION = ...
    LIQUID = ...
    POWER = ...
    DEFENSE = ...
    CRAFTING = ...
    UNITS = ...
    EFFECT = ...
    UTILITY = ...
    LOGIC = ...
    ENVIRONMENT = ...

class UnitCategory(str, Enum):
    GROUND = ...
    AIR = ...
    NAVAL = ...

@dataclass(frozen=True)
class ItemStack:
    item: str
    amount: int

@dataclass(frozen=True)
class ContentDef:
    name: str
    content_type: ContentType
    localized_name: str
    description: Optional[str] = ...
    mlog_token: Optional[str] = ...
    logic_id: Optional[int] = ...
    hidden: bool = ...
    planets: Tuple[str, ...] = ...
    @property
    def in_database(self) -> bool: ...

@dataclass(frozen=True)
class ItemDef(ContentDef):
    color: str = ...
    explosiveness: float = ...
    flammability: float = ...
    radioactivity: float = ...
    charge: float = ...
    hardness: int = ...
    cost: float = ...
    health_scaling: float = ...
    low_priority: bool = ...
    buildable: bool = ...
    always_unlocked: bool = ...

@dataclass(frozen=True)
class LiquidDef(ContentDef):
    color: str = ...
    flammability: float = ...
    temperature: float = ...
    heat_capacity: float = ...
    viscosity: float = ...
    explosiveness: float = ...
    boil_point: float = ...
    is_gas: bool = ...
    coolant: bool = ...
    effect: Optional[str] = ...
    always_unlocked: bool = ...

@dataclass(frozen=True)
class BlockDef(ContentDef):
    block_class: str = ...
    category: BlockCategory = ...
    size: int = ...
    health: int = ...
    solid: bool = ...
    destructible: bool = ...
    build_visibility: str = ...
    requirements: Tuple[ItemStack, ...] = ...
    has_items: bool = ...
    item_capacity: int = ...
    has_liquids: bool = ...
    liquid_capacity: float = ...
    has_power: bool = ...
    consumes_power: bool = ...
    outputs_power: bool = ...
    privileged: bool = ...
    @property
    def is_turret(self) -> bool: ...
    @property
    def is_logic(self) -> bool: ...
    @property
    def is_environment(self) -> bool: ...
    @property
    def is_buildable(self) -> bool: ...

@dataclass(frozen=True)
class UnitDef(ContentDef):
    unit_class: str = ...
    category: UnitCategory = ...
    flying: bool = ...
    naval: bool = ...
    hovering: bool = ...
    health: float = ...
    armor: float = ...
    speed: float = ...
    hit_size: float = ...
    item_capacity: int = ...
    mine_tier: int = ...
    mine_speed: float = ...
    build_speed: float = ...
    payload_capacity: float = ...
    can_boost: bool = ...
    is_internal: bool = ...
    weapons: Tuple[str, ...] = ...
    @property
    def is_air(self) -> bool: ...
    @property
    def is_ground(self) -> bool: ...
    @property
    def is_naval(self) -> bool: ...

@dataclass(frozen=True)
class StatusEffectDef(ContentDef):
    color: str = ...
    damage: float = ...
    damage_multiplier: float = ...
    health_multiplier: float = ...
    speed_multiplier: float = ...
    reload_multiplier: float = ...
    build_speed_multiplier: float = ...
    drag_multiplier: float = ...
    permanent: bool = ...
    reactive: bool = ...
    disarm: bool = ...
    show: bool = ...
    opposites: Tuple[str, ...] = ...
    affinities: Tuple[str, ...] = ...

@dataclass(frozen=True)
class SectorDef(ContentDef):
    planet: str = ...
    sector_id: int = ...
    difficulty: float = ...
    capture_wave: int = ...
    always_unlocked: bool = ...
    is_last_sector: bool = ...
    show_in_campaign: bool = ...

@dataclass(frozen=True)
class PlanetDef(ContentDef):
    parent: Optional[str] = ...
    radius: float = ...
    accessible: bool = ...
    visible: bool = ...
    default_core: Optional[str] = ...
    start_sector: int = ...
    always_unlocked: bool = ...

@dataclass(frozen=True)
class WeatherDef(ContentDef):
    weather_class: str = ...
    duration: float = ...
    status: Optional[str] = ...

@dataclass(frozen=True)
class TeamDef(ContentDef):
    team_id: int = ...
    color: str = ...
    is_base_team: bool = ...

@dataclass(frozen=True)
class UnitCommandDef(ContentDef): ...

@dataclass(frozen=True)
class UnitStanceDef(ContentDef): ...

class UnknownContentError(KeyError): ...

def normalize_content_attr(name: str) -> str: ...

class ContentCollection(Generic[T]):
    def __init__(self, items: Sequence[T], content_type: Optional[ContentType] = ..., default_exclude_hidden: bool = ...) -> None: ...
    def all(self, include_hidden: bool = ...) -> Tuple[T, ...]: ...
    def names(self, include_hidden: bool = ...) -> Tuple[str, ...]: ...
    def __iter__(self) -> Iterator[T]: ...
    def __len__(self) -> int: ...
    def __bool__(self) -> bool: ...
    def get(self, key: str, default: Optional[T] = ...) -> Optional[T]: ...
    def require(self, key: str) -> T: ...
    def __getitem__(self, key: str) -> T: ...
    def __contains__(self, item: object) -> bool: ...
    def by_token(self, token: str) -> Optional[T]: ...
    def by_logic_id(self, logic_id: int) -> Optional[T]: ...
    def filter(self, predicate: Callable[[T], bool], *, include_hidden: bool = ...) -> ContentCollection[T]: ...
    def search(self, query: str, *, include_hidden: bool = ...) -> ContentCollection[T]: ...
    def by_planet(self, planet: str, *, include_hidden: bool = ...) -> ContentCollection[T]: ...
    def group_by(self, key_fn: Callable[[T], K], *, include_hidden: bool = ...) -> Dict[K, Tuple[T, ...]]: ...

class _ItemCollection(ContentCollection[ItemDef]):
    copper: ItemDef
    lead: ItemDef
    metaglass: ItemDef
    graphite: ItemDef
    sand: ItemDef
    coal: ItemDef
    titanium: ItemDef
    thorium: ItemDef
    scrap: ItemDef
    silicon: ItemDef
    plastanium: ItemDef
    phase_fabric: ItemDef
    surge_alloy: ItemDef
    spore_pod: ItemDef
    blast_compound: ItemDef
    pyratite: ItemDef
    beryllium: ItemDef
    tungsten: ItemDef
    oxide: ItemDef
    carbide: ItemDef
    fissile_matter: ItemDef
    dormant_cyst: ItemDef

class _LiquidCollection(ContentCollection[LiquidDef]):
    water: LiquidDef
    slag: LiquidDef
    oil: LiquidDef
    cryofluid: LiquidDef
    neoplasm: LiquidDef
    arkycite: LiquidDef
    gallium: LiquidDef
    ozone: LiquidDef
    hydrogen: LiquidDef
    nitrogen: LiquidDef
    cyanogen: LiquidDef

class _StatusEffectCollection(ContentCollection[StatusEffectDef]):
    none: StatusEffectDef
    burning: StatusEffectDef
    freezing: StatusEffectDef
    unmoving: StatusEffectDef
    slow: StatusEffectDef
    fast: StatusEffectDef
    wet: StatusEffectDef
    muddy: StatusEffectDef
    melting: StatusEffectDef
    sapped: StatusEffectDef
    electrified: StatusEffectDef
    spore_slowed: StatusEffectDef
    tarred: StatusEffectDef
    overdrive: StatusEffectDef
    overclock: StatusEffectDef
    shielded: StatusEffectDef
    boss: StatusEffectDef
    shocked: StatusEffectDef
    blasted: StatusEffectDef
    corroded: StatusEffectDef
    disarmed: StatusEffectDef
    invincible: StatusEffectDef
    dynamic: StatusEffectDef

class _SectorCollection(ContentCollection[SectorDef]):
    ground_zero: SectorDef
    salt_flats: SectorDef
    testing_grounds: SectorDef
    frozen_forest: SectorDef
    biomass_facility: SectorDef
    tainted_woods: SectorDef
    cratered_battleground: SectorDef
    ruinous_shores: SectorDef
    perilous_harbor: SectorDef
    facility32m: SectorDef
    windswept_islands: SectorDef
    stained_mountains: SectorDef
    extraction_outpost: SectorDef
    coastline: SectorDef
    weathered_channels: SectorDef
    naval_fortress: SectorDef
    frontier: SectorDef
    fungal_pass: SectorDef
    infested_canyons: SectorDef
    atolls: SectorDef
    sunken_pier: SectorDef
    mycelial_bastion: SectorDef
    overgrowth: SectorDef
    tar_fields: SectorDef
    impact0078: SectorDef
    desolate_rift: SectorDef
    nuclear_complex: SectorDef
    littoral_shipyard: SectorDef
    planetary_terminal: SectorDef
    onset: SectorDef
    aegis: SectorDef
    lake: SectorDef
    intersect: SectorDef
    atlas: SectorDef
    split: SectorDef
    basin: SectorDef
    marsh: SectorDef
    peaks: SectorDef
    ravine: SectorDef
    caldera_erekir: SectorDef
    stronghold: SectorDef
    crevice: SectorDef
    siege: SectorDef
    crossroads: SectorDef
    karst: SectorDef
    origin: SectorDef

class _PlanetCollection(ContentCollection[PlanetDef]):
    sun: PlanetDef
    erekir: PlanetDef
    tantros: PlanetDef
    serpulo: PlanetDef
    gier: PlanetDef
    notva: PlanetDef
    verilus: PlanetDef

class _WeatherCollection(ContentCollection[WeatherDef]):
    snowing: WeatherDef
    rain: WeatherDef
    sandstorm: WeatherDef
    sporestorm: WeatherDef
    fog: WeatherDef
    suspend_particles: WeatherDef

class _TeamCollection(ContentCollection[TeamDef]):
    derelict: TeamDef
    sharded: TeamDef
    crux: TeamDef
    malis: TeamDef
    green: TeamDef
    blue: TeamDef
    neoplastic: TeamDef

class _UnitCommandCollection(ContentCollection[UnitCommandDef]):
    move: UnitCommandDef
    repair: UnitCommandDef
    rebuild: UnitCommandDef
    assist: UnitCommandDef
    mine: UnitCommandDef
    enter_payload: UnitCommandDef
    load_units: UnitCommandDef
    load_blocks: UnitCommandDef
    unload_payload: UnitCommandDef
    loop_payload: UnitCommandDef

class _UnitStanceCollection(ContentCollection[UnitStanceDef]):
    stop: UnitStanceDef
    holdfire: UnitStanceDef
    pursuetarget: UnitStanceDef
    patrol: UnitStanceDef
    ram: UnitStanceDef
    boost: UnitStanceDef
    holdposition: UnitStanceDef
    mineauto: UnitStanceDef

class _BlockTurretCollection(ContentCollection[BlockDef]):
    duo: BlockDef
    scatter: BlockDef
    scorch: BlockDef
    hail: BlockDef
    wave: BlockDef
    lancer: BlockDef
    arc: BlockDef
    parallax: BlockDef
    swarmer: BlockDef
    salvo: BlockDef
    segment: BlockDef
    tsunami: BlockDef
    fuse: BlockDef
    ripple: BlockDef
    cyclone: BlockDef
    foreshadow: BlockDef
    spectre: BlockDef
    meltdown: BlockDef
    breach: BlockDef
    diffuse: BlockDef
    sublimate: BlockDef
    titan: BlockDef
    disperse: BlockDef
    afflict: BlockDef
    lustre: BlockDef
    scathe: BlockDef
    smite: BlockDef
    malign: BlockDef

class _BlockProductionCollection(ContentCollection[BlockDef]):
    mechanical_drill: BlockDef
    pneumatic_drill: BlockDef
    laser_drill: BlockDef
    blast_drill: BlockDef
    water_extractor: BlockDef
    cultivator: BlockDef
    oil_extractor: BlockDef
    vent_condenser: BlockDef
    cliff_crusher: BlockDef
    large_cliff_crusher: BlockDef
    plasma_bore: BlockDef
    large_plasma_bore: BlockDef
    impact_drill: BlockDef
    eruption_drill: BlockDef

class _BlockDistributionCollection(ContentCollection[BlockDef]):
    conveyor: BlockDef
    titanium_conveyor: BlockDef
    plastanium_conveyor: BlockDef
    armored_conveyor: BlockDef
    junction: BlockDef
    bridge_conveyor: BlockDef
    phase_conveyor: BlockDef
    sorter: BlockDef
    inverted_sorter: BlockDef
    router: BlockDef
    distributor: BlockDef
    overflow_gate: BlockDef
    underflow_gate: BlockDef
    unloader: BlockDef
    mass_driver: BlockDef
    duct: BlockDef
    armored_duct: BlockDef
    duct_router: BlockDef
    overflow_duct: BlockDef
    underflow_duct: BlockDef
    duct_bridge: BlockDef
    duct_unloader: BlockDef
    surge_conveyor: BlockDef
    surge_router: BlockDef
    unit_cargo_loader: BlockDef
    unit_cargo_unload_point: BlockDef
    item_source: BlockDef
    item_void: BlockDef

class _BlockLiquidCollection(ContentCollection[BlockDef]):
    mechanical_pump: BlockDef
    rotary_pump: BlockDef
    impulse_pump: BlockDef
    conduit: BlockDef
    pulse_conduit: BlockDef
    plated_conduit: BlockDef
    liquid_router: BlockDef
    liquid_container: BlockDef
    liquid_tank: BlockDef
    liquid_junction: BlockDef
    bridge_conduit: BlockDef
    phase_conduit: BlockDef
    reinforced_pump: BlockDef
    reinforced_conduit: BlockDef
    reinforced_liquid_junction: BlockDef
    reinforced_bridge_conduit: BlockDef
    reinforced_liquid_router: BlockDef
    reinforced_liquid_container: BlockDef
    reinforced_liquid_tank: BlockDef
    liquid_source: BlockDef
    liquid_void: BlockDef

class _BlockPowerCollection(ContentCollection[BlockDef]):
    power_node: BlockDef
    power_node_large: BlockDef
    surge_tower: BlockDef
    diode: BlockDef
    battery: BlockDef
    battery_large: BlockDef
    combustion_generator: BlockDef
    thermal_generator: BlockDef
    steam_generator: BlockDef
    differential_generator: BlockDef
    rtg_generator: BlockDef
    solar_panel: BlockDef
    solar_panel_large: BlockDef
    thorium_reactor: BlockDef
    impact_reactor: BlockDef
    beam_node: BlockDef
    beam_tower: BlockDef
    beam_link: BlockDef
    turbine_condenser: BlockDef
    chemical_combustion_chamber: BlockDef
    pyrolysis_generator: BlockDef
    flux_reactor: BlockDef
    neoplasia_reactor: BlockDef
    power_source: BlockDef
    power_void: BlockDef

class _BlockDefenseCollection(ContentCollection[BlockDef]):
    copper_wall: BlockDef
    copper_wall_large: BlockDef
    titanium_wall: BlockDef
    titanium_wall_large: BlockDef
    plastanium_wall: BlockDef
    plastanium_wall_large: BlockDef
    thorium_wall: BlockDef
    thorium_wall_large: BlockDef
    phase_wall: BlockDef
    phase_wall_large: BlockDef
    surge_wall: BlockDef
    surge_wall_large: BlockDef
    door: BlockDef
    door_large: BlockDef
    scrap_wall: BlockDef
    scrap_wall_large: BlockDef
    scrap_wall_huge: BlockDef
    scrap_wall_gigantic: BlockDef
    thruster: BlockDef
    beryllium_wall: BlockDef
    beryllium_wall_large: BlockDef
    tungsten_wall: BlockDef
    tungsten_wall_large: BlockDef
    blast_door: BlockDef
    reinforced_surge_wall: BlockDef
    reinforced_surge_wall_large: BlockDef
    carbide_wall: BlockDef
    carbide_wall_large: BlockDef
    shielded_wall: BlockDef
    target_dummy: BlockDef

class _BlockCraftingCollection(ContentCollection[BlockDef]):
    graphite_press: BlockDef
    multi_press: BlockDef
    silicon_smelter: BlockDef
    silicon_crucible: BlockDef
    kiln: BlockDef
    plastanium_compressor: BlockDef
    phase_weaver: BlockDef
    surge_smelter: BlockDef
    cryofluid_mixer: BlockDef
    pyratite_mixer: BlockDef
    blast_mixer: BlockDef
    melter: BlockDef
    separator: BlockDef
    disassembler: BlockDef
    spore_press: BlockDef
    pulverizer: BlockDef
    coal_centrifuge: BlockDef
    incinerator: BlockDef
    silicon_arc_furnace: BlockDef
    electrolyzer: BlockDef
    atmospheric_concentrator: BlockDef
    oxidation_chamber: BlockDef
    electric_heater: BlockDef
    slag_heater: BlockDef
    phase_heater: BlockDef
    heat_redirector: BlockDef
    small_heat_redirector: BlockDef
    heat_router: BlockDef
    slag_incinerator: BlockDef
    carbide_crucible: BlockDef
    slag_centrifuge: BlockDef
    surge_crucible: BlockDef
    cyanogen_synthesizer: BlockDef
    phase_synthesizer: BlockDef
    heat_reactor: BlockDef
    heat_source: BlockDef

class _BlockUnitsCollection(ContentCollection[BlockDef]):
    ground_factory: BlockDef
    air_factory: BlockDef
    naval_factory: BlockDef
    additive_reconstructor: BlockDef
    multiplicative_reconstructor: BlockDef
    exponential_reconstructor: BlockDef
    tetrative_reconstructor: BlockDef
    repair_point: BlockDef
    repair_turret: BlockDef
    tank_fabricator: BlockDef
    ship_fabricator: BlockDef
    mech_fabricator: BlockDef
    tank_refabricator: BlockDef
    ship_refabricator: BlockDef
    mech_refabricator: BlockDef
    prime_refabricator: BlockDef
    tank_assembler: BlockDef
    ship_assembler: BlockDef
    mech_assembler: BlockDef
    basic_assembler_module: BlockDef
    unit_repair_tower: BlockDef
    payload_conveyor: BlockDef
    payload_router: BlockDef
    reinforced_payload_conveyor: BlockDef
    reinforced_payload_router: BlockDef
    payload_mass_driver: BlockDef
    large_payload_mass_driver: BlockDef
    small_deconstructor: BlockDef
    deconstructor: BlockDef
    constructor: BlockDef
    large_constructor: BlockDef
    payload_loader: BlockDef
    payload_unloader: BlockDef
    payload_source: BlockDef
    payload_void: BlockDef

class _BlockEffectCollection(ContentCollection[BlockDef]):
    colored_wall: BlockDef
    mender: BlockDef
    mend_projector: BlockDef
    overdrive_projector: BlockDef
    overdrive_dome: BlockDef
    force_projector: BlockDef
    shock_mine: BlockDef
    radar: BlockDef
    build_tower: BlockDef
    regen_projector: BlockDef
    shockwave_tower: BlockDef
    shield_projector: BlockDef
    large_shield_projector: BlockDef
    core_shard: BlockDef
    core_foundation: BlockDef
    core_nucleus: BlockDef
    core_bastion: BlockDef
    core_citadel: BlockDef
    core_acropolis: BlockDef
    container: BlockDef
    vault: BlockDef
    reinforced_container: BlockDef
    reinforced_vault: BlockDef
    illuminator: BlockDef
    launch_pad: BlockDef
    advanced_launch_pad: BlockDef
    landing_pad: BlockDef
    interplanetary_accelerator: BlockDef

class _BlockLogicCollection(ContentCollection[BlockDef]):
    message: BlockDef
    switch: BlockDef
    micro_processor: BlockDef
    logic_processor: BlockDef
    hyper_processor: BlockDef
    memory_cell: BlockDef
    memory_bank: BlockDef
    logic_display: BlockDef
    large_logic_display: BlockDef
    tile_logic_display: BlockDef
    canvas: BlockDef
    large_canvas: BlockDef
    reinforced_message: BlockDef
    world_processor: BlockDef
    world_cell: BlockDef
    world_message: BlockDef
    world_switch: BlockDef

class _BlockEnvironmentCollection(ContentCollection[BlockDef]):
    air: BlockDef
    spawn: BlockDef
    remove_wall: BlockDef
    remove_ore: BlockDef
    cliff: BlockDef
    deep_water: BlockDef
    shallow_water: BlockDef
    tainted_water: BlockDef
    deep_tainted_water: BlockDef
    darksand_tainted_water: BlockDef
    sand_water: BlockDef
    darksand_water: BlockDef
    tar: BlockDef
    pooled_cryofluid: BlockDef
    molten_slag: BlockDef
    space: BlockDef
    empty: BlockDef
    stone: BlockDef
    crater_stone: BlockDef
    char: BlockDef
    basalt: BlockDef
    hotrock: BlockDef
    magmarock: BlockDef
    sand_floor: BlockDef
    darksand: BlockDef
    dirt: BlockDef
    mud: BlockDef
    dacite: BlockDef
    rhyolite: BlockDef
    rhyolite_crater: BlockDef
    rough_rhyolite: BlockDef
    regolith: BlockDef
    yellow_stone: BlockDef
    carbon_stone: BlockDef
    ferric_stone: BlockDef
    ferric_craters: BlockDef
    beryllic_stone: BlockDef
    crystalline_stone: BlockDef
    crystal_floor: BlockDef
    yellow_stone_plates: BlockDef
    red_stone: BlockDef
    dense_red_stone: BlockDef
    red_ice: BlockDef
    arkycite_floor: BlockDef
    arkyic_stone: BlockDef
    rhyolite_vent: BlockDef
    carbon_vent: BlockDef
    arkyic_vent: BlockDef
    yellow_stone_vent: BlockDef
    red_stone_vent: BlockDef
    crystalline_vent: BlockDef
    stone_vent: BlockDef
    basalt_vent: BlockDef
    redmat: BlockDef
    bluemat: BlockDef
    grass: BlockDef
    salt: BlockDef
    snow: BlockDef
    ice: BlockDef
    ice_snow: BlockDef
    shale: BlockDef
    moss: BlockDef
    core_zone: BlockDef
    spore_moss: BlockDef
    stone_wall: BlockDef
    spore_wall: BlockDef
    dirt_wall: BlockDef
    dacite_wall: BlockDef
    ice_wall: BlockDef
    snow_wall: BlockDef
    dune_wall: BlockDef
    regolith_wall: BlockDef
    yellow_stone_wall: BlockDef
    rhyolite_wall: BlockDef
    carbon_wall: BlockDef
    ferric_stone_wall: BlockDef
    beryllic_stone_wall: BlockDef
    arkyic_wall: BlockDef
    crystalline_stone_wall: BlockDef
    red_ice_wall: BlockDef
    red_stone_wall: BlockDef
    red_diamond_wall: BlockDef
    sand_wall: BlockDef
    salt_wall: BlockDef
    shrubs: BlockDef
    shale_wall: BlockDef
    spore_pine: BlockDef
    snow_pine: BlockDef
    pine: BlockDef
    white_tree_dead: BlockDef
    white_tree: BlockDef
    spore_cluster: BlockDef
    redweed: BlockDef
    pur_bush: BlockDef
    yellowcoral: BlockDef
    boulder: BlockDef
    snow_boulder: BlockDef
    shale_boulder: BlockDef
    sand_boulder: BlockDef
    dacite_boulder: BlockDef
    basalt_boulder: BlockDef
    carbon_boulder: BlockDef
    ferric_boulder: BlockDef
    beryllic_boulder: BlockDef
    yellow_stone_boulder: BlockDef
    arkyic_boulder: BlockDef
    crystal_cluster: BlockDef
    vibrant_crystal_cluster: BlockDef
    crystal_blocks: BlockDef
    crystal_orbs: BlockDef
    crystalline_boulder: BlockDef
    red_ice_boulder: BlockDef
    rhyolite_boulder: BlockDef
    red_stone_boulder: BlockDef
    metal_floor: BlockDef
    metal_floor_damaged: BlockDef
    metal_floor_2: BlockDef
    metal_floor_3: BlockDef
    metal_floor_4: BlockDef
    metal_floor_5: BlockDef
    dark_panel_1: BlockDef
    dark_panel_2: BlockDef
    dark_panel_3: BlockDef
    dark_panel_4: BlockDef
    dark_panel_5: BlockDef
    dark_panel_6: BlockDef
    dark_metal: BlockDef
    metal_tiles_1: BlockDef
    metal_tiles_2: BlockDef
    metal_tiles_3: BlockDef
    metal_tiles_4: BlockDef
    metal_tiles_5: BlockDef
    metal_tiles_6: BlockDef
    metal_tiles_7: BlockDef
    metal_tiles_8: BlockDef
    metal_tiles_9: BlockDef
    metal_tiles_10: BlockDef
    metal_tiles_11: BlockDef
    metal_tiles_12: BlockDef
    metal_tiles_13: BlockDef
    metal_wall_1: BlockDef
    metal_wall_2: BlockDef
    metal_wall_3: BlockDef
    colored_floor: BlockDef
    character_overlay: BlockDef
    character_overlay_white: BlockDef
    rune_overlay: BlockDef
    rune_overlay_crux: BlockDef
    pebbles: BlockDef
    tendrils: BlockDef
    ore_crystal_thorium: BlockDef
    ore_wall_thorium: BlockDef
    ore_wall_beryllium: BlockDef
    graphitic_wall: BlockDef
    ore_wall_graphite: BlockDef
    ore_wall_tungsten: BlockDef
    legacy_mech_pad: BlockDef
    legacy_unit_factory: BlockDef
    legacy_unit_factory_air: BlockDef
    legacy_unit_factory_ground: BlockDef
    command_center: BlockDef

class BlockCollection(ContentCollection[BlockDef]):
    def __init__(self, items: Sequence[BlockDef]) -> None: ...
    def by_category(self, category: Union[BlockCategory, str]) -> ContentCollection[BlockDef]: ...
    @property
    def turret(self) -> _BlockTurretCollection: ...
    @property
    def production(self) -> _BlockProductionCollection: ...
    @property
    def distribution(self) -> _BlockDistributionCollection: ...
    @property
    def liquid(self) -> _BlockLiquidCollection: ...
    @property
    def power(self) -> _BlockPowerCollection: ...
    @property
    def defense(self) -> _BlockDefenseCollection: ...
    @property
    def crafting(self) -> _BlockCraftingCollection: ...
    @property
    def units(self) -> _BlockUnitsCollection: ...
    @property
    def effect(self) -> _BlockEffectCollection: ...
    @property
    def utility(self) -> _BlockEffectCollection: ...
    @property
    def logic(self) -> _BlockLogicCollection: ...
    @property
    def environment(self) -> _BlockEnvironmentCollection: ...
    def buildable(self) -> ContentCollection[BlockDef]: ...
    def privileged(self) -> ContentCollection[BlockDef]: ...
    air: BlockDef
    spawn: BlockDef
    remove_wall: BlockDef
    remove_ore: BlockDef
    cliff: BlockDef
    deep_water: BlockDef
    shallow_water: BlockDef
    tainted_water: BlockDef
    deep_tainted_water: BlockDef
    darksand_tainted_water: BlockDef
    sand_water: BlockDef
    darksand_water: BlockDef
    tar: BlockDef
    pooled_cryofluid: BlockDef
    molten_slag: BlockDef
    space: BlockDef
    empty: BlockDef
    stone: BlockDef
    crater_stone: BlockDef
    char: BlockDef
    basalt: BlockDef
    hotrock: BlockDef
    magmarock: BlockDef
    sand_floor: BlockDef
    darksand: BlockDef
    dirt: BlockDef
    mud: BlockDef
    dacite: BlockDef
    rhyolite: BlockDef
    rhyolite_crater: BlockDef
    rough_rhyolite: BlockDef
    regolith: BlockDef
    yellow_stone: BlockDef
    carbon_stone: BlockDef
    ferric_stone: BlockDef
    ferric_craters: BlockDef
    beryllic_stone: BlockDef
    crystalline_stone: BlockDef
    crystal_floor: BlockDef
    yellow_stone_plates: BlockDef
    red_stone: BlockDef
    dense_red_stone: BlockDef
    red_ice: BlockDef
    arkycite_floor: BlockDef
    arkyic_stone: BlockDef
    rhyolite_vent: BlockDef
    carbon_vent: BlockDef
    arkyic_vent: BlockDef
    yellow_stone_vent: BlockDef
    red_stone_vent: BlockDef
    crystalline_vent: BlockDef
    stone_vent: BlockDef
    basalt_vent: BlockDef
    redmat: BlockDef
    bluemat: BlockDef
    grass: BlockDef
    salt: BlockDef
    snow: BlockDef
    ice: BlockDef
    ice_snow: BlockDef
    shale: BlockDef
    moss: BlockDef
    core_zone: BlockDef
    spore_moss: BlockDef
    stone_wall: BlockDef
    spore_wall: BlockDef
    dirt_wall: BlockDef
    dacite_wall: BlockDef
    ice_wall: BlockDef
    snow_wall: BlockDef
    dune_wall: BlockDef
    regolith_wall: BlockDef
    yellow_stone_wall: BlockDef
    rhyolite_wall: BlockDef
    carbon_wall: BlockDef
    ferric_stone_wall: BlockDef
    beryllic_stone_wall: BlockDef
    arkyic_wall: BlockDef
    crystalline_stone_wall: BlockDef
    red_ice_wall: BlockDef
    red_stone_wall: BlockDef
    red_diamond_wall: BlockDef
    sand_wall: BlockDef
    salt_wall: BlockDef
    shrubs: BlockDef
    shale_wall: BlockDef
    spore_pine: BlockDef
    snow_pine: BlockDef
    pine: BlockDef
    white_tree_dead: BlockDef
    white_tree: BlockDef
    spore_cluster: BlockDef
    redweed: BlockDef
    pur_bush: BlockDef
    yellowcoral: BlockDef
    boulder: BlockDef
    snow_boulder: BlockDef
    shale_boulder: BlockDef
    sand_boulder: BlockDef
    dacite_boulder: BlockDef
    basalt_boulder: BlockDef
    carbon_boulder: BlockDef
    ferric_boulder: BlockDef
    beryllic_boulder: BlockDef
    yellow_stone_boulder: BlockDef
    arkyic_boulder: BlockDef
    crystal_cluster: BlockDef
    vibrant_crystal_cluster: BlockDef
    crystal_blocks: BlockDef
    crystal_orbs: BlockDef
    crystalline_boulder: BlockDef
    red_ice_boulder: BlockDef
    rhyolite_boulder: BlockDef
    red_stone_boulder: BlockDef
    metal_floor: BlockDef
    metal_floor_damaged: BlockDef
    metal_floor_2: BlockDef
    metal_floor_3: BlockDef
    metal_floor_4: BlockDef
    metal_floor_5: BlockDef
    dark_panel_1: BlockDef
    dark_panel_2: BlockDef
    dark_panel_3: BlockDef
    dark_panel_4: BlockDef
    dark_panel_5: BlockDef
    dark_panel_6: BlockDef
    dark_metal: BlockDef
    metal_tiles_1: BlockDef
    metal_tiles_2: BlockDef
    metal_tiles_3: BlockDef
    metal_tiles_4: BlockDef
    metal_tiles_5: BlockDef
    metal_tiles_6: BlockDef
    metal_tiles_7: BlockDef
    metal_tiles_8: BlockDef
    metal_tiles_9: BlockDef
    metal_tiles_10: BlockDef
    metal_tiles_11: BlockDef
    metal_tiles_12: BlockDef
    metal_tiles_13: BlockDef
    metal_wall_1: BlockDef
    metal_wall_2: BlockDef
    metal_wall_3: BlockDef
    colored_floor: BlockDef
    colored_wall: BlockDef
    character_overlay: BlockDef
    character_overlay_white: BlockDef
    rune_overlay: BlockDef
    rune_overlay_crux: BlockDef
    pebbles: BlockDef
    tendrils: BlockDef
    ore_crystal_thorium: BlockDef
    ore_wall_thorium: BlockDef
    ore_wall_beryllium: BlockDef
    graphitic_wall: BlockDef
    ore_wall_graphite: BlockDef
    ore_wall_tungsten: BlockDef
    graphite_press: BlockDef
    multi_press: BlockDef
    silicon_smelter: BlockDef
    silicon_crucible: BlockDef
    kiln: BlockDef
    plastanium_compressor: BlockDef
    phase_weaver: BlockDef
    surge_smelter: BlockDef
    cryofluid_mixer: BlockDef
    pyratite_mixer: BlockDef
    blast_mixer: BlockDef
    melter: BlockDef
    separator: BlockDef
    disassembler: BlockDef
    spore_press: BlockDef
    pulverizer: BlockDef
    coal_centrifuge: BlockDef
    incinerator: BlockDef
    silicon_arc_furnace: BlockDef
    electrolyzer: BlockDef
    atmospheric_concentrator: BlockDef
    oxidation_chamber: BlockDef
    electric_heater: BlockDef
    slag_heater: BlockDef
    phase_heater: BlockDef
    heat_redirector: BlockDef
    small_heat_redirector: BlockDef
    heat_router: BlockDef
    slag_incinerator: BlockDef
    carbide_crucible: BlockDef
    slag_centrifuge: BlockDef
    surge_crucible: BlockDef
    cyanogen_synthesizer: BlockDef
    phase_synthesizer: BlockDef
    heat_reactor: BlockDef
    copper_wall: BlockDef
    copper_wall_large: BlockDef
    titanium_wall: BlockDef
    titanium_wall_large: BlockDef
    plastanium_wall: BlockDef
    plastanium_wall_large: BlockDef
    thorium_wall: BlockDef
    thorium_wall_large: BlockDef
    phase_wall: BlockDef
    phase_wall_large: BlockDef
    surge_wall: BlockDef
    surge_wall_large: BlockDef
    door: BlockDef
    door_large: BlockDef
    scrap_wall: BlockDef
    scrap_wall_large: BlockDef
    scrap_wall_huge: BlockDef
    scrap_wall_gigantic: BlockDef
    thruster: BlockDef
    beryllium_wall: BlockDef
    beryllium_wall_large: BlockDef
    tungsten_wall: BlockDef
    tungsten_wall_large: BlockDef
    blast_door: BlockDef
    reinforced_surge_wall: BlockDef
    reinforced_surge_wall_large: BlockDef
    carbide_wall: BlockDef
    carbide_wall_large: BlockDef
    shielded_wall: BlockDef
    mender: BlockDef
    mend_projector: BlockDef
    overdrive_projector: BlockDef
    overdrive_dome: BlockDef
    force_projector: BlockDef
    shock_mine: BlockDef
    radar: BlockDef
    build_tower: BlockDef
    regen_projector: BlockDef
    shockwave_tower: BlockDef
    shield_projector: BlockDef
    large_shield_projector: BlockDef
    conveyor: BlockDef
    titanium_conveyor: BlockDef
    plastanium_conveyor: BlockDef
    armored_conveyor: BlockDef
    junction: BlockDef
    bridge_conveyor: BlockDef
    phase_conveyor: BlockDef
    sorter: BlockDef
    inverted_sorter: BlockDef
    router: BlockDef
    distributor: BlockDef
    overflow_gate: BlockDef
    underflow_gate: BlockDef
    unloader: BlockDef
    mass_driver: BlockDef
    duct: BlockDef
    armored_duct: BlockDef
    duct_router: BlockDef
    overflow_duct: BlockDef
    underflow_duct: BlockDef
    duct_bridge: BlockDef
    duct_unloader: BlockDef
    surge_conveyor: BlockDef
    surge_router: BlockDef
    unit_cargo_loader: BlockDef
    unit_cargo_unload_point: BlockDef
    mechanical_pump: BlockDef
    rotary_pump: BlockDef
    impulse_pump: BlockDef
    conduit: BlockDef
    pulse_conduit: BlockDef
    plated_conduit: BlockDef
    liquid_router: BlockDef
    liquid_container: BlockDef
    liquid_tank: BlockDef
    liquid_junction: BlockDef
    bridge_conduit: BlockDef
    phase_conduit: BlockDef
    reinforced_pump: BlockDef
    reinforced_conduit: BlockDef
    reinforced_liquid_junction: BlockDef
    reinforced_bridge_conduit: BlockDef
    reinforced_liquid_router: BlockDef
    reinforced_liquid_container: BlockDef
    reinforced_liquid_tank: BlockDef
    power_node: BlockDef
    power_node_large: BlockDef
    surge_tower: BlockDef
    diode: BlockDef
    battery: BlockDef
    battery_large: BlockDef
    combustion_generator: BlockDef
    thermal_generator: BlockDef
    steam_generator: BlockDef
    differential_generator: BlockDef
    rtg_generator: BlockDef
    solar_panel: BlockDef
    solar_panel_large: BlockDef
    thorium_reactor: BlockDef
    impact_reactor: BlockDef
    beam_node: BlockDef
    beam_tower: BlockDef
    beam_link: BlockDef
    turbine_condenser: BlockDef
    chemical_combustion_chamber: BlockDef
    pyrolysis_generator: BlockDef
    flux_reactor: BlockDef
    neoplasia_reactor: BlockDef
    mechanical_drill: BlockDef
    pneumatic_drill: BlockDef
    laser_drill: BlockDef
    blast_drill: BlockDef
    water_extractor: BlockDef
    cultivator: BlockDef
    oil_extractor: BlockDef
    vent_condenser: BlockDef
    cliff_crusher: BlockDef
    large_cliff_crusher: BlockDef
    plasma_bore: BlockDef
    large_plasma_bore: BlockDef
    impact_drill: BlockDef
    eruption_drill: BlockDef
    core_shard: BlockDef
    core_foundation: BlockDef
    core_nucleus: BlockDef
    core_bastion: BlockDef
    core_citadel: BlockDef
    core_acropolis: BlockDef
    container: BlockDef
    vault: BlockDef
    reinforced_container: BlockDef
    reinforced_vault: BlockDef
    duo: BlockDef
    scatter: BlockDef
    scorch: BlockDef
    hail: BlockDef
    wave: BlockDef
    lancer: BlockDef
    arc: BlockDef
    parallax: BlockDef
    swarmer: BlockDef
    salvo: BlockDef
    segment: BlockDef
    tsunami: BlockDef
    fuse: BlockDef
    ripple: BlockDef
    cyclone: BlockDef
    foreshadow: BlockDef
    spectre: BlockDef
    meltdown: BlockDef
    breach: BlockDef
    diffuse: BlockDef
    sublimate: BlockDef
    titan: BlockDef
    disperse: BlockDef
    afflict: BlockDef
    lustre: BlockDef
    scathe: BlockDef
    smite: BlockDef
    malign: BlockDef
    ground_factory: BlockDef
    air_factory: BlockDef
    naval_factory: BlockDef
    additive_reconstructor: BlockDef
    multiplicative_reconstructor: BlockDef
    exponential_reconstructor: BlockDef
    tetrative_reconstructor: BlockDef
    repair_point: BlockDef
    repair_turret: BlockDef
    tank_fabricator: BlockDef
    ship_fabricator: BlockDef
    mech_fabricator: BlockDef
    tank_refabricator: BlockDef
    ship_refabricator: BlockDef
    mech_refabricator: BlockDef
    prime_refabricator: BlockDef
    tank_assembler: BlockDef
    ship_assembler: BlockDef
    mech_assembler: BlockDef
    basic_assembler_module: BlockDef
    unit_repair_tower: BlockDef
    payload_conveyor: BlockDef
    payload_router: BlockDef
    reinforced_payload_conveyor: BlockDef
    reinforced_payload_router: BlockDef
    payload_mass_driver: BlockDef
    large_payload_mass_driver: BlockDef
    small_deconstructor: BlockDef
    deconstructor: BlockDef
    constructor: BlockDef
    large_constructor: BlockDef
    payload_loader: BlockDef
    payload_unloader: BlockDef
    power_source: BlockDef
    power_void: BlockDef
    item_source: BlockDef
    item_void: BlockDef
    liquid_source: BlockDef
    liquid_void: BlockDef
    payload_source: BlockDef
    payload_void: BlockDef
    heat_source: BlockDef
    target_dummy: BlockDef
    illuminator: BlockDef
    legacy_mech_pad: BlockDef
    legacy_unit_factory: BlockDef
    legacy_unit_factory_air: BlockDef
    legacy_unit_factory_ground: BlockDef
    command_center: BlockDef
    launch_pad: BlockDef
    advanced_launch_pad: BlockDef
    landing_pad: BlockDef
    interplanetary_accelerator: BlockDef
    message: BlockDef
    switch: BlockDef
    micro_processor: BlockDef
    logic_processor: BlockDef
    hyper_processor: BlockDef
    memory_cell: BlockDef
    memory_bank: BlockDef
    logic_display: BlockDef
    large_logic_display: BlockDef
    tile_logic_display: BlockDef
    canvas: BlockDef
    large_canvas: BlockDef
    reinforced_message: BlockDef
    world_processor: BlockDef
    world_cell: BlockDef
    world_message: BlockDef
    world_switch: BlockDef

class _UnitGroundCollection(ContentCollection[UnitDef]):
    dagger: UnitDef
    mace: UnitDef
    fortress: UnitDef
    scepter: UnitDef
    reign: UnitDef
    nova: UnitDef
    pulsar: UnitDef
    quasar: UnitDef
    vela: UnitDef
    corvus: UnitDef
    crawler: UnitDef
    atrax: UnitDef
    spiroct: UnitDef
    arkyid: UnitDef
    toxopid: UnitDef
    stell: UnitDef
    locus: UnitDef
    precept: UnitDef
    vanquish: UnitDef
    conquer: UnitDef
    merui: UnitDef
    cleroi: UnitDef
    anthicus: UnitDef
    tecta: UnitDef
    collaris: UnitDef
    elude: UnitDef

class _UnitAirCollection(ContentCollection[UnitDef]):
    flare: UnitDef
    horizon: UnitDef
    zenith: UnitDef
    antumbra: UnitDef
    eclipse: UnitDef
    mono: UnitDef
    poly: UnitDef
    mega: UnitDef
    quad: UnitDef
    oct: UnitDef
    alpha: UnitDef
    beta: UnitDef
    gamma: UnitDef
    avert: UnitDef
    obviate: UnitDef
    quell: UnitDef
    disrupt: UnitDef
    evoke: UnitDef
    incite: UnitDef
    emanate: UnitDef

class _UnitNavalCollection(ContentCollection[UnitDef]):
    risso: UnitDef
    minke: UnitDef
    bryde: UnitDef
    sei: UnitDef
    omura: UnitDef
    retusa: UnitDef
    oxynoe: UnitDef
    cyerce: UnitDef
    aegires: UnitDef
    navanax: UnitDef

class _UnitInternalCollection(ContentCollection[UnitDef]):
    renale: UnitDef
    latum: UnitDef
    block: UnitDef
    manifold: UnitDef
    assembly_drone: UnitDef
    dummy: UnitDef

class UnitCollection(ContentCollection[UnitDef]):
    def __init__(self, items: Sequence[UnitDef]) -> None: ...
    def by_category(self, category: Union[UnitCategory, str]) -> ContentCollection[UnitDef]: ...
    @property
    def ground(self) -> _UnitGroundCollection: ...
    @property
    def air(self) -> _UnitAirCollection: ...
    @property
    def naval(self) -> _UnitNavalCollection: ...
    @property
    def internal(self) -> _UnitInternalCollection: ...
    dagger: UnitDef
    mace: UnitDef
    fortress: UnitDef
    scepter: UnitDef
    reign: UnitDef
    nova: UnitDef
    pulsar: UnitDef
    quasar: UnitDef
    vela: UnitDef
    corvus: UnitDef
    crawler: UnitDef
    atrax: UnitDef
    spiroct: UnitDef
    arkyid: UnitDef
    toxopid: UnitDef
    flare: UnitDef
    horizon: UnitDef
    zenith: UnitDef
    antumbra: UnitDef
    eclipse: UnitDef
    mono: UnitDef
    poly: UnitDef
    mega: UnitDef
    quad: UnitDef
    oct: UnitDef
    risso: UnitDef
    minke: UnitDef
    bryde: UnitDef
    sei: UnitDef
    omura: UnitDef
    retusa: UnitDef
    oxynoe: UnitDef
    cyerce: UnitDef
    aegires: UnitDef
    navanax: UnitDef
    alpha: UnitDef
    beta: UnitDef
    gamma: UnitDef
    stell: UnitDef
    locus: UnitDef
    precept: UnitDef
    vanquish: UnitDef
    conquer: UnitDef
    merui: UnitDef
    cleroi: UnitDef
    anthicus: UnitDef
    tecta: UnitDef
    collaris: UnitDef
    elude: UnitDef
    avert: UnitDef
    obviate: UnitDef
    quell: UnitDef
    disrupt: UnitDef
    renale: UnitDef
    latum: UnitDef
    evoke: UnitDef
    incite: UnitDef
    emanate: UnitDef
    block: UnitDef
    manifold: UnitDef
    assembly_drone: UnitDef
    dummy: UnitDef

class ContentDatabase:
    version: str
    items: _ItemCollection
    liquids: _LiquidCollection
    blocks: BlockCollection
    units: UnitCollection
    status_effects: _StatusEffectCollection
    sectors: _SectorCollection
    planets: _PlanetCollection
    weathers: _WeatherCollection
    teams: _TeamCollection
    unit_commands: _UnitCommandCollection
    unit_stances: _UnitStanceCollection
    def __init__(self) -> None: ...
    def collection(self, content_type: Union[ContentType, str]) -> ContentCollection[ContentDef]: ...
    def get(self, name: str, content_type: Optional[Union[ContentType, str]] = ...) -> Optional[ContentDef]: ...
    def require(self, name: str, content_type: Optional[Union[ContentType, str]] = ...) -> ContentDef: ...
    def by_token(self, token: str) -> Optional[ContentDef]: ...
    def by_logic_id(self, content_type: Union[ContentType, str], logic_id: int) -> Optional[ContentDef]: ...
    def search(self, query: str, content_type: Optional[Union[ContentType, str]] = ..., *, include_hidden: bool = ...) -> Tuple[ContentDef, ...]: ...
    def all(self, *, include_hidden: bool = ...) -> Tuple[ContentDef, ...]: ...
    def blocks_using_item(self, item: Union[str, ItemDef]) -> Tuple[BlockDef, ...]: ...
    def requirements_for(self, block: Union[str, BlockDef]) -> Tuple[Tuple[ItemDef, int], ...]: ...
    def status_for_liquid(self, liquid: Union[str, LiquidDef]) -> Optional[StatusEffectDef]: ...
    def liquids_causing_status(self, status: Union[str, StatusEffectDef]) -> Tuple[LiquidDef, ...]: ...
    def status_for_weather(self, weather: Union[str, WeatherDef]) -> Optional[StatusEffectDef]: ...
    def status_opposites(self, status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]: ...
    def status_affinities(self, status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]: ...
    def sectors_on_planet(self, planet: Union[str, PlanetDef]) -> Tuple[SectorDef, ...]: ...
    def planet_of_sector(self, sector: Union[str, SectorDef]) -> Optional[PlanetDef]: ...
    def tech_parent(self, item: Union[str, ContentDef]) -> Optional[ContentDef]: ...
    def tech_children(self, item: Union[str, ContentDef]) -> Tuple[ContentDef, ...]: ...

content: ContentDatabase
items: _ItemCollection
liquids: _LiquidCollection
blocks: BlockCollection
units: UnitCollection
status_effects: _StatusEffectCollection
sectors: _SectorCollection
planets: _PlanetCollection
weathers: _WeatherCollection
teams: _TeamCollection
unit_commands: _UnitCommandCollection
unit_stances: _UnitStanceCollection

def collection(content_type: Union[ContentType, str]) -> ContentCollection[ContentDef]: ...
def all(*, include_hidden: bool = ...) -> Tuple[ContentDef, ...]: ...
def get(name: str, content_type: Optional[Union[ContentType, str]] = ...) -> Optional[ContentDef]: ...
def require(name: str, content_type: Optional[Union[ContentType, str]] = ...) -> ContentDef: ...
def by_token(token: str) -> Optional[ContentDef]: ...
def by_logic_id(content_type: Union[ContentType, str], logic_id: int) -> Optional[ContentDef]: ...
def search(query: str, content_type: Optional[Union[ContentType, str]] = ..., *, include_hidden: bool = ...) -> Tuple[ContentDef, ...]: ...
def blocks_using_item(item: Union[str, ItemDef]) -> Tuple[BlockDef, ...]: ...
def requirements_for(block: Union[str, BlockDef]) -> Tuple[Tuple[ItemDef, int], ...]: ...
def status_for_liquid(liquid: Union[str, LiquidDef]) -> Optional[StatusEffectDef]: ...
def liquids_causing_status(status: Union[str, StatusEffectDef]) -> Tuple[LiquidDef, ...]: ...
def status_for_weather(weather: Union[str, WeatherDef]) -> Optional[StatusEffectDef]: ...
def status_opposites(status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]: ...
def status_affinities(status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]: ...
def sectors_on_planet(planet: Union[str, PlanetDef]) -> Tuple[SectorDef, ...]: ...
def planet_of_sector(sector: Union[str, SectorDef]) -> Optional[PlanetDef]: ...
def tech_parent(item: Union[str, ContentDef]) -> Optional[ContentDef]: ...
def tech_children(item: Union[str, ContentDef]) -> Tuple[ContentDef, ...]: ...

__all__: List[str]

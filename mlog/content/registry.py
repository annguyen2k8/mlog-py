"""Content collections, lookup namespaces, and relationship queries."""

from __future__ import annotations

import re
from typing import (
    Any,
    Callable,
    Dict,
    Generic,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
    TypeVar,
    Union,
)

from .data import (
    BLOCKS,
    ITEMS,
    LIQUIDS,
    MINDUSTRY_VERSION,
    PLANETS,
    SECTORS,
    STATUS_EFFECTS,
    TEAMS,
    TECH_CHILDREN,
    TECH_PARENT,
    UNIT_COMMANDS,
    UNIT_STANCES,
    UNITS,
    WEATHERS,
)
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

T = TypeVar("T", bound=ContentDef)
K = TypeVar("K")


class UnknownContentError(KeyError):
    """Raised when a requested Mindustry content name or token does not exist."""


def normalize_content_attr(name: str) -> str:
    """Normalize a Mindustry internal name to a Python snake_case identifier."""
    s = name.replace("-", "_")
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    return s.lower()


class ContentCollection(Generic[T]):
    """Typed, queryable collection of static Mindustry content definitions."""

    def __init__(
        self,
        items: Sequence[T],
        content_type: Optional[ContentType] = None,
        default_exclude_hidden: bool = False,
    ) -> None:
        self._items: Tuple[T, ...] = tuple(items)
        self._content_type = content_type
        self._default_exclude_hidden = default_exclude_hidden
        self._by_name: Dict[str, T] = {}
        self._by_attr: Dict[str, T] = {}
        self._by_token: Dict[str, T] = {}
        self._by_logic_id: Dict[int, T] = {}

        for item in self._items:
            self._by_name[item.name] = item
            attr = normalize_content_attr(item.name)
            self._by_attr.setdefault(attr, item)
            if item.mlog_token is not None:
                self._by_token[item.mlog_token] = item
            if item.logic_id is not None:
                self._by_logic_id[item.logic_id] = item

    def _visible_items(self, include_hidden: bool = False) -> Tuple[T, ...]:
        if include_hidden or not self._default_exclude_hidden:
            return self._items
        return tuple(item for item in self._items if not item.hidden)

    def all(self, include_hidden: bool = False) -> Tuple[T, ...]:
        """Return all content items in this collection."""
        return self._visible_items(include_hidden=include_hidden)

    def names(self, include_hidden: bool = False) -> Tuple[str, ...]:
        """Return internal names of all items in this collection."""
        return tuple(item.name for item in self._visible_items(include_hidden=include_hidden))

    def __iter__(self) -> Iterator[T]:
        return iter(self._visible_items(include_hidden=False))

    def __len__(self) -> int:
        return len(self._visible_items(include_hidden=False))

    def __bool__(self) -> bool:
        return len(self._items) > 0

    def __repr__(self) -> str:
        label = self._content_type.value if self._content_type else "content"
        return f"<ContentCollection[{label}] count={len(self)}>"

    def get(self, key: str, default: Optional[T] = None) -> Optional[T]:
        """Look up content by internal name, snake_case attribute name, or mlog token."""
        if not isinstance(key, str):
            return default
        if key in self._by_name:
            return self._by_name[key]
        if key in self._by_token:
            return self._by_token[key]
        attr = normalize_content_attr(key)
        if attr in self._by_attr:
            return self._by_attr[attr]
        return default

    def require(self, key: str) -> T:
        """Look up content by name or token, raising UnknownContentError if missing."""
        found = self.get(key)
        if found is None:
            label = self._content_type.value if self._content_type else "content"
            raise UnknownContentError(f"Unknown {label}: {key!r}")
        return found

    def __getitem__(self, key: str) -> T:
        return self.require(key)

    def __contains__(self, item: object) -> bool:
        if isinstance(item, ContentDef):
            return item.name in self._by_name and self._by_name[item.name] == item
        if isinstance(item, str):
            return self.get(item) is not None
        return False

    def __getattr__(self, name: str) -> T:
        if name.startswith("_"):
            raise AttributeError(name)
        found = self._by_attr.get(name) or self._by_name.get(name)
        if found is None:
            label = self._content_type.value if self._content_type else "content"
            raise AttributeError(f"No {label} named {name!r}")
        return found

    def by_token(self, token: str) -> Optional[T]:
        """Look up content by exact mlog token (e.g. '@copper', '@status-burning')."""
        return self._by_token.get(token)

    def by_logic_id(self, logic_id: int) -> Optional[T]:
        """Look up content by its Mindustry logic lookup ID."""
        return self._by_logic_id.get(logic_id)

    def filter(
        self,
        predicate: Callable[[T], bool],
        *,
        include_hidden: bool = False,
    ) -> ContentCollection[T]:
        """Return a new ContentCollection matching ``predicate``."""
        items = tuple(item for item in self._visible_items(include_hidden=include_hidden) if predicate(item))
        return ContentCollection(items, content_type=self._content_type, default_exclude_hidden=False)

    def search(self, query: str, *, include_hidden: bool = False) -> ContentCollection[T]:
        """Case-insensitive substring search across ``name`` and ``localized_name``."""
        q = query.strip().lower()
        if not q:
            return ContentCollection(
                self._visible_items(include_hidden=include_hidden),
                content_type=self._content_type,
                default_exclude_hidden=False,
            )
        return self.filter(
            lambda item: q in item.name.lower() or q in item.localized_name.lower(),
            include_hidden=include_hidden,
        )

    def by_planet(self, planet: str, *, include_hidden: bool = False) -> ContentCollection[T]:
        """Return content associated with the given planet (e.g. 'serpulo', 'erekir')."""
        p = planet.lower()
        return self.filter(lambda item: p in item.planets, include_hidden=include_hidden)

    def group_by(
        self,
        key_fn: Callable[[T], K],
        *,
        include_hidden: bool = False,
    ) -> Dict[K, Tuple[T, ...]]:
        """Group items in this collection by ``key_fn``."""
        groups: Dict[K, List[T]] = {}
        for item in self._visible_items(include_hidden=include_hidden):
            k = key_fn(item)
            groups.setdefault(k, []).append(item)
        return {k: tuple(v) for k, v in groups.items()}


class BlockCollection(ContentCollection[BlockDef]):
    """Specialized collection of Mindustry blocks with category sub-namespaces."""

    def __init__(self, items: Sequence[BlockDef]) -> None:
        super().__init__(items, content_type=ContentType.BLOCK, default_exclude_hidden=True)
        self._by_cat: Dict[BlockCategory, ContentCollection[BlockDef]] = {}
        for cat in (
            BlockCategory.TURRET,
            BlockCategory.PRODUCTION,
            BlockCategory.DISTRIBUTION,
            BlockCategory.LIQUID,
            BlockCategory.POWER,
            BlockCategory.DEFENSE,
            BlockCategory.CRAFTING,
            BlockCategory.UNITS,
            BlockCategory.EFFECT,
            BlockCategory.LOGIC,
        ):
            cat_items = tuple(b for b in self._items if b.category == cat and not b.hidden)
            self._by_cat[cat] = ContentCollection(
                cat_items, content_type=ContentType.BLOCK, default_exclude_hidden=False
            )
        env_items = tuple(b for b in self._items if b.category == BlockCategory.ENVIRONMENT)
        self._by_cat[BlockCategory.ENVIRONMENT] = ContentCollection(
            env_items, content_type=ContentType.BLOCK, default_exclude_hidden=False
        )

    def by_category(self, category: Union[BlockCategory, str]) -> ContentCollection[BlockDef]:
        """Return blocks belonging to ``category``."""
        cat = category if isinstance(category, BlockCategory) else BlockCategory(category.lower())
        return self._by_cat[cat]

    @property
    def turret(self) -> ContentCollection[BlockDef]:
        """Offensive turret blocks."""
        return self._by_cat[BlockCategory.TURRET]

    @property
    def production(self) -> ContentCollection[BlockDef]:
        """Resource extraction and production blocks (drills, pumps, etc.)."""
        return self._by_cat[BlockCategory.PRODUCTION]

    @property
    def distribution(self) -> ContentCollection[BlockDef]:
        """Item transport and distribution blocks."""
        return self._by_cat[BlockCategory.DISTRIBUTION]

    @property
    def liquid(self) -> ContentCollection[BlockDef]:
        """Liquid transport and storage blocks."""
        return self._by_cat[BlockCategory.LIQUID]

    @property
    def power(self) -> ContentCollection[BlockDef]:
        """Power generation, storage, and distribution blocks."""
        return self._by_cat[BlockCategory.POWER]

    @property
    def defense(self) -> ContentCollection[BlockDef]:
        """Walls, doors, shields, and defensive blocks."""
        return self._by_cat[BlockCategory.DEFENSE]

    @property
    def crafting(self) -> ContentCollection[BlockDef]:
        """Item/liquid crafting and processing blocks."""
        return self._by_cat[BlockCategory.CRAFTING]

    @property
    def units(self) -> ContentCollection[BlockDef]:
        """Unit factories, reconstructors, and payload blocks."""
        return self._by_cat[BlockCategory.UNITS]

    @property
    def effect(self) -> ContentCollection[BlockDef]:
        """Storage, core, support, and utility blocks (Mindustry Category.effect)."""
        return self._by_cat[BlockCategory.EFFECT]

    @property
    def utility(self) -> ContentCollection[BlockDef]:
        """Alias for ``effect`` (storage, core, support, and utility blocks)."""
        return self._by_cat[BlockCategory.EFFECT]

    @property
    def logic(self) -> ContentCollection[BlockDef]:
        """Logic processors, displays, memory cells, switches, and message blocks."""
        return self._by_cat[BlockCategory.LOGIC]

    @property
    def environment(self) -> ContentCollection[BlockDef]:
        """Non-buildable environment blocks (floors, ores, walls, props)."""
        return self._by_cat[BlockCategory.ENVIRONMENT]

    def buildable(self) -> ContentCollection[BlockDef]:
        """Return all buildable blocks across all categories."""
        return self.filter(lambda b: b.is_buildable, include_hidden=False)

    def privileged(self) -> ContentCollection[BlockDef]:
        """Return privileged (World Processor) blocks."""
        return self.filter(lambda b: b.privileged, include_hidden=True)


class UnitCollection(ContentCollection[UnitDef]):
    """Specialized collection of Mindustry units with category sub-namespaces."""

    def __init__(self, items: Sequence[UnitDef]) -> None:
        # Exclude internal/missile units from default enumeration
        super().__init__(items, content_type=ContentType.UNIT, default_exclude_hidden=False)
        self._playable = tuple(u for u in self._items if not u.is_internal)
        self._by_cat: Dict[UnitCategory, ContentCollection[UnitDef]] = {
            cat: ContentCollection(
                tuple(u for u in self._playable if u.category == cat),
                content_type=ContentType.UNIT,
                default_exclude_hidden=False,
            )
            for cat in (UnitCategory.GROUND, UnitCategory.AIR, UnitCategory.NAVAL)
        }
        self._internal = ContentCollection(
            tuple(u for u in self._items if u.is_internal),
            content_type=ContentType.UNIT,
            default_exclude_hidden=False,
        )

    def _visible_items(self, include_hidden: bool = False) -> Tuple[UnitDef, ...]:
        if include_hidden:
            return self._items
        return self._playable

    def by_category(self, category: Union[UnitCategory, str]) -> ContentCollection[UnitDef]:
        """Return units belonging to ``category`` (ground, air, naval)."""
        cat = category if isinstance(category, UnitCategory) else UnitCategory(category.lower())
        return self._by_cat[cat]

    @property
    def ground(self) -> ContentCollection[UnitDef]:
        """Ground units (mechs, crawlers, tanks)."""
        return self._by_cat[UnitCategory.GROUND]

    @property
    def air(self) -> ContentCollection[UnitDef]:
        """Flying air units."""
        return self._by_cat[UnitCategory.AIR]

    @property
    def naval(self) -> ContentCollection[UnitDef]:
        """Naval units."""
        return self._by_cat[UnitCategory.NAVAL]

    @property
    def internal(self) -> ContentCollection[UnitDef]:
        """Internal, missile, and non-playable unit definitions."""
        return self._internal


def _build_items() -> ContentCollection[ItemDef]:
    objs = [
        ItemDef(
            name=d["name"],
            content_type=ContentType.ITEM,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            color=d["color"],
            explosiveness=d["explosiveness"],
            flammability=d["flammability"],
            radioactivity=d["radioactivity"],
            charge=d["charge"],
            hardness=d["hardness"],
            cost=d["cost"],
            health_scaling=d["health_scaling"],
            low_priority=d["low_priority"],
            buildable=d["buildable"],
            always_unlocked=d["always_unlocked"],
        )
        for d in ITEMS
    ]
    return ContentCollection(objs, content_type=ContentType.ITEM)


def _build_liquids() -> ContentCollection[LiquidDef]:
    objs = [
        LiquidDef(
            name=d["name"],
            content_type=ContentType.LIQUID,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            color=d["color"],
            flammability=d["flammability"],
            temperature=d["temperature"],
            heat_capacity=d["heat_capacity"],
            viscosity=d["viscosity"],
            explosiveness=d["explosiveness"],
            boil_point=d["boil_point"],
            is_gas=d["is_gas"],
            coolant=d["coolant"],
            effect=d["effect"],
            always_unlocked=d["always_unlocked"],
        )
        for d in LIQUIDS
    ]
    return ContentCollection(objs, content_type=ContentType.LIQUID)


def _build_blocks() -> BlockCollection:
    objs = [
        BlockDef(
            name=d["name"],
            content_type=ContentType.BLOCK,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            block_class=d["block_class"],
            category=BlockCategory(d["category"]),
            size=d["size"],
            health=d["health"],
            solid=d["solid"],
            destructible=d["destructible"],
            build_visibility=d["build_visibility"],
            requirements=tuple(ItemStack(item=r[0], amount=r[1]) for r in d["requirements"]),
            has_items=d["has_items"],
            item_capacity=d["item_capacity"],
            has_liquids=d["has_liquids"],
            liquid_capacity=d["liquid_capacity"],
            has_power=d["has_power"],
            consumes_power=d["consumes_power"],
            outputs_power=d["outputs_power"],
            privileged=d["privileged"],
        )
        for d in BLOCKS
    ]
    return BlockCollection(objs)


def _build_units() -> UnitCollection:
    objs = [
        UnitDef(
            name=d["name"],
            content_type=ContentType.UNIT,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            unit_class=d["unit_class"],
            category=UnitCategory(d["category"]),
            flying=d["flying"],
            naval=d["naval"],
            hovering=d["hovering"],
            health=d["health"],
            armor=d["armor"],
            speed=d["speed"],
            hit_size=d["hit_size"],
            item_capacity=d["item_capacity"],
            mine_tier=d["mine_tier"],
            mine_speed=d["mine_speed"],
            build_speed=d["build_speed"],
            payload_capacity=d["payload_capacity"],
            can_boost=d["can_boost"],
            is_internal=d["is_internal"],
            weapons=tuple(d["weapons"]),
        )
        for d in UNITS
    ]
    return UnitCollection(objs)


def _build_status_effects() -> ContentCollection[StatusEffectDef]:
    objs = [
        StatusEffectDef(
            name=d["name"],
            content_type=ContentType.STATUS_EFFECT,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            color=d["color"],
            damage=d["damage"],
            damage_multiplier=d["damage_multiplier"],
            health_multiplier=d["health_multiplier"],
            speed_multiplier=d["speed_multiplier"],
            reload_multiplier=d["reload_multiplier"],
            build_speed_multiplier=d["build_speed_multiplier"],
            drag_multiplier=d["drag_multiplier"],
            permanent=d["permanent"],
            reactive=d["reactive"],
            disarm=d["disarm"],
            show=d["show"],
            opposites=tuple(d["opposites"]),
            affinities=tuple(d["affinities"]),
        )
        for d in STATUS_EFFECTS
    ]
    return ContentCollection(objs, content_type=ContentType.STATUS_EFFECT)


def _build_sectors() -> ContentCollection[SectorDef]:
    objs = [
        SectorDef(
            name=d["name"],
            content_type=ContentType.SECTOR,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            planet=d["planet"],
            sector_id=d["sector_id"],
            difficulty=d["difficulty"],
            capture_wave=d["capture_wave"],
            always_unlocked=d["always_unlocked"],
            is_last_sector=d["is_last_sector"],
            show_in_campaign=d["show_in_campaign"],
        )
        for d in SECTORS
    ]
    return ContentCollection(objs, content_type=ContentType.SECTOR)


def _build_planets() -> ContentCollection[PlanetDef]:
    objs = [
        PlanetDef(
            name=d["name"],
            content_type=ContentType.PLANET,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            parent=d["parent"],
            radius=d["radius"],
            accessible=d["accessible"],
            visible=d["visible"],
            default_core=d["default_core"],
            start_sector=d["start_sector"],
            always_unlocked=d["always_unlocked"],
        )
        for d in PLANETS
    ]
    return ContentCollection(objs, content_type=ContentType.PLANET)


def _build_weathers() -> ContentCollection[WeatherDef]:
    objs = [
        WeatherDef(
            name=d["name"],
            content_type=ContentType.WEATHER,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            weather_class=d["weather_class"],
            duration=d["duration"],
            status=d["status"],
        )
        for d in WEATHERS
    ]
    return ContentCollection(objs, content_type=ContentType.WEATHER)


def _build_teams() -> ContentCollection[TeamDef]:
    objs = [
        TeamDef(
            name=d["name"],
            content_type=ContentType.TEAM,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
            team_id=d["team_id"],
            color=d["color"],
            is_base_team=d["is_base_team"],
        )
        for d in TEAMS
    ]
    return ContentCollection(objs, content_type=ContentType.TEAM)


def _build_unit_commands() -> ContentCollection[UnitCommandDef]:
    objs = [
        UnitCommandDef(
            name=d["name"],
            content_type=ContentType.UNIT_COMMAND,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
        )
        for d in UNIT_COMMANDS
    ]
    return ContentCollection(objs, content_type=ContentType.UNIT_COMMAND)


def _build_unit_stances() -> ContentCollection[UnitStanceDef]:
    objs = [
        UnitStanceDef(
            name=d["name"],
            content_type=ContentType.UNIT_STANCE,
            localized_name=d["localized_name"],
            description=d["description"],
            mlog_token=d["mlog_token"],
            logic_id=d["logic_id"],
            hidden=d["hidden"],
            planets=tuple(d["planets"]),
        )
        for d in UNIT_STANCES
    ]
    return ContentCollection(objs, content_type=ContentType.UNIT_STANCE)


class ContentDatabase:
    """Central entry point for discovering and inspecting Mindustry content."""

    version: str = MINDUSTRY_VERSION

    def __init__(self) -> None:
        self.items: ContentCollection[ItemDef] = _build_items()
        self.liquids: ContentCollection[LiquidDef] = _build_liquids()
        self.blocks: BlockCollection = _build_blocks()
        self.units: UnitCollection = _build_units()
        self.status_effects: ContentCollection[StatusEffectDef] = _build_status_effects()
        self.sectors: ContentCollection[SectorDef] = _build_sectors()
        self.planets: ContentCollection[PlanetDef] = _build_planets()
        self.weathers: ContentCollection[WeatherDef] = _build_weathers()
        self.teams: ContentCollection[TeamDef] = _build_teams()
        self.unit_commands: ContentCollection[UnitCommandDef] = _build_unit_commands()
        self.unit_stances: ContentCollection[UnitStanceDef] = _build_unit_stances()

        self._collections: Dict[ContentType, ContentCollection[Any]] = {
            ContentType.ITEM: self.items,
            ContentType.LIQUID: self.liquids,
            ContentType.BLOCK: self.blocks,
            ContentType.UNIT: self.units,
            ContentType.STATUS_EFFECT: self.status_effects,
            ContentType.SECTOR: self.sectors,
            ContentType.PLANET: self.planets,
            ContentType.WEATHER: self.weathers,
            ContentType.TEAM: self.teams,
            ContentType.UNIT_COMMAND: self.unit_commands,
            ContentType.UNIT_STANCE: self.unit_stances,
        }

        # Ordered lookup for cross-category get() / by_token()
        # Note: items precede blocks so '@sand' resolves to the Item (matching GlobalVars.java)
        self._lookup_order: Tuple[ContentCollection[Any], ...] = (
            self.items,
            self.liquids,
            self.units,
            self.blocks,
            self.status_effects,
            self.sectors,
            self.planets,
            self.weathers,
            self.teams,
            self.unit_commands,
            self.unit_stances,
        )

    def collection(self, content_type: Union[ContentType, str]) -> ContentCollection[Any]:
        """Return the collection for a given ``ContentType``."""
        ct = content_type if isinstance(content_type, ContentType) else ContentType(content_type)
        return self._collections[ct]

    def get(
        self,
        name: str,
        content_type: Optional[Union[ContentType, str]] = None,
    ) -> Optional[ContentDef]:
        """Look up any content item by name, attribute name, or mlog token."""
        if content_type is not None:
            return self.collection(content_type).get(name)
        for col in self._lookup_order:
            found = col.get(name)
            if found is not None:
                return found
        return None

    def require(
        self,
        name: str,
        content_type: Optional[Union[ContentType, str]] = None,
    ) -> ContentDef:
        """Look up any content item or raise ``UnknownContentError``."""
        found = self.get(name, content_type=content_type)
        if found is None:
            raise UnknownContentError(f"Unknown Mindustry content: {name!r}")
        return found

    def by_token(self, token: str) -> Optional[ContentDef]:
        """Resolve an mlog token (e.g. '@copper', '@duo', '@status-burning') to its ContentDef."""
        for col in self._lookup_order:
            found = col.by_token(token)
            if found is not None:
                return found
        return None

    def by_logic_id(
        self,
        content_type: Union[ContentType, str],
        logic_id: int,
    ) -> Optional[ContentDef]:
        """Look up content by its Mindustry ``lookup`` instruction ID."""
        return self.collection(content_type).by_logic_id(logic_id)

    def search(
        self,
        query: str,
        content_type: Optional[Union[ContentType, str]] = None,
        *,
        include_hidden: bool = False,
    ) -> Tuple[ContentDef, ...]:
        """Search across one or all content collections."""
        if content_type is not None:
            return self.collection(content_type).search(query, include_hidden=include_hidden).all(
                include_hidden=include_hidden
            )
        results: List[ContentDef] = []
        for col in self._lookup_order:
            results.extend(col.search(query, include_hidden=include_hidden).all(include_hidden=include_hidden))
        return tuple(results)

    def all(self, *, include_hidden: bool = False) -> Tuple[ContentDef, ...]:
        """Return all content items across all categories."""
        results: List[ContentDef] = []
        for col in self._lookup_order:
            results.extend(col.all(include_hidden=include_hidden))
        return tuple(results)

    # ------------------------------------------------------------------
    # Relationship discovery
    # ------------------------------------------------------------------

    def blocks_using_item(self, item: Union[str, ItemDef]) -> Tuple[BlockDef, ...]:
        """Return all buildable blocks whose construction requirements include ``item``."""
        item_name = item.name if isinstance(item, ItemDef) else self.items.require(item).name
        return tuple(
            b
            for b in self.blocks
            if any(req.item == item_name for req in b.requirements)
        )

    def requirements_for(self, block: Union[str, BlockDef]) -> Tuple[Tuple[ItemDef, int], ...]:
        """Resolve a block's construction requirements into ``(ItemDef, amount)`` pairs."""
        blk = block if isinstance(block, BlockDef) else self.blocks.require(block)
        return tuple((self.items.require(req.item), req.amount) for req in blk.requirements)

    def status_for_liquid(self, liquid: Union[str, LiquidDef]) -> Optional[StatusEffectDef]:
        """Return the ``StatusEffectDef`` applied by a liquid, if any."""
        liq = liquid if isinstance(liquid, LiquidDef) else self.liquids.require(liquid)
        if liq.effect is None:
            return None
        return self.status_effects.get(liq.effect)

    def liquids_causing_status(self, status: Union[str, StatusEffectDef]) -> Tuple[LiquidDef, ...]:
        """Return all liquids that apply the given status effect."""
        st_name = status.name if isinstance(status, StatusEffectDef) else self.status_effects.require(status).name
        return tuple(liq for liq in self.liquids if liq.effect == st_name)

    def status_for_weather(self, weather: Union[str, WeatherDef]) -> Optional[StatusEffectDef]:
        """Return the ``StatusEffectDef`` applied by a weather type, if any."""
        w = weather if isinstance(weather, WeatherDef) else self.weathers.require(weather)
        if w.status is None:
            return None
        return self.status_effects.get(w.status)

    def status_opposites(self, status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]:
        """Return status effects that are opposites of ``status``."""
        st = status if isinstance(status, StatusEffectDef) else self.status_effects.require(status)
        return tuple(
            resolved
            for name in st.opposites
            if (resolved := self.status_effects.get(name)) is not None
        )

    def status_affinities(self, status: Union[str, StatusEffectDef]) -> Tuple[StatusEffectDef, ...]:
        """Return status effects that have an affinity with ``status``."""
        st = status if isinstance(status, StatusEffectDef) else self.status_effects.require(status)
        return tuple(
            resolved
            for name in st.affinities
            if (resolved := self.status_effects.get(name)) is not None
        )

    def sectors_on_planet(self, planet: Union[str, PlanetDef]) -> Tuple[SectorDef, ...]:
        """Return all campaign sector presets belonging to ``planet``."""
        p_name = planet.name if isinstance(planet, PlanetDef) else self.planets.require(planet).name
        return tuple(s for s in self.sectors if s.planet == p_name)

    def planet_of_sector(self, sector: Union[str, SectorDef]) -> Optional[PlanetDef]:
        """Return the ``PlanetDef`` that ``sector`` belongs to."""
        sec = sector if isinstance(sector, SectorDef) else self.sectors.require(sector)
        return self.planets.get(sec.planet)

    def tech_parent(self, item: Union[str, ContentDef]) -> Optional[ContentDef]:
        """Return the tech-tree parent content item, or None if root/not in tech tree."""
        name = item.name if isinstance(item, ContentDef) else item
        parent_name = TECH_PARENT.get(name)
        if parent_name is None:
            return None
        return self.get(parent_name)

    def tech_children(self, item: Union[str, ContentDef]) -> Tuple[ContentDef, ...]:
        """Return content items directly unlocked after ``item`` in the tech tree."""
        name = item.name if isinstance(item, ContentDef) else item
        child_names = TECH_CHILDREN.get(name, ())
        return tuple(
            resolved
            for c_name in child_names
            if (resolved := self.get(c_name)) is not None
        )


content = ContentDatabase()

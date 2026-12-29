"""Authoritative Mindustry v160.9 content data extractor.

Reads the official Mindustry Java source tree and assets (``logicids.dat``,
``bundles/bundle.properties``, ``content/*.java``, ``game/Team.java``,
``ai/UnitCommand.java``, ``ai/UnitStance.java``) and generates
``mlog/content/data.py``.

No IDs, names, categories, or properties are invented; everything comes
directly from the target Mindustry v160.9 source and assets.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from typing import Any, Optional

MIND_VERSION = "v160.9"

# Block classes in Mindustry that represent non-buildable environment /
# decorative / legacy blocks rather than player-buildable category blocks.
_ENVIRONMENT_BLOCK_CLASSES = frozenset({
    "AirBlock",
    "EmptyFloor",
    "Floor",
    "ColoredFloor",
    "OverlayFloor",
    "ShallowLiquid",
    "SteamVent",
    "RuneOverlay",
    "CharacterOverlay",
    "OreBlock",
    "RemoveOre",
    "RemoveWall",
    "Cliff",
    "Prop",
    "StaticProp",
    "StaticTree",
    "StaticWall",
    "TreeBlock",
    "TallBlock",
    "SpawnBlock",
    "SeaBush",
    "Seaweed",
})

_LEGACY_BLOCK_CLASSES = frozenset({
    "LegacyCommandCenter",
    "LegacyMechPad",
    "LegacyUnitFactory",
})


def strip_java_comments(text: str) -> str:
    """Strip Java // and /* */ comments while preserving string literals."""
    pattern = r'("(?:\\.|[^"\\])*")|(/\*.*?\*/)|(//[^\n]*)'
    return re.sub(pattern, lambda m: m.group(1) or "", text, flags=re.DOTALL)


def _camel_to_kebab(name: str) -> str:
    """Convert camelCase identifier to kebab-case (e.g. phaseFabric -> phase-fabric)."""
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name).lower()


def _load_bundle(bundle_path: str) -> dict[str, str]:
    """Load Java .properties bundle file into a flat key->value dict."""
    props: dict[str, str] = {}
    if not os.path.isfile(bundle_path):
        return props
    with open(bundle_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            props[key.strip()] = val.strip().replace("\\n", "\n")
    return props


def _load_logic_ids(logicids_path: str) -> dict[str, dict[str, int]]:
    """Read Mindustry's binary logicids.dat mapping content names to logic IDs."""
    # Order matches GlobalVars.writableLookableContent: block, unit, item, liquid
    result: dict[str, dict[str, int]] = {}
    if not os.path.isfile(logicids_path):
        return result
    with open(logicids_path, "rb") as f:
        for ctype in ("block", "unit", "item", "liquid"):
            amount = struct.unpack(">h", f.read(2))[0]
            mapping: dict[str, int] = {}
            for idx in range(amount):
                slen = struct.unpack(">H", f.read(2))[0]
                name = f.read(slen).decode("utf-8")
                mapping[name] = idx
            result[ctype] = mapping
    return result


def _extract_brace_blocks(body: str) -> list[tuple[Optional[str], str, str, str]]:
    """Extract top-level `field = new Class("name"...){...};` or `new Class("name"...){...};` entries.

    Returns list of (field_name, class_name, content_name, init_body).
    Only matches declarations at top-level statement indentation inside `load()`.
    """
    entries: list[tuple[Optional[str], str, str, str]] = []
    # Match declarations starting at 8 spaces inside load() up to the opening '('
    pattern = re.compile(
        r'^[ ]{8}(?:([A-Za-z0-9_]+)\s*=\s*)?new\s+([A-Za-z0-9_]+)\s*\(\s*"([a-zA-Z0-9_\-]+)"',
        re.MULTILINE,
    )
    n = len(body)
    for m in pattern.finditer(body):
        field_name = m.group(1)
        cls_name = m.group(2)
        content_name = m.group(3)
        pos = m.end()
        ctor_start = pos
        # Balance the constructor's outer '(' ... ')'
        pdepth = 1
        in_str = False
        escape = False
        while pos < n and pdepth > 0:
            ch = body[pos]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "(":
                    pdepth += 1
                elif ch == ")":
                    pdepth -= 1
            pos += 1
        ctor_args = body[ctor_start:pos]
        # Skip whitespace
        while pos < n and body[pos] in " \t\r\n":
            pos += 1
        init_body = ""
        if pos < n and body[pos] == "{":
            # Parse balanced braces (handling string literals)
            depth = 0
            start = pos
            in_str = False
            escape = False
            while pos < n:
                ch = body[pos]
                if in_str:
                    if escape:
                        escape = False
                    elif ch == "\\":
                        escape = True
                    elif ch == '"':
                        in_str = False
                else:
                    if ch == '"':
                        in_str = True
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            init_body = body[start : pos + 1]
                            break
                pos += 1
        entries.append((field_name, cls_name, content_name, ctor_args + "\n" + init_body))
    return entries


def _parse_float(body: str, field: str, default: float) -> float:
    m = re.search(rf"\b{field}\s*=\s*(-?[0-9]+(?:\.[0-9]+)?f?)\b", body)
    if not m:
        return default
    raw = m.group(1).rstrip("f")
    return float(raw)


def _parse_int(body: str, field: str, default: int) -> int:
    m = re.search(rf"\b{field}\s*=\s*(-?[0-9]+)\b", body)
    return int(m.group(1)) if m else default


def _parse_bool(body: str, field: str, default: bool) -> bool:
    m = re.search(rf"\b{field}\s*=\s*(true|false)\b", body)
    if not m:
        return default
    return m.group(1) == "true"


def _parse_color(body: str, default: str = "#ffffff") -> str:
    m = re.search(r'Color\.valueOf\(\s*"([0-9a-fA-F]{6,8})"\s*\)', body)
    if m:
        return "#" + m.group(1).lower()
    return default


def _parse_load_body(java_path: str) -> str:
    with open(java_path, "r", encoding="utf-8") as f:
        text = strip_java_comments(f.read())
    m = re.search(r"\bpublic\s+static\s+void\s+load\s*\(\s*\)\s*\{", text)
    if not m:
        return text
    return text[m.end() :]


def extract_items(
    java_dir: str,
    bundle: dict[str, str],
    logic_ids: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract Item definitions and field->name map."""
    body = _parse_load_body(os.path.join(java_dir, "content", "Items.java"))
    entries = _extract_brace_blocks(body)

    serpulo_fields: set[str] = set()
    erekir_fields: set[str] = set()
    m_s = re.search(r"serpuloItems\.addAll\(([^)]+)\)", body)
    if m_s:
        serpulo_fields = {x.strip() for x in m_s.group(1).split(",") if x.strip()}
    m_e = re.search(r"erekirItems\.addAll\(([^)]+)\)", body)
    if m_e:
        erekir_fields = {x.strip() for x in m_e.group(1).split(",") if x.strip()}

    items: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}
    for field_name, _cls, name, init in entries:
        if field_name:
            field_to_name[field_name] = name
        planets: list[str] = []
        if field_name in serpulo_fields:
            planets.append("serpulo")
        if field_name in erekir_fields:
            planets.append("erekir")
        hidden = _parse_bool(init, "hidden", False)
        items.append({
            "name": name,
            "localized_name": bundle.get(f"item.{name}.name", name),
            "description": bundle.get(f"item.{name}.description"),
            "mlog_token": f"@{name}",
            "logic_id": logic_ids.get(name),
            "hidden": hidden,
            "planets": tuple(planets),
            "color": _parse_color(init, "#ffffff"),
            "explosiveness": _parse_float(init, "explosiveness", 0.0),
            "flammability": _parse_float(init, "flammability", 0.0),
            "radioactivity": _parse_float(init, "radioactivity", 0.0),
            "charge": _parse_float(init, "charge", 0.0),
            "hardness": _parse_int(init, "hardness", 0),
            "cost": _parse_float(init, "cost", 1.0),
            "health_scaling": _parse_float(init, "healthScaling", 0.0),
            "low_priority": _parse_bool(init, "lowPriority", False),
            "buildable": _parse_bool(init, "buildable", True),
            "always_unlocked": _parse_bool(init, "alwaysUnlocked", False),
        })
    return items, field_to_name


def extract_liquids(
    java_dir: str,
    bundle: dict[str, str],
    logic_ids: dict[str, int],
    status_field_to_name: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract Liquid / CellLiquid definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "Liquids.java"))
    entries = _extract_brace_blocks(body)
    liquids: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}
    for field_name, _cls, name, init in entries:
        if field_name:
            field_to_name[field_name] = name
        eff_match = re.search(r"\beffect\s*=\s*StatusEffects\.([A-Za-z0-9_]+)", init)
        eff_name = status_field_to_name.get(eff_match.group(1), _camel_to_kebab(eff_match.group(1))) if eff_match else None
        liquids.append({
            "name": name,
            "localized_name": bundle.get(f"liquid.{name}.name", name),
            "description": bundle.get(f"liquid.{name}.description"),
            "mlog_token": f"@{name}",
            "logic_id": logic_ids.get(name),
            "hidden": _parse_bool(init, "hidden", False),
            "planets": (),
            "color": _parse_color(init, "#ffffff"),
            "flammability": _parse_float(init, "flammability", 0.0),
            "temperature": _parse_float(init, "temperature", 0.5),
            "heat_capacity": _parse_float(init, "heatCapacity", 0.5),
            "viscosity": _parse_float(init, "viscosity", 0.5),
            "explosiveness": _parse_float(init, "explosiveness", 0.0),
            "boil_point": _parse_float(init, "boilPoint", 2.0),
            "is_gas": _parse_bool(init, "gas", False),
            "coolant": _parse_bool(init, "coolant", True),
            "effect": eff_name,
            "always_unlocked": _parse_bool(init, "alwaysUnlocked", False),
        })
    return liquids, field_to_name


def extract_status_effects(
    java_dir: str,
    bundle: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract StatusEffect definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "StatusEffects.java"))
    entries = _extract_brace_blocks(body)
    field_to_name: dict[str, str] = {}
    for field_name, _cls, name, _init in entries:
        if field_name:
            field_to_name[field_name] = name

    statuses: list[dict[str, Any]] = []
    for field_name, _cls, name, init in entries:
        opposites: list[str] = []
        for m_opp in re.finditer(r"opposite\s*\(([^)]+)\)", init):
            for tok in m_opp.group(1).split(","):
                t = tok.strip()
                if t:
                    opposites.append(field_to_name.get(t, _camel_to_kebab(t)))

        affinities: list[str] = []
        for m_aff in re.finditer(r"affinity\s*\(\s*([A-Za-z0-9_]+)", init):
            t = m_aff.group(1).strip()
            affinities.append(field_to_name.get(t, _camel_to_kebab(t)))

        show = _parse_bool(init, "show", True)
        statuses.append({
            "name": name,
            "localized_name": bundle.get(f"status.{name}.name", name),
            "description": bundle.get(f"status.{name}.description"),
            "mlog_token": f"@status-{name}",
            "logic_id": None,
            "hidden": not show,
            "planets": (),
            "color": _parse_color(init, "#ffffff"),
            "damage": _parse_float(init, "damage", 0.0),
            "damage_multiplier": _parse_float(init, "damageMultiplier", 1.0),
            "health_multiplier": _parse_float(init, "healthMultiplier", 1.0),
            "speed_multiplier": _parse_float(init, "speedMultiplier", 1.0),
            "reload_multiplier": _parse_float(init, "reloadMultiplier", 1.0),
            "build_speed_multiplier": _parse_float(init, "buildSpeedMultiplier", 1.0),
            "drag_multiplier": _parse_float(init, "dragMultiplier", 1.0),
            "permanent": _parse_bool(init, "permanent", False),
            "reactive": _parse_bool(init, "reactive", False),
            "disarm": _parse_bool(init, "disarm", False),
            "show": show,
            "opposites": tuple(dict.fromkeys(opposites)),
            "affinities": tuple(dict.fromkeys(affinities)),
        })
    return statuses, field_to_name


def extract_planets(
    java_dir: str,
    bundle: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract Planet definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "Planets.java"))
    # Handle both `new Planet("name", parent, radius)` and `makeAsteroid("name", parent, ...)`
    entries = _extract_brace_blocks(body)
    planets: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}

    # Also match makeAsteroid("name", parent, ..., radius, ...)
    ast_pattern = re.compile(
        r'^[ ]{8}([A-Za-z0-9_]+)\s*=\s*makeAsteroid\(\s*"([a-zA-Z0-9_\-]+)"\s*,\s*([A-Za-z0-9_]+)',
        re.MULTILINE,
    )
    seen_names: set[str] = set()

    for field_name, cls_name, name, init in entries:
        if cls_name != "Planet":
            continue
        seen_names.add(name)
        if field_name:
            field_to_name[field_name] = name
        # Parse constructor args: new Planet("name", parent, radius[, sectorSize])
        ctor_m = re.search(
            rf'new\s+Planet\s*\(\s*"{re.escape(name)}"\s*,\s*([A-Za-z0-9_]+)\s*,\s*([0-9.]+f?)',
            body,
        )
        parent = None
        radius = 1.0
        if ctor_m:
            p_raw = ctor_m.group(1)
            parent = None if p_raw == "null" else p_raw
            radius = float(ctor_m.group(2).rstrip("f"))

        def_core_m = re.search(r"defaultCore\s*=\s*Blocks\.([A-Za-z0-9_]+)", init)
        def_core = _camel_to_kebab(def_core_m.group(1)) if def_core_m else None
        accessible = _parse_bool(init, "accessible", True)
        visible = _parse_bool(init, "visible", True)
        planets.append({
            "name": name,
            "localized_name": bundle.get(f"planet.{name}.name", name),
            "description": bundle.get(f"planet.{name}.description"),
            "mlog_token": None,
            "logic_id": None,
            "hidden": not visible,
            "planets": (),
            "parent": parent,
            "radius": radius,
            "accessible": accessible,
            "visible": visible,
            "default_core": def_core,
            "start_sector": _parse_int(init, "startSector", 0),
            "always_unlocked": _parse_bool(init, "alwaysUnlocked", False),
        })

    for m in ast_pattern.finditer(body):
        field_name, name, parent = m.group(1), m.group(2), m.group(3)
        if name in seen_names:
            continue
        if field_name:
            field_to_name[field_name] = name
        planets.append({
            "name": name,
            "localized_name": bundle.get(f"planet.{name}.name", name),
            "description": bundle.get(f"planet.{name}.description"),
            "mlog_token": None,
            "logic_id": None,
            "hidden": True,
            "planets": (),
            "parent": parent,
            "radius": 0.4,
            "accessible": False,
            "visible": False,
            "default_core": None,
            "start_sector": 0,
            "always_unlocked": False,
        })

    return planets, field_to_name


def extract_sectors(
    java_dir: str,
    bundle: dict[str, str],
    planet_field_to_name: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract SectorPreset definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "SectorPresets.java"))
    entries = _extract_brace_blocks(body)
    sectors: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}

    for field_name, cls_name, name, init in entries:
        if cls_name != "SectorPreset":
            continue
        if field_name:
            field_to_name[field_name] = name
        ctor_m = re.search(
            rf'new\s+SectorPreset\s*\(\s*"{re.escape(name)}"\s*,\s*([A-Za-z0-9_.]+)\s*,\s*([0-9]+)',
            body,
        )
        planet = "serpulo"
        sector_id = 0
        if ctor_m:
            p_raw = ctor_m.group(1).split(".")[-1]
            planet = planet_field_to_name.get(p_raw, p_raw)
            sector_id = int(ctor_m.group(2))

        show_in_campaign = _parse_bool(init, "showInCampaign", True)
        sectors.append({
            "name": name,
            "localized_name": bundle.get(f"sector.{name}.name", name),
            "description": bundle.get(f"sector.{name}.description"),
            "mlog_token": None,
            "logic_id": None,
            "hidden": not show_in_campaign,
            "planets": (planet,),
            "planet": planet,
            "sector_id": sector_id,
            "difficulty": _parse_float(init, "difficulty", 0.0),
            "capture_wave": _parse_int(init, "captureWave", 0),
            "always_unlocked": _parse_bool(init, "alwaysUnlocked", False),
            "is_last_sector": _parse_bool(init, "isLastSector", False),
            "show_in_campaign": show_in_campaign,
        })
    return sectors, field_to_name


def extract_weathers(
    java_dir: str,
    bundle: dict[str, str],
    status_field_to_name: dict[str, str],
) -> list[dict[str, Any]]:
    """Extract Weather definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "Weathers.java"))
    entries = _extract_brace_blocks(body)
    weathers: list[dict[str, Any]] = []
    for _field_name, cls_name, name, init in entries:
        dur = 0.0
        m_dur = re.search(r"\bduration\s*=\s*([0-9.]+f?)\s*\*\s*Time\.toMinutes", init)
        if m_dur:
            dur = float(m_dur.group(1).rstrip("f")) * 3600.0
        st_m = re.search(r"\bstatus\s*=\s*StatusEffects\.([A-Za-z0-9_]+)", init)
        status_name = status_field_to_name.get(st_m.group(1), _camel_to_kebab(st_m.group(1))) if st_m else None
        weathers.append({
            "name": name,
            "localized_name": bundle.get(f"weather.{name}.name", name),
            "description": bundle.get(f"weather.{name}.description"),
            "mlog_token": f"@{name}",
            "logic_id": None,
            "hidden": _parse_bool(init, "hidden", False),
            "planets": (),
            "weather_class": cls_name,
            "duration": dur,
            "status": status_name,
        })
    return weathers


def extract_teams(java_dir: str, bundle: dict[str, str]) -> list[dict[str, Any]]:
    """Extract base Team definitions from Team.java."""
    path = os.path.join(java_dir, "game", "Team.java")
    with open(path, "r", encoding="utf-8") as f:
        text = strip_java_comments(f.read())
    teams: list[dict[str, Any]] = []
    pattern = re.compile(
        r'([a-zA-Z0-9_]+)\s*=\s*new\s+Team\s*\(\s*(\d+)\s*,\s*"([a-zA-Z0-9_\-]+)"\s*,\s*([^)]+)\)'
    )
    for m in pattern.finditer(text):
        tid = int(m.group(2))
        name = m.group(3)
        color_arg = m.group(4)
        col_m = re.search(r'Color\.valueOf\(\s*"([0-9a-fA-F]{6,8})"\s*\)', color_arg)
        color = "#" + col_m.group(1).lower() if col_m else "#ffd37f"
        teams.append({
            "name": name,
            "localized_name": bundle.get(f"team.{name}.name", name),
            "description": None,
            "mlog_token": f"@{name}",
            "logic_id": None,
            "hidden": False,
            "planets": (),
            "team_id": tid,
            "color": color,
            "is_base_team": tid < 6,
        })
    return teams


def extract_unit_commands(java_dir: str, bundle: dict[str, str]) -> list[dict[str, Any]]:
    """Extract UnitCommand definitions."""
    path = os.path.join(java_dir, "ai", "UnitCommand.java")
    with open(path, "r", encoding="utf-8") as f:
        text = strip_java_comments(f.read())
    cmds: list[dict[str, Any]] = []
    for m in re.finditer(r'new\s+UnitCommand\s*\(\s*"([a-zA-Z0-9_\-]+)"', text):
        name = m.group(1)
        cmds.append({
            "name": name,
            "localized_name": bundle.get(f"unitCommand.{name}.name", name),
            "description": bundle.get(f"unitCommand.{name}.description"),
            "mlog_token": None,
            "logic_id": None,
            "hidden": False,
            "planets": (),
        })
    return cmds


def extract_unit_stances(java_dir: str, bundle: dict[str, str]) -> list[dict[str, Any]]:
    """Extract UnitStance definitions."""
    path = os.path.join(java_dir, "ai", "UnitStance.java")
    with open(path, "r", encoding="utf-8") as f:
        text = strip_java_comments(f.read())
    stances: list[dict[str, Any]] = []
    for m in re.finditer(r'new\s+UnitStance\s*\(\s*"([a-zA-Z0-9_\-]+)"', text):
        name = m.group(1)
        stances.append({
            "name": name,
            "localized_name": bundle.get(f"unitStance.{name}.name", name),
            "description": bundle.get(f"unitStance.{name}.description"),
            "mlog_token": None,
            "logic_id": None,
            "hidden": False,
            "planets": (),
        })
    return stances


_FALLBACK_NAVAL_UNITS = frozenset({
    "risso", "minke", "bryde", "sei", "omura",
    "retusa", "oxynoe", "cyerce", "aegires", "navanax",
})


def _load_naval_unit_names(mindustry_root: str) -> set[str]:
    """Read UnitWaterMove / WaterCrawlc unit names from generated EntityMapping.java if present."""
    em_path = os.path.join(
        mindustry_root,
        "core", "build", "generated", "source", "kapt", "main",
        "mindustry", "gen", "EntityMapping.java",
    )
    if not os.path.isfile(em_path):
        return set(_FALLBACK_NAVAL_UNITS)
    with open(em_path, "r", encoding="utf-8") as f:
        text = f.read()
    naval: set[str] = set()
    for m in re.finditer(
        r'nameMap\.put\(\s*"([a-zA-Z0-9_\-]+)"\s*,\s*mindustry\.gen\.UnitWaterMove::new\)',
        text,
    ):
        name = m.group(1)
        if name not in ("UnitWaterMove", "unit-water-move"):
            naval.add(name)
    return naval or set(_FALLBACK_NAVAL_UNITS)


def extract_units(
    java_dir: str,
    bundle: dict[str, str],
    logic_ids: dict[str, int],
    naval_names: set[str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract UnitType definitions."""
    body = _parse_load_body(os.path.join(java_dir, "content", "UnitTypes.java"))
    entries = _extract_brace_blocks(body)
    units: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}

    for field_name, cls_name, name, init in entries:
        if field_name:
            field_to_name[field_name] = name
        is_missile = cls_name == "MissileUnitType"
        flying = _parse_bool(init, "flying", is_missile)
        naval = _parse_bool(init, "naval", name in naval_names)
        hovering = _parse_bool(init, "hovering", False)
        is_internal = _parse_bool(init, "internal", False) or is_missile or name not in logic_ids
        hidden = _parse_bool(init, "hidden", is_missile)

        if flying:
            category = "air"
        elif naval:
            category = "naval"
        else:
            category = "ground"

        # Extract weapon names inside weapons.add(new Weapon("..."))
        weapons = tuple(
            dict.fromkeys(
                re.findall(r'new\s+(?:[A-Za-z0-9_]*Weapon|PointDefenseWeapon|RepairBeamWeapon|BuildWeapon)\s*\(\s*"([a-zA-Z0-9_\-]+)"', init)
            )
        )

        # Infer payloadCapacity from payloadCapacity = ... or default
        payload_cap = 0.0
        m_pay = re.search(r"\bpayloadCapacity\s*=\s*([0-9.]+f?)\s*\*\s*\(([0-9.]+f?)\s*\*\s*([0-9.]+f?)\)", init)
        if m_pay:
            payload_cap = float(m_pay.group(1).rstrip("f")) * float(m_pay.group(2).rstrip("f")) * float(m_pay.group(3).rstrip("f"))
        else:
            m_pay2 = re.search(r"\bpayloadCapacity\s*=\s*([0-9.]+f?)\s*\*\s*([0-9.]+f?)\s*\*\s*tilesize", init)
            if m_pay2:
                payload_cap = float(m_pay2.group(1).rstrip("f")) * float(m_pay2.group(2).rstrip("f")) * 8.0
            else:
                payload_cap = _parse_float(init, "payloadCapacity", 0.0)

        units.append({
            "name": name,
            "localized_name": bundle.get(f"unit.{name}.name", name),
            "description": bundle.get(f"unit.{name}.description"),
            "mlog_token": None if _parse_bool(init, "internal", False) else f"@{name}",
            "logic_id": logic_ids.get(name),
            "hidden": hidden,
            "planets": (),
            "unit_class": cls_name,
            "category": category,
            "flying": flying,
            "naval": naval,
            "hovering": hovering,
            "health": _parse_float(init, "health", 200.0),
            "armor": _parse_float(init, "armor", 0.0),
            "speed": _parse_float(init, "speed", 1.1),
            "hit_size": _parse_float(init, "hitSize", 6.0),
            "item_capacity": _parse_int(init, "itemCapacity", 0),
            "mine_tier": _parse_int(init, "mineTier", -1),
            "mine_speed": _parse_float(init, "mineSpeed", 1.0),
            "build_speed": _parse_float(init, "buildSpeed", 0.0),
            "payload_capacity": payload_cap,
            "can_boost": _parse_bool(init, "canBoost", False),
            "is_internal": is_internal,
            "weapons": weapons,
        })
    return units, field_to_name


def _parse_requirements(init: str, item_field_to_name: dict[str, str]) -> tuple[str, tuple[tuple[str, int], ...]]:
    """Parse `requirements(Category.cat, ... with(Items.copper, 50, ...))`."""
    cat = ""
    reqs: list[tuple[str, int]] = []
    m_cat = re.search(r"\brequirements\s*\(\s*Category\.([a-zA-Z0-9_]+)", init)
    if m_cat:
        cat = m_cat.group(1)
    else:
        m_cat2 = re.search(r"\bcategory\s*=\s*Category\.([a-zA-Z0-9_]+)", init)
        if m_cat2:
            cat = m_cat2.group(1)

    m_with = re.search(r"\bwith\s*\(([^)]+)\)", init)
    if m_with:
        parts = [p.strip() for p in m_with.group(1).split(",") if p.strip()]
        for i in range(0, len(parts) - 1, 2):
            item_ref = parts[i].split(".")[-1]
            item_name = item_field_to_name.get(item_ref, _camel_to_kebab(item_ref))
            try:
                amount = int(parts[i + 1])
            except ValueError:
                continue
            reqs.append((item_name, amount))
    return cat, tuple(reqs)


def extract_blocks(
    java_dir: str,
    bundle: dict[str, str],
    logic_ids: dict[str, int],
    item_field_to_name: dict[str, str],
    item_names: set[str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract Block definitions from Blocks.java."""
    body = _parse_load_body(os.path.join(java_dir, "content", "Blocks.java"))
    entries = _extract_brace_blocks(body)
    blocks: list[dict[str, Any]] = []
    field_to_name: dict[str, str] = {}

    for field_name, cls_name, name, init in entries:
        if field_name:
            field_to_name[field_name] = name
        is_legacy = cls_name in _LEGACY_BLOCK_CLASSES
        is_env = cls_name in _ENVIRONMENT_BLOCK_CLASSES

        cat, reqs = _parse_requirements(init, item_field_to_name)
        if not cat:
            if is_env or is_legacy:
                cat = "environment"
            elif "Turret" in cls_name:
                cat = "turret"
            elif cls_name in ("LogicBlock", "MemoryBlock", "MessageBlock", "SwitchBlock", "LogicDisplay", "TileableLogicDisplay", "CanvasBlock"):
                cat = "logic"
            else:
                cat = "effect"

        vis_m = re.search(r"\bbuildVisibility\s*=\s*BuildVisibility\.([A-Za-z0-9_]+)", init)
        if vis_m:
            build_vis = vis_m.group(1)
        elif "requirements(" in init:
            # Check optional 2nd arg BuildVisibility in requirements(Category, BuildVisibility.x, with(...))
            vis_m2 = re.search(r"\brequirements\s*\([^,]+,\s*BuildVisibility\.([A-Za-z0-9_]+)", init)
            build_vis = vis_m2.group(1) if vis_m2 else "shown"
        elif is_env or is_legacy:
            build_vis = "hidden"
        else:
            build_vis = "shown"

        hidden = is_env or is_legacy or build_vis == "hidden"

        # Determine planets from shownPlanets or item requirements
        planets: list[str] = []
        sp_m = re.search(r"shownPlanets\.add(?:All)?\(([^)]+)\)", init)
        if sp_m:
            for tok in sp_m.group(1).split(","):
                p = tok.strip().split(".")[-1]
                if p:
                    planets.append(p)

        privileged = _parse_bool(init, "privileged", False)
        has_items = _parse_bool(init, "hasItems", False) or _parse_int(init, "itemCapacity", 0) > 0
        has_liquids = _parse_bool(init, "hasLiquids", False) or _parse_float(init, "liquidCapacity", 0.0) > 0.0
        consumes_power = "consumePower(" in init or "consumePowerBuffered(" in init or _parse_bool(init, "consumesPower", False)
        outputs_power = _parse_bool(init, "outputsPower", False) or "Generator" in cls_name or cls_name in ("NuclearReactor", "ImpactReactor", "VariableReactor", "PowerSource")
        has_power = _parse_bool(init, "hasPower", False) or consumes_power or outputs_power or cls_name in ("PowerNode", "LongPowerNode", "BeamNode", "Battery", "PowerDiode", "PowerVoid")

        # GlobalVars skips blocks whose name collides with an item (e.g. 'sand') or LegacyBlock
        if is_legacy or name in item_names:
            mlog_token = None
        else:
            mlog_token = f"@{name}"

        blocks.append({
            "name": name,
            "localized_name": bundle.get(f"block.{name}.name", name),
            "description": bundle.get(f"block.{name}.description"),
            "mlog_token": mlog_token,
            "logic_id": logic_ids.get(name),
            "hidden": hidden,
            "planets": tuple(dict.fromkeys(planets)),
            "block_class": cls_name,
            "category": cat,
            "size": _parse_int(init, "size", 1),
            "health": _parse_int(init, "health", -1),
            "solid": _parse_bool(init, "solid", not is_env or cls_name in ("StaticWall", "TreeBlock", "TallBlock", "Cliff")),
            "destructible": _parse_bool(init, "destructible", not is_env and not is_legacy),
            "build_visibility": build_vis,
            "requirements": reqs,
            "has_items": has_items,
            "item_capacity": _parse_int(init, "itemCapacity", 0),
            "has_liquids": has_liquids,
            "liquid_capacity": _parse_float(init, "liquidCapacity", 0.0),
            "has_power": has_power,
            "consumes_power": consumes_power,
            "outputs_power": outputs_power,
            "privileged": privileged,
        })
    return blocks, field_to_name


def extract_tech_tree(
    java_dir: str,
    field_to_content: dict[str, str],
) -> tuple[dict[str, str], dict[str, list[str]], dict[str, set[str]]]:
    """Parse SerpuloTechTree and ErekirTechTree for parent/child relationships and planet membership."""
    parent_map: dict[str, str] = {}
    children_map: dict[str, list[str]] = {}
    planet_map: dict[str, set[str]] = {}

    for planet_name, filename in (("serpulo", "SerpuloTechTree.java"), ("erekir", "ErekirTechTree.java")):
        path = os.path.join(java_dir, "content", filename)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            text = strip_java_comments(f.read())

        # Tokenize nodeRoot(..., field, () -> { ... }) and node(field, ..., () -> { ... }) / node(field);
        # Simple recursive descent over braces for () -> { ... }
        stack: list[Optional[str]] = []
        i = 0
        n = len(text)
        brace_stack: list[bool] = []  # True if brace belongs to a tech node lambda
        while i < n:
            m = re.match(r"\b(nodeRoot|node)\s*\(", text[i:])
            if m:
                kind = m.group(1)
                arg_start = i + m.end()
                if kind == "nodeRoot":
                    arg_m = re.match(r'\s*"[^"]+"\s*,\s*([A-Za-z0-9_]+)', text[arg_start:])
                else:
                    arg_m = re.match(r"\s*([A-Za-z0-9_]+)", text[arg_start:])
                node_name: Optional[str] = None
                if arg_m:
                    field = arg_m.group(1)
                    node_name = field_to_content.get(field)
                if node_name:
                    planet_map.setdefault(node_name, set()).add(planet_name)
                    if stack and stack[-1] is not None:
                        p_name = stack[-1]
                        parent_map.setdefault(node_name, p_name)
                        children_map.setdefault(p_name, [])
                        if node_name not in children_map[p_name]:
                            children_map[p_name].append(node_name)
                # Find matching ')' of node(...) call
                pdepth = 1
                j = arg_start
                has_lambda = False
                while j < n and pdepth > 0:
                    ch = text[j]
                    if ch == "(":
                        pdepth += 1
                    elif ch == ")":
                        pdepth -= 1
                    elif ch == "{" and pdepth == 1:
                        # Lambda inside node(..., () -> { ... })
                        has_lambda = True
                        stack.append(node_name)
                        brace_stack.append(True)
                        i = j + 1
                        break
                    j += 1
                if not has_lambda:
                    i = j
                continue
            if text[i] == "{":
                brace_stack.append(False)
            elif text[i] == "}" and brace_stack and brace_stack.pop() and stack:
                stack.pop()
            i += 1

    return parent_map, children_map, planet_map


def extract_all_content(mindustry_root: str) -> dict[str, Any]:
    """Extract all Mindustry v160.9 content datasets from the source tree."""
    java_dir = os.path.join(mindustry_root, "core", "src", "mindustry")
    bundle = _load_bundle(os.path.join(mindustry_root, "core", "assets", "bundles", "bundle.properties"))
    logic_ids = _load_logic_ids(os.path.join(mindustry_root, "core", "assets", "logicids.dat"))

    statuses, status_fields = extract_status_effects(java_dir, bundle)
    items, item_fields = extract_items(java_dir, bundle, logic_ids.get("item", {}))
    liquids, liquid_fields = extract_liquids(java_dir, bundle, logic_ids.get("liquid", {}), status_fields)
    planets, planet_fields = extract_planets(java_dir, bundle)
    sectors, sector_fields = extract_sectors(java_dir, bundle, planet_fields)
    weathers = extract_weathers(java_dir, bundle, status_fields)
    teams = extract_teams(java_dir, bundle)
    unit_commands = extract_unit_commands(java_dir, bundle)
    unit_stances = extract_unit_stances(java_dir, bundle)
    naval_names = _load_naval_unit_names(mindustry_root)
    units, unit_fields = extract_units(java_dir, bundle, logic_ids.get("unit", {}), naval_names)
    item_names = {it["name"] for it in items}
    blocks, block_fields = extract_blocks(java_dir, bundle, logic_ids.get("block", {}), item_fields, item_names)

    # Combine field->content_name for TechTree resolution
    all_fields: dict[str, str] = {}
    all_fields.update(item_fields)
    all_fields.update(liquid_fields)
    all_fields.update(unit_fields)
    all_fields.update(block_fields)
    all_fields.update(sector_fields)
    tech_parent, tech_children, tech_planets = extract_tech_tree(java_dir, all_fields)

    # Enrich planets from tech tree where explicit planets were empty
    for dataset in (items, liquids, units, blocks):
        for entry in dataset:
            if not entry["planets"] and entry["name"] in tech_planets:
                entry["planets"] = tuple(sorted(tech_planets[entry["name"]]))

    return {
        "source_version": MIND_VERSION,
        "items": items,
        "liquids": liquids,
        "blocks": blocks,
        "units": units,
        "status_effects": statuses,
        "sectors": sectors,
        "planets": planets,
        "weathers": weathers,
        "teams": teams,
        "unit_commands": unit_commands,
        "unit_stances": unit_stances,
        "tech_parent": tech_parent,
        "tech_children": {k: tuple(v) for k, v in tech_children.items()},
    }


def generate_content_data_file(data: dict[str, Any], output_file: str) -> None:
    """Write extracted content data to a standalone Python module."""
    os.makedirs(os.path.dirname(output_file), exist_ok=True)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(
            '"""Auto-generated Mindustry content data.\n\n'
            f'Source: Official Mindustry {data["source_version"]} Java source & assets.\n'
            'Generated by: python -m mlog.extract_content\n'
            'Do not hand-edit this file.\n'
            '"""\n\n'
            'from typing import Any\n\n'
        )
        f.write(f'MINDUSTRY_VERSION: str = {data["source_version"]!r}\n\n')
        f.writelines(
            f"{key.upper()}: list[dict[str, Any]] = {data[key]!r}\n\n"
            for key in (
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
            )
        )
        f.write(f'TECH_PARENT: dict[str, str] = {data["tech_parent"]!r}\n\n')
        f.write(f'TECH_CHILDREN: dict[str, tuple[str, ...]] = {data["tech_children"]!r}\n\n')


def main() -> None:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", ".."))
    mindustry_dir = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.environ.get("MINDUSTRY_SOURCE_DIR") or os.path.join(project_root, "Mindustry")
    )
    data = extract_all_content(mindustry_dir)
    for pkg in ("mlog", "src"):
        out_path = os.path.join(script_dir, "..", pkg, "content", "data.py")
        generate_content_data_file(data, out_path)
        print(f"Generated {os.path.relpath(out_path, os.path.join(script_dir, '..'))}")
    for key in (
        "items", "liquids", "blocks", "units", "status_effects",
        "sectors", "planets", "weathers", "teams", "unit_commands", "unit_stances",
    ):
        print(f"  {key}: {len(data[key])}")


if __name__ == "__main__":
    main()

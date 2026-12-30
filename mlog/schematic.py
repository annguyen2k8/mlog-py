"""Pure-Python Mindustry ``.msch`` binary and Base64 schematic encoder/decoder.

Implements the Mindustry v8 (``v160.9``) schematic binary format and
``LogicBlock`` compressed configuration format using Python's standard library
only (``zlib``, ``struct``, ``base64``, ``json``).
"""

from __future__ import annotations

import base64
import json
import re
import struct
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .content import blocks as _blocks_db
from .validator import (
    _LINK_OPERAND_INDICES,
    MAX_LINK_NAME_UTF8_BYTES,
    ValidationError,
    tokenize_mlog_line,
)

MSCH_MAGIC: bytes = b"msch"
MSCH_VERSION: int = 1
LOGIC_CONFIG_VERSION: int = 1
MAX_SCHEMATIC_SIZE: int = 128
MAX_PALETTE_BLOCKS: int = 127

# TypeIO ObjectType tags (mindustry.io.TypeIO)
_TYPEIO_NULL = 0
_TYPEIO_INT = 1
_TYPEIO_LONG = 2
_TYPEIO_FLOAT = 3
_TYPEIO_STRING = 4
_TYPEIO_CONTENT = 5
_TYPEIO_INT_SEQ = 6
_TYPEIO_POINT2 = 7
_TYPEIO_POINT2_ARRAY = 8
_TYPEIO_TECH_NODE = 9
_TYPEIO_BOOL = 10
_TYPEIO_DOUBLE = 11
_TYPEIO_BUILDING = 12
_TYPEIO_LACCESS = 13
_TYPEIO_BYTE_ARRAY = 14
_TYPEIO_BOOL_ARRAY = 16
_TYPEIO_UNIT = 17
_TYPEIO_VEC2_ARRAY = 18
_TYPEIO_VEC2 = 19
_TYPEIO_TEAM = 20
_TYPEIO_INT_ARRAY = 21
_TYPEIO_OBJECT_ARRAY = 22
_TYPEIO_UNIT_COMMAND = 23

PROCESSOR_BLOCK_ALIASES: dict[str, str] = {
    "micro": "micro-processor",
    "micro-processor": "micro-processor",
    "logic": "logic-processor",
    "logic-processor": "logic-processor",
    "hyper": "hyper-processor",
    "hyper-processor": "hyper-processor",
    "world": "world-processor",
    "world-processor": "world-processor",
}

# Preferred block mapping for common Mindustry Logic link name prefixes
# (matches mindustry.world.blocks.logic.LogicBlock.getLinkName).
_PREFERRED_LINK_PREFIX_TO_BLOCK: dict[str, str] = {
    "cell": "memory-cell",
    "bank": "memory-bank",
    "message": "message",
    "display": "logic-display",
    "largedisplay": "large-logic-display",
    "large_display": "large-logic-display",
    "switch": "switch",
    "container": "container",
    "vault": "vault",
    "duo": "duo",
    "turret": "duo",
    "conveyor": "conveyor",
    "sorter": "sorter",
    "unloader": "unloader",
    "projector": "mend-projector",
    "processor": "micro-processor",
    "reactor": "thorium-reactor",
    "battery": "battery",
    "node": "power-node",
    "distributor": "distributor",
    "router": "router",
}

# Opcodes and argument indices (0-based into args after opcode) that write a variable.
_DEST_ARG_INDICES: dict[str, tuple[int, ...]] = {
    "set": (0,),
    "op": (1,),
    "read": (0,),
    "getlink": (0,),
    "radar": (6,),
    "uradar": (6,),
    "sensor": (0,),
    "lookup": (1,),
    "packcolor": (0,),
    "unpackcolor": (0, 1, 2, 3),
    "select": (0,),
    "ulocate": (4, 5, 6, 7),
    "getblock": (1,),
    "getflag": (0,),
    "fetch": (1,),
    "weathersense": (0,),
    "query": (6,),
}

_LINK_TOKEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*?)(\d+)$")


class SchematicError(ValueError):
    """Raised when encoding, decoding, or laying out a Mindustry schematic fails."""


def normalize_processor_block(processor: str) -> str:
    """Resolve a processor shorthand or full block name to its canonical Mindustry name."""
    key = processor.strip().lower()
    resolved = PROCESSOR_BLOCK_ALIASES.get(key)
    if resolved is None:
        valid = ", ".join(sorted(PROCESSOR_BLOCK_ALIASES.keys()))
        raise SchematicError(
            f"Unsupported processor block {processor!r}; expected one of: {valid}"
        )
    return resolved


def get_block_size(block_name: str) -> int:
    """Return the integer tile footprint size of *block_name* from SSOT content metadata."""
    bdef = _blocks_db.get(block_name)
    if bdef is not None and getattr(bdef, "size", None):
        return max(1, int(bdef.size))
    return 1


def block_link_prefix(block_name: str) -> str:
    """Compute Mindustry's ``LogicBlock.getLinkName(block)`` prefix for *block_name*."""
    name = block_name
    if "-" in name:
        parts = name.split("-")
        if len(parts) >= 2 and (parts[-1] == "large" or parts[-1].isdigit()):
            name = parts[-2]
        else:
            name = parts[-1]
    return name


def _resolve_block_for_link_name(
    link_name: str,
    overrides: Mapping[str, str] | None = None,
) -> str | None:
    if overrides and link_name in overrides:
        return overrides[link_name]

    m = _LINK_TOKEN_RE.match(link_name)
    if not m:
        return None
    prefix = m.group(1).lower()
    if prefix in _PREFERRED_LINK_PREFIX_TO_BLOCK:
        return _PREFERRED_LINK_PREFIX_TO_BLOCK[prefix]

    # Exact block name match (e.g. "scatter1" -> "scatter")
    if _blocks_db.get(prefix) is not None:
        return prefix

    # Fallback: search SSOT blocks whose LogicBlock.getLinkName matches prefix
    for bdef in _blocks_db.all():
        if block_link_prefix(bdef.name) == prefix:
            return bdef.name
    return None


def _is_candidate_link_token(token: str) -> bool:
    if (
        not token
        or token.startswith(("@", '"'))
        or token in ("null", "true", "false")
    ):
        return False
    return not token.lstrip("-").replace(".", "", 1).isdigit()


def infer_linked_blocks(
    mlog_code: str,
    *,
    overrides: Mapping[str, str] | None = None,
) -> list[tuple[str, str]]:
    """Infer ``(link_name, block_name)`` pairs referenced by a compiled MLog program.

    Excludes variables assigned within the program (such as dynamic ``getlink``
    variables) and built-in ``@`` tokens.
    """
    assigned_vars: set[str] = set()
    link_candidates: list[str] = []
    seen_candidates: set[str] = set()

    for raw_line in mlog_code.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            tokens = tokenize_mlog_line(stripped)
        except ValidationError:
            continue
        if not tokens:
            continue
        opcode = tokens[0]
        args = tokens[1:]

        for d_idx in _DEST_ARG_INDICES.get(opcode, ()):
            if d_idx < len(args):
                assigned_vars.add(args[d_idx])

        link_idx = _LINK_OPERAND_INDICES.get(opcode)
        if link_idx is not None and link_idx < len(args):
            tok = args[link_idx]
            if _is_candidate_link_token(tok) and tok not in seen_candidates:
                seen_candidates.add(tok)
                link_candidates.append(tok)

    inferred: list[tuple[str, str]] = []
    for tok in link_candidates:
        if tok in assigned_vars:
            continue
        block_name = _resolve_block_for_link_name(tok, overrides=overrides)
        if block_name is not None:
            inferred.append((tok, block_name))
    return inferred


# ---------------------------------------------------------------------------
# Big-Endian Data Stream Helpers (Java DataInputStream / DataOutputStream)
# ---------------------------------------------------------------------------


def _write_utf(buf: bytearray, text: str) -> None:
    raw = text.encode("utf-8")
    if len(raw) > 0xFFFF:
        raise SchematicError(f"UTF string exceeds 65535 bytes ({len(raw)} bytes)")
    buf.extend(struct.pack(">H", len(raw)))
    buf.extend(raw)


class _ByteReader:
    """Cursor over big-endian binary streams matching Java ``DataInputStream``."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    @property
    def remaining(self) -> int:
        return len(self._data) - self._pos

    def read_bytes(self, n: int) -> bytes:
        if n < 0 or self._pos + n > len(self._data):
            raise SchematicError(
                f"Unexpected EOF reading {n} byte(s) at offset {self._pos}"
            )
        chunk = self._data[self._pos : self._pos + n]
        self._pos += n
        return chunk

    def read_u8(self) -> int:
        return struct.unpack(">B", self.read_bytes(1))[0]

    def read_i8(self) -> int:
        return struct.unpack(">b", self.read_bytes(1))[0]

    def read_i16(self) -> int:
        return struct.unpack(">h", self.read_bytes(2))[0]

    def read_u16(self) -> int:
        return struct.unpack(">H", self.read_bytes(2))[0]

    def read_i32(self) -> int:
        return struct.unpack(">i", self.read_bytes(4))[0]

    def read_i64(self) -> int:
        return struct.unpack(">q", self.read_bytes(8))[0]

    def read_f32(self) -> float:
        return float(struct.unpack(">f", self.read_bytes(4))[0])

    def read_f64(self) -> float:
        return float(struct.unpack(">d", self.read_bytes(8))[0])

    def read_bool(self) -> bool:
        return self.read_u8() != 0

    def read_utf(self) -> str:
        n = self.read_u16()
        return self.read_bytes(n).decode("utf-8")


def _pack_point2(x: int, y: int) -> int:
    """Pack ``(x, y)`` into signed 32-bit int matching ``arc.math.geom.Point2.pack``."""
    packed = ((x & 0xFFFF) << 16) | (y & 0xFFFF)
    if packed >= 0x80000000:
        packed -= 0x100000000
    return packed


def _unpack_point2(packed: int) -> tuple[int, int]:
    """Unpack signed 32-bit ``Point2`` back to signed 16-bit ``(x, y)``."""
    raw = packed & 0xFFFFFFFF
    x = (raw >> 16) & 0xFFFF
    y = raw & 0xFFFF
    if x >= 0x8000:
        x -= 0x10000
    if y >= 0x8000:
        y -= 0x10000
    return x, y


def _write_typeio_object(buf: bytearray, obj: Any) -> None:
    """Encode tile config matching ``mindustry.io.TypeIO.writeObject``."""
    if obj is None:
        buf.append(_TYPEIO_NULL)
    elif isinstance(obj, bool):
        buf.append(_TYPEIO_BOOL)
        buf.append(1 if obj else 0)
    elif isinstance(obj, int):
        buf.append(_TYPEIO_INT)
        buf.extend(struct.pack(">i", obj))
    elif isinstance(obj, float):
        buf.append(_TYPEIO_DOUBLE)
        buf.extend(struct.pack(">d", obj))
    elif isinstance(obj, str):
        buf.append(_TYPEIO_STRING)
        buf.append(1)
        _write_utf(buf, obj)
    elif isinstance(obj, (bytes, bytearray)):
        raw = bytes(obj)
        buf.append(_TYPEIO_BYTE_ARRAY)
        buf.extend(struct.pack(">i", len(raw)))
        buf.extend(raw)
    elif isinstance(obj, tuple) and len(obj) == 2 and all(isinstance(v, int) for v in obj):
        buf.append(_TYPEIO_POINT2)
        buf.extend(struct.pack(">ii", obj[0], obj[1]))
    else:
        raise SchematicError(f"Unsupported schematic tile config type: {type(obj).__name__}")


def _read_typeio_object(reader: _ByteReader) -> Any:
    """Decode tile config matching ``mindustry.io.TypeIO.readObject``."""
    tag = reader.read_u8()
    if tag == _TYPEIO_NULL:
        return None
    if tag == _TYPEIO_INT:
        return reader.read_i32()
    if tag == _TYPEIO_LONG:
        return reader.read_i64()
    if tag == _TYPEIO_FLOAT:
        return reader.read_f32()
    if tag == _TYPEIO_STRING:
        exists = reader.read_u8()
        return reader.read_utf() if exists != 0 else None
    if tag == _TYPEIO_CONTENT:
        ctype = reader.read_u8()
        cid = reader.read_i16()
        return ("content", ctype, cid)
    if tag == _TYPEIO_INT_SEQ:
        n = reader.read_i16()
        return [reader.read_i32() for _ in range(n)]
    if tag == _TYPEIO_POINT2:
        return (reader.read_i32(), reader.read_i32())
    if tag == _TYPEIO_POINT2_ARRAY:
        n = reader.read_u8()
        return [_unpack_point2(reader.read_i32()) for _ in range(n)]
    if tag == _TYPEIO_TECH_NODE:
        ctype = reader.read_u8()
        cid = reader.read_i16()
        return ("tech_node", ctype, cid)
    if tag == _TYPEIO_BOOL:
        return reader.read_bool()
    if tag == _TYPEIO_DOUBLE:
        return reader.read_f64()
    if tag == _TYPEIO_BUILDING:
        return ("building", reader.read_i32())
    if tag == _TYPEIO_LACCESS:
        return ("laccess", reader.read_i16())
    if tag == _TYPEIO_BYTE_ARRAY:
        n = reader.read_i32()
        return reader.read_bytes(n)
    if tag == _TYPEIO_BOOL_ARRAY:
        n = reader.read_i32()
        return [reader.read_bool() for _ in range(n)]
    if tag == _TYPEIO_UNIT:
        return ("unit", reader.read_i32())
    if tag == _TYPEIO_VEC2_ARRAY:
        n = reader.read_i16()
        return [(reader.read_f32(), reader.read_f32()) for _ in range(n)]
    if tag == _TYPEIO_VEC2:
        return (reader.read_f32(), reader.read_f32())
    if tag == _TYPEIO_TEAM:
        return ("team", reader.read_u8())
    if tag == _TYPEIO_INT_ARRAY:
        n = reader.read_i16()
        return [reader.read_i32() for _ in range(n)]
    if tag == _TYPEIO_OBJECT_ARRAY:
        n = reader.read_i32()
        return [_read_typeio_object(reader) for _ in range(n)]
    if tag == _TYPEIO_UNIT_COMMAND:
        return ("unit_command", reader.read_i16())
    raise SchematicError(f"Unsupported TypeIO object tag: {tag}")


# ---------------------------------------------------------------------------
# LogicBlock Config Encoding / Decoding (LogicBlock.compress)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProcessorLink:
    """Relative hardware link stored inside a ``LogicBlock`` schematic config."""

    name: str
    rel_x: int
    rel_y: int


@dataclass(frozen=True)
class ProcessorConfig:
    """Decoded contents of a ``LogicBlock`` compressed configuration blob."""

    code: str
    links: tuple[ProcessorLink, ...] = ()


def encode_processor_config(
    code: str,
    links: Iterable[ProcessorLink] = (),
) -> bytes:
    """Encode MLog source and relative links identically to ``LogicBlock.compress``."""
    link_list = list(links)
    code_bytes = code.encode("utf-8")

    raw = bytearray()
    raw.append(LOGIC_CONFIG_VERSION)
    raw.extend(struct.pack(">i", len(code_bytes)))
    raw.extend(code_bytes)
    raw.extend(struct.pack(">i", len(link_list)))
    for link in link_list:
        name_bytes = link.name.encode("utf-8")
        if len(name_bytes) > MAX_LINK_NAME_UTF8_BYTES:
            raise SchematicError(
                f"Link name {link.name!r} is {len(name_bytes)} UTF-8 bytes "
                f"(exceeds Mindustry limit of {MAX_LINK_NAME_UTF8_BYTES} bytes)"
            )
        _write_utf(raw, link.name)
        raw.extend(struct.pack(">hh", link.rel_x, link.rel_y))

    return zlib.compress(bytes(raw))


def decode_processor_config(data: bytes) -> ProcessorConfig:
    """Decode a compressed ``LogicBlock`` config blob into :class:`ProcessorConfig`."""
    try:
        inflated = zlib.decompress(data)
    except zlib.error as exc:
        raise SchematicError(f"Invalid zlib stream in LogicBlock config: {exc}") from exc

    reader = _ByteReader(inflated)
    version = reader.read_u8()
    code_len = reader.read_i32()
    code = reader.read_bytes(code_len).decode("utf-8")
    link_count = reader.read_i32()

    links: list[ProcessorLink] = []
    if version == 0:
        for _ in range(link_count):
            reader.read_i32()
    else:
        for _ in range(link_count):
            name = reader.read_utf()
            rx = reader.read_i16()
            ry = reader.read_i16()
            links.append(ProcessorLink(name=name, rel_x=rx, rel_y=ry))
    return ProcessorConfig(code=code, links=tuple(links))


# ---------------------------------------------------------------------------
# Schematic Data Model & .msch / Base64 Serialization
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SchematicTile:
    """A single placed block inside a Mindustry :class:`Schematic`."""

    block: str
    x: int
    y: int
    config: Any = None
    rotation: int = 0


@dataclass(frozen=True)
class Schematic:
    """In-memory representation of a Mindustry ``.msch`` schematic."""

    width: int
    height: int
    tiles: tuple[SchematicTile, ...]
    tags: dict[str, str]
    labels: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.tags.get("name", "")

    @property
    def description(self) -> str:
        return self.tags.get("description", "")

    def processor_configs(self) -> list[tuple[SchematicTile, ProcessorConfig]]:
        """Decode and return ``(tile, ProcessorConfig)`` for every processor tile."""
        out: list[tuple[SchematicTile, ProcessorConfig]] = []
        proc_blocks = set(PROCESSOR_BLOCK_ALIASES.values())
        for tile in self.tiles:
            if tile.block in proc_blocks and isinstance(tile.config, (bytes, bytearray)):
                out.append((tile, decode_processor_config(bytes(tile.config))))
        return out

    def to_msch(self) -> bytes:
        """Serialize this schematic to Mindustry ``.msch`` binary bytes."""
        if not (1 <= self.width <= MAX_SCHEMATIC_SIZE and 1 <= self.height <= MAX_SCHEMATIC_SIZE):
            raise SchematicError(
                f"Schematic dimensions {self.width}x{self.height} out of range "
                f"(1..{MAX_SCHEMATIC_SIZE})"
            )

        tags_to_write = dict(self.tags)
        if "labels" not in tags_to_write:
            tags_to_write["labels"] = json.dumps(list(self.labels))
        if "contentMap" not in tags_to_write:
            tags_to_write["contentMap"] = "{}"
        if len(tags_to_write) > 255:
            raise SchematicError(f"Too many schematic tags ({len(tags_to_write)} > 255)")

        palette: list[str] = []
        palette_idx: dict[str, int] = {}
        for tile in self.tiles:
            if tile.block not in palette_idx:
                palette_idx[tile.block] = len(palette)
                palette.append(tile.block)
        if len(palette) > MAX_PALETTE_BLOCKS:
            raise SchematicError(
                f"Schematic uses {len(palette)} unique blocks (max {MAX_PALETTE_BLOCKS})"
            )

        payload = bytearray()
        payload.extend(struct.pack(">hh", self.width, self.height))

        payload.append(len(tags_to_write))
        for k, v in tags_to_write.items():
            _write_utf(payload, str(k))
            _write_utf(payload, str(v))

        payload.append(len(palette))
        for bname in palette:
            _write_utf(payload, bname)

        payload.extend(struct.pack(">i", len(self.tiles)))
        for tile in self.tiles:
            payload.append(palette_idx[tile.block])
            payload.extend(struct.pack(">i", _pack_point2(tile.x, tile.y)))
            _write_typeio_object(payload, tile.config)
            payload.extend(struct.pack(">b", tile.rotation & 0x03))

        return MSCH_MAGIC + bytes([MSCH_VERSION]) + zlib.compress(bytes(payload))

    def to_base64(self) -> str:
        """Serialize this schematic to a clipboard-ready Mindustry Base64 string."""
        return base64.b64encode(self.to_msch()).decode("ascii")

    def save(self, path: str | Path) -> None:
        """Write binary ``.msch`` bytes to *path*."""
        target = Path(path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.to_msch())

    @classmethod
    def from_msch(cls, data: bytes) -> Schematic:
        """Decode Mindustry ``.msch`` binary bytes into a :class:`Schematic`."""
        if len(data) < 6 or data[:4] != MSCH_MAGIC:
            raise SchematicError("Invalid schematic: missing 'msch' magic header")
        version = data[4]
        if version > MSCH_VERSION:
            raise SchematicError(f"Unsupported schematic version: {version}")

        try:
            inflated = zlib.decompress(data[5:])
        except zlib.error as exc:
            raise SchematicError(f"Invalid zlib stream in schematic: {exc}") from exc

        reader = _ByteReader(inflated)
        width = reader.read_i16()
        height = reader.read_i16()
        if width < 0 or height < 0 or width > MAX_SCHEMATIC_SIZE or height > MAX_SCHEMATIC_SIZE:
            raise SchematicError(f"Invalid schematic dimensions: {width}x{height}")

        tag_count = reader.read_u8()
        tags: dict[str, str] = {}
        for _ in range(tag_count):
            k = reader.read_utf()
            v = reader.read_utf()
            tags[k] = v

        labels: tuple[str, ...] = ()
        if "labels" in tags:
            try:
                parsed_labels = json.loads(tags["labels"])
                if isinstance(parsed_labels, list):
                    labels = tuple(str(x) for x in parsed_labels)
            except ValueError:
                labels = ()

        block_count = reader.read_u8()
        palette: list[str] = [reader.read_utf() for _ in range(block_count)]

        tile_count = reader.read_i32()
        tiles: list[SchematicTile] = []
        for _ in range(tile_count):
            bidx = reader.read_i8()
            if not (0 <= bidx < len(palette)):
                raise SchematicError(f"Invalid block palette index: {bidx}")
            pos = reader.read_i32()
            tx, ty = _unpack_point2(pos)
            config: Any = reader.read_i32() if version == 0 else _read_typeio_object(reader)
            rot = reader.read_i8()
            tiles.append(
                SchematicTile(
                    block=palette[bidx],
                    x=tx,
                    y=ty,
                    config=config,
                    rotation=rot,
                )
            )

        return cls(
            width=width,
            height=height,
            tiles=tuple(tiles),
            tags=tags,
            labels=labels,
        )

    @classmethod
    def from_base64(cls, b64: str) -> Schematic:
        """Decode a Mindustry Base64 schematic string into a :class:`Schematic`."""
        try:
            raw = base64.b64decode(b64.strip(), validate=True)
        except ValueError as exc:
            raise SchematicError(f"Invalid Base64 schematic string: {exc}") from exc
        return cls.from_msch(raw)

    @classmethod
    def load(cls, path: str | Path) -> Schematic:
        """Load and decode a binary ``.msch`` file from disk."""
        return cls.from_msch(Path(path).read_bytes())


# ---------------------------------------------------------------------------
# Composable SchematicBuilder with Non-Overlapping Multi-Tile 2D Packing
# ---------------------------------------------------------------------------


@dataclass
class PlacedTile:
    """Mutable handle returned by :class:`SchematicBuilder` for placed tiles."""

    block: str
    x: int
    y: int
    size: int
    config: Any = None
    rotation: int = 0


def _footprint_for_anchor(x: int, y: int, size: int) -> list[tuple[int, int]]:
    """Return all grid cells occupied by a ``size x size`` block anchored at ``(x, y)``."""
    offset = -((size - 1) // 2)
    return [
        (x + offset + dx, y + offset + dy)
        for dx in range(size)
        for dy in range(size)
    ]


def _anchor_from_origin(ox: int, oy: int, size: int) -> tuple[int, int]:
    """Convert bottom-left bounding-box origin ``(ox, oy)`` to Mindustry tile anchor."""
    shift = (size - 1) // 2
    return ox + shift, oy + shift


class SchematicBuilder:
    """Composable builder for single- and multi-processor Mindustry schematics.

    Handles exact Mindustry multi-tile anchor geometry, non-overlapping 2D
    packing, automatic inference of linked blocks, and relative ``LogicLink``
    coordinate computation.
    """

    def __init__(
        self,
        name: str = "mlog-py",
        *,
        description: str = "",
        labels: Iterable[str] = (),
        tags: Mapping[str, str] | None = None,
    ) -> None:
        self._name = name
        self._description = description
        self._labels = tuple(str(lbl) for lbl in labels)
        self._extra_tags = dict(tags) if tags else {}
        self._tiles: list[PlacedTile] = []
        self._occupied: set[tuple[int, int]] = set()

    @property
    def tiles(self) -> tuple[PlacedTile, ...]:
        return tuple(self._tiles)

    def _can_place_anchor(self, x: int, y: int, size: int) -> bool:
        return all(cell not in self._occupied for cell in _footprint_for_anchor(x, y, size))

    def _find_anchor_near(self, target_x: int, target_y: int, size: int) -> tuple[int, int]:
        """Find the nearest non-overlapping anchor for a ``size x size`` block."""
        if not self._occupied:
            return _anchor_from_origin(0, 0, size)

        # Spiral / expanding Chebyshev ring search around (target_x, target_y)
        best: tuple[int, int] | None = None
        best_score: tuple[int, int, int, int] | None = None
        for radius in range(1, MAX_SCHEMATIC_SIZE):
            found_in_ring = False
            for ox in range(target_x - radius, target_x + radius + 1):
                for oy in range(target_y - radius, target_y + radius + 1):
                    if max(abs(ox - target_x), abs(oy - target_y)) != radius:
                        continue
                    ax, ay = _anchor_from_origin(ox, oy, size)
                    if not self._can_place_anchor(ax, ay, size):
                        continue
                    found_in_ring = True
                    # Prefer tight distance and positive (+x, +y) quadrant
                    dist2 = (ax - target_x) ** 2 + (ay - target_y) ** 2
                    quad_bias = (0 if ax >= target_x else 1) + (0 if ay >= target_y else 1)
                    score = (dist2, quad_bias, abs(ay - target_y), abs(ax - target_x))
                    if best_score is None or score < best_score:
                        best_score = score
                        best = (ax, ay)
            if found_in_ring and best is not None:
                return best
        raise SchematicError(
            f"Unable to place {size}x{size} block within {MAX_SCHEMATIC_SIZE}x{MAX_SCHEMATIC_SIZE} schematic"
        )

    def add_block(
        self,
        block: str,
        *,
        x: int | None = None,
        y: int | None = None,
        config: Any = None,
        rotation: int = 0,
        near: tuple[int, int] = (0, 0),
    ) -> PlacedTile:
        """Place a single block at ``(x, y)`` or automatically near *near*."""
        size = get_block_size(block)
        if x is None or y is None:
            ax, ay = self._find_anchor_near(near[0], near[1], size)
        else:
            ax, ay = int(x), int(y)
            if not self._can_place_anchor(ax, ay, size):
                raise SchematicError(
                    f"Block {block!r} ({size}x{size}) at ({ax}, {ay}) overlaps an existing tile"
                )
        for cell in _footprint_for_anchor(ax, ay, size):
            self._occupied.add(cell)
        placed = PlacedTile(
            block=block,
            x=ax,
            y=ay,
            size=size,
            config=config,
            rotation=rotation & 0x03,
        )
        self._tiles.append(placed)
        return placed

    def add_processor(
        self,
        mlog_code: str,
        *,
        processor: str = "logic-processor",
        x: int | None = None,
        y: int | None = None,
        links: Iterable[tuple[str, PlacedTile] | ProcessorLink] | None = None,
        auto_infer_links: bool = True,
        link_block_overrides: Mapping[str, str] | None = None,
        rotation: int = 0,
    ) -> PlacedTile:
        """Add a logic processor tile, optionally auto-laying out inferred linked blocks."""
        proc_block = normalize_processor_block(processor)
        proc_tile = self.add_block(
            proc_block,
            x=x,
            y=y,
            config=None,
            rotation=rotation,
        )

        resolved_links: list[ProcessorLink] = []
        linked_names: set[str] = set()

        if links is not None:
            for item in links:
                if isinstance(item, ProcessorLink):
                    resolved_links.append(item)
                    linked_names.add(item.name)
                else:
                    lname, target_tile = item
                    resolved_links.append(
                        ProcessorLink(
                            name=lname,
                            rel_x=target_tile.x - proc_tile.x,
                            rel_y=target_tile.y - proc_tile.y,
                        )
                    )
                    linked_names.add(lname)

        if auto_infer_links:
            for lname, bname in infer_linked_blocks(
                mlog_code, overrides=link_block_overrides
            ):
                if lname in linked_names:
                    continue
                target_tile = self.add_block(
                    bname,
                    near=(proc_tile.x, proc_tile.y),
                )
                resolved_links.append(
                    ProcessorLink(
                        name=lname,
                        rel_x=target_tile.x - proc_tile.x,
                        rel_y=target_tile.y - proc_tile.y,
                    )
                )
                linked_names.add(lname)

        proc_tile.config = encode_processor_config(mlog_code, resolved_links)
        return proc_tile

    def build(self) -> Schematic:
        """Finalize normalized coordinates and return an immutable :class:`Schematic`."""
        if not self._tiles:
            raise SchematicError("Cannot build an empty schematic with no tiles")

        min_x = min(cell[0] for cell in self._occupied)
        max_x = max(cell[0] for cell in self._occupied)
        min_y = min(cell[1] for cell in self._occupied)
        max_y = max(cell[1] for cell in self._occupied)

        width = max_x - min_x + 1
        height = max_y - min_y + 1
        if width > MAX_SCHEMATIC_SIZE or height > MAX_SCHEMATIC_SIZE:
            raise SchematicError(
                f"Schematic bounding box {width}x{height} exceeds Mindustry limit "
                f"({MAX_SCHEMATIC_SIZE}x{MAX_SCHEMATIC_SIZE})"
            )

        norm_tiles = tuple(
            SchematicTile(
                block=t.block,
                x=t.x - min_x,
                y=t.y - min_y,
                config=t.config,
                rotation=t.rotation,
            )
            for t in self._tiles
        )

        tags: dict[str, str] = dict(self._extra_tags)
        tags["name"] = self._name
        if self._description:
            tags["description"] = self._description
        tags["labels"] = json.dumps(list(self._labels))
        tags.setdefault("contentMap", "{}")

        return Schematic(
            width=width,
            height=height,
            tiles=norm_tiles,
            tags=tags,
            labels=self._labels,
        )


def build_processor_schematic(
    mlog_code: str,
    *,
    processor: str = "logic-processor",
    name: str = "mlog-py",
    description: str = "",
    labels: Iterable[str] = (),
    auto_infer_links: bool = True,
    link_block_overrides: Mapping[str, str] | None = None,
) -> Schematic:
    """Build a single-processor :class:`Schematic` with auto-laid-out linked blocks."""
    builder = SchematicBuilder(
        name=name,
        description=description,
        labels=labels,
    )
    builder.add_processor(
        mlog_code,
        processor=processor,
        auto_infer_links=auto_infer_links,
        link_block_overrides=link_block_overrides,
    )
    return builder.build()


__all__ = [
    "LOGIC_CONFIG_VERSION",
    "MAX_PALETTE_BLOCKS",
    "MAX_SCHEMATIC_SIZE",
    "MSCH_MAGIC",
    "MSCH_VERSION",
    "PROCESSOR_BLOCK_ALIASES",
    "PlacedTile",
    "ProcessorConfig",
    "ProcessorLink",
    "Schematic",
    "SchematicBuilder",
    "SchematicError",
    "SchematicTile",
    "block_link_prefix",
    "build_processor_schematic",
    "decode_processor_config",
    "encode_processor_config",
    "get_block_size",
    "infer_linked_blocks",
    "normalize_processor_block",
]

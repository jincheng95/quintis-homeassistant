"""Zengge IOTBT BLE protocol: transport framing, control payloads and parsers.

Pure Python with no Home Assistant imports. Every builder returns the control
payload only; `frame()` adds the transport header at write time, because the
sequence byte belongs to the connection.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
import json
from typing import Final

SERVICE_UUID: Final = "0000ffff-0000-1000-8000-00805f9b34fb"
WRITE_UUID: Final = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID: Final = "0000ff02-0000-1000-8000-00805f9b34fb"

MANUFACTURER_ID: Final = 0x5A00
ADVERT_SERVICE_DATA_UUIDS: Final = (
    "00005a00-0000-1000-8000-00805f9b34fb",
    "00005a02-0000-1000-8000-00805f9b34fb",
)

CMD_CONTROL: Final = 0x0A
CMD_STATE_NOTIFY: Final = 0x0C
# The app's pairing steps. 0x09 writes a network setting.
PAIRING_COMMANDS: Final = frozenset({0x07, 0x09, 0x1E, 0x1F})

HEADER_WRITE: Final = 0x00
HEADER_REPLY: Final = 0x04
HEADER_LEN: Final = 8
MAX_PAYLOAD: Final = 254

STATE_PREFIX: Final = b"\xea\x81"
UPLOAD_BEGIN: Final = bytes.fromhex("E030")
UPLOAD_DATA: Final = bytes.fromhex("E031")

POWER_ON: Final = 0x23
POWER_OFF: Final = 0x24
STATE_MODE_STATIC: Final = 0x24
STATE_MODE_EFFECT: Final = 0x25
STATE_MODE_MUSIC: Final = 0x62
STATE_MODE_CAROUSEL: Final = 0x60
STATE_MODE_PATTERN: Final = 0x66
STATE_FX_SOLID: Final = 0x14
STATE_FX_PALETTE: Final = 0x01
STATE_FX_ORDERED_PALETTE: Final = 0x00

MAX_COLOURS: Final = 8
MAX_ORDERED_COLOURS: Final = 6
PATTERN_BULBS: Final = 6
EFFECT_SOURCE_SCENE: Final = 0x00
EFFECT_SOURCE_CUSTOM: Final = 0x01


@dataclass(frozen=True, slots=True)
class Product:
    """A controller model, keyed by the product ID in its advert."""

    product_id: int
    model: str
    warm_white: bool


PRODUCTS: Final[Mapping[int, Product]] = {
    0x86: Product(0x86, "IOTBT RGB+W string light (0x86)", warm_white=True),
}


class Direction(IntEnum):
    """Effect travel direction. Verified on Meteor only."""

    FORWARD = 0x01
    REVERSE = 0x02
    BOTH = 0x05


class Paragraph(IntEnum):
    """Effect "paragraph" setting. Verified on Meteor only."""

    SINGLE_HOP = 0x00
    CIRCULATION = 0x01
    MULTI_STEP = 0x02


def _byte_range(name: str, value: int, low: int, high: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in {low}-{high}, got {value!r}")
    return value


# Transport


def frame(seq: int, cmd: int, payload: bytes) -> bytes:
    """Wrap a payload as `00 <seq> 80 00 <len hi> <len lo> <len+1> <cmd> <payload>`.

    `len` counts the payload. The single-byte `len+1` field caps the payload at
    254 bytes; how longer payloads are framed is unknown.
    """
    size = len(payload)
    if size > MAX_PAYLOAD:
        raise ValueError(f"payload of {size} bytes exceeds the {MAX_PAYLOAD}-byte frame limit")
    header = bytes(
        [HEADER_WRITE, seq & 0xFF, 0x80, 0x00, size >> 8, size & 0xFF, size + 1, cmd & 0xFF]
    )
    return header + bytes(payload)


class SequenceCounter:
    """Per-connection write counter: 1 after reset, then 2, 3 and so on.

    The app never ran a connection past 255 writes, so the wrap is unknown.
    This counter wraps from 255 to 1.
    """

    __slots__ = ("_value",)

    def __init__(self) -> None:
        self._value = 0

    def reset(self) -> None:
        self._value = 0

    def next(self) -> int:
        self._value = self._value % 0xFF + 1
        return self._value


@dataclass(frozen=True, slots=True)
class Notification:
    """One reply or unsolicited notify from `ff02`.

    `payload` is bytes when the body or its JSON `payload` field is hex, a dict
    when the JSON `payload` is an object, and None otherwise.
    """

    seq: int
    cmd: int
    code: int | None
    payload: bytes | dict | None
    raw: bytes


def parse_notification(data: bytes) -> Notification | None:
    """Parse a notify, or return None for anything that is not one whole reply.

    Replies use the write header with `04` in the first byte. The device keeps
    its own reply counter, so `seq` does not echo the write it answers.
    """
    data = bytes(data)
    if len(data) < HEADER_LEN or data[0] != HEADER_REPLY:
        return None
    size = (data[4] << 8) | data[5]
    body = data[HEADER_LEN:]
    if len(body) != size:
        return None
    code: int | None = None
    payload: bytes | dict | None = body
    if body[:1] == b"{":
        try:
            message = json.loads(body)
        except ValueError:
            return None
        if not isinstance(message, dict):
            return None
        code = message.get("code")
        value = message.get("payload")
        if isinstance(value, dict):
            payload = value
        elif isinstance(value, str):
            try:
                payload = bytes.fromhex(value)
            except ValueError:
                payload = None
        else:
            payload = None
    return Notification(seq=data[1], cmd=data[7], code=code, payload=payload, raw=data)


# Colour


@dataclass(frozen=True, slots=True)
class Colour:
    """One colour slot: hue 0-359, saturation, value and warm white 0-100.

    Encodes as `<hue/2> <sat> <V> 00 <W>`. The low hue bit rides in bit 7 of
    the saturation byte. The fourth byte is written as 0; its use is unknown.
    """

    hue: int = 0
    saturation: int = 0
    value: int = 0
    warm: int = 0

    def __post_init__(self) -> None:
        _byte_range("hue", self.hue, 0, 359)
        _byte_range("saturation", self.saturation, 0, 100)
        _byte_range("value", self.value, 0, 100)
        _byte_range("warm", self.warm, 0, 100)

    def encode(self) -> bytes:
        packed = (self.hue << 7) | self.saturation
        return bytes([packed >> 8, packed & 0xFF, self.value, 0x00, self.warm])

    @classmethod
    def decode(cls, data: bytes) -> Colour:
        """Decode a 5-byte tuple, clamping out-of-range bytes."""
        if len(data) < 5:
            raise ValueError("colour tuple needs 5 bytes")
        hue = ((data[0] << 1) | (data[1] >> 7)) % 360
        return cls(
            hue=hue,
            saturation=min(data[1] & 0x7F, 100),
            value=min(data[2], 100),
            warm=min(data[4], 100),
        )


BLACK: Final = Colour()


def _colours(colours: Sequence[Colour], low: int, high: int) -> bytes:
    if not low <= len(colours) <= high:
        raise ValueError(f"expected {low}-{high} colours, got {len(colours)}")
    return b"".join(colour.encode() for colour in colours)


# Control payloads (cmd 0x0A)


def power(on: bool) -> bytes:
    """`E0 01 00 23` on or `E0 01 00 24` off, then 10 zero bytes."""
    return bytes([0xE0, 0x01, 0x00, POWER_ON if on else POWER_OFF]) + bytes(10)


def solid(colour: Colour) -> bytes:
    """One colour on every bulb: `E0 01 00 C1 <colour> 00 00 14 00 00`."""
    return bytes([0xE0, 0x01, 0x00, 0xC1]) + colour.encode() + bytes([0x00, 0x00, 0x14, 0x00, 0x00])


def warm_white(level: int) -> bytes:
    """The warm-white channel alone at `level` 1-100."""
    return solid(Colour(warm=_byte_range("level", level, 1, 100)))


def static_palette(colours: Sequence[Colour], brightness: int) -> bytes:
    """1-8 colours scattered over the bulbs at random, no motion.

    The controller keeps at most 8 entries.
    """
    _byte_range("brightness", brightness, 1, 100)
    return bytes([0xEC, 0x07, 0x00, brightness, len(colours)]) + _colours(colours, 1, MAX_COLOURS)


def ordered_palette(colours: Sequence[Colour], brightness: int) -> bytes:
    """1-6 colours in order on the 6 bulbs of each drop, no motion: `EC 01 00 <bright> <colours>`.

    There is no count byte. The controller keeps the first 6 entries. The
    Surplife app sends 0x64 in the brightness position; that the byte scales
    brightness is assumed.
    """
    _byte_range("brightness", brightness, 1, 100)
    return bytes([0xEC, 0x01, 0x00, brightness]) + _colours(colours, 1, MAX_ORDERED_COLOURS)


def effect(
    mode: int,
    colours: Sequence[Colour],
    *,
    brightness: int,
    speed: int,
    opt: int,
    direction: int = Direction.FORWARD,
    paragraph: int = Paragraph.SINGLE_HOP,
    background: Colour = BLACK,
    source: int = EFFECT_SOURCE_SCENE,
) -> bytes:
    """`E1 21 <src> <bright> <mode> <para> <dir> <opt> <speed> 00 <bg> <count> <colours>`.

    `opt` is the tail length 1-5 for Meteor, the density 1-100 for modes 02,
    11, 12, 13 and 1C, and 0x64 for the rest. A custom-preview `source` gets no
    state notify in the captures, so scene source is the default.
    """
    _byte_range("mode", mode, 1, 0xFF)
    _byte_range("brightness", brightness, 1, 100)
    _byte_range("speed", speed, 1, 100)
    _byte_range("opt", opt, 0, 0xFF)
    _byte_range("source", source, 0, 0xFF)
    header = bytes(
        [0xE1, 0x21, source, brightness, mode, int(paragraph), int(direction), opt, speed, 0x00]
    )
    return header + background.encode() + bytes([len(colours)]) + _colours(colours, 1, MAX_COLOURS)


@dataclass(frozen=True, slots=True)
class EffectFrame:
    """The fields of an `E1 21` effect payload."""

    mode: int
    brightness: int
    paragraph: int
    direction: int
    opt: int
    speed: int
    background: Colour
    colours: tuple[Colour, ...]


def parse_effect(payload: bytes) -> EffectFrame:
    """Decode an `E1 21` effect payload."""
    if payload[:2] != b"\xe1\x21" or len(payload) < 16:
        raise ValueError("not an E1 21 effect payload")
    end = 16 + 5 * payload[15]
    if len(payload) < end:
        raise ValueError("effect payload is shorter than its colour count")
    return EffectFrame(
        mode=payload[4],
        brightness=payload[3],
        paragraph=payload[5],
        direction=payload[6],
        opt=payload[7],
        speed=payload[8],
        background=Colour.decode(payload[10:15]),
        colours=tuple(Colour.decode(payload[i : i + 5]) for i in range(16, end, 5)),
    )


def patch_effect(
    effect_payload: bytes,
    *,
    brightness: int | None = None,
    speed: int | None = None,
    direction: int | None = None,
    paragraph: int | None = None,
    opt: int | None = None,
) -> bytes:
    """Return an `E1 21` payload with the given header bytes replaced and the rest kept."""
    parse_effect(effect_payload)
    patched = bytearray(effect_payload)
    for offset, name, value, low, high in (
        (3, "brightness", brightness, 1, 100),
        (5, "paragraph", paragraph, 0, 0xFF),
        (6, "direction", direction, 0, 0xFF),
        (7, "opt", opt, 0, 0xFF),
        (8, "speed", speed, 1, 100),
    ):
        if value is not None:
            patched[offset] = _byte_range(name, int(value), low, high)
    return bytes(patched)


def with_brightness(effect_payload: bytes, brightness: int) -> bytes:
    """Return an `E1 21` payload with its brightness byte replaced."""
    return patch_effect(effect_payload, brightness=brightness)


def music(mode: int, colours: Sequence[Colour], *, brightness: int, sensitivity: int) -> bytes:
    """Device-microphone music mode: `EC 03 01 <bright> <mode> 00 <sensitivity> <count> <colours>`.

    The byte after the mode is probably the app's Music Afterglow switch; it was
    never seen other than 00.
    """
    _byte_range("music mode", mode, 1, 6)
    _byte_range("brightness", brightness, 1, 100)
    _byte_range("sensitivity", sensitivity, 1, 100)
    header = bytes([0xEC, 0x03, 0x01, brightness, mode, 0x00, sensitivity, len(colours)])
    return header + _colours(colours, 1, MAX_COLOURS)


def pattern_length(frame_count: int) -> int:
    """Byte count announced by the upload: 13 + 31 per frame."""
    return 13 + (1 + 5 * PATTERN_BULBS) * frame_count


def pattern_upload(
    frames: Sequence[Sequence[Colour]], *, animation: int, speed: int
) -> tuple[bytes, bytes, bytes]:
    """The three writes of a painted pattern: begin, data, commit.

    Each frame paints the controller's 6-bulb unit, repeated along the string.
    The file is `EC 12 00 ...`: byte 2 is `00` to apply, where the app's
    editor sends `01` to preview. The device acks the first two writes. The
    two `animation` values are the app's two buttons; their looks are
    undescribed. The `64` after speed never changes; its meaning is unknown.
    """
    _byte_range("animation", animation, 0, 1)
    _byte_range("speed", speed, 1, 100)
    if not frames:
        raise ValueError("a pattern needs at least one frame")
    size = pattern_length(len(frames))
    # The data write carries 7 header bytes plus `size`, and must fit one frame.
    if size + 7 > MAX_PAYLOAD:
        raise ValueError(f"{len(frames)} frames exceed the upload length")
    body = bytearray([0xEC, 0x12, 0x00, animation, 0, 0, 0, 0, 0, 0, len(frames), speed, 0x64])
    for number, colours in enumerate(frames, start=1):
        body.append(number)
        body += _colours(colours, PATTERN_BULBS, PATTERN_BULBS)
    begin = bytes([0xE0, 0x30, 0x00, 0x00, 0x00, size, 0xEC, 0x12])
    data = bytes([0xE0, 0x31, size, 0x00, 0x00, 0x00, 0x00]) + bytes(body)
    commit = bytes([0xE0, 0x1E, 0x00])
    return begin, data, commit


def clock(now: datetime) -> bytes:
    """`10 14 <yy mm dd hh mm ss dow> 00 0F <sum>`, sent by the app on connect.

    `sum` is the low byte of the sum of all bytes before it. `dow` is the ISO
    weekday (Friday = 5); whether Sunday is 0 or 7 is unknown.
    """
    body = bytes(
        [
            0x10,
            0x14,
            now.year % 100,
            now.month,
            now.day,
            now.hour,
            now.minute,
            now.second,
            now.isoweekday(),
            0x00,
            0x0F,
        ]
    )
    return body + bytes([sum(body) & 0xFF])


def state_query() -> bytes:
    """Ask for the `EA 81` state block."""
    return bytes([0xEA, 0x81, 0x8A, 0x8B, 0x59])


# State block


@dataclass(frozen=True, slots=True)
class DeviceState:
    """The `EA 81` state block.

    | `mode` | Program | `fx` |
    |---|---|---|
    | 0x24 | Solid colour | 0x14 |
    | 0x24 | Random palette | 0x01 |
    | 0x24 | Ordered palette | 0x00 |
    | 0x25 | Effect | Effect mode |
    | 0x60 | Carousel playing | Mode of the current entry |
    | 0x62 | Device-mic music | Music mode 1-6 |
    | 0x66 | Painted pattern or smudge | Animation |

    `speed` is the last effect or pattern speed and survives a switch to solid
    colour; in music mode it reads 0x01 and its meaning is unknown. Brightness
    of effects, patterns and music is not reported. For a palette `colour` is
    its last entry.
    """

    product_id: int
    is_on: bool
    mode: int
    fx: int
    speed: int
    colour: Colour

    @property
    def is_effect(self) -> bool:
        return self.mode == STATE_MODE_EFFECT

    @property
    def is_carousel(self) -> bool:
        return self.mode == STATE_MODE_CAROUSEL

    @property
    def is_music(self) -> bool:
        return self.mode == STATE_MODE_MUSIC

    @property
    def is_pattern(self) -> bool:
        return self.mode == STATE_MODE_PATTERN

    @property
    def is_palette(self) -> bool:
        return self.mode == STATE_MODE_STATIC and self.fx == STATE_FX_PALETTE

    @property
    def is_ordered_palette(self) -> bool:
        return self.mode == STATE_MODE_STATIC and self.fx == STATE_FX_ORDERED_PALETTE

    @property
    def is_solid(self) -> bool:
        return self.mode == STATE_MODE_STATIC and self.fx == STATE_FX_SOLID


def parse_state(block: bytes) -> DeviceState | None:
    """Parse `EA 81 00 00 <product> <ver> <power> <mode> <fx> <speed> 00 <colour> ...`.

    The colour is a plain 5-byte tuple at offset 11. Bytes from offset 16 on
    are unknown.
    """
    if block[:2] != STATE_PREFIX or len(block) < 16:
        return None
    return DeviceState(
        product_id=block[4],
        is_on=block[6] == POWER_ON,
        mode=block[7],
        fx=block[8],
        speed=block[9],
        colour=Colour.decode(block[11:16]),
    )


# Advertisement


@dataclass(frozen=True, slots=True)
class AdvertInfo:
    """Identity fields from the `0x5A00` service data."""

    product_id: int
    ble_version: int
    firmware: int


def parse_advertisement(service_data: Mapping[str, bytes]) -> AdvertInfo | None:
    """Read `<sta> <ble ver> <address ×6> <product id BE ×2> <firmware> ...`."""
    for uuid in ADVERT_SERVICE_DATA_UUIDS:
        data = service_data.get(uuid)
        if data is not None and len(data) >= 11:
            return AdvertInfo(
                product_id=(data[8] << 8) | data[9],
                ble_version=data[1],
                firmware=data[10],
            )
    return None

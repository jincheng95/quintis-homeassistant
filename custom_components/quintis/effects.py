"""Effect modes and built-in scenes. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final

from .protocol import Direction, Paragraph
from .scenes import SCENE_TABLE

OPT_DEFAULT: Final = 0x64
DENSITY_DEFAULT: Final = 80
TAIL_DEFAULT: Final = 5
SPEED_DEFAULT: Final = 80
SPEED_FIXED: Final = 100

# Controls the Surplife editor offers. Whether the firmware honours a byte the app hides is untested.
SPEED: Final = "speed"
DIRECTION: Final = "direction"
BACKGROUND: Final = "background"
DENSITY: Final = "density"
TAIL: Final = "tail"
PARAGRAPH: Final = "paragraph"


@dataclass(frozen=True, slots=True)
class Mode:
    """An effect mode byte with its Surplife name and editor controls.

    `opt` carries the tail for a mode with `tail`, the density for a mode with
    `density`, and 0x64 otherwise. The defaults are what the editor sends; a
    mode without a speed control gets speed 100.
    """

    id: int
    key: str
    name: str
    controls: frozenset[str] = frozenset()

    @property
    def default_opt(self) -> int:
        if TAIL in self.controls:
            return TAIL_DEFAULT
        if DENSITY in self.controls:
            return DENSITY_DEFAULT
        return OPT_DEFAULT

    @property
    def default_speed(self) -> int:
        return SPEED_DEFAULT if SPEED in self.controls else SPEED_FIXED


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _mode(mode_id: int, name: str, *controls: str) -> Mode:
    return Mode(mode_id, _key(name), name, frozenset({SPEED, *controls}))


DIRECTIONS: Final = {
    "forward": Direction.FORWARD,
    "reverse": Direction.REVERSE,
    "both": Direction.BOTH,
}
PARAGRAPHS: Final = {
    "single_hop": Paragraph.SINGLE_HOP,
    "circulation": Paragraph.CIRCULATION,
    "multi_step": Paragraph.MULTI_STEP,
}

_DIR_BG = (DIRECTION, BACKGROUND)

# Modes 0x0C, 0x17 and 0x18 are never sent by Surplife and are not offered.
MODES: Final[tuple[Mode, ...]] = (
    _mode(0x01, "Synchronized breathing"),
    _mode(0x02, "Asynchronous breathing", DENSITY),
    _mode(0x03, "Synchronous transition"),
    _mode(0x04, "Asynchronous transition"),
    _mode(0x05, "Synchronized gradient"),
    _mode(0x06, "Asynchronous gradient"),
    _mode(0x07, "Synchronized strobe", BACKGROUND),
    _mode(0x08, "Asynchronous strobe", BACKGROUND),
    _mode(0x09, "Stars twinkling"),
    _mode(0x0A, "Blossom", BACKGROUND),
    _mode(0x0B, "Horse racing", *_DIR_BG),
    _mode(0x0D, "Meteor", *_DIR_BG, TAIL, PARAGRAPH),
    _mode(0x0E, "Running water", DIRECTION),
    _mode(0x0F, "Cover", DIRECTION),
    _mode(0x10, "Building blocks", *_DIR_BG),
    _mode(0x11, "Fill gradient", DENSITY),
    _mode(0x12, "Fill transition", DENSITY),
    _mode(0x13, "Fill breath", DENSITY),
    Mode(0x14, _key("Colorful and always bright"), "Colorful and always bright"),
    _mode(0x15, "Colorful flashes", BACKGROUND),
    _mode(0x16, "Colorful breath"),
    _mode(0x19, "Collision"),
    _mode(0x1A, "Interval", *_DIR_BG),
    _mode(0x1B, "Gorgeous"),
    _mode(0x1C, "Segmented asynchronous breathing", DENSITY),
    _mode(0x1D, "Segmented asynchronous jump"),
    _mode(0x1E, "Segmented asynchronous strobe", BACKGROUND),
    _mode(0x1F, "Colorful horse racing", *_DIR_BG),
    _mode(0x20, "Blinking transition"),
    _mode(0x21, "Squirm", *_DIR_BG),
    _mode(0x22, "Color-by-color asynchronous flashing", BACKGROUND),
    _mode(0x23, "Accumulation", *_DIR_BG),
    _mode(0x24, "Shuttle", DIRECTION),
    _mode(0x25, "Shuttle 2", DIRECTION),
)

MODES_BY_ID: Final = {mode.id: mode for mode in MODES}
MODES_BY_KEY: Final = {mode.key: mode for mode in MODES}
MODE_KEYS: Final = tuple(MODES_BY_KEY)


@dataclass(frozen=True, slots=True)
class MusicMode:
    """A device-microphone music mode."""

    id: int
    key: str
    name: str


MUSIC_MODES: Final[tuple[MusicMode, ...]] = tuple(
    MusicMode(number, _key(name), name)
    for number, name in enumerate(
        (
            "Synchronized breathing",
            "Asynchronous breathing",
            "Gradient",
            "Jump",
            "Strobe",
            "Background flashing",
        ),
        start=1,
    )
)
MUSIC_MODES_BY_ID: Final = {mode.id: mode for mode in MUSIC_MODES}
MUSIC_MODES_BY_KEY: Final = {mode.key: mode for mode in MUSIC_MODES}
MUSIC_MODE_KEYS: Final = tuple(MUSIC_MODES_BY_KEY)


def resolve_music_mode(value: int | str) -> MusicMode:
    """Find a music mode by number 1-6, name or key."""
    if isinstance(value, bool):
        raise ValueError(f"unknown music mode {value!r}")
    if isinstance(value, int):
        mode = MUSIC_MODES_BY_ID.get(value)
    else:
        text = value.strip()
        mode = MUSIC_MODES_BY_KEY.get(_key(text))
        if mode is None and text.isdigit():
            mode = MUSIC_MODES_BY_ID.get(int(text))
    if mode is None:
        raise ValueError(f"unknown music mode {value!r}")
    return mode


def resolve_mode(value: int | str) -> Mode:
    """Find a mode by its byte, its name, its key, or its hex ID.

    An int is the mode byte. A string is a name or key in any case, a
    `0x`-prefixed hex ID, or a bare two-digit hex ID as the effect brief writes
    it ("0D", "1A").
    """
    if isinstance(value, bool):
        raise ValueError(f"unknown effect mode {value!r}")
    if isinstance(value, int):
        mode = MODES_BY_ID.get(value)
    else:
        text = value.strip()
        mode = MODES_BY_KEY.get(_key(text))
        if mode is None and re.fullmatch(r"(0[xX])?[0-9a-fA-F]{1,2}", text):
            mode = MODES_BY_ID.get(int(text, 16))
    if mode is None:
        raise ValueError(f"unknown effect mode {value!r}")
    return mode


@dataclass(frozen=True, slots=True)
class Scene:
    """A Surplife built-in scene, replayed as its captured `E1 21` payload."""

    name: str
    category: str
    payload: bytes

    @property
    def mode(self) -> int:
        return self.payload[4]

    @property
    def speed(self) -> int:
        return self.payload[8]

    @property
    def brightness(self) -> int:
        return self.payload[3]


SCENES: Final[tuple[Scene, ...]] = tuple(
    Scene(name, category, bytes.fromhex(payload)) for name, category, payload in SCENE_TABLE
)
SCENES_BY_NAME: Final = {scene.name: scene for scene in SCENES}
SCENE_NAMES: Final = [scene.name for scene in SCENES]

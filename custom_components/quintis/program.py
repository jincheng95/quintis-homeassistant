"""What the string shows, as Home Assistant knows it. No Home Assistant imports.

A `Content` with a `spec` was sent by Home Assistant and can be resent. One
without a `spec` was reported by the controller after a change made elsewhere:
its program, mode and speed are known, its colours and other settings are not.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from . import protocol
from .const import DEFAULT_SENSITIVITY
from .effects import (
    BACKGROUND,
    DENSITY,
    DIRECTION,
    MODES_BY_ID,
    MUSIC_MODES_BY_ID,
    PARAGRAPH,
    SCENES_BY_NAME,
    SPEED,
    TAIL,
    Mode,
    MusicMode,
)
from .protocol import BLACK, Colour, DeviceState, Direction, EffectFrame, Paragraph

PROGRAM_SOLID: Final = "solid"
PROGRAM_WHITE: Final = "white"
PROGRAM_PALETTE: Final = "palette"
PROGRAM_EFFECT: Final = "effect"
PROGRAM_PATTERN: Final = "pattern"
PROGRAM_MUSIC: Final = "music"
PROGRAM_CAROUSEL: Final = "carousel"
PROGRAMS: Final = (
    PROGRAM_SOLID,
    PROGRAM_WHITE,
    PROGRAM_PALETTE,
    PROGRAM_EFFECT,
    PROGRAM_PATTERN,
    PROGRAM_MUSIC,
    PROGRAM_CAROUSEL,
)

# The app's default music palette, also used where no colours are known.
DEFAULT_COLOURS: Final = tuple(Colour(hue, 100, 100) for hue in (0, 300, 240, 180, 120, 60))


@dataclass(frozen=True, slots=True)
class Solid:
    hue: int
    saturation: int


@dataclass(frozen=True, slots=True)
class White:
    """The warm-white channel alone; its level is the brightness."""


@dataclass(frozen=True, slots=True)
class Effect:
    """An `E1 21` frame. `scene` names it while it is that built-in scene, brightness aside."""

    frame: bytes
    scene: str | None = None

    @property
    def fields(self) -> EffectFrame:
        return protocol.parse_effect(self.frame)


@dataclass(frozen=True, slots=True)
class Palette:
    colours: tuple[Colour, ...]
    ordered: bool = False


@dataclass(frozen=True, slots=True)
class Pattern:
    frames: tuple[tuple[Colour, ...], ...]
    animation: int
    speed: int


@dataclass(frozen=True, slots=True)
class Music:
    mode: int
    colours: tuple[Colour, ...]
    sensitivity: int


type Spec = Solid | White | Effect | Palette | Pattern | Music


def _hs(colour: Colour) -> tuple[float, float]:
    return (float(colour.hue), float(colour.saturation))


@dataclass(frozen=True, slots=True)
class Content:
    """What the string shows. `spec` is None when it was set elsewhere."""

    program: str
    spec: Spec | None = None
    hs: tuple[float, float] | None = None
    mode_id: int | None = None
    speed: int | None = None
    music_mode: int | None = None

    @property
    def scene(self) -> str | None:
        return self.spec.scene if isinstance(self.spec, Effect) else None

    @property
    def effect_mode(self) -> Mode | None:
        """The running effect mode. None for a carousel and for modes outside the table."""
        if self.program != PROGRAM_EFFECT or self.mode_id is None:
            return None
        return MODES_BY_ID.get(self.mode_id)

    @property
    def colours(self) -> tuple[Colour, ...] | None:
        """The colours Home Assistant sent for an effect, palette or music program."""
        spec = self.spec
        if isinstance(spec, Effect):
            return spec.fields.colours
        if isinstance(spec, (Palette, Music)):
            return spec.colours
        return None

    @property
    def rebuildable(self) -> bool:
        """Whether `build` can resend this content at another brightness."""
        return self.spec is not None and not isinstance(self.spec, Pattern)

    def build(self, pct: int) -> bytes:
        match self.spec:
            case Solid(hue, saturation):
                return protocol.solid(Colour(hue, saturation, pct))
            case White():
                return protocol.warm_white(pct)
            case Effect(frame):
                return protocol.with_brightness(frame, pct)
            case Palette(colours, True):
                return protocol.ordered_palette(colours, pct)
            case Palette(colours, False):
                return protocol.static_palette(colours, pct)
            case Music(mode, colours, sensitivity):
                return protocol.music(mode, colours, brightness=pct, sensitivity=sensitivity)
        raise ValueError(f"{self.program} content cannot be rebuilt")

    def expect(self, state: DeviceState) -> bool:
        """Whether `state` is the block this content draws."""
        spec = self.spec
        program = self.program
        if program in (PROGRAM_SOLID, PROGRAM_WHITE):
            return state.is_solid
        if program == PROGRAM_PALETTE:
            if isinstance(spec, Palette):
                return state.is_ordered_palette if spec.ordered else state.is_palette
            return state.is_palette or state.is_ordered_palette
        if program == PROGRAM_EFFECT:
            return state.is_effect and state.fx == self.mode_id and state.speed == self.speed
        if program == PROGRAM_CAROUSEL:
            return state.is_carousel and state.fx == self.mode_id and state.speed == self.speed
        if program == PROGRAM_PATTERN:
            animation = spec.animation if isinstance(spec, Pattern) else state.fx
            return state.is_pattern and state.fx == animation and state.speed == self.speed
        if program == PROGRAM_MUSIC:
            return state.is_music and state.fx == self.music_mode
        return False


def content(spec: Spec) -> Content:
    """The content Home Assistant shows by sending `spec`."""
    match spec:
        case Solid(hue, saturation):
            return Content(PROGRAM_SOLID, spec, hs=(float(hue), float(saturation)))
        case White():
            return Content(PROGRAM_WHITE, spec)
        case Effect():
            fields = spec.fields
            return Content(
                PROGRAM_EFFECT,
                spec,
                hs=_hs(fields.colours[0]),
                mode_id=fields.mode,
                speed=fields.speed,
            )
        case Palette(colours):
            return Content(PROGRAM_PALETTE, spec, hs=_hs(colours[0]))
        case Pattern(frames, _animation, speed):
            return Content(PROGRAM_PATTERN, spec, hs=_hs(frames[0][0]), speed=speed)
        case Music(mode, colours):
            return Content(PROGRAM_MUSIC, spec, hs=_hs(colours[0]), music_mode=mode)
    raise TypeError(spec)


def reported(state: DeviceState) -> Content | None:
    """The content a state block describes, or None for an unknown mode byte."""
    colour = state.colour
    hs = _hs(colour)
    if state.is_solid:
        if colour.value == 0 and colour.warm > 0:
            return content(White())
        return content(Solid(colour.hue, colour.saturation))
    if state.is_palette or state.is_ordered_palette:
        return Content(PROGRAM_PALETTE, hs=hs)
    if state.is_pattern:
        return Content(PROGRAM_PATTERN, hs=hs, speed=state.speed)
    if state.is_music:
        return Content(PROGRAM_MUSIC, hs=hs, music_mode=state.fx)
    if state.is_carousel:
        return Content(PROGRAM_CAROUSEL, hs=hs, mode_id=state.fx, speed=state.speed)
    if state.is_effect:
        return Content(PROGRAM_EFFECT, hs=hs, mode_id=state.fx, speed=state.speed)
    return None


def effect_for_mode(
    mode: Mode, current: Content | None, colours: Sequence[Colour] | None, brightness: int
) -> bytes:
    """An effect frame for `mode` that keeps what the running effect sets and `mode` offers.

    Speed carries over from any effect whose mode has one, reported or sent.
    Direction, paragraph, background, tail and density carry over only from an
    effect Home Assistant sent, and only where both modes offer the control.
    Colours are `colours`, or the default palette.
    """
    old = current.effect_mode if current is not None else None
    sent = current.spec.fields if current is not None and isinstance(current.spec, Effect) else None

    def keeps(control: str) -> bool:
        return old is not None and control in old.controls and control in mode.controls

    speed = mode.default_speed
    if keeps(SPEED) and current is not None and current.speed is not None:
        speed = max(1, min(100, current.speed))
    return protocol.effect(
        mode.id,
        tuple(colours or DEFAULT_COLOURS),
        brightness=brightness,
        speed=speed,
        opt=sent.opt if sent and (keeps(TAIL) or keeps(DENSITY)) else mode.default_opt,
        direction=sent.direction if sent and keeps(DIRECTION) else Direction.FORWARD,
        paragraph=sent.paragraph if sent and keeps(PARAGRAPH) else Paragraph.SINGLE_HOP,
        background=sent.background if sent and keeps(BACKGROUND) else BLACK,
    )


def music_for_mode(
    mode: MusicMode, current: Content | None, colours: Sequence[Colour] | None
) -> Music:
    """Music in `mode`, keeping the sensitivity of music Home Assistant sent."""
    spec = current.spec if current is not None else None
    sensitivity = spec.sensitivity if isinstance(spec, Music) else DEFAULT_SENSITIVITY
    return Music(mode.id, tuple(colours or DEFAULT_COLOURS), sensitivity)


# Storage across restarts


def _hexes(colours: Sequence[Colour]) -> list[str]:
    return [colour.encode().hex() for colour in colours]


def _colours(values: Any) -> tuple[Colour, ...]:
    return tuple(Colour.decode(bytes.fromhex(value)) for value in values)


def dump_colours(colours: Sequence[Colour]) -> list[str]:
    return _hexes(colours)


def load_colours(values: Any) -> tuple[Colour, ...] | None:
    """Colours from `dump_colours`, or None unless they are 1-8 valid tuples."""
    try:
        colours = _colours(values)
    except (TypeError, ValueError):
        return None
    return colours if 1 <= len(colours) <= protocol.MAX_COLOURS else None


def dump(spec: Spec) -> dict[str, Any]:
    match spec:
        case Solid(hue, saturation):
            return {"kind": "solid", "hue": hue, "saturation": saturation}
        case White():
            return {"kind": "white"}
        case Effect(frame, scene):
            return {"kind": "effect", "frame": frame.hex(), "scene": scene}
        case Palette(colours, ordered):
            return {"kind": "palette", "colours": _hexes(colours), "ordered": ordered}
        case Pattern(frames, animation, speed):
            return {
                "kind": "pattern",
                "frames": [_hexes(frame) for frame in frames],
                "animation": animation,
                "speed": speed,
            }
        case Music(mode, colours, sensitivity):
            return {
                "kind": "music",
                "mode": mode,
                "colours": _hexes(colours),
                "sensitivity": sensitivity,
            }
    raise TypeError(spec)


def load(data: Mapping[str, Any]) -> Spec | None:
    """Rebuild a spec from `dump`, or None when the data does not make a valid frame."""
    try:
        spec = _load(data)
        if isinstance(spec, Pattern):
            protocol.pattern_upload(spec.frames, animation=spec.animation, speed=spec.speed)
        elif spec is not None:
            content(spec).build(100)
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return None
    return spec


def _load(data: Mapping[str, Any]) -> Spec | None:
    match data["kind"]:
        case "solid":
            return Solid(int(data["hue"]), int(data["saturation"]))
        case "white":
            return White()
        case "effect":
            frame = bytes.fromhex(data["frame"])
            scene = SCENES_BY_NAME.get(data.get("scene") or "")
            same = scene is not None and scene.payload[4:] == frame[4:]
            return Effect(frame, scene.name if same and scene else None)
        case "palette":
            return Palette(_colours(data["colours"]), bool(data["ordered"]))
        case "pattern":
            return Pattern(
                tuple(_colours(frame) for frame in data["frames"]),
                int(data["animation"]),
                int(data["speed"]),
            )
        case "music":
            if int(data["mode"]) not in MUSIC_MODES_BY_ID:
                return None
            return Music(int(data["mode"]), _colours(data["colours"]), int(data["sensitivity"]))
    return None

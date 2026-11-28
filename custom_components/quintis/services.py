"""Entity actions: composed effect, static palette, painted pattern, music mode and raw payload."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv, service
import voluptuous as vol

from .const import (
    DEFAULT_BRIGHTNESS,
    DEFAULT_SENSITIVITY,
    DEFAULT_SPEED,
    DOMAIN,
    SERVICE_SEND_RAW,
    SERVICE_SET_EFFECT,
    SERVICE_SET_MUSIC_MODE,
    SERVICE_SET_PALETTE,
    SERVICE_SET_PATTERN,
)
from .effects import Mode, MusicMode, resolve_mode, resolve_music_mode
from .protocol import MAX_COLOURS, MAX_PAYLOAD, PATTERN_BULBS, Colour, Direction, Paragraph

# The 247-byte MTU binds before the 254-byte frame limit: 6 frames fit, 7 do not.
MAX_PATTERN_FRAMES = 6

ORDER_RANDOM = "random"
ORDER_ORDERED = "ordered"
ORDERS = (ORDER_RANDOM, ORDER_ORDERED)

ATTR_MODE = "mode"
ATTR_COLORS = "colors"
ATTR_SPEED = "speed"
ATTR_BRIGHTNESS = "brightness"
ATTR_DIRECTION = "direction"
ATTR_PARAGRAPH = "paragraph"
ATTR_TAIL = "tail"
ATTR_DENSITY = "density"
ATTR_OPT = "opt"
ATTR_FORCE = "force"
ATTR_SENSITIVITY = "sensitivity"
ATTR_ORDER = "order"
ATTR_BACKGROUND = "background"
ATTR_FRAMES = "frames"
ATTR_ANIMATION = "animation"
ATTR_PAYLOAD = "payload"
ATTR_CMD = "cmd"
ATTR_LISTEN = "listen"

DIRECTIONS = {
    "forward": Direction.FORWARD,
    "reverse": Direction.REVERSE,
    "both": Direction.BOTH,
}
PARAGRAPHS = {
    "single_hop": Paragraph.SINGLE_HOP,
    "circulation": Paragraph.CIRCULATION,
    "multi_step": Paragraph.MULTI_STEP,
}


def _int_range(low: int, high: int) -> vol.All:
    return vol.All(vol.Coerce(float), vol.Range(low, high), lambda value: int(round(value)))


_COLOUR_FIELDS = vol.Schema(
    {
        vol.Optional("hue"): _int_range(0, 360),
        vol.Optional("saturation"): _int_range(0, 100),
        vol.Optional("value"): _int_range(0, 100),
        vol.Optional("warm"): _int_range(0, 100),
    }
)


def colour(value: Any) -> Colour:
    """Validate one colour.

    Hue defaults to 0. Saturation defaults to 100 when hue is given and to 0
    otherwise, so `{value: 0}` is the all-zero unlit slot. Value defaults to
    100, except for a colour that gives only `warm`, which is the warm channel
    alone.
    """
    data = _COLOUR_FIELDS(value)
    if not data:
        raise vol.Invalid("a colour needs at least one of hue, saturation, value or warm")
    warm_only = data.keys() == {"warm"}
    return Colour(
        hue=data.get("hue", 0) % 360,
        saturation=data.get("saturation", 100 if "hue" in data else 0),
        value=data.get("value", 0 if warm_only else 100),
        warm=data.get("warm", 0),
    )


def mode(value: Any) -> Mode:
    """Validate a mode given by byte, name, key or hex ID."""
    if not isinstance(value, (int, str)) or isinstance(value, bool):
        raise vol.Invalid(f"unknown effect mode {value!r}")
    try:
        return resolve_mode(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def music_mode(value: Any) -> MusicMode:
    """Validate a music mode given by number 1-6, name or key."""
    if not isinstance(value, (int, str)) or isinstance(value, bool):
        raise vol.Invalid(f"unknown music mode {value!r}")
    try:
        return resolve_music_mode(value)
    except ValueError as err:
        raise vol.Invalid(str(err)) from err


def hex_payload(value: Any) -> bytes:
    """Validate a hex string; spaces are ignored."""
    try:
        data = bytes.fromhex(cv.string(value).replace(" ", ""))
    except ValueError as err:
        raise vol.Invalid("payload must be hex") from err
    if not data:
        raise vol.Invalid("payload is empty")
    return data


def _colour_list(low: int, high: int | None) -> vol.All:
    return vol.All(cv.ensure_list, [colour], vol.Length(min=low, max=high))


SET_EFFECT_SCHEMA = {
    vol.Required(ATTR_MODE): mode,
    vol.Required(ATTR_COLORS): _colour_list(1, MAX_COLOURS),
    vol.Optional(ATTR_SPEED): _int_range(1, 100),
    vol.Optional(ATTR_BRIGHTNESS, default=DEFAULT_BRIGHTNESS): _int_range(1, 100),
    vol.Optional(ATTR_DIRECTION): vol.All(vol.In(DIRECTIONS), DIRECTIONS.get),
    vol.Optional(ATTR_PARAGRAPH): vol.All(vol.In(PARAGRAPHS), PARAGRAPHS.get),
    vol.Exclusive(ATTR_TAIL, "opt"): _int_range(1, 5),
    vol.Exclusive(ATTR_DENSITY, "opt"): _int_range(1, 100),
    vol.Exclusive(ATTR_OPT, "opt"): _int_range(0, 255),
    vol.Optional(ATTR_BACKGROUND): colour,
    vol.Optional(ATTR_FORCE, default=False): cv.boolean,
}

SET_PALETTE_SCHEMA = {
    vol.Required(ATTR_COLORS): _colour_list(1, MAX_COLOURS),
    vol.Optional(ATTR_BRIGHTNESS, default=DEFAULT_BRIGHTNESS): _int_range(1, 100),
    vol.Optional(ATTR_ORDER, default=ORDER_RANDOM): vol.In(ORDERS),
}

SET_PATTERN_SCHEMA = {
    vol.Required(ATTR_FRAMES): vol.All(
        cv.ensure_list,
        [_colour_list(PATTERN_BULBS, PATTERN_BULBS)],
        vol.Length(min=1, max=MAX_PATTERN_FRAMES),
    ),
    vol.Optional(ATTR_ANIMATION, default=0): vol.All(vol.Coerce(int), vol.In((0, 1))),
    vol.Optional(ATTR_SPEED, default=DEFAULT_SPEED): _int_range(1, 100),
}

SET_MUSIC_MODE_SCHEMA = {
    vol.Required(ATTR_MODE): music_mode,
    vol.Optional(ATTR_COLORS): _colour_list(1, MAX_COLOURS),
    vol.Optional(ATTR_BRIGHTNESS, default=DEFAULT_BRIGHTNESS): _int_range(1, 100),
    vol.Optional(ATTR_SENSITIVITY, default=DEFAULT_SENSITIVITY): _int_range(1, 100),
}

SEND_RAW_SCHEMA = {
    vol.Required(ATTR_PAYLOAD): vol.All(hex_payload, vol.Length(max=MAX_PAYLOAD)),
    vol.Optional(ATTR_CMD, default=0x0A): _int_range(0, 255),
    vol.Optional(ATTR_LISTEN, default=1.0): vol.All(vol.Coerce(float), vol.Range(0, 10)),
    vol.Optional(ATTR_FORCE, default=False): cv.boolean,
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the light entity actions."""
    for name, schema, func, response in (
        (SERVICE_SET_EFFECT, SET_EFFECT_SCHEMA, "async_set_effect", SupportsResponse.NONE),
        (SERVICE_SET_PALETTE, SET_PALETTE_SCHEMA, "async_set_palette", SupportsResponse.NONE),
        (SERVICE_SET_PATTERN, SET_PATTERN_SCHEMA, "async_set_pattern", SupportsResponse.NONE),
        (
            SERVICE_SET_MUSIC_MODE,
            SET_MUSIC_MODE_SCHEMA,
            "async_set_music_mode",
            SupportsResponse.NONE,
        ),
        (SERVICE_SEND_RAW, SEND_RAW_SCHEMA, "async_send_raw", SupportsResponse.OPTIONAL),
    ):
        service.async_register_platform_entity_service(
            hass,
            DOMAIN,
            name,
            entity_domain=LIGHT_DOMAIN,
            schema=schema,
            func=func,
            supports_response=response,
        )

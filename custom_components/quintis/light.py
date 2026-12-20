"""Light entity for Quintis LED Lights on a Zengge IOTBT controller."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData, RestoreEntity

from . import program, protocol
from .const import DOMAIN
from .effects import (
    BACKGROUND,
    DENSITY,
    DIRECTION,
    DIRECTIONS,
    MODES_BY_ID,
    MUSIC_MODES_BY_ID,
    PARAGRAPH,
    SCENE_NAMES,
    SCENES,
    SCENES_BY_NAME,
    SPEED,
    TAIL,
    Mode,
    MusicMode,
    Scene,
)
from .entity import IotbtEntity
from .program import DEFAULT_COLOURS, Effect, Music, Palette, Pattern, Solid, White
from .protocol import BLACK, Colour, Direction, Paragraph

if TYPE_CHECKING:
    from . import IotbtConfigEntry

PARALLEL_UPDATES = 1


def _pct(brightness: int) -> int:
    return max(1, min(100, round(brightness * 100 / 255)))


def _ha_brightness(pct: int) -> int:
    return max(1, round(pct * 255 / 100))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotbtConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the light for a config entry."""
    async_add_entities([IotbtLight(entry)])


class IotbtLight(IotbtEntity, RestoreEntity, LightEntity):
    """The light string. State is pushed while connected and optimistic otherwise.

    It also stores what Home Assistant last sent, which the coordinator
    restores after a restart.
    """

    _attr_name = None
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = SCENE_NAMES

    def __init__(self, entry: IotbtConfigEntry) -> None:
        super().__init__(entry)
        self._attr_supported_color_modes = (
            {ColorMode.HS, ColorMode.WHITE}
            if entry.runtime_data.product.warm_white
            else {ColorMode.HS}
        )

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.is_on

    @property
    def brightness(self) -> int | None:
        pct = self.coordinator.pct
        return _ha_brightness(pct) if pct else None

    @property
    def color_mode(self) -> ColorMode:
        content = self.coordinator.content
        if content is not None and content.program == program.PROGRAM_WHITE:
            return ColorMode.WHITE
        return ColorMode.HS

    @property
    def hs_color(self) -> tuple[float, float] | None:
        return self.coordinator.hs

    @property
    def effect(self) -> str | None:
        content = self.coordinator.content if self.coordinator.fresh else None
        return content.scene if content is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        content = self.coordinator.content if self.coordinator.fresh else None
        if content is None:
            return None
        attributes: dict[str, Any] = {"program": content.program}
        if content.mode_id is not None:
            mode = MODES_BY_ID.get(content.mode_id)
            attributes["effect_mode"] = mode.key if mode else f"0x{content.mode_id:02X}"
            attributes["effect_speed"] = content.speed
        if content.music_mode is not None:
            music = MUSIC_MODES_BY_ID.get(content.music_mode)
            attributes["music_mode"] = music.key if music else content.music_mode
        return attributes

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return RestoredExtraData(self.coordinator.stored())

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_extra_data()) is not None:
            self.coordinator.async_restore(last.as_dict())

    async def async_update(self) -> None:
        """Query the controller; used by `homeassistant.update_entity`."""
        await self.coordinator.async_refresh()

    # Light API

    async def async_turn_on(self, **kwargs: Any) -> None:
        coordinator = self.coordinator
        pct = _pct(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
        if (name := kwargs.get(ATTR_EFFECT)) is not None:
            scene = SCENES_BY_NAME.get(name)
            if scene is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_effect",
                    translation_placeholders={"effect": str(name)},
                )
            await coordinator.async_show(
                program.content(Effect(scene.payload, scene.name)),
                pct or coordinator.pct or scene.brightness,
            )
        elif ATTR_HS_COLOR in kwargs:
            hue, saturation = kwargs[ATTR_HS_COLOR]
            await coordinator.async_show(
                program.content(Solid(round(hue) % 360, round(saturation))),
                pct or coordinator.pct or 100,
            )
        elif ATTR_WHITE in kwargs:
            await coordinator.async_show(program.content(White()), _pct(kwargs[ATTR_WHITE]))
        elif pct is not None:
            await coordinator.async_brightness(pct)
        else:
            await coordinator.async_power(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_power(False)

    # Entity actions

    async def async_set_effect(
        self,
        mode: Mode,
        colors: Sequence[Colour],
        brightness: int,
        force: bool = False,
        speed: int | None = None,
        direction: Direction | None = None,
        paragraph: Paragraph | None = None,
        tail: int | None = None,
        density: int | None = None,
        opt: int | None = None,
        background: Colour | None = None,
    ) -> None:
        given = {
            SPEED: speed,
            DIRECTION: direction,
            PARAGRAPH: paragraph,
            TAIL: tail,
            DENSITY: density,
            BACKGROUND: background,
        }
        hidden = [
            name for name, value in given.items() if value is not None and name not in mode.controls
        ]
        if hidden and not force:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unsupported_controls",
                translation_placeholders={"mode": mode.key, "controls": ", ".join(hidden)},
            )
        frame = protocol.effect(
            mode.id,
            colors,
            brightness=brightness,
            speed=mode.default_speed if speed is None else speed,
            opt=next(
                value for value in (tail, density, opt, mode.default_opt) if value is not None
            ),
            direction=direction or Direction.FORWARD,
            paragraph=paragraph or Paragraph.SINGLE_HOP,
            background=background or BLACK,
        )
        await self.coordinator.async_show(program.content(Effect(frame)), brightness)

    async def async_set_palette(
        self, colors: Sequence[Colour], brightness: int, order: str
    ) -> None:
        ordered = order == "ordered"
        if ordered and len(colors) > protocol.MAX_ORDERED_COLOURS:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="ordered_palette_colors"
            )
        await self.coordinator.async_show(
            program.content(Palette(tuple(colors), ordered)), brightness
        )

    async def async_set_pattern(
        self, frames: Sequence[Sequence[Colour]], animation: int, speed: int
    ) -> None:
        # A pattern has no brightness byte that is understood, so brightness stays as it was.
        await self.coordinator.async_show_pattern(
            Pattern(tuple(tuple(frame) for frame in frames), animation, speed)
        )

    async def async_set_music_mode(
        self,
        mode: MusicMode,
        brightness: int,
        sensitivity: int,
        colors: Sequence[Colour] | None = None,
    ) -> None:
        spec = Music(mode.id, tuple(colors or DEFAULT_COLOURS), sensitivity)
        await self.coordinator.async_show(program.content(spec), brightness)

    async def async_get_scenes(self) -> dict[str, Any]:
        """Describe the built-in scenes as they play, decoded from their payloads. Sends nothing."""
        return {"scenes": [_describe_scene(scene) for scene in SCENES]}

    async def async_send_raw(
        self, payload: bytes, cmd: int, listen: float, force: bool = False
    ) -> dict[str, Any]:
        if cmd in protocol.PAIRING_COMMANDS and not force:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="pairing_command",
                translation_placeholders={"cmd": f"0x{cmd:02X}"},
            )
        replies = await self.coordinator.async_guard(
            self.coordinator.device.send_raw(payload, cmd=cmd, listen=listen)
        )
        return {
            "replies": [
                {
                    "seq": reply.seq,
                    "cmd": reply.cmd,
                    "code": reply.code,
                    "payload": reply.payload.hex().upper()
                    if isinstance(reply.payload, bytes)
                    else reply.payload,
                    "raw": reply.raw.hex().upper(),
                }
                for reply in replies
            ]
        }


def _colour(colour: Colour) -> dict[str, int]:
    return {
        "hue": colour.hue,
        "saturation": colour.saturation,
        "value": colour.value,
        "warm": colour.warm,
    }


def _describe_scene(scene: Scene) -> dict[str, Any]:
    """A scene's name, category, mode key, speed, direction, background and colours."""
    frame = protocol.parse_effect(scene.payload)
    mode = MODES_BY_ID.get(frame.mode)
    direction = next((key for key, value in DIRECTIONS.items() if value == frame.direction), None)
    return {
        "name": scene.name,
        "category": scene.category,
        "mode": mode.key if mode else f"0x{frame.mode:02X}",
        "speed": frame.speed,
        "direction": direction,
        "background": _colour(frame.background),
        "colors": [_colour(colour) for colour in frame.colours],
    }

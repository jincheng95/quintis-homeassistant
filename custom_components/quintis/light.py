"""Light entity for Quintis LED Lights on a Zengge IOTBT controller."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, CONNECTABLE, BluetoothCallbackMatcher
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import protocol
from .const import DOMAIN
from .device import FrameTooLongError, IotbtError, NoReplyError, UploadRejectedError
from .effects import (
    BACKGROUND,
    DENSITY,
    DIRECTION,
    MODES_BY_ID,
    MUSIC_MODES_BY_ID,
    PARAGRAPH,
    SCENE_NAMES,
    SCENES_BY_NAME,
    SPEED,
    TAIL,
    Mode,
    MusicMode,
    Scene,
)
from .protocol import BLACK, Colour, DeviceState, Direction, Paragraph

if TYPE_CHECKING:
    from . import IotbtConfigEntry

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

PROGRAM_SOLID = "solid"
PROGRAM_WHITE = "white"
PROGRAM_PALETTE = "palette"
PROGRAM_EFFECT = "effect"
PROGRAM_PATTERN = "pattern"
PROGRAM_MUSIC = "music"
PROGRAM_CAROUSEL = "carousel"

# How long after a command an older state notify may still arrive.
SETTLE_SECONDS = 2.0

# The app's default music palette.
MUSIC_COLOURS = tuple(Colour(hue, 100, 100) for hue in (0, 300, 240, 180, 120, 60))


def _any_state(state: DeviceState) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class _Content:
    """What the string is showing, and how to rebuild it at another brightness.

    `build` is None when the brightness cannot be changed without new input.
    `expect` recognises the state block this content draws.
    """

    program: str
    build: Callable[[int], bytes] | None
    expect: Callable[[DeviceState], bool] = _any_state
    hs: tuple[float, float] | None = None
    mode_id: int | None = None
    speed: int | None = None
    scene: str | None = None
    music_mode: int | None = None


@dataclass(frozen=True, slots=True)
class _Plan:
    """A command decided once the link is up: what to write, and the state it leads to."""

    payloads: list[bytes]
    expect: Callable[[DeviceState], bool]
    is_on: bool
    content: _Content | None = None
    pct: int | None = None


def _pct(brightness: int) -> int:
    return max(1, min(100, round(brightness * 100 / 255)))


def _ha_brightness(pct: int) -> int:
    return max(1, round(pct * 255 / 100))


def _hs(colour: Colour) -> tuple[float, float]:
    return (float(colour.hue), float(colour.saturation))


def _is_solid(state: DeviceState) -> bool:
    return state.is_solid


def _effect_expect(mode_id: int) -> Callable[[DeviceState], bool]:
    return lambda state: state.is_effect and state.fx == mode_id


def _solid(hue: int, saturation: int) -> _Content:
    return _Content(
        PROGRAM_SOLID,
        lambda pct: protocol.solid(Colour(hue=hue, saturation=saturation, value=pct)),
        _is_solid,
        hs=(float(hue), float(saturation)),
    )


_WHITE = _Content(PROGRAM_WHITE, protocol.warm_white, _is_solid)


def _scene(scene: Scene) -> _Content:
    return _Content(
        PROGRAM_EFFECT,
        lambda pct: protocol.with_brightness(scene.payload, pct),
        _effect_expect(scene.mode),
        hs=_hs(Colour.decode(scene.payload[16:21])),
        mode_id=scene.mode,
        speed=scene.speed,
        scene=scene.name,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotbtConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the light for a config entry."""
    async_add_entities([IotbtLight(entry)])


class IotbtLight(LightEntity):
    """The light string. State is pushed while connected and optimistic otherwise."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = SCENE_NAMES

    def __init__(self, entry: IotbtConfigEntry) -> None:
        data = entry.runtime_data
        self._entry = entry
        self._device = data.device
        self._address = data.device.address
        self._content: _Content | None = None
        self._expectation: tuple[float, Callable[[DeviceState], bool]] | None = None
        self._attr_unique_id = self._address
        self._attr_supported_color_modes = (
            {ColorMode.HS, ColorMode.WHITE} if data.product.warm_white else {ColorMode.HS}
        )
        self._attr_color_mode = ColorMode.HS
        self._attr_device_info = DeviceInfo(
            connections={(dr.CONNECTION_BLUETOOTH, self._address)},
            name=entry.title,
            manufacturer="Zengge",
            model=data.product.model,
            model_id=f"0x{data.product.product_id:02X}",
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        content = self._content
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

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._device.register_callback(self._async_handle_state))
        self.async_on_remove(self._device.register_connect_callback(self._async_new_link))
        self.async_on_remove(
            bluetooth.async_track_unavailable(
                self.hass, self._async_unavailable, self._address, connectable=True
            )
        )
        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._async_advert,
                BluetoothCallbackMatcher({ADDRESS: self._address, CONNECTABLE: True}),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        self._entry.async_create_background_task(
            self.hass, self._async_initial_refresh(), f"{DOMAIN} initial state {self._address}"
        )

    async def _async_initial_refresh(self) -> None:
        try:
            await self._device.refresh_state()
        except (BleakError, IotbtError) as err:
            _LOGGER.debug("%s: initial state query failed: %s", self._address, err)

    async def async_update(self) -> None:
        """Query the controller; used by `homeassistant.update_entity`."""
        await self._guard(self._device.refresh_state())

    # Light API

    async def async_turn_on(self, **kwargs: Any) -> None:
        pct = _pct(kwargs[ATTR_BRIGHTNESS]) if ATTR_BRIGHTNESS in kwargs else None
        if (name := kwargs.get(ATTR_EFFECT)) is not None:
            scene = SCENES_BY_NAME.get(name)
            if scene is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_effect",
                    translation_placeholders={"effect": str(name)},
                )
            await self._show(_scene(scene), pct or self._current_pct() or scene.brightness)
        elif ATTR_HS_COLOR in kwargs:
            hue, saturation = kwargs[ATTR_HS_COLOR]
            await self._show(
                _solid(round(hue) % 360, round(saturation)), pct or self._current_pct() or 100
            )
        elif ATTR_WHITE in kwargs:
            await self._show(_WHITE, _pct(kwargs[ATTR_WHITE]))
        elif pct is not None:
            await self._command(lambda: self._brightness_plan(pct))
        else:
            await self._command(
                lambda: _Plan([protocol.power(True)], lambda state: state.is_on, True)
            )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._command(
            lambda: _Plan([protocol.power(False)], lambda state: not state.is_on, False)
        )

    def _brightness_plan(self, pct: int) -> _Plan:
        """Rebuild what the string shows now, as the fresh connection reported it."""
        content = self._content
        power = [] if self.is_on else [protocol.power(True)]
        if content is not None and content.build is not None:
            return _Plan(
                [*power, content.build(pct)],
                lambda state: state.is_on and content.expect(state),
                True,
                content,
                pct,
            )
        if not self.is_on:
            # Switching on keeps the running program; its brightness cannot be rebuilt.
            _LOGGER.debug("%s: brightness ignored, the running program is unknown", self._address)
            return _Plan(power, lambda state: state.is_on, True)
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="brightness_unknown_content"
        )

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
        speed = mode.default_speed if speed is None else speed
        payload = protocol.effect(
            mode.id,
            colors,
            brightness=brightness,
            speed=speed,
            opt=next(
                value for value in (tail, density, opt, mode.default_opt) if value is not None
            ),
            direction=direction or Direction.FORWARD,
            paragraph=paragraph or Paragraph.SINGLE_HOP,
            background=background or BLACK,
        )
        content = _Content(
            PROGRAM_EFFECT,
            lambda pct: protocol.with_brightness(payload, pct),
            _effect_expect(mode.id),
            hs=_hs(colors[0]),
            mode_id=mode.id,
            speed=speed,
        )
        await self._show(content, brightness)

    async def async_set_palette(
        self, colors: Sequence[Colour], brightness: int, order: str
    ) -> None:
        if order == "ordered":
            if len(colors) > protocol.MAX_ORDERED_COLOURS:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="ordered_palette_colors"
                )
            content = _Content(
                PROGRAM_PALETTE,
                lambda pct: protocol.ordered_palette(colors, pct),
                lambda state: state.is_ordered_palette,
                hs=_hs(colors[0]),
            )
        else:
            content = _Content(
                PROGRAM_PALETTE,
                lambda pct: protocol.static_palette(colors, pct),
                lambda state: state.is_palette,
                hs=_hs(colors[0]),
            )
        await self._show(content, brightness)

    async def async_set_pattern(
        self, frames: Sequence[Sequence[Colour]], animation: int, speed: int
    ) -> None:
        def expect(state: DeviceState) -> bool:
            return (
                state.is_on and state.is_pattern and state.fx == animation and state.speed == speed
            )

        # The pattern has no brightness byte that is understood, so brightness stays as it was.
        content = _Content(PROGRAM_PATTERN, None, expect, hs=_hs(frames[0][0]), speed=speed)
        await self._command(
            lambda: _Plan([] if self.is_on else [protocol.power(True)], expect, True)
        )
        try:
            await self._guard(self._device.upload_pattern(frames, animation=animation, speed=speed))
        except HomeAssistantError:
            self._expectation = None
            raise
        self._set_content(content, None)
        self.async_write_ha_state()

    async def async_set_music_mode(
        self,
        mode: MusicMode,
        brightness: int,
        sensitivity: int,
        colors: Sequence[Colour] | None = None,
    ) -> None:
        colours = tuple(colors or MUSIC_COLOURS)
        content = _Content(
            PROGRAM_MUSIC,
            lambda pct: protocol.music(mode.id, colours, brightness=pct, sensitivity=sensitivity),
            lambda state: state.is_music and state.fx == mode.id,
            hs=_hs(colours[0]),
            music_mode=mode.id,
        )
        await self._show(content, brightness)

    async def async_send_raw(
        self, payload: bytes, cmd: int, listen: float, force: bool = False
    ) -> dict[str, Any]:
        if cmd in protocol.PAIRING_COMMANDS and not force:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="pairing_command",
                translation_placeholders={"cmd": f"0x{cmd:02X}"},
            )
        replies = await self._guard(self._device.send_raw(payload, cmd=cmd, listen=listen))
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

    # State

    async def _show(self, content: _Content, pct: int) -> None:
        build = content.build
        assert build is not None

        def plan() -> _Plan:
            power = [] if self.is_on else [protocol.power(True)]
            return _Plan(
                [*power, build(pct)],
                lambda state: state.is_on and content.expect(state),
                True,
                content,
                pct,
            )

        await self._command(plan)

    def _current_pct(self) -> int | None:
        return _pct(self._attr_brightness) if self._attr_brightness else None

    def _set_content(self, content: _Content, pct: int | None) -> None:
        self._content = content
        if pct is not None:
            self._attr_brightness = _ha_brightness(pct)
        if content.program == PROGRAM_WHITE:
            self._attr_color_mode = ColorMode.WHITE
        else:
            self._attr_color_mode = ColorMode.HS
            if content.hs is not None:
                self._attr_hs_color = content.hs
        self._attr_effect = content.scene

    @callback
    def _async_new_link(self) -> None:
        # A fresh connection's state reply is newer than any earlier command.
        self._expectation = None

    @callback
    def _async_handle_state(self, state: DeviceState) -> None:
        if self._expectation is not None:
            until, check = self._expectation
            if check(state) or self.hass.loop.time() >= until:
                self._expectation = None
            else:
                _LOGGER.debug("%s: ignored state older than the last command", self._address)
                return
        self._attr_is_on = state.is_on
        colour = state.colour
        current = self._content
        if state.is_solid:
            if colour.value == 0 and colour.warm > 0:
                self._set_content(_WHITE, colour.warm)
            else:
                self._set_content(_solid(colour.hue, colour.saturation), max(colour.value, 1))
        elif state.is_palette or state.is_ordered_palette:
            if current is None or current.program != PROGRAM_PALETTE or not current.expect(state):
                self._set_content(_Content(PROGRAM_PALETTE, None, hs=_hs(colour)), None)
        elif state.is_pattern:
            if current is None or current.program != PROGRAM_PATTERN or not current.expect(state):
                self._set_content(
                    _Content(PROGRAM_PATTERN, None, hs=_hs(colour), speed=state.speed), None
                )
        elif state.is_music:
            if current is None or current.music_mode != state.fx:
                self._set_content(
                    _Content(PROGRAM_MUSIC, None, hs=_hs(colour), music_mode=state.fx), None
                )
        elif state.is_carousel:
            self._set_content(
                _Content(
                    PROGRAM_CAROUSEL, None, hs=_hs(colour), mode_id=state.fx, speed=state.speed
                ),
                None,
            )
        elif state.is_effect:
            if (
                current is None
                or current.program != PROGRAM_EFFECT
                or current.mode_id != state.fx
                or current.speed != state.speed
            ):
                # Changed elsewhere: the mode and speed are known, the colours are not.
                current = _Content(
                    PROGRAM_EFFECT,
                    None,
                    _effect_expect(state.fx),
                    hs=_hs(colour),
                    mode_id=state.fx,
                    speed=state.speed,
                )
            self._set_content(current, None)
        self.async_write_ha_state()

    @callback
    def _async_unavailable(self, service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        self._attr_available = False
        self.async_write_ha_state()

    @callback
    def _async_advert(
        self, service_info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        if not self._attr_available:
            self._attr_available = True
            self.async_write_ha_state()

    async def _command(self, plan: Callable[[], _Plan]) -> None:
        """Decide and write a command once the link is up, then apply its state.

        `plan` runs after a cold link's state reply has been applied, so it sees
        what the string shows now. Until the command settles, state that the
        plan's `expect` rejects is older and ignored.
        """
        planned: list[_Plan] = []

        def build() -> list[bytes]:
            decided = plan()
            self._expectation = (self.hass.loop.time() + SETTLE_SECONDS, decided.expect)
            planned.append(decided)
            return decided.payloads

        try:
            await self._guard(self._device.write_built(build))
        except HomeAssistantError:
            self._expectation = None
            raise
        decided = planned[-1]
        self._attr_is_on = decided.is_on
        if decided.content is not None:
            self._set_content(decided.content, decided.pct)
        self.async_write_ha_state()

    async def _guard(self, operation: Any) -> Any:
        try:
            return await operation
        except FrameTooLongError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="frame_too_long",
                translation_placeholders={"error": str(err)},
            ) from err
        except UploadRejectedError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="upload_rejected",
                translation_placeholders={"name": self._device.name},
            ) from err
        except NoReplyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_reply",
                translation_placeholders={"name": self._device.name},
            ) from err
        except (BleakError, IotbtError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={"name": self._device.name, "error": str(err)},
            ) from err

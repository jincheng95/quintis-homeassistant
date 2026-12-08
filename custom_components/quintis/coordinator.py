"""Shared state and command path for one controller.

Every entity of a config entry reads this object and writes through it. Commands
are planned once the link is up, so they see what a fresh connection reports.
Until a command settles, state that its `expect` rejects is older and ignored.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
import logging
from typing import Any

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, CONNECTABLE, BluetoothCallbackMatcher
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import program, protocol
from .const import DEFAULT_BRIGHTNESS, DOMAIN
from .device import FrameTooLongError, IotbtDevice, IotbtError, NoReplyError, UploadRejectedError
from .effects import SPEED, Mode, MusicMode
from .program import Content, Effect, Music, Pattern
from .protocol import Colour, DeviceState, EffectFrame

_LOGGER = logging.getLogger(__name__)

# How long after a command an older state notify may still arrive.
SETTLE_SECONDS = 2.0


@dataclass(frozen=True, slots=True)
class Plan:
    """A command decided once the link is up: what to write, and the state it leads to."""

    payloads: list[bytes]
    expect: Callable[[DeviceState], bool]
    is_on: bool
    content: Content | None = None
    pct: int | None = None


class IotbtCoordinator:
    """Program, power and brightness of one string, and the only path that writes to it.

    `colours` are the colours Home Assistant last sent in an effect, palette or
    music program. They outlive a change made elsewhere and seed a mode change.
    `fresh` is False until a state report or a command since start; until then
    `content` is restored from storage and reported values read unknown.
    """

    def __init__(self, hass: HomeAssistant, device: IotbtDevice) -> None:
        self.hass = hass
        self.device = device
        self.available = True
        self.is_on: bool | None = None
        self.content: Content | None = None
        self.pct: int | None = None
        self.hs: tuple[float, float] | None = None
        self.colours: tuple[Colour, ...] | None = None
        self.fresh = False
        self._expectation: tuple[float, Callable[[DeviceState], bool]] | None = None
        self._listeners: list[Callable[[], None]] = []

    # Listeners and subscriptions

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(update)

        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @callback
    def _async_notify(self) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Follow the controller's state reports and adverts until the returned call."""
        address = self.device.address
        removers = [
            self.device.register_callback(self._async_handle_state),
            self.device.register_connect_callback(self._async_new_link),
            bluetooth.async_track_unavailable(
                self.hass, self._async_unavailable, address, connectable=True
            ),
            bluetooth.async_register_callback(
                self.hass,
                self._async_advert,
                BluetoothCallbackMatcher({ADDRESS: address, CONNECTABLE: True}),
                bluetooth.BluetoothScanningMode.PASSIVE,
            ),
        ]

        def stop() -> None:
            for remove in removers:
                remove()

        return stop

    async def async_initial_refresh(self) -> None:
        try:
            await self.device.refresh_state()
        except (BleakError, IotbtError) as err:
            _LOGGER.debug("%s: initial state query failed: %s", self.device.address, err)

    async def async_refresh(self) -> None:
        await self.async_guard(self.device.refresh_state())

    # Restore

    def stored(self) -> dict[str, Any]:
        """What Home Assistant last sent, for restoring after a restart."""
        spec = self.content.spec if self.content is not None else None
        return {
            "spec": None if spec is None else program.dump(spec),
            "pct": self.pct,
            "colours": None if self.colours is None else program.dump_colours(self.colours),
        }

    @callback
    def async_restore(self, data: Mapping[str, Any]) -> None:
        """Seed state from `stored` output while the controller has not reported yet.

        The first state report keeps the restored program only if it matches.
        """
        if self.content is not None:
            return
        if (colours := program.load_colours(data.get("colours"))) is not None:
            self.colours = colours
        pct = data.get("pct")
        if isinstance(pct, int) and 1 <= pct <= 100:
            self.pct = pct
        if isinstance(stored := data.get("spec"), Mapping) and (spec := program.load(stored)):
            self._set_content(program.content(spec), None)
        self._async_notify()

    # Queries for the entities

    def sent_effect(self) -> EffectFrame | None:
        """The fields of the running effect, if Home Assistant sent it."""
        spec = self.content.spec if self.content is not None else None
        return spec.fields if isinstance(spec, Effect) else None

    def sent_music(self) -> Music | None:
        spec = self.content.spec if self.content is not None else None
        return spec if isinstance(spec, Music) else None

    def effect_control_applies(self, control: str) -> bool:
        """Whether the running effect was sent by Home Assistant and its mode offers `control`."""
        content = self.content
        if content is None or not isinstance(content.spec, Effect):
            return False
        mode = content.effect_mode
        return mode is not None and control in mode.controls

    def speed_applies(self) -> bool:
        content = self.content
        return self.effect_control_applies(SPEED) or (
            content is not None and isinstance(content.spec, Pattern)
        )

    # Commands

    async def async_show(self, content: Content, pct: int) -> None:
        await self.async_command(lambda: self._show_plan(content, pct))

    async def async_power(self, on: bool) -> None:
        await self.async_command(
            lambda: Plan([protocol.power(on)], lambda state: state.is_on == on, on)
        )

    async def async_brightness(self, pct: int) -> None:
        await self.async_command(lambda: self._brightness_plan(pct))

    async def async_show_pattern(self, spec: Pattern) -> None:
        await self._upload_pattern(lambda: spec)

    async def _upload_pattern(self, decide: Callable[[], Pattern]) -> None:
        """Power on if needed, then upload the pattern `decide` returns once the link is up."""
        decided: list[Content] = []

        def plan() -> Plan:
            content = program.content(decide())
            decided.append(content)
            return Plan(
                [] if self.is_on else [protocol.power(True)],
                lambda state: state.is_on and content.expect(state),
                True,
            )

        await self.async_command(plan)
        content = decided[-1]
        spec = content.spec
        assert isinstance(spec, Pattern)
        try:
            await self.async_guard(
                self.device.upload_pattern(spec.frames, animation=spec.animation, speed=spec.speed)
            )
        except HomeAssistantError:
            self._expectation = None
            raise
        self._set_content(content, None)
        self._async_notify()

    async def async_set_speed(self, speed: int) -> None:
        """Resend the running effect or pattern at `speed`."""
        self._require(self.speed_applies(), SPEED)
        if self.content is None or not isinstance(self.content.spec, Pattern):
            await self.async_set_effect_control(SPEED, speed=speed)
            return

        def decide() -> Pattern:
            spec = self.content.spec if self.content is not None else None
            self._require(isinstance(spec, Pattern), SPEED)
            assert isinstance(spec, Pattern)
            return replace(spec, speed=speed)

        await self._upload_pattern(decide)

    async def async_set_effect_control(self, control: str, **fields: int) -> None:
        """Resend the running effect with `fields` changed and every other byte kept."""
        self._require(self.effect_control_applies(control), control)

        def plan() -> Plan:
            self._require(self.effect_control_applies(control), control)
            assert self.content is not None and isinstance(self.content.spec, Effect)
            spec = self.content.spec
            frame = protocol.patch_effect(spec.frame, **fields)
            # A built-in scene keeps its name only while its frame is unchanged.
            changed = Effect(frame, spec.scene if frame == spec.frame else None)
            return self._show_plan(program.content(changed), self.pct or spec.fields.brightness)

        await self.async_command(plan)

    async def async_set_sensitivity(self, sensitivity: int) -> None:
        """Resend music Home Assistant sent, at `sensitivity`."""
        self._require(self.sent_music() is not None, "sensitivity")

        def plan() -> Plan:
            spec = self.sent_music()
            self._require(spec is not None, "sensitivity")
            assert spec is not None
            changed = program.content(replace(spec, sensitivity=sensitivity))
            return self._show_plan(changed, self.pct or DEFAULT_BRIGHTNESS)

        await self.async_command(plan)

    async def async_select_effect_mode(self, mode: Mode) -> None:
        def plan() -> Plan:
            pct = self.pct or DEFAULT_BRIGHTNESS
            frame = program.effect_for_mode(mode, self.content, self.colours, pct)
            return self._show_plan(program.content(Effect(frame)), pct)

        await self.async_command(plan)

    async def async_select_music_mode(self, mode: MusicMode) -> None:
        def plan() -> Plan:
            spec = program.music_for_mode(mode, self.content, self.colours)
            return self._show_plan(program.content(spec), self.pct or DEFAULT_BRIGHTNESS)

        await self.async_command(plan)

    def _require(self, applies: bool, control: str) -> None:
        if not applies:
            _LOGGER.debug("%s: %s refused, it does not apply now", self.device.address, control)
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_unavailable"
            )

    def _show_plan(self, content: Content, pct: int) -> Plan:
        power = [] if self.is_on else [protocol.power(True)]
        return Plan(
            [*power, content.build(pct)],
            lambda state: state.is_on and content.expect(state),
            True,
            content,
            pct,
        )

    def _brightness_plan(self, pct: int) -> Plan:
        """Rebuild what the string shows now, as the fresh connection reported it."""
        content = self.content
        power = [] if self.is_on else [protocol.power(True)]
        if content is not None and content.rebuildable:
            return Plan(
                [*power, content.build(pct)],
                lambda state: state.is_on and content.expect(state),
                True,
                content,
                pct,
            )
        if not self.is_on:
            # Switching on keeps the running program; its brightness cannot be rebuilt.
            _LOGGER.debug("%s: brightness ignored, the program is unknown", self.device.address)
            return Plan(power, lambda state: state.is_on, True)
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="brightness_unknown_content"
        )

    async def async_command(self, plan: Callable[[], Plan]) -> None:
        """Decide and write a command once the link is up, then apply its state.

        `plan` runs after a cold link's state reply has been applied, so it sees
        what the string shows now. It may raise to refuse the command; nothing
        is written then.
        """
        planned: list[Plan] = []

        def build() -> list[bytes]:
            decided = plan()
            self._expectation = (self.hass.loop.time() + SETTLE_SECONDS, decided.expect)
            planned.append(decided)
            return decided.payloads

        try:
            await self.async_guard(self.device.write_built(build))
        except HomeAssistantError:
            self._expectation = None
            raise
        decided = planned[-1]
        self.fresh = True
        self.is_on = decided.is_on
        if decided.content is not None:
            self._set_content(decided.content, decided.pct)
        self._async_notify()

    async def async_guard[T](self, operation: Awaitable[T]) -> T:
        """Await a device operation, turning its errors into Home Assistant errors."""
        name = self.device.name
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
                translation_placeholders={"name": name},
            ) from err
        except NoReplyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_reply",
                translation_placeholders={"name": name},
            ) from err
        except (BleakError, IotbtError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="communication_error",
                translation_placeholders={"name": name, "error": str(err)},
            ) from err

    # State

    def _set_content(self, content: Content, pct: int | None) -> None:
        self.content = content
        if pct is not None:
            self.pct = pct
        if content.hs is not None and content.program != program.PROGRAM_WHITE:
            self.hs = content.hs
        if (colours := content.colours) is not None:
            self.colours = colours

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
                _LOGGER.debug("%s: ignored state older than the last command", self.device.address)
                return
        self.fresh = True
        self.is_on = state.is_on
        colour = state.colour
        current = self.content
        if state.is_solid:
            reported = program.reported(state)
            assert reported is not None
            white = reported.program == program.PROGRAM_WHITE
            self._set_content(reported, colour.warm if white else max(colour.value, 1))
        elif current is None or not current.expect(state):
            # Changed elsewhere: what the block reports is known, the rest is not.
            if (reported := program.reported(state)) is not None:
                self._set_content(reported, None)
        self._async_notify()

    @callback
    def _async_unavailable(self, service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        self.available = False
        self._async_notify()

    @callback
    def _async_advert(
        self, service_info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        if not self.available:
            self.available = True
            self._async_notify()

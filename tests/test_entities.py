"""Select, number and sensor entities against a fake BLE client."""

from __future__ import annotations

import asyncio

from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_EFFECT, DOMAIN as LIGHT_DOMAIN
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN, SERVICE_SET_VALUE
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SERVICE_SELECT_OPTION
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    async_mock_restore_state_shutdown_restart,
    mock_restore_cache_with_extra_data,
)

from custom_components.quintis import coordinator as coordinator_module, protocol
from custom_components.quintis.const import DOMAIN
from custom_components.quintis.effects import (
    DENSITY,
    DIRECTION,
    MODES,
    MODES_BY_KEY,
    PARAGRAPH,
    SCENES_BY_NAME,
    SPEED,
    TAIL,
)
from custom_components.quintis.program import DEFAULT_COLOURS
from custom_components.quintis.protocol import Colour, Direction, Paragraph

from .common import ADDRESS, STATE_EFFECT_1A, inject, json_reply, service_info
from .conftest import Setup

LIGHT = "light.iotbt233"
EFFECT_MODE = "select.iotbt233_effect_mode"
DIRECTION_SELECT = "select.iotbt233_direction"
PARAGRAPH_SELECT = "select.iotbt233_paragraph"
MUSIC_MODE = "select.iotbt233_music_mode"
SPEED_NUMBER = "number.iotbt233_speed"
DENSITY_NUMBER = "number.iotbt233_density"
TAIL_NUMBER = "number.iotbt233_tail"
SENSITIVITY_NUMBER = "number.iotbt233_music_sensitivity"
PROGRAM = "sensor.iotbt233_program"

EFFECT_CONTROLS = {
    SPEED_NUMBER: SPEED,
    DIRECTION_SELECT: DIRECTION,
    PARAGRAPH_SELECT: PARAGRAPH,
    DENSITY_NUMBER: DENSITY,
    TAIL_NUMBER: TAIL,
}

METEOR_COLOURS = [Colour(0, 100, 100), Colour(warm=100)]
BLUE = Colour(240, 100, 50)
MUSIC_JUMP = "EA8100008607236204010004646400000000060000000164010006"


def meteor(**changes) -> bytes:
    """The Meteor frame `send_meteor` sends, with `changes` applied."""
    fields = {
        "brightness": 70,
        "speed": 50,
        "opt": 3,
        "direction": Direction.REVERSE,
        "paragraph": Paragraph.CIRCULATION,
        "background": BLUE,
    } | changes
    return protocol.effect(0x0D, METEOR_COLOURS, **fields)


def effect_block(mode_id: int, speed: int) -> str:
    """A synthetic state block for a running effect."""
    block = bytearray.fromhex(STATE_EFFECT_1A)
    block[8], block[9] = mode_id, speed
    return block.hex().upper()


async def send_meteor(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        DOMAIN,
        "set_effect",
        {
            ATTR_ENTITY_ID: LIGHT,
            "mode": "meteor",
            "colors": [{"hue": 0}, {"warm": 100}],
            "speed": 50,
            "brightness": 70,
            "direction": "reverse",
            "tail": 3,
            "paragraph": "circulation",
            "background": {"hue": 240, "value": 50},
        },
        blocking=True,
    )


async def action(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(DOMAIN, service, {ATTR_ENTITY_ID: LIGHT, **data}, blocking=True)


async def set_number(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        NUMBER_DOMAIN, SERVICE_SET_VALUE, {ATTR_ENTITY_ID: entity_id, "value": value}, blocking=True
    )


async def select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, "option": option},
        blocking=True,
    )


def state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


def notify(setup: Setup, block: str) -> None:
    setup.client.notify(json_reply(40, protocol.CMD_STATE_NOTIFY, block))


async def test_entities_on_a_solid_colour(hass: HomeAssistant, setup: Setup) -> None:
    assert state(hass, EFFECT_MODE) == STATE_UNKNOWN
    assert state(hass, MUSIC_MODE) == STATE_UNKNOWN
    assert state(hass, PROGRAM) == "solid"
    for entity_id in (*EFFECT_CONTROLS, SENSITIVITY_NUMBER):
        assert state(hass, entity_id) == STATE_UNAVAILABLE, entity_id
    registry = er.async_get(hass)
    categories = {
        EFFECT_MODE: None,
        MUSIC_MODE: None,
        SPEED_NUMBER: None,
        DIRECTION_SELECT: EntityCategory.CONFIG,
        PARAGRAPH_SELECT: EntityCategory.CONFIG,
        DENSITY_NUMBER: EntityCategory.CONFIG,
        TAIL_NUMBER: EntityCategory.CONFIG,
        SENSITIVITY_NUMBER: EntityCategory.CONFIG,
        PROGRAM: EntityCategory.DIAGNOSTIC,
    }
    for entity_id, category in categories.items():
        entry = registry.async_get(entity_id)
        assert entry.entity_category == category, entity_id
        assert entry.unique_id == f"{ADDRESS}_{entry.translation_key}", entity_id
    assert registry.async_get(LIGHT).unique_id == ADDRESS


async def test_availability_follows_the_mode_table(hass: HomeAssistant, setup: Setup) -> None:
    for mode in MODES:
        await action(hass, "set_effect", mode=mode.key, colors=[{"hue": 0}])
        assert state(hass, EFFECT_MODE) == mode.key
        for entity_id, control in EFFECT_CONTROLS.items():
            available = state(hass, entity_id) != STATE_UNAVAILABLE
            assert available == (control in mode.controls), (mode.key, entity_id)
        assert state(hass, SENSITIVITY_NUMBER) == STATE_UNAVAILABLE
    assert set(EFFECT_CONTROLS.values()) - {DENSITY} <= MODES_BY_KEY["meteor"].controls
    assert not MODES_BY_KEY["colorful_and_always_bright"].controls


async def test_each_control_resends_the_effect_with_one_byte_changed(
    hass: HomeAssistant, setup: Setup
) -> None:
    await send_meteor(hass)
    assert setup.client.payloads[-1] == meteor()
    assert (
        float(state(hass, SPEED_NUMBER)),
        state(hass, DIRECTION_SELECT),
        state(hass, PARAGRAPH_SELECT),
        float(state(hass, TAIL_NUMBER)),
    ) == (50, "reverse", "circulation", 3)
    await set_number(hass, SPEED_NUMBER, 30)
    assert setup.client.payloads[-1] == meteor(speed=30)
    await select(hass, DIRECTION_SELECT, "both")
    assert setup.client.payloads[-1] == meteor(speed=30, direction=Direction.BOTH)
    await set_number(hass, TAIL_NUMBER, 1)
    assert setup.client.payloads[-1] == meteor(speed=30, direction=Direction.BOTH, opt=1)
    await select(hass, PARAGRAPH_SELECT, "multi_step")
    assert setup.client.payloads[-1] == meteor(
        speed=30, direction=Direction.BOTH, opt=1, paragraph=Paragraph.MULTI_STEP
    )
    light = hass.states.get(LIGHT)
    assert (light.attributes["effect_speed"], light.attributes[ATTR_BRIGHTNESS]) == (30, 178)
    assert (state(hass, DIRECTION_SELECT), float(state(hass, TAIL_NUMBER))) == ("both", 1)
    # The light rebuilds the changed frame, not the one the action sent.
    await hass.services.async_call(
        LIGHT_DOMAIN, "turn_on", {ATTR_ENTITY_ID: LIGHT, ATTR_BRIGHTNESS: 255}, blocking=True
    )
    assert setup.client.payloads[-1] == meteor(
        brightness=100, speed=30, direction=Direction.BOTH, opt=1, paragraph=Paragraph.MULTI_STEP
    )


async def test_older_notify_does_not_revert_a_speed_change(
    hass: HomeAssistant, setup: Setup
) -> None:
    await send_meteor(hass)
    await set_number(hass, SPEED_NUMBER, 60)
    notify(setup, effect_block(0x0D, 50))
    await hass.async_block_till_done()
    assert (float(state(hass, SPEED_NUMBER)), state(hass, DIRECTION_SELECT)) == (60, "reverse")
    notify(setup, effect_block(0x0D, 60))
    notify(setup, effect_block(0x0D, 60))
    await hass.async_block_till_done()
    assert (float(state(hass, SPEED_NUMBER)), state(hass, DIRECTION_SELECT)) == (60, "reverse")


async def test_density(hass: HomeAssistant, setup: Setup) -> None:
    await action(hass, "set_effect", mode="fill_breath", colors=[{"hue": 30}], density=24)
    assert float(state(hass, DENSITY_NUMBER)) == 24
    await set_number(hass, DENSITY_NUMBER, 40)
    assert setup.client.payloads[-1] == protocol.effect(
        0x13, [Colour(30, 100, 100)], brightness=100, speed=80, opt=40
    )


async def test_scene_controls_and_name(hass: HomeAssistant, setup: Setup) -> None:
    scene = SCENES_BY_NAME["Christmas1"]
    await hass.services.async_call(
        LIGHT_DOMAIN, "turn_on", {ATTR_ENTITY_ID: LIGHT, ATTR_EFFECT: "Christmas1"}, blocking=True
    )
    assert (
        state(hass, EFFECT_MODE),
        float(state(hass, SPEED_NUMBER)),
        float(state(hass, DENSITY_NUMBER)),
        state(hass, DIRECTION_SELECT),
    ) == ("asynchronous_breathing", 40, 80, STATE_UNAVAILABLE)
    # Resending the same value leaves the frame, and so the scene, unchanged.
    await set_number(hass, DENSITY_NUMBER, 80)
    assert setup.client.payloads[-1] == scene.payload
    assert hass.states.get(LIGHT).attributes[ATTR_EFFECT] == "Christmas1"
    await set_number(hass, SPEED_NUMBER, 60)
    assert setup.client.payloads[-1] == protocol.patch_effect(scene.payload, speed=60)
    light = hass.states.get(LIGHT)
    assert (light.attributes[ATTR_EFFECT], light.attributes["effect_speed"]) == (None, 60)


async def test_pattern_speed(hass: HomeAssistant, setup: Setup) -> None:
    await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6], speed=75)
    assert (float(state(hass, SPEED_NUMBER)), state(hass, PROGRAM)) == (75, "pattern")
    assert state(hass, EFFECT_MODE) == STATE_UNKNOWN
    await set_number(hass, SPEED_NUMBER, 20)
    assert setup.client.payloads[-3:] == list(
        protocol.pattern_upload([[Colour(0, 100, 100)] * 6], animation=0, speed=20)
    )
    assert float(state(hass, SPEED_NUMBER)) == 20


async def test_music_mode_and_sensitivity(hass: HomeAssistant, setup: Setup) -> None:
    await select(hass, MUSIC_MODE, "strobe")
    assert setup.client.payloads[-1] == protocol.music(
        5, DEFAULT_COLOURS, brightness=100, sensitivity=60
    )
    assert (state(hass, MUSIC_MODE), float(state(hass, SENSITIVITY_NUMBER))) == ("strobe", 60)
    assert (state(hass, PROGRAM), state(hass, EFFECT_MODE)) == ("music", STATE_UNKNOWN)
    await set_number(hass, SENSITIVITY_NUMBER, 90)
    assert setup.client.payloads[-1] == protocol.music(
        5, DEFAULT_COLOURS, brightness=100, sensitivity=90
    )
    await select(hass, MUSIC_MODE, "jump")
    assert setup.client.payloads[-1] == protocol.music(
        4, DEFAULT_COLOURS, brightness=100, sensitivity=90
    )
    assert hass.states.get(LIGHT).attributes["music_mode"] == "jump"
    for entity_id in EFFECT_CONTROLS:
        assert state(hass, entity_id) == STATE_UNAVAILABLE


async def test_effect_mode_keeps_what_both_modes_offer(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    await select(hass, EFFECT_MODE, "horse_racing")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0B,
        METEOR_COLOURS,
        brightness=70,
        speed=50,
        opt=0x64,
        direction=Direction.REVERSE,
        background=BLUE,
    )
    await select(hass, EFFECT_MODE, "fill_breath")
    assert setup.client.payloads[-1] == protocol.effect(
        0x13, METEOR_COLOURS, brightness=70, speed=50, opt=80
    )
    await select(hass, EFFECT_MODE, "colorful_and_always_bright")
    assert setup.client.payloads[-1] == protocol.effect(
        0x14, METEOR_COLOURS, brightness=70, speed=100, opt=0x64
    )
    await select(hass, EFFECT_MODE, "cover")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0F, METEOR_COLOURS, brightness=70, speed=80, opt=0x64
    )
    assert state(hass, EFFECT_MODE) == "cover"


async def test_effect_mode_colours(hass: HomeAssistant, setup: Setup) -> None:
    # Nothing sent yet: the default palette.
    await select(hass, EFFECT_MODE, "meteor")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0D, DEFAULT_COLOURS, brightness=100, speed=80, opt=5
    )
    await action(hass, "set_palette", colors=[{"hue": 120}, {"hue": 60}], brightness=40)
    await select(hass, EFFECT_MODE, "blossom")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0A, [Colour(120, 100, 100), Colour(60, 100, 100)], brightness=40, speed=80, opt=0x64
    )


async def test_effect_set_elsewhere(
    hass: HomeAssistant, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mode and speed are reported; the colours and other bytes are not."""
    monkeypatch.setattr(coordinator_module, "SETTLE_SECONDS", 0)
    await send_meteor(hass)
    notify(setup, effect_block(0x1A, 33))
    await hass.async_block_till_done()
    assert (state(hass, EFFECT_MODE), state(hass, PROGRAM)) == ("interval", "effect")
    for entity_id in EFFECT_CONTROLS:
        assert state(hass, entity_id) == STATE_UNAVAILABLE, entity_id
    sent = len(setup.client.payloads)
    # Home Assistant skips an unavailable entity; a direct call is refused.
    await set_number(hass, SPEED_NUMBER, 40)
    await select(hass, DIRECTION_SELECT, "reverse")
    coordinator = setup.entry.runtime_data.coordinator
    for call in (
        coordinator.async_set_speed(40),
        coordinator.async_set_effect_control(DIRECTION, direction=Direction.REVERSE),
        coordinator.async_set_sensitivity(40),
    ):
        with pytest.raises(ServiceValidationError) as err:
            await call
        assert err.value.translation_key == "control_unavailable"
    assert len(setup.client.payloads) == sent
    # A new mode is a fresh choice: the reported speed and the colours HA last sent.
    await select(hass, EFFECT_MODE, "meteor")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0D, METEOR_COLOURS, brightness=70, speed=33, opt=5
    )


async def test_effect_set_elsewhere_seen_on_connect(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    foreign = json_reply(1, 0x0A, STATE_EFFECT_1A)
    setup.prepare = lambda client: client.auto.__setitem__(protocol.state_query(), [foreign])
    await setup.entry.runtime_data.device.disconnect()
    assert state(hass, SPEED_NUMBER) != STATE_UNAVAILABLE
    with pytest.raises(ServiceValidationError) as err:
        await set_number(hass, SPEED_NUMBER, 40)
    assert err.value.translation_key == "control_unavailable"
    # The new link carries the clock and the state query, and nothing else.
    assert setup.client.payloads[2:] == []
    assert (state(hass, SPEED_NUMBER), state(hass, EFFECT_MODE)) == (STATE_UNAVAILABLE, "interval")


async def test_music_set_elsewhere(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, MUSIC_JUMP)
    await hass.async_block_till_done()
    assert (state(hass, MUSIC_MODE), state(hass, SENSITIVITY_NUMBER)) == ("jump", STATE_UNAVAILABLE)
    await select(hass, MUSIC_MODE, "gradient")
    assert setup.client.payloads[-1] == protocol.music(
        3, DEFAULT_COLOURS, brightness=100, sensitivity=60
    )


async def test_carousel_has_no_controls(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, "EA8100008607236012500004646400000000060000000164010006")
    await hass.async_block_till_done()
    assert (state(hass, PROGRAM), state(hass, EFFECT_MODE)) == ("carousel", STATE_UNKNOWN)
    assert state(hass, SPEED_NUMBER) == STATE_UNAVAILABLE


async def test_lost_adverts_make_every_entity_unavailable(
    hass: HomeAssistant, setup: Setup
) -> None:
    await send_meteor(hass)
    entities = (EFFECT_MODE, MUSIC_MODE, PROGRAM, *EFFECT_CONTROLS)
    for callback in setup.unavailable:
        callback(service_info())
    await hass.async_block_till_done()
    for entity_id in entities:
        assert state(hass, entity_id) == STATE_UNAVAILABLE, entity_id
    inject(hass, service_info(manufacturer=False))
    await hass.async_block_till_done()
    assert float(state(hass, SPEED_NUMBER)) == 50


async def restart(hass: HomeAssistant, setup: Setup) -> None:
    """Unload, save and reload restore state through storage, and set up again."""
    await hass.config_entries.async_unload(setup.entry.entry_id)
    await hass.async_block_till_done()
    await async_mock_restore_state_shutdown_restart(hass)
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_restart_restores_what_was_sent(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    setup.state_reply = json_reply(1, 0x0A, effect_block(0x0D, 50))
    await restart(hass, setup)
    assert (
        float(state(hass, SPEED_NUMBER)),
        state(hass, DIRECTION_SELECT),
        state(hass, PARAGRAPH_SELECT),
        float(state(hass, TAIL_NUMBER)),
    ) == (50, "reverse", "circulation", 3)
    assert hass.states.get(LIGHT).attributes[ATTR_BRIGHTNESS] == 178
    await set_number(hass, SPEED_NUMBER, 30)
    assert setup.client.payloads[-1] == meteor(speed=30)


async def test_restart_into_a_foreign_effect(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    setup.state_reply = json_reply(1, 0x0A, effect_block(0x1A, 33))
    await restart(hass, setup)
    assert state(hass, EFFECT_MODE) == "interval"
    for entity_id in EFFECT_CONTROLS:
        assert state(hass, entity_id) == STATE_UNAVAILABLE, entity_id
    # The colours HA last sent survive the restart.
    await select(hass, EFFECT_MODE, "meteor")
    assert setup.client.payloads[-1] == protocol.effect(
        0x0D, METEOR_COLOURS, brightness=70, speed=33, opt=5
    )


async def test_restart_without_a_report_shows_what_was_sent(
    hass: HomeAssistant, setup: Setup
) -> None:
    await send_meteor(hass)
    setup.fail_connect = True
    await restart(hass, setup)
    # Reported values wait for a report; optimistic ones show what was sent.
    assert (state(hass, EFFECT_MODE), state(hass, PROGRAM), state(hass, SPEED_NUMBER)) == (
        STATE_UNKNOWN,
        STATE_UNKNOWN,
        STATE_UNKNOWN,
    )
    assert (state(hass, DIRECTION_SELECT), float(state(hass, TAIL_NUMBER))) == ("reverse", 3)
    light = hass.states.get(LIGHT)
    assert (light.state, light.attributes.get("program")) == (STATE_UNKNOWN, None)


async def test_malformed_restore_data_is_ignored(hass: HomeAssistant, setup: Setup) -> None:
    await hass.config_entries.async_unload(setup.entry.entry_id)
    await hass.async_block_till_done()
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(LIGHT, "on"),
                {"spec": {"kind": "effect", "frame": "zz"}, "pct": 500, "colours": 3},
            ),
        ),
    )
    setup.fail_connect = True
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (state(hass, PROGRAM), state(hass, EFFECT_MODE)) == (STATE_UNKNOWN, STATE_UNKNOWN)
    assert hass.states.get(LIGHT).attributes.get(ATTR_BRIGHTNESS) is None


async def test_carousel_entry_change_updates_the_mode(hass: HomeAssistant, setup: Setup) -> None:
    for block, mode in (
        ("EA8100008607236012500004646400000000060000000164010006", "fill_transition"),
        ("EA810000860723600D320004646400000000060000000164010006", "meteor"),
    ):
        notify(setup, block)
        await hass.async_block_till_done()
        assert hass.states.get(LIGHT).attributes["effect_mode"] == mode
    assert state(hass, PROGRAM) == "carousel"


async def test_sensitivity_refused_when_the_connect_reply_shows_other_music(
    hass: HomeAssistant, setup: Setup
) -> None:
    await select(hass, MUSIC_MODE, "strobe")
    foreign = json_reply(1, 0x0A, MUSIC_JUMP)
    setup.prepare = lambda client: client.auto.__setitem__(protocol.state_query(), [foreign])
    await setup.entry.runtime_data.device.disconnect()
    with pytest.raises(ServiceValidationError) as err:
        await set_number(hass, SENSITIVITY_NUMBER, 90)
    assert err.value.translation_key == "control_unavailable"
    assert setup.client.payloads[2:] == []
    assert (state(hass, SENSITIVITY_NUMBER), state(hass, MUSIC_MODE)) == (STATE_UNAVAILABLE, "jump")


async def test_pattern_speed_refused_when_the_connect_reply_shows_an_effect(
    hass: HomeAssistant, setup: Setup
) -> None:
    await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6], speed=75)
    foreign = json_reply(1, 0x0A, STATE_EFFECT_1A)
    setup.prepare = lambda client: client.auto.__setitem__(protocol.state_query(), [foreign])
    await setup.entry.runtime_data.device.disconnect()
    with pytest.raises(ServiceValidationError) as err:
        await set_number(hass, SPEED_NUMBER, 20)
    assert err.value.translation_key == "control_unavailable"
    assert setup.client.payloads[2:] == []
    assert (state(hass, PROGRAM), state(hass, EFFECT_MODE)) == ("effect", "interval")


async def test_control_on_an_off_light_powers_on_first(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    await hass.services.async_call(LIGHT_DOMAIN, "turn_off", {ATTR_ENTITY_ID: LIGHT}, blocking=True)
    await set_number(hass, SPEED_NUMBER, 30)
    assert setup.client.payloads[-2:] == [protocol.power(True), meteor(speed=30)]
    assert state(hass, LIGHT) == STATE_ON


async def test_interleaved_controls_both_land(hass: HomeAssistant, setup: Setup) -> None:
    await send_meteor(hass)
    await asyncio.gather(set_number(hass, SPEED_NUMBER, 30), select(hass, DIRECTION_SELECT, "both"))
    assert setup.client.payloads[-1] == meteor(speed=30, direction=Direction.BOTH)
    assert setup.client.payloads[-2] in (meteor(speed=30), meteor(direction=Direction.BOTH))
    assert (float(state(hass, SPEED_NUMBER)), state(hass, DIRECTION_SELECT)) == (30, "both")


async def test_tail_outside_its_range_reads_unknown(hass: HomeAssistant, setup: Setup) -> None:
    """A built-in Meteor scene sends 0x64 in the tail byte."""
    scene = SCENES_BY_NAME["Midsummer Festival"]
    assert (scene.mode, protocol.parse_effect(scene.payload).opt) == (0x0D, 0x64)
    await hass.services.async_call(
        LIGHT_DOMAIN,
        "turn_on",
        {ATTR_ENTITY_ID: LIGHT, ATTR_EFFECT: "Midsummer Festival"},
        blocking=True,
    )
    assert state(hass, TAIL_NUMBER) == STATE_UNKNOWN
    await set_number(hass, TAIL_NUMBER, 2)
    assert setup.client.payloads[-1] == protocol.patch_effect(scene.payload, opt=2)
    assert float(state(hass, TAIL_NUMBER)) == 2

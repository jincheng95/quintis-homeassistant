"""Light entity and actions against a fake BLE client."""

from __future__ import annotations

import asyncio

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_HS_COLOR,
    ATTR_WHITE,
    DOMAIN as LIGHT_DOMAIN,
    ColorMode,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
import pytest
import voluptuous as vol

from custom_components.quintis import coordinator as coordinator_module, protocol
from custom_components.quintis.const import DOMAIN
from custom_components.quintis.effects import MODE_KEYS, SCENE_NAMES, SCENES_BY_NAME
from custom_components.quintis.protocol import Colour, Direction

from .common import (
    STATE_EFFECT_1A,
    STATE_PALETTE,
    STATE_SOLID_RED,
    STATE_SOLID_WARM,
    inject,
    json_reply,
    service_info,
)
from .conftest import Setup

ENTITY = "light.iotbt233"


async def light(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        LIGHT_DOMAIN, service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True
    )


async def action(hass: HomeAssistant, service: str, **data):
    return await hass.services.async_call(
        DOMAIN, service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True
    )


def notify(hass_setup: Setup, block: str) -> None:
    hass_setup.client.notify(json_reply(40, protocol.CMD_STATE_NOTIFY, block))


async def test_setup_reads_state_and_lists_scenes(hass: HomeAssistant, setup: Setup) -> None:
    state = hass.states.get(ENTITY)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_COLOR_MODE] == ColorMode.HS
    assert state.attributes[ATTR_HS_COLOR] == (0, 100)
    assert state.attributes[ATTR_BRIGHTNESS] == 255
    assert len(state.attributes[ATTR_EFFECT_LIST]) == 96
    assert state.attributes["program"] == "solid"
    # The initial refresh reuses the reply to the connect-time query.
    assert setup.client.payloads[1:] == [protocol.state_query()]


async def test_hs_colour_with_brightness(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (120, 100), ATTR_BRIGHTNESS: 128})
    assert setup.client.payloads[-1] == protocol.solid(Colour(120, 100, 50))
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_HS_COLOR] == (120, 100)
    assert state.attributes[ATTR_BRIGHTNESS] == 128


async def test_white_mode_drives_the_warm_channel(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_on", **{ATTR_WHITE: 128})
    assert setup.client.payloads[-1] == protocol.warm_white(50)
    assert hass.states.get(ENTITY).attributes[ATTR_COLOR_MODE] == ColorMode.WHITE
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert setup.client.payloads[-1] == protocol.warm_white(100)


async def test_scene_takes_the_current_brightness(hass: HomeAssistant, setup: Setup) -> None:
    scene = SCENES_BY_NAME["Christmas1"]
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 51})
    await light(hass, "turn_on", **{ATTR_EFFECT: "Christmas1"})
    assert setup.client.payloads[-1] == protocol.with_brightness(scene.payload, 20)
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert setup.client.payloads[-1] == scene.payload
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_EFFECT] == "Christmas1"
    assert state.attributes["effect_mode"] == "asynchronous_breathing"
    assert state.attributes["effect_speed"] == 40


async def test_effect_changed_elsewhere_clears_the_scene(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_on", **{ATTR_EFFECT: "Christmas1"})
    notify(setup, "EA8100008607232502280004646400000000060000000164010006")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes[ATTR_EFFECT] == "Christmas1"
    notify(setup, STATE_EFFECT_1A)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_EFFECT] is None
    assert state.attributes["effect_mode"] == "interval"
    assert state.attributes["effect_speed"] == 80
    # The colours of a foreign effect are unknown, so a brightness change is refused.
    sent = len(setup.client.payloads)
    with pytest.raises(ServiceValidationError) as err:
        await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 100})
    assert err.value.translation_key == "brightness_unknown_content"
    assert len(setup.client.payloads) == sent


async def test_off_then_colour_powers_on_first(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_off")
    assert setup.client.payloads[-1] == protocol.power(False)
    assert hass.states.get(ENTITY).state == STATE_OFF
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (240, 100)})
    assert setup.client.payloads[-2:] == [
        protocol.power(True),
        protocol.solid(Colour(240, 100, 100)),
    ]
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_plain_turn_on_sends_power(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_on")
    assert setup.client.payloads[-1] == protocol.power(True)


async def test_unknown_effect_is_rejected(hass: HomeAssistant, setup: Setup) -> None:
    with pytest.raises(ServiceValidationError):
        await light(hass, "turn_on", **{ATTR_EFFECT: "Disco"})


async def test_set_effect_composes_the_frame(hass: HomeAssistant, setup: Setup) -> None:
    await action(
        hass,
        "set_effect",
        mode="Meteor",
        colors=[{"hue": 0}, {"warm": 100}],
        speed=50,
        brightness=70,
        direction="reverse",
        tail=5,
        background={"hue": 240, "value": 50},
    )
    assert setup.client.payloads[-1] == protocol.effect(
        0x0D,
        [Colour(0, 100, 100), Colour(warm=100)],
        brightness=70,
        speed=50,
        opt=5,
        direction=Direction.REVERSE,
        background=Colour(240, 100, 50),
    )
    state = hass.states.get(ENTITY)
    assert (
        state.attributes["program"],
        state.attributes["effect_mode"],
        state.attributes["effect_speed"],
    ) == (
        "effect",
        "meteor",
        50,
    )
    assert state.attributes[ATTR_BRIGHTNESS] == 178


@pytest.mark.parametrize(
    ("mode", "opt"),
    [("0D", 0x05), ("fill_breath", 0x50), (0x10, 0x64), ("cover", 0x64)],
)
async def test_set_effect_defaults(hass: HomeAssistant, setup: Setup, mode, opt: int) -> None:
    await action(hass, "set_effect", mode=mode, colors=[{"hue": 30}])
    payload = setup.client.payloads[-1]
    assert (payload[3], payload[5], payload[6], payload[7], payload[8]) == (100, 0, 1, opt, 80)
    assert payload[10:15] == bytes(5)


async def test_set_effect_passes_a_raw_opt(hass: HomeAssistant, setup: Setup) -> None:
    await action(hass, "set_effect", mode="cover", colors=[{"hue": 30}], opt=0x50)
    assert setup.client.payloads[-1][7] == 0x50


@pytest.mark.parametrize(
    "data",
    [
        {"mode": "meteor", "colors": [{"hue": 0}], "tail": 3, "opt": 3},
        {"mode": "sparkle", "colors": [{"hue": 0}]},
        {"mode": "meteor", "colors": []},
        {"mode": "meteor", "colors": [{"hue": 0}] * 9},
        {"mode": "meteor", "colors": [{}]},
        {"mode": "meteor", "colors": [{"hue": 0, "shade": 3}]},
        {"mode": "meteor", "colors": [{"hue": 0}], "tail": 6},
        {"mode": "meteor", "colors": [{"hue": 0}], "direction": "up"},
    ],
)
async def test_set_effect_validation(hass: HomeAssistant, setup: Setup, data: dict) -> None:
    with pytest.raises(vol.Invalid):
        await action(hass, "set_effect", **data)


async def test_set_palette(hass: HomeAssistant, setup: Setup) -> None:
    await action(
        hass, "set_palette", colors=[{"hue": 0}, {"saturation": 0}, {"hue": 240}], brightness=50
    )
    assert setup.client.payloads[-1] == protocol.static_palette(
        [Colour(0, 100, 100), Colour(0, 0, 100), Colour(240, 100, 100)], 50
    )
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert setup.client.payloads[-1][3] == 100
    assert hass.states.get(ENTITY).attributes["program"] == "palette"


APPLY_TWO_FRAMES = (
    "E0314B00000000EC120000000000000000024B64"
    "01" + "0064640000" * 2 + "0000000000" * 4 + "02" + "0000000000" * 4 + "3C64640000" * 2
)
PATTERN_STATE = "EA81000086072366004B0004643500000000060000000164010006"


async def test_set_pattern_sends_the_apps_apply_upload(hass: HomeAssistant, setup: Setup) -> None:
    red, off, green = {"hue": 0}, {"value": 0}, {"hue": 120}
    frames = [[red, red, off, off, off, off], [off, off, off, off, green, green]]
    await action(hass, "set_pattern", frames=frames, speed=75)
    assert setup.client.payloads[-3:] == [
        bytes.fromhex("E0300000004BEC12"),
        bytes.fromhex(APPLY_TWO_FRAMES),
        bytes.fromhex("E01E00"),
    ]
    # An older solid notify is ignored; the pattern's own notify is accepted.
    notify(setup, STATE_SOLID_RED)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["program"] == "pattern"
    notify(setup, PATTERN_STATE)
    notify(setup, STATE_SOLID_RED)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["program"] == "solid"


async def test_set_pattern_needs_six_bulbs_and_has_no_force(
    hass: HomeAssistant, setup: Setup
) -> None:
    with pytest.raises(vol.Invalid):
        await action(hass, "set_pattern", frames=[[{"hue": 0}] * 5])
    with pytest.raises(vol.Invalid):
        await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6], force=True)


async def test_rejected_upload_is_reported(hass: HomeAssistant, setup: Setup) -> None:
    setup.client.auto[bytes.fromhex("E031")] = [json_reply(3, 0x0A, "E0310100000000")]
    with pytest.raises(HomeAssistantError) as err:
        await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6])
    assert err.value.translation_key == "upload_rejected"


async def test_pattern_state_from_the_device(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, PATTERN_STATE)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["program"] == "pattern"


async def test_send_raw_returns_notifies(hass: HomeAssistant, setup: Setup) -> None:
    response = await hass.services.async_call(
        DOMAIN,
        "send_raw",
        {ATTR_ENTITY_ID: ENTITY, "payload": "EC 04", "listen": 0.05},
        blocking=True,
        return_response=True,
    )
    assert setup.client.payloads[-1] == bytes.fromhex("EC04")
    replies = response[ENTITY]["replies"]
    assert replies[-1]["payload"] == "EC04006410003C010000640000"
    assert replies[-1]["code"] == 0


async def test_get_scenes_describes_each_scene(hass: HomeAssistant, setup: Setup) -> None:
    sent = len(setup.client.payloads)
    response = await hass.services.async_call(
        DOMAIN, "get_scenes", {ATTR_ENTITY_ID: ENTITY}, blocking=True, return_response=True
    )
    scenes = response[ENTITY]["scenes"]
    assert [scene["name"] for scene in scenes] == SCENE_NAMES
    red, green, white = (
        {"hue": 0, "saturation": 100, "value": 100, "warm": 0},
        {"hue": 120, "saturation": 100, "value": 100, "warm": 0},
        {"hue": 0, "saturation": 0, "value": 100, "warm": 0},
    )
    assert scenes[SCENE_NAMES.index("Christmas1")] == {
        "name": "Christmas1",
        "category": "Festival",
        "mode": "asynchronous_breathing",
        "speed": 40,
        "direction": "forward",
        "background": {"hue": 0, "saturation": 0, "value": 0, "warm": 0},
        "colors": [red, green, white],
    }
    assert {scene["mode"] for scene in scenes} <= set(MODE_KEYS)
    assert len(setup.client.payloads) == sent


async def test_send_raw_rejects_non_hex(hass: HomeAssistant, setup: Setup) -> None:
    with pytest.raises(vol.Invalid):
        await action(hass, "send_raw", payload="EZ")


async def test_unreachable_controller_raises(hass: HomeAssistant, setup: Setup) -> None:
    await setup.entry.runtime_data.device.disconnect()
    setup.fail_connect = True
    with pytest.raises(HomeAssistantError):
        await light(hass, "turn_off")


async def test_availability_follows_adverts(hass: HomeAssistant, setup: Setup) -> None:
    for callback in setup.unavailable:
        callback(service_info())
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE
    inject(hass, service_info(manufacturer=False))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_update_entity_queries_state(hass: HomeAssistant, setup: Setup) -> None:
    assert await async_setup_component(hass, "homeassistant", {})
    sent = len(setup.client.payloads)
    await hass.services.async_call(
        "homeassistant", "update_entity", {ATTR_ENTITY_ID: ENTITY}, blocking=True
    )
    await asyncio.sleep(0)
    assert protocol.state_query() in setup.client.payloads[sent:]


async def test_set_effect_density(hass: HomeAssistant, setup: Setup) -> None:
    await action(
        hass, "set_effect", mode="asynchronous_breathing", colors=[{"warm": 100}], density=24
    )
    assert setup.client.payloads[-1][7] == 24


@pytest.mark.parametrize(
    ("data", "hidden"),
    [
        ({"mode": "cover", "density": 50}, "density"),
        ({"mode": "asynchronous_breathing", "tail": 3}, "tail"),
        ({"mode": "running_water", "background": {"hue": 240}}, "background"),
        (
            {"mode": "blossom", "direction": "reverse", "paragraph": "circulation"},
            "direction, paragraph",
        ),
    ],
)
async def test_hidden_controls_need_force(
    hass: HomeAssistant, setup: Setup, data: dict, hidden: str
) -> None:
    sent = len(setup.client.payloads)
    with pytest.raises(ServiceValidationError) as err:
        await action(hass, "set_effect", colors=[{"hue": 0}], **data)
    assert err.value.translation_key == "unsupported_controls"
    assert err.value.translation_placeholders["controls"] == hidden
    assert len(setup.client.payloads) == sent
    await action(hass, "set_effect", colors=[{"hue": 0}], force=True, **data)
    assert len(setup.client.payloads) == sent + 1


async def test_forced_hidden_bytes_reach_the_frame(hass: HomeAssistant, setup: Setup) -> None:
    await action(
        hass,
        "set_effect",
        mode="cover",
        colors=[{"hue": 0}],
        background={"hue": 240},
        density=40,
        force=True,
    )
    payload = setup.client.payloads[-1]
    assert (payload[4], payload[7], payload[10:15]) == (0x0F, 40, Colour(240, 100, 100).encode())


async def test_set_music_mode(hass: HomeAssistant, setup: Setup) -> None:
    await action(hass, "set_music_mode", mode="gradient")
    rainbow = [Colour(h, 100, 100) for h in (0, 300, 240, 180, 120, 60)]
    assert setup.client.payloads[-1] == protocol.music(3, rainbow, brightness=100, sensitivity=60)
    await action(
        hass,
        "set_music_mode",
        mode=5,
        colors=[{"hue": 0}, {"warm": 100}],
        brightness=30,
        sensitivity=80,
    )
    assert setup.client.payloads[-1] == protocol.music(
        5, [Colour(0, 100, 100), Colour(warm=100)], brightness=30, sensitivity=80
    )
    state = hass.states.get(ENTITY)
    assert (state.attributes["program"], state.attributes["music_mode"]) == ("music", "strobe")
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    assert setup.client.payloads[-1][3] == 100


async def test_music_mode_rejects_bad_input(hass: HomeAssistant, setup: Setup) -> None:
    for data in (
        {"mode": 7},
        {"mode": "disco"},
        {"mode": 1, "sensitivity": 0},
        {"mode": 1, "colors": []},
    ):
        with pytest.raises(vol.Invalid):
            await action(hass, "set_music_mode", **data)


async def test_music_state_from_the_phone(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, "EA8100008607236204010004646400000000060000000164010006")
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert (state.attributes["program"], state.attributes["music_mode"]) == ("music", "jump")
    assert state.attributes[ATTR_EFFECT] is None


async def cold_link(setup: Setup, prepare) -> None:
    """Drop the link so the next command reconnects through `prepare`."""
    setup.prepare = prepare
    await setup.entry.runtime_data.device.disconnect()


async def test_cold_turn_off_survives_the_connect_reply(hass: HomeAssistant, setup: Setup) -> None:
    """The connect-time reply says on; the command after it says off, and off must stick."""

    def slow(client) -> None:
        client.reply_delay = 0.05

    await cold_link(setup, slow)
    await light(hass, "turn_off")
    await asyncio.sleep(0.1)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_OFF
    assert setup.client.payloads[-1] == protocol.power(False)


async def test_cold_colour_after_off_powers_on(hass: HomeAssistant, setup: Setup) -> None:
    """HA thinks on, the string reports off on connect: the power prefix follows the fresh state."""
    off_reply = json_reply(1, 0x0A, "EA8100008607242414640000646400000000060000000164010006")

    def reports_off(client) -> None:
        client.auto[protocol.state_query()] = [off_reply]

    await cold_link(setup, reports_off)
    assert hass.states.get(ENTITY).state == STATE_ON
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (240, 100)})
    assert setup.client.payloads[-2:] == [
        protocol.power(True),
        protocol.solid(Colour(240, 100, 100)),
    ]


async def test_older_notify_does_not_revert_a_command(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_off")
    notify(setup, STATE_SOLID_RED)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_OFF


async def test_notify_after_the_settle_window_applies(
    hass: HomeAssistant, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coordinator_module, "SETTLE_SECONDS", 0)
    await light(hass, "turn_off")
    notify(setup, STATE_SOLID_RED)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_unknown_write_limit_still_switches(hass: HomeAssistant, setup: Setup) -> None:
    """A local BlueZ adapter reports 20 bytes until the MTU is known."""
    await cold_link(setup, lambda client: setattr(client, "write_limit", 20))
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (120, 100)})
    assert setup.client.payloads[-1] == protocol.solid(Colour(120, 100, 100))


async def test_frame_over_a_known_limit_is_a_validation_error(
    hass: HomeAssistant, setup: Setup
) -> None:
    await cold_link(setup, lambda client: setattr(client, "write_limit", 40))
    with pytest.raises(ServiceValidationError) as err:
        await action(hass, "set_effect", mode="cover", colors=[{"hue": 0}] * 8)
    assert err.value.translation_key == "frame_too_long"


async def test_missing_ack_is_a_no_reply_error(hass: HomeAssistant, setup: Setup) -> None:
    setup.entry.runtime_data.device._reply_timeout = 0.05
    setup.client.auto.pop(bytes.fromhex("E031"))
    with pytest.raises(HomeAssistantError) as err:
        await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6])
    assert err.value.translation_key == "no_reply"


async def test_drop_mid_batch_completes_on_a_new_link(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_off")
    setup.client.drop_after = len(setup.client.writes) + 1
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (60, 100)})
    # The retry rebuilds the batch from the new link's state, which reports the string on.
    assert len(setup.clients) == 2
    assert setup.client.payloads[-1] == protocol.solid(Colour(60, 100, 100))
    state = hass.states.get(ENTITY)
    assert (state.state, state.attributes[ATTR_HS_COLOR]) == (STATE_ON, (60, 100))


async def test_white_and_palette_state_from_the_device(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, STATE_PALETTE)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["program"] == "palette"
    with pytest.raises(ServiceValidationError):
        await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})
    notify(setup, STATE_SOLID_WARM)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert (state.attributes[ATTR_COLOR_MODE], state.attributes[ATTR_BRIGHTNESS]) == (
        ColorMode.WHITE,
        255,
    )
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    assert setup.client.payloads[-1] == protocol.warm_white(50)


async def test_speed_changed_elsewhere_drops_the_rebuild(
    hass: HomeAssistant, setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coordinator_module, "SETTLE_SECONDS", 0)
    await action(hass, "set_effect", mode="cover", colors=[{"hue": 0}], speed=50)
    notify(setup, "EA810000860723250F500004646400000000060000000164010006")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["effect_speed"] == 80
    with pytest.raises(ServiceValidationError):
        await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})


async def test_set_pattern_powers_on_first(hass: HomeAssistant, setup: Setup) -> None:
    await light(hass, "turn_off")
    await action(hass, "set_pattern", frames=[[{"hue": 0}] * 6])
    assert setup.client.payloads[-4] == protocol.power(True)
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_static_mode_runs_at_speed_100(hass: HomeAssistant, setup: Setup) -> None:
    await action(hass, "set_effect", mode="colorful_and_always_bright", colors=[{"hue": 0}])
    assert setup.client.payloads[-1][8] == 100
    with pytest.raises(ServiceValidationError) as err:
        await action(
            hass, "set_effect", mode="colorful_and_always_bright", colors=[{"hue": 0}], speed=50
        )
    assert err.value.translation_placeholders["controls"] == "speed"


async def test_carousel_state(hass: HomeAssistant, setup: Setup) -> None:
    notify(setup, "EA8100008607236012500004646400000000060000000164010006")
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert (
        state.attributes["program"],
        state.attributes["effect_mode"],
        state.attributes["effect_speed"],
    ) == (
        "carousel",
        "fill_transition",
        80,
    )
    assert state.attributes[ATTR_EFFECT] is None
    with pytest.raises(ServiceValidationError):
        await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 255})


async def test_brightness_on_an_off_light_powers_on_and_keeps_the_program(
    hass: HomeAssistant, setup: Setup
) -> None:
    notify(setup, STATE_EFFECT_1A)
    await hass.async_block_till_done()
    await light(hass, "turn_off")
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 200})
    assert setup.client.payloads[-1] == protocol.power(True)
    state = hass.states.get(ENTITY)
    assert (state.state, state.attributes["program"], state.attributes["effect_mode"]) == (
        STATE_ON,
        "effect",
        "interval",
    )


async def test_brightness_follows_what_the_connect_reply_reports(
    hass: HomeAssistant, setup: Setup
) -> None:
    """HA last sent red; the app has since set blue. The rebuild uses blue."""
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (0, 100)})
    blue = json_reply(1, 0x0A, "EA8100008607232414640078646400000000060000000164010006")
    await cold_link(setup, lambda client: client.auto.__setitem__(protocol.state_query(), [blue]))
    await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    assert setup.client.payloads[-1] == protocol.solid(Colour(240, 100, 50))


async def test_brightness_refused_when_the_connect_reply_shows_a_foreign_effect(
    hass: HomeAssistant, setup: Setup
) -> None:
    await light(hass, "turn_on", **{ATTR_HS_COLOR: (0, 100)})
    effect = json_reply(1, 0x0A, STATE_EFFECT_1A)
    await cold_link(setup, lambda client: client.auto.__setitem__(protocol.state_query(), [effect]))
    with pytest.raises(ServiceValidationError) as err:
        await light(hass, "turn_on", **{ATTR_BRIGHTNESS: 128})
    assert err.value.translation_key == "brightness_unknown_content"
    assert setup.client.payloads[2:] == []


async def test_late_connect_reply_inside_the_settle_window_is_ignored(
    hass: HomeAssistant, setup: Setup
) -> None:
    setup.entry.runtime_data.device._connect_state_timeout = 0.02

    def slow(client) -> None:
        client.reply_delay = 0.1

    await cold_link(setup, slow)
    await light(hass, "turn_off")
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == STATE_OFF


@pytest.mark.parametrize(
    ("service", "data", "prefix", "own_state"),
    [
        ("set_palette", {"colors": [{"hue": 0}]}, "EC07", STATE_PALETTE),
        (
            "set_palette",
            {"colors": [{"hue": 0}], "order": "ordered"},
            "EC01",
            STATE_PALETTE.replace("23240150", "23240050"),
        ),
        (
            "set_music_mode",
            {"mode": 4},
            "EC03",
            "EA8100008607236204010004646400000000060000000164010006",
        ),
    ],
)
async def test_own_notify_ends_the_settle_window(
    hass: HomeAssistant, setup: Setup, service: str, data: dict, prefix: str, own_state: str
) -> None:
    setup.client.auto[bytes.fromhex(prefix)] = [json_reply(5, 0x0C, own_state)]
    await action(hass, service, **data)
    await asyncio.sleep(0.01)
    notify(setup, STATE_SOLID_RED)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["program"] == "solid"


async def test_ordered_palette(hass: HomeAssistant, setup: Setup) -> None:
    colors = [{"hue": 0}] * 3 + [{"hue": 240}] * 3
    await action(hass, "set_palette", colors=colors, order="ordered", brightness=100)
    assert setup.client.payloads[-1] == bytes.fromhex(
        "EC010064" + "0064640000" * 3 + "7864640000" * 3
    )
    with pytest.raises(ServiceValidationError) as err:
        await action(hass, "set_palette", colors=[{"hue": 0}] * 7, order="ordered")
    assert err.value.translation_key == "ordered_palette_colors"


async def test_send_raw_refuses_pairing_commands_without_force(
    hass: HomeAssistant, setup: Setup
) -> None:
    sent = len(setup.client.payloads)
    with pytest.raises(ServiceValidationError) as err:
        await action(hass, "send_raw", payload="2222", cmd=9)
    assert err.value.translation_key == "pairing_command"
    assert len(setup.client.payloads) == sent
    await hass.services.async_call(
        DOMAIN,
        "send_raw",
        {ATTR_ENTITY_ID: ENTITY, "payload": "2222", "cmd": 0x1F, "listen": 0, "force": True},
        blocking=True,
        return_response=True,
    )
    assert setup.client.writes[-1][7] == 0x1F
    with pytest.raises(vol.Invalid):
        await action(hass, "send_raw", payload="00" * 255)

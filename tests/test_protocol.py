"""Protocol module against frames captured from Surplife, byte for byte."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
import re

import pytest

from custom_components.quintis import protocol
from custom_components.quintis.effects import SCENES_BY_NAME
from custom_components.quintis.protocol import BLACK, Colour, Direction, Paragraph

from .common import (
    SERVICE_DATA_UUID,
    STATE_EFFECT_1A,
    STATE_EFFECT_1C,
    STATE_PALETTE,
    STATE_SOLID_ODD_HUE,
    STATE_SOLID_RED,
    STATE_SOLID_WARM,
    json_reply,
    reply,
    service_data,
)

SCENES_TSV = Path(__file__).parent / "fixtures" / "scenes.tsv"

RED = Colour(0, 100, 100)
GREEN = Colour(120, 100, 100)
BLUE = Colour(240, 100, 100)
RGB_WHITE = Colour(0, 0, 100)
WARM = Colour(warm=100)
RAINBOW = [Colour(h, 100, 100) for h in (0, 300, 240, 180, 120, 60)]


def h(text: str) -> bytes:
    return bytes.fromhex(text)


# Transport and control payloads, session 1


@pytest.mark.parametrize(
    ("seq", "payload", "captured"),
    [
        (
            1,
            protocol.clock(datetime(2026, 11, 27, 18, 36, 33)),
            "00018000000C0D0A10141A0B1B12242105000FCF",
        ),
        (2, protocol.state_query(), "000280000005060AEA818A8B59"),
        (3, protocol.power(False), "00038000000E0F0AE001002400000000000000000000"),
        (4, protocol.power(True), "00048000000E0F0AE001002300000000000000000000"),
        (5, protocol.solid(Colour(0, 0, 2)), "00058000000E0F0AE00100C100000200000000140000"),
        (6, protocol.solid(Colour(0, 0, 61)), "00068000000E0F0AE00100C100003D00000000140000"),
        (7, protocol.solid(RED), "00078000000E0F0AE00100C100646400000000140000"),
        (8, protocol.solid(GREEN), "00088000000E0F0AE00100C13C646400000000140000"),
        (9, protocol.solid(BLUE), "00098000000E0F0AE00100C178646400000000140000"),
        (10, protocol.solid(RGB_WHITE), "000A8000000E0F0AE00100C100006400000000140000"),
        (11, protocol.warm_white(100), "000B8000000E0F0AE00100C100000000640000140000"),
        (14, protocol.solid(Colour(180, 85, 100)), "000E8000000E0F0AE00100C15A556400000000140000"),
        (20, protocol.solid(Colour(89, 93, 100)), "00148000000E0F0AE00100C12CDD6400000000140000"),
        (23, protocol.solid(Colour(270, 94, 30)), "00178000000E0F0AE00100C1875E1E00000000140000"),
        (
            15,
            SCENES_BY_NAME["Gentle Candlelight"].payload,
            "000F80000015160AE12100640200015050000000000000010000000064",
        ),
        (
            19,
            protocol.effect(0x02, [RED, GREEN, RGB_WHITE], brightness=100, speed=80, opt=0x50),
            "00138000001F200AE121006402000150500000000000000300646400003C646400000000640000",
        ),
    ],
)
def test_frames_match_session_one(seq: int, payload: bytes, captured: str) -> None:
    assert protocol.frame(seq, protocol.CMD_CONTROL, payload) == h(captured)


def test_frame_rejects_payload_past_one_byte_length() -> None:
    protocol.frame(1, 0x0A, bytes(254))
    with pytest.raises(ValueError):
        protocol.frame(1, 0x0A, bytes(255))


def test_sequence_starts_at_one_per_connection() -> None:
    """Session 1: the second connection's writes start again at seq 1. The wrap past 255 is unknown."""
    counter = protocol.SequenceCounter()
    assert [counter.next() for _ in range(3)] == [1, 2, 3]
    counter.reset()
    assert counter.next() == 1


# Colour tuple


@pytest.mark.parametrize(
    ("colour", "encoded"),
    [
        (Colour(89, 93, 100), "2CDD640000"),
        (Colour(271, 100, 100), "87E4640000"),
        (Colour(349, 75, 100), "AECB640000"),
        (Colour(353, 100, 100), "B0E4640000"),
        (Colour(21, 95, 100), "0ADF640000"),
        (Colour(20, 100, 74), "0A644A0000"),
        (Colour(0, 0, 36), "0000240000"),
        (WARM, "0000000064"),
        (BLACK, "0000000000"),
    ],
)
def test_colour_tuple(colour: Colour, encoded: str) -> None:
    assert colour.encode() == h(encoded)
    assert Colour.decode(h(encoded)) == colour


@pytest.mark.parametrize("field", ["hue", "saturation", "value", "warm"])
def test_colour_rejects_out_of_range(field: str) -> None:
    with pytest.raises(ValueError):
        Colour(**{field: 360 if field == "hue" else 101})


# Static palette, session 2


@pytest.mark.parametrize(
    ("colours", "brightness", "captured"),
    [
        ([RED, GREEN], 100, "EC0700640200646400003C64640000"),
        ([RED, RGB_WHITE, BLUE], 100, "EC07006403006464000000006400007864640000"),
        (
            [Colour(x, 100, 100) for x in (0, 120, 240, 180, 271, 60, 8)],
            50,
            "EC0700320700646400003C6464000078646400005A6464000087E46400001E646400000464640000",
        ),
    ],
)
def test_static_palette(colours: list[Colour], brightness: int, captured: str) -> None:
    assert protocol.static_palette(colours, brightness) == h(captured)


def test_palette_and_effect_take_one_to_eight_colours() -> None:
    with pytest.raises(ValueError):
        protocol.static_palette([], 100)
    with pytest.raises(ValueError):
        protocol.static_palette([RED] * 9, 100)
    with pytest.raises(ValueError):
        protocol.effect(0x0D, [RED] * 9, brightness=100, speed=80, opt=3)
    with pytest.raises(ValueError):
        protocol.effect(0x0D, [RED], brightness=0, speed=80, opt=3)
    with pytest.raises(ValueError):
        protocol.effect(0x0D, [RED], brightness=100, speed=101, opt=3)


# Effects: the 34 custom-mode previews and the Meteor controls


def _modes_frames() -> list[tuple[str, bytes]]:
    path = Path(__file__).parent / "fixtures" / "modes_frames.txt"
    return [(m[1], h(m[2])) for m in re.finditer(r"^(\S+) ([0-9A-F]+)$", path.read_text(), re.M)]


@pytest.mark.parametrize(("label", "captured"), _modes_frames())
def test_custom_mode_previews(label: str, captured: bytes) -> None:
    """Rebuild each preview from its decoded fields; the colours are the app's preview palette."""
    colours = [Colour.decode(captured[16 + 5 * i : 21 + 5 * i]) for i in range(captured[15])]
    built = protocol.effect(
        captured[4],
        colours,
        brightness=100,
        speed=captured[8],
        opt=captured[7],
        source=protocol.EFFECT_SOURCE_CUSTOM,
    )
    assert built == captured


@pytest.mark.parametrize(
    ("direction", "tail", "paragraph", "captured_head"),
    [
        (Direction.REVERSE, 5, Paragraph.SINGLE_HOP, "E12101640D00020550"),
        (Direction.BOTH, 5, Paragraph.SINGLE_HOP, "E12101640D00050550"),
        (Direction.BOTH, 1, Paragraph.SINGLE_HOP, "E12101640D00050150"),
        (Direction.BOTH, 3, Paragraph.CIRCULATION, "E12101640D01050350"),
        (Direction.BOTH, 3, Paragraph.MULTI_STEP, "E12101640D02050350"),
    ],
)
def test_meteor_controls(
    direction: Direction, tail: int, paragraph: Paragraph, captured_head: str
) -> None:
    preview_tail = "000000000000060064640000966464000078646400005A646400003C646400001E64640000"
    built = protocol.effect(
        0x0D,
        RAINBOW,
        brightness=100,
        speed=80,
        opt=tail,
        direction=direction,
        paragraph=paragraph,
        source=protocol.EFFECT_SOURCE_CUSTOM,
    )
    assert built == h(captured_head + preview_tail)


def _tsv_colour(text: str) -> Colour:
    if text == "-":
        return BLACK
    if m := re.fullmatch(r"warm(\d+)", text):
        return Colour(warm=int(m[1]))
    if m := re.fullmatch(r"white(\d+)", text):
        return Colour(0, 0, int(m[1]))
    m = re.fullmatch(r"h(\d+)s(\d+)v(\d+)", text)
    assert m, text
    return Colour(int(m[1]), int(m[2]), int(m[3]))


def _tsv_rows() -> list[dict[str, str]]:
    with SCENES_TSV.open() as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


@pytest.mark.parametrize("row", _tsv_rows(), ids=lambda row: row["scene"])
def test_every_scene_rebuilds_from_its_decoded_fields(row: dict[str, str]) -> None:
    """The decoded columns plus the brightness byte give back the captured frame."""
    captured = h(row["hex"])
    built = protocol.effect(
        int(row["fx"], 16),
        [_tsv_colour(c) for c in row["colours"].split()],
        brightness=captured[3],
        speed=int(row["speed"]),
        opt=int(row["opt2"], 16),
        direction=int(row["opt1"], 16),
        paragraph=int(row["b5"], 16),
        background=_tsv_colour(row["bg"]),
    )
    assert built == captured


def test_with_brightness_matches_the_scene_slider() -> None:
    """Session 2: the brightness slider resends the scene with byte 3 changed."""
    fx_first = h("E12100641A000164500000000000000200006400007864640000")
    assert protocol.with_brightness(fx_first, 30) == h(
        "E121001E1A000164500000000000000200006400007864640000"
    )
    with pytest.raises(ValueError):
        protocol.with_brightness(protocol.power(True), 30)


# Painted pattern

APPLY_TWO_FRAMES = (
    "E0314B00000000EC120000000000000000024B64"
    "01" + "0064640000" * 2 + "0000000000" * 4 + "02" + "0000000000" * 4 + "3C64640000" * 2
)


def test_pattern_upload_matches_the_apps_apply_frame() -> None:
    """The app's "apply" of a saved two-frame pattern: byte 2 of the file is 00."""
    frames = [[RED, RED] + [BLACK] * 4, [BLACK] * 4 + [GREEN, GREEN]]
    begin, data, commit = protocol.pattern_upload(frames, animation=0, speed=0x4B)
    assert begin == h("E0300000004BEC12")
    assert data == h(APPLY_TWO_FRAMES)
    assert commit == h("E01E00")


def test_single_frame_pattern_upload() -> None:
    """The editor's single-frame upload, with the preview byte 01 replaced by apply 00."""
    frame = [RED, GREEN, BLUE, BLACK, BLACK, BLUE]
    preview = h(
        "E0312C00000000EC120100000000000000010F640100646400003C646400007864640000000000000000000000007864640000"
    )
    begin, data, _ = protocol.pattern_upload([frame], animation=0, speed=15)
    assert begin == h("E0300000002CEC12")
    assert data == preview[:9] + b"\x00" + preview[10:]
    _, data, _ = protocol.pattern_upload([frame], animation=1, speed=15)
    assert data[10] == 0x01


def test_pattern_frames_need_six_bulbs() -> None:
    with pytest.raises(ValueError):
        protocol.pattern_upload([[RED] * 5], animation=0, speed=50)
    with pytest.raises(ValueError):
        protocol.pattern_upload([[RED] * 7], animation=0, speed=50)
    with pytest.raises(ValueError):
        protocol.pattern_upload([], animation=0, speed=50)
    with pytest.raises(ValueError):
        protocol.pattern_upload([[RED] * 6], animation=2, speed=50)
    with pytest.raises(ValueError):
        protocol.pattern_upload([[RED] * 6] * 8, animation=0, speed=50)


def test_ordered_palette() -> None:
    """The eye-tested ordered palette: no count byte, brightness where EC 07 has it."""
    colours = [RED] * 3 + [BLUE] * 3
    assert protocol.ordered_palette(colours, 100) == h(
        "EC010064" + "0064640000" * 3 + "7864640000" * 3
    )
    with pytest.raises(ValueError):
        protocol.ordered_palette([RED] * 7, 100)


# Session 3: per-mode controls and music


SESSION3 = (Path(__file__).parent / "fixtures" / "session3_controls.txt").read_text()
CAROUSEL = (Path(__file__).parent / "fixtures" / "session4_carousel.txt").read_text()


@pytest.mark.parametrize(
    ("kwargs", "captured"),
    [
        (
            {"mode": 0x02, "opt": 24},
            "E121016402000118500000000000000700646400003C6464000078646400001E6464000096646400005A646400000000640000",
        ),
        (
            {"mode": 0x0D, "opt": 3, "direction": Direction.BOTH, "speed": 24},
            "E12101640D000503180000000000000700646400003C6464000078646400001E6464000096646400005A646400000000640000",
        ),
        (
            {"mode": 0x0A, "opt": 0x64, "background": Colour(207, 41, 100)},
            "E12101640A000164500067A96400000700646400003C6464000078646400001E6464000096646400005A646400000000640000",
        ),
    ],
)
def test_editor_controls(kwargs: dict, captured: str) -> None:
    palette = [Colour(x, 100, 100) for x in (0, 120, 240, 60, 300, 180)] + [RGB_WHITE]
    built = protocol.effect(
        kwargs.pop("mode"),
        palette,
        brightness=100,
        speed=kwargs.pop("speed", 80),
        source=protocol.EFFECT_SOURCE_CUSTOM,
        **kwargs,
    )
    assert built == h(captured)


MUSIC_TAIL = "060064640000966464000078646400005A646400003C646400001E64640000"


@pytest.mark.parametrize(
    ("mode", "brightness", "sensitivity", "captured"),
    [
        *[(m, 100, 60, f"EC030164{m:02X}003C{MUSIC_TAIL}") for m in range(1, 7)],
        (1, 33, 60, f"EC03012101003C{MUSIC_TAIL}"),
        (1, 33, 80, f"EC030121010050{MUSIC_TAIL}"),
    ],
)
def test_music_mode(mode: int, brightness: int, sensitivity: int, captured: str) -> None:
    assert protocol.music(mode, RAINBOW, brightness=brightness, sensitivity=sensitivity) == h(
        captured
    )
    assert h(captured) in {h(frame) for frame in re.findall(r"^W (EC03\S+)", SESSION3, re.M)}


def test_music_mode_ranges() -> None:
    with pytest.raises(ValueError):
        protocol.music(7, RAINBOW, brightness=100, sensitivity=60)
    with pytest.raises(ValueError):
        protocol.music(1, RAINBOW, brightness=100, sensitivity=0)
    with pytest.raises(ValueError):
        protocol.music(1, [], brightness=100, sensitivity=60)


def test_carousel_state_blocks() -> None:
    """Session 4: mode byte 60 while a carousel plays; fx and speed follow the current entry."""
    states = [
        protocol.parse_state(h(line[2:])) for line in CAROUSEL.splitlines() if line.startswith("N ")
    ]
    assert [(s.is_carousel, s.is_effect, s.is_solid, s.fx, s.speed) for s in states] == [
        (True, False, False, 0x01, 0x01),
        (True, False, False, 0x0A, 80),
        (True, False, False, 0x12, 80),
    ]


@pytest.mark.parametrize(
    ("block", "fx", "speed"),
    [
        ("EA81000086072366004B0004643500000000060000000164010006", 0x00, 0x4B),
        ("EA81000086072366184B0004643500000000060000000164010006", 0x18, 0x4B),
    ],
)
def test_pattern_state_block(block: str, fx: int, speed: int) -> None:
    """A painted pattern and a single-frame smudge both read mode 66, fx the animation."""
    state = protocol.parse_state(h(block))
    assert state is not None
    assert (state.is_pattern, state.is_solid, state.fx, state.speed) == (True, False, fx, speed)


def test_ordered_palette_state_is_not_solid() -> None:
    state = protocol.parse_state(h(STATE_PALETTE.replace("23240150", "23240050")))
    assert state is not None
    assert (state.is_ordered_palette, state.is_palette, state.is_solid) == (True, False, False)


def test_music_state_block() -> None:
    state = protocol.parse_state(h("EA8100008607236204010004646400000000060000000164010006"))
    assert state is not None
    assert (state.is_music, state.is_effect, state.is_solid, state.fx) == (True, False, False, 4)


# Notifies and the state block


def test_captured_state_reply_parses() -> None:
    raw = h(
        "04058000004D4E0A7B22636F6465223A302C227061796C6F6164223A22454138313030303038363037323332353143"
        "363430303030303030303030303030303030303630303030303030313634303130303036227D"
    )
    assert json_reply(5, 0x0A, STATE_EFFECT_1C) == raw
    notification = protocol.parse_notification(raw)
    assert notification is not None
    assert (notification.seq, notification.cmd, notification.code) == (5, 0x0A, 0)
    assert notification.payload == h(STATE_EFFECT_1C)
    state = protocol.parse_state(notification.payload)
    assert state is not None
    assert (state.product_id, state.is_on, state.is_effect, state.fx, state.speed) == (
        0x86,
        True,
        True,
        0x1C,
        100,
    )


@pytest.mark.parametrize(
    ("block", "solid", "palette", "fx", "speed", "colour"),
    [
        (STATE_SOLID_RED, True, False, 0x14, 100, RED),
        (STATE_SOLID_WARM, True, False, 0x14, 100, WARM),
        (STATE_SOLID_ODD_HUE, True, False, 0x14, 80, Colour(89, 93, 100)),
        (STATE_PALETTE, False, True, 0x01, 80, GREEN),
        (STATE_EFFECT_1A, False, False, 0x1A, 80, Colour(8, 100, 100)),
    ],
)
def test_state_block(
    block: str, solid: bool, palette: bool, fx: int, speed: int, colour: Colour
) -> None:
    """The colour is a plain tuple at offset 11; warm white sits at offset 15."""
    state = protocol.parse_state(h(block))
    assert state is not None
    assert (state.is_solid, state.is_palette, state.fx, state.speed, state.colour) == (
        solid,
        palette,
        fx,
        speed,
        colour,
    )


def test_state_block_power_off_and_short_blocks() -> None:
    off = bytearray(h(STATE_SOLID_RED))
    off[6] = protocol.POWER_OFF
    state = protocol.parse_state(bytes(off))
    assert state is not None and not state.is_on
    assert protocol.parse_state(h(STATE_SOLID_RED)[:15]) is None
    assert protocol.parse_state(h("EC04006410003C010000640000")) is None


def test_notification_variants() -> None:
    ack = protocol.parse_notification(json_reply(9, 0x0A, "E0300000"))
    assert ack is not None and ack.payload == h("E0300000")
    empty = protocol.parse_notification(reply(4, 0x09, b'{"code":0,"payload":""}'))
    assert empty is not None and empty.payload == b""
    binary = protocol.parse_notification(h("040280000006071F0709080A1E0B"))
    assert binary is not None and binary.cmd == 0x1F and binary.payload == h("0709080A1E0B")
    # Synthetic pairing reply; the real one carries the controller's address.
    info = protocol.parse_notification(
        reply(1, 0x07, b'{"code":0,"payload":{"MAC":"AABBCC112233","lver":"x"}}')
    )
    assert info is not None and info.payload == {"MAC": "AABBCC112233", "lver": "x"}


@pytest.mark.parametrize(
    "data",
    [
        b"",
        h("0001800000020307"),
        h("04058000004D4E0A7B22"),
        reply(1, 0x0A, b"{not json"),
        reply(1, 0x0A, b'{"code"'),
    ],
)
def test_notification_rejects_partial_or_foreign_frames(data: bytes) -> None:
    assert protocol.parse_notification(data) is None


def test_non_hex_json_payload_is_none() -> None:
    notification = protocol.parse_notification(reply(1, 0x0A, b'{"code":1,"payload":"oops"}'))
    assert notification is not None and notification.code == 1 and notification.payload is None


# Advert


def test_advert_product_id() -> None:
    advert = protocol.parse_advertisement({SERVICE_DATA_UUID: service_data()})
    assert advert == protocol.AdvertInfo(product_id=0x86, ble_version=7, firmware=1)
    assert protocol.parse_advertisement({SERVICE_DATA_UUID: service_data()[:10]}) is None
    assert protocol.parse_advertisement({}) is None

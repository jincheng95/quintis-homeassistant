"""Effect frame decoding and patching, and restore data for each program."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.quintis import program, protocol
from custom_components.quintis.effects import SCENES, SCENES_BY_NAME
from custom_components.quintis.program import Effect, Music, Palette, Pattern, Solid, White
from custom_components.quintis.protocol import Colour, Direction, Paragraph


@pytest.mark.parametrize("scene", SCENES, ids=lambda scene: scene.name)
def test_every_scene_decodes_and_rebuilds(scene) -> None:
    fields = protocol.parse_effect(scene.payload)
    assert len(scene.payload) == 16 + 5 * len(fields.colours)
    assert (
        protocol.effect(
            fields.mode,
            fields.colours,
            brightness=fields.brightness,
            speed=fields.speed,
            opt=fields.opt,
            direction=fields.direction,
            paragraph=fields.paragraph,
            background=fields.background,
        )
        == scene.payload
    )


def test_patch_effect_changes_only_the_named_bytes() -> None:
    frame = protocol.effect(0x0D, [Colour(0, 100, 100)], brightness=70, speed=50, opt=3)
    patched = protocol.patch_effect(
        frame,
        brightness=20,
        speed=90,
        direction=Direction.BOTH,
        paragraph=Paragraph.MULTI_STEP,
        opt=1,
    )
    assert patched == protocol.effect(
        0x0D,
        [Colour(0, 100, 100)],
        brightness=20,
        speed=90,
        opt=1,
        direction=Direction.BOTH,
        paragraph=Paragraph.MULTI_STEP,
    )
    assert protocol.patch_effect(frame) == frame


@pytest.mark.parametrize(
    ("payload", "changes"),
    [
        (protocol.power(True), {"speed": 50}),
        (bytes.fromhex("E1210064"), {}),
        # The count byte claims two colours; one follows.
        (bytes.fromhex("E12100640D000103500000000000000200646400"), {}),
        (protocol.effect(0x0D, [Colour()], brightness=1, speed=1, opt=5), {"speed": 0}),
        (protocol.effect(0x0D, [Colour()], brightness=1, speed=1, opt=5), {"brightness": 101}),
        (protocol.effect(0x0D, [Colour()], brightness=1, speed=1, opt=5), {"opt": 256}),
    ],
)
def test_patch_effect_refuses(payload: bytes, changes: dict) -> None:
    with pytest.raises(ValueError):
        protocol.patch_effect(payload, **changes)


RED = Colour(0, 100, 100)
SPECS = [
    Solid(120, 80),
    White(),
    Effect(SCENES_BY_NAME["Christmas1"].payload, "Christmas1"),
    Effect(protocol.effect(0x0B, [RED], brightness=50, speed=20, opt=0x64)),
    Palette((RED, Colour(warm=100)), ordered=True),
    Palette((RED,)),
    Pattern(((RED,) * 6, (Colour(),) * 6), 1, 30),
    Music(4, (RED, Colour(240, 100, 100)), 75),
]


@pytest.mark.parametrize("spec", SPECS, ids=lambda spec: type(spec).__name__)
def test_dump_and_load_round_trip(spec: program.Spec) -> None:
    assert program.load(program.dump(spec)) == spec


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "disco"},
        {"kind": "effect", "frame": "zz"},
        {"kind": "effect", "frame": "E121"},
        {"kind": "solid", "hue": 400, "saturation": 0},
        {"kind": "palette", "colours": ["0064640000"] * 9, "ordered": False},
        {"kind": "palette", "colours": ["0064640000"] * 7, "ordered": True},
        {"kind": "pattern", "frames": [["0064640000"] * 5], "animation": 0, "speed": 50},
        {"kind": "pattern", "frames": [["0064640000"] * 6], "animation": 2, "speed": 50},
        {"kind": "music", "mode": 7, "colours": ["0064640000"], "sensitivity": 50},
        {"kind": "music", "mode": 1, "colours": ["0064640000"], "sensitivity": 0},
        {"kind": "music", "mode": 1, "colours": []},
        {},
        {"kind": "effect"},
    ],
)
def test_load_refuses_invalid_data(data: dict[str, Any]) -> None:
    assert program.load(data) is None


def test_scene_name_is_kept_only_for_the_scene_frame() -> None:
    scene = SCENES_BY_NAME["Christmas1"]
    dimmed = protocol.with_brightness(scene.payload, 10)
    faster = protocol.patch_effect(scene.payload, speed=90)
    assert program.load({"kind": "effect", "frame": dimmed.hex(), "scene": scene.name}) == (
        Effect(dimmed, scene.name)
    )
    assert program.load({"kind": "effect", "frame": faster.hex(), "scene": scene.name}) == (
        Effect(faster)
    )
    assert program.load({"kind": "effect", "frame": dimmed.hex(), "scene": "Disco"}) == (
        Effect(dimmed)
    )


def test_colours_load_within_the_frame_limit() -> None:
    assert program.load_colours(program.dump_colours([RED, Colour(warm=5)])) == (
        RED,
        Colour(warm=5),
    )
    for bad in (None, 3, [], ["0064640000"] * 9, ["zz"], ["0064"]):
        assert program.load_colours(bad) is None

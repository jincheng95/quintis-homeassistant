"""Mode table and shipped scenes."""

from __future__ import annotations

import csv
from pathlib import Path
import re

import pytest

from custom_components.quintis.effects import (
    BACKGROUND,
    DENSITY,
    DIRECTION,
    MODES,
    MODES_BY_ID,
    PARAGRAPH,
    SCENE_NAMES,
    SCENES,
    SPEED,
    TAIL,
    resolve_mode,
    resolve_music_mode,
)

FIXTURES = Path(__file__).parent / "fixtures"
SCENES_TSV = FIXTURES / "scenes.tsv"


def _rows() -> list[dict[str, str]]:
    with SCENES_TSV.open() as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def test_thirty_four_modes_without_the_unseen_bytes() -> None:
    assert len(MODES) == 34
    assert not {0x0C, 0x17, 0x18} & MODES_BY_ID.keys()
    assert len({mode.key for mode in MODES}) == 34


def test_default_opt_is_what_the_editor_sends() -> None:
    """Each custom-mode preview carries the editor's default option byte."""
    previews = re.findall(r" (E12101\S+)$", (FIXTURES / "modes_frames.txt").read_text(), re.M)
    sent = {bytes.fromhex(frame)[4]: bytes.fromhex(frame)[7] for frame in previews}
    assert sent == {mode.id: mode.default_opt for mode in MODES}


def test_scenes_may_differ_from_the_editor_default() -> None:
    """Scenes keep their captured option byte; Building blocks' only scene sends 0x50."""
    star = next(scene for scene in SCENES if scene.name == "Star")
    assert star.mode == 0x10 and star.payload[7] == 0x50
    assert MODES_BY_ID[0x10].default_opt == 0x64


# The per-mode controls of the Surplife editor, as the protocol notes list them.
EDITOR_CONTROLS = {
    frozenset(): "14",
    frozenset({SPEED}): "01 03 04 05 06 09 16 19 1B 1D 20",
    frozenset({SPEED, DENSITY}): "02 11 12 13 1C",
    frozenset({SPEED, BACKGROUND}): "07 08 0A 15 1E 22",
    frozenset({SPEED, DIRECTION}): "0E 0F 24 25",
    frozenset({SPEED, DIRECTION, BACKGROUND}): "0B 10 1A 1F 21 23",
    frozenset({SPEED, DIRECTION, BACKGROUND, TAIL, PARAGRAPH}): "0D",
}


def test_mode_without_speed_control_runs_at_100() -> None:
    """The editor sends speed 100 for Colorful and always bright and offers no slider."""
    previews = re.findall(r" (E12101\S+)$", (FIXTURES / "modes_frames.txt").read_text(), re.M)
    speeds = {bytes.fromhex(frame)[4]: bytes.fromhex(frame)[8] for frame in previews}
    assert {mode.id: mode.default_speed for mode in MODES} == speeds


def test_controls_per_mode() -> None:
    expected = {
        int(mode, 16): controls
        for controls, modes in EDITOR_CONTROLS.items()
        for mode in modes.split()
    }
    assert expected == {mode.id: mode.controls for mode in MODES}


def test_option_byte_controls_seen_on_the_wire() -> None:
    """Session 3: density and tail sliders move byte 7, direction moves byte 6, background bytes 10-14."""
    moved: dict[int, set[str]] = {}
    previous: dict[int, bytes] = {}
    for frame in re.findall(
        r"^W (E12101\S+)$", (FIXTURES / "session3_controls.txt").read_text(), re.M
    ):
        data = bytes.fromhex(frame)
        mode = data[4]
        if mode in previous:
            before = previous[mode]
            if before[6] != data[6]:
                moved.setdefault(mode, set()).add(DIRECTION)
            if before[7] != data[7]:
                moved.setdefault(mode, set()).add(TAIL if mode == 0x0D else DENSITY)
            if before[10:15] != data[10:15]:
                moved.setdefault(mode, set()).add(BACKGROUND)
        previous[mode] = data
    for mode_id, controls in moved.items():
        assert controls <= MODES_BY_ID[mode_id].controls, hex(mode_id)
    assert {mode for mode, controls in moved.items() if DENSITY in controls} == {0x02, 0x12, 0x1C}


@pytest.mark.parametrize(
    ("value", "number"),
    [(1, 1), ("gradient", 3), ("Background flashing", 6), ("6", 6), ("jump", 4)],
)
def test_resolve_music_mode(value: int | str, number: int) -> None:
    assert resolve_music_mode(value).id == number


@pytest.mark.parametrize("value", [0, 7, "disco", True])
def test_resolve_music_mode_rejects_unknown(value: int | str) -> None:
    with pytest.raises(ValueError):
        resolve_music_mode(value)


def test_ninety_six_scenes_match_the_table() -> None:
    """Every scene ships as captured, except Sports, which carries the app's defaults."""
    rows = {row["scene"]: bytes.fromhex(row["hex"]) for row in _rows()}
    assert SCENE_NAMES == list(rows)
    for scene in SCENES:
        captured = rows[scene.name]
        if scene.name == "Sports":
            assert (captured[3], captured[8]) == (0x63, 0x01)
            assert (scene.brightness, scene.speed) == (100, 80)
            assert scene.payload[:3] + scene.payload[4:8] + scene.payload[9:] == (
                captured[:3] + captured[4:8] + captured[9:]
            )
        else:
            assert scene.payload == captured


@pytest.mark.parametrize(
    ("value", "mode_id"),
    [
        (0x0D, 0x0D),
        ("Meteor", 0x0D),
        ("meteor", 0x0D),
        ("0D", 0x0D),
        ("0x0d", 0x0D),
        ("10", 0x10),
        ("Building Blocks", 0x10),
        ("Color-by-color asynchronous flashing", 0x22),
        ("shuttle_2", 0x25),
        (" Shuttle 2 ", 0x25),
    ],
)
def test_resolve_mode(value: int | str, mode_id: int) -> None:
    assert resolve_mode(value).id == mode_id


@pytest.mark.parametrize("value", [0x0C, 0x17, "0C", "sparkle", True, 0x26])
def test_resolve_mode_rejects_unknown(value: int | str) -> None:
    with pytest.raises(ValueError):
        resolve_mode(value)

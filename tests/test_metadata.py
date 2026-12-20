"""services.yaml, strings, icons and schemas describe the same actions and entities."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from custom_components.quintis import number, select, services
from custom_components.quintis.effects import DIRECTIONS, MODE_KEYS, MUSIC_MODE_KEYS, PARAGRAPHS
from custom_components.quintis.program import PROGRAMS

PACKAGE = Path(__file__).parent.parent / "custom_components" / "quintis"
SCHEMAS = {
    "set_effect": services.SET_EFFECT_SCHEMA,
    "set_palette": services.SET_PALETTE_SCHEMA,
    "set_pattern": services.SET_PATTERN_SCHEMA,
    "set_music_mode": services.SET_MUSIC_MODE_SCHEMA,
    "send_raw": services.SEND_RAW_SCHEMA,
    "get_scenes": services.GET_SCENES_SCHEMA,
}


def test_actions_agree() -> None:
    described = yaml.safe_load((PACKAGE / "services.yaml").read_text())
    strings = json.loads((PACKAGE / "strings.json").read_text())
    assert json.loads((PACKAGE / "translations" / "en.json").read_text()) == strings
    assert described.keys() == strings["services"].keys() == SCHEMAS.keys()
    for name, schema in SCHEMAS.items():
        fields = {str(key) for key in schema}
        assert set(described[name]["fields"]) == fields, name
        assert set(strings["services"][name]["fields"]) == fields, name
    assert described["set_effect"]["fields"]["mode"]["selector"]["select"]["options"] == list(
        MODE_KEYS
    )
    assert list(strings["selector"]["mode"]["options"]) == list(MODE_KEYS)
    assert described["set_music_mode"]["fields"]["mode"]["selector"]["select"]["options"] == list(
        MUSIC_MODE_KEYS
    )
    assert list(strings["selector"]["music_mode"]["options"]) == list(MUSIC_MODE_KEYS)
    assert set(strings["selector"]["direction"]["options"]) == set(DIRECTIONS)
    assert set(strings["selector"]["paragraph"]["options"]) == set(PARAGRAPHS)


def test_entities_agree() -> None:
    strings = json.loads((PACKAGE / "strings.json").read_text())["entity"]
    icons = json.loads((PACKAGE / "icons.json").read_text())["entity"]
    platforms = {
        "number": {description.key for description in number.NUMBERS},
        "select": {description.key for description in select.SELECTS},
        "sensor": {"program"},
    }
    for platform, keys in platforms.items():
        assert set(strings[platform]) == keys == set(icons[platform]), platform
    options = {description.key: description.options for description in select.SELECTS}
    assert options["effect_mode"] == list(MODE_KEYS)
    assert options["music_mode"] == list(MUSIC_MODE_KEYS)
    for key, values in options.items():
        assert list(strings["select"][key]["state"]) == values, key
    assert list(strings["sensor"]["program"]["state"]) == list(PROGRAMS)

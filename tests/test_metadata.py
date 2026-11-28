"""services.yaml, strings and schemas describe the same actions."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from custom_components.quintis import services
from custom_components.quintis.effects import MODE_KEYS, MUSIC_MODE_KEYS

PACKAGE = Path(__file__).parent.parent / "custom_components" / "quintis"
SCHEMAS = {
    "set_effect": services.SET_EFFECT_SCHEMA,
    "set_palette": services.SET_PALETTE_SCHEMA,
    "set_pattern": services.SET_PATTERN_SCHEMA,
    "set_music_mode": services.SET_MUSIC_MODE_SCHEMA,
    "send_raw": services.SEND_RAW_SCHEMA,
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
    assert set(strings["selector"]["direction"]["options"]) == set(services.DIRECTIONS)
    assert set(strings["selector"]["paragraph"]["options"]) == set(services.PARAGRAPHS)

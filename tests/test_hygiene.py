"""Public-repo hygiene: no device identity anywhere in the tree except the synthetic values."""

from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).parent.parent
SUFFIXES = (".py", ".json", ".yaml", ".md", ".txt", ".tsv", ".toml")

# Synthetic addresses and names from tests/common.py, the mock adapter, the
# Bluetooth base UUID tail, and one 12-hex control payload (the pairing step 2
# reply) that is not an address.
ALLOWED = {
    "00805F9B34FB",
    "AA:BB:CC:11:22:33",
    "AA:BB:CC:44:55:66",
    "AA:BB:CC:77:88:99",
    "00:00:00:00:00:01",
    "AABBCC112233",
    "0709080A1E0B",
    "IOTBT233",
    "IOTBT566",
}
PATTERNS = {
    "address": re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"),
    "bare address": re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])"),
    "advertised name": re.compile(r"IOTBT[0-9A-Fa-f]{3}\b"),
    "module ID": re.compile(r"\b[A-Z]{2}\d{3}-[A-Z]{2}\d+"),
    "firmware string": re.compile(r"\bBT\.[0-9A-F]{2}\."),
    "service-data address": re.compile(r"5B07[0-9A-F]{12}", re.IGNORECASE),
    "email address": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
}


def _files() -> list[Path]:
    return [
        path
        for path in ROOT.rglob("*")
        if path.suffix in SUFFIXES
        and path.is_file()
        and path != Path(__file__)
        and not {".git", ".venv"} & set(path.parts)
    ]


def test_no_device_identity() -> None:
    found: dict[str, set[str]] = {}
    for path in _files():
        text = path.read_text(errors="ignore")
        for label, pattern in PATTERNS.items():
            for match in pattern.findall(text):
                if match.upper() not in {value.upper() for value in ALLOWED}:
                    found.setdefault(f"{path.relative_to(ROOT)}: {label}", set()).add(match)
    assert not found


def test_gate_catches_each_form() -> None:
    samples = {
        "address": "0A:1B:2C:3D:4E:5F",
        "bare address": "0A1B2C3D4E5F",
        "advertised name": "IOTBT9F1",
        "module ID": "QQ123-RS45678",
        "firmware string": "BT.7A.0099.01.02,V7",
        "service-data address": "5b070a1b2c3d4e5f0086",
        "email address": "someone@example.org",
    }
    for label, sample in samples.items():
        assert PATTERNS[label].search(sample), label

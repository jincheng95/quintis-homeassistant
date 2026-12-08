# Contributing

## Provenance

This integration was written with AI assistance (Claude). Each action in the README was exercised against a real controller during development and checked against the controller's state reports. That is a record of testing, not a guarantee for every commit. Contributions are reviewed the same way, by reading the code and by checking behaviour on a controller where possible.

## Layout

| Path | Contents |
|---|---|
| `custom_components/quintis/protocol.py` | Framing, colour tuple, command builders and parsers. No Home Assistant imports |
| `custom_components/quintis/effects.py` | Effect modes, music modes and built-in scenes. No Home Assistant imports |
| `custom_components/quintis/device.py` | Bluetooth connection on bleak-retry-connector. No Home Assistant imports |
| `custom_components/quintis/program.py` | What the string shows, how to resend it, and its restore data. No Home Assistant imports |
| `custom_components/quintis/coordinator.py` | Shared state of one controller and the only path that writes to it |
| `custom_components/quintis/` (rest) | Config flow, entities, actions, diagnostics |
| `tests/` | pytest suite with a fake Bluetooth client |
| `tests/fixtures/` | Control payloads derived from app traffic. No device identity |
| `docs/PROTOCOL.md` | Protocol reference |

## Run the tests

Install [uv](https://docs.astral.sh/uv/), then from the repository root:

```sh
uv run --no-project --with-requirements requirements_test.txt --python 3.14 -- pytest
```

Lint:

```sh
uvx ruff check .
```

## Rules for changes

- Test behaviour, not lines. Protocol changes need a byte-for-byte test against a captured frame.
- Keep `protocol.py`, `effects.py`, `program.py` and `device.py` free of Home Assistant imports.
- Entities read state from the coordinator and write through it; they keep no state of their own.
- Keep `services.yaml`, `strings.json`, `icons.json` and `translations/en.json` in step; `tests/test_metadata.py` checks them.
- Docstrings and comments state what the code does and any non-obvious constraint. Mark a protocol unknown once, where it matters.
- Never commit a real Bluetooth address, advertised name suffix, firmware string or module ID. `tests/test_hygiene.py` checks every file. Test values are synthetic.

## Add a product

1. Add an entry to `PRODUCTS` in `protocol.py` with the product ID, model name and whether it has a warm-white channel.
2. Add captured frames for the new product as test vectors.
3. Update the supported hardware table in `README.md`.

## Report a bug

Use the bug report template. It asks for the product ID, the firmware family, the Home Assistant version and a debug log.

## Releases

1. Update `CHANGELOG.md` and the `version` in `manifest.json`.
2. Tag `v<version>` and publish a GitHub release. HACS offers the five latest releases.

# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-11-28

### Added

- Bluetooth discovery and setup for Zengge IOTBT controllers with product ID `0x86`, sold as Quintis LED lights.
- Light entity with on, off, brightness, HS colour, the warm-white channel and the 96 built-in Surplife scenes.
- State from the controller's notifications while connected.
- Actions `quintis.set_effect`, `quintis.set_palette` (random or ordered), `quintis.set_pattern`, `quintis.set_music_mode` and `quintis.send_raw`.
- Brand icon.
- Diagnostics with the Bluetooth address redacted.
- Protocol reference in `docs/PROTOCOL.md`.

[0.1.0]: https://github.com/jincheng95/quintis-homeassistant/releases/tag/v0.1.0

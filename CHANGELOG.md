# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `quintis.get_scenes` returns each built-in scene's effect mode, speed, direction, background and colours, so dashboards can preview scenes.

## [0.2.0] - 2026-12-08

### Added

- Select entities for the effect mode, direction, paragraph and music mode.
- Number entities for speed, density, tail and music sensitivity.
- Diagnostic sensor for the running program.
- Each control is available only when the running program and mode take it. Direction, density, tail, paragraph and sensitivity are optimistic.
- The light stores what Home Assistant last sent and restores it after a restart, so brightness and the controls keep working when the controller reports the same program.

### Changed

- A state report with a different effect speed no longer overrides a command within two seconds of it. A speed change made elsewhere in that window is seen at the next connection.

## [0.1.0] - 2026-11-28

### Added

- Bluetooth discovery and setup for Zengge IOTBT controllers with product ID `0x86`, sold as Quintis LED lights.
- Light entity with on, off, brightness, HS colour, the warm-white channel and the 96 built-in Surplife scenes.
- State from the controller's notifications while connected.
- Actions `quintis.set_effect`, `quintis.set_palette` (random or ordered), `quintis.set_pattern`, `quintis.set_music_mode` and `quintis.send_raw`.
- Brand icon.
- Diagnostics with the Bluetooth address redacted.
- Protocol reference in `docs/PROTOCOL.md`.

[0.2.0]: https://github.com/jincheng95/quintis-homeassistant/releases/tag/v0.2.0
[0.1.0]: https://github.com/jincheng95/quintis-homeassistant/releases/tag/v0.1.0

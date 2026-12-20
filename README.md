# Quintis LED Lights for Home Assistant

Local Bluetooth control of Quintis LED string and icicle lights. The lights run on a Zengge IOTBT controller (product ID `0x86`) and are made for the Surplife phone app. They advertise as `IOTBT…`. The integration talks to the controller directly, through a local Bluetooth adapter or an ESPHome Bluetooth proxy. No cloud account is involved.

Other brands built on the same Zengge controller and product ID may work, but they are untested.

This integration was written with AI assistance (Claude). Each action in this README was exercised against a real controller during development and checked against the controller's state reports: turning on with colour and brightness, white mode, a scene by name, `set_effect`, `set_palette`, `set_pattern`, `set_music_mode`, `update_entity`, turning off and `send_raw`. That is a record of testing, not a guarantee for every commit. The select, number and sensor entities added in 0.2.0 are covered by the test suite but have not yet been exercised on a controller.

## Supported hardware

| Controller | Product ID | Sold as | Channels | Status |
|---|---|---|---|---|
| Zengge IOTBT | `0x86` | Quintis LED string and icicle lights (Surplife app) | RGB plus warm white | Supported |
| Zengge IOTBT | `0x86` | Other brands on the same controller | RGB plus warm white | May work, untested |

The product ID is in the controller's Bluetooth advert. Other product IDs are refused during setup. See [Report a new product ID](#report-a-new-product-id).

## What works

| Feature | How |
|---|---|
| On, off, brightness | Light entity |
| Solid colour | Light entity, HS colour mode |
| Warm-white channel | Light entity, white mode |
| 96 built-in Surplife scenes | Light entity `effect` |
| Effect mode, speed, direction, density, tail, paragraph | Select and number entities, or `quintis.set_effect` for your own colours |
| Static multicolour, random or ordered | `quintis.set_palette` |
| Painted patterns | `quintis.set_pattern` |
| Music from the controller's microphone | Music mode and sensitivity entities, or `quintis.set_music_mode` |
| What each built-in scene plays, for dashboards | `quintis.get_scenes` |
| Raw commands for protocol work | `quintis.send_raw` |
| State from the controller | Pushed while connected |
| Diagnostics | Download from the device page; the address is redacted |

## Not implemented

- Music driven by the phone (phone microphone and phone music).
- Schedules stored on the controller.
- Carousel lists (playlists of effects). A carousel started from the app shows as `program: carousel`.
- Infrared and Bluetooth remote settings.

## Install

### HACS

1. Open HACS.
2. Open the menu, choose **Custom repositories**.
3. Add `https://github.com/jincheng95/quintis-homeassistant` with type **Integration**.
4. Install **Quintis LED Lights**.
5. Restart Home Assistant.

### Manual

1. Copy `custom_components/quintis` into the `custom_components` folder of your Home Assistant configuration.
2. Restart Home Assistant.

Home Assistant 2026.10 or newer is required, with the Bluetooth integration set up.

## Setup

1. Close the Surplife app on every phone. The controller accepts one connection at a time.
2. Home Assistant discovers the light over Bluetooth. Accept the discovery under **Settings → Devices & services**.
3. If it is not discovered, choose **Add integration → Quintis LED Lights** and pick the light from the list.

When the advert does not carry the product ID, setup connects once to read it.

## Connection behaviour

- The integration connects when a command is sent and disconnects after 30 seconds without activity, so the phone app can connect again.
- On each connection it sets the controller's clock to Home Assistant's local time and reads the current state.
- While connected, the controller reports its state. While disconnected, the state shown is the last known one. Changes made with the phone app or the infrared remote reach Home Assistant only at the next connection.
- `homeassistant.update_entity` connects and reads the state.

## Light entity

| Feature | Detail |
|---|---|
| Colour modes | HS, and white for the warm-white channel |
| Brightness | 1–100 % on the controller |
| Effects | The 96 built-in Surplife scenes. A scene plays at the current brightness |
| Attribute `program` | `solid`, `white`, `palette`, `effect`, `pattern`, `music` or `carousel` |
| Attributes `effect_mode`, `effect_speed` | Mode and speed of a running effect or carousel entry |
| Attribute `music_mode` | Running music mode |

A brightness change alone resends what Home Assistant last sent at the new brightness. When the string shows something set elsewhere, for example by the app, its colours are unknown and a brightness change is refused with an error. Pick an effect or colour first.

The light also stores what Home Assistant last sent. After a restart it is restored, and kept if the controller's first state report matches it.

## Entities

Every entity belongs to the light's device. Entity IDs below assume a light named `icicles`.

| Entity | Type | Available when | Value |
|---|---|---|---|
| `select.icicles_effect_mode` | Select, 34 modes | Always | Reported. The running effect mode; empty for other programs and for a carousel |
| `number.icicles_speed` | Number 1–100 | An effect sent by Home Assistant whose mode has a speed, or a pattern sent by Home Assistant | Reported |
| `select.icicles_direction` | Select: forward, reverse, both | An effect sent by Home Assistant whose mode takes direction | Optimistic |
| `number.icicles_density` | Number 1–100 | An effect sent by Home Assistant in mode `02`, `11`, `12`, `13` or `1C` | Optimistic |
| `number.icicles_tail` | Number 1–5 | An effect sent by Home Assistant in Meteor (`0D`) | Optimistic |
| `select.icicles_paragraph` | Select: single hop, circulation, multi step | An effect sent by Home Assistant in Meteor (`0D`) | Optimistic |
| `select.icicles_music_mode` | Select, 6 modes | Always | Reported. The running music mode; empty for other programs |
| `number.icicles_music_sensitivity` | Number 1–100 | Music sent by Home Assistant | Optimistic |
| `sensor.icicles_program` | Diagnostic sensor | Always | Reported. Same as the light's `program` attribute |

Which controls a mode takes follows the [effect modes](#effect-modes) table. Every entity is unavailable while the light is out of Bluetooth range. Direction, density, tail, paragraph and sensitivity are configuration entities.

- **Reported** values come from the controller's state reports and from Home Assistant's own commands. After a restart they read unknown until the controller first reports, like the light's own state.
- **Optimistic** values are what Home Assistant last sent. The controller does not report them. They survive a restart with the light's stored state.
- Paragraph is sent as the Surplife app sends it. What it changes on the lights is undescribed.

### Changing a control

- Changing speed, direction, density, tail, paragraph or sensitivity resends the running effect, pattern or music with that one setting changed. Colours, background and brightness stay as they were.
- A change turns the light on if it is off.
- A built-in scene keeps its name in the light's `effect` only while its frame is unchanged. After a speed or direction change the light shows no scene.
- Changes through the entities, the light and the actions all update each other.

### Picking an effect or music mode

- Picking an effect mode runs it with the colours Home Assistant last sent in an effect, palette or music program. Before any were sent it uses six hues: 0, 300, 240, 180, 120 and 60.
- Speed carries over from the running effect when both modes have one. Direction, paragraph, background, tail and density carry over only from an effect Home Assistant sent, where both modes take the control. Everything else takes the app's defaults.
- Picking a music mode starts it with the same colours, at the sensitivity of music Home Assistant sent, or 60.
- Brightness stays as it was.

### Set elsewhere

The state report carries the program, the effect or music mode and the speed. Nothing else. So Home Assistant notices a change made with the phone app or the remote only when it changes one of those.

- When it notices, the effect mode, music mode and program show what is running. Speed, direction, density, tail, paragraph and sensitivity go unavailable until you pick a mode or effect in Home Assistant, because changing them would mean resending colours Home Assistant does not know.
- A control that goes stale while Home Assistant is disconnected is refused with an error when the next connection reveals the change. Nothing is sent.
- A change that keeps the program, mode and speed goes unseen, for example new colours, direction or tail on the same effect at the same speed. The controls keep showing Home Assistant's values, and the next control change resends Home Assistant's effect over the app's.
- For two seconds after a Home Assistant command, a report that disagrees with it is taken as older and ignored. A change made with the app or remote in that window is seen at the next connection or `homeassistant.update_entity`.

## Actions

All actions target a light entity of this integration.

### Colours

Every action takes colours as mappings of `hue` (0–359), `saturation`, `value` and `warm` (0–100).

| Given | Result |
|---|---|
| `{hue: 120}` | Green; saturation and value default to 100 |
| `{saturation: 0}` | RGB white |
| `{warm: 100}` | Warm-white channel alone |
| `{value: 0}` | Unlit slot |

### `quintis.set_effect`

Runs one effect mode with your colours. The controller animates it on its own.

| Field | Values | Default |
|---|---|---|
| `mode` | Mode key, Surplife name, mode byte, or hex ID such as `"0D"` | required |
| `colors` | 1–8 colours | required |
| `speed` | 1–100 | 80; 100 for mode `14` |
| `brightness` | 1–100 % | 100 |
| `direction` | `forward`, `reverse`, `both` | `forward` |
| `tail` | 1–5 | 5 |
| `density` | 1–100 | 80 |
| `paragraph` | `single_hop`, `circulation`, `multi_step` | `single_hop` |
| `background` | One colour for the unlit bulbs | black |
| `opt` | 0–255, raw option byte | per mode |
| `force` | Send controls the mode does not offer | false |

Each mode accepts only the controls the Surplife editor offers for it. Other controls are refused unless `force` is set. Whether the controller honours them is untested. `tail`, `density` and `opt` write the same byte, so give at most one.

```yaml
action: quintis.set_effect
target:
  entity_id: light.icicles
data:
  mode: meteor
  colors: [{hue: 240}, {saturation: 0}]
  speed: 40
  tail: 5
  direction: reverse
```

### `quintis.set_palette`

Shows colours without motion.

| Field | Values | Default |
|---|---|---|
| `colors` | 1–8 colours for `random`, 1–6 for `ordered` | required |
| `brightness` | 1–100 % | 100 |
| `order` | `random`: scattered over the bulbs at random. `ordered`: repeated in order on the 6 bulbs of each drop | `random` |

```yaml
action: quintis.set_palette
target:
  entity_id: light.icicles
data:
  colors: [{hue: 0}, {hue: 0}, {saturation: 0}, {saturation: 0}, {hue: 120}, {hue: 120}]
  order: ordered
```

### `quintis.set_pattern`

Paints 6 bulbs. The controller repeats them along the whole string. Several frames play in order.

| Field | Values | Default |
|---|---|---|
| `frames` | 1–6 frames of exactly 6 colours | required |
| `animation` | 0 or 1 | 0 |
| `speed` | 1–100 | 80 |

```yaml
action: quintis.set_pattern
target:
  entity_id: light.icicles
data:
  frames:
    - [{hue: 0}, {value: 0}, {hue: 120}, {value: 0}, {saturation: 0}, {value: 0}]
    - [{value: 0}, {hue: 0}, {value: 0}, {hue: 120}, {value: 0}, {saturation: 0}]
  speed: 30
```

### `quintis.set_music_mode`

Starts a music mode driven by the controller's own microphone.

| Field | Values | Default |
|---|---|---|
| `mode` | 1–6 or mode key | required |
| `colors` | 1–8 colours | Hues 0, 300, 240, 180, 120, 60 |
| `brightness` | 1–100 % | 100 |
| `sensitivity` | 1–100 | 60 |

```yaml
action: quintis.set_music_mode
target:
  entity_id: light.icicles
data:
  mode: gradient
  sensitivity: 70
```

### `quintis.get_scenes`

Returns the 96 built-in scenes as they play, decoded from their payloads, so a dashboard can show each one before it is chosen. Sends nothing to the controller.

```yaml
action: quintis.get_scenes
target:
  entity_id: light.icicles
response_variable: scenes
```

Each entry has `name`, `category`, `mode` (an effect mode key, see below), `speed` (1-100), `direction` (`forward`, `reverse` or `both`), `background` and `colors`. A colour has `hue` (0-359) and `saturation`, `value` and `warm` (0-100).

### `quintis.send_raw`

Writes one control payload and returns the notifications that follow. Meant for protocol work. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

| Field | Values | Default |
|---|---|---|
| `payload` | Hex, spaces allowed, without the transport header | required |
| `cmd` | Transport command byte | 10 (`0x0A`, control) |
| `listen` | Seconds to collect notifications | 1 |
| `force` | Allow the pairing commands | false |

```yaml
action: quintis.send_raw
target:
  entity_id: light.icicles
data:
  payload: "EA 81 8A 8B 59"
response_variable: reply
```

The pairing commands (`cmd` 7, 9, 30, 31) are refused unless `force` is set. Command 9 writes a network setting; do not send it.

## Effect modes

| ID | Key | Controls besides speed |
|---|---|---|
| `01` | `synchronized_breathing` | |
| `02` | `asynchronous_breathing` | density |
| `03` | `synchronous_transition` | |
| `04` | `asynchronous_transition` | |
| `05` | `synchronized_gradient` | |
| `06` | `asynchronous_gradient` | |
| `07` | `synchronized_strobe` | background |
| `08` | `asynchronous_strobe` | background |
| `09` | `stars_twinkling` | |
| `0A` | `blossom` | background |
| `0B` | `horse_racing` | direction, background |
| `0D` | `meteor` | direction, background, tail, paragraph |
| `0E` | `running_water` | direction |
| `0F` | `cover` | direction |
| `10` | `building_blocks` | direction, background |
| `11` | `fill_gradient` | density |
| `12` | `fill_transition` | density |
| `13` | `fill_breath` | density |
| `14` | `colorful_and_always_bright` | none; no speed either |
| `15` | `colorful_flashes` | background |
| `16` | `colorful_breath` | |
| `19` | `collision` | |
| `1A` | `interval` | direction, background |
| `1B` | `gorgeous` | |
| `1C` | `segmented_asynchronous_breathing` | density |
| `1D` | `segmented_asynchronous_jump` | |
| `1E` | `segmented_asynchronous_strobe` | background |
| `1F` | `colorful_horse_racing` | direction, background |
| `20` | `blinking_transition` | |
| `21` | `squirm` | direction, background |
| `22` | `color_by_color_asynchronous_flashing` | background |
| `23` | `accumulation` | direction, background |
| `24` | `shuttle` | direction |
| `25` | `shuttle_2` | direction |

## Music modes

| Number | Key |
|---|---|
| 1 | `synchronized_breathing` |
| 2 | `asynchronous_breathing` |
| 3 | `gradient` |
| 4 | `jump` |
| 5 | `strobe` |
| 6 | `background_flashing` |

## Limits and unknowns

| Limit | Detail |
|---|---|
| Painted patterns | Six bulbs, repeated along the string. This is the controller's own limit |
| Static palette | Random order keeps at most eight colours, placed at random. Ordered keeps the first six, repeated per drop |
| One connection | The phone app and Home Assistant cannot be connected at the same time |
| State from elsewhere | Changes from the phone app or the remote reach Home Assistant at its next connection |
| Hidden controls | Controls sent with `force` may be ignored by the controller |
| Paragraph | The look of the three paragraph settings is undescribed |
| Pattern animations | The looks of animation 0 and 1 are undescribed |
| Modes `0C`, `17`, `18` | Exist in the numbering but are not offered |

## Troubleshooting

| Symptom | Check |
|---|---|
| Light not discovered | The light is in range of an adapter or ESPHome proxy with active scanning. Passive scanning hides the name and product ID |
| Setup or commands fail to connect | The Surplife app is closed on every phone |
| Commands fail now and then | Move a Bluetooth proxy closer. A signal below about −80 dBm is unreliable |
| State looks stale | Run `homeassistant.update_entity` on the light |
| Brightness change refused | The string shows something set elsewhere. Pick an effect or colour first |
| Speed or another control unavailable | The running program does not take it, or it was set elsewhere. Pick an effect mode first |

### Debug logging

Enable it from the integration's page (**Enable debug logging**), or in `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.quintis: debug
```

The log shows every frame written and every notification received.

## Report a new product ID

1. Open **Settings → Devices & services → Bluetooth** and find the light in the advertisement monitor.
2. Copy the service data for `00005a00-0000-1000-8000-00805f9b34fb`.
3. Bytes 9 and 10 are the product ID. Bytes 3 to 8 are the light's address; remove them before posting.
4. Open a [new device request](https://github.com/jincheng95/quintis-homeassistant/issues/new/choose) with the product ID, what the lights are sold as, and which app controls them.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). The protocol reference is [docs/PROTOCOL.md](docs/PROTOCOL.md).

## License

MIT. See [LICENSE](LICENSE).

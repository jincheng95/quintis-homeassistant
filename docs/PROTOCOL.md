# Zengge IOTBT Bluetooth protocol, product 0x86

Reference for the Bluetooth LE protocol of the Zengge IOTBT string-light controller with product ID `0x86`, as used by the Surplife app. All values are hex unless noted.

## Status labels

| Label | Meaning |
|---|---|
| Sent | The integration sends this command |
| Decoded | The layout is known; the integration does not send it |
| Unknown | Marked where a byte's meaning is not known |

## Device identification

| Item | Value |
|---|---|
| Advertised name | `IOTBT` plus three hex characters |
| Manufacturer ID | `5A00` (23040) |
| Service data UUID | `00005a00-0000-1000-8000-00805f9b34fb` (also seen as `00005a02-…`) |
| Connectable | Yes, public address |

### Service data layout

| Offset | Bytes | Field |
|---|---|---|
| 0 | 1 | Status byte |
| 1 | 1 | BLE protocol version (`07`) |
| 2 | 6 | Device address |
| 8 | 2 | Product ID, big-endian (`00 86`) |
| 10 | 1 | Firmware version |
| 11 | 1 | LED version |
| 12 | 1 | Check-key flag |
| 13 | 1 | Firmware flags |

The manufacturer data fills the whole advert, so the name and service data arrive in the scan response. A passive scanner sees only the manufacturer data. The manufacturer data carries a state block after a leading status byte, but it is not reliable as state.

## GATT

| Item | UUID |
|---|---|
| Service | `0000ffff-0000-1000-8000-00805f9b34fb` |
| Write, without response | `0000ff01-0000-1000-8000-00805f9b34fb` |
| Notify | `0000ff02-0000-1000-8000-00805f9b34fb` |
| Second service, unused | `0000fe00-…` with `ff11` and `ff22` |

- No bonding, no pairing key, no encryption.
- The Surplife app requests an MTU of 247.
- Enable notifications on `ff02` before writing.

## Transport frame

Every write:

```
00 <seq> 80 00 <len hi> <len lo> <len+1> <cmd> <payload>
```

| Field | Meaning |
|---|---|
| `seq` | Write counter. Starts at `01` on each connection and increments per write. The wrap after `FF` is unknown |
| `80 00` | Single complete segment. The multi-segment form is unknown |
| `len` | Payload length, big-endian |
| `len+1` | One byte. Caps the payload at 254 bytes |
| `cmd` | Transport command |

Every notification uses the same layout with `04` in the first byte. Its `seq` is the controller's own counter and does not echo the write.

| `cmd` | Use |
|---|---|
| `0A` | Control. Replies carry JSON `{"code":0,"payload":"<hex>"}` |
| `0C` | Unsolicited state notification, same JSON form with a state block |
| `07`, `1F`, `1E`, `09` | Pairing steps of the app. Control does not depend on them. Do not send `09`; it writes a network setting |

## Colour tuple

Five bytes: `<hue/2> <sat> <V> 00 <W>`.

| Byte | Meaning |
|---|---|
| 0 | Hue in degrees, divided by 2 |
| 1 | Saturation 0–100. Bit 7 carries the low bit of an odd hue |
| 2 | Value 0–100 |
| 3 | Written as `00`. Unknown |
| 4 | Warm-white level 0–100 |

Equivalently, bytes 0–1 are the 16-bit value `(hue << 7) | sat`, high byte first.

| Colour | Tuple |
|---|---|
| Red | `00 64 64 00 00` |
| 89°, 93 % | `2C DD 64 00 00` |
| RGB white | `00 00 64 00 00` |
| Warm white | `00 00 00 00 64` |
| Off | `00 00 00 00 00` |

## Control commands sent by the integration

All are payloads for transport `cmd` `0A`.

| Command | Payload |
|---|---|
| Power | `E0 01 00 23` on, `E0 01 00 24` off, then 10 × `00` |
| Solid colour | `E0 01 00 C1 <tuple> 00 00 14 00 00` |
| Static palette, random placement | `EC 07 00 <bright> <count> <count × tuple>` |
| Static palette, ordered | `EC 01 00 <bright> <tuples>`, see [Ordered static palette](#ordered-static-palette-ec-01) |
| Effect | `E1 21 …`, see [Effect](#effect) |
| Device-microphone music | `EC 03 01 <bright> <mode 01–06> 00 <sensitivity> <count> <count × tuple>` |
| Painted sequence | Three writes, see [Painted sequence](#painted-sequence-ec-12) |
| Set clock | `10 14 <yy> <mm> <dd> <hh> <mm> <ss> <dow> 00 0F <sum>` |
| State query | `EA 81 8A 8B 59` |

- `bright` and `sensitivity` are 1–100.
- The static palette keeps at most 8 entries and scatters them over the bulbs at random.
- In the clock command, `yy` is the year minus 2000 and `dow` is the ISO weekday (Friday is `05`). Whether Sunday is `00` or `07` is unknown. `sum` is the low byte of the sum of all bytes before it.
- The Surplife app sends the clock and the state query on every connection.
- The music frame's byte after the mode is always `00`. It is probably the app's "afterglow" switch.

### Effect

```
E1 21 <src> <bright> <mode> <para> <dir> <opt> <speed> 00 <bg tuple> <count> <count × tuple>
```

| Field | Values |
|---|---|
| `src` | `00` built-in or saved effect, `01` editor preview. Previews draw no state notification |
| `bright` | 1–100 |
| `mode` | Effect mode, see below |
| `para` | `00` single hop, `01` circulation, `02` multi step |
| `dir` | `01` forward, `02` reverse, `05` both ways |
| `opt` | Tail length 1–5 for mode `0D`. Density 1–100 for modes `02`, `11`, `12`, `13`, `1C`. `64` otherwise |
| `speed` | 1–100 |
| `bg` | Background colour for unlit bulbs; zeros for none |
| `count` | 1–8 colours |

Built-in scenes are `E1 21` payloads with `src 00`. A brightness or speed change resends the whole frame.

### Effect modes and editor controls

The app's editor offers these controls per mode. Whether the controller honours a byte the editor hides is untested.

| Mode | Name | Controls |
|---|---|---|
| `01` | Synchronized breathing | speed |
| `02` | Asynchronous breathing | speed, density |
| `03` | Synchronous transition | speed |
| `04` | Asynchronous transition | speed |
| `05` | Synchronized gradient | speed |
| `06` | Asynchronous gradient | speed |
| `07` | Synchronized strobe | speed, background |
| `08` | Asynchronous strobe | speed, background |
| `09` | Stars twinkling | speed |
| `0A` | Blossom | speed, background |
| `0B` | Horse racing | speed, direction, background |
| `0D` | Meteor | speed, direction, background, tail, paragraph |
| `0E` | Running water | speed, direction |
| `0F` | Cover | speed, direction |
| `10` | Building blocks | speed, direction, background |
| `11` | Fill gradient | speed, density |
| `12` | Fill transition | speed, density |
| `13` | Fill breath | speed, density |
| `14` | Colorful and always bright | none; speed is sent as `64` |
| `15` | Colorful flashes | speed, background |
| `16` | Colorful breath | speed |
| `19` | Collision | speed |
| `1A` | Interval | speed, direction, background |
| `1B` | Gorgeous | speed |
| `1C` | Segmented asynchronous breathing | speed, density |
| `1D` | Segmented asynchronous jump | speed |
| `1E` | Segmented asynchronous strobe | speed, background |
| `1F` | Colorful horse racing | speed, direction, background |
| `20` | Blinking transition | speed |
| `21` | Squirm | speed, direction, background |
| `22` | Color-by-color asynchronous flashing | speed, background |
| `23` | Accumulation | speed, direction, background |
| `24` | Shuttle | speed, direction |
| `25` | Shuttle 2 | speed, direction |

Modes `0C`, `17` and `18` exist in the numbering but the app never sends them. Editor defaults are speed 80, density 80 and tail 5.

### Music modes

| Mode | Name |
|---|---|
| `01` | Synchronized breathing |
| `02` | Asynchronous breathing |
| `03` | Gradient |
| `04` | Jump |
| `05` | Strobe |
| `06` | Background flashing |

App defaults are brightness 100, sensitivity 60, and six colours at hues 0, 300, 240, 180, 120 and 60.

### Ordered static palette (`EC 01`)

`EC 01 00 <p1> <tuples>`, with no count byte. `p1` sits where `EC 07` carries brightness; the app sends `64`, and the integration sends the brightness there. The controller keeps the first 6 entries and repeats them in order on each drop. State reads mode byte `24` with `fx` `00`. The Surplife app sends `EC 07` instead for this product.

### Painted sequence (`EC 12`)

A sequence is one or more frames of 6 bulbs, repeated along the string. It goes up as a three-write file upload.

| Step | Write | Reply |
|---|---|---|
| 1 | `E0 30 00 00 00 <len> EC 12` | `E0 30 00 00` |
| 2 | `E0 31 <len> 00 00 00 00 <file>` | `E0 31 00 00 00 00 00` |

A non-zero third byte in either ack means the step failed. One failed upload answered `E0 31 01 00 00 00 00`; the meaning of the value is unknown.
| 3 | `E0 1E 00` | none |

The file:

```
EC 12 <mode> <anim> 00 00 00 00 00 00 <frames> <speed> 64 <frames × (<frame no> <6 × tuple>)>
```

| Field | Meaning |
|---|---|
| `len` | File length: 13 + 31 × frames |
| `mode` | `01` preview, `00` apply. Apply draws a state notification with mode byte `66`, `fx` = `anim` and the sent speed |
| `anim` | `00` or `01`, the editor's two animation buttons |
| `frame no` | 1-based |
| `64` | Never changes. Unknown |

The controller's paint unit is 6 bulbs. The app sizes frames from the point count in the state block, which reads 6. The single-frame smudge and live preview commands cut longer lists to 6; longer `EC 12` frames are untested.

## State block

The reply to the state query and every `0C` notification carry:

```
EA 81 00 00 <product> <ver> <power> <mode> <fx> <speed> 00 <tuple> …
```

| Offset | Field |
|---|---|
| 4 | Product ID (`86`) |
| 5 | BLE protocol version |
| 6 | Power: `23` on, `24` off |
| 7 | Mode byte |
| 8 | `fx` |
| 9 | Speed of the last effect |
| 11–15 | Colour tuple |
| 23 | Frame count limit (`64`) |
| 25–26 | Point count, big-endian (`00 06`) |

| Mode byte | Meaning | `fx` |
|---|---|---|
| `24` | Solid colour | `14` |
| `24` | Static palette, random | `01` |
| `24` | Static palette, ordered | `00` |
| `25` | Effect | Effect mode |
| `60` | Carousel playing | Mode of the current entry |
| `62` | Device-microphone music | Music mode; speed reads `01` |
| `66` | Painted sequence or single-frame smudge | Animation |

- Effect and music brightness are not reported.
- For a palette, the colour tuple holds the last entry.
- Power-off and painted-sequence uploads draw no notification.

## Decoded commands not sent by the integration

### Single-frame smudge (`EC 13`)

One write:

```
EC 13 <01 preview / 00 apply> <anim> 00 00 00 00 00 <00 preview / 01 apply> 00 00 <speed> <count> <count × (<index> <tuple> 00)>
```

| `anim` | Editor button |
|---|---|
| `13` | Rotate, first |
| `14` | Rotate, second |
| `15` | Left |
| `16` | Right |
| `17` | Bounce |
| `18` | Flash |

- The controller takes the first 6 entries in order. The index byte is ignored.
- Background colour is a separate write: `E4 12 <tuple>`.

### Live paint preview (`E1 23`)

`E1 23 01 1A 00 00 64 <count hi> <count lo> <count × (00 <tuple> 00)>`. Shown at once and not stored. Only the first 6 points are used.

### Carousel (`EC 05`)

A playlist stored and cycled by the controller. It uses the file upload of the painted sequence with tag `EC 05`.

```
EC 05 00 <count> <count × (<len hi> <len lo> <effect payload> <hh> <mm> <ss>)>
```

| Field | Meaning |
|---|---|
| `len` | Length of the effect payload |
| Effect payload | A whole `E1 21` payload |
| `hh mm ss` | Duration of the entry; the app default is 30 s (`00 00 1E`) |
| Upload `len` | Counts from `EC 05` to the end |

- The list holds at most 8 entries.
- A notification arrives at each entry change.
- `EC 06 00` stops the carousel. The resume value is unknown.

### Schedules (`E0 05`, `E0 06`)

Six slots stored on the controller. They run without a connection.

| Action | Payload |
|---|---|
| List | `E0 06` → `E0 06` then six entries |
| Set | `E0 05 <slot 01–06> <F0 on / 0F off> <hh> <mm> <ss> <days> <len> <action>` |
| Delete | Same, with `len` `00` and no action |

- An empty slot lists as `<slot> 00 00 00 00 00 00`.
- `days` `FE` means every day, repeating. Single-day bits are unknown.
- A solid-colour action is `E0 01 00 A1 <tuple> 00 00 00 00 00`. Other action payloads are unknown.

### Other commands

| Command | Payload | Reply |
|---|---|---|
| Exit preview | `E0 0E 01` | May draw a state notification |
| Music settings query | `EC 04` | After device-microphone music, it echoes that frame's fields. Other layouts are unknown |
| Clock read | `11 1A 1B F0 36` | `F0 11 14 <yy mm dd hh mm ss dow> 00 <sum>` |
| Remote-control permission query | `2B 2C 2D 84` | `2B …`; layout not decoded |

### Ignored by this firmware

The LED-count writes of sibling Zengge products (`E0 14 …`, `E1 08 …`) draw no reply and change nothing. No command is known that paints more than the 6-point unit.

## Unknowns

- Phone-driven music modes and the afterglow byte.
- Modes `0C`, `17`, `18`, and the look of the paragraph settings.
- The sequence wrap after `FF` and the multi-segment transport form.
- Schedule day bits and non-colour schedule actions.
- Carousel entries other than effects.
- Concurrent connections.

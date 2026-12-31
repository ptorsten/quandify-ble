# Quandify Water Grip BLE protocol

Observed on model `QWG1W`, hardware `5`, firmware `1.34.0`, on 2026-12-30. Sources: a GATT dump from
macOS and a sniffer capture of the iOS app's live view while a pump started.

## Advertising

- Local name `QWG1W_<serial>`, public address, Espressif OUI. Match on the name prefix.
- No service UUIDs, manufacturer data or service data, so there are no readings without connecting.
- It advertises after a button press, about every 60 ms, for at least 45 seconds.
- After a disconnect it advertises for about 1 to 3 seconds, even on USB-C power.
- It does not advertise otherwise: nothing was seen in 7 minutes of scanning before a press.

## GATT table

| Service | Characteristic | Properties | Idle value |
|---|---|---|---|
| `180a` Device Information | `2a29`, `2a24`, `2a25`, `2a27`, `2a26` | read | manufacturer, model, serial, hardware, firmware |
| `d1d8a914-8089-4bb1-a638-fbae157c4218` | `0221fb26-a322-4efb-bf6c-cc13f68d9525` | read, write | `61` |
| `447c2d6c-6b5d-429d-8139-d21c8288571b` | **`f7b4a8c2-3d6e-4f19-9c42-87e32a5c1d11`** | write, notify | live data |
| `180f` Battery | `2a19`, `2bed` | read | `04`, `06 e1 08 04 04` |
| `c641008c-9200-48b6-b896-9f54fbcc2463` | `24b00e11-91d4-4dbb-99e1-caab1ebd8908` | read, notify | `00` |
| | `b8646548-6ba3-4d25-b94f-d6768d9cb70f` | read, notify | `00` |

The link is not encrypted, and no pairing is needed.

`2bed` is the standard Battery Level Status, and holds the same level as `2a19`:

| Value | When | Wired power | Level |
|---|---|---|---|
| `06 e1 08 04 04` | Low batteries, probably no USB-C power | no | 4 |
| `06 e3 08 00 04` | USB-C power connected | yes | 0 |

Its charging type ("float") and battery fault bits read the same both times, so they are probably
not meaningful. BlueZ hides this service unless it runs with `--noplugin=battery`.

## Framing

Everything goes through `f7b4a8c2`: write requests one way, notifications the other. Each frame is:

| Byte | Meaning |
|---|---|
| 0 | Message sequence number. Each side has its own counter, wrapping from 255 to 0. |
| 1 | Frame index, from 0 |
| 2 | Number of frames in the message |
| 3... | Part of a Protocol Buffers message |

Replies do not repeat the request's sequence number. Match them by their payload field.

## Messages

| Envelope field | Type | Meaning |
|---|---|---|
| 1 | varint | Probably the sender: 4 = app, 1 and 2 = parts of the device |
| 2 | varint | Probably the recipient, with the same numbering |
| 3 | varint | `1` in requests and volume replies, absent in live replies |
| 4 | fixed32 | Sender's clock in seconds. Senders 1 and 2 have different clocks. |
| 101 | message | Live data |
| 122 | message | Volume |
| 132, 133 | message | Wi-Fi and connection status, sent unrequested after connecting |

A connection polled every 2 seconds held for 8 minutes with no missed replies, until it was closed
on purpose. An idle connection held for 40 seconds. Longer periods have not been tested.

The device does not stream. The app sends both requests about once a second:

```
live    > 08 04 10 01 18 01 aa 06 00
volume  > 08 04 10 01 18 01 d2 07 00
```

### 101: live data

| Field | Type | Meaning | Evidence |
|---|---|---|---|
| 1 | float | Flow, L/h | Integrating it over the pump run gives 16.9 L, and the volume counter rose by 17 |
| 2 | float | Water temperature, °C | 19.4 at rest, falling to 15.3 as the pump drew water |
| 3 | varint | Measurement quality | 5 normally. 1 in 4 of 2358 idle readings, and those are the only ones with a flow of exactly 0. Other values have not been seen. |
| 4 | varint | Probably the pipe diameter selected in the app, mm | Always 20, on a 20 mm pipe. Not tested on other sizes. |
| 5 | float | Ambient temperature at the device, °C | Same values, in the same 1/256 steps, as `ambient_temp` in the cloud. Not affected by the water. |
| 6 | float | Probably the standard deviation of the flow, L/h | Updates every 12 s, like `stDev` in exported Quandify flow logs. Usually 14 to 50 at rest, and up to 1097 after a false flow value, 881 after the pump started. It is often much larger than the spread of field 1, so it is probably calculated from faster samples. |

The app also shows "measurement quality", which is probably field 3.

### 122: volume

Field 1 is a varint: a cumulative counter in whole litres. It is the only field in the reply.

The counter goes up during backward flow as well. In one fault, the flow was about -2700 L/h for 8
minutes and -7100 L/h for 47 seconds. That adds up to -443 L, and the counter rose by 442. No water
seems to have moved, because the water temperature stayed at 19.6 to 19.8 °C, when every pump run of
16 L or more brought it below 13 °C. Field 3 of the live data was mostly 5 during the backward flow.
It happened again an hour later, at -4000 to -5700 L/h, and the counter rose by 310. Afterwards it was 1 for minutes at a time, or 5 with exactly the same flow in every reply.

## Privacy

Message 132 contains the Wi-Fi name, access point address and IP addresses. Keep raw captures private.

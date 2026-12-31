# quandify-ble

Live flow, water temperature and total volume from a
[Quandify Water Grip](https://quandify.com/products/watergrip) over Bluetooth, without the cloud.

This repository holds a Home Assistant integration, an MQTT bridge that runs in Docker, and the
Python library behind both. All are unofficial, and based on one device (model `QWG1W`, firmware `1.34.0`).

## Which one to use

The Water Grip goes to sleep about 1 to 3 seconds after its connection ends, even on USB-C power,
and then someone has to press its button.

- **Integration:** the simplest to install. Every Home Assistant restart ends the connection.
- **MQTT bridge:** keeps the connection while Home Assistant restarts, and while the bridge itself is
  updated. Needs a Linux machine with Bluetooth near the Water Grip.

Only one of them can be connected at a time.

## Home Assistant integration

Needs Home Assistant 2026.12 or later, and a Bluetooth adapter or proxy near the Water Grip that
supports active connections.

1. In the Marketplace, add `https://github.com/ptorsten/quandify-ble` as a custom repository of
   type Integration, then download it and restart Home Assistant.
2. Close the Quandify app and press the button on the Water Grip.
3. Add the discovered Water Grip under **Settings > Devices & services**.

| Entity | Notes |
|---|---|
| Flow | L/min by default. Noise below zero is shown as 0. Often above zero when no water is running, usually by less than 2 L/min. Unknown during a measurement problem. |
| Water temperature | |
| Ambient temperature | Air temperature at the device. |
| Total volume | Can be used as a water source in the Energy dashboard. Leaves out what the Water Grip counts during backward flow and failed measurements, so it can be lower than in the Quandify app. |
| Measurement problem | On when the Water Grip has not measured properly for 10 seconds. It can miss a leak until this turns off. |
| Connection | Whether readings are arriving. |

The integration keeps one connection open and reads it every 5 seconds. You can change that to
between 1 and 30 seconds in its options, without reconnecting.

### Good to know

- **The Water Grip sleeps when it is not connected.** If the connection is lost for long enough, it
  stays unavailable until someone presses the button. The integration then reconnects by itself.
- **Power it over USB-C.** A permanent connection has not been tested on batteries and is likely to
  drain them quickly.
- **Set up an alert for Measurement problem and Connection.** While either shows a fault, the Water
  Grip cannot tell you about a leak. It has been seen to report large backward flow while no water
  moved, then no flow at all.
- **Live data in the Quandify app will not work while Home Assistant is connected.** Disable the
  integration to use the app.

## MQTT bridge

Needs Docker on a Linux machine with a Bluetooth adapter, an MQTT broker, and Home Assistant's MQTT
integration with discovery on (the default).

1. Set `MQTT_HOST`, and `MQTT_USERNAME` and `MQTT_PASSWORD` if your broker needs a login. They can go
   in a file named `docker/.env`.
2. Run `docker compose -f docker/compose.yaml up -d --build`.
3. Close the Quandify app and press the button on the Water Grip.

Home Assistant then adds the entities above by itself, plus **Battery** and **USB-C power**.
`QUANDIFY_INTERVAL` sets the seconds between readings, from 1 to 30. The default is 5.

The `bluetooth` container holds the connection. Restarting it, or the machine, means pressing the
button again. Restarting or updating the `bridge` container does not.

The `data` volume remembers how much was left out of the total volume. Without it, the total jumps up
by that amount when the container is replaced.

If the machine already runs BlueZ, remove the `bluetooth` service and mount the host's `/run/dbus`
into `bridge` instead. Battery and USB-C power then stay unknown unless BlueZ runs with
`--noplugin=battery`.

## Library

### Command line

Close the Quandify app, press the button on the Water Grip, then run:

```sh
uv run quandify-ble            # one line per second
uv run quandify-ble --json     # one JSON object per line
```

### Python

```python
import asyncio
from quandify_ble import WaterGrip, find


async def main():
    device = await find(timeout=60)
    if device is None:
        raise SystemExit("No Water Grip found")
    async with WaterGrip(device) as grip:
        async for reading in grip.stream(interval=1):
            print(reading.flow, reading.water_temperature, reading.total_volume)


asyncio.run(main())
```

| Value | Unit | Notes |
|---|---|---|
| `reading.flow` | L/h | Signed and unfiltered. Idle noise is mostly within ±40 L/h, but false values from -165 to 453 L/h lasting up to 4 seconds have been seen. |
| `reading.flow_lpm` | L/min | The same value divided by 60. |
| `reading.water_temperature` | °C | |
| `reading.ambient_temperature` | °C | Air temperature at the device. |
| `reading.total_volume` | L | Cumulative counter. Subtract the first reading to get a session volume. Also goes up during backward flow. |
| `reading.live.flow_stdev` | L/h | Probably the standard deviation of the flow. Updated every 12 s. |
| `reading.live.measurement_quality` | | 5 normally, 1 when there was no valid measurement. See [docs/protocol.md](docs/protocol.md). |
| `reading.live.pipe_diameter` | mm | Probably the pipe size selected in the app. |

To find failed measurements, pass every reading to `Meter().update(reading, time.monotonic())`. It
returns the flow or `None`, a total without backward flow, and whether there is a problem.

A dropped connection raises `ConnectionError`. If the device stops answering, `TimeoutError` is
raised and the connection stays open. The library does not reconnect by itself.

`await grip.read_power()` returns whether USB-C power is connected and the battery level.

It only sends the two read requests that the official app uses for live data. It cannot change settings.

## Development

```sh
uv run pytest
uv run ruff check .
# The integration, inside Home Assistant:
uv run --isolated --python 3.14 --group ha pytest -c tests_ha/pytest.ini --rootdir . tests_ha
```

## License

MIT. Not affiliated with Quandify AB.

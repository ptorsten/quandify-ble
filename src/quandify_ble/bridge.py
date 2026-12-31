"""Holds one connection to a Water Grip and publishes it to MQTT for Home Assistant.

Runs outside Home Assistant because the Water Grip goes to sleep within seconds of losing
its connection, and then needs a button press. Configured with environment variables, see
the README.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

from .client import WaterGrip, find, find_connected
from .meter import Measurement, Meter
from .protocol import NAME_PREFIX, PowerStatus, ProtocolError

_LOGGER = logging.getLogger("quandify_ble.bridge")

PREFIX = "quandify"
SERVICE_TOPIC = f"{PREFIX}/status"
MAX_MISSED_POLLS = 5
POWER_INTERVAL = 60
RETRY_DELAY = 5


def discovery(serial: str) -> dict[str, Any]:
    """Describe the device to Home Assistant's MQTT discovery."""
    base = f"{PREFIX}/{serial}"
    service = {"topic": SERVICE_TOPIC}
    state = {
        "state_topic": f"{base}/state",
        "availability": [service, {"topic": f"{base}/status"}],
        "availability_mode": "all",
    }

    def component(key: str, platform: str, name: str, **config: Any) -> dict[str, Any]:
        return {
            "platform": platform,
            "name": name,
            "unique_id": f"{PREFIX}_{serial}_{key}",
            "value_template": f"{{{{ value_json.{key} }}}}",
            **state,
            **config,
        }

    return {
        "device": {
            "identifiers": [f"{PREFIX}_{serial}"],
            "manufacturer": "Quandify",
            "model": "Water Grip",
            "model_id": NAME_PREFIX.rstrip("_"),
            "name": "Water Grip",
            "serial_number": serial,
        },
        "origin": {
            "name": "quandify-ble",
            "support_url": "https://github.com/ptorsten/quandify-ble",
        },
        "components": {
            "flow": component(
                "flow",
                "sensor",
                "Flow",
                device_class="volume_flow_rate",
                state_class="measurement",
                unit_of_measurement="L/min",
                suggested_display_precision=1,
            ),
            "water_temperature": component(
                "water_temperature",
                "sensor",
                "Water temperature",
                device_class="temperature",
                state_class="measurement",
                unit_of_measurement="°C",
                suggested_display_precision=1,
            ),
            "ambient_temperature": component(
                "ambient_temperature",
                "sensor",
                "Ambient temperature",
                device_class="temperature",
                state_class="measurement",
                unit_of_measurement="°C",
                suggested_display_precision=1,
            ),
            "total_volume": component(
                "total_volume",
                "sensor",
                "Total volume",
                device_class="water",
                state_class="total_increasing",
                unit_of_measurement="L",
                suggested_display_precision=0,
            ),
            "battery": component(
                "battery",
                "sensor",
                "Battery",
                device_class="battery",
                state_class="measurement",
                unit_of_measurement="%",
                entity_category="diagnostic",
            ),
            "wired_power": component(
                "wired_power",
                "binary_sensor",
                "USB-C power",
                device_class="plug",
                entity_category="diagnostic",
            ),
            "problem": component(
                "problem",
                "binary_sensor",
                "Measurement problem",
                device_class="problem",
                entity_category="diagnostic",
            ),
            "connection": {
                "platform": "binary_sensor",
                "name": "Connection",
                "unique_id": f"{PREFIX}_{serial}_connection",
                "state_topic": f"{base}/status",
                "payload_on": "online",
                "payload_off": "offline",
                "availability": [service],
                "device_class": "connectivity",
                "entity_category": "diagnostic",
            },
        },
    }


def state(measurement: Measurement, power: PowerStatus | None) -> dict[str, Any]:
    """Turn a reading into the published values. Home Assistant shows "None" as unknown."""
    reading, flow = measurement.reading, measurement.flow
    wired = {True: "ON", False: "OFF"}.get(power.wired) if power else None
    return {
        "flow": None if flow is None else round(flow / 60, 2),
        "water_temperature": round(reading.water_temperature, 1),
        "ambient_temperature": round(reading.ambient_temperature, 1),
        "total_volume": measurement.total_volume,
        "battery": power.battery_level if power else None,
        "wired_power": wired,
        "problem": "ON" if measurement.problem else "OFF",
    }


class IgnoredVolume:
    """Remembers the litres left out of each total, so it does not jump after a restart."""

    def __init__(self, path: str | None) -> None:
        self._path = Path(path) if path else None
        self._litres: dict[str, int] = {}
        if self._path and self._path.exists():
            try:
                self._litres = json.loads(self._path.read_text())
            except (OSError, ValueError) as err:
                _LOGGER.error("Could not read the ignored volume: %s", err)

    def get(self, serial: str) -> int:
        return self._litres.get(serial, 0)

    def set(self, serial: str, litres: int) -> None:
        if litres == self.get(serial):
            return
        self._litres[serial] = litres
        if self._path is None:
            return
        try:
            # Replace the file in one step, so a crash cannot leave half of it.
            new = self._path.with_suffix(".new")
            new.write_text(json.dumps(self._litres))
            new.replace(self._path)
        except OSError as err:
            _LOGGER.error("Could not save the ignored volume: %s", err)


def client_id(serial: str | None) -> str:
    """Name the MQTT client, so a reconnect replaces the old connection on the broker.

    With a new name each time, the broker would keep the dead connection until it times out,
    and then publish its will: "offline", over the "online" of the connection that works.
    """
    return f"{PREFIX}-ble-{serial or socket.gethostname()}"


class Publisher:
    """Keeps the newest message per topic, and sends them all again after a reconnect."""

    def __init__(self, client: mqtt.Client) -> None:
        self._client = client
        self._messages = {SERVICE_TOPIC: "online"}
        client.will_set(SERVICE_TOPIC, "offline", retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect

    def publish(self, topic: str, payload: str) -> None:
        self._messages[topic] = payload
        if self._client.is_connected():
            self._client.publish(topic, payload, retain=True)

    def close(self) -> None:
        """Say goodbye. The broker only sends the will after an unclean exit."""
        if self._client.is_connected():
            self._client.publish(SERVICE_TOPIC, "offline", retain=True).wait_for_publish(2)
        self._client.disconnect()
        self._client.loop_stop()

    # paho calls these from its own thread.

    def _on_connect(
        self, client: mqtt.Client, _userdata: Any, _flags: Any, reason: Any, _properties: Any
    ) -> None:
        if reason.is_failure:
            _LOGGER.error("The MQTT broker refused the connection: %s", reason)
            return
        _LOGGER.info("Connected to the MQTT broker")
        for topic, payload in list(self._messages.items()):
            client.publish(topic, payload, retain=True)

    def _on_disconnect(
        self, _client: mqtt.Client, _userdata: Any, _flags: Any, reason: Any, _properties: Any
    ) -> None:
        _LOGGER.warning("Disconnected from the MQTT broker: %s", reason)


class Bridge:
    """Connects to the Water Grip whenever it can be reached, and stays connected."""

    def __init__(
        self,
        publisher: Publisher,
        serial: str | None,
        interval: float,
        ignored: IgnoredVolume | None = None,
    ) -> None:
        self._publisher = publisher
        self._serial = serial
        self._interval = interval
        self._ignored = ignored or IgnoredVolume(None)
        self._meters: dict[str, Meter] = {}

    async def run(self) -> None:
        while True:
            try:
                delivered = await self._run_once()
            except Exception:
                # Never exit, or the next button press would go unnoticed.
                _LOGGER.exception("Unexpected error")
                delivered = False
            if not delivered:
                await asyncio.sleep(RETRY_DELAY)

    async def _run_once(self) -> bool:
        """Find the device and stay connected. Returns whether to look again at once."""
        if device := await find_connected(self._serial):
            _LOGGER.info("Taking over the open connection")
        else:
            _LOGGER.info("Waiting for the Water Grip. If it is asleep, press its button")
            while not (device := await find(self._serial, timeout=300)):
                pass
        serial = (device.name or "").removeprefix(NAME_PREFIX)
        return await self._hold(WaterGrip(device), serial)

    async def _hold(self, grip: WaterGrip, serial: str) -> bool:
        loop = asyncio.get_running_loop()
        base = f"{PREFIX}/{serial}"
        delivered = False
        missed = 0
        problem = False
        meter = self._meters.setdefault(serial, Meter(self._ignored.get(serial)))
        power: PowerStatus | None = None
        power_due = loop.time()
        try:
            async with grip:
                while True:
                    try:
                        reading = await grip.read()
                        if loop.time() >= power_due:
                            power = await grip.read_power()
                            power_due = loop.time() + POWER_INTERVAL
                    except TimeoutError:
                        missed += 1
                        if missed >= MAX_MISSED_POLLS:
                            raise
                        _LOGGER.debug("Missed poll %s", missed)
                    else:
                        missed = 0
                        measurement = meter.update(reading, loop.time())
                        self._ignored.set(serial, meter.ignored)
                        if measurement.problem != problem:
                            problem = measurement.problem
                            _LOGGER.warning(
                                "The Water Grip is %s",
                                "not measuring properly" if problem else "measuring again",
                            )
                        values = state(measurement, power)
                        self._publisher.publish(f"{base}/state", json.dumps(values))
                        if not delivered:
                            delivered = True
                            _LOGGER.info("Connected to the Water Grip")
                            self._publisher.publish(
                                f"homeassistant/device/{PREFIX}_{serial}/config",
                                json.dumps(discovery(serial)),
                            )
                            self._publisher.publish(f"{base}/status", "online")
                    await grip.pause(self._interval)
        except (ConnectionError, TimeoutError, ProtocolError) as err:
            _LOGGER.warning("Lost the Water Grip: %s", err)
        finally:
            self._publisher.publish(f"{base}/status", "offline")
        # It was working a moment ago, so catch it before it goes to sleep.
        return delivered


async def _main() -> None:
    interval = float(os.environ.get("QUANDIFY_INTERVAL") or 5)
    if not 1 <= interval <= 30:
        raise SystemExit("QUANDIFY_INTERVAL must be between 1 and 30 seconds")
    if not (host := os.environ.get("MQTT_HOST")):
        raise SystemExit("MQTT_HOST is not set")

    serial = os.environ.get("QUANDIFY_SERIAL") or None
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id(serial))
    if username := os.environ.get("MQTT_USERNAME"):
        client.username_pw_set(username, os.environ.get("MQTT_PASSWORD"))
    publisher = Publisher(client)
    client.connect_async(host, int(os.environ.get("MQTT_PORT") or 1883))
    client.loop_start()

    def stop() -> None:
        publisher.close()
        # Exit without disconnecting, so BlueZ keeps the connection for the next start.
        os._exit(0)

    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop)
    ignored = IgnoredVolume(os.environ.get("QUANDIFY_STATE_FILE"))
    await Bridge(publisher, serial, interval, ignored).run()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(_main())


if __name__ == "__main__":
    main()

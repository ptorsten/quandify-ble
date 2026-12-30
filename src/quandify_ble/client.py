"""Bluetooth client for the Water Grip."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import bleak_retry_connector
from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakCharacteristicNotFoundError, BleakError

from . import protocol
from .protocol import LiveData, PowerStatus, ProtocolError

_LOGGER = logging.getLogger(__name__)
_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class Reading:
    """One live reading, combining the live-data and volume responses."""

    live: LiveData
    total_volume: int
    """Cumulative volume counter in whole litres."""

    @property
    def flow(self) -> float:
        """Flow in litres per hour. Signed and noisy around zero when idle."""
        return self.live.flow

    @property
    def flow_lpm(self) -> float:
        """Flow in litres per minute."""
        return self.live.flow / 60

    @property
    def water_temperature(self) -> float:
        """Water temperature in degrees Celsius."""
        return self.live.water_temperature

    @property
    def ambient_temperature(self) -> float:
        """Air temperature at the device in degrees Celsius."""
        return self.live.ambient_temperature


def _is_water_grip(name: str | None) -> bool:
    return bool(name) and name.startswith(protocol.NAME_PREFIX)


async def discover(timeout: float = 10) -> list[BLEDevice]:
    """Return every Water Grip that advertises within ``timeout`` seconds."""
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    return [dev for dev, adv in found.values() if _is_water_grip(adv.local_name or dev.name)]


async def find(serial: str | None = None, timeout: float = 30) -> BLEDevice | None:
    """Return the first Water Grip seen, optionally only the one with ``serial``."""
    wanted = protocol.NAME_PREFIX + serial if serial else None

    def matches(dev: BLEDevice, adv: Any) -> bool:
        name = adv.local_name or dev.name
        return name == wanted if wanted else _is_water_grip(name)

    return await BleakScanner.find_device_by_filter(matches, timeout=timeout)


async def find_connected(serial: str | None = None) -> BLEDevice | None:
    """Return a Water Grip that this computer is already connected to. Linux only.

    A connected Water Grip does not advertise, so ``find`` cannot see it. BlueZ keeps the
    connection when a program exits without disconnecting, and the next one can use it.
    """
    if sys.platform != "linux":
        return None
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(
            Message(
                destination="org.bluez",
                path="/",
                interface="org.freedesktop.DBus.ObjectManager",
                member="GetManagedObjects",
            )
        )
    finally:
        bus.disconnect()
    if reply is None or not reply.body or not isinstance(reply.body[0], dict):
        raise ConnectionError("BlueZ is not running")
    for interfaces in reply.body[0].values():
        device = {k: v.value for k, v in interfaces.get("org.bluez.Device1", {}).items()}
        name = device.get("Name")
        wanted = name == protocol.NAME_PREFIX + serial if serial else _is_water_grip(name)
        if wanted and device.get("Connected"):
            return await bleak_retry_connector.get_device(device["Address"])
    return None


class WaterGrip:
    """A connection to one Water Grip.

    async with WaterGrip(device) as grip:
        async for reading in grip.stream():
            print(reading.flow, reading.water_temperature)

    Failures raise ConnectionError, or TimeoutError if the device stops answering. A
    TimeoutError leaves the connection open, so the caller can choose to try again.
    """

    def __init__(
        self,
        device: BLEDevice,
        *,
        ble_device_callback: Callable[[], BLEDevice] | None = None,
        response_timeout: float = 3,
    ) -> None:
        """``ble_device_callback`` can supply a fresher device for each connection attempt."""
        self._device = device
        self._ble_device_callback = ble_device_callback
        self._response_timeout = response_timeout
        self._client: BleakClient | None = None
        self._disconnected = asyncio.Event()
        self._reassembler = protocol.Reassembler()
        self._lock = asyncio.Lock()
        self._sequence = 0
        self._pending: tuple[int, asyncio.Future[dict[int, int | bytes]]] | None = None

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def connect(self) -> None:
        self._disconnected = asyncio.Event()
        self._reassembler = protocol.Reassembler()
        self._sequence = 0
        try:
            # Looked up through the module because Home Assistant replaces the client class
            # with its own, and that can happen after this module is imported.
            self._client = await bleak_retry_connector.establish_connection(
                bleak_retry_connector.BleakClientWithServiceCache,
                self._device,
                self._device.name or self._device.address,
                self._on_disconnect,
                ble_device_callback=self._ble_device_callback,
            )
            await self._client.start_notify(protocol.CHAR_UUID, self._on_notify)
        except BleakError as err:
            await self.disconnect()
            raise ConnectionError(f"could not connect: {err}") from err
        except BaseException:
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            await client.disconnect()
        except BleakError as err:
            _LOGGER.debug("error while disconnecting: %s", err)

    async def __aenter__(self) -> WaterGrip:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.disconnect()

    async def read_live(self) -> LiveData:
        """Request flow and temperature."""
        return protocol.parse_live(await self._request(protocol.FIELD_LIVE))

    async def read_volume(self) -> int:
        """Request the cumulative volume counter, in litres."""
        return protocol.parse_volume(await self._request(protocol.FIELD_VOLUME))

    async def read(self) -> Reading:
        """Request everything once."""
        return Reading(live=await self.read_live(), total_volume=await self.read_volume())

    async def read_power(self) -> PowerStatus | None:
        """Read the power status, or None if this computer does not expose it."""
        if self._client is None or not self._client.is_connected:
            raise ConnectionError("not connected to the Water Grip")
        try:
            async with asyncio.timeout(self._response_timeout):
                data = await self._client.read_gatt_char(protocol.POWER_UUID)
        except BleakCharacteristicNotFoundError:
            return None  # BlueZ hides it unless its battery plugin is off.
        except BleakError as err:
            raise ConnectionError(f"reading the power status failed: {err}") from err
        return protocol.parse_power(bytes(data))

    async def pause(self, seconds: float) -> None:
        """Sleep, but raise ConnectionError as soon as the connection drops."""
        try:
            async with asyncio.timeout(seconds):
                await self._disconnected.wait()
        except TimeoutError:
            return
        raise ConnectionError("Water Grip disconnected")

    async def stream(self, interval: float = 1) -> AsyncIterator[Reading]:
        """Yield a reading every ``interval`` seconds. The official app uses one second."""
        loop = asyncio.get_running_loop()
        due = loop.time()
        while True:
            yield await self.read()
            due = max(due + interval, loop.time())
            await self.pause(due - loop.time())

    async def _request(self, field: int) -> dict[int, int | bytes]:
        # Replies carry the device's own sequence numbers, so they can only be matched by
        # field. Keeping one request in flight makes that unambiguous.
        async with self._lock:
            for attempt in range(1, _ATTEMPTS + 1):
                try:
                    return await self._request_once(field)
                except TimeoutError:
                    if attempt == _ATTEMPTS:
                        raise TimeoutError("the Water Grip did not answer") from None
                    _LOGGER.debug("no answer for field %s, asking again", field)
        raise AssertionError("unreachable")

    async def _request_once(self, field: int) -> dict[int, int | bytes]:
        if self._client is None or not self._client.is_connected:
            raise ConnectionError("not connected to the Water Grip")
        future = asyncio.get_running_loop().create_future()
        self._pending = (field, future)
        frame = protocol.encode_frame(self._sequence, protocol.encode_request(field))
        self._sequence = (self._sequence + 1) & 0xFF
        try:
            async with asyncio.timeout(self._response_timeout):
                await self._client.write_gatt_char(protocol.CHAR_UUID, frame, response=True)
                return await future
        except BleakError as err:
            raise ConnectionError(f"request failed: {err}") from err
        finally:
            self._pending = None
            if future.done() and not future.cancelled():
                future.exception()  # Mark as seen when the write failed first.
            future.cancel()

    def _on_notify(self, _characteristic: Any, data: bytearray) -> None:
        try:
            payload = self._reassembler.feed(bytes(data))
            if payload is None:
                return
            message = protocol.decode_fields(payload)
        except ProtocolError as err:
            _LOGGER.debug("ignoring undecodable frame: %s", err)
            return
        # The device also sends unrequested status messages, which are skipped here.
        if self._pending and self._pending[0] in message and not self._pending[1].done():
            self._pending[1].set_result(message)

    def _on_disconnect(self, _client: BleakClient) -> None:
        self._disconnected.set()
        if self._pending and not self._pending[1].done():
            self._pending[1].set_exception(ConnectionError("Water Grip disconnected"))

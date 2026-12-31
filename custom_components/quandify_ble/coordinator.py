"""Keeps one connection to a Water Grip open and polls it."""

import asyncio

from bleak.backends.device import BLEDevice
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from quandify_ble import Measurement, Meter, ProtocolError, WaterGrip

from .const import CONF_INTERVAL, DEFAULT_INTERVAL, DOMAIN, LOGGER

type WaterGripConfigEntry = ConfigEntry[WaterGripCoordinator]

# Reconnecting can need a button press, so put up with several unanswered polls before
# giving up on a connection that is still open.
MAX_MISSED_POLLS = 5
RETRY_DELAY = 5


def ignored_volume_store(hass: HomeAssistant, entry: WaterGripConfigEntry) -> Store[dict[str, int]]:
    """Return where the litres left out of the total are kept between restarts."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")


class WaterGripCoordinator(DataUpdateCoordinator[Measurement | None]):
    """Holds the connection for as long as the config entry is loaded."""

    config_entry: WaterGripConfigEntry

    def __init__(self, hass: HomeAssistant, entry: WaterGripConfigEntry) -> None:
        """Initialize without a connection."""
        super().__init__(hass, LOGGER, config_entry=entry, name=entry.title, update_interval=None)
        self.address: str = entry.data[CONF_ADDRESS]
        self.data = None
        self.last_update_success = False
        self._meter = Meter()
        self._store = ignored_volume_store(hass, entry)

    @property
    def connected(self) -> bool:
        """Return whether readings are arriving."""
        return self.last_update_success

    async def async_load(self) -> None:
        """Load what was left out of the total before the restart."""
        if stored := await self._store.async_load():
            self._meter = Meter(stored["ignored"])

    @callback
    def async_start(self) -> None:
        """Start connecting. The task is cancelled when the config entry unloads."""
        self.config_entry.async_create_background_task(
            self.hass, self._run(), f"{DOMAIN} {self.address}"
        )

    async def _run(self) -> None:
        while True:
            device = self._find_device()
            if device is not None and await self._hold_connection(device):
                # It was working a moment ago. Reconnect before it can go to sleep.
                continue
            await self._wait_for_advertisement()

    @callback
    def _find_device(self) -> BLEDevice | None:
        return bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)

    async def _hold_connection(self, device: BLEDevice) -> bool:
        """Poll until the connection fails. Returns whether it ever delivered a reading."""
        delivered = False
        missed = 0
        grip = WaterGrip(device, ble_device_callback=lambda: self._find_device() or device)
        try:
            async with grip:
                while True:
                    try:
                        reading = await grip.read()
                    except TimeoutError:
                        missed += 1
                        if missed >= MAX_MISSED_POLLS:
                            raise
                        LOGGER.debug("%s missed poll %s", self.name, missed)
                    else:
                        missed = 0
                        if not self.connected:
                            LOGGER.info("Connected to %s", self.name)
                        delivered = True
                        ignored = self._meter.ignored
                        measurement = self._meter.update(reading, self.hass.loop.time())
                        if self._meter.ignored != ignored:
                            await self._store.async_save({"ignored": self._meter.ignored})
                        self.async_set_updated_data(measurement)
                    # Read each time, so changing the option never drops the connection.
                    await grip.pause(self.config_entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL))
        except (ConnectionError, TimeoutError, ProtocolError) as err:
            LOGGER.debug("%s connection ended: %s", self.name, err)
            # Logs an error once, then stays quiet until the next successful reading.
            self.async_set_update_error(err)
        except Exception as err:
            # Keep the task alive, or the last values would look current forever.
            LOGGER.exception("Unexpected error while connected to %s", self.name)
            self.async_set_update_error(err)
            return False
        return delivered

    async def _wait_for_advertisement(self) -> None:
        """Wait at least RETRY_DELAY, and until the device has been heard since the call."""
        # async_register_callback skips advertisements that have not changed, and these never
        # do, so it would miss the device waking up.
        advertised = asyncio.Event()
        unsubscribe = bluetooth.async_register_advertisement_callback(
            self.hass, lambda _: advertised.set(), self.address
        )
        try:
            await asyncio.sleep(RETRY_DELAY)
            await advertised.wait()
        finally:
            unsubscribe()

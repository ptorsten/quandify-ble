"""The Quandify Water Grip Bluetooth integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import WaterGripConfigEntry, WaterGripCoordinator, ignored_volume_store

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: WaterGripConfigEntry) -> None:
    """Set up a Water Grip.

    This does not wait for a connection, because the device may be asleep until someone
    presses its button. Entities are unavailable until it connects.
    """
    entry.runtime_data = WaterGripCoordinator(hass, entry)
    await entry.runtime_data.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.runtime_data.async_start()


async def async_unload_entry(hass: HomeAssistant, entry: WaterGripConfigEntry) -> None:
    """Unload a Water Grip. Home Assistant cancels the connection task, which disconnects."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: WaterGripConfigEntry) -> None:
    """Forget the volume that was left out of the total."""
    await ignored_volume_store(hass, entry).async_remove()

"""Diagnostics for the Quandify Water Grip Bluetooth integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import WaterGripConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WaterGripConfigEntry
) -> dict[str, Any]:
    """Return the last reading, including the values that are not identified yet."""
    coordinator = entry.runtime_data
    return {
        "options": dict(entry.options),
        "connected": coordinator.connected,
        "problem": coordinator.data.problem if coordinator.data else None,
        "reading": asdict(coordinator.data.reading) if coordinator.data else None,
    }

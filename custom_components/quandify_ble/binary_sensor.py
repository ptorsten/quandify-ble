"""Connection and measurement status for the Quandify Water Grip Bluetooth integration."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import WaterGripConfigEntry
from .entity import WaterGripEntity

CONNECTION = BinarySensorEntityDescription(
    key="connection",
    translation_key="connection",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)

PROBLEM = BinarySensorEntityDescription(
    key="problem",
    translation_key="problem",
    device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaterGripConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    async_add_entities(
        [
            WaterGripConnection(entry.runtime_data, CONNECTION),
            WaterGripProblem(entry.runtime_data, PROBLEM),
        ]
    )


class WaterGripConnection(WaterGripEntity, BinarySensorEntity):
    """Shows whether the Water Grip is connected."""

    @property
    def available(self) -> bool:
        """Stay available, since being disconnected is what this reports."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether readings are arriving."""
        return self.coordinator.connected


class WaterGripProblem(WaterGripEntity, BinarySensorEntity):
    """Shows whether the Water Grip has stopped measuring properly."""

    @property
    def is_on(self) -> bool | None:
        """Return whether the flow is unknown, so that a leak could be missed."""
        return self.coordinator.data.problem if self.coordinator.data else None

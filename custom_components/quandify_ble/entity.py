"""Base entity for the Quandify Water Grip Bluetooth integration."""

from homeassistant.const import CONF_NAME
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from quandify_ble import NAME_PREFIX

from .coordinator import WaterGripCoordinator


class WaterGripEntity(CoordinatorEntity[WaterGripCoordinator]):
    """An entity that belongs to a Water Grip."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: WaterGripCoordinator, description: EntityDescription) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.address}_{description.key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            manufacturer="Quandify",
            model="Water Grip",
            model_id=NAME_PREFIX.rstrip("_"),
            name="Water Grip",
            serial_number=coordinator.config_entry.data[CONF_NAME].removeprefix(NAME_PREFIX),
        )

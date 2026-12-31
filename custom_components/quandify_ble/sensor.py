"""Sensors for the Quandify Water Grip Bluetooth integration."""

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature, UnitOfVolume, UnitOfVolumeFlowRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from quandify_ble import Measurement

from .coordinator import WaterGripConfigEntry
from .entity import WaterGripEntity


@dataclass(frozen=True, kw_only=True)
class WaterGripSensorDescription(SensorEntityDescription):
    """Describes a Water Grip sensor."""

    value_fn: Callable[[Measurement], float | None]


# Values are rounded to about what the device can resolve, so noise in the last digits does
# not fill the database.
SENSORS = (
    WaterGripSensorDescription(
        key="flow",
        translation_key="flow",
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_HOUR,
        suggested_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
        suggested_display_precision=1,
        value_fn=lambda data: None if data.flow is None else round(data.flow),
    ),
    WaterGripSensorDescription(
        key="water_temperature",
        translation_key="water_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: round(data.reading.water_temperature, 1),
    ),
    WaterGripSensorDescription(
        key="ambient_temperature",
        translation_key="ambient_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        value_fn=lambda data: round(data.reading.ambient_temperature, 1),
    ),
    WaterGripSensorDescription(
        key="total_volume",
        translation_key="total_volume",
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value_fn=lambda data: data.total_volume,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WaterGripConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities(WaterGripSensor(entry.runtime_data, sensor) for sensor in SENSORS)


class WaterGripSensor(WaterGripEntity, SensorEntity):
    """A value read from the Water Grip."""

    entity_description: WaterGripSensorDescription

    @property
    def native_value(self) -> float | None:
        """Return the latest value."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

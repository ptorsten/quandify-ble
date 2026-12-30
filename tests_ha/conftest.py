import asyncio
import time

import pytest
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import inject_bluetooth_service_info_bleak

from fake_device import FakeGrip, load_capture

ADDRESS = "7C:2C:67:00:00:01"
NAME = "QWG1W_B1000000TEST"


@pytest.fixture(autouse=True)
def _setup(enable_custom_integrations, mock_bluetooth, monkeypatch):
    # The shared fixtures simulate a Linux adapter, but its history needs a real D-Bus.
    monkeypatch.setattr("bluetooth_adapters.systems.linux.LinuxAdapters.history", {})
    monkeypatch.setattr("custom_components.quandify_ble.coordinator.RETRY_DELAY", 0.01)


@pytest.fixture
def grip(monkeypatch) -> FakeGrip:
    fake = FakeGrip(load_capture())
    fake.reachable = True
    establish = fake.establish

    async def connect(*args, **kwargs):
        if not fake.reachable:
            from bleak.exc import BleakError

            raise BleakError("not reachable")
        return await establish(*args, **kwargs)

    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    return fake


@pytest.fixture
def entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain="quandify_ble",
        title="Water Grip B1000000TEST",
        unique_id=ADDRESS,
        data={"address": ADDRESS, "name": NAME},
        options={"interval": 0.001},
    )
    entry.add_to_hass(hass)
    return entry


def advertise(hass, name=NAME, address=ADDRESS) -> None:
    """Deliver an advertisement through Home Assistant's real Bluetooth manager."""
    advertisement = AdvertisementData(
        local_name=name,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        tx_power=9,
        rssi=-50,
        platform_data=(),
    )
    inject_bluetooth_service_info_bleak(
        hass,
        BluetoothServiceInfoBleak(
            name=name,
            address=address,
            rssi=-50,
            manufacturer_data={},
            service_data={},
            service_uuids=[],
            source="local",
            device=BLEDevice(address, name, {}),
            advertisement=advertisement,
            connectable=True,
            time=time.monotonic(),
            tx_power=9,
        ),
    )


async def wait_for(hass, condition) -> None:
    """Wait for background work, which async_block_till_done does not cover."""
    async with asyncio.timeout(30):
        while not condition():
            await asyncio.sleep(0.005)
    await hass.async_block_till_done()

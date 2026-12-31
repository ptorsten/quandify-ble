import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from conftest import ADDRESS, advertise, wait_for
from quandify_ble import WaterGrip

FLOW = "sensor.water_grip_flow"
TEMPERATURE = "sensor.water_grip_water_temperature"
AMBIENT = "sensor.water_grip_ambient_temperature"
VOLUME = "sensor.water_grip_total_volume"
CONNECTION = "binary_sensor.water_grip_connection"
PROBLEM = "binary_sensor.water_grip_measurement_problem"


@pytest.fixture(autouse=True)
async def _bluetooth(hass):
    assert await async_setup_component(hass, "bluetooth", {})
    await hass.async_block_till_done()


async def setup(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def test_sensors(hass, entry, grip):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")

    flow = hass.states.get(FLOW)
    assert flow.attributes["unit_of_measurement"] == "L/min"
    assert flow.attributes["device_class"] == "volume_flow_rate"
    assert float(flow.state) == 0  # The first reading is -15 L/h.
    assert float(state(hass, TEMPERATURE)) == pytest.approx(19.4)
    assert float(state(hass, AMBIENT)) == pytest.approx(21.2)
    volume = hass.states.get(VOLUME)
    assert volume.state == "21843"
    assert volume.attributes["state_class"] == "total_increasing"
    assert volume.attributes["device_class"] == "water"
    assert state(hass, PROBLEM) == "off"

    device = dr.async_get(hass).async_get_device_by_connection(
        ("bluetooth", ADDRESS), entry.entry_id
    )
    assert device.serial_number == "B1000000TEST"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_one_connection_is_held_through_the_pump_run(hass, entry, grip):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, VOLUME) == "21860")
    assert float(state(hass, FLOW)) > 15
    assert grip.connections == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not grip.is_connected


async def test_flow_is_unknown_while_measuring_fails(hass, entry, grip, monkeypatch):
    monkeypatch.setattr("quandify_ble.meter.PROBLEM_AFTER", 0.05)
    advertise(hass)
    await setup(hass, entry)
    # The simulated device repeats its last reading when the recording ends.
    await wait_for(hass, lambda: state(hass, PROBLEM) == "on")
    assert state(hass, FLOW) == "unknown"
    assert state(hass, VOLUME) == "21860"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_ignored_volume_is_kept_until_the_entry_is_removed(
    hass, entry, grip, hass_storage, monkeypatch
):
    key = f"quandify_ble.{entry.entry_id}"
    hass_storage[key] = {"version": 1, "data": {"ignored": 442}}
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    assert int(state(hass, VOLUME)) in range(21843 - 442, 21861 - 442)

    # Everything looks like backward flow from here, so the rest of the pump run is left out.
    monkeypatch.setattr("quandify_ble.meter.BACKWARD_FLOW", 1e9)
    await wait_for(hass, lambda: hass_storage[key]["data"]["ignored"] > 442)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_loads_while_the_device_is_asleep(hass, entry, grip):
    await setup(hass, entry)
    assert state(hass, FLOW) == "unavailable"
    assert state(hass, CONNECTION) == "off"
    advertise(hass)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reconnects_at_once_after_losing_the_connection(hass, entry, grip):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    await grip.disconnect()
    await wait_for(hass, lambda: grip.connections == 2 and state(hass, CONNECTION) == "on")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reconnects_when_woken_with_an_identical_advertisement(hass, entry, grip):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    grip.reachable = False
    await grip.disconnect()
    await wait_for(hass, lambda: state(hass, CONNECTION) == "off")
    assert state(hass, FLOW) == "unavailable"
    await asyncio.sleep(0.1)
    assert grip.connections == 1

    grip.reachable = True
    advertise(hass)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    assert grip.connections == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_changing_the_interval_keeps_the_connection(hass, entry, grip):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"interval": 1})
    assert result["type"] == "create_entry"
    await asyncio.sleep(0.1)
    before = len(grip.written)
    await asyncio.sleep(0.3)
    assert len(grip.written) - before <= 2
    assert entry.options == {"interval": 1}
    assert grip.connections == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_missed_polls_keep_the_connection(hass, entry, grip, monkeypatch):
    monkeypatch.setattr("quandify_ble.client._ATTEMPTS", 1)
    monkeypatch.setitem(WaterGrip.__init__.__kwdefaults__, "response_timeout", 0.02)
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    grip.ignore = 1
    served = grip.served
    await wait_for(hass, lambda: grip.served > served + 4)
    assert grip.connections == 1
    assert state(hass, CONNECTION) == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_recovers_from_an_unexpected_error(hass, entry, grip, caplog):
    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    grip.write_error = RuntimeError("boom")
    await wait_for(hass, lambda: state(hass, CONNECTION) == "off")
    assert state(hass, FLOW) == "unavailable"
    assert "boom" in caplog.text

    grip.write_error = None
    await asyncio.sleep(0.05)
    advertise(hass)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_diagnostics_include_all_live_values(hass, entry, grip):
    from custom_components.quandify_ble.diagnostics import async_get_config_entry_diagnostics

    advertise(hass)
    await setup(hass, entry)
    await wait_for(hass, lambda: state(hass, CONNECTION) == "on")
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["reading"]["live"]["measurement_quality"] == 5
    assert ADDRESS not in str(result)
    assert await hass.config_entries.async_unload(entry.entry_id)

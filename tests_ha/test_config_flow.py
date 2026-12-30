from homeassistant.setup import async_setup_component

from conftest import ADDRESS, NAME, advertise

DOMAIN = "quandify_ble"


async def start(hass):
    assert await async_setup_component(hass, "bluetooth", {})
    await hass.async_block_till_done()


async def test_discovered_automatically(hass, grip):
    await start(hass)
    advertise(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["title"] == "Water Grip B1000000TEST"
    assert result["data"] == {"address": ADDRESS, "name": NAME}
    assert result["result"].unique_id == ADDRESS
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(result["result"].entry_id)


async def test_added_by_hand(hass, grip):
    await start(hass)
    advertise(hass, name="SomethingElse", address="11:22:33:44:55:66")
    advertise(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(result["result"].entry_id)


async def test_nothing_found(hass):
    await start(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "abort"
    assert result["reason"] == "no_devices_found"


async def test_already_configured(hass, entry, grip):
    await start(hass)
    advertise(hass)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["reason"] == "no_devices_found"

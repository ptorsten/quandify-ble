"""Config flow for the Quandify Water Grip Bluetooth integration."""

from typing import Any

import probatio
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.selector import NumberSelector, NumberSelectorConfig

from quandify_ble import NAME_PREFIX

from .const import CONF_INTERVAL, DEFAULT_INTERVAL, DOMAIN, MAX_INTERVAL, MIN_INTERVAL
from .coordinator import WaterGripConfigEntry


def _title(name: str) -> str:
    return f"Water Grip {name.removeprefix(NAME_PREFIX)}"


class WaterGripConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a Water Grip that Home Assistant can see over Bluetooth."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._found: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: WaterGripConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return WaterGripOptionsFlow()

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a Water Grip found by Home Assistant."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._found = {discovery_info.address: discovery_info.name}
        self.context["title_placeholders"] = {"name": _title(discovery_info.name)}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding a discovered Water Grip."""
        ((address, name),) = self._found.items()
        if user_input is not None:
            return self._create(address)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": _title(name)}
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user pick from the Water Grips in range."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self._create(address)

        await bluetooth.async_request_active_scan(self.hass)
        configured = self._async_current_ids(include_ignore=False)
        self._found = {
            info.address: info.name
            for info in bluetooth.async_discovered_service_info(self.hass, connectable=True)
            if info.name.startswith(NAME_PREFIX) and info.address not in configured
        }
        if not self._found:
            return self.async_abort(reason="no_devices_found")
        choices = {address: _title(name) for address, name in self._found.items()}
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({probatio.Required(CONF_ADDRESS): probatio.In(choices)}),
        )

    def _create(self, address: str) -> ConfigFlowResult:
        name = self._found[address]
        return self.async_create_entry(
            title=_title(name), data={CONF_ADDRESS: address, CONF_NAME: name}
        )


class WaterGripOptionsFlow(OptionsFlow):
    """Change how often the Water Grip is read. Applies without reconnecting."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data={CONF_INTERVAL: int(user_input[CONF_INTERVAL])})
        current = self.config_entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_INTERVAL,
                            max=MAX_INTERVAL,
                            step=1,
                            unit_of_measurement=UnitOfTime.SECONDS,
                        )
                    )
                }
            ),
        )

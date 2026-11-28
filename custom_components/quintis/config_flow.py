"""Config flow for Quintis LED Lights (Zengge IOTBT controllers)."""

from __future__ import annotations

import logging
from typing import Any

from bleak.exc import BleakError
from bluetooth_data_tools import human_readable_name
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
import voluptuous as vol

from .const import CONF_PRODUCT_ID, DOMAIN, LOCAL_NAME_PREFIX
from .device import IotbtDevice, IotbtError
from .protocol import MANUFACTURER_ID, PRODUCTS, parse_advertisement

_LOGGER = logging.getLogger(__name__)


class _CannotConnect(Exception):
    """The probe connection failed."""


def _is_candidate(info: BluetoothServiceInfoBleak) -> bool:
    return MANUFACTURER_ID in info.manufacturer_data or info.name.startswith(LOCAL_NAME_PREFIX)


def _advertised_product(info: BluetoothServiceInfoBleak) -> int | None:
    """The product ID from the service data, or None when the advert lacks it.

    The service data rides in the scan response, which a passive scanner never hears.
    """
    advert = parse_advertisement(info.service_data)
    return None if advert is None else advert.product_id


async def _probe_product(info: BluetoothServiceInfoBleak) -> int:
    """Connect once and read the product ID from byte 4 of the state block."""
    # No clock write until the product is known to be supported.
    device = IotbtDevice(info.device, set_clock=False)
    try:
        state = await device.refresh_state()
    except (BleakError, IotbtError) as err:
        _LOGGER.debug("%s: probe failed: %s", info.address, err)
        raise _CannotConnect from err
    finally:
        await device.stop()
    return state.product_id


class IotbtConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a controller from Bluetooth discovery or from a list of nearby ones."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a controller found by its advert."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        product_id = _advertised_product(discovery_info)
        if product_id is not None and product_id not in PRODUCTS:
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered controller."""
        assert self._discovery is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                return await self._create_entry(self._discovery)
            except _CannotConnect:
                errors["base"] = "cannot_connect"
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": _title(self._discovery)},
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a supported controller that Home Assistant can hear."""
        errors: dict[str, str] = {}
        if user_input is not None:
            info = self._discovered[user_input[CONF_ADDRESS]]
            await self.async_set_unique_id(info.address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            try:
                return await self._create_entry(info)
            except _CannotConnect:
                errors["base"] = "cannot_connect"

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if (
                info.address in configured
                or info.address in self._discovered
                or not _is_candidate(info)
                or _advertised_product(info) not in (None, *PRODUCTS)
            ):
                continue
            self._discovered[info.address] = info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {address: _title(info) for address, info in self._discovered.items()}
                    )
                }
            ),
            errors=errors,
        )

    async def _create_entry(self, info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        product_id = _advertised_product(info)
        if product_id is None:
            product_id = await _probe_product(info)
        if product_id not in PRODUCTS:
            return self.async_abort(reason="not_supported")
        return self.async_create_entry(
            title=info.name or info.address,
            data={CONF_ADDRESS: info.address, CONF_PRODUCT_ID: product_id},
        )


def _title(info: BluetoothServiceInfoBleak) -> str:
    return human_readable_name(None, info.name, info.address)

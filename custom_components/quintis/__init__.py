"""The Quintis LED Lights integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, CONNECTABLE, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import CONF_PRODUCT_ID, DOMAIN
from .coordinator import IotbtCoordinator
from .device import IotbtDevice
from .protocol import PRODUCTS, Product
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.LIGHT, Platform.NUMBER, Platform.SELECT, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class IotbtData:
    """Runtime data for one config entry."""

    device: IotbtDevice
    product: Product
    coordinator: IotbtCoordinator


type IotbtConfigEntry = ConfigEntry[IotbtData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the entity actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: IotbtConfigEntry) -> bool:
    """Set up one controller from a config entry."""
    address: str = entry.data[CONF_ADDRESS].upper()
    product = PRODUCTS.get(entry.data[CONF_PRODUCT_ID])
    if product is None:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unsupported_product",
            translation_placeholders={"product_id": f"0x{entry.data[CONF_PRODUCT_ID]:02X}"},
        )
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="device_not_found",
            translation_placeholders={"address": address},
        )
    device = IotbtDevice(ble_device, now=dt_util.now)

    @callback
    def _async_update_ble(
        service_info: bluetooth.BluetoothServiceInfoBleak, change: bluetooth.BluetoothChange
    ) -> None:
        device.set_ble_device(service_info.device)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _async_update_ble,
            BluetoothCallbackMatcher({ADDRESS: address, CONNECTABLE: True}),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )

    async def _async_stop(event: Event) -> None:
        await device.stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop))
    coordinator = IotbtCoordinator(hass, device)
    entry.async_on_unload(coordinator.async_start())
    entry.runtime_data = IotbtData(device, product, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Entities restore what Home Assistant last sent before the first state report arrives.
    entry.async_create_background_task(
        hass, coordinator.async_initial_refresh(), f"{DOMAIN} initial state {address}"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IotbtConfigEntry) -> bool:
    """Unload a config entry and drop the connection."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.device.stop()
    return unloaded

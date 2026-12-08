"""Base entity: one device per controller, state from the shared coordinator."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

if TYPE_CHECKING:
    from . import IotbtConfigEntry


class IotbtEntity(Entity):
    """An entity of the controller. `key` is None for the light, the device's main entity."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: IotbtConfigEntry, key: str | None = None) -> None:
        data = entry.runtime_data
        self.coordinator = data.coordinator
        address = data.device.address
        self._attr_unique_id = address if key is None else f"{address}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            connections={(dr.CONNECTION_BLUETOOTH, address)},
            name=entry.title,
            manufacturer="Zengge",
            model=data.product.model,
            model_id=f"0x{data.product.product_id:02X}",
        )

    @property
    def available(self) -> bool:
        return self.coordinator.available

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_listener(self.async_write_ha_state))

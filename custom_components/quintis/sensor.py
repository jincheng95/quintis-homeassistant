"""Diagnostic sensor for the running program."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import IotbtEntity
from .program import PROGRAMS

if TYPE_CHECKING:
    from . import IotbtConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotbtConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the program sensor for a config entry."""
    async_add_entities([IotbtProgramSensor(entry)])


class IotbtProgramSensor(IotbtEntity, SensorEntity):
    """The running program, as the light's `program` attribute reports it."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = list(PROGRAMS)

    def __init__(self, entry: IotbtConfigEntry) -> None:
        super().__init__(entry, "program")

    @property
    def native_value(self) -> str | None:
        content = self.coordinator.content if self.coordinator.fresh else None
        return content.program if content is not None else None

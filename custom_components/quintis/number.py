"""Numbers for effect speed, density and tail, and music sensitivity."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IotbtCoordinator
from .effects import DENSITY, TAIL
from .entity import IotbtEntity

if TYPE_CHECKING:
    from . import IotbtConfigEntry

PARALLEL_UPDATES = 1


def _speed(coordinator: IotbtCoordinator) -> int | None:
    content = coordinator.content if coordinator.fresh else None
    return content.speed if content is not None else None


def _opt(high: int) -> Callable[[IotbtCoordinator], int | None]:
    """The option byte as density or tail. A byte outside 1-`high` reads unknown."""

    def value(coordinator: IotbtCoordinator) -> int | None:
        fields = coordinator.sent_effect()
        return fields.opt if fields is not None and 1 <= fields.opt <= high else None

    return value


def _sensitivity(coordinator: IotbtCoordinator) -> int | None:
    music = coordinator.sent_music()
    return music.sensitivity if music is not None else None


@dataclass(frozen=True, kw_only=True)
class IotbtNumberDescription(NumberEntityDescription):
    """`applies` gates availability; `value` reads the number; `send` sets it."""

    applies: Callable[[IotbtCoordinator], bool]
    value: Callable[[IotbtCoordinator], int | None]
    send: Callable[[IotbtCoordinator, int], Awaitable[None]]


NUMBERS: tuple[IotbtNumberDescription, ...] = (
    IotbtNumberDescription(
        key="speed",
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        applies=IotbtCoordinator.speed_applies,
        value=_speed,
        send=IotbtCoordinator.async_set_speed,
    ),
    IotbtNumberDescription(
        key="density",
        entity_category=EntityCategory.CONFIG,
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        applies=lambda coordinator: coordinator.effect_control_applies(DENSITY),
        value=_opt(100),
        send=lambda coordinator, value: coordinator.async_set_effect_control(DENSITY, opt=value),
    ),
    IotbtNumberDescription(
        key="tail",
        entity_category=EntityCategory.CONFIG,
        native_min_value=1,
        native_max_value=5,
        native_step=1,
        mode=NumberMode.SLIDER,
        applies=lambda coordinator: coordinator.effect_control_applies(TAIL),
        value=_opt(5),
        send=lambda coordinator, value: coordinator.async_set_effect_control(TAIL, opt=value),
    ),
    IotbtNumberDescription(
        key="sensitivity",
        entity_category=EntityCategory.CONFIG,
        native_min_value=1,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        applies=lambda coordinator: coordinator.sent_music() is not None,
        value=_sensitivity,
        send=IotbtCoordinator.async_set_sensitivity,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotbtConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the numbers for a config entry."""
    async_add_entities(IotbtNumber(entry, description) for description in NUMBERS)


class IotbtNumber(IotbtEntity, NumberEntity):
    entity_description: IotbtNumberDescription

    def __init__(self, entry: IotbtConfigEntry, description: IotbtNumberDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.entity_description.applies(self.coordinator)

    @property
    def native_value(self) -> int | None:
        return self.entity_description.value(self.coordinator)

    async def async_set_native_value(self, value: float) -> None:
        await self.entity_description.send(self.coordinator, round(value))

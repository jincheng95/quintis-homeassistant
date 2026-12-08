"""Selects for the effect mode, music mode, direction and paragraph."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IotbtCoordinator
from .effects import (
    DIRECTION,
    MODE_KEYS,
    MODES_BY_KEY,
    MUSIC_MODE_KEYS,
    MUSIC_MODES_BY_ID,
    MUSIC_MODES_BY_KEY,
    PARAGRAPH,
)
from .entity import IotbtEntity
from .program import PROGRAM_MUSIC
from .services import DIRECTIONS, PARAGRAPHS

if TYPE_CHECKING:
    from . import IotbtConfigEntry

PARALLEL_UPDATES = 1


def _key_of(table: dict[str, int], value: int | None) -> str | None:
    return next((key for key, byte in table.items() if byte == value), None)


def _effect_mode(coordinator: IotbtCoordinator) -> str | None:
    content = coordinator.content
    mode = content.effect_mode if content is not None else None
    return mode.key if mode is not None else None


def _music_mode(coordinator: IotbtCoordinator) -> str | None:
    content = coordinator.content
    if content is None or content.program != PROGRAM_MUSIC:
        return None
    music = MUSIC_MODES_BY_ID.get(content.music_mode or 0)
    return music.key if music is not None else None


def _sent_byte(coordinator: IotbtCoordinator, control: str) -> int | None:
    fields = coordinator.sent_effect()
    if fields is None:
        return None
    return fields.direction if control == DIRECTION else fields.paragraph


@dataclass(frozen=True, kw_only=True)
class IotbtSelectDescription(SelectEntityDescription):
    """`applies` gates availability; `current` reads the option; `select` sends one."""

    applies: Callable[[IotbtCoordinator], bool]
    current: Callable[[IotbtCoordinator], str | None]
    select: Callable[[IotbtCoordinator, str], Awaitable[None]]


SELECTS: tuple[IotbtSelectDescription, ...] = (
    IotbtSelectDescription(
        key="effect_mode",
        translation_key="effect_mode",
        options=list(MODE_KEYS),
        applies=lambda coordinator: True,
        current=_effect_mode,
        select=lambda coordinator, option: coordinator.async_select_effect_mode(
            MODES_BY_KEY[option]
        ),
    ),
    IotbtSelectDescription(
        key="direction",
        translation_key="direction",
        entity_category=EntityCategory.CONFIG,
        options=list(DIRECTIONS),
        applies=lambda coordinator: coordinator.effect_control_applies(DIRECTION),
        current=lambda coordinator: _key_of(DIRECTIONS, _sent_byte(coordinator, DIRECTION)),
        select=lambda coordinator, option: coordinator.async_set_effect_control(
            DIRECTION, direction=DIRECTIONS[option]
        ),
    ),
    IotbtSelectDescription(
        key="paragraph",
        translation_key="paragraph",
        entity_category=EntityCategory.CONFIG,
        options=list(PARAGRAPHS),
        applies=lambda coordinator: coordinator.effect_control_applies(PARAGRAPH),
        current=lambda coordinator: _key_of(PARAGRAPHS, _sent_byte(coordinator, PARAGRAPH)),
        select=lambda coordinator, option: coordinator.async_set_effect_control(
            PARAGRAPH, paragraph=PARAGRAPHS[option]
        ),
    ),
    IotbtSelectDescription(
        key="music_mode",
        translation_key="music_mode",
        options=list(MUSIC_MODE_KEYS),
        applies=lambda coordinator: True,
        current=_music_mode,
        select=lambda coordinator, option: coordinator.async_select_music_mode(
            MUSIC_MODES_BY_KEY[option]
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotbtConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the selects for a config entry."""
    async_add_entities(IotbtSelect(entry, description) for description in SELECTS)


class IotbtSelect(IotbtEntity, SelectEntity):
    entity_description: IotbtSelectDescription

    def __init__(self, entry: IotbtConfigEntry, description: IotbtSelectDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.entity_description.applies(self.coordinator)

    @property
    def current_option(self) -> str | None:
        return self.entity_description.current(self.coordinator)

    async def async_select_option(self, option: str) -> None:
        await self.entity_description.select(self.coordinator, option)

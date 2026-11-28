"""Diagnostics for Quintis LED Lights."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    from . import IotbtConfigEntry

# The title, unique ID and discovery keys carry the advertised name or the address.
TO_REDACT = {CONF_ADDRESS, "unique_id", "title", "discovery_keys"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IotbtConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "product": {
            "product_id": data.product.product_id,
            "model": data.product.model,
            "warm_white": data.product.warm_white,
        },
        "device": data.device.diagnostics(),
    }

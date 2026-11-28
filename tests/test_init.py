"""Entry setup, unload and diagnostics."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

from bleak_retry_connector import BleakConnectionError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.quintis.const import CONF_PRODUCT_ID, DOMAIN

from .common import ADDRESS, NAME, inject, service_info
from .conftest import Setup


async def test_entry_waits_for_an_advert(hass: HomeAssistant, enable_bluetooth: None) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_entry_for_an_unsupported_product_fails(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x64}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR


async def test_busy_controller_does_not_block_setup(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    """The phone may hold the link; the light then starts with unknown state."""
    inject(hass, service_info())
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        title=NAME,
        data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.quintis.device.establish_connection",
        AsyncMock(side_effect=BleakConnectionError("busy")),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("light.iotbt233").state == STATE_UNKNOWN
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_disconnects(hass: HomeAssistant, setup: Setup) -> None:
    client = setup.client
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert setup.entry.state is ConfigEntryState.NOT_LOADED
    assert client.disconnects == 1


async def test_diagnostics_redact_identity(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, setup: Setup
) -> None:
    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, setup.entry)
    text = json.dumps(diagnostics)
    assert ADDRESS not in text and NAME not in text
    assert diagnostics["product"]["product_id"] == 0x86
    assert diagnostics["device"]["state"]["is_on"] is True

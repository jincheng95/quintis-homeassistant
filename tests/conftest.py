"""Shared fixtures."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from unittest.mock import patch

from bleak_retry_connector import BleakConnectionError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.quintis import protocol
from custom_components.quintis.const import CONF_PRODUCT_ID, DOMAIN

from .common import ADDRESS, NAME, STATE_SOLID_RED, FakeClient, inject, json_reply, service_info


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components in every test."""


@dataclass
class Setup:
    entry: MockConfigEntry
    clients: list[FakeClient]
    state_reply: bytes
    unavailable: list = field(default_factory=list)
    fail_connect: bool = False
    prepare: Callable[[FakeClient], None] = lambda client: None

    @property
    def client(self) -> FakeClient:
        return self.clients[-1]


@pytest.fixture
async def setup(hass: HomeAssistant, enable_bluetooth: None) -> AsyncIterator[Setup]:
    """A configured light whose controller answers state queries with solid red."""
    inject(hass, service_info())
    result = Setup(
        MockConfigEntry(
            domain=DOMAIN,
            unique_id=ADDRESS,
            title=NAME,
            data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86},
        ),
        [],
        json_reply(1, 0x0A, STATE_SOLID_RED),
    )

    async def connect(_cls, _device, _name, disconnected_callback, **_kwargs) -> FakeClient:
        if result.fail_connect:
            raise BleakConnectionError("out of range")
        client = FakeClient()
        client.on_disconnect = disconnected_callback
        client.auto[protocol.state_query()] = [result.state_reply]
        client.auto[bytes.fromhex("E030")] = [json_reply(2, 0x0A, "E0300000")]
        client.auto[bytes.fromhex("E031")] = [json_reply(3, 0x0A, "E0310000000000")]
        client.auto[bytes.fromhex("EC04")] = [json_reply(4, 0x0A, "EC04006410003C010000640000")]
        result.prepare(client)
        result.clients.append(client)
        return client

    track_unavailable = bluetooth.async_track_unavailable

    def capture_unavailable(hass, callback, address, connectable=True):
        result.unavailable.append(callback)
        return track_unavailable(hass, callback, address, connectable)

    with (
        patch("custom_components.quintis.device.establish_connection", side_effect=connect),
        patch.object(bluetooth, "async_track_unavailable", capture_unavailable),
    ):
        result.entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(result.entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        yield result
        await hass.config_entries.async_unload(result.entry.entry_id)
        await hass.async_block_till_done()

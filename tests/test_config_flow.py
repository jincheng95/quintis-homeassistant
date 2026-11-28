"""Config flow: Bluetooth discovery and the user step."""

from __future__ import annotations

from unittest.mock import patch

from bleak_retry_connector import BleakConnectionError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.quintis import protocol
from custom_components.quintis.const import CONF_PRODUCT_ID, DOMAIN

from .common import (
    ADDRESS,
    NAME,
    OTHER_ADDRESS,
    OTHER_NAME,
    STATE_SOLID_RED,
    FakeClient,
    inject,
    json_reply,
    service_info,
)

DISCOVERED = "custom_components.quintis.config_flow.async_discovered_service_info"
NO_SETUP = "custom_components.quintis.async_setup_entry"


async def test_advert_starts_discovery(hass: HomeAssistant, enable_bluetooth: None) -> None:
    """The manifest matchers pick the controller out of the advert stream."""
    inject(hass, service_info())
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_BLUETOOTH]


async def test_bluetooth_discovery_creates_entry(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    with patch(NO_SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == NAME
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}
    assert result["result"].unique_id == ADDRESS


async def test_bluetooth_discovery_rejects_unknown_products(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    for info in (service_info(product_id=0x64),):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "not_supported"


async def test_bluetooth_discovery_of_a_configured_light(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step_lists_supported_lights(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    adverts = [
        service_info(),
        service_info(OTHER_ADDRESS, OTHER_NAME, product_id=0x64),
        service_info("AA:BB:CC:77:88:99", "Lamp", product_id=None, manufacturer=False),
    ]
    with patch(DISCOVERED, return_value=adverts):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert list(result["data_schema"].schema[CONF_ADDRESS].container) == [ADDRESS]
    with patch(NO_SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}


async def test_user_step_without_lights(hass: HomeAssistant, enable_bluetooth: None) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}
    ).add_to_hass(hass)
    with patch(DISCOVERED, return_value=[service_info()]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


def _probe_client(state_block: str | None):
    """establish_connection for the probe: a client that answers with `state_block`, or refuses."""

    async def connect(*_args, **_kwargs):
        if state_block is None:
            raise BleakConnectionError("busy")
        client = FakeClient()
        client.auto[protocol.state_query()] = [json_reply(1, 0x0A, state_block)]
        return client

    return patch("custom_components.quintis.device.establish_connection", side_effect=connect)


async def test_passive_advert_probes_the_product(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    """Without the scan response there is no service data; one connection reads the product ID."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(product_id=None)
    )
    assert result["step_id"] == "bluetooth_confirm"
    with _probe_client(None):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    with _probe_client(STATE_SOLID_RED), patch(NO_SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PRODUCT_ID: 0x86}


async def test_probe_of_an_unsupported_product_aborts(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(product_id=None)
    )
    with _probe_client(STATE_SOLID_RED.replace("EA81000086", "EA81000064")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_user_step_offers_lights_without_service_data(
    hass: HomeAssistant, enable_bluetooth: None
) -> None:
    with patch(DISCOVERED, return_value=[service_info(product_id=None)]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert list(result["data_schema"].schema[CONF_ADDRESS].container) == [ADDRESS]
    with _probe_client(None):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
    assert result["errors"] == {"base": "cannot_connect"}

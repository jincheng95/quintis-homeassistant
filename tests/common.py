"""Test helpers. Every address, name and advert identity field here is synthetic."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError
from homeassistant.components.bluetooth import (
    MONOTONIC_TIME,
    BluetoothServiceInfoBleak,
    async_get_advertisement_callback,
)
from homeassistant.core import HomeAssistant

# Synthetic identity; not a real controller.
ADDRESS = "AA:BB:CC:11:22:33"
NAME = "IOTBT233"
OTHER_ADDRESS = "AA:BB:CC:44:55:66"
OTHER_NAME = "IOTBT566"

SERVICE_DATA_UUID = "00005a00-0000-1000-8000-00805f9b34fb"


def service_data(address: str = ADDRESS, product_id: int = 0x86) -> bytes:
    """Synthetic 0x5A00 service data: sta, BLE version 7, address, product ID, firmware 1."""
    return (
        bytes([0x5B, 0x07])
        + bytes.fromhex(address.replace(":", ""))
        + bytes([product_id >> 8, product_id & 0xFF, 0x01, 0x07, 0x00, 0x00])
    )


def service_info(
    address: str = ADDRESS,
    name: str = NAME,
    *,
    product_id: int | None = 0x86,
    manufacturer: bool = True,
) -> BluetoothServiceInfoBleak:
    """A connectable advert from a controller."""
    svc = {} if product_id is None else {SERVICE_DATA_UUID: service_data(address, product_id)}
    mfr = (
        {0x5A00: bytes.fromhex("5B232414640000000000000000000600000001640100060000000000")}
        if manufacturer
        else {}
    )
    adv = AdvertisementData(
        local_name=name,
        manufacturer_data=mfr,
        service_data=svc,
        service_uuids=[],
        rssi=-60,
        platform_data=((),),
        tx_power=-127,
    )
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-60,
        manufacturer_data=mfr,
        service_data=svc,
        service_uuids=[],
        source="local",
        device=BLEDevice(address, name, {}),
        advertisement=adv,
        connectable=True,
        time=MONOTONIC_TIME(),
        tx_power=-127,
    )


def inject(hass: HomeAssistant, info: BluetoothServiceInfoBleak) -> None:
    """Feed an advert to Home Assistant's Bluetooth manager."""
    async_get_advertisement_callback(hass)(info)


def reply(seq: int, cmd: int, body: bytes) -> bytes:
    """A device notify: `04 <seq> 80 00 <len hi> <len lo> <len+1> <cmd> <body>`."""
    size = len(body)
    return bytes([0x04, seq, 0x80, 0x00, size >> 8, size & 0xFF, (size + 1) & 0xFF, cmd]) + body


def json_reply(seq: int, cmd: int, payload_hex: str) -> bytes:
    """A JSON notify carrying a hex payload, as the controller sends them."""
    return reply(seq, cmd, f'{{"code":0,"payload":"{payload_hex}"}}'.encode())


# State blocks captured from the controller.
STATE_EFFECT_1C = "EA810000860723251C640000000000000000060000000164010006"
STATE_SOLID_RED = "EA8100008607232414640000646400000000060000000164010006"
STATE_SOLID_ODD_HUE = "EA810000860723241450002CDD6400000000060000000164010006"
STATE_SOLID_WARM = "EA8100008607232414640000000000640000060000000164010006"
STATE_PALETTE = "EA810000860723240150003C646400000000060000000164010006"
STATE_EFFECT_1A = "EA810000860723251A500004646400000000060000000164010006"


class _Characteristic:
    """Exposes the client's write limit the way bleak's characteristic does."""

    def __init__(self, client: FakeClient) -> None:
        self._client = client

    @property
    def max_write_without_response_size(self) -> int:
        return self._client.write_limit


class FakeClient:
    """Stands in for a connected BleakClient.

    - `auto` maps a payload prefix to notifies sent back after a matching write.
    - `reply_delay` delays those notifies, in seconds.
    - `write_limit` is the characteristic's `max_write_without_response_size`;
      bleak reports 20 while the MTU is unknown.
    - `drop_after` drops the link once that many writes have gone through.
    """

    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.is_connected = True
        self.write_limit = 244
        self.reply_delay = 0.0
        self.drop_after: int | None = None
        self.on_disconnect: Any = None
        self.services = MagicMock()
        self.services.get_characteristic.return_value = _Characteristic(self)
        self.handler: Any = None
        self.auto: dict[bytes, list[bytes]] = {}
        self.disconnects = 0
        self.fail_writes = 0
        self.fail_start_notify = False

    @property
    def payloads(self) -> list[bytes]:
        return [write[8:] for write in self.writes]

    async def start_notify(self, uuid: str, handler: Any) -> None:
        if self.fail_start_notify:
            raise BleakError("notify failed")
        self.handler = handler

    async def stop_notify(self, uuid: str) -> None:
        return None

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
        if not self.is_connected:
            raise BleakError("not connected")
        if self.fail_writes:
            self.fail_writes -= 1
            raise BleakError("write failed")
        assert response is False
        self.writes.append(bytes(data))
        payload = bytes(data[8:])
        loop = asyncio.get_running_loop()
        for prefix, notifies in self.auto.items():
            if payload.startswith(prefix):
                for notify in notifies:
                    loop.call_later(self.reply_delay, self.notify, notify)
        if self.drop_after is not None and len(self.writes) >= self.drop_after:
            self.drop_after = None
            self.drop()

    def drop(self) -> None:
        """The link goes down as the stack reports it."""
        self.is_connected = False
        if self.on_disconnect is not None:
            self.on_disconnect(self)

    def notify(self, data: bytes) -> None:
        if self.is_connected:
            self.handler(None, bytearray(data))

    async def disconnect(self) -> bool:
        self.is_connected = False
        self.disconnects += 1
        return True

    async def clear_cache(self) -> bool:
        return True

"""Connection handling with a fake BLE client."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime
from unittest.mock import AsyncMock, patch

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakConnectionError
import pytest

from custom_components.quintis import protocol
from custom_components.quintis.device import (
    CharacteristicMissingError,
    ConnectError,
    FrameTooLongError,
    IotbtDevice,
    NoReplyError,
    StoppedError,
    UploadRejectedError,
)
from custom_components.quintis.protocol import Colour

from .common import ADDRESS, NAME, STATE_SOLID_RED, FakeClient, json_reply

NOW = datetime(2026, 11, 27, 18, 36, 33)
CAPTURED_CONNECT = [
    bytes.fromhex("00018000000C0D0A10141A0B1B12242105000FCF"),
    bytes.fromhex("000280000005060AEA818A8B59"),
]
STATE_REPLY = json_reply(1, 0x0A, STATE_SOLID_RED)
DATA_ACK = bytes.fromhex("E031")


class Link:
    """Hands out a fresh FakeClient per connect; `refuse` fails connects after the first n."""

    def __init__(self) -> None:
        self.clients: list[FakeClient] = []
        self.on_disconnect = None
        self.prepare = lambda client: None
        self.refuse_after: int | None = None
        self.attempts = 0

    async def connect(self, _cls, _device, _name, disconnected_callback, **_kwargs) -> FakeClient:
        self.attempts += 1
        if self.refuse_after is not None and len(self.clients) >= self.refuse_after:
            raise BleakConnectionError("out of range")
        client = FakeClient()
        client.on_disconnect = disconnected_callback
        client.auto[protocol.state_query()] = [STATE_REPLY]
        client.auto[bytes.fromhex("E030")] = [json_reply(2, 0x0A, "E0300000")]
        client.auto[DATA_ACK] = [json_reply(3, 0x0A, "E0310000000000")]
        self.prepare(client)
        self.clients.append(client)
        self.on_disconnect = disconnected_callback
        return client

    @property
    def client(self) -> FakeClient:
        return self.clients[-1]


@pytest.fixture
def link() -> Iterator[Link]:
    link = Link()
    with patch("custom_components.quintis.device.establish_connection", side_effect=link.connect):
        yield link


def make_device(**kwargs) -> IotbtDevice:
    return IotbtDevice(BLEDevice(ADDRESS, NAME, {}), now=lambda: NOW, **kwargs)


async def test_connect_sends_the_app_handshake_then_the_command(link: Link) -> None:
    device = make_device()
    await device.write(protocol.power(True))
    assert link.client.writes == [
        *CAPTURED_CONNECT,
        protocol.frame(3, protocol.CMD_CONTROL, protocol.power(True)),
    ]
    await device.stop()


async def test_connect_state_lands_before_the_command(link: Link) -> None:
    """A slow state reply on a cold link still reaches callbacks before the command is built."""

    def slow(client: FakeClient) -> None:
        client.reply_delay = 0.05

    link.prepare = slow
    device = make_device()
    written_at_state: list[int] = []
    device.register_callback(lambda state: written_at_state.append(len(link.client.writes)))
    seen_by_build: list[bool] = []

    def build() -> list[bytes]:
        seen_by_build.append(device.state is not None)
        return [protocol.power(False)]

    await device.write_built(build)
    assert written_at_state == [2]
    assert seen_by_build == [True]
    await device.stop()


async def test_missing_connect_reply_is_tolerated(link: Link) -> None:
    link.prepare = lambda client: client.auto.pop(protocol.state_query())
    device = make_device(connect_state_timeout=0.02)
    await device.write(protocol.power(True))
    assert link.client.payloads[-1] == protocol.power(True)
    await device.stop()


async def test_refresh_on_a_fresh_link_reuses_the_connect_reply(link: Link) -> None:
    device = make_device()
    state = await device.refresh_state()
    assert state.is_on and state.is_solid
    assert len(link.client.writes) == 2
    await device.refresh_state()
    assert link.client.payloads[2:] == [protocol.state_query()]
    await device.stop()


async def test_state_notifies_reach_callbacks(link: Link) -> None:
    device = make_device()
    seen = []
    unregister = device.register_callback(seen.append)
    await device.write(protocol.power(True))
    assert seen and seen[-1].colour == Colour(0, 100, 100)
    unregister()
    link.client.notify(json_reply(9, 0x0C, STATE_SOLID_RED))
    assert len(seen) == 1
    await device.stop()


async def test_pattern_upload_waits_for_each_ack(link: Link) -> None:
    device = make_device()
    frames = [[Colour(0, 100, 100)] * 6]
    await device.upload_pattern(frames, animation=0, speed=50)
    assert link.client.payloads[2:] == list(protocol.pattern_upload(frames, animation=0, speed=50))
    await device.stop()


async def test_pattern_upload_stops_without_the_data_ack(link: Link) -> None:
    link.prepare = lambda client: client.auto.pop(DATA_ACK)
    device = make_device(reply_timeout=0.05)
    with pytest.raises(NoReplyError):
        await device.upload_pattern([[Colour()] * 6], animation=0, speed=50)
    assert [p[:2] for p in link.client.payloads[2:]] == [b"\xe0\x30", b"\xe0\x31"]
    await device.stop()


async def test_rejected_upload_step_raises_and_skips_the_commit(link: Link) -> None:
    """A non-zero status byte after the ack tag means the step failed."""

    def bad_data_ack(client: FakeClient) -> None:
        client.auto[DATA_ACK] = [json_reply(3, 0x0A, "E0310100000000")]

    link.prepare = bad_data_ack
    device = make_device()
    with pytest.raises(UploadRejectedError):
        await device.upload_pattern([[Colour()] * 6], animation=0, speed=50)
    assert [p[:2] for p in link.client.payloads[2:]] == [b"\xe0\x30", b"\xe0\x31"]
    await device.stop()


async def test_probe_connection_skips_the_clock(link: Link) -> None:
    device = make_device(set_clock=False)
    await device.refresh_state()
    assert link.client.payloads == [protocol.state_query()]
    await device.stop()


async def test_connect_uses_few_attempts() -> None:
    client = FakeClient()
    client.auto[protocol.state_query()] = [STATE_REPLY]
    connect = AsyncMock(return_value=client)
    with patch("custom_components.quintis.device.establish_connection", connect):
        device = make_device()
        await device.write(protocol.power(True))
        await device.stop()
    assert connect.call_args.kwargs["max_attempts"] == 2


async def test_failed_command_drops_the_cached_connect_state(link: Link) -> None:
    link.prepare = lambda client: setattr(client, "write_limit", 40)
    device = make_device()
    long_effect = protocol.effect(0x0D, [Colour(0, 100, 100)] * 8, brightness=100, speed=80, opt=3)
    with pytest.raises(FrameTooLongError):
        await device.write(long_effect)
    await device.refresh_state()
    assert link.client.payloads[2:] == [protocol.state_query()]
    await device.stop()


async def test_non_bleak_failure_during_setup_cleans_up(link: Link) -> None:
    async def broken_notify(uuid, handler) -> None:
        raise EOFError

    link.prepare = lambda client: setattr(client, "start_notify", broken_notify)
    device = make_device()
    with pytest.raises(ConnectError):
        await device.write(protocol.power(True))
    assert link.client.disconnects == 1
    assert not device.is_connected
    await device.stop()


async def test_link_drop_during_upload_retries_on_a_new_connection(link: Link) -> None:
    def drop_data_ack_once(client: FakeClient) -> None:
        if not link.clients:
            client.auto.pop(DATA_ACK)

    link.prepare = drop_data_ack_once
    device = make_device()
    frames = [[Colour(0, 100, 100)] * 6]
    task = asyncio.create_task(device.upload_pattern(frames, animation=0, speed=50))
    while not link.clients or not any(p[:2] == b"\xe0\x31" for p in link.clients[0].payloads):
        await asyncio.sleep(0)
    link.clients[0].drop()
    await task
    assert len(link.clients) == 2
    assert link.client.payloads[2:] == list(protocol.pattern_upload(frames, animation=0, speed=50))
    await device.stop()


async def test_link_drop_between_writes_of_a_batch_retries_the_batch(link: Link) -> None:
    def drop_after_first_payload(client: FakeClient) -> None:
        if not link.clients:
            client.drop_after = 3

    link.prepare = drop_after_first_payload
    device = make_device()
    colour = protocol.solid(Colour(120, 100, 100))
    await device.write(protocol.power(True), colour)
    assert link.clients[0].payloads[2:] == [protocol.power(True)]
    assert link.client.payloads[2:] == [protocol.power(True), colour]
    await device.stop()


async def test_failed_reconnect_is_not_repeated(link: Link) -> None:
    link.prepare = lambda client: setattr(client, "drop_after", 3)
    link.refuse_after = 1
    device = make_device()
    with pytest.raises(ConnectError):
        await device.write(protocol.power(True), protocol.power(False))
    assert link.attempts == 2
    await device.stop()


async def test_writes_never_interleave_an_upload(link: Link) -> None:
    device = make_device()
    frames = [[Colour(120, 100, 100)] * 6]
    await asyncio.gather(
        device.upload_pattern(frames, animation=0, speed=50),
        device.write(protocol.power(False)),
    )
    assert [p[:2] for p in link.client.payloads[2:]] == [
        b"\xe0\x30",
        b"\xe0\x31",
        b"\xe0\x1e",
        b"\xe0\x01",
    ]
    await device.stop()


async def test_idle_disconnect_then_reconnect_restarts_the_sequence(link: Link) -> None:
    device = make_device(disconnect_delay=0.02)
    await device.write(protocol.power(True))
    await asyncio.sleep(0.1)
    assert link.client.disconnects == 1
    assert not device.is_connected
    await device.write(protocol.power(False))
    assert len(link.clients) == 2
    assert [w[1] for w in link.client.writes] == [1, 2, 3]
    await device.stop()


async def test_activity_postpones_the_idle_disconnect(link: Link) -> None:
    device = make_device(disconnect_delay=0.08)
    await device.write(protocol.power(True))
    await asyncio.sleep(0.05)
    await device.write(protocol.power(True))
    await asyncio.sleep(0.05)
    assert device.is_connected
    await device.stop()


async def test_unexpected_disconnect_reconnects_on_demand(link: Link) -> None:
    device = make_device()
    await device.write(protocol.power(True))
    link.client.drop()
    assert not device.is_connected
    await device.write(protocol.power(True))
    assert len(link.clients) == 2
    await device.stop()


async def test_late_disconnect_of_an_old_client_is_ignored(link: Link) -> None:
    device = make_device()
    await device.write(protocol.power(True))
    first = link.client
    await device.disconnect()
    await device.write(protocol.power(True))
    first.on_disconnect(first)
    assert device.is_connected
    await device.stop()


async def test_failed_write_reconnects_and_retries(link: Link) -> None:
    device = make_device()
    await device.write(protocol.power(True))
    link.client.fail_writes = 1
    await device.write(protocol.power(False))
    assert len(link.clients) == 2
    assert link.client.payloads[-1] == protocol.power(False)
    await device.stop()


async def test_failed_notify_setup_cleans_up(link: Link) -> None:
    link.prepare = lambda client: setattr(client, "fail_start_notify", True)
    device = make_device()
    with pytest.raises(ConnectError):
        await device.write(protocol.power(True))
    assert link.client.disconnects == 1
    assert not device.is_connected
    await device.stop()


async def test_unknown_write_limit_skips_the_length_check(link: Link) -> None:
    """bleak reports 20 bytes until the stack knows the MTU; frames still go out."""
    link.prepare = lambda client: setattr(client, "write_limit", 20)
    device = make_device()
    await device.write(protocol.power(True))
    assert link.client.payloads[-1] == protocol.power(True)
    await device.stop()


async def test_known_write_limit_refuses_longer_frames(link: Link) -> None:
    link.prepare = lambda client: setattr(client, "write_limit", 40)
    device = make_device()
    payload = protocol.effect(0x0D, [Colour(0, 100, 100)] * 8, brightness=100, speed=80, opt=3)
    with pytest.raises(FrameTooLongError):
        await device.write(payload)
    assert len(link.client.writes) == 2
    assert device.diagnostics()["write_limit"] == 40
    await device.stop()


async def test_stop_fails_a_waiting_operation_at_once(link: Link) -> None:
    link.prepare = lambda client: client.auto.pop(DATA_ACK)
    device = make_device(reply_timeout=5)
    task = asyncio.create_task(device.upload_pattern([[Colour()] * 6], animation=0, speed=50))
    while not link.clients or len(link.client.writes) < 4:
        await asyncio.sleep(0)
    async with asyncio.timeout(0.5):
        with pytest.raises(StoppedError):
            await device.stop() or await task
    assert not device.is_connected


async def test_missing_characteristics_clear_the_cache_once() -> None:
    client = FakeClient()
    client.services.get_characteristic.return_value = None
    client.clear_cache = AsyncMock(return_value=True)
    with patch(
        "custom_components.quintis.device.establish_connection", AsyncMock(return_value=client)
    ):
        device = make_device()
        with pytest.raises(CharacteristicMissingError):
            await device.write(protocol.power(True))
    client.clear_cache.assert_awaited_once()
    assert client.disconnects == 2


async def test_send_raw_collects_notifies(link: Link) -> None:
    device = make_device()
    replies = await device.send_raw(protocol.state_query(), listen=0.02)
    assert [reply.payload for reply in replies][-1] == bytes.fromhex(STATE_SOLID_RED)
    assert device.diagnostics()["state"]["colour"] == {
        "hue": 0,
        "saturation": 100,
        "value": 100,
        "warm": 0,
    }
    await device.stop()
    assert not device.is_connected

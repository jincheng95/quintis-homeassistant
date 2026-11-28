"""Connection to one IOTBT controller over bleak. No Home Assistant imports.

The device connects on demand, writes without response on `ff01`, listens on
`ff02` and drops the link after a short idle period so the phone app can
connect. All writes go through one lock, so a multi-write upload is never
interleaved with another command.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from datetime import datetime
import logging
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
    retry_bluetooth_connection_error,
)

from . import protocol
from .protocol import Colour, DeviceState, Notification

_LOGGER = logging.getLogger(__name__)

DISCONNECT_DELAY = 30.0
REPLY_TIMEOUT = 3.0
CONNECT_STATE_TIMEOUT = 1.0
WRITE_ATTEMPTS = 3
# Few connect attempts, so a busy or out-of-range controller does not hold the lock for minutes.
CONNECT_ATTEMPTS = 2

# bleak reports this write size until the stack knows the negotiated MTU.
UNKNOWN_WRITE_LIMIT = 20

StateCallback = Callable[[DeviceState], None]
NotificationMatcher = Callable[[Notification], bool]


class IotbtError(Exception):
    """Base error for device communication."""


class ConnectError(IotbtError):
    """No connection could be made. Not retried, because connecting retries on its own."""


class StoppedError(IotbtError):
    """The device was stopped while an operation ran."""


class CharacteristicMissingError(IotbtError):
    """The write or notify characteristic is absent."""


class NoReplyError(IotbtError):
    """The device did not answer within the timeout."""


class FrameTooLongError(IotbtError):
    """A frame is longer than the link's known write limit."""


class UploadRejectedError(IotbtError):
    """The controller acked a file-upload step with a non-zero status byte."""


def _payload_starts(prefix: bytes) -> NotificationMatcher:
    def match(notification: Notification) -> bool:
        payload = notification.payload
        return isinstance(payload, bytes) and payload.startswith(prefix)

    return match


def _is_state(notification: Notification) -> bool:
    payload = notification.payload
    return isinstance(payload, bytes) and protocol.parse_state(payload) is not None


class IotbtDevice:
    """One controller, addressed through whichever adapter or proxy HA picks."""

    def __init__(
        self,
        ble_device: BLEDevice,
        *,
        now: Callable[[], datetime] = datetime.now,
        disconnect_delay: float = DISCONNECT_DELAY,
        reply_timeout: float = REPLY_TIMEOUT,
        connect_state_timeout: float = CONNECT_STATE_TIMEOUT,
        set_clock: bool = True,
    ) -> None:
        self._ble_device = ble_device
        self._now = now
        self._disconnect_delay = disconnect_delay
        self._reply_timeout = reply_timeout
        self._connect_state_timeout = connect_state_timeout
        self._set_clock = set_clock
        self._client: BleakClientWithServiceCache | None = None
        self._connect_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._sequence = protocol.SequenceCounter()
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._expected_disconnect = False
        self._stopped = False
        self._connect_state: DeviceState | None = None
        self._callbacks: list[StateCallback] = []
        self._connect_callbacks: list[Callable[[], None]] = []
        self._waiters: list[tuple[NotificationMatcher, asyncio.Future[Notification]]] = []
        self._collectors: list[list[Notification]] = []
        self._tasks: set[asyncio.Task[None]] = set()
        self.state: DeviceState | None = None

    @property
    def address(self) -> str:
        return self._ble_device.address

    @property
    def name(self) -> str:
        return self._ble_device.name or self._ble_device.address

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        """Use the freshest BLEDevice, which may route through a different proxy."""
        self._ble_device = ble_device

    def register_callback(self, callback: StateCallback) -> Callable[[], None]:
        """Call `callback` with each parsed `EA 81` state block."""
        self._callbacks.append(callback)

        def unregister() -> None:
            self._callbacks.remove(callback)

        return unregister

    def register_connect_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Call `callback` when a new link is up, before its state query.

        The reply to that query describes the string after every earlier command.
        """
        self._connect_callbacks.append(callback)

        def unregister() -> None:
            self._connect_callbacks.remove(callback)

        return unregister

    # Public operations

    async def write(self, *payloads: bytes, cmd: int = protocol.CMD_CONTROL) -> None:
        """Send control payloads in order as one serialised batch."""
        await self.write_built(lambda: list(payloads), cmd=cmd)

    async def write_built(
        self, build: Callable[[], list[bytes]], *, cmd: int = protocol.CMD_CONTROL
    ) -> None:
        """Send the payloads `build` returns once the link is up.

        `build` runs after a fresh connection's state reply has reached the
        callbacks, so it sees the string's current state.
        """
        await self._run(self._write_locked, build, cmd)

    async def refresh_state(self) -> DeviceState:
        """Return the state block, reusing the one a fresh connection just fetched."""
        return await self._run(self._refresh_locked)

    async def upload_pattern(
        self,
        frames: Sequence[Sequence[Colour]],
        *,
        animation: int,
        speed: int,
    ) -> None:
        """Upload a painted pattern, waiting for the ack to each of the first two writes."""
        begin, data, commit = protocol.pattern_upload(frames, animation=animation, speed=speed)
        await self._run(self._upload_locked, begin, data, commit)

    async def send_raw(
        self, payload: bytes, *, cmd: int = protocol.CMD_CONTROL, listen: float = 1.0
    ) -> list[Notification]:
        """Write one payload and return every notify received for `listen` seconds."""
        return await self._run(self._raw_locked, payload, cmd, listen)

    async def disconnect(self) -> None:
        """Drop the link after the running operation; the next call reconnects."""
        async with self._operation_lock:
            self._cancel_disconnect_timer()
            await self._execute_disconnect()

    async def stop(self) -> None:
        """Disconnect for good. A running operation fails at once with StoppedError."""
        self._stopped = True
        self._cancel_disconnect_timer()
        for _match, future in self._waiters:
            if not future.done():
                future.set_exception(StoppedError(f"{self.name}: stopped"))
        await self._execute_disconnect()
        for task in list(self._tasks):
            task.cancel()

    def diagnostics(self) -> dict[str, Any]:
        return {
            "connected": self.is_connected,
            "write_limit": self._write_limit() if self.is_connected else None,
            "state": None if self.state is None else _state_dict(self.state),
        }

    # Locked bodies, run with the connection up

    async def _run(self, body: Callable[..., Coroutine[Any, Any, Any]], *args: Any) -> Any:
        async with self._operation_lock:
            try:
                await self._connect_or_fail()
                return await self._run_with_retry(body, *args)
            finally:
                self._connect_state = None

    @retry_bluetooth_connection_error(WRITE_ATTEMPTS)  # type: ignore[misc]
    async def _run_with_retry(
        self, body: Callable[..., Coroutine[Any, Any, Any]], *args: Any
    ) -> Any:
        await self._connect_or_fail()
        try:
            result = await body(*args)
        except BLEAK_RETRY_EXCEPTIONS:
            await self._execute_disconnect()
            raise
        self._reset_disconnect_timer()
        return result

    async def _write_locked(self, build: Callable[[], list[bytes]], cmd: int) -> None:
        for payload in build():
            await self._send_frame(cmd, payload)

    async def _refresh_locked(self) -> DeviceState:
        if self._connect_state is not None:
            return self._connect_state
        reply = await self._request_locked(protocol.state_query(), _is_state)
        state = protocol.parse_state(reply.payload)  # type: ignore[arg-type]
        return state  # type: ignore[return-value]

    async def _request_locked(self, payload: bytes, match: NotificationMatcher) -> Notification:
        future = self._expect(match)
        try:
            await self._send_frame(protocol.CMD_CONTROL, payload)
            return await self._wait(future)
        finally:
            self._forget(future)

    async def _upload_locked(self, begin: bytes, data: bytes, commit: bytes) -> None:
        for payload, tag in ((begin, protocol.UPLOAD_BEGIN), (data, protocol.UPLOAD_DATA)):
            ack = await self._request_locked(payload, _payload_starts(tag))
            # A good ack is all zero after the tag. A non-zero status byte means the step failed.
            status = ack.payload[2:3]  # type: ignore[index]
            if status != b"\x00":
                raise UploadRejectedError(
                    f"{self.name}: upload step {tag.hex()} answered {ack.payload.hex()}"
                )  # type: ignore[union-attr]
        await self._send_frame(protocol.CMD_CONTROL, commit)

    async def _raw_locked(self, payload: bytes, cmd: int, listen: float) -> list[Notification]:
        received: list[Notification] = []
        self._collectors.append(received)
        try:
            await self._send_frame(cmd, payload)
            await asyncio.sleep(listen)
        finally:
            self._collectors.remove(received)
        return received

    # Transport

    def _write_limit(self) -> int | None:
        """The largest write the link accepts, or None while the stack does not know it."""
        assert self._client is not None  # nosec
        characteristic = self._client.services.get_characteristic(protocol.WRITE_UUID)
        if characteristic is None:
            return None
        limit = characteristic.max_write_without_response_size
        return limit if limit > UNKNOWN_WRITE_LIMIT else None

    async def _send_frame(self, cmd: int, payload: bytes) -> None:
        if self._stopped:
            raise StoppedError(f"{self.name}: stopped")
        client = self._client
        if client is None or not client.is_connected:
            raise BleakError(f"{self.name}: not connected")
        data = protocol.frame(self._sequence.next(), cmd, payload)
        limit = self._write_limit()
        if limit is not None and len(data) > limit:
            raise FrameTooLongError(f"{len(data)}-byte frame exceeds the {limit}-byte write limit")
        _LOGGER.debug("%s: write %s", self.name, data.hex())
        await client.write_gatt_char(protocol.WRITE_UUID, data, response=False)

    def _expect(self, match: NotificationMatcher) -> asyncio.Future[Notification]:
        future: asyncio.Future[Notification] = asyncio.get_running_loop().create_future()
        self._waiters.append((match, future))
        return future

    def _forget(self, future: asyncio.Future[Notification]) -> None:
        self._waiters = [(m, f) for m, f in self._waiters if f is not future]

    async def _wait(
        self, future: asyncio.Future[Notification], within: float | None = None
    ) -> Notification:
        seconds = self._reply_timeout if within is None else within
        try:
            async with asyncio.timeout(seconds):
                return await future
        except TimeoutError as err:
            raise NoReplyError(f"{self.name}: no reply within {seconds}s") from err

    def _on_notify(self, _sender: Any, data: bytearray) -> None:
        notification = protocol.parse_notification(bytes(data))
        if notification is None:
            _LOGGER.debug("%s: ignored notify %s", self.name, bytes(data).hex())
            return
        _LOGGER.debug("%s: notify %s", self.name, notification.raw.hex())
        for collector in self._collectors:
            collector.append(notification)
        for match, future in self._waiters:
            if not future.done() and match(notification):
                future.set_result(notification)
        payload = notification.payload
        if isinstance(payload, bytes) and (state := protocol.parse_state(payload)):
            self.state = state
            for callback in list(self._callbacks):
                callback(state)

    # Connection

    async def _connect_or_fail(self) -> None:
        """Connect if needed; any failure surfaces as ConnectError so the retry does not repeat it."""
        if self._stopped:
            raise StoppedError(f"{self.name}: stopped")
        try:
            await self._ensure_connected()
        except IotbtError:
            raise
        except BLEAK_RETRY_EXCEPTIONS as err:
            raise ConnectError(f"{self.name}: {err}") from err

    async def _ensure_connected(self) -> None:
        if self.is_connected:
            return
        async with self._connect_lock:
            if self.is_connected:
                return
            client = await self._connect()
            self._client = client
            self._expected_disconnect = False
            self._connect_state = None
            self._sequence.reset()
            for callback in list(self._connect_callbacks):
                callback()
            future = self._expect(_is_state)
            try:
                await client.start_notify(protocol.NOTIFY_UUID, self._on_notify)
                # The app sets the clock and asks for state on every connect.
                if self._set_clock:
                    await self._send_frame(protocol.CMD_CONTROL, protocol.clock(self._now()))
                await self._send_frame(protocol.CMD_CONTROL, protocol.state_query())
                # The reply describes the string before the coming command, so it must land first.
                reply = await self._wait(future, self._connect_state_timeout)
                self._connect_state = protocol.parse_state(reply.payload)  # type: ignore[arg-type]
            except NoReplyError:
                _LOGGER.debug("%s: no state reply on connect", self.name)
            except Exception:
                self._client = None
                self._expected_disconnect = True
                await client.disconnect()
                raise
            finally:
                self._forget(future)
            self._reset_disconnect_timer()

    async def _connect(self) -> BleakClientWithServiceCache:
        for attempt in range(2):
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self.name,
                self._on_disconnect,
                max_attempts=CONNECT_ATTEMPTS,
                use_services_cache=True,
                ble_device_callback=lambda: self._ble_device,
            )
            services = client.services
            if services.get_characteristic(protocol.WRITE_UUID) and services.get_characteristic(
                protocol.NOTIFY_UUID
            ):
                return client
            if attempt == 0:
                await client.clear_cache()
            await client.disconnect()
        raise CharacteristicMissingError(f"{self.name}: ff01/ff02 characteristics not found")

    def _on_disconnect(self, client: BleakClientWithServiceCache) -> None:
        if client is not self._client:
            return
        if not self._expected_disconnect:
            _LOGGER.debug("%s: disconnected unexpectedly", self.name)
        self._client = None
        self._cancel_disconnect_timer()
        for _match, future in self._waiters:
            if not future.done():
                future.set_exception(BleakError("disconnected while waiting for a reply"))

    def _reset_disconnect_timer(self) -> None:
        self._cancel_disconnect_timer()
        loop = asyncio.get_running_loop()
        self._disconnect_timer = loop.call_later(self._disconnect_delay, self._on_idle)

    def _cancel_disconnect_timer(self) -> None:
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    def _on_idle(self) -> None:
        self._disconnect_timer = None
        task = asyncio.get_running_loop().create_task(self._disconnect_when_idle())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _disconnect_when_idle(self) -> None:
        async with self._operation_lock:
            if self._disconnect_timer is None:
                await self._execute_disconnect()

    async def _execute_disconnect(self) -> None:
        async with self._connect_lock:
            client, self._client = self._client, None
            self._expected_disconnect = True
            self._connect_state = None
            if client is None or not client.is_connected:
                return
            try:
                await client.stop_notify(protocol.NOTIFY_UUID)
            except BleakError:
                _LOGGER.debug("%s: stop_notify failed", self.name, exc_info=True)
            await client.disconnect()


def _state_dict(state: DeviceState) -> dict[str, Any]:
    return {
        "product_id": state.product_id,
        "is_on": state.is_on,
        "mode": state.mode,
        "fx": state.fx,
        "speed": state.speed,
        "colour": {
            "hue": state.colour.hue,
            "saturation": state.colour.saturation,
            "value": state.colour.value,
            "warm": state.colour.warm,
        },
    }

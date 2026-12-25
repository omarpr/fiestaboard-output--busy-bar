"""The bar's scroll wheel and Start button, from its live feed (``GET /api/status/ws``).

A WebSocket carrying protobuf messages about everything on the bar. Only
wheel steps and Start are read here. The upgrade request goes through core's device client, so
its host fence applies; ``requests`` then leaves the open connection to us.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
from collections.abc import Callable, Iterator
from typing import Any

import requests

logger = logging.getLogger(__name__)

#: The bar pings every 10 s; silence for longer means the connection is gone.
SILENCE_S = 25.0
#: Bytes in one message. The bar's own stay far below; anything larger is not the bar.
MAX_MESSAGE = 64 * 1024
RETRY_FIRST_S, RETRY_MAX_S = 2.0, 60.0

_CONTINUATION, _TEXT, _BINARY, _CLOSE, _PING, _PONG = 0, 1, 2, 8, 9, 10
#: StateUpdates.updates, StateUpdate.input, then InputEvent.encoder_event with
#: its .delta, or InputEvent.button_event with its .button and .action.
_UPDATES, _INPUT = 2, 11
_ENCODER, _DELTA = 3, 1
_BUTTON, _KEY, _ACTION = 1, 1, 2
_START = 2


def _varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        value |= (byte & 0x7F) << shift
        if shift > 63:
            raise ValueError("a number in the feed is too long")
        at, shift = at + 1, shift + 7
        if byte < 0x80:
            return value, at


def _fields(data: bytes, wanted: int) -> Iterator[Any]:
    """The values of protobuf field *wanted* in *data*, skipping the others."""
    at = 0
    while at < len(data):
        key, at = _varint(data, at)
        kind = key & 7
        if kind == 0:
            value, at = _varint(data, at)
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            value, at = data[at : at + size], at + size
        elif kind == 2:
            size, at = _varint(data, at)
            value, at = data[at : at + size], at + size
        else:
            raise ValueError(f"unknown protobuf wire type {kind}")
        if key >> 3 == wanted:
            yield value


def steps(message: bytes) -> int:
    """How far the wheel turned in one feed message: +1 a step up, -1 down."""
    deltas = [d for event in _inputs(message) for encoder in _fields(event, _ENCODER) for d in _fields(encoder, _DELTA)]
    return sum((delta >> 1) ^ -(delta & 1) for delta in deltas)  # zigzag


def starts(message: bytes) -> int:
    """How often Start went down in one feed message."""
    buttons = [button for event in _inputs(message) for button in _fields(event, _BUTTON)]
    # Going down is action 0, which protobuf leaves out; coming up is 1.
    return sum(_START in _fields(button, _KEY) and not any(_fields(button, _ACTION)) for button in buttons)


def _inputs(message: bytes) -> Iterator[bytes]:
    for update in _fields(message, _UPDATES):
        yield from _fields(update, _INPUT)


class Wheel:
    """Calls *on_turn* with every turn of the wheel and *on_start* with every
    press of Start, on a thread of its own."""

    def __init__(
        self,
        connect: Callable[[dict[str, str]], requests.Response],
        on_turn: Callable[[int], None],
        on_start: Callable[[], None],
    ) -> None:
        self._connect = connect
        self._on_turn = on_turn
        self._on_start = on_start
        self._stopped = threading.Event()
        self._socket: Any = None
        self._thread = threading.Thread(target=self._run, name="busy-bar-wheel", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop listening. Does not wait: the caller may hold a lock a turn needs."""
        self._stopped.set()
        connection = self._socket
        if connection is not None:
            try:
                connection.shutdown(2)
            except OSError:
                pass

    def _run(self) -> None:
        wait = RETRY_FIRST_S
        while not self._stopped.is_set():
            try:
                for message in self._listen():
                    wait = RETRY_FIRST_S
                    if turned := steps(message):
                        self._on_turn(turned)
                    for _ in range(starts(message)):
                        self._on_start()
            except (OSError, ValueError, IndexError, AttributeError) as exc:  # requests' errors are OSErrors
                if not self._stopped.is_set():
                    logger.info("BUSY Bar: not hearing the scroll wheel, trying again in %.0f s: %s", wait, exc)
            self._stopped.wait(wait)
            wait = min(wait * 2, RETRY_MAX_S)

    def _listen(self) -> Iterator[bytes]:
        """Each message, empty if it is not news, until the connection ends."""
        key = base64.b64encode(os.urandom(16)).decode()
        upgrade = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13"}
        response = self._connect({**upgrade, "Sec-WebSocket-Key": key})
        try:
            stream = response.raw._original_response.fp
            connection = self._socket = response.raw._connection.sock
            connection.settimeout(SILENCE_S)
            _write(connection, _TEXT, b'{"enable":true}')
            while not self._stopped.is_set():
                kind, payload = _read(stream)
                if kind == _PING:
                    _write(connection, _PONG, payload)
                elif kind == _CLOSE:
                    raise ConnectionError("the bar closed its feed")
                yield payload if kind == _BINARY else b""
        finally:
            self._socket = None
            response.close()


def _read(stream: Any) -> tuple[int, bytes]:
    """One WebSocket message as (kind, payload)."""
    kind, payload = None, b""
    while True:
        first, size = _exactly(stream, 2)
        size &= 0x7F
        if size > 125:
            size = int.from_bytes(_exactly(stream, 2 if size == 126 else 8), "big")
        if len(payload) + size > MAX_MESSAGE:
            raise ConnectionError(f"a message of {len(payload) + size} bytes is too large to be the bar's")
        part = _exactly(stream, size)
        opcode = first & 0x0F
        if opcode >= _CLOSE:  # may arrive between the parts of a message
            return opcode, part
        kind = kind if opcode == _CONTINUATION and kind is not None else opcode
        payload += part
        if first & 0x80:
            return kind, payload


def _exactly(stream: Any, size: int) -> bytes:
    data = stream.read(size) if size else b""
    if len(data) != size:
        raise ConnectionError("the connection ended")
    return data


def _write(connection: Any, opcode: int, payload: bytes) -> None:
    mask = os.urandom(4)
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    connection.sendall(bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + masked)

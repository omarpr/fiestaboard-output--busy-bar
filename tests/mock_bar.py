"""A stand-in BUSY Bar on loopback, following the firmware's own rules.

Modelled on busy-app/busybar-firmware (canvas.c, api_display.c, xpm.c,
api_root.c), not on what this plugin happens to send:

- drawn elements persist by ``id``; a draw updates the ids it names and leaves
  the rest; one whose ``display_until`` has passed is deleted;
- the idle home screen has priority 9, an open app 10, a busy session 101. A
  lower draw is refused with 409, and starting something higher deletes the
  drawing for good;
- an ``xpmbitmap`` holds at most 32 colours and must fit the 72 x 16 screen;
- over Wi-Fi, access is ``disabled``, ``enabled`` or needs a ``key``.
  ``/api/version`` and ``/api/access`` always answer.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

WIDTH, HEIGHT = 72, 16
HOME, APP, SESSION = 9, 10, 101
#: What the bar shows when nothing is drawn: a colour no test page uses.
HOME_PIXEL = b"\x01\x02\x03"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class BadRequest(Exception):
    pass


def decode_xpm(text: str) -> tuple[int, int, list[bytes]]:
    """XPM2 *text* as (width, height, one RGB triple per pixel), strictly."""
    lines = text.split("\n")
    if lines[0] != "! XPM2":
        raise BadRequest("data must have valid XPM header")
    width, height, colors, cpp = (int(v) for v in lines[1].split())
    if colors > 32 or cpp > 4:
        raise BadRequest("data must have <= 32 colors and <= 4 chars per pixel")
    if width > WIDTH or height > HEIGHT:
        raise BadRequest("data must be no larger than the display")
    table = {}
    for line in lines[2 : 2 + colors]:
        visual, value = line[cpp:].split()
        if visual != "c" or not value.startswith("#") or len(value) != 7:
            raise BadRequest("data must have valid XPM color table")
        table[line[:cpp]] = bytes.fromhex(value[1:])
    pixels = []
    for row in lines[2 + colors : 2 + colors + height]:
        if len(row) != width * cpp:
            raise BadRequest("data must have valid XPM pixel data")
        pixels += [table[row[i : i + cpp]] for i in range(0, len(row), cpp)]
    if len(pixels) != width * height:
        raise BadRequest("data must have valid XPM pixel data")
    return width, height, pixels


def decode_anim(data: bytes) -> tuple[int, int, list[list[bytes]]]:
    """An ``.anim`` file as (width, height, RGB triples per frame), like
    anim_file_load.c; whole uncompressed BGR frames only."""
    magic, flags, width, height, colour, _, longest, fps, _, sections, frames, n_sections, n_frames = struct.unpack_from(
        "<8s BBBB HHBB II II", data
    )
    assert (magic, flags, colour, n_sections) == (b"bicycle1", 0, 0, 1) and fps > 0
    start, end, at = struct.unpack_from("<III", data, 34)
    assert data[46 : 34 + sections] == b"default\0" and (start, end, at) == (0, n_frames - 1, 34 + sections)
    assert len(data) == at + frames
    out = []
    for _ in range(n_frames):
        encoding, mask, length = struct.unpack_from("<BHH", data, at)
        assert (encoding, mask, length) == (0x10, 0, width * height * 3) and length <= longest
        bgr = data[at + 5 : at + 5 + length]
        out.append([bgr[i : i + 3][::-1] for i in range(0, length, 3)])
        at += 5 + length
    return width, height, out


class MockBar:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.access, self.password = "enabled", ""
        self.api_semver = "29.1.0"
        self.mode = "ok"  # or "http_500", "garbage"
        self.on_draw: Callable[[int], None] | None = None
        self.system_priority = HOME
        self.app: str | None = None
        self.priority = 0
        self.elements: dict[str, dict[str, Any]] = {}
        self.booted = time.monotonic() - 86_400
        self.files: dict[str, bytes] = {}
        self.feed_works = True
        self.time = "2026-12-25T15:04:05-05:00"
        self.feeds: list[Any] = []  # open connections
        self.feed_heard: list[tuple[int, bytes]] = []
        self.uploads_fail = False
        self.tick = 0  # which frame animations are at
        self._lock = threading.Lock()
        bar = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _feed(self) -> None:
                accept = hashlib.sha1((self.headers["Sec-WebSocket-Key"] + _WS_GUID).encode()).digest()
                head = f"Sec-WebSocket-Accept: {base64.b64encode(accept).decode()}\r\n\r\n"
                self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n")
                self.wfile.write(head.encode())
                self.connection.settimeout(5)
                try:
                    while True:
                        first, size = self.rfile.read(2)
                        assert size & 0x80, "a client must mask what it sends"
                        mask, data = self.rfile.read(4), self.rfile.read(size & 0x7F)
                        bar.feed_heard.append((first & 0x0F, bytes(b ^ mask[i % 4] for i, b in enumerate(data))))
                        if data and bar.feed_heard[-1] == (1, b'{"enable":true}'):
                            bar.feeds.append(self.connection)
                except (OSError, ValueError):
                    if self.connection in bar.feeds:
                        bar.feeds.remove(self.connection)
                self.close_connection = True

            def _serve(self) -> None:
                if self.path == "/api/status/ws" and bar.feed_works:
                    return self._feed()
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                is_file = self.path.startswith("/api/assets/upload")
                body = raw if is_file else json.loads(raw) if raw else None
                status, answer = bar._answer(self.command, self.path, body, dict(self.headers))
                payload = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_DELETE = _serve  # noqa: N815 - http.server API

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)

    def start(self) -> MockBar:
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def host(self) -> str:
        return "{}:{}".format(*self.server.server_address[:2])

    # --- what happens to a real bar ---------------------------------------------------

    def _raise_system(self, priority: int) -> None:
        self.system_priority = priority
        if self.priority < priority:
            self.press_button()

    def start_session(self) -> None:
        self._raise_system(SESSION)

    def open_app(self) -> None:
        self._raise_system(APP)

    def open_drawing_app(self) -> None:
        """An app from the bar's catalog: it draws through the same API, at the default 50."""
        self.system_priority = APP
        image = decode_xpm("! XPM2\n1 1 1 1\na c #FFFFFF\na")
        self.app, self.priority = "com.example.weather", 50
        self.elements = {"icon": {"type": "xpmbitmap", "x": 0, "y": 0, "z": 0, "image": image}}

    def turn_wheel(self, step: int) -> None:
        """One step, as the bar reports it: up is +1, down is -1."""
        delta = {1: 2, -1: 1}[step]
        self.say(2, b"\x09" + bytes(8) + bytes([0x12, 6, 0x5A, 4, 0x1A, 2, 0x08, delta]))

    def press(self, key: int, *, up: bool = False) -> None:
        """A button going down, or coming *up*, as the bar reports it. Start is 2."""
        button = bytes([0x08, key]) + (b"\x10\x01" if up else b"")
        event = bytes([0x0A, len(button)]) + button
        update = bytes([0x5A, len(event)]) + event
        self.say(2, b"\x09" + bytes(8) + bytes([0x12, len(update)]) + update)

    def say(self, opcode: int, data: bytes) -> None:
        size = bytes([len(data)]) if len(data) < 126 else b"\x7e" + len(data).to_bytes(2, "big")
        for feed in list(self.feeds):
            feed.sendall(bytes([0x80 | opcode]) + size + data)

    def go_home(self) -> None:
        self.system_priority = HOME

    def press_button(self) -> None:
        self.elements, self.app, self.priority = {}, None, 0

    def reboot(self) -> None:
        self.press_button()
        self.booted = time.monotonic()

    # --- what a test looks at ---------------------------------------------------------

    def draws(self) -> list[dict[str, Any]]:
        return [body for method, path, body in self.requests if (method, path) == ("POST", "/api/display/draw")]

    def paths(self) -> list[str]:
        return [path for _, path, _ in self.requests]

    def screen(self) -> bytes:
        """The 72 x 16 RGB888 picture the front screen shows."""
        if not self.elements:
            return HOME_PIXEL * (WIDTH * HEIGHT)
        out = [b"\0\0\0"] * (WIDTH * HEIGHT)
        for element in sorted(self.elements.values(), key=lambda e: e["z"]):
            if element["type"] == "animation":
                width, height, frames = decode_anim(self.files[element["path"]])
                pixels = frames[self.tick % len(frames)]
            else:
                width, height, pixels = element["image"]
            for i, pixel in enumerate(pixels):
                x, y = element["x"] + i % width, element["y"] + i // width
                if x < WIDTH and y < HEIGHT:
                    out[y * WIDTH + x] = pixel
        return b"".join(out)

    # --- the HTTP API -----------------------------------------------------------------

    def _answer(self, method: str, target: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        url = urlsplit(target)
        with self._lock:
            self.requests.append((method, url.path, body))
            self.headers.append(headers)
        if self.mode == "http_500":
            return 500, {"error": "Internal error"}
        if self.mode == "garbage":
            return 200, b"<html>a router</html>"
        if url.path == "/api/version":
            return 200, {"api_semver": self.api_semver}
        if url.path == "/api/access":
            return 200, {"mode": self.access, "key_valid": bool(self.password)}
        if self.access == "disabled" or (self.access == "key" and headers.get("X-API-Token") != self.password):
            return 403, {"error": "Forbidden"}
        if (method, url.path) == ("POST", "/api/display/draw"):
            try:
                answer = self._draw(body)
            except BadRequest as exc:
                return 400, {"error": str(exc)}
            if self.on_draw:
                self.on_draw(len(self.draws()))
            return answer
        if (method, url.path) == ("DELETE", "/api/display/draw"):
            if self.system_priority > 100:
                return 409, {"error": "not cleared due to low priority"}
            if self.elements and parse_qs(url.query).get("application_name") != [self.app]:
                return 400, {"error": "not displaying anything"}
            self.press_button()
            return 200, {"result": "OK"}
        query = parse_qs(url.query)
        folder = "/ext/user_assets/fiestaboard"
        if (method, url.path) == ("POST", "/api/assets/upload"):
            if self.uploads_fail:
                return 508, {"error": "Failed to open file for writing"}
            assert query["application_name"] == ["fiestaboard"]
            self.files[query["file"][0]] = body
            return 200, {"result": "OK"}
        if (method, url.path) == ("GET", "/api/storage/list") and query["path"] == [folder]:
            if not self.files:
                return 400, {"error": "Bad Request"}
            return 200, {"list": [{"type": "file", "name": n, "size": len(d)} for n, d in self.files.items()]}
        if (method, url.path) == ("DELETE", "/api/storage/remove"):
            del self.files[query["path"][0].removeprefix(folder + "/")]
            return 200, {"result": "OK"}
        if url.path == "/api/screen" and parse_qs(url.query).get("display") == ["0"]:
            rgb = self.screen()
            bgr = b"".join(rgb[i : i + 3][::-1] for i in range(0, len(rgb), 3))
            return 200, base64.b64encode(bgr)
        if url.path == "/api/time" and self.time:
            return 200, {"timestamp": self.time}
        if url.path == "/api/busy/snapshot":
            kind = "INFINITE" if self.system_priority == SESSION else "NOT_STARTED"
            return 200, {"snapshot": {"type": kind}, "snapshot_timestamp_ms": 1}
        if url.path == "/api/status/firmware":
            return 200, {"version": "1.6.2"}
        if url.path == "/api/status/system":
            up = int(time.monotonic() - self.booted)
            uptime = f"{up // 86400:02}d {up // 3600 % 24:02}h {up // 60 % 60:02}m {up % 60:02}s"
            return 200, {"uptime": uptime}
        return 404, {"error": "Not found"}

    def _draw(self, body: dict[str, Any]) -> tuple[int, Any]:
        app, priority = body["application_name"], body.get("priority", 50)
        if not 1 <= priority <= 100 or not body["elements"]:
            raise BadRequest("bad request")
        parsed = []
        for element in body["elements"]:
            if element["type"] not in ("xpmbitmap", "animation") or element.get("display", "front") != "front":
                raise BadRequest("this mock draws front bitmaps and animations only")
            parsed.append((element, decode_xpm(element["data"]) if element["type"] == "xpmbitmap" else None))
        current = max(self.system_priority, self.priority) if self.elements else self.system_priority
        same = not self.elements or app == self.app
        if priority < current or (not same and priority == current):
            return 409, {"error": "Not drawn due to low priority"}
        if app != self.app:
            self.elements = {}
        self.app, self.priority = app, priority
        for index, (element, image) in enumerate(parsed):
            old = self.elements.get(element["id"])
            if old and old["type"] != element["type"]:
                raise BadRequest("an element cannot change its type")
            if 0 < int(element.get("display_until", 0)) <= time.time():
                self.elements.pop(element["id"], None)
                continue
            self.elements[element["id"]] = {
                "x": element.get("x", 0),
                "y": element.get("y", 0),
                "z": element.get("z_index", index * 10),
                "type": element["type"],
                "path": element.get("path"),
                "image": image,
            }
        if len(self.elements) > 100:
            raise BadRequest("Elements number limit exceeded")
        return 200, {"result": "OK"}

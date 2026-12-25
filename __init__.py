"""BUSY Bar output plugin for FiestaBoard.

Each frame is one ``POST /api/display/draw`` whose bitmaps carry the pixels.
Only an animation (see :mod:`.animation`) is stored on the bar, as a small file. Core owns the policy (send floor, dedupe,
preemption, transitions); this plugin moves pixels and reports back.

What the bar's firmware does, and what the plugin does about it (read from
busy-app/busybar-firmware 1.3.1 to 1.6.2; see README "Checked on a device"):

- **A busy session always wins.** Every draw is refused with 409 until it ends.
  That is reported as throttled, not failed: three failures would open core's
  circuit breaker and keep the page away for five more minutes.
- **Whatever takes the screen deletes our drawing**, and so does a button.
  :meth:`BusyBar.poll_device` compares the screen with what we last sent and
  asks core to send the page again.
- **Priorities.** The idle home screen is 9 and an open app 10, so a page drawn
  at 9 shows on the home screen and gives way to every app.
- **The scroll wheel does nothing while a page shows**, but the bar's live feed
  reports it. With "native_rotation" on, core hands over all pages of a
  collection and :mod:`.wheel` picks the one on screen.
"""

from __future__ import annotations

import base64
import logging
import re
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import requests

from src.plugins import (
    ActionOutcome,
    BoardToken,
    CancelToken,
    CellFrame,
    ConnectionCheck,
    DevicePoll,
    NativePageSelection,
    NativePlaylist,
    OutputHostBlocked,
    OutputHttp,
    OutputPluginBase,
    RequestCancelled,
    ResolvedLedTransition,
    RichCellFrame,
    TimedFrame,
    WriteResult,
    cells_from_codes,
    layout_message,
    led_spec_for_model,
    local_ipv4,
    plan_transition,
    rasterize,
    transition_frames,
)

from . import discovery, live, music
from .animation import IDS as ANIMATION_IDS
from .animation import MAX_ANIMATIONS, Animation, box_of, removal, stacks
from .panel import draw_elements, removals, squeeze, third_row_empty
from .wheel import Wheel

logger = logging.getLogger(__name__)

__all__ = ["BusyBar"]

APP_NAME = "fiestaboard"
ASSETS_DIR = f"/ext/user_assets/{APP_NAME}"
#: Animation files left on the bar before the unused ones are deleted.
MAX_STORED_ANIMATIONS = 16
#: "When the bar is in use", as a draw priority. Apps from the bar's catalog draw
#: through the same API at 50 unless they choose otherwise, and a tie is refused.
PRIORITY = {"share": 9, "top": 60}
#: How long core waits before it asks a bar that refused a draw again.
REFUSED_RETRY_S = 30
#: Not measured on a device yet: a conservative start.
STREAM_MAX_FPS = 5
#: How closely the running digits follow the second, and how often to ask the
#: bar for the time.
DIGITS_STEP_S = 0.1
CLOCK_CHECK_S = 600.0
#: How long a press of Start outweighs a page drawn from older news. Longer
#: than the Spotify plugin and core together take to notice the change.
PRESS_HOLDS_S = 30.0
#: Core's default transition is about three frames at that rate; a second is five.
STREAM_TRANSITION_MS = 1000
SEQUENCE_MAX_FRAMES = 40
#: The API of firmware 1.3.1, the oldest release checked.
MIN_API, MIN_FIRMWARE = (27, 14), "1.3.1"

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_UPTIME = re.compile(r"(\d+)d (\d+)h (\d+)m (\d+)s")


class BarError(OSError):
    """The bar answered, but not with what was asked for."""

    def __init__(self, status: int, detail: str = "") -> None:
        super().__init__(f"HTTP {status}" + (f": {detail}" if detail else ""))
        self.status = status


@dataclass(frozen=True)
class _Page:
    """One page the wheel can turn to, ready to draw."""

    page_id: str
    pixels: bytes
    animations: list[Animation]
    digits: tuple[live.Digits, ...] = ()
    #: The page as FiestaBoard gave it, if it has bars to draw again.
    bars: RichCellFrame | None = None

    @property
    def has_timer(self) -> bool:
        return any(digits.color == live.TIMER for digits in self.digits)


def _uptime_s(text: Any) -> int | None:
    """The bar's ``"00d 00h 04m 13s"`` in seconds."""
    match = _UPTIME.fullmatch(str(text))
    if match is None:
        return None
    days, hours, minutes, seconds = map(int, match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def _layers(frame: Any) -> tuple[Any, ...]:
    """The canvases drawn on *frame*, in page order."""
    return tuple(getattr(frame, "layers", None) or ())


def _colors(pixels: bytes) -> set[bytes]:
    return {pixels[i : i + 3] for i in range(0, len(pixels), 3)}


def _api_version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:2])


class BusyBar(OutputPluginBase):
    """One BUSY Bar on the local network, or on USB."""

    plugin_id = "busy_bar"

    #: Seconds between streamed frames; tests set 0.
    STREAM_STEP_S = 1.0 / STREAM_MAX_FPS
    CONNECT_TIMEOUT_S = 3.0
    #: Above the 1.5 s the bar holds a draw before it refuses it.
    READ_TIMEOUT_S = 6.0

    def __init__(self, board_id: str | None, config: dict[str, Any]) -> None:
        super().__init__(board_id, config)
        self.host = _SCHEME.sub("", str(self.config.get("host") or "").strip()).split("/", 1)[0].lower()
        self._priority = PRIORITY.get(self.config.get("screen_sharing"), PRIORITY["share"])
        #: The frame on the bar as far as we know, and when it landed.
        self._shown: bytes | None = None
        self._landed_at = 0.0
        self._playing: list[Animation] = []
        #: The animation files on the bar; ``None`` = not asked yet.
        self._stored: set[str] | None = None
        #: The element ids of that frame; ``None`` = unknown, so clear others.
        self._shown_ids: set[str] | None = None
        #: How the last write ended, if it did not land.
        self._refused = False
        self._failed_write = False
        #: A busy session took the screen since the last frame landed.
        self._session_seen = False
        #: Core and the wheel's thread both draw; one at a time.
        self._lock = threading.RLock()
        self._pages: list[_Page] = []
        self._selected = 0
        self._wheel: Wheel | None = None
        #: The page on the bar as FiestaBoard drew it, and its running digits.
        self._base: bytes | None = None
        self._texts: tuple[tuple[str, bool], ...] = ()
        self._timer = live.Stopwatch()
        #: The bar's time of day in seconds, and when it said so.
        self._bar_time: tuple[float, float] | None = None
        self._ticking: threading.Event | None = None
        #: Whether the music plays since Start was pressed, and when that was.
        self._pressed: tuple[bool, float] | None = None
        self._asking: threading.Thread | None = None

    def close(self) -> None:
        self._retire_pages()

    def device_key(self) -> str:
        return self.host or super().device_key()

    # --- rendering -----------------------------------------------------------------------

    def _layout(self, frame: Sequence[Sequence[Any]], layers: tuple[Any, ...] | None = None) -> Any:
        tokens = [[c if isinstance(c, BoardToken) else cells_from_codes([[int(c)]])[0][0] for c in row] for row in frame]
        layers = _layers(frame) if layers is None else layers
        extra = {"layers": layers} if layers else {}
        return layout_message(tokens, led_spec_for_model(self.device_model), self.led_layout_options(), **extra)

    @property
    def _font(self) -> str:
        return str((self.device_model or {}).get("font") or "3x5")

    def _centred(self, frame: Sequence[Sequence[Any]], pixels: bytes) -> bool:
        """Two rows of small text sit in the middle; a drawn canvas stays put."""
        return self._font == "3x5" and not _layers(frame) and third_row_empty(pixels)

    def render(self, frame: Sequence[Sequence[Any]], layers: tuple[Any, ...] | None = None) -> bytes:
        """*frame* (0-71 codes or rich cells) as the panel's 72 x 16 RGB888,
        with *layers* in place of its own canvases if given."""
        pixels = self._drawn(frame, layers)
        return live.painted(pixels) if _layers(frame) else pixels

    def _drawn(self, frame: Sequence[Sequence[Any]], layers: tuple[Any, ...] | None = None) -> bytes:
        """:meth:`render` before bars get their colours. They play or rest as
        the last press of Start left them, if the page cannot know yet."""
        pixels = rasterize(self._layout(frame, layers)).pixels
        pixels = squeeze(pixels, self._font, centred=self._centred(frame, pixels))
        return live.marked(pixels, self._pressed[0]) if self._pressed and _layers(frame) else pixels

    def animations(self, frame: Sequence[Sequence[Any]]) -> list[Animation]:
        """The animations of *frame*: its canvases that are stacked on one spot."""
        layers = _layers(frame)
        found = []
        if layers and (bars := live.bouncing(self._drawn(frame))):
            found.append(bars)
        for stack in stacks(layers):
            box = box_of(layers[stack[0]], self._font)
            if box is None:
                continue
            frames = []
            for shown in stack:
                kept = tuple(layer for i, layer in enumerate(layers) if i == shown or i not in stack)
                frames.append(box.crop(self.render(frame, kept)))
            if any(live.SCROLL in _colors(one) for one in frames):
                found += [text] if (text := live.scrolling(frames, box)) else []
            elif len(set(frames)) > 1:
                found.append(Animation(box, tuple(frames)))
        return found[:MAX_ANIMATIONS]

    def _glyphs(self, text: str, font: str) -> list[list[bool]]:
        """*text* as lit pixels, in one of FiestaBoard's own faces."""
        spec = led_spec_for_model(self.device_model, font=font)
        drawn = rasterize(layout_message([[BoardToken("char", value=c) for c in text]], spec))
        pitch, height = (4, 5) if font == "3x5" else (6, 7)
        lit = [any(drawn.pixels[i : i + 3]) for i in range(0, len(drawn.pixels), 3)]
        rows = [lit[y * drawn.width : (y + 1) * drawn.width] for y in range(drawn.height)]
        top = next(y for y, row in enumerate(rows) if any(row))
        return [row[: len(text) * pitch - 1] for row in rows[top : top + height]]

    # --- the device ----------------------------------------------------------------------

    def _request(self, method: str, path: str, *, expect: int = 200, **kwargs: Any) -> requests.Response:
        """One request through core's device client; anything but *expect* raises."""
        if not self.host:
            raise requests.exceptions.InvalidURL("No bar address configured")
        password = str(self.config.get("password") or "")
        response = self.http.request(
            method,
            f"http://{self.host}{path}",
            headers={**kwargs.pop("headers", {}), **({"X-API-Token": password} if password else {})},
            timeout=(self.CONNECT_TIMEOUT_S, self.READ_TIMEOUT_S),
            **kwargs,
        )
        if response.status_code != expect:
            try:
                detail = str(response.json().get("error", ""))
            except (ValueError, AttributeError):
                detail = ""
            raise BarError(response.status_code, detail)
        return response

    def _get(self, path: str) -> dict[str, Any]:
        body = self._request("GET", path, setup=True).json()
        if not isinstance(body, dict):
            raise ValueError("the answer is not a JSON object")
        return body

    def _store(self, animations: list[Animation]) -> list[Animation]:
        """Put *animations* on the bar; the ones it can play. Without its file
        an animation is left out, and the page shows its last frame."""
        playable = []
        for animation in animations:
            try:
                if self._stored is None:
                    self._stored = self._stored_files()
                if animation.name not in self._stored:
                    path = f"/api/assets/upload?application_name={APP_NAME}&file={animation.name}"
                    self._request("POST", path, data=animation.data)
                    self._stored.add(animation.name)
                playable.append(animation)
            except RequestCancelled:
                raise
            except (requests.RequestException, BarError, ValueError) as exc:
                logger.warning("BUSY Bar %s: showing a still picture; storing its animation failed: %s", self.host, exc)
        return playable

    def _stored_files(self) -> set[str]:
        try:
            listed = self._get(f"/api/storage/list?path={ASSETS_DIR}").get("list") or []
        except BarError as exc:
            if exc.status == 400:  # no such folder yet
                return set()
            raise
        return {str(entry.get("name")) for entry in listed}

    def _tidy(self) -> None:
        """Delete the animation files not on screen once there are many."""
        if self._stored is None or len(self._stored) <= MAX_STORED_ANIMATIONS:
            return
        for name in self._stored - {animation.name for animation in self._playing}:
            try:
                self._request("DELETE", f"/api/storage/remove?path={ASSETS_DIR}/{name}")
            except (requests.RequestException, BarError) as exc:
                logger.info("BUSY Bar %s: could not delete %s: %s", self.host, name, exc)
                return
            self._stored.discard(name)

    def _send(self, pixels: bytes, cancel: CancelToken, animations: Sequence[Animation] = ()) -> WriteResult:
        """Draw one 72 x 16 frame, with *animations* playing on top."""
        if cancel.cancelled:
            return WriteResult(True, False, superseded=True)
        try:
            playing = self._store(list(animations))
        except RequestCancelled:
            return WriteResult(True, False, superseded=True)
        elements = draw_elements(pixels)
        elements += [a.element(element_id) for a, element_id in zip(playing, ANIMATION_IDS, strict=False)]
        ids = {element["id"] for element in elements}
        gone = [*removals(elements), *(removal(i) for i in ANIMATION_IDS if i not in ids)]
        payload = {
            "application_name": APP_NAME,
            "priority": self._priority,
            "elements": elements if self._shown_ids == ids else elements + gone,
        }
        self._refused = self._failed_write = False
        try:
            try:
                self._request("POST", "/api/display/draw", json=payload)
            except BarError as exc:
                if exc.status != 409 or self._shown is not None or not self._cleared_leftover():
                    raise
                self._request("POST", "/api/display/draw", json=payload)
        except RequestCancelled:
            self._shown_ids = None
            return WriteResult(True, False, superseded=True)
        except (requests.RequestException, BarError) as exc:
            self._shown_ids = None
            if isinstance(exc, BarError) and exc.status == 409:
                self._refused = True
                logger.info("BUSY Bar %s: in use; trying again in %s s", self.host, REFUSED_RETRY_S)
                return WriteResult(True, False, throttled=True, retry_after_seconds=REFUSED_RETRY_S)
            self._failed_write = True
            logger.warning("BUSY Bar %s: draw failed: %s", self.host or "(no address)", exc)
            return WriteResult(False, False)
        self._shown, self._shown_ids, self._landed_at = pixels, ids, time.monotonic()
        self._session_seen = False
        self._playing = playing
        self._tidy()
        return WriteResult(True, True)

    def _cleared_leftover(self) -> bool:
        """Remove our own page from before this display's settings changed: it
        may rank higher than we do now. Clears nobody else's."""
        try:
            self._request("DELETE", f"/api/display/draw?application_name={APP_NAME}")
        except BarError:
            return False
        return True

    def _stream(
        self, frames: list[bytes], holds_s: list[float], cancel: CancelToken, animations: Sequence[Animation] = ()
    ) -> WriteResult:
        """Show *frames* in turn, at least one step apart; the last one stays,
        and only then do its *animations* start."""
        result = WriteResult(True, False)
        for index, pixels in enumerate(frames):
            started = time.monotonic()
            last = index == len(frames) - 1
            result = self._send(pixels, cancel, animations if last else ())
            if not result.was_sent or last:
                break
            hold = max(holds_s[index], self.STREAM_STEP_S) - (time.monotonic() - started)
            if hold > 0 and cancel.wait(hold):
                return WriteResult(True, False, superseded=True)
        return result

    # --- the scroll wheel ----------------------------------------------------------------

    def sync_native_playlist(self, playlist: NativePlaylist, *, cancel: CancelToken) -> WriteResult:
        """Take a collection's pages; the wheel turns between them.

        Core calls this again every few seconds. The selected page stays
        selected, and is only drawn again when it changed or was lost.
        """
        with self._lock:
            kept = self._pages[self._selected].page_id if self._pages else None
            self._believe([entry.cells for entry in playlist.entries])
            pages = [self._page(entry.page_id, entry.cells) for entry in playlist.entries]
            same_place = self._selected < len(pages) and pages[self._selected].page_id == kept
            if not same_place:
                self._selected = next((i for i, page in enumerate(pages) if page.page_id == kept), 0)
                if not any(page.page_id == kept for page in pages):
                    self._timer.restart()
            self._pages = pages
            if not pages:
                self._retire_pages()
                return WriteResult(True, False)
            if self._wheel is None and (len(pages) > 1 or pages[0].has_timer or pages[0].bars):
                self._wheel = Wheel(self._open_feed, self._turned, self._start_pressed)
            if self._ticking is None and any(page.digits for page in pages):
                self._ticking = threading.Event()
                threading.Thread(target=self._run_digits, args=(self._ticking,), name="busy-bar-digits", daemon=True).start()
            return self._show_selected(cancel)

    def _page(self, page_id: str, cells: RichCellFrame) -> _Page:
        pixels = self.render(cells)
        digits = live.find_digits(pixels) if _layers(cells) else ()
        bars = cells if _layers(cells) and live.playing(self._drawn(cells)) is not None else None
        return _Page(page_id, pixels, self.animations(cells), digits, bars)

    def _believe(self, frames: Sequence[RichCellFrame]) -> None:
        """Forget the last press of Start once a page says the same, or it is old."""
        if self._pressed is None:
            return
        (plays, since), self._pressed = self._pressed, None
        agreed = any(live.playing(self._drawn(cells)) is plays for cells in frames if _layers(cells))
        if not agreed and time.monotonic() - since < PRESS_HOLDS_S:
            self._pressed = plays, since

    def _show_selected(self, cancel: CancelToken) -> WriteResult:
        page = self._pages[self._selected]
        on_screen = self._shown_ids is not None and self._base == page.pixels
        if on_screen and self._playing == page.animations:
            return WriteResult(True, False)
        return self._draw(page, self._digits_now(page), cancel)

    def _draw(self, page: _Page, texts: tuple[tuple[str, bool], ...], cancel: CancelToken) -> WriteResult:
        """Draw *page* with *texts* as its running digits."""
        pixels = page.pixels
        for digits, (text, dim) in zip(page.digits, texts, strict=True):
            if text:
                pixels = digits.draw(pixels, text, self._glyphs, dim=dim)
        result = self._send(pixels, cancel, page.animations)
        self._base, self._texts = page.pixels, texts
        return result

    def _digits_now(self, page: _Page) -> tuple[tuple[str, bool], ...]:
        """What each of the page's digits says now, and whether it is dimmed."""
        return tuple(
            (live.timer_text(self._timer.seconds), self._timer.paused)
            if digits.color == live.TIMER
            else (self._clock(half=digits.color == live.CLOCK_AMPM), False)
            for digits in page.digits
        )

    def _clock(self, *, half: bool) -> str:
        """The bar's own time, with AM or PM if *half*; empty, which leaves the
        page's sample, if it won't say."""
        now = time.monotonic()
        if self._bar_time is None or now - self._bar_time[1] > CLOCK_CHECK_S:
            try:
                told = datetime.fromisoformat(str(self._get("/api/time").get("timestamp")))
                self._bar_time = told.hour * 3600 + told.minute * 60 + told.second, now
            except (requests.RequestException, BarError, ValueError):
                self._bar_time = (self._bar_time[0] + now - self._bar_time[1], now) if self._bar_time else None
        if self._bar_time is None:
            return ""
        seconds = self._bar_time[0] + now - self._bar_time[1]
        return live.clock_text(seconds) + (f" {live.half_of_day(seconds)}" if half else "")

    def _run_digits(self, stopped: threading.Event) -> None:
        while not stopped.wait(DIGITS_STEP_S):
            with self._lock:
                if not stopped.is_set():
                    self._tick()

    def _tick(self) -> None:
        """Draw the next second, if the page is still on the bar."""
        page = self._pages[self._selected]
        if not page.digits or self._shown_ids is None or self._session_seen:
            return
        texts = self._digits_now(page)
        if texts != self._texts and self._page_showing():
            self._draw(page, texts, CancelToken())
        self._texts = texts  # not showing: look again in a second, not at once

    def _page_showing(self) -> bool:
        try:
            return self._still_showing(self._screen())
        except (requests.RequestException, BarError, ValueError):
            return False

    def _start_pressed(self) -> None:
        """Pause or continue the page's timer, or else its music."""
        with self._lock:
            page = self._pages[self._selected] if self._pages else None
            if page is None or not (page.has_timer or page.bars) or not self._page_showing():
                return
            if page.has_timer:
                self._timer.toggle()
                self._tick()
            elif self._asking is None or not self._asking.is_alive():
                # Spotify may take seconds, and the wheel must not wait for it.
                self._asking = threading.Thread(target=self._toggle_music, name="busy-bar-music", daemon=True)
                self._asking.start()

    def _toggle_music(self) -> None:
        plays = music.toggle()
        if plays is None:
            return
        with self._lock:
            if not self._pages:
                return
            showing = self._page_showing()
            self._pressed = plays, time.monotonic()
            self._pages = [self._page(page.page_id, page.bars) if page.bars else page for page in self._pages]
            if showing:
                self._show_selected(CancelToken())

    def _open_feed(self, headers: dict[str, str]) -> requests.Response:
        return self._request("GET", "/api/status/ws", expect=101, headers=headers, stream=True, setup=True)

    def _turned(self, steps: int) -> None:
        """The wheel moved: down is the next page, as in the bar's own menus."""
        with self._lock:
            if len(self._pages) < 2:
                return
            # On the home screen, in an app or in a session the wheel is not ours.
            if not self._page_showing():
                return
            self._selected = (self._selected - steps) % len(self._pages)
            self._timer.restart()
            self._show_selected(CancelToken())

    def _retire_pages(self) -> None:
        """Stop turning pages: something else is on this board now."""
        self._pages, self._base, self._pressed = [], None, None
        if self._ticking is not None:
            self._ticking.set()
            self._ticking = None
        if self._wheel is not None:
            self._wheel.stop()
            self._wheel = None

    # --- writes --------------------------------------------------------------------------

    def write(self, frame: CellFrame, *, native: Any, cancel: CancelToken) -> WriteResult:
        with self._lock:
            self._retire_pages()
            return self._send(self.render(frame), cancel)

    def write_cells(self, cells: RichCellFrame, *, native: Any, cancel: CancelToken) -> WriteResult:
        with self._lock:
            self._retire_pages()
            return self._send(self.render(cells), cancel, self.animations(cells))

    def write_transition(
        self, before: RichCellFrame, after: RichCellFrame, transition: ResolvedLedTransition, *, cancel: CancelToken
    ) -> WriteResult:
        with self._lock:
            self._retire_pages()
            spec = transition.spec
            if spec == "none":
                return self._send(self.render(after), cancel, self.animations(after))
            if spec.kind != "flip" and spec.duration_ms is None:
                spec = replace(spec, duration_ms=STREAM_TRANSITION_MS)
            planned = plan_transition(self._layout(before), self._layout(after), spec)
            target = planned.to_frame.pixels
            # Every frame sits where the new page will, so it does not jump at the end.
            centred = self._centred(after, target)
            # Frame 0 is the page the bar already shows.
            frames = [f.pixels for f in transition_frames(planned, fps=STREAM_MAX_FPS)][1:]
            if not frames or frames[-1] != target:
                frames.append(target)
            squeezed = [squeeze(p, self._font, centred=centred) for p in frames]
            if _layers(after):
                squeezed = [live.painted(p) for p in squeezed]
            return self._stream(squeezed, [0.0] * len(frames), cancel, self.animations(after))

    def write_sequence(self, frames: list[TimedFrame], *, cancel: CancelToken) -> WriteResult:
        with self._lock:
            self._retire_pages()
            if len(frames) > SEQUENCE_MAX_FRAMES:
                last = len(frames) - 1
                frames = [frames[round(i * last / (SEQUENCE_MAX_FRAMES - 1))] for i in range(SEQUENCE_MAX_FRAMES)]
            animations = self.animations(frames[-1].frame) if frames else ()
            holds = [f.duration_ms / 1000 for f in frames]
            return self._stream([self.render(f.frame) for f in frames], holds, cancel, animations)

    # --- between writes ------------------------------------------------------------------

    def poll_device(self) -> DevicePoll | None:
        """Whether the bar lost our page, and why.

        - A busy session is showing: nothing to do until it ends, then a
          restart, which core always answers with the page.
        - The bar rebooted, or answers again after a failed write: a restart.
        - A button, an app or another client: overwritten, which core restores
          unless the owner turned "Restore automatically" off.

        A refused write needs no report; core is already trying it again.
        While the wheel turns pages, says which one is showing.
        """
        with self._lock:
            news = self._poll()
            if news is None and self._pages:
                here = self._shown_ids is not None and not (self._refused or self._session_seen)
                shown = self._pages[self._selected].page_id if here else None
                return DevicePoll(native_selection=NativePageSelection(shown))
            return news

    def _poll(self) -> DevicePoll | None:
        if self._refused or (self._shown is None and not self._failed_write):
            return None
        try:
            if self._failed_write:
                self._get("/api/status/system")
                return self._lost(restarted=True)
            if self._still_showing(self._screen()):
                return None
            if self._get("/api/busy/snapshot").get("snapshot", {}).get("type") != "NOT_STARTED":
                self._session_seen = True
                return None
            if self._session_seen:
                return self._lost(restarted=True)
            uptime = _uptime_s(self._get("/api/status/system").get("uptime"))
        except (requests.RequestException, BarError, ValueError, AttributeError):
            return None
        rebooted = uptime is not None and uptime < time.monotonic() - self._landed_at
        return self._lost(restarted=rebooted, overwritten=not rebooted)

    def _still_showing(self, screen: bytes) -> bool:
        """Whether *screen* is our page, with each animation at any of its frames
        and the digits at any time."""
        shown = self._shown or b""
        for animation in self._playing:
            if animation.box.crop(screen) not in animation.frames:
                return False
            screen, shown = animation.box.blank(screen), animation.box.blank(shown)
        for digits in self._pages[self._selected].digits if self._pages else ():
            screen, shown = digits.reach.blank(screen), digits.reach.blank(shown)
        return screen == shown

    def _screen(self) -> bytes:
        """The front screen as RGB888 (the bar sends base64 BGR888)."""
        bgr = bytearray(base64.b64decode(self._request("GET", "/api/screen?display=0", setup=True).content))
        bgr[0::3], bgr[2::3] = bgr[2::3], bgr[0::3]
        return bytes(bgr)

    def _lost(self, **news: bool) -> DevicePoll:
        """Report the page gone, once, and forget what the bar showed."""
        self._shown = self._shown_ids = None
        self._failed_write = self._session_seen = False
        return DevicePoll(**news)

    # --- settings screen -----------------------------------------------------------------

    @classmethod
    def discover(cls, timeout: float, hint: str | None = None) -> list[dict]:
        searched = discovery.networks(subnet=None, hint=hint, local_ip=local_ipv4())
        return discovery.sweep(OutputHttp(), discovery.targets(searched), total_s=min(timeout, discovery.TOTAL_S))

    def action_find_bar(self, inputs: dict[str, Any]) -> ActionOutcome:
        try:
            searched = discovery.networks(
                subnet=inputs.get("subnet"), hint=inputs.get("hint_host"), local_ip=local_ipv4()
            )
        except ValueError as exc:
            return ActionOutcome(status="error", message=f"Cannot search that network: {exc}.")
        found = discovery.sweep(self.http, discovery.targets(searched))
        if found:
            return ActionOutcome(message=f"Found {len(found)} BUSY Bar(s).", devices=tuple(found))
        where = ", ".join(map(str, searched)) or "USB"
        return ActionOutcome(
            status="warning",
            message=f"No BUSY Bar found on {where}.",
            guidance=(
                *discovery.fence_guidance(),
                "Check that the bar is on and on the same Wi-Fi network as FiestaBoard.",
                "Or type its address. On the bar: Settings, Wi-Fi, your network, View IP Address.",
            ),
            devices=(),
        )

    def check_connection(self) -> ConnectionCheck:
        where = self.host
        if not where:
            return self._problem("unreachable", "No bar address is set.", "Enter the bar's IP address.")
        try:
            version = self._get("/api/version")
            if not discovery.is_bar_version(version):
                raise ValueError("no api_semver")
            if _api_version(version["api_semver"]) < MIN_API:
                return self._problem(
                    "unexpected_status",
                    f"The bar at {where} needs firmware {MIN_FIRMWARE} or later.",
                    "Update the bar, then test again.",
                )
            firmware = self._get("/api/status/firmware").get("version", "unknown")
        except OutputHostBlocked:
            return ConnectionCheck.blocked(where)
        except BarError as exc:
            if exc.status == 403:
                return self._refused_access(where)
            failure = "server_error" if exc.status >= 500 else "unexpected_status"
            return self._problem(failure, f"{where} answered with {exc}.", "Check that this address is a BUSY Bar.")
        # Before RequestException: a body that is not JSON is both.
        except ValueError:
            return self._problem(
                "bad_response", f"{where} answered, but not like a BUSY Bar.", "Check the bar's IP address."
            )
        except requests.exceptions.ReadTimeout:
            return self._problem("timeout", f"{where} did not answer in time.", "Restart the bar and test again.")
        except requests.RequestException:
            return self._problem(
                "unreachable",
                f"Could not connect to {where}.",
                "Check that the bar is on and on the same network as FiestaBoard.",
                "Check its address on the bar: Settings, Wi-Fi, your network, View IP Address.",
            )
        return ConnectionCheck(success=True, message=f"Connected to the BUSY Bar at {where} (firmware {firmware}).")

    def _refused_access(self, where: str) -> ConnectionCheck:
        """A 403 is either access turned off or a wrong password; the bar says which."""
        try:
            disabled = self._get("/api/access").get("mode") == "disabled"
        except (requests.RequestException, BarError, ValueError):
            disabled = False
        if disabled:
            return self._problem(
                "auth",
                f"HTTP API access is turned off on the bar at {where}.",
                "Connect the bar by USB and open http://10.0.4.20 in a browser.",
                "On the Network tab, turn on HTTP API access and set a password. Enter it here.",
            )
        return self._problem(
            "auth",
            f"The bar at {where} did not accept the password.",
            "Enter the HTTP API password set in the bar's web page, on the Network tab.",
        )

    @staticmethod
    def _problem(failure: Any, message: str, *steps: str) -> ConnectionCheck:
        return ConnectionCheck(success=False, message=message, failure=failure, error=message, troubleshooting=steps)

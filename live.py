"""Parts of a page that move by themselves: a timer, a clock, a long title, bars.

A page reaches a plugin as pixels, with nothing to say "this is a timer". So a
page asks with a colour: whatever it draws in exactly one of the colours below
is taken as a sample, and the bar shows the live thing in its place. They look
like plain white and green everywhere else, FiestaBoard's own preview included.
"""

from __future__ import annotations

import colorsys
import math
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from .animation import Animation, Box
from .panel import WIDTH

#: Time since the page was opened; Start pauses it.
TIMER = b"\xff\xff\xfe"
#: The time of day with seconds, 12-hour, by the bar's own clock.
CLOCK = b"\xff\xff\xfd"
#: The same, with AM or PM in small letters after the seconds.
CLOCK_AMPM = b"\xff\xff\xfb"
#: Text on canvases stacked on one spot, each showing the next stretch of it.
SCROLL = b"\xff\xff\xfc"
#: Bars that bounce, each up to the height of the tallest one drawn, and the
#: same bars while the music is paused. Start plays and pauses it.
BARS = b"\x1f\xd7\x60"
RESTING = b"\x1f\xd7\x61"

FONT_BY_HEIGHT = {5: "3x5", 7: "5x7"}
#: "HH:MM:SS": how far the digits can reach, in characters.
LONGEST = 8
#: " PM" in the 3x5 font: two dark columns, then two letters.
AMPM_GAP, AMPM_WIDTH = 2, 7

SCROLL_FPS, SCROLL_HOLD, SCROLL_GAP = 20, 30, 16
BARS_FPS, BARS_FRAMES = 12, 48
#: The first bar is red (bass) and the last violet (treble), as hues.
FIRST_HUE, LAST_HUE = 0.0, 0.75
RESTING_BRIGHTNESS = 0.3

#: A text and its face as lit pixels: width, then rows of booleans.
Glyphs = Callable[[str, str], list[list[bool]]]


def _pixel(pixels: bytes, x: int, y: int, width: int = WIDTH) -> bytes:
    at = (y * width + x) * 3
    return pixels[at : at + 3]


def _find(pixels: bytes, color: bytes) -> Box | None:
    """The smallest box around everything in *color*."""
    spots = [divmod(i // 3, WIDTH) for i in range(0, len(pixels), 3) if pixels[i : i + 3] == color]
    if not spots:
        return None
    ys, xs = [y for y, _ in spots], [x for _, x in spots]
    return Box(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def _behind(pixels: bytes, box: Box) -> list[bytes]:
    """What each row of *box* lies on: the pixel just left of it, or right."""
    x = box.x - 1 if box.x else min(box.x + box.w, WIDTH - 1)
    return [_pixel(pixels, x, box.y + row) for row in range(box.h)]


def clock_text(seconds: float) -> str:
    """Seconds since midnight as ``9:05:07``."""
    total = int(seconds) % 86400
    return f"{total // 3600 % 12 or 12}:{total // 60 % 60:02d}:{total % 60:02d}"


def half_of_day(seconds: float) -> str:
    return "PM" if int(seconds) % 86400 >= 43200 else "AM"


def timer_text(seconds: float) -> str:
    total = int(seconds)
    hours = f"{total // 3600}:" if total >= 3600 else ""
    return f"{hours}{total // 60 % 60:02d}:{total % 60:02d}"


@dataclass(frozen=True)
class Digits:
    """Where a page wants the timer or the clock. Its right edge stays put."""

    color: bytes
    box: Box
    behind: tuple[bytes, ...]

    @property
    def font(self) -> str:
        return FONT_BY_HEIGHT[self.box.h]

    @property
    def reach(self) -> Box:
        """Everything the digits may cover, however long they get."""
        right = self.box.x + self.box.w
        small = AMPM_GAP + AMPM_WIDTH if self.color == CLOCK_AMPM else 0
        left = max(right - LONGEST * (int(self.font[0]) + 1) - small, 0)
        return Box(left, self.box.y, right - left, self.box.h)

    def draw(self, pixels: bytes, text: str, glyphs: Glyphs, *, dim: bool = False) -> bytes:
        """*pixels* with *text* in place of the sample; AM or PM at its end is small."""
        out = bytearray(pixels)
        text, _, half = text.partition(" ")
        rows = glyphs(text, self.font)
        if half:
            small = glyphs(half, "3x5")
            above = [[False] * AMPM_WIDTH] * (len(rows) - len(small))
            rows = [row + [False] * AMPM_GAP + end for row, end in zip(rows, above + small, strict=True)]
        for y, (row, behind) in enumerate(zip(rows, self.behind, strict=True)):
            start = ((self.box.y + y) * WIDTH + self.box.x) * 3
            out[start : start + self.box.w * 3] = behind * self.box.w
            color = bytes((a + b) // 2 for a, b in zip(self.color, behind, strict=True)) if dim else self.color
            left = self.box.x + self.box.w - len(row)
            for x, lit in enumerate(row, left):
                if lit and x >= 0:
                    at = ((self.box.y + y) * WIDTH + x) * 3
                    out[at : at + 3] = color
        return bytes(out)


def find_digits(pixels: bytes) -> tuple[Digits, ...]:
    found = []
    for color in (TIMER, CLOCK, CLOCK_AMPM):
        box = _find(pixels, color)
        if box is not None and box.h in FONT_BY_HEIGHT:
            found.append(Digits(color, box, tuple(_behind(pixels, box))))
    return tuple(found)


def scrolling(windows: list[bytes], box: Box) -> Animation | None:
    """Canvases stacked on *box* as one long text gliding by; ``None`` if they
    are not a text to scroll or it fits. The last canvas is the start of the
    text: it is the one on top, so a preview shows the start."""
    if not any(window[i : i + 3] == SCROLL for window in windows for i in range(0, len(window), 3)):
        return None
    rows = [b"".join(w[y * box.w * 3 : (y + 1) * box.w * 3] for w in reversed(windows)) for y in range(box.h)]
    behind = Counter(rows[0][i : i + 3] for i in range(0, len(rows[0]), 3)).most_common(1)[0][0]
    length = len(rows[0]) // 3
    while length and all(row[(length - 1) * 3 : length * 3] == behind for row in rows):
        length -= 1
    if length <= box.w:
        return None
    loops = [row[: length * 3] + behind * SCROLL_GAP + row[: box.w * 3] for row in rows]
    offsets = [0] * SCROLL_HOLD + list(range(1, length + SCROLL_GAP))
    frames = tuple(b"".join(row[x * 3 : (x + box.w) * 3] for row in loops) for x in offsets)
    return Animation(box, frames, SCROLL_FPS)


def playing(pixels: bytes) -> bool | None:
    """Whether the page draws its bars as playing or at rest; ``None`` without bars."""
    if _find(pixels, BARS):
        return True
    return False if _find(pixels, RESTING) else None


def marked(pixels: bytes, plays: bool) -> bytes:
    """*pixels* with its bars drawn as playing, or as at rest."""
    old, new = (RESTING, BARS) if plays else (BARS, RESTING)
    return b"".join(new if pixels[i : i + 3] == old else pixels[i : i + 3] for i in range(0, len(pixels), 3))


def _bars(pixels: bytes, box: Box, color: bytes) -> list[int | None]:
    """Which bar each column of *box* belongs to, from the left; ``None`` in a gap."""
    lit = [any(_pixel(pixels, box.x + x, box.y + y) == color for y in range(box.h)) for x in range(box.w)]
    starts = [lit[x] and not (x and lit[x - 1]) for x in range(box.w)]
    return [sum(starts[: x + 1]) - 1 if lit[x] else None for x in range(box.w)]


def _bar_colors(count: int, brightness: float = 1.0) -> list[bytes]:
    hues = [FIRST_HUE + (LAST_HUE - FIRST_HUE) * bar / max(count - 1, 1) for bar in range(count)]
    return [bytes(round(255 * part) for part in colorsys.hsv_to_rgb(hue, 1, brightness)) for hue in hues]


def painted(pixels: bytes) -> bytes:
    """*pixels* with its bars in their colours: as drawn, or flat and dim at rest."""
    plays = playing(pixels)
    if plays is None:
        return pixels
    color = BARS if plays else RESTING
    box = _find(pixels, color)
    assert box is not None
    behind, bars = _behind(pixels, box), _bars(pixels, box, color)
    colors = _bar_colors(max(bar for bar in bars if bar is not None) + 1, 1.0 if plays else RESTING_BRIGHTNESS)
    out = bytearray(pixels)
    for y in range(box.h):
        for x, bar in enumerate(bars):
            flat = not plays and y == box.h - 1
            if bar is not None and (flat or _pixel(pixels, box.x + x, box.y + y) == color):
                at = ((box.y + y) * WIDTH + box.x + x) * 3
                out[at : at + 3] = colors[bar] if plays or flat else behind[y]
    return bytes(out)


def bouncing(pixels: bytes) -> Animation | None:
    """The bars drawn on *pixels* as an equaliser. The bar cannot hear the
    music: each bar just moves at its own pace, and the loop has no seam."""
    box = _find(pixels, BARS)
    if box is None or box.h < 2:
        return None
    behind, bars = _behind(pixels, box), _bars(pixels, box, BARS)
    count = max(bar for bar in bars if bar is not None) + 1
    colors = _bar_colors(count)
    frames = []
    for frame in range(BARS_FRAMES):
        turn = 2 * math.pi * frame / BARS_FRAMES
        heights = [
            1 + round((box.h - 1) * (0.5 + 0.3 * math.sin((3 + bar * 5 % 4) * turn + bar * 2.4)
                                          + 0.2 * math.sin((7 + bar * 3 % 5) * turn + bar * 1.7)))
            for bar in range(count)
        ]  # fmt: skip
        frames.append(
            b"".join(
                colors[bar] if bar is not None and box.h - y <= heights[bar] else behind[y]
                for y in range(box.h)
                for bar in bars
            )
        )
    return Animation(box, tuple(frames), BARS_FPS)


class Stopwatch:
    def __init__(self) -> None:
        self.restart()

    def restart(self) -> None:
        self._before = 0.0
        self._since: float | None = time.monotonic()

    @property
    def paused(self) -> bool:
        return self._since is None

    @property
    def seconds(self) -> float:
        return self._before + (0.0 if self._since is None else time.monotonic() - self._since)

    def toggle(self) -> None:
        self._before, self._since = self.seconds, time.monotonic() if self.paused else None

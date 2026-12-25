"""Parts of a page that move by themselves: a timer, a clock, a long title, bars.

A page reaches a plugin as pixels, with nothing to say "this is a timer". So a
page asks with a colour: whatever it draws in exactly one of the colours below
is taken as a sample, and the bar shows the live thing in its place. They look
like plain white and green everywhere else, FiestaBoard's own preview included.
"""

from __future__ import annotations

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
#: Text on canvases stacked on one spot, each showing the next stretch of it.
SCROLL = b"\xff\xff\xfc"
#: Bars that bounce, each up to the height of the tallest one drawn.
BARS = b"\x1f\xd7\x60"

FONT_BY_HEIGHT = {5: "3x5", 7: "5x7"}
#: "HH:MM:SS": how far the digits can reach, in characters.
LONGEST = 8

SCROLL_FPS, SCROLL_HOLD, SCROLL_GAP = 20, 30, 16
BARS_FPS, BARS_FRAMES = 12, 48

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
        left = max(right - LONGEST * (int(self.font[0]) + 1), 0)
        return Box(left, self.box.y, right - left, self.box.h)

    def draw(self, pixels: bytes, text: str, glyphs: Glyphs, *, dim: bool = False) -> bytes:
        """*pixels* with *text* in place of the sample."""
        out = bytearray(pixels)
        rows = glyphs(text, self.font)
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
    for color in (TIMER, CLOCK):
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


def bouncing(pixels: bytes) -> Animation | None:
    """The bars drawn on *pixels* as an equaliser. The bar cannot hear the
    music: each bar just moves at its own pace, and the loop has no seam."""
    box = _find(pixels, BARS)
    if box is None or box.h < 2:
        return None
    behind = _behind(pixels, box)
    lit = [any(_pixel(pixels, box.x + x, box.y + y) == BARS for y in range(box.h)) for x in range(box.w)]
    #: Which bar each column belongs to.
    bars = [sum(lit[i] and not (i and lit[i - 1]) for i in range(x + 1)) for x in range(box.w)]
    frames = []
    for frame in range(BARS_FRAMES):
        turn = 2 * math.pi * frame / BARS_FRAMES
        heights = {
            bar: 1 + round((box.h - 1) * (0.5 + 0.3 * math.sin((3 + bar * 5 % 4) * turn + bar * 2.4)
                                          + 0.2 * math.sin((7 + bar * 3 % 5) * turn + bar * 1.7)))
            for bar in set(bars)
        }  # fmt: skip
        frames.append(
            b"".join(
                BARS if lit[x] and box.h - y <= heights[bars[x]] else behind[y] for y in range(box.h) for x in range(box.w)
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

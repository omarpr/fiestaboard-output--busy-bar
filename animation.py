"""Animations: canvases stacked on one spot, as a file the bar loops by itself.

FiestaBoard pages have no animated canvases. Two or more canvases with exactly
the same area are taken as frames, in page order; FiestaBoard's own preview
shows the last one.

The file is the firmware's ``.anim`` format (lib/anim_file/anim_file_format.h,
same in 1.3.1 to 1.6.2), written the plainest way it allows: every frame whole
and uncompressed.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Any

from .panel import DROPPED_ROW, HEIGHT, WIDTH

FPS = 6
#: Two canvases make an animation and a page holds eight, so four at most.
MAX_ANIMATIONS = 4
IDS = [f"anim{n}" for n in range(MAX_ANIMATIONS)]

_HEADER = "<8s BBBB HHBB II II"
_SECTION = "<III"
_FRAME = "<BHH"
#: Mask "fully white" (every pixel present) in the high half, "raw" in the low.
_WHOLE_RAW_FRAME = 0x10
_NAME = b"default\0"


@dataclass(frozen=True)
class Box:
    """A rectangle of the 72 x 16 screen."""

    x: int
    y: int
    w: int
    h: int

    def crop(self, pixels: bytes) -> bytes:
        rows = range(self.y, self.y + self.h)
        return b"".join(pixels[(row * WIDTH + self.x) * 3 : (row * WIDTH + self.x + self.w) * 3] for row in rows)

    def blank(self, pixels: bytes) -> bytes:
        """*pixels* with this rectangle dark."""
        out = bytearray(pixels)
        for row in range(self.y, self.y + self.h):
            start = (row * WIDTH + self.x) * 3
            out[start : start + self.w * 3] = bytes(self.w * 3)
        return bytes(out)


@dataclass(frozen=True)
class Animation:
    box: Box
    #: RGB888, each ``box.w`` x ``box.h``.
    frames: tuple[bytes, ...]
    fps: int = FPS

    @property
    def data(self) -> bytes:
        """The ``.anim`` file."""
        body = b""
        for frame in self.frames:
            bgr = bytearray(frame)
            bgr[0::3], bgr[2::3] = bgr[2::3], bgr[0::3]
            body += struct.pack(_FRAME, _WHOLE_RAW_FRAME, 0, len(bgr)) + bgr
        first = struct.calcsize(_HEADER) + struct.calcsize(_SECTION) + len(_NAME)
        section = struct.pack(_SECTION, 0, len(self.frames) - 1, first) + _NAME
        size = self.box.w * self.box.h * 3
        header = struct.pack(
            _HEADER, b"bicycle1", 0, self.box.w, self.box.h, 0, 0, size, self.fps, 0, len(section), len(body), 1, len(self.frames)
        )
        return header + section + body

    @property
    def name(self) -> str:
        """Named by content: the bar keeps playing a file whose name it knows."""
        return f"{hashlib.sha256(self.data).hexdigest()[:16]}.anim"

    def element(self, element_id: str) -> dict[str, Any]:
        place = {"x": self.box.x, "y": self.box.y}
        return {"id": element_id, "type": "animation", "display": "front", "path": self.name, "loop": True, **place}


def removal(element_id: str) -> dict[str, Any]:
    """Deletes an animation. The type must match, or the bar refuses the draw."""
    return {"id": element_id, "type": "animation", "display": "front", "path": "none.anim", "display_until": "1"}


def stacks(layers: tuple[Any, ...]) -> list[list[int]]:
    """The indexes of the layers that share a spot with another, by spot."""
    spots: dict[tuple[int, int, int, int], list[int]] = {}
    for index, layer in enumerate(layers):
        spots.setdefault((layer.x, layer.y, layer.w, layer.h), []).append(index)
    return [indexes for indexes in spots.values() if len(indexes) > 1][:MAX_ANIMATIONS]


def box_of(layer: Any, font: str) -> Box | None:
    """Where a layer of the 72 x 17 frame sits on the panel; ``None`` if off it."""
    drop = DROPPED_ROW[font]
    left, right = max(layer.x, 0), min(layer.x + layer.w, WIDTH)
    top, bottom = max(layer.y, 0), layer.y + layer.h
    top, bottom = top - (top > drop), min(bottom - (bottom > drop), HEIGHT)
    return Box(left, top, right - left, bottom - top) if right > left and bottom > top else None

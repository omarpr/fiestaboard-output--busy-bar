"""Pixels for the BUSY Bar's 72 x 16 front screen: which rows, and as XPM2 text."""

from __future__ import annotations

from typing import Any

WIDTH, HEIGHT = 72, 16
#: The most colours the firmware takes in one ``xpmbitmap`` (api_display.c).
MAX_COLORS = 32
#: The first pixel row of a third row of small text, its gap included.
THIRD_ROW = 11
#: The row dropped from the model's 17, by face. Small text: the dark row
#: between text rows two and three. Large text: the dark row at the bottom
#: (row 11 is inside a letter there).
DROPPED_ROW = {"3x5": THIRD_ROW, "5x7": 16}
#: How far a page with an empty third row moves down.
CENTRE_SHIFT = 2

_ROW_BYTES = WIDTH * 3
_KEYS = "abcdefghijklmnopqrstuvwxyzABCDEF"
_PAGE_ID = "page"
#: 2 x 16 pixels is 32 pixels, so a strip can never hold more than 32 colours.
_STRIP_WIDTH = MAX_COLORS // HEIGHT
_STRIP_IDS = [f"strip{x}" for x in range(0, WIDTH, _STRIP_WIDTH)]


def third_row_empty(pixels: bytes) -> bool:
    """Whether a 17-row small-text frame leaves its third text row dark."""
    return not any(pixels[THIRD_ROW * _ROW_BYTES :])


def squeeze(pixels: bytes, font: str, *, centred: bool) -> bytes:
    """A 72 x 17 RGB888 frame as the panel's 72 x 16.

    *centred* moves the frame down instead of dropping a row between two rows
    of text: for small text whose third row is empty.
    """
    if centred:
        return bytes(CENTRE_SHIFT * _ROW_BYTES) + pixels[: (HEIGHT - CENTRE_SHIFT) * _ROW_BYTES]
    drop = DROPPED_ROW[font] * _ROW_BYTES
    return pixels[:drop] + pixels[drop + _ROW_BYTES :]


def _xpm(pixels: list[bytes], width: int) -> str:
    keys = {color: _KEYS[i] for i, color in enumerate(dict.fromkeys(pixels))}
    lines = ["! XPM2", f"{width} {len(pixels) // width} {len(keys)} 1"]
    lines += [f"{key} c #{color.hex().upper()}" for color, key in keys.items()]
    text = "".join(keys[p] for p in pixels)
    return "\n".join(lines + [text[i : i + width] for i in range(0, len(text), width)])


def _bitmap(element_id: str, x: int, data: str) -> dict[str, Any]:
    return {"id": element_id, "type": "xpmbitmap", "display": "front", "x": x, "y": 0, "data": data}


def draw_elements(pixels: bytes) -> list[dict[str, Any]]:
    """A 72 x 16 frame as draw elements: one bitmap, or exact 2-pixel strips
    when it has more colours than one bitmap can hold."""
    colors = [pixels[i : i + 3] for i in range(0, len(pixels), 3)]
    if len(set(colors)) <= MAX_COLORS:
        return [_bitmap(_PAGE_ID, 0, _xpm(colors, WIDTH))]
    return [
        _bitmap(
            element_id,
            x,
            _xpm([c for y in range(HEIGHT) for c in colors[y * WIDTH + x : y * WIDTH + x + _STRIP_WIDTH]], _STRIP_WIDTH),
        )
        for element_id, x in zip(_STRIP_IDS, range(0, WIDTH, _STRIP_WIDTH), strict=True)
    ]


def removals(kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Elements that delete whatever another kind of frame left on the bar.

    A draw leaves ids it does not name alone, and deletes one whose
    ``display_until`` has passed. In the same request, so nothing flashes.
    """
    named = {element["id"] for element in kept}
    blank = _xpm([b"\0\0\0"], 1)
    return [
        {**_bitmap(element_id, 0, blank), "display_until": "1"}
        for element_id in [_PAGE_ID, *_STRIP_IDS]
        if element_id not in named
    ]

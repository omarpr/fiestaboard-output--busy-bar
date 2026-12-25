"""Canvases stacked on one spot play as an animation, looped by the bar."""

from __future__ import annotations

import pytest
from plugins.busy_bar import MAX_STORED_ANIMATIONS

from src.canvas.layer import CanvasLayer
from src.outputs.cells import RichCells
from src.plugins import CancelToken, TimedFrame, cells_from_codes

from .test_writes import page, write

COLORS = [(200, 0, 0), (0, 200, 0), (0, 0, 200)]


def layer(color, x=0, y=0, w=15, h=17) -> CanvasLayer:
    return CanvasLayer(x=x, y=y, w=w, h=h, rgba=bytes([*color, 255]) * (w * h))


def frame(*layers: CanvasLayer, code: int = 0) -> RichCells:
    return RichCells(cells_from_codes(page(code)), tuple(layers))


def animated(colors=COLORS, **place) -> RichCells:
    return frame(*(layer(color, **place) for color in colors))


def send(plugin, cells):
    return plugin.write_cells(cells, native=None, cancel=CancelToken())


def pixel(bar, x: int, y: int) -> tuple[int, ...]:
    at = (y * 72 + x) * 3
    return tuple(bar.screen()[at : at + 3])


def uploads(bar) -> int:
    return bar.paths().count("/api/assets/upload")


def test_stacked_canvases_play_in_page_order_and_loop(bar, make_plugin):
    assert send(make_plugin(), animated()).was_sent
    seen = []
    for bar.tick in range(4):
        seen.append(pixel(bar, 7, 8))
    assert seen == [*COLORS, COLORS[0]]
    (element,) = [e for e in bar.draws()[-1]["elements"] if e["id"] == "anim0"]
    assert element["loop"] is True


@pytest.mark.parametrize(("y", "h"), [(9, 8), (12, 5)], ids=["across the dropped row", "below it"])
def test_every_frame_is_the_page_with_only_that_canvas(bar, make_plugin, y, h):
    """The dropped row, the text beside it and a canvas lying over it all stay right."""
    plugin = make_plugin()
    still = layer((9, 9, 9), x=5, y=0, w=2, h=17)
    moving = [CanvasLayer(3, y, 6, h, bytes([*c, 255]) * 6 + bytes(4 * 6 * (h - 1))) for c in COLORS]
    send(plugin, frame(*moving, still, code=63))
    for bar.tick, one in enumerate(moving):
        assert bar.screen() == plugin.render(frame(one, still, code=63))


def test_still_canvases_do_not_crowd_out_an_animation(bar, make_plugin):
    stills = [layer((9, 9, 9), x=20 + 10 * n, w=5) for n in range(4)]
    send(make_plugin(), frame(*stills, layer(COLORS[0]), layer(COLORS[1])))
    assert uploads(bar) == 1


def test_canvases_on_different_spots_are_not_an_animation(bar, make_plugin):
    send(make_plugin(), frame(layer(COLORS[0]), layer(COLORS[1], x=20)))
    assert uploads(bar) == 0


def test_identical_frames_are_a_still_picture(bar, make_plugin):
    send(make_plugin(), animated([COLORS[0]] * 3))
    assert uploads(bar) == 0


def test_the_file_is_stored_once(bar, make_plugin):
    send(make_plugin(), animated())
    send(make_plugin(), animated())
    assert uploads(bar) == 1, "not even by a new instance: the bar may be playing it"


def test_the_next_page_leaves_no_animation_behind(bar, make_plugin):
    plugin = make_plugin()
    send(plugin, animated())
    write(plugin, page())
    for bar.tick in range(3):
        assert bar.screen() == plugin.render(page())


def test_a_bar_that_cannot_store_it_shows_the_last_frame(bar, make_plugin):
    bar.uploads_fail = True
    assert send(make_plugin(), animated()).was_sent
    assert pixel(bar, 7, 8) == COLORS[-1]


def test_a_playing_animation_is_not_a_lost_page(bar, make_plugin):
    plugin = make_plugin()
    send(plugin, animated())
    for bar.tick in range(3):
        assert plugin.poll_device() is None


@pytest.mark.parametrize("width", [15, 72])
def test_a_dismissed_animation_is_a_lost_page(bar, make_plugin, width):
    plugin = make_plugin()
    send(plugin, animated(w=width))
    bar.press_button()
    assert plugin.poll_device().overwritten


def test_an_animation_starts_when_a_stream_has_ended(bar, make_plugin):
    make_plugin().write_sequence([TimedFrame(animated(), 0), TimedFrame(animated(), 0)], cancel=CancelToken())
    playing = [any(e["id"] == "anim0" and "loop" in e for e in draw["elements"]) for draw in bar.draws()]
    assert playing == [False, True]


def test_old_files_are_deleted_but_not_the_one_playing(bar, make_plugin):
    plugin = make_plugin()
    for n in range(MAX_STORED_ANIMATIONS + 1):
        send(plugin, animated([(n + 1, 0, 0), COLORS[1]]))
    assert len(bar.files) == 1
    bar.tick = 0
    assert pixel(bar, 7, 8) == (MAX_STORED_ANIMATIONS + 1, 0, 0)

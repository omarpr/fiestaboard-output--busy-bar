"""Canvases, sequences and interrupted streams."""

from __future__ import annotations

import requests

from src.canvas.layer import CanvasLayer
from src.outputs.cells import RichCells
from src.plugins import CancelToken, TimedFrame, cells_from_codes

from .test_writes import page, write

COLOR = (12, 34, 56)


def canvas(x: int, y: int, w: int, h: int) -> RichCells:
    layer = CanvasLayer(x=x, y=y, w=w, h=h, rgba=bytes([*COLOR, 255]) * (w * h))
    return RichCells(cells_from_codes(page(0)), (layer,))


def test_a_canvas_is_drawn_where_the_page_put_it(bar, make_plugin):
    make_plugin().write_cells(canvas(3, 2, 4, 5), native=None, cancel=CancelToken())
    screen = bar.screen()
    lit = {(i % 72, i // 72) for i in range(72 * 16) if tuple(screen[i * 3 : i * 3 + 3]) == COLOR}
    assert lit == {(x, y) for x in range(3, 7) for y in range(2, 7)}, "not centred, even with a dark third row"


def test_a_sequence_ends_on_its_last_frame(bar, make_plugin):
    plugin = make_plugin()
    result = plugin.write_sequence([TimedFrame(page(code), 0) for code in (63, 64, 65)], cancel=CancelToken())
    assert result.was_sent and len(bar.draws()) == 3
    assert bar.screen() == plugin.render(page(65))


def test_a_long_sequence_is_thinned_out_and_still_ends_right(bar, make_plugin):
    plugin = make_plugin()
    codes = [63 + i % 2 for i in range(99)] + [66]
    plugin.write_sequence([TimedFrame(page(code), 0) for code in codes], cancel=CancelToken())
    assert len(bar.draws()) == 40
    assert bar.screen() == plugin.render(page(66))


def test_a_newer_page_stops_a_stream(bar, make_plugin):
    cancel = CancelToken()
    bar.on_draw = lambda count: cancel._event.set() if count == 2 else None
    plugin = make_plugin()
    plugin.STREAM_STEP_S = 0.2
    result = plugin.write_sequence([TimedFrame(page(code), 0) for code in (63, 64, 65, 66)], cancel=cancel)
    assert result.superseded and not result.was_sent
    assert len(bar.draws()) == 2


def test_an_unreadable_screen_is_no_news(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    bar.mode = "garbage"
    assert plugin.poll_device() is None


def test_a_bar_that_stops_answering_is_a_timeout(make_plugin, monkeypatch):
    plugin = make_plugin()

    def hang(*args, **kwargs):
        raise requests.exceptions.ReadTimeout("no answer")

    monkeypatch.setattr(plugin.http, "request", hang)
    assert plugin.check_connection().failure == "timeout"

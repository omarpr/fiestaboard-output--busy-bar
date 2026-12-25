"""What a page becomes on the bar, and what the bar's answers become."""

from __future__ import annotations

import pytest

from src.plugins import CancelToken, cells_from_codes, layout_message, led_spec_for_model, rasterize

RED_TILE = 63


def page(code: int = RED_TILE, rows: int = 3, cols: int = 18) -> list[list[int]]:
    return [[code] * cols for _ in range(rows)]


def write(plugin, frame):
    return plugin.write(frame, native=None, cancel=CancelToken())


def test_a_page_lands_on_the_screen_exactly_in_one_request(bar, make_plugin):
    plugin = make_plugin()
    result = write(plugin, page())
    assert (result.success, result.was_sent) == (True, True)
    assert bar.paths() == ["/api/display/draw"]
    assert bar.screen() == plugin.render(page())
    assert any(bar.screen())


def test_rich_cells_take_the_same_path_as_codes(bar, make_plugin):
    plugin = make_plugin()
    plugin.write_cells(cells_from_codes(page()), native=None, cancel=CancelToken())
    assert bar.screen() == plugin.render(page())


def test_large_text_keeps_every_lit_pixel(make_plugin):
    plugin = make_plugin(font="5x7")
    assert plugin.board_geometry == (2, 12)
    frame = page(code=8, rows=2, cols=12)
    full = rasterize(layout_message(cells_from_codes(frame), led_spec_for_model(plugin.device_model))).pixels

    def lit(pixels: bytes) -> int:
        return sum(any(pixels[i : i + 3]) for i in range(0, len(pixels), 3))

    assert lit(plugin.render(frame)) == lit(full) > 0


def test_an_empty_third_row_centres_the_other_two(make_plugin):
    pixels = make_plugin().render([[RED_TILE] * 18, [RED_TILE] * 18, [0] * 18])
    lit = [any(pixels[y * 216 : (y + 1) * 216]) for y in range(16)]
    assert lit == [False] * 2 + [True] * 5 + [False] + [True] * 5 + [False] * 3


@pytest.mark.parametrize(("setting", "priority"), [({}, 9), ({"screen_sharing": "top"}, 60)])
def test_the_sharing_setting_chooses_the_priority(bar, make_plugin, setting, priority):
    write(make_plugin(**setting), page())
    assert bar.draws()[0]["priority"] == priority


def test_the_password_travels_as_the_api_token(bar, make_plugin):
    bar.access, bar.password = "key", "test_pass_1234"
    assert write(make_plugin(password="test_pass_1234"), page()).was_sent
    assert not write(make_plugin(password="wrong"), page()).success


def test_a_colourful_page_is_exact_and_leaves_nothing_behind(bar, make_plugin):
    plugin = make_plugin()
    colourful = b"".join(bytes([i % 256, i // 256, 7]) for i in range(72 * 16))
    plugin._send(colourful, CancelToken())
    assert bar.screen() == colourful
    write(plugin, page())
    assert bar.screen() == plugin.render(page())
    assert len(bar.elements) == 1


def test_a_new_instance_clears_strips_an_older_one_left(bar, make_plugin):
    make_plugin()._send(b"".join(bytes([i % 256, i // 256, 7]) for i in range(72 * 16)), CancelToken())
    write(make_plugin(), page())
    assert len(bar.elements) == 1


def test_a_busy_session_is_a_throttled_write_not_a_failure(bar, make_plugin):
    bar.start_session()
    result = write(make_plugin(screen_sharing="top"), page())
    assert (result.success, result.was_sent, result.throttled) == (True, False, True)
    assert result.retry_after_seconds == 30


def test_an_open_app_is_not_covered_unless_asked(bar, make_plugin):
    bar.open_app()
    assert write(make_plugin(), page()).throttled
    assert write(make_plugin(screen_sharing="top"), page()).was_sent


def test_an_app_that_draws_for_itself_follows_the_same_setting(bar, make_plugin):
    bar.open_drawing_app()
    assert write(make_plugin(), page()).throttled
    plugin = make_plugin(screen_sharing="top")
    assert write(plugin, page()).was_sent
    assert bar.screen() == plugin.render(page())


def test_a_device_error_is_a_failed_write(bar, make_plugin):
    bar.mode = "http_500"
    result = write(make_plugin(), page())
    assert (result.success, result.was_sent) == (False, False)


def test_a_cancelled_write_sends_nothing(bar, make_plugin):
    cancel = CancelToken()
    cancel._event.set()
    result = make_plugin().write(page(), native=None, cancel=cancel)
    assert result.success and not result.was_sent
    assert bar.requests == []


def test_a_page_left_from_staying_on_top_does_not_block_sharing(bar, make_plugin):
    write(make_plugin(screen_sharing="top"), page(63))
    plugin = make_plugin(screen_sharing="share")
    assert write(plugin, page(64)).was_sent
    assert bar.screen() == plugin.render(page(64))

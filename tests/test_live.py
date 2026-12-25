"""The parts of a page that move by themselves."""

from __future__ import annotations

import pytest
from plugins.busy_bar import live
from plugins.busy_bar.animation import Box

from src.canvas.layer import render_canvases
from src.canvas.models import Canvas
from src.plugins import CancelToken, NativePlaylist, NativePlaylistEntry

from .conftest import model_in
from .test_animation import frame, pixel, send
from .test_wheel import until

TIMER, CLOCK, CLOCK_AMPM, SCROLL, BARS, RESTING = (
    "#" + c.hex()
    for c in (live.TIMER, live.CLOCK, live.CLOCK_AMPM, live.SCROLL, live.BARS, live.RESTING)
)
RED = "#b00000"


def drawn(*shape_lists, area=(1, 1, 3, 18), background=RED):
    """Canvases as FiestaBoard draws them, all on one area."""
    place = dict(zip(("row", "col", "rows", "cols"), area, strict=True))
    canvases = [
        Canvas.model_validate({"id": f"c{n}", "area": place, "content": {"background": background, "shapes": shapes}})
        for n, shapes in enumerate(shape_lists)
    ]
    layers, issues = render_canvases(canvases, model_in("3x5"), {})
    assert not issues
    return frame(*layers)


def text(value, color, x=0, y=0, font="3x5"):
    return {"type": "text", "x": x, "y": y, "text": value, "color": color, "font": font}


def show(plugin, *cells):
    entries = tuple(NativePlaylistEntry(f"p{n}", c, 0) for n, c in enumerate(cells))
    return plugin.sync_native_playlist(NativePlaylist("board-test", "x", entries), cancel=CancelToken())


def timer_page(sample="00:00", color=TIMER):
    return drawn([text("BUSY", "#ffffff", x=18, y=1, font="5x7"), text(sample, color, x=51, y=2)])


def white(bar) -> list[tuple[int, int]]:
    """Every pixel of the screen brighter than its red page."""
    return [(x, y) for y in range(16) for x in range(72) if pixel(bar, x, y)[1] > 0]


def reads(bar, plugin, sample, page=timer_page) -> bool:
    """Whether the bar shows *page* with *sample* written in plain white."""
    wanted = plugin.render(page(sample, "#ffffff"))
    return white(bar) == [(i % 72, i // 72) for i in range(72 * 16) if wanted[i * 3 + 1] > 0]


@pytest.fixture
def now(monkeypatch):
    """The plugin's clock, moved by hand."""

    class Clock:
        at = 1000.0

    monkeypatch.setattr(live.time, "monotonic", lambda: Clock.at)
    return Clock


@pytest.fixture
def by_hand(make_plugin, monkeypatch):
    """A plugin whose digits move only when the test calls ``_tick``."""
    monkeypatch.setattr("plugins.busy_bar.DIGITS_STEP_S", 3600)
    return make_plugin(native_rotation=True, font="3x5")


def test_the_timer_starts_at_zero_when_the_page_opens(bar, by_hand, now):
    show(by_hand, timer_page("88:88"))
    assert reads(bar, by_hand, "00:00")


def test_the_timer_runs(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 754
    by_hand._tick()
    assert reads(bar, by_hand, "12:34")


def test_a_refresh_does_not_restart_the_timer(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 65
    show(by_hand, timer_page(), drawn([text("NEW", "#ffffff")]))
    by_hand._tick()
    assert reads(bar, by_hand, "01:05")


def test_moving_the_page_in_the_collection_does_not_restart_the_timer(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 65
    entries = (NativePlaylistEntry("new", drawn([text("NEW", "#ffffff")]), 0), NativePlaylistEntry("p0", timer_page(), 0))
    by_hand.sync_native_playlist(NativePlaylist("board-test", "x", entries), cancel=CancelToken())
    by_hand._tick()
    assert reads(bar, by_hand, "01:05")


def test_after_an_hour_the_timer_grows_to_the_left(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 3723
    by_hand._tick()
    grown = lambda sample, color: drawn(  # noqa: E731
        [text("BUSY", "#ffffff", x=18, y=1, font="5x7"), text(sample, color, x=43, y=2)]
    )
    assert reads(bar, by_hand, "1:02:03", grown)


def test_opening_the_page_again_starts_from_zero(bar, by_hand, now):
    show(by_hand, timer_page(), drawn([text("OTHER", "#ffffff")]))
    until(lambda: bar.feeds, "listening")
    now.at += 90
    by_hand._turned(-1)
    by_hand._turned(1)
    assert reads(bar, by_hand, "00:00")


def test_start_pauses_and_continues(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 10
    by_hand._start_pressed()
    now.at += 100
    by_hand._tick()
    assert reads(bar, by_hand, "00:10")
    by_hand._start_pressed()
    now.at += 5
    by_hand._tick()
    assert reads(bar, by_hand, "00:15")


def test_a_paused_timer_is_dimmed(bar, by_hand, now):
    show(by_hand, timer_page())
    assert pixel(bar, 51, 2) == tuple(live.TIMER)
    by_hand._start_pressed()
    assert pixel(bar, 51, 2) == ((255 + 0xB0) // 2, 127, 127)


def test_the_start_button_is_heard_once_per_press(bar, by_hand, now):
    show(by_hand, timer_page())
    until(lambda: bar.feeds, "one page with a timer should listen too")
    bar.press(2)
    until(lambda: by_hand._timer.paused, "Start should pause")
    bar.press(2, up=True)
    bar.press(0)
    asked = len(bar.feed_heard)
    bar.say(9, b"after")
    until(lambda: len(bar.feed_heard) > asked, "the feed should get this far")
    assert by_hand._timer.paused


def test_start_is_left_alone_when_the_page_is_not_showing(bar, by_hand, now):
    show(by_hand, timer_page())
    bar.press_button()
    by_hand._start_pressed()
    assert not by_hand._timer.paused


def test_a_dismissed_page_is_not_brought_back_by_its_digits(bar, by_hand, now):
    show(by_hand, timer_page())
    bar.press_button()
    draws = len(bar.draws())
    now.at += 3
    by_hand._tick()
    assert len(bar.draws()) == draws


def test_running_digits_still_count_as_our_page(bar, by_hand, now):
    show(by_hand, timer_page())
    now.at += 2
    by_hand._tick()
    by_hand._shown = by_hand.render(timer_page("77:77", "#ffffff"))  # the screen lags behind the last draw
    assert by_hand.poll_device().native_selection.page_id == "p0"


def test_the_digits_move_without_being_asked(bar, make_plugin, now):
    plugin = make_plugin(native_rotation=True, font="3x5")
    show(plugin, timer_page())
    now.at += 7
    until(lambda: reads(bar, plugin, "00:07"), "the timer stands still")


def test_closing_stops_the_digits(bar, make_plugin, now):
    plugin = make_plugin(native_rotation=True, font="3x5")
    show(plugin, timer_page())
    stopped = plugin._ticking
    plugin.close()
    assert stopped.is_set()


def clock_page(sample="12:34 AM", color=CLOCK):
    return drawn([text(sample, color, x=20, y=1, font="5x7")])


def test_the_clock_shows_the_bars_time_with_seconds(bar, by_hand, now):
    show(by_hand, clock_page())
    assert reads(bar, by_hand, " 3:04:05", clock_page)
    now.at += 56
    by_hand._tick()
    assert reads(bar, by_hand, " 3:05:01", clock_page)


def test_without_the_bars_time_the_page_stays_as_drawn(bar, by_hand, now):
    bar.time = None
    show(by_hand, clock_page())
    assert reads(bar, by_hand, "12:34 AM", clock_page)


@pytest.mark.parametrize(("seconds", "text"), [(0, "12:00:00"), (43200, "12:00:00"), (86399, "11:59:59"), (86400, "12:00:00")])
def test_twelve_hour_time(seconds, text):
    assert live.clock_text(seconds) == text


def small_letters_page(sample="12:34 PM", color=CLOCK_AMPM):
    """A sample against the right edge, or what the bar should make of it."""
    if color == CLOCK_AMPM:
        return drawn([text(sample, color, x=72 - 6 * len(sample), y=1, font="5x7")])
    time, half = sample.split()
    return drawn([text(time, color, x=63 - 6 * len(time), y=1, font="5x7"), text(half, color, x=64, y=3)])


@pytest.mark.parametrize(
    ("clock", "shown"),
    [("15:04:05", "3:04:05 PM"), ("00:30:09", "12:30:09 AM"), ("12:59:59", "12:59:59 PM"), ("09:08:07", "9:08:07 AM")],
)
def test_the_clock_with_small_am_or_pm_after_the_seconds(bar, by_hand, now, clock, shown):
    bar.time = f"2026-12-25T{clock}-05:00"
    show(by_hand, small_letters_page())
    assert reads(bar, by_hand, shown, small_letters_page)
    assert by_hand._page_showing(), "still recognised as our page"


def test_the_small_letters_change_at_noon(bar, by_hand, now):
    bar.time = "2026-12-25T11:59:59-05:00"
    show(by_hand, small_letters_page())
    assert reads(bar, by_hand, "11:59:59 AM", small_letters_page)
    now.at += 1
    by_hand._tick()
    assert reads(bar, by_hand, "12:00:00 PM", small_letters_page)
    bar.time = "2026-12-25T13:00:00-05:00"  # asked again after so long
    now.at += 3600
    by_hand._tick()
    assert reads(bar, by_hand, "1:00:00 PM", small_letters_page)


TITLE = "PAPER LANTERNS UNDER THE BRIDGE"


def title_page(title, windows=3):
    """The first stretch goes last: it is the one a preview shows."""
    stretches = [[text(title, SCROLL, x=-55 * n)] for n in reversed(range(windows))]
    return drawn(*stretches, area=(1, 5, 1, 14), background="#000000")


def test_a_long_title_glides_by_in_full(bar, make_plugin):
    plugin = make_plugin(font="3x5")
    send(plugin, title_page(TITLE))
    # What 14 columns of the plain title look like, that many letters along.
    for bar.tick, letters in ((0, 0), (live.SCROLL_HOLD - 1 + 4 * 6, 6), (live.SCROLL_HOLD - 1 + 4 * 17, 17)):
        assert bar.screen() == plugin.render(title_page(TITLE[letters:], 1)), letters


def test_a_title_that_fits_stays_still(bar, make_plugin):
    plugin = make_plugin(font="3x5")
    send(plugin, title_page("LOW TIDE"))
    assert "anim0" not in bar.elements
    assert bar.screen() == plugin.render(title_page("LOW TIDE", 1))


def bars_page(color=BARS, tall=10):
    rects = [{"type": "rect", "x": 16 + 4 * n, "y": 17 - tall, "w": 3, "h": tall - n, "fill": color} for n in range(3)]
    return drawn(rects, background="#000000")


def heights(bar) -> list[int]:
    return [sum(pixel(bar, 16 + 4 * n, y) != (0, 0, 0) for y in range(16)) for n in range(3)]


def test_the_bars_bounce_each_at_its_own_pace(bar, make_plugin):
    send(make_plugin(font="3x5"), bars_page())
    seen = []
    for bar.tick in range(live.BARS_FRAMES):
        seen.append(heights(bar))
        assert all(1 <= h <= 10 for h in seen[-1])
        assert pixel(bar, 19, 15) == (0, 0, 0), "the gaps stay dark"
    first, second, third = zip(*seen, strict=True)
    assert max(first) - min(first) >= 6 and first != second != third


def test_bars_in_another_green_stand_still(bar, make_plugin):
    send(make_plugin(font="3x5"), bars_page("#1ed760"))
    assert "anim0" not in bar.elements


def test_each_bar_has_its_own_color_from_red_to_violet(bar, make_plugin):
    send(make_plugin(font="3x5"), bars_page())
    for bar.tick in (0, 7, 30):
        assert [pixel(bar, 16 + 4 * n, 15) for n in range(3)] == [(255, 0, 0), (0, 255, 64), (128, 0, 255)]


def test_the_bars_keep_their_colors_when_the_bar_cannot_store_them(bar, make_plugin):
    bar.uploads_fail = True
    send(make_plugin(font="3x5"), bars_page())
    assert "anim0" not in bar.elements
    assert pixel(bar, 16, 15) == (255, 0, 0) and heights(bar) == [9, 8, 7]  # one row is left out


def test_bars_at_rest_lie_flat_and_dim(bar, make_plugin):
    send(make_plugin(font="3x5"), bars_page(RESTING))
    assert "anim0" not in bar.elements
    assert heights(bar) == [1, 1, 1]
    red = pixel(bar, 16, 15)
    assert 0 < red[0] < 128 and red[1:] == (0, 0)


def test_the_file_says_how_fast_to_play():
    fps_at = 16
    assert live.Animation(Box(0, 0, 1, 1), (b"abc",), 20).data[fps_at] == 20

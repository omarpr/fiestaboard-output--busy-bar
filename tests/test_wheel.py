"""The scroll wheel turns the pages of a collection."""

from __future__ import annotations

import io
import time

import pytest
from plugins.busy_bar import wheel

from src.plugins import CancelToken, NativePlaylist, NativePlaylistEntry, cells_from_codes

from .test_animation import animated
from .test_writes import page, write

A, B, C = 63, 64, 65


def playlist(*codes: int, changed: dict | None = None) -> NativePlaylist:
    cells = {code: cells_from_codes(page((changed or {}).get(code, code))) for code in codes}
    return NativePlaylist("board-test", "collection:x", tuple(NativePlaylistEntry(f"p{c}", cells[c], 30_000) for c in codes))


def sync(plugin, pages):
    return plugin.sync_native_playlist(pages, cancel=CancelToken())


def until(check, what: str) -> None:
    deadline = time.perf_counter() + 3
    while not check():
        assert time.perf_counter() < deadline, what
        time.sleep(0.005)


@pytest.fixture
def on_wheel(bar, make_plugin):
    """A plugin showing A, with B and C one and two steps down, and hearing the wheel."""
    plugin = make_plugin(native_rotation=True)
    assert sync(plugin, playlist(A, B, C)).was_sent
    until(lambda: bar.feeds, "the plugin never listened")
    return plugin


def showing(bar, plugin, code) -> bool:
    return bar.screen() == plugin.render(page(code))


def test_turning_down_shows_the_next_page_and_up_the_one_before(bar, on_wheel):
    for step, code in [(-1, B), (-1, C), (1, B)]:
        bar.turn_wheel(step)
        until(lambda code=code: showing(bar, on_wheel, code), f"step {step} should show {code}")


def test_the_pages_go_round(bar, on_wheel):
    bar.turn_wheel(1)
    until(lambda: showing(bar, on_wheel, C), "up from the first page is the last")
    bar.turn_wheel(-1)
    until(lambda: showing(bar, on_wheel, A), "down from the last page is the first")


def test_a_refresh_keeps_the_chosen_page_and_sends_nothing(bar, on_wheel):
    bar.turn_wheel(-1)
    until(lambda: showing(bar, on_wheel, B), "turned")
    draws = len(bar.draws())
    result = sync(on_wheel, playlist(A, B, C))
    assert result.success and not result.was_sent and len(bar.draws()) == draws


def test_new_content_shows_on_the_chosen_page(bar, on_wheel):
    bar.turn_wheel(-1)
    until(lambda: showing(bar, on_wheel, B), "turned")
    assert sync(on_wheel, playlist(A, B, C, changed={B: 67})).was_sent
    assert showing(bar, on_wheel, 67)


def test_the_chosen_page_stays_when_the_collection_is_reordered(bar, on_wheel):
    bar.turn_wheel(-1)
    until(lambda: showing(bar, on_wheel, B), "turned")
    sync(on_wheel, playlist(C, A, B))
    assert showing(bar, on_wheel, B)


def test_the_wheel_is_left_alone_when_no_page_shows(bar, on_wheel):
    bar.press_button()
    draws, asked = len(bar.draws()), bar.paths().count("/api/screen")
    bar.turn_wheel(-1)
    until(lambda: bar.paths().count("/api/screen") > asked, "the turn was never looked at")
    with on_wheel._lock:
        assert len(bar.draws()) == draws
    on_wheel.poll_device()
    sync(on_wheel, playlist(A, B, C))
    assert showing(bar, on_wheel, A), "the page that was dismissed comes back"


def test_the_poll_says_which_page_shows(bar, on_wheel):
    assert on_wheel.poll_device().native_selection.page_id == f"p{A}"
    bar.turn_wheel(-1)
    until(lambda: showing(bar, on_wheel, B), "turned")
    assert on_wheel.poll_device().native_selection.page_id == f"p{B}"


def test_no_page_is_claimed_during_a_session(bar, on_wheel):
    bar.start_session()
    assert on_wheel.poll_device().native_selection.page_id is None


def test_animated_pages_play_when_turned_to(bar, make_plugin):
    plugin = make_plugin(native_rotation=True)
    entries = (NativePlaylistEntry("still", cells_from_codes(page(A)), 0), NativePlaylistEntry("moving", animated(), 0))
    sync(plugin, NativePlaylist("board-test", "collection:x", entries))
    until(lambda: bar.feeds, "listening")
    bar.turn_wheel(-1)
    until(lambda: "anim0" in bar.elements, "the animation should play")


def test_an_ordinary_write_takes_the_wheel_off(bar, on_wheel):
    write(on_wheel, page(66))
    until(lambda: not bar.feeds, "the feed should close")
    assert on_wheel.poll_device() is None
    assert showing(bar, on_wheel, 66)


def test_closing_stops_listening(bar, on_wheel):
    on_wheel.close()
    until(lambda: not bar.feeds, "the feed should close")


def test_one_page_needs_no_feed(bar, make_plugin):
    plugin = make_plugin(native_rotation=True)
    sync(plugin, playlist(A))
    assert showing(bar, plugin, A) and plugin._wheel is None


def test_a_ping_is_answered(bar, on_wheel):
    bar.say(9, b"hello")
    until(lambda: (10, b"hello") in bar.feed_heard, "no pong")


def test_a_dropped_feed_is_opened_again(bar, make_plugin, monkeypatch):
    monkeypatch.setattr(wheel, "RETRY_FIRST_S", 0.01)
    plugin = make_plugin(native_rotation=True)
    sync(plugin, playlist(A, B))
    until(lambda: bar.feeds, "listening")
    first = bar.feeds[0]
    first.shutdown(2)
    until(lambda: bar.feeds and bar.feeds[-1] is not first, "never reconnected")
    bar.turn_wheel(-1)
    until(lambda: showing(bar, plugin, B), "deaf after reconnecting")


def test_other_news_in_the_feed_is_not_a_turn():
    frame_update = b"\x09" + bytes(8) + b"\x12\x04\x52\x02\x10\x48"
    button = b"\x09" + bytes(8) + bytes([0x12, 6, 0x5A, 4, 0x0A, 2, 0x08, 1])
    assert [wheel.steps(m) for m in (b"\x09" + bytes(8), frame_update, button)] == [0, 0, 0]


def test_several_steps_in_one_message_add_up():
    down = bytes([0x12, 6, 0x5A, 4, 0x1A, 2, 0x08, 1])
    assert wheel.steps(b"\x09" + bytes(8) + down * 3) == -3


def frames(*sizes: int) -> io.BytesIO:
    """One message in parts of *sizes* bytes."""
    out = b""
    for n, size in enumerate(sizes):
        first, last = n == 0, n == len(sizes) - 1
        out += bytes([(2 if first else 0) | (0x80 if last else 0), 127]) + size.to_bytes(8, "big") + bytes(size)
    return io.BytesIO(out)


@pytest.mark.parametrize("sizes", [(wheel.MAX_MESSAGE + 1,), (wheel.MAX_MESSAGE, 1)], ids=["in one part", "in two"])
def test_a_message_too_large_to_be_the_bars_is_refused(sizes):
    with pytest.raises(ConnectionError, match="too large"):
        wheel._read(frames(*sizes))


def test_the_largest_message_is_still_read():
    assert wheel._read(frames(wheel.MAX_MESSAGE)) == (2, bytes(wheel.MAX_MESSAGE))


def test_a_number_that_never_ends_is_refused():
    with pytest.raises(ValueError, match="too long"):
        wheel.steps(b"\x80" * 100 + b"\x01")

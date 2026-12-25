"""Start plays and pauses the music on a page with bars."""

from __future__ import annotations

import threading

import pytest
from plugins.busy_bar import music

from .test_animation import send
from .test_live import BARS, RESTING, bars_page, drawn, heights, now, show, text, timer_page  # noqa: F401
from .test_wheel import until


class Spotify:
    """FiestaBoard's Spotify plugin, as far as this one knows it."""

    def __init__(self, playing: bool) -> None:
        self.playing, self.asked = playing, 0
        self.error: Exception | None = None
        self.wait: threading.Event | None = None

    def toggle_playback(self) -> bool:
        self.asked += 1
        if self.wait:
            self.wait.wait(5)
        if self.error:
            raise self.error
        self.playing = not self.playing
        return self.playing


@pytest.fixture
def spotify(monkeypatch):
    fake = Spotify(playing=True)
    monkeypatch.setattr(music, "_spotify", lambda: fake)
    return fake


@pytest.fixture
def plugin(bar, make_plugin, spotify):
    built = make_plugin(native_rotation=True, font="3x5")
    show(built, bars_page())
    until(lambda: bar.feeds, "one page with bars is enough to listen for Start")
    return built


def bouncing(bar) -> bool:
    return "anim0" in bar.elements


def settle(plugin) -> None:
    """Wait for a press that is still being dealt with."""
    if plugin._asking:
        plugin._asking.join(5)


def test_start_pauses_and_the_bars_lie_down_at_once(bar, plugin, spotify):
    bar.press(2)
    until(lambda: not bouncing(bar), "the bars should rest")
    assert spotify.playing is False and heights(bar) == [1, 1, 1]


def test_start_plays_and_the_bars_get_up_at_once(bar, plugin, spotify):
    spotify.playing = False
    show(plugin, bars_page(RESTING))
    assert not bouncing(bar)
    bar.press(2)
    until(lambda: bouncing(bar), "the bars should bounce")
    assert spotify.playing is True


def test_older_news_does_not_undo_the_press(bar, plugin, spotify):
    plugin._start_pressed()
    settle(plugin)
    show(plugin, bars_page())  # drawn from what Spotify said before the press
    assert not bouncing(bar)


def test_once_the_page_agrees_it_is_believed_again(bar, plugin, spotify):
    plugin._start_pressed()
    settle(plugin)
    show(plugin, bars_page(RESTING))
    show(plugin, bars_page())  # someone pressed play on the phone
    assert bouncing(bar)


def test_a_page_that_never_agrees_wins_in_the_end(bar, plugin, spotify, now):  # noqa: F811
    plugin._start_pressed()
    settle(plugin)
    now.at += 60
    show(plugin, bars_page())
    assert bouncing(bar)


def test_presses_while_spotify_is_answering_are_dropped(bar, plugin, spotify):
    spotify.wait = threading.Event()
    plugin._start_pressed()
    until(lambda: spotify.asked, "asked")
    plugin._start_pressed()
    plugin._start_pressed()
    spotify.wait.set()
    settle(plugin)
    assert spotify.asked == 1


def test_a_failure_leaves_the_bars_and_the_wheel_alone(bar, plugin, spotify, caplog):
    spotify.error = RuntimeError("Spotify refused")
    bar.press(2)
    until(lambda: "Spotify refused" in caplog.text, "the reason should be in the log")
    settle(plugin)
    assert bouncing(bar)
    spotify.error = None
    bar.press(2)
    until(lambda: not bouncing(bar), "Start should still work")


@pytest.mark.parametrize("missing", [None, object()], ids=["not installed", "too old"])
def test_without_a_spotify_plugin_that_can_nothing_happens(bar, plugin, monkeypatch, missing, caplog):
    monkeypatch.setattr(music, "_spotify", lambda: missing)
    plugin._start_pressed()
    settle(plugin)
    assert bouncing(bar) and "Spotify plugin" in caplog.text


def test_start_means_nothing_to_spotify_on_other_pages(bar, make_plugin, spotify, now):  # noqa: F811
    plugin = make_plugin(native_rotation=True, font="3x5")
    show(plugin, drawn([text("HELLO", "#ffffff")]))
    plugin._start_pressed()
    show(plugin, timer_page())
    plugin._start_pressed()
    assert spotify.asked == 0 and plugin._timer.paused


def test_start_is_not_ours_once_the_page_is_dismissed(bar, plugin, spotify):
    bar.press_button()
    plugin._start_pressed()
    settle(plugin)
    assert spotify.asked == 0


def test_a_page_dismissed_while_spotify_answers_stays_away(bar, plugin, spotify):
    spotify.wait = threading.Event()
    plugin._start_pressed()
    until(lambda: spotify.asked, "asked")
    bar.press_button()
    spotify.wait.set()
    settle(plugin)
    assert not bar.elements


def test_the_press_does_not_outlive_its_pages(bar, plugin, spotify):
    plugin._start_pressed()
    settle(plugin)
    send(plugin, bars_page())
    assert bouncing(bar)


def test_the_real_registry_is_not_loaded_just_to_ask(monkeypatch):
    monkeypatch.setattr(music.registry, "plugin_registry_initialized", lambda: False)
    monkeypatch.setattr(music.registry, "get_plugin_registry", lambda: pytest.fail("loaded every plugin"))
    assert music._spotify() is None


def test_the_spotify_plugin_must_be_switched_on(monkeypatch):
    class Registry:
        on = True

        def get_plugin(self, plugin_id):
            return plugin_id

        def is_enabled(self, plugin_id):
            return self.on

    monkeypatch.setattr(music.registry, "plugin_registry_initialized", lambda: True)
    monkeypatch.setattr(music.registry, "get_plugin_registry", Registry)
    assert music._spotify() == "spotify"
    monkeypatch.setattr(Registry, "on", False)
    assert music._spotify() is None

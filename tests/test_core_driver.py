"""Core's driver in front of the plugin, as a real board runs it."""

from __future__ import annotations

from src.outputs.plugin_driver import OutputPluginDriver

from .conftest import MANIFEST, MANIFEST_ERRORS
from .test_writes import page


def test_the_manifest_loads_and_small_text_is_the_default(make_plugin):
    assert not MANIFEST_ERRORS
    assert MANIFEST.plugin_type == "output"
    assert make_plugin().board_geometry == (3, 18)


def test_a_long_session_never_opens_the_circuit_breaker(bar, make_plugin):
    now = [10_000.0]
    driver = OutputPluginDriver(make_plugin(), clock=lambda: now[0])
    bar.start_session()
    for _ in range(5):
        assert driver.send_characters(page(), with_outcome=True).throttled
        now[0] += 31
    bar.go_home()
    assert driver.send_characters(page(), with_outcome=True).was_sent


def test_core_waits_before_asking_a_busy_bar_again(bar, make_plugin):
    now = [20_000.0]
    driver = OutputPluginDriver(make_plugin(), clock=lambda: now[0])
    bar.start_session()
    driver.send_characters(page())
    now[0] += 10
    driver.send_characters(page())
    assert len(bar.draws()) == 1


def test_a_page_change_streams_a_transition_and_lands_on_the_new_page(bar, make_plugin):
    now = [30_000.0]
    plugin = make_plugin()
    driver = OutputPluginDriver(plugin, clock=lambda: now[0])
    driver.send_characters(page())
    now[0] += 2
    result = driver.render(page(66), with_outcome=True)
    assert result.was_sent
    assert len(bar.draws()) > 2
    assert bar.screen() == plugin.render(page(66))


def test_a_session_starting_mid_transition_stops_it(bar, make_plugin):
    now = [40_000.0]
    driver = OutputPluginDriver(make_plugin(), clock=lambda: now[0])
    driver.send_characters(page())
    now[0] += 2
    bar.on_draw = lambda count: bar.start_session() if count == 3 else None
    assert driver.render(page(66), with_outcome=True).throttled
    assert len(bar.draws()) == 4

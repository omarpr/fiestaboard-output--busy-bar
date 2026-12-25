"""Between writes: is our page still there, and if not, why?"""

from __future__ import annotations

import time

from .test_writes import page, write


def test_nothing_to_report_while_the_page_is_showing(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    bar.requests.clear()
    assert plugin.poll_device() is None
    assert bar.paths() == ["/api/screen"]


def test_nothing_is_asked_before_the_first_write(bar, make_plugin):
    assert make_plugin().poll_device() is None
    assert bar.requests == []


def test_a_session_is_left_alone_and_the_page_returns_after_it(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    bar.start_session()
    assert plugin.poll_device() is None
    assert plugin.poll_device() is None
    bar.go_home()
    news = plugin.poll_device()
    assert news.restarted and not news.overwritten


def test_a_page_dismissed_with_a_button_is_overwritten(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    bar.press_button()
    news = plugin.poll_device()
    assert news.overwritten and not news.restarted
    assert plugin.poll_device() is None, "each overwrite is reported once"


def test_a_reboot_is_a_restart(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    plugin._landed_at = time.monotonic() - 60
    bar.reboot()
    news = plugin.poll_device()
    assert news.restarted and not news.overwritten


def test_a_refused_write_is_left_to_cores_retry(bar, make_plugin):
    plugin = make_plugin()
    write(plugin, page())
    bar.start_session()
    write(plugin, page(64))
    bar.requests.clear()
    assert plugin.poll_device() is None
    assert bar.requests == []


def test_a_bar_that_answers_again_after_a_failure_gets_its_page_back(bar, make_plugin):
    plugin = make_plugin()
    bar.mode = "http_500"
    write(plugin, page())
    assert plugin.poll_device() is None, "still failing"
    bar.mode = "ok"
    assert plugin.poll_device().restarted

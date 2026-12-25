"""Test connection names the actual problem; Find my bar finds only bars."""

from __future__ import annotations

import pytest
from plugins.busy_bar import discovery

from src.plugins import OutputHttp

from .conftest import build


def test_a_reachable_bar_reports_its_firmware(make_plugin):
    check = make_plugin().check_connection()
    assert check.success and "1.6.2" in check.message


@pytest.mark.parametrize(
    ("setup", "says"),
    [
        ({"access": "disabled"}, "HTTP API access is turned off"),
        ({"access": "key", "password": "test_pass_1234"}, "password"),
        ({"api_semver": "24.3.0"}, "1.3.1"),
        ({"mode": "garbage"}, "not like a BUSY Bar"),
        ({"mode": "http_500"}, "500"),
    ],
)
def test_each_problem_has_its_own_message(bar, make_plugin, setup, says):
    for name, value in setup.items():
        setattr(bar, name, value)
    check = make_plugin(password="wrong").check_connection()
    assert not check.success
    assert says in check.message
    assert check.troubleshooting


def test_an_unreachable_bar(bar):
    host = bar.host
    bar.stop()
    check = build({"host": host}).check_connection()
    assert not check.success and check.failure == "unreachable"


def test_no_address_is_said_plainly():
    check = build({"host": ""}).check_connection()
    assert not check.success and "address" in check.message


def test_a_fenced_host_is_not_contacted(bar, make_plugin, monkeypatch):
    monkeypatch.setenv("FIESTABOARD_OUTPUTS_ALLOW_HOSTS", "192.0.2.1")
    assert make_plugin().check_connection().failure == "blocked"
    assert bar.requests == []


def test_a_sweep_finds_the_bar_even_with_access_turned_off(bar):
    bar.access = "disabled"
    ip, port = bar.host.split(":")
    (found,) = discovery.sweep(OutputHttp(), [(ip, int(port))])
    assert found["host"] == bar.host and found["ip"] == ip


def test_a_sweep_ignores_other_web_servers(bar):
    bar.mode = "garbage"
    ip, port = bar.host.split(":")
    assert discovery.sweep(OutputHttp(), [(ip, int(port))]) == []


def test_find_my_bar_searches_the_network_it_is_given(make_plugin, monkeypatch):
    asked = []
    monkeypatch.setattr(discovery, "sweep", lambda http, targets, **kw: asked.extend(targets) or [])
    outcome = make_plugin().action_find_bar({"subnet": "192.0.2.0/30"})
    assert outcome.status == "error", "192.0.2.0/24 is a documentation range"
    outcome = make_plugin().action_find_bar({"subnet": "192.168.7.0/30"})
    assert outcome.status == "warning" and outcome.guidance
    assert ("192.168.7.1", 80) in asked and ("10.0.4.20", 80) in asked


def test_find_my_bar_lists_what_it_found(make_plugin, monkeypatch):
    hit = discovery.device("192.168.7.9", 80)
    monkeypatch.setattr(discovery, "sweep", lambda http, targets, **kw: [hit])
    assert make_plugin().action_find_bar({"subnet": "192.168.7.0/28"}).devices == (hit,)


def test_a_network_too_large_to_search_is_refused(make_plugin):
    outcome = make_plugin().action_find_bar({"subnet": "10.0.0.0/8"})
    assert outcome.status == "error" and "too large" in outcome.message

"""A mock bar on loopback and plugins built the way core builds them.

pytest-socket allows 127.0.0.1 only, so no test can reach a real device.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from plugins.busy_bar import BusyBar

from src.plugins.manifest import load_manifest

from .mock_bar import MockBar

PLUGIN_DIR = Path(__file__).resolve().parent.parent
MANIFEST, MANIFEST_ERRORS = load_manifest(PLUGIN_DIR / "manifest.json")


def model_in(font: str) -> dict:
    """The device model core binds to a board that chose *font*."""
    return {**MANIFEST.output.model(0), "font": font, "charset": f"led_{font}"}


def build(config: dict) -> BusyBar:
    plugin = BusyBar("board-test", config)
    plugin.bind_manifest(MANIFEST.output)
    if "font" in config:
        plugin.bind_board(device_model=model_in(config["font"]))
    plugin.STREAM_STEP_S = 0.0
    plugin.CONNECT_TIMEOUT_S = plugin.READ_TIMEOUT_S = 0.5
    plugin.open()
    return plugin


@pytest.fixture
def bar():
    device = MockBar().start()
    yield device
    device.stop()


@pytest.fixture
def make_plugin(bar):
    built = []

    def factory(**config) -> BusyBar:
        plugin = build({"host": bar.host, **config})
        built.append(plugin)
        return plugin

    yield factory
    for plugin in built:
        plugin.close()

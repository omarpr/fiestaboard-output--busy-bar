"""FiestaBoard's output conformance suite, against the plugin as shipped."""

from __future__ import annotations

import pytest
from plugins.busy_bar import BusyBar

from src.outputs.conformance import OutputConformanceSuite

from .conftest import PLUGIN_DIR


@pytest.mark.parametrize("rule", OutputConformanceSuite.RULES)
def test_the_plugin_is_conformant(rule):
    OutputConformanceSuite(
        plugin_dir=PLUGIN_DIR,
        factory=lambda board_id, config, transport: BusyBar(board_id, config),
        config={"host": "192.0.2.10", "password": "test_pass_1234"},
    ).assert_conformant((rule,))

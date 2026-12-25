"""Play and pause, through FiestaBoard's own Spotify plugin.

That plugin holds the sign-in, so this one never sees it. Spotify acts on
whichever of the account's devices is playing.
"""

from __future__ import annotations

import logging
from typing import Any

from src.plugins import registry

logger = logging.getLogger(__name__)


def _spotify() -> Any:
    """The Spotify plugin, if it is installed and switched on."""
    if not registry.plugin_registry_initialized():
        return None
    plugins = registry.get_plugin_registry()
    return plugins.get_plugin("spotify") if plugins.is_enabled("spotify") else None


def toggle() -> bool | None:
    """Pause what plays, or play what is paused. Whether it plays now;
    ``None``, with the reason in the log, if nothing changed."""
    ask = getattr(_spotify(), "toggle_playback", None)
    if ask is None:
        logger.warning("BUSY Bar: Start needs a Spotify plugin that is switched on and can play and pause")
        return None
    try:
        return bool(ask())
    except Exception as exc:  # another plugin's code: whatever goes wrong there, the wheel keeps working
        logger.warning("BUSY Bar: Start could not play or pause: %s", exc)
        return None

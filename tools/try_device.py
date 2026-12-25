"""Check this plugin against a real BUSY Bar. Draws test pages for a few seconds.

    BAR_HOST=192.168.1.50 BAR_PASSWORD=... ./tools/try_device.sh /path/to/FiestaBoard

Draws each text size, reads the screen back and compares it pixel by pixel, then
measures how fast the bar takes frames. It changes no settings on the bar, and
removes its drawing when it finishes.
"""

from __future__ import annotations

import os
import sys
import time

from plugins.busy_bar import BusyBar
from tests.conftest import MANIFEST, model_in

from src.markup import message_to_grid
from src.plugins import CancelToken

PAGES = {
    "3x5": (3, 18, "HELLO BUSY BAR\n{green:72F SUNNY}\n{63}{64}{65}{66}{67}{68} ROW 3"),
    "5x7": (2, 12, "{red:LARGE} TEXT\n{63}{64}{65}{66} 1234"),
}


def main() -> int:
    config = {"host": os.environ.get("BAR_HOST", ""), "password": os.environ.get("BAR_PASSWORD", "")}
    config["screen_sharing"] = os.environ.get("BAR_SHARING", "share")
    failures = 0
    plugin = None
    for font, (rows, cols, text) in PAGES.items():
        plugin = BusyBar("try-device", {**config, "font": font})
        plugin.bind_manifest(MANIFEST.output)
        plugin.bind_board(device_model=model_in(font))
        check = plugin.check_connection()
        if not check.success:
            print(f"FAIL connection: {check.message}", *(check.troubleshooting or ()), sep="\n     ")
            return 1
        if font == "3x5":
            print(f"ok   {check.message}")
        cells = message_to_grid(text, rows, cols, extended_markup=True, preserve_case=True)
        result = plugin.write_cells(cells, native=None, cancel=CancelToken())
        if result.throttled:
            print("FAIL the bar is in use: end the busy session or close the app on it (or set BAR_SHARING=top), then run this again")
            return 1
        if not result.was_sent:
            print(f"FAIL {font}: the bar did not take the page")
            return 1
        time.sleep(0.5)
        wanted, got = plugin.render(cells), plugin._screen()
        off = [abs(a - b) for a, b in zip(wanted, got, strict=False)]
        exact = wanted == got
        failures += not exact
        detail = "" if exact else f": {sum(map(bool, off))} values differ, by up to {max(off, default=0)}"
        print(f"{'ok  ' if exact else 'FAIL'} {font} page read back {'exactly' if exact else 'differently'}{detail}")
        time.sleep(4)
    red, blue = bytes([200, 0, 0]) * 1152, bytes([0, 0, 200]) * 1152
    times = []
    for index in range(20):
        started = time.monotonic()
        if not plugin._send(blue if index % 2 else red, CancelToken()).was_sent:
            print("FAIL speed: the bar refused a frame")
            failures += 1
            break
        times.append(time.monotonic() - started)
    if times:
        times.sort()
        print(f"ok   a frame takes {times[len(times) // 2] * 1000:.0f} ms (slowest {times[-1] * 1000:.0f} ms)")
    plugin._request("DELETE", "/api/display/draw?application_name=fiestaboard")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

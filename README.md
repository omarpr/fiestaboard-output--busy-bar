# BUSY Bar Output Plugin

Show your FiestaBoard pages on a [BUSY Bar](https://busy.app) over your local network.

**→ [Setup Guide](./docs/SETUP.md)**

> **Early version.** Pages are verified on a real bar over USB. Some behavior is not; see [Checked on a device](#checked-on-a-device).

## Overview

The bar becomes one more display in FiestaBoard. Its front screen shows 3 rows of 18 characters in small text, enough for any Vestaboard Note page, or 2 rows of 12 in large text. Colored text, tiles, icons and pixel canvases all work.

It needs FiestaBoard 10.3.0 and BUSY Bar firmware 1.3.1, or later.

## Sharing the bar

| What happens on the bar | What the page does |
|---|---|
| A busy session starts, or is paused | Hides. No display can cover a session |
| The session ends | Returns within about 30 seconds |
| An app is opened | Hides until the app closes, or stays on top if you choose **Stay on top of apps** |
| A button other than **Start** is pressed | Hides, and returns within about 30 seconds unless **Restore automatically** is off |

- The first press of any other button only dismisses the page. Press again to do what you meant.
- The bar does not go to sleep while a page is showing.
- The back screen shows the bar's own copy of the page.

## Several pages on the scroll wheel

1. Make a timed collection of the pages you want.
2. Turn on **Switch pages with the scroll wheel** for this display, and show the collection on it.
3. Turn the wheel. Past the last page comes the first.

A page stays until you turn the wheel; the collection's timer is not used. The wheel only turns pages while one is showing, so the bar's own menus and apps keep it to themselves. The same goes for Start. FiestaBoard learns which page is showing within about 30 seconds.

## Live parts of a page

With **Switch pages with the scroll wheel** on, a canvas can hold parts that move by themselves. Draw a sample in exactly one of these colors, and the bar shows the live thing in its place. Everywhere else the colors look like plain white and green.

| Color | Draw | The bar shows |
|-------|------|---------------|
| `#fffffe` | `00:00` | Time since you turned to the page. **Start** pauses and continues it. |
| `#fffffd` | `12:34 AM` | The time with seconds, 12-hour, from the bar's own clock |
| `#fffffb` | `12:34 AM` | The same, with AM or PM in small letters after the seconds. In the 5x7 font it needs 56 pixels, so put the sample's right edge at least that far in. |
| `#fffffc` | A long text on canvases stacked on one area, each moved left by one more width. Put the start of the text last. | The text gliding by in full, if it does not fit |
| `#1fd760` | Bars side by side | The bars bouncing, each in its own color from red to violet. **Start** pauses the music. They do not follow the music; the bar cannot hear it. |
| `#1fd761` | The same bars, for while the music is paused | The bars lying flat and dim. **Start** plays the music. |

The timer and the clock need the 3x5 or 5x7 font. They keep their right edge and grow to the left. The scrolling text and the bars also work without the scroll wheel setting, but **Start** needs it.

**Playing and pausing** goes through FiestaBoard's Spotify plugin, on whichever of your devices is playing. It needs Spotify Premium and a version of that plugin that can play and pause; if you signed in to Spotify before, press **Reconnect** in its settings once. Draw the bars at full height in both colors, so the bar knows how tall they are when the music starts again. FiestaBoard's own preview shows them standing in both. On a page with a timer, **Start** belongs to the timer.

## Configuration

| Setting | Default | What it does |
|---|---|---|
| Bar address | Required | The bar's IP address |
| HTTP API password | Empty | Needed over Wi-Fi when you set one. Not needed over USB |
| When the bar is in use | Give way to apps | Whether an open app hides the page |
| Switch pages with the scroll wheel | Off | The wheel turns a collection's pages |
| Text size | Small | Small is 3 × 18, Large is 2 × 12 |
| Tile style | Gaps | Seamless joins neighboring tiles of one color |
| Block padding | Off | Grows the background of highlighted text by a pixel |

## How it works

Each frame is one `POST /api/display/draw` with the pixels inside it. Only animations are stored on the bar, as small files; unused ones are deleted once there are more than 16.

**Three rows on 16 pixels.** Three rows of small text need 17 pixel rows. The plugin leaves out the dark row between the second and third, so those two touch; the preview still shows the gap. Leave the third row empty and the other two are centered with their gap. A canvas pixel on that row (the twelfth) is not shown.

**The wheel** is read from the bar's live feed, `/api/status/ws`, a connection that stays open only while a collection is on the wheel. The bar allows four at a time.

**Transitions** are sent as separate frames, 5 a second.

**Animated canvases.** Put two to eight [pixel canvases](https://fiestaboard.app/docs/features/pixel-canvases) on exactly the same area, and the bar plays them in page order as a loop, 6 frames a second. It loops the file by itself, so nothing is sent while it plays. FiestaBoard's own preview shows the last canvas only.

## Checked on a device

On firmware 1.6.2, over USB:

- Small and large pages read back from the screen exactly as sent.
- An animated canvas loops at the right speed while the text beside it stays still.
- A frame takes about 13 ms (slowest of 20: 25 ms).
- Pressing **Start** plays and pauses Spotify, and the page stays.
- With an app from the bar's catalog open, a page gives way by default and shows with **Stay on top of apps**.

Still open:

- The wheel in everyday use. It was checked with input sent through the bar's API.
- Wi-Fi: access with a password, and the frame rate.
- How a busy session, the Settings screen and a restart behave in practice.
- Battery life with a page always showing.

`BAR_HOST=192.168.1.50 BAR_PASSWORD=your-password tools/try_device.sh ../FiestaBoard` repeats the page and speed checks. Add `BAR_SHARING=top` if an app is open on the bar.

## Development

`./run_tests.sh /path/to/FiestaBoard` runs the tests, including FiestaBoard's conformance suite. `tests/mock_bar.py` follows the firmware's rules for priorities, element ids and bitmaps.

## Credits

Structure and network search are adapted from FiestaBoard's Divoom Pixoo plugin. Fitting three rows on 16 pixels is an idea from Oliver Rummeyer's [Ulanzi TC002 plugin](https://github.com/rummeyer/fiestaboard-output--ulanzi-tc002).

## Author

<a href="https://github.com/omarpr">
  <img src="https://avatars.githubusercontent.com/u/4412916?v=4" width="88" height="88" alt="omarpr"><br>
  <sub><b>omarpr</b></sub>
</a>

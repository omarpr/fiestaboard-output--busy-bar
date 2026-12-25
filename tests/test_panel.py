"""72 x 17 rendered rows to the 72 x 16 panel, and pixels to XPM bitmaps."""

from __future__ import annotations

from plugins.busy_bar.panel import HEIGHT, WIDTH, draw_elements, squeeze

from .mock_bar import decode_xpm

ROW = WIDTH * 3


def numbered(dark: tuple[int, ...] = ()) -> bytes:
    """17 rows, row n filled with the value n + 1, except the *dark* ones."""
    return b"".join(bytes([0 if y in dark else y + 1]) * ROW for y in range(17))


def rows(pixels: bytes) -> list[int]:
    assert len(pixels) == ROW * HEIGHT
    return [pixels[y * ROW] for y in range(HEIGHT)]


def test_small_text_drops_the_gap_between_rows_two_and_three():
    assert rows(squeeze(numbered(), "3x5", centred=False)) == [*range(1, 12), *range(13, 18)]


def test_large_text_drops_the_blank_bottom_line_and_no_letter_pixels():
    assert rows(squeeze(numbered(), "5x7", centred=False)) == list(range(1, 17))


def test_a_centred_page_moves_down_two_lines_and_keeps_its_gap():
    pixels = squeeze(numbered(dark=tuple(range(11, 17))), "3x5", centred=True)
    assert rows(pixels) == [0, 0, *range(1, 12), 0, 0, 0]


def test_a_page_of_few_colours_is_one_exact_full_screen_bitmap():
    pixels = bytes([255, 0, 0] * 600 + [0, 9, 255] * 552)
    (element,) = draw_elements(pixels)
    assert (element["x"], element["y"]) == (0, 0)
    width, height, decoded = decode_xpm(element["data"])
    assert (width, height, b"".join(decoded)) == (72, 16, pixels)


def test_thirty_two_colours_still_fit_one_bitmap_and_thirty_three_do_not():
    def page(colours: int) -> bytes:
        return b"".join(bytes([i % colours, 0, 0]) for i in range(WIDTH * HEIGHT))

    assert len(draw_elements(page(32))) == 1
    assert len(draw_elements(page(33))) == 36

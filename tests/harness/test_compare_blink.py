"""The selected-unit square blinks between white and light grey; that alone is not a difference."""
import capture  # noqa: E402
import spike as s
import compare_captures as cc

from support import panel_png  # noqa: E402
PANEL = (19, 25, 245, 163)       # the panel interior inside the 268x192 crop of the 2048x1152 frame


def load():
    return (capture.read_png(panel_png("panel-204-stock")), capture.read_png(panel_png("panel-204-off")))


def edit(pic, pixels, rgb):
    w, h, bpp, rows = pic
    rows = [bytearray(r) for r in rows]
    for x, y in pixels:
        rows[y][x * bpp:x * bpp + 3] = bytes(rgb)
    return (w, h, bpp, [bytes(r) for r in rows])


def test_the_real_pair_differs_only_by_the_blinking_square_and_is_identical():
    a, b = load()
    res = cc.compare(a, b, PANEL)
    assert res["identical"] and res["raw_different"] == 195 and len(res["tolerated_blink"]) == 1
    assert res["tolerated_blink"][0] == (134, 107, 148, 119)


def test_strict_mode_still_counts_the_blink():
    a, b = load()
    assert not cc.compare(a, b, PANEL, tolerate_blink=False)["identical"]


def test_a_terrain_change_beside_the_blink_is_still_different():
    a, b = load()
    b = edit(b, [(40, 40)], (30, 90, 30))
    res = cc.compare(a, b, PANEL)
    assert not res["identical"] and res["different"] == 1 and res["bounding_box"] == (40, 40, 40, 40)


def test_a_colour_change_where_the_blink_is_is_different():
    a, b = load()
    b = edit(b, [(x, y) for x in range(134, 149) for y in range(107, 120)], (200, 30, 30))
    assert not cc.compare(a, b, PANEL)["identical"]


def test_a_grey_change_elsewhere_that_is_not_a_filled_square_is_different():
    a, b = load()
    line = [(x, 150) for x in range(50, 60)]
    a, b = edit(a, line, (240, 240, 240)), edit(b, line, (200, 200, 200))
    assert not cc.compare(a, b, PANEL)["identical"]          # one pixel high: a line, but also under 90% fill? it is filled; size


# ---- the faint-difference tolerance (owner decision 2026-12-14; wpf run 5: 1 pixel of 37,961, 1 level, at the view-box edge)

def test_constants_are_the_ones_named():
    assert cc.FAINT_MAX_PIXELS == 4 and cc.FAINT_MAX_DELTA == 1


def test_one_pixel_one_level_off_passes_and_is_reported():
    a, b = load()
    a = b                                                       # no blink: the same picture twice, then one pixel moved by one level
    px = a[3][40][40 * a[2]:40 * a[2] + 3]
    b = edit(a, [(40, 40)], tuple(min(255, v + 1) for v in px))
    res = cc.compare(a, b, PANEL)
    assert res["identical"] and not res["byte_identical"] and res["different"] == 0
    assert res["raw_different"] == 1 and res["raw_max_channel_difference"] == 1
    assert res["tolerated_faint"]["count"] == 1 and res["tolerated_faint"]["max_delta"] == 1 and res["tolerated_faint"]["pixels"] == [(40, 40)]
    assert res["tolerated_faint"]["limit_pixels"] == cc.FAINT_MAX_PIXELS


def test_strict_mode_counts_the_faint_pixel():
    a, _ = load()
    px = a[3][40][40 * a[2]:40 * a[2] + 3]
    b = edit(a, [(40, 40)], tuple(min(255, v + 1) for v in px))
    res = cc.compare(a, b, PANEL, tolerate_blink=False)
    assert not res["identical"] and res["different"] == 1 and res["tolerated_faint"] is None and res["max_channel_difference"] == 1


def test_one_pixel_two_levels_off_is_a_difference():
    a, _ = load()
    px = a[3][40][40 * a[2]:40 * a[2] + 3]
    b = edit(a, [(40, 40)], tuple(min(255, v + 2) if v < 250 else v - 2 for v in px))
    res = cc.compare(a, b, PANEL)
    assert not res["identical"] and res["different"] == 1 and res["tolerated_faint"] is None


def test_more_than_the_limit_of_faint_pixels_is_a_difference():
    a, _ = load()
    spots = [(40 + i, 40) for i in range(cc.FAINT_MAX_PIXELS + 1)]
    b = a
    for x, y in spots:
        px = b[3][y][x * b[2]:x * b[2] + 3]
        b = edit(b, [(x, y)], tuple(v + 1 if v < 255 else v - 1 for v in px))
    res = cc.compare(a, b, PANEL)
    assert not res["identical"] and res["different"] == cc.FAINT_MAX_PIXELS + 1 and res["max_channel_difference"] == 1
    # exactly the limit is tolerated
    b = a
    for x, y in spots[:cc.FAINT_MAX_PIXELS]:
        px = b[3][y][x * b[2]:x * b[2] + 3]
        b = edit(b, [(x, y)], tuple(v + 1 if v < 255 else v - 1 for v in px))
    assert cc.compare(a, b, PANEL)["identical"]


def test_a_byte_identical_pair_reports_no_faint_tolerance():
    a, _ = load()
    res = cc.compare(a, a, PANEL)
    assert res["identical"] and res["byte_identical"] and res["tolerated_faint"] is None and res["raw_max_channel_difference"] == 0

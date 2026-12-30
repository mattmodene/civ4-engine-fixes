"""compare_captures: identical, different (with the box), and not comparable."""
import capture  # noqa: E402
import spike as s
import compare_captures as c


def png(tmp_path, name, w, h, paint=None):
    rows = [bytes([10, 20, 30]) * w for _ in range(h)]
    rows = [bytearray(r) for r in rows]
    for (x, y), rgb in (paint or {}).items():
        rows[y][x * 3:x * 3 + 3] = bytes(rgb)
    p = tmp_path / name
    capture.write_png(p, w, h, [bytes(r) for r in rows])
    return p


def test_identical(tmp_path):
    a, b = png(tmp_path, "a.png", 20, 10), png(tmp_path, "b.png", 20, 10)
    assert c.main([str(a), str(b), "--rect", "2,2,10,6", "--rect-only"]) == 0


def test_a_difference_inside_the_rectangle_is_found_with_its_box(tmp_path):
    a = png(tmp_path, "a.png", 20, 10)
    b = png(tmp_path, "b.png", 20, 10, {(5, 4): (14, 20, 30), (7, 6): (10, 20, 50)})
    r = c.compare(capture.read_png(a.read_bytes()), capture.read_png(b.read_bytes()), (2, 2, 10, 6))
    assert r["different"] == 2 and r["max_channel_difference"] == 20 and r["bounding_box"] == (5, 4, 7, 6)
    assert c.main([str(a), str(b), "--rect", "2,2,10,6", "--rect-only"]) == 1


def test_a_difference_outside_the_rectangle_is_not_counted(tmp_path):
    a = png(tmp_path, "a.png", 20, 10)
    b = png(tmp_path, "b.png", 20, 10, {(18, 0): (0, 0, 0)})
    assert c.main([str(a), str(b), "--rect", "2,2,10,6", "--rect-only"]) == 0


def test_not_comparable(tmp_path):
    a, b = png(tmp_path, "a.png", 20, 10), png(tmp_path, "b.png", 21, 10)
    assert c.main([str(a), str(b), "--rect", "0,0,5,5", "--rect-only"]) == 2          # sizes differ
    assert c.main([str(a), str(a), "--rect", "0,0,50,5", "--rect-only"]) == 2         # rectangle outside
    assert c.main([str(a), str(a), "--rect", "0,0,5", "--rect-only"]) == 2            # not four numbers
    (tmp_path / "x.png").write_bytes(b"nope")
    assert c.main([str(a), str(tmp_path / "x.png"), "--rect", "0,0,5,5", "--rect-only"]) == 2


def framed(tmp_path, name, box, extra=None):
    """A 40x30 picture, background (10, 20, 30), a lighter image at box = (x, y, w, h)."""
    x, y, w, h = box
    paint = {(i, j): (200, 100, 50) for i in range(x, x + w) for j in range(y, y + h)}
    paint.update(extra or {})
    return png(tmp_path, name, 40, 30, paint)


ARGS = ["--search", "0,0,40,30", "--background", "10,20,30"]


def test_the_same_view_is_checked_and_a_match_says_so(tmp_path, capsys):
    a, b = framed(tmp_path, "a.png", (5, 5, 20, 10)), framed(tmp_path, "b.png", (5, 5, 20, 10))
    assert c.main([str(a), str(b), "--rect", "5,5,20,10", *ARGS]) == 0
    assert "IDENTICAL (view checked)" in capsys.readouterr().out


def test_a_moved_or_resized_minimap_is_refused_not_compared(tmp_path, capsys):
    a = framed(tmp_path, "a.png", (5, 5, 20, 10))
    moved = framed(tmp_path, "m.png", (6, 5, 20, 10))
    resized = framed(tmp_path, "r.png", (5, 5, 21, 10))
    for other in (moved, resized):
        assert c.main([str(a), str(other), "--rect", "0,0,40,30", *ARGS]) == 2
        assert "views differ" in capsys.readouterr().err


def test_a_rect_that_does_not_hold_the_image_and_a_missing_image_are_refused(tmp_path, capsys):
    a, b = framed(tmp_path, "a.png", (5, 5, 20, 10)), framed(tmp_path, "b.png", (5, 5, 20, 10))
    assert c.main([str(a), str(b), "--rect", "6,5,10,10", *ARGS]) == 2
    assert "does not hold" in capsys.readouterr().err
    png(tmp_path, "e.png", 40, 30)
    flat = tmp_path / "bg.png"
    capture.write_png(flat, 40, 30, [bytes([10, 20, 30]) * 40 for _ in range(30)])
    assert c.main([str(flat), str(a), "--rect", "0,0,40,30", *ARGS]) == 2


def test_without_search_the_check_is_demanded_and_rect_only_says_it_was_skipped(tmp_path, capsys):
    a = framed(tmp_path, "a.png", (5, 5, 20, 10))
    assert c.main([str(a), str(a), "--rect", "5,5,20,10"]) == 2
    assert c.main([str(a), str(a), "--rect", "5,5,20,10", "--rect-only"]) == 0
    assert "VIEW NOT CHECKED" in capsys.readouterr().out

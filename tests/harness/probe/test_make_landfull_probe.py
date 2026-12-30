"""The land-to-the-top probe variant: one line changed, land under every FIX-001 marker plot."""
import importlib.util
import sys
import types

import pytest

import markers  # noqa: E402
import spike as s
import make_landfull_probe as m

SIZES = [(132, 88), (256, 204), (400, 128), (232, 224), (128, 400), (232, 208), (128, 300)]


def _load(path, name, monkeypatch):
    monkeypatch.setitem(sys.modules, "CvPythonExtensions", types.ModuleType("CvPythonExtensions"))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def variant(tmp_path, monkeypatch):
    out = tmp_path / "SizeProbe.py"
    out.write_text(m.make_variant(m.DEFAULT_SOURCE.read_text(encoding="utf-8")), encoding="utf-8")
    return _load(out, "probe_variant", monkeypatch)


def test_only_one_line_differs():
    src = m.DEFAULT_SOURCE.read_text(encoding="utf-8").splitlines()
    new = m.make_variant("\n".join(src) + "\n").splitlines()
    diff = [(a, b) for a, b in zip(src, new) if a != b]
    assert len(src) == len(new) and len(diff) == 1


@pytest.mark.parametrize("w,h", SIZES)
def test_every_marker_plot_is_on_land_without_snapping(variant, w, h):
    first, last = variant.land_rows(h)
    assert (first, last) == (2, h - 3)
    for x, y in markers.marker_plots(w, h):
        assert first <= y <= last and 0 <= x < w


@pytest.mark.parametrize("w,h", SIZES)
def test_the_stock_probe_leaves_three_markers_in_the_sea(w, h, monkeypatch):
    """The reason for the variant: with the stock block, three of five plots are more than three plots from land."""
    stock = _load(m.DEFAULT_SOURCE, "probe_stock", monkeypatch)
    first, last = stock.land_rows(h)
    far = [p for p in markers.marker_plots(w, h) if not (first - markers.SNAP_RADIUS <= p[1] <= last + markers.SNAP_RADIUS)]
    assert len(far) == 3


def test_refuses_a_probe_that_changed():
    with pytest.raises(ValueError):
        m.make_variant("nothing here\n")
    with pytest.raises(ValueError):
        m.make_variant(m.OLD * 2)


def test_never_overwrites(tmp_path):
    assert m.main(["--out", str(tmp_path)]) == 0
    assert m.main(["--out", str(tmp_path)]) == 4

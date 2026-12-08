import re

import numpy as np
import pytest

from flowkey_dl import load_capture, save_pdf, stitch
from flowkey_dl.flowkey_dl_capture import song_title
from flowkey_dl.flowkey_dl_cli import main as cli_main
from flowkey_dl.layout import A4_PORTRAIT, layout_sheet
from test_capture import make_capture, write

W, H = A4_PORTRAIT
MARGIN = 140


def strip(tmp_path, css=3430, name="s.json"):
    image, _ = stitch(load_capture(write(tmp_path, make_capture(sheet_css=css), name)))
    return image


def systems(page):
    """(top, bottom, rightmost ink column) of each system on a page."""
    a = np.asarray(page) < 128
    rows = a.any(1)
    bands, start = [], None
    for y, r in enumerate(np.append(rows, False)):
        if r and start is None:
            start = y
        elif not r and start is not None:
            if y - start > 100:      # skip text lines (title, page numbers)
                cols = np.where(a[start:y].any(0))[0]
                bands.append((start, y, cols.max()))
            start = None
    return bands


def test_lines_are_justified_to_the_margins(tmp_path):
    pages = layout_sheet(strip(tmp_path, 8000), "Title")
    bands = [b for p in pages for b in systems(p)]
    assert len(bands) >= 3
    for top, bottom, right in bands[:-1]:
        assert abs(right - (W - MARGIN - 1)) <= 3


def test_everything_stays_inside_the_margins(tmp_path):
    for page in layout_sheet(strip(tmp_path, 20000), "Title", "Artist"):
        ink = np.asarray(page) < 128
        ys, xs = np.where(ink)
        assert xs.min() >= MARGIN - 2 and xs.max() <= W - MARGIN + 2
        assert ys.min() >= MARGIN - 40 and ys.max() <= H - MARGIN + 60


def test_auto_fit_never_adds_pages(tmp_path):
    image = strip(tmp_path, 20000)
    assert len(layout_sheet(image, "T")) <= len(layout_sheet(image, "T", scale=1.0))


def test_auto_fit_makes_short_songs_bigger(tmp_path):
    image = strip(tmp_path)
    auto = systems(layout_sheet(image, "T")[0])
    normal = systems(layout_sheet(image, "T", scale=1.0)[0])
    assert auto[0][1] - auto[0][0] > normal[0][1] - normal[0][0]


def test_long_song_has_numbered_pages(tmp_path):
    pages = layout_sheet(strip(tmp_path, 40000), "Title", scale=1.0)
    assert len(pages) >= 2
    for p in pages:   # page number drawn near the bottom
        assert (np.asarray(p)[H - MARGIN - 20:, :] < 128).any()


def test_selected_measures_make_fewer_lines(tmp_path):
    image = strip(tmp_path, 8000)
    all_lines = sum(len(systems(p)) for p in layout_sheet(image, scale=1.0))
    some = sum(len(systems(p)) for p in layout_sheet(image, scale=1.0, sel_measures="2-5"))
    assert some < all_lines


def test_forced_break_adds_a_line(tmp_path):
    image = strip(tmp_path, 8000)
    base = layout_sheet(image, scale=1.0)
    n = sum(len(systems(p)) for p in base)
    forced = layout_sheet(image, scale=1.0, break_measures="2")
    assert sum(len(systems(p)) for p in forced) >= n


def test_pdf_pages_are_a4(tmp_path):
    out = tmp_path / "a4.pdf"
    save_pdf(layout_sheet(strip(tmp_path), "T"), out)
    box = re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+) ?\]", out.read_bytes())
    w_pt, h_pt = float(box.group(1)), float(box.group(2))
    assert abs(w_pt - 595) < 2 and abs(h_pt - 842) < 2


def test_cli_uses_the_song_name_as_title(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cap = make_capture()
    cap["pageTitle"] = "Test Song - flowkey"
    p = write(tmp_path, cap, "cap.json")
    assert cli_main([str(p), "out.pdf"]) == 0
    assert cli_main([str(p), "notitle.pdf", "-t", ""]) == 0


@pytest.mark.parametrize("raw, title", [
    ("My Song - flowkey", "My Song"), ("Song | flowkey", "Song"),
    ("flowkey – Für Elise", "Für Elise"), ("flowkey", None), (None, None), ("Plain", "Plain"),
])
def test_song_title(raw, title):
    assert song_title(raw) == title


# --- repeating the opening clefs: only when they cannot be wrong --------------

def clef_sheet(change_at=None, double_bar_at=None, with_clefs=True, n_bars=8, bar_w=400):
    """Made-up grand staff with clef-like glyphs, a time signature and bar
    lines. change_at=b puts a smaller copy of the top clef into the bottom
    staff in measure b (a clef change); double_bar_at=b makes bar line b double."""
    from PIL import Image, ImageDraw
    w, h = 60 + n_bars * bar_w, 380
    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    tops = (56, 265)
    for top in tops:
        for k in range(5):
            d.rectangle([0, top + 18 * k, w, top + 18 * k + 1], fill=0)
    d.rectangle([30, tops[0], 32, tops[1] + 73], fill=0)            # system start line
    if with_clefs:
        d.ellipse([44, 40, 76, 150], outline=0, width=5)               # "clef" in the top staff
        d.rectangle([58, 30, 62, 160], fill=0)
        d.arc([44, 262, 78, 318], 300, 140, fill=0, width=6)          # "clef" in the bottom staff
        d.ellipse([82, 270, 88, 276], fill=0)
        d.ellipse([82, 290, 88, 296], fill=0)
    for top in tops:                                                   # time signature
        d.rectangle([110, top, 116, top + 72], fill=0)
    for b in range(1, n_bars + 1):                                     # bar lines
        x = 60 + b * bar_w
        d.rectangle([x - 2, tops[0], x, tops[1] + 73], fill=0)
        if b == double_bar_at:
            d.rectangle([x + 8, tops[0], x + 13, tops[1] + 73], fill=0)
    for b in range(n_bars):                                            # notes
        for k in range(3):
            x = 60 + b * bar_w + 120 + 90 * k
            d.ellipse([x, 80 + 9 * k, x + 18, 92 + 9 * k], fill=0)
            d.ellipse([x, 290 - 9 * k, x + 18, 302 - 9 * k], fill=0)
    if change_at:
        glyph = img.crop((40, 26, 92, 164)).resize((37, 99))           # smaller copy of the top clef
        img.paste(glyph, (60 + change_at * bar_w + 20, 250))
    return np.asarray(img)


def test_clefs_are_repeated_when_nothing_changes():
    from flowkey_dl.layout import _analyse
    assert _analyse(clef_sheet())["header"] is not None


def test_clefs_are_not_repeated_after_a_clef_change(capsys):
    from flowkey_dl.layout import _analyse
    assert _analyse(clef_sheet(change_at=4))["header"] is None
    assert "clef changes during the song (measure 5)" in capsys.readouterr().out


def test_clefs_are_not_repeated_after_a_double_bar(capsys):
    from flowkey_dl.layout import _analyse
    assert _analyse(clef_sheet(double_bar_at=4))["header"] is None
    assert "double bar line" in capsys.readouterr().out


def test_clefs_are_not_repeated_when_unsure():
    from flowkey_dl.flowkey_dl import clef_changes
    from flowkey_dl.layout import _analyse
    sheet = clef_sheet(with_clefs=False)
    assert clef_changes(sheet) is None
    assert _analyse(sheet)["header"] is None


def test_layout_with_a_clef_change_still_works():
    pages = layout_sheet(clef_sheet(change_at=4, n_bars=20), "T")
    assert len(pages) >= 1

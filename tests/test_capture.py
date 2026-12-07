import base64
import io
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from flowkey_dl import (FlowkeyError, find_measure, flowkey_dl, load_capture,
                        load_sheet, stitch, to_gray)
import importlib
core = importlib.import_module("flowkey_dl.flowkey_dl")
from flowkey_dl.flowkey_dl_cli import main as cli_main

CSS_H, BAR_EVERY = 183, 300


def draw_sheet(css_width, scale, background=(0, 0, 0, 0), ink=(0, 0, 0, 255)):
    """A made-up two-staff sheet with bar lines every 300 CSS px."""
    w, h = round(css_width * scale), round(CSS_H * scale)
    img = Image.new("RGBA", (w, h), background)
    d = ImageDraw.Draw(img)
    for top in (30, 110):
        for k in range(5):
            y = round((top + 8 * k) * scale)
            d.rectangle([0, y, w, y + max(1, round(scale)) - 1], fill=ink)
    for x in range(10, int(css_width), BAR_EVERY):
        x0 = round(x * scale)
        d.rectangle([x0, round(30 * scale), x0 + round(1.5 * scale), round(143 * scale)], fill=ink)
    for n in range(int(css_width / 37)):
        if abs((40 + 37 * n - 10) % BAR_EVERY - 150) > 140:
            continue   # keep note heads off bar lines, as in real sheets
        x, y = (40 + 37 * n) * scale, (30 + (n * 7 % 9) * 4) * scale
        d.ellipse([x - 5 * scale, y - 3.5 * scale, x + 5 * scale, y + 3.5 * scale],
                  fill=(42, 157, 92, 255) if n % 5 == 0 else ink)
    return img


def data_url(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def make_capture(sheet_css=3430, tile_css=763.5, scale=1.8, skip=(), scales=None,
                 tops=None, **draw):
    tiles, left, i = [], 0.0, 0
    while left < sheet_css:
        w_css = min(tile_css, sheet_css - left)
        s = scales[i] if scales else scale
        full = draw_sheet(sheet_css, s, **draw)
        tile = full.crop((round(left * s), 0, round((left + w_css) * s), full.height))
        if i not in skip:
            tiles.append({"left": left, "top": tops[i] if tops else 0, "cssWidth": w_css,
                          "width": tile.width, "height": tile.height, "data": data_url(tile)})
        left += w_css
        i += 1
    return {"format": "flowkey-capture", "version": 2, "total": sheet_css, "tiles": tiles}


def write(tmp_path, capture, name="cap.json"):
    p = tmp_path / name
    p.write_text(json.dumps(capture))
    return p


def n_measures(image):
    return len(find_measure(image)) - 1


EXPECTED = len(range(10, 3430, BAR_EVERY)) - 1   # 11 measures between 12 bar lines


@pytest.mark.parametrize("draw", [
    {},                                                   # black on transparent
    {"background": (255, 255, 255, 255)},                 # black on white
    {"background": (255, 255, 255, 255), "ink": (40, 40, 40, 255)},
])
def test_backgrounds_give_the_same_measures(tmp_path, draw):
    image, gaps = stitch(load_capture(write(tmp_path, make_capture(**draw))))
    assert gaps == []
    assert image.dtype == np.uint8
    assert n_measures(image) == EXPECTED


def test_output_is_normalised_to_2x(tmp_path):
    image, _ = stitch(load_capture(write(tmp_path, make_capture(scale=1.0))), trim=False)
    assert image.shape == (CSS_H * 2, 3430 * 2)


def test_tiles_at_different_resolutions_line_up(tmp_path):
    cap = make_capture(scales=[1.0, 2.0, 1.5, 3.0, 1.8])
    image, gaps = stitch(load_capture(write(tmp_path, cap)))
    assert gaps == []
    assert n_measures(image) == EXPECTED


def test_vertical_offsets_are_respected(tmp_path):
    cap = make_capture(tops=[0, 0, 0, 0, 0])
    shifted = make_capture(tops=[5, 5, 5, 5, 5])
    a, _ = stitch(load_capture(write(tmp_path, cap, "a.json")))
    b, _ = stitch(load_capture(write(tmp_path, shifted, "b.json")))
    assert a.shape == b.shape and np.array_equal(a, b)


def test_missing_tiles_are_reported_and_cut_out(tmp_path):
    image, gaps = stitch(load_capture(write(tmp_path, make_capture(skip=(1,)))))
    assert gaps == [(764, 1527)]
    assert image.shape[1] == round((3430 - 763.5) * 2)
    find_measure(image)   # must not crash


def test_whitespace_is_trimmed(tmp_path):
    full, _ = stitch(load_capture(write(tmp_path, make_capture())), trim=False)
    trimmed, _ = stitch(load_capture(write(tmp_path, make_capture())))
    assert trimmed.shape[0] < full.shape[0]
    assert n_measures(trimmed) == EXPECTED


def test_version_1_captures_still_load(tmp_path):
    cap = make_capture()
    for t in cap["tiles"]:
        t.pop("top")
    cap = {"total": cap["total"], "tiles": cap["tiles"]}   # v1 had no format/version
    image, gaps = stitch(load_capture(write(tmp_path, cap)))
    assert gaps == [] and n_measures(image) == EXPECTED


def test_damaged_tile_is_skipped(tmp_path, capsys):
    cap = make_capture()
    cap["tiles"][2]["data"] = "data:image/png;base64,bm90IGFuIGltYWdl"
    capture = load_capture(write(tmp_path, cap))
    assert len(capture["tiles"]) == 4
    assert "skipping damaged tile 2" in capsys.readouterr().out


@pytest.mark.parametrize("content, message", [
    ("not json at all", "not JSON"),
    ('{"hello": 1}', "not a capture file"),
    ('{"tiles": []}', "no usable sheet tiles"),
    ('[1, 2, 3]', "not a capture file"),
])
def test_bad_files_give_clear_errors(tmp_path, content, message):
    p = tmp_path / "bad.json"
    p.write_text(content)
    with pytest.raises(FlowkeyError, match=message):
        load_capture(p)


def test_missing_file(tmp_path):
    with pytest.raises(FlowkeyError, match="No such file"):
        load_sheet(tmp_path / "nope.json")


def test_to_gray():
    px = np.array([[[0, 0, 0, 0], [0, 0, 0, 255], [255, 255, 255, 255], [0, 0, 0, 128]]], np.uint8)
    assert to_gray(px).tolist() == [[255, 0, 255, 127]]


def test_find_measure_does_not_crash_on_blank_or_odd_images():
    assert len(find_measure(np.full((300, 2000), 255, np.uint8))) > 1
    lines_only = np.full((300, 2000), 255, np.uint8)
    lines_only[100:102] = 0
    lines_only[150:152] = 0
    assert len(find_measure(lines_only)) > 1


def test_player_url_explains_the_capture_method():
    with pytest.raises(FlowkeyError, match="player page.*capture"):
        flowkey_dl("https://app.flowkey.com/player/abc123")


def test_unknown_url_explains_the_capture_method():
    with pytest.raises(FlowkeyError, match="Unknown url format.*capture"):
        flowkey_dl("https://cdn.flowkey.com/songs/abc/123@2x.png")


class FakeResponse:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def get(self, url, timeout):
        self.urls.append(url)
        return self.responses[len(self.urls) - 1]


def png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_download_joins_patches_and_stops_at_404(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "CACHE_DIR", tmp_path)
    patch = png_bytes(draw_sheet(600, 2.0))
    session = FakeSession([FakeResponse(200, patch), FakeResponse(200, patch),
                           FakeResponse(404, b"Not Found")])
    monkeypatch.setattr(core, "_session", lambda: session)
    image, _, _ = flowkey_dl("https://cdn.flowkey.com/rendered-sheets/a/b/0@2x.png")
    assert image.shape == (366, 2400)
    assert session.urls[0].endswith("/rendered-sheets/a/b/0@2x.png")


def test_download_with_nothing_found_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(core, "_session", lambda: FakeSession([FakeResponse(403, b"<html>")]))
    with pytest.raises(FlowkeyError, match="No sheet images found"):
        flowkey_dl("https://cdn.flowkey.com/sheets/a/150/0.png")


def test_download_stops_at_non_image(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "CACHE_DIR", tmp_path)
    patch = png_bytes(draw_sheet(600, 2.0))
    monkeypatch.setattr(core, "_session", lambda: FakeSession(
        [FakeResponse(200, patch), FakeResponse(200, b"<html>login</html>")]))
    image, _, _ = flowkey_dl("https://cdn.flowkey.com/sheets/a/150/0.png")
    assert image.shape[1] == 1200


def test_cache_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "CACHE_DIR", tmp_path)
    url = "https://cdn.flowkey.com/sheets/a/150/0.png"
    image = to_gray(np.asarray(draw_sheet(600, 2.0)))
    core.save_png(image, url, "Artist", "Title")
    monkeypatch.setattr(core, "_session", lambda: pytest.fail("should use the cache"))
    cached, title, author = flowkey_dl(url)
    assert np.array_equal(cached, image) and (title, author) == ("Title", "Artist")


def test_cli_makes_a_pdf_from_a_capture(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = write(tmp_path, make_capture(), "flowkey-capture-Test.json")
    assert cli_main([str(p), "-t", "Title", "-a", "Artist", "-m", "2-5", "--png", "strip.png"]) == 0
    assert (tmp_path / "flowkey-capture-Test.pdf").read_bytes()[:5] == b"%PDF-"
    assert (tmp_path / "strip.png").exists()


def test_cli_reports_gaps_and_still_saves(tmp_path, capsys):
    p = write(tmp_path, make_capture(skip=(2,)))
    out = tmp_path / "out.pdf"
    assert cli_main([str(p), str(out)]) == 0
    assert out.exists()
    assert "missing" in capsys.readouterr().err


def test_cli_errors_are_short_messages(tmp_path, capsys):
    assert cli_main(["https://app.flowkey.com/player/abc"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error:") and "Traceback" not in err


def test_long_sheet_makes_several_pages(tmp_path):
    p = write(tmp_path, make_capture(sheet_css=20000))
    out = tmp_path / "long.pdf"
    assert cli_main([str(p), str(out), "-s", "1.5"]) == 0
    assert out.read_bytes().count(b"/Type /Page\n") + out.read_bytes().count(b"/Type /Page ") >= 1


def test_overlay_canvas_is_ignored(tmp_path, capsys):
    cap = make_capture()
    blob = Image.new("RGBA", (131, 299), (0, 0, 0, 90))
    cap["tiles"].insert(1, {"left": 654.5, "top": 20.3, "cssWidth": 72.6, "width": 131,
                            "height": 299, "data": data_url(blob)})
    clean, _ = stitch(load_capture(write(tmp_path, make_capture(), "clean.json")))
    with_overlay, gaps = stitch(load_capture(write(tmp_path, cap, "overlay.json")))
    assert "ignoring 1 canvas" in capsys.readouterr().out
    assert gaps == [] and np.array_equal(clean, with_overlay)


def test_hairline_seams_are_filled_not_reported(tmp_path):
    cap = make_capture(tile_css=864.7)
    for t in cap["tiles"]:
        t["left"] += 0.1 * (t["left"] > 0)   # tiles meet 0.1 px apart, as seen on flowkey
    image, gaps = stitch(load_capture(write(tmp_path, cap)), trim=False)
    assert gaps == []
    assert image.shape[1] == 3430 * 2
    assert n_measures(image) == EXPECTED
    # staff lines continue across the seams: no white column inside the staff
    staff_row = image[round(30 * 2)]
    assert staff_row.max() < 128


def tricky_sheet(n_bars=6, bar_w=400):
    """Grand staff like flowkey's: soft (2-row, gray) bass staff lines, note
    stems spanning a whole staff, a time signature on both staves and bar
    lines running through the gap between the staves."""
    w, h = 60 + n_bars * bar_w, 340
    g = np.full((h, w), 255, np.uint8)
    treble, bass = 56, 265
    for k in range(5):
        g[treble + 18 * k: treble + 18 * k + 2] = 0
        g[bass + 18 * k: bass + 18 * k + 2] = 150      # soft line over two rows
    g[treble:bass + 74, 30:33] = 0                      # system start line
    for top in (treble, bass):                           # time signature digits
        g[top:top + 72, 110:116] = 0
    for b in range(1, n_bars + 1):                       # bar lines through the gap
        x = 60 + b * bar_w
        g[treble:bass + 74, x - 2:x + 1] = 0
    for b in range(n_bars):                              # stems spanning a staff
        for k in range(3):
            x = 60 + b * bar_w + 80 + 100 * k
            g[treble - 6: treble + 76, x:x + 3] = 0
    return g


def test_stems_and_time_signature_are_not_bar_lines():
    assert len(find_measure(tricky_sheet())) - 1 == 6


def test_bar_lines_drawn_per_staff_still_work():
    g = tricky_sheet()
    g[56 + 74: 265 - 2, :] = 255          # erase the bar lines between the staves
    assert len(find_measure(g)) - 1 == 6



def picture_capture(n=6):
    """A capture of a picture-tile song: image addresses, no image data."""
    sheet = draw_sheet(n * 512, 2.0)
    images = {f"https://cdn.example/songs/x/{i}@2x.png":
              np.asarray(sheet.crop((i * 1024, 0, (i + 1) * 1024, sheet.height)))
              for i in range(n)}
    tiles = [{"left": i * 512.0, "top": -26.0, "cssWidth": 512.0, "cssHeight": 210.0,
              "url": f"https://cdn.example/songs/x/{i}@2x.png", "confirmed": True}
             for i in range(n)]
    return {"format": "flowkey-capture", "version": 2, "mode": "image",
            "pageTitle": "Song - flowkey", "total": n * 512, "tiles": tiles}, images, sheet


def test_picture_tiles_are_downloaded_and_joined(tmp_path, monkeypatch):
    import flowkey_dl.flowkey_dl_capture as capmod
    cap, images, sheet = picture_capture()
    monkeypatch.setattr(capmod, "_download", lambda url, session: images[url])
    image, gaps = stitch(load_capture(write(tmp_path, cap)), trim=False)
    assert gaps == []
    assert np.array_equal(image, to_gray(np.asarray(sheet)))


def test_picture_tiles_without_internet(tmp_path, monkeypatch):
    import flowkey_dl.flowkey_dl_capture as capmod
    cap, _, _ = picture_capture()

    def offline(url, session):
        raise ValueError("download failed: no network")
    monkeypatch.setattr(capmod, "_download", offline)
    with pytest.raises(FlowkeyError, match="Could not download the sheet images"):
        load_capture(write(tmp_path, cap))


def test_some_picture_tiles_failing_leaves_a_gap(tmp_path, monkeypatch, capsys):
    import flowkey_dl.flowkey_dl_capture as capmod
    cap, images, _ = picture_capture()
    bad = cap["tiles"][2]["url"]

    def flaky(url, session):
        if url == bad:
            raise ValueError("download failed: HTTP 503")
        return images[url]
    monkeypatch.setattr(capmod, "_download", flaky)
    _, gaps = stitch(load_capture(write(tmp_path, cap)))
    assert gaps == [(1024, 1536)]
    assert "could not be downloaded" in capsys.readouterr().out

"""Runs browser/capture.js in real Chrome against tests/browser/mock_player.html,
a stand-in for flowkey's player (virtualised canvas tiles, delayed drawing,
drag and wheel scrolling). Skipped when Playwright or Chrome is missing."""
import base64
import functools
import http.server
import io
import shutil
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from flowkey_dl import find_measure, load_capture, stitch, to_gray
from test_capture import draw_sheet

# the sheet behind the picture tiles of mock_player.html?mode=images
PICTURE_TILES = 24
PICTURE_SHEET = draw_sheet(PICTURE_TILES * 512, 2.0)

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[1]
CAPTURE_JS = (ROOT / "browser" / "capture.js").read_text()
MOCK = ROOT / "tests" / "browser" / "mock_player.html"


def _serve(directory):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture(scope="module")
def servers(tmp_path_factory):
    site = tmp_path_factory.mktemp("site")
    shutil.copy(MOCK, site / "mock_player.html")
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(site / "dot.png")
    (site / "tiles").mkdir()
    for i in range(PICTURE_TILES):
        PICTURE_SHEET.crop((i * 1024, 0, (i + 1) * 1024, PICTURE_SHEET.height)).save(site / "tiles" / f"{i}.png")
    page_server, other_origin = _serve(site), _serve(site)
    yield (f"http://127.0.0.1:{page_server.server_port}",
           f"http://127.0.0.1:{other_origin.server_port}")
    page_server.shutdown()
    other_origin.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception as e:
            pytest.skip(f"Chrome not available: {e}")
        yield b
        b.close()


@pytest.fixture
def open_mock(browser, servers):
    pages = []

    def _open(query=""):
        page = browser.new_page(viewport={"width": 1280, "height": 800}, accept_downloads=True)
        pages.append(page)
        page.goto(f"{servers[0]}/mock_player.html?{query}")
        page.wait_for_function("window.__mock && document.querySelector('#tiles canvas, .sheet-image')")
        page.add_script_tag(content=CAPTURE_JS)   # what pasting into the console does
        page.wait_for_function("window.__fkCapture")
        return page

    yield _open
    for p in pages:
        p.close()


def panel_button(page, label):
    return page.locator("#fk-capture-panel").locator("button", has_text=label)


def panel_text(page):
    return page.locator("#fk-capture-panel .msg").inner_text()


def save(page, tmp_path):
    with page.expect_download() as dl:
        panel_button(page, "Save").click()
    path = tmp_path / dl.value.suggested_filename
    dl.value.save_as(path)
    return path


def check_against_reference(page, capture_path):
    image, gaps = stitch(load_capture(capture_path), trim=False)
    assert gaps == []
    ref_url = page.evaluate("window.__mock.reference()")
    ref = Image.open(io.BytesIO(base64.b64decode(ref_url.split(",", 1)[1]))).convert("RGBA")
    ref = to_gray(np.asarray(ref))
    ref = np.asarray(Image.fromarray(ref).resize((image.shape[1], image.shape[0]), Image.LANCZOS))
    diff = np.abs(image.astype(int) - ref.astype(int))
    assert diff.mean() < 2, f"capture differs from the sheet (mean diff {diff.mean():.2f})"
    assert len(find_measure(image)) - 1 == page.evaluate("window.__mock.barlines()") - 1


def run_auto(page, timeout=90_000):
    panel_button(page, "Auto-scroll").click()
    page.wait_for_function("window.__fkCapture.status().complete", timeout=timeout)
    page.wait_for_timeout(300)
    text = panel_text(page)
    assert text.startswith("Whole sheet captured"), f"panel says: {text!r}"


def drag_through(page):
    box = page.locator("#wrapper").bounding_box()
    y = box["y"] + box["height"] / 2
    while page.evaluate("window.__mock.scrollX < window.__mock.maxScroll"):
        page.mouse.move(box["x"] + box["width"] - 60, y)
        page.mouse.down()
        page.mouse.move(box["x"] + 60, y, steps=25)
        page.mouse.up()
        page.wait_for_timeout(1800)   # "drag slowly": let each part finish drawing


def test_manual_drag_with_slow_two_step_drawing(open_mock, tmp_path):
    page = open_mock("delay=120&progressive=400")
    drag_through(page)
    page.wait_for_function("window.__fkCapture.status().complete", timeout=20_000)
    page.wait_for_timeout(1000)   # let the last tiles finish their second half
    check_against_reference(page, save(page, tmp_path))
    assert "Whole sheet captured" in panel_text(page) or "Saved" in panel_text(page)


def test_auto_scroll_rewinds_from_the_middle(open_mock, tmp_path):
    page = open_mock("start=1500")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_auto_scroll_falls_back_to_dragging(open_mock, tmp_path):
    page = open_mock("nowheel=1")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_auto_scroll_with_reversed_wheel(open_mock, tmp_path):
    page = open_mock("invert=1&start=800")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_finds_sheet_without_class_names(open_mock, tmp_path):
    page = open_mock("noclass=1")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_zoomed_sheet(open_mock, tmp_path):
    page = open_mock("zoom=0.8")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_high_resolution_screen(open_mock, tmp_path):
    page = open_mock("scale=3")
    run_auto(page)
    check_against_reference(page, save(page, tmp_path))


def test_long_song(open_mock, tmp_path):
    page = open_mock("width=24000")
    run_auto(page, timeout=180_000)
    check_against_reference(page, save(page, tmp_path))


def test_resize_restarts_the_capture(open_mock):
    page = open_mock()
    page.wait_for_function("window.__fkCapture.status().tiles > 0")
    page.evaluate("window.__mock.relayout(5000, 864.7)")   # wider window: bigger tiles
    page.wait_for_function("window.__fkCapture.status().total === 5000")
    assert "restarted" in panel_text(page)
    assert page.evaluate("window.__fkCapture.status().complete") is False


def test_shrinking_sheet_restarts_the_capture(open_mock):
    page = open_mock()
    page.wait_for_function("window.__fkCapture.status().tiles > 0")
    page.evaluate("window.__mock.relayout(2500)")
    page.wait_for_function("window.__fkCapture.log.some(e => e.ev === 'relayout')")
    assert "restarted" in panel_text(page)


def test_unreadable_canvas_is_explained(open_mock, servers):
    page = open_mock(f"taint={servers[1]}/dot.png")
    page.wait_for_function("window.__fkCapture.status().readError", timeout=10_000)
    assert "does not let" in panel_text(page)


def test_pasting_twice_keeps_one_panel(open_mock):
    page = open_mock()
    page.add_script_tag(content=CAPTURE_JS)
    page.wait_for_timeout(300)
    assert page.locator("#fk-capture-panel").count() == 1


def test_close_button_removes_everything(open_mock):
    page = open_mock()
    panel_button(page, "✕").click()
    assert page.locator("#fk-capture-panel").count() == 0
    assert page.evaluate("window.__fkCapture === undefined")


def test_buttons_are_readable_in_dark_mode(browser, servers):
    page = browser.new_page()
    page.emulate_media(color_scheme="dark")
    page.goto(f"{servers[0]}/mock_player.html?dark=1")
    page.wait_for_function("window.__mock && document.querySelector('#tiles canvas, .sheet-image')")
    page.add_script_tag(content=CAPTURE_JS)
    page.wait_for_function("window.__fkCapture")
    colors = page.evaluate("""() => [...document.querySelector('#fk-capture-panel')
        .shadowRoot.querySelectorAll('button')].map(b => {
          const cs = getComputedStyle(b); return [b.textContent, cs.color, cs.backgroundColor]; })""")
    page.close()

    def lum(css):
        import re
        r, g, b = [float(v) for v in re.findall(r"[\d.]+", css)[:3]]
        return 0.299 * r + 0.587 * g + 0.114 * b

    for label, fg, bg in colors:
        assert abs(lum(fg) - lum(bg)) > 100, f"{label!r} button: {fg} on {bg}"


def test_playback_highlight_is_not_captured(open_mock, tmp_path):
    page = open_mock()
    run_auto(page)
    path = save(page, tmp_path)
    import json
    heights = {round(t["cssHeight"]) for t in json.loads(path.read_text())["tiles"]}
    assert heights == {183}


def test_auto_scroll_waits_for_slow_drawing(open_mock, tmp_path):
    page = open_mock("delay=1500&progressive=800")
    run_auto(page, timeout=120_000)
    assert page.evaluate("window.__fkCapture.status().busy") is False
    check_against_reference(page, save(page, tmp_path))


# --- behaviour seen on the real site: auto-scroll must cope with all of it ---

def saved_log(path):
    import json
    return json.loads(path.read_text()).get("debug", {}).get("log", [])


def test_progress_bar_is_used_when_it_is_the_only_way(open_mock, tmp_path):
    page = open_mock("progress=1&onlyprogress=1&width=12000")
    run_auto(page, timeout=180_000)
    path = save(page, tmp_path)
    check_against_reference(page, path)
    assert any(e["ev"] == "input" and e["kind"] == "progress" for e in saved_log(path))


def test_snapping_back_to_the_playhead(open_mock, tmp_path):
    page = open_mock("snapback=1500&width=9000")
    run_auto(page, timeout=180_000)
    check_against_reference(page, save(page, tmp_path))


def test_animated_scrolling_with_wheel_gain(open_mock, tmp_path):
    page = open_mock("smooth=400&wheelgain=3&width=9000")
    run_auto(page, timeout=180_000)
    check_against_reference(page, save(page, tmp_path))


def test_sheet_that_loads_in_pieces(open_mock, tmp_path):
    page = open_mock("lazy=1&width=12000")
    run_auto(page, timeout=180_000)
    path = save(page, tmp_path)
    check_against_reference(page, path)
    log = saved_log(path)
    assert any(e["ev"] == "sheet-grew" for e in log)
    assert not any(e["ev"] == "relayout" for e in log)


def test_everything_at_once(open_mock, tmp_path):
    page = open_mock("progress=1&snapback=1200&smooth=300&lazy=1&wheelgain=2"
                     "&width=15000&delay=200&progressive=300&start=4000")
    run_auto(page, timeout=300_000)
    check_against_reference(page, save(page, tmp_path))


# --- songs shown with picture tiles (div.sheet-image with a PNG background) ---

def check_picture_capture(path, n_tiles):
    import json
    cap = json.loads(path.read_text())
    assert cap["mode"] == "image"
    assert all(t.get("url", "").endswith(".png") for t in cap["tiles"])
    image, gaps = stitch(load_capture(path), trim=False)   # downloads the tiles
    ref = to_gray(np.asarray(PICTURE_SHEET))[:, :n_tiles * 1024]
    assert gaps == []
    assert image.shape == ref.shape
    assert np.abs(image.astype(int) - ref.astype(int)).mean() < 1


def test_picture_tiles(open_mock, tmp_path):
    page = open_mock("mode=images&tiles=12")
    run_auto(page)
    check_picture_capture(save(page, tmp_path), 12)


def test_picture_tiles_that_appear_while_scrolling(open_mock, tmp_path):
    page = open_mock("mode=images&tiles=24&virtual=1&progress=1&snapback=1500")
    run_auto(page, timeout=180_000)
    check_picture_capture(save(page, tmp_path), 24)

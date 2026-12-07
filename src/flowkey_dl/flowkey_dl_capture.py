"""Sheets captured in the browser with browser/capture.js.

flowkey now draws the sheet onto <canvas> tiles instead of loading numbered
PNGs, so flowkey_dl() cannot download it. capture.js saves the tiles to a
JSON file; this module checks that file and joins the tiles into one strip
for the existing arange_image/save_pdf pipeline.
"""
import base64
import binascii
import io
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

import importlib

# the module, not the function of the same name the package exports
_core = importlib.import_module(__package__ + ".flowkey_dl")
from .flowkey_dl import FlowkeyError, flowkey_dl, to_gray

# Pixels per CSS pixel of the joined strip. The original @2x sheet images
# had this resolution, so arange_image's defaults lay it out the same way
# whatever the screen resolution of the capturing browser was.
TARGET_SCALE = 2.0
INK_THRESHOLD = 10   # gray level difference that counts as ink
TRIM_MARGIN = 12     # px of white kept above and below the music
MAX_SEAM_CSS = 2     # gaps up to this wide (CSS px) are rounding, not missing parts


def load_capture(path):
    """Read and validate a capture file; returns the parsed dict."""
    path = Path(path).expanduser()
    try:
        text = path.read_text()
    except OSError as e:
        raise FlowkeyError(f"Cannot read {path}: {e.strerror or e}")
    try:
        capture = json.loads(text)
    except ValueError:
        raise FlowkeyError(f"{path.name} is not a capture file (not JSON).")
    if not isinstance(capture, dict) or not isinstance(capture.get("tiles"), list):
        raise FlowkeyError(f"{path.name} is not a capture file from capture.js.")
    tiles, failed_downloads = [], 0
    to_download = sum(1 for t in capture["tiles"]
                      if isinstance(t, dict) and t.get("url") and not t.get("data"))
    if to_download:
        print(f"downloading {to_download} sheet images…")
    session = _core._session() if to_download else None
    for n, t in enumerate(capture["tiles"]):
        try:
            if not isinstance(t, dict):
                raise ValueError("not a tile")
            if t.get("data"):          # canvas tiles: the image is in the file
                image = _decode(t["data"])
            elif t.get("url"):         # picture tiles: download the image
                try:
                    image = _download(t["url"], session)
                except ValueError:
                    failed_downloads += 1
                    raise
            else:
                raise ValueError("no image")
            tile = {
                "left": float(t["left"]),
                "top": float(t.get("top", 0)),
                "cssWidth": float(t["cssWidth"]),
                "width": image.shape[1],
                "height": image.shape[0],
                "image": image,
            }
            if tile["cssWidth"] <= 0:
                raise ValueError("empty tile")
        except (KeyError, TypeError, ValueError) as e:
            print(f"Warning: skipping damaged tile {n} ({e})")
            continue
        tiles.append(tile)
    if session:
        session.close()
    if to_download and failed_downloads == to_download:
        raise FlowkeyError(
            "Could not download the sheet images of this capture. Check the "
            "internet connection and try again.")
    if failed_downloads:
        print(f"Warning: {failed_downloads} sheet image(s) could not be downloaded "
              "and are missing.")
    if not tiles:
        raise FlowkeyError(
            f"{path.name} holds no usable sheet tiles. Make sure the sheet "
            "music is visible on the song page while capturing.")
    capture["tiles"] = _sheet_tiles_only(tiles)
    return capture


def _css_height(t):
    return t["height"] * t["cssWidth"] / t["width"]


def _sheet_tiles_only(tiles):
    """Drop canvases that are not sheet tiles, such as flowkey's playback
    highlight: sheet tiles all share one height, overlays differ."""
    heights = [round(_css_height(t)) for t in tiles]
    # The sheet's height is the one covering the most width: overlays are narrow.
    width_at = {h: sum(t["cssWidth"] for t, th in zip(tiles, heights) if th == h)
                for h in set(heights)}
    common = max(width_at, key=width_at.get)
    keep = [t for t, h in zip(tiles, heights) if abs(h - common) <= max(2, 0.03 * common)]
    if len(keep) < len(tiles):
        print(f"ignoring {len(tiles) - len(keep)} canvas(es) that are not part "
              "of the sheet (e.g. the playback highlight)")
    return keep


def _download(url, session):
    if not str(url).startswith(("http://", "https://")):
        raise ValueError(f"unusable image address {str(url)[:60]}")
    try:
        r = session.get(url, timeout=20)
    except Exception as e:
        raise ValueError(f"download failed: {e}")
    if r.status_code != 200:
        raise ValueError(f"download failed: HTTP {r.status_code}")
    try:
        return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
    except OSError as e:
        raise ValueError(f"not an image: {e}")


def _decode(data_url):
    if not isinstance(data_url, str) or "," not in data_url:
        raise ValueError("no image data")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=False)
        return np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA"))
    except (binascii.Error, OSError) as e:
        raise ValueError(f"bad image data: {e}")


def stitch(capture, trim=True):
    """Join the tiles; returns (gray image, gaps).

    gaps lists the (start, end) CSS px ranges never captured. Those columns
    are left out: blank stretches stop find_measure from detecting the staff.
    """
    tiles = capture["tiles"]
    s = TARGET_SCALE
    total_css = max(float(capture.get("total") or 0),
                    max(t["left"] + t["cssWidth"] for t in tiles))
    min_top = min(t["top"] for t in tiles)
    width = int(round(total_css * s))

    placed = []
    for t in tiles:
        img = t["image"]
        tile_scale = t["width"] / t["cssWidth"]
        w = max(1, int(round(img.shape[1] * s / tile_scale)))
        h = max(1, int(round(img.shape[0] * s / tile_scale)))
        gray = to_gray(img)
        if (w, h) != (gray.shape[1], gray.shape[0]):
            gray = np.asarray(Image.fromarray(gray).resize((w, h), Image.LANCZOS))
        placed.append((int(round(t["left"] * s)),
                       int(round((t["top"] - min_top) * s)), gray))
    height = max(y + g.shape[0] for _, y, g in placed)

    ink = np.zeros((height, width), np.uint8)
    covered = np.zeros(width, bool)
    for x, y, gray in placed:
        w = max(0, min(gray.shape[1], width - x))
        region = ink[y:y + gray.shape[0], x:x + w]
        np.maximum(region, 255 - gray[:, :w], out=region)
        covered[x:x + w] = True

    # Tiles placed at fractional CSS positions can miss a pixel column where
    # they meet; fill such hairline gaps from their neighbours.
    tiny = int(np.ceil(MAX_SEAM_CSS * s))
    i = 0
    while i < width:
        if covered[i]:
            i += 1
            continue
        j = i
        while j < width and not covered[j]:
            j += 1
        if j - i <= tiny and (i > 0 or j < width):
            left_col = ink[:, i - 1] if i > 0 else ink[:, j]
            right_col = ink[:, j] if j < width else ink[:, i - 1]
            ink[:, i:j] = np.maximum(left_col, right_col)[:, None]
            covered[i:j] = True
        i = j

    gaps, start = [], None
    for i, c in enumerate(np.append(covered, True)):
        if not c and start is None:
            start = i
        elif c and start is not None:
            gaps.append((round(start / s), round(i / s)))
            start = None

    ink = ink[:, covered]
    if trim:
        rows = np.where((ink > INK_THRESHOLD).any(axis=1))[0]
        if len(rows):
            ink = ink[max(0, rows[0] - TRIM_MARGIN): rows[-1] + TRIM_MARGIN + 1]
    return 255 - ink, gaps


def load_sheet(source):
    """Load a sheet from a capture file or an image url.

    Returns (image, title, author, warnings).
    """
    source = str(source).strip().strip('"').strip("'")
    path = Path(source).expanduser()
    is_url = source.lower().startswith(("http://", "https://"))
    if not is_url and not path.is_file() and "flowkey.com" in source:
        source, is_url = "https://" + source, True   # url pasted without scheme
    if not is_url:
        if not path.is_file():
            raise FlowkeyError(f"No such file: {path}")
        capture = load_capture(path)
        image, gaps = stitch(capture)
        warnings = []
        if gaps:
            warnings.append(
                "Parts of the sheet were never on screen while capturing and "
                f"are missing (CSS px ranges {gaps}). Capture again and drag "
                "over them, or use Auto-scroll.")
        print(f"joined {image.shape[1]}x{image.shape[0]} px strip from {path.name}")
        return image, song_title(capture.get("pageTitle")), None, warnings
    image, title, author = flowkey_dl(source)
    return image, title, author, []


def song_title(page_title):
    """The song's name from the browser tab title ("My Song - flowkey")."""
    if not isinstance(page_title, str):
        return None
    title = re.sub(r"\s*[|\-\u2013\u2014:]\s*flowkey.*$", "", page_title.strip(), flags=re.I)
    title = re.sub(r"^flowkey\s*[|\-\u2013\u2014:]\s*", "", title, flags=re.I).strip()
    return title if title and title.lower() != "flowkey" else None

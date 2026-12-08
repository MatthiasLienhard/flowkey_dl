#!/bin/python3
import io
import os
import re
from pathlib import Path

import numpy as np
import requests
from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngImageFile, PngInfo
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Raw downloads are cached here so a sheet is only fetched once.
CACHE_DIR = Path(os.environ.get(
    "FLOWKEY_DL_CACHE", Path.home() / ".cache" / "flowkey_dl"))
MAX_PATCHES = 500  # safety stop for the download loop

CAPTURE_HINT = (
    "flowkey now draws most sheets inside the page, so they cannot be "
    "downloaded from a link any more. Use the capture method instead: paste "
    "browser/capture.js into the browser console on the song page, save the "
    "capture and open the .json file (see README).")


class FlowkeyError(Exception):
    """An error with a message meant for the person using the tool."""


def to_gray(rgba):
    """RGBA array -> uint8 grayscale with dark ink on white.

    Ink is how opaque and how dark a pixel is, so this works for black ink on
    a transparent background, for an opaque white background, for colored
    (e.g. green "played") notes and for plain grayscale images.
    """
    rgba = np.asarray(rgba, dtype=np.float32)
    lum = rgba[..., :3] @ np.array([0.299, 0.587, 0.114], np.float32)
    ink = rgba[..., 3] * (255 - lum) / 255
    return (255 - np.clip(ink, 0, 255)).astype(np.uint8)


def _session():
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5,
                  status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.mount("http://", HTTPAdapter(max_retries=retry))
    return session


def flowkey_dl(url):
    """Download a sheet from its image url; returns (image, title, author)."""
    url = (url or "").strip()
    if not url:
        raise FlowkeyError("No url given.")
    if "app.flowkey.com" in url or "/player/" in url:
        raise FlowkeyError(
            "That is a link to flowkey's player page, not to the sheet "
            "images. " + CAPTURE_HINT)
    url = strip_url(url)
    cached = _cache_file(url)
    if cached.is_file():
        try:
            img = PngImageFile(str(cached))
            print(f"found cached file {cached}")
            return (np.array(img.convert("L")), img.info.get("Title"),
                    img.info.get("Author"))
        except Exception:
            print(f"ignoring unreadable cache file {cached}")
    url = make_url(url)
    imgs = list()
    initial_shape_size = None
    with _session() as session:
        for i in range(MAX_PATCHES):
            try:
                r = session.get(url.format(i), timeout=20)
            except requests.RequestException as e:
                if imgs:
                    print(f"stopping at patch {i}: {e}")
                    break
                raise FlowkeyError(f"Could not download {url.format(i)}: {e}")
            if (r.status_code != 200 or r.content[-6:-1] == b"Error"
                    or r.content == b'Not Found'):
                break
            try:
                patch = to_gray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
            except Exception:
                print(f"patch {i} is not an image, stopping")
                break
            print(f"loaded patch {i} with shape {patch.shape}")
            if not initial_shape_size:
                initial_shape_size = patch.shape[0]
            if patch.shape[0] != initial_shape_size:
                print("ignoring shape not matching to the first shape's size")
                break
            imgs.append(patch)
    if not imgs:
        raise FlowkeyError(
            f"No sheet images found at {url.format(0)}. The link may have "
            "expired, or flowkey changed their site. " + CAPTURE_HINT)
    print(f"downloaded {len(imgs)} patches form {url}")
    return np.hstack(imgs), None, None


def _even_split(image, reason, step=400):
    print(f"Warning: {reason}; splitting the sheet every {step} px instead "
          "of at measures.")
    return list(range(0, max(image.shape[1], 1), step))


INK = 200            # gray levels below this count as ink (tolerates soft lines)


def _staff_lines(image):
    """Centre rows of the staff lines and their spacing ([], 0) if none."""
    inky = image < INK
    w = image.shape[1]
    core = inky[:, w // 20: w - w // 20] if w > 200 else inky
    rows = np.where(core.mean(1) > 0.6)[0]   # staff lines run across the whole sheet
    if len(rows) < 2:
        return [], 0.0
    # merge neighbouring rows into lines (a soft line covers 2-3 rows)
    lines, start = [], rows[0]
    for a, b in zip(rows, rows[1:]):
        if b > a + 1:
            lines.append((start + a) / 2)
            start = b
    lines.append((start + rows[-1]) / 2)
    if len(lines) < 2:
        return [], 0.0
    return lines, float(np.median(np.diff(lines)))


def _staves(image):
    """Find the staves: returns [(top_row, bottom_row), ...]."""
    lines, spacing = _staff_lines(image)
    if not lines:
        return []
    staves, group = [], [lines[0]]
    for a, b in zip(lines, lines[1:]):
        if b - a > 2 * spacing:          # a wide gap starts the next staff
            staves.append(group)
            group = []
        group.append(b)
    staves.append(group)
    return [(int(g[0]), int(np.ceil(g[-1]))) for g in staves if len(g) >= 3]


def _runs(columns, min_sz):
    """Group True columns into bar lines: [(first, last), ...]; columns closer
    than min_sz belong to one bar line (e.g. a double or final bar line)."""
    positions = np.where(columns)[0]
    if not len(positions):
        return []
    runs = [[positions[0], positions[0]]]
    for i in positions[1:]:
        if i > runs[-1][0] + min_sz:
            runs.append([i, i])
        else:
            runs[-1][1] = i
    return [(int(a), int(b)) for a, b in runs]


def sheet_geometry(image, min_sz=100):
    """What the layout needs to know about a sheet strip.

    Returns a dict with staves [(top, bottom)], spacing (px between staff
    lines), bars [(first_col, last_col)] and header_end: the column where the
    opening clefs/key signature end (before the time signature), or None.
    """
    staves = _staves(image)
    lines, spacing = _staff_lines(image)
    geo = {"staves": staves, "spacing": spacing, "bars": [], "header_end": None}
    if not staves:
        return geo
    inky = image < INK
    through_each = np.ones(image.shape[1], bool)
    for top, bottom in staves:
        through_each &= inky[top:bottom + 1].mean(0) >= 0.9
    bars = []
    # Piano bar lines run through the whole system, gap between staves
    # included; a time signature or a clef does not.
    if len(staves) > 1:
        top, bottom = staves[0][0], staves[-1][1]
        bars = _runs(inky[top:bottom + 1].mean(0) >= 0.95, min_sz)
    if len(bars) < 2:
        # one staff, or bar lines drawn per staff: inked through every staff
        bars = _runs(through_each, min_sz)
    # include the soft (anti-aliased) edges of each bar line, so cutting at
    # a bar line leaves no faint gray line behind
    sys_top, sys_bottom = staves[0][0], staves[-1][1]
    faint = (image[sys_top:sys_bottom + 1] < 245).mean(0) >= 0.9
    widened = []
    for a, b in bars:
        while a > 0 and a > b - 6 and faint[a - 1]:
            a -= 1
        while b + 1 < len(faint) and b < a + 30 and faint[b + 1]:
            b += 1
        widened.append((a, b))
    bars = widened
    geo["bars"] = bars
    if len(bars) >= 2:
        # A time signature is inked through every staff (but is no bar line)
        # inside the first measure; the clefs and key signature come before it.
        first, second = bars[0][1] + 1, bars[1][0]
        ts = np.where(through_each[first:second])[0]
        if len(ts):
            geo["header_end"] = first + int(ts[0])
    return geo


def _measures_by_staves(image, min_sz):
    """Bar lines are the columns inked through every staff; a note stem only
    spans part of one staff, so it is not mistaken for a bar line."""
    return [a for a, _ in sheet_geometry(image, min_sz)["bars"]]


def find_measure(image, min_sz=100):
    measures = _measures_by_staves(image, min_sz)
    if len(measures) > 1:
        print(f"found {len(measures)-1} measures")
        return measures
    return _find_measure_classic(image, min_sz)


def _find_measure_classic(image, min_sz=100):
    # The original detection, kept as a fallback.
    # image is a numpy array
    # there are about 20 pixel above and 15 below the lines.
    # at most 5 pixels can be brighter than 100

    # 1) find horizontal lines: at most 20% bright pixels
    lines = np.where((image > 100)[:, 50:-50].sum(1) < image.shape[1] * .2)[0]
    if len(lines) < 2:
        return _even_split(image, "no staff lines found")
    # 2) find vertical lines (measures): at most 10 bright pixels
    positions = np.where((image > 100)[lines[0]: lines[-1], :].sum(0) < 10)[0]
    if len(positions):
        measures = [positions[0]]
        for i in positions:
            if i > measures[-1] + min_sz:
                measures.append(i)
        if len(measures) > 1:
            print(f"found {len(measures)-1} measures")
            return measures
    return _even_split(image, "no bar lines found")


def parse_nums(val=None):
    # parse strings like '1,3,6-10,15'
    nums = []
    try:
        if val is not None and val:
            for v in val.split(","):
                if "-" in v:
                    _from, to = v.split("-")
                    nums.extend(list(range(int(_from), int(to) + 1)))
                else:
                    nums.append(int(v))
    except ValueError:
        return []
    return nums


def arange_image(
    image=None,
    title="",
    author="",
    width=2480,
    height=3508,
    scale=1,
    space=50,
    sel_measures=None,
    break_measures=None,
    nobreak_measures=None,
    font_size=(40, 20),
    mar=50,
):
    sel_measures, break_measures, nobreak_measures = [
        parse_nums(val) for val in
        (sel_measures, break_measures, nobreak_measures)
    ]
    out = [Image.fromarray(255 * np.ones((int(height), int(width))))]
    font_type = font_manager.FontProperties(family='serif')
    font_file = font_manager.findfont(font_type)
    fnt = [ImageFont.truetype(font_file, sz) for sz in font_size]
    d = ImageDraw.Draw(out[-1])
    _, _, w, h = d.textbbox((0,0),title, font=fnt[0])
    d.text(((width - w) / 2, mar), title, font=fnt[0], fill=0)
    _, _, w2, h2 = d.textbbox((0,0),author, font=fnt[1])
    d.text((width - mar - w2, mar + h), author, font=fnt[1], fill=0)

    print(f"arage images of size {width}x{height}")
    if image is None:
        return out
    measures = find_measure(image)
    if sel_measures:
        print(f"selecting measures {sel_measures}")
        image = np.hstack(
            [
                image[:, measures[m - 1]: measures[m]]
                for m in sel_measures
                if m < len(measures)
            ]
        )
        # offset=0
        rm = [0]
        # new_measures=list()
        for i, m in enumerate(measures[1:]):
            rm.append(rm[i])
            if i + 1 not in sel_measures:
                # offset+=measures[i]-m
                rm[i + 1] += 1
        nobreak_measures = [v - rm[v]
                            for v in nobreak_measures if v in sel_measures]
        break_measures = [v - rm[v]
                          for v in break_measures if v in sel_measures]
        measures = find_measure(image)

    offset = measures[0]
    breaks = list()
    for i, ix in enumerate(measures):
        if i not in nobreak_measures and (
            ix - offset > (width - 2 * mar) / scale or i in break_measures
        ):
            if measures[i - 1] > offset:
                breaks.append(measures[i - 1])
            else:
                breaks.append(measures[i])
            offset = breaks[-1]
    breaks.append(image.shape[1])
    offset = max(0, measures[0] - 1)
    y = int(mar + h + h2 + space / 2)
    for i, ix in enumerate(breaks):
        print(f"{offset}, {ix}")
        if y + image.shape[0] + mar > height:
            out.append(Image.fromarray(
                255 * np.ones((int(height), int(width)))))
            y = mar
        patch = image[:, offset: ix + 1]
        dim = patch.shape
        patch = Image.fromarray(patch)
        patch = patch.resize([int(x * scale) for x in reversed(dim)])
        out[-1].paste(patch, (mar, y))
        y += patch.height + space
        offset = ix - 1
    return out


def load_image(filename):
    img = PngImageFile(filename)
    return img


def strip_url(url):
    url = url.strip().split("?")[0].split("#")[0]
    if url.endswith('.png'):
        return url[:url.rfind('/')]
    else:
        return url.rstrip('/')


def make_url(url):
    if '/sheets/' in url:
        return url + "/{}.png"
    elif '/rendered-sheets/' in url:
        return url + "/{}@2x.png"
    else:
        raise FlowkeyError(f"Unknown url format: {url}. " + CAPTURE_HINT)


def _cache_file(url):
    key = re.sub(r"[^\w.-]+", "_", strip_url(url).split("://", 1)[-1])
    return CACHE_DIR / f"{key.strip('_') or 'sheet'}.png"


def save_png(image, url, author, title):
    """Cache the raw sheet of a downloaded url (captures are not cached)."""
    if not str(url).startswith(("http://", "https://")):
        return
    metadata = PngInfo()
    metadata.add_text("Title", title or "")
    metadata.add_text("Author", author or "")
    filename = _cache_file(url)
    print(f"saving raw image of sheet {author} - {title} to {filename}")
    try:
        filename.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(image).save(filename, pnginfo=metadata)
    except Exception as e:
        print(f"Warning: raw image can not be saved ({e}), "
              "will be downloaded again next time.")


def save_pdf(images, filename, paper_long_side_inch=11.69):
    """Save pages as a PDF whose pages have the real paper size (A4 by
    default) instead of PIL's 72 dpi, which made an A4 page 87 cm wide."""
    images = [i.convert("RGB") for i in images]
    dpi = max(images[0].size) / paper_long_side_inch
    print(f"saving {len(images)} pages to {filename}")
    images[0].save(filename, "PDF", resolution=dpi, save_all=True,
                   append_images=images[1:])


def main():
    url = "https://cdn.flowkey.com/sheets/XXXXX/150/0.png"
    image, _, _ = flowkey_dl(url)
    measure = find_measure(image)

    # Making a copy of the image
    modified_image = image.copy()

    # Highlighting all the measures with the value 255
    for m in measure:
        modified_image[:, m] = 255

    # Displaying the modified image
    Image.fromarray(modified_image).show()


if __name__ == "__main__":
    main()


# --- clef changes -------------------------------------------------------------
# Repeating the opening clefs and key signature at the start of every line is
# only right if they never change. These helpers look for evidence that they
# do: the opening clef glyphs appearing again later (clef changes are usually
# drawn smaller), or a double bar line in the middle of the song (where key
# changes happen).

def _staff_line_rows(image):
    inky = image < INK
    w = image.shape[1]
    core = inky[:, w // 20: w - w // 20] if w > 200 else inky
    return core.mean(1) > 0.6


def _correlate(a, b):
    """Valid cross-correlation of a (H, W) with b (h, w), via FFT."""
    H, W = a.shape
    h, w = b.shape
    shape = (H + h, W + w)
    c = np.fft.irfft2(np.fft.rfft2(a, shape) * np.fft.rfft2(b[::-1, ::-1], shape), shape)
    return c[h - 1:H, w - 1:W]


def _box_sums(a, h, w):
    s = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return s[h:, w:] - s[:-h, w:] - s[h:, :-w] + s[:-h, :-w]


def clef_changes(image, geo=None):
    """Columns where an opening clef shows up again later in the sheet
    (a clef change), [] if none, None if it could not be checked (then the
    caller must assume the clefs may change)."""
    geo = geo or sheet_geometry(image)
    staves, bars, sp = geo["staves"], geo["bars"], geo["spacing"]
    if not staves or len(bars) < 2 or not sp:
        return None
    # glyph ink without the staff lines, at half resolution for speed
    ink = (image < 128) & ~_staff_line_rows(image)[:, None]
    h2, w2 = ink.shape[0] // 2 * 2, ink.shape[1] // 2 * 2
    ink = ink[:h2, :w2].reshape(h2 // 2, 2, w2 // 2, 2).any(axis=(1, 3))
    sp2 = sp / 2
    staves2 = [(t // 2, b // 2) for t, b in staves]
    # start a little past the opening bar line, so no sliver of it is taken
    # for the clef
    start = -(-(bars[0][1] + 1) // 2) + max(1, round(0.3 * sp2))
    limit = (geo["header_end"] // 2) if geo.get("header_end") else ink.shape[1]
    hits = []
    for top, bottom in staves2:
        r0, r1 = max(0, int(top - 2.5 * sp2)), min(ink.shape[0], int(bottom + 2.5 * sp2))
        cols = ink[r0:r1].any(0)
        # the clef: the first glyph after the opening bar line that is wide
        # enough to be one (skip specks)
        a, b, need = start, start, max(2, round(0.4 * sp2))
        while True:
            a = b
            while a < limit and not cols[a]:
                a += 1
            b, gap = a, 0
            while b < len(cols) and gap < need:
                gap = 0 if cols[b] else gap + 1
                b += 1
            b -= gap
            if b - a >= sp2 or a >= limit:
                break
        if b - a < sp2:
            return None              # no clef found to compare with: unsure
        clef = ink[r0:r1, a:b]
        rows = np.where(clef.any(1))[0]
        clef = clef[rows[0]:rows[-1] + 1]
        search_from = b + round(2 * sp2)
        for t2, b2 in staves2:
            R0, R1 = max(0, int(t2 - 3 * sp2)), min(ink.shape[0], int(b2 + 3 * sp2))
            band = ink[R0:R1, search_from:].astype(np.float32)
            for scale in (1.0, 0.85, 0.72, 0.6):   # clef changes are drawn smaller
                size = (max(3, round(clef.shape[1] * scale)), max(3, round(clef.shape[0] * scale)))
                t = np.asarray(Image.fromarray(clef.astype(np.uint8) * 255).resize(size, Image.BILINEAR)) > 127
                t = t.astype(np.float32)
                if t.shape[0] >= band.shape[0] or t.shape[1] >= band.shape[1] or not t.sum():
                    continue
                inter = _correlate(band, t)
                overlap = inter / np.maximum(t.sum() + _box_sums(band, *t.shape) - inter, 1)
                y, x = np.unravel_index(np.argmax(overlap), overlap.shape)
                if overlap[y, x] > 0.5:
                    hits.append(int((search_from + x) * 2))
    return sorted(set(hits))


def mid_double_bars(geo):
    """Double bar lines before the final one (where keys usually change)."""
    bars, sp = geo["bars"], geo["spacing"]
    if len(bars) < 3:
        return []
    widths = [b - a + 1 for a, b in bars]
    thin = float(np.median(widths))
    return [a for (a, b), w in zip(bars[1:-1], widths[1:-1])
            if 1.8 * thin < w <= 2.5 * sp]

"""Lay out a sheet strip on printable pages.

Lines are broken at bar lines and balanced so they come out about the same
length, then each is stretched a little (never more than MAX_STRETCH) to fill
the width exactly, like engraved music. The clefs and key signature are
repeated at the start of every line, measure numbers at line breaks are kept
whole, and systems are spread evenly down the page.
"""
import math

import numpy as np
from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont

from .flowkey_dl import (arange_image, clef_changes, mid_double_bars, parse_nums,
                         sheet_geometry)

A4_PORTRAIT = (2480, 3508)        # A4 at 300 dpi
STAFF_SPACE_MM = 1.75             # printed distance between staff lines (norm: 1.5-2 mm)
MIN_SQUEEZE, MAX_STRETCH = 0.92, 1.18   # how much a line may be narrowed/widened
LAST_LINE_STRETCH = 1.12          # the last line is justified only if this close to full
FIT_STAFF_SPACE_MM = (2.1, 2.0, 1.9, 1.8)   # larger sizes tried when there is room


def _font(size):
    prop = font_manager.FontProperties(family=["Georgia", "Times New Roman", "DejaVu Serif"])
    try:
        return ImageFont.truetype(font_manager.findfont(prop), size)
    except OSError:
        return ImageFont.load_default()


def _text_size(draw, text, font):
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left, bottom - top, top


def layout_sheet(image, title="", author="", width=A4_PORTRAIT[0], height=A4_PORTRAIT[1],
                 scale=None, **options):
    """Return a list of page images (PIL, mode L).

    scale multiplies the normal size (staff lines STAFF_SPACE_MM apart). Without
    it, the music is made as large as possible (up to FIT_STAFF_SPACE_MM)
    without needing more pages. Other options: sel_measures, break_measures,
    nobreak_measures (strings like "1,3,5-10", measures counted from 1),
    font_size (title, author) in px, space (least gap between systems, px),
    repeat_clefs, page_numbers.
    """
    if image is not None:
        options["analysis"] = _analyse(image, options.get("repeat_clefs", True))
    if scale is not None or image is None:
        return _layout(image, title, author, width, height, scale or 1.0, **options)
    pages = _layout(image, title, author, width, height, 1.0, quiet=True, **options)
    for mm in FIT_STAFF_SPACE_MM:
        bigger = _layout(image, title, author, width, height, mm / STAFF_SPACE_MM,
                         quiet=True, **options)
        if len(bigger) <= len(pages):
            pages = bigger
            break
    print(f"laid out on {len(pages)} page(s)")
    return pages


def _layout(image, title, author, width, height, scale, sel_measures=None,
            break_measures=None, nobreak_measures=None, font_size=None, space=None,
            repeat_clefs=True, page_numbers=True, quiet=False, analysis=None):
    f = min(width, height) / A4_PORTRAIT[0]          # page px per 1/300 inch
    margin = round(140 * f)
    usable_w = width - 2 * margin
    title_px, author_px = font_size or (round(84 * f), round(44 * f))

    def new_page():
        return Image.new("L", (int(width), int(height)), 255)

    # --- title block ------------------------------------------------------
    first = new_page()
    draw = ImageDraw.Draw(first)
    y = margin
    if title:
        font = _font(title_px)
        w, h, top = _text_size(draw, title, font)
        draw.text(((width - w) / 2, y - top), title, font=font, fill=0)
        y += h + round(24 * f)
    if author:
        font = _font(author_px)
        w, h, top = _text_size(draw, author, font)
        draw.text((width - margin - w, y - top), author, font=font, fill=0)
        y += h
    title_bottom = y + (round(70 * f) if (title or author) else 0)
    if image is None:
        return [first]

    analysis = analysis or _analyse(image, repeat_clefs)
    geo = analysis["geo"]
    bars = geo["bars"]
    if len(bars) < 2 or not geo["spacing"]:
        if not quiet:
            print("Warning: no bar lines found, using the simple layout")
        return arange_image(image, title, author, width, height, scale=scale,
                            font_size=(title_px, author_px))

    # --- size -------------------------------------------------------------
    sp = geo["spacing"]
    s = STAFF_SPACE_MM / 25.4 * 300 * f / sp * scale
    footer = round(70 * f) if page_numbers else 0
    page_room = height - margin - footer - title_bottom
    s = min(s, page_room / image.shape[0])          # one system must fit a page
    sys_h = round(image.shape[0] * s)

    # --- what goes into a line ----------------------------------------------
    n_measures = len(bars) - 1
    wanted = [m - 1 for m in parse_nums(sel_measures) if 1 <= m <= n_measures]
    measures = wanted or list(range(n_measures))
    forced = set(parse_nums(break_measures))
    no_break = set(parse_nums(nobreak_measures))

    header = analysis["header"]
    header_w = header.shape[1] if header is not None else 0

    def bar_w(k):
        return bars[k][1] - bars[k][0] + 1

    def content(k):                       # measure k up to its closing bar line
        return image[:, bars[k][1] + 1: bars[k + 1][1] + 1]

    def natural(i, j):                    # width of a line with measures[i:j]
        k0 = measures[i]
        w = bar_w(k0) + (header_w if k0 != 0 else 0)
        w += sum(bars[k + 1][1] - bars[k][1] for k in measures[i:j])
        return w * s

    # --- balanced line breaking (dynamic programming over measures) ----------
    n = len(measures)
    best = [0.0] + [math.inf] * n
    prev = [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            if any(measures[t] + 1 in forced for t in range(i + 1, j)):
                break                     # a forced break lies inside: stop growing
            if i > 0 and measures[i] + 1 in no_break:
                continue
            r = usable_w / natural(i, j)
            if r < MIN_SQUEEZE and j - i > 1:
                break                     # too full; wider lines only get fuller
            if r < MIN_SQUEEZE:
                cost = 1000.0             # one measure wider than the page
            elif j == n:
                cost = 0.0 if r <= LAST_LINE_STRETCH else 0.3 * (1 - 1 / r)
            else:
                cost = 100 * (r - 1) ** 2 + (50 if r > MAX_STRETCH else 0)
            if best[i] + cost + 0.01 < best[j]:
                best[j], prev[j] = best[i] + cost + 0.01, i
    breaks, j = [], n
    while j > 0:
        breaks.append((prev[j], j))
        j = prev[j]
    breaks.reverse()

    # --- render lines --------------------------------------------------------
    top_line = geo["staves"][0][0]
    num_bottom = top_line - round(1.8 * sp)    # measure numbers sit above this row
    reach_l, reach_r = round(1.2 * sp), round(2.4 * sp)   # a number's reach around its bar line

    def number_patch(k):
        """The measure number above bar line k, with white padding."""
        x0, x1 = bars[k][0] - reach_l, bars[k][1] + reach_r + 1
        patch = np.full((num_bottom, x1 - x0), 255, np.uint8)
        src0, src1 = max(0, x0), min(image.shape[1], x1)
        patch[:, src0 - x0: src1 - x0] = image[:num_bottom, src0:src1]
        return patch

    lines = []
    for li, (i, j) in enumerate(breaks):
        k0 = measures[i]
        pieces = [image[:, bars[k0][0]: bars[k0][1] + 1]]
        if header is not None and k0 != 0:
            pieces.append(header)
        body = [content(k) for k in measures[i:j]]
        if num_bottom > 0:
            # remove the right half of this line's first measure number where
            # it sits (it is redrawn whole at the line start below)
            body[0] = body[0].copy()
            body[0][:num_bottom, :reach_r] = 255
        pieces += body
        strip = np.hstack(pieces).copy()
        if num_bottom > 0:
            # The number of the next measure straddles the closing bar line:
            # remove its part here, and show the whole number of this line's
            # first measure at its start instead of a cut-off half.
            strip[:num_bottom, -(reach_l + bar_w(measures[j - 1] + 1)):] = 255
            patch = number_patch(k0)
            strip[:num_bottom, :patch.shape[1]] = 255
            strip[:num_bottom, :patch.shape[1]] = np.minimum(
                strip[:num_bottom, :patch.shape[1]], patch[:, :strip.shape[1]])
        nat_w = strip.shape[1] * s
        last = li == len(breaks) - 1
        if last and usable_w / nat_w > LAST_LINE_STRETCH:
            target_w = round(nat_w)
        else:
            target_w = usable_w
        lines.append(Image.fromarray(strip).resize((target_w, sys_h), Image.LANCZOS))

    # --- pages -----------------------------------------------------------------
    min_gap = space if space is not None else round(max(50 * f, 0.22 * sys_h))
    max_gap = round(max(min_gap, 0.55 * sys_h))
    pages, page_lines, room = [], [], height - margin - footer - title_bottom
    groups = []
    for line in lines:
        need = sys_h + (min_gap if page_lines else 0)
        if page_lines and need > room:
            groups.append(page_lines)
            page_lines, room = [], height - 2 * margin - footer
            need = sys_h
        page_lines.append(line)
        room -= need
    groups.append(page_lines)

    for pi, group in enumerate(groups):
        page = first if pi == 0 else new_page()
        top = title_bottom if pi == 0 else margin
        avail = height - margin - footer - top
        last_page = pi == len(groups) - 1
        if len(group) > 1:
            spread = (avail - len(group) * sys_h) / (len(group) - 1)
            gap = min(spread, max_gap) if last_page else min(spread, max_gap * 1.6)
            gap = max(min_gap, gap)
        else:
            gap = 0
        y = top
        for line in group:
            page.paste(line, (margin, round(y)))
            y += sys_h + gap
        pages.append(page)

    if page_numbers and len(pages) > 1:
        font = _font(round(34 * f))
        for pi, page in enumerate(pages):
            d = ImageDraw.Draw(page)
            label = f"{pi + 1} / {len(pages)}"
            w, h, top = _text_size(d, label, font)
            d.text(((width - w) / 2, height - margin - top + round(10 * f)), label,
                   font=font, fill=0)
    if not quiet:
        print(f"laid out {n} measures in {len(lines)} lines on {len(pages)} page(s)")
    return pages


def _header_end(image, geo, start):
    """Column where the repeated clef/key-signature part ends: the middle of
    the blank gap before the time signature."""
    inky = image < 200
    w = image.shape[1]
    core = inky[:, w // 20: w - w // 20] if w > 200 else inky
    staff_rows = core.mean(1) > 0.6
    rows = np.zeros(image.shape[0], bool)
    for top, bottom in geo["staves"]:
        rows[top:bottom + 1] = True
    rows &= ~staff_rows                     # look at ink other than staff lines
    has_ink = inky[rows].sum(0) > 1
    need = max(3, round(0.3 * geo["spacing"]))
    last_ink = geo["header_end"]
    for x in range(geo["header_end"] - 1, start - 1, -1):
        if has_ink[x]:
            last_ink = x
        elif last_ink - x >= need:
            return x + need // 2
    return start


def _analyse(image, repeat_clefs=True):
    """Look at the sheet once: geometry, and the opening clefs/key signature
    to repeat on every line, but only when they are sure to stay right."""
    geo = sheet_geometry(image)
    result = {"geo": geo, "header": None}
    bars = geo["bars"]
    if not repeat_clefs or len(bars) < 2 or not geo["header_end"]:
        return result
    h0, h1 = bars[0][1] + 1, _header_end(image, geo, bars[0][1] + 1)
    if h1 - h0 <= geo["spacing"]:
        return result

    def measure_at(x):
        return 1 + sum(1 for a, _ in bars[1:] if a <= x)

    changes = clef_changes(image, geo)
    if changes is None:
        print("Clefs are not repeated at the start of each line: could not check "
              "whether the clef changes during the song.")
        return result
    if changes:
        print("Clefs are not repeated at the start of each line: the clef changes "
              f"during the song (measure {measure_at(changes[0])}).")
        return result
    doubles = mid_double_bars(geo)
    if doubles:
        print("Clefs are not repeated at the start of each line: a double bar line "
              f"at measure {measure_at(doubles[0])} may change the key.")
        return result
    result["header"] = image[:, h0:h1]
    return result

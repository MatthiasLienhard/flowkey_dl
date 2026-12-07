# flowkey_dl

A Python app to save sheet music from flowkey as a printable PDF, for your own
practice with your flowkey subscription.

flowkey shows a song's sheet music as one long strip. flowkey_dl gets that
strip, splits it at the bar lines and lays it out on A4 pages: lines that run
from margin to margin, clefs repeated on every line, measure numbers, a
title and page numbers.

The opening clefs and key signature are only repeated when they are sure to
stay right: not if a clef changes during the song, if a double bar line in
the middle may change the key, or if this could not be checked. The command
line then says why, and the lines start without them, as on flowkey.

## How it works now

flowkey used to load the sheet as numbered image files (`0.png`, `1.png`, …)
that could be downloaded from a link. It now draws most sheets directly in the
page, in `<canvas>` tiles that only exist while that part of the sheet is on
screen. So there are two ways in:

| Method | When | What you give flowkey_dl |
|---|---|---|
| **Capture** (recommended) | Current flowkey site | A `.json` capture file saved by `browser/capture.js` |
| **Image link** (older) | Sheets that still load as image files | A `https://cdn.flowkey.com/.../0.png` link |

Both end up in the same layout and PDF step, in the GUI and on the command line.

## Installation

flowkey_dl needs Python 3.

From a clone of this repository (needed for the capture method, which uses
`browser/capture.js`):

```bash
git clone https://github.com/MatthiasLienhard/flowkey_dl.git
cd flowkey_dl
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install .
```

Or the released version from PyPI (image-link method only):

```bash
python3 -m pip install flowkey_dl
```

The GUI uses tkinter, which comes with most Python installs. If importing it
fails, install it separately: `sudo apt-get install python3-tk` on
Debian/Ubuntu, or `brew install python-tk` for Homebrew's Python on macOS.

## Capturing a sheet

1. Open the song on [app.flowkey.com](https://app.flowkey.com), make sure the
   sheet music is showing at the bottom, and **pause** playback (notes played
   during capture come out gray).
2. Open the browser's developer console (Chrome: <kbd>⌥⌘J</kbd> on a Mac,
   <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>J</kbd> on Windows/Linux) and paste the
   whole of [`browser/capture.js`](browser/capture.js).
   On a Mac, `pbcopy < browser/capture.js` copies it. Chrome may first ask you
   to type `allow pasting`.
3. A **Sheet capture** panel appears at the top right of the page. Click
   **Auto-scroll**. Each round, it finds the first part not captured yet,
   brings it on screen and waits until flowkey has finished drawing it. To
   move, it uses flowkey's song progress bar if there is one (clicking it
   jumps the song, and the sheet with it), otherwise the mouse wheel or
   dragging. At the end it goes to the very end of the song and waits, in case
   flowkey loads more of a long sheet. You can also drag the sheet yourself:
   pause on each part until the green bar fills there. The green bar shows
   what has been captured.
4. When the panel says **Whole sheet captured** and the Save button turns
   green, click **Save**. This downloads `flowkey-capture-<song>.json`.
5. Turn it into a PDF with the GUI (**open capture…**) or the command line:

   ```bash
   flowkey-dl-cli ~/Downloads/flowkey-capture-<song>.json song.pdf
   ```

What the capture script handles for you:

- **Both kinds of flowkey player.** Most songs draw the sheet in `<canvas>`
  tiles; the script saves their pictures in the capture file. Some songs
  (often classical pieces) show it as picture tiles, PNG images from
  flowkey's server; the script saves where each tile goes and the image's
  address, and the PDF step downloads the images, so it needs an internet
  connection.

- **Any screen resolution, browser zoom and song length.** Tiles are measured
  where they are on screen, and the PDF step brings every capture to the
  same resolution.
- **Slow drawing.** A part only counts as captured once it has stayed
  unchanged on screen for a while (longer if flowkey is seen drawing in slow
  steps). Parts that scrolled away half-drawn are visited again.
- **The sheet snapping back** to the playback position, animated scrolling,
  and long sheets that load in pieces.
- **Things that are not the sheet**, such as flowkey's playback highlight, are
  left out.
- **Pasting the script again** restarts the capture. Resizing the window
  mid-capture also restarts it, because the old tiles would no longer line up.
- **Console helpers:** `fkStatus()` prints progress, `fkSave()` saves.

If Auto-scroll can't move the sheet on your setup, the panel says so; drag it
by hand instead. Every saved capture includes a short log of what Auto-scroll
did (`debug` in the `.json` file, or `fkDebug()` in the console), which shows
what went wrong if a capture is incomplete. If the panel says the browser does not let the sheet be read,
the capture method cannot work on that page.

## GUI

```bash
flowkey-dl
```

Click **open capture…** and choose the `.json` file, or paste an image link
into the **url or capture file** field and click **load**. The title is filled
in from the capture. Then adjust the page and click **save**:

- **Page size:** A4 portrait or landscape.
- **Sheet scale:** 100 is normal print size (staff lines 1.75 mm apart).
- **Font sizes** of the title and artist, and **spacing** between lines.
- **Measures:** *select* keeps only some measures (`1,3,5-10`), *force
  break* starts a new line at the given measures, *prevent break* never starts
  a line there.

Problems such as a bad link or an incomplete capture show up in a dialog.

## Command line

```bash
flowkey-dl-cli <capture.json or image link> [output.pdf] [options]
```

| Option | Meaning |
|---|---|
| `-t "Title"` | Title at the top (default: the song's name from the capture; `-t ""` for none) |
| `-a "Artist"` | Artist, shown under the title |
| `-s 1.2` | Size of the music: `1` is normal print size, `1.2` is 20% bigger. Without it, the music is made as big as fits without adding pages |
| `-m 1,3,5-10` | Keep only these measures |
| `--break-at 9,17` | Start a new line at these measures |
| `--no-break-at 5` | Never start a new line at these measures |
| `--landscape` | A4 landscape instead of portrait |
| `--no-repeat-clefs` | Don't repeat the clefs at the start of each line (they are already left out when the clef or key may change) |
| `--png strip.png` | Also save the joined strip as an image |

The output name defaults to the capture's name with `.pdf`, or `output.pdf`
for links. `flowkey-dl-capture` is the same command under another name.

## The image-link method (older sheets)

Some sheets may still load as image files. In the browser console on the song
page, try:

```js
var img = document.querySelector("div.sheet-image");
console.log(img.style.backgroundImage.slice(4, -1).replace(/"/g, ""));
```

If it prints a link like
`https://cdn.flowkey.com/rendered-sheets/XXXX/XXXX/0@2x.png` (or one with
`/sheets/`), give that to the GUI or `flowkey-dl-cli`. If it prints an error
or `null`, the song is drawn in the page: use the capture method.
Downloaded sheets are cached in `~/.cache/flowkey_dl` (change it with the
`FLOWKEY_DL_CACHE` environment variable), so each is only fetched once.

## Troubleshooting

| What you see | What to do |
|---|---|
| "That is a link to flowkey's player page" | Player links (`app.flowkey.com/player/…`) can't be downloaded; use the capture method |
| Panel stays at "Looking for the sheet…" | Make sure the sheet music is visible at the bottom of the player |
| "Parts of the sheet … are missing" | Some part was never on screen while capturing. Capture again (Auto-scroll, or drag over the missing part). The PDF is still made, without those parts |
| Lines break in odd places | Use `--break-at` / `--no-break-at`, or the GUI's measure fields |
| Music too small or too big | `-s 1.2`, `-s 0.9`, or the GUI's sheet scale |

## Development

```bash
python3 -m pip install -e .
python3 -m pip install -r requirements-dev.txt
pytest
```

- `tests/test_capture.py`: capture files, joining tiles, measure detection,
  downloads (mocked) and the CLI.
- `tests/test_layout.py`: page layout (lines meet the margins, nothing crosses
  the page edges, auto-sizing, page numbers, A4 page size).
- `tests/test_browser_capture.py`: runs `browser/capture.js` in headless
  Chrome against [`tests/browser/mock_player.html`](tests/browser/mock_player.html),
  a stand-in for flowkey's player with virtualised canvas tiles, slow drawing
  in two steps, drag and wheel scrolling, a song progress bar, and options for
  missing class names, a zoomed sheet, high-resolution screens, long songs,
  picture tiles instead of canvases,
  animated scrolling, snapping back to the playhead, sheets that load in
  pieces, dark mode and unreadable canvases. These tests need Playwright and Google Chrome and are
  skipped without them.

Code layout:

| File | What it does |
|---|---|
| `browser/capture.js` | Capture script pasted into the browser |
| `src/flowkey_dl/flowkey_dl.py` | Image-link download, staff and bar line detection, PDF saving |
| `src/flowkey_dl/flowkey_dl_capture.py` | Reading capture files and joining tiles; `load_sheet()` takes a capture or a link |
| `src/flowkey_dl/layout.py` | Page layout |
| `src/flowkey_dl/flowkey_dl_cli.py`, `flowkey_dl_gui.py` | Command line and GUI |

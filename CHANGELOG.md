# CHANGELOG
## Unreleased
* New capture method for the current flowkey site, which draws sheets in
  `<canvas>` tiles instead of loading image files: `browser/capture.js` runs in
  the browser and saves a `.json` capture that the GUI and CLI open. On-page
  panel; Auto-scroll goes after the first missing part each round, using the
  song progress bar, the wheel or dragging; copes with slow drawing, animated
  scrolling, snapping back to the playhead and sheets that load in pieces;
  ignores the playback highlight; saves a diagnostic log with the capture.
  Works with both of flowkey's players: canvas tiles, and picture tiles
  (PNG images, downloaded when the PDF is made).
* New page layout: line breaks balanced across lines, lines justified to the
  margins, clefs repeated on every line (only when no clef or key change is
  detected), whole measure numbers at line breaks, title block, page
  numbers, music sized automatically to fit.
* PDFs now have the real A4 page size (they were saved at 72 dpi, i.e. 87 cm wide).
* More reliable bar line detection: handles soft staff lines, and no longer
  takes note stems or the time signature for bar lines.
* CLI: accepts a capture file or a link; new `-s`, `-m`, `--break-at`,
  `--no-break-at`, `--landscape`, `--no-repeat-clefs`, `--png`; the title
  defaults to the song's name; errors are short messages instead of tracebacks.
* GUI: "open capture…" button; errors shown in dialogs; cancelling the save
  dialog no longer crashes.
* Image-link download: timeouts and retries, clear errors for player links and
  unknown links, stops cleanly at the end of a sheet; the raw-image cache now
  works (`~/.cache/flowkey_dl`).
* No longer uses `pkg_resources` (missing from newer setuptools) or `imageio`.
* Tests: unit tests, layout tests and browser tests against a mock player.
## 0.1.10
* Fixing #37 
## 0.1.9
* Updating instructions on URL retrieval
* Fixed issue with inconsistent image size (#33)
## 0.1.8
* Fixing bug preventing "save" action
## 0.1.7 
* updated Pillow (Issue #29)
## 0.1.6 
* fixed issue with new image link structure (Issue #30)
## 0.1.5 
* fixed issue "looks strange, ignoring" related to imageio version (Issue #22)
## 0.1.4 
* prevent crash if raw images cannot be saved. (Issue #18)
## 0.1.3
* fixed issue with finding measures for some sheets. (Issue #19)
## 0.1.2
* fixed inverted colors bug 
## 0.1.0
* first version on PyPI
    * changed setup structure
* attempt to fix issue #15: All patches being ignored

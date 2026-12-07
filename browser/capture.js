// flowkey sheet capture, v2.
// Paste into the browser console on a flowkey song page. A panel appears at
// the top right: click "Auto-scroll" (or drag the sheet from the first to the
// last measure yourself), then "Save". Open the saved .json file with
// flowkey-dl, flowkey-dl-cli or flowkey-dl-capture.
// Pasting it again restarts the capture. Console helpers: fkStatus(), fkSave().
(() => {
  "use strict";
  if (window.__fkCapture) window.__fkCapture.destroy();

  const POLL_MS = 250;
  const QUIET_MIN_MS = 1200;  // a tile counts as finished after this long unchanged
  const tiles = new Map();         // rounded left offset (CSS px) -> tile
  const pending = new WeakMap();   // canvas -> what it showed at the last poll
  const blankSince = new WeakMap(); // canvas -> when it was first seen empty
  const probe = document.createElement("canvas");
  probe.width = 256; probe.height = 64;
  const pctx = probe.getContext("2d", { willReadFrequently: true });
  let total = 0, sheetWidth = 0, host = null, readError = null;
  let mode = null;            // "canvas": tiles drawn in <canvas>; "image": picture tiles
  let autoRun = null, note = "", timer = null;
  const debugLog = [];        // what happened, saved with the capture for diagnosis
  const t0 = Date.now();
  const log = (ev, data = {}) => {
    debugLog.push({ t: Date.now() - t0, ev, ...data });
    if (debugLog.length > 600) debugLog.splice(0, debugLog.length - 600);
  };
  let maxRedrawGap = 0;       // longest pause seen between drawing steps of a tile
  // How long a tile must stay unchanged before it counts as finished. Learns
  // from what it sees, so a page that draws in slow stages is waited for.
  const quietMs = () => Math.min(6000, Math.max(QUIET_MIN_MS, 1.5 * maxRedrawGap));

  // ---- finding the sheet ------------------------------------------------
  // The sheet is a wide element holding absolutely positioned canvas tiles.
  // Try flowkey's class name first, then any group of canvases that looks
  // like that, so a renamed class does not break the capture.
  function sheetCanvases() {
    const usable = c => c.width > 0 && c.height > 0 && c.offsetWidth > 0 && c.parentElement;
    let list = [...document.querySelectorAll(".scrollable-sheet canvas")].filter(usable);
    if (list.length) return onlyTiles(list);
    return onlyTiles(findByShape(usable));
  }

  // Some songs are shown with picture tiles instead: elements (class
  // "sheet-image") whose background is a PNG of part of the sheet, or <img>.
  function imageUrl(e) {
    if (e.tagName === "IMG") return e.currentSrc || e.src || null;
    const m = getComputedStyle(e).backgroundImage.match(/url\(["']?(.*?)["']?\)/);
    return m ? m[1] : null;
  }

  function sheetImages() {
    let els = [...document.querySelectorAll(".scrollable-sheet .sheet-image, .scrollable-sheet img")];
    if (!els.length) els = [...document.querySelectorAll("[class*='sheet-image']")];
    return onlyTiles(els.filter(e => e.parentElement && e.offsetWidth > 20 && e.offsetHeight > 20 && imageUrl(e)));
  }

  // Sheet tiles all share one height; overlays drawn on top of the sheet
  // (such as the playback highlight) are narrower and of another height.
  // Keep the height group covering the most width.
  function onlyTiles(list) {
    const groups = new Map();
    for (const c of list) {
      const h = Math.round(c.offsetHeight);
      const g = groups.get(h) || { width: 0, items: [] };
      g.width += c.offsetWidth;
      g.items.push(c);
      groups.set(h, g);
    }
    let best = null;
    for (const g of groups.values()) if (!best || g.width > best.width) best = g;
    return best ? best.items : [];
  }

  function findByShape(usable) {
    const groups = new Map();
    for (const c of document.querySelectorAll("canvas")) {
      if (!usable(c)) continue;
      const p = c.parentElement;
      if (!groups.has(p)) groups.set(p, []);
      groups.get(p).push(c);
    }
    let best = [], bestScore = 0;
    for (const [p, cs] of groups) {
      const widest = Math.max(...cs.map(c => c.offsetWidth));
      if (cs.length < 2 && p.offsetWidth < widest * 1.5) continue;
      const score = p.offsetWidth * cs.length;
      if (score > bestScore) { best = cs; bestScore = score; }
    }
    return best;
  }

  // Position of a tile inside the sheet, in the sheet's own CSS pixels.
  // Measured on screen, so it works whether tiles are placed with left/top
  // or with transforms, and it corrects for a zoomed (scaled) sheet.
  function geometry(c) {
    const p = c.parentElement;
    const pr = p.getBoundingClientRect(), cr = c.getBoundingClientRect();
    const zoom = (p.offsetWidth && pr.width / p.offsetWidth) || 1;
    return {
      left: (cr.left - pr.left) / zoom, top: (cr.top - pr.top) / zoom,
      cssWidth: cr.width / zoom, cssHeight: cr.height / zoom,
      parentWidth: p.offsetWidth,
    };
  }

  // Does the canvas show anything yet? (Throws if the browser forbids reading it.)
  function hasInk(c) {
    pctx.clearRect(0, 0, probe.width, probe.height);
    pctx.drawImage(c, 0, 0, probe.width, probe.height);
    const d = pctx.getImageData(0, 0, probe.width, probe.height).data;
    for (let i = 0; i < d.length; i += 4) {
      const lum = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      if (d[i + 3] * (255 - lum) / 255 > 10) return true;
    }
    return false;
  }

  // ---- capturing ----------------------------------------------------------
  function reset(why) {
    tiles.clear();
    total = 0;
    note = why;
  }

  // Picture tiles are complete as soon as they exist: record where each
  // one is and which image it shows (the PDF step downloads the images).
  function pollImages() {
    const els = sheetImages();
    host = els.length ? els[0].parentElement : null;
    mode = els.length ? "image" : null;
    for (const e of els) {
      const url = imageUrl(e);
      const g = geometry(e);
      total = Math.max(total, g.left + g.cssWidth);
      const key = Math.round(g.left * 2) / 2;
      const old = tiles.get(key);
      if (old && (old.url || old.data) === url) continue;
      const t = { left: g.left, top: g.top, cssWidth: g.cssWidth, cssHeight: g.cssHeight, confirmed: true };
      if (url.startsWith("data:")) t.data = url; else t.url = url;
      tiles.set(key, t);
    }
    render();
  }

  function poll() {
    const cs = sheetCanvases();
    // Canvas tiles or picture tiles, whichever covers more of the sheet (a
    // stray overlay canvas on a picture-tile page must not win).
    const width = list => list.reduce((a, e) => a + e.offsetWidth, 0);
    const ims = sheetImages();
    if (!cs.length || (ims.length && width(ims) > width(cs))) { pollImages(); return; }
    mode = "canvas";
    host = cs[0].parentElement;
    for (const c of cs) {
      const g = geometry(c);
      // A different sheet width: a long sheet loading more of itself (it
      // grows, tiles keep their size) is fine; a resized window or another
      // song (tiles change size, or the sheet shrinks) means the tiles from
      // before would not line up, so start over.
      if (g.parentWidth && sheetWidth && Math.abs(g.parentWidth - sheetWidth) > 2) {
        const full = g.left + g.cssWidth < g.parentWidth - 1;   // not the last, partial tile
        const known = [...tiles.values()].filter(t => t.left + t.cssWidth < sheetWidth - 1);
        const sameSize = !full || !known.length || known.some(t => Math.abs(t.cssWidth - g.cssWidth) < 1);
        if (g.parentWidth > sheetWidth && sameSize) {
          log("sheet-grew", { from: Math.round(sheetWidth), to: Math.round(g.parentWidth) });
        } else {
          log("relayout", { from: Math.round(sheetWidth), to: Math.round(g.parentWidth), tile: Math.round(g.cssWidth) });
          reset("The sheet changed size (window resized or another song?), so the capture restarted.");
        }
      }
      if (g.parentWidth) sheetWidth = g.parentWidth;
      total = Math.max(total, g.parentWidth || 0, g.left + g.cssWidth);
      let data;
      try {
        if (!hasInk(c)) {
          pending.delete(c);
          if (!blankSince.has(c)) blankSince.set(c, Date.now());
          continue;
        }
        blankSince.delete(c);
        data = c.toDataURL("image/png");
      } catch (e) {
        readError = (e && e.message) || String(e);
        continue;
      }
      // Keep a tile only once it looked the same in two polls in a row, so a
      // canvas caught halfway through being redrawn or moved is never stored.
      const key = Math.round(g.left * 2) / 2;
      const prev = pending.get(c);
      const now = Date.now();
      let changedAt = now;
      if (prev && prev.key === key) {
        if (prev.data === data) {
          changedAt = prev.changedAt;
          // The latest version that held still for two polls; replaced again
          // if the page draws more into this tile later. It only counts as
          // captured ("confirmed") once it stayed unchanged for quietMs()
          // while watched: a tile that leaves the screen half-drawn stays
          // missing and is visited again.
          const old = tiles.get(key);
          const confirmed = now - changedAt >= quietMs() || !!(old && old.data === data && old.confirmed);
          tiles.set(key, {
            left: g.left, top: g.top, cssWidth: g.cssWidth, cssHeight: g.cssHeight,
            width: c.width, height: c.height, data, confirmed,
          });
        } else if (now - prev.changedAt < 10000) {
          maxRedrawGap = Math.max(maxRedrawGap, now - prev.changedAt);
        }
      }
      pending.set(c, { key, data, changedAt });
    }
    render();
  }

  function coverage() {
    const spans = [...tiles.values()].filter(t => t.confirmed)
      .map(t => [t.left, t.left + t.cssWidth]).sort((a, b) => a[0] - b[0]);
    let covered = 0, end = 0;
    const gaps = [];
    for (const [s, e] of spans) {
      if (s > end + 1) gaps.push([Math.round(end), Math.round(s)]);
      covered += Math.max(0, e - Math.max(s, end));
      end = Math.max(end, e);
    }
    if (total > end + 1) gaps.push([Math.round(end), Math.round(total)]);
    // Complete only when nothing is missing, every tile on screen has
    // finished drawing and auto-scroll has stopped, so Save is safe.
    const settled = tiles.size > 0 && visibleStored();
    return {
      tiles: tiles.size, covered: Math.round(covered), total: Math.round(total), gaps,
      complete: gaps.length === 0 && settled && !autoRun, busy: !!autoRun,
      settled, readError, spans,
    };
  }

  // ---- panel ---------------------------------------------------------------
  // Built with DOM calls (no innerHTML) so pages with strict security
  // policies accept it; a shadow root keeps the page's CSS out.
  const panelHost = document.createElement("div");
  panelHost.id = "fk-capture-panel";
  panelHost.style.cssText = "position:fixed;top:12px;right:12px;z-index:2147483647;";
  const root = panelHost.attachShadow({ mode: "open" });
  const el = (tag, props = {}, kids = []) => {
    const e = Object.assign(document.createElement(tag), props);
    kids.forEach(k => e.append(k));
    return e;
  };
  const style = el("style");
  style.textContent = `
    .box{font:13px/1.4 -apple-system,system-ui,sans-serif;background:#fff;color:#222;
      border:1px solid #ccc;border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.18);
      padding:10px 12px;width:300px}
    .title{font-weight:600;margin-bottom:6px}
    .bar{position:relative;height:10px;background:#eee;border-radius:5px;overflow:hidden}
    .seg{position:absolute;top:0;bottom:0;background:#2a9d5c}
    .msg{margin:8px 0;min-height:2.8em}
    .err{color:#b3261e}
    .btns{display:flex;gap:6px}
    :host{color-scheme:light}
    button{font:inherit;color:#222;padding:4px 10px;border:1px solid #bbb;border-radius:5px;background:#f6f6f6;cursor:pointer}
    button:hover{background:#eaeaea;color:#222}
    button.primary{background:#2a9d5c;border-color:#2a9d5c;color:#fff}
    button.close{margin-left:auto}`;
  const bar = el("div", { className: "bar" });
  const msg = el("div", { className: "msg" });
  const autoBtn = el("button", { textContent: "Auto-scroll" });
  const saveBtn = el("button", { textContent: "Save" });
  const closeBtn = el("button", { textContent: "✕", className: "close", title: "Stop capturing" });
  root.append(style, el("div", { className: "box" }, [
    el("div", { className: "title", textContent: "Sheet capture" }),
    bar, msg, el("div", { className: "btns" }, [autoBtn, saveBtn, closeBtn]),
  ]));
  document.body.appendChild(panelHost);

  function render() {
    const c = coverage();
    bar.replaceChildren(...(c.total ? c.spans.map(([s, e]) => {
      const seg = el("div", { className: "seg" });
      seg.style.left = (100 * s / c.total) + "%";
      seg.style.width = (100 * (e - s) / c.total) + "%";
      return seg;
    }) : []));
    let text, isErr = false;
    if (readError) {
      text = "The browser does not let this page's sheet be read (" + readError +
        "), so it cannot be captured here.";
      isErr = true;
    } else if (!host) {
      text = "Looking for the sheet… Open a song and make sure the sheet music is visible.";
    } else if (c.complete) {
      text = "Whole sheet captured. Click Save.";
    } else if (c.tiles && !c.gaps.length) {
      text = autoRun ? "Finishing… waiting for the last part to be drawn."
                     : "Almost done: waiting for the sheet to finish drawing…";
    } else {
      const pct = c.total ? Math.floor(100 * c.covered / c.total) : 0;
      text = `${pct}% captured` + (c.tiles ? `, ${c.gaps.length} part(s) missing. ` : ". ") +
        (autoRun ? "Scrolling…" : "Click Auto-scroll, or drag the sheet slowly from start to end.");
    }
    if (note && !(c.complete && note.startsWith("Auto-scroll could not"))) text = note + " " + text;
    msg.textContent = text;
    msg.className = "msg" + (isErr ? " err" : "");
    saveBtn.className = c.complete ? "primary" : "";
    autoBtn.textContent = autoRun ? "Stop" : "Auto-scroll";
  }

  // ---- saving --------------------------------------------------------------
  function save() {
    poll();
    const c = coverage();
    if (!c.tiles) { note = "Nothing captured yet."; render(); return c; }
    const capture = {
      format: "flowkey-capture", version: 2, mode, pageTitle: document.title,
      total, tiles: [...tiles.values()].sort((a, b) => a.left - b.left),
      debug: { log: debugLog.slice(-400), maxRedrawGap, quietMs: quietMs(),
               screen: [innerWidth, innerHeight, devicePixelRatio] },
    };
    const slug = (document.title || "").replace(/[^\p{L}\p{N}]+/gu, "-")
      .replace(/^-+|-+$/g, "").slice(0, 60) || "sheet";
    const url = URL.createObjectURL(new Blob([JSON.stringify(capture)], { type: "application/json" }));
    const a = el("a", { href: url, download: `flowkey-capture-${slug}.json` });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    note = c.complete ? "Saved." : "Saved, but parts are missing; the PDF will skip them.";
    render();
    return c;
  }

  // ---- auto-scroll ---------------------------------------------------------
  // Goal-directed: every round, find the first part of the sheet that is not
  // captured yet, bring it on screen, and wait until it has been drawn and
  // stored. Whatever the page does in between (animated scrolling, snapping
  // back to the playback position, loading more of a long sheet) the next
  // round simply aims again.
  //
  // Ways to move, tried in this order until one visibly moves the sheet:
  //   progress  click flowkey's song progress bar (jumps straight to a point)
  //   wheelX    horizontal mouse wheel
  //   wheelY    vertical mouse wheel
  //   drag      drag the sheet
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const hostX = () => host ? host.getBoundingClientRect().left : NaN;

  // Visible part of the screen: the viewport cut down by any ancestor of the
  // sheet that clips it (the sheet itself is much wider than the screen).
  function clipRect() {
    let left = 0, right = innerWidth;
    for (let e = host && host.parentElement; e && e !== document.body; e = e.parentElement) {
      if (getComputedStyle(e).overflowX !== "visible") {
        const b = e.getBoundingClientRect();
        left = Math.max(left, b.left); right = Math.min(right, b.right);
      }
    }
    return { left, right };
  }

  // The part of the sheet on screen, in sheet CSS px.
  function visibleRange() {
    const r = host.getBoundingClientRect();
    const zoom = (host.offsetWidth && r.width / host.offsetWidth) || 1;
    const c = clipRect();
    // measured from where the sheet starts: the element holding the tiles
    // may be only as wide as the window (picture tiles), not the whole song
    const l = Math.max(0, (c.left - r.left) / zoom);
    const raw = (c.right - r.left) / zoom;
    const rr = total > 0 ? Math.min(total, raw) : raw;
    return { l, r: rr, w: Math.max(1, rr - l) };
  }

  // Wait until the sheet stops moving (scrolling may be animated).
  async function positionSettled(maxMs = 2500) {
    const end = Date.now() + maxMs;
    let last = hostX(), still = 0;
    while (Date.now() < end && still < 4) {
      await sleep(50);
      const x = hostX();
      still = Math.abs(x - last) < 0.5 ? still + 1 : 0;
      last = x;
    }
  }

  // ---- inputs ----
  function progressEl() {
    for (const sel of [".progress-bar-inner", ".progress-bar", "[class*='progress-bar']"]) {
      for (const e of document.querySelectorAll(sel)) {
        const r = e.getBoundingClientRect();
        if (r.width > 150 && r.height > 0 && r.bottom > 0 && r.top < innerHeight) return e;
      }
    }
    return null;
  }

  function pointer(type, el, x, y, buttons) {
    const o = { clientX: x, clientY: y, bubbles: true, cancelable: true, view: window,
                pointerId: 1, pointerType: "mouse", isPrimary: true, button: 0, buttons };
    el.dispatchEvent(type.startsWith("pointer") ? new PointerEvent(type, o) : new MouseEvent(type, o));
  }

  // Click the progress bar at fraction p (0 = start, 1 = end).
  async function seek(p) {
    const el = progressEl();
    const r = el.getBoundingClientRect();
    const x = r.left + Math.min(Math.max(p, 0), 1) * r.width, y = r.top + r.height / 2;
    pointer("pointerdown", el, x, y, 1); pointer("mousedown", el, x, y, 1);
    await sleep(30);
    pointer("pointermove", el, x, y, 1); pointer("mousemove", el, x, y, 1);
    pointer("pointerup", el, x, y, 0); pointer("mouseup", el, x, y, 0);
    el.dispatchEvent(new MouseEvent("click", { clientX: x, clientY: y, bubbles: true, cancelable: true, view: window }));
  }

  // Scroll by about px CSS px; dir +1/-1 is in the input's own direction.
  async function nudge(kind, dir, px) {
    const c = clipRect(), r = host.getBoundingClientRect();
    const x = Math.round((Math.max(c.left, r.left) + Math.min(c.right, r.right)) / 2);
    const y = Math.round(Math.min(Math.max(r.top + r.height / 2, 1), innerHeight - 1));
    const el = document.elementFromPoint(x, y) || host;
    const d = px * dir;
    const base = { clientX: x, clientY: y, bubbles: true, cancelable: true, view: window, deltaMode: 0 };
    if (kind === "wheelX") el.dispatchEvent(new WheelEvent("wheel", { ...base, deltaX: d }));
    else if (kind === "wheelY") el.dispatchEvent(new WheelEvent("wheel", { ...base, deltaY: d }));
    else {
      // drag the sheet to the left to move forward
      pointer("pointerdown", el, x, y, 1); pointer("mousedown", el, x, y, 1);
      for (let i = 1; i <= 10; i++) {
        const xi = x - d * i / 10;
        pointer("pointermove", el, xi, y, 1); pointer("mousemove", el, xi, y, 1);
        await sleep(16);
      }
      pointer("pointerup", el, x - d, y, 0); pointer("mouseup", el, x - d, y, 0);
    }
  }

  const inputState = {};   // kind -> { forward, gain, samples }

  // Does this input move the sheet? Records its direction.
  async function probeInput(kind) {
    if (kind === "progress") {
      if (!progressEl()) return false;
      const before = visibleRange().l;
      const p = before / Math.max(total, 1) < 0.5 ? 0.6 : 0.2;
      await seek(p);
      await positionSettled();
      const after = visibleRange().l;
      log("probe", { kind, moved: Math.round(after - before) });
      if (Math.abs(after - before) <= 2) return false;
      inputState.progress = { samples: [[p, after]] };
      return true;
    }
    for (const dir of [1, -1]) {
      const before = visibleRange().l;
      await nudge(kind, dir, visibleRange().w * 0.3);
      await positionSettled();
      const moved = visibleRange().l - before;
      log("probe", { kind, dir, moved: Math.round(moved) });
      if (Math.abs(moved) > 2) {
        const forward = moved > 0 ? dir : -dir;
        inputState[kind] = { forward, gain: Math.abs(moved) / (visibleRange().w * 0.3) || 1 };
        return true;
      }
    }
    return false;
  }

  // Move so that sheet position `target` comes on screen near the left.
  async function moveToward(kind, target) {
    const v = visibleRange();
    const want = Math.max(0, target - 0.1 * v.w);    // desired left edge of the view
    if (kind === "progress") {
      const st = inputState.progress;
      // Where earlier clicks landed, plus the two ends of the bar, so there
      // is always a known point on each side of where we want to go; song
      // time is not proportional to sheet position, so interpolate between
      // the nearest ones and refine with every click.
      const pts = [[0, 0], ...st.samples, [1, Math.max(total - v.w, want + 1)]]
        .sort((a, b) => a[0] - b[0]);
      const lo = pts.filter(q => q[1] <= want).pop() || pts[0];
      const hi = pts.find(q => q[0] > lo[0] && q[1] > want) || pts[pts.length - 1];
      let p = lo[0] + (hi[0] - lo[0]) * (want - lo[1]) / Math.max(1e-6, hi[1] - lo[1]);
      p = Math.min(Math.max(p, 0), 1);
      // never repeat a click that did not get us there: step past it
      if (st.lastP !== undefined && Math.abs(p - st.lastP) < 0.002) {
        p = Math.min(1, Math.max(0, p + (want > v.l ? 0.02 : -0.02)));
      }
      st.lastP = p;
      await seek(p);
      await positionSettled();
      const after = visibleRange().l;
      st.samples.push([p, after]);
      log("move", { kind, target: Math.round(target), p: +p.toFixed(4), from: Math.round(v.l), to: Math.round(after) });
      return Math.abs(after - v.l) > 1;
    }
    const st = inputState[kind];
    const delta = want - v.l;                          // + forward, - back
    const px = Math.min(Math.max(Math.abs(delta) / st.gain, v.w * 0.15), v.w * 3);
    await nudge(kind, st.forward * Math.sign(delta || 1), px);
    await positionSettled();
    const moved = visibleRange().l - v.l;
    if (Math.abs(moved) > 2 && Math.sign(moved) === Math.sign(delta || 1)) {
      st.gain = Math.min(10, Math.max(0.1, 0.5 * st.gain + 0.5 * Math.abs(moved) / px));
    }
    log("move", { kind, target: Math.round(target), from: Math.round(v.l), moved: Math.round(moved), px: Math.round(px), gain: +st.gain.toFixed(2) });
    return Math.abs(moved) > 1;
  }

  // True once every tile on screen has been drawn and stored.
  function visibleStored() {
    const clip = host ? clipRect() : { left: 0, right: innerWidth };
    if (mode === "image") {
      for (const e of sheetImages()) {
        const r = e.getBoundingClientRect();
        if (r.right <= clip.left || r.left >= clip.right) continue;
        if (!tiles.has(Math.round(geometry(e).left * 2) / 2)) return false;
      }
      return true;
    }
    for (const c of sheetCanvases()) {
      const r = c.getBoundingClientRect();
      if (r.right <= clip.left || r.left >= clip.right) continue;
      const p = pending.get(c);
      if (!p) {
        // Not drawn yet; one that stays empty for long is just empty.
        if (Date.now() - (blankSince.get(c) || Date.now()) < 8000) return false;
        continue;
      }
      if (Date.now() - p.changedAt < quietMs()) return false;   // may still be drawing
      const t = tiles.get(p.key);
      if (!t || t.data !== p.data) return false;
    }
    return true;
  }

  // Wait for the page to finish drawing what is on screen, however slow the
  // computer is.
  async function settle() {
    const end = Date.now() + quietMs() + 6000;
    await sleep(POLL_MS);
    while (Date.now() < end) {
      poll();
      if (visibleStored()) { await sleep(POLL_MS); poll(); return true; }
      await sleep(POLL_MS);
    }
    return false;
  }

  async function autoScroll() {
    if (autoRun) { autoRun.cancel = true; return; }
    autoRun = { cancel: false };
    note = "";
    const order = ["progress", "wheelX", "wheelY", "drag"];
    const failed = new Set();
    try {
      poll();
      if (!host) return;
      log("auto-start", { total: Math.round(total), view: visibleRange() });
      const pick = async () => {
        for (const k of order) {
          if (failed.has(k) || autoRun.cancel) continue;
          if (await probeInput(k)) { log("input", { kind: k }); return k; }
          failed.add(k);
        }
        return null;
      };
      let kind = await pick();
      if (!kind) {
        note = "Auto-scroll does not work on this page; drag the sheet by hand.";
        return;
      }
      let lastTarget = null, tries = 0, stuck = 0, rounds = 0, endCheckedAt = -1;
      while (!autoRun.cancel && rounds++ < 2000) {
        poll();
        const c = coverage();
        if (c.tiles && !c.gaps.length) {
          if (!(await settle())) continue;
          poll();
          if (coverage().gaps.length) continue;
          if (Math.abs(total - endCheckedAt) < 1) break;   // end already checked at this length
          // Nothing missing so far, but a long sheet may load more of itself
          // only when the end is reached: go to the very end and wait.
          const lengthBefore = total;
          for (let k = 0; k < 12 && !autoRun.cancel; k++) {
            const v = visibleRange();
            if (v.r >= total - 1) break;
            if (!(await moveToward(kind, total))) break;
          }
          for (let k = 0; k < 10 && !autoRun.cancel; k++) { await sleep(POLL_MS); poll(); }
          log("end-check", { before: Math.round(lengthBefore), after: Math.round(total), view: visibleRange() });
          endCheckedAt = total;
          continue;                                        // grew? then there are new gaps
        }
        const target = c.tiles ? c.gaps[0][0] : 0;
        if (target === lastTarget) tries++; else { lastTarget = target; tries = 0; }
        if (tries > 8) {
          // This input cannot bring this part on screen: try another one.
          log("give-up-input", { kind, target: Math.round(target) });
          failed.add(kind);
          kind = await pick();
          if (!kind) {
            note = `Auto-scroll could not reach the part at ${Math.round(100 * target / Math.max(total, 1))}% of the song; drag over it by hand.`;
            break;
          }
          tries = 0;
          continue;
        }
        const v = visibleRange();
        const atEnd = v.r >= total - 1;
        if (target >= v.l - 1 && (target < v.r - 0.15 * v.w || atEnd)) {
          const ok = await settle();                    // it is on screen: wait for it
          if (!ok) log("settle-timeout", { target: Math.round(target) });
          continue;
        }
        const moved = await moveToward(kind, target);
        stuck = moved ? 0 : stuck + 1;
        if (stuck >= 3) { tries = 99; stuck = 0; }       // not moving any more: switch input
      }
      for (let i = 0; i < 4; i++) { await sleep(POLL_MS); poll(); }
      log("auto-end", { gaps: coverage().gaps, tiles: tiles.size });
      if (coverage().gaps.length && !autoRun.cancel && !note) {
        note = "Auto-scroll could not reach every part; drag over the missing parts by hand.";
      }
    } finally {
      autoRun = null;
      render();
    }
  }

  // ---- wiring --------------------------------------------------------------
  function destroy() {
    clearInterval(timer);
    if (autoRun) autoRun.cancel = true;
    panelHost.remove();
    delete window.__fkCapture;
  }
  autoBtn.addEventListener("click", autoScroll);
  saveBtn.addEventListener("click", save);
  closeBtn.addEventListener("click", destroy);

  timer = setInterval(() => {
    try { poll(); } catch (e) { console.error("flowkey capture:", e); }
  }, POLL_MS);
  window.__fkCapture = { destroy, save, autoScroll, status: coverage, log: debugLog, version: 2 };
  window.fkDebug = () => JSON.stringify(debugLog);
  window.fkStatus = () => { const c = coverage(); console.log(c); return c; };
  window.fkSave = save;
  poll();
  console.log("flowkey capture v2 running: use the panel at the top right.");
})();

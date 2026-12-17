// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Grafika”: przeglądarka archiwów sprite'ów i edytor pikseli (EGA 16 / CGA 4).
// Import obrazu i generowanie AI dostarcza osobny moduł serwera (/api/gfx/*) – przyciski działają, gdy jest.
import { app, clear, confirmBox, get, h, modal, post, put, registerUnsaved, rgb, showError, swatches, t, toast } from "./ui.js";

const G = { archives: [], file: null, sprites: [], kind: "ega", palette: [], scale: 2, transparent: true, filter: "", bust: Date.now(),
  path: null, slots: null, openId: 0 };
let root, els = {};
// rodzaj właściciela archiwum z /api/archives (kod serwera) -> etykieta grupy
const OWNER_KIND = { auto: t("gfx.own.car"), sceneria: t("gfx.own.scenery") };

export function mount(el) {
  root = el;
  els.filter = h("input", { class: "wide", placeholder: t("gfx.filterPh"), oninput: () => { G.filter = els.filter.value.toUpperCase(); renderList(); } });
  els.list = h("div", { class: "arclist" });
  els.main = h("div", { class: "center" });
  root.append(h("div", { class: "cols" }, h("aside", { class: "side" }, h("h2", null, t("gfx.archives")), els.filter, els.list), els.main));
  G.path = (app.project && app.project.path) || null;
  // „project” przychodzi po każdym odświeżeniu (oznaczenie kopii, paczki) – stan zerujemy tylko przy innym
  // katalogu gry (project.js pytał już o niezapisane zmiany); świeża kopia robocza zachowuje edycję
  app.on("project", () => {
    const path = (app.project && app.project.path) || null;
    if (path !== G.path) {
      G.path = path;
      if (!app.keepEdits) { G.file = null; G.archives = []; G.openId++; closeEditor(); clear(els.main); }
    }
    loadArchives();
  });
  registerUnsaved(() => (editorDirty() ? t("gfx.unsavedItem", { name: E.meta.name.trim(), file: G.file }) : ""));
  loadArchives();
}

export function show() { if (!G.archives.length) loadArchives(); }

async function loadArchives() {
  if (!app.project || !app.project.path) return;
  try {
    const d = await get("/api/archives");
    G.archives = d.archives;
    renderList();
    if (!G.file && G.archives.length) openArchive(G.archives[0].file, true);
  } catch (e) { showError(e); }
}

function renderList() {
  clear(els.list);
  const groups = {};
  for (const a of G.archives) {
    if (G.filter && !a.file.toUpperCase().includes(G.filter) && !(a.owner || "").toUpperCase().includes(G.filter)) continue;
    const key = a.owner_kind === "gra" ? t("gfx.own.game") : `${OWNER_KIND[a.owner_kind] || a.owner_kind} ${a.owner}`;
    (groups[key] ||= []).push(a);
  }
  for (const [g, list] of Object.entries(groups)) {
    els.list.append(h("div", { class: "grp" }, g));
    for (const a of list) els.list.append(h("button", { class: a.file === G.file ? "active" : "", onclick: () => openArchive(a.file) },
      h("span", null, a.file), h("span", { class: "k" }, a.kind.toUpperCase())));
  }
}

async function openArchive(file, force = false) {
  if (!force && editorDirty() && !(await confirmBox(t("common.unsaved"),
    t("gfx.discardOpen", { name: E.meta.name.trim(), file }), t("common.discard"), true))) return;
  const id = ++G.openId;
  try {
    const d = await get("/api/archive/" + encodeURIComponent(file));
    if (id !== G.openId) return;
    if (d.file !== G.file) G.slots = null;
    closeEditor();
    Object.assign(G, { file: d.file, sprites: d.sprites, kind: d.kind, palette: d.palette, readonly: !!d.readonly });
    renderList();
    renderGrid();
  } catch (e) { showError(e); }
}

// Opis slotów archiwum z modułu gfx_api (seria skal itd.); null, gdy moduł niedostępny.
async function loadSlots() {
  if (!app.config.gfx_api || !G.file) return null;
  if (G.slots && G.slots.archive === G.file) return G.slots;
  const file = G.file;
  try {
    const d = await get("/api/gfx/slots?archive=" + encodeURIComponent(file));
    if (file === G.file) G.slots = { archive: file, byName: Object.fromEntries(d.slots.map((s) => [s.name.trim(), s])) };
    return G.slots;
  } catch (e) { console.warn("gfx/slots:", e); return null; }
}

const pngUrl = (i, scale, transparent) =>
  `/api/archive/${encodeURIComponent(G.file)}/sprite/${i}.png?scale=${scale}&transparent=${transparent ? 1 : 0}&t=${G.bust}`;

function renderGrid() {
  const m = clear(els.main);
  const scaleSel = h("select", { onchange: () => { G.scale = +scaleSel.value; renderGrid(); } }, [1, 2, 3, 4].map((s) => h("option", { value: s }, `${s}×`)));
  scaleSel.value = G.scale;
  m.append(h("div", { class: "row", style: { padding: "10px 14px", borderBottom: "1px solid var(--line)" } },
    h("h2", { class: "grow", style: { margin: 0 } }, `${G.file} · ${G.kind.toUpperCase()} · ` + t("gfx.spriteCount", { n: G.sprites.length })),
    G.readonly ? h("span", { class: "dim", title: t("gfx.vgaTip") }, t("gfx.vgaReadonly")) : null,
    h("label", { class: "inl" }, h("input", { type: "checkbox", checked: G.transparent, onchange: (ev) => { G.transparent = ev.target.checked; renderGrid(); } }), t("gfx.maskTransparency")),
    h("span", { class: "dim" }, t("gfx.zoom")), scaleSel));
  const grid = h("div", { class: "spritegrid" });
  for (const s of G.sprites) {
    if (s.error) { grid.append(h("div", { class: "tile" }, h("span", { class: "nm" }, `${s.name} – ${s.error}`))); continue; }
    grid.append(h("div", { class: "tile" + (s.mask_of !== null && s.mask_of !== undefined ? " mask" : ""), title: t("gfx.tileTip", { hx: s.hot_x, hy: s.hot_y, x: s.x, y: s.y, pm: s.planemap }), onclick: () => (G.readonly ? viewLarge(s) : openEditor(s.index)) },
      h("img", { src: pngUrl(s.index, G.scale, G.transparent), loading: "lazy", alt: s.name }),
      h("span", { class: "nm" }, s.name, " ", h("small", null, `${s.width}×${s.height}`), s.mask_of !== null && s.mask_of !== undefined ? h("small", null, " " + t("gfx.mask")) : "")));
  }
  m.append(h("div", { class: "scroll", style: { flex: 1 } }, grid));
}

// podgląd sprite'a VGA (.VSH) w powiększeniu – bez edycji
function viewLarge(s) {
  const z = Math.max(1, Math.min(6, Math.floor(560 / Math.max(s.width, s.height, 1))));
  modal(`${G.file} · ${s.name}`, h("div", null,
    h("p", { class: "dim" }, t("gfx.tileTip", { hx: s.hot_x, hy: s.hot_y, x: s.x, y: s.y, pm: s.planemap }) + ` · ${s.width}×${s.height}`),
    h("div", { style: { overflow: "auto", maxHeight: "70vh", background: "#000", padding: "8px" } },
      h("img", { src: pngUrl(s.index, z, G.transparent), style: { imageRendering: "pixelated" } }))));
}

// ====================================================================== edytor pikseli
const E = { idx: 0, meta: null, w: 0, h: 0, px: null, orig: null, mask: null, zoom: 8, grid: true, showMask: false,
  tool: "pencil", c1: 15, c2: 0, sel: null, clip: null, paste: null, undo: [], redo: [] };

async function openEditor(index) {
  try {
    const d = await get(`/api/archive/${encodeURIComponent(G.file)}/sprite/${index}`);
    Object.assign(E, { idx: index, meta: d, w: d.width, h: d.height, px: Uint8Array.from(d.pixels.flat()), mask: d.mask_pixels ? Uint8Array.from(d.mask_pixels.flat()) : null,
      sel: null, paste: null, undo: [], redo: [] });
    E.orig = E.px.slice();
    E.c1 = d.palette.length - 1; E.c2 = 0;
    E.zoom = Math.max(1, Math.min(24, Math.floor(Math.min((els.main.clientWidth - 320) / E.w, (els.main.clientHeight - 120) / E.h))));
    renderEditor();
  } catch (e) { showError(e); }
}

const isDirty = () => E.px && E.orig && E.px.some((v, i) => v !== E.orig[i]);
// edytor jest otwarty (płótno w dokumencie) i ma zmiany
const editorDirty = () => !!(els.cv && els.cv.isConnected && isDirty());
function closeEditor() {
  Object.assign(E, { meta: null, px: null, orig: null, mask: null, sel: null, paste: null, undo: [], redo: [] });
  els.cv = null;
}

function renderEditor() {
  const m = clear(els.main);
  const d = E.meta;
  els.cv = h("canvas", { class: "px" });
  const wrap = h("div", { class: "pxcanvaswrap" }, els.cv);
  const tools = [["pencil", "✎", t("gfx.tool.pencil")], ["fill", "◧", t("gfx.tool.fill")], ["pick", "⌖", t("gfx.tool.pick")], ["select", "⬚", t("gfx.tool.select")]];
  els.toolbtns = h("div", { class: "toolbar" }, tools.map(([tool, ic, tip]) => h("button", { class: "btn" + (E.tool === tool ? " on" : ""), title: tip, onclick: () => { setTool(tool); } }, ic)));
  els.colors = h("div");
  els.status = h("div", { class: "mono dim", style: { fontSize: "11px" } });
  els.save = h("button", { class: "btn primary", onclick: saveSprite }, t("gfx.saveToArchive"));
  const gfxOn = !!app.config.gfx_api;
  const side = h("aside", { class: "side right" },
    h("div", { class: "row" }, h("button", { class: "btn small", onclick: async () => {
      if (isDirty() && !(await confirmBox(t("common.unsaved"), t("gfx.discardSprite"), t("common.discard"), true))) return;
      closeEditor();
      renderGrid();
    } }, t("gfx.backToArchive"))),
    h("h2", { style: { marginTop: "10px" } }, `${d.name}`),
    h("div", { class: "kv mono", style: { fontSize: "11px" } }, h("span", null, t("gfx.kv.file")), h("span", null, G.file), h("span", null, t("gfx.kv.size")), h("span", null, `${d.width}×${d.height}`),
      h("span", null, "hot"), h("span", null, `${d.hot_x}, ${d.hot_y}`), h("span", null, t("gfx.kv.pos")), h("span", null, `${d.x}, ${d.y}`),
      h("span", null, "planemap"), h("span", null, d.planemap), h("span", null, t("gfx.mask")), h("span", null, d.mask !== null && d.mask !== undefined ? G.sprites[d.mask].name : d.is_mask ? t("gfx.isMask") : "–")),
    h("div", { class: "sep" }), h("h4", null, t("gfx.tools")), els.toolbtns,
    h("div", { class: "toolbar", style: { marginTop: "6px" } },
      h("button", { class: "btn", title: t("gfx.tip.undo"), onclick: undo }, "↶"), h("button", { class: "btn", title: t("gfx.tip.redo"), onclick: redo }, "↷"),
      h("button", { class: "btn", title: t("gfx.tip.zoomOut"), onclick: () => { E.zoom = Math.max(1, E.zoom - 1); draw(); } }, "−"),
      h("button", { class: "btn", title: t("gfx.tip.zoomIn"), onclick: () => { E.zoom = Math.min(32, E.zoom + 1); draw(); } }, "+"),
      h("button", { class: "btn" + (E.grid ? " on" : ""), title: t("gfx.tip.grid"), onclick: (ev) => { E.grid = !E.grid; ev.target.classList.toggle("on", E.grid); draw(); } }, "#"),
      h("button", { class: "btn" + (E.showMask ? " on" : ""), title: t("gfx.tip.mask"), disabled: !E.mask && !d.is_mask,
        onclick: (ev) => { E.showMask = !E.showMask; ev.target.classList.toggle("on", E.showMask); draw(); } }, "M")),
    h("div", { class: "sep" }), h("h4", null, t("gfx.palette", { pal: G.kind === "cga" ? "CGA (4)" : "EGA (16)" })), els.colors,
    h("div", { class: "sep" }), els.status, h("div", { class: "sep" }),
    h("div", { class: "row" }, els.save, h("button", { class: "btn", onclick: () => { pushUndo(); E.px = E.orig.slice(); draw(); } }, t("gfx.revert"))),
    h("div", { class: "sep" }), h("h4", null, t("gfx.newGfx")),
    els.slotInfo = h("div", { class: "dim", style: { fontSize: "11px", marginBottom: "6px" } }),
    h("div", { class: "row" },
      h("button", { class: "btn", disabled: !gfxOn, title: gfxOn ? "" : t("gfx.importNa"), onclick: importDialog }, t("gfx.importImage")),
      h("button", { class: "btn", disabled: !gfxOn, title: gfxOn ? "" : t("gfx.generateNa"), onclick: generateDialog }, t("gfx.generate")),
      els.series = h("button", { class: "btn hidden", onclick: seriesDialog }, t("gfx.importSeries"))));
  m.append(h("div", { class: "pxed" }, wrap, side));
  if (gfxOn) showSlotInfo(d);
  renderColors();
  bindCanvas();
  draw();
}

function setTool(t) {
  E.tool = t; E.paste = null;
  [...els.toolbtns.children].forEach((b, i) => b.classList.toggle("on", ["pencil", "fill", "pick", "select"][i] === t));
  draw();
}

function renderColors() {
  const pal = E.meta.palette;
  clear(els.colors).append(
    h("div", { class: "colorbox", style: { marginBottom: "6px" } }, h("span", { class: "sw", style: { background: rgb(pal[E.c1]) } }), t("gfx.lmb", { c: E.c1 }),
      h("span", { class: "sw", style: { background: rgb(pal[E.c2]) } }), t("gfx.rmb", { c: E.c2 })),
    swatches(pal, E.c1, (i, ev, right) => { if (right) E.c2 = i; else E.c1 = i; renderColors(); }, G.kind === "cga" ? "cga" : ""));
}

function pushUndo() { E.undo.push(E.px.slice()); if (E.undo.length > 200) E.undo.shift(); E.redo = []; }
function undo() { if (!E.undo.length) return; E.redo.push(E.px); E.px = E.undo.pop(); draw(); }
function redo() { if (!E.redo.length) return; E.undo.push(E.px); E.px = E.redo.pop(); draw(); }

function draw() {
  if (!els.cv || !els.cv.isConnected || !E.px) return;
  const { w, h: hh, zoom: z } = E;
  const cv = els.cv;
  cv.width = w * z; cv.height = hh * z;
  const ctx = cv.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  const pal = E.meta.palette, full = pal.length - 1;
  const img = new ImageData(w, hh);
  const src = E.paste ? withPaste() : E.px;
  for (let i = 0; i < w * hh; i++) {
    const c = pal[src[i]] || [255, 0, 255];
    let a = 255;
    if (E.showMask) {
      if (E.mask && E.mask[i] === full) a = 40;
      else if (!E.mask && E.meta.is_mask && src[i] === full) a = 40;
    }
    img.data.set([c[0], c[1], c[2], a], i * 4);
  }
  const off = new OffscreenCanvas(w, hh);
  off.getContext("2d").putImageData(img, 0, 0);
  ctx.drawImage(off, 0, 0, w * z, hh * z);
  if (E.grid && z >= 6) {
    ctx.strokeStyle = "rgba(255,255,255,0.08)"; ctx.lineWidth = 1; ctx.beginPath();
    for (let x = 0; x <= w; x++) { ctx.moveTo(x * z + 0.5, 0); ctx.lineTo(x * z + 0.5, hh * z); }
    for (let y = 0; y <= hh; y++) { ctx.moveTo(0, y * z + 0.5); ctx.lineTo(w * z, y * z + 0.5); }
    ctx.stroke();
    ctx.strokeStyle = "rgba(255,255,255,0.2)"; ctx.beginPath();
    for (let x = 0; x <= w; x += 8) { ctx.moveTo(x * z + 0.5, 0); ctx.lineTo(x * z + 0.5, hh * z); }
    ctx.stroke();
  }
  if (E.sel) {
    const [x0, y0, x1, y1] = normSel(E.sel);
    ctx.strokeStyle = "#55ffff"; ctx.setLineDash([4, 3]); ctx.lineWidth = 1;
    ctx.strokeRect(x0 * z + 0.5, y0 * z + 0.5, (x1 - x0 + 1) * z - 1, (y1 - y0 + 1) * z - 1); ctx.setLineDash([]);
  }
  if (E.paste) { ctx.strokeStyle = "#ffff55"; ctx.strokeRect(E.paste.x * z + 0.5, E.paste.y * z + 0.5, E.paste.w * z - 1, E.paste.h * z - 1); }
  els.save.disabled = !app.writable || !isDirty() || !!E.saving;
  els.save.title = app.writable ? "" : t("common.notWorkcopy");
}

function withPaste() {
  const out = E.px.slice(), p = E.paste;
  for (let y = 0; y < p.h; y++) for (let x = 0; x < p.w; x++) {
    const tx = p.x + x, ty = p.y + y;
    if (tx >= 0 && ty >= 0 && tx < E.w && ty < E.h) out[ty * E.w + tx] = p.data[y * p.w + x];
  }
  return out;
}

const normSel = (s) => [Math.min(s.x0, s.x1), Math.min(s.y0, s.y1), Math.max(s.x0, s.x1), Math.max(s.y0, s.y1)];

function bindCanvas() {
  const cv = els.cv;
  let down = null, last = null;
  const at = (ev) => {
    const r = cv.getBoundingClientRect();
    return [Math.floor((ev.clientX - r.left) / E.zoom), Math.floor((ev.clientY - r.top) / E.zoom)];
  };
  const inside = (x, y) => x >= 0 && y >= 0 && x < E.w && y < E.h;
  const plot = (x, y, c) => { if (inside(x, y)) E.px[y * E.w + x] = c; };
  const line = (x0, y0, x1, y1, c) => {
    const dx = Math.abs(x1 - x0), dy = -Math.abs(y1 - y0), sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    for (;;) { plot(x0, y0, c); if (x0 === x1 && y0 === y1) break; const e2 = 2 * err; if (e2 >= dy) { err += dy; x0 += sx; } if (e2 <= dx) { err += dx; y0 += sy; } }
  };
  cv.addEventListener("contextmenu", (ev) => ev.preventDefault());
  cv.addEventListener("mousedown", (ev) => {
    const [x, y] = at(ev);
    const c = ev.button === 2 ? E.c2 : E.c1;
    if (E.paste) { pushUndo(); E.px = withPaste(); E.paste = null; draw(); return; }
    if (E.tool === "pencil") { pushUndo(); plot(x, y, c); down = { c }; last = [x, y]; }
    else if (E.tool === "fill" && inside(x, y)) { pushUndo(); flood(x, y, c); }
    else if (E.tool === "pick" && inside(x, y)) { const v = E.px[y * E.w + x]; if (ev.button === 2) E.c2 = v; else E.c1 = v; renderColors(); }
    else if (E.tool === "select") { E.sel = { x0: clampX(x), y0: clampY(y), x1: clampX(x), y1: clampY(y) }; down = { sel: true }; }
    draw();
  });
  cv.addEventListener("mousemove", (ev) => {
    const [x, y] = at(ev);
    els.status.textContent = inside(x, y) ? t("gfx.status", { x, y, c: E.px[y * E.w + x] }) + (E.mask ? t("gfx.statusMask", { m: E.mask[y * E.w + x] }) : "") : "";
    if (E.paste) { E.paste.x = x; E.paste.y = y; draw(); return; }
    if (!down) return;
    if (down.sel) { E.sel.x1 = clampX(x); E.sel.y1 = clampY(y); draw(); }
    else if (E.tool === "pencil") { line(last[0], last[1], x, y, down.c); last = [x, y]; draw(); }
  });
  window.addEventListener("mouseup", () => { down = null; });
  cv.addEventListener("wheel", (ev) => {
    if (!ev.ctrlKey) return;
    ev.preventDefault();
    E.zoom = Math.max(1, Math.min(32, E.zoom + (ev.deltaY < 0 ? 1 : -1)));
    draw();
  }, { passive: false });
}
const clampX = (x) => Math.max(0, Math.min(E.w - 1, x));
const clampY = (y) => Math.max(0, Math.min(E.h - 1, y));

function flood(x, y, c) {
  const t = E.px[y * E.w + x];
  if (t === c) return;
  const st = [[x, y]];
  while (st.length) {
    const [cx, cy] = st.pop();
    if (cx < 0 || cy < 0 || cx >= E.w || cy >= E.h || E.px[cy * E.w + cx] !== t) continue;
    E.px[cy * E.w + cx] = c;
    st.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
  }
}

function copySel() {
  if (!E.sel) { toast(t("gfx.needRect"), "warn"); return; }
  const [x0, y0, x1, y1] = normSel(E.sel);
  const w = x1 - x0 + 1, hh = y1 - y0 + 1, data = new Uint8Array(w * hh);
  for (let y = 0; y < hh; y++) for (let x = 0; x < w; x++) data[y * w + x] = E.px[(y0 + y) * E.w + x0 + x];
  E.clip = { w, h: hh, data };
  toast(t("gfx.copied", { w, h: hh }));
}

function pasteClip() {
  if (!E.clip) return;
  const [x0, y0] = E.sel ? normSel(E.sel) : [0, 0];
  E.paste = { x: x0, y: y0, w: E.clip.w, h: E.clip.h, data: E.clip.data };
  draw();
}

document.addEventListener("keydown", (ev) => {
  if (!root || !root.classList.contains("active") || !els.cv || !els.cv.isConnected) return;
  const tag = (ev.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return;
  const k = ev.key.toLowerCase();
  if (ev.ctrlKey && k === "z") { ev.preventDefault(); ev.shiftKey ? redo() : undo(); }
  else if (ev.ctrlKey && k === "y") { ev.preventDefault(); redo(); }
  else if (ev.ctrlKey && k === "c") { ev.preventDefault(); copySel(); }
  else if (ev.ctrlKey && k === "v") { ev.preventDefault(); pasteClip(); }
  else if (ev.ctrlKey && k === "s") { ev.preventDefault(); saveSprite(); }
  else if (k === "escape") { E.paste = null; E.sel = null; draw(); }
  else if (k === "delete" && E.sel) {
    pushUndo(); const [x0, y0, x1, y1] = normSel(E.sel);
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) E.px[y * E.w + x] = E.c2;
    draw();
  }
  else if (!ev.ctrlKey && ({ b: "pencil", g: "fill", i: "pick", m: "select" })[k]) setTool({ b: "pencil", g: "fill", i: "pick", m: "select" }[k]);
  else if (k === "#") { E.grid = !E.grid; draw(); }
});

async function saveSprite() {
  if (!E.px || !isDirty() || E.saving) return;
  if (!app.writable) { toast(t("common.saveDisabled"), "warn"); return; }
  // migawka wysyłanych pikseli: zmiany zrobione w trakcie zapisu zostają niezapisane
  const sent = E.px.slice(), meta = E.meta, file = G.file;
  const rows = [];
  for (let y = 0; y < E.h; y++) rows.push(Array.from(sent.slice(y * E.w, (y + 1) * E.w)));
  E.saving = true;
  try {
    const r = await put(`/api/archive/${encodeURIComponent(file)}/sprite/${E.idx}`, { width: E.w, height: E.h, pixels: rows });
    if (E.meta === meta && G.file === file) E.orig = sent;
    G.bust = Date.now();
    app.emit("assets-changed", { archive: file });
    toast(t("common.saved", { files: r.written.join(", ") }) + (r.backup ? "\n" + t("common.backup", { dir: r.backup.dir }) : ""));
  } catch (e) { showError(e); }
  finally { E.saving = false; draw(); }
}

// ---------------------------------------------------------------------- import i AI (moduł gfx_api)
function applyImported(d) {
  let px = d.pixels;
  if (px && Array.isArray(px[0])) px = px.flat();
  const w = d.width ?? E.w, hh = d.height ?? E.h;
  if (!px || px.length !== E.w * E.h || w !== E.w || hh !== E.h) return false;
  pushUndo();
  E.px = Uint8Array.from(px);
  draw();
  return true;
}

async function importBlob(blob, filename) {
  const opts = convOptions();
  const ok = await modal(t("gfx.importTitle"), h("div", null, h("p", null, t("gfx.importText", { file: filename, name: E.meta.name, w: E.w, h: E.h, kind: G.kind.toUpperCase() })),
    ...opts.els), [{ label: t("common.cancel"), value: false }, { label: t("gfx.importBtn"), value: true, cls: "primary" }]);
  if (!ok) return;
  const fd = new FormData();
  fd.append("file", blob, filename);
  fd.append("archive", G.file);
  fd.append("sprite", E.meta.name.trim());
  fd.append("index", String(E.idx));
  opts.fill(fd);
  try {
    const r = await fetch("/api/gfx/import", { method: "POST", body: fd });
    const d = await r.json();
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail));
    const sprite = d.sprite || d;
    if (applyImported(sprite)) toast(t("gfx.imported"));
    else {
      const img = d.preview ? h("img", { src: d.preview.startsWith("data:") ? d.preview : "data:image/png;base64," + d.preview, style: { imageRendering: "pixelated", maxWidth: "600px" } }) : null;
      await modal(t("gfx.importResult"), h("div", null, img, h("pre", { class: "mono", style: { maxHeight: "200px", overflow: "auto" } }, JSON.stringify(Object.keys(d)))));
    }
  } catch (e) { showError(e); }
}

function importDialog() {
  const inp = h("input", { type: "file", accept: "image/*", onchange: () => { const f = inp.files[0]; if (f) importBlob(f, f.name); } });
  inp.click();
}

async function generateDialog() {
  const prompt = h("textarea", { rows: 4, class: "wide", placeholder: t("gfx.promptPh") });
  const res = h("div", { class: "spritegrid", style: { padding: "8px 0" } });
  await modal(t("gfx.genTitle"), h("div", { style: { width: "640px" } },
    h("p", { class: "dim" }, t("gfx.genText", { file: G.file, name: E.meta.name, w: E.w, h: E.h })), prompt,
    h("div", { class: "row", style: { marginTop: "6px" } }, h("button", { class: "btn primary", onclick: async () => {
      clear(res).append(h("span", { class: "dim" }, t("gfx.generating")));
      try {
        const r = await fetch("/api/gfx/generate", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt: prompt.value, template: { archive: G.file, sprite: E.meta.name.trim(), index: E.idx, width: E.w, height: E.h, kind: G.kind } }) });
        const d = await r.json();
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : JSON.stringify(d.detail));
        clear(res);
        for (const im of d.images || d.candidates || []) {
          const src = typeof im === "string" ? (im.startsWith("data:") || im.startsWith("/") ? im : "data:image/png;base64," + im) : (im.url || im.png || im.preview);
          res.append(h("div", { class: "tile", onclick: async () => { const b = await (await fetch(src)).blob(); importBlob(b, t("gfx.candidateFile")); } },
            h("img", { src, style: { maxWidth: "180px" } })));
        }
        if (!res.children.length) res.append(h("span", { class: "dim" }, t("gfx.noCandidates")));
      } catch (e) { clear(res); showError(e); }
    } }, t("gfx.genBtn"))), res));
}

// ---------------------------------------------------------------------- seria skal (jeden obraz → wszystkie skale)
// /api/gfx/slots podaje dla slotu listę `series` (obrazy serii z maskami); /api/gfx/import z series=true
// zwraca piksele całej serii (bez zapisu), /api/gfx/apply zapisuje je do archiwum.
async function showSlotInfo(meta) {
  const sl = await loadSlots();
  if (!sl || E.meta !== meta || !els.series || !els.series.isConnected) return;
  const slot = sl.byName[meta.name.trim()];
  if (!slot) return;
  els.slotInfo.textContent = slot.title || slot.label || "";
  const images = seriesImages(slot);
  if (images.length > 1) {
    els.series.classList.remove("hidden");
    els.series.title = t("gfx.seriesTip", { n: images.length, list: images.join(", ") });
  }
}

function seriesImages(slot) {
  const by = G.slots ? G.slots.byName : {};
  return (slot.series || []).map((n) => n.trim()).filter((n) => !(by[n] && by[n].mask_of));
}

// wspólne opcje konwersji (import pojedynczy i seria)
function convOptions() {
  const dither = h("select", null, h("option", { value: "bayer" }, t("gfx.dBayer4")), h("option", { value: "bayer2" }, "Bayer 2×2"), h("option", { value: "floyd" }, "Floyd–Steinberg"), h("option", { value: "none" }, t("gfx.dNone")));
  const fit = h("select", null, h("option", { value: "contain" }, t("gfx.fitContain")), h("option", { value: "cover" }, t("gfx.fitCover")), h("option", { value: "stretch" }, t("gfx.fitStretch")));
  const bg = h("input", { type: "checkbox" });
  return {
    els: [h("label", { class: "f" }, h("span", null, t("gfx.dither")), dither), h("label", { class: "f" }, h("span", null, t("gfx.fit")), fit),
      h("label", { class: "f" }, h("span", null, t("gfx.bgKey")), bg)],
    fill(fd) { fd.append("dither", dither.value); fd.append("fit", fit.value); if (bg.checked) fd.append("bg_key", "auto"); },
    get dither() { return dither.value; },
  };
}

async function seriesDialog() {
  if (isDirty() && !(await confirmBox(t("common.unsaved"),
    t("gfx.seriesDiscard", { name: E.meta.name.trim() }), t("common.discard"), true))) return;
  if (isDirty()) { pushUndo(); E.px = E.orig.slice(); draw(); }
  const inp = h("input", { type: "file", accept: "image/*", onchange: () => { const f = inp.files[0]; if (f) importSeries(f, f.name); } });
  inp.click();
}

async function importSeries(blob, filename) {
  const meta = E.meta, idx = E.idx, file = G.file;
  const slot = G.slots && G.slots.byName[meta.name.trim()];
  const names = slot ? seriesImages(slot) : [];
  const opts = convOptions();
  const ok = await modal(t("gfx.seriesTitle"), h("div", { style: { maxWidth: "560px" } },
    h("p", null, t("gfx.seriesText", { file: filename, n: names.length, list: names.join(", "), archive: file })),
    ...opts.els), [{ label: t("common.cancel"), value: false }, { label: t("gfx.seriesBtn"), value: true, cls: "primary" }]);
  if (!ok) return;
  const fd = new FormData();
  fd.append("file", blob, filename);
  fd.append("archive", file);
  fd.append("sprite", meta.name.trim());
  fd.append("index", String(idx));
  fd.append("series", "true");
  opts.fill(fd);
  let d;
  try { d = await post("/api/gfx/import", fd); } catch (e) { showError(e); return; }
  const items = d.sprites || [];
  const imgs = items.filter((s) => !s.mask_of);
  if (imgs.length < 2) toast(t("gfx.seriesOne"), "warn");
  const src = (b64) => (b64.startsWith("data:") ? b64 : "data:image/png;base64," + b64);
  const grid = h("div", { class: "spritegrid", style: { padding: "4px 0", maxHeight: "60vh", overflow: "auto" } },
    imgs.map((s) => h("div", { class: "tile" },
      h("img", { src: src(s.preview || s.png), style: { width: s.width * 2 + "px", imageRendering: "pixelated" }, alt: s.name }),
      h("span", { class: "nm" }, s.name.trim(), " ", h("small", null, `${s.width}×${s.height}`)))));
  const pcs = G.kind === "ega" && G.archives.some((a) => a.file.toUpperCase() === file.toUpperCase().replace(/\.PES$/, ".PCS"));
  const cga = h("input", { type: "checkbox" });
  const masks = items.length - imgs.length;
  const saved = await modal(t("gfx.seriesPreview"), h("div", { style: { maxWidth: "820px" } },
    h("p", { class: "dim", style: { marginTop: 0 } }, t("gfx.seriesImages", { n: imgs.length }) + (masks ? t("gfx.seriesMasks", { n: masks }) : "") +
      t("gfx.seriesNote"), app.writable ? "" : " " + t("gfx.seriesNoWrite")),
    grid,
    pcs ? h("label", { class: "inl" }, cga, t("gfx.seriesCga", { file: file.replace(/\.PES$/i, ".PCS") })) : null),
  [{ label: t("common.cancel"), value: false }, { label: t("gfx.seriesSave", { n: items.length }), cls: "primary", action: async () => {
    if (!app.writable) { toast(t("common.saveDisabled"), "warn"); return false; }
    try {
      return await post("/api/gfx/apply", { archive: file, sprites: items.map((s) => ({ name: s.name, pixels: s.pixels })),
        cga: pcs && cga.checked, dither: opts.dither });
    } catch (e) { showError(e); return false; }
  } }]);
  if (!saved) return;
  toast(t("gfx.seriesSaved", { n: saved.sprites.length, files: saved.written.join(", ") }) + (saved.backup ? "\n" + t("common.backup", { dir: saved.backup.dir }) : ""));
  G.bust = Date.now();
  app.emit("assets-changed", { archive: file });
  if (G.file === file) { await openArchive(file, true); if (G.file === file) openEditor(idx); }
}

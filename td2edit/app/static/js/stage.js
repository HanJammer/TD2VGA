// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Trasa”: widok z góry, profil, edycja strumienia, rekordy, pobocze, ruch, kolory, znaki, strefy.
// Stan etapu to JSON z serwera (Stage.to_json); cofanie/ponawianie = stos migawek {stage, sgn}.
import {
  EGA, History, app, clear, clone, confirmBox, debounce, ega, fitCanvas, get, h, nibbleWord, numInput,
  post, problemList, put, registerUnsaved, showError, swatches, t, toast,
} from "./ui.js";

const FLAG_BITS = [[0x02, t("stage.flag.barrierR")], [0x04, t("stage.flag.dropoffR")], [0x08, t("stage.flag.cliffR")],
  [0x10, t("stage.flag.barrierL")], [0x20, t("stage.flag.dropoffL")], [0x40, t("stage.flag.cliffL")], [0x80, t("stage.flag.tunnel")]];
const COLOUR_LABELS = { left_verge: t("stage.col.leftVerge"), right_ground: t("stage.col.rightGround"),
  shoulder: t("stage.col.shoulder"), sky: t("stage.col.sky"), far_band: t("stage.col.farBand") };
const STYLE_LABELS = { wide_left: t("stage.style.wideLeft"), tunnel_open: t("stage.style.tunnelOpen"),
  no_backdrop: t("stage.style.noBackdrop") };
const UNIT_FT = 5280 / 420;
const LATERAL_PER_UNIT = 500 / 1.5734;

const S = {
  code: null, n: 0, stages: 0, name: "", stage: null, sgn: null, font: null, geometry: null, problems: [],
  files: {}, saved: "", sel: null, hover: null, view: null, rec: 0, meta: null, seq: 0,
  path: null, loadId: 0, saving: false, pvSel: null,
};
const hist = new History(150);
let root, els = {}, preview = null, selDragging = false;
// rozmiar podglądu 3D: "c" = zwinięty, 2 / 3 = skala obrazu 320×200 (zapamiętywany w przeglądarce)
const PV_KEY = "td2edit.preview3d";
let pvSize = (() => { const v = localStorage.getItem(PV_KEY); return v === "c" ? "c" : v === "3" ? 3 : 2; })();

// ====================================================================== montaż
export function mount(el) {
  root = el;
  els.scen = h("select", { class: "wide", onchange: () => load(els.scen.value, 0) });
  els.stagebtns = h("div", { class: "stagebtns" });
  els.info = h("div", { class: "kv" });
  els.problems = h("div");
  els.undo = h("button", { class: "btn", onclick: undo, title: "Ctrl+Z" }, t("common.undo"));
  els.redo = h("button", { class: "btn", onclick: redo, title: "Ctrl+Y" }, t("common.redo"));
  els.save = h("button", { class: "btn primary", onclick: save, title: "Ctrl+S" }, t("stage.save"));
  els.revert = h("button", { class: "btn", onclick: () => S.code && load(S.code, S.n, true) }, t("common.reload"));
  const side = h("aside", { class: "side" },
    h("h2", null, t("stage.scenery")), els.scen, h("div", { class: "sep" }),
    h("h4", null, t("stage.stage")), els.stagebtns, h("div", { class: "sep" }),
    h("div", { class: "row tight" }, els.undo, els.redo), h("div", { class: "row tight", style: { marginTop: "6px" } }, els.save, els.revert),
    h("div", { class: "sep" }), els.info, h("div", { class: "sep" }), h("h3", null, t("common.validation")), els.problems);

  els.top = h("canvas");
  els.hud = h("div", { class: "viewhud" });
  els.legend = h("div", { class: "legend" },
    ...[["#aaaaaa", t("stage.lg.road")], ["#5555ff", t("stage.lg.wide")], ["#aa00aa", t("stage.lg.tunnel")],
      ["#ff5555", t("stage.lg.dropoff")], ["#aa5500", t("stage.lg.cliff")], ["#55ffff", t("stage.lg.selection")]]
      .map(([c, label]) => h("span", null, h("i", { style: { background: c } }), label)));
  const viewtools = h("div", { class: "viewtools" },
    h("button", { class: "btn small", onclick: () => { fitView(); drawTop(); } }, t("stage.fit")),
    h("button", { class: "btn small", onclick: () => zoomSel() }, t("stage.zoomSel")));
  els.prof = h("canvas");
  els.preview = h("div", { id: "preview3d" }, h("div", { class: "placeholder" }, t("stage.pv.na")));
  els.pvbtns = h("span", { class: "row tight" });
  els.pvbox = h("div", { class: "pvbox" }, h("div", { class: "pvhead" },
    h("span", { class: "grow" }, t("stage.pv.head")), els.pvbtns), els.preview);
  const center = h("div", { class: "center stagecenter" },
    h("div", { class: "viewwrap" }, els.top, els.hud, viewtools, els.legend),
    h("div", { class: "profilewrap" }, els.prof), els.pvbox);
  setPreviewSize(pvSize, false);

  const subs = [["stream", t("stage.sub.stream")], ["records", t("stage.sub.records")], ["roadside", t("stage.sub.roadside")],
    ["traffic", t("stage.sub.traffic")], ["colours", t("stage.sub.colours")], ["signs", t("stage.sub.signs")],
    ["zones", t("stage.sub.zones")]];
  els.subtabs = h("div", { class: "subtabs" });
  els.panes = {};
  const right = h("aside", { class: "side right" }, els.subtabs);
  for (const [k, label] of subs) {
    els.panes[k] = h("div", { class: "subpane" + (k === "stream" ? " active" : "") });
    right.append(els.panes[k]);
    els.subtabs.append(h("button", { class: k === "stream" ? "active" : "", onclick: (ev) => {
      [...els.subtabs.children].forEach((b) => b.classList.toggle("active", b === ev.target));
      Object.entries(els.panes).forEach(([kk, p]) => p.classList.toggle("active", kk === k));
    } }, label));
  }
  root.append(h("div", { class: "cols" }, side, center, right));
  bindTop();
  bindProfile();
  new ResizeObserver(() => { drawTop(); drawProfile(); }).observe(els.top);
  new ResizeObserver(() => drawProfile()).observe(els.prof);
  document.addEventListener("keydown", onKey);
  registerUnsaved(() => (dirty() ? t("stage.unsavedItem", { code: S.code, n: S.n, name: S.name }) : ""));
  S.path = (app.project && app.project.path) || null;
  app.on("project", onProject);
  app.on("open-stage", (d) => load(d.code, d.n));
  app.on("preview-ready", () => mountPreview());
  // grafika zapisana w zakładce „Grafika” – zasoby podglądu mogły się zmienić
  app.on("assets-changed", () => { if (preview) preview._stale = true; });
  get("/api/stage-meta").then((m) => { S.meta = m; renderPanes(); }).catch(showError);
  fillSceneries();
}

export function show() {
  requestAnimationFrame(() => { if (S.needFit) fitView(); drawTop(); drawProfile(); });
  if (preview && preview._stale) mountPreview(true);
}

// Zdarzenie „project” przychodzi po każdym odświeżeniu (oznaczenie kopii, paczki); inny katalog gry
// = porzucenie stanu (project.js pytał już o niezapisane zmiany), chyba że to świeża kopia robocza.
function onProject() {
  const path = (app.project && app.project.path) || null;
  if (path !== S.path) {
    S.path = path;
    if (app.keepEdits) { if (preview) preview._stale = true; }
    else resetStage();
  }
  const list = (app.project && app.project.sceneries) || [];
  if (S.code && !list.some((s) => s.code === S.code)) {
    if (dirty()) toast(t("stage.gone", { code: S.code }), "warn");
    resetStage();
  }
  fillSceneries();
  renderAll();
}

function resetStage() {
  Object.assign(S, { code: null, n: 0, stages: 0, name: "", stage: null, sgn: null, font: null, geometry: null, problems: [],
    files: {}, saved: "", sel: null, hover: null, pvSel: null });
  S.loadId++; S.seq++;
  hist.reset();
  if (preview) preview._stale = true;
}

function fillSceneries() {
  const list = (app.project && app.project.sceneries) || [];
  clear(els.scen);
  for (const s of list) els.scen.append(h("option", { value: s.code }, `${s.code} – ${s.name}`));
  if (S.code) els.scen.value = S.code;
  else if (list.length) load(list[0].code, 0, true);
}

// ====================================================================== stan i serwer
const snapshot = () => clone({ stage: S.stage, sgn: S.sgn });
const dirty = () => S.stage && JSON.stringify({ stage: S.stage, sgn: S.sgn }) !== S.saved;
const url = (suffix = "") => `/api/scenery/${encodeURIComponent(S.code)}/stage/${S.n}${suffix}`;

async function load(code, n, force = false) {
  if (!force && dirty() && !(await confirmBox(t("common.unsaved"), t("stage.discardQ"), t("common.discard"), true))) {
    els.scen.value = S.code;
    return;
  }
  const id = ++S.loadId;
  try {
    const d = await get(`/api/scenery/${encodeURIComponent(code)}/stage/${n}`);
    if (id !== S.loadId) return;              // w międzyczasie wczytano inny etap albo zmieniono projekt
    S.seq++;
    Object.assign(S, { code: d.code, n: d.index, stages: d.stages, name: d.name, stage: d.stage, sgn: d.sgn,
      font: d.font, geometry: d.geometry, problems: d.problems, files: d.files, sel: null, hover: null, pvSel: null });
    S.saved = JSON.stringify({ stage: S.stage, sgn: S.sgn });
    els.scen.value = d.code;
    hist.reset();
    if (preview && preview._key !== pvKey()) preview._stale = true;   // stary podgląd ma zasoby innego etapu
    fitView();
    renderAll();
    // „Wczytaj ponownie” bierze pliki z dysku od nowa – zasoby podglądu też
    mountPreview(force);
  } catch (e) { if (id === S.loadId) { els.scen.value = S.code || ""; } showError(e); }
}

// Zmiana lokalna (pola rekordów, kolory, ruch…) – migawka do historii, potem przeliczenie na serwerze.
function change(mutate, opts = {}) {
  if (!S.stage) return;
  hist.push(snapshot());
  mutate();
  if (opts.rerender) renderPanes();
  renderSide();
  analyzeSoon();
}

const analyzeSoon = debounce(() => analyze(), 250);

async function analyze(op = null) {
  if (!S.stage) return;
  const seq = ++S.seq;
  try {
    const d = await post(url("/analyze"), { stage: S.stage, sgn: S.sgn, op });
    if (seq !== S.seq) return;
    if (op) S.stage = d.stage;
    S.geometry = d.geometry;
    S.problems = d.problems;
    renderSide();
    drawTop();
    drawProfile();
    updatePreview();
    if (op) renderPanes(); else refreshCounts();
  } catch (e) { showError(e); }
}

async function runOp(op, newSel) {
  if (!S.stage) return;
  const before = snapshot();
  try {
    S.seq++;
    const d = await post(url("/analyze"), { stage: S.stage, sgn: S.sgn, op });
    hist.push(before);
    S.stage = d.stage; S.geometry = d.geometry; S.problems = d.problems;
    const n = S.stage.stream.length;
    S.sel = newSel ? { a: Math.max(0, Math.min(newSel.a, n - 1)), b: Math.max(0, Math.min(newSel.b, n - 1)) } : S.sel;
    if (S.sel && (S.sel.a >= n || S.sel.b >= n)) S.sel = null;
    renderAll();
    if (newSel) syncPreviewToSel();
  } catch (e) { showError(e); }
}

function restore(snap) {
  S.stage = snap.stage; S.sgn = snap.sgn;
  const n = S.stage.stream.length;
  if (S.sel && (S.sel.a >= n || S.sel.b >= n)) S.sel = null;
  renderPanes();
  renderSide();
  analyze();
}
function undo() { const s = hist.back(snapshot()); if (s) restore(s); }
function redo() { const s = hist.fwd(snapshot()); if (s) restore(s); }

async function save() {
  if (!S.stage || S.saving) return;
  if (!app.writable) { toast(t("common.saveDisabled"), "warn"); return; }
  // migawka tego, co faktycznie wysyłamy: zmiany zrobione w trakcie zapisu zostają niezapisane
  const sent = JSON.stringify({ stage: S.stage, sgn: S.sgn }), id = S.loadId;
  S.saving = true; renderSide();
  try {
    const r = await put(url(), JSON.parse(sent));
    if (id === S.loadId) {
      S.saved = sent;
      if (JSON.stringify({ stage: S.stage, sgn: S.sgn }) === sent) S.problems = r.problems;
      else analyzeSoon();
      mountPreview(true);                     // zapisane pliki – zasoby podglądu od nowa (ta sama pozycja)
    }
    toast(t("common.saved", { files: r.written.join(", ") }) + (r.backup ? "\n" + t("common.backup", { dir: r.backup.dir }) : ""));
  } catch (e) { showError(e); }
  finally { S.saving = false; renderSide(); }
}

function onKey(ev) {
  if (!root.classList.contains("active")) return;
  const tag = (ev.target.tagName || "").toLowerCase();
  const inField = tag === "input" || tag === "textarea" || tag === "select";
  if (ev.ctrlKey && ev.key.toLowerCase() === "s") { ev.preventDefault(); save(); return; }
  if (inField) return;
  if (ev.ctrlKey && ev.key.toLowerCase() === "z") { ev.preventDefault(); ev.shiftKey ? redo() : undo(); }
  else if (ev.ctrlKey && ev.key.toLowerCase() === "y") { ev.preventDefault(); redo(); }
  else if (ev.key === "Delete" && S.sel) { ev.preventDefault(); delSel(); }
  else if (ev.key === "Escape") { S.sel = null; renderSel(); }
}

// ====================================================================== panel boczny
function renderAll() {
  renderSide();
  renderPanes();
  drawTop();
  drawProfile();
  updatePreview();
}

function renderSide() {
  clear(els.stagebtns);
  for (let i = 0; i < S.stages; i++)
    els.stagebtns.append(h("button", { class: "btn small" + (i === S.n ? " on" : ""), onclick: () => load(S.code, i) }, String(i)));
  els.undo.disabled = !hist.canUndo;
  els.redo.disabled = !hist.canRedo;
  const errs = (S.problems || []).filter((p) => p.level === "error").length;
  els.save.disabled = !S.stage || errs > 0 || !app.writable || S.saving;
  els.save.title = !app.writable ? t("common.notWorkcopy") : errs ? t("stage.fixErrors") : "Ctrl+S";
  clear(els.info);
  if (S.stage) {
    const st = S.stage, m = S.geometry ? S.geometry.meta : {};
    const kv = [[t("stage.kv.file"), (S.files.dat || "") + (S.files.sgn ? " + " + S.files.sgn : "")], [t("stage.kv.archive"), st.scenery_name],
      [t("stage.kv.length"), t("stage.kv.lengthVal", { n: st.length, mi: (st.length / 420).toFixed(2) })],
      [t("stage.kv.finish"), t("stage.kv.unitVal", { n: st.finish })],
      [t("stage.kv.heading"), `${(m.net_heading_deg || 0).toFixed(0)}°`],
      [t("stage.kv.changes"), dirty() ? t("stage.kv.unsaved") : t("stage.kv.none"), "changes"]];
    for (const [k, v, id] of kv) els.info.append(h("span", null, k), h("span", { class: id === "changes" && dirty() ? "dirty-dot" : "mono" }, v));
  }
  clear(els.problems).append(problemList(S.problems));
}

// ====================================================================== widok z góry
function fitView() {
  const g = S.geometry;
  if (!g || !g.meta.bounds) { S.view = { cx: 0, cz: 0, scale: 1 }; return; }
  const b = g.meta.bounds;
  const r = els.top.getBoundingClientRect();
  S.needFit = r.width < 8;                    // wczytano w ukrytej zakładce – dopasujemy przy pokazaniu
  const minx = Math.min(b.min_x, 0), maxx = Math.max(b.max_x, 0), minz = Math.min(b.min_z, 0), maxz = Math.max(b.max_z, 0);
  const W = Math.max(200, r.width), H = Math.max(150, r.height);
  const scale = Math.min((W - 80) / Math.max(1, maxx - minx), (H - 80) / Math.max(1, maxz - minz));
  S.view = { cx: (minx + maxx) / 2, cz: (minz + maxz) / 2, scale };
}

function zoomSel() {
  if (!S.sel || !S.geometry) return;
  const u = S.geometry.units, a = Math.min(S.sel.a, S.sel.b), b = Math.max(S.sel.a, S.sel.b);
  let x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity;
  for (let i = a; i <= b; i++) { x0 = Math.min(x0, u.x[i]); x1 = Math.max(x1, u.x[i]); z0 = Math.min(z0, u.z[i]); z1 = Math.max(z1, u.z[i]); }
  const r = els.top.getBoundingClientRect();
  S.view = { cx: (x0 + x1) / 2, cz: (z0 + z1) / 2,
    scale: Math.min(40, Math.min((r.width - 120) / Math.max(30, x1 - x0), (r.height - 120) / Math.max(30, z1 - z0))) };
  drawTop();
}

const toScreen = (x, z, W, H) => [(x - S.view.cx) * S.view.scale + W / 2, -(z - S.view.cz) * S.view.scale + H / 2];

function unitStyle(i) {
  const u = S.geometry.units, f = u.flags[i];
  if (f & 0x80) return ["#aa00aa", 6];
  if (f & 0x24) return ["#ff5555", u.wide[i] ? 5 : 3];
  if (f & 0x48) return ["#aa5500", u.wide[i] ? 5 : 3];
  if (u.wide[i]) return ["#5555ff", 5];
  return ["#aaaaaa", 3];
}

// punkt odsunięty w bok od osi w jednostce u (lateral: jednostki poprzeczne, + = prawo)
function sidePt(u, lateral, minPx, W, H) {
  const g = S.geometry.units;
  u = Math.max(0, Math.min(u, g.x.length - 1));
  const [x, y] = toScreen(g.x[u], g.z[u], W, H);
  const a = g.heading_deg[u] * Math.PI / 180;
  const d = lateral === 0 ? 0 : Math.sign(lateral) * Math.max(minPx, Math.abs(lateral) / LATERAL_PER_UNIT * UNIT_FT * S.view.scale);
  return [x + Math.cos(a) * d, y + Math.sin(a) * d];
}

function drawTop() {
  if (!els.top || !els.top.isConnected) return;
  const { ctx, w: W, h: H } = fitCanvas(els.top);
  if (W < 8 || H < 8) return;                 // zakładka ukryta (display: none) – narysujemy przy show()
  ctx.clearRect(0, 0, W, H);
  const g = S.geometry;
  if (!g || !S.view || !g.units.x.length) {
    ctx.fillStyle = "#8a8aa6"; ctx.font = "12px monospace";
    ctx.fillText(S.code ? t("stage.cv.empty") : t("stage.cv.pick"), 20, 30);
    els.hud.textContent = "";
    return;
  }
  const u = g.units, n = u.x.length;
  // siatka co 1/4 mili
  const step = 1320 * S.view.scale;
  if (step > 24) {
    ctx.strokeStyle = "#141426"; ctx.lineWidth = 1; ctx.beginPath();
    const [ox, oy] = toScreen(0, 0, W, H);
    for (let x = ox % step; x < W; x += step) { ctx.moveTo(x, 0); ctx.lineTo(x, H); }
    for (let y = oy % step; y < H; y += step) { ctx.moveTo(0, y); ctx.lineTo(W, y); }
    ctx.stroke();
  }
  ctx.lineCap = "round"; ctx.lineJoin = "round";
  // strefy prawego terenu
  ctx.fillStyle = "#00aaaa";
  for (const z of g.zones) for (let i = Math.max(0, z.start_unit); i < Math.min(n, z.end_unit); i += 3) {
    const [x, y] = sidePt(i, 1100, 10, W, H); ctx.fillRect(x - 1, y - 1, 2, 2);
  }
  // bariery
  ctx.fillStyle = "#666680";
  for (let i = 0; i < n; i += 2) {
    const f = u.flags[i];
    if (f & 0x10) { const [x, y] = sidePt(i, -650, 6, W, H); ctx.fillRect(x - 1, y - 1, 2, 2); }
    if (f & 0x02) { const [x, y] = sidePt(i, 650, 6, W, H); ctx.fillRect(x - 1, y - 1, 2, 2); }
  }
  // droga – odcinki grupowane po stylu
  let prev = toScreen(0, 0, W, H), cur = null, path = null;
  const flush = () => { if (path) { ctx.strokeStyle = cur[0]; ctx.lineWidth = cur[1]; ctx.stroke(path); } };
  for (let i = 0; i < n; i++) {
    const st = unitStyle(i);
    const p = toScreen(u.x[i], u.z[i], W, H);
    if (!cur || st[0] !== cur[0] || st[1] !== cur[1]) { flush(); cur = st; path = new Path2D(); path.moveTo(prev[0], prev[1]); }
    path.lineTo(p[0], p[1]);
    prev = p;
  }
  flush();
  // zaznaczenie
  if (S.sel) {
    const a = Math.min(S.sel.a, S.sel.b), b = Math.max(S.sel.a, S.sel.b);
    ctx.strokeStyle = "#55ffff"; ctx.lineWidth = 9; ctx.globalAlpha = 0.55; ctx.beginPath();
    const p0 = a > 0 ? toScreen(u.x[a - 1], u.z[a - 1], W, H) : toScreen(0, 0, W, H);
    ctx.moveTo(p0[0], p0[1]);
    for (let i = a; i <= b; i++) { const p = toScreen(u.x[i], u.z[i], W, H); ctx.lineTo(p[0], p[1]); }
    ctx.stroke(); ctx.globalAlpha = 1;
  }
  // ruch uliczny
  for (const t of g.traffic) {
    if (t.unit >= n) continue;
    const [x, y] = sidePt(t.unit, t.lateral, 5, W, H);
    ctx.fillStyle = t.lane === "left" ? "#ff5555" : "#55ff55"; ctx.fillRect(x - 2.5, y - 2.5, 5, 5);
  }
  // obiekty
  ctx.font = "11px monospace";
  for (const o of g.objects) {
    if (o.unit >= n) continue;
    const k = o.kind;
    if (k === "gas_zone") { const [x, y] = sidePt(o.unit, 1000, 16, W, H); ctx.strokeStyle = "#55ff55"; ctx.lineWidth = 2; ctx.strokeRect(x - 6, y - 6, 12, 12); ctx.fillStyle = "#55ff55"; ctx.fillText("GAS", x + 9, y + 4); }
    else if (k === "stage_end") { const [x, y] = sidePt(o.unit, 0, 0, W, H); ctx.strokeStyle = "#55ff55"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.stroke(); }
    else if (k === "parked_cop") { const [x, y] = sidePt(Math.min(o.target_unit, n - 1), 800, 12, W, H); ctx.fillStyle = "#5555ff"; ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); }
    else if (k === "roadblock") { const [x, y] = sidePt(Math.min(o.target_unit, n - 1), 0, 0, W, H); ctx.fillStyle = "#ff5555"; ctx.beginPath(); ctx.arc(x, y, 6, 0, 7); ctx.fill(); }
    else if (k === "obstacle") { const [x, y] = sidePt(o.unit, o.lateral, 4, W, H); ctx.strokeStyle = "#ff5555"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(x - 3, y - 3); ctx.lineTo(x + 3, y + 3); ctx.moveTo(x - 3, y + 3); ctx.lineTo(x + 3, y - 3); ctx.stroke(); }
    else if (k === "road_sign") { ctx.fillStyle = "#ffff55"; for (const s of [-1, 1]) { const [x, y] = sidePt(o.unit, s * o.lateral, 7, W, H); ctx.fillRect(x - 2, y - 2, 4, 4); } }
    else if (k === "placed" || k === "scenery") {
      const [x, y] = sidePt(o.unit, o.lateral, 10, W, H);
      if (o.text) {
        ctx.fillStyle = "#ff5555"; ctx.fillRect(x - 3, y - 3, 6, 6);
        if (S.view.scale > 0.06) ctx.fillText(o.text.replace(/\n/g, " ").slice(0, 24), x + 6, y + 4);
      } else { ctx.fillStyle = "#55aa55"; ctx.beginPath(); ctx.arc(x, y, 2.5, 0, 7); ctx.fill(); }
    }
  }
  // start i meta
  const [sx, sy] = toScreen(0, 0, W, H);
  ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(sx, sy, 6, 0, 7); ctx.fill();
  ctx.font = "bold 11px monospace"; ctx.fillText(t("stage.cv.start"), sx + 9, sy + 4);
  const f = S.stage.finish;
  if (f >= 0 && f < n) {
    const [fx, fy] = toScreen(u.x[f], u.z[f], W, H), a = u.heading_deg[f] * Math.PI / 180;
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 4; ctx.beginPath();
    ctx.moveTo(fx - Math.cos(a) * 12, fy - Math.sin(a) * 12); ctx.lineTo(fx + Math.cos(a) * 12, fy + Math.sin(a) * 12); ctx.stroke();
    ctx.fillStyle = "#fff"; ctx.fillText(t("stage.cv.finish"), fx + 12, fy - 6);
  }
  // kursor
  if (S.hover !== null && S.hover < n) {
    const [x, y] = toScreen(u.x[S.hover], u.z[S.hover], W, H);
    ctx.strokeStyle = "#ffff55"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, 7, 0, 7); ctx.stroke();
  }
  // podziałka
  const mile = 5280 * S.view.scale;
  let bar = 1;
  while (mile * bar > W / 4 && bar > 1e-6) bar /= 2;
  while (mile * bar < 50 && bar < 1e6) bar *= 2;
  ctx.strokeStyle = "#d8d8e4"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(W - 20 - mile * bar, H - 18); ctx.lineTo(W - 20, H - 18); ctx.stroke();
  ctx.fillStyle = "#d8d8e4"; ctx.font = "11px monospace"; ctx.fillText(`${bar} mi`, W - 20 - mile * bar, H - 24);
  hud();
}

function unitDesc(i) {
  const u = S.geometry.units;
  const fl = FLAG_BITS.filter(([b]) => u.flags[i] & b).map(([, n]) => n);
  return t("stage.unitDesc", { i, rec: u.rec[i], wide: u.wide[i] ? t("stage.unitWide") : "", curve: u.curve[i], pitch: u.pitch[i],
    obj: u.obj[i].toString(16).padStart(2, "0"), heading: u.heading_deg[i].toFixed(1), elev: u.elevation_ft[i].toFixed(0) })
    + (fl.length ? `\n${fl.join(", ")}` : "");
}

function hud() {
  let txt = "";
  if (S.sel) {
    const a = Math.min(S.sel.a, S.sel.b), b = Math.max(S.sel.a, S.sel.b);
    txt += t("stage.hudSel", { a, b, n: b - a + 1 }) + "\n";
  }
  if (S.hover !== null && S.geometry && S.hover < S.geometry.units.x.length) txt += unitDesc(S.hover);
  else txt += t("stage.hudHelp");
  els.hud.textContent = txt;
}

function nearestUnit(mx, my, maxPx = 14) {
  const g = S.geometry;
  if (!g) return null;
  const r = els.top.getBoundingClientRect();
  const u = g.units;
  let best = null, bd = maxPx * maxPx;
  for (let i = 0; i < u.x.length; i++) {
    const [x, y] = toScreen(u.x[i], u.z[i], r.width, r.height);
    const d = (x - mx) ** 2 + (y - my) ** 2;
    if (d < bd) { bd = d; best = i; }
  }
  return best;
}

function bindTop() {
  const cv = els.top;
  let drag = null;
  cv.addEventListener("contextmenu", (ev) => ev.preventDefault());
  cv.addEventListener("wheel", (ev) => {
    if (!S.view) return;
    ev.preventDefault();
    const r = cv.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
    const k = Math.exp(-ev.deltaY * 0.0015);
    const wx = (mx - r.width / 2) / S.view.scale + S.view.cx, wz = -(my - r.height / 2) / S.view.scale + S.view.cz;
    S.view.scale = Math.max(0.005, Math.min(80, S.view.scale * k));
    S.view.cx = wx - (mx - r.width / 2) / S.view.scale;
    S.view.cz = wz + (my - r.height / 2) / S.view.scale;
    drawTop();
  }, { passive: false });
  cv.addEventListener("mousedown", (ev) => {
    if (!S.geometry) return;
    const r = cv.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
    const near = ev.button === 0 ? nearestUnit(mx, my) : null;
    if (near !== null) {
      if (ev.shiftKey && S.sel) S.sel.b = near; else S.sel = { a: near, b: near };
      drag = { mode: "sel" }; selDragging = true;
      renderSel();
    } else drag = { mode: "pan", x: ev.clientX, y: ev.clientY, cx: S.view.cx, cz: S.view.cz };
  });
  window.addEventListener("mousemove", (ev) => {
    if (!S.geometry) return;
    const r = cv.getBoundingClientRect(), mx = ev.clientX - r.left, my = ev.clientY - r.top;
    if (drag && drag.mode === "pan") {
      S.view.cx = drag.cx - (ev.clientX - drag.x) / S.view.scale;
      S.view.cz = drag.cz + (ev.clientY - drag.y) / S.view.scale;
      drawTop();
    } else if (drag && drag.mode === "sel") {
      const near = nearestUnit(mx, my, 40);
      if (near !== null && near !== S.sel.b) { S.sel.b = near; renderSel(); }
    } else if (ev.target === cv) {
      const near = nearestUnit(mx, my);
      if (near !== S.hover) { S.hover = near; drawTop(); drawProfile(); if (near !== null) { S.pvSel = null; updatePreview(near); } }
    }
  });
  window.addEventListener("mouseup", () => { if (drag && drag.mode === "sel") { selDragging = false; syncPreviewToSel(true); } drag = null; });
  cv.addEventListener("dblclick", () => { fitView(); drawTop(); });
  cv.addEventListener("mouseleave", () => { if (S.hover !== null) { S.hover = null; drawTop(); drawProfile(); } });
}

function renderSel() {
  drawTop();
  drawProfile();
  renderStreamPane();
  markSelectedRecords();
  if (!selDragging) syncPreviewToSel();
}

// ====================================================================== profil
function drawProfile() {
  if (!els.prof || !els.prof.isConnected) return;
  const { ctx, w: W, h: H } = fitCanvas(els.prof);
  if (W < 8 || H < 8) return;
  ctx.clearRect(0, 0, W, H);
  const g = S.geometry;
  if (!g || !g.units.x.length) return;
  const u = g.units, n = u.x.length, L = 34, R = 10, top = 14, bot = H - 22;
  const X = (i) => L + (i / Math.max(1, n - 1)) * (W - L - R);
  // pasy regionów
  for (let i = 0; i < n; i++) {
    const f = u.flags[i];
    const c = f & 0x80 ? "#aa00aa" : f & 0x24 ? "#ff5555" : f & 0x48 ? "#aa5500" : u.wide[i] ? "#5555ff" : null;
    if (c) { ctx.fillStyle = c; ctx.fillRect(X(i), H - 8, Math.max(1, X(i + 1) - X(i)), 6); }
  }
  // zaznaczenie
  if (S.sel) {
    const a = Math.min(S.sel.a, S.sel.b), b = Math.max(S.sel.a, S.sel.b);
    ctx.fillStyle = "rgba(85,255,255,0.16)"; ctx.fillRect(X(a), 0, Math.max(2, X(b + 1) - X(a)), H);
  }
  const mid = (top + bot) / 2;
  // krzywizna (czerwone) i nachylenie (cyjan) jako słupki
  for (let i = 0; i < n; i++) {
    if (u.curve[i]) { ctx.fillStyle = "rgba(255,85,85,0.55)"; ctx.fillRect(X(i), mid, Math.max(1, X(i + 1) - X(i)), -u.curve[i] * 0.35); }
    if (u.pitch[i]) { ctx.fillStyle = "rgba(85,255,255,0.45)"; ctx.fillRect(X(i), mid, Math.max(1, X(i + 1) - X(i)), -u.pitch[i] * 0.35); }
  }
  ctx.strokeStyle = "#2a2a44"; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(L, mid); ctx.lineTo(W - R, mid); ctx.stroke();
  // wysokość
  const el = u.elevation_ft;
  let lo = Math.min(0, ...el), hi = Math.max(0, ...el);
  const span = Math.max(50, hi - lo);
  const Y = (e) => bot - (e - lo) / span * (bot - top);
  ctx.strokeStyle = "#55ff55"; ctx.lineWidth = 1.5; ctx.beginPath();
  for (let i = 0; i < n; i++) { const x = X(i), y = Y(el[i]); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }
  ctx.stroke();
  // stacja i meta
  for (const o of g.objects) if (o.kind === "gas_zone") { ctx.fillStyle = "#55ff55"; ctx.fillRect(X(o.unit), top, 1, bot - top); }
  if (S.stage.finish < n) { ctx.fillStyle = "#fff"; ctx.fillRect(X(S.stage.finish), top - 6, 2, bot - top + 6); }
  if (S.hover !== null && S.hover < n) { ctx.fillStyle = "#ffff55"; ctx.fillRect(X(S.hover), 0, 1, H); }
  ctx.fillStyle = "#8a8aa6"; ctx.font = "10px monospace";
  ctx.fillText(`${hi.toFixed(0)} ft`, 2, top + 4); ctx.fillText(`${lo.toFixed(0)} ft`, 2, bot);
  ctx.fillText(t("stage.cv.profile"), L + 4, 10);
  ctx.fillText(`0`, L, H - 10); ctx.fillText(`${n}`, W - R - 30, H - 10);
}

function bindProfile() {
  const cv = els.prof;
  let dragging = false;
  const unitAt = (ev) => {
    const r = cv.getBoundingClientRect(), n = S.geometry ? S.geometry.units.x.length : 0;
    const t = (ev.clientX - r.left - 34) / Math.max(1, r.width - 44);
    return Math.max(0, Math.min(n - 1, Math.round(t * (n - 1))));
  };
  cv.addEventListener("mousedown", (ev) => {
    if (!S.geometry) return;
    const i = unitAt(ev);
    if (ev.shiftKey && S.sel) S.sel.b = i; else S.sel = { a: i, b: i };
    dragging = true; selDragging = true; renderSel();
  });
  cv.addEventListener("mousemove", (ev) => {
    if (!S.geometry) return;
    const i = unitAt(ev);
    if (dragging) { if (S.sel.b !== i) { S.sel.b = i; renderSel(); } }
    else if (S.hover !== i) { S.hover = i; drawProfile(); drawTop(); }
  });
  window.addEventListener("mouseup", () => { if (dragging) { selDragging = false; syncPreviewToSel(true); } dragging = false; });
  cv.addEventListener("mouseleave", () => { if (!dragging && S.hover !== null) { S.hover = null; drawProfile(); drawTop(); } });
}

// ====================================================================== podgląd 3D (agent F)
// mount(canvas, stage, assetsUrl, opts) – nowa instancja (zasoby z serwera); update(stage, unit, sgn) – dane
// bez przeładowania zasobów; unit null = pozycja bez zmian. Rozmiar obrazu ustala CSS (opts.scale: 0).
const pvKey = () => `${S.path}|${url("/preview-assets")}`;
const pvVisible = () => pvSize !== "c";

function mountPreview(force = false) {
  const P = window.TD2Preview;
  if (!P || !S.stage || !els.preview) return;
  if (!pvVisible()) { if (preview) preview._stale = true; return; }   // zamontujemy po rozwinięciu
  try {
    let unit = S.sel ? Math.min(S.sel.a, S.sel.b) : 0;
    if (!preview) {
      clear(els.preview);
      preview = h("canvas", { class: "px" });
      els.preview.append(preview);
    } else if (!force && !preview._stale && preview._key === pvKey()) { updatePreview(); return; }
    else if (preview._key === pvKey() && P.instance) unit = P.instance.getUnit();   // ten sam etap: zostań w miejscu
    preview._key = pvKey();
    preview._stale = false;
    P.mount(preview, S.stage, url("/preview-assets"), { scale: 0, unit, onUnit: () => { S.pvSel = null; } })
      .catch((e) => console.warn("podgląd 3D:", e));
    P.update(S.stage, unit, S.sgn);           // przed wczytaniem zasobów – zapamiętane przez podgląd
  } catch (e) { console.warn("podgląd 3D:", e); }
}

// unit podany – przejście do jednostki; bez niego – nowe dane etapu i billboardów, pozycja bez zmian
function updatePreview(unit) {
  const P = window.TD2Preview;
  if (!P || !preview || !S.stage || !pvVisible() || preview._stale) return;
  try { P.update(S.stage, unit ?? null, S.sgn); } catch (e) { console.warn("podgląd 3D:", e); }
}

// Podgląd idzie za zaznaczeniem tylko, gdy użytkownik je zmienił (force: kliknięcie w widok/profil).
function syncPreviewToSel(force = false) {
  if (!S.sel) { S.pvSel = null; return; }
  const a = Math.min(S.sel.a, S.sel.b);
  if (!force && a === S.pvSel) return;
  S.pvSel = a;
  updatePreview(a);
}

function setPreviewSize(size, persist = true) {
  pvSize = size;
  if (persist) localStorage.setItem(PV_KEY, String(size));
  els.pvbox.classList.toggle("collapsed", size === "c");
  els.pvbox.classList.toggle("s3", size === 3);
  clear(els.pvbtns);
  const btn = (label, v, tip) => h("button", { class: "btn small" + (pvSize === v ? " on" : ""), title: tip,
    onclick: () => setPreviewSize(v) }, label);
  els.pvbtns.append(pvSize === "c" ? btn(t("stage.pv.expand"), 2, t("stage.pv.expandTip")) : btn(t("stage.pv.collapse"), "c", t("stage.pv.collapseTip")),
    btn("2×", 2, t("stage.pv.sizeTip", { size: "640×400" })), btn("3×", 3, t("stage.pv.sizeTip", { size: "960×600" })));
  if (size !== "c" && S.stage) { mountPreview(); if (S.sel) syncPreviewToSel(true); }
  requestAnimationFrame(() => { drawTop(); drawProfile(); });
}

// ====================================================================== panele edycji
function renderPanes() {
  if (!S.stage) { Object.values(els.panes).forEach((p) => clear(p).append(h("p", { class: "dim" }, t("stage.pickStage")))); return; }
  renderStreamPane();
  renderRecords();
  renderRoadside();
  renderTraffic();
  renderColours();
  renderSigns();
  renderZones();
}

function recSummary(i) {
  const r = S.stage.records[i];
  const fl = FLAG_BITS.filter(([b]) => r.flags & b).map(([, n]) => n).join(",");
  return t("stage.recSummary", { i, curve: r.curve, pitch: r.pitch }) + (r.obj ? t("stage.recSummaryObj", { obj: r.obj.toString(16) }) : "")
    + (fl ? ` [${fl}]` : "");
}

function objName(code) {
  const o = S.meta && S.meta.objects[code];
  return o ? o.name : "0x" + code.toString(16);
}

function selRange() {
  if (!S.sel) return null;
  return [Math.min(S.sel.a, S.sel.b), Math.max(S.sel.a, S.sel.b)];
}

function renderStreamPane() {
  const p = els.panes.stream;
  if (!p || !S.stage) return;
  clear(p);
  const r = selRange();
  const st = S.stage;
  const info = h("div", { class: "selinfo" });
  if (r) {
    const used = {};
    for (let i = r[0]; i <= r[1]; i++) { const k = st.stream[i] & 0x7f; used[k] = (used[k] || 0) + 1; }
    const wides = st.stream.slice(r[0], r[1] + 1).filter((b) => b & 0x80).length;
    info.append(h("div", null, t("stage.selLabel"), " ", h("b", null, `${r[0]}–${r[1]}`), " " + t("stage.selSize", { n: r[1] - r[0] + 1, mi: ((r[1] - r[0] + 1) / 420).toFixed(3) })),
      h("div", { class: "dim" }, t("stage.selRecords", { list: Object.entries(used).slice(0, 12).map(([k, c]) => `${k}×${c}`).join(" ") })),
      h("div", { class: "dim" }, t("stage.selWide", { n: wides, of: r[1] - r[0] + 1 })));
  } else info.append(h("span", { class: "dim" }, t("stage.noSel")));
  p.append(info);

  const recSel = h("select", { class: "wide", onchange: () => { S.rec = +recSel.value; markSelectedRecords(); } });
  for (let i = 0; i < 128; i++) recSel.append(h("option", { value: i }, recSummary(i)));
  recSel.value = S.rec;
  const wideSel = h("select", null, h("option", { value: "keep" }, t("stage.wideKeep")),
    h("option", { value: "1" }, t("stage.wideOn")), h("option", { value: "0" }, t("stage.wideOff")));
  const wideVal = () => (wideSel.value === "keep" ? null : wideSel.value === "1");
  const cnt = h("input", { type: "number", value: 10, min: 1, max: 2000 });
  const need = (fn) => () => { if (!selRange()) { toast(t("stage.needSel"), "warn"); return; } fn(); };

  p.append(
    h("h3", null, t("stage.assignTitle")),
    h("label", { class: "f" }, h("span", null, t("stage.roadRecord")), recSel),
    h("div", { class: "row", style: { marginTop: "6px" } }, wideSel,
      h("button", { class: "btn primary", onclick: need(() => { const [a, b] = selRange(); runOp({ type: "assign", from: a, to: b, rec: S.rec, wide: wideVal() }); }) }, t("stage.assignBtn"))),
    h("div", { class: "sep" }),
    h("h3", null, t("stage.wideTitle")),
    h("div", { class: "row" },
      h("button", { class: "btn", onclick: need(() => { const [a, b] = selRange(); runOp({ type: "wide", from: a, to: b, wide: true }); }) }, t("stage.wideEnable")),
      h("button", { class: "btn", onclick: need(() => { const [a, b] = selRange(); runOp({ type: "wide", from: a, to: b, wide: false }); }) }, t("stage.wideDisable"))),
    h("div", { class: "sep" }),
    h("h3", null, t("stage.insTitle")),
    h("div", { class: "row" }, h("span", { class: "dim" }, t("stage.insCount")), cnt, h("span", { class: "dim" }, t("stage.insWithRec", { rec: S.rec }))),
    h("div", { class: "row", style: { marginTop: "6px" } },
      h("button", { class: "btn", onclick: () => { const r2 = selRange(); const at = r2 ? r2[0] : 0; const c = Math.max(1, +cnt.value || 1);
        runOp({ type: "insert", at, count: c, rec: S.rec, wide: wideVal() }, { a: at, b: at + c - 1 }); } }, t("stage.insBefore")),
      h("button", { class: "btn", onclick: () => { const r2 = selRange(); const at = r2 ? r2[1] + 1 : st.stream.length; const c = Math.max(1, +cnt.value || 1);
        runOp({ type: "insert", at, count: c, rec: S.rec, wide: wideVal() }, { a: at, b: at + c - 1 }); } }, t("stage.insAfter")),
      h("button", { class: "btn", onclick: need(() => { const [a, b] = selRange(); runOp({ type: "duplicate", from: a, to: b }, { a: b + 1, b: 2 * b - a + 1 }); }) }, t("stage.duplicate")),
      h("button", { class: "btn danger", onclick: need(delSel), title: "Delete" }, t("stage.deleteSel"))),
    h("div", { class: "sep" }),
    h("div", { class: "row" },
      h("button", { class: "btn small", onclick: () => { S.sel = { a: 0, b: st.stream.length - 1 }; renderSel(); } }, t("stage.selAll")),
      h("button", { class: "btn small", onclick: () => { S.sel = null; renderSel(); } }, t("stage.selNone")),
      h("button", { class: "btn small", onclick: () => { if (st.finish < st.stream.length) { S.sel = { a: st.finish, b: st.stream.length - 1 }; renderSel(); } } }, t("stage.selPastFinish"))),
    h("p", { class: "dim", style: { fontSize: "11px" } }, t("stage.streamNote")),
  );
  if (r && r[1] - r[0] < 400) {
    const tb = h("tbody");
    for (let i = r[0]; i <= r[1]; i++) {
      const b = st.stream[i], rec = st.records[b & 0x7f];
      tb.append(h("tr", null, h("td", null, i), h("td", null, b & 0x7f), h("td", null, b & 0x80 ? "■" : ""),
        h("td", null, rec.curve), h("td", null, rec.pitch), h("td", { title: objName(rec.obj) }, rec.obj ? "0x" + rec.obj.toString(16) : "")));
    }
    p.append(h("h4", { style: { marginTop: "10px" } }, t("stage.selUnits")),
      h("table", { class: "t" }, h("thead", null, h("tr", null, [t("stage.th.unit"), t("stage.th.rec"), t("stage.th.wide"), t("stage.th.curve"),
        t("stage.th.pitch"), t("stage.th.obj")].map((x) => h("th", null, x)))), tb));
  }
}

function delSel() {
  const r = selRange();
  if (!r) return;
  if (r[1] - r[0] + 1 >= S.stage.stream.length) { toast(t("stage.cantDeleteAll"), "warn"); return; }
  runOp({ type: "delete", from: r[0], to: r[1] }, null).then(() => { S.sel = null; renderSel(); });
}

// ---------------------------------------------------------------------- rekordy
let recRows = [];
function usage() {
  const c = new Array(128).fill(0);
  for (const b of S.stage.stream) c[b & 0x7f]++;
  return c;
}
function refreshCounts() {
  if (!recRows.length) return;
  const c = usage();
  recRows.forEach((row, i) => { row.cnt.textContent = c[i] || ""; row.tr.classList.toggle("used", c[i] > 0); });
}
function markSelectedRecords() {
  const r = selRange();
  const inSel = new Set();
  if (r) for (let i = r[0]; i <= r[1]; i++) inSel.add(S.stage.stream[i] & 0x7f);
  recRows.forEach((row, i) => row.tr.classList.toggle("sel", inSel.has(i) || i === S.rec));
}

function renderRecords() {
  const p = els.panes.records;
  clear(p);
  recRows = [];
  const objOpts = (S.meta ? S.meta.objects : []).map((o) => [o.code, `0x${o.code.toString(16).padStart(2, "0")} ${o.name}`]);
  const tb = h("tbody");
  const cnt = usage();
  for (let i = 0; i < 128; i++) {
    const r = S.stage.records[i];
    const c = h("td", { class: "dim" }, cnt[i] || "");
    const tr = h("tr", { class: cnt[i] ? "used" : "" },
      h("td", { style: { cursor: "pointer" }, title: t("stage.useInAssign"), onclick: () => { S.rec = i; markSelectedRecords(); renderStreamPane(); } }, i), c,
      FLAG_BITS.map(([bit, name]) => h("td", null, h("input", { type: "checkbox", title: name, checked: !!(r.flags & bit),
        onchange: (ev) => change(() => { r.flags = ev.target.checked ? r.flags | bit : r.flags & ~bit; }) }))),
      h("td", null, numInput(r.curve, (v) => change(() => { r.curve = Math.max(-128, Math.min(127, v)); }), { min: -128, max: 127 })),
      h("td", null, numInput(r.pitch, (v) => change(() => { r.pitch = Math.max(-128, Math.min(127, v)); }), { min: -128, max: 127 })),
      h("td", null, (() => {
        const s = h("select", { onchange: (ev) => change(() => { r.obj = +ev.target.value; }) },
          objOpts.map(([v, t]) => h("option", { value: v }, t)));
        s.value = r.obj;
        return s;
      })()));
    recRows.push({ tr, cnt: c });
    tb.append(tr);
  }
  p.append(h("p", { class: "dim", style: { fontSize: "11px", marginTop: 0 } }, t("stage.recNote")),
  h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, "#"), h("th", null, t("stage.th.uses")),
    FLAG_BITS.map(([, n]) => h("th", { class: "vert" }, n)), h("th", null, t("stage.th.curve")), h("th", null, t("stage.th.pitch")),
    h("th", null, t("stage.th.obj")))), tb));
  markSelectedRecords();
}

// ---------------------------------------------------------------------- pobocze
function renderRoadside() {
  const p = els.panes.roadside;
  clear(p);
  const st = S.stage;
  const signText = (idx) => {
    if (!S.sgn || idx < 0 || idx >= 20) return "";
    const s = S.sgn.slots[idx];
    return s ? s.text.replace(/\n/g, " ") : "";
  };
  const tb = h("tbody");
  for (let k = 0; k < 128; k++) {
    const typ = st.roadside_types[k];
    tb.append(h("tr", { class: k >= 70 ? "dim" : "" }, h("td", null, k + 1),
      h("td", null, numInput(typ, (v) => change(() => { st.roadside_types[k] = Math.max(0, Math.min(255, v)); }), { min: 0, max: 255 })),
      h("td", null, numInput(st.roadside_sides[k], (v) => change(() => { st.roadside_sides[k] = Math.max(-128, Math.min(127, v)); }), { min: -128, max: 127 })),
      h("td", { class: "dim" }, typ === 255 ? t("stage.rs.none") : typ >= 30 ? `billboard ${(typ - 30) / 5 | 0} ${signText((typ - 30) / 5 | 0)}` : `sprite ${typ / 5 | 0}`)));
  }
  const tb2 = h("tbody");
  for (let i = 0; i < 20; i++) {
    tb2.append(h("tr", null, h("td", null, `0x${(0x1c + i).toString(16)}`),
      h("td", null, numInput(st.placed_sides[i], (v) => change(() => { st.placed_sides[i] = Math.max(-128, Math.min(127, v)); }), { min: -128, max: 127 })),
      h("td", { class: "dim" }, signText(i))));
  }
  p.append(h("h3", null, t("stage.rs.placedTitle")),
    h("p", { class: "dim", style: { fontSize: "11px" } }, t("stage.rs.placedNote")),
    h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, t("stage.th.code")), h("th", null, t("stage.th.side")),
      h("th", null, "billboard"))), tb2),
    h("div", { class: "sep" }),
    h("h3", null, t("stage.rs.ringTitle")),
    h("p", { class: "dim", style: { fontSize: "11px" } }, t("stage.rs.ringNote")),
    h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, t("stage.th.unit")), h("th", null, t("stage.th.type")),
      h("th", null, t("stage.th.side")), h("th", null, t("stage.th.desc")))), tb));
}

// ---------------------------------------------------------------------- ruch uliczny
function renderTraffic() {
  const p = els.panes.traffic;
  clear(p);
  const st = S.stage;
  const lane = (key, title) => {
    const list = st[key];
    const tb = h("tbody");
    list.forEach((c, i) => {
      const typ = h("select", { onchange: (ev) => change(() => { c.type = (c.type & 0xff00) | +ev.target.value; }) },
        [1, 2, 3, 4].map((n) => h("option", { value: n }, `${n} – ${n <= 3 ? S.code.toUpperCase() + "CAR" + n : t("stage.tr.variant4")}`)));
      typ.value = c.type & 0xff;
      tb.append(h("tr", null, h("td", null, i), h("td", null, typ),
        h("td", null, numInput(c.pos, (v) => change(() => { c.pos = Math.max(0, Math.min(1000, v)); }), { min: 0, max: 1000 })),
        h("td", { class: "dim" }, Math.floor(c.pos * st.length / 1000)),
        h("td", null, h("button", { class: "btn small", onclick: () => change(() => list.splice(i, 1), { rerender: true }) }, "×"))));
    });
    return h("div", { class: "pane" }, h("div", { class: "row" }, h("h3", { class: "grow" }, `${title} (${list.length}/50)`),
      h("button", { class: "btn small", onclick: () => change(() => list.sort((a, b) => a.pos - b.pos), { rerender: true }) }, t("stage.tr.sort")),
      h("button", { class: "btn small", disabled: list.length >= 50, onclick: () => change(() => {
        const last = list.length ? list[list.length - 1].pos : 0;
        list.push({ type: 1, pos: Math.min(1000, last + 50), sub: 0, x: 0 });
      }, { rerender: true }) }, t("stage.tr.addCar"))),
    h("table", { class: "t" }, h("thead", null, h("tr", null, ["#", t("stage.th.type"), t("stage.th.posPermille"), t("stage.th.unit"), ""]
      .map((x) => h("th", null, x)))), tb));
  };
  p.append(lane("traffic_left", t("stage.tr.left")), lane("traffic_right", t("stage.tr.right")));
}

// ---------------------------------------------------------------------- kolory i styl
function renderColours() {
  const p = els.panes.colours;
  clear(p);
  const st = S.stage;
  p.append(h("h3", null, t("stage.col.title")));
  for (const name of Object.keys(COLOUR_LABELS)) {
    const c = st.colours[name];
    const aux = h("input", { class: "mono", style: { width: "64px" }, value: c.aux.toString(16).padStart(4, "0"), title: t("stage.col.auxTip"),
      onchange: (ev) => { const v = parseInt(ev.target.value, 16); if (!Number.isNaN(v)) change(() => { c.aux = v & 0xffff; }); } });
    p.append(h("div", { class: "pane" }, h("div", { class: "row" }, h("b", { class: "grow" }, COLOUR_LABELS[name]),
      h("span", { class: "mono dim" }, `ega ${c.ega.toString(16).padStart(4, "0")}`), h("span", { class: "dim" }, "aux"), aux),
      swatches(EGA, c.ega & 15, (i) => change(() => { c.ega = nibbleWord(i); }, { rerender: true }))));
  }
  p.append(h("h3", null, t("stage.style.title")));
  for (const k of Object.keys(STYLE_LABELS))
    p.append(h("div", null, h("label", { class: "inl" }, h("input", { type: "checkbox", checked: !!st.style[k],
      onchange: (ev) => change(() => { st.style[k] = ev.target.checked ? 1 : 0; }) }), STYLE_LABELS[k])));
  p.append(h("div", { class: "sep" }), h("h3", null, t("stage.rating.title")),
    h("div", { class: "row" },
      h("label", { class: "f" }, h("span", null, t("stage.rating.factor")), numInput(st.score_factor, (v) => change(() => { st.score_factor = Math.max(0, Math.min(65535, v)); }))),
      ...st.rating_speeds.map((v, i) => h("label", { class: "f" }, h("span", null, t("stage.rating.threshold", { n: i + 1 })),
        numInput(v, (x) => change(() => { st.rating_speeds[i] = Math.max(0, Math.min(65535, x)); }))))));
}

// ---------------------------------------------------------------------- znaki .SGN
function signSegments(text, adv, step, x0, y0) {
  const out = [];
  let cx = x0, cy = y0;
  const glyphs = (S.font && S.font.glyphs) || {};
  for (const ch of text) {
    const c = ch.charCodeAt(0);
    if (c < 0x0a || c >= 0x80) break;
    if (c === 0x0a) { cx = x0; cy += step; continue; }
    for (const s of glyphs[ch] || []) out.push([s[0] + cx, s[1] + cy, s[2] + cx, s[3] + cy]);
    cx += adv;
  }
  return out;
}

function drawSign(cv, s) {
  const maxW = 400;
  const k = Math.min(1, maxW / Math.max(1, s.width));
  const W = Math.max(1, Math.round(s.width * k)), H = Math.max(1, Math.round((s.height + s.post_height) * k));
  cv.width = W; cv.height = H;
  const ctx = cv.getContext("2d");
  ctx.clearRect(0, 0, W, H);
  const pw = Math.max(1, Math.round(32 * k));
  ctx.fillStyle = ega(s.post_colour);
  ctx.fillRect(0, s.height * k, pw, s.post_height * k);
  ctx.fillRect(W - pw, s.height * k, pw, s.post_height * k);
  ctx.fillStyle = ega(s.board_colour);
  ctx.fillRect(0, 0, W, s.height * k);
  ctx.strokeStyle = ega(s.text_colour);
  ctx.lineWidth = Math.max(1, k * 2);
  ctx.beginPath();
  for (const [a, b, c, d] of signSegments(s.text, s.advance, s.line_step, s.text_x, s.text_y)) {
    ctx.moveTo(a * k, b * k); ctx.lineTo(c * k, d * k);
  }
  ctx.stroke();
}

const DEFAULT_SIGN = { width: 470, height: 75, advance: 43, line_step: 55, text_colour: 0xffff, unknown_0a: 0xffff,
  board_colour: 0x2222, unknown_0e: 0xaaaa, post_colour: 0, unknown_12: 0, text_x: 20, text_y: 20, post_height: 65, text: "" };

function renderSigns() {
  const p = els.panes.signs;
  clear(p);
  if (!S.font) {
    p.append(h("p", { class: "dim" }, t("stage.sg.noFont", { font: S.code.toUpperCase() + ".FNT" })));
    return;
  }
  const chars = Object.keys(S.font.glyphs).join("");
  p.append(h("p", { class: "dim", style: { fontSize: "11px", marginTop: 0 } },
    t("stage.sg.note") + " ",
    h("span", { class: "mono", style: { color: "var(--cyan)" } }, chars)));
  if (!S.sgn) {
    p.append(h("button", { class: "btn", onclick: () => change(() => { S.sgn = { format: "td2-sgn", version: 1, slots: new Array(20).fill(null) }; }, { rerender: true }) },
      t("stage.sg.create", { file: `${S.code.toUpperCase()}${S.n}.SGN` })));
    return;
  }
  const usedBy = {};
  for (const r of S.stage.records) if (r.obj >= 0x1c && r.obj <= 0x2f) usedBy[r.obj - 0x1c] = true;
  S.sgn.slots.forEach((s, i) => {
    const card = h("div", { class: "signcard" + (s ? "" : " off") });
    const head = h("div", { class: "row" }, h("b", { class: "grow" }, `Billboard ${i}`, h("span", { class: "dim" }, "  " + t("stage.sg.code", { code: (0x1c + i).toString(16) }) + (usedBy[i] ? t("stage.sg.used") : ""))),
      h("label", { class: "inl" }, h("input", { type: "checkbox", checked: !!s, onchange: (ev) => change(() => {
        S.sgn.slots[i] = ev.target.checked ? clone(DEFAULT_SIGN) : null;
      }, { rerender: true }) }), t("stage.sg.active")));
    card.append(head);
    if (s) {
      const cv = h("canvas", { class: "signprev px" });
      const redraw = () => drawSign(cv, s);
      const ta = h("textarea", { rows: 2, class: "wide mono", value: s.text, oninput: (ev) => {
        const v = ev.target.value.toUpperCase();
        if (v !== ev.target.value) { const pos = ev.target.selectionStart; ev.target.value = v; ev.target.setSelectionRange(pos, pos); }
        s.text = v; redraw();
      }, onfocus: () => { ta._before = clone(S.sgn); }, onchange: () => {
        hist.push({ stage: clone(S.stage), sgn: ta._before || clone(S.sgn) }); renderSide(); analyzeSoon();
      } });
      const num = (key, label) => h("label", { class: "f" }, h("span", null, label),
        numInput(s[key], (v) => change(() => { s[key] = Math.max(0, Math.min(65535, v)); redraw(); })));
      const col = (key, label) => h("div", null, h("h4", null, label), swatches(EGA, s[key] & 15, (c) => change(() => { s[key] = nibbleWord(c); redraw(); }, { rerender: true })));
      card.append(ta, h("div", { class: "row", style: { margin: "6px 0" } }, cv),
        h("div", { class: "formgrid" }, num("width", t("stage.sg.width")), num("height", t("stage.sg.height")), num("post_height", t("stage.sg.posts")),
          num("advance", t("stage.sg.advance")), num("line_step", t("stage.sg.lineStep")), num("text_x", t("stage.sg.marginX")), num("text_y", t("stage.sg.marginY"))),
        h("div", { class: "row", style: { marginTop: "6px", alignItems: "flex-start" } }, col("board_colour", t("stage.sg.board")),
          col("text_colour", t("stage.sg.text")), col("post_colour", t("stage.sg.posts"))));
      redraw();
    }
    p.append(card);
  });
}

// ---------------------------------------------------------------------- strefy prawego terenu
function renderZones() {
  const p = els.panes.zones;
  clear(p);
  const st = S.stage;
  const tb = h("tbody");
  st.zones.forEach((z, i) => {
    tb.append(h("tr", null, h("td", null, i),
      h("td", null, numInput(z.start - 30, (v) => change(() => { z.start = Math.max(1, v + 30); }))),
      h("td", null, numInput(z.end - 30, (v) => change(() => { z.end = Math.max(1, v + 30); }))),
      h("td", null, numInput(z.a, (v) => change(() => { z.a = v; }))),
      h("td", null, numInput(z.b, (v) => change(() => { z.b = v; }))),
      h("td", null, h("button", { class: "btn small", onclick: () => change(() => st.zones.splice(i, 1), { rerender: true }) }, "×"))));
  });
  p.append(h("p", { class: "dim", style: { fontSize: "11px", marginTop: 0 } }, t("stage.zn.note")),
  h("div", { class: "row" }, h("button", { class: "btn small", disabled: st.zones.length >= 9, onclick: () => change(() => {
    const r = selRange();
    st.zones.push(r ? { start: r[0] + 30, end: r[1] + 30, a: 100, b: 100 } : { start: 31, end: 131, a: 100, b: 100 });
    st.zones.sort((a, b) => a.start - b.start);
  }, { rerender: true }) }, t("stage.zn.add"))),
  h("table", { class: "t" }, h("thead", null, h("tr", null, ["#", t("stage.zn.from"), t("stage.zn.to"), "a", "b", ""].map((x) => h("th", null, x)))), tb));
}

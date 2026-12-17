// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Auto”: parametry .BIN, krzywa momentu (przeciąganie), osiągi, przeciwnik O.BIN, animacja salonu .SS.
import {
  History, app, clear, clone, confirmBox, debounce, fitCanvas, get, h, numInput, post, problemList, put, registerUnsaved,
  showError, t, toast,
} from "./ui.js";

const C = { code: null, name: "", spec: null, opp: null, ss: null, problems: [], perf: {}, saved: "", st: null, stSprites: null, seq: 0,
  path: null, loadId: 0, saving: false };
const hist = new History(150);
let root, els = {}, anim = null, lastSS = "";

const MAIN_FIELDS = [["num_gears", t("car.f.gears"), 1, 6], ["rpm_max", t("car.f.rpmMax"), 0, 65535], ["rpm_redline", t("car.f.redline"), 0, 65535],
  ["rpm_upshift", t("car.f.upshift"), 0, 65535], ["rpm_downshift", t("car.f.downshift"), 0, 65535],
  ["engine_strength", t("car.f.engine"), 0, 255], ["grip", t("car.f.grip"), 0, 4294967295]];
const FORM_KEYS = new Set(["num_gears", "rpm_max", "rpm_redline", "rpm_upshift", "rpm_downshift", "engine_strength", "grip",
  "gear_ratios", "torque", "hud_digit_y", "tail", "unknown_171"]);
const GEAR_COLORS = ["#ff5555", "#ffff55", "#55ff55", "#55ffff", "#5555ff", "#ff55ff"];

export function mount(el) {
  root = el;
  els.list = h("div", { class: "carlist" });
  els.problems = h("div");
  els.undo = h("button", { class: "btn", onclick: undo }, t("common.undo"));
  els.redo = h("button", { class: "btn", onclick: redo }, t("common.redo"));
  els.save = h("button", { class: "btn primary", onclick: save }, t("car.save"));
  els.title = h("h2", null, t("car.car"));
  const side = h("aside", { class: "side" }, h("h2", null, t("car.cars")), els.list, h("div", { class: "sep" }),
    h("div", { class: "row tight" }, els.undo, els.redo), h("div", { class: "row tight", style: { marginTop: "6px" } }, els.save,
      h("button", { class: "btn", onclick: () => C.code && load(C.code, true) }, t("common.reload"))),
    h("div", { class: "sep" }), h("h3", null, t("common.validation")), els.problems);
  els.torque = h("canvas");
  els.accel = h("canvas");
  els.gears = h("div");
  els.ss = h("div");
  const center = h("div", { class: "scroll", style: { padding: "12px" } }, els.title,
    h("div", { class: "pane" }, h("div", { class: "row" }, h("h3", { class: "grow" }, t("car.torque")),
      h("span", { class: "dim", style: { fontSize: "11px" } }, t("car.torqueHint"))),
      h("div", { class: "chartwrap tall" }, els.torque)),
    h("div", { class: "grid2" },
      h("div", { class: "pane" }, h("h3", null, t("car.accel")), h("div", { class: "chartwrap" }, els.accel)),
      h("div", { class: "pane" }, h("h3", null, t("car.gearsSpeeds")), els.gears)),
    h("div", { class: "pane" }, h("h3", null, t("car.showroomAnim")), els.ss));
  els.form = h("div");
  const right = h("aside", { class: "side right" }, els.form);
  root.append(h("div", { class: "cols" }, side, center, right));
  bindTorque();
  new ResizeObserver(() => drawCharts()).observe(els.torque);
  C.path = (app.project && app.project.path) || null;
  app.on("project", onProject);
  app.on("open-car", (code) => load(code));
  registerUnsaved(() => (dirty() ? t("car.unsavedItem", { code: C.code, name: C.name }) : ""));
  document.addEventListener("keydown", (ev) => {
    if (!root.classList.contains("active")) return;
    const tag = (ev.target.tagName || "").toLowerCase();
    if (ev.ctrlKey && ev.key.toLowerCase() === "s") { ev.preventDefault(); save(); return; }
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (ev.ctrlKey && ev.key.toLowerCase() === "z") { ev.preventDefault(); undo(); }
    if (ev.ctrlKey && ev.key.toLowerCase() === "y") { ev.preventDefault(); redo(); }
  });
  fillList();
}

export function show() { requestAnimationFrame(drawCharts); }

// Zdarzenie „project” przychodzi po każdym odświeżeniu (oznaczenie kopii, paczki); inny katalog gry
// = porzucenie stanu (project.js pytał już o niezapisane zmiany), chyba że to świeża kopia robocza.
function onProject() {
  const path = (app.project && app.project.path) || null;
  if (path !== C.path) {
    C.path = path;
    if (!app.keepEdits) resetCar();
  }
  const cars = (app.project && app.project.cars) || [];
  if (C.code && !cars.some((c) => c.code === C.code)) {
    if (dirty()) toast(t("car.gone", { code: C.code }), "warn");
    resetCar();
  }
  fillList();
  renderAll();
}

function resetCar() {
  Object.assign(C, { code: null, name: "", spec: null, opp: null, ss: null, problems: [], perf: {}, saved: "", st: null, stSprites: null });
  C.loadId++; C.seq++;
  hist.reset();
}

function fillList() {
  clear(els.list);
  const cars = (app.project && app.project.cars) || [];
  for (const c of cars) els.list.append(h("button", { class: "btn" + (c.code === C.code ? " on" : ""), onclick: () => load(c.code) },
    h("span", { class: "code" }, c.code), c.name));
  if (!C.code && cars.length) load(cars[0].code, true);
}

const snapshot = () => clone({ spec: C.spec, opp: C.opp, ss: C.ss });
const dirty = () => C.spec && JSON.stringify(snapshot()) !== C.saved;

async function load(code, force = false) {
  if (!force && dirty() && !(await confirmBox(t("common.unsaved"), t("car.discardQ"), t("common.discard"), true))) return;
  const id = ++C.loadId;
  try {
    const d = await get("/api/car/" + encodeURIComponent(code));
    if (id !== C.loadId) return;              // w międzyczasie wczytano coś innego albo zmieniono projekt
    C.seq++;
    Object.assign(C, { code: d.code, name: d.name, spec: d.spec, opp: d.opp, ss: d.ss, problems: d.problems, perf: d.perf,
      st: d.st_archive, stSprites: null });
    C.saved = JSON.stringify(snapshot());
    hist.reset();
    fillList();
    renderAll();
    loadShowroomSprites();
  } catch (e) { showError(e); }
}

function change(mutate, rerender = false) {
  if (!C.spec) return;
  hist.push(snapshot());
  mutate();
  if (rerender) renderForm();
  renderSide();
  drawCharts();
  analyzeSoon();
}
const analyzeSoon = debounce(analyze, 200);

async function analyze() {
  if (!C.spec) return;
  const seq = ++C.seq;
  try {
    const d = await post(`/api/car/${encodeURIComponent(C.code)}/analyze`, { spec: C.spec, opp: C.opp, ss: C.ss });
    if (seq !== C.seq) return;
    C.problems = d.problems; C.perf = d.perf;
    renderSide(); renderGears(); drawCharts();
    if (JSON.stringify(C.ss) !== lastSS) renderShowroom();
  } catch (e) { showError(e); }
}

function restore(s) { Object.assign(C, s); renderAll(); analyze(); }
function undo() { const s = hist.back(snapshot()); if (s) restore(s); }
function redo() { const s = hist.fwd(snapshot()); if (s) restore(s); }

async function save() {
  if (!C.spec || C.saving) return;
  if (!app.writable) { toast(t("common.saveDisabled"), "warn"); return; }
  // migawka tego, co faktycznie wysyłamy: zmiany zrobione w trakcie zapisu zostają niezapisane
  const sent = JSON.stringify(snapshot()), id = C.loadId;
  C.saving = true; renderSide();
  try {
    const r = await put("/api/car/" + encodeURIComponent(C.code), JSON.parse(sent));
    if (id === C.loadId) C.saved = sent;
    toast(r.written.length ? t("common.saved", { files: r.written.join(", ") }) + (r.backup ? "\n" + t("common.backup", { dir: r.backup.dir }) : "")
      : t("car.noChanges"));
  } catch (e) { showError(e); }
  finally { C.saving = false; renderSide(); }
}

function renderAll() { renderSide(); renderForm(); renderGears(); renderShowroom(); drawCharts(); }

function renderSide() {
  els.title.textContent = C.code ? `${C.code} – ${C.name}${dirty() ? "  •" : ""}` : t("car.car");
  els.undo.disabled = !hist.canUndo; els.redo.disabled = !hist.canRedo;
  const errs = C.problems.filter((p) => p.level === "error").length;
  els.save.disabled = !C.spec || errs > 0 || !app.writable || C.saving;
  clear(els.problems).append(problemList(C.problems));
}

// ---------------------------------------------------------------------- formularz
function renderForm() {
  const f = clear(els.form);
  if (!C.spec) { f.append(h("p", { class: "dim" }, t("car.pick"))); return; }
  const sp = C.spec;
  f.append(h("h2", null, t("car.engineTitle")),
    h("div", { class: "formgrid" }, MAIN_FIELDS.map(([k, label, lo, hi]) => h("label", { class: "f" }, h("span", null, label),
      numInput(sp[k], (v) => change(() => { sp[k] = Math.max(lo, Math.min(hi, v)); }, k === "num_gears"), { min: lo, max: hi })))),
    h("h4", { style: { marginTop: "10px" } }, t("car.ratios")),
    h("div", { class: "formgrid" }, sp.gear_ratios.map((r, i) => i === 0 ? null : h("label", { class: "f" },
      h("span", { style: { color: i <= sp.num_gears ? GEAR_COLORS[i - 1] : "var(--dim)" } }, t("car.gearN", { n: i })),
      numInput(r, (v) => change(() => { sp.gear_ratios[i] = Math.max(0, Math.min(65535, v)); }), { min: 0, max: 65535 })))),
    h("p", { class: "dim", style: { fontSize: "11px" } }, t("car.gripNote")));

  // przeciwnik
  const ob = h("tbody");
  C.opp.accel.forEach((v, i) => ob.append(h("tr", null, h("td", null, `${i * 8}–${i * 8 + 7} mph`),
    h("td", null, numInput(v, (x) => change(() => { C.opp.accel[i] = Math.max(0, Math.min(65535, x)); }), { min: 0, max: 65535 })),
    h("td", null, h("div", { style: { height: "6px", width: Math.min(140, v / 120) + "px", background: "var(--red)" } })))));
  f.append(h("div", { class: "sep" }), h("h2", null, t("car.oppTitle")),
    h("p", { class: "dim", style: { fontSize: "11px", marginTop: 0 } }, t("car.oppNote")),
    h("table", { class: "t" }, h("thead", null, h("tr", null, h("th", null, t("car.band")), h("th", null, t("car.value")), h("th", null, ""))), ob));

  // salon
  const ss = C.ss;
  const frames = h("input", { class: "wide mono", value: ss.frames.join(" "), onchange: (ev) => change(() => {
    ss.frames = ev.target.value.trim().split(/\s+/).filter(Boolean);
  }, false) });
  f.append(h("div", { class: "sep" }), h("h2", null, t("car.ssTitle")),
    h("div", { class: "formgrid" },
      h("label", { class: "f" }, h("span", null, t("car.ssTotal")), numInput(ss.total_frames, (v) => change(() => { ss.total_frames = Math.max(0, v); }))),
      h("label", { class: "f" }, h("span", null, t("car.ssStanding")), numInput(ss.standing_frames, (v) => change(() => { ss.standing_frames = Math.max(0, v); }))),
      h("label", { class: "f" }, h("span", null, t("car.ssTicks")), numInput(ss.ticks_per_frame, (v) => change(() => { ss.ticks_per_frame = Math.max(1, v); })))),
    h("label", { class: "f", style: { marginTop: "6px" } }, h("span", null, t("car.ssFrames", { st: C.st || "<C>ST.PES" })), frames));

  // pozostałe pola
  const rest = {};
  for (const [k, v] of Object.entries(sp)) if (!FORM_KEYS.has(k)) rest[k] = v;
  const ta = h("textarea", { class: "wide mono", rows: 12, value: JSON.stringify(rest, null, 0).replace(/\],"/g, "],\n\"").replace(/,"(?=[a-z])/g, ",\n\"") });
  f.append(h("div", { class: "sep" }), h("details", null, h("summary", { class: "dim", style: { cursor: "pointer" } }, t("car.restJson")),
    ta, h("button", { class: "btn small", onclick: () => {
      try {
        const obj = JSON.parse(ta.value);
        change(() => { for (const [k, v] of Object.entries(obj)) if (k in sp && !FORM_KEYS.has(k)) sp[k] = v; });
        toast(t("car.jsonApplied"));
      } catch (e) { toast(t("car.jsonBad", { msg: e.message }), "err"); }
    } }, t("car.jsonApply"))));
}

function renderGears() {
  const g = clear(els.gears);
  const perf = C.perf || {};
  if (!perf.gears) { g.append(h("p", { class: "dim" }, t("car.noPerf"))); return; }
  g.append(h("div", { class: "kv", style: { marginBottom: "8px" } }, h("span", null, t("car.topSpeed")),
    h("b", { class: "mono", style: { color: "var(--cyan)", fontSize: "16px" } }, `${perf.top_speed} mph`)));
  const tb = h("tbody");
  for (const r of perf.gears) tb.append(h("tr", null, h("td", { style: { color: GEAR_COLORS[r.gear - 1] } }, r.gear), h("td", null, r.ratio),
    h("td", null, r.mph_at_redline), h("td", null, r.mph_at_rpm_max), h("td", null, r.mph_drag_limit ?? "–")));
  g.append(h("table", { class: "t" }, h("thead", null, h("tr", null, [t("car.th.gear"), t("car.th.ratio"), t("car.th.mphRed"), t("car.th.mphMax"), t("car.th.drag")].map((x) => h("th", null, x)))), tb));
}

// ---------------------------------------------------------------------- wykresy
function drawCharts() { drawTorque(); drawAccel(); }

const TQ = { L: 40, R: 14, T: 14, B: 26 };
function drawTorque() {
  if (!els.torque.isConnected) return;
  const { ctx, w: W, h: H } = fitCanvas(els.torque);
  ctx.clearRect(0, 0, W, H);
  if (!C.spec) return;
  const tq = C.spec.torque, n = tq.length;
  const X = (i) => TQ.L + i / (n - 1) * (W - TQ.L - TQ.R), Y = (v) => H - TQ.B - v / 255 * (H - TQ.T - TQ.B);
  ctx.strokeStyle = "#1a1a2c"; ctx.fillStyle = "#8a8aa6"; ctx.font = "10px monospace"; ctx.lineWidth = 1;
  for (let v = 0; v <= 255; v += 50) { ctx.beginPath(); ctx.moveTo(TQ.L, Y(v)); ctx.lineTo(W - TQ.R, Y(v)); ctx.stroke(); ctx.fillText(v, 6, Y(v) + 3); }
  for (let r = 0; r <= 10240; r += 1024) { const x = X(r / 128); ctx.beginPath(); ctx.moveTo(x, TQ.T); ctx.lineTo(x, H - TQ.B); ctx.stroke(); ctx.fillText(r, x - 10, H - 10); }
  const sp = C.spec;
  for (const [k, c, label] of [["rpm_downshift", "#5555ff", t("car.cv.down")], ["rpm_upshift", "#55ff55", t("car.cv.up")],
    ["rpm_redline", "#ff5555", t("car.cv.red")], ["rpm_max", "#aa0000", t("car.cv.max")]]) {
    const x = X(Math.min(80, sp[k] / 128));
    ctx.strokeStyle = c; ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.moveTo(x, TQ.T); ctx.lineTo(x, H - TQ.B); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = c; ctx.fillText(label, x + 3, TQ.T + 10);
  }
  ctx.fillStyle = "rgba(85,255,255,0.12)"; ctx.beginPath(); ctx.moveTo(X(0), Y(0));
  tq.forEach((v, i) => ctx.lineTo(X(i), Y(v))); ctx.lineTo(X(n - 1), Y(0)); ctx.fill();
  ctx.strokeStyle = "#55ffff"; ctx.lineWidth = 2; ctx.beginPath();
  tq.forEach((v, i) => (i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)))); ctx.stroke();
  tq.forEach((v, i) => { ctx.fillStyle = i === 80 ? "#ffff55" : "#fff"; ctx.fillRect(X(i) - 2, Y(v) - 2, 4, 4); });
  ctx.fillStyle = "#8a8aa6"; ctx.fillText(t("car.cv.torque"), TQ.L + 4, TQ.T + 10 + 12);
}

function bindTorque() {
  const cv = els.torque;
  let drag = null;
  const pick = (ev) => {
    const r = cv.getBoundingClientRect();
    const i = Math.round((ev.clientX - r.left - TQ.L) / (r.width - TQ.L - TQ.R) * 80);
    const v = Math.round((r.height - TQ.B - (ev.clientY - r.top)) / (r.height - TQ.T - TQ.B) * 255);
    return [Math.max(0, Math.min(80, i)), Math.max(0, Math.min(255, v))];
  };
  cv.addEventListener("mousedown", (ev) => {
    if (!C.spec) return;
    hist.push(snapshot());
    const [i, v] = pick(ev);
    C.spec.torque[i] = v; drag = i; drawTorque();
  });
  window.addEventListener("mousemove", (ev) => {
    if (drag === null) return;
    const [i, v] = pick(ev);
    const a = Math.min(i, drag), b = Math.max(i, drag);
    const v0 = C.spec.torque[drag];
    for (let k = a; k <= b; k++) C.spec.torque[k] = b === a ? v : Math.round(k === i ? v : v0 + (v - v0) * (k - drag) / (i - drag));
    drag = i; drawTorque();
  });
  window.addEventListener("mouseup", () => { if (drag !== null) { drag = null; renderSide(); analyzeSoon(); } });
}

function drawAccel() {
  if (!els.accel.isConnected) return;
  const { ctx, w: W, h: H } = fitCanvas(els.accel);
  ctx.clearRect(0, 0, W, H);
  const p = C.perf || {};
  if (!p.accel) return;
  const L = 34, B = 20, T = 10, R = 8;
  let mx = 1;
  for (const g of p.accel) for (const v of g.accel) if (v !== null) mx = Math.max(mx, v);
  const X = (mph) => L + mph / 252 * (W - L - R), Y = (v) => H - B - Math.max(0, v) / mx * (H - T - B);
  ctx.strokeStyle = "#1a1a2c"; ctx.fillStyle = "#8a8aa6"; ctx.font = "10px monospace";
  for (let m = 0; m <= 250; m += 50) { ctx.beginPath(); ctx.moveTo(X(m), T); ctx.lineTo(X(m), H - B); ctx.stroke(); ctx.fillText(m + " mph", X(m) - 8, H - 6); }
  ctx.fillText(mx.toFixed(1), 2, T + 8);
  for (const g of p.accel) {
    ctx.strokeStyle = GEAR_COLORS[g.gear - 1]; ctx.lineWidth = 1.5; ctx.beginPath();
    let started = false;
    g.accel.forEach((v, k) => { if (v === null || (v <= 0 && !started)) return; const x = X(p.accel_mph[k]), y = Y(v); started ? ctx.lineTo(x, y) : ctx.moveTo(x, y); started = true; });
    ctx.stroke();
  }
}

// ---------------------------------------------------------------------- animacja salonu
async function loadShowroomSprites() {
  if (!C.st) return;
  const id = C.loadId;
  try {
    const d = await get("/api/archive/" + encodeURIComponent(C.st));
    if (id !== C.loadId) return;
    C.stSprites = d.sprites;
    renderShowroom();
  } catch (e) { console.warn(e); }
}

function renderShowroom() {
  if (anim) { clearInterval(anim); anim = null; }
  const box = clear(els.ss);
  if (!C.ss) return;
  lastSS = JSON.stringify(C.ss);
  const cv = h("canvas", { class: "ssstage px", width: 320, height: 200, style: { width: "640px", height: "400px" } });
  const label = h("div", { class: "mono dim", style: { textAlign: "center", marginTop: "4px" } });
  box.append(cv, label);
  if (!C.stSprites) { label.textContent = t("car.ssLoading"); return; }
  const byName = {};
  for (const s of C.stSprites) byName[s.name.trim()] = s;
  const img = (s) => { const i = new Image(); i.src = `/api/archive/${encodeURIComponent(C.st)}/sprite/${s.index}.png?transparent=1`; return i; };
  const base = byName.carS ? { s: byName.carS, im: img(byName.carS) } : null;
  const frames = C.ss.frames.map((n) => (byName[n] ? { s: byName[n], im: img(byName[n]) } : null));
  const ctx = cv.getContext("2d");
  let k = 0;
  const draw = () => {
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, 320, 200);
    if (base && base.im.complete) ctx.drawImage(base.im, base.s.x, base.s.y);
    const total = Math.max(1, Math.min(C.ss.total_frames, frames.length));
    const f = frames[k % total];
    if (f && f.im.complete) ctx.drawImage(f.im, f.s.x, f.s.y);
    const name = C.ss.frames[k % total] || "";
    label.textContent = t("car.ssFrame", { n: k % total + 1, total, name }) + (f ? "" : t("car.ssMissing"))
      + " · " + (k % total < C.ss.standing_frames ? t("car.ssStand") : t("car.ssLeave"));
    k++;
  };
  draw();
  anim = setInterval(() => { if (root.classList.contains("active")) draw(); }, Math.max(30, C.ss.ticks_per_frame * 10));
}

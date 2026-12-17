// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Wspólne narzędzia UI: zapytania do API, elementy DOM, komunikaty, okna, palety, historia zmian.
import { t } from "./i18n.js";

export { t };

export const EGA = [[0, 0, 0], [0, 0, 170], [0, 170, 0], [0, 170, 170], [170, 0, 0], [170, 0, 170], [170, 85, 0],
  [170, 170, 170], [85, 85, 85], [85, 85, 255], [85, 255, 85], [85, 255, 255], [255, 85, 85], [255, 85, 255],
  [255, 255, 85], [255, 255, 255]];
export const EGA_NAMES = [t("ega.black"), t("ega.blue"), t("ega.green"), t("ega.cyan"), t("ega.red"), t("ega.magenta"),
  t("ega.brown"), t("ega.lightGray"), t("ega.darkGray"), t("ega.lightBlue"), t("ega.lightGreen"), t("ega.lightCyan"),
  t("ega.lightRed"), t("ega.lightMagenta"), t("ega.yellow"), t("ega.white")];
export const rgb = (c) => `rgb(${c[0]},${c[1]},${c[2]})`;
export const ega = (i) => rgb(EGA[i & 15]);

// ------------------------------------------------------------------ API
export class ApiError extends Error {
  constructor(status, detail) {
    const msg = typeof detail === "string" ? detail : (detail && detail.message) || JSON.stringify(detail);
    super(msg);
    this.status = status;
    this.detail = detail;
  }
}

export async function api(method, url, body, opts = {}) {
  const init = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const r = await fetch(url, init);
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : (opts.blob ? await r.blob() : await r.text());
  if (!r.ok) throw new ApiError(r.status, data && data.detail !== undefined ? data.detail : data);
  return data;
}
export const get = (u) => api("GET", u);
export const post = (u, b) => api("POST", u, b ?? {});
export const put = (u, b) => api("PUT", u, b);

// ------------------------------------------------------------------ DOM
export function h(tag, attrs, ...children) {
  const e = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "style" && typeof v === "object") Object.assign(e.style, v);
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "value") e.value = v;
      else if (k === "checked") e.checked = !!v;
      else e.setAttribute(k, v === true ? "" : v);
    }
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); return e; }

export function numInput(value, onchange, attrs = {}) {
  return h("input", Object.assign({ type: "number", value, onchange: (ev) => {
    const v = parseInt(ev.target.value, 10);
    if (Number.isNaN(v)) { ev.target.value = value; return; }
    onchange(v, ev);
  } }, attrs));
}

// ------------------------------------------------------------------ komunikaty
export function toast(msg, kind = "") {
  const t = h("div", { class: "toast " + kind }, msg);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), kind === "err" ? 9000 : 4500);
}
export function showError(e) {
  console.warn(e);
  let msg = e instanceof ApiError ? e.message : String(e && e.message || e);
  if (e && e.detail && e.detail.problems) {
    const errs = e.detail.problems.filter((p) => p.level === "error").map((p) => "• " + p.text);
    if (errs.length) msg += "\n" + errs.slice(0, 8).join("\n");
  }
  toast(msg, "err");
}

export function modal(title, body, buttons = [{ label: t("common.close"), value: null }]) {
  return new Promise((resolve) => {
    const root = document.getElementById("modal-root");
    const close = (v) => { back.remove(); document.removeEventListener("keydown", onkey); resolve(v); };
    const onkey = (ev) => { if (ev.key === "Escape") close(null); };
    const foot = h("footer", null, buttons.map((b) => h("button", {
      class: "btn " + (b.cls || ""), onclick: async () => {
        if (b.action) { const r = await b.action(); if (r === false) return; close(r === undefined ? b.value : r); }
        else close(b.value);
      } }, b.label)));
    const back = h("div", { class: "modal-back", onmousedown: (ev) => { if (ev.target === back) close(null); } },
      h("div", { class: "modal" }, h("header", null, title), h("div", { class: "body" }, body), foot));
    root.append(back);
    document.addEventListener("keydown", onkey);
    const f = back.querySelector("input, textarea, select");
    if (f) f.focus();
  });
}
export function confirmBox(title, text, okLabel = "OK", danger = false) {
  return modal(title, h("div", { style: { maxWidth: "520px", whiteSpace: "pre-wrap" } }, text), [
    { label: t("common.cancel"), value: false }, { label: okLabel, value: true, cls: danger ? "danger" : "primary" }]);
}

// ------------------------------------------------------------------ paleta EGA (wybór koloru)
// Kolory etapu i billboardów to słowa 16-bitowe z powtórzonym półbajtem (0x6666 = kolor 6).
export const nibbleWord = (i) => (i & 15) * 0x1111;
export function swatches(colors, selected, onpick, cls = "") {
  const box = h("div", { class: "swatches " + cls });
  colors.forEach((c, i) => box.append(h("button", {
    class: "sw" + (i === selected ? " sel" : ""), style: { background: rgb(c) }, title: `${i}: ${EGA_NAMES[i] || ""}`,
    onclick: (ev) => { ev.preventDefault(); onpick(i, ev); },
    oncontextmenu: (ev) => { ev.preventDefault(); onpick(i, ev, true); } })));
  return box;
}

// ------------------------------------------------------------------ historia (cofnij / ponów)
export class History {
  constructor(limit = 200) { this.undo = []; this.redo = []; this.limit = limit; }
  push(snap) { this.undo.push(snap); if (this.undo.length > this.limit) this.undo.shift(); this.redo = []; }
  back(current) { if (!this.undo.length) return null; this.redo.push(current); return this.undo.pop(); }
  fwd(current) { if (!this.redo.length) return null; this.undo.push(current); return this.redo.pop(); }
  reset() { this.undo = []; this.redo = []; }
  get canUndo() { return this.undo.length > 0; }
  get canRedo() { return this.redo.length > 0; }
}
export const clone = (o) => (o === null || o === undefined ? o : JSON.parse(JSON.stringify(o)));

export function debounce(fn, ms) {
  let t = null;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export function problemList(probs) {
  const ul = h("ul", { class: "problems" });
  if (!probs || !probs.length) ul.append(h("li", { class: "ok" }, t("ui.noProblems")));
  else for (const p of [...probs].sort((a, b) => (a.level === "error" ? 0 : 1) - (b.level === "error" ? 0 : 1)))
    ul.append(h("li", { class: p.level }, h("b", null, p.level === "error" ? t("ui.error") : t("ui.warning")), p.text));
  return ul;
}

// Wspólny stan aplikacji (projekt, konfiguracja) i prosta szyna zdarzeń między zakładkami.
export const app = {
  project: null, config: {}, writable: false,
  // true na czas zdarzenia „project” po utworzeniu kopii roboczej: pliki są identyczne, więc zakładki
  // zachowują niezapisane zmiany i zapiszą je już do kopii
  keepEdits: false,
  _h: {},
  on(ev, fn) { (this._h[ev] ||= []).push(fn); },
  emit(ev, data) { (this._h[ev] || []).forEach((f) => f(data)); },
};

// Niezapisane zmiany w zakładkach: każda rejestruje funkcję zwracającą opis zmian (albo ""/null).
// Wspólne pytanie przy zmianie katalogu gry i jedno ostrzeżenie przy zamykaniu strony.
const unsavedChecks = [];
export function registerUnsaved(fn) {
  if (!unsavedChecks.length)
    window.addEventListener("beforeunload", (ev) => { if (!app.leaving && unsavedList().length) { ev.preventDefault(); ev.returnValue = ""; } });
  unsavedChecks.push(fn);
}
export function unsavedList() {
  return unsavedChecks.map((f) => { try { return f(); } catch (e) { console.warn(e); return ""; } }).filter(Boolean);
}
export async function confirmDiscardAll(reason) {
  const list = unsavedList();
  if (!list.length) return true;
  return confirmBox(t("common.unsaved"), t("ui.discardAllText", { reason, list: list.map((s) => "• " + s).join("\n") }),
    t("ui.discardAllOk"), true);
}

// Płótno w rozdzielczości urządzenia; zwraca kontekst przeskalowany do pikseli CSS.
export function fitCanvas(cv) {
  const r = cv.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(r.width * dpr)), hh = Math.max(1, Math.round(r.height * dpr));
  if (cv.width !== w || cv.height !== hh) { cv.width = w; cv.height = hh; }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w: r.width, h: r.height };
}

// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Start aplikacji: zakładki, pasek projektu, konfiguracja serwera (moduły opcjonalne).
import { LANG, applyStatic, rememberLang, t } from "./i18n.js";
import { $, $$, app, confirmDiscardAll, get, showError } from "./ui.js";
import * as project from "./project.js";
import * as stage from "./stage.js";
import * as car from "./car.js";
import * as gfx from "./gfx.js";
import * as packs from "./packs.js";
import * as sound from "./sound.js";

// Ochrona CSRF: serwer odrzuca żądania zmieniające stan (metoda ≠ GET/HEAD) bez nagłówka
// X-TD2Edit: 1. Dodajemy go tu, w jednym miejscu, do każdego fetch na ten sam origin – razem z językiem
// komunikatów serwera (X-TD2Edit-Lang, także przy GET).
// Importy wyżej wykonują się wcześniej, ale żaden moduł nie woła fetch przy wczytaniu;
// preview.js jest dołączany dopiero w start(). data:/blob:/inne originy – bez zmian.
{
  const nativeFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    try {
      const req = input instanceof Request ? input : null;
      const method = String((init && init.method) || (req && req.method) || "GET").toUpperCase();
      const url = new URL(req ? req.url : String(input), location.href);
      if (url.origin === location.origin) {
        const headers = new Headers((init && init.headers) || (req ? req.headers : undefined));
        headers.set("X-TD2Edit-Lang", LANG);
        if (method !== "GET" && method !== "HEAD") headers.set("X-TD2Edit", "1");
        init = Object.assign({}, init, { headers });
      }
    } catch (e) { /* nietypowe wejście – zostawiamy przeglądarce */ }
    return nativeFetch(input, init);
  };
}

const tabs = { project, stage, car, gfx, packs, sound };
const mounted = new Set();

export function showTab(name) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$("main > .tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + name));
  const mod = tabs[name];
  const root = document.getElementById("tab-" + name);
  if (!mounted.has(name)) { mounted.add(name); mod.mount(root); }
  if (mod.show) mod.show();
  if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
}
app.showTab = showTab;

function renderProjectBar() {
  const p = app.project;
  $("#projpath").textContent = p && p.path ? p.path : t("main.noGame");
  const b = $("#projbadge");
  if (!p || !p.path) { b.textContent = ""; b.className = "badge"; }
  else if (p.workcopy) { b.textContent = t("main.badgeCopy"); b.className = "badge ok"; }
  else { b.textContent = t("main.badgeOrig"); b.className = "badge bad"; }
  $("#origwarn").classList.toggle("hidden", !(p && p.path && !p.workcopy));
}

export async function refreshProject() {
  app.project = await get("/api/project");
  app.writable = !!(app.project.path && app.project.workcopy);
  renderProjectBar();
  app.emit("project", app.project);
}
app.refreshProject = refreshProject;

// Przełącznik PL/EN: wybór trafia do przeglądarki i do ustawień serwera (port okna zmienia się
// między uruchomieniami), potem strona wczytuje się od nowa w nowym języku – na tej samej zakładce.
async function switchLang(code) {
  if (code === LANG) return;
  if (!(await confirmDiscardAll(t("app.langSwitch")))) return;
  await rememberLang(code);
  app.leaving = true;                         // bez drugiego pytania o niezapisane zmiany przy przeładowaniu
  location.reload();
}

async function start() {
  applyStatic(document);
  $("#projpath").textContent = t("main.noGame");
  $$("#langsw button").forEach((b) => {
    b.classList.toggle("on", b.dataset.lang === LANG);
    b.addEventListener("click", () => switchLang(b.dataset.lang));
  });
  $$("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $("#ow-copy").addEventListener("click", () => { showTab("project"); project.focusCopy(); });
  try {
    app.config = await get("/api/config");
  } catch (e) { showError(e); }
  if (app.config.preview_js) {
    // podgląd 3D (agent F) – ładowany tylko, gdy plik istnieje
    const s = document.createElement("script");
    s.src = "/static/preview.js";
    s.onload = () => app.emit("preview-ready");
    s.onerror = () => console.warn("preview.js nie wczytał się");
    document.head.append(s);
  }
  try { await refreshProject(); } catch (e) { showError(e); }
  const want = (location.hash || "").slice(1);
  showTab(tabs[want] && app.project && app.project.path ? want : "project");
}

window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (tabs[t]) showTab(t); });
window.addEventListener("error", (ev) => console.error("błąd JS:", ev.message));
start();

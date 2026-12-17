// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Projekt”: wybór katalogu gry, kopia robocza, lista aut i scenerii, kopie zapasowe.
import { app, clear, confirmBox, confirmDiscardAll, get, h, modal, post, showError, t, toast, unsavedList } from "./ui.js";

let root, pathIn, copyIn;

export function mount(el) {
  root = el;
  app.on("project", render);
  render();
}

export function focusCopy() { if (copyIn) { copyIn.focus(); copyIn.select(); } }

// porównanie ścieżek „jak w Windows”: bez wielkości liter, \ = /, bez końcowego ukośnika
const samePath = (a, b) => {
  const n = (p) => String(p || "").trim().replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
  return n(a) === n(b);
};

async function openPath(path) {
  const cur = app.project && app.project.path;
  if (cur && !samePath(cur, path) && !(await confirmDiscardAll(t("project.openOther", { path })))) return;
  try {
    await post("/api/project", { path });
    await app.refreshProject();
    toast(t("project.opened"));
  } catch (e) { showError(e); }
}

async function browse() {
  // okno pywebview ma natywny wybór katalogu; w przeglądarce – prosta lista katalogów z serwera
  if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
    const p = await window.pywebview.api.pick_folder(pathIn.value || "");
    if (p) { pathIn.value = p; openPath(p); }
    return;
  }
  let cur = pathIn.value || "";
  const list = h("div", { class: "dirpick" });
  const where = h("div", { class: "mono dim", style: { margin: "0 0 6px" } });
  const load = async (p) => {
    try {
      const d = await get("/api/fs/dirs?path=" + encodeURIComponent(p));
      cur = d.path;
      where.textContent = (d.path || t("project.drives")) + (d.is_game ? t("project.isGame") : "");
      clear(list);
      if (d.parent !== null && d.path) list.append(h("div", { onclick: () => load(d.parent) }, ".."));
      for (const n of d.dirs) {
        const full = d.path ? (d.path.replace(/[\\/]$/, "") + "\\" + n) : n;
        list.append(h("div", { onclick: () => load(full) }, n));
      }
    } catch (e) { showError(e); }
  };
  await load(cur);
  const r = await modal(t("project.pickTitle"), h("div", { style: { width: "560px" } }, where, list),
    [{ label: t("common.cancel"), value: null }, { label: t("project.pickThis"), cls: "primary", action: () => cur }]);
  if (r) { pathIn.value = r; openPath(r); }
}

// Kopia ma te same pliki co oryginał, więc niezapisane zmiany zakładek przechodzą do niej (app.keepEdits).
async function createCopy() {
  try {
    await post("/api/project/workcopy", { dest: copyIn.value });
    const kept = await refreshKeepingEdits();
    toast(t("project.copyCreated") + (kept ? "\n" + t("project.copyKept") : ""));
  } catch (e) { showError(e); }
}

async function refreshKeepingEdits() {
  app.keepEdits = true;
  try { await app.refreshProject(); } finally { app.keepEdits = false; }
  return unsavedList().length > 0;
}

async function markCopy() {
  const ok = await confirmBox(t("project.markTitle"), t("project.markText", { dir: (app.project && app.project.path) || "" }),
    t("project.markOk"), true);
  if (!ok) return;
  try {
    await post("/api/project/mark-workcopy");
    await app.refreshProject();
    toast(t("project.marked"));
  } catch (e) { showError(e); }
}

function render() {
  if (!root) return;
  const p = app.project || {};
  clear(root);
  pathIn = h("input", { class: "grow mono", value: p.path || "", placeholder: t("project.pathPh"),
    onkeydown: (ev) => { if (ev.key === "Enter") openPath(pathIn.value); } });
  const page = h("div", { class: "page" },
    h("div", { class: "hero" }, h("h1", null, "Test Drive II: The Duel"),
      h("div", { class: "dim" }, t("project.heroText"))),
    h("div", { class: "pane" }, h("h2", null, t("project.gameDir")),
      h("div", { class: "row" }, pathIn, h("button", { class: "btn", onclick: browse }, t("project.browse")),
        h("button", { class: "btn primary", onclick: () => openPath(pathIn.value) }, t("project.open")))));
  if (p.error) {
    page.append(h("div", { class: "pane errpane" }, h("h3", null, t("project.readFailed")),
      h("p", { class: "mono" }, p.error),
      h("p", { class: "dim" }, t("project.readFailedHint"))));
  }
  if (p.path && !p.workcopy) {
    copyIn = h("input", { class: "grow mono", value: p.suggested_copy || "" });
    page.append(h("div", { class: "pane", style: { borderColor: "var(--red-d)" } },
      h("h3", null, t("project.looksOrig")),
      h("p", null, t("project.looksOrigText")),
      h("div", { class: "row" }, copyIn,
        h("button", { class: "btn primary", onclick: createCopy }, t("project.createCopy")),
        h("button", { class: "btn", onclick: markCopy }, t("project.markCopy")))));
  }
  if (p.path) {
    const cars = h("div", { class: "list" }, (p.cars || []).map((c) => h("div", { class: "item" },
      h("span", { class: "code" }, c.code), h("span", { class: "nm" }, c.name),
      h("button", { class: "btn small", onclick: () => { app.showTab("car"); app.emit("open-car", c.code); } }, t("common.edit")))));
    const scen = h("div", { class: "list" }, (p.sceneries || []).map((s) => h("div", { class: "item" },
      h("span", { class: "code" }, s.code), h("span", { class: "nm" }, s.name), h("span", { class: "dim" }, t("project.stagesShort", { n: s.stages })),
      h("button", { class: "btn small", onclick: () => { app.showTab("stage"); app.emit("open-stage", { code: s.code, n: 0 }); } }, t("common.edit")))));
    page.append(h("div", { class: "grid2" },
      h("div", { class: "pane" }, h("h2", null, t("project.cars", { n: (p.cars || []).length })), cars),
      h("div", { class: "pane" }, h("h2", null, t("project.sceneries", { n: (p.sceneries || []).length })), scen)));
    const bk = h("div", { class: "list" }, h("span", { class: "dim" }, "…"));
    page.append(h("div", { class: "pane" }, h("h2", null, t("project.backups")), bk));
    get("/api/project/backups").then((d) => {
      clear(bk);
      if (!d.backups.length) bk.append(h("span", { class: "dim" }, t("project.noBackups")));
      for (const b of d.backups.slice(0, 30)) bk.append(h("div", { class: "item" },
        h("span", { class: "mono", style: { width: "150px" } }, b.name), h("span", { class: "nm" }, b.label),
        h("span", { class: "dim" }, b.files.join(" "))));
    }).catch(() => {});
  }
  root.append(page);
}

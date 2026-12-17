// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Paczki”: klonowanie aut i scenerii, eksport zip, instalacja, deinstalacja, DOSBox.
import { LANG } from "./i18n.js";
import { api, app, clear, confirmBox, get, h, modal, post, showError, t, toast } from "./ui.js";

let root, body;

export function mount(el) {
  root = el;
  body = h("div", { class: "page" });
  root.append(body);
  app.on("project", render);
}
let renderSeq = 0;
export function show() { render(); }

async function after(msg) {
  toast(msg);
  await app.refreshProject();
}

async function cloneDialog(kind, src) {
  const code = h("input", { class: "mono", maxlength: 4, style: { width: "80px", textTransform: "uppercase" }, placeholder: t("packs.codePh") });
  const name = h("input", { class: "mono", maxlength: 18, style: { width: "240px" }, placeholder: t("packs.namePh") });
  const r = await modal(kind === "car" ? t("packs.cloneCar", { src }) : t("packs.cloneScenery", { src }), h("div", null,
    h("p", { class: "dim" }, kind === "car" ? t("packs.cloneCarText") : t("packs.cloneSceneryText")),
    h("div", { class: "row" }, h("label", { class: "f" }, h("span", null, t("packs.codeLabel")), code), h("label", { class: "f" }, h("span", null, t("packs.nameLabel")), name))),
  [{ label: t("common.cancel"), value: null }, { label: t("packs.clone"), cls: "primary", action: async () => {
    try {
      const d = await post("/api/packs/clone", { kind, src, code: code.value.trim().toUpperCase(), name: name.value.trim() });
      return d;
    } catch (e) { showError(e); return false; }
  } }]);
  if (r) await after(t("packs.cloned", { code: code.value.toUpperCase(), n: r.written.length })
    + (Object.keys(r.archives || {}).length ? "\n" + t("packs.clonedArchives", { list: Object.entries(r.archives).map(([a, b]) => a + "→" + b).join(", ") }) : ""));
}

async function exportDisk(kind, code) {
  try {
    const d = await post("/api/packs/export", { kind, code });
    toast(t("packs.exported", { path: d.path }));
  } catch (e) { showError(e); }
}

async function uninstall(kind, code, name) {
  const ok = await confirmBox(t("packs.uninstall"), t(kind === "car" ? "packs.uninstallCarQ" : "packs.uninstallSceneryQ", { code, name }),
    t("packs.uninstall"), true);
  if (!ok) return;
  try {
    const d = await post("/api/packs/uninstall", { kind, code, confirm: true });
    await after(t("packs.removed", { n: d.removed.length }) + (d.backup ? "\n" + t("common.backup", { dir: d.backup.dir }) : ""));
  } catch (e) { showError(e); }
}

async function installFile(file) {
  const fd = new FormData();
  fd.append("file", file, file.name);
  try {
    const info = await api("POST", "/api/packs/inspect", fd);
    const m = info.meta;
    const probs = info.problems || [];
    const ok = await modal(t("packs.installTitle"), h("div", { style: { maxWidth: "560px" } },
      h("div", { class: "kv" }, h("span", null, t("packs.kind")), h("span", null, m.kind === "car" ? t("packs.kindCar") : t("packs.kindScenery")), h("span", null, t("packs.codeKey")), h("b", null, m.code),
        h("span", null, t("packs.nameLabel")), h("span", null, m.name), h("span", null, t("packs.files")), h("span", { class: "mono" }, m.files.join(" "))),
      probs.length ? h("ul", { class: "problems", style: { marginTop: "8px" } }, probs.map((p) => h("li", { class: "error" }, h("b", null, t("ui.error")), p))) : null),
    [{ label: t("common.cancel"), value: false }, { label: t("packs.install"), value: true, cls: "primary" }]);
    if (!ok) return;
    const fd2 = new FormData();
    fd2.append("file", file, file.name);
    const d = await api("POST", "/api/packs/install", fd2);
    await after(t("packs.installed", { code: d.code, name: d.name, n: d.written.length }));
  } catch (e) { showError(e); }
}

async function installPath(p) {
  const fd = new FormData();
  fd.append("path", p);
  try {
    const d = await api("POST", "/api/packs/install", fd);
    await after(t("packs.installed", { code: d.code, name: d.name, n: d.written.length }));
  } catch (e) { showError(e); }
}

async function render() {
  if (!body) return;
  const seq = ++renderSeq;
  const p = app.project;
  if (!p || !p.path) { clear(body); body.append(h("p", { class: "dim" }, t("packs.needGame"))); return; }
  const w = app.writable;
  const noWrite = w ? null : t("common.notWorkcopy");
  let reg;
  try { reg = await get("/api/registry"); } catch (e) { showError(e); return; }
  if (seq !== renderSeq) return;
  clear(body);
  const row = (kind, e, extra) => h("div", { class: "item" }, h("span", { class: "code" }, e.code), h("span", { class: "nm" }, e.name, extra),
    e.missing && e.missing.length ? h("span", { class: "badge bad", title: e.missing.join(" ") }, t("packs.missing", { n: e.missing.length })) : null,
    h("button", { class: "btn small", disabled: !w, title: noWrite, onclick: () => cloneDialog(kind, e.code) }, t("packs.cloneBtn")),
    h("a", { class: "btn small", href: `/api/packs/export/${kind}/${encodeURIComponent(e.code)}.zip`, download: `${e.code.toUpperCase()}.zip` }, t("packs.downloadZip")),
    h("button", { class: "btn small", onclick: () => exportDisk(kind, e.code), title: t("packs.exportTip") }, t("packs.exportDisk")),
    h("button", { class: "btn small danger", disabled: !w, title: noWrite, onclick: () => uninstall(kind, e.code, e.name) }, t("packs.uninstall")));
  const fileIn = h("input", { type: "file", accept: ".zip", class: "hidden", onchange: () => { if (fileIn.files[0]) installFile(fileIn.files[0]); fileIn.value = ""; } });
  const pathIn = h("input", { class: "grow mono", placeholder: t("packs.pathPh") });
  const exe = h("select", null,
    app.project && app.project.vga ? h("option", { value: "TD2VGA" }, "TD2VGA (VGA, Sound Blaster)") : null,
    h("option", { value: "TD2EGA" }, "TD2EGA (EGA)"), h("option", { value: "TD2CGA" }, "TD2CGA (CGA)"), h("option", { value: "TD2TDY" }, "TD2TDY (Tandy)"));
  body.append(
    h("div", { class: "pane" }, h("h2", null, t("project.cars", { n: reg.cars.length })), h("div", { class: "list" }, reg.cars.map((c) => row("car", c)))),
    h("div", { class: "pane" }, h("h2", null, t("project.sceneries", { n: reg.sceneries.length })), h("div", { class: "list" },
      reg.sceneries.map((s) => row("scenery", s, h("span", { class: "dim" }, "  " + t("project.stagesShort", { n: s.stages }) + ` · ${[...new Set(s.archives)].join(" ")}`))))),
    h("div", { class: "grid2" },
      h("div", { class: "pane" }, h("h2", null, t("packs.installPack")),
        h("p", { class: "dim" }, t("packs.installNote")),
        h("div", { class: "row" }, fileIn, h("button", { class: "btn primary", disabled: !w, title: noWrite, onclick: async () => {
          if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_file) {
            const f = await window.pywebview.api.pick_file("", LANG);
            if (f) installPath(f);
          } else fileIn.click();
        } }, t("packs.pickZip"))),
        h("div", { class: "row", style: { marginTop: "6px" } }, pathIn, h("button", { class: "btn", disabled: !w, title: noWrite, onclick: () => pathIn.value && installPath(pathIn.value) }, t("packs.installPath")))),
      h("div", { class: "pane" }, h("h2", null, t("packs.runDosbox")),
        h("p", { class: "dim" }, t("packs.dosboxNote")),
        h("div", { class: "row" }, exe, h("button", { class: "btn primary", onclick: async () => {
          try { const d = await post("/api/dosbox/launch", { exe: exe.value }); toast(t("packs.dosboxStarted", { pid: d.pid })); } catch (e) { showError(e); }
        } }, "▶ " + t("packs.runDosbox"))))));
}

// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
// Zakładka „Dźwięki”: odsłuch muzyki (głośniczek PC, Tandy, OPL2 z TD2VGA), próbek TD2VGA (Sound Blaster)
// i efektów głośniczka z wyścigu. Serwer renderuje WAV (sound_api.py), tu jeden wspólny odtwarzacz.
import { app, clear, get, h, showError, t } from "./ui.js";

let root, body, player, nowLabel, lastUrl = null, seq = 0, renderSeq = 0;

export function mount(el) {
  root = el;
  body = h("div", { class: "page" });
  root.append(body);
  app.on("project", render);
}
export function show() { render(); }

async function play(url, label, btn) {
  const my = ++seq;
  nowLabel.textContent = t("snd.rendering", { what: label });
  if (btn) btn.disabled = true;
  try {
    const r = await fetch(url);
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : (j.detail && j.detail.message) || msg; } catch (e) { /* not JSON */ }
      throw new Error(msg);
    }
    const blob = await r.blob();
    if (my !== seq) return;                         // a newer click won
    if (lastUrl) URL.revokeObjectURL(lastUrl);
    lastUrl = URL.createObjectURL(blob);
    player.src = lastUrl;
    nowLabel.textContent = label;
    await player.play().catch(() => {});
  } catch (e) {
    if (my === seq) nowLabel.textContent = "";
    showError(e);
  } finally {
    if (btn) btn.disabled = false;
  }
}

const sampleLabel = (n) => t(`snd.s.${n}`);
const effectLabel = (n) => t(`snd.e.${n}`);
const songLabel = (n) => (n === 1 ? t("snd.song1") : t("snd.songEnd", { n }));

function playBtn(text, url, label, title) {
  const b = h("button", { class: "btn small", title: title || null }, "▶ " + text);
  b.addEventListener("click", () => play(url, label, b));
  return b;
}

async function render() {
  const my = ++renderSeq;
  clear(body);
  if (!app.project || !app.project.path) { body.append(h("p", { class: "dim" }, t("snd.noGame"))); return; }
  let d;
  try { d = await get("/api/sounds"); } catch (e) { showError(e); return; }
  if (my !== renderSeq) return;
  if (!player) {
    player = h("audio", { controls: true, style: { width: "100%" } });
    nowLabel = h("span", { class: "mono" });
  }
  body.append(h("div", { class: "pane" }, h("h2", null, t("snd.player")),
    h("div", { class: "row" }, h("span", { class: "dim" }, t("snd.now")), nowLabel), player));

  const m = d.music;
  body.append(h("div", { class: "pane" }, h("h2", null, t("snd.music")),
    h("p", { class: "dim" }, m.opl ? t("snd.musicNoteOpl") : t("snd.musicNote")),
    m.songs.length ? h("div", { class: "list" }, m.songs.map((n) => h("div", { class: "item" },
      h("span", { style: { minWidth: "220px" } }, songLabel(n)),
      playBtn(t("snd.speaker"), `/api/sound/music/${n}.wav?synth=speaker`, songLabel(n) + " · " + t("snd.speaker")),
      playBtn("Tandy", `/api/sound/music/${n}.wav?synth=tandy`, songLabel(n) + " · Tandy"),
      m.opl ? playBtn("OPL2", `/api/sound/music/${n}.wav?synth=opl`, songLabel(n) + " · OPL2", t("snd.oplTip")) : null)))
      : h("p", { class: "dim" }, t("snd.noSongs"))));

  body.append(h("div", { class: "pane" }, h("h2", null, t("snd.samples")),
    d.samples.length ? [h("p", { class: "dim" }, t("snd.samplesNote")),
      h("div", { class: "list" }, d.samples.map((s) => {
        const label = sampleLabel(s.name) + " · " + s.archive;
        return h("div", { class: "item" },
          h("span", { style: { minWidth: "260px" } }, sampleLabel(s.name)),
          h("span", { class: "dim", style: { minWidth: "110px" } }, s.archive),
          h("span", { class: "dim", style: { minWidth: "170px" } },
            t("snd.sampleInfo", { hz: s.rate, s: s.seconds.toFixed(2) }) + (s.loop ? " · " + t("snd.loop") : "")),
          playBtn(t("snd.play"), `/api/sound/sample/${encodeURIComponent(s.archive)}/${s.name}.wav`, label));
      }))]
      : h("p", { class: "dim" }, d.vga ? t("snd.noSamplesVga") : t("snd.noSamples"))));

  body.append(h("div", { class: "pane" }, h("h2", null, t("snd.effects")),
    d.effects.length ? [h("p", { class: "dim" }, t("snd.effectsNote")),
      h("div", { class: "list" }, d.effects.map((n) => h("div", { class: "item" },
        h("span", { style: { minWidth: "260px" } }, effectLabel(n)),
        playBtn(t("snd.play"), `/api/sound/effect/${n}.wav`, effectLabel(n) + " · " + t("snd.speaker")))))]
      : h("p", { class: "dim" }, t("snd.noExe"))));
}

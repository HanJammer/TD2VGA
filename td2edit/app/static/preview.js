// -----------------------------------------------------------------------
// Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
// -----------------------------------------------------------------------
/* TD2 Editor – podgląd etapu „zza szyby” (pseudo-3D jak w Test Drive II: The Duel, EGA 320×200).
 *
 * Moduł bez zależności. Port renderera gry z ref/test-drive-2-sdl3 (MIT): port/spec/scene_render.md
 * §4.3–4.12 i td2port/src/game/scene_project.c, scene_draw.c, scene_objects.c, scene_cockpit.c.
 * Rysuje do bufora indeksów palety (jak plany EGA): widok z przodu 320×92 (ekran y 19..110), lusterko
 * 80×17, kokpit z <auto>DASH. Symulację (pozycja, pierścień obiektów pobocza, przełączniki stylu,
 * przewijanie gór) odtwarzamy deterministycznie z danych etapu, bez fizyki jazdy.
 *
 * API (window.TD2Preview):
 *   mount(canvas, stageJson|null, assetsUrl|assetsObject, opts?) -> Promise<instancja>
 *       stageJson = Stage.to_json() (null: etap z zasobów); opts: {unit, lateral, controls: true,
 *       scale: 3, randomScenery: true, mirror: true, cockpit: true, onUnit: fn(unit)}
 *   update(stageJson|null, unitIndex?, sgnJson?) – nowe dane etapu, pozycja i (opcjonalnie) billboardy
 *       SignFile.to_json(); rysuje od razu (synchronicznie); przed wczytaniem zasobów – zapamiętuje
 *   destroy()                            – zdejmuje obsługę klawiszy i kontrolki
 *   create(...)                          – jak mount, ale bez globalnej instancji (kilka podglądów)
 * Instancja: setUnit(u), getUnit(), setLateral(x), play(mph), stop(), render() -> Uint8Array(320*200),
 *   toBlob() -> Promise<Blob PNG 320×200>, info() -> stan bieżącej klatki.
 * Klawisze (fokus na canvasie): ↑/↓ jednostka ±1, PgUp/PgDn ±20, Home/End, ←/→ pas (±20 poprzecznie),
 *   spacja – automatyczna jazda.
 */
(function () {
  'use strict';

  // napisy z edytora (window.TD2I18n z static/js/i18n.js); poza edytorem (preview_demo.html) – tekst zapasowy
  const T = (key, params, fallback) => {
    const i = window.TD2I18n;
    return i && i.has(key) ? i.t(key, params) : fallback;
  };

  // ------------------------------------------------------------------ arytmetyka 8086
  const s16 = (v) => (v << 16) >> 16;
  const u16 = (v) => v & 0xFFFF;
  const s8 = (v) => (v << 24) >> 24;
  const u8 = (v) => v & 0xFF;
  // mulhi z flagą znaku z poprzedniej operacji (`jge` → mul, inaczej neg/mul/neg)
  function mulhiGe(ge, ax, t) {
    ax = u16(ax);
    if (ge) return u16((ax * t) >>> 16);
    ax = u16(-ax);
    return u16(-((ax * t) >>> 16));
  }
  const mulhiS = (ax, t) => mulhiGe(s16(ax) >= 0, ax, t);
  const mid16 = (a, b) => u16((u16(a) * u16(b)) >>> 8);

  // ------------------------------------------------------------------ tablice z TD2EGA.EXE (DGROUP)
  function recipTable(k, o, n) {             // zaokrąglone k/(i+o) – sprawdzone z EXE
    const a = new Uint16Array(n);
    for (let i = 0; i < n; i++) a[i] = Math.floor(k / (i + o) + 0.5);
    return a;
  }
  const XS_F = recipTable(195256, 4, 60), YS_F = recipTable(140672, 4, 60), W_F = recipTable(1200, 4, 60);
  const XS_M = recipTable(106416, 6, 25), YS_M = recipTable(57324, 6, 25), W_M = recipTable(360, 6, 25);
  function runs(spec) { const a = []; for (const [v, n] of spec) for (let k = 0; k < n; k++) a.push(v); return a; }
  const CS_F = runs([[7, 2], [6, 2], [5, 3], [4, 4], [3, 8], [2, 16], [1, 21], [0, 4]]);
  const CS_M = runs([[3, 2], [2, 6], [1, 8], [0, 9]]);
  const TAN = new Int16Array(91);             // DS:5560 round(tan(k°)·256), [90] = 32767
  for (let k = 0; k < 90; k++) TAN[k] = Math.round(Math.tan(k * Math.PI / 180) * 256);
  TAN[90] = 32767;
  function tanDeg8(al) {                     // 13a3:0038; indeksy > 90 (inne dane w EXE) obcinamy do 90
    const a = s8(al), i = Math.min(Math.abs(a), 90);
    return a < 0 ? -TAN[i] : TAN[i];
  }
  // DS:098C wzór dekoracji klifów: typ + (liczba << 8)
  const DECO = [0x0000, 0x0403, 0x0102, 0x0001, 0x0A03, 0x0000, 0x0103, 0x0302,
                0x0F03, 0x0001, 0x0000, 0x0603, 0x0702, 0x0001, 0x0902, 0x0203];
  // DS:5378 kreski napisu FINISH {x0, y0, x1, y1}
  const FINISH = [
    [0, 20, 136, 20], [0, 20, 0, 70], [0, 43, 104, 43],
    [196, 20, 368, 20], [280, 20, 280, 70], [196, 70, 368, 70],
    [416, 70, 416, 20], [416, 20, 548, 70], [548, 70, 548, 20],
    [596, 20, 768, 20], [680, 20, 680, 70], [596, 70, 768, 70],
    [960, 20, 840, 20], [840, 20, 840, 45], [840, 45, 960, 45], [960, 45, 960, 70], [840, 70, 960, 70],
    [1016, 20, 1016, 70], [1016, 45, 1132, 45], [1132, 20, 1132, 70],
  ];

  const FRONT = {
    front: true, nrows: 60, width: 320, height: 92, horizon: 0x33, centre: 0x7D, bandDefault: 0x0A00,
    cutOffset: 22, outRowDefault: 59, skyCut: 15, portalY: 0x5B, xs: XS_F, ys: YS_F, w: W_F, carscale: CS_F,
    sky: 'sky',
  };
  const MIRROR = {
    front: false, nrows: 25, width: 80, height: 17, horizon: 8, centre: 0x28, bandDefault: 0x0280,
    cutOffset: 6, outRowDefault: 24, skyCut: 3, portalY: 0x10, xs: XS_M, ys: YS_M, w: W_M, carscale: CS_M,
    sky: 'sky_mirror',
  };

  // ------------------------------------------------------------------ cel rysowania (bufor indeksów)
  class Target {
    constructor(w, h) { this.w = w; this.h = h; this.buf = new Uint8Array(w * h); this.resetClip(); }
    resetClip() { this.cx0 = 0; this.cx1 = this.w; this.cy0 = 0; this.cy1 = this.h; }
  }

  function fillBody(T, x, y, w, h, c) {
    if (w <= 0 || h <= 0) return;
    const x0 = Math.max(0, x), x1 = Math.min(T.w, x + w), y0 = Math.max(0, y), y1 = Math.min(T.h, y + h);
    c &= 15;
    for (let yy = y0; yy < y1; yy++) T.buf.fill(c, yy * T.w + x0, yy * T.w + x1);
  }
  // 06c9:89a2 fill_rect_clip
  function fill(T, x, y, w, h, c) {
    x = s16(x); y = s16(y); w = s16(w); h = s16(h);
    if (x < T.cx0) { const a = T.cx0 - x; x = T.cx0; if (w <= a) return; w -= a; }
    if (x + w > T.cx1) { const a = x + w - T.cx1; if (w <= a) return; w -= a; }
    if (y < T.cy0) { const a = T.cy0 - y; y = T.cy0; if (h <= a) return; h -= a; }
    if (y + h > T.cy1) { const a = y + h - T.cy1; if (h <= a) return; h -= a; }
    fillBody(T, x, y, w, h, c);
  }
  function plot(T, x, y, c) {
    if (x >= 0 && x < T.w && y >= 0 && y < T.h) T.buf[y * T.w + x] = c & 15;
  }
  // 06c9:8582 draw_line (cel w RAM): punkt stały 16.16, przycięcie do prostokąta klipu
  function drawLine(T, x0, y0, x1, y1, colour) {
    const cx0 = T.cx0, cx1 = T.cx1, cy0 = T.cy0, cy1 = T.cy1;
    let X0 = s16(x0), Y0 = s16(y0), X1 = s16(x1), Y1 = s16(y1);
    colour &= 15;
    if (Y0 === Y1) {
      if (Y0 < cy0 || Y0 >= cy1) return;
      let cx = X1 - X0, bx;
      if (cx < 0) { cx = -cx; bx = X1; } else bx = X0;
      cx++;
      if (bx < cx0) { if (cx + bx <= cx0) return; cx = cx + bx - cx0; bx = cx0; }
      if (bx >= cx1) return;
      if (cx + bx > cx1) cx = cx1 - bx;
      fillBody(T, bx, Y0, cx, 1, colour);
      return;
    }
    if (X0 === X1) {
      if (X0 < cx0 || X0 >= cx1) return;
      let cx, si;
      if (Y1 < Y0) { cx = Y0 - Y1; si = Y1; } else { cx = Y1 - Y0; si = Y0; }
      cx++;
      if (si < cy0) { if (cx + si <= cy0) return; cx = cx + si - cy0; si = cy0; }
      if (si >= cy1) return;
      if (cx + si > cy1) cx = cy1 - si;
      fillBody(T, X0, si, 1, cx, colour);
      return;
    }
    let al = 0, ah = 0;
    let bx = X1 - X0; if (bx < 0) { bx = -bx; al = 1; } bx++;
    let cx = Y1 - Y0; if (cx < 0) { ah = 1; cx = -cx; } cx++;
    const inside = (x, y) => x >= cx0 && x < cx1 && y >= cy0 && y < cy1;
    if (bx >= cx) {                                     // x-major
      let x, y, fy = 0, sfrac, sint;
      if (al) { x = X1; y = Y1; ah ^= 1; } else { x = X0; y = Y0; }
      if (bx === cx) { sfrac = 0; sint = ah ? -1 : 1; } else {
        sfrac = Math.floor(cx * 65536 / bx) & 0xFFFF; cx = bx; sint = 0;
        if (ah) { sint = -1; fy = 0xFFFF; sfrac = u16(-sfrac); }
      }
      const step = () => { const f = fy + sfrac; fy = f & 0xFFFF; y += sint + (f >>> 16); };
      for (;;) {
        if (y >= cy0 && y < cy1 && x >= cx0) { if (x >= cx1) return; break; }
        x++; step(); if (--cx === 0) return;
      }
      do { if (!inside(x, y)) return; T.buf[y * T.w + x] = colour; x++; step(); } while (--cx);
      return;
    }
    let x, y, fx = 0;                                    // y-major
    if (ah) { x = X1; y = Y1; al ^= 1; } else { x = X0; y = Y0; }
    let sfrac = Math.floor(bx * 65536 / cx) & 0xFFFF, sint = 0;
    if (al) { sint = -1; fx = 0xFFFF; sfrac = u16(-sfrac); }
    const step = () => { const f = fx + sfrac; fx = f & 0xFFFF; x += sint + (f >>> 16); };
    for (;;) {
      if (x >= cx0 && x < cx1 && y >= cy0) { if (y >= cy1) return; break; }
      y++; step(); if (--cx === 0) return;
    }
    do { if (!inside(x, y)) return; T.buf[y * T.w + x] = colour; y++; step(); } while (--cx);
  }
  const OP_COPY = 0, OP_AND = 1, OP_OR = 2, OP_XOR = 3;
  // blit sprite'a (indeksy) w lewym górnym rogu (px, py); clip = prostokąt klipu celu, inaczej cały bufor
  function blitAt(T, spr, px, py, op, clip) {
    if (!spr) return;
    px = s16(px); py = s16(py);
    const X0 = clip ? T.cx0 : 0, X1 = clip ? T.cx1 : T.w, Y0 = clip ? T.cy0 : 0, Y1 = clip ? T.cy1 : T.h;
    const xa = Math.max(px, X0), xb = Math.min(px + spr.w, X1);
    const ya = Math.max(py, Y0), yb = Math.min(py + spr.h, Y1);
    if (xa >= xb || ya >= yb) return;
    const b = T.buf, p = spr.px, W = T.w, sw = spr.w;
    for (let y = ya; y < yb; y++) {
      let d = y * W + xa, s = (y - py) * sw + (xa - px);
      switch (op) {
        case OP_COPY: for (let x = xa; x < xb; x++) b[d++] = p[s++]; break;
        case OP_AND: for (let x = xa; x < xb; x++) { b[d] &= p[s++]; d++; } break;
        case OP_OR: for (let x = xa; x < xb; x++) { b[d] |= p[s++]; d++; } break;
        default: for (let x = xa; x < xb; x++) { b[d] ^= p[s++]; d++; } break;
      }
    }
  }
  const hot = (T, spr, x, y, op, clip) => { if (spr) blitAt(T, spr, x - spr.hx, y - spr.hy, op, clip); };
  const own = (T, spr, op) => { if (spr) blitAt(T, spr, spr.x, spr.y, op, false); };
  const andCh = (T, s, x, y) => hot(T, s, x, y, OP_AND, true);
  const orCh = (T, s, x, y) => hot(T, s, x, y, OP_OR, true);
  const xorCh = (T, s, x, y) => hot(T, s, x, y, OP_XOR, true);
  const copyCh = (T, s, x, y) => hot(T, s, x, y, OP_COPY, true);

  // ------------------------------------------------------------------ dane etapu
  function hexBytes(h) {
    const out = [];
    for (let i = 0; i + 1 < (h || '').length; i += 2) out.push(parseInt(h.substr(i, 2), 16));
    return out;
  }

  class StageData {
    constructor(json, assets, opts) {
      this.json = json;
      const len = json.stream.length;
      this.length = len;
      this.finish = json.finish;
      this.stream = Uint8Array.from(json.stream);
      this.tail = Uint8Array.from(hexBytes(json.unknown && json.unknown.stream_tail));
      this.records = json.records.map((r) => [u8(r.flags), s8(r.curve), s8(r.pitch), u8(r.obj)]);
      while (this.records.length < 128) this.records.push([0, 0, 0, 0]);
      const c = json.colours;
      const ega = (n) => (c[n] ? c[n].ega : 0) & 0xFFFF;
      this.col = { left: ega('left_verge'), right: ega('right_ground'), shoulder: ega('shoulder'),
                   sky: ega('sky'), far: ega('far_band') };
      this.zones = (json.zones || []).filter((z) => z.start !== 0).map((z) => [u16(z.start), u16(z.end), s16(z.a), s16(z.b)]);
      const st = json.style || {};
      this.style0 = [st.wide_left | 0, st.tunnel_open | 0, st.no_backdrop | 0];
      this.ringTypes0 = Uint8Array.from(json.roadside_types);
      this.ringSides0 = Int8Array.from(json.roadside_sides);
      this.placedSides = Int8Array.from(json.placed_sides);
      this.traffic = [];
      const units = (pos) => Math.floor((pos * len) / 1000);
      for (const t of json.traffic_left || []) if (t.type & 0xFF) this.traffic.push({ unit: units(t.pos), type: t.type & 0xFF, lat: -200 });
      for (const t of json.traffic_right || []) if (t.type & 0xFF) this.traffic.push({ unit: units(t.pos), type: (t.type & 0xFF) + 4, lat: 200 });
      this.simulate(assets, opts);
    }
    byte(i) {                                 // bajt strumienia; za końcem ogon look-ahead, przed startem 0
      if (i < 0) return 0;
      if (i < this.length) return this.stream[i];
      i -= this.length;
      return i < this.tail.length ? this.tail[i] : 0;
    }
    rec(i) { return this.records[this.byte(i) & 0x7F]; }

    // Przebieg symulacji 06c9:4674 krok po kroku (bez fizyki): stan regionu, przełączniki stylu, kierunek
    // tła gór, zapisy do pierścienia obiektów pobocza (losowa sceneria i kody 0x1C..0x2F), ostatnie
    // przełączenie szerokiej drogi.
    simulate(assets, opts) {
      const L = Math.max(this.length, 1);
      this.region = new Uint8Array(L);
      this.style = new Uint8Array(L * 3);
      this.heading = new Uint16Array(L);
      this.cloud = new Uint16Array(L);
      this.writes = [];                       // krok k: [[slot, typ, strona], …] w kolejności gry
      const hasSprite = (t) => !!(assets.tables.scenery[t]);
      let region = 0, heading = 0, cloud = 0, density = 0x20;
      const style = this.style0.slice();
      let look = 0;
      for (let i = 0; i <= 0x46; i++) look ^= this.rec(i)[0];
      let seed = (opts.seed >>> 0) || 0x1D2E3F4A;
      const rand8 = () => { seed ^= seed << 13; seed >>>= 0; seed ^= seed >>> 17; seed ^= seed << 5; seed >>>= 0; return seed & 0xFF; };
      const random = opts.randomScenery !== false;
      this.style.set(style, 0);
      this.writes.push([]);
      for (let k = 1; k < L; k++) {
        const w = [];
        look ^= this.rec(k + 70)[0];
        const slot = (k + 0x46) & 0x7F;
        let placed = false;
        if (random && rand8() < density) {
          const r = rand8() & 0x0F;
          if (r !== 0x0F && r !== 7) {
            const side = r - 7;
            let ok = true;
            if (side > 0) {
              if (look & 0x8C) ok = false;
              else {
                const u = u16(k - 1 + 100);
                for (const z of this.zones) { if (u <= z[1]) { if (u >= z[0]) ok = false; break; } }
              }
            } else if (look & 0xE0) ok = false;
            if (ok) {
              let t; do t = rand8() & 7; while (t >= 6);
              if (hasSprite(t * 5)) { w.push([slot, t * 5, side]); placed = true; }
            }
          }
        }
        if (!placed) w.push([slot, 0xFF, -1]);
        const b = this.byte(k), rc = this.records[b & 0x7F];
        region = ((region & 0xFE) | (b >> 7)) ^ rc[0];
        const h = rc[1] >> 1;
        heading = u16(heading + h);
        cloud = u16(cloud + h + (h >> 2));
        const ob = this.rec(k + 1)[3];
        if (ob === 0x17) style[1] ^= 1;
        else if (ob === 0x18) style[0] ^= 1;
        else if (ob === 0x19) style[2] ^= 1;
        else if (ob === 0x1A) density = u8(density + 0x10);
        else if (ob === 0x1B) density = u8(density - 0x10);
        else if (ob >= 0x1C && ob <= 0x2F) w.push([(k + 0x45) & 0x7F, (ob - 0x16) * 5, this.placedSides[ob - 0x1C]]);
        this.region[k] = region;
        this.heading[k] = heading;
        this.cloud[k] = cloud;
        this.style.set(style, k * 3);
        this.writes.push(w);
      }
      // przełączenia szerokiej drogi (bit 7) – wykrywane przez rzut wierszy 1..59
      this.toggles = [];
      for (let j = 2; j < L + 62; j++) if (((this.byte(j) ^ this.byte(j - 1)) & 0x80) !== 0) this.toggles.push(j);
    }
    ringAt(p) {                               // pierścień typów/stron po kroku p
      const t = Uint8Array.from(this.ringTypes0), s = Int8Array.from(this.ringSides0);
      for (let k = Math.max(1, p - 130); k <= p && k < this.writes.length; k++) {
        for (const [slot, ty, sd] of this.writes[k]) { t[slot] = ty; s[slot] = sd; }
      }
      return [t, s];
    }
    toggleBefore(limit) {                     // ostatnie przełączenie j ≤ limit (albo „daleko”)
      let best = -100000;
      for (const j of this.toggles) { if (j <= limit) best = j; else break; }
      return best;
    }
  }

  // ------------------------------------------------------------------ renderer
  class Renderer {
    constructor(assets) {
      this.assets = assets;
      this.pal = assets.palette;
      this.sprites = {};
      for (const [id, s] of Object.entries(assets.sprites)) {
        const bin = atob(s.px), px = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) px[i] = bin.charCodeAt(i);
        this.sprites[id] = { w: s.w, h: s.h, hx: s.hot_x, hy: s.hot_y, x: s.x, y: s.y, px };
      }
      const T = (arr) => arr.map((id) => (id ? this.sprites[id] : null));
      const tb = assets.tables;
      this.t = {
        sky: T(tb.sky), sky_mirror: T(tb.sky_mirror), scenery: T(tb.scenery), road: T(tb.road),
        traffic: [].concat(...tb.traffic.map(T)), cop: T(tb.cop), dash: T(tb.dash),
        dash_digits: T(tb.dash_digits || []),
      };
      this.signs = assets.signs;
      this.font = assets.font;
      this.lastStage = !!(assets.scenery && assets.scenery.last_stage);
      this.carBin = null;
      if (assets.car_bin) {
        const bin = atob(assets.car_bin);
        this.carBin = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) this.carBin[i] = bin.charCodeAt(i);
      }
      this.main = new Target(320, 92);
      this.mirror = new Target(80, 17);
      this.screen = new Target(320, 200);
      this.span = { ol: new Int16Array(92), l: new Int16Array(92), r: new Int16Array(92), or: new Int16Array(92),
                    band: new Int16Array(92), flags: new Uint16Array(92) };
      this.persist = { front: { tunnel_out_l: 0, left_sky_sy: 0, right_sky_sy: 0 },
                       mirror: { tunnel_out_l: 0, left_sky_sy: 0, right_sky_sy: 0 } };
    }
    carW(o) { const b = this.carBin; return b && o + 1 < b.length ? b[o] | (b[o + 1] << 8) : 0; }
    carS(o) { return s16(this.carW(o)); }

    // stan bieżącej klatki: pozycja, flagi, pierścień, auta ruchu
    frameState(sd, p, lateral) {
      const [ringT, ringS] = sd.ringAt(p);
      const style = sd.style.subarray(p * 3, p * 3 + 3);
      return {
        sd, p, lateral, ringT, ringS,
        median: style[0], tunnelStyle: style[1], noBackdrop: style[2],
        startFlags: sd.region[p] || 0, heading5344: sd.heading[p] || 0, cloud5346: sd.cloud[p] || 0,
        unitCounter: p, toggle: sd.toggleBefore(p + 59),
      };
    }

    // ---------------------------------------------------------------- 0201/2089 + 0338/21c3
    project(V, F) {
      const sd = F.sd, n = V.nrows, Wd = V.width, P = this.persist[V.front ? 'front' : 'mirror'];
      const R = {
        ol: new Int16Array(n), l: new Int16Array(n), cx: new Int16Array(n), r: new Int16Array(n),
        or: new Int16Array(n), sy: new Int16Array(n), clip: new Int16Array(n), band: new Int16Array(n),
        flags: new Uint8Array(n), obj: new Uint8Array(n), state: new Uint8Array(n),
      };
      const S = {
        pitch_acc: 0, left_cut_x: 0, right_sky_x: 0, left_cut_row: 0, right_cut_row: 0, left_sky_row: 0,
        right_sky_row: 0, top_row: 0, tunnel_in_row: 0, tunnel_out_row: 0, tunnel_out_sy: 0, tunnel_in_top: 0,
        tunnel_out_top: 0, tunnel_ceiling: 0, tunnel_ceiling_row: 0, tunnel_in_l: 0, tunnel_out_r: 0,
        right_cut_x: Wd, left_sky_x: Wd, tunnel_in_r: Wd, top_sy: V.height, tunnel_in_sy: V.height,
        tunnel_out_l: P.tunnel_out_l, left_sky_sy: P.left_sky_sy, right_sky_sy: P.right_sky_sy,
        r0_state: F.startFlags, r0_any: F.startFlags, left_cut_state: F.startFlags, right_cut_state: F.startFlags,
        unit_phase: V.front ? u8(F.unitCounter) : u8(F.unitCounter - 1),
        heading_acc: 0, lat_acc: V.front ? s16(-F.lateral) : s16(-(s16(F.lateral) >> 1)), height_acc: 80,
      };
      let walk = V.front ? F.p + 1 : F.p;
      let toggle = V.front ? F.toggle : F.toggleFront;   // lusterko używa wartości po rzucie przodu
      const widen = (W, prev, idx) => {
        let d = u16(idx - toggle);
        if (d < 8) { if (!(prev & 0x80)) d = 8 - d; return u16(W * d) >> 3; }
        if (prev & 0x80) return W;
        return 0;
      };
      for (let i = 0; i < n; i++) {
        const idx = walk, al = sd.byte(walk);
        R.flags[i] = al >> 7;
        if (V.front && i !== 0 && ((sd.byte(idx - 1) ^ al) & 0x80)) toggle = idx;
        walk += V.front ? 1 : -1;
        const rc = sd.records[al & 0x7F];
        S.r0_state = u8(S.r0_state ^ rc[0]);
        S.r0_any |= rc[0];
        R.flags[i] |= rc[0];
        R.state[i] = S.r0_state;
        R.obj[i] = rc[3];
        // wysokość
        let ax = s16(-rc[2]) >> 1;
        ax = s16(ax + S.pitch_acc);
        S.pitch_acc = ax;
        let t = tanDeg8(u16(ax) >> 8);
        let sum = t + S.height_acc;
        S.height_acc = s16(sum);
        const y = s16(s16(mulhiGe(sum >= 0, u16(sum), V.ys[i])) + V.horizon);
        R.sy[i] = y;
        if (y < S.top_sy) { S.top_sy = y; S.top_row = i; }
        R.clip[i] = S.top_sy;
        // kierunek i środek
        let h = s16(rc[1] * 16 + S.heading_acc);
        if (h < -0x4600) h = -0x4600; else if (h > 0x4600) h = 0x4600;
        S.heading_acc = h;
        t = tanDeg8(u16(h) >> 8);
        sum = t + S.lat_acc;
        S.lat_acc = s16(sum);
        const cx = s16(s16(mulhiGe(sum >= 0, u16(sum), V.xs[i])) + V.centre);
        R.cx[i] = cx;
        const W = V.w[i], bp = W >> 2;
        // lewa krawędź (poszerzenie tylko z DAT+0x38C)
        const widx = idx;                     // front: walk−1 po inkrementacji, lusterko: walk+1 po dekrementacji
        let L = s16(cx - W);
        if (F.median) L = s16(L - widen(W, al, widx));
        R.l[i] = L;
        let a = s16(L - bp);
        R.ol[i] = a;
        const st = S.r0_state;
        let hit = false;
        if (st & 0xC0) {
          if (st & 0x80) a = s16(a + bp);
          if (a > S.left_cut_x) { S.left_cut_x = a; S.left_cut_row = i; S.left_cut_state = st; hit = true; }
        }
        if (!hit) {
          a = R.ol[i];
          if (i !== 0 && a < R.ol[i - 1] && R.sy[i] <= S.top_sy && a < S.left_sky_x) { S.left_sky_x = a; S.left_sky_row = i; }
        }
        // prawa krawędź (poszerzenie zawsze)
        const Rr = s16(cx + W + widen(W, al, widx));
        R.r[i] = Rr;
        a = s16(Rr + bp);
        R.or[i] = a;
        let c = a;
        hit = false;
        if (st & 0x88) {
          if (st & 0x80) a = s16(a - bp);
          if (a < S.right_cut_x) { S.right_cut_x = a; S.right_cut_row = i; S.right_cut_state = st; hit = true; }
        }
        if (!hit) {
          a = R.or[i];
          if (i !== 0 && a > R.or[i - 1] && R.sy[i] <= S.top_sy && a > S.right_sky_x) { S.right_sky_x = a; S.right_sky_row = i; }
        }
        // pas prawego terenu (DAT+0x33C)
        {
          const dx = u16(V.front ? idx + 31 : idx + 29);
          let zone = null;
          for (const z of sd.zones) { if (dx <= z[1]) { zone = z; break; } }
          if (zone && dx >= zone[0]) {
            const span = s16(zone[1] - zone[0]);
            const prod = s16(zone[3] - zone[2]) * s16(dx - zone[0]);
            let q = span !== 0 ? s16(Math.trunc(prod / span)) : 0;
            q = s16(q + zone[2]);
            c = s16(c + mid16(q, W));
          } else c = s16(V.bandDefault);
          R.band[i] = c;
        }
        // wiersze tunelu
        {
          let ys = R.sy[i];
          const tt = ys - (W >> 1), tp = tt > 0 ? tt : 0;
          if (ys >= V.height) ys = V.height;
          if (rc[0] & 0x80) {
            if (!(S.r0_state & 0x80)) { S.tunnel_out_row = i; S.tunnel_out_sy = ys; S.tunnel_out_top = tp; }
            else { S.tunnel_in_row = i; S.tunnel_in_sy = ys; S.tunnel_in_top = tp; }
          }
          if ((S.r0_state & 0x80) && tp >= S.tunnel_ceiling) { S.tunnel_ceiling = tp; S.tunnel_ceiling_row = i; }
        }
      }
      R.clip[0] = V.height;
      if (V.front) F.toggleFront = toggle;
      return { R, S };
    }

    // 05f8 build_spans + 06c3 interp_span
    buildSpans(V, R) {
      const sp = this.span, lim = V.width;
      const interp = (a, b, arr, y, cnt, dy) => {
        let k = y;
        if (a <= 0 && b <= 0) { while (cnt--) arr[k++] = 0; return; }
        if (a >= lim && b >= lim) { while (cnt--) arr[k++] = lim; return; }
        arr[k++] = a; cnt--;
        const d = b - a;
        if (d === 0) { while (cnt-- > 0) arr[k++] = a; return; }
        const step = d > 0 ? 1 : -1, ad = Math.abs(d);
        let acc = 0;
        if (ad > dy) {
          while (cnt-- > 0) { do { acc += dy; a += step; } while (acc < ad); acc -= ad; arr[k++] = a; }
        } else {
          while (cnt-- > 0) { acc += ad; if (acc >= dy) { a += step; acc -= dy; } arr[k++] = a; }
        }
      };
      let bp = 0;
      for (let i = 1; i < V.nrows; i++) {
        const y = R.sy[i];
        if (y === R.sy[bp]) continue;
        const nn = y - R.clip[i - 1];
        if (nn < 0 && y >= 0 && y < 92) {
          let cnt = -nn;
          const single = (cnt & 0xFF) === 1;
          if (y + cnt > 92) cnt = 92 - y;
          if (single) {
            sp.ol[y] = R.ol[i]; sp.l[y] = R.l[i]; sp.r[y] = R.r[i]; sp.or[y] = R.or[i];
            sp.band[y] = R.band[i]; sp.flags[y] = R.state[i];
          } else {
            const dy = R.sy[bp] - y;
            for (let k = 0; k < cnt; k++) sp.flags[y + k] = R.state[i];
            interp(R.band[i], R.band[bp], sp.band, y, cnt, dy);
            interp(R.or[i], R.or[bp], sp.or, y, cnt, dy);
            interp(R.r[i], R.r[bp], sp.r, y, cnt, dy);
            interp(R.l[i], R.l[bp], sp.l, y, cnt, dy);
            interp(R.ol[i], R.ol[bp], sp.ol, y, cnt, dy);
          }
        }
        bp = i;
      }
    }

    clampEdge(V, R, S, x, i) {                // 08cb
      const f = S.r0_any, wd = V.width;
      if (f & 0x88) {
        if (x < 0) x = 0;
        else if (i > S.right_cut_row) { if (x > S.right_cut_x) x = S.right_cut_x; }
        else if (x > wd) x = wd;
      }
      if (f & 0xC0) {
        if (x > wd) return wd;
        if (i < S.left_cut_row) return x;
        if (x < S.left_cut_x) return S.left_cut_x;
      }
      return x;
    }

    fixCutLines(V, R, S) {                    // 0746
      const bl = S.r0_any, wd = V.width;
      if (bl === 0) return;
      const clamp = (d) => (d <= 0 ? 0 : (d < wd ? d : wd));
      if (bl & 0x20) { S.left_sky_sy = R.sy[S.left_sky_row]; S.left_sky_x = Math.max(0, Math.min(wd, S.left_sky_x)); }
      if (bl & 0x04) { S.right_sky_sy = R.sy[S.right_sky_row]; S.right_sky_x = Math.max(0, Math.min(wd, S.right_sky_x)); }
      let d = S.left_cut_x;
      if ((bl & 0x40) && !(S.left_cut_state & 0x80)) d -= V.cutOffset;
      S.left_cut_x = clamp(d);
      d = S.right_cut_x;
      if ((bl & 0x08) && !(S.right_cut_state & 0x80)) d += V.cutOffset;
      S.right_cut_x = clamp(d);
      if (!(bl & 0x80)) return;
      if (S.tunnel_out_sy === 0) { S.tunnel_out_sy = S.tunnel_out_top = S.top_sy; S.tunnel_out_row = V.outRowDefault; }
      if (S.tunnel_ceiling_row !== S.top_row && S.tunnel_ceiling_row < S.top_row && S.tunnel_ceiling > S.top_sy) S.top_sy = S.tunnel_ceiling;
      if (S.left_cut_row !== S.right_cut_row) {
        if (S.left_cut_row < S.right_cut_row) { if (S.right_cut_x <= S.left_cut_x) S.right_cut_x = S.left_cut_x; }
        else if (S.left_cut_x >= S.right_cut_x) S.left_cut_x = S.right_cut_x;
      }
      let i = S.tunnel_in_row;
      S.tunnel_in_l = this.clampEdge(V, R, S, R.l[i], i);
      S.tunnel_in_r = this.clampEdge(V, R, S, R.r[i], i);
      i = S.tunnel_out_row;
      S.tunnel_out_l = this.clampEdge(V, R, S, R.l[i], i);
      S.tunnel_out_r = this.clampEdge(V, R, S, R.r[i], i);
    }

    clampSpans(V, first) {
      if (first >= V.height) return;
      const sp = this.span, w = V.width;
      for (const arr of [sp.ol, sp.l, sp.r, sp.or, sp.band])
        for (let y = Math.max(0, first); y < V.height; y++) arr[y] = arr[y] < 0 ? 0 : (arr[y] > w ? w : arr[y]);
    }

    // ---------------------------------------------------------------- 0919 / 26d8
    drawSky(T, V, R, S, F) {
      const ax = S.top_sy, wd = V.width, sky = F.sd.col.sky;
      if (!F.tunnelStyle) {
        const bl = S.r0_any;
        if (bl & 0x80) {
          const di = S.tunnel_out_l, bp = S.tunnel_out_r;
          if (S.r0_state & 0x80) { fill(T, di, S.tunnel_in_top, bp - di, S.tunnel_out_top - S.tunnel_in_top, 0); return; }
          const top = S.tunnel_in_top, ceil = S.tunnel_ceiling;
          if (bl & 0x40) fill(T, S.left_cut_x, ceil, bp - S.left_cut_x, S.top_sy - ceil, sky);
          else fill(T, di, ceil, S.right_cut_x - di, S.top_sy - ceil, sky);
          fill(T, di, top, bp - di, ceil - top, 0);
          return;
        }
        if (bl & 0x40) {
          if (bl & 0x08) fill(T, S.left_cut_x, 0, S.right_cut_x - S.left_cut_x, ax, sky);
          else fill(T, S.left_cut_x, 0, wd - S.left_cut_x, ax, sky);
          return;
        }
        if (bl & 0x08) { fill(T, 0, 0, S.right_cut_x, ax, sky); return; }
      }
      fill(T, 0, 0, wd, ax, sky);
      if (F.noBackdrop) return;
      const H = this.t[V.sky];
      if (!H[8]) return;
      const hdg = 0;                          // (s8)((view_yaw << 3) >> 8), auto prosto
      if (V.front) {
        let di = u16(-u16(F.heading5344 - hdg)) & 0x3FF;
        const y = S.top_sy;
        copyCh(T, H[8], di - 1024, y); copyCh(T, H[10], di - 500, y);
        copyCh(T, H[9], di - 300, y); copyCh(T, H[8], di, y);
        if (!H[11]) return;
        di = u16(-u16(F.cloud5346 - hdg)) & 0x3FF;
        const cy = R.sy[59] - 30;
        di -= 100;
        copyCh(T, H[11], di - 1024, cy); copyCh(T, H[13], di - 500, cy);
        copyCh(T, H[12], di - 300, cy); copyCh(T, H[11], di, cy);
      } else {
        const di = (u16(F.heading5344 - hdg) & 0x3FF) >> 1;
        const y = R.sy[24];
        copyCh(T, H[8], di - 512, y); copyCh(T, H[10], di - 250, y);
        copyCh(T, H[9], di - 150, y); copyCh(T, H[8], di, y);
      }
    }

    // 0b0d / 284f: kolejne odcinki wiersza (kursor rośnie; kolejność = kolejność wypełnień gry)
    drawGround(T, V, S, F) {
      const sp = this.span, wd = V.width, col = F.sd.col;
      for (let y = Math.max(0, S.top_sy); y < V.height; y++) {
        const row = y * T.w;
        let x = 0;
        const seg = (end, c) => {
          if (end <= x) return false;
          const e = Math.min(end, wd);
          T.buf.fill(c & 15, row + x, row + e);
          x = e;
          return x >= wd;
        };
        const f = sp.flags[y];
        let bx;
        if (f & 0x20) {
          bx = col.sky;
          if (y >= S.left_sky_sy && S.left_sky_x < sp.ol[y]) {
            if (seg(S.left_sky_x, bx)) continue;
            bx = col.left;
          }
        } else bx = col.left;
        if (seg(sp.ol[y], bx)) continue;
        if (seg(sp.l[y], col.shoulder)) continue;
        if (seg(sp.r[y], 7)) continue;
        if (seg(sp.or[y], col.shoulder)) continue;
        if (f & 0x04) {
          if (y >= S.right_sky_sy && S.right_sky_x >= sp.or[y]) { if (seg(S.right_sky_x, col.right)) continue; }
          seg(wd, col.sky);
        } else {
          if (seg(sp.band[y], col.right)) continue;
          seg(wd, col.far);
        }
      }
    }

    drawTunnelWalls(T, V, S, F) {             // 0bb8
      const sp = this.span;
      const hline = (x0, x1, y, c) => { if (x0 < x1) drawLine(T, x0, y, x1, y, c); };
      for (let y = S.tunnel_out_sy; y < S.tunnel_in_sy && y < V.height; y++) {
        if (y < 0) continue;
        if (!F.tunnelStyle) {
          hline(S.tunnel_in_l, sp.l[y], y, 0);
          hline(sp.l[y], sp.r[y], y, 8);
          hline(sp.r[y], S.tunnel_in_r, y, 0);
        } else {
          hline(S.tunnel_in_l, sp.l[y], y, 8);
          hline(sp.r[y], S.tunnel_in_r, y, 8);
        }
      }
    }

    tunnelRib(T, V, R, S, F, i) {             // 1ad6
      const bx = R.sy[i];
      let cx = bx - (V.w[i] >> 1);
      if (F.tunnelStyle) cx = S.top_sy - 5;
      const ax = R.l[i], di = R.r[i];
      if (!F.tunnelStyle) drawLine(T, ax, cx, di, cx, 15);
      drawLine(T, di, cx, di, bx, 15);
      drawLine(T, ax, cx, ax, bx, 15);
    }

    // ---------------------------------------------------------------- 0d13 / 2958
    drawObjects(T, V, R, S, F, drawList) {
      const front = V.front, H = this.t[V.sky], SC = this.t.scenery, RD = this.t.road;
      const st = { dash: front ? u8(S.unit_phase + 0x3B) : u8(S.unit_phase - 0x18) };
      const saved = S.r0_state;
      const setCeilingClip = (i) => {
        if (!F.tunnelStyle) T.cy0 = S.tunnel_ceiling;
        if ((S.r0_any & 0x80) && i <= S.tunnel_ceiling_row) T.cy0 = 0;
      };
      for (let i = V.nrows - 1; i >= 0; i--) {
        setCeilingClip(i);
        const W = V.w[i];
        const os = Math.min(W >> 3, 0x1F);
        let al = os; if (al >= 0x10) al = 0x10;
        const sc5 = (al & 0xFC) >> 2, sc4 = ((os >> 1) & 0xFC) >> 2;
        S.obj_size = os;
        T.cy1 = R.clip[i];
        const y = R.sy[i], fl = R.flags[i];
        // 1. oznakowanie poziome
        if (!(y > R.clip[i] || y === V.height) && ((fl & 1) || !(st.dash & 4))) this.markings(T, V, R, F, i, y, fl, st.dash);
        // 2–3. klify
        if (S.r0_state & 0x40) {
          if (i === S.left_cut_row && !(S.r0_state & 0x80)) this.cliffWall(T, V, R, S, i, true);
          if (front && !(S.r0_state & 0x80) && i < 23 && i < S.left_cut_row) this.cliffDeco(T, R, S, i, true, st.dash, sc4);
        }
        if (S.r0_state & 0x08) {
          if (i === S.right_cut_row && !(S.r0_state & 0x80)) this.cliffWall(T, V, R, S, i, false);
          if (front && !(S.r0_state & 0x80) && i < 23 && i < S.right_cut_row) this.cliffDeco(T, R, S, i, false, st.dash, sc4);
        }
        T.cy0 = 0;
        // 4. tunele
        if (S.r0_any & 0x80) this.tunnelMouths(T, V, R, S, F, i);
        setCeilingClip(i);
        // 5. światła tunelu co 16 jednostek
        if (!F.tunnelStyle && ((st.dash + 8) & 0x0F) === 0 && (S.r0_state & 0x80)) {
          const cy = R.sy[i] - (W >> 1);
          if (cy >= 0) orCh(T, SC[80 + sc5], R.cx[i], cy);
        }
        // 6. obiekt drogi
        const o = R.obj[i];
        if (o !== 0 && o < 0x15) this.roadObject(T, V, R, S, i, o, sc4, sc5);
        // 7. sceneria pobocza (przód: wiersze < 44)
        if (!front || i < 44) this.scenery(T, R, F, i, st.dash, sc5);
        // 8. słupki co 16 jednostek / żebra tunelu
        if (!(st.dash & 0x0F)) {
          if (S.r0_state & 0x80) this.tunnelRib(T, V, R, S, F, i);
          else {
            const cy = R.sy[i] - os, q = W >> 2;
            const bp = R.l[i] - q, dx = R.r[i] - 1 + q;
            if (dx >= 0 && dx < V.width) { andCh(T, RD[sc4], dx, cy); orCh(T, RD[4 + sc4], dx, cy); }
            if (bp >= 0 && bp < V.width) { andCh(T, RD[sc4], bp, cy); orCh(T, RD[4 + sc4], bp, cy); }
          }
        }
        // 9. ruch uliczny (lista od końca)
        const ty = R.sy[i] - 1;
        for (let k = drawList.length - 1; k >= 0; k--) {
          const e = drawList[k];
          if (e.row !== i) continue;
          let dx = mulhiS(e.lat, V.xs[i]);
          if (!front) dx = s16(dx) >> 1;
          const x = s16(dx + R.cx[i]);
          let t = e.type - 1;
          if (!front) t ^= 4;
          const idx = (t & 3) * 32 + ((t & 4) ? 16 : 0) + V.carscale[i];
          andCh(T, this.t.traffic[idx], x, ty);
          orCh(T, this.t.traffic[idx + 8], x, ty);
        }
        if (front) st.dash = u8(st.dash - 1); else st.dash = u8(st.dash + 1);
        S.r0_state = u8(S.r0_state ^ R.flags[i]);
      }
      S.r0_state = saved;
      T.resetClip();
    }

    markings(T, V, R, F, i, y, fl, dash) {
      if (y < 0 || y >= V.height) return;
      const row = y * T.w;
      let x = R.cx[i];
      if (x >= 0 && x < V.width) T.buf[row + x] = (T.buf[row + x] & ~1) | 0x0E;
      if (!(fl & 1) || (dash & 4)) return;
      const W = V.w[i];
      x = R.cx[i] + W;
      if (x >= 0 && x < V.width) T.buf[row + x] = 15;
      if (F.median) { x = R.cx[i] - W; if (x >= 0 && x < V.width) T.buf[row + x] = 15; }
    }

    cliffWall(T, V, R, S, i, left) {
      const ax = left ? S.left_cut_x : S.right_cut_x;
      let cx = R.clip[i], di, bp;
      if ((S.r0_any & 0x80) && i >= S.tunnel_out_row) {
        di = S.tunnel_ceiling; cx -= di; bp = left ? S.tunnel_out_l : S.tunnel_out_r;
      } else { di = 0; bp = left ? 0 : V.width; }
      if (left) fill(T, bp, di, ax - bp, cx, 6); else fill(T, ax, di, bp - ax, cx, 6);
      const x = left ? R.ol[i] : R.or[i];
      let dy = R.sy[i]; if (dy >= V.height) dy = V.height;
      const H = this.t[V.sky], k = left ? 4 : 0;
      andCh(T, H[k], x, dy);
      orCh(T, H[k + 1], x, dy);
    }

    cliffDeco(T, R, S, i, left, dash, sc4) {
      const w = DECO[dash & 15];
      if (!(w & 0xFF)) return;
      const x = left ? R.ol[i] : R.or[i];
      if (x < 0 || x >= 320) return;
      const cl = w >> 8;
      const k = (left ? 184 : 160) + ((w & 0xFF) - 1) * 4 + sc4;
      let dy = R.sy[i];
      if (cl) dy -= (S.obj_size >> 1) * cl;
      andCh(T, this.t.scenery[k + 12], x, dy);
      orCh(T, this.t.scenery[k], x, dy);
    }

    tunnelMouths(T, V, R, S, F, i) {          // §4.8.1
      const style = !!F.tunnelStyle, wd = V.width, H = this.t[V.sky], sky = F.sd.col.sky;
      if (i === S.tunnel_out_row) {
        let dx = 0, bx = S.tunnel_in_top, cx = S.tunnel_out_sy, ax = S.tunnel_in_l, di = S.tunnel_out_l;
        if (style) { dx = 8; di = R.l[i]; bx = S.top_sy - 5; }
        if (di <= ax) { const t = di; di = ax; ax = t; }
        cx -= bx; di -= ax;
        let ax2 = S.tunnel_out_r, di2 = S.tunnel_in_r;
        if (style) { ax2 = R.r[i]; if (di2 <= ax2) { const t = di2; di2 = ax2; ax2 = t; } }
        di2 -= ax2;
        fill(T, ax2, bx, di2, cx, dx);
        fill(T, ax, bx, di, cx, dx);
        if (style) this.tunnelRib(T, V, R, S, F, i);
      } else if (!style && (S.r0_state & 0x80)) {
        if (i === S.right_cut_row) fill(T, S.right_cut_x, S.tunnel_in_top, S.tunnel_in_r - S.right_cut_x, R.clip[i] - S.tunnel_in_top, 0);
        if (i === S.left_cut_row) fill(T, S.tunnel_in_l, S.tunnel_in_top, S.left_cut_x - S.tunnel_in_l, R.clip[i] - S.tunnel_in_top, 0);
      }
      if (i !== S.tunnel_in_row) return;
      const clip = R.clip[i], inL = S.tunnel_in_l, inR = S.tunnel_in_r, inTop = S.tunnel_in_top;
      if (F.startFlags & 0x80) {
        if (!style) { fill(T, 0, 0, inL, clip, 0); fill(T, inR, 0, wd - inR, clip, 0); }
        else { const t = S.top_sy - 5, h = clip - t; fill(T, inR, t, wd - inR, h, 8); fill(T, 0, t, inL, h, 8); }
        return;
      }
      if (style) { this.tunnelRib(T, V, R, S, F, i); return; }
      const top = S.top_sy;
      if (!(S.r0_state & 0x40)) {             // portal A
        let bp = inL, di = S.left_sky_x, px, first;
        if (i > S.left_sky_row) first = true;
        else if (di === 0) first = false;
        else { di += V.skyCut; first = bp <= di; }
        let skipSprite = false;
        if (first) { fill(T, 0, 0, bp, top, sky); px = R.l[i]; }
        else {
          fill(T, di, 0, bp - di, clip, 6);
          bp = di;
          if (bp === 0) skipSprite = true;
          else { fill(T, 0, 0, bp, top, sky); px = bp; }
        }
        if (!skipSprite) { andCh(T, H[2], px, V.portalY); orCh(T, H[3], px, V.portalY); }
        fill(T, bp, 0, wd - bp, inTop, 6);
        fill(T, inR, inTop, wd - inR, clip - inTop, 6);
      } else {                                // portal B
        let bp = inR, di = S.right_sky_x, px, first;
        if (i > S.right_sky_row) first = true;
        else if (di === wd) first = false;
        else { di -= V.skyCut; first = bp >= di; }
        if (first) { fill(T, bp, 0, wd - bp, top, sky); px = R.r[i]; }
        else { fill(T, inR, 0, di - inR, clip, 6); bp = di; fill(T, bp, 0, wd - bp, top, sky); px = bp; }
        andCh(T, H[6], px, V.portalY); orCh(T, H[7], px, V.portalY);
        fill(T, 0, 0, bp, inTop, 6);
        fill(T, 0, inTop, inL, clip - inTop, 6);
      }
      if (i !== 0) this.tunnelRib(T, V, R, S, F, i);
    }

    roadObject(T, V, R, S, i, o, sc4, sc5) {  // §4.9
      const y = R.sy[i], W = V.w[i], Rr = R.r[i], L = R.l[i], RD = this.t.road;
      if (o >= 1 && o <= 9) {
        const k = 8 + (o - 1) * 4 + sc4, dy = y - S.obj_size;
        orCh(T, RD[80 + sc4], Rr, dy); orCh(T, RD[80 + sc4], L, dy);
        andCh(T, RD[k], Rr, dy); andCh(T, RD[k], L, dy);
        if (V.front) { orCh(T, RD[k + 36], Rr, dy); orCh(T, RD[k + 36], L, dy); }
      } else if (o === 10 || o === 12) {
        let from, to;
        if (V.front) { from = Math.min(y, 0x5B); to = i < 3 ? 0x5B : R.sy[i - 3]; }
        else { to = Math.min(y, 0x10); from = i > 22 ? S.top_sy : R.sy[i + 3]; }
        T.cy1 = V.height;
        const sp = this.span;
        for (let yy = from; yy <= to; yy++) {
          if (yy < 0 || yy >= 92) continue;
          if (sp.l[yy] < sp.r[yy]) drawLine(T, sp.l[yy], yy, sp.r[yy], yy, 15);
        }
        T.cy1 = R.clip[i];
      } else if (o === 11) {
        if (!this.lastStage) {
          const dx = W + Rr;
          andCh(T, RD[112 + sc5], dx, y); orCh(T, RD[117 + sc5], dx, y);
        } else {
          let ax = W >> 1, dx = ax >> 1;
          ax += dx; dx >>= 1;
          const bp = y - ax, cx = Rr, bx = L - dx, bxp = bx + dx;
          fill(T, bxp, bp, cx - bxp, dx << 1, 15);
          fill(T, cx, bp, dx, ax, 15);
          fill(T, bx, bp, dx, ax, 15);
          if (V.front) {
            const ox = bxp + dx, s = V.xs[i];
            const hi = (v) => (v * s) >>> 16;
            for (const [x0, y0, x1, y1] of FINISH)
              drawLine(T, s16(hi(x1) + ox), s16(hi(y1) + bp), s16(hi(x0) + ox), s16(hi(y0) + bp), 0);
          }
        }
      } else if (o >= 13 && o <= 20) {
        const al = o - 10;
        let cx = W >> 1;
        let ax = al << 1;
        if (ax & 2) cx = -cx;
        cx += R.cx[i];
        ax = ((ax - 6) & 0xFC);
        xorCh(T, RD[84 + ax + sc4], cx, y);
      }
    }

    scenery(T, R, F, i, dash, sc5) {          // §4.10
      const k = dash & 0x7F;
      const t = s8(F.ringT[k]);
      if (t < 0) return;
      const V = R.view, W = V.w[i];
      if (t < 0x50) {
        const m = this.t.scenery[t + sc5];
        if (m) {
          let off = F.ringS[k];
          off = off >= 0 ? off + 2 : off - 2;
          let x = s16(off * W) >> 3;
          x = s16(x + (x > 0 ? R.r[i] : R.l[i]));
          andCh(T, m, x, R.sy[i]);
          orCh(T, this.t.scenery[t + sc5 + 80], x, R.sy[i]);
          return;
        }
      }
      if (t < 0x1E || !this.signs) return;
      const q = Math.floor((t - 0x1E) / 5);
      const sg = this.signs[q];
      if (!sg) return;
      const w = mid16(sg.width, W) >> 1, h = mid16(sg.height, W) >> 1, ph = mid16(sg.post_height, W) >> 1;
      const pw = W >> 4, half = w >> 1;
      let x = s16(F.ringS[k] * W) >> 3;
      x = x > 0 ? s16(x + R.r[i] - half) : s16(x + R.l[i] - half);
      const cy = R.sy[i] - ph, boardTop = cy - h;
      fill(T, x, boardTop, w, h, sg.board_colour);
      fill(T, x + w - pw, cy, pw, ph, sg.post_colour);
      fill(T, x, cy, pw, ph, sg.post_colour);
      if (!this.font) return;
      let mx = u16(sg.text_x), my = u16(sg.text_y);
      const x0 = mx, text = sg.text || '';
      for (let n = 0; n < text.length && n < 64; n++) {
        const c = s8(text.charCodeAt(n) & 0xFF);
        if (c < 10) break;
        if (c === 10) { mx = x0; my = u16(my + sg.line_step); continue; }
        const g = this.font[String.fromCharCode(c)];
        if (g) {
          for (const [a, b, cc, d] of g) {
            const ax = s16((mid16(a + mx, W) >> 1) + x), ay = s16((mid16(b + my, W) >> 1) + boardTop);
            const bx = s16((mid16(cc + mx, W) >> 1) + x), by = s16((mid16(d + my, W) >> 1) + boardTop);
            drawLine(T, ax, ay, bx, by, sg.text_colour & 0xFF);
          }
        }
        mx = u16(mx + sg.advance);
      }
    }

    // ---------------------------------------------------------------- widok (przód / lusterko)
    drawView(V, F, T) {
      const { R, S } = this.project(V, F);
      R.view = V;
      this.buildSpans(V, R);
      this.fixCutLines(V, R, S);
      this.clampSpans(V, S.top_sy);
      const P = this.persist[V.front ? 'front' : 'mirror'];
      P.tunnel_out_l = S.tunnel_out_l; P.left_sky_sy = S.left_sky_sy; P.right_sky_sy = S.right_sky_sy;
      T.resetClip();
      this.drawSky(T, V, R, S, F);
      this.drawGround(T, V, S, F);
      if (S.r0_any & 0x80) this.drawTunnelWalls(T, V, S, F);
      // lista ruchu (0201 / 2089): dystans w jednostkach od punktu widzenia
      const sd = F.sd, L = sd.length, list = [];
      for (const e of sd.traffic) {
        let d;
        if (V.front) { d = e.unit - (F.p + 1); if (d < 0) d += L; if (d > 60) continue; }
        else { d = F.p - e.unit; if (d < 0) d += L; if (d > 25) continue; }
        if (d < V.nrows) list.push({ row: d, type: e.type, lat: e.lat });
      }
      this.drawObjects(T, V, R, S, F, list);
      return { R, S };
    }

    // ---------------------------------------------------------------- klatka 320×200
    renderFrame(sd, p, lateral, opts) {
      p = Math.max(0, Math.min(sd.length - 1, p | 0));
      const F = this.frameState(sd, p, lateral);
      const scr = this.screen, D = this.t.dash;
      scr.buf.fill(0);
      scr.resetClip();
      const cockpit = opts.cockpit !== false;
      if (cockpit) {
        own(scr, D[0], OP_COPY);              // dash
        own(scr, D[20], OP_COPY);             // roof
        fillBody(scr, 0, 0, 320, 1, 0);       // pasek postępu
        plot(scr, sd.finish >> 5, 0, 15);
      }
      const front = this.drawView(FRONT, F, this.main);
      if (opts.mirror !== false && cockpit) {
        this.drawView(MIRROR, F, this.mirror);
        blitAt(this.main, { w: 80, h: 17, px: this.mirror.buf }, 240, 8, OP_COPY, false);
      }
      if (cockpit) own(this.main, D[11], OP_AND);     // ramka lusterka (mirr)
      blitAt(scr, { w: 320, h: 92, px: this.main.buf }, 0, 19, OP_COPY, false);
      if (cockpit) {
        own(scr, D[19], OP_COPY);             // radb
        plot(scr, p >> 5, 0, 12);             // kropka gracza
        this.drawHudDigits(scr, sd, p);
        own(scr, D[3], OP_COPY);              // gbo0 (zamknięta bramka biegów)
        this.drawInstruments(scr);
        this.drawSteeringMarker(scr);
      }
      this.last = { unit: p, lateral, F, front };
      return scr.buf;
    }

    drawHudDigits(scr, sd, p) {
      const D = this.t.dash, RD = this.t.road;
      own(scr, D[12], OP_COPY);               // time
      if (!this.carBin) return;
      let d = Math.max(0, sd.finish - p);
      d = Math.floor(d / 42);
      const a = Math.floor(d / 100) & 0xFF, r = d % 100;
      const y = this.carS(0xC3);
      const raw = (k, x) => { const s = RD[102 + k]; if (s) blitAt(scr, s, x, y, OP_OR, false); };   // or_raw
      raw(r % 10, this.carS(0xC9));
      raw(Math.floor(r / 10), this.carS(0xC7));
      raw(a % 10, this.carS(0xC5));
      raw(0, this.carS(0xD1)); raw(0, this.carS(0xCF)); raw(0, this.carS(0xCD)); raw(0, this.carS(0xCB));
    }

    drawInstruments(scr) {
      const D = this.t.dash, inst = D[10];
      if (!inst || !this.carBin) { if (inst) own(scr, inst, OP_COPY); return; }
      const T = new Target(inst.w, inst.h);
      const f = this.carW(0x14D), speed = 0, rpm = 0;
      let si = 0;
      const DIG = this.t.dash_digits;
      const digit = (d) => { const s = DIG[d]; if (s) blitAt(T, s, this.carS(0x165 + si), this.carS(0x163), OP_OR, true); si += 2; };
      const number3 = (v) => {
        const hh = Math.floor(v / 100) & 0xFF, r = v % 100;
        if (hh) { digit(hh); digit(Math.floor(r / 10)); digit(r % 10); return; }
        si += 2;
        if (Math.floor(r / 10)) { digit(Math.floor(r / 10)); digit(r % 10); return; }
        si += 2; digit(r % 10);
      };
      if (f & 3) {
        if (!(f & 1) || (f & 2)) { si = 0; number3(speed); }
      } else {
        const tip = this.carW(0x179 + 2 * Math.floor((speed * 2) / 5));
        drawLine(T, this.carS(0x175), this.carS(0x177), tip & 0xFF, tip >> 8, 15);
      }
      if (f & 0x0C) {
        if (!(f & 4) || (f & 8)) number3(Math.floor(rpm / 100));
      } else {
        let bx = Math.min(rpm, this.carW(0x002)) >> 6;
        if (this.carBin[0x24D]) bx >>= 1;
        const tip = this.carW(0x24F + 2 * bx);
        drawLine(T, this.carS(0x249), this.carS(0x24B), tip & 0xFF, tip >> 8, 15);
      }
      blitAt(T, inst, 0, 0, OP_OR, true);
      own(T, D[8], OP_XOR);                   // inl2 (kierownica na wprost)
      blitAt(scr, { w: T.w, h: T.h, px: T.buf }, inst.x, inst.y, OP_COPY, false);
    }

    drawSteeringMarker(scr) {
      const D = this.t.dash;
      if (!this.carBin) return;
      const tip = this.carW(0xD3 + 2 * 30);   // steer = 0 → indeks 30
      const mx = tip & 0xFF, my = tip >> 8;
      hot(scr, D[2], mx, my, OP_AND, false);
      hot(scr, D[1], mx, my, OP_OR, false);
    }

    toRGBA(buf, out) {
      const pal = this.pal;
      for (let i = 0, j = 0; i < buf.length; i++, j += 4) {
        const c = pal[buf[i] & 15];
        out[j] = c[0]; out[j + 1] = c[1]; out[j + 2] = c[2]; out[j + 3] = 255;
      }
      return out;
    }
  }

  // ------------------------------------------------------------------ instancja podglądu (UI)
  class Preview {
    constructor(canvas, opts) {
      this.canvas = canvas;
      this.opts = Object.assign({ unit: 0, lateral: 160, controls: true, scale: 3, randomScenery: true,
                                  mirror: true, cockpit: true, seed: 0x1D2E3F4A }, opts || {});
      this.unit = this.opts.unit | 0;
      this.lateral = this.opts.lateral | 0;
      this.playing = false;
      this._raf = 0;
      this._listeners = [];
    }

    async load(stageJson, assets) {
      if (typeof assets === 'string') {
        const r = await fetch(assets);
        if (!r.ok) throw new Error('preview-assets: HTTP ' + r.status);
        assets = await r.json();
      }
      if (this._destroyed) return this;
      this.assets = assets;
      this.renderer = new Renderer(assets);
      const pend = this._pending;
      this._pending = null;
      if (pend && pend.sgn !== undefined) this.setSigns(pend.sgn);
      this.setStage((pend && pend.stage) || stageJson || assets.stage);
      if (pend && pend.unit !== undefined && pend.unit !== null) this.unit = pend.unit | 0;
      this.unit = Math.max(0, Math.min(this.stage.length - 1, this.unit));
      this.setupCanvas();
      if (this.opts.controls) this.buildControls();
      this.render();
      return this;
    }

    setStage(stageJson) {
      this.stageJson = stageJson;
      this.stage = new StageData(stageJson, this.assets, this.opts);
      if (this.slider) this.slider.max = String(Math.max(0, this.stage.length - 1));
    }

    setSigns(sgn) {                           // SignFile.to_json() albo lista 20 pozycji
      if (!this.renderer || sgn === undefined) return;
      this.renderer.signs = sgn ? (Array.isArray(sgn) ? sgn : sgn.slots) : null;
    }

    setupCanvas() {
      const c = this.canvas;
      c.width = 320; c.height = 200;
      c.style.imageRendering = 'pixelated';
      // rozmiar ustawiamy tylko, gdy nikt (CSS strony) go nie narzucił; proporcje zachowuje object-fit
      const cs = window.getComputedStyle ? getComputedStyle(c) : null;
      const unstyled = !c.style.width && (!cs || cs.width === '320px' || cs.width === 'auto');
      if (this.opts.scale && unstyled) {
        c.style.width = (320 * this.opts.scale) + 'px';
        c.style.height = (200 * this.opts.scale) + 'px';
      }
      if (!c.style.objectFit) c.style.objectFit = 'contain';
      if (!c.hasAttribute('tabindex')) c.tabIndex = 0;
      this.ctx = c.getContext('2d');
      this.image = this.ctx.createImageData(320, 200);
      const onKey = (e) => this.onKey(e);
      c.addEventListener('keydown', onKey);
      this._listeners.push([c, 'keydown', onKey]);
    }

    on(el, ev, fn) { el.addEventListener(ev, fn); this._listeners.push([el, ev, fn]); }

    buildControls() {
      const bar = document.createElement('div');
      bar.className = 'td2-preview-controls';
      // w kontenerze o stałej wysokości (canvas 100 %) pasek leży na dole obrazu, inaczej pod nim
      const parent = this.canvas.parentElement;
      const overlay = parent && getComputedStyle(parent).position !== 'static'
        && this.canvas.getBoundingClientRect().height >= parent.getBoundingClientRect().height - 2;
      bar.style.cssText = 'display:flex;gap:8px;align-items:center;font:12px sans-serif;color:#ddd;'
        + (overlay ? 'position:absolute;left:0;right:0;bottom:0;padding:2px 6px;background:rgba(0,0,0,.55);'
                   : 'margin-top:4px;max-width:' + (this.canvas.style.width || '100%') + ';');
      const play = document.createElement('button');
      play.type = 'button'; play.textContent = '▶';
      play.title = T('preview.play', null, 'Automatyczna jazda (spacja)');
      const slider = document.createElement('input');
      slider.type = 'range'; slider.min = '0'; slider.max = String(Math.max(0, this.stage.length - 1));
      slider.value = String(this.unit); slider.style.flex = '1';
      slider.title = T('preview.slider', null, 'Pozycja na trasie (jednostki drogi; ↑/↓, PgUp/PgDn)');
      const label = document.createElement('span');
      label.style.minWidth = '170px';
      bar.append(play, slider, label);
      this.canvas.insertAdjacentElement('afterend', bar);
      this.bar = bar; this.slider = slider; this.label = label; this.playBtn = play;
      this.on(slider, 'input', () => { this.setUnit(+slider.value); });
      this.on(play, 'click', () => { if (this.playing) this.stop(); else this.play(); this.canvas.focus(); });
    }

    onKey(e) {
      const L = this.stage.length;
      let u = this.unit, handled = true;
      switch (e.key) {
        case 'ArrowUp': u += 1; break;
        case 'ArrowDown': u -= 1; break;
        case 'PageUp': u += 20; break;
        case 'PageDown': u -= 20; break;
        case 'Home': u = 0; break;
        case 'End': u = Math.max(0, this.stage.finish); break;
        case 'ArrowLeft': this.setLateral(this.lateral - 20); break;
        case 'ArrowRight': this.setLateral(this.lateral + 20); break;
        case ' ': if (this.playing) this.stop(); else this.play(); break;
        default: handled = false;
      }
      if (!handled) return;
      e.preventDefault();
      if (u !== this.unit) this.setUnit(Math.max(0, Math.min(L - 1, u)));
    }

    setUnit(u) {
      this.unit = Math.max(0, Math.min(this.stage.length - 1, u | 0));
      this.render();
      if (this.opts.onUnit) this.opts.onUnit(this.unit);
    }
    getUnit() { return this.unit; }
    setLateral(x) { this.lateral = Math.max(-1000, Math.min(1000, x | 0)); this.render(); }

    play(mph) {
      this.mph = mph || this.mph || 60;
      this.playing = true;
      if (this.playBtn) this.playBtn.textContent = '❚❚';
      let last = performance.now(), acc = 0;
      const tick = (now) => {
        if (!this.playing) return;
        acc += (now - last) / 1000 * this.mph * 420 / 3600;   // 420 jednostek na milę
        last = now;
        if (acc >= 1) {
          const n = Math.floor(acc); acc -= n;
          if (this.unit + n >= this.stage.length - 1) { this.setUnit(this.stage.length - 1); this.stop(); return; }
          this.setUnit(this.unit + n);
        }
        this._raf = requestAnimationFrame(tick);
      };
      this._raf = requestAnimationFrame(tick);
    }
    stop() {
      this.playing = false;
      if (this._raf) cancelAnimationFrame(this._raf);
      this._raf = 0;
      if (this.playBtn) this.playBtn.textContent = '▶';
    }

    render() {
      const buf = this.renderer.renderFrame(this.stage, this.unit, this.lateral, this.opts);
      if (this.ctx) {
        this.renderer.toRGBA(buf, this.image.data);
        this.ctx.putImageData(this.image, 0, 0);
      }
      if (this.slider && +this.slider.value !== this.unit) this.slider.value = String(this.unit);
      if (this.label) {
        const miles = (this.unit / 420).toFixed(2);
        const rec = this.stage.byte(this.unit + 1) & 0x7F;
        const last = this.stage.length - 1;
        this.label.textContent = T('preview.label', { unit: this.unit, last, mi: miles, rec },
          'jednostka ' + this.unit + ' / ' + last + ' · ' + miles + ' mili · rekord ' + rec);
      }
      return buf;
    }

    update(stageJson, unit, sgn) {
      if (!this.renderer) {                   // zasoby jeszcze się wczytują – zastosujemy po wczytaniu
        this._pending = Object.assign(this._pending || {}, stageJson ? { stage: stageJson } : {},
          unit !== undefined && unit !== null ? { unit } : {}, sgn !== undefined ? { sgn } : {});
        return null;
      }
      if (sgn !== undefined) this.setSigns(sgn);
      if (stageJson) this.setStage(stageJson);
      if (unit !== undefined && unit !== null) this.unit = Math.max(0, Math.min(this.stage.length - 1, unit | 0));
      else this.unit = Math.min(this.unit, this.stage.length - 1);
      return this.render();
    }

    info() {
      const l = this.renderer.last;
      return l ? { unit: l.unit, lateral: l.lateral, startFlags: l.F.startFlags, median: l.F.median,
                   tunnelStyle: l.F.tunnelStyle, noBackdrop: l.F.noBackdrop, topSy: l.front.S.top_sy } : null;
    }

    toBlob() {
      return new Promise((res) => this.canvas.toBlob(res, 'image/png'));
    }

    destroy() {
      this._destroyed = true;
      this.stop();
      for (const [el, ev, fn] of this._listeners) el.removeEventListener(ev, fn);
      this._listeners = [];
      if (this.bar) this.bar.remove();
      this.bar = this.slider = this.label = this.playBtn = null;
    }
  }

  let current = null;
  const api = {
    create(canvas, stageJson, assets, opts) { return new Preview(canvas, opts).load(stageJson, assets); },
    mount(canvas, stageJson, assets, opts) {
      if (current) current.destroy();
      current = new Preview(canvas, opts);
      return current.load(stageJson, assets).catch((e) => {
        console.warn('TD2Preview:', e);
        const ctx = canvas.getContext && canvas.getContext('2d');
        if (ctx) { canvas.width = 320; canvas.height = 200; ctx.fillStyle = '#000'; ctx.fillRect(0, 0, 320, 200);
                   ctx.fillStyle = '#f55'; ctx.font = '10px sans-serif'; ctx.fillText(T('preview.error', { msg: e.message }, 'Podgląd: ' + e.message), 6, 100); }
        throw e;
      });
    },
    // update(stageJson|null, unitIndex?, sgnJson?) – sgnJson = SignFile.to_json() (opcjonalnie)
    update(stageJson, unitIndex, sgn) { return current ? current.update(stageJson, unitIndex, sgn) : null; },
    destroy() { if (current) current.destroy(); current = null; },
    get instance() { return current; },
    // dla testów / porównań: render bez canvasa
    Renderer, StageData,
  };
  window.TD2Preview = api;
})();

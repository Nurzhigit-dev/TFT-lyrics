// Lyrics Display control panel. Talks to the PC app: live state over /api/events,
// actions with POST /api/do. No libraries, works offline.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

let S = null;                       // latest state from the app
let L = { ver: -1, id: 0, kind: null, lines: [] };   // lyric lines: [start_ms, text, end_ms]
let skew = 0;                       // Date.now() minus the app's clock
let pending = 0;                    // timing shift being dragged on the strip, not sent yet (ms)
let lineEls = [];
let curIdx = -2;
let clickMode = "seek";
let flashAt = 0;
let editorText = "";

// ---------------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------------
function fmt(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`
                   : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
function seconds(ms) { return (Math.abs(ms) / 1000).toFixed(2).replace(/\.?0+$/, "") + " s"; }
function shiftText(ms, none = "original timing") {
  return Math.abs(ms) < 1 ? none : `${seconds(ms)} ${ms > 0 ? "earlier" : "later"}`;
}
function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
function lrcTime(ms) {
  ms = Math.max(0, Math.round(ms));
  return `${String(Math.floor(ms / 60000)).padStart(2, "0")}:${String(Math.floor(ms / 1000) % 60).padStart(2, "0")}.${String(Math.floor(ms % 1000 / 10)).padStart(2, "0")}`;
}

async function api(action, params = {}) {
  const r = await fetch("/api/do", { method: "POST", headers: { "Content-Type": "application/json" },
                                     body: JSON.stringify({ action, ...params }) });
  const j = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
  if (!j.ok) throw new Error(j.error || "That didn't work");
  return j;
}
async function act(action, params, okMsg) {
  try {
    const r = await api(action, params);
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) {
    toast(e.message, true);
    return null;
  }
}
let toastTimer = 0;
function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("bad", bad);
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), bad ? 4200 : 2200);
}

// ---------------------------------------------------------------------------------
// time: where is the song, where are the lyrics
// ---------------------------------------------------------------------------------
function posNow() {
  if (!S || !S.track) return 0;
  const p = S.pos;
  let ms = p.ms + (p.playing ? (Date.now() - skew - p.at) * (p.rate || 1) : 0);
  if (S.track.dur) ms = Math.min(ms, S.track.dur);
  return Math.max(0, ms);
}
function totalOffset() { return S ? S.offset.total + pending : 0; }
function effNow() { return posNow() + totalOffset(); }
function lineAt(t) {               // last line that started at or before t (-1 before the first)
  let lo = 0, hi = L.lines.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (L.lines[mid][0] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}
function tapTarget(eff) {          // the sung line whose start is closest to now (what Space syncs to)
  let best = -1, bestD = Infinity;
  const i = lineAt(eff);
  for (let k = Math.max(0, i - 1); k < Math.min(L.lines.length, i + 4); k++) {
    if (!L.lines[k][1]) continue;
    const d = Math.abs(L.lines[k][0] - eff);
    if (d < bestD) { best = k; bestD = d; }
  }
  return best;
}

// ---------------------------------------------------------------------------------
// live updates
// ---------------------------------------------------------------------------------
function connect() {
  const es = new EventSource("/api/events");
  es.addEventListener("state", (e) => onState(JSON.parse(e.data)));
  es.addEventListener("lyrics", (e) => onLyrics(JSON.parse(e.data)));
  es.addEventListener("logs", (e) => renderLogs(JSON.parse(e.data)));
  es.addEventListener("log", (e) => appendLog(JSON.parse(e.data)));
  es.onopen = () => { $("#offline").hidden = true; };
  es.onerror = () => { $("#offline").hidden = false; };
}

function onState(s) {
  skew = Date.now() - s.now;
  const prevTrack = S && S.track ? S.track.id : null;
  const prevArt = S && S.track ? S.track.art : null;
  S = s;
  if ((s.track ? s.track.id : null) !== prevTrack) { $("#search").hidden = true; $("#results").textContent = ""; }
  if ((s.track ? s.track.art : null) !== prevArt) setCover();
  renderTrack();
  renderDevice();
  renderTiming();
  renderSource();
  renderSettings();
  renderPlayers();
  renderFacts();
  renderLyricsState();
}

function onLyrics(l) {
  L = l;
  buildLyrics();
  renderLyricsState();
}

// ---------------------------------------------------------------------------------
// now playing
// ---------------------------------------------------------------------------------
function setAccent(hex) {
  const root = document.documentElement.style;
  if (!hex) { root.removeProperty("--accent"); root.removeProperty("--on-accent"); return; }
  const n = parseInt(hex.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  const lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  root.setProperty("--accent", hex);
  root.setProperty("--on-accent", lum > 0.55 ? "#0d0e15" : "#ffffff");
}

let ambFront = "#ambA";
function setCover() {
  const t = S && S.track;
  const img = $("#cover");
  if (!t || !t.art) {
    img.removeAttribute("src");
    img.hidden = true;
    $("#coverEmpty").hidden = false;
    $$(".ambient img").forEach((i) => i.classList.remove("on"));
    setAccent(null);
    return;
  }
  const url = `/api/art?h=${t.art}`;
  img.src = url;
  img.hidden = false;
  $("#coverEmpty").hidden = true;
  setAccent(t.accent);
  const back = ambFront === "#ambA" ? "#ambB" : "#ambA";
  const b = $(back);
  b.onload = () => { b.classList.add("on"); $(ambFront).classList.remove("on"); ambFront = back; };
  b.src = url;
}

function renderTrack() {
  const t = S.track;
  $("#title").textContent = t ? t.show_title || t.title || "Unknown title" : "Nothing is playing";
  $("#artist").textContent = t ? [t.show_artist || t.artist, t.album].filter(Boolean).join(" · ") || " "
                               : "Start a song in Spotify, YouTube or any player — it shows up here and on the screen.";
  $("#appName").textContent = t ? `${t.app}${S.idle ? " · screen shows the clock" : ""}` : " ";
  document.title = t ? `${t.show_title} — Lyrics Display` : "Lyrics Display";
  const can = (t && t.can) || {};
  $("#prev").disabled = !can.prev;
  $("#next").disabled = !can.next;
  $("#play").disabled = !can.toggle;
  $("#playIcon").innerHTML = S.pos.playing ? '<path d="M7 5h4v14H7zM13 5h4v14h-4z"/>' : '<path d="M8 5v14l11-7z"/>';
  $("#play").setAttribute("aria-label", S.pos.playing ? "Pause" : "Play");
  $("#tDur").textContent = t && t.dur ? fmt(t.dur) : "--:--";
  if (!t) setCover();
}

function renderDevice() {
  const d = S.device, chip = $("#devChip");
  chip.classList.toggle("is-up", d.up && d.fw >= 2);
  chip.classList.toggle("is-old", d.up && d.fw < 2);
  $("#devText").textContent =
    d.kind === "console" ? "No screen (console mode)" :
    d.kind === "fake" ? "Simulated screen" :
    !d.up ? "Screen not connected" :
    d.fw < 2 ? `Screen on ${d.port} · update its firmware` : `Screen on ${d.port}`;
  const v2 = d.up && d.fw >= 2;
  $$("#screenSeg button").forEach((b) => {
    b.disabled = !v2;
    b.setAttribute("aria-checked", String(v2 && (S.screen === b.dataset.screen || (b.dataset.screen === "auto" && S.screen === "test"))));
  });
}

// ---------------------------------------------------------------------------------
// lyrics
// ---------------------------------------------------------------------------------
function buildLyrics() {
  const inner = $("#lyricsInner");
  inner.textContent = "";
  lineEls = L.lines.map(([ms, text], i) => {
    const d = document.createElement("div");
    d.className = text ? "line" : "line gap";
    d.dataset.i = i;
    if (text) {
      const sp = document.createElement("span");
      sp.className = "txt";
      sp.textContent = text;
      d.append(sp);
    } else {
      d.innerHTML = '<span class="dots"><i></i><i></i><i></i></span>';
    }
    inner.append(d);
    return d;
  });
  curIdx = -2;
  inner.style.transform = "translateY(0)";
}

function renderLyricsState() {
  const empty = $("#lyricsEmpty"), t = S && S.track;
  const kind = S ? S.lyrics.kind : null;
  let msg = "";
  if (!S) msg = "<b>Connecting…</b>";
  else if (!t) msg = "<b>Nothing is playing</b>Lyrics show up here as soon as a song starts.";
  else if (kind === "load" || (S.lyrics.searching && !L.lines.length)) msg = "<b>Looking for lyrics…</b>";
  else if (kind === "none") msg = "<b>No lyrics for this song yet</b>Choose a version or paste them in the Lyrics tab.";
  else if (kind === "inst") msg = "<b>Instrumental</b>";
  empty.innerHTML = msg;
  empty.hidden = !msg;
  $("#lyricsInner").hidden = !!msg;
  $("#lyrState").textContent = kind === "plain" ? "not synced — the timing is a guess" : kind === "sync" ? "" : "";
  const box = $("#lyrics");
  box.classList.toggle("align-left", !!(S && S.settings.display.align === "left"));
  box.classList.toggle("paused", !!(S && !S.pos.playing));
}

function setCurrent(i) {
  if (curIdx >= 0 && lineEls[curIdx]) lineEls[curIdx].classList.remove("cur");
  lineEls.forEach((el, k) => el.classList.toggle("past", k < i));
  curIdx = i;
  const el = lineEls[Math.max(0, i)];
  if (i >= 0 && el) el.classList.add("cur");
  if (!el) return;
  const box = $("#lyrics");
  const y = el.offsetTop + el.offsetHeight / 2 - box.clientHeight * 0.4;
  $("#lyricsInner").style.transform = `translateY(${-Math.max(0, y)}px)`;
}

function onLineClick(e) {
  const el = e.target.closest(".line");
  if (!el || !S || !S.track) return;
  const i = +el.dataset.i, line = L.lines[i];
  if (!line) return;
  if (clickMode === "seek" && S.track.can.seek) {
    act("player", { cmd: "seek", ms: Math.max(0, Math.round(line[0] - S.offset.total - 400)) });
  } else if (line[1]) {
    flashAt = performance.now();
    act("sync", { line: i });
  }
}

// ---------------------------------------------------------------------------------
// timing
// ---------------------------------------------------------------------------------
function renderTiming() {
  const o = S.offset, t = S.track;
  const song = o.song + o.transient;
  $("#readout").textContent = t ? (song ? `Lyrics ${shiftText(song)}` : "Original timing") : "—";
  const bits = [];
  if (o.global) bits.push(`every song: ${shiftText(o.global)}`);
  if (o.cli) bits.push(`start.bat: ${shiftText(o.cli)}`);
  if (t && !o.saved) bits.push("this player doesn't report the position, so this isn't saved");
  else if (t && song) bits.push("saved for this song");
  $("#readoutSub").textContent = bits.join(" · ");
  $("#resetTiming").hidden = !(t && song);
  const has = !!(t && L.lines.length);
  $$(".sync .nudge, #tap").forEach((b) => (b.disabled = !has));
  $("#globalVal").textContent = shiftText(S.settings.global_offset_ms, "no shift");
}

function nudge(ms) {
  if (!S || !S.track) return;
  S.offset.total += ms;           // move right away; the app confirms a moment later
  if (S.offset.saved) S.offset.song += ms; else S.offset.transient += ms;
  renderTiming();
  act("nudge", { ms });
}

function tap() {
  if (!S || !S.track || !L.lines.length) return;
  flashAt = performance.now();
  const b = $("#tap");
  b.classList.add("flash");
  setTimeout(() => b.classList.remove("flash"), 120);
  act("sync", {});
}

// The strip: lyric lines slide past a fixed "now" line. Drag them sideways (or scroll) to
// move the lyrics against the song.
const strip = $("#strip");
const pxPerMs = () => (strip.clientWidth < 520 ? 0.05 : 0.075);
let drag = null, wheelTimer = 0;

function commitPending() {
  const d = Math.round(pending / 10) * 10;
  pending = 0;
  if (d) nudge(d);
}
strip.addEventListener("pointerdown", (e) => {
  if (!S || !S.track) return;
  drag = { x: e.clientX, base: pending, moved: false };
  strip.setPointerCapture(e.pointerId);
});
strip.addEventListener("pointermove", (e) => {
  if (!drag) return;
  const dx = e.clientX - drag.x;
  if (Math.abs(dx) > 3) drag.moved = true;
  pending = drag.base - dx / pxPerMs();
});
const endDrag = () => { if (!drag) return; const moved = drag.moved; drag = null; if (moved) commitPending(); };
strip.addEventListener("pointerup", endDrag);
strip.addEventListener("pointercancel", endDrag);
strip.addEventListener("wheel", (e) => {
  if (!S || !S.track) return;
  e.preventDefault();
  const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? -e.deltaX : -e.deltaY;
  pending += d > 0 ? 50 : -50;
  clearTimeout(wheelTimer);
  wheelTimer = setTimeout(commitPending, 450);
}, { passive: false });

function roundRect(ctx, x, y, w, h, r) {
  r = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function drawStrip(pos, eff) {
  const dpr = window.devicePixelRatio || 1, w = strip.clientWidth, h = strip.clientHeight;
  if (!w) return;
  if (strip.width !== Math.round(w * dpr) || strip.height !== Math.round(h * dpr)) {
    strip.width = Math.round(w * dpr);
    strip.height = Math.round(h * dpr);
  }
  const ctx = strip.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const css = getComputedStyle(document.documentElement);
  const accent = css.getPropertyValue("--accent").trim() || "#8b5cf6";
  const onAccent = css.getPropertyValue("--on-accent").trim() || "#0d0e15";
  const k = pxPerMs(), playX = Math.round(w * 0.3);
  const laneY = 40, laneH = 34;

  // ruler in song time (it doesn't move when you shift the lyrics)
  ctx.font = "500 11px Bahnschrift, 'Segoe UI', sans-serif";
  ctx.textBaseline = "alphabetic";
  const t0 = pos - playX / k, t1 = pos + (w - playX) / k;
  for (let s = Math.ceil(t0 / 1000) * 1000; s <= t1; s += 1000) {
    const x = Math.round(playX + (s - pos) * k) + 0.5;
    const major = s % 5000 === 0;
    ctx.fillStyle = major ? "rgba(242,243,248,.32)" : "rgba(242,243,248,.12)";
    ctx.fillRect(x - 0.5, 0, 1, major ? 12 : 6);
    if (major && s >= 0) { ctx.fillStyle = "rgba(242,243,248,.45)"; ctx.fillText(fmt(s), x + 4, 13); }
  }

  if (S && S.track && L.lines.length) {
    const cur = lineAt(eff);
    ctx.font = "600 13px 'Noto Sans Local', 'Segoe UI', sans-serif";
    ctx.textBaseline = "middle";
    for (let i = 0; i < L.lines.length; i++) {
      const [ms, text, end] = L.lines[i];
      const next = i + 1 < L.lines.length ? L.lines[i + 1][0] : end;
      const xs = playX + (ms - eff) * k;
      const xe = playX + (Math.max(end, ms + 400) - eff) * k;
      if (xs > w) break;
      if (Math.max(xe, playX + (next - eff) * k) < 0) continue;
      if (!text) {                                   // instrumental gap: dotted
        ctx.fillStyle = "rgba(242,243,248,.18)";
        for (let x = xs + 6; x < playX + (next - eff) * k - 6; x += 9) ctx.fillRect(x, laneY + laneH / 2 - 1, 3, 3);
        continue;
      }
      const isCur = i === cur, past = i < cur;
      roundRect(ctx, xs, laneY, Math.max(8, xe - xs), laneH, 8);
      ctx.fillStyle = isCur ? accent : past ? "rgba(242,243,248,.06)" : "rgba(242,243,248,.13)";
      ctx.fill();
      ctx.fillStyle = "rgba(242,243,248,.5)";        // start mark
      if (!isCur) ctx.fillRect(xs, laneY, 2, laneH);
      ctx.save();
      ctx.beginPath();
      ctx.rect(xs + 8, laneY, Math.max(0, xe - xs - 14), laneH);
      ctx.clip();
      ctx.fillStyle = isCur ? onAccent : past ? "rgba(242,243,248,.35)" : "rgba(242,243,248,.8)";
      ctx.fillText(text, xs + 10, laneY + laneH / 2 + 1);
      ctx.restore();
    }
  }

  // the "now" line
  const since = performance.now() - flashAt;
  if (since < 600) {
    ctx.strokeStyle = accent;
    ctx.globalAlpha = 1 - since / 600;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(playX, laneY + laneH / 2, 10 + since / 12, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = 1;
  }
  ctx.fillStyle = accent;
  ctx.fillRect(playX - 1, 18, 2, h - 26);
  ctx.beginPath();
  ctx.moveTo(playX - 5, 18); ctx.lineTo(playX + 5, 18); ctx.lineTo(playX, 24); ctx.closePath();
  ctx.fill();
  ctx.font = "600 10px Bahnschrift, 'Segoe UI', sans-serif";
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "rgba(242,243,248,.55)";
  ctx.fillText("NOW", playX + 7, h - 9);

  if (Math.abs(pending) >= 10) {                     // while dragging: what you'll get
    const total = (S.offset.song + S.offset.transient + pending);
    const label = total ? `lyrics ${shiftText(total)}` : "original timing";
    ctx.font = "600 13px Bahnschrift, 'Segoe UI', sans-serif";
    const tw = ctx.measureText(label).width + 20;
    const bx = clamp(playX - tw / 2, 6, w - tw - 6);
    roundRect(ctx, bx, h - 30, tw, 22, 11);
    ctx.fillStyle = "rgba(242,243,248,.95)";
    ctx.fill();
    ctx.fillStyle = "#0d0e15";
    ctx.textBaseline = "middle";
    ctx.fillText(label, bx + 10, h - 19);
  }
}

// ---------------------------------------------------------------------------------
// the animation loop
// ---------------------------------------------------------------------------------
let lastTap = -2;
function frame() {
  requestAnimationFrame(frame);
  if (!S) return;
  const pos = posNow(), eff = effNow();
  const t = S.track;
  $("#tCur").textContent = t ? fmt(pos) : "0:00";
  $("#barFill").style.width = t && t.dur ? `${clamp(pos / t.dur, 0, 1) * 100}%` : "0%";
  if (L.lines.length && t && L.id === t.id) {
    const i = lineAt(eff + 120);           // a hair early, like the screen
    if (i !== curIdx) setCurrent(i);
    if (i >= 0) {
      const [ms, text, end] = L.lines[i];
      const el = lineEls[i];
      if (text) {
        const fill = S.settings.display.karaoke && end > ms ? clamp((eff - ms) / (end - ms), 0, 1) : 1;
        el.style.setProperty("--fill", `${(fill * 100).toFixed(1)}%`);
      } else {
        const next = i + 1 < L.lines.length ? L.lines[i + 1][0] : end;
        const p = clamp((eff - ms) / Math.max(1, next - ms), 0, 1);
        $$(".dots i", el).forEach((d, k) => d.classList.toggle("on", p * 3 > k + 0.15));
      }
    }
    const tt = tapTarget(eff);
    if (tt !== lastTap) { lastTap = tt; $("#tapLine").textContent = tt >= 0 ? L.lines[tt][1] : "—"; }
  } else if (lastTap !== -1) {
    lastTap = -1;
    $("#tapLine").textContent = "—";
  }
  drawStrip(pos, eff);
}

// ---------------------------------------------------------------------------------
// the side rail: lyrics source
// ---------------------------------------------------------------------------------
function renderSource() {
  const t = S.track, ly = S.lyrics;
  const badge = $("#kindBadge");
  const names = { sync: "Synced", plain: "Not synced", inst: "Instrumental", none: "No lyrics", load: "Searching" };
  badge.textContent = t ? names[ly.kind] || "—" : "—";
  badge.className = "badge" + (ly.kind === "sync" ? " is-sync" : ly.kind === "plain" || ly.kind === "none" ? " is-warn" : "");
  $("#sourceText").textContent = t ? (ly.kind === "load" ? "Looking on LRCLIB…" : ly.source || "—") : "Nothing is playing.";
  let hint = "";
  if (t) {
    if (ly.origin === "file") hint = "From your file in pc\\lyrics — it wins over anything downloaded.";
    else if (ly.origin === "pinned") hint = "You picked this version for this song.";
    else if (ly.kind === "sync") hint = "Found on LRCLIB. Wrong song or a different version? Choose another one.";
    else if (ly.kind === "plain") hint = "Only unsynced lyrics exist, so the scrolling is a guess. Open Edit lyrics → Sync by tapping to time them yourself.";
    else if (ly.kind === "none") hint = "Nobody has added this song to LRCLIB yet. Paste the lyrics with Edit lyrics.";
  }
  $("#sourceHint").textContent = hint;
  $("#sourceHint").hidden = !hint;
  ["#btnChoose", "#btnEdit", "#btnReload", "#btnNone"].forEach((id) => ($(id).disabled = !t));
  $("#btnDeleteFile").hidden = !(t && ly.origin === "file");
}

async function runSearch(q) {
  const list = $("#results");
  list.innerHTML = '<li class="muted small">Searching LRCLIB…</li>';
  const r = await act("lyrics_search", q ? { q } : {});
  if (!r) { list.textContent = ""; return; }
  list.textContent = "";
  if (!r.results.length) { list.innerHTML = '<li class="muted small">Nothing found. Try fewer words, or just the song title.</li>'; return; }
  for (const c of r.results) {
    const li = document.createElement("li");
    li.className = "result";
    const diff = r.dur && c.dur ? Math.round(c.dur - r.dur) : null;
    const lenChip = diff === null ? "" : Math.abs(diff) <= 2 ? '<span class="chip chip--ok">same length</span>'
      : `<span class="chip chip--warn">${Math.abs(diff)} s ${diff > 0 ? "longer" : "shorter"}</span>`;
    const kind = { sync: "synced", plain: "not synced", inst: "instrumental", none: "empty" }[c.kind];
    li.innerHTML = `<div class="result-top"><div class="result-name"><div class="result-title"></div><div class="result-sub"></div></div>
      <button type="button" class="btn btn--small btn--accent">Use this</button></div>
      <div class="chips"><span class="chip">${kind}</span>${lenChip}<span class="chip">#${c.id}</span></div>
      <div class="result-preview"></div>`;
    $(".result-title", li).textContent = c.title;
    $(".result-sub", li).textContent = [c.artist, c.album, c.dur ? fmt(c.dur * 1000) : ""].filter(Boolean).join(" · ");
    $(".result-preview", li).textContent = c.preview.join(" / ");
    $("button", li).addEventListener("click", async () => {
      if (await act("lyrics_choose", { id: c.id }, "Using this version from now on")) { $("#search").hidden = true; }
    });
    list.append(li);
  }
}

// ---------------------------------------------------------------------------------
// the side rail: settings
// ---------------------------------------------------------------------------------
function getSetting(key) {
  const [a, b] = key.split(".");
  return b ? S.settings[a][b] : S.settings[a];
}
function setSetting(key, value) {
  const [a, b] = key.split(".");
  const patch = b ? { [a]: { [b]: value } } : { [a]: value };
  if (b) S.settings[a][b] = value; else S.settings[a] = value;    // show it right away
  renderSettings();
  act("settings", { patch });
}
function renderSettings() {
  $$("[data-set]").forEach((el) => {
    const v = getSetting(el.dataset.set);
    if (el.matches("input[type=checkbox]")) el.checked = el.dataset.on ? String(v) === el.dataset.on : !!v;
    else if (el.matches("select")) { if (document.activeElement !== el) el.value = String(v); }
    else el.setAttribute("aria-checked", String(String(v) === el.dataset.value));
  });
  $("#startup").checked = !!S.startup;
  const v2 = S.device.up && S.device.fw >= 2;
  $("#btnTest").disabled = !v2;
  $$('#clickSeg button').forEach((b) => b.setAttribute("aria-checked", String(b.dataset.click === clickMode)));
  $("#syncHint").hidden = clickMode !== "sync";
}

function renderPlayers() {
  const ul = $("#players"), follow = S.settings.follow;
  const ignore = S.settings.ignore.map((x) => x.toLowerCase());
  const rows = [{ sid: "auto", app: "Automatic", note: "follow whatever you play — recommended" }, ...S.sessions];
  const sig = JSON.stringify([rows.map((r) => [r.sid, r.title, r.status, r.followed]), follow, ignore]);
  if (ul.dataset.sig === sig) return;
  ul.dataset.sig = sig;
  ul.textContent = "";
  for (const r of rows) {
    const li = document.createElement("li");
    const ignored = r.sid !== "auto" && ignore.some((i) => (r.sid + " " + r.app).toLowerCase().includes(i));
    li.className = "player" + (r.followed ? " is-followed" : "");
    li.innerHTML = `<input type="radio" name="follow"><span class="player-name"></span><span class="player-side"></span><span class="player-song"></span>`;
    const radio = $("input", li);
    radio.checked = follow === r.sid;
    radio.setAttribute("aria-label", `Follow ${r.app}`);
    radio.addEventListener("change", () => act("follow", { sid: r.sid }));
    $(".player-name", li).textContent = r.app;
    const side = $(".player-side", li);
    if (r.sid === "auto") {
      $(".player-song", li).textContent = r.note;
    } else {
      $(".player-song", li).textContent = [r.title, r.artist].filter(Boolean).join(" — ") || "nothing loaded";
      const chips = [];
      chips.push(`<span class="chip ${r.status === "playing" ? "chip--ok" : ""}">${r.status}</span>`);
      if (!r.song) chips.push('<span class="chip chip--warn">long video</span>');
      side.innerHTML = chips.join("");
      const ig = document.createElement("button");
      ig.type = "button";
      ig.className = "link";
      ig.textContent = ignored ? "Unignore" : "Ignore";
      ig.addEventListener("click", () => act("ignore", { name: r.app, on: !ignored }));
      side.append(ig);
    }
    ul.append(li);
  }
  if (follow !== "auto" && !S.sessions.some((s) => s.sid === follow)) {
    const li = document.createElement("li");
    li.className = "player is-followed";
    li.innerHTML = '<input type="radio" name="follow" checked><span class="player-name"></span><span></span><span class="player-song">not running right now</span>';
    $(".player-name", li).textContent = follow;
    ul.append(li);
  }
}

function renderFacts() {
  const d = S.device, st = d.status || {};
  const rows = [
    ["Connection", d.kind === "console" ? "console mode (no screen)" : d.kind === "fake" ? "simulated (no hardware)"
      : d.up ? `USB, ${d.port}` : "not connected"],
    ["Firmware", d.up ? `v${d.fw}${d.fw < 2 ? " — please update" : ""}` : "—"],
    ["Free memory", st.heap ? `${Math.round(st.heap / 1024)} KB` : "—"],
    ["Running for", st.up ? fmtUptime(st.up) : "—"],
    ["Panel address", S.urls.local + (S.urls.lan ? ` · ${S.urls.lan}` : "")],
  ];
  const dl = $("#facts");
  const sig = JSON.stringify(rows);
  if (dl.dataset.sig !== sig) {
    dl.dataset.sig = sig;
    dl.innerHTML = rows.map(() => "<dt></dt><dd></dd>").join("");
    $$("dt", dl).forEach((el, i) => (el.textContent = rows[i][0]));
    $$("dd", dl).forEach((el, i) => (el.textContent = rows[i][1]));
  }
  $("#btnReboot").disabled = !(d.up && d.fw >= 2);
  $("#btnReconnect").disabled = d.kind !== "usb";
  $("#lanNote").textContent = S.urls.lan ? `Phones and other computers on your Wi-Fi can open ${S.urls.lan}.`
    : "To use this panel from your phone, start the app with --lan (add it to start.bat).";
}
function fmtUptime(s) {
  return s >= 86400 ? `${Math.floor(s / 86400)} d ${Math.floor(s / 3600) % 24} h` : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s / 60) % 60} min`
    : `${Math.floor(s / 60)} min`;
}

function renderLogs(list) { $("#log").textContent = ""; list.forEach(appendLog); }
function appendLog(e) {
  const ol = $("#log");
  const near = ol.scrollHeight - ol.scrollTop - ol.clientHeight < 40;
  const li = document.createElement("li");
  li.className = `lv-${e.lv}`;
  li.innerHTML = "<time></time><span></span>";
  $("time", li).textContent = e.t;
  $("span", li).textContent = e.m;
  ol.append(li);
  while (ol.children.length > 250) ol.firstChild.remove();
  if (near) ol.scrollTop = ol.scrollHeight;
}

// ---------------------------------------------------------------------------------
// the lyrics editor
// ---------------------------------------------------------------------------------
const TS_RE = /\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]/g;
let tapState = null;   // { lines: [text], times: [ms|null], next: index }

async function openEditor(mode = "text") {
  if (!S || !S.track) return;
  const r = await act("lyrics_get");
  if (!r) return;
  editorText = r.text || "";
  $("#edText").value = editorText;
  $("#edTitle").textContent = `Lyrics — ${S.track.show_title}`;
  $("#edNote").textContent = r.origin === "file" ? "This song uses your own file. Saving overwrites it."
    : "Saving creates your own file in pc\\lyrics, which is used instead of LRCLIB from then on.";
  $("#edFile").textContent = `pc\\lyrics\\${r.file}`;
  setEditorMode(mode);
  $("#editor").showModal();
}

function setEditorMode(mode) {
  $$(".editor-modes button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
  if (mode === "tap") {
    const text = $("#edText").value;
    const lines = text.split(/\r?\n/).map((l) => l.replace(TS_RE, "").replace(/<[^>]*>/g, "").trim())
      .filter((l) => l && !/^\[[a-z]+:.*\]$/i.test(l));
    tapState = { lines, times: lines.map(() => null), next: 0 };
    renderTapper();
  } else if (tapState) {
    $("#edText").value = tapLrc();
    tapState = null;
  }
  $("#edText").hidden = mode === "tap";
  $("#tapper").hidden = mode !== "tap";
}

function tapLrc() {
  // lines get times in order, so everything from `next` on has none yet: keep them as plain text
  const out = tapState.lines.map((l, i) => (i < tapState.next ? `[${lrcTime(tapState.times[i])}] ${l}` : l));
  return out.join("\n") + "\n";
}

function renderTapper() {
  const ol = $("#tapLines");
  ol.textContent = "";
  tapState.lines.forEach((l, i) => {
    const li = document.createElement("li");
    li.className = tapState.times[i] !== null ? "done" : i === tapState.next ? "next" : "";
    li.innerHTML = "<time></time><span></span>";
    $("time", li).textContent = tapState.times[i] !== null ? lrcTime(tapState.times[i]) : "--:--.--";
    $("span", li).textContent = l;
    ol.append(li);
  });
  const nextEl = ol.children[tapState.next];
  if (nextEl) nextEl.scrollIntoView({ block: "center", behavior: "smooth" });
  $("#tapNow").disabled = tapState.next >= tapState.lines.length;
  $("#tapNow").textContent = tapState.next >= tapState.lines.length ? "All lines timed — save them" : "Next line starts now";
}

function tapNext() {
  if (!tapState || tapState.next >= tapState.lines.length || !S || !S.track) return;
  // the song's own time of what you hear now, minus a little reaction time
  const t = posNow() + S.settings.global_offset_ms + S.offset.cli - 100;
  tapState.times[tapState.next] = Math.max(0, t);
  tapState.next++;
  renderTapper();
}
function tapUndo() {
  if (!tapState || tapState.next === 0) return;
  tapState.next--;
  tapState.times[tapState.next] = null;
  renderTapper();
}

async function saveEditor() {
  const tapped = !!tapState;
  let text = tapped ? tapLrc() : $("#edText").value;
  if (tapped) {
    const missing = tapState.times.filter((x) => x === null).length;
    if (missing && !confirm(`${missing} line(s) have no time yet and won't show up. Save anyway?`)) return;
  }
  const r = await act("lyrics_save", { text });
  if (!r) return;
  if (tapped && S && S.track && (S.offset.song || S.offset.transient)) await act("reset_timing");
  tapState = null;
  $("#editor").close();
  toast(`Saved as ${r.file}`);
}

// ---------------------------------------------------------------------------------
// wiring
// ---------------------------------------------------------------------------------
function openTab(name) {
  $$(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  $$(".tabpanel").forEach((p) => (p.hidden = p.id !== `tab-${name}`));
}

function wire() {
  $$(".tabs button").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));
  $("#devChip").addEventListener("click", () => { openTab("device"); $(".rail").scrollIntoView({ behavior: "smooth" }); });
  $$("#screenSeg button").forEach((b) => b.addEventListener("click", () => act("screen", { s: b.dataset.screen })));
  $("#prev").addEventListener("click", () => act("player", { cmd: "prev" }));
  $("#next").addEventListener("click", () => act("player", { cmd: "next" }));
  $("#play").addEventListener("click", () => act("player", { cmd: "toggle" }));
  $("#bar").addEventListener("click", (e) => {
    if (!S || !S.track || !S.track.dur || !S.track.can.seek) return;
    const r = e.currentTarget.getBoundingClientRect();
    act("player", { cmd: "seek", ms: Math.round(clamp((e.clientX - r.left) / r.width, 0, 1) * S.track.dur) });
  });
  $("#lyricsInner").addEventListener("click", onLineClick);
  try { clickMode = localStorage.getItem("clickMode") || "seek"; } catch (e) { /* private window */ }
  $$("#clickSeg button").forEach((b) => b.addEventListener("click", () => {
    clickMode = b.dataset.click;
    try { localStorage.setItem("clickMode", clickMode); } catch (e) { /* ignore */ }
    if (S) renderSettings();
  }));
  $$("[data-nudge]").forEach((b) => b.addEventListener("click", () => nudge(+b.dataset.nudge)));
  $("#tap").addEventListener("click", tap);
  $("#resetTiming").addEventListener("click", () => act("reset_timing"));
  $$("[data-global]").forEach((b) => b.addEventListener("click", () =>
    setSetting("global_offset_ms", S.settings.global_offset_ms + +b.dataset.global)));

  $$("[data-set]").forEach((el) => {
    const key = el.dataset.set;
    if (el.matches("input[type=checkbox]")) {
      el.addEventListener("change", () => setSetting(key, el.dataset.on ? +(el.checked ? el.dataset.on : el.dataset.off) : el.checked));
    } else if (el.matches("select")) {
      el.addEventListener("change", () => setSetting(key, "number" in el.dataset ? +el.value : el.value));
    } else {
      el.addEventListener("click", () => setSetting(key, el.dataset.value));
    }
  });
  $("#startup").addEventListener("change", (e) => act("startup", { on: e.target.checked },
    e.target.checked ? "Starts with Windows from now on" : "Won't start with Windows"));
  $("#btnTest").addEventListener("click", () => act("screen", { s: "test" }, "Colour test on the screen — each square should match its label"));
  $("#btnReconnect").addEventListener("click", () => act("device", { cmd: "reconnect" }));
  $("#btnReboot").addEventListener("click", () => act("device", { cmd: "reboot" }, "Restarting the screen…"));

  $("#btnChoose").addEventListener("click", () => {
    const s = $("#search");
    s.hidden = !s.hidden;
    if (!s.hidden) {
      $("#searchQ").value = S.track ? `${S.track.show_artist} ${S.track.show_title}`.trim() : "";
      runSearch(null);
    }
  });
  $("#searchForm").addEventListener("submit", (e) => { e.preventDefault(); runSearch($("#searchQ").value.trim()); });
  $("#btnReload").addEventListener("click", () => act("lyrics_reload", {}, "Looking for the lyrics again"));
  $("#btnNone").addEventListener("click", () => act("lyrics_none", {}, "Marked as a song without lyrics"));
  $("#btnDeleteFile").addEventListener("click", () => {
    if (confirm("Delete your lyrics file for this song? The app goes back to LRCLIB.")) act("lyrics_delete_file", {}, "File deleted");
  });
  $("#btnFolder").addEventListener("click", () => act("open_folder"));
  $("#btnEdit").addEventListener("click", () => openEditor(S && S.lyrics.kind === "plain" ? "tap" : "text"));

  $$(".editor-modes button").forEach((b) => b.addEventListener("click", () => setEditorMode(b.dataset.mode)));
  $("#edClose").addEventListener("click", () => $("#editor").close());
  $("#edCancel").addEventListener("click", () => $("#editor").close());
  $("#edSave").addEventListener("click", saveEditor);
  $("#editor").addEventListener("close", () => { tapState = null; });
  $("#tapNow").addEventListener("click", tapNext);
  $("#tapUndo").addEventListener("click", tapUndo);
  $("#tapRestart").addEventListener("click", () => { if (tapState) { tapState.times.fill(null); tapState.next = 0; renderTapper(); } });
  $("#tapSeek0").addEventListener("click", () => act("player", { cmd: "seek", ms: 0 }));

  document.addEventListener("keydown", (e) => {
    const editorOpen = $("#editor").open;
    if (editorOpen) {
      if (tapState && (e.code === "Space" || e.key === "Enter")) {
        e.preventDefault();
        if (!e.repeat) tapNext();
        if (document.activeElement && document.activeElement.matches("button")) document.activeElement.blur();
      } else if (tapState && e.key === "Backspace") { e.preventDefault(); tapUndo(); }
      return;
    }
    if (e.target.closest("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code === "Space") {
      e.preventDefault();
      if (!e.repeat) tap();
      if (document.activeElement && document.activeElement.matches("button")) document.activeElement.blur();
    }
    else if (e.key === "ArrowLeft") { e.preventDefault(); nudge(e.shiftKey ? 1000 : 100); }
    else if (e.key === "ArrowRight") { e.preventDefault(); nudge(e.shiftKey ? -1000 : -100); }
  });
  window.addEventListener("resize", () => { if (curIdx >= -1) { const i = curIdx; curIdx = -2; setCurrent(i); } });
}

wire();
connect();
requestAnimationFrame(frame);

// Everything that draws the screens: layout, lyrics, header, footer, clock, overlays.
#pragma once
#include <limits.h>
#include "gfx.h"
#include "model.h"
#include "src/fonts/font_lyrics.h"
#include "src/fonts/font_lyrics_l.h"
#include "src/fonts/font_title.h"
#include "src/fonts/font_small.h"
#include "src/fonts/font_clock.h"

namespace ui {
using namespace gfx;

Settings cfg;

// ---- Layout (landscape 320x240) --------------------------------------------------
// Full:        header (cover, title, artist) | lyrics | footer (time, progress bar)
// Lyrics only: lyrics over the whole screen, a thin progress line at the bottom
struct Metrics {
  int headerH, lyrY, lyrH, footY, footH;
  int rowH, rowBase, lineGap, anchorY, fadePx, padX, textW;
  const lgfx::IFont* font;
} M;

constexpr int ART_BIG = 96, ART_SMALL = 48;          // the PC sends ART_BIG; the header shows it halved
constexpr int HDR_ART_X = 9, HDR_ART_Y = 5, HDR_ART_R = 8;
constexpr int TITLE_X = HDR_ART_X + ART_SMALL + 11;
constexpr int MQ_BOX = W - 10 - TITLE_X;
// how bright text is: mix(background, white, k)
constexpr float K_PAST = 0.36f, K_FUTURE = 0.44f, K_UNSUNG = 0.62f;

void computeMetrics() {
  const bool full = cfg.layout == 0, large = cfg.size == 1;
  M.headerH = full ? 58 : 0;
  M.footH = full ? 26 : 4;
  M.footY = H - M.footH;
  M.lyrY = M.headerH;
  M.lyrH = M.footY - M.lyrY;
  M.font = large ? &fLyricsL : &fLyrics;
  M.rowH = large ? 35 : 28;
  M.rowBase = large ? 26 : 20;
  M.lineGap = large ? 10 : 8;
  M.anchorY = (int)(M.lyrH * 0.42f);
  M.fadePx = full ? 30 : 42;
  M.padX = cfg.align == 1 ? 16 : 14;
  M.textW = W - 2 * M.padX;
}

// ---- Theme ----------------------------------------------------------------------------
RGB accent{139, 92, 246};
RGB accentHi{170, 140, 255};   // brighter version for the progress bar

void setAccent(uint32_t acc) {
  accent = rgb(acc ? acc : DEFAULT_ACCENT);
  accentHi = accent;
  for (int i = 0; i < 6 && luma(accentHi) < 125; i++) accentHi = mix(accentHi, WHITE, 0.2f);
}

// Pick background colours from an accent colour so any cover art gives a dark, readable screen.
void accentGradient(RGB a) {
  float L = max(luma(a), 1.0f);
  float mx = max(1, max((int)a.r, max((int)a.g, (int)a.b)));
  setGradient(scale(a, min(46.0f / L, 88.0f / mx)), scale(a, min(9.0f / L, 20.0f / mx)));
}

void applyTrackTheme(uint32_t acc) {
  setAccent(acc);
  if (cfg.theme == 2) setBlack();
  else if (cfg.theme == 0 && bgImgOk) useImage();
  else accentGradient(accent);
}

void applyNeutralTheme() {     // clock, waiting: dark blue-grey, tinted by the last song
  if (cfg.theme == 2) { setBlack(); return; }
  setGradient(mix(RGB{24, 27, 38}, accent, 0.16f), RGB{6, 7, 11});
}

// ---- Cover art ----------------------------------------------------------------------
uint16_t artBig[ART_BIG * ART_BIG];
uint16_t artSmall[ART_SMALL * ART_SMALL];
bool hasArt = false;

void artReady() {   // halve the received cover for the header (2x2 average)
  for (int y = 0; y < ART_SMALL; y++)
    for (int x = 0; x < ART_SMALL; x++) {
      int r = 0, g = 0, b = 0;
      for (int k = 0; k < 4; k++) {
        RGB c = from565(artBig[(2 * y + (k >> 1)) * ART_BIG + 2 * x + (k & 1)]);
        r += c.r; g += c.g; b += c.b;
      }
      artSmall[y * ART_SMALL + x] = to565({uint8_t(r / 4), uint8_t(g / 4), uint8_t(b / 4)});
    }
  hasArt = true;
}

void coverOrPlaceholder(LGFX_Sprite& s, int oy, int sh, int x, int y, int size, int radius, bool big) {
  if (hasArt) {
    shadow(s, oy, sh, x, y, size, radius, big ? 12 : 5, big ? 0.6f : 0.4f);
    picture(s, oy, sh, x, y, size, big ? artBig : artSmall, radius);
  } else {
    RGB ph = mix(bgAt(y + size / 2), accent, 0.45f);
    s.fillSmoothRoundRect(x, y - oy, size, size, radius, u32(ph));
    noteIcon(s, x + size / 2, y + size / 2 - oy, size / 2, mix(ph, WHITE, 0.8f));
  }
}

// ---- Word wrapping ----------------------------------------------------------------
static int measure(const std::string& t, size_t off, size_t len) {
  char buf[400];
  len = min(len, sizeof(buf) - 1);
  memcpy(buf, t.data() + off, len);
  buf[len] = 0;
  return lcd.textWidth(buf, M.font);
}

static size_t utf8Len(unsigned char c) { return c < 0x80 ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : 4; }

static void wrapGreedy(const std::string& t, int maxW, std::vector<Row>& out) {
  size_t n = t.size(), i = 0;
  while (i < n) {
    while (i < n && t[i] == ' ') i++;
    if (i >= n) break;
    size_t start = i, fit = i;
    int fitW = 0;
    size_t j = i;
    while (j < n) {
      size_t k = j;
      while (k < n && t[k] == ' ') k++;
      size_t e = k;
      while (e < n && t[e] != ' ') e++;
      if (k >= n) break;
      int w = measure(t, start, e - start);
      if (w > maxW) break;
      fit = e; fitW = w; j = e;
    }
    if (fit == start) {  // one word wider than the screen: cut it
      char buf[400];
      size_t len = min(n - start, sizeof(buf) - 1);
      memcpy(buf, t.data() + start, len);
      buf[len] = 0;
      lcd.setFont(M.font);
      size_t cut = lcd.textLength(buf, maxW);
      if (cut == 0) cut = utf8Len((unsigned char)t[start]);
      fit = start + cut;
      fitW = measure(t, start, cut);
    }
    out.push_back({(uint16_t)start, (uint16_t)(fit - start), (int16_t)fitW});
    i = fit;
  }
}

// Wrap into as few rows as possible, then even the rows out ("balanced" wrapping)
// so a line never ends with a lonely word on its own row.
static void wrapBalanced(const std::string& t, std::vector<Row>& out) {
  std::vector<Row> best;
  wrapGreedy(t, M.textW, best);
  if (best.size() >= 2 && best.size() <= 5) {
    int total = 0;
    for (auto& r : best) total += r.w;
    int lo = total / (int)best.size(), hi = M.textW;
    std::vector<Row> tmp;
    while (lo < hi) {
      int mid = (lo + hi) / 2;
      tmp.clear();
      wrapGreedy(t, mid, tmp);
      if (tmp.size() <= best.size()) hi = mid; else lo = mid + 1;
    }
    tmp.clear();
    wrapGreedy(t, lo, tmp);
    if (tmp.size() == best.size()) best.swap(tmp);
  }
  out.insert(out.end(), best.begin(), best.end());
}

void layout(Track& tr) {
  tr.rows.clear();
  int y = 0;
  for (auto& L : tr.lines) {
    L.row0 = tr.rows.size();
    if (L.text.empty()) {
      L.nrows = 0;
      L.h = M.rowH;
    } else {
      wrapBalanced(L.text, tr.rows);
      L.nrows = min<size_t>(tr.rows.size() - L.row0, 255);
      L.h = L.nrows * M.rowH;
    }
    L.y = y;
    y += L.h + M.lineGap;
  }
  tr.docH = y;
}

// ---- Scroll animation ------------------------------------------------------------
// When the line changes, every line glides up; lines below the new one start a little
// later each, so the list moves like a soft wave instead of a block.
struct Scroll {
  int cur = -1, prev = -1;
  float from = 0, to = 0;      // document y shown at the anchor
  uint32_t start = 0;
  bool running = false, stagger = false;
  float t = 1;                 // 0..1 progress of the current transition (colours)
} scroll;

float targetTop(const Track& tr, int idx) {
  if (tr.lines.empty()) return 0;
  if (idx < 0) return tr.lines[0].y - M.anchorY - M.rowH;  // before the first line
  const Line& L = tr.lines[idx];
  return L.y + L.h * 0.5f - M.anchorY;
}

float lineTop(int i) {
  if (!scroll.running) return scroll.to;
  float el = millis() - scroll.start;
  float d = scroll.stagger ? constrain(i - scroll.cur + 1, 0, 4) * (float)SCROLL_STAGGER_MS : 0;
  return scroll.from + (scroll.to - scroll.from) * easeOut((el - d) / SCROLL_ANIM_MS);
}

void jumpTo(const Track& tr, int idx) {
  scroll.cur = idx;
  scroll.prev = -2;
  scroll.from = scroll.to = targetTop(tr, idx);
  scroll.running = false;
  scroll.t = 1;
}

void animateTo(const Track& tr, int idx) {
  if (idx == scroll.cur) return;
  float from = lineTop(idx);
  scroll.stagger = idx > scroll.cur;   // only when moving forward (no overlaps)
  scroll.prev = scroll.cur;
  scroll.cur = idx;
  scroll.from = from;
  scroll.to = targetTop(tr, idx);
  scroll.start = millis();
  scroll.running = true;
  scroll.t = 0;
}

// Returns true while something moved (the lyrics area needs a redraw).
bool stepScroll() {
  if (!scroll.running) return false;
  float el = millis() - scroll.start;
  scroll.t = clamp01(el / SCROLL_ANIM_MS);
  if (el >= SCROLL_ANIM_MS + 4 * SCROLL_STAGGER_MS) { scroll.running = false; scroll.t = 1; }
  return true;
}

// ---- Long titles scroll sideways -------------------------------------------------
struct Marquee {
  int textW = 0;
  uint32_t t0 = 0;
  int offset(int box) const {
    if (textW <= box) return 0;
    const uint32_t pause = 2500;
    const float speed = 26.0f;  // px per second
    int cycle = textW + 48;
    uint32_t cycleMs = pause + uint32_t(cycle * 1000.0f / speed);
    uint32_t m = (millis() - t0) % cycleMs;
    return m < pause ? 0 : int((m - pause) * speed / 1000.0f);
  }
  bool active(int box) const { return textW > box; }
} mqTitle, mqArtist;

// ---- Toast: a short message in a pill -------------------------------------------
struct Toast {
  char text[80] = "";
  uint32_t until = 0;
  int x = 0, y = 0, w = 0, h = 26;
  bool on = false;
} toast;

void showToast(const char* m, uint32_t ms, bool trackScreen) {
  strlcpy(toast.text, m, sizeof toast.text);
  toast.w = min(W - 16, textW(&fSmall, toast.text) + 30);
  toast.x = (W - toast.w) / 2;
  toast.y = trackScreen ? M.lyrY + M.lyrH - toast.h - 8 : H - toast.h - 14;
  toast.until = millis() + ms;
  toast.on = true;
}

bool toastVisible(uint32_t now) {
  if (toast.on && (int32_t)(now - toast.until) >= 0) toast.on = false;
  return toast.on;
}

void drawToast(LGFX_Sprite& s, int oy) {
  if (!toast.on) return;
  RGB fill = mix(bgAt(toast.y + toast.h / 2), RGB{10, 11, 16}, 0.8f);
  s.fillSmoothRoundRect(toast.x - 1, toast.y - 1 - oy, toast.w + 2, toast.h + 2, toast.h / 2 + 1, u32(mix(fill, WHITE, 0.18f)));
  s.fillSmoothRoundRect(toast.x, toast.y - oy, toast.w, toast.h, toast.h / 2, u32(fill));
  s.setClipRect(toast.x + 10, max(0, toast.y - oy), toast.w - 20, toast.h);
  text(s, &fSmall, toast.text, W / 2, toast.y + 17 - oy, WHITE, textdatum_t::baseline_center);
}

// ---- Header and footer -------------------------------------------------------------
void drawHeader(LGFX_Sprite& s, int oy, int sh, const Track& tr) {
  coverOrPlaceholder(s, oy, sh, HDR_ART_X, HDR_ART_Y, ART_SMALL, HDR_ART_R, false);
  clipTo(s, oy, sh, TITLE_X, 0, W - 10, M.headerH);
  const char* title = tr.title.empty() ? "Unknown title" : tr.title.c_str();
  int off = mqTitle.offset(MQ_BOX);
  text(s, &fTitle, title, TITLE_X - off, 26 - oy, WHITE);
  if (off > 0) text(s, &fTitle, title, TITLE_X - off + mqTitle.textW + 48, 26 - oy, WHITE);
  RGB ac = mix(bgAt(40), WHITE, 0.62f);
  off = mqArtist.offset(MQ_BOX);
  text(s, &fSmall, tr.artist.c_str(), TITLE_X - off, 45 - oy, ac);
  if (off > 0) text(s, &fSmall, tr.artist.c_str(), TITLE_X - off + mqArtist.textW + 48, 45 - oy, ac);
  s.setClipRect(0, 0, W, sh);
}

void fmtTime(int32_t ms, char* out, size_t n) {
  int32_t s = ms / 1000;
  if (s >= 3600) snprintf(out, n, "%d:%02d:%02d", int(s / 3600), int(s / 60 % 60), int(s % 60));
  else snprintf(out, n, "%d:%02d", int(s / 60), int(s % 60));
}

void drawFooter(LGFX_Sprite& s, int oy, const Track& tr, int32_t pos, bool playing) {
  if (cfg.layout == 1) {  // lyrics only: a thin progress line along the bottom edge
    int y = H - 3 - oy;
    s.fillRect(0, y, W, 3, u32(mix(bgAt(H - 2), WHITE, 0.12f)));
    if (tr.durMs > 0) s.fillRect(0, y, int((int64_t)W * min(pos, tr.durMs) / tr.durMs), 3, u32(accentHi));
    return;
  }
  char a[16], b[20];
  fmtTime(pos, a, sizeof a);
  if (tr.durMs > 0) {
    char d[16];
    fmtTime(tr.durMs, d, sizeof d);
    snprintf(b, sizeof b, tr.state == LyrState::Plain ? "~%s" : "%s", d);
  } else {
    strcpy(b, "--:--");
  }
  const int fy = M.footY;
  RGB tc = mix(bgAt(fy + 12), WHITE, 0.55f);
  int base = fy + 17 - oy;
  text(s, &fSmall, a, 10, base, tc);
  text(s, &fSmall, b, W - 10, base, tc, textdatum_t::baseline_right);

  int x0 = 10 + textW(&fSmall, a) + 10, x1 = W - 10 - textW(&fSmall, b) - 10;
  int cy = fy + 12 - oy;
  s.fillSmoothRoundRect(x0, cy - 2, x1 - x0, 4, 2, u32(mix(bgAt(fy + 12), WHITE, 0.16f)));
  if (tr.durMs > 0 && x1 > x0) {
    int fx = x0 + int((int64_t)(x1 - x0) * min(pos, tr.durMs) / tr.durMs);
    if (fx - x0 >= 4) s.fillSmoothRoundRect(x0, cy - 2, fx - x0, 4, 2, u32(accentHi));
    if (playing) {
      s.fillSmoothCircle(fx, cy, 5, u32(WHITE));
    } else {  // paused: the knob becomes a pause sign
      s.fillSmoothCircle(fx, cy, 7, u32(mix(bgAt(fy), WHITE, 0.95f)));
      pauseIcon(s, fx, cy, 7, bgAt(fy + 12));
    }
  }
}

// ---- Lyrics ------------------------------------------------------------------------
float edgeFade(int cy) {
  int d = min(cy - M.lyrY, M.lyrY + M.lyrH - cy);
  return smooth(d / float(M.fadePx));
}

// Brightness of line i during a line change: the new line brightens from where it was,
// the old one dims. `target` is what the current line ends up at.
float lineK(int i, bool playing, float target = -1) {
  const float active = target >= 0 ? target : (playing ? 1.0f : 0.8f);
  const float t = smooth(scroll.t);
  if (i == scroll.cur) {
    if (scroll.prev == -2) return active;
    float from = i > scroll.prev ? K_FUTURE : K_PAST;
    return from + (active - from) * t;
  }
  if (i == scroll.prev) {
    float to = i < scroll.cur ? K_PAST : K_FUTURE;
    float was = playing ? 1.0f : 0.8f;
    return was + (to - was) * t;
  }
  return i < scroll.cur ? K_PAST : K_FUTURE;
}

bool karaokeOn(const Track& tr, const Line& L) {
  return cfg.karaoke && tr.state == LyrState::Synced && L.nrows && L.endMs > L.ms + 200;
}

// How many pixels of line i are "sung" at pos (rows fill one after another).
int sungPx(const Track& tr, const Line& L, int32_t pos) {
  int total = 0;
  for (int r = 0; r < L.nrows; r++) total += tr.rows[L.row0 + r].w;
  float p = clamp01((pos - L.ms) / float(L.endMs - L.ms));
  return int(p * total);
}

void centerMsg(LGFX_Sprite& s, int oy, const char* big, const char* small, RGB c) {
  int cy = M.lyrY + M.lyrH / 2 - 8;
  text(s, &fTitle, big, W / 2, cy - oy, c, textdatum_t::baseline_center);
  if (small && *small) text(s, &fSmall, small, W / 2, cy + 22 - oy, mix(bgAt(cy), c, 0.6f), textdatum_t::baseline_center);
}

// Lyrics-only layout, no lines to show: a "now playing" card with the big cover.
void infoCard(LGFX_Sprite& s, int oy, int sh, const Track& tr, const char* status) {
  const int ay = M.lyrY + 22;
  coverOrPlaceholder(s, oy, sh, W / 2 - ART_BIG / 2, ay, ART_BIG, 12, true);
  const char* title = tr.title.empty() ? "Unknown title" : tr.title.c_str();
  int tw = textW(&fTitle, title);
  int ty = ay + ART_BIG + 30;
  if (tw <= W - 24) text(s, &fTitle, title, W / 2, ty - oy, WHITE, textdatum_t::baseline_center);
  else text(s, &fTitle, title, 12, ty - oy, WHITE);
  text(s, &fSmall, tr.artist.c_str(), W / 2, ty + 20 - oy, mix(bgAt(ty + 14), WHITE, 0.62f), textdatum_t::baseline_center);
  if (status) text(s, &fSmall, status, W / 2, ty + 42 - oy, mix(bgAt(ty + 36), WHITE, 0.42f), textdatum_t::baseline_center);
}

void drawLyrics(LGFX_Sprite& s, int oy, int sh, const Track& tr, int32_t pos, bool playing) {
  const int zy0 = M.lyrY, zy1 = M.lyrY + M.lyrH;
  clipTo(s, oy, sh, 0, zy0, W, zy1);
  RGB soft = mix(bgAt(zy0 + M.lyrH / 2), WHITE, 0.75f);
  const bool card = cfg.layout == 1;
  switch (tr.state) {
    case LyrState::Loading: {
      float p = fmodf(millis() / 900.0f, 1.34f);
      if (card) {
        infoCard(s, oy, sh, tr, nullptr);
        dots(s, W / 2, M.lyrY + 22 + ART_BIG + 70 - oy, p, mix(bgAt(zy1 - 30), WHITE, 0.2f), soft);
      } else {
        centerMsg(s, oy, "Looking for lyrics", nullptr, soft);
        dots(s, W / 2, zy0 + M.lyrH / 2 + 18 - oy, p, mix(bgAt(zy0 + 90), WHITE, 0.2f), soft);
      }
      return;
    }
    case LyrState::None:
      if (card) infoCard(s, oy, sh, tr, "No lyrics for this song");
      else centerMsg(s, oy, "No lyrics for this song", "Add them in the control panel", soft);
      return;
    case LyrState::Instrumental:
      if (card) { infoCard(s, oy, sh, tr, "Instrumental"); return; }
      noteIcon(s, W / 2, zy0 + M.lyrH / 2 - 22 - oy, 26, soft);
      centerMsg(s, oy - 20, "Instrumental", nullptr, soft);
      return;
    default:
      break;
  }
  if (tr.lines.empty()) return;

  const int x = cfg.align == 1 ? M.padX : W / 2;
  const textdatum_t datum = cfg.align == 1 ? textdatum_t::baseline_left : textdatum_t::baseline_center;
  char buf[400];
  for (int i = 0; i < (int)tr.lines.size(); i++) {
    const Line& L = tr.lines[i];
    int ly = zy0 + L.y - (int)lroundf(lineTop(i));       // screen y of this line
    if (ly > oy + sh + 12) break;
    if (ly + L.h < oy - 12) continue;
    if (L.nrows == 0) {                                  // instrumental gap: dots
      if (i != scroll.cur) continue;
      int32_t next = (i + 1 < (int)tr.lines.size()) ? tr.lines[i + 1].ms : tr.durMs;
      float p = next > L.ms ? (pos - L.ms) / float(next - L.ms) : 0;
      int cy = ly + M.rowH / 2;
      RGB bg = bgAt(cy);
      float f = edgeFade(cy);
      int cx = cfg.align == 1 ? M.padX + 15 : W / 2;
      dots(s, cx, cy - oy, p, mix(bg, mix(bg, WHITE, 0.25f), f), mix(bg, WHITE, f), playing);
      continue;
    }
    const bool fill = i == scroll.cur && karaokeOn(tr, L);
    int sung = fill ? sungPx(tr, L, pos) : 0;
    float k = lineK(i, playing);
    // the part not sung yet stays dimmer; it brightens from the old level like the rest
    float kUnsung = fill ? lineK(i, playing, playing ? K_UNSUNG : 0.55f) : 0;
    for (int r = 0; r < L.nrows; r++) {
      const Row& R = tr.rows[L.row0 + r];
      int ry = ly + r * M.rowH;
      int rowSung = sung;
      sung = max(0, sung - R.w);
      if (ry > oy + sh + 10 || ry + M.rowH < oy - 10) continue;
      float fade = edgeFade(ry + M.rowH / 2);
      if (fade < 0.12f) continue;  // practically invisible; drawing it only leaves dark specks
      size_t len = min<size_t>(R.len, sizeof(buf) - 1);
      memcpy(buf, L.text.data() + R.off, len);
      buf[len] = 0;
      RGB bg = bgAt(ry + M.rowBase - 7);
      RGB c = mix(bg, mix(bg, WHITE, k), fade);
      int by = ry + M.rowBase - oy;
      if (!fill || rowSung >= R.w) {
        text(s, M.font, buf, x, by, c, datum);
        continue;
      }
      RGB cu = mix(bg, mix(bg, WHITE, kUnsung), fade);
      if (rowSung <= 0) {
        text(s, M.font, buf, x, by, cu, datum);
        continue;
      }
      // karaoke edge: sung | soft 4 px | not sung yet
      int x0 = cfg.align == 1 ? x : x - R.w / 2, e = x0 + rowSung;
      clipTo(s, oy, sh, 0, zy0, e - 2, zy1);
      text(s, M.font, buf, x, by, c, datum);
      clipTo(s, oy, sh, e - 2, zy0, e + 2, zy1);
      text(s, M.font, buf, x, by, mix(cu, c, 0.5f), datum);
      clipTo(s, oy, sh, e + 2, zy0, W, zy1);
      text(s, M.font, buf, x, by, cu, datum);
      clipTo(s, oy, sh, 0, zy0, W, zy1);
    }
  }
}

// The part of the lyrics area that animates by itself right now (karaoke fill, dots).
int lastSung = -1;
bool animatedBand(const Track& tr, int32_t pos, bool playing, int& a, int& b) {
  if (tr.state == LyrState::Loading) {
    int cy = cfg.layout == 1 ? M.lyrY + 22 + ART_BIG + 70 : M.lyrY + M.lyrH / 2 + 18;
    a = cy - 12; b = cy + 12;
    return true;
  }
  if (scroll.running || scroll.cur < 0 || scroll.cur >= (int)tr.lines.size()) return false;
  const Line& L = tr.lines[scroll.cur];
  int ly = M.lyrY + L.y - (int)lroundf(scroll.to);
  if (L.nrows == 0) {
    if (!playing) return false;
    a = ly + M.rowH / 2 - 12; b = ly + M.rowH / 2 + 12;
    return true;
  }
  if (!karaokeOn(tr, L)) return false;
  int sung = sungPx(tr, L, pos);
  if (sung == lastSung) return false;
  lastSung = sung;
  a = ly - 2; b = ly + L.h + 2;
  return true;
}

void pauseBadge(LGFX_Sprite& s, int oy) {
  const int x = W - 34, y = 8;
  RGB f = mix(bgAt(y + 12), RGB{10, 11, 16}, 0.7f);
  s.fillSmoothRoundRect(x, y - oy, 26, 26, 8, u32(f));
  pauseIcon(s, x + 13, y + 13 - oy, 11, WHITE);
}

void composeTrack(LGFX_Sprite& s, int oy, int sh, const Track& tr, int32_t pos, bool playing) {
  if (M.headerH && oy < M.headerH) drawHeader(s, oy, sh, tr);
  if (oy < M.lyrY + M.lyrH && oy + sh > M.lyrY) {
    drawLyrics(s, oy, sh, tr, pos, playing);
    clipTo(s, oy, sh, 0, M.lyrY, W, M.lyrY + M.lyrH);
    if (cfg.layout == 1 && !playing) pauseBadge(s, oy);
    drawToast(s, oy);
  }
  s.setClipRect(0, 0, W, sh);
  if (oy + sh > M.footY) drawFooter(s, oy, tr, pos, playing);
}

// ---- The "now playing" screen: redraws only what changed --------------------------
struct TrackView {
  bool all = true, header = false, footer = false, playingWas = false, toastWas = false;
  int lyrA = INT_MAX, lyrB = INT_MIN;     // dirty rows inside the lyrics area
  uint32_t lastHeaderAt = 0, lastBandAt = 0, footerKey = 0;
  void dirty(int a, int b) { lyrA = min(lyrA, a); lyrB = max(lyrB, b); }
  void dirtyLyrics() { dirty(M.lyrY, M.lyrY + M.lyrH); }
} tv;

void renderTrack(const Track& tr, const PlayClock& clk, bool& seekJump) {
  const uint32_t now = millis();
  const int32_t pos = clk.now();
  const bool hasLines = (tr.state == LyrState::Synced || tr.state == LyrState::Plain) && !tr.lines.empty();

  if (hasLines) {
    int32_t t = pos + LYRICS_LEAD_MS;
    int idx = lineIndexAt(tr.lines, t);
    int cur = scroll.cur;
    // Ignore tiny backwards jitter right after a line change.
    if (!seekJump && idx < cur && cur < (int)tr.lines.size() && tr.lines[cur].ms - t < 900) idx = cur;
    if (idx != cur) {
      if (seekJump || abs(idx - cur) > 3) jumpTo(tr, idx);
      else animateTo(tr, idx);
      lastSung = -1;
      tv.dirtyLyrics();
    }
  }
  seekJump = false;
  if (stepScroll()) tv.dirtyLyrics();
  int a, b;
  if (now - tv.lastBandAt >= 33 && animatedBand(tr, pos, clk.playing, a, b)) {
    tv.lastBandAt = now;
    tv.dirty(a, b);
  }
  if (M.headerH && (mqTitle.active(MQ_BOX) || mqArtist.active(MQ_BOX)) && now - tv.lastHeaderAt >= 40) tv.header = true;

  // Footer: when the shown second or the progress bar pixel changes.
  uint32_t key = (uint32_t)(pos / 1000) * 2 + (clk.playing ? 1 : 0);
  if (tr.durMs > 0) key ^= (uint32_t)((int64_t)pos * W / tr.durMs) << 20;
  if (key != tv.footerKey) { tv.footerKey = key; tv.footer = true; }
  if (clk.playing != tv.playingWas) { tv.playingWas = clk.playing; tv.dirtyLyrics(); tv.footer = true; }
  bool t = toastVisible(now);
  if (t != tv.toastWas) { tv.toastWas = t; tv.dirty(toast.y - 2, toast.y + toast.h + 2); }

  if (tv.all) {
    applyTrackTheme(tr.accent);
    tv.all = false;
    tv.header = tv.footer = true;
    tv.dirtyLyrics();
  }
  auto draw = [&](LGFX_Sprite& s, int oy, int sh) { composeTrack(s, oy, sh, tr, pos, clk.playing); };
  if (tv.header && M.headerH) {
    tv.lastHeaderAt = now;
    renderRegion(0, M.headerH, draw);
  }
  tv.header = false;
  if (tv.lyrB > tv.lyrA) {
    int y0 = max(tv.lyrA, M.lyrY), y1 = min(tv.lyrB, M.lyrY + M.lyrH);
    renderRegion(y0, y1 - y0, draw);
  }
  tv.lyrA = INT_MAX;
  tv.lyrB = INT_MIN;
  if (tv.footer) renderRegion(M.footY, M.footH, draw);
  tv.footer = false;
}

// ---- Clock screen ------------------------------------------------------------------
struct IdleView { bool all = true; int32_t minute = -2; bool toastWas = false; } iv;

void renderIdle(const WallClock& wc, const Track& last) {
  int32_t sec = wc.now();
  int32_t minute = sec < 0 ? -1 : sec / 60;
  bool t = toastVisible(millis());
  if (!iv.all && minute == iv.minute && t == iv.toastWas) return;
  if (iv.all) applyNeutralTheme();
  iv.all = false;
  iv.minute = minute;
  iv.toastWas = t;
  char clk[8] = "--:--", ampm[4] = "";
  if (minute >= 0) {
    int h = minute / 60, m = minute % 60;
    if (!cfg.clock24) {
      strcpy(ampm, h < 12 ? "AM" : "PM");
      h = h % 12 == 0 ? 12 : h % 12;
    }
    snprintf(clk, sizeof clk, "%d:%02d", h, m);
  }
  renderRegion(0, H, [&](LGFX_Sprite& s, int oy, int) {
    int cw = textW(&fClock, clk), aw = ampm[0] ? textW(&fSmall, ampm) + 6 : 0;
    int x = (W - cw - aw) / 2;
    text(s, &fClock, clk, x, 124 - oy, WHITE);
    if (ampm[0]) text(s, &fSmall, ampm, x + cw + 6, 124 - 38 - oy, mix(bgAt(80), WHITE, 0.6f));
    text(s, &fTitle, wc.date, W / 2, 158 - oy, mix(bgAt(150), WHITE, 0.7f), textdatum_t::baseline_center);
    if (!last.title.empty()) {
      char line[120];
      snprintf(line, sizeof line, last.artist.empty() ? "%s" : "%s  ·  %s", last.title.c_str(), last.artist.c_str());
      RGB c = mix(bgAt(210), WHITE, 0.38f);
      int lw = min(W - 60, textW(&fSmall, line));
      int lx = (W - lw - 20) / 2;
      noteIcon(s, lx + 6, 208 - oy, 14, c);
      s.setClipRect(lx + 20, max(0, 190 - oy), lw, 30);
      text(s, &fSmall, line, lx + 20, 213 - oy, c);
      s.clearClipRect();
    } else {
      text(s, &fSmall, "Play some music on your PC", W / 2, 213 - oy, mix(bgAt(210), WHITE, 0.38f), textdatum_t::baseline_center);
    }
    drawToast(s, oy);
  });
}

// ---- Other screens -----------------------------------------------------------------
void drawBootScreen(int fwVersion) {
  setGradient({20, 22, 32}, {4, 5, 8});
  renderRegion(0, H, [&](LGFX_Sprite& s, int oy, int) {
    s.fillSmoothRoundRect(W / 2 - 34, 66 - oy, 68, 50, 10, u32(RGB{36, 39, 54}));
    s.fillSmoothRoundRect(W / 2 - 22, 80 - oy, 30, 6, 3, u32(accentHi));
    s.fillSmoothRoundRect(W / 2 - 22, 94 - oy, 44, 6, 3, u32(RGB{120, 124, 140}));
    text(s, &fTitle, "Lyrics Display", W / 2, 150 - oy, WHITE, textdatum_t::baseline_center);
    char v[24];
    snprintf(v, sizeof v, "firmware %d", fwVersion);
    text(s, &fSmall, v, W / 2, 172 - oy, {120, 124, 140}, textdatum_t::baseline_center);
  });
}

uint32_t lastWaitAnim = 0;
void drawWaitScreen(bool full) {
  auto body = [](LGFX_Sprite& s, int oy, int) {
    RGB c = mix(bgAt(120), WHITE, 0.85f);
    noteIcon(s, W / 2, 62 - oy, 30, accentHi);
    text(s, &fTitle, "Waiting for the PC app", W / 2, 114 - oy, WHITE, textdatum_t::baseline_center);
    text(s, &fSmall, "Start pc\\start.bat on your computer", W / 2, 138 - oy, mix(bgAt(138), c, 0.8f), textdatum_t::baseline_center);
    text(s, &fSmall, "and keep this USB cable connected", W / 2, 156 - oy, mix(bgAt(156), c, 0.6f), textdatum_t::baseline_center);
    dots(s, W / 2, 190 - oy, fmodf(millis() / 700.0f, 1.34f), mix(bgAt(190), WHITE, 0.15f), accentHi);
  };
  if (full) {
    applyNeutralTheme();
    renderRegion(0, H, body);
  } else {
    renderRegion(176, 28, body);  // only the animated dots
  }
}

void drawOff() {
  setBlack();
  renderRegion(0, H, [](LGFX_Sprite&, int, int) {});
}

void drawTestScreen() {
  setBlack();
  renderRegion(0, H, [](LGFX_Sprite& s, int oy, int) {
    text(s, &fTitle, "Colour test", W / 2, 30 - oy, WHITE, textdatum_t::baseline_center);
    struct Sw { RGB c; const char* name; } sw[5] = {{{255, 0, 0}, "RED"}, {{0, 255, 0}, "GREEN"}, {{0, 0, 255}, "BLUE"},
                                                   {{255, 255, 255}, "WHITE"}, {{0, 0, 0}, "BLACK"}};
    for (int i = 0; i < 5; i++) {
      int x = 18 + i * 60;
      s.fillRoundRect(x, 52 - oy, 44, 44, 6, u32(sw[i].c));
      if (i == 4) s.drawRoundRect(x, 52 - oy, 44, 44, 6, u32(RGB{110, 110, 110}));
      text(s, &fSmall, sw[i].name, x + 22, 116 - oy, WHITE, textdatum_t::baseline_center);
    }
    text(s, &fSmall, "Each square should match its label.", W / 2, 150 - oy, {200, 200, 200}, textdatum_t::baseline_center);
    char st[64];
    snprintf(st, sizeof st, "Invert: %s   ·   Red/blue swap: %s", cfg.invert ? "on" : "off", cfg.bgr ? "on" : "off");
    text(s, &fSmall, st, W / 2, 172 - oy, {200, 200, 200}, textdatum_t::baseline_center);
    text(s, &fSmall, "Fix it in the control panel: Screen tab", W / 2, 194 - oy, {140, 140, 150}, textdatum_t::baseline_center);
    text(s, &fSmall, "Қазақша  ·  Русский  ·  English", W / 2, 224 - oy, {140, 140, 150}, textdatum_t::baseline_center);
  });
}

// Redraw everything on the next frame (screen or settings changed).
bool screenAll = true;   // for the screens without their own view state (waiting, off, test)
void invalidate() {
  tv.all = true;
  iv.all = true;
  screenAll = true;
  lastSung = -1;
}

bool beginFonts() {
  wLyrics.set(font_lyrics, font_lyrics_len);
  wLyricsL.set(font_lyrics_l, font_lyrics_l_len);
  wTitle.set(font_title, font_title_len);
  wSmall.set(font_small, font_small_len);
  wClock.set(font_clock, font_clock_len);
  return fLyrics.loadFont(&wLyrics) & fLyricsL.loadFont(&wLyricsL) & fTitle.loadFont(&wTitle) &
         fSmall.loadFont(&wSmall) & fClock.loadFont(&wClock);
}

}  // namespace ui

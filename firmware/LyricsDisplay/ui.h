// Everything that draws on the screen.
//
// The screen is drawn in horizontal strips (320x40 px) into two small off-screen
// buffers: while one strip is being sent to the display by DMA, the next one is
// drawn. No PSRAM needed, and nothing ever flickers.
#pragma once
#include <math.h>
#include "display.h"
#include "model.h"
#include "src/fonts/font_lyrics.h"
#include "src/fonts/font_title.h"
#include "src/fonts/font_small.h"
#include "src/fonts/font_clock.h"

namespace ui {

using lgfx::textdatum_t;

// ---- Layout (landscape 320x240) ----------------------------------------------
constexpr int W = 320, H = 240;
constexpr int HEADER_H = 54;
constexpr int FOOTER_H = 26;
constexpr int LYR_Y = HEADER_H;                    // lyrics area: y 54..213
constexpr int LYR_H = H - HEADER_H - FOOTER_H;     // 160 px
constexpr int FOOT_Y = H - FOOTER_H;               // 214
constexpr int STRIP_H = 40;
constexpr int PAD_X = 14;
constexpr int TEXT_W = W - 2 * PAD_X;              // max width of a lyric row
constexpr int ROW_H = 28;                          // height of one wrapped row
constexpr int ROW_BASE = 20;                       // baseline position inside a row
constexpr int LINE_GAP = 8;                        // space between lyric lines
constexpr int ANCHOR_Y = 66;                       // centre of the active line (from LYR_Y)
constexpr int FADE_PX = 34;                        // text fades out near the area edges
constexpr int ART = 42, ART_X = 10, ART_Y = 6, ART_R = 6;
constexpr int TITLE_X = ART_X + ART + 10;

struct RGB { uint8_t r, g, b; };
constexpr RGB WHITE{255, 255, 255};
constexpr RGB BLACK{0, 0, 0};

static inline RGB rgb(uint32_t c) { return {uint8_t(c >> 16), uint8_t(c >> 8), uint8_t(c)}; }
static inline uint32_t u32(RGB c) { return (uint32_t(c.r) << 16) | (uint32_t(c.g) << 8) | c.b; }
static inline RGB mix(RGB a, RGB b, float t) {
  if (t <= 0) return a;
  if (t >= 1) return b;
  return {uint8_t(a.r + (b.r - a.r) * t), uint8_t(a.g + (b.g - a.g) * t), uint8_t(a.b + (b.b - a.b) * t)};
}
static inline RGB scale(RGB a, float k) {
  auto s = [k](uint8_t v) { float x = v * k; return uint8_t(x > 255 ? 255 : x); };
  return {s(a.r), s(a.g), s(a.b)};
}
static inline float luma(RGB c) { return 0.2126f * c.r + 0.7152f * c.g + 0.0722f * c.b; }
static inline uint16_t to565(RGB c) { return ((c.r & 0xF8) << 8) | ((c.g & 0xFC) << 3) | (c.b >> 3); }
static inline float clamp01(float v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }
static inline float smooth(float t) { t = clamp01(t); return t * t * (3 - 2 * t); }

// ---- Hardware, fonts --------------------------------------------------------------
LGFX lcd;
LGFX_Sprite strips[2] = {LGFX_Sprite(&lcd), LGFX_Sprite(&lcd)};
int stripIdx = 0;
bool stripsOk = false;

lgfx::PointerWrapper wLyrics, wTitle, wSmall, wClock;
lgfx::VLWfont fLyrics, fTitle, fSmall, fClock;

// ---- Theme: dark vertical gradient tinted with the song's accent colour ----------
RGB bgRow[H];                  // background colour per screen row (for text colours)
uint16_t bgPat[H][4];          // same, ordered-dithered RGB565 (byte-swapped), per x&3
RGB accent{139, 92, 246};
RGB accentHi{170, 140, 255};   // brighter version for the progress bar
uint32_t themeKey = 0xFFFFFFFF;

static const uint8_t BAYER4[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};

void buildGradient(RGB top, RGB bot) {
  for (int y = 0; y < H; y++) {
    float t = y / float(H - 1);
    float r = top.r + (bot.r - top.r) * t, g = top.g + (bot.g - top.g) * t, b = top.b + (bot.b - top.b) * t;
    bgRow[y] = {uint8_t(r), uint8_t(g), uint8_t(b)};
    for (int i = 0; i < 4; i++) {
      float d = (BAYER4[y & 3][i] + 0.5f) / 16.0f;
      int r5 = min(31, int(r * 31.0f / 255.0f + d));
      int g6 = min(63, int(g * 63.0f / 255.0f + d));
      int b5 = min(31, int(b * 31.0f / 255.0f + d));
      uint16_t c = (r5 << 11) | (g6 << 5) | b5;
      bgPat[y][i] = (c >> 8) | (c << 8);
    }
  }
}

// Pick background colours from an accent colour so any cover art gives a dark,
// readable screen.
void setTheme(uint32_t accentRGB) {
  if (accentRGB == themeKey) return;
  themeKey = accentRGB;
  RGB a = rgb(accentRGB);
  float L = max(luma(a), 1.0f);
  float mx = max(1, max((int)a.r, max((int)a.g, (int)a.b)));
  RGB top = scale(a, min(46.0f / L, 88.0f / mx));
  RGB bot = scale(a, min(9.0f / L, 20.0f / mx));
  buildGradient(top, bot);
  accent = a;
  accentHi = a;
  for (int i = 0; i < 6 && luma(accentHi) < 125; i++) accentHi = mix(accentHi, WHITE, 0.2f);
}

void setNeutralTheme() {
  if (themeKey == 0x01000000) return;
  themeKey = 0x01000000;
  buildGradient({24, 28, 42}, {6, 7, 11});
  accent = {139, 92, 246};
  accentHi = {170, 140, 255};
}

static inline RGB bgAt(int y) { return bgRow[y < 0 ? 0 : (y >= H ? H - 1 : y)]; }

// ---- Low-level strip helpers ---------------------------------------------------------
void fillBg(LGFX_Sprite& s, int sy, int sh) {
  uint16_t* buf = (uint16_t*)s.getBuffer();
  for (int r = 0; r < sh; r++) {
    const uint16_t* p = bgPat[sy + r];
    uint16_t* row = buf + r * W;
    for (int x = 0; x < W; x += 4) {
      row[x] = p[0]; row[x + 1] = p[1]; row[x + 2] = p[2]; row[x + 3] = p[3];
    }
  }
}

// Draw a region of the screen strip by strip. draw(sprite, stripTopY, stripHeight)
// draws in screen coordinates shifted by -stripTopY.
template <typename F>
void renderRegion(int y0, int h, F&& draw) {
  if (!stripsOk) return;
  lcd.startWrite();
  for (int sy = y0; sy < y0 + h; sy += STRIP_H) {
    int sh = min(STRIP_H, y0 + h - sy);
    LGFX_Sprite& s = strips[stripIdx];
    stripIdx ^= 1;
    s.setClipRect(0, 0, W, sh);
    fillBg(s, sy, sh);
    draw(s, sy, sh);
    s.clearClipRect();
    lcd.pushImageDMA(0, sy, W, sh, (const lgfx::swap565_t*)s.getBuffer());
  }
  lcd.endWrite();
}

void text(LGFX_Sprite& s, const lgfx::IFont* f, const char* str, int x, int y, RGB c,
          textdatum_t datum = textdatum_t::baseline_left) {
  s.setFont(f);
  s.setTextDatum(datum);
  s.setTextColor(u32(c));  // foreground only = anti-aliased over the background
  s.drawString(str, x, y);
}

int textW(const lgfx::IFont* f, const char* str) { return lcd.textWidth(str, f); }

void noteIcon(LGFX_Sprite& s, int cx, int cy, int sz, RGB c) {
  // A simple eighth note: head, stem and flag.
  int hr = max(2, sz * 22 / 100);
  int hx = cx - sz / 5, hy = cy + sz * 28 / 100;
  s.fillSmoothCircle(hx, hy, hr, u32(c));
  int sx = hx + hr - 1;
  s.fillRect(sx - 1, cy - sz * 42 / 100, max(2, sz / 10), hy - (cy - sz * 42 / 100), u32(c));
  s.drawWideLine(sx, cy - sz * 42 / 100, sx + sz * 30 / 100, cy - sz * 15 / 100, max(1.0f, sz / 14.0f), u32(c));
}

// Three dots; `progress` 0..1 lights them up one after another, `t` animates breathing.
void dots(LGFX_Sprite& s, int cx, int cy, float progress, RGB dim, RGB lit) {
  float breathe = 0.5f + 0.5f * sinf(millis() * 0.0042f);
  for (int k = 0; k < 3; k++) {
    float on = clamp01(progress * 3.0f - k);
    float r = 3.6f + (on > 0 && on < 1 ? 1.2f * breathe : (on >= 1 ? 1.0f : 0.4f * breathe));
    s.fillSmoothCircle(cx + (k - 1) * 15, cy, (int)lroundf(r), u32(mix(dim, lit, on)));
  }
}

// ---- Word wrapping ----------------------------------------------------------------
static int measure(const std::string& t, size_t off, size_t len) {
  char buf[400];
  len = min(len, sizeof(buf) - 1);
  memcpy(buf, t.data() + off, len);
  buf[len] = 0;
  return lcd.textWidth(buf, &fLyrics);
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
      lcd.setFont(&fLyrics);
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
  wrapGreedy(t, TEXT_W, best);
  if (best.size() >= 2 && best.size() <= 5) {
    int total = 0;
    for (auto& r : best) total += r.w;
    int lo = total / (int)best.size(), hi = TEXT_W;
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
      L.h = ROW_H;
    } else {
      wrapBalanced(L.text, tr.rows);
      L.nrows = min<size_t>(tr.rows.size() - L.row0, 255);
      L.h = L.nrows * ROW_H;
    }
    L.y = y;
    y += L.h + LINE_GAP;
  }
  tr.docH = y;
}

// ---- Scroll / highlight animation --------------------------------------------------
struct Scroll {
  int cur = -1, prev = -1;
  float top = 0, from = 0, to = 0;   // document y shown at the top of the lyrics area
  uint32_t start = 0;
  bool running = false;
  float t = 1;                        // 0..1 progress of the current transition
} scroll;

float targetTop(const Track& tr, int idx) {
  if (tr.lines.empty()) return 0;
  if (idx < 0) return tr.lines[0].y - ANCHOR_Y - ROW_H;  // before the first line
  const Line& L = tr.lines[idx];
  return L.y + L.h * 0.5f - ANCHOR_Y;
}

void jumpTo(const Track& tr, int idx) {
  scroll.cur = idx;
  scroll.prev = -2;
  scroll.top = scroll.to = targetTop(tr, idx);
  scroll.running = false;
  scroll.t = 1;
}

void animateTo(const Track& tr, int idx) {
  if (idx == scroll.cur) return;
  scroll.prev = scroll.cur;
  scroll.cur = idx;
  scroll.from = scroll.top;
  scroll.to = targetTop(tr, idx);
  scroll.start = millis();
  scroll.running = true;
  scroll.t = 0;
}

// Returns true while something moved (the lyrics area needs a redraw).
bool stepScroll() {
  if (!scroll.running) return false;
  float t = (millis() - scroll.start) / float(SCROLL_ANIM_MS);
  if (t >= 1) { t = 1; scroll.running = false; }
  scroll.t = t;
  float e = 1 - powf(1 - t, 3);  // ease-out cubic
  scroll.top = scroll.from + (scroll.to - scroll.from) * e;
  return true;
}

// ---- Screens -------------------------------------------------------------------------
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

constexpr int MQ_BOX = W - 10 - TITLE_X;

uint16_t artPix[ART * ART];
bool hasArt = false;
float cornerCov[ART_R][ART_R];

void initCorners() {
  for (int y = 0; y < ART_R; y++)
    for (int x = 0; x < ART_R; x++) {
      float dx = ART_R - (x + 0.5f), dy = ART_R - (y + 0.5f);
      cornerCov[y][x] = clamp01(ART_R - sqrtf(dx * dx + dy * dy) + 0.5f);
    }
}

static inline float artCoverage(int x, int y) {
  int cx = x < ART_R ? x : (x >= ART - ART_R ? ART - 1 - x : -1);
  int cy = y < ART_R ? y : (y >= ART - ART_R ? ART - 1 - y : -1);
  return (cx >= 0 && cy >= 0) ? cornerCov[cy][cx] : 1.0f;
}

void drawArt(LGFX_Sprite& s, int oy, int sh) {
  uint16_t* buf = (uint16_t*)s.getBuffer();
  RGB ph = mix(bgAt(ART_Y + ART / 2), accent, 0.45f);
  for (int yy = 0; yy < ART; yy++) {
    int y = ART_Y + yy - oy;
    if (y < 0 || y >= sh) continue;
    RGB bg = bgAt(ART_Y + yy);
    for (int xx = 0; xx < ART; xx++) {
      float cov = artCoverage(xx, yy);
      if (cov <= 0) continue;
      RGB c;
      if (hasArt) {
        uint16_t p = artPix[yy * ART + xx];
        c = {uint8_t(((p >> 11) & 31) * 255 / 31), uint8_t(((p >> 5) & 63) * 255 / 63), uint8_t((p & 31) * 255 / 31)};
      } else {
        c = ph;
      }
      if (cov < 1) c = mix(bg, c, cov);
      uint16_t v = to565(c);
      buf[y * W + ART_X + xx] = (v >> 8) | (v << 8);
    }
  }
  if (!hasArt) noteIcon(s, ART_X + ART / 2, ART_Y + ART / 2 - oy, 22, mix(ph, WHITE, 0.8f));
}

void drawHeader(LGFX_Sprite& s, int oy, int sh, const Track& tr) {
  drawArt(s, oy, sh);
  s.setClipRect(TITLE_X, 0, MQ_BOX, sh);
  const char* title = tr.title.empty() ? "Unknown title" : tr.title.c_str();
  int off = mqTitle.offset(MQ_BOX);
  text(s, &fTitle, title, TITLE_X - off, 24 - oy, WHITE);
  if (off > 0) text(s, &fTitle, title, TITLE_X - off + mqTitle.textW + 48, 24 - oy, WHITE);
  RGB ac = mix(bgAt(38), WHITE, 0.62f);
  off = mqArtist.offset(MQ_BOX);
  text(s, &fSmall, tr.artist.c_str(), TITLE_X - off, 43 - oy, ac);
  if (off > 0) text(s, &fSmall, tr.artist.c_str(), TITLE_X - off + mqArtist.textW + 48, 43 - oy, ac);
  s.setClipRect(0, 0, W, sh);
}

void fmtTime(int32_t ms, char* out, size_t n) {
  int32_t s = ms / 1000;
  if (s >= 3600) snprintf(out, n, "%d:%02d:%02d", int(s / 3600), int(s / 60 % 60), int(s % 60));
  else snprintf(out, n, "%d:%02d", int(s / 60), int(s % 60));
}

void drawFooter(LGFX_Sprite& s, int oy, const Track& tr, int32_t pos, bool playing) {
  char a[16], b[20];
  fmtTime(pos, a, sizeof a);
  if (tr.durMs > 0) {
    char d[16];
    fmtTime(tr.durMs, d, sizeof d);
    snprintf(b, sizeof b, tr.state == LyrState::Plain ? "~%s" : "%s", d);
  } else {
    strcpy(b, "--:--");
  }
  RGB tc = mix(bgAt(FOOT_Y + 12), WHITE, 0.55f);
  int base = FOOT_Y + 17 - oy;
  text(s, &fSmall, a, 10, base, tc);
  text(s, &fSmall, b, W - 10, base, tc, textdatum_t::baseline_right);

  int x0 = 10 + textW(&fSmall, a) + 10, x1 = W - 10 - textW(&fSmall, b) - 10;
  int cy = FOOT_Y + 12 - oy;
  RGB trackC = mix(bgAt(FOOT_Y + 12), WHITE, 0.16f);
  s.fillSmoothRoundRect(x0, cy - 2, x1 - x0, 4, 2, u32(trackC));
  if (tr.durMs > 0 && x1 > x0) {
    int fx = x0 + int((int64_t)(x1 - x0) * min(pos, tr.durMs) / tr.durMs);
    if (fx - x0 >= 4) s.fillSmoothRoundRect(x0, cy - 2, fx - x0, 4, 2, u32(accentHi));
    if (playing) {
      s.fillSmoothCircle(fx, cy, 5, u32(WHITE));
    } else {  // paused: the knob becomes a pause sign
      s.fillSmoothCircle(fx, cy, 7, u32(mix(bgAt(FOOT_Y), WHITE, 0.95f)));
      RGB pc = bgAt(FOOT_Y + 12);
      s.fillRect(fx - 3, cy - 3, 2, 7, u32(pc));
      s.fillRect(fx + 1, cy - 3, 2, 7, u32(pc));
    }
  }
}

// Text colour of lyric line i, fading in/out during a line change.
RGB lineColor(int i, RGB bg, bool playing) {
  RGB active = playing ? WHITE : mix(bg, WHITE, 0.8f);
  RGB past = mix(bg, WHITE, 0.40f);
  RGB future = mix(bg, WHITE, 0.30f);
  float t = smooth(scroll.t);
  if (i == scroll.cur) return mix(i > scroll.prev ? future : past, active, t);
  if (i == scroll.prev) return mix(active, i < scroll.cur ? past : future, t);
  return i < scroll.cur ? past : future;
}

float edgeFade(int cy) {
  int d = min(cy - LYR_Y, LYR_Y + LYR_H - cy);
  return smooth(d / float(FADE_PX));
}

void centerMsg(LGFX_Sprite& s, int oy, const char* big, const char* small, RGB c) {
  int cy = LYR_Y + LYR_H / 2 - 8;
  text(s, &fTitle, big, W / 2, cy - oy, c, textdatum_t::baseline_center);
  if (small && *small) text(s, &fSmall, small, W / 2, cy + 22 - oy, mix(bgAt(cy), c, 0.6f), textdatum_t::baseline_center);
}

void drawLyrics(LGFX_Sprite& s, int oy, int sh, const Track& tr, int32_t pos, bool playing) {
  RGB soft = mix(bgAt(LYR_Y + LYR_H / 2), WHITE, 0.75f);
  switch (tr.state) {
    case LyrState::Loading: {
      centerMsg(s, oy, "Looking for lyrics", nullptr, soft);
      float p = fmodf(millis() / 900.0f, 1.34f);
      dots(s, W / 2, LYR_Y + LYR_H / 2 + 18 - oy, p, mix(bgAt(LYR_Y + 90), WHITE, 0.2f), soft);
      return;
    }
    case LyrState::None:
      centerMsg(s, oy, "No lyrics found", "Add an .lrc file to pc\\lyrics to fix that", soft);
      return;
    case LyrState::Instrumental:
      noteIcon(s, W / 2, LYR_Y + LYR_H / 2 - 22 - oy, 26, soft);
      centerMsg(s, oy - 20, "Instrumental", nullptr, soft);
      return;
    default:
      break;
  }
  if (tr.lines.empty()) return;

  const int top = (int)lroundf(scroll.top);
  const int x = LYRICS_CENTERED ? W / 2 : PAD_X;
  const textdatum_t datum = LYRICS_CENTERED ? textdatum_t::baseline_center : textdatum_t::baseline_left;
  char buf[400];
  for (int i = 0; i < (int)tr.lines.size(); i++) {
    const Line& L = tr.lines[i];
    int ly = LYR_Y + L.y - top;                 // screen y of this line
    if (ly > oy + sh + 12) break;
    if (ly + L.h < oy - 12) continue;
    if (L.nrows == 0) {                          // instrumental gap
      if (i != scroll.cur) continue;
      int32_t next = (i + 1 < (int)tr.lines.size()) ? tr.lines[i + 1].ms : tr.durMs;
      float p = next > L.ms ? (pos - L.ms) / float(next - L.ms) : 0;
      int cy = ly + ROW_H / 2;
      RGB bg = bgAt(cy);
      float f = edgeFade(cy);
      int cx = LYRICS_CENTERED ? W / 2 : PAD_X + 15;
      dots(s, cx, cy - oy, p, mix(bg, mix(bg, WHITE, 0.25f), f), mix(bg, WHITE, f));
      continue;
    }
    for (int r = 0; r < L.nrows; r++) {
      int ry = ly + r * ROW_H;
      if (ry > oy + sh + 10 || ry + ROW_H < oy - 10) continue;
      float fade = edgeFade(ry + ROW_H / 2);
      if (fade < 0.15f) continue;  // practically invisible; drawing it only leaves dark specks
      const Row& R = tr.rows[L.row0 + r];
      size_t len = min<size_t>(R.len, sizeof(buf) - 1);
      memcpy(buf, L.text.data() + R.off, len);
      buf[len] = 0;
      RGB bg = bgAt(ry + ROW_BASE - 7);
      RGB c = mix(bg, lineColor(i, bg, playing), fade);
      text(s, &fLyrics, buf, x, ry + ROW_BASE - oy, c, datum);
    }
  }
}

// ---- Whole screens ---------------------------------------------------------------------
void drawBootScreen() {
  setNeutralTheme();
  buildGradient({0, 0, 0}, {0, 0, 0});
  themeKey = 0x02000000;
  renderRegion(0, H, [](LGFX_Sprite& s, int oy, int) {
    text(s, &fTitle, "Lyrics Display", W / 2, 34 - oy, WHITE, textdatum_t::baseline_center);
    struct Sw { RGB c; const char* name; } sw[5] = {{{255, 0, 0}, "RED"}, {{0, 255, 0}, "GREEN"}, {{0, 0, 255}, "BLUE"},
                                                   {{255, 255, 255}, "WHITE"}, {{0, 0, 0}, "BLACK"}};
    for (int i = 0; i < 5; i++) {
      int x = 18 + i * 60;
      s.fillRoundRect(x, 58 - oy, 44, 44, 6, u32(sw[i].c));
      if (i == 4) s.drawRoundRect(x, 58 - oy, 44, 44, 6, u32(RGB{110, 110, 110}));
      text(s, &fSmall, sw[i].name, x + 22, 122 - oy, WHITE, textdatum_t::baseline_center);
    }
    text(s, &fSmall, "Each square should match its label.", W / 2, 158 - oy, {200, 200, 200}, textdatum_t::baseline_center);
    text(s, &fSmall, "If not: README > Troubleshooting", W / 2, 178 - oy, {200, 200, 200}, textdatum_t::baseline_center);
    text(s, &fSmall, "Қазақша  ·  Русский  ·  English", W / 2, 214 - oy, {140, 140, 150}, textdatum_t::baseline_center);
  });
}

void drawWaitScreen(bool full) {
  setNeutralTheme();
  auto body = [](LGFX_Sprite& s, int oy, int) {
    RGB c = mix(bgAt(120), WHITE, 0.85f);
    noteIcon(s, W / 2, 62 - oy, 30, accentHi);
    text(s, &fTitle, "Waiting for the PC app", W / 2, 114 - oy, WHITE, textdatum_t::baseline_center);
    text(s, &fSmall, "Run start.bat on your computer", W / 2, 138 - oy, mix(bgAt(138), c, 0.8f), textdatum_t::baseline_center);
    text(s, &fSmall, "and keep this USB cable connected", W / 2, 156 - oy, mix(bgAt(156), c, 0.6f), textdatum_t::baseline_center);
    dots(s, W / 2, 190 - oy, fmodf(millis() / 700.0f, 1.34f), mix(bgAt(190), WHITE, 0.15f), accentHi);
  };
  if (full) renderRegion(0, H, body);
  else renderRegion(160, 40, body);  // only the animated dots
}

void drawIdleScreen(const char* clock, const char* date) {
  setNeutralTheme();
  renderRegion(0, H, [&](LGFX_Sprite& s, int oy, int) {
    text(s, &fClock, clock, W / 2, 124 - oy, WHITE, textdatum_t::baseline_center);
    text(s, &fTitle, date, W / 2, 158 - oy, mix(bgAt(150), WHITE, 0.7f), textdatum_t::baseline_center);
    text(s, &fSmall, "Play some music on your PC", W / 2, 214 - oy, mix(bgAt(210), WHITE, 0.38f), textdatum_t::baseline_center);
  });
}

bool begin() {
  lcd.init();
  lcd.setRotation(TFT_ROTATION);
  lcd.fillScreen(TFT_BLACK);

  wLyrics.set(font_lyrics, font_lyrics_len);
  wTitle.set(font_title, font_title_len);
  wSmall.set(font_small, font_small_len);
  wClock.set(font_clock, font_clock_len);
  bool ok = fLyrics.loadFont(&wLyrics) & fTitle.loadFont(&wTitle) & fSmall.loadFont(&wSmall) & fClock.loadFont(&wClock);

  stripsOk = true;
  for (auto& s : strips) {
    s.setColorDepth(16);
    s.setPsram(false);
    stripsOk &= s.createSprite(W, STRIP_H) != nullptr;
  }
  initCorners();
  setNeutralTheme();
  return ok && stripsOk;
}

}  // namespace ui

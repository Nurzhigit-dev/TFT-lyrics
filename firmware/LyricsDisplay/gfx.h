// Drawing basics: a strip canvas, anti-aliased shapes, records, pictures and text.
//
// The screen is drawn in horizontal strips (320x40 px) into two small buffers: while one
// strip is being sent to the display by DMA, the next one is drawn. Every frame is drawn
// completely, about 30 times a second at 40 MHz SPI.
//
// Only `lcd` (display.h) is ESP32-specific, so this also compiles on a PC: tools/screen_sim
// renders the previews in docs/ with exactly this code.
#pragma once
#include <math.h>
#include <string.h>
#ifdef LYRICS_HOST
#include "host_display.h"
#else
#include <esp_heap_caps.h>
#include "display.h"
#endif

// ---- Fonts (4-bit alpha bitmaps made by tools/make_fonts.py, kept in flash) ---------
struct Glyph {
  uint16_t code;      // Unicode code point
  uint8_t w, h, adv;  // bitmap size, pen advance
  int8_t dx, dy;      // bitmap left edge from the pen, top edge above the baseline
  uint8_t pad;
  uint32_t off;       // offset into the font's bits[]; rows are (w + 1) / 2 bytes
};
struct Font {
  const Glyph* glyphs;
  uint16_t count;
  const uint8_t* bits;
  uint8_t size;
  int8_t ascent, descent;
  uint8_t space;
};
#include "src/fonts/font_dark.h"
#include "src/fonts/font_dark_l.h"
#include "src/fonts/font_white.h"
#include "src/fonts/font_white_l.h"
#include "src/fonts/font_small.h"
#include "src/fonts/font_clock.h"

namespace gfx {

constexpr int W = 320, H = 240;
constexpr int STRIP_H = 40;

struct RGB { uint8_t r, g, b; };
constexpr RGB WHITE{255, 255, 255};
constexpr RGB BLACK{0, 0, 0};

static inline RGB rgb(uint32_t c) { return {uint8_t(c >> 16), uint8_t(c >> 8), uint8_t(c)}; }
static inline RGB mix(RGB a, RGB b, float t) {
  if (t <= 0) return a;
  if (t >= 1) return b;
  return {uint8_t(a.r + (b.r - a.r) * t), uint8_t(a.g + (b.g - a.g) * t), uint8_t(a.b + (b.b - a.b) * t)};
}
static inline float luma(RGB c) { return 0.2126f * c.r + 0.7152f * c.g + 0.0722f * c.b; }
static inline uint16_t to565(RGB c) { return ((c.r & 0xF8) << 8) | ((c.g & 0xFC) << 3) | (c.b >> 3); }
static inline RGB from565(uint16_t p) {
  return {uint8_t(((p >> 11) & 31) * 255 / 31), uint8_t(((p >> 5) & 63) * 255 / 63), uint8_t((p & 31) * 255 / 31)};
}
static inline float clamp01(float v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }
static inline float smooth(float t) { t = clamp01(t); return t * t * (3 - 2 * t); }
static inline float easeOut(float t) { t = clamp01(t); return 1 - (1 - t) * (1 - t) * (1 - t); }

// ---- The canvas: one strip of the screen, addressed in screen coordinates ---------
struct Canvas {
  uint16_t* buf;      // W x sh pixels, RGB565 with the bytes swapped (what the display wants)
  int oy, sh;         // this strip covers screen rows [oy, oy + sh)
  int x0, y0, x1, y1; // clip rectangle (screen coordinates, end exclusive)
  void reset() { x0 = 0; y0 = oy; x1 = W; y1 = oy + sh; }
  void clip(int ax0, int ay0, int ax1, int ay1) {  // intersects with the strip
    x0 = ax0 < 0 ? 0 : ax0;
    x1 = ax1 > W ? W : ax1;
    y0 = ay0 < oy ? oy : ay0;
    y1 = ay1 > oy + sh ? oy + sh : ay1;
  }
  bool hits(int ya, int yb) const { return yb > y0 && ya < y1; }   // do rows [ya, yb) show here?
};

static inline void unpack(uint16_t v, int& r, int& g, int& b) {
  v = (v >> 8) | (v << 8);
  int r5 = v >> 11, g6 = (v >> 5) & 63, b5 = v & 31;
  r = (r5 << 3) | (r5 >> 2);
  g = (g6 << 2) | (g6 >> 4);
  b = (b5 << 3) | (b5 >> 2);
}
static inline uint16_t pack(int r, int g, int b) {
  uint16_t v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3);
  return (v >> 8) | (v << 8);
}
// a: 0..256
static inline void blendPx(uint16_t* d, RGB c, int a) {
  int r, g, b;
  unpack(*d, r, g, b);
  r += ((c.r - r) * a) >> 8;
  g += ((c.g - g) * a) >> 8;
  b += ((c.b - b) * a) >> 8;
  *d = pack(r, g, b);
}

// ---- Anti-aliased shapes (positions may be fractional: smooth motion) --------------
template <typename Cov>
static void raster(Canvas& c, float bx0, float by0, float bx1, float by1, RGB col, float alpha, Cov&& cov) {
  int xa = (int)floorf(bx0), xb = (int)ceilf(bx1), ya = (int)floorf(by0), yb = (int)ceilf(by1);
  if (xa < c.x0) xa = c.x0;
  if (xb > c.x1) xb = c.x1;
  if (ya < c.y0) ya = c.y0;
  if (yb > c.y1) yb = c.y1;
  const float k = alpha * 256;
  for (int y = ya; y < yb; y++) {
    uint16_t* row = c.buf + (y - c.oy) * W;
    for (int x = xa; x < xb; x++) {
      float a = cov(x + 0.5f, y + 0.5f);
      if (a <= 0) continue;
      int ai = (int)(a * k);
      if (ai > 0) blendPx(row + x, col, ai > 256 ? 256 : ai);
    }
  }
}

void fillRect(Canvas& c, float x, float y, float w, float h, RGB col, float alpha = 1) {
  raster(c, x, y, x + w, y + h, col, alpha, [&](float px, float py) {
    return clamp01(fminf(px - x + 0.5f, x + w - px + 0.5f)) * clamp01(fminf(py - y + 0.5f, y + h - py + 0.5f));
  });
}

void fillRoundRect(Canvas& c, float x, float y, float w, float h, float r, RGB col, float alpha = 1) {
  const float hx = w * 0.5f, hy = h * 0.5f, cx = x + hx, cy = y + hy;
  r = fminf(r, fminf(hx, hy));
  const float ix = hx - r, iy = hy - r;
  raster(c, x - 1, y - 1, x + w + 1, y + h + 1, col, alpha, [&](float px, float py) {
    float qx = fabsf(px - cx) - ix, qy = fabsf(py - cy) - iy;
    float d = (qx > 0 && qy > 0) ? sqrtf(qx * qx + qy * qy) - r : fmaxf(qx, qy) - r;
    return clamp01(0.5f - d);
  });
}

void fillCircle(Canvas& c, float cx, float cy, float r, RGB col, float alpha = 1) {
  raster(c, cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1, col, alpha, [&](float px, float py) {
    float dx = px - cx, dy = py - cy;
    return clamp01(r + 0.5f - sqrtf(dx * dx + dy * dy));
  });
}

void line(Canvas& c, float ax, float ay, float bx, float by, float wd, RGB col, float alpha = 1) {
  const float hw = wd * 0.5f, dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
  raster(c, fminf(ax, bx) - hw - 1, fminf(ay, by) - hw - 1, fmaxf(ax, bx) + hw + 1, fmaxf(ay, by) + hw + 1, col, alpha,
         [&](float px, float py) {
           float t = l2 > 0 ? clamp01(((px - ax) * dx + (py - ay) * dy) / l2) : 0;
           float qx = ax + dx * t - px, qy = ay + dy * t - py;
           return clamp01(hw + 0.5f - sqrtf(qx * qx + qy * qy));
         });
}

// A square RGB565 picture (src: n x n, native byte order) at its own size, at a whole-pixel
// position: a straight copy, blended only when fading.
void pictureExact(Canvas& c, int x, int y, int n, const uint16_t* src, float alpha = 1) {
  if (alpha <= 0) return;
  const int xa = max(c.x0, x), xb = min(c.x1, x + n), ya = max(c.y0, y), yb = min(c.y1, y + n);
  const int ai = int(clamp01(alpha) * 256);
  for (int py = ya; py < yb; py++) {
    const uint16_t* s = src + (py - y) * n;
    uint16_t* row = c.buf + (py - c.oy) * W;
    for (int px = xa; px < xb; px++) {
      uint16_t v = s[px - x];
      if (ai >= 256) row[px] = (v >> 8) | (v << 8);
      else blendPx(row + px, from565(v), ai);
    }
  }
}

// A round piece of a square picture (src: n x n), turned by `angle` radians: a picture disc.
void disc(Canvas& c, float cx, float cy, float r, const uint16_t* src, int n, float angle, float alpha = 1) {
  if (alpha <= 0) return;
  int xa = (int)(cx - r - 1), xb = (int)(cx + r) + 2, ya = (int)(cy - r - 1), yb = (int)(cy + r) + 2;
  if (xa < c.x0) xa = c.x0;
  if (xb > c.x1) xb = c.x1;
  if (ya < c.y0) ya = c.y0;
  if (yb > c.y1) yb = c.y1;
  const float ca = cosf(angle), sa = sinf(angle), k = (n * 0.5f) / r, mid = n * 0.5f - 0.5f;
  for (int y = ya; y < yb; y++) {
    uint16_t* row = c.buf + (y - c.oy) * W;
    float dy = y + 0.5f - cy;
    for (int x = xa; x < xb; x++) {
      float dx = x + 0.5f - cx, d = sqrtf(dx * dx + dy * dy);
      float cov = clamp01(r + 0.5f - d) * alpha;
      if (cov <= 0) continue;
      float u = (ca * dx + sa * dy) * k + mid, v = (-sa * dx + ca * dy) * k + mid;
      u = u < 0 ? 0 : (u > n - 1.001f ? n - 1.001f : u);
      v = v < 0 ? 0 : (v > n - 1.001f ? n - 1.001f : v);
      int u0 = (int)u, v0 = (int)v, fu = int((u - u0) * 256), fv = int((v - v0) * 256);
      RGB p00 = from565(src[v0 * n + u0]), p01 = from565(src[v0 * n + u0 + 1]);
      RGB p10 = from565(src[(v0 + 1) * n + u0]), p11 = from565(src[(v0 + 1) * n + u0 + 1]);
      auto bil = [&](int a, int b, int cc, int dd) {
        int top = a * (256 - fu) + b * fu, bot = cc * (256 - fu) + dd * fu;
        return uint8_t((top * (256 - fv) + bot * fv) >> 16);
      };
      RGB p{bil(p00.r, p01.r, p10.r, p11.r), bil(p00.g, p01.g, p10.g, p11.g), bil(p00.b, p01.b, p10.b, p11.b)};
      blendPx(row + x, p, int(cov * 256));
    }
  }
}

// A black vinyl record: fine grooves and two soft reflections (the reflections stay put
// while the record turns, like on a real one). The label is drawn on top by the caller.
void vinyl(Canvas& c, float cx, float cy, float r, float labelR, float alpha = 1) {
  int xa = (int)(cx - r - 1), xb = (int)(cx + r) + 2, ya = (int)(cy - r - 1), yb = (int)(cy + r) + 2;
  if (xa < c.x0) xa = c.x0;
  if (xb > c.x1) xb = c.x1;
  if (ya < c.y0) ya = c.y0;
  if (yb > c.y1) yb = c.y1;
  for (int y = ya; y < yb; y++) {
    uint16_t* row = c.buf + (y - c.oy) * W;
    float dy = y + 0.5f - cy;
    for (int x = xa; x < xb; x++) {
      float dx = x + 0.5f - cx, d2 = dx * dx + dy * dy, d = sqrtf(d2);
      float cov = clamp01(r + 0.5f - d) * alpha;
      if (cov <= 0) continue;
      float v = 16;
      if (d > labelR + 2 && d < r - 1.5f) {
        v += 5 * cosf(d * 2.4f);                                    // grooves
        float s = d2 > 1 ? (2 * dx * dy) / d2 : 0;                  // sin(2*angle): two lobes
        v += 34 * s * s * s * s * (s > 0 ? 1 : 0.45f);              // reflections
      }
      if (d >= r - 1.5f) v = 30;                                    // the rim
      uint8_t g = uint8_t(v > 255 ? 255 : v);
      blendPx(row + x, RGB{g, g, uint8_t(g + 2 > 255 ? 255 : g + 2)}, int(cov * 256));
    }
  }
}

// ---- Text ------------------------------------------------------------------------------
static inline uint32_t nextChar(const char*& s, const char* end) {
  uint8_t c = (uint8_t)*s++;
  if (c < 0x80) return c;
  if ((c >> 5) == 6 && s < end) return ((c & 31) << 6) | (*s++ & 63);
  if ((c >> 4) == 14 && s + 1 < end) {
    uint32_t r = ((c & 15) << 12) | ((s[0] & 63) << 6) | (s[1] & 63);
    s += 2;
    return r;
  }
  while (s < end && ((uint8_t)*s & 0xC0) == 0x80) s++;  // 4-byte sequences / junk: skip
  return 0xFFFD;
}

static const Glyph* glyphOf(const Font& f, uint32_t cp) {
  int lo = 0, hi = f.count - 1;
  while (lo <= hi) {
    int mid = (lo + hi) >> 1;
    uint16_t c = f.glyphs[mid].code;
    if (c == cp) return &f.glyphs[mid];
    if (c < cp) lo = mid + 1;
    else hi = mid - 1;
  }
  return nullptr;
}

int textWidth(const Font& f, const char* s, int len = -1) {
  if (len < 0) len = strlen(s);
  const char* end = s + len;
  int w = 0;
  while (s < end) {
    const Glyph* g = glyphOf(f, nextChar(s, end));
    w += g ? g->adv : f.space;
  }
  return w;
}

int charCount(const char* s, int len) {   // characters (not bytes) in s
  const char* end = s + len;
  int n = 0;
  while (s < end) {
    nextChar(s, end);
    n++;
  }
  return n;
}

// How many bytes of s fit into maxW pixels (at least one character).
int fitBytes(const Font& f, const char* s, int len, int maxW) {
  const char *p = s, *end = s + len;
  int w = 0;
  while (p < end) {
    const char* q = p;
    const Glyph* g = glyphOf(f, nextChar(q, end));
    w += g ? g->adv : f.space;
    if (w > maxW && p > s) break;
    p = q;
  }
  return int(p - s);
}

// 0 not a letter, 1 consonant, 2 vowel, 3 й ь ъ (Latin, Cyrillic and the Kazakh letters)
static int letterKind(uint32_t c) {
  if (c < 0x80) {
    c |= 32;
    return c < 'a' || c > 'z' ? 0 : strchr("aeiouy", c) ? 2 : 1;
  }
  if (c >= 0xC0 && c < 0x100) {   // Latin-1 letters with accents
    if (c == 0xD7 || c == 0xF7) return 0;
    c |= 32;
    return (c <= 0xE6 || (c >= 0xE8 && c <= 0xEF) || (c >= 0xF2 && c <= 0xF6) || (c >= 0xF8 && c <= 0xFD) || c == 0xFF) ? 2 : 1;
  }
  if (c >= 0x100 && c < 0x180) {  // Latin Extended-A
    static const uint16_t vowels[][2] = {{0x100, 0x105}, {0x112, 0x11B}, {0x128, 0x131}, {0x14C, 0x153}, {0x168, 0x173}, {0x176, 0x178}};
    for (auto& r : vowels) if (c >= r[0] && c <= r[1]) return 2;
    return 1;
  }
  if (c >= 0x400 && c < 0x500) {  // Cyrillic, to lower case first
    c = c < 0x410 ? c + 0x50 : c < 0x430 ? c + 0x20 : c >= 0x460 ? (c | 1) : c;
    switch (c) {
      case 0x439: case 0x44A: case 0x44C: return 3;                               // й ъ ь
      case 0x430: case 0x435: case 0x438: case 0x43E: case 0x443: case 0x44B:     // а е и о у ы
      case 0x44D: case 0x44E: case 0x44F: case 0x450: case 0x451: case 0x454:     // э ю я ѐ ё є
      case 0x456: case 0x457: case 0x45D: case 0x4AF: case 0x4B1: case 0x4D9:     // і ї ѝ ү ұ ә
      case 0x4E9: return 2;                                                       // ө
      default: return 1;
    }
  }
  return 0;
}

// A word wider than maxW gets split with a hyphen: how many bytes go before it. Between
// syllables where it can (both parts keep a vowel and two letters, й ь ъ stay with the
// letter before them), otherwise simply where the room ends.
int splitWord(const Font& f, const char* s, int len, int maxW) {
  const int fit = fitBytes(f, s, len, maxW - textWidth(f, "-", 1));
  int at[64], kind[64], n = 0;
  for (const char *p = s, *e = s + len; p < e && n < 64;) {
    at[n] = int(p - s);
    kind[n++] = letterKind(nextChar(p, e));
  }
  auto fine = [&](int a, int b) {   // two letters and a vowel in [a, b)
    int letters = 0;
    bool vowel = false;
    for (int i = a; i < b; i++) letters += kind[i] > 0, vowel |= kind[i] == 2;
    return letters >= 2 && vowel;
  };
  for (int i = n - 1; i >= 2; i--) {   // before character i; the rightmost that fits
    if (at[i] > fit) continue;
    const int a = kind[i - 1], b = kind[i], c = i + 1 < n ? kind[i + 1] : 0;
    const bool syllable = s[at[i - 1]] == '-' || a == 3 || (a == 1 && b == 1) ||
                          (a == 2 && b == 1 && c == 2) || (a == 2 && b == 2 && kind[i - 2] == 1);
    if (syllable && b != 0 && b != 3 && fine(0, i) && fine(i, n)) return at[i];
  }
  return fit;
}

static void blitGlyph(Canvas& c, const Font& f, const Glyph* g, int gx, int gy, RGB col, int alpha) {
  int xa = gx < c.x0 ? c.x0 : gx, xb = gx + g->w > c.x1 ? c.x1 : gx + g->w;
  int ya = gy < c.y0 ? c.y0 : gy, yb = gy + g->h > c.y1 ? c.y1 : gy + g->h;
  if (xa >= xb || ya >= yb) return;
  const int rowBytes = (g->w + 1) / 2;
  const uint8_t* bm = f.bits + g->off;
  for (int y = ya; y < yb; y++) {
    const uint8_t* src = bm + (y - gy) * rowBytes;
    uint16_t* dst = c.buf + (y - c.oy) * W;
    for (int x = xa; x < xb; x++) {
      int i = x - gx;
      int a4 = (src[i >> 1] >> ((i & 1) ? 0 : 4)) & 15;
      if (!a4) continue;
      int a = (a4 * 17 * alpha) >> 8;   // 0..255 * alpha(0..256) -> 0..255
      if (a > 0) blendPx(dst + x, col, a + (a >> 7));
    }
  }
}

// Draws len bytes of s with the pen starting at x; returns where the pen ends up.
int drawText(Canvas& c, const Font& f, const char* s, int len, int x, int baseline, RGB col, float alpha = 1) {
  if (len < 0) len = strlen(s);
  if (alpha <= 0.004f || baseline - f.ascent >= c.y1 || baseline + f.descent < c.y0) return x;
  const int ai = int(clamp01(alpha) * 256);
  const char* end = s + len;
  while (s < end) {
    const Glyph* g = glyphOf(f, nextChar(s, end));
    if (!g) { x += f.space; continue; }
    if (g->w && x + g->dx < c.x1 && x + g->dx + g->w > c.x0) blitGlyph(c, f, g, x + g->dx, baseline - g->dy, col, ai);
    x += g->adv;
  }
  return x;
}

enum Align : uint8_t { LEFT, CENTER, RIGHT };
void text(Canvas& c, const Font& f, const char* s, int x, int baseline, RGB col, float alpha = 1, Align al = LEFT) {
  if (baseline - f.ascent >= c.y1 || baseline + f.descent < c.y0) return;   // not in this strip
  int len = strlen(s);
  if (al != LEFT) x -= al == CENTER ? textWidth(f, s, len) / 2 : textWidth(f, s, len);
  drawText(c, f, s, len, x, baseline, col, alpha);
}

// ---- Strips and the display --------------------------------------------------------------
LGFX lcd;
uint16_t* stripBuf[2] = {nullptr, nullptr};
int stripIdx = 0;
uint16_t bgFill = 0;   // the background colour, RGB565 with the bytes swapped

void setBackground(RGB c) {
  uint16_t v = to565(c);
  bgFill = (v >> 8) | (v << 8);
}

// Draw a whole frame: draw(canvas) is called for each strip after it's filled with the background.
template <typename F>
void renderFrame(F&& draw) {
  if (!stripBuf[0] || !stripBuf[1]) return;
  lcd.startWrite();
  for (int sy = 0; sy < H; sy += STRIP_H) {
    uint16_t* buf = stripBuf[stripIdx];
    stripIdx ^= 1;
    for (int i = 0; i < W * STRIP_H; i++) buf[i] = bgFill;
    Canvas c{buf, sy, STRIP_H, 0, 0, 0, 0};
    c.reset();
    draw(c);
    lcd.pushImageDMA(0, sy, W, STRIP_H, (const lgfx::swap565_t*)buf);
  }
  lcd.endWrite();
}

bool begin(uint8_t rotation, bool invert, bool bgr) {
  lcd.init();
  lcd.setRotation(rotation);
  lcd.invertDisplay(invert);
  lcd.setBgr(bgr);
  lcd.fillScreen(0);
  for (auto& b : stripBuf) {
#ifdef LYRICS_HOST
    b = (uint16_t*)malloc(W * STRIP_H * 2);
#else
    b = (uint16_t*)heap_caps_malloc(W * STRIP_H * 2, MALLOC_CAP_DMA | MALLOC_CAP_8BIT);
#endif
  }
  return stripBuf[0] && stripBuf[1];
}

}  // namespace gfx

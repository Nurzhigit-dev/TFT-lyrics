// Drawing basics: colours, the strip renderer, backgrounds, text and small icons.
//
// The screen is drawn in horizontal strips (320x40 px) into two small off-screen
// buffers: while one strip is being sent to the display by DMA, the next one is
// drawn. No PSRAM needed, and nothing ever flickers.
#pragma once
#include <math.h>
#include "display.h"

namespace gfx {

using lgfx::textdatum_t;

constexpr int W = 320, H = 240;
constexpr int STRIP_H = 40;
constexpr int BG_W = 64, BG_H = 48;   // the blurred cover the PC sends; stretched 5x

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
static inline RGB from565(uint16_t p) {
  return {uint8_t(((p >> 11) & 31) * 255 / 31), uint8_t(((p >> 5) & 63) * 255 / 63), uint8_t((p & 31) * 255 / 31)};
}
static inline float clamp01(float v) { return v < 0 ? 0 : (v > 1 ? 1 : v); }
static inline float smooth(float t) { t = clamp01(t); return t * t * (3 - 2 * t); }
static inline float easeOut(float t) { t = clamp01(t); return 1 - (1 - t) * (1 - t) * (1 - t); }

// ---- Hardware, fonts --------------------------------------------------------------
LGFX lcd;
LGFX_Sprite strips[2] = {LGFX_Sprite(&lcd), LGFX_Sprite(&lcd)};
int stripIdx = 0;
bool stripsOk = false;

// ---- Backgrounds ---------------------------------------------------------------------
// Gradient: a vertical gradient, ordered-dithered. Image: the blurred cover from the PC,
// stretched 5x with bilinear filtering and dithered while drawing. Black: black.
enum class Bg : uint8_t { Gradient, Image, Black };
Bg bgKind = Bg::Gradient;
RGB bgRow[H];                  // average background colour of each screen row (text colours mix with it)
uint16_t gradPat[H][4];        // gradient: dithered RGB565 (byte-swapped) per row, per x&3
uint16_t bgImg[BG_W * BG_H];   // the cover background as received (RGB565)
uint8_t bgR[BG_H][BG_W], bgG[BG_H][BG_W], bgB[BG_H][BG_W];
bool bgImgOk = false;

static const uint8_t BAYER4[4][4] = {{0, 8, 2, 10}, {12, 4, 14, 6}, {3, 11, 1, 9}, {15, 7, 13, 5}};

void setGradient(RGB top, RGB bot) {
  bgKind = Bg::Gradient;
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
      gradPat[y][i] = (c >> 8) | (c << 8);
    }
  }
}

void setBlack() {
  bgKind = Bg::Black;
  for (int y = 0; y < H; y++) bgRow[y] = BLACK;
}

// Source row position of screen row y, in 1/256 units: (y + 0.5) / 5 - 0.5
static inline void bgRows(int y, int& a, int& b, int& f) {
  int v = ((2 * y + 1) * 256) / 10 - 128;
  int v0 = v >= 0 ? v >> 8 : -1;
  f = v - v0 * 256;
  a = v0 < 0 ? 0 : (v0 >= BG_H ? BG_H - 1 : v0);
  b = v0 + 1 >= BG_H ? BG_H - 1 : (v0 + 1 < 0 ? 0 : v0 + 1);
}

// Call once bgImg has been completely received. (A new background arrives in pieces
// while the previous one is still on screen, so drawing never reads bgImg itself.)
void unpackImage() {
  for (int i = 0; i < BG_W * BG_H; i++) {
    RGB c = from565(bgImg[i]);
    bgR[i / BG_W][i % BG_W] = c.r;
    bgG[i / BG_W][i % BG_W] = c.g;
    bgB[i / BG_W][i % BG_W] = c.b;
  }
}

// Draw with the unpacked cover background from now on.
void useImage() {
  for (int y = 0; y < H; y++) {
    int a, b, f;
    bgRows(y, a, b, f);
    uint32_t sr = 0, sg = 0, sb = 0;
    for (int x = 0; x < BG_W; x++) {
      sr += bgR[a][x] * (256 - f) + bgR[b][x] * f;
      sg += bgG[a][x] * (256 - f) + bgG[b][x] * f;
      sb += bgB[a][x] * (256 - f) + bgB[b][x] * f;
    }
    bgRow[y] = {uint8_t(sr / (256 * BG_W)), uint8_t(sg / (256 * BG_W)), uint8_t(sb / (256 * BG_W))};
  }
  bgKind = Bg::Image;
}

static inline RGB bgAt(int y) { return bgRow[y < 0 ? 0 : (y >= H ? H - 1 : y)]; }

// Stretch the 64x48 cover background over a strip: bilinear, then ordered dither to RGB565.
// Colours are kept as 5/6/5-bit levels << 11 so the dither is just "add a threshold, shift".
static void fillImage(uint16_t* buf, int sy, int sh) {
  static int32_t cr[BG_W], cg[BG_W], cb[BG_W];
  for (int r = 0; r < sh; r++) {
    int y = sy + r, a, b, f;
    bgRows(y, a, b, f);
    for (int i = 0; i < BG_W; i++) {
      cr[i] = ((bgR[a][i] * (256 - f) + bgR[b][i] * f) * 3983) >> 12;   // * 31*2048/65280
      cg[i] = ((bgG[a][i] * (256 - f) + bgG[b][i] * f) * 8096) >> 12;   // * 63*2048/65280
      cb[i] = ((bgB[a][i] * (256 - f) + bgB[b][i] * f) * 3983) >> 12;
    }
    const uint8_t* bay = BAYER4[y & 3];
    uint16_t* row = buf + r * W;
    auto put = [&](int x, int32_t R, int32_t G, int32_t B) {
      int32_t t = (bay[x & 3] * 2 + 1) * 64;
      uint16_t c = uint16_t((((R + t) >> 11) << 11) | (((G + t) >> 11) << 5) | ((B + t) >> 11));
      row[x] = (c >> 8) | (c << 8);
    };
    put(0, cr[0], cg[0], cb[0]);
    put(1, cr[0], cg[0], cb[0]);
    for (int i = 0; i < BG_W - 1; i++) {     // source pixel i is centred on screen x = 5i + 2
      int32_t R = cr[i], G = cg[i], B = cb[i];
      int32_t dR = (cr[i + 1] - R) / 5, dG = (cg[i + 1] - G) / 5, dB = (cb[i + 1] - B) / 5;
      for (int k = 0, x = 5 * i + 2; k < 5; k++, x++) {
        put(x, R, G, B);
        R += dR; G += dG; B += dB;
      }
    }
    for (int x = 5 * (BG_W - 1) + 2; x < W; x++) put(x, cr[BG_W - 1], cg[BG_W - 1], cb[BG_W - 1]);
  }
}

void fillBg(LGFX_Sprite& s, int sy, int sh) {
  uint16_t* buf = (uint16_t*)s.getBuffer();
  if (bgKind == Bg::Image) {
    fillImage(buf, sy, sh);
  } else if (bgKind == Bg::Black) {
    memset(buf, 0, W * sh * 2);
  } else {
    for (int r = 0; r < sh; r++) {
      const uint16_t* p = gradPat[sy + r];
      uint16_t* row = buf + r * W;
      for (int x = 0; x < W; x += 4) {
        row[x] = p[0]; row[x + 1] = p[1]; row[x + 2] = p[2]; row[x + 3] = p[3];
      }
    }
  }
}

// Draw a region of the screen strip by strip. draw(sprite, stripTopY, stripHeight)
// draws in screen coordinates shifted by -stripTopY.
template <typename F>
void renderRegion(int y0, int h, F&& draw) {
  if (!stripsOk || h <= 0) return;
  if (y0 < 0) { h += y0; y0 = 0; }
  if (y0 + h > H) h = H - y0;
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

// Clip to screen rows [y0, y1) and columns [x0, x1) inside a strip that starts at screen row oy.
static inline void clipTo(LGFX_Sprite& s, int oy, int sh, int x0, int y0, int x1, int y1) {
  int a = max(0, y0 - oy), b = min(sh, y1 - oy);
  x0 = max(0, x0);
  x1 = min(W, x1);
  if (b <= a || x1 <= x0) s.setClipRect(0, 0, 0, 0);
  else s.setClipRect(x0, a, x1 - x0, b - a);
}

// ---- Text --------------------------------------------------------------------------
lgfx::PointerWrapper wLyrics, wLyricsL, wTitle, wSmall, wClock;
lgfx::VLWfont fLyrics, fLyricsL, fTitle, fSmall, fClock;

void text(LGFX_Sprite& s, const lgfx::IFont* f, const char* str, int x, int y, RGB c,
          textdatum_t datum = textdatum_t::baseline_left) {
  s.setFont(f);
  s.setTextDatum(datum);
  s.setTextColor(u32(c));  // foreground only = anti-aliased over the background
  s.drawString(str, x, y);
}

int textW(const lgfx::IFont* f, const char* str) { return lcd.textWidth(str, f); }

// ---- Icons ---------------------------------------------------------------------------
void noteIcon(LGFX_Sprite& s, int cx, int cy, int sz, RGB c) {
  // An eighth note: head, stem and flag.
  int hr = max(2, sz * 22 / 100);
  int hx = cx - sz / 5, hy = cy + sz * 28 / 100;
  s.fillSmoothCircle(hx, hy, hr, u32(c));
  int sx = hx + hr - 1;
  s.fillRect(sx - 1, cy - sz * 42 / 100, max(2, sz / 10), hy - (cy - sz * 42 / 100), u32(c));
  s.drawWideLine(sx, cy - sz * 42 / 100, sx + sz * 30 / 100, cy - sz * 15 / 100, max(1.0f, sz / 14.0f), u32(c));
}

void pauseIcon(LGFX_Sprite& s, int cx, int cy, int h, RGB c) {
  int bw = max(2, h / 3);
  s.fillRect(cx - bw - 1, cy - h / 2, bw, h, u32(c));
  s.fillRect(cx + 1, cy - h / 2, bw, h, u32(c));
}

// Three dots; `progress` 0..1 lights them up one after another; they breathe while `alive`.
void dots(LGFX_Sprite& s, int cx, int cy, float progress, RGB dim, RGB lit, bool alive = true) {
  float breathe = alive ? 0.5f + 0.5f * sinf(millis() * 0.0042f) : 0.5f;
  for (int k = 0; k < 3; k++) {
    float on = clamp01(progress * 3.0f - k);
    float r = 3.6f + (on > 0 && on < 1 ? 1.2f * breathe : (on >= 1 ? 1.0f : 0.4f * breathe));
    s.fillSmoothCircle(cx + (k - 1) * 15, cy, (int)lroundf(r), u32(mix(dim, lit, on)));
  }
}

// A square picture (RGB565, size x size) with rounded corners, anti-aliased against the background.
void picture(LGFX_Sprite& s, int oy, int sh, int x0, int y0, int size, const uint16_t* px, int radius) {
  uint16_t* buf = (uint16_t*)s.getBuffer();
  for (int yy = 0; yy < size; yy++) {
    int y = y0 + yy - oy;
    if (y < 0 || y >= sh) continue;
    for (int xx = 0; xx < size; xx++) {
      int x = x0 + xx;
      if (x < 0 || x >= W) continue;
      float cov = 1;
      int cx = xx < radius ? radius - xx : (xx >= size - radius ? xx - (size - 1 - radius) : 0);
      int cy = yy < radius ? radius - yy : (yy >= size - radius ? yy - (size - 1 - radius) : 0);
      if (cx && cy) {
        float dx = cx - 0.5f, dy = cy - 0.5f;
        cov = clamp01(radius - sqrtf(dx * dx + dy * dy) + 0.5f);
        if (cov <= 0) continue;
      }
      uint16_t p = px[yy * size + xx];
      if (cov < 1) {
        uint16_t under = buf[y * W + x];
        under = (under >> 8) | (under << 8);
        p = to565(mix(from565(under), from565(p), cov));
      }
      buf[y * W + x] = (p >> 8) | (p << 8);
    }
  }
}

// Soft dark halo under a picture: darkens what's already drawn, fading out over `spread` px.
void shadow(LGFX_Sprite& s, int oy, int sh, int x0, int y0, int size, int radius, int spread, float strength) {
  uint16_t* buf = (uint16_t*)s.getBuffer();
  const int drop = spread / 3;                       // light comes from above
  const float half = size * 0.5f, cx = x0 + half, cy = y0 + drop + half, in = half - radius;
  for (int y = y0 + drop - spread; y < y0 + drop + size + spread; y++) {
    int ly = y - oy;
    if (ly < 0 || ly >= sh) continue;
    for (int x = x0 - spread; x < x0 + size + spread; x++) {
      if (x < 0 || x >= W) continue;
      float qx = fabsf(x + 0.5f - cx) - in, qy = fabsf(y + 0.5f - cy) - in;
      float ox = qx > 0 ? qx : 0, oy2 = qy > 0 ? qy : 0;
      float d = sqrtf(ox * ox + oy2 * oy2) + fminf(fmaxf(qx, qy), 0.0f) - radius;   // distance to the rounded square
      float a = strength * (1 - smooth(d / spread));
      if (a <= 0.01f) continue;
      uint16_t p = buf[ly * W + x];
      p = (p >> 8) | (p << 8);
      p = to565(scale(from565(p), 1 - a));
      buf[ly * W + x] = (p >> 8) | (p << 8);
    }
  }
}

bool begin(uint8_t rotation, bool invert, bool bgr) {
  lcd.init();
  lcd.setRotation(rotation);
  lcd.invertDisplay(invert);
  lcd.setBgr(bgr);
  lcd.fillScreen(TFT_BLACK);
  stripsOk = true;
  for (auto& s : strips) {
    s.setColorDepth(16);
    s.setPsram(false);
    stripsOk &= s.createSprite(W, STRIP_H) != nullptr;
  }
  return stripsOk;
}

}  // namespace gfx

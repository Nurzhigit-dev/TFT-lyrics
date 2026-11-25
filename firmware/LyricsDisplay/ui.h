// Everything on the screen and how it moves.
//
// Two quiet styles:
//   Dark:  black. A rose on the right; the line being sung as a narrow justified column
//          hanging from the top of its petals.
//   White: white. A vinyl record and the cover as a picture disc slowly turning on the
//          left; the line in condensed black letters, in centred rows.
// In both, each word fades in the moment it's sung. No title bar, no times, no progress
// bar - just the words and the picture. Nothing shakes: text only ever appears, it never moves.
#pragma once
#include <stdio.h>
#include "gfx.h"
#include "model.h"
#include "src/rose.h"

namespace ui {
using namespace gfx;

Settings cfg;
constexpr int ART_BIG = 128;          // the cover the PC sends (square RGB565): the white style's picture disc

// ---- Style and layout ---------------------------------------------------------------
struct Style {
  bool white;
  RGB bg, ink, soft, faint;           // background, text, second line, small print
  const Font* font;                   // lyrics
  int lineH;
  int tx0, tx1;                       // where text may go (left / right edge)
  int colW;                           // dark: the column the words are justified in (a long word widens it)
  bool pic;                           // the picture is shown ("Picture: shown" in the panel)
} S;

constexpr int CY = 120;                                   // everything is centred on this row
constexpr int ROSE_X = 232 - ROSE_SIZE / 2, ROSE_Y = CY - ROSE_SIZE / 2;   // dark: the rose
constexpr int HANG_Y = ROSE_Y + ROSE_TOP;                 // dark: the text hangs from the top of its petals
constexpr float VIN_X = 52, DISC_X = 94, DISC_R = 36;     // white: record and picture disc

void computeMetrics() {
  S.white = cfg.theme == 1;
  S.pic = cfg.layout == 0;
  const bool large = cfg.size == 1;
  if (S.white) {
    S.bg = WHITE;
    S.ink = {16, 16, 18};
    S.soft = {118, 118, 124};
    S.faint = {172, 172, 178};
    S.font = large ? &font_white_l : &font_white;
    S.lineH = large ? 34 : 28;
    S.tx0 = S.pic ? 144 : 16;
    S.tx1 = S.pic ? 308 : 304;
  } else {
    S.bg = BLACK;
    S.ink = WHITE;
    S.soft = {138, 138, 142};
    S.faint = {84, 84, 88};
    S.font = large ? &font_dark_l : &font_dark;
    S.lineH = large ? 30 : 24;
    S.tx0 = S.pic ? W - ROSE_X - ROSE_RIGHT : 28;                   // the same margin as right of the rose
    S.tx1 = S.pic ? ROSE_X + ROSE_LEFT - 16 : W - 28;
    S.colW = min(S.tx1 - S.tx0, S.font->size * (S.pic ? 6 : 8));   // a few words a line, like a poem
  }
}

// Text hangs from the top of the rose (dark with the picture) or is centred on CY.
static bool hangs() { return !S.white && S.pic; }

// baseline of line k of a block of n lines
static int baselineOf(const Font& f, int lineH, int k, int n) {
  const int cap = f.size * 72 / 100;
  if (hangs()) {   // cap tops level with the top petals; moved up only if the block would run off the screen
    int top = max(14, min(HANG_Y, H - 14 - (cap + (n - 1) * lineH + f.descent)));
    return top + cap + k * lineH;
  }
  return CY - n * lineH / 2 + k * lineH + (lineH + cap) / 2;
}

// ---- Motion ------------------------------------------------------------------------
struct Motion {
  uint32_t last = 0;
  float dt = 0;
  float spin = 0;        // angle of the records (radians)
  float spinSpeed = 0;   // they turn while music plays and coast to a stop when paused
} mo;

void tick(bool playing) {
  uint32_t now = millis();
  float dt = mo.last ? (now - mo.last) / 1000.0f : 0;
  if (dt > 0.25f) dt = 0.25f;
  mo.last = now;
  mo.dt = dt;
  mo.spinSpeed += ((playing ? 0.6f : 0.0f) - mo.spinSpeed) * (1 - expf(-dt * 2.0f));   // ~10 s a turn
  mo.spin += mo.spinSpeed * dt;
  if (mo.spin > 6.2832f) mo.spin -= 6.2832f;
}

// ---- Colour of the record label: the song's accent, fading from the previous one ---------
RGB accent{139, 92, 246};
RGB accFrom{139, 92, 246}, accTo{139, 92, 246};
uint32_t accAt = 0;

void setAccentTarget(uint32_t acc) {
  RGB n = rgb(acc ? acc : DEFAULT_ACCENT);
  if (n.r == accTo.r && n.g == accTo.g && n.b == accTo.b) return;
  accFrom = accent;
  accTo = n;
  accAt = millis();
}

void updateAccent() { accent = mix(accFrom, accTo, accAt ? smooth((millis() - accAt) / 900.0f) : 1); }

// ---- Cover art ----------------------------------------------------------------------
uint16_t artBig[ART_BIG * ART_BIG];
bool hasArt = false;
uint32_t artAt = 0;    // the cover arrived (it fades in)
uint32_t songAt = 0;   // a new song started

float artFade() { return hasArt ? smooth((millis() - artAt) / 350.0f) : 0; }

void drawPicture(Canvas& c) {
  if (!S.pic) return;
  if (!S.white) {
    if (c.hits(ROSE_Y, ROSE_Y + ROSE_SIZE)) pictureExact(c, ROSE_X, ROSE_Y, ROSE_SIZE, rose_px);
    return;
  }
  if (!c.hits(CY - 40, CY + 40)) return;
  vinyl(c, VIN_X, CY, DISC_R, 12);
  RGB label = hasArt ? accent : RGB{150, 150, 156};
  fillCircle(c, VIN_X, CY, 12, label);
  const float ca = cosf(mo.spin), sa = sinf(mo.spin);
  auto rot = [&](float x, float y, float& ox, float& oy) { ox = VIN_X + ca * x - sa * y; oy = CY + sa * x + ca * y; };
  float ax, ay, bx, by;                                 // two printed lines on the label: you see it turn
  rot(-5, -6, ax, ay); rot(5, -6, bx, by);
  line(c, ax, ay, bx, by, 1.4f, WHITE, 0.85f);
  rot(-3.5f, -3, ax, ay); rot(3.5f, -3, bx, by);
  line(c, ax, ay, bx, by, 1.2f, WHITE, 0.6f);
  fillCircle(c, VIN_X, CY, 1.8f, S.bg);                 // the spindle hole
  if (hasArt) disc(c, DISC_X, CY, DISC_R, artBig, ART_BIG, mo.spin, artFade());
}

// ---- The line being sung --------------------------------------------------------------
// Laid out once when it becomes the current line: every word gets its place and the moment
// it's sung, then it only fills in. A line too long for the room is cut into pages - short
// blocks, like the phrases of a lyric video - and each page takes the place of the one
// before when its first word is sung. A word too wide for the room is split with a hyphen,
// so the text keeps its size.
struct Piece {         // one word (or part of a split one)
  uint16_t off, len;   // bytes of the line's text
  int16_t x, y;        // pen position, baseline
  int32_t at;          // when it appears (song ms)
  uint8_t page;
  bool hyphen;         // a split word goes on in the next row
};
constexpr int MAX_PIECES = 80, MAX_PAGES = 24;
struct Block {
  uint32_t track = 0;
  int line = -2;
  int n = 0, pages = 0;
  Piece p[MAX_PIECES];
  int32_t pageAt[MAX_PAGES];   // when each page comes up (song ms)
} blk;
int curLine = -1;

bool karaokeOn(const Track& tr, const Line& L) {
  return cfg.karaoke && tr.state == LyrState::Synced && L.endMs > L.ms + 200;
}

// How long the line is sung for: its pages (and with "karaoke" its words) are spread over it.
static int32_t singSpan(const Line& L, int pages) {
  if (L.endMs > L.ms + 200) return L.endMs - L.ms;
  return pages > 1 ? 2500 * pages : 0;   // not known: turn the pages every 2.5 s
}

// Rows on one page. Dark with the picture: no taller than the rose.
static int rowsPerPage() {
  if (S.white) return S.pic ? 3 : 4;
  const Font& f = *S.font;
  return max(2, min(6, ((S.pic ? ROSE_BOTTOM - ROSE_TOP : 216) - f.size * 72 / 100 - f.descent) / S.lineH + 1));
}

// Rows are shared out evenly over the pages: the page row r goes on, its place there, the page's rows.
static void pageOf(int r, int rows, int pages, int& page, int& k, int& onPage) {
  const int base = rows / pages, extra = rows % pages, big = extra * (base + 1);
  if (r < big) page = r / (base + 1), k = r % (base + 1), onPage = base + 1;
  else page = extra + (r - big) / base, k = (r - big) % base, onPage = base;
}

// End of the word starting at i (the next space or the end).
static int wordEnd(const char* t, int i, int n) {
  while (i < n && t[i] != ' ') i++;
  return i;
}

struct Word { int off, len, w, chars; bool hyphen; };

// The words of a line; one wider than maxW is split (with a hyphen).
static int splitWords(const Line& L, const Font& f, int maxW, Word* wd) {
  const int hyW = textWidth(f, "-", 1);
  const char* t = L.text.data();
  const int n = L.text.size();
  int nw = 0;
  for (int i = 0; i < n && nw < MAX_PIECES;) {
    while (i < n && t[i] == ' ') i++;
    const int j = wordEnd(t, i, n);
    while (i < j && nw < MAX_PIECES) {
      const int len = textWidth(f, t + i, j - i) > maxW ? splitWord(f, t + i, j - i, maxW) : j - i;
      const bool hy = i + len < j && t[i + len - 1] != '-';
      wd[nw++] = {i, len, textWidth(f, t + i, len) + (hy ? hyW : 0), charCount(t + i, len), hy};
      i += len;
    }
  }
  return nw;
}

// Greedy rows of at most w pixels: the row of each word; returns how many rows.
static int fillRows(const Word* wd, int nw, int sp, int w, int* rowOf) {
  int rows = 0, used = 0;
  for (int k = 0; k < nw; k++) {
    if (k && used + sp + wd[k].w > w) rows++, used = 0;
    used += (used ? sp : 0) + wd[k].w;
    rowOf[k] = rows;
  }
  return nw ? rows + 1 : 0;
}

// Dark: a justified column. White: centred rows of even length.
static void layoutLine(const Track& tr, const Line& L) {
  const Font& f = *S.font;
  const int maxW = S.tx1 - S.tx0, sp = f.space;
  static Word wd[MAX_PIECES];
  int rowOf[MAX_PIECES];
  const int nw = splitWords(L, f, maxW, wd);
  int widest = 0;
  for (int k = 0; k < nw; k++) widest = max(widest, wd[k].w);
  int rowW = min(maxW, max(S.colW, widest));             // dark: the column (a long word widens it)
  if (S.white) {                                         // the narrowest width that doesn't need more rows
    const int rows = fillRows(wd, nw, sp, maxW, rowOf);
    int lo = max(maxW / 2, min(maxW, widest)), hi = maxW;
    while (lo < hi) {
      int mid = (lo + hi) / 2;
      if (fillRows(wd, nw, sp, mid, rowOf) <= rows) hi = mid; else lo = mid + 1;
    }
    rowW = lo;
  }
  const int rows = fillRows(wd, nw, sp, rowW, rowOf);
  const int most = rowsPerPage(), pages = min(MAX_PAGES, (rows + most - 1) / most);
  const int32_t span = singSpan(L, pages);
  int total = 0;
  for (int k = 0; k < nw; k++) total += wd[k].chars + 1;
  const int x0 = S.pic ? S.tx0 : (W - rowW) / 2, cx = (S.tx0 + S.tx1) / 2;
  blk.n = 0;
  blk.pages = pages;
  int before = 0;
  for (int k = 0; k < nw;) {
    int page, r, onPage;
    pageOf(rowOf[k], rows, pages, page, r, onPage);
    int e = k, sum = 0;
    while (e < nw && rowOf[e] == rowOf[k]) sum += wd[e++].w;
    const int words = e - k;
    float gap = sp, x = x0;
    if (S.white) x = cx - (sum + sp * (words - 1)) / 2.0f;
    // dark: justified - the spaces stretch so the row fills the column (not a page's last row, not one word)
    else if (r < onPage - 1 && words > 1) gap = float(rowW - sum) / (words - 1);
    for (int q = k; q < e; q++) {
      const int32_t at = L.ms + int32_t((int64_t)span * before / max(1, total));
      if (r == 0 && q == k) blk.pageAt[page] = page ? at : L.ms;
      Piece& p = blk.p[blk.n++];
      p.off = wd[q].off;
      p.len = wd[q].len;
      p.hyphen = wd[q].hyphen;
      p.x = int16_t(lroundf(x));
      p.y = int16_t(baselineOf(f, S.lineH, r, onPage));
      p.at = karaokeOn(tr, L) ? at : blk.pageAt[page];
      p.page = page;
      before += wd[q].chars + 1;
      x += wd[q].w + gap;
    }
    k = e;
  }
}

void buildBlock(const Track& tr, int i) {
  blk.track = tr.id;
  blk.line = i;
  blk.n = 0;
  if (i >= 0 && i < (int)tr.lines.size() && !tr.lines[i].text.empty()) layoutLine(tr, tr.lines[i]);
}

void drawLine(Canvas& c, const Track& tr, int32_t pos, bool playing) {
  if (blk.track != tr.id || blk.line != curLine || !blk.n) return;
  const char* t = tr.lines[curLine].text.data();
  const Font& f = *S.font;
  int page = 0;
  for (int k = blk.pages - 1; k > 0; k--)
    if (pos + LYRICS_LEAD_MS >= blk.pageAt[k]) { page = k; break; }
  const float dim = playing ? 1.0f : 0.6f;
  for (int k = 0; k < blk.n; k++) {   // each word fades in when it's sung
    const Piece& p = blk.p[k];
    float a = p.page == page ? smooth((pos - p.at + 60) / 240.0f) * dim : 0;
    if (a <= 0) continue;
    int x = drawText(c, f, t + p.off, p.len, p.x, p.y, S.ink, a);
    if (p.hyphen) drawText(c, f, "-", 1, x, p.y, S.ink, a);
  }
}

// ---- Song title (before the singing starts, in long instrumental parts, no lyrics) -------
struct Info { bool on = false; float alpha = 0; const char* status = nullptr; } info;

void computeInfo(const Track& tr, int32_t pos) {
  info.on = false;
  info.status = nullptr;
  const uint32_t now = millis();
  float a = smooth((now - songAt) / 400.0f);
  switch (tr.state) {
    case LyrState::Loading: info.status = "looking for lyrics"; break;
    case LyrState::None: info.status = "no lyrics for this song"; break;
    case LyrState::Instrumental: info.status = "instrumental"; break;
    default: {
      if (tr.lines.empty()) break;
      int first = 0;
      while (first < (int)tr.lines.size() && tr.lines[first].text.empty()) first++;
      if (curLine >= 0 && curLine < (int)tr.lines.size() && !tr.lines[curLine].text.empty()) return;
      int32_t next = curLine + 1 < (int)tr.lines.size() ? tr.lines[curLine + 1].ms : tr.durMs;
      if (curLine < first) {                            // the intro: until just before the first words
        a = fminf(a, smooth((tr.lines[first < (int)tr.lines.size() ? first : 0].ms - 500 - pos) / 300.0f));
      } else {                                          // a long instrumental part
        int32_t from = curLine >= 0 ? tr.lines[curLine].ms : 0;
        if (next - from < 7000) return;
        a = smooth((pos - from - 1500) / 400.0f) * smooth((next - 800 - pos) / 300.0f);
      }
      if (a <= 0) return;
    }
  }
  info.on = true;
  info.alpha = a;
}

void drawInfo(Canvas& c, const Track& tr) {
  if (!info.on) return;
  const Font& f = S.white ? font_white : font_dark;
  const char* title = tr.title.empty() ? "Unknown title" : tr.title.c_str();
  const char* artist = tr.artist.c_str();
  const int areaW = S.tx1 - S.tx0, lineH = f.size * 6 / 5;
  // up to two rows of title, one of artist, one of status (cut to fit)
  int tl = strlen(title), al = strlen(artist);
  int t1 = textWidth(f, title, tl) > areaW ? fitBytes(f, title, tl, areaW) : tl;
  if (t1 < tl) {                                      // break the title at a space if possible
    int k = t1;
    while (k > 0 && title[k] != ' ') k--;
    if (k > 0) t1 = k;
  }
  const char* t2 = title + t1;
  while (*t2 == ' ') t2++;
  int t2l = strlen(t2);
  if (t2l) t2l = textWidth(f, t2, t2l) > areaW ? fitBytes(f, t2, t2l, areaW) : t2l;
  int a1 = textWidth(font_small, artist, al) > areaW ? fitBytes(font_small, artist, al, areaW) : al;
  // rows: title (1-2, big), artist (small), status (small, after a little gap); centred as a block
  const int rows = 1 + (t2l ? 1 : 0), smallH = 18;
  const int blockH = rows * lineH + (al ? smallH : 0) + (info.status ? smallH + 6 : 0);
  const int top = hangs() ? HANG_Y - (lineH - f.size * 72 / 100) / 2 : CY - blockH / 2, cx = (S.tx0 + S.tx1) / 2;
  auto put = [&](const Font& ff, const char* s, int len, int rowTop, int rowH, RGB col) {
    int x = hangs() ? S.tx0 : cx - textWidth(ff, s, len) / 2;
    drawText(c, ff, s, len, x, rowTop + (rowH + ff.size * 72 / 100) / 2, col, info.alpha);
  };
  int y = top;
  put(f, title, t1, y, lineH, S.ink);
  y += lineH;
  if (t2l) put(f, t2, t2l, y, lineH, S.ink), y += lineH;
  if (al) put(font_small, artist, a1, y, smallH, S.soft), y += smallH;
  if (info.status) put(font_small, info.status, strlen(info.status), y + 6, smallH, S.faint);
}

// ---- Toast: a short message in a pill at the bottom ------------------------------
struct Toast {
  char text[80] = "";
  uint32_t at = 0, until = 0;
  int w = 0;
  bool on = false;
} toast;

void showToast(const char* m, uint32_t ms, bool) {
  strlcpy(toast.text, m, sizeof toast.text);
  toast.w = min(W - 16, textWidth(font_small, toast.text) + 28);
  toast.at = millis();
  toast.until = toast.at + ms;
  toast.on = true;
}

void drawToast(Canvas& c) {
  const uint32_t now = millis();
  if (toast.on && (int32_t)(now - toast.until) >= 0) toast.on = false;
  if (!toast.on || !c.hits(H - 40, H - 10)) return;
  float a = smooth((now - toast.at) / 200.0f) * smooth((int32_t)(toast.until - now) / 220.0f);
  const float x = (W - toast.w) / 2.0f, y = H - 38;
  fillRoundRect(c, x, y, toast.w, 24, 12, S.white ? RGB{232, 232, 236} : RGB{34, 34, 38}, a);
  text(c, font_small, toast.text, W / 2, int(y) + 16, S.ink, a, CENTER);
}

// ---- The "now playing" screen ------------------------------------------------------
void renderTrack(const Track& tr, const PlayClock& clk, bool& seekJump) {
  const int32_t pos = clk.now();
  const bool playing = clk.playing;
  tick(playing);
  updateAccent();
  const bool hasLines = (tr.state == LyrState::Synced || tr.state == LyrState::Plain) && !tr.lines.empty();
  if (hasLines) {
    int32_t t = pos + LYRICS_LEAD_MS;
    int idx = lineIndexAt(tr.lines, t);
    // Ignore tiny backwards jitter right after a line change.
    if (!seekJump && idx < curLine && curLine < (int)tr.lines.size() && tr.lines[curLine].ms - t < 900) idx = curLine;
    curLine = idx;
    if (blk.track != tr.id || blk.line != curLine) buildBlock(tr, curLine);
  } else {
    curLine = -1;
  }
  seekJump = false;
  computeInfo(tr, pos);
  setBackground(S.bg);
  renderFrame([&](Canvas& c) {
    drawPicture(c);
    if (hasLines) drawLine(c, tr, pos, playing);
    drawInfo(c, tr);
    drawToast(c);
  });
}

// ---- Clock screen ------------------------------------------------------------------
struct ClockAnim { char shown[8] = ""; char prev[8] = ""; uint32_t at = 0; } ck;
constexpr int CLOCK_BASE = 128;

void renderIdle(const WallClock& wc, const Track&) {
  tick(false);
  int32_t sec = wc.now();
  char now[8] = "--:--", ampm[4] = "";
  if (sec >= 0) {
    int h = sec / 3600, m = sec / 60 % 60;
    if (!cfg.clock24) {
      strcpy(ampm, h < 12 ? "am" : "pm");
      h = h % 12 == 0 ? 12 : h % 12;
    }
    snprintf(now, sizeof now, "%d:%02d", h, m);
  }
  if (strcmp(now, ck.shown)) {
    strcpy(ck.prev, ck.shown[0] ? ck.shown : now);
    strcpy(ck.shown, now);
    ck.at = millis();
  }
  const float e = easeOut((millis() - ck.at) / 500.0f);
  const bool roll = e < 1 && strlen(ck.prev) == strlen(ck.shown);
  const float frac = ((millis() - wc.at) % 1000) / 1000.0f;
  const float colon = 0.35f + 0.65f * (0.5f + 0.5f * cosf(6.2832f * frac));
  setBackground(S.bg);
  renderFrame([&](Canvas& c) {
    const Font& f = font_clock;
    const int ampmW = ampm[0] ? textWidth(font_small, ampm) + 6 : 0;
    int pn = (W - textWidth(f, ck.shown) - ampmW) / 2, po = (W - textWidth(f, ck.prev) - ampmW) / 2;
    const int sy0 = c.y0, sy1 = c.y1;
    c.y0 = max(sy0, CLOCK_BASE - f.ascent - 2);   // digits change inside their own row, like a slot window
    c.y1 = min(sy1, CLOCK_BASE + 2);
    for (int i = 0; ck.shown[i]; i++) {
      const Glyph* gn = glyphOf(f, (uint8_t)ck.shown[i]);
      const Glyph* go = roll ? glyphOf(f, (uint8_t)ck.prev[i]) : gn;
      float a = ck.shown[i] == ':' ? colon : 1.0f;
      if (!roll || ck.shown[i] == ck.prev[i]) {
        drawText(c, f, ck.shown + i, 1, pn, CLOCK_BASE, S.ink, a);
      } else {
        const int d = f.ascent + 4;
        drawText(c, f, ck.prev + i, 1, po, CLOCK_BASE - int(d * e), S.ink, 1 - e);
        drawText(c, f, ck.shown + i, 1, pn, CLOCK_BASE + int(d * (1 - e)), S.ink, e);
      }
      pn += gn ? gn->adv : f.space;
      po += go ? go->adv : f.space;
    }
    c.y0 = sy0;
    c.y1 = sy1;
    if (ampm[0]) text(c, font_small, ampm, pn + 6, CLOCK_BASE - 44, S.soft);
    text(c, S.white ? font_white : font_dark, wc.date, W / 2, 166, S.soft, 1, CENTER);
    drawToast(c);
  });
}

// ---- Other screens -----------------------------------------------------------------
void cursor(Canvas& c, int x, int baseline, const Font& f, RGB col) {   // a blinking text cursor
  float a = (millis() / 530) % 2 ? 0.0f : 1.0f;
  fillRect(c, x + 2, baseline - f.size * 72 / 100, 2, f.size * 72 / 100 + 2, col, a);
}

void renderWait() {
  tick(false);
  setBackground(S.bg);
  renderFrame([&](Canvas& c) {
    const Font& f = S.white ? font_white : font_dark;
    const char* msg = "waiting for your pc";
    int w = textWidth(f, msg), x = (W - w) / 2;
    drawText(c, f, msg, -1, x, 118, S.ink);
    cursor(c, x + w, 118, f, S.ink);
    text(c, font_small, "run pc\\start.bat and keep this cable connected", W / 2, 146, S.soft, 1, CENTER);
    drawToast(c);
  });
}

// The first ~1.5 s after power-on: the name types itself out.
void renderBoot(uint32_t ms, int fwVersion) {
  setBackground(S.bg);
  char ver[24];
  snprintf(ver, sizeof ver, "firmware %d", fwVersion);
  renderFrame([&](Canvas& c) {
    const Font& f = S.white ? font_white : font_dark;
    const char* name = "lyrics display";
    int n = strlen(name), shown = min(n, int(ms / 55)), w = textWidth(f, name), x = (W - w) / 2;
    int pen = drawText(c, f, name, shown, x, 124, S.ink);
    cursor(c, pen, 124, f, S.ink);
    text(c, font_small, ver, W / 2, 150, S.soft, smooth((ms - 900.0f) / 300.0f), CENTER);
  });
}

void drawOff() {
  setBackground(BLACK);
  renderFrame([](Canvas&) {});
}

void drawTestScreen() {
  setBackground(BLACK);
  renderFrame([](Canvas& c) {
    text(c, font_dark, "colour test", W / 2, 32, WHITE, 1, CENTER);
    struct Sw { RGB c; const char* name; } sw[5] = {{{255, 0, 0}, "red"}, {{0, 255, 0}, "green"}, {{0, 0, 255}, "blue"},
                                                   {{255, 255, 255}, "white"}, {{0, 0, 0}, "black"}};
    for (int i = 0; i < 5; i++) {
      float x = 18 + i * 60;
      if (i == 4) fillRect(c, x - 1, 51, 46, 46, RGB{110, 110, 110});
      fillRect(c, x, 52, 44, 44, sw[i].c);
      text(c, font_small, sw[i].name, int(x) + 22, 116, WHITE, 1, CENTER);
    }
    text(c, font_small, "each square should match its name", W / 2, 150, RGB{200, 200, 200}, 1, CENTER);
    char st[64];
    snprintf(st, sizeof st, "invert: %s   ·   red/blue swap: %s", cfg.invert ? "on" : "off", cfg.bgr ? "on" : "off");
    text(c, font_small, st, W / 2, 172, RGB{200, 200, 200}, 1, CENTER);
    text(c, font_small, "fix it in the control panel: Screen tab", W / 2, 194, RGB{140, 140, 150}, 1, CENTER);
    text(c, font_small, "Қазақша  ·  Русский  ·  English", W / 2, 224, RGB{140, 140, 150}, 1, CENTER);
  });
}

// ---- Called by the protocol side ---------------------------------------------------
void invalidate() { blk.line = -2; }   // lines or settings changed: lay the current line out again

void onSong() {
  songAt = millis();
  hasArt = false;
  curLine = -1;
  invalidate();
}

void onLyrics() { invalidate(); }

void onArt() {
  hasArt = true;
  artAt = millis();
}

void begin() {}

}  // namespace ui

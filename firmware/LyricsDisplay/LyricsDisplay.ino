// ============================================================================
//  Lyrics Display - ESP32-S3 + 2.8" ST7789 (GMT028-05)
//
//  Shows synced song lyrics sent by the PC app (pc/lyrics_bridge.py) over USB.
//  Settings for your wiring / screen are in config.h.
//
//  Arduino IDE: Board "ESP32S3 Dev Module", USB CDC On Boot "Enabled".
//  Libraries:   LovyanGFX, ArduinoJson (Library Manager).
// ============================================================================
#include <ArduinoJson.h>
#include "config.h"
#include "model.h"
#include "ui.h"

#define FW_VERSION 1

// ---- Serial links -------------------------------------------------------------
// We listen on the native USB port AND on UART0 (the "COM"/CH340 port that some
// boards have), so it works whichever USB socket the cable is plugged into.
#if ARDUINO_USB_CDC_ON_BOOT
  #define USB_LINK Serial          // "USB CDC On Boot: Enabled" (recommended)
  #define UART_LINK Serial0
#else
  #define UART_LINK Serial         // CDC On Boot disabled: Serial is UART0
  #if ARDUINO_USB_MODE
    HWCDC usbLinkPort;             // ...so open the native USB port ourselves
    #define USB_LINK usbLinkPort
  #endif
#endif

struct Link {
  Stream* s = nullptr;
  std::string buf;
  bool overflow = false;
};
Link links[2];
int nLinks = 0;
Stream* replyTo = nullptr;

void sendLine(const char* s) {
  for (int i = 0; i < nLinks; i++) {
    if (replyTo && links[i].s != replyTo) continue;
    links[i].s->write((const uint8_t*)s, strlen(s));
    links[i].s->write('\n');
  }
}

// ---- State -------------------------------------------------------------------------
Mode mode = Mode::Boot;
Track track;
std::vector<Line> pending;          // lyric lines being received
uint32_t pendingId = 0;
LyrState pendingState = LyrState::Loading;
PlayClock clk;
bool seekJump = false;

uint32_t bootAt = 0, lastMsgAt = 0, lastNeedAt = 0;
bool connected = false;
char idleClock[16] = "", idleDate[64] = "";

bool dirtyAll = true, dirtyHeader = false, dirtyLyrics = false, dirtyFooter = false;
uint32_t lastHeaderAt = 0, lastDotsAt = 0, footerKey = 0;

Mode bootNext = Mode::Wait;

void setMode(Mode m) {
  if (mode == Mode::Boot) {  // keep the colour test up for its full time
    bootNext = m;
    return;
  }
  if (m == mode) return;
  mode = m;
  dirtyAll = true;
}

// ---- Helpers -------------------------------------------------------------------------
LyrState parseState(const char* s) {
  if (!strcmp(s, "sync")) return LyrState::Synced;
  if (!strcmp(s, "plain")) return LyrState::Plain;
  if (!strcmp(s, "none")) return LyrState::None;
  if (!strcmp(s, "inst")) return LyrState::Instrumental;
  return LyrState::Loading;
}

int b64val(char c) {
  if (c >= 'A' && c <= 'Z') return c - 'A';
  if (c >= 'a' && c <= 'z') return c - 'a' + 26;
  if (c >= '0' && c <= '9') return c - '0' + 52;
  if (c == '+') return 62;
  if (c == '/') return 63;
  return -1;
}

size_t b64decode(const char* in, uint8_t* out, size_t maxOut) {
  uint32_t acc = 0;
  int bits = 0;
  size_t n = 0;
  for (; *in; in++) {
    int v = b64val(*in);
    if (v < 0) continue;
    acc = (acc << 6) | v;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      if (n < maxOut) out[n++] = (acc >> bits) & 0xFF;
    }
  }
  return n;
}

void resetMarquees() {
  ui::mqTitle.textW = ui::textW(&ui::fTitle, track.title.c_str());
  ui::mqArtist.textW = ui::textW(&ui::fSmall, track.artist.c_str());
  ui::mqTitle.t0 = ui::mqArtist.t0 = millis();
}

// ---- Protocol (one JSON object per line, see pc/lyrics_bridge.py) --------------------
void onTrack(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  LyrState st = parseState(d["st"] | "load");
  bool newSong = id != track.id;
  if (newSong) {
    track = Track();
    track.id = id;
    ui::hasArt = false;
    ui::jumpTo(track, -1);
    clk.baseMs = 0;  // new song starts at 0:00 until the PC says otherwise
    clk.baseAt = millis();
  }
  track.title = (const char*)(d["ti"] | "");
  track.artist = (const char*)(d["ar"] | "");
  track.durMs = d["dur"] | 0;
  const char* acc = d["acc"];
  if (acc) track.accent = strtoul(acc, nullptr, 16);
  else if (newSong) track.accent = DEFAULT_ACCENT;
  clk.durMs = track.durMs;

  if (st == LyrState::Synced || st == LyrState::Plain) {
    pendingId = id;                  // the lines follow in "lines" messages
    pendingState = st;
    pending.clear();
    if (newSong || track.lines.empty()) track.state = LyrState::Loading;
  } else {
    track.state = st;
    track.lines.clear();
    track.rows.clear();
  }
  resetMarquees();
  setMode(Mode::Track);
  dirtyAll = true;
}

void onLines(JsonDocument& d) {
  if ((d["id"] | 0u) != pendingId) return;
  if ((size_t)(d["i"] | -1) != pending.size()) return;  // out of order: "done" will report it
  for (JsonArrayConst item : d["l"].as<JsonArrayConst>()) {
    if (pending.size() >= 600) break;
    Line L;
    L.ms = item[0] | 0;
    L.text = (const char*)(item[1] | "");
    pending.push_back(std::move(L));
  }
}

void onDone(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  size_t n = d["n"] | 0;
  char reply[64];
  if (id == pendingId && id == track.id && pending.size() == n) {
    track.lines.swap(pending);
    pending.clear();
    track.state = pendingState;
    ui::layout(track);
    int idx = lineIndexAt(track.lines, clk.now() + LYRICS_LEAD_MS);
    ui::jumpTo(track, idx);
    dirtyLyrics = true;
    snprintf(reply, sizeof reply, "{\"t\":\"ok\",\"id\":%lu,\"n\":%u}", (unsigned long)id, (unsigned)n);
  } else {
    snprintf(reply, sizeof reply, "{\"t\":\"nak\",\"id\":%lu,\"got\":%u}", (unsigned long)id, (unsigned)pending.size());
  }
  sendLine(reply);
}

void onArt(JsonDocument& d) {
  if ((d["id"] | 0u) != track.id || (d["w"] | 0) != ui::ART || (d["h"] | 0) != ui::ART) return;
  size_t n = b64decode(d["d"] | "", (uint8_t*)ui::artPix, sizeof(ui::artPix));
  ui::hasArt = n == sizeof(ui::artPix);
  dirtyHeader = true;
  const char* acc = d["acc"];
  if (acc) {  // accent colour picked from the cover: re-tint the whole screen
    uint32_t a = strtoul(acc, nullptr, 16);
    if (a != track.accent) { track.accent = a; dirtyAll = true; }
  }
}

void onPos(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  if (id != track.id) {  // we don't know this song (e.g. we just rebooted): ask for it
    if (millis() - lastNeedAt > 1500) {
      lastNeedAt = millis();
      char reply[48];
      snprintf(reply, sizeof reply, "{\"t\":\"need\",\"id\":%lu}", (unsigned long)id);
      sendLine(reply);
    }
    return;
  }
  int32_t dur = d["dur"] | -1;
  if (dur >= 0 && dur != track.durMs) {  // players often report the length a moment late
    track.durMs = clk.durMs = dur;
    dirtyFooter = true;
  }
  bool wasPlaying = clk.playing;
  if (clk.sync(d["ms"] | 0, (d["p"] | 0) != 0)) seekJump = true;
  if (wasPlaying != clk.playing) dirtyLyrics = dirtyFooter = true;
  setMode(Mode::Track);
}

void onIdle(JsonDocument& d) {
  const char* c = d["clk"] | "";
  const char* dt = d["date"] | "";
  if (strcmp(c, idleClock) || strcmp(dt, idleDate)) {
    strlcpy(idleClock, c, sizeof idleClock);
    strlcpy(idleDate, dt, sizeof idleDate);
    dirtyAll = true;
  }
  setMode(Mode::Idle);
}

void sendHi() {
  char s[80];
  snprintf(s, sizeof s, "{\"t\":\"hi\",\"v\":%d,\"w\":%d,\"h\":%d}", FW_VERSION, ui::W, ui::H);
  sendLine(s);
}

void handleMessage(Link& L) {
  JsonDocument doc;
  if (deserializeJson(doc, (char*)L.buf.data(), L.buf.size())) return;  // not JSON: ignore (boot noise)
  const char* t = doc["t"] | "";
  replyTo = L.s;
  lastMsgAt = millis();
  connected = true;
  if (!strcmp(t, "pos")) onPos(doc);
  else if (!strcmp(t, "lines")) onLines(doc);
  else if (!strcmp(t, "track")) onTrack(doc);
  else if (!strcmp(t, "done")) onDone(doc);
  else if (!strcmp(t, "art")) onArt(doc);
  else if (!strcmp(t, "idle")) onIdle(doc);
  else if (!strcmp(t, "hello")) sendHi();
  else if (!strcmp(t, "q")) {
    char s[160];
    snprintf(s, sizeof s, "{\"t\":\"st\",\"mode\":%d,\"id\":%lu,\"line\":%d,\"lines\":%u,\"pos\":%ld,\"play\":%d,\"heap\":%u}",
             (int)mode, (unsigned long)track.id, ui::scroll.cur, (unsigned)track.lines.size(), (long)clk.now(),
             clk.playing ? 1 : 0, (unsigned)ESP.getFreeHeap());
    sendLine(s);
  }
}

void pollLinks() {
  for (int i = 0; i < nLinks; i++) {
    Link& L = links[i];
    int budget = 8192;  // don't starve the display
    while (budget-- > 0 && L.s->available() > 0) {
      int c = L.s->read();
      if (c < 0) break;
      if (c == '\n') {
        if (!L.overflow && !L.buf.empty()) handleMessage(L);
        L.buf.clear();
        L.overflow = false;
      } else if (c != '\r' && !L.overflow) {
        if (L.buf.size() < 24000) L.buf.push_back((char)c);
        else L.overflow = true;
      }
    }
  }
}

// ---- Drawing the "now playing" screen ----------------------------------------------
void renderTrack() {
  const uint32_t now = millis();
  const int32_t pos = clk.now();
  const bool hasLines = (track.state == LyrState::Synced || track.state == LyrState::Plain) && !track.lines.empty();

  if (hasLines) {
    int32_t t = pos + LYRICS_LEAD_MS;
    int idx = lineIndexAt(track.lines, t);
    int cur = ui::scroll.cur;
    // Ignore tiny backwards jitter right after a line change.
    if (!seekJump && idx < cur && cur < (int)track.lines.size() && track.lines[cur].ms - t < 900) idx = cur;
    if (idx != cur) {
      if (seekJump || abs(idx - cur) > 3) ui::jumpTo(track, idx);
      else ui::animateTo(track, idx);
      dirtyLyrics = true;
    }
  }
  seekJump = false;
  if (ui::stepScroll()) dirtyLyrics = true;

  // Animated dots (loading, or an instrumental gap): redraw only a thin band.
  int dotsY = -1;
  if (track.state == LyrState::Loading) {
    dotsY = ui::LYR_Y + ui::LYR_H / 2 + 18;
  } else if (hasLines && ui::scroll.cur >= 0 && track.lines[ui::scroll.cur].nrows == 0 && !ui::scroll.running) {
    const Line& L = track.lines[ui::scroll.cur];
    dotsY = ui::LYR_Y + L.y - (int)lroundf(ui::scroll.top) + ui::ROW_H / 2;
  }

  // Header needs redrawing only while a long title scrolls.
  if ((ui::mqTitle.active(ui::MQ_BOX) || ui::mqArtist.active(ui::MQ_BOX)) && now - lastHeaderAt >= 40) dirtyHeader = true;

  // Footer: when the shown second or the progress bar pixel changes.
  uint32_t key = (uint32_t)(pos / 1000) * 2 + (clk.playing ? 1 : 0);
  if (track.durMs > 0) key ^= (uint32_t)((int64_t)pos * 240 / track.durMs) << 20;
  if (key != footerKey) { footerKey = key; dirtyFooter = true; }

  if (dirtyAll) {
    ui::setTheme(track.accent);
    dirtyHeader = dirtyLyrics = dirtyFooter = true;
    dirtyAll = false;
  }
  if (dirtyHeader) {
    lastHeaderAt = now;
    ui::renderRegion(0, ui::HEADER_H, [](LGFX_Sprite& s, int oy, int sh) { ui::drawHeader(s, oy, sh, track); });
    dirtyHeader = false;
  }
  if (dirtyLyrics) {
    ui::renderRegion(ui::LYR_Y, ui::LYR_H, [pos](LGFX_Sprite& s, int oy, int sh) { ui::drawLyrics(s, oy, sh, track, pos, clk.playing); });
    dirtyLyrics = false;
    lastDotsAt = now;
  } else if (dotsY >= 0 && now - lastDotsAt >= 33) {
    lastDotsAt = now;
    int y0 = max(ui::LYR_Y, dotsY - 12), y1 = min(ui::LYR_Y + ui::LYR_H, dotsY + 12);
    if (y1 > y0)
      ui::renderRegion(y0, y1 - y0, [pos](LGFX_Sprite& s, int oy, int sh) { ui::drawLyrics(s, oy, sh, track, pos, clk.playing); });
  }
  if (dirtyFooter) {
    ui::renderRegion(ui::FOOT_Y, ui::FOOTER_H, [pos](LGFX_Sprite& s, int oy, int) { ui::drawFooter(s, oy, track, pos, clk.playing); });
    dirtyFooter = false;
  }
}

// ---- Arduino entry points -------------------------------------------------------------
void setup() {
#ifdef USB_LINK
  USB_LINK.setRxBufferSize(16384);
  USB_LINK.begin(LINK_BAUD);
#if ARDUINO_USB_MODE
  USB_LINK.setTxTimeoutMs(0);  // never block when no PC is listening
#endif
  links[nLinks++].s = &USB_LINK;
#endif
  UART_LINK.setRxBufferSize(16384);
  UART_LINK.begin(LINK_BAUD);
  links[nLinks++].s = &UART_LINK;

  if (!ui::begin()) {
    sendLine("{\"t\":\"log\",\"m\":\"display/font init failed (low memory?)\"}");
  }
  ui::drawBootScreen();
  bootAt = millis();
  sendHi();
}

void loop() {
  pollLinks();

  const uint32_t now = millis();
  if (mode == Mode::Boot) {
    if (now - bootAt < 2500) return;
    mode = connected ? bootNext : Mode::Wait;
    dirtyAll = true;
  }
  if (mode != Mode::Wait && now - lastMsgAt > 6000) setMode(Mode::Wait);

  static uint32_t lastFrame = 0;
  if (now - lastFrame < 15) return;  // ~60 fps cap
  lastFrame = now;

  switch (mode) {
    case Mode::Wait: {
      static uint32_t lastAnim = 0;
      if (dirtyAll) { ui::drawWaitScreen(true); dirtyAll = false; lastAnim = now; }
      else if (now - lastAnim >= 50) { ui::drawWaitScreen(false); lastAnim = now; }
      break;
    }
    case Mode::Idle:
      if (dirtyAll) { ui::drawIdleScreen(idleClock, idleDate); dirtyAll = false; }
      break;
    case Mode::Track:
      renderTrack();
      break;
    default:
      break;
  }
}

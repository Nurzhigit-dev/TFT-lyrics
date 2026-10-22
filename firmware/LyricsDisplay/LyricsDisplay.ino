// ============================================================================
//  Lyrics Display - ESP32-S3 + 2.8" ST7789 (GMT028-05)
//
//  Shows synced song lyrics sent by the PC app (pc/start.bat) over USB.
//  Wiring and hardware: config.h. Everything else is set in the control panel
//  the PC app serves at http://localhost:8765 (the ESP32 remembers it).
//
//  Arduino IDE: Board "ESP32S3 Dev Module", USB CDC On Boot "Enabled".
//  Libraries:   LovyanGFX, ArduinoJson (Library Manager).
//  Protocol:    see pc/lyricsdisplay/device.py.
// ============================================================================
#include <ArduinoJson.h>
#include <Preferences.h>
#include "config.h"
#include "model.h"
#include "ui.h"

#define FW_VERSION 2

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
Override over = Override::Auto;
Track track;
std::vector<Line> pending;          // lyric lines being received
uint32_t pendingId = 0;
LyrState pendingState = LyrState::Loading;
PlayClock clk;
WallClock wall;
bool seekJump = false;
bool pcIdle = true;                 // the PC says nothing is playing
bool everConnected = false;
uint32_t bootAt = 0, lastMsgAt = 0, lastNeedAt = 0, testUntil = 0, saveAt = 0;
bool bgFresh = false;               // the background belongs to this song (not the previous one)
uint32_t bgStaleAt = 0;
Preferences prefs;

struct ImgRx { uint32_t id = 0; size_t got = 0; } artRx, bgRx;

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
  ui::mqTitle.textW = gfx::textW(&gfx::fTitle, track.title.c_str());
  ui::mqArtist.textW = gfx::textW(&gfx::fSmall, track.artist.c_str());
  ui::mqTitle.t0 = ui::mqArtist.t0 = millis();
}

bool connected() { return everConnected && millis() - lastMsgAt < 6000; }

const char* overrideName() {
  return over == Override::Clock ? "clock" : over == Override::Off ? "off" : over == Override::Test ? "test" : "auto";
}

void reportScreen() {
  char s[48];
  snprintf(s, sizeof s, "{\"t\":\"screen\",\"s\":\"%s\"}", overrideName());
  sendLine(s);
}

// ---- Settings (saved in flash) ----------------------------------------------------
void loadSettings() {
  prefs.begin("lyrics", true);
  Settings s;
  if (prefs.getBytesLength("cfg") == sizeof(Settings)) {
    prefs.getBytes("cfg", &s, sizeof s);
    if (s.magic == Settings().magic && s.version == Settings().version) ui::cfg = s;
  }
  prefs.end();
  if (ui::cfg.rotation != 1 && ui::cfg.rotation != 3) ui::cfg.rotation = TFT_ROTATION;
}

void saveSettings() {
  prefs.begin("lyrics", false);
  prefs.putBytes("cfg", &ui::cfg, sizeof ui::cfg);
  prefs.end();
}

void relayoutTrack() {
  if (!track.lines.empty()) {
    ui::layout(track);
    ui::jumpTo(track, lineIndexAt(track.lines, clk.now() + LYRICS_LEAD_MS));
  }
  resetMarquees();
}

// ---- Protocol (one JSON object per line, see pc/lyricsdisplay/device.py) --------------
void onCfg(JsonDocument& d) {
  Settings& c = ui::cfg;
  const Settings old = c;
  auto str = [&](const char* key, const char* a, uint8_t& field) {   // "a" -> 1, anything else -> 0
    const char* v = d[key];
    if (v) field = !strcmp(v, a) ? 1 : 0;
  };
  auto num = [&](const char* key, uint8_t& field) {
    if (d[key].is<int>()) field = (uint8_t)d[key].as<int>();
  };
  if (const char* th = d["theme"]) c.theme = !strcmp(th, "gradient") ? 1 : !strcmp(th, "black") ? 2 : 0;
  str("layout", "lyrics", c.layout);
  str("size", "large", c.size);
  str("align", "left", c.align);
  str("idle", "off", c.idle);
  num("karaoke", c.karaoke);
  num("inv", c.invert);
  num("bgr", c.bgr);
  num("h24", c.clock24);
  num("btn", c.button);
  num("rot", c.rotation);
  if (c.rotation != 1 && c.rotation != 3) c.rotation = old.rotation;

  if (c.rotation != old.rotation) gfx::lcd.setRotation(c.rotation);
  if (c.invert != old.invert) gfx::lcd.invertDisplay(c.invert);
  if (c.bgr != old.bgr) gfx::lcd.setBgr(c.bgr);
  ui::computeMetrics();
  if (c.layout != old.layout || c.size != old.size || c.align != old.align) relayoutTrack();
  ui::invalidate();
  if (memcmp(&old, &c, sizeof c)) saveAt = millis() + 1500;   // flash is written once things settle
}

void onTrack(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  LyrState st = parseState(d["st"] | "load");
  bool newSong = id != track.id;
  if (newSong) {
    uint32_t keep = track.accent;  // keep the colours until the new cover arrives
    track = Track();
    track.id = id;
    track.accent = keep;
    ui::hasArt = false;
    artRx = ImgRx();
    bgRx = ImgRx();
    bgFresh = false;
    bgStaleAt = millis() + 4000;
    ui::jumpTo(track, -1);
    clk.baseMs = 0;  // new song starts at 0:00 until the PC says otherwise
    clk.baseAt = millis();
  }
  track.title = (const char*)(d["ti"] | "");
  track.artist = (const char*)(d["ar"] | "");
  track.durMs = d["dur"] | 0;
  const char* acc = d["acc"];
  if (acc) track.accent = strtoul(acc, nullptr, 16);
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
  if (newSong && ui::cfg.layout == 1 && !track.title.empty()) ui::showToast(track.title.c_str(), 2600, true);
  ui::invalidate();
}

void onLines(JsonDocument& d) {
  if ((d["id"] | 0u) != pendingId) return;
  if ((size_t)(d["i"] | -1) != pending.size()) return;  // out of order: "done" will report it
  for (JsonArrayConst item : d["l"].as<JsonArrayConst>()) {
    if (pending.size() >= 600) break;
    Line L;
    L.ms = item[0] | 0;
    L.text = (const char*)(item[1] | "");
    L.endMs = item[2] | L.ms;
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
    pending.shrink_to_fit();
    track.state = pendingState;
    ui::layout(track);
    ui::jumpTo(track, lineIndexAt(track.lines, clk.now() + LYRICS_LEAD_MS));
    ui::invalidate();
    snprintf(reply, sizeof reply, "{\"t\":\"ok\",\"id\":%lu,\"n\":%u}", (unsigned long)id, (unsigned)n);
  } else {
    snprintf(reply, sizeof reply, "{\"t\":\"nak\",\"id\":%lu,\"got\":%u}", (unsigned long)id, (unsigned)pending.size());
  }
  sendLine(reply);
}

// Images arrive in pieces ("o" = byte offset) and only show once complete.
void onImg(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  const char* name = d["n"] | "";
  const bool isArt = !strcmp(name, "art"), isBg = !strcmp(name, "bg");
  const int w = d["w"] | 0, h = d["h"] | 0;
  if (id != track.id || (!isArt && !isBg)) return;
  if (isArt && (w != ui::ART_BIG || h != ui::ART_BIG)) return;
  if (isBg && (w != gfx::BG_W || h != gfx::BG_H)) return;
  uint8_t* buf = isArt ? (uint8_t*)ui::artBig : (uint8_t*)gfx::bgImg;
  const size_t total = isArt ? sizeof(ui::artBig) : sizeof(gfx::bgImg);
  ImgRx& rx = isArt ? artRx : bgRx;
  size_t o = d["o"] | 0;
  if (o == 0) { rx.id = id; rx.got = 0; }
  if (rx.id != id || o != rx.got || o >= total) return;  // a piece went missing: the PC sends it all again
  rx.got += b64decode(d["d"] | "", buf + o, total - o);
  if (const char* acc = d["acc"]) {
    uint32_t a = strtoul(acc, nullptr, 16);
    if (a != track.accent) { track.accent = a; ui::invalidate(); }
  }
  if (rx.got < total) return;
  rx = ImgRx();
  if (isArt) {
    ui::artReady();
  } else {
    gfx::unpackImage();
    gfx::bgImgOk = true;
    bgFresh = true;
  }
  ui::invalidate();
}

void onPos(JsonDocument& d) {
  uint32_t id = d["id"] | 0u;
  if (id != track.id) {  // we don't know this song (e.g. we just restarted): ask for it
    if (millis() - lastNeedAt > 1500) {
      lastNeedAt = millis();
      char reply[48];
      snprintf(reply, sizeof reply, "{\"t\":\"need\",\"id\":%lu}", (unsigned long)id);
      sendLine(reply);
    }
    return;
  }
  pcIdle = false;
  int32_t dur = d["dur"] | -1;
  if (dur >= 0 && dur != track.durMs) track.durMs = clk.durMs = dur;  // players often report the length late
  if (clk.sync(d["ms"] | 0, (d["p"] | 0) != 0)) seekJump = true;
}

void onTime(JsonDocument& d) {
  wall.set(d["h"] | 0, d["m"] | 0, d["s"] | 0);
  const char* date = d["date"] | "";
  if (strcmp(date, wall.date)) {
    strlcpy(wall.date, date, sizeof wall.date);
    ui::iv.all = true;
  }
}

void onScreen(JsonDocument& d) {
  const char* s = d["s"] | "auto";
  over = !strcmp(s, "clock") ? Override::Clock : !strcmp(s, "off") ? Override::Off
       : !strcmp(s, "test") ? Override::Test : Override::Auto;
  if (over == Override::Test) testUntil = millis() + 60000;
}

void sendHi() {
  char s[120];
  snprintf(s, sizeof s, "{\"t\":\"hi\",\"v\":%d,\"w\":%d,\"h\":%d,\"art\":%d,\"bgw\":%d,\"bgh\":%d,\"btn\":%d}", FW_VERSION,
           gfx::W, gfx::H, ui::ART_BIG, gfx::BG_W, gfx::BG_H, PIN_BUTTON >= 0 ? 1 : 0);
  sendLine(s);
}

void sendStatus() {
  char s[220];
  snprintf(s, sizeof s,
           "{\"t\":\"st\",\"v\":%d,\"mode\":%d,\"scr\":\"%s\",\"id\":%lu,\"line\":%d,\"lines\":%u,\"pos\":%ld,"
           "\"play\":%d,\"heap\":%u,\"up\":%lu}",
           FW_VERSION, (int)mode, overrideName(), (unsigned long)track.id, ui::scroll.cur, (unsigned)track.lines.size(),
           (long)clk.now(), clk.playing ? 1 : 0, (unsigned)ESP.getFreeHeap(), (unsigned long)(millis() / 1000));
  sendLine(s);
}

void handleMessage(Link& L) {
  JsonDocument doc;
  if (deserializeJson(doc, (char*)L.buf.data(), L.buf.size())) return;  // not JSON: ignore (boot noise)
  const char* t = doc["t"] | "";
  replyTo = L.s;
  lastMsgAt = millis();
  everConnected = true;
  if (!strcmp(t, "pos")) onPos(doc);
  else if (!strcmp(t, "lines")) onLines(doc);
  else if (!strcmp(t, "img")) onImg(doc);
  else if (!strcmp(t, "track")) onTrack(doc);
  else if (!strcmp(t, "done")) onDone(doc);
  else if (!strcmp(t, "idle")) pcIdle = true;
  else if (!strcmp(t, "time")) onTime(doc);
  else if (!strcmp(t, "cfg")) onCfg(doc);
  else if (!strcmp(t, "screen")) onScreen(doc);
  else if (!strcmp(t, "toast")) ui::showToast(doc["m"] | "", doc["ms"] | 1800, mode == Mode::Track);
  else if (!strcmp(t, "hello")) sendHi();
  else if (!strcmp(t, "q")) sendStatus();
  else if (!strcmp(t, "reboot")) { Serial.flush(); delay(50); ESP.restart(); }
  if (doc["k"].is<long>()) {     // "got it": the PC waits for this before sending more
    char s[40];
    snprintf(s, sizeof s, "{\"t\":\"k\",\"k\":%ld}", doc["k"].as<long>());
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
        if (L.buf.size() < 12000) L.buf.push_back((char)c);
        else L.overflow = true;
      }
    }
  }
}

// ---- BOOT button: click / double-click / hold ---------------------------------------
struct Button {
  bool down = false, longFired = false;
  uint32_t downAt = 0, upAt = 0, changedAt = 0;
  uint8_t clicks = 0;
} btn;

void onButton(const char* a) {
  if (!ui::cfg.button) return;
  if (mode == Mode::Test) { over = Override::Auto; reportScreen(); return; }
  if (!strcmp(a, "long")) {          // screen off / on - works without the PC too
    over = over == Override::Off ? Override::Auto : Override::Off;
    reportScreen();
    return;
  }
  if (over == Override::Off) { over = Override::Auto; reportScreen(); return; }  // any click wakes it up
  if (connected()) {
    char m[40];
    snprintf(m, sizeof m, "{\"t\":\"btn\",\"a\":\"%s\"}", a);
    sendLine(m);
  } else {
    ui::showToast("The PC app isn't running", 2000, mode == Mode::Track);
  }
}

void pollButton() {
  if (PIN_BUTTON < 0) return;
  const uint32_t now = millis();
  const bool pressed = digitalRead(PIN_BUTTON) == LOW;
  if (pressed != btn.down && now - btn.changedAt >= 25) {  // 25 ms debounce
    btn.changedAt = now;
    btn.down = pressed;
    if (pressed) {
      btn.downAt = now;
      btn.longFired = false;
    } else if (!btn.longFired) {
      btn.clicks++;
      btn.upAt = now;
    }
  }
  if (btn.down && !btn.longFired && now - btn.downAt >= 700) {
    btn.longFired = true;
    btn.clicks = 0;
    onButton("long");
  }
  if (!btn.down && btn.clicks && now - btn.upAt >= 320) {
    onButton(btn.clicks >= 2 ? "double" : "click");
    btn.clicks = 0;
  }
}

// ---- What to show ----------------------------------------------------------------------
Mode wantedMode() {
  if (over == Override::Off) return Mode::Off;
  if (over == Override::Test) return Mode::Test;
  if (!connected()) return Mode::Wait;
  if (over == Override::Clock) return Mode::Idle;
  if (pcIdle || track.id == 0) return ui::cfg.idle == 1 ? Mode::Off : Mode::Idle;
  return Mode::Track;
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
  if (PIN_BUTTON >= 0) pinMode(PIN_BUTTON, INPUT_PULLUP);

  loadSettings();
  ui::computeMetrics();
  bool ok = ui::beginFonts();
  ok &= gfx::begin(ui::cfg.rotation, ui::cfg.invert, ui::cfg.bgr);
  if (!ok) sendLine("{\"t\":\"log\",\"m\":\"display/font init failed (low memory?)\"}");
  ui::drawBootScreen(FW_VERSION);
  bootAt = millis();
  sendHi();
}

void loop() {
  pollLinks();
  pollButton();

  const uint32_t now = millis();
  if (saveAt && (int32_t)(now - saveAt) >= 0) { saveAt = 0; saveSettings(); }
  if (over == Override::Test && (int32_t)(now - testUntil) >= 0) { over = Override::Auto; reportScreen(); }
  if (!bgFresh && gfx::bgImgOk && track.id && (int32_t)(now - bgStaleAt) >= 0) {
    gfx::bgImgOk = false;  // this song has no cover: don't keep the previous song's background
    ui::invalidate();
  }
  if (mode == Mode::Boot && now - bootAt < 900) return;

  Mode m = wantedMode();
  if (m != mode) {
    mode = m;
    ui::invalidate();
  }

  static uint32_t lastFrame = 0;
  if (now - lastFrame < 15) return;  // ~60 fps cap
  lastFrame = now;

  const bool full = ui::screenAll;
  ui::screenAll = false;
  switch (mode) {
    case Mode::Wait:
      if (full || now - ui::lastWaitAnim >= 50) { ui::drawWaitScreen(full); ui::lastWaitAnim = now; }
      break;
    case Mode::Off:
      if (full) ui::drawOff();
      break;
    case Mode::Test:
      if (full) ui::drawTestScreen();
      break;
    case Mode::Idle:
      ui::renderIdle(wall, track);
      break;
    case Mode::Track:
      ui::renderTrack(track, clk, seekJump);
      break;
    default:
      break;
  }
}

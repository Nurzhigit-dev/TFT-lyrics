// Screen simulator: runs the firmware's own drawing code (firmware/LyricsDisplay/ui.h)
// on the PC and writes the frames it produces. tools/preview.py builds and drives it.
//
//   sim <scenario.txt> <frames.rgb>
//
// The scenario is "key value" lines (see preview.py); the output is raw 320x240 RGB888
// frames, one after another.
#define LYRICS_HOST 1
#include "Arduino.h"

uint32_t g_fakeMillis = 5000;
uint16_t g_frame[240][320];

#include "ui.h"

#include <chrono>
#include <fstream>
#include <map>
#include <sstream>

static std::vector<uint8_t> readFile(const std::string& path) {
  std::ifstream f(path, std::ios::binary);
  return std::vector<uint8_t>((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
}

struct Event { int frame; std::string kind, arg; };

int main(int argc, char** argv) {
  if (argc < 3) {
    fprintf(stderr, "usage: sim scenario.txt frames.rgb\n");
    return 2;
  }
  std::map<std::string, std::string> kv;
  std::vector<Line> lines;
  std::vector<Event> events;
  {
    std::ifstream in(argv[1], std::ios::binary);
    std::string ln;
    while (std::getline(in, ln)) {
      if (!ln.empty() && ln.back() == '\r') ln.pop_back();
      if (ln.empty() || ln[0] == '#') continue;
      size_t sp = ln.find(' ');
      std::string key = ln.substr(0, sp), val = sp == std::string::npos ? "" : ln.substr(sp + 1);
      if (key == "line") {   // line <start_ms> <end_ms> <text>
        std::istringstream ss(val);
        Line L;
        ss >> L.ms >> L.endMs;
        std::string rest;
        std::getline(ss, rest);
        if (!rest.empty() && rest[0] == ' ') rest.erase(0, 1);
        L.text = rest;
        lines.push_back(L);
      } else if (key == "event") {   // event <frame> <kind> [arg]
        std::istringstream ss(val);
        Event e;
        ss >> e.frame >> e.kind;
        std::getline(ss, e.arg);
        if (!e.arg.empty() && e.arg[0] == ' ') e.arg.erase(0, 1);
        events.push_back(e);
      } else {
        kv[key] = val;
      }
    }
  }
  auto num = [&](const char* k, long d) { return kv.count(k) ? strtol(kv[k].c_str(), nullptr, 10) : d; };

  ui::cfg.theme = num("theme", 0);
  ui::cfg.layout = num("layout", 0);
  ui::cfg.size = num("size", 0);
  ui::cfg.karaoke = num("karaoke", 1);
  ui::cfg.clock24 = num("clock24", 1);
  ui::computeMetrics();
  gfx::begin(1, false, false);
  ui::begin();

  const std::string screen = kv.count("screen") ? kv["screen"] : "track";
  const int frames = num("frames", 1), step = num("step", 33), warmup = num("warmup", 45);
  const bool intro = num("intro", 0);
  const uint32_t accent = kv.count("accent") ? strtoul(kv["accent"].c_str(), nullptr, 16) : 0;
  std::vector<uint8_t> art = kv.count("art") ? readFile(kv["art"]) : std::vector<uint8_t>();
  const std::string st = kv.count("state") ? kv["state"] : "sync";
  const LyrState state = st == "plain" ? LyrState::Plain : st == "none" ? LyrState::None
                       : st == "inst" ? LyrState::Instrumental : st == "load" ? LyrState::Loading : LyrState::Synced;

  Track tr, last;
  PlayClock clk;
  WallClock wall;
  bool seekJump = false;
  if (kv.count("clock")) {
    int h = 0, m = 0, s = 0;
    sscanf(kv["clock"].c_str(), "%d %d %d", &h, &m, &s);
    wall.set(h, m, s);
  }
  strlcpy(wall.date, kv.count("date") ? kv["date"].c_str() : "", sizeof wall.date);
  if (kv.count("last")) {
    size_t bar = kv["last"].find('|');
    last.title = kv["last"].substr(0, bar);
    last.artist = bar == std::string::npos ? "" : kv["last"].substr(bar + 1);
  }

  auto song = [&]() {
    tr = Track();
    tr.id = 1;
    tr.title = kv["title"];
    tr.artist = kv["artist"];
    tr.durMs = num("dur", 200000);
    tr.accent = accent;
    ui::onSong();
    ui::setAccentTarget(accent);
    clk.durMs = tr.durMs;
    clk.baseMs = num("start", 0);
    clk.baseAt = millis();
    clk.playing = !num("paused", 0);
  };
  auto lyrics = [&]() {
    tr.state = state;
    if (state == LyrState::Synced || state == LyrState::Plain) {
      tr.lines = lines;
      ui::onLyrics();
    }
  };
  auto cover = [&]() {
    if (art.size() == sizeof ui::artBig) {
      memcpy(ui::artBig, art.data(), art.size());
      ui::onArt();
    }
  };
  auto render = [&](uint32_t bootMs) {
    if (screen == "track") ui::renderTrack(tr, clk, seekJump);
    else if (screen == "idle") ui::renderIdle(wall, last);
    else if (screen == "wait") ui::renderWait();
    else if (screen == "boot") ui::renderBoot(bootMs, 3);
    else if (screen == "off") ui::drawOff();
    else if (screen == "test") ui::drawTestScreen();
  };

  if (screen == "track" && !intro) {   // everything has arrived a while ago
    song();
    cover();
    lyrics();
    uint32_t keep = clk.baseMs;
    for (int i = 0; i < warmup; i++) {
      render(0);
      g_fakeMillis += step;
    }
    clk.baseMs = keep;                 // start the recording at "start"
    clk.baseAt = millis();
    seekJump = true;
    for (int i = 0; i < 20; i++) {     // settle there (the glow fades in)
      render(0);
      g_fakeMillis += step;
      clk.baseMs = keep;
      clk.baseAt = millis();
    }
  } else {
    for (int i = 0; i < warmup; i++) {
      render(0);
      g_fakeMillis += step;
    }
    if (screen == "track") song();
  }

  FILE* out = fopen(argv[2], "wb");
  if (!out) return 1;
  std::vector<uint8_t> rgb(320 * 240 * 3);
  long long renderUs = 0;
  for (int f = 0; f < frames; f++) {
    for (auto& e : events) {
      if (e.frame != f) continue;
      if (e.kind == "lyrics") lyrics();
      else if (e.kind == "cover") cover();
      else if (e.kind == "pause") clk.sync(clk.now(), false);
      else if (e.kind == "play") clk.sync(clk.now(), true);
      else if (e.kind == "seek") { clk.sync(atoi(e.arg.c_str()), clk.playing); seekJump = true; }
      else if (e.kind == "toast") ui::showToast(e.arg.c_str(), 1800, screen == "track");
    }
    auto t0 = std::chrono::steady_clock::now();
    render(uint32_t(f * step));
    renderUs += std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count();
    for (int y = 0; y < 240; y++)
      for (int x = 0; x < 320; x++) {
        uint16_t v = g_frame[y][x];
        v = (v >> 8) | (v << 8);
        uint8_t r5 = v >> 11, g6 = (v >> 5) & 63, b5 = v & 31;
        uint8_t* p = &rgb[(y * 320 + x) * 3];
        p[0] = (r5 << 3) | (r5 >> 2);
        p[1] = (g6 << 2) | (g6 >> 4);
        p[2] = (b5 << 3) | (b5 >> 2);
      }
    fwrite(rgb.data(), 1, rgb.size(), out);
    g_fakeMillis += step;
  }
  fclose(out);
  if (getenv("SIM_TIMING")) fprintf(stderr, "%s: %.0f us per frame on this PC\n", argv[1], renderUs / double(frames));
  return 0;
}

// Song / lyrics / settings state shared by the protocol handler and the UI.
#pragma once
#include <Arduino.h>
#include <string>
#include <vector>
#include "config.h"

enum class Mode : uint8_t { Boot, Wait, Idle, Track, Off, Test };      // what the screen shows
enum class Override : uint8_t { Auto, Clock, Off, Test };               // forced from the PC / BOOT button
enum class LyrState : uint8_t { Loading, Synced, Plain, None, Instrumental };

// Display settings. Sent by the PC ("cfg"), saved in flash so they survive a restart.
struct Settings {
  uint8_t magic = 0xC7;
  uint8_t version = 2;
  uint8_t theme = 0;      // 0 blurred cover, 1 cover colour gradient, 2 black
  uint8_t layout = 0;     // 0 cover + lyrics + progress, 1 lyrics only
  uint8_t size = 0;       // 0 normal, 1 large
  uint8_t align = 0;      // 0 centered, 1 left
  uint8_t karaoke = 1;    // fill the current line as it's sung
  uint8_t idle = 0;       // nothing playing: 0 clock, 1 dark screen
  uint8_t rotation = TFT_ROTATION;
  uint8_t invert = 0;     // flips TFT_INVERT
  uint8_t bgr = TFT_BGR;
  uint8_t clock24 = 1;
  uint8_t button = 1;
};

struct Row {          // one wrapped row of a lyric line: a byte range of Line::text
  uint16_t off, len;
  int16_t w;
};

struct Line {
  int32_t ms = 0;     // start time in the song
  int32_t endMs = 0;  // when the singer (probably) finishes it: drives the karaoke fill
  std::string text;   // UTF-8, already cleaned up by the PC app
  int16_t y = 0, h = 0;          // position in the scrolling "document"
  uint16_t row0 = 0;             // first entry in rows[]
  uint8_t nrows = 0;             // 0 = instrumental gap (shows animated dots)
};

struct Track {
  uint32_t id = 0;
  std::string title, artist;
  int32_t durMs = 0;
  LyrState state = LyrState::Loading;
  uint32_t accent = 0;           // RGB888
  std::vector<Line> lines;
  std::vector<Row> rows;
  int docH = 0;
};

// Playback clock: the PC sends the position ~2x per second, we interpolate in between.
struct PlayClock {
  int32_t baseMs = 0;
  uint32_t baseAt = 0;
  bool playing = false;
  int32_t durMs = 0;

  int32_t now() const {
    int32_t t = baseMs + (playing ? (int32_t)(millis() - baseAt) : 0);
    if (durMs > 0 && t > durMs) t = durMs;
    return t < 0 ? 0 : t;
  }
  // Returns true if this was a jump (seek / play / pause) rather than normal drift.
  bool sync(int32_t ms, bool play) {
    int32_t predicted = now();
    bool jump = (play != playing) || abs(ms - predicted) > 700;
    // Ignore tiny jitter so lines don't flicker at their boundaries.
    if (jump || abs(ms - predicted) > 60) {
      baseMs = ms;
      baseAt = millis();
    }
    playing = play;
    return jump;
  }
};

// Wall clock for the idle screen: the PC sends the time once a minute, we count in between.
struct WallClock {
  int32_t secOfDay = -1;
  uint32_t at = 0;
  char date[72] = "";

  void set(int h, int m, int s) {
    secOfDay = (h * 3600 + m * 60 + s) % 86400;
    at = millis();
  }
  int32_t now() const { return secOfDay < 0 ? -1 : (int32_t)((secOfDay + (millis() - at) / 1000) % 86400); }
};

// Last line whose start time is <= t (-1 if t is before the first line).
inline int lineIndexAt(const std::vector<Line>& lines, int32_t t) {
  int lo = 0, hi = (int)lines.size() - 1, ans = -1;
  while (lo <= hi) {
    int mid = (lo + hi) / 2;
    if (lines[mid].ms <= t) { ans = mid; lo = mid + 1; }
    else hi = mid - 1;
  }
  return ans;
}

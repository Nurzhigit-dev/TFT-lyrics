// Song / lyrics state shared by the protocol handler and the UI.
#pragma once
#include <Arduino.h>
#include <string>
#include <vector>

enum class Mode : uint8_t { Boot, Wait, Idle, Track };  // which screen is shown
enum class LyrState : uint8_t { Loading, Synced, Plain, None, Instrumental };

struct Row {          // one wrapped row of a lyric line: a byte range of Line::text
  uint16_t off, len;
  int16_t w;
};

struct Line {
  int32_t ms = 0;     // start time in the song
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

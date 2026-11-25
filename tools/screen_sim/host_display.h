// A pretend ST7789 for the simulator: whatever the firmware sends lands in g_frame.
#pragma once
#include <stdint.h>
#include <string.h>

namespace lgfx {
struct swap565_t { uint16_t raw; };
}

extern uint16_t g_frame[240][320];   // RGB565, bytes swapped (as the display receives them)

class LGFX {
 public:
  bool init() { return true; }
  void setRotation(int r) { rot_ = r; }
  int getRotation() const { return rot_; }
  void invertDisplay(bool) {}
  void setBgr(bool) {}
  void fillScreen(uint32_t) { memset(g_frame, 0, sizeof g_frame); }
  void startWrite() {}
  void endWrite() {}
  template <typename T>
  void pushImageDMA(int x, int y, int w, int h, const T* data) {
    const uint16_t* p = (const uint16_t*)data;
    for (int r = 0; r < h; r++) memcpy(&g_frame[y + r][x], p + r * w, w * 2);
  }

 private:
  int rot_ = 1;
};

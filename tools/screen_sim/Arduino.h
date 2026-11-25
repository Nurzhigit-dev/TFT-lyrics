// Just enough of Arduino.h for the screen code to compile on a PC (see sim.cpp).
#pragma once
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <algorithm>
#include <string>
#include <vector>

using std::max;
using std::min;

extern uint32_t g_fakeMillis;   // the simulator decides what time it is
inline uint32_t millis() { return g_fakeMillis; }

template <typename T, typename L, typename H>
inline T constrain(T v, L lo, H hi) { return v < lo ? lo : (v > hi ? hi : v); }

inline size_t strlcpy(char* d, const char* s, size_t n) {
  size_t l = strlen(s);
  if (n) {
    size_t c = l >= n ? n - 1 : l;
    memcpy(d, s, c);
    d[c] = 0;
  }
  return l;
}

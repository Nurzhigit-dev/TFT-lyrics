// ============================================================================
//  config.h - everything you may need to change for your hardware lives here.
// ============================================================================
#pragma once

// ---- Wiring: GMT028-05 (2.8" ST7789V, 240x320, 7-pin SPI) -> ESP32-S3 ----------
//   Display pin   ESP32-S3 pin
//   VCC           3V3 (NOT the 5V pin: it gave no power on this board when running from
//                      the native USB socket. The module has its own regulator.)
//   GND           GND
//   SCL           GPIO 12   (SPI clock)
//   SDA           GPIO 11   (SPI data / MOSI)
//   CS            GPIO 10
//   DC            GPIO 9
//   RST           GPIO 8
// GPIO 8-12 exist on practically every ESP32-S3 board. If you wired different
// pins, just change the numbers below.
#define PIN_TFT_SCLK 12
#define PIN_TFT_MOSI 11
#define PIN_TFT_CS   10
#define PIN_TFT_DC    9
#define PIN_TFT_RST   8
#define PIN_TFT_BL   -1   // this module has no backlight pin (always on)

// ---- Display tuning (see README > Troubleshooting) --------------------------
// 1 or 3 = landscape (320x240). Use 3 if the picture is upside down.
#define TFT_ROTATION      1
// Colors look like a photo negative (black shows white)? -> change to true.
#define TFT_INVERT        false
// Red and blue swapped? -> change to true.
#define TFT_BGR           false
// SPI clock. 40 MHz is safe; try 80000000 for faster animation, or 20000000
// if you see garbage / random pixels (long or loose jumper wires).
#define TFT_SPI_FREQ      40000000
// 0 is normal. Only try 3 if the screen stays white/blank with everything else right.
#define TFT_SPI_MODE      0

// ---- Serial link to the PC ---------------------------------------------------
#define LINK_BAUD 921600   // only matters for boards whose USB goes through a CH340/CP2102 chip

// ---- Look & feel ---------------------------------------------------------------
#define LYRICS_CENTERED   true   // false = left-aligned lyrics
#define LYRICS_LEAD_MS    150    // switch lines slightly early so the scroll finishes on time
#define SCROLL_ANIM_MS    380    // duration of the line-change animation
#define DEFAULT_ACCENT    0x8B5CF6u  // used when the song has no cover art (RGB888)

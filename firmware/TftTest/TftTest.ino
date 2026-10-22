// ============================================================================
//  TftTest - checks that the screen works. Nothing else: no lyrics, no PC app.
//
//  What you should see, in a loop:
//    full-screen RED, GREEN, BLUE, WHITE, BLACK (each one with its name written on it)
//    then the same colours again with "inverted" colours switched ON.
//  One of the two rounds has correct colours: tell me which one (INVERT OFF / ON),
//  and whether red and blue look swapped.
//
//  Arduino IDE: Board "ESP32S3 Dev Module", USB CDC On Boot "Enabled".
//  Library: LovyanGFX.
// ============================================================================
#define LGFX_USE_V1
#include <LovyanGFX.hpp>

// ---- Wiring (same as the main project) ------------------------------------------
#define PIN_SCLK 12   // display SCL
#define PIN_MOSI 11   // display SDA
#define PIN_CS   10
#define PIN_DC    9
#define PIN_RST   8

class LGFX : public lgfx::LGFX_Device {
  lgfx::Panel_ST7789 _panel;
  lgfx::Bus_SPI _bus;

 public:
  LGFX() {
    auto b = _bus.config();
    b.spi_host = SPI2_HOST;
    b.spi_mode = 0;
    b.freq_write = 20000000;  // slow and safe for a first test
    b.spi_3wire = true;
    b.use_lock = true;
    b.dma_channel = SPI_DMA_CH_AUTO;
    b.pin_sclk = PIN_SCLK;
    b.pin_mosi = PIN_MOSI;
    b.pin_miso = -1;
    b.pin_dc = PIN_DC;
    _bus.config(b);
    _panel.setBus(&_bus);

    auto p = _panel.config();
    p.pin_cs = PIN_CS;
    p.pin_rst = PIN_RST;
    p.pin_busy = -1;
    p.memory_width = 240;
    p.memory_height = 320;
    p.panel_width = 240;
    p.panel_height = 320;
    p.readable = false;
    p.invert = false;
    p.rgb_order = false;
    p.bus_shared = false;
    _panel.config(p);
    setPanel(&_panel);
  }
};

LGFX lcd;

struct Swatch { uint32_t color; const char* name; uint32_t text; };
const Swatch swatches[] = {
  {0xFF0000, "RED",   0xFFFFFF},
  {0x00FF00, "GREEN", 0x000000},
  {0x0000FF, "BLUE",  0xFFFFFF},
  {0xFFFFFF, "WHITE", 0x000000},
  {0x000000, "BLACK", 0xFFFFFF},
};

void showRound(bool inverted) {
  lcd.invertDisplay(inverted);
  for (const Swatch& s : swatches) {
    lcd.fillScreen(s.color);
    lcd.drawRect(0, 0, lcd.width(), lcd.height(), 0x808080);  // border: checks the screen edges
    lcd.setTextColor(s.text, s.color);
    lcd.setTextDatum(lgfx::middle_center);
    lcd.setFont(&lgfx::fonts::Font4);
    lcd.setTextSize(2);
    lcd.drawString(s.name, lcd.width() / 2, lcd.height() / 2 - 20);
    lcd.setTextSize(1);
    lcd.drawString(inverted ? "INVERT ON" : "INVERT OFF", lcd.width() / 2, lcd.height() / 2 + 30);
    Serial.printf("showing %s, invert %s\n", s.name, inverted ? "ON" : "OFF");
    delay(1800);
  }
}

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("TftTest starting");
  bool ok = lcd.init();
  lcd.setRotation(1);
  Serial.printf("lcd.init() returned %d, size %dx%d\n", ok, lcd.width(), lcd.height());
}

void loop() {
  showRound(false);
  showRound(true);
}

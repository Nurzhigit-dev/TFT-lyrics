# Lyrics Display — ESP32-S3 + 2.8" TFT

Shows the lyrics of whatever you're playing on your Windows PC, synced line by line,
on a 2.8" GMT028-05 (ST7789, 240×320) screen driven by an ESP32-S3.

![What the screen looks like](docs/preview.png)

- Works with **any player Windows knows about**: Spotify, YouTube / YouTube Music in Chrome or Edge,
  Yandex Music, Apple Music, VLC…
- Synced lyrics come from [LRCLIB](https://lrclib.net) (free, no account). Songs it doesn't have can be
  added as `.lrc` files.
- Kazakh, Russian and English (plus most Latin-alphabet languages): Ә Ғ Қ Ң Ө Ұ Ү Һ І all included.
- Cover art, a colour theme taken from the cover, a progress bar, a smooth scroll between lines, and a clock
  when nothing is playing.

```
 Windows PC                                            ESP32-S3 + TFT
┌────────────────────────────────────────┐   USB    ┌──────────────────────┐
│ Spotify / browser / …                  │  cable   │ firmware/            │
│   └─ Windows media controls            │ ───────▶ │   LyricsDisplay      │
│        └─ pc/lyrics_bridge.py ─ LRCLIB │  lyrics, │ draws & scrolls      │
│             (what's playing, where)    │  position│ the lyrics           │
└────────────────────────────────────────┘          └──────────────────────┘
```

---

## 1. Wire the display

![Wiring](docs/wiring.png)

| Display pin | ESP32-S3 pin | What it is |
|-------------|--------------|------------|
| GND         | GND          | ground |
| VCC         | **3V3**      | power. Use **3V3, not 5V**: on the author's board the 5V pin gave no power when running from the native USB socket, so the screen stayed dark and the ESP32 got disturbed by the unpowered display. The module has its own regulator, so 3.3 V is fine |
| SCL         | GPIO 12      | SPI clock |
| SDA         | GPIO 11      | SPI data (MOSI) |
| RST         | GPIO 8       | reset |
| DC          | GPIO 9       | data/command |
| CS          | GPIO 10      | chip select. Must be connected, don't tie it to GND |

Go by the **labels printed on the boards**, not by the pin order in the picture.
Keep the jumper wires short (under 15 cm) if you can. If you used different GPIOs, change them at
the top of [`firmware/LyricsDisplay/config.h`](firmware/LyricsDisplay/config.h).

## 2. Flash the ESP32

Install the **esp32 by Espressif Systems** board package (tested with 3.3.12) from Boards Manager, and the
**LovyanGFX** and **ArduinoJson** libraries from Library Manager.

1. Plug the ESP32-S3 into the PC with a **data** USB cable (a phone's original cable is a good bet; many spare cables only charge).
   If your board has two USB-C ports, use the **native** one (labelled `USB`, appears as "USB JTAG/serial debug unit").
   On the author's board the other one (`COM`, CH343 chip) stopped talking to the ESP32.
   If no port appears: hold **BOOT** while plugging in.
2. Open **Arduino IDE → File → Open →** `firmware/LyricsDisplay/LyricsDisplay.ino`.
3. **Tools** menu:
   - Board: **esp32 → ESP32S3 Dev Module**
   - USB CDC On Boot: **Enabled**
   - Port: the COM port that appeared when you plugged the board in
   - Leave everything else at its default.
4. Click **Upload** (→).
   If it hangs at `Connecting......`: hold the **BOOT** button, press and release **RESET** (or RST/EN),
   then release BOOT, and upload again.

After the upload, the screen shows a **colour test** for 2.5 seconds, then *"Waiting for the PC app"*.

<details><summary>Same thing from a terminal (arduino-cli)</summary>

```bat
set CLI="%LOCALAPPDATA%\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
%CLI% compile --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc firmware\LyricsDisplay
%CLI% upload  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc -p COM5 firmware\LyricsDisplay
```
</details>

## 3. Start the PC app

Close the Arduino Serial Monitor if it's open, then double-click **`pc\start.bat`**.
The first run installs the Python packages it needs. Then play a song:

```
22:27:44 ESP32 connected on COM5
22:27:44 ▶ Imagine Dragons — Believer  [Spotify]
22:27:45    synced lyrics, 45 lines from LRCLIB #379
22:27:52    0:07  First things first, I'ma say all the words inside my head
```

**Keys in the start.bat window** (for the song that's playing):

| Key | What it does |
|-----|--------------|
| `+` / `-` | lyrics 250 ms earlier / later. Handy for YouTube videos with an intro. Remembered per song. |
| `0` | reset that song's timing |
| `r` | download the lyrics again (e.g. after adding an `.lrc` file) |

**Start automatically with Windows:** press `Win+R`, type `shell:startup`, and put a shortcut to
`pc\start_hidden.vbs` in that folder. It runs without a window and writes its output to `pc\bridge.log`.

### Options

Add these to the `python lyrics_bridge.py` line in `start.bat`, or run them in a terminal from the `pc` folder:

| Option | What it does |
|--------|--------------|
| `--offset 300` | show lyrics 300 ms earlier (negative = later) if they feel out of sync |
| `--ignore Telegram` | don't follow that app (repeatable) |
| `--lang kk` / `ru` / `en` | language of the date on the clock screen (default: your Windows language) |
| `--idle-after 120` | show the clock after 2 min of pause (default 5 min) |
| `--port COM5` | use this port instead of finding the ESP32 automatically |
| `--console` | no ESP32 needed: print the lyrics in the terminal |
| `--test "Artist - Title"` | pretend a song is playing (tests the display without music) |

### Missing or wrong lyrics

Put an `.lrc` file named **`Artist - Title.lrc`** in `pc\lyrics\`. It takes priority over LRCLIB.
The format is in [`pc/lyrics/README.txt`](pc/lyrics/README.txt). You can also add the song on
[lrclib.net](https://lrclib.net) for everyone.
Downloaded lyrics are cached in `pc\cache\`. Delete a file there to download it again.

---

## Troubleshooting

| What you see | Fix (in `config.h` unless noted, then upload again) |
|--------------|-------------------------------------------|
| Screen stays white or black | Check the wiring first (CS, DC, RST, SCL, SDA, and VCC on **3V3**). Flash `firmware/TftTest` to test the screen on its own (it cycles full-screen colours). Then try `TFT_SPI_MODE 3`, and after that `TFT_SPI_FREQ 20000000`. |
| Screen stays dark and the ESP32 stops responding once the display is wired | The display isn't getting power: use the `3V3` pin for VCC, not `5V`. |
| Colours are inverted (black background looks white) | `TFT_INVERT true` |
| Red and blue are swapped in the colour test | `TFT_BGR true` |
| Picture is upside down | `TFT_ROTATION 3` |
| Random pixels or noise | Shorter or better jumper wires, then `TFT_SPI_FREQ 20000000` |
| Stuck on "Waiting for the PC app" | Run `pc\start.bat`. It should print *ESP32 connected*. |
| `COMx is busy` | Close the Arduino IDE Serial Monitor (only one program can use the port at a time) |
| No COM port / upload fails | Use a data USB cable (some cables only charge), and use the BOOT + RESET trick above. Boards with a CH340 chip need the [CH340 driver](https://www.wch-ic.com/downloads/CH341SER_EXE.html) if Windows doesn't find it. |
| A player isn't detected | It has to show up in the Windows volume / media flyout. If a desktop app doesn't, use its web version in Chrome or Edge. |
| "No lyrics found" | LRCLIB doesn't have the song. Add an `.lrc` file (see above). |
| Lyrics consistently early or late | `--offset` in `start.bat` |
| "~" before the song length | Only unsynced lyrics exist, so the scrolling is estimated |

## How it works

- **`pc/lyrics_bridge.py`** reads the Windows *System Media Transport Controls* (the same thing the
  volume flyout shows). That gives it the title, artist, playback position and cover of the current song.
  It cleans up YouTube-style titles ("Artist - Song (Official Video)"), looks up lyrics
  (`pc/lyrics` → `pc/cache` → LRCLIB) and sends them to the ESP32 as JSON lines over USB. After that it
  sends the playback position twice a second.
- **`firmware/LyricsDisplay`** keeps its own clock between position updates, finds the current line,
  and draws the screen with [LovyanGFX](https://github.com/lovyan03/LovyanGFX). It draws in 320×40 strips
  into two small buffers, sending one to the display by DMA while drawing the other, so there's no flicker
  and no PSRAM is needed.
  Text uses anti-aliased Noto Sans fonts converted to LovyanGFX's VLW format and compiled into the firmware.

### Files

```
firmware/TftTest/         tiny sketch that only fills the screen with colours (hardware test)
firmware/LyricsDisplay/   Arduino sketch
  config.h                pins and display settings  <- the file you may need to edit
  display.h               LovyanGFX driver setup (ST7789, SPI)
  ui.h                    everything that draws (layout, colours, animation)
  model.h                 song / lyrics / playback-clock data
  src/fonts/*.h           generated fonts
pc/
  start.bat               double-click to run
  lyrics_bridge.py        the PC app
  lyrics/                 your own .lrc files
tools/
  make_fonts.py           TTF -> VLW fonts for the firmware (+ pc/font_charset.txt)
  preview.py              renders docs/preview.png: the screen, without hardware
  wiring_diagram.py       draws docs/wiring.png
  fonts/                  Noto Sans (SIL Open Font License, see OFL.txt)
```

### Customising

- **Look:** the layout constants and colours are at the top of `firmware/LyricsDisplay/ui.h`.
  `LYRICS_CENTERED`, the animation speed and the default colour are in `config.h`.
- **Fonts / more alphabets:** edit `FONTS` / `TEXT_CHARSET` in `tools/make_fonts.py`, then run
  `python tools/make_fonts.py` and upload again. The current fonts use about 310 KB of the 1.2 MB app space.
  Korean, Japanese or Chinese need a CJK font and much more flash.
- **Preview changes without hardware:** `python tools/preview.py` (mirrors the firmware layout; keep them in sync).

## Credits

[LRCLIB](https://lrclib.net) for the lyrics database · [LovyanGFX](https://github.com/lovyan03/LovyanGFX) ·
[ArduinoJson](https://arduinojson.org) · [Noto Sans](https://notofonts.github.io) (SIL OFL 1.1) ·
[pywinrt](https://github.com/pywinrt/pywinrt) · [pyserial](https://github.com/pyserial/pyserial)

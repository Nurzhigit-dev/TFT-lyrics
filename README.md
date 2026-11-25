# Lyrics Display — ESP32-S3 + 2.8" TFT

Shows the lyrics of whatever you're playing on your Windows PC, synced line by line,
on a 2.8" GMT028-05 (ST7789, 240×320) screen driven by an ESP32-S3 — with a control panel
in your browser to fix the timing, pick the right lyrics and style the screen.

![The screen, animated](docs/preview.webp)

![Screens: the dark style, the white style, the song title before the singing starts, lyrics only with large text, the clock in both styles](docs/preview.png)

<sub>Both pictures are rendered from the firmware's own drawing code (`python tools/preview.py`).</sub>

- Works with **any player Windows knows about**: Spotify, YouTube / YouTube Music in Chrome or Edge,
  Yandex Music, Apple Music, VLC…
- Synced lyrics from [LRCLIB](https://lrclib.net) (free, no account). Missing songs: paste the lyrics in
  the control panel and **time them by tapping Space** while the song plays.
- **Control panel** at <http://localhost:8765>: live lyrics, a timeline you drag to sync the lyrics,
  play / pause / skip, choose another version of the lyrics, screen settings.
- **Two quiet styles**, nothing else on the screen but the words and the picture:
  - **Dark** — a rose on black, and next to it the line being sung as a narrow justified column.
  - **White** — a vinyl record turning with the cover as a picture disc, and the line in condensed
    black letters.

  In both, the words appear one by one, each fading in the moment it's sung.

  Long lines come in short pages, long words get hyphenated, and the text never shakes or slides.
- A "lyrics only" layout with large text, and a clock when nothing plays.
- **BOOT button** on the board: click = play/pause, double-click = next song, hold = screen off/on.
- Kazakh, Russian and English (plus most Latin-alphabet languages): Ә Ғ Қ Ң Ө Ұ Ү Һ І all included.

```
 Windows PC                                                 ESP32-S3 + TFT
┌───────────────────────────────────────────────┐   USB    ┌──────────────────────┐
│ Spotify / browser / …                         │  cable   │ firmware/            │
│   └─ Windows media controls                   │ ───────▶ │   LyricsDisplay      │
│        └─ pc/start.bat ─ LRCLIB               │  lyrics, │ draws the lyrics     │
│             └─ control panel :8765 (browser)  │  timing  │ as they're sung      │
└───────────────────────────────────────────────┘ ◀─────── └──────────────────────┘
                                                   button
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
2. **Close the Lyrics Display app** if it's running (only one program can use the port).
3. Open **Arduino IDE → File → Open →** `firmware/LyricsDisplay/LyricsDisplay.ino`.
4. **Tools** menu:
   - Board: **esp32 → ESP32S3 Dev Module**
   - USB CDC On Boot: **Enabled**
   - Port: the COM port that appeared when you plugged the board in
   - Leave everything else at its default.
5. Click **Upload** (→).
   If it hangs at `Connecting......`: hold the **BOOT** button, press and release **RESET** (or RST/EN),
   then release BOOT, and upload again.

After the upload the logo draws itself on the screen, then it shows *"Waiting for the PC app"*.

> **Updating?** Upload the firmware again exactly like this (the control panel's Device tab shows which
> version runs: 4 has the Dark and White styles). The PC app works with older firmware too, but the screen
> settings, the new look and the BOOT button need the new one.

<details><summary>Same thing from a terminal (arduino-cli)</summary>

```bat
set CLI="%LOCALAPPDATA%\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
%CLI% compile --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc firmware\LyricsDisplay
%CLI% upload  --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc -p COM5 firmware\LyricsDisplay
```
</details>

## 3. Start the PC app

Double-click **`pc\start.bat`**. The first run installs the Python packages it needs and opens the
**control panel** in your browser. Later you get there with **`pc\Control panel.url`**, by pressing `o`
in the start.bat window, or by typing <http://localhost:8765>. Then play a song:

```
22:27:44 Control panel: http://localhost:8765
22:27:44 ESP32 connected on COM5 (firmware v2)
22:27:44 ▶ Imagine Dragons — Believer  [Spotify]
22:27:45    synced lyrics, 45 lines from LRCLIB #379
22:27:52    0:07  First things first, I'ma say all the words inside my head
```

**Start automatically with Windows:** Control panel → **Device** → *Start Lyrics Display with Windows*.
It then runs without a window (output goes to `pc\bridge.log`) and the panel is at the same address.

---

## Getting the timing right

Lyrics from LRCLIB are timed for the album version of a song. Music videos often have an intro, a
remix runs faster, Bluetooth headphones play a bit late… The **Timing** box in the control panel fixes it,
and the fix is **remembered for that song**:

| What to do | How |
|------------|-----|
| **Tap** | Press **Space** (or the big button) the moment the line shown on the button starts. Best for small errors. |
| **Way off** (several seconds) | Above the lyrics, set *Click a line to* → **sync it to now**, then click the line you hear being sung. |
| **Nudge** | `‹ 0.1` / `0.1 ›` buttons, or the **← →** keys (with **Shift**: 1 s). ← = lyrics earlier. |
| **Drag** | Grab the timeline strip under the lyrics and slide the lines left (earlier) or right (later), or scroll on it. |
| **Every song is off by the same amount** | Device tab → *Timing for every song* (e.g. 0.2 s later for Bluetooth headphones). |

The screen shows a short message like *"Lyrics 0.5 s earlier"* when you change it. **Reset** goes back
to the original timing. Keys in the start.bat window still work too: `+` / `-` (0.25 s), `s` (tap), `0` (reset).

## Wrong or missing lyrics

Control panel → **Lyrics** tab:

- **Choose another version** — searches LRCLIB and lists the matches. *Same length* means its timing
  fits the song you're playing. Your choice is remembered.
- **Edit lyrics** — fix a line, or paste lyrics from anywhere. Saved as `pc\lyrics\Artist - Title.lrc`,
  which wins over LRCLIB from then on.
- **Sync by tapping** (in the editor) — for lyrics without timing (or that you pasted): play the song from
  the start and press **Space** whenever a new line begins. Save, done — synced lyrics for that song forever.
- **This song has no lyrics** — stops it from showing wrong ones. **Search again** — forgets the choice.

You can also drop `.lrc` files into `pc\lyrics\` yourself ([format](pc/lyrics/README.txt)), and add songs on
[lrclib.net](https://lrclib.net) for everyone.

## The screen

Control panel → **Screen** tab (the ESP32 remembers these, even without the PC):

- **Style**: **Dark** (black; a rose on the right, the words beside it) or **White** (white; a turning
  record with the cover as a picture disc). In both the words fade in one by one as they're sung.
- **Picture**: shown, or **lyrics only** (bigger room for the words, readable from across the room).
- **Text size** normal / large. **Words appear as they're sung** on / off (off: the whole line at once).
- Before the singing starts and in long instrumental parts the screen shows the song's title and artist.
- **When nothing plays**: clock or dark screen. 24-hour clock.
- **Upside down**, **invert colours**, **swap red and blue** — fixes for the screen itself, with a colour test.

The buttons at the top of the panel switch the screen between **Lyrics** (automatic), **Clock** and **Off**.
The module has no backlight pin, so "Off" is a black screen with the backlight still on.

**BOOT button** (needs the new firmware): click = play/pause, double-click = next song, hold ~1 s = screen
off/on (works even when the PC app isn't running). It can be turned off in the Screen tab.

## Which player is followed

The **Players** tab lists everything in the Windows media flyout. The screen follows the player you most
recently started (or skipped a song in) and **stays on it while it's paused** — it doesn't jump to some
other paused player. **Videos longer than 20 minutes are skipped** (screensavers, "10 hours of rain",
streams), so they can't steal the screen from your music. You can also pin one player, or ignore one.
After a pause of 2 minutes (changeable) the screen shows the clock.

### Options

Add these to the `python lyrics_bridge.py` line in `start.bat`, or run them in a terminal from the `pc` folder:

| Option | What it does |
|--------|--------------|
| `--lan` | let your phone (same Wi-Fi) open the control panel; the address is shown in the Device tab |
| `--port COM5` | use this port instead of finding the ESP32 automatically |
| `--web-port 8765` | another port for the control panel |
| `--ignore Telegram` | don't follow that app (repeatable; the Players tab does the same) |
| `--console` | no ESP32 needed: print the lyrics in the terminal |
| `--test "Artist - Title"` | pretend a song is playing (tests the display without music) |
| `--fake-device` | pretend an ESP32 is connected (try the control panel without hardware) |

---

## Troubleshooting

| What you see | Fix |
|--------------|-----|
| Screen stays white or black | Check the wiring first (CS, DC, RST, SCL, SDA, and VCC on **3V3**). Flash `firmware/TftTest` to test the screen on its own (it cycles full-screen colours). Then try `TFT_SPI_MODE 3` in `config.h`, and after that `TFT_SPI_FREQ 20000000`. |
| Screen stays dark and the ESP32 stops responding once the display is wired | The display isn't getting power: use the `3V3` pin for VCC, not `5V`. |
| Colours inverted, red/blue swapped, upside down | Control panel → Screen → *Colours look wrong?* (or `TFT_INVERT` / `TFT_BGR` / `TFT_ROTATION` in `config.h`) |
| Random pixels or noise | Shorter or better jumper wires, then `TFT_SPI_FREQ 20000000` |
| Animation looks a bit jerky | It runs at about 30 frames per second at the default 40 MHz. With short wires try `TFT_SPI_FREQ 80000000` in `config.h` (smoother); go back if the picture gets noisy. |
| Stuck on "Waiting for the PC app" | Run `pc\start.bat`. It should print *ESP32 connected*. |
| `COMx is busy` | Close the Arduino IDE Serial Monitor (only one program can use the port at a time) |
| The control panel doesn't open | The app isn't running, or another program uses port 8765 (start.bat says so): use `--web-port 8780`. |
| Lyrics follow the wrong player | Players tab: pin the right one, or ignore the other. |
| Lyrics consistently early or late | See *Getting the timing right*. Every song: Device → *Timing for every song*. |
| No COM port / upload fails | Use a data USB cable (some cables only charge), and use the BOOT + RESET trick above. Boards with a CH340 chip need the [CH340 driver](https://www.wch-ic.com/downloads/CH341SER_EXE.html) if Windows doesn't find it. |
| A player isn't detected | It has to show up in the Windows volume / media flyout. If a desktop app doesn't, use its web version in Chrome or Edge. |
| "~" before the song length | Only unsynced lyrics exist, so the scrolling is estimated — use *Sync by tapping* |

## How it works

- **`pc/start.bat`** runs `lyrics_bridge.py`, which reads the Windows *System Media Transport Controls*
  (what the volume flyout shows): title, artist, cover and playback position of every player.
  Players report their position only now and then, so the app runs its own clock in between — and when a
  player pauses or resumes without a fresh report, it freezes / continues its own estimate instead of
  trusting the stale one (that used to make the lyrics jump ahead after a pause).
- It looks up lyrics (`pc/lyrics` → `pc/cache` → LRCLIB), cleans up YouTube-style titles
  ("Artist - Song (Official Video)"), and sends everything to the ESP32 as JSON lines over USB:
  the lyrics, a 128×128 cover, and the playback position twice a second.
  Big messages are acknowledged by the ESP32 one at a time, because its USB driver silently drops data
  when its buffer is full. The protocol is described at the top of
  [`pc/lyricsdisplay/device.py`](pc/lyricsdisplay/device.py).
- The control panel (`pc/web/`) is served by the same app and gets live updates from it.
- **`firmware/LyricsDisplay`** keeps its own clock between position updates, finds the current line, and
  redraws the whole screen about 30 times a second: in 320×40 strips into two small buffers, sending one to
  the display by DMA ([LovyanGFX](https://github.com/lovyan03/LovyanGFX)) while drawing the other — no
  flicker, no PSRAM needed. The dark style's rose is a picture in flash (rendered once by
  `tools/make_rose.py` from the classic parametric rose); the white style's record is drawn from scratch
  every frame and the picture disc is the cover sampled at the record's angle. Text uses anti-aliased
  Noto Sans fonts stored as 4-bit bitmaps in flash and drawn by the firmware's own renderer (`gfx.h`),
  which also splits long words between syllables (Kazakh, Russian and English rules).
- **`tools/screen_sim`** compiles that same drawing code on the PC, so `tools/preview.py` can render
  the pictures above without hardware.

### Files

```
firmware/TftTest/         tiny sketch that only fills the screen with colours (hardware test)
firmware/LyricsDisplay/   Arduino sketch
  config.h                pins and display settings  <- the file you may need to edit
  LyricsDisplay.ino       USB protocol, settings, BOOT button, which screen to show
  ui.h                    the screens and how they move: the two styles, lyric pages, clock, toasts
  gfx.h                   drawing: strips, shapes, the record and picture disc, text, hyphenation
  display.h               LovyanGFX driver setup (ST7789, SPI)
  model.h                 song / lyrics / settings / clock data
  src/fonts/*.h           generated fonts
  src/rose.h              the dark style's rose (generated)
pc/
  start.bat               double-click to run
  Control panel.url       opens the control panel
  lyrics_bridge.py        the PC app (entry point)
  lyricsdisplay/          the PC app's code (media, lyrics, cover art, device link, web server)
  web/                    the control panel (HTML, CSS, JavaScript)
  lyrics/                 your own .lrc files
  tests/                  python -m unittest discover tests
tools/
  make_fonts.py           TTF -> bitmap fonts for the firmware (+ pc/font_charset.txt)
  make_rose.py            renders the rose -> firmware/LyricsDisplay/src/rose.h
  preview.py              renders docs/preview.png and .webp with the firmware's own code
  screen_sim/             the firmware's drawing code running on the PC (used by preview.py)
  wiring_diagram.py       draws docs/wiring.png
  fonts/                  Noto Sans (SIL Open Font License, see OFL.txt)
```

### Customising

- **Look:** most things are in the control panel. Layout sizes, colours and timings are in
  `firmware/LyricsDisplay/ui.h` (`computeMetrics`); how early a new line comes up and the default colour
  in `config.h`. The rose's colours, size and angle are at the top of `tools/make_rose.py` (run it, then
  upload again).
- **Fonts / more alphabets:** edit `FONTS` / `TEXT_CHARSET` in `tools/make_fonts.py`, then run
  `python tools/make_fonts.py` and upload again. The fonts use about 375 KB of the 1.2 MB app space
  (the whole firmware about 790 KB). Korean, Japanese or Chinese need a CJK font and much more flash.
- **Preview changes without hardware:** `python tools/preview.py` (add `--quick` to skip the animation). It needs
  `g++` — MinGW-w64 on Windows ([winlibs.com](https://winlibs.com)) — because it runs the real firmware code.

## Credits

[LRCLIB](https://lrclib.net) for the lyrics database · [LovyanGFX](https://github.com/lovyan03/LovyanGFX) ·
[ArduinoJson](https://arduinojson.org) · [Noto Sans](https://notofonts.github.io) (SIL OFL 1.1) ·
[pywinrt](https://github.com/pywinrt/pywinrt) · [pyserial](https://github.com/pyserial/pyserial)

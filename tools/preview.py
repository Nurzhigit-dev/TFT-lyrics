"""
Render what the ESP32 screen looks like - with the firmware's own drawing code.

    python tools/preview.py           -> docs/preview.png (screens) and docs/preview.webp (animation)
    python tools/preview.py --quick   -> only the screens (the animation takes a little longer)

It compiles tools/screen_sim/sim.cpp together with firmware/LyricsDisplay/ui.h and gfx.h
using g++ (MinGW-w64 on Windows), plays a few scripted situations through it (with covers
made by the PC app's own code) and turns the frames into pictures. Single frames also land
in tools/build/preview_*.png.
"""
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "tools", "build")
SIM_DIR = os.path.join(ROOT, "tools", "screen_sim")
FIRMWARE = os.path.join(ROOT, "firmware", "LyricsDisplay")
EXE = os.path.join(BUILD, "screen_sim.exe" if os.name == "nt" else "screen_sim")
sys.path.insert(0, os.path.join(ROOT, "pc"))
from lyricsdisplay.art import rgb565  # noqa: E402  (the same code the PC app uses)
from lyricsdisplay.lyrics import sing_end  # noqa: E402

W, H = 320, 240
STEP = 33   # ms per frame (~30 fps, like the ESP32 at 40 MHz SPI)
ART = 128   # cover size the firmware asks for

# Sample lyrics written for this preview (not from a real song).
SAMPLE = [
    (0, ""),
    (8200, "Түнгі қала жарығы жанады"),
    (12600, "Әнім саған, жүрегім саған ғана соғады"),
    (18100, "Мы идём сквозь тёмный город до утра"),
    (23400, "And we keep on dancing till the morning light"),
    (28900, "Ұмытпа мені, өзің білесің"),
    (33000, "Всё будет хорошо"),
    (37500, ""),
]


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def demo_cover(size, style):
    """A made-up album cover (sunset over mountains)."""
    palettes = [((255, 94, 98), (86, 60, 220), (40, 24, 90), (70, 40, 140)),
                ((40, 200, 190), (20, 60, 140), (10, 40, 70), (20, 80, 110)),
                ((255, 170, 60), (200, 40, 90), (60, 20, 50), (110, 30, 70))]
    top, bot, m1, m2 = palettes[style % len(palettes)]
    S = size * 4
    img = Image.new("RGB", (S, S))
    d = ImageDraw.Draw(img)
    for y in range(S):
        d.line([(0, y), (S, y)], fill=mix(top, bot, y / S))
    d.ellipse((S * 0.15, S * 0.18, S * 0.7, S * 0.73), fill=(255, 214, 120))
    d.polygon([(0, S), (S * 0.42, S * 0.5), (S * 0.8, S)], fill=m1)
    d.polygon([(S * 0.33, S), (S * 0.75, S * 0.6), (S, S * 0.8), (S, S)], fill=m2)
    return img.resize((size, size), Image.LANCZOS)


def cover_file(style):
    """The cover as the PC app sends it (RGB565) and its accent colour."""
    cover = demo_cover(512, style)
    art = os.path.join(BUILD, f"sim_art{style}.bin")
    with open(art, "wb") as f:
        f.write(rgb565(cover.resize((ART, ART), Image.LANCZOS)))
    accent = "%02X%02X%02X" % mix(cover.resize((1, 1), Image.LANCZOS).getpixel((0, 0)), (255, 255, 255), 0.25)
    return art, accent


def build_sim():
    sources = [os.path.join(SIM_DIR, f) for f in os.listdir(SIM_DIR)]
    sources += [os.path.join(FIRMWARE, f) for f in ("ui.h", "gfx.h", "model.h", "config.h", "src/rose.h")]
    if os.path.exists(EXE) and all(os.path.getmtime(s) <= os.path.getmtime(EXE) for s in sources):
        return
    gxx = shutil.which("g++")
    if not gxx:
        sys.exit("g++ not found - install MinGW-w64 (e.g. winlibs.com) to render previews")
    os.makedirs(BUILD, exist_ok=True)
    print("compiling the screen simulator...")
    subprocess.run([gxx, "-std=c++17", "-O2", "-DLYRICS_HOST", "-I", SIM_DIR, "-I", FIRMWARE,
                    os.path.join(SIM_DIR, "sim.cpp"), "-o", EXE], check=True)


def run(name, settings, lines=(), events=()):
    """Play a scenario through the simulator; returns the frames as PIL images."""
    scen = os.path.join(BUILD, f"sim_{name}.txt")
    out = os.path.join(BUILD, f"sim_{name}.rgb")
    with open(scen, "w", encoding="utf-8", newline="\n") as f:
        for k, v in settings.items():
            f.write(f"{k} {v}\n")
        for i, (ms, text) in enumerate(lines):
            nxt = lines[i + 1][0] if i + 1 < len(lines) else ms + 5000
            f.write(f"line {ms} {sing_end(ms, text, nxt) if text else nxt} {text}\n")
        for frame, kind, *arg in events:
            f.write(f"event {frame} {kind} {' '.join(arg)}\n".rstrip() + "\n")
    subprocess.run([EXE, scen, out], check=True)
    data = open(out, "rb").read()
    n = len(data) // (W * H * 3)
    return [Image.frombytes("RGB", (W, H), data[i * W * H * 3:(i + 1) * W * H * 3]) for i in range(n)]


def main():
    build_sim()
    c0, c2 = cover_file(0), cover_file(2)

    def song(cover, **kw):
        art, accent = cover
        s = {"screen": "track", "art": art, "accent": accent, "title": "Түнгі қала", "artist": "Demo Artist",
             "dur": 201000, "step": STEP}
        s.update(kw)
        return s

    dark = run("dark", song(c0, start=15200, frames=150, theme=0), SAMPLE)
    white = run("white", song(c2, start=17600, frames=150, theme=1), SAMPLE)
    intro = run("intro", song(c0, start=3000, frames=1, theme=0))
    white_big = run("white_big", song(c2, start=25300, frames=1, theme=1, layout=1, size=1), SAMPLE)
    clock_args = {"screen": "idle", "clock": "21 47 57", "date": "Жексенбі, 27 қыркүйек", "frames": 90, "step": STEP,
                  "warmup": 30}
    clock_dark = run("clock_dark", dict(clock_args, theme=0))
    clock_white = run("clock_white", dict(clock_args, theme=1, frames=1))

    shots = [("dark", dark[0]), ("white", white[60]), ("dark: before the first line", intro[0]),
             ("white: lyrics only, large", white_big[0]), ("clock (dark)", clock_dark[0]),
             ("clock (white)", clock_white[0])]
    for name, img in shots:
        img.save(os.path.join(BUILD, f"preview_{name.split(':')[0].split(' ')[0]}_{len(name)}.png"))

    scale, gap = 2, 16
    sheet = Image.new("RGB", (3 * W * scale + 4 * gap, 2 * (H * scale + 30) + gap), (32, 32, 36))
    d = ImageDraw.Draw(sheet)
    for i, (name, img) in enumerate(shots):
        x, y = gap + (i % 3) * (W * scale + gap), gap + (i // 3) * (H * scale + 30)
        sheet.paste(img.resize((W * scale, H * scale), Image.NEAREST), (x, y))
        d.text((x, y + H * scale + 6), name, fill=(200, 200, 200))
    out = os.path.join(ROOT, "docs", "preview.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out)
    print("wrote", out)
    if "--quick" in sys.argv:
        return

    # The animation: the dark style (words fading in, a line change), then the white one (typing).
    frames = dark[:150] + white[:150]
    anim = [f.resize((W * 2, H * 2), Image.NEAREST) for f in frames]
    out = os.path.join(ROOT, "docs", "preview.webp")
    anim[0].save(out, save_all=True, append_images=anim[1:], duration=STEP, loop=0, quality=80, method=4)
    print("wrote", out, f"({os.path.getsize(out) // 1024} KB, {len(anim)} frames)")


if __name__ == "__main__":
    main()

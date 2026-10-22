"""Draws docs/wiring.png (GMT028-05 display -> ESP32-S3). python tools/wiring_diagram.py"""
import os

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "tools", "fonts")
OUT = os.path.join(ROOT, "docs", "wiring.png")

S = 2  # draw at 2x for smooth lines
W, H = 980, 520
BG, INK, SUB, BOARD = (250, 250, 252), (30, 32, 40), (110, 115, 130), (235, 237, 243)

# display pin, ESP32-S3 pin, wire colour, what it does
WIRES = [
    ("GND", "GND", (40, 40, 40), "ground"),
    ("VCC", "3V3", (220, 50, 50), "power (use 3V3, not the 5V pin)"),
    ("SCL", "GPIO 12", (240, 170, 0), "SPI clock"),
    ("SDA", "GPIO 11", (40, 160, 70), "SPI data (MOSI)"),
    ("RST", "GPIO 8", (150, 150, 160), "reset"),
    ("DC", "GPIO 9", (40, 110, 220), "data / command"),
    ("CS", "GPIO 10", (150, 70, 200), "chip select"),
]


def font(name, px):
    return ImageFont.truetype(os.path.join(FONTS, name), px * S)


def main():
    img = Image.new("RGB", (W * S, H * S), BG)
    d = ImageDraw.Draw(img)
    f_title, f_head, f_pin, f_note = font("NotoSans-SemiBold.ttf", 26), font("NotoSans-SemiBold.ttf", 19), \
        font("NotoSans-SemiBold.ttf", 17), font("NotoSans-Regular.ttf", 15)

    def t(xy, s, f, fill=INK, anchor="la"):
        d.text((xy[0] * S, xy[1] * S), s, font=f, fill=fill, anchor=anchor)

    t((40, 28), "Wiring: GMT028-05 (ST7789, 2.8\")  to  ESP32-S3", f_title)
    t((40, 66), "Follow the labels printed on the boards - the pin order on your display may differ.", f_note, SUB)

    top, step = 130, 46
    # display board (left)
    dx0, dx1 = 40, 300
    d.rounded_rectangle((dx0 * S, (top - 40) * S, dx1 * S, (top + step * len(WIRES)) * S), 18 * S, fill=BOARD, outline=(200, 203, 212), width=2 * S)
    t((dx0 + 20, top - 32), "2.8\" TFT display", f_head)
    d.rectangle(((dx0 + 20) * S, (top + 4) * S, (dx0 + 150) * S, (top + step * len(WIRES) - 24) * S), fill=(24, 28, 44))
    t((dx0 + 85, top + step * len(WIRES) / 2 - 10), "screen", f_note, (150, 160, 190), "mm")
    # ESP32 board (right)
    ex0, ex1 = 660, 940
    d.rounded_rectangle((ex0 * S, (top - 40) * S, ex1 * S, (top + step * len(WIRES)) * S), 18 * S, fill=(28, 34, 48), outline=(60, 70, 90), width=2 * S)
    t((ex0 + 24, top - 32), "ESP32-S3 board", f_head, (230, 234, 245))

    for i, (dp, ep, col, what) in enumerate(WIRES):
        y = top + 20 + i * step
        px_d, px_e = dx1 - 22, ex0 + 22
        # pins
        d.ellipse(((px_d - 7) * S, (y - 7) * S, (px_d + 7) * S, (y + 7) * S), fill=(200, 170, 60), outline=(120, 100, 30), width=S)
        d.ellipse(((px_e - 7) * S, (y - 7) * S, (px_e + 7) * S, (y + 7) * S), fill=(200, 170, 60), outline=(120, 100, 30), width=S)
        t((px_d - 16, y), dp, f_pin, INK, "rm")
        t((px_e + 16, y), ep, f_pin, (230, 234, 245), "lm")
        # wire
        d.line((px_d * S, y * S, px_e * S, y * S), fill=col, width=6 * S)
        t(((px_d + px_e) / 2, y - 7), what, f_note, SUB, "ms")

    t((40, H - 58), "The USB cable from the ESP32 to the PC powers everything and carries the lyrics.", f_note, SUB)
    t((40, H - 34), "Wired other pins? Change the numbers in firmware/LyricsDisplay/config.h", f_note, SUB)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    img.resize((W, H), Image.LANCZOS).save(OUT)
    print("wrote", OUT)


if __name__ == "__main__":
    main()

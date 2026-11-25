"""
Generate anti-aliased bitmap fonts from TrueType fonts and write them as C headers that
get compiled into the firmware (and into the PC screen simulator, tools/screen_sim).

    python tools/make_fonts.py

Output:
    firmware/LyricsDisplay/src/fonts/*.h   glyph table + 4-bit alpha bitmaps (stays in flash)
    pc/font_charset.txt                    the characters the screen can draw (the PC app filters text with it)

Each header defines
    static const uint8_t <name>_bits[]     every glyph bitmap one after another: 4 bits of alpha per pixel,
                                           two pixels per byte (left one in the high nibble), each row
                                           starting on a new byte
    static const Glyph   <name>_glyphs[]   {code point, width, height, advance, dx, dy, 0, bitmap offset},
                                           sorted by code point; dx = left edge from the pen position,
                                           dy = top edge above the baseline
    static const Font    <name>            {glyphs, count, bits, pixel size, ascent, descent, space advance}
The Glyph / Font structs are declared in firmware/LyricsDisplay/gfx.h before these are included.

"Condensed" fonts are Noto Sans drawn 4x larger, squeezed sideways and scaled back down.
"""
import os
import sys

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(ROOT, "tools", "fonts")
OUT_H = os.path.join(ROOT, "firmware", "LyricsDisplay", "src", "fonts")
OUT_CHARSET = os.path.join(ROOT, "pc", "font_charset.txt")  # the PC app filters text with it


def ranges(*spans):
    out = []
    for s in spans:
        if isinstance(s, tuple):
            out.extend(range(s[0], s[1] + 1))
        else:
            out.append(s)
    return out


# Everything lyrics / titles need for English, Russian, Kazakh (Cyrillic and the
# 2021 Latin alphabet) and most other European languages.
TEXT_CHARSET = ranges(
    (0x0020, 0x007E),  # Basic Latin
    (0x00A0, 0x00FF),  # Latin-1 Supplement (é ñ ü ö « » …)
    (0x0100, 0x017F),  # Latin Extended-A (ş ğ ı ł ő ž …)
    (0x0400, 0x04FF),  # Cyrillic, incl. Kazakh Ә Ғ Қ Ң Ө Ұ Ү Һ І
    (0x2010, 0x2015),  # dashes
    (0x2018, 0x201F),  # typographic quotes
    0x2022, 0x2026, 0x2030, 0x2039, 0x203A,  # • … ‰ ‹ ›
    0x20AC, 0x20B8, 0x20BD, 0x2116, 0x2122,  # € ₸ ₽ № ™
)
CLOCK_CHARSET = [ord(c) for c in " 0123456789:"]

# name, ttf file, pixel size, charset, width (1 = normal, < 1 = condensed)
FONTS = [
    ("font_dark", "NotoSans-Medium.ttf", 20, TEXT_CHARSET, 1.0),      # dark style lyrics
    ("font_dark_l", "NotoSans-Medium.ttf", 25, TEXT_CHARSET, 1.0),    # ... "Large" text size
    ("font_white", "NotoSans-Medium.ttf", 25, TEXT_CHARSET, 0.80),    # white style lyrics (condensed)
    ("font_white_l", "NotoSans-Medium.ttf", 31, TEXT_CHARSET, 0.80),  # ... "Large" text size
    ("font_small", "NotoSans-Medium.ttf", 13, TEXT_CHARSET, 1.0),     # small print
    ("font_clock", "NotoSans-Regular.ttf", 76, CLOCK_CHARSET, 1.0),
]
SUPERSAMPLE = 4   # for condensed fonts


def render_glyph(font, ch, squeeze, ss):
    """Return (8-bit bitmap bytes, w, h, dx, dy, advance) cropped to the ink.
    `font` is ss times the final size; the bitmap is scaled by squeeze/ss across and 1/ss down."""
    adv = int(round(font.getlength(ch) * squeeze / ss))
    left, top, right, bottom = font.getbbox(ch, anchor="ls")
    w, h = right - left, bottom - top
    if w <= 0 or h <= 0:
        return b"", 0, 0, 0, 0, adv
    pad = 2 * ss  # render with a margin so nothing gets clipped, then crop to the real ink
    img = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
    ImageDraw.Draw(img).text((pad - left, pad - top), ch, font=font, fill=255, anchor="ls")
    pen_x, base_y = pad - left, pad - top       # pen position and baseline inside img
    if ss > 1 or squeeze != 1:
        w2, h2 = max(1, round(img.width * squeeze / ss)), max(1, round(img.height / ss))
        sx, sy = w2 / img.width, h2 / img.height
        img = img.resize((w2, h2), Image.LANCZOS)
        pen_x, base_y = pen_x * sx, base_y * sy
    ink = img.point(lambda v: v if v > 6 else 0).getbbox()
    if not ink:
        return b"", 0, 0, 0, 0, adv
    x0, y0, x1, y1 = ink
    img = img.crop(ink)
    return img.tobytes(), img.width, img.height, int(round(x0 - pen_x)), int(round(base_y - y0)), adv


def pack4(bmp, w, h):
    """8-bit alpha -> 4 bits per pixel, two per byte, rows padded to whole bytes."""
    out = bytearray()
    for y in range(h):
        row = bmp[y * w:(y + 1) * w]
        for x in range(0, w, 2):
            hi = (row[x] + 8) // 17
            lo = (row[x + 1] + 8) // 17 if x + 1 < w else 0
            out.append((hi << 4) | lo)
    return bytes(out)


def build_font(ttf_path, px, charset, squeeze):
    ss = SUPERSAMPLE if squeeze != 1 else 1
    cmap = TTFont(ttf_path).getBestCmap()
    font = ImageFont.truetype(ttf_path, px * ss)
    glyphs, missing = [], []
    for cp in sorted(set(charset)):
        if cp != 0x20 and cp not in cmap:
            missing.append(cp)
            continue
        bmp, w, h, dx, dy, adv = render_glyph(font, chr(cp), squeeze, ss)
        assert w < 256 and h < 256 and adv < 256 and -128 <= dx < 128 and -128 <= dy < 128, chr(cp)
        glyphs.append((cp, w, h, adv, dx, dy, pack4(bmp, w, h)))
    ascent = max((g[5] for g in glyphs if g[2]), default=px)
    descent = max((g[2] - g[5] for g in glyphs if g[2]), default=0)
    space = next((g[3] for g in glyphs if g[0] == 0x20), px * 2 // 7)
    return glyphs, missing, ascent, descent, space


def write_header(path, name, px, glyphs, ascent, descent, space, comment):
    bits, table = bytearray(), []
    for cp, w, h, adv, dx, dy, bmp in glyphs:
        table.append((cp, w, h, adv, dx, dy, len(bits)))
        bits += bmp
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"// {comment}\n// Generated by tools/make_fonts.py - do not edit by hand.\n#pragma once\n\n")
        f.write(f"static const uint8_t {name}_bits[] = {{\n")
        for i in range(0, len(bits), 24):
            f.write("  " + ",".join(str(b) for b in bits[i:i + 24]) + ",\n")
        f.write("};\n\n")
        f.write(f"static const Glyph {name}_glyphs[] = {{\n")
        for cp, w, h, adv, dx, dy, off in table:
            f.write(f"  {{0x{cp:04X}, {w}, {h}, {adv}, {dx}, {dy}, 0, {off}}},\n")
        f.write("};\n\n")
        f.write(f"static const Font {name} = {{{name}_glyphs, {len(table)}, {name}_bits, {px}, {ascent}, {descent}, {space}}};\n")
    return len(bits) + 12 * len(table)


def main():
    os.makedirs(OUT_H, exist_ok=True)
    keep = {name + ".h" for name, *_ in FONTS}
    for fn in os.listdir(OUT_H):          # fonts that aren't in the list any more
        if fn.endswith(".h") and fn not in keep:
            os.remove(os.path.join(OUT_H, fn))
    total = 0
    for name, ttf, px, charset, squeeze in FONTS:
        glyphs, missing, asc, desc, space = build_font(os.path.join(FONT_DIR, ttf), px, charset, squeeze)
        if name == "font_dark":
            os.makedirs(os.path.dirname(OUT_CHARSET), exist_ok=True)
            with open(OUT_CHARSET, "w", encoding="utf-8") as f:
                f.write("# Characters the ESP32 lyrics font can draw (generated by tools/make_fonts.py)\n")
                f.write(" ".join(f"{g[0]:X}" for g in glyphs) + "\n")
        wide = "" if squeeze == 1 else f", {int(squeeze * 100)}% wide"
        size = write_header(os.path.join(OUT_H, name + ".h"), name, px, glyphs, asc, desc, space,
                            f"{os.path.splitext(ttf)[0]} {px}px{wide}, {len(glyphs)} glyphs, ascent {asc} descent {desc}")
        total += size
        miss = f", {len(missing)} not in font: " + " ".join(f"U+{c:04X}" for c in missing[:12]) if missing else ""
        print(f"{name:13s} {ttf:22s} {px:3d}px{wide:12s} {len(glyphs):4d} glyphs {size / 1024:7.1f} KB{miss}")
    print(f"total {total / 1024:.0f} KB of flash")


if __name__ == "__main__":
    sys.exit(main())

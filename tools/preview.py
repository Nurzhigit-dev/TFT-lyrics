"""
Render what the ESP32 screen will look like, without any hardware.

    python tools/preview.py            -> docs/preview.png

It uses the exact same VLW font files as the firmware (tools/build/*.vlw, made by
make_fonts.py), draws them the way LovyanGFX does (alpha blend, RGB565 colours)
and follows the layout constants in firmware/LyricsDisplay/ui.h. Keep the two in
sync if you change the layout.
"""
import math
import os
import struct

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "tools", "build")

W, H = 320, 240
HEADER_H, FOOTER_H = 54, 26
LYR_Y, LYR_H = HEADER_H, H - HEADER_H - FOOTER_H
FOOT_Y = H - FOOTER_H
PAD_X, TEXT_W = 14, W - 28
ROW_H, ROW_BASE, LINE_GAP, ANCHOR_Y, FADE_PX = 28, 20, 8, 66, 34
ART, ART_X, ART_Y, ART_R = 42, 10, 6, 6
TITLE_X = ART_X + ART + 10
WHITE = (255, 255, 255)
BAYER4 = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def to565(c):
    return ((c[0] & 0xF8) << 8) | ((c[1] & 0xFC) << 3) | (c[2] >> 3)


def from565(v):
    r, g, b = (v >> 11) & 31, (v >> 5) & 63, v & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


class Screen:
    """A 320x240 RGB565 frame buffer, like the ESP32 sprite strips."""

    def __init__(self):
        self.px = [[0] * W for _ in range(H)]
        self.bg = [(0, 0, 0)] * H

    def gradient(self, top, bot):
        for y in range(H):
            t = y / (H - 1)
            r, g, b = (top[i] + (bot[i] - top[i]) * t for i in range(3))
            self.bg[y] = (int(r), int(g), int(b))
            for x in range(W):
                d = (BAYER4[y & 3][x & 3] + 0.5) / 16
                r5, g6, b5 = min(31, int(r * 31 / 255 + d)), min(63, int(g * 63 / 255 + d)), min(31, int(b * 31 / 255 + d))
                self.px[y][x] = (r5 << 11) | (g6 << 5) | b5

    def bg_at(self, y):
        return self.bg[max(0, min(H - 1, y))]

    def blend(self, x, y, color, alpha):  # LovyanGFX's formula
        if 0 <= x < W and 0 <= y < H and alpha > 0:
            back = from565(self.px[y][x])
            p = 1 + alpha
            self.px[y][x] = to565(tuple((color[i] * p + back[i] * (257 - p)) >> 8 for i in range(3)))

    def coverage_shape(self, draw_fn, color, bbox):
        """Anti-aliased shape: draw_fn(ImageDraw, scale) on a 4x mask, then blend."""
        x0, y0, x1, y1 = bbox
        S = 4
        m = Image.new("L", ((x1 - x0) * S, (y1 - y0) * S), 0)
        draw_fn(ImageDraw.Draw(m), S, x0, y0)
        m = m.resize((x1 - x0, y1 - y0), Image.BOX)
        for yy in range(m.height):
            for xx in range(m.width):
                a = m.getpixel((xx, yy))
                if a:
                    self.blend(x0 + xx, y0 + yy, color, a)

    def circle(self, cx, cy, r, color):
        self.coverage_shape(lambda d, S, x0, y0: d.ellipse(((cx - r - x0) * S, (cy - r - y0) * S, (cx + r + 1 - x0) * S, (cy + r + 1 - y0) * S), fill=255),
                            color, (cx - r - 1, cy - r - 1, cx + r + 2, cy + r + 2))

    def rrect(self, x, y, w, h, r, color):
        self.coverage_shape(lambda d, S, x0, y0: d.rounded_rectangle(((x - x0) * S, (y - y0) * S, (x + w - x0) * S - 1, (y + h - y0) * S - 1), r * S, fill=255),
                            color, (x - 1, y - 1, x + w + 1, y + h + 1))

    def rect(self, x, y, w, h, color):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if 0 <= xx < W and 0 <= yy < H:
                    self.px[yy][xx] = to565(color)

    def image(self, scale=2):
        img = Image.new("RGB", (W, H))
        img.putdata([from565(v) for row in self.px for v in row])
        return img.resize((W * scale, H * scale), Image.NEAREST)


class VLW:
    def __init__(self, name):
        data = open(os.path.join(BUILD, name + ".vlw"), "rb").read()
        n, _, size, _, asc, desc = struct.unpack(">6i", data[:24])
        self.g = {}
        off = 24 + n * 28
        max_a, max_d = asc, desc
        for i in range(n):
            u, h, w, adv, dy, dx, _ = struct.unpack(">7i", data[24 + i * 28:52 + i * 28])
            self.g[u] = (w, h, adv, dy, dx, data[off:off + w * h])
            off += w * h
            if u > 0xFF or (0x20 < u < 0xA0 and u != 0x7F):
                max_a, max_d = max(max_a, dy), max(max_d, h - dy)
        self.ascent = max_a
        self.space = self.g[0x20][2] if 0x20 in self.g else size * 2 // 7

    def width(self, s):
        left = right = 0
        for ch in s:
            w, h, adv, dy, dx, _ = self.g.get(ord(ch), (self.space, 0, self.space, 0, 0, b""))
            if left == 0 and right == 0 and dx < 0:
                left = right = -dx
            right = left + max(adv, w + dx)
            left += adv
        return right

    def draw(self, scr, s, x, baseline, color, datum="left"):
        if not s:
            return
        cw = self.width(s)
        x -= cw >> 1 if datum == "center" else (cw if datum == "right" else 0)
        first = self.g.get(ord(s[0]))
        sx = -first[4] if first and first[4] < 0 else 0
        top = baseline - self.ascent
        for ch in s:
            w, h, adv, dy, dx, bmp = self.g.get(ord(ch), (0, 0, self.space, 0, 0, b""))
            gx, gy = x + sx + dx, top + (self.ascent - dy)
            for yy in range(h):
                for xx in range(w):
                    a = bmp[yy * w + xx]
                    if a:
                        scr.blend(gx + xx, gy + yy, color, a)
            sx += adv


F_LYR, F_TITLE, F_SMALL, F_CLOCK = VLW("font_lyrics"), VLW("font_title"), VLW("font_small"), VLW("font_clock")


def theme(accent):
    luma = max(0.2126 * accent[0] + 0.7152 * accent[1] + 0.0722 * accent[2], 1)
    mx = max(max(accent), 1)
    k1, k2 = min(46 / luma, 88 / mx), min(9 / luma, 20 / mx)
    top = tuple(min(255, int(c * k1)) for c in accent)
    bot = tuple(min(255, int(c * k2)) for c in accent)
    hi = accent
    for _ in range(6):
        if 0.2126 * hi[0] + 0.7152 * hi[1] + 0.0722 * hi[2] >= 125:
            break
        hi = mix(hi, WHITE, 0.2)
    return top, bot, hi


def wrap_greedy(text, max_w):
    words, rows, cur = text.split(" "), [], ""
    for w in words:
        if not w:
            continue
        cand = (cur + " " + w) if cur else w
        if F_LYR.width(cand) <= max_w:
            cur = cand
        else:
            if cur:
                rows.append(cur)
            cur = w
    if cur:
        rows.append(cur)
    return rows


def wrap_balanced(text):
    best = wrap_greedy(text, TEXT_W)
    if 2 <= len(best) <= 5:
        lo, hi = sum(F_LYR.width(r) for r in best) // len(best), TEXT_W
        while lo < hi:
            mid = (lo + hi) // 2
            if len(wrap_greedy(text, mid)) <= len(best):
                hi = mid
            else:
                lo = mid + 1
        t = wrap_greedy(text, lo)
        if len(t) == len(best):
            best = t
    return best


def cover_art():
    """A made-up album cover for the preview."""
    img = Image.new("RGB", (ART, ART))
    d = ImageDraw.Draw(img)
    for y in range(ART):
        d.line([(0, y), (ART, y)], fill=mix((255, 94, 98), (86, 60, 220), y / ART))
    d.ellipse((6, 8, 30, 32), fill=(255, 200, 90))
    d.polygon([(0, ART), (18, 22), (34, ART)], fill=(40, 24, 90))
    d.polygon([(14, ART), (32, 26), (ART, ART)], fill=(70, 40, 140))
    return img


def draw_art(scr, art):
    for yy in range(ART):
        for xx in range(ART):
            cx = xx if xx < ART_R else (ART - 1 - xx if xx >= ART - ART_R else -1)
            cy = yy if yy < ART_R else (ART - 1 - yy if yy >= ART - ART_R else -1)
            cov = 1.0
            if cx >= 0 and cy >= 0:
                dx, dy = ART_R - (cx + 0.5), ART_R - (cy + 0.5)
                cov = max(0.0, min(1.0, ART_R - math.hypot(dx, dy) + 0.5))
            if cov > 0:
                c = from565(to565(art.getpixel((xx, yy))))
                scr.px[ART_Y + yy][ART_X + xx] = to565(mix(scr.bg_at(ART_Y + yy), c, cov))


def dots(scr, cx, cy, progress, dim, lit):
    for k in range(3):
        on = max(0.0, min(1.0, progress * 3 - k))
        r = 3.6 + (1.0 if on >= 1 else 0.6)
        scr.circle(cx + (k - 1) * 15, cy, int(round(r)), mix(dim, lit, on))


def fmt(ms):
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def track_screen(title, artist, lines, cur, pos_ms, dur_ms, accent, playing=True, state="sync"):
    scr = Screen()
    top, bot, hi = theme(accent)
    scr.gradient(top, bot)
    # header
    draw_art(scr, cover_art())
    F_TITLE.draw(scr, title, TITLE_X, 24, WHITE)
    F_SMALL.draw(scr, artist, TITLE_X, 43, mix(scr.bg_at(38), WHITE, 0.62))
    # lyrics
    soft = mix(scr.bg_at(LYR_Y + LYR_H // 2), WHITE, 0.75)
    if state == "load":
        F_TITLE.draw(scr, "Looking for lyrics", W // 2, LYR_Y + LYR_H // 2 - 8, soft, "center")
        dots(scr, W // 2, LYR_Y + LYR_H // 2 + 18, 0.5, mix(scr.bg_at(LYR_Y + 90), WHITE, 0.2), soft)
    else:
        doc, y = [], 0
        for ms, text in lines:
            rows = wrap_balanced(text) if text else []
            h = len(rows) * ROW_H if rows else ROW_H
            doc.append((y, h, rows, ms))
            y += h + LINE_GAP
        ly0, lh0 = doc[cur][0], doc[cur][1]
        view_top = int(round(ly0 + lh0 * 0.5 - ANCHOR_Y))
        band = [[0] * W for _ in range(H)]  # clip text to the lyrics area
        saved = [row[:] for row in scr.px]
        for i, (ly, lh, rows, ms) in enumerate(doc):
            sy = LYR_Y + ly - view_top
            if sy > LYR_Y + LYR_H + 12 or sy + lh < LYR_Y - 12:
                continue
            if not rows:
                if i == cur:
                    nxt = lines[i + 1][0] if i + 1 < len(lines) else dur_ms
                    dots(scr, W // 2, sy + ROW_H // 2, (pos_ms - ms) / max(1, nxt - ms), mix(scr.bg_at(sy), WHITE, 0.25), WHITE)
                continue
            for r, row in enumerate(rows):
                ry = sy + r * ROW_H
                bg = scr.bg_at(ry + ROW_BASE - 7)
                active = WHITE if playing else mix(bg, WHITE, 0.8)
                col = active if i == cur else mix(bg, WHITE, 0.40 if i < cur else 0.30)
                d = min(ry + ROW_H // 2 - LYR_Y, LYR_Y + LYR_H - (ry + ROW_H // 2))
                if smooth(d / FADE_PX) < 0.15:
                    continue
                col = mix(bg, col, smooth(d / FADE_PX))
                F_LYR.draw(scr, row, W // 2, ry + ROW_BASE, col, "center")
        for yy in list(range(0, LYR_Y)) + list(range(LYR_Y + LYR_H, H)):  # undo overflow outside the area
            scr.px[yy] = saved[yy]
    # footer
    a, b = fmt(pos_ms), ("~" if state == "plain" else "") + fmt(dur_ms)
    tc = mix(scr.bg_at(FOOT_Y + 12), WHITE, 0.55)
    F_SMALL.draw(scr, a, 10, FOOT_Y + 17, tc)
    F_SMALL.draw(scr, b, W - 10, FOOT_Y + 17, tc, "right")
    x0, x1, cy = 10 + F_SMALL.width(a) + 10, W - 10 - F_SMALL.width(b) - 10, FOOT_Y + 12
    scr.rrect(x0, cy - 2, x1 - x0, 4, 2, mix(scr.bg_at(cy), WHITE, 0.16))
    fx = x0 + (x1 - x0) * min(pos_ms, dur_ms) // dur_ms
    scr.rrect(x0, cy - 2, fx - x0, 4, 2, hi)
    if playing:
        scr.circle(fx, cy, 5, WHITE)
    else:
        scr.circle(fx, cy, 7, mix(scr.bg_at(FOOT_Y), WHITE, 0.95))
        scr.rect(fx - 3, cy - 3, 2, 7, scr.bg_at(cy))
        scr.rect(fx + 1, cy - 3, 2, 7, scr.bg_at(cy))
    return scr


def idle_screen():
    scr = Screen()
    scr.gradient((24, 28, 42), (6, 7, 11))
    F_CLOCK.draw(scr, "21:47", W // 2, 124, WHITE, "center")
    F_TITLE.draw(scr, "Жексенбі, 27 қыркүйек", W // 2, 158, mix(scr.bg_at(150), WHITE, 0.7), "center")
    F_SMALL.draw(scr, "Play some music on your PC", W // 2, 214, mix(scr.bg_at(210), WHITE, 0.38), "center")
    return scr


def boot_screen():
    scr = Screen()
    scr.gradient((0, 0, 0), (0, 0, 0))
    F_TITLE.draw(scr, "Lyrics Display", W // 2, 34, WHITE, "center")
    for i, (c, name) in enumerate([((255, 0, 0), "RED"), ((0, 255, 0), "GREEN"), ((0, 0, 255), "BLUE"), ((255, 255, 255), "WHITE"), ((0, 0, 0), "BLACK")]):
        x = 18 + i * 60
        scr.rrect(x, 58, 44, 44, 6, c if i < 4 else (110, 110, 110))
        if i == 4:
            scr.rrect(x + 1, 59, 42, 42, 5, (0, 0, 0))
        F_SMALL.draw(scr, name, x + 22, 122, WHITE, "center")
    F_SMALL.draw(scr, "Each square should match its label.", W // 2, 158, (200, 200, 200), "center")
    F_SMALL.draw(scr, "If not: README > Troubleshooting", W // 2, 178, (200, 200, 200), "center")
    F_SMALL.draw(scr, "Қазақша  ·  Русский  ·  English", W // 2, 214, (140, 140, 150), "center")
    return scr


# Sample lyrics written for this preview (not from a real song).
SAMPLE = [
    (0, ""),
    (8200, "Түнгі қала жарығы жанады"),
    (12600, "Әнім саған, жүрегім саған ғана соғады"),
    (18100, "Мы идём сквозь тёмный город до утра"),
    (23400, "And we keep on dancing till the morning light"),
    (28900, "Ұмытпа мені, өзің білесің"),
    (33000, "Всё будет хорошо"),
]


def main():
    shots = [
        ("playing", track_screen("Түнгі қала", "Demo Artist · Қазақ әні", SAMPLE, 2, 14300, 201000, (236, 94, 110))),
        ("paused", track_screen("A Very Long Song Title That Scrolls Sideways", "Another Artist", SAMPLE, 4, 25400, 214000, (70, 140, 255), playing=False)),
        ("loading", track_screen("Жаңа ән", "Somebody", SAMPLE, 1, 3000, 180000, (60, 200, 150), state="load")),
        ("intro", track_screen("Түнгі қала", "Demo Artist", SAMPLE, 0, 5000, 201000, (236, 94, 110))),
        ("idle", idle_screen()),
        ("boot", boot_screen()),
    ]
    os.makedirs(BUILD, exist_ok=True)
    scale, gap = 2, 16
    sheet = Image.new("RGB", (3 * W * scale + 4 * gap, 2 * (H * scale + 30) + gap), (32, 32, 36))
    d = ImageDraw.Draw(sheet)
    for i, (name, scr) in enumerate(shots):
        img = scr.image(scale)
        img.save(os.path.join(BUILD, f"preview_{name}.png"))
        x, y = gap + (i % 3) * (W * scale + gap), gap + (i // 3) * (H * scale + 30)
        sheet.paste(img, (x, y))
        d.text((x, y + H * scale + 6), name, fill=(200, 200, 200))
    out = os.path.join(ROOT, "docs", "preview.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()

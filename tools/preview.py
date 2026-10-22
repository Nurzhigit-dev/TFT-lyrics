"""
Render what the ESP32 screen will look like, without any hardware.

    python tools/preview.py            -> docs/preview.png (+ tools/build/preview_*.png)

It uses the exact same VLW font files as the firmware (tools/build/*.vlw, made by
make_fonts.py), draws them the way LovyanGFX does (alpha blend, RGB565 colours),
stretches and dithers the cover background with the firmware's integer maths, and
follows the layout in firmware/LyricsDisplay/ui.h. Keep the two in sync if you
change the layout.
"""
import math
import os
import struct
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "tools", "build")
sys.path.insert(0, os.path.join(ROOT, "pc"))
from lyricsdisplay.art import make_background, rgb565  # noqa: E402  (same code the PC app uses)
from lyricsdisplay.lyrics import sing_end  # noqa: E402

W, H = 320, 240
BG_W, BG_H = 64, 48
ART_BIG, ART_SMALL = 96, 48
HDR_ART_X, HDR_ART_Y, HDR_ART_R = 9, 5, 8
TITLE_X = HDR_ART_X + ART_SMALL + 11
K_PAST, K_FUTURE, K_UNSUNG = 0.36, 0.44, 0.62
WHITE, BLACK = (255, 255, 255), (0, 0, 0)
BAYER4 = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def scale(a, k):
    return tuple(min(255, int(v * k)) for v in a)


def luma(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def to565(c):
    return ((c[0] & 0xF8) << 8) | ((c[1] & 0xFC) << 3) | (c[2] >> 3)


def from565(v):  # same rounding as the firmware's from565()
    return (((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31)


class Metrics:
    def __init__(self, layout="full", size="normal", align="center"):
        full, large = layout == "full", size == "large"
        self.layout, self.align = layout, align
        self.header_h = 58 if full else 0
        self.foot_h = 26 if full else 4
        self.foot_y = H - self.foot_h
        self.lyr_y = self.header_h
        self.lyr_h = self.foot_y - self.lyr_y
        self.font = F_LYR_L if large else F_LYR
        self.row_h, self.row_base, self.line_gap = (35, 26, 10) if large else (28, 20, 8)
        self.anchor_y = int(self.lyr_h * 0.42)
        self.fade_px = 30 if full else 42
        self.pad_x = 16 if align == "left" else 14
        self.text_w = W - 2 * self.pad_x


class Screen:
    """A 320x240 RGB565 frame buffer, like the ESP32 sprite strips."""

    def __init__(self):
        self.px = [[0] * W for _ in range(H)]
        self.row_avg = [(0, 0, 0)] * H
        self.clip = (0, 0, W, H)

    # -- backgrounds (gfx.h) ---------------------------------------------------------------
    def gradient(self, top, bot):
        for y in range(H):
            t = y / (H - 1)
            r, g, b = (top[i] + (bot[i] - top[i]) * t for i in range(3))
            self.row_avg[y] = (int(r), int(g), int(b))
            for x in range(W):
                d = (BAYER4[y & 3][x & 3] + 0.5) / 16
                r5, g6, b5 = min(31, int(r * 31 / 255 + d)), min(63, int(g * 63 / 255 + d)), min(31, int(b * 31 / 255 + d))
                self.px[y][x] = (r5 << 11) | (g6 << 5) | b5

    def black(self):
        self.row_avg = [(0, 0, 0)] * H

    def image(self, bg565):
        """The cover background: 64x48 RGB565 stretched 5x, bilinear + ordered dither (fillImage())."""
        vals = struct.unpack("<%dH" % (BG_W * BG_H), bg565)
        src = [[from565(vals[y * BG_W + x]) for x in range(BG_W)] for y in range(BG_H)]
        for y in range(H):
            v = ((2 * y + 1) * 256) // 10 - 128
            v0 = v >> 8 if v >= 0 else -1
            f = v - v0 * 256
            a, b = min(max(v0, 0), BG_H - 1), min(max(v0 + 1, 0), BG_H - 1)
            cr = [((src[a][i][0] * (256 - f) + src[b][i][0] * f) * 3983) >> 12 for i in range(BG_W)]
            cg = [((src[a][i][1] * (256 - f) + src[b][i][1] * f) * 8096) >> 12 for i in range(BG_W)]
            cb = [((src[a][i][2] * (256 - f) + src[b][i][2] * f) * 3983) >> 12 for i in range(BG_W)]
            sr = sum(src[a][i][0] * (256 - f) + src[b][i][0] * f for i in range(BG_W)) // (256 * BG_W)
            sg = sum(src[a][i][1] * (256 - f) + src[b][i][1] * f for i in range(BG_W)) // (256 * BG_W)
            sb = sum(src[a][i][2] * (256 - f) + src[b][i][2] * f for i in range(BG_W)) // (256 * BG_W)
            self.row_avg[y] = (sr, sg, sb)
            row, bay = self.px[y], BAYER4[y & 3]

            def put(x, R, G, B):
                t = (bay[x & 3] * 2 + 1) * 64
                row[x] = (((R + t) >> 11) << 11) | (((G + t) >> 11) << 5) | ((B + t) >> 11)

            put(0, cr[0], cg[0], cb[0])
            put(1, cr[0], cg[0], cb[0])
            for i in range(BG_W - 1):
                R, G, B = cr[i], cg[i], cb[i]
                dR, dG, dB = int((cr[i + 1] - R) / 5), int((cg[i + 1] - G) / 5), int((cb[i + 1] - B) / 5)
                for k in range(5):
                    put(5 * i + 2 + k, R, G, B)
                    R, G, B = R + dR, G + dG, B + dB
            for x in range(5 * (BG_W - 1) + 2, W):
                put(x, cr[-1], cg[-1], cb[-1])

    def bg_at(self, y):
        return self.row_avg[max(0, min(H - 1, y))]

    # -- drawing -------------------------------------------------------------------------
    def blend(self, x, y, color, alpha):  # LovyanGFX's formula
        x0, y0, x1, y1 = self.clip
        if x0 <= x < x1 and y0 <= y < y1 and alpha > 0:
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
        if w <= 0 or h <= 0:
            return
        self.coverage_shape(lambda d, S, x0, y0: d.rounded_rectangle(((x - x0) * S, (y - y0) * S, (x + w - x0) * S - 1, (y + h - y0) * S - 1), r * S, fill=255),
                            color, (x - 1, y - 1, x + w + 1, y + h + 1))

    def rect(self, x, y, w, h, color):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if 0 <= xx < W and 0 <= yy < H:
                    self.px[yy][xx] = to565(color)

    def shadow(self, x0, y0, size, radius, spread, strength):
        drop = spread // 3
        half = size * 0.5
        cx, cy, inner = x0 + half, y0 + drop + half, half - radius
        for y in range(y0 + drop - spread, y0 + drop + size + spread):
            for x in range(x0 - spread, x0 + size + spread):
                if not (0 <= x < W and 0 <= y < H):
                    continue
                qx, qy = abs(x + 0.5 - cx) - inner, abs(y + 0.5 - cy) - inner
                d = math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - radius
                a = strength * (1 - smooth(d / spread))
                if a > 0.01:
                    self.px[y][x] = to565(scale(from565(self.px[y][x]), 1 - a))

    def picture(self, x0, y0, size, img, radius):
        for yy in range(size):
            for xx in range(size):
                cov = 1.0
                cx = radius - xx if xx < radius else (xx - (size - 1 - radius) if xx >= size - radius else 0)
                cy = radius - yy if yy < radius else (yy - (size - 1 - radius) if yy >= size - radius else 0)
                if cx and cy:
                    cov = max(0.0, min(1.0, radius - math.hypot(cx - 0.5, cy - 0.5) + 0.5))
                    if cov <= 0:
                        continue
                p = from565(to565(img.getpixel((xx, yy))))
                x, y = x0 + xx, y0 + yy
                if 0 <= x < W and 0 <= y < H:
                    self.px[y][x] = to565(mix(from565(self.px[y][x]), p, cov) if cov < 1 else p)

    def image_out(self, scale_=2):
        img = Image.new("RGB", (W, H))
        img.putdata([from565(v) for row in self.px for v in row])
        return img.resize((W * scale_, H * scale_), Image.NEAREST)


class VLW:
    def __init__(self, name):
        data = open(os.path.join(BUILD, name + ".vlw"), "rb").read()
        n, _, size, _, asc, desc = struct.unpack(">6i", data[:24])
        self.g = {}
        off = 24 + n * 28
        max_a = asc
        for i in range(n):
            u, h, w, adv, dy, dx, _ = struct.unpack(">7i", data[24 + i * 28:52 + i * 28])
            self.g[u] = (w, h, adv, dy, dx, data[off:off + w * h])
            off += w * h
            if u > 0xFF or (0x20 < u < 0xA0 and u != 0x7F):
                max_a = max(max_a, dy)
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


F_LYR, F_LYR_L, F_TITLE, F_SMALL, F_CLOCK = (VLW("font_lyrics"), VLW("font_lyrics_l"), VLW("font_title"),
                                             VLW("font_small"), VLW("font_clock"))


# ---- theme (ui.h) ---------------------------------------------------------------------
def accent_hi(accent):
    hi = accent
    for _ in range(6):
        if luma(hi) >= 125:
            break
        hi = mix(hi, WHITE, 0.2)
    return hi


def accent_gradient(scr, a):
    L, mx = max(luma(a), 1), max(max(a), 1)
    scr.gradient(scale(a, min(46 / L, 88 / mx)), scale(a, min(9 / L, 20 / mx)))


def wrap_greedy(font, text, max_w):
    words, rows, cur = text.split(" "), [], ""
    for w in words:
        if not w:
            continue
        cand = (cur + " " + w) if cur else w
        if font.width(cand) <= max_w:
            cur = cand
        else:
            if cur:
                rows.append(cur)
            cur = w
    if cur:
        rows.append(cur)
    return rows


def wrap_balanced(font, text, max_w):
    best = wrap_greedy(font, text, max_w)
    if 2 <= len(best) <= 5:
        lo, hi = sum(font.width(r) for r in best) // len(best), max_w
        while lo < hi:
            mid = (lo + hi) // 2
            if len(wrap_greedy(font, text, mid)) <= len(best):
                hi = mid
            else:
                lo = mid + 1
        t = wrap_greedy(font, text, lo)
        if len(t) == len(best):
            best = t
    return best


def demo_cover(size, hue=0):
    """A made-up album cover (sunset over mountains)."""
    palettes = [((255, 94, 98), (86, 60, 220), (40, 24, 90), (70, 40, 140)),
                ((40, 200, 190), (20, 60, 140), (10, 40, 70), (20, 80, 110)),
                ((255, 170, 60), (200, 40, 90), (60, 20, 50), (110, 30, 70))]
    top, bot, m1, m2 = palettes[hue % len(palettes)]
    img = Image.new("RGB", (size * 4, size * 4))
    d = ImageDraw.Draw(img)
    S = size * 4
    for y in range(S):
        d.line([(0, y), (S, y)], fill=mix(top, bot, y / S))
    d.ellipse((S * 0.15, S * 0.18, S * 0.7, S * 0.73), fill=(255, 214, 120))
    d.polygon([(0, S), (S * 0.42, S * 0.5), (S * 0.8, S)], fill=m1)
    d.polygon([(S * 0.33, S), (S * 0.75, S * 0.6), (S, S * 0.8), (S, S)], fill=m2)
    return img.resize((size, size), Image.LANCZOS)


def fmt(ms):
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def dots(scr, cx, cy, progress, dim, lit):
    for k in range(3):
        on = max(0.0, min(1.0, progress * 3 - k))
        r = 3.6 + (1.0 if on >= 1 else 0.6)
        scr.circle(cx + (k - 1) * 15, cy, int(round(r)), mix(dim, lit, on))


def note_icon(scr, cx, cy, sz, c):
    hr = max(2, sz * 22 // 100)
    hx, hy = cx - sz // 5, cy + sz * 28 // 100
    scr.circle(hx, hy, hr, c)
    sx = hx + hr - 1
    scr.rect(sx - 1, cy - sz * 42 // 100, max(2, sz // 10), hy - (cy - sz * 42 // 100), c)


def toast(scr, msg, y):
    w = min(W - 16, F_SMALL.width(msg) + 30)
    x, h = (W - w) // 2, 26
    fill = mix(scr.bg_at(y + h // 2), (10, 11, 16), 0.8)
    scr.rrect(x - 1, y - 1, w + 2, h + 2, h // 2 + 1, mix(fill, WHITE, 0.18))
    scr.rrect(x, y, w, h, h // 2, fill)
    F_SMALL.draw(scr, msg, W // 2, y + 17, WHITE, "center")


# ---- the "now playing" screen ---------------------------------------------------------
def track_screen(title, artist, lines, pos_ms, dur_ms, cover, theme="cover", layout="full", size="normal",
                 align="center", playing=True, state="sync", karaoke=True, toast_msg=None):
    M = Metrics(layout, size, align)
    scr = Screen()
    accent = mix(cover.resize((1, 1), Image.LANCZOS).getpixel((0, 0)), WHITE, 0.25)
    hi = accent_hi(accent)
    if theme == "cover":
        scr.image(rgb565(make_background(cover.resize((256, 256), Image.LANCZOS))))
    elif theme == "black":
        scr.black()
    else:
        accent_gradient(scr, accent)
    big = cover.resize((ART_BIG, ART_BIG), Image.LANCZOS)
    small = big.resize((ART_SMALL, ART_SMALL), Image.BOX)

    if M.header_h:
        scr.shadow(HDR_ART_X, HDR_ART_Y, ART_SMALL, HDR_ART_R, 5, 0.4)
        scr.picture(HDR_ART_X, HDR_ART_Y, ART_SMALL, small, HDR_ART_R)
        scr.clip = (TITLE_X, 0, W - 10, M.header_h)
        F_TITLE.draw(scr, title, TITLE_X, 26, WHITE)
        F_SMALL.draw(scr, artist, TITLE_X, 45, mix(scr.bg_at(40), WHITE, 0.62))

    zy0, zy1 = M.lyr_y, M.lyr_y + M.lyr_h
    scr.clip = (0, zy0, W, zy1)
    soft = mix(scr.bg_at(zy0 + M.lyr_h // 2), WHITE, 0.75)
    if state != "sync" and layout == "lyrics":
        ay = zy0 + 22
        scr.shadow(W // 2 - ART_BIG // 2, ay, ART_BIG, 12, 12, 0.6)
        scr.picture(W // 2 - ART_BIG // 2, ay, ART_BIG, big, 12)
        ty = ay + ART_BIG + 30
        F_TITLE.draw(scr, title, W // 2, ty, WHITE, "center")
        F_SMALL.draw(scr, artist, W // 2, ty + 20, mix(scr.bg_at(ty + 14), WHITE, 0.62), "center")
        F_SMALL.draw(scr, {"none": "No lyrics for this song", "inst": "Instrumental"}.get(state, ""), W // 2, ty + 42,
                     mix(scr.bg_at(ty + 36), WHITE, 0.42), "center")
    elif state == "load":
        cy = zy0 + M.lyr_h // 2 - 8
        F_TITLE.draw(scr, "Looking for lyrics", W // 2, cy, soft, "center")
        dots(scr, W // 2, cy + 26, 0.5, mix(scr.bg_at(zy0 + 90), WHITE, 0.2), soft)
    elif state == "none":
        cy = zy0 + M.lyr_h // 2 - 8
        F_TITLE.draw(scr, "No lyrics for this song", W // 2, cy, soft, "center")
        F_SMALL.draw(scr, "Add them in the control panel", W // 2, cy + 22, mix(scr.bg_at(cy), soft, 0.6), "center")
    else:
        # layout the "document" like ui::layout()
        doc, y = [], 0
        for ms, text in lines:
            rows = wrap_balanced(M.font, text, M.text_w) if text else []
            h = len(rows) * M.row_h if rows else M.row_h
            doc.append((y, h, rows))
            y += h + M.line_gap
        cur = max(i for i, (ms, _) in enumerate(lines) if ms <= pos_ms + 150)
        ly0, lh0, _ = doc[cur]
        top = int(round(ly0 + lh0 * 0.5 - M.anchor_y))
        x = M.pad_x if align == "left" else W // 2
        datum = "left" if align == "left" else "center"
        for i, (ly, lh, rows) in enumerate(doc):
            sy = zy0 + ly - top
            if sy > zy1 + 12 or sy + lh < zy0 - 12:
                continue
            ms, text = lines[i]
            if not rows:
                if i == cur:
                    nxt = lines[i + 1][0] if i + 1 < len(lines) else dur_ms
                    cy = sy + M.row_h // 2
                    dots(scr, W // 2 if align == "center" else M.pad_x + 15, cy, (pos_ms - ms) / max(1, nxt - ms),
                         mix(scr.bg_at(cy), WHITE, 0.25), WHITE)
                continue
            k = (1.0 if playing else 0.8) if i == cur else (K_PAST if i < cur else K_FUTURE)
            fill = karaoke and i == cur
            if fill:
                nxt = lines[i + 1][0] if i + 1 < len(lines) else dur_ms
                end = sing_end(ms, text, nxt)
                total = sum(M.font.width(r) for r in rows)
                sung = int(max(0.0, min(1.0, (pos_ms - ms) / max(1, end - ms))) * total)
                k_uns = K_UNSUNG if playing else 0.55
            for r, row in enumerate(rows):
                ry = sy + r * M.row_h
                d = min(ry + M.row_h // 2 - zy0, zy1 - (ry + M.row_h // 2))
                fade = smooth(d / M.fade_px)
                rw = M.font.width(row)
                row_sung = sung if fill else 0
                if fill:
                    sung = max(0, sung - rw)
                if fade < 0.12:
                    continue
                bg = scr.bg_at(ry + M.row_base - 7)
                c = mix(bg, mix(bg, WHITE, k), fade)
                by = ry + M.row_base
                if not fill or row_sung >= rw:
                    M.font.draw(scr, row, x, by, c, datum)
                    continue
                cu = mix(bg, mix(bg, WHITE, k_uns), fade)
                if row_sung <= 0:
                    M.font.draw(scr, row, x, by, cu, datum)
                    continue
                x0 = x if align == "left" else x - rw // 2
                e = x0 + row_sung
                for (a, b), col in (((0, e - 2), c), ((e - 2, e + 2), mix(cu, c, 0.5)), ((e + 2, W), cu)):
                    scr.clip = (max(0, a), zy0, min(W, b), zy1)
                    M.font.draw(scr, row, x, by, col, datum)
                scr.clip = (0, zy0, W, zy1)
    if layout == "lyrics" and not playing:
        f = mix(scr.bg_at(20), (10, 11, 16), 0.7)
        scr.rrect(W - 34, 8, 26, 26, 8, f)
        scr.rect(W - 34 + 13 - 5, 8 + 13 - 5, 3, 11, WHITE)
        scr.rect(W - 34 + 13 + 1, 8 + 13 - 5, 3, 11, WHITE)
    if toast_msg:
        toast(scr, toast_msg, M.lyr_y + M.lyr_h - 26 - 8)
    scr.clip = (0, 0, W, H)

    # footer
    if layout == "lyrics":
        scr.rect(0, H - 3, W, 3, mix(scr.bg_at(H - 2), WHITE, 0.12))
        scr.rect(0, H - 3, W * min(pos_ms, dur_ms) // dur_ms, 3, hi)
        return scr
    fy = M.foot_y
    a, b = fmt(pos_ms), ("~" if state == "plain" else "") + fmt(dur_ms)
    tc = mix(scr.bg_at(fy + 12), WHITE, 0.55)
    F_SMALL.draw(scr, a, 10, fy + 17, tc)
    F_SMALL.draw(scr, b, W - 10, fy + 17, tc, "right")
    x0, x1, cy = 10 + F_SMALL.width(a) + 10, W - 10 - F_SMALL.width(b) - 10, fy + 12
    scr.rrect(x0, cy - 2, x1 - x0, 4, 2, mix(scr.bg_at(cy), WHITE, 0.16))
    fx = x0 + (x1 - x0) * min(pos_ms, dur_ms) // dur_ms
    if fx - x0 >= 4:
        scr.rrect(x0, cy - 2, fx - x0, 4, 2, hi)
    if playing:
        scr.circle(fx, cy, 5, WHITE)
    else:
        scr.circle(fx, cy, 7, mix(scr.bg_at(fy), WHITE, 0.95))
        scr.rect(fx - 3, cy - 3, 2, 7, scr.bg_at(cy))
        scr.rect(fx + 1, cy - 3, 2, 7, scr.bg_at(cy))
    return scr


def idle_screen(accent=(236, 94, 110)):
    scr = Screen()
    scr.gradient(mix((24, 27, 38), accent, 0.16), (6, 7, 11))
    clk = "21:47"
    F_CLOCK.draw(scr, clk, W // 2, 124, WHITE, "center")
    F_TITLE.draw(scr, "Жексенбі, 27 қыркүйек", W // 2, 158, mix(scr.bg_at(150), WHITE, 0.7), "center")
    line = "Түнгі қала  ·  Demo Artist"
    c = mix(scr.bg_at(210), WHITE, 0.38)
    lw = F_SMALL.width(line)
    lx = (W - lw - 20) // 2
    note_icon(scr, lx + 6, 208, 14, c)
    F_SMALL.draw(scr, line, lx + 20, 213, c)
    return scr


def boot_screen():
    scr = Screen()
    scr.gradient((20, 22, 32), (4, 5, 8))
    scr.rrect(W // 2 - 34, 66, 68, 50, 10, (36, 39, 54))
    scr.rrect(W // 2 - 22, 80, 30, 6, 3, (170, 140, 255))
    scr.rrect(W // 2 - 22, 94, 44, 6, 3, (120, 124, 140))
    F_TITLE.draw(scr, "Lyrics Display", W // 2, 150, WHITE, "center")
    F_SMALL.draw(scr, "firmware 2", W // 2, 172, (120, 124, 140), "center")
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
    c1, c2, c3 = demo_cover(256, 0), demo_cover(256, 1), demo_cover(256, 2)
    shots = [
        ("playing", track_screen("Түнгі қала", "Demo Artist · Қазақ әні", SAMPLE, 15000, 201000, c1)),
        ("gradient", track_screen("A Very Long Song Title That Scrolls Sideways", "Another Artist", SAMPLE, 25400, 214000, c2,
                                  theme="gradient", playing=False)),
        ("lyrics-only", track_screen("Түнгі қала", "Demo Artist", SAMPLE, 20600, 201000, c3, layout="lyrics", size="large",
                                     toast_msg="Lyrics 0.5 s earlier")),
        ("black-left", track_screen("Жаңа ән", "Somebody", SAMPLE, 30500, 180000, c1, theme="black", align="left")),
        ("no-lyrics", track_screen("Жаңа ән", "Somebody", SAMPLE, 3000, 180000, c2, layout="lyrics", state="none")),
        ("clock", idle_screen()),
    ]
    os.makedirs(BUILD, exist_ok=True)
    scale_, gap = 2, 16
    sheet = Image.new("RGB", (3 * W * scale_ + 4 * gap, 2 * (H * scale_ + 30) + gap), (32, 32, 36))
    d = ImageDraw.Draw(sheet)
    for i, (name, scr) in enumerate(shots):
        img = scr.image_out(scale_)
        img.save(os.path.join(BUILD, f"preview_{name}.png"))
        x, y = gap + (i % 3) * (W * scale_ + gap), gap + (i // 3) * (H * scale_ + 30)
        sheet.paste(img, (x, y))
        d.text((x, y + H * scale_ + 6), name, fill=(200, 200, 200))
    boot_screen().image_out(scale_).save(os.path.join(BUILD, "preview_boot.png"))
    out = os.path.join(ROOT, "docs", "preview.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    sheet.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()

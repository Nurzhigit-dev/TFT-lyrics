"""
Cover art -> what the ESP32 needs:
  * the cover, ART_SIZE x ART_SIZE, RGB565
  * a blurred, darkened copy of it, BG_W x BG_H, that the ESP32 stretches into the screen background
  * an accent colour (progress bar, theme tint)
"""
import colorsys
import hashlib
import io
import struct
from dataclasses import dataclass

ART_SIZE = 96          # firmware v2 (v1 used 42)
BG_W, BG_H = 64, 48    # stretched 5x to 320x240 on the ESP32


@dataclass
class Art:
    md5: str
    mime: str          # of `data`
    data: bytes        # the original image (the control panel shows it)
    accent: str        # "RRGGBB"
    square: object     # PIL image, cropped to a square (for resizing to whatever the device wants)
    bg565: bytes       # BG_W x BG_H RGB565 little-endian


def rgb565(img):
    px = img.convert("RGB").tobytes()
    return b"".join(struct.pack("<H", ((px[i] & 0xF8) << 8) | ((px[i + 1] & 0xFC) << 3) | (px[i + 2] >> 3))
                    for i in range(0, len(px), 3))


def cover565(art, size):
    from PIL import Image
    return rgb565(art.square.resize((size, size), Image.LANCZOS))


def pick_accent(img):
    small = img.resize((48, 48))
    q = small.quantize(colors=8)
    pal = q.getpalette()
    best, best_score = None, -1.0
    for count, idx in q.getcolors():
        r, g, b = pal[idx * 3:idx * 3 + 3]
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if v < 0.15:
            continue
        sc = (s ** 1.3) * (0.3 + v) * (count ** 0.5)
        if sc > best_score:
            best, best_score = (h, s, v), sc
    if best is None or best[1] < 0.12:
        return "9AA3B5"  # black & white cover: soft grey-blue
    h, s, v = best
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, max(s, 0.45) * 1.1), max(v, 0.75))
    return "%02X%02X%02X" % (int(r * 255), int(g * 255), int(b * 255))


def make_background(square):
    """Blurred, colourful but dark enough for white text, a little darker at the top and bottom."""
    from PIL import Image, ImageEnhance, ImageFilter
    w, h = square.size
    ch = w * 3 // 4                                   # 4:3 slice from the middle of the cover
    y0 = (h - ch) // 2
    img = square.crop((0, y0, w, y0 + ch)).resize((BG_W * 2, BG_H * 2), Image.LANCZOS)
    img = img.filter(ImageFilter.GaussianBlur(7)).resize((BG_W, BG_H), Image.LANCZOS)
    img = ImageEnhance.Color(img).enhance(1.45)
    px = list(img.getdata())
    lum = sorted(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px)
    mean = sum(lum) / len(lum)
    peak = lum[int(len(lum) * 0.97)]
    k = min(54.0 / max(mean, 1.0), 120.0 / max(peak, 1.0), 1.6)
    out = []
    for i, (r, g, b) in enumerate(px):
        x, y = (i % BG_W) / (BG_W - 1) * 2 - 1, (i // BG_W) / (BG_H - 1) * 2 - 1   # -1..1
        vig = (1 - 0.30 * x * x) * (1 - 0.42 * max(0.0, -y) ** 2 - 0.55 * max(0.0, y) ** 2)
        f = k * vig
        out.append((min(255, int(r * f)), min(255, int(g * f)), min(255, int(b * f))))
    img.putdata(out)
    return img


def sniff_mime(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def process(data):
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    bb = img.convert("L").point(lambda v: 255 if v > 20 else 0).getbbox()  # trim black bars (video thumbnails)
    if bb and (bb[2] - bb[0]) * (bb[3] - bb[1]) > img.width * img.height * 0.3:
        img = img.crop(bb)
    side = min(img.size)
    x0, y0 = (img.width - side) // 2, (img.height - side) // 2
    square = img.crop((x0, y0, x0 + side, y0 + side))
    if side > 512:
        square = square.resize((512, 512), Image.LANCZOS)
    bg = make_background(square)
    return Art(hashlib.md5(data).hexdigest(), sniff_mime(data), data, pick_accent(square), square, rgb565(bg))


def demo_cover(seed):
    """A made-up cover for --test mode (PNG bytes): two colours picked from the title."""
    from PIL import Image, ImageDraw
    h = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:6], 16)
    c1 = colorsys.hsv_to_rgb((h % 360) / 360, 0.75, 0.95)
    c2 = colorsys.hsv_to_rgb(((h // 360) % 360) / 360, 0.85, 0.55)
    img = Image.new("RGB", (300, 300))
    d = ImageDraw.Draw(img)
    for y in range(300):
        t = y / 299
        d.line([(0, y), (300, y)], fill=tuple(int(255 * (c1[i] * (1 - t) + c2[i] * t)) for i in range(3)))
    d.ellipse((60, 50, 200, 190), fill=(255, 214, 120))
    d.polygon([(0, 300), (110, 150), (210, 300)], fill=tuple(int(40 + 80 * c) for c in c2))
    d.polygon([(120, 300), (230, 170), (300, 250), (300, 300)], fill=tuple(int(20 + 60 * c) for c in c2))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()

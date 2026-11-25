"""
Draw the rose of the dark style and write it as a C header for the firmware.

    python tools/make_rose.py

The flower is the classic parametric rose (MATLAB's old Valentine demo): one long sheet
wound around the stem whose turns are the petals - open on the outside, closed in the
middle. It is rendered with simple lighting 4x larger than needed, scaled down and
dithered to RGB565 on black, so on the screen it melts into the background.

Output:
    firmware/LyricsDisplay/src/rose.h   rose_px[]: SIZE x SIZE RGB565, and where the petals are
    pc/web/rose.png                     the same picture for the control panel's style chooser
"""
import os

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_H = os.path.join(ROOT, "firmware", "LyricsDisplay", "src", "rose.h")
OUT_PNG = os.path.join(ROOT, "pc", "web", "rose.png")

SIZE = 120             # pixels on the screen (square; black around the flower)
SS = 4                 # rendered this much bigger, then scaled down
ELEVATION = 62         # degrees: how far we look down onto the flower
AZIMUTH = 70           # degrees: turns the flower around its stem
LIGHT = (-0.45, 0.55, 0.7)   # towards the light: left, up, towards us
# petal colour from its base to its edge: outer petals, and the deep crimson of the bud
BASE, MID, EDGE = (110, 4, 40), (222, 22, 92), (255, 120, 165)
BUD_BASE, BUD_EDGE = (70, 0, 22), (180, 12, 62)
AMBIENT = 0.15         # light that reaches everything
SCALLOP = 0.5          # how deep the cuts between petals are (the bud's are softer)


def petals(nx, nt):
    """Points of the sheet, its normals, and where on a petal each point is."""
    x = np.linspace(0, 1, nx, dtype=np.float32)
    t = np.linspace(0, 1, nt, dtype=np.float32) * 20 * np.pi + 4 * np.pi
    x, t = np.meshgrid(x, t)
    p = (np.pi / 2) * np.exp(-t / (8 * np.pi))                     # opening: wide outside, closed inside
    inner = (t - t.min()) / (t.max() - t.min())                     # 0 outer petals .. 1 the bud
    cut = SCALLOP * (1 - 0.6 * inner)
    u = 1 - cut * (1 - np.mod(3.6 * t, 2 * np.pi) / np.pi) ** 4 + np.sin(15 * t) / 150   # petal outline
    y = 2 * (x ** 2 - x) ** 2 * np.sin(p)                           # curl
    r = u * (x * np.sin(p) + y * np.cos(p))
    h = u * (x * np.cos(p) - y * np.sin(p))
    pts = np.stack([r * np.cos(t), r * np.sin(t), h], -1)
    n = np.cross(np.gradient(pts, axis=1), np.gradient(pts, axis=0))
    n /= np.linalg.norm(n, axis=-1, keepdims=True) + 1e-9
    return pts.reshape(-1, 3), n.reshape(-1, 3), x.reshape(-1), inner.reshape(-1)


def render(size):
    pts, nrm, along, inner = petals(260, 15000)
    az, el = np.radians(AZIMUTH), np.radians(ELEVATION)
    rot = np.array([[np.cos(az), -np.sin(az), 0], [np.sin(az), np.cos(az), 0], [0, 0, 1]], np.float32)
    right = np.array([1, 0, 0], np.float32)
    up = np.array([0, np.sin(el), np.cos(el)], np.float32)
    fwd = np.array([0, np.cos(el), -np.sin(el)], np.float32)       # from the eye into the scene
    pts, nrm = pts @ rot.T, nrm @ rot.T
    sx, sy, depth = pts @ right, pts @ up, pts @ fwd
    n_cam = np.stack([nrm @ right, nrm @ up, -(nrm @ fwd)], -1)
    n_cam *= np.where(n_cam[:, 2:] < 0, -1, 1)                      # both sides of a petal catch light
    light = np.array(LIGHT, np.float32) / np.linalg.norm(LIGHT)
    diffuse = np.clip(n_cam @ light, 0, 1)
    rim = (1 - np.abs(n_cam[:, 2])) ** 3                            # petal edges seen side-on glow a bit

    k = np.clip(along, 0, 1)[:, None]
    outer = np.where(k < 0.6, np.array(BASE) + (np.array(MID) - BASE) * (k / 0.6),
                     np.array(MID) + (np.array(EDGE) - MID) * ((k - 0.6) / 0.4))
    bud = np.array(BUD_BASE) + (np.array(BUD_EDGE) - BUD_BASE) * k
    w = (inner ** 1.2)[:, None]
    shade = AMBIENT + (1 - AMBIENT) * diffuse + 0.25 * rim
    shade = shade * (1 - 0.35 * inner ** 2)                          # the middle sits in shadow
    col = (outer * (1 - w) + bud * w) * shade[:, None]

    # fit the flower into the picture with a small margin, then keep the nearest point per pixel
    x0, x1, y0, y1 = sx.min(), sx.max(), sy.min(), sy.max()
    scale = (size - 4 * SS) / max(x1 - x0, y1 - y0)
    px = ((sx - (x0 + x1) / 2) * scale + size / 2).astype(np.int32)
    py = (size / 2 - (sy - (y0 + y1) / 2) * scale).astype(np.int32)
    img = np.zeros((size * size, 3), np.float32)
    zbuf = np.full(size * size, np.inf, np.float32)
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):                  # 2x2 dots: no holes between samples
        qx, qy = px + dx, py + dy
        ok = (qx >= 0) & (qx < size) & (qy >= 0) & (qy < size)
        idx, d, c = qy[ok] * size + qx[ok], depth[ok], col[ok]
        order = np.lexsort((d, idx))
        idx, d, c = idx[order], d[order], c[order]
        first = np.r_[True, idx[1:] != idx[:-1]]
        idx, d, c = idx[first], d[first], c[first]
        nearer = d < zbuf[idx]
        zbuf[idx[nearer]] = d[nearer]
        img[idx[nearer]] = c[nearer]
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8).reshape(size, size, 3))


def to565(img):
    """RGB565 with a little ordered dithering, so the shading doesn't band."""
    a = np.asarray(img, np.float32)
    bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) / 16 - 0.5
    h, w, _ = a.shape
    d = np.tile(bayer, (h // 4 + 1, w // 4 + 1))[:h, :w]
    r = np.clip(np.round(a[..., 0] / 8 + d), 0, 31).astype(np.uint16)
    g = np.clip(np.round(a[..., 1] / 4 + d), 0, 63).astype(np.uint16)
    b = np.clip(np.round(a[..., 2] / 8 + d), 0, 31).astype(np.uint16)
    v = (r << 11) | (g << 5) | b
    v[(a.max(-1) < 3)] = 0                                          # keep the background truly black
    return v


def main():
    big = render(SIZE * SS)
    img = big.resize((SIZE, SIZE), Image.LANCZOS)
    img.save(OUT_PNG, optimize=True)
    px = to565(img)
    rows = np.nonzero(px.any(1))[0]
    cols = np.nonzero(px.any(0))[0]
    with open(OUT_H, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"// The rose of the dark style: {SIZE}x{SIZE} RGB565 on black.\n")
        f.write("// Generated by tools/make_rose.py - do not edit by hand.\n#pragma once\n\n")
        f.write(f"constexpr int ROSE_SIZE = {SIZE};\n")
        f.write(f"constexpr int ROSE_TOP = {rows[0]}, ROSE_BOTTOM = {rows[-1] + 1};   // rows with petals\n")
        f.write(f"constexpr int ROSE_LEFT = {cols[0]}, ROSE_RIGHT = {cols[-1] + 1};   // columns with petals\n\n")
        f.write("static const uint16_t rose_px[] = {\n")
        flat = px.reshape(-1)
        for i in range(0, len(flat), 16):
            f.write("  " + ",".join(f"0x{v:04X}" for v in flat[i:i + 16]) + ",\n")
        f.write("};\n")
    print(f"wrote {OUT_H} ({SIZE}x{SIZE}, petals in x {cols[0]}..{cols[-1]}, y {rows[0]}..{rows[-1]})")


if __name__ == "__main__":
    main()

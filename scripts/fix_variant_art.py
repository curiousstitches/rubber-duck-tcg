#!/usr/bin/env python3
"""
fix_variant_art.py -- rebuild broken duck variant art (Shiny / Evolved / Normal)

Why
---
Most ducks never got real alternate art:
  * 408 ducks have a SHINY card that is a basic-shape cartoon placeholder
    (a few even show unrelated pictures).
  * 128 ducks have an EVOLVED card that is a basic-shape cartoon duck
    (one of a handful of templates).
  * the same 408 ducks have a NORMAL card that is also a basic-shape cartoon.
Only the `<name>_hero.png` art and (for the 128 designed ducks) the SHINY and
GLOSSY cards are real artwork.

What this does
--------------
Builds every broken variant from the duck's real hero art with a full
finish pass, so every card shows proper artwork:
  * shiny   -- colour pop + holographic sheen + sparkle glints + edge glow
  * evolved -- tighter crop + rich gold/element grade + light rays + energy
               ring + flare + sparkles + edge glow
  * normal  -- clean colour-grade pass on the hero art

Every card is seeded from its name, so each one gets its own sparkle layout,
sheen angle and hue. Needs only Pillow and numpy.

Usage
-----
    python3 scripts/fix_variant_art.py                    # all broken variants
    python3 scripts/fix_variant_art.py --only shiny
    python3 scripts/fix_variant_art.py --only evolved --names viking,comet
    python3 scripts/fix_variant_art.py --out-dir /tmp/preview
"""

import argparse
import hashlib
import json
import math
import os
import random

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DUCKS_DIR = os.path.join(ROOT, "public", "cards", "ducks")
SIZE = 512


# ---------------------------------------------------------------- helpers ----

def hex_rgb(h):
    h = (h or "#ffffff").lstrip("#")
    if len(h) != 6:
        return (255, 255, 255)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_float(h):
    return np.array(hex_rgb(h), dtype=np.float32) / 255.0


def seeded(name, kind):
    h = hashlib.sha1(f"{name}:{kind}".encode("utf-8")).hexdigest()
    return random.Random(int(h[:8], 16))


def hsv_to_rgb_arr(h, s, v):
    i = np.floor(h * 6).astype(np.int32)
    f = h * 6 - i
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    i = i % 6
    r = np.choose(i, [v, q, p, p, t, v])
    g = np.choose(i, [t, v, v, q, p, p])
    b = np.choose(i, [p, p, t, v, v, q])
    return np.stack([r, g, b], -1)


def to_f(im):
    return np.array(im, dtype=np.float32) / 255.0


def to_img(arr):
    return Image.fromarray(np.uint8(np.clip(arr, 0.0, 1.0) * 255.0 + 0.5))


def screen_layer(arr, layer):
    """Screen-blend an additive light layer (0..1 float, HxWx3) onto arr."""
    return 1.0 - (1.0 - arr) * (1.0 - np.clip(layer, 0.0, 1.0))


def grade(im, color=1.0, contrast=1.0, bright=1.0):
    im = ImageEnhance.Color(im).enhance(color)
    im = ImageEnhance.Contrast(im).enhance(contrast)
    im = ImageEnhance.Brightness(im).enhance(bright)
    return im


def zoom(im, factor, dx=0.0, dy=0.0):
    w, h = im.size
    nw, nh = w / factor, h / factor
    cx, cy = w / 2 + dx * w, h / 2 + dy * h
    x0 = min(max(cx - nw / 2, 0), w - nw)
    y0 = min(max(cy - nh / 2, 0), h - nh)
    box = (int(round(x0)), int(round(y0)), int(round(x0 + nw)), int(round(y0 + nh)))
    return im.crop(box).resize((w, h), Image.LANCZOS)


def grid(w, h):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return yy, xx


# ------------------------------------------------------------ effect passes ---

def holo_wash(im, hue0, rng, strength=0.22, sat=0.55, val=1.0):
    w, h = im.size
    yy, xx = grid(w, h)
    ang = rng.uniform(-0.95, -0.35)
    t = xx * math.cos(ang) + yy * math.sin(ang)
    t = (t - t.min()) / max(1e-6, (t.max() - t.min()))
    hue = (hue0 + t * 0.9) % 1.0
    rgb = hsv_to_rgb_arr(hue, np.full_like(hue, sat), np.full_like(hue, val))
    wash = Image.fromarray(np.uint8(np.clip(rgb * 255.0, 0, 255)))
    try:
        soft = ImageChops.soft_light(im, wash)
    except Exception:
        soft = ImageChops.overlay(im, wash)
    return Image.blend(im, soft, strength)


def edge_glow(arr, rgb, strength, width=28):
    h, w = arr.shape[:2]
    yy, xx = grid(w, h)
    d = np.minimum(np.minimum(xx, w - 1 - xx), np.minimum(yy, h - 1 - yy))
    m = np.clip(1.0 - d / float(width), 0.0, 1.0) ** 2.0
    col = np.array(rgb, dtype=np.float32)
    return screen_layer(arr, (m * strength)[..., None] * col[None, None, :])


def sweep(im, rng, strength=0.14):
    w, h = im.size
    yy, xx = grid(w, h)
    ang = rng.uniform(-0.95, -0.45)
    t = xx * math.cos(ang) + yy * math.sin(ang)
    t = (t - t.min()) / max(1e-6, (t.max() - t.min()))
    center = rng.uniform(0.28, 0.72)
    width = rng.uniform(0.09, 0.17)
    band = np.exp(-((t - center) / width) ** 2) * strength
    arr = to_f(im)
    return to_img(screen_layer(arr, band[..., None] * np.ones((1, 1, 3), dtype=np.float32)))


def sparkles(im, glow_rgb, rng, n=14, big=False):
    w, h = im.size
    star = Image.new("L", (w, h), 0)
    dot = Image.new("L", (w, h), 0)
    ds, dd = ImageDraw.Draw(star), ImageDraw.Draw(dot)
    rmin, rmax = (11.0, 27.0) if big else (6.0, 18.0)
    for _ in range(n):
        cx = rng.uniform(0.06, 0.94) * w
        cy = rng.uniform(0.06, 0.94) * h
        r = rng.uniform(rmin, rmax)
        k = r * 0.16
        pts = [(cx, cy - r), (cx + k, cy - k), (cx + r, cy), (cx + k, cy + k),
               (cx, cy + r), (cx - k, cy + k), (cx - r, cy), (cx - k, cy - k)]
        ds.polygon(pts, fill=int(rng.uniform(170, 255)))
    for _ in range(n * 2):
        cx = rng.uniform(0.0, 1.0) * w
        cy = rng.uniform(0.0, 1.0) * h
        r = rng.uniform(1.0, 2.6)
        dd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=int(rng.uniform(120, 230)))
    core = np.array(ImageChops.lighter(star, dot), dtype=np.float32) / 255.0
    blur = star.filter(ImageFilter.GaussianBlur(max(5, int(rmax * 0.45))))
    halo = np.array(blur, dtype=np.float32) / 255.0 * 0.9
    col = np.array(glow_rgb, dtype=np.float32) / 255.0
    # keep the glow readable on dark and bright art alike
    col = 0.35 + 0.65 * col
    light = core[..., None] * 1.0 + halo[..., None] * col[None, None, :]
    arr = to_f(im)
    return to_img(screen_layer(arr, light))


def rays(im, rgb, rng, beams=14, strength=0.42, cx=0.5, cy=0.26,
         inner=0.04, outer=0.95):
    w, h = im.size
    yy, xx = grid(w, h)
    dx, dy = xx - w * cx, yy - h * cy
    ang = np.arctan2(dy, dx)
    r = np.hypot(dx, dy) / (w * 0.8)
    phase = rng.uniform(0.0, math.tau)
    sharp = rng.choice([2.5, 3.5, 5.0])
    beam = (0.5 + 0.5 * np.cos(ang * beams + phase)) ** sharp
    fall = np.clip(1.0 - r / outer, 0.0, 1.0) ** 1.6 * np.clip(r / inner, 0.0, 1.0)
    val = beam * fall * strength
    col = np.array(rgb, dtype=np.float32) / 255.0
    arr = to_f(im)
    return to_img(screen_layer(arr, val[..., None] * col[None, None, :]))


def top_flare(im, rgb, rng, strength=0.55):
    w, h = im.size
    cx = rng.uniform(0.42, 0.58) * w
    cy = rng.uniform(0.08, 0.16) * h
    yy, xx = grid(w, h)
    r = np.hypot(xx - cx, yy - cy)
    glow = np.exp(-(r / (w * 0.11)) ** 2) * strength
    # 4-point flare near the top edge
    rl = w * 0.11
    k = rl * 0.11
    star = Image.new("L", (w, h), 0)
    ImageDraw.Draw(star).polygon(
        [(cx, cy - rl), (cx + k, cy - k), (cx + rl, cy), (cx + k, cy + k),
         (cx, cy + rl), (cx - k, cy + k), (cx - rl, cy), (cx - k, cy - k)], fill=255)
    core = np.array(star.filter(ImageFilter.GaussianBlur(1.2)), dtype=np.float32) / 255.0
    halo = np.array(star.filter(ImageFilter.GaussianBlur(int(w * 0.035))), dtype=np.float32) / 255.0
    col = np.array(rgb, dtype=np.float32) / 255.0
    col = 0.4 + 0.6 * col
    light = (glow * 0.55)[..., None] * col[None, None, :] + core[..., None] * 0.9 \
        + halo[..., None] * col[None, None, :] * 0.8
    arr = to_f(im)
    return to_img(screen_layer(arr, light))


def energy_ring(im, rgb, rng, strength=0.32):
    w, h = im.size
    cx = rng.uniform(0.44, 0.56) * w
    cy = rng.uniform(0.50, 0.62) * h
    yy, xx = grid(w, h)
    dx, dy = xx - cx, yy - cy
    r = np.hypot(dx, dy) / (w * 0.5)
    ang = np.arctan2(dy, dx)
    r0 = rng.uniform(0.62, 0.74)
    band = np.exp(-((r - r0) / 0.045) ** 2)
    arcs = 0.55 + 0.45 * np.cos(ang * rng.choice([8, 10, 12]) + rng.uniform(0, math.tau))
    val = band * arcs * strength
    col = np.array(rgb, dtype=np.float32) / 255.0
    arr = to_f(im)
    return to_img(screen_layer(arr, val[..., None] * col[None, None, :]))


# ------------------------------------------------------------- variant art ---

def make_shiny(hero, d):
    rng = seeded(d["name"], "shiny")
    glow = hex_rgb(d.get("glow"))
    base_hue = rng.random()
    im = zoom(hero, 1.04)
    im = grade(im, 1.26, 1.09, 1.04)
    im = holo_wash(im, base_hue, rng, strength=0.18, sat=0.50, val=1.0)
    im = sweep(im, rng, strength=0.11)
    arr = to_f(im)
    arr = edge_glow(arr, rgb_float(d.get("glow")), 0.30, width=26)
    im = to_img(arr)
    im = sparkles(im, glow, rng, n=12)
    return im


def make_evolved(hero, d):
    rng = seeded(d["name"], "evolved")
    glow = hex_rgb(d.get("glow"))
    gold = (255, 214, 110)
    im = zoom(hero, 1.10, dx=rng.uniform(-0.012, 0.012), dy=rng.uniform(-0.015, 0.0))
    im = grade(im, 1.34, 1.16, 1.05)
    im = holo_wash(im, (0.09 + rng.uniform(-0.04, 0.04)) % 1.0, rng,
                   strength=0.16, sat=0.42, val=1.0)
    im = rays(im, gold, rng, beams=rng.choice([12, 14, 16]), strength=0.34)
    im = energy_ring(im, glow, rng, strength=0.30)
    arr = to_f(im)
    arr = edge_glow(arr, rgb_float(d.get("glow")), 0.50, width=34)
    im = to_img(arr)
    im = sparkles(im, gold, rng, n=18, big=True)
    im = top_flare(im, gold, rng, strength=0.55)
    return im


def make_normal(hero, d):
    rng = seeded(d["name"], "normal")
    im = grade(hero, 1.16, 1.06, 1.02)
    im = holo_wash(im, rng.random(), rng, strength=0.08, sat=0.40, val=1.0)
    return im


MAKERS = {"shiny": make_shiny, "evolved": make_evolved, "normal": make_normal}


# ------------------------------------------------------------------- main ----

def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def targets(manifest, variants, only):
    names = [d["name"] for d in manifest.get("ducks", []) if d.get("hero")]
    vmap = variants.get("ducks", {})
    shiny_only = [n for n in names if vmap.get(n) == ["shiny"]]
    designed = [n for n in names if "evolved" in (vmap.get(n) or [])]
    out = {}
    if only in (None, "shiny"):
        out["shiny"] = shiny_only
    if only in (None, "evolved"):
        out["evolved"] = designed
    if only in (None, "normal"):
        out["normal"] = shiny_only
    return out


def main():
    ap = argparse.ArgumentParser(description="Rebuild broken duck variant art.")
    ap.add_argument("--data-dir", default=DUCKS_DIR,
                    help="folder with manifest.json and variants.json")
    ap.add_argument("--hero-dir", default=DUCKS_DIR,
                    help="folder with <name>_hero.png art")
    ap.add_argument("--out-dir", default=DUCKS_DIR,
                    help="folder to write <name>_<variant>.png files into")
    ap.add_argument("--only", choices=list(MAKERS))
    ap.add_argument("--names", help="comma-separated duck names (default: all broken)")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    manifest = load_json(os.path.join(args.data_dir, "manifest.json"))
    variants = load_json(os.path.join(args.data_dir, "variants.json"))
    by_name = {d["name"]: d for d in manifest.get("ducks", []) if d.get("hero")}
    plan = targets(manifest, variants, args.only)

    if args.names:
        wanted = [n.strip() for n in args.names.split(",") if n.strip()]
        plan = {k: [n for n in v if n in wanted] for k, v in plan.items()}

    os.makedirs(args.out_dir, exist_ok=True)
    done = failed = 0
    for kind, names in plan.items():
        if args.limit:
            names = names[:args.limit]
        for i, name in enumerate(names, 1):
            d = by_name.get(name)
            if not d:
                continue
            hero_path = os.path.join(args.hero_dir, d["hero"])
            if not os.path.isfile(hero_path):
                print(f"  [{kind}] {name}: missing {d['hero']}")
                failed += 1
                continue
            out_path = os.path.join(args.out_dir, f"{name}_{kind}.png")
            try:
                with Image.open(hero_path) as him:
                    hero = him.convert("RGB").resize((SIZE, SIZE), Image.LANCZOS)
                im = MAKERS[kind](hero, d)
                # art files in this repo are JPEG data with a .png name
                # (same as every <name>_hero.png), which keeps each card ~10x
                # smaller than a real PNG export.
                im.save(out_path, "JPEG", quality=90, optimize=True)
                done += 1
                if i % 25 == 0 or i == len(names):
                    print(f"  [{kind}] {i}/{len(names)}")
            except Exception as e:
                print(f"  [{kind}] {name}: FAILED {e}")
                failed += 1
    print(f"Done. {done} written, {failed} failed -> {args.out_dir}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
fix_extra_art.py -- hi-def art for jeep and energy cards

The 536 ducks use painted AI artwork (free Pollinations image service, Flux).
This script paints matching artwork for the extra cards:
  - one jeep image per duck        (536 images) -> public/cards/extras/jeeps/<duck>_jeep.jpg
  - one energy image per duck type (40 images)  -> public/cards/extras/energy/<theme>_energy.jpg
It also writes public/cards/extras/manifest.json, which the game reads to
show the painted art instead of the fallback vector drawing.

The service adds a small logo in the bottom-right corner. The script crops
the bottom strip off and keeps a 768x768 square, the same size as duck art.

Usage:
    python scripts/fix_extra_art.py                 # all 576 images
    python scripts/fix_extra_art.py --only jeep     # jeeps only
    python scripts/fix_extra_art.py --only energy   # energy only
    python scripts/fix_extra_art.py --limit 3       # test run
    python scripts/fix_extra_art.py --name alpha    # one duck jeep
    python scripts/fix_extra_art.py --force         # redo images already done
Safe to stop and restart: progress is saved after every image.
"""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

MANIFEST_LOCAL = "public/cards/ducks/manifest.json"
MANIFEST_GIT = "HEAD:public/cards/ducks/manifest.json"
OUT = "public/cards/extras"
MANIFEST_OUT = OUT + "/manifest.json"
PROGRESS_FILE = "scripts/.extra_art_progress.json"
POLLI = "https://image.pollinations.ai/prompt/"
POLLI_KEY = "https://gen.pollinations.ai/image/"
API_KEY = os.environ.get("POLLINATIONS_API_KEY", "").strip()

STYLE = (
    "epic high-fantasy digital painting, semi-realistic painted rendering, "
    "dramatic cinematic lighting, rich saturated colors, intricate detail, "
    "glowing magical energy, dynamic action, trading card game splash art, "
    "no text, no letters, no logo, no border"
)

THEME_MOTIF = {
    "gale": "racing wind, spinning tornadoes, feathers and bright lightning",
    "void": "dark purple void, floating black shards and eerie violet glow",
    "aurora": "shimmering northern lights, ribbons of green and pink light",
    "blood": "crimson mist, red lightning and a dark battleground",
    "frostfire": "blue ice flames and orange fire swirling together",
    "bone": "ancient bone armour, white mist and cracked graveyard stone",
    "swarm": "hundreds of tiny golden insects and sparks",
    "cosmic": "a spiral galaxy, stars and glowing nebula clouds",
    "crystal": "glowing crystal shards, sharp facets and prisms",
    "tidal": "crashing ocean waves and flying sea spray",
    "tech": "glowing circuit boards, gears and holographic screens",
    "dream": "soft pastel clouds, floating stars and sweet dreams",
    "chrono": "spinning clock gears, golden time rings and an hourglass",
    "lunar": "a silver moon, pale moonlight and night clouds",
    "iron": "riveted steel plates, heavy chains and flying sparks",
    "quantum": "glowing blue energy particles and split light beams",
    "ember": "hot coals, orange sparks and rising flame",
    "frost": "jagged ice spikes, snow and frozen mist",
    "plasma": "bolts of bright pink and violet plasma",
    "shadow": "dark smoke, black tendrils and violet shadows",
    "radiant": "golden sunbeams, holy light and floating feathers",
    "gravity": "swirling dark rings and heavy floating rocks",
    "abyss": "a deep dark ocean trench with glowing teal depths",
    "prism": "rainbow light beams and split colour",
    "nectar": "golden honey drips, flowers and glowing pollen",
    "mirror": "broken mirror shards and silver reflections",
    "venom": "toxic green mist, dripping venom and serpents",
    "magma": "molten lava, cracked rock and flying sparks",
    "static": "crackling blue lightning and electric sparks",
    "spirit": "blue ghostly wisps and glowing souls",
    "storm": "dark thunderclouds, rain and lightning",
    "thorn": "twisted thorny vines and red roses",
    "sand": "swirling desert sand and a golden dust storm",
    "rune": "glowing carved runes and ancient stone circles",
    "glass": "broken glass shards and sharp light reflections",
    "solar": "a blazing sun and golden flares",
    "sonic": "sound waves, rings of vibration and speaker stones",
    "ash": "grey ash clouds, embers and a burnt wasteland",
    "verdant": "lush glowing vines, leaves and blooming flowers",
    "obsidian": "black volcanic glass and sharp dark walls",
}


def find_repo_root():
    d = os.getcwd()
    for _ in range(6):
        if os.path.isfile(".gitignore") or os.path.isdir(".git"):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def load_manifest():
    if os.path.isfile(MANIFEST_LOCAL):
        with open(MANIFEST_LOCAL, "r", encoding="utf-8") as f:
            return json.load(f)
    raw = subprocess.run(
        ["git", "show", MANIFEST_GIT], check=True, capture_output=True
    ).stdout
    return json.loads(raw.decode("utf-8"))


def load_progress():
    if os.path.isfile(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE) as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def save_progress(done):
    with open(PROGRESS_FILE, "w") as f:
        json.dump(sorted(done), f)


def seed_for(key):
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return int(h[:8], 16) % 900000 + 1


def jeep_prompt(duck):
    el = duck.get("elementLabel") or duck.get("theme", "").upper()
    theme = str(duck.get("theme", "")).lower()
    motif = THEME_MOTIF.get(theme, "swirling elemental energy")
    return (
        f"a heroic armoured off-road jeep warrior vehicle for the {el} element, "
        f"a fearless yellow rubber duck driver at the wheel, "
        f"heavy battle-worn armour plates, oversized knobby tyres, {motif}, "
        f"surrounded by visible {el.lower()} energy, {STYLE}"
    )


def energy_prompt(theme, label):
    motif = THEME_MOTIF.get(theme, "swirling elemental energy")
    return (
        f"a single floating glowing crystal orb of pure {label} energy, {motif}, "
        f"swirling {label.lower()} power and bright sparks, dark dramatic background, {STYLE}"
    )


def pollinations_url(prompt, seed):
    params = f"?width=768&height=832&seed={seed}&nologo=true&model=flux&enhance=true"
    if API_KEY:
        return POLLI_KEY + urllib.parse.quote(prompt) + params
    # Free route without a key: the service serves its own model.
    return POLLI + urllib.parse.quote(prompt) + params.replace("&model=flux", "")


def fetch_image(url, retries=8):
    headers = {"User-Agent": "Mozilla/5.0"}
    if API_KEY:
        headers["Authorization"] = "Bearer " + API_KEY
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = r.read()
            if len(data) < 5000:
                raise ValueError(f"response too small ({len(data)} bytes)")
            im = Image.open(io.BytesIO(data)).convert("RGB")
            # crop the bottom strip that holds the service logo
            w, h = im.size
            cut = max(48, int(h * 0.075))
            im = im.crop((0, 0, w, h - cut)).resize((768, 768), Image.LANCZOS)
            return im
        except Exception as e:
            wait = 8 * attempt
            body = ""
            if hasattr(e, "headers") and e.headers:
                ra = e.headers.get("Retry-After")
                if ra and ra.isdigit():
                    wait = int(ra) + 3
            if hasattr(e, "read"):
                try:
                    body = e.read().decode("utf-8", "replace")[:200]
                except Exception:
                    pass
            print(f"    attempt {attempt}/{retries} failed: {e} {body} (wait {wait}s)", flush=True)
            time.sleep(wait)
    return None


def save_image(im, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".tmp"
    im.save(tmp, "JPEG", quality=88, optimize=True)
    os.replace(tmp, dest)


def write_manifest():
    jeeps, energy = {}, {}
    jdir = os.path.join(OUT, "jeeps")
    edir = os.path.join(OUT, "energy")
    if os.path.isdir(jdir):
        for f in sorted(os.listdir(jdir)):
            if f.endswith("_jeep.jpg"):
                jeeps[f[:-len("_jeep.jpg")]] = "jeeps/" + f
    if os.path.isdir(edir):
        for f in sorted(os.listdir(edir)):
            if f.endswith("_energy.jpg"):
                energy[f[:-len("_energy.jpg")]] = "energy/" + f
    os.makedirs(OUT, exist_ok=True)
    with open(MANIFEST_OUT, "w", encoding="utf-8") as f:
        json.dump({"jeeps": jeeps, "energy": energy}, f, indent=0, sort_keys=True)
    return len(jeeps), len(energy)


def main():
    ap = argparse.ArgumentParser(description="Paint hi-def jeep and energy card art.")
    ap.add_argument("--only", choices=["jeep", "energy"])
    ap.add_argument("--name", help="one duck name (jeep) or theme (energy)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=1 if not API_KEY else 4)
    ap.add_argument("--sleep", type=float, default=2.0 if API_KEY else 47.0)
    args = ap.parse_args()

    root = find_repo_root()
    if not root:
        print("Run this from inside the rubber-duck-tcg repo.")
        sys.exit(1)
    os.chdir(root)

    manifest = load_manifest()
    ducks = manifest.get("ducks", [])

    jobs = []
    if args.only in (None, "jeep"):
        for d in ducks:
            if args.name and d["name"] != args.name:
                continue
            jobs.append(("jeep", d["name"], d, f"jeeps/{d['name']}_jeep.jpg",
                         jeep_prompt(d), f"jeep:{d['name']}"))
    if args.only in (None, "energy"):
        seen = set()
        for d in ducks:
            theme = str(d.get("theme", "")).lower()
            if not theme or theme in seen:
                continue
            seen.add(theme)
            label = str(d.get("elementLabel") or theme).upper()
            if args.name and theme != args.name.lower():
                continue
            jobs.append(("energy", theme, d, f"energy/{theme}_energy.jpg",
                         energy_prompt(theme, label), f"energy:{theme}"))

    if args.limit:
        jobs = jobs[: args.limit]

    if args.dry_run:
        for kind, key, d, rel, prompt, pkey in jobs[:10]:
            print(f"[{kind}] {rel}\n   {prompt}")
        print(f"Planned: {len(jobs)} image(s)")
        return

    progress = load_progress()
    pending = []
    for job in jobs:
        kind, key, d, rel, prompt, pkey = job
        dest = os.path.join(OUT, rel)
        if pkey in progress and os.path.isfile(dest) and not args.force:
            continue
        pending.append(job)

    print(f"Planned: {len(jobs)} image(s); to paint: {len(pending)}", flush=True)

    def work(job):
        kind, key, d, rel, prompt, pkey = job
        dest = os.path.join(OUT, rel)
        seed = seed_for(pkey)
        im = fetch_image(pollinations_url(prompt, seed))
        if im is None:
            print(f"FAILED {rel}", flush=True)
            return job, False
        save_image(im, dest)
        progress.add(pkey)
        save_progress(progress)
        write_manifest()
        print(f"saved {rel} ({os.path.getsize(dest)} bytes)", flush=True)
        time.sleep(args.sleep)
        return job, True

    done = failed = 0
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            for job, ok in pool.map(work, pending):
                if ok:
                    done += 1
                    if done % 10 == 0:
                        j, e = write_manifest()
                        print(f"progress: {done}/{len(pending)} saved; manifest {j} jeeps, {e} energy", flush=True)
                else:
                    failed += 1
    except KeyboardInterrupt:
        print("Stopped. Progress is saved; run again to continue.", flush=True)
    finally:
        j, e = write_manifest()
        print(f"\nDone. {done} saved, {failed} failed. Manifest: {j} jeeps, {e} energy.", flush=True)


if __name__ == "__main__":
    main()

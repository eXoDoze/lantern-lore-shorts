"""Finds stock clips and looks at real frames of every clip before it may be used.

A tag "leopard" is not enough: the model sees three frames of each clip and says which animal it
is, what it does, how good the picture is and where the animal stands (for the vertical crop)."""

import os
import re
import subprocess
from pathlib import Path

import requests

from . import animal_config as cfg
from .gemini_client import ask_json

PIXABAY = "https://pixabay.com/api/videos/"
PEXELS = "https://api.pexels.com/v1/videos/search"
BAD_TAGS = ("ai generated", "ai-generated", "animation", "3d", "render", "cartoon", "green screen", "chroma")


def _pixabay(query):
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    try:
        r = requests.get(PIXABAY, params={"key": key, "q": query[:100], "per_page": 40, "safesearch": "true",
                                          "video_type": "film"}, timeout=30)
        r.raise_for_status()
        hits = r.json().get("hits", [])
    except (requests.RequestException, ValueError) as exc:
        print(f"[footage] Pixabay: {exc.__class__.__name__}")
        return []
    out = []
    for h in hits:
        tags = str(h.get("tags", "")).lower()
        files = [f for f in (h.get("videos") or {}).values() if isinstance(f, dict) and f.get("url") and f.get("width")]
        if not files or any(b in tags for b in BAD_TAGS) or h.get("duration", 0) < 4:
            continue
        out.append({"uid": f"pixabay:{h['id']}", "tags": tags, "duration": h["duration"], "author": h.get("user", "Pixabay"),
                    "source": "Pixabay", "files": [(f["width"], f["height"], f["url"]) for f in files]})
    return out


def _pexels(query):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return []
    try:
        r = requests.get(PEXELS, headers={"Authorization": key}, params={"query": query, "per_page": 30}, timeout=30)
        r.raise_for_status()
        videos = r.json().get("videos", [])
    except (requests.RequestException, ValueError) as exc:
        print(f"[footage] Pexels: {exc.__class__.__name__}")
        return []
    return [{"uid": f"pexels:{v['id']}", "tags": v.get("url", "").split("/video/")[-1].replace("-", " "),
             "duration": v.get("duration", 0), "author": (v.get("user") or {}).get("name", "Pexels"), "source": "Pexels",
             "files": [(f["width"], f["height"], f["link"]) for f in v.get("video_files", []) if f.get("width") and f.get("link")]}
            for v in videos if v.get("duration", 0) >= 4]


def _best_file(files):
    """Smallest file whose vertical 9:16 crop is still about 1080 px wide."""
    def crop_width(f):
        return min(f[0], f[1] * 9 / 16)
    good = [f for f in files if crop_width(f) >= 1000]
    return min(good, key=lambda f: f[0] * f[1]) if good else max(files, key=crop_width)


def _download(url, path):
    with requests.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(path, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)


SHARES = (0.06, 0.23, 0.41, 0.59, 0.77, 0.94)      # moments of a clip that are looked at


def _frames(path, duration):
    """[(jpeg bytes, brightness)] for every moment."""
    out = []
    for share in SHARES:
        jpg = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{duration * share:.2f}", "-i", str(path), "-frames:v", "1",
                              "-vf", "scale=-2:360", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "5", "-"], check=True, capture_output=True).stdout
        grey = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vf", "scale=32:32,format=gray", "-f", "rawvideo", "-"],
                              input=jpg, check=True, capture_output=True).stdout
        out.append((jpg, sum(grey) / max(len(grey), 1)))
    return out


def _judge(animal, batch):
    """Which animal is it, how good is the clip, and where are head and body in each moment?"""
    media = []
    for i, (c, frames) in enumerate(batch):
        for k, (jpg, _) in enumerate(frames):
            media += [("text", f"Clip {i}, moment {k}:"), ("image/jpeg", jpg)]
    data = ask_json(
        f"""You are a zoologist and the picture editor of a high-quality wildlife channel. The animal we need: {animal}.
You see six moments (0 to 5) of each of {len(batch)} stock videos (clip 0 to {len(batch) - 1}). Trust only what you see.
For every clip:
- "seen": the most precise name of the animal you really see (e.g. "carpenter bee", "garden eel", "none").
- "is_animal": true only if "seen" is the animal we need. If a species is named, another species of the family is false.
- "action": 4 to 12 words, what it visibly does and the shot size. Mention young animals.
- "quality": 1-10. 9-10 = sharp, close, in motion, beautiful. 6 = decent. 4 = soft, tiny, boring.
- "spoiled": true if there are bars, fences, cages, people, hands, text, logos, a dead or injured animal, prey being
  eaten, or if it is a drawing, computer graphics or AI-made. An aquarium or enclosure that looks natural is fine.
- "moments": six entries, one per moment, each {{"animal": box, "head": box}} for the main animal, box =
  [ymin, xmin, ymax, xmax] from 0 to 1000 of that picture. head = head/face (for jellyfish and similar: the bell).
  Use null if the head is not visible, blurred, or cut off by the picture edge.
Return JSON: {{"clips": [{{"clip": 0, "seen": "...", "is_animal": true, "action": "...", "quality": 7, "spoiled": false,
"moments": [{{"animal": [0,0,1000,1000], "head": [100,400,300,600]}}, null, null, null, null, null]}}]}}""",
        temperature=0.1, media=media, list_key="clips")
    return {int(c["clip"]): c for c in data.get("clips", []) if isinstance(c, dict) and str(c.get("clip", "")).isdigit()}


def _box(value):
    if isinstance(value, list) and len(value) == 4 and all(isinstance(v, (int, float)) for v in value):
        y0, x0, y1, x1 = (min(max(v / 1000, 0), 1) for v in value)
        if x1 > x0 and y1 > y0:
            return x0, x1
    return None


def framing(width, height, moments, aspect):
    """Centre x (0-1) of a crop with this aspect for every moment, None where the head does not fit."""
    crop = min(1.0, height * aspect / width)
    centres = []
    for m in moments:
        head, body = _box((m or {}).get("head")), _box((m or {}).get("animal"))
        if not head or head[1] - head[0] > crop * 0.98:
            centres.append(None)
            continue
        body = body or head
        margin = min(crop * 0.10, (crop - (head[1] - head[0])) / 2)
        low, high = head[1] + margin - crop / 2, head[0] - margin + crop / 2      # keeps the whole head inside
        centre = min(max((body[0] + body[1]) / 2, low), high)
        centre = min(max(centre, crop / 2), 1 - crop / 2)
        shown = max(0.0, min(body[1], centre + crop / 2) - max(body[0], centre - crop / 2)) / (body[1] - body[0])
        whole_head = centre - crop / 2 <= head[0] + 0.01 and centre + crop / 2 >= head[1] - 0.01
        centres.append(round(centre, 4) if whole_head and (shown >= 0.45 or head[1] - head[0] > crop * 0.35) else None)
    return centres


def good_span(centres, duration, max_jump=1.0):
    """Longest part of the clip (start, end in seconds) in which every looked-at moment is well framed."""
    best, run = (0.0, 0.0), []
    edges = [0.0] + [(a + b) / 2 for a, b in zip(SHARES, SHARES[1:])] + [1.0]
    for k, c in enumerate(list(centres) + [None]):
        jump = c is not None and run and abs(c - centres[run[-1]]) > max_jump     # another animal of the group
        if c is not None and not jump:
            run.append(k)
            continue
        if run:
            span = edges[run[0]] * duration, edges[run[-1] + 1] * duration
            if span[1] - span[0] > best[1] - best[0]:
                best = span
        run = [k] if jump else []
    return best


def _main_words(animal):
    skip = {"common", "european", "american", "african", "asian", "red", "blue", "green", "giant", "great", "the", "sea", "wild"}
    ws = [w for w in re.findall(r"[a-z]+", animal.lower())]
    return [w.rstrip("s") for w in ws if w not in skip] or ws


def candidate_pool(animal, queries, used_ids=()):
    """Clips whose tags really contain the animal's name (saves asking the model about flowers)."""
    pool, seen = [], set(used_ids)
    need = _main_words(animal)[-1]
    for q in [animal, *queries]:
        for c in _pexels(q) + _pixabay(q):
            if c["uid"] not in seen and need in c["tags"].replace(" ", "") + " " + c["tags"]:
                seen.add(c["uid"])
                pool.append(c)
    words = set(_main_words(animal))
    pool.sort(key=lambda c: -sum(w in c["tags"] for w in words))
    return pool


def find_verified_clips(animal, pool, work_dir, limit=30):
    """Clips that really show the animal with its head in the vertical picture, best first."""
    work_dir, good = Path(work_dir), []
    pool = pool[:limit]
    print(f"[footage] {animal}: {len(pool)} candidates")
    for start in range(0, len(pool), 5):
        batch = []
        for c in pool[start:start + 5]:
            try:
                small = work_dir / f"{c['uid'].replace(':', '_')}_small.mp4"
                _download(min(c["files"], key=lambda f: abs(f[1] - 400))[2], small)
                frames = _frames(small, c["duration"])
                light = sum(f[1] for f in frames) / len(frames)
                if light < cfg.MIN_CLIP_BRIGHTNESS:
                    print(f"[footage]  x {c['uid']} too dark ({light:.0f})")
                    continue
                batch.append(({**c, "light": light}, frames))
            except (requests.RequestException, subprocess.CalledProcessError) as exc:
                print(f"[footage]  x {c['uid']} skipped ({exc.__class__.__name__})")
        if not batch:
            continue
        verdicts = _judge(animal, batch)
        for i, (c, _) in enumerate(batch):
            v = verdicts.get(i) or {}
            try:
                quality = float(v.get("quality") or 0)
            except (TypeError, ValueError):
                quality = 0
            moments = v.get("moments") if isinstance(v.get("moments"), list) else []
            moments = [m if isinstance(m, dict) else None for m in (moments + [None] * 6)[:6]]
            width, height = c["files"][0][:2]
            layout, centres, span = None, [], (0, 0)
            for name, aspect in (("full", 9 / 16), ("framed", 4 / 5)):
                centres = framing(width, height, moments, aspect)
                span = good_span(centres, c["duration"], 0.55 * min(1.0, height * aspect / width))
                if span[1] - span[0] >= cfg.MIN_GOOD_SECONDS:
                    layout = name
                    break
            ok = v.get("is_animal") is True and v.get("spoiled") is not True and quality >= cfg.MIN_CLIP_QUALITY and layout
            print(f"[footage]  {'+' if ok else '-'} {c['uid']} q={quality:.0f} {layout} {span[0]:.0f}-{span[1]:.0f}s "
                  f"[{v.get('seen')}{', spoiled' if v.get('spoiled') else ''}] {v.get('action')}")
            if ok:
                good.append({**c, "action": str(v.get("action", "")), "quality": quality - (0.5 if layout == "framed" else 0),
                             "layout": layout, "centres": centres, "span": span})
        if len(good) >= 14:
            break
    good.sort(key=lambda c: -c["quality"])
    return good


def download_full(clip, work_dir):
    path = Path(work_dir) / f"{clip['uid'].replace(':', '_')}_full.mp4"
    if not path.exists():
        _download(_best_file(clip["files"])[2], path)
    return path

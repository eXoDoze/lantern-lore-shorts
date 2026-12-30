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


def _contact_strip(path, duration, out):
    """Three frames (15 %, 50 %, 85 % of the clip) side by side."""
    inputs = []
    for share in (0.15, 0.5, 0.85):
        inputs += ["-ss", f"{duration * share:.2f}", "-i", str(path)]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex",
                    "[0:v]scale=-2:300[a];[1:v]scale=-2:300[b];[2:v]scale=-2:300[c];[a][b][c]hstack=3",
                    "-frames:v", "1", "-q:v", "4", str(out)], check=True)
    return Path(out).read_bytes()


def _judge(animal, strips):
    listing = "\n".join(f"Picture {i}: stock tags: {c['tags'][:120]}" for i, (c, _) in enumerate(strips))
    data = ask_json(
        f"""You are a zoologist and the picture editor of a high-quality wildlife channel. The animal we need: {animal}.
Each picture shows three frames (left, middle, right) of ONE stock video, at 15, 50 and 85 percent of its length.
{listing}

Judge every picture. Be strict: the tags are often wrong, trust only what you see.
- "seen": the most precise name of the animal you really see (e.g. "carpenter bee", "garden eel", "none").
- "is_animal": compare "seen" with the animal we need. true only if you clearly see exactly this animal (this species, or a species of this group if the
  name is a group). A similar species is false.
- "action": 4 to 12 words, what the animal visibly does and the shot size (close-up, wide ...). Mention young animals.
- "quality": 1-10 for a vertical short. 9-10 = sharp, close, moving, beautiful. 5 = small, static or soft.
  At most 4 if there is a cage, fence, glass reflection, zoo building, people, hands, text, logo, watermark, injured or
  dead animal, if the head is hidden or cut off by the frame, or if it is a drawing, computer graphics or AI-made.
- "x": horizontal centre of the animal's head/main part in each of the three frames, 0 = left edge, 1 = right edge
  of that single frame.
Return JSON: {{"clips": [{{"picture": 0, "seen": "...", "is_animal": true, "action": "...", "quality": 7, "x": [0.5, 0.5, 0.5]}}]}}""",
        temperature=0.1, media=[("image/jpeg", s) for _, s in strips], list_key="clips")
    return {int(c["picture"]): c for c in data.get("clips", []) if isinstance(c, dict) and str(c.get("picture", "")).isdigit()}


def _crop_strip(path, clip, out):
    """The three frames exactly as the viewer will see them: cut to 9:16 around the animal."""
    inputs, graph = [], ""
    for i, (share, x) in enumerate(zip((0.15, 0.5, 0.85), clip["x"])):
        inputs += ["-ss", f"{clip['duration'] * share:.2f}", "-i", str(path)]
        graph += (f"[{i}:v]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)':x='max(0,min(iw-ow,{x:.3f}*iw-ow/2))':y='(ih-oh)/2',"
                  f"scale=270:480[c{i}];")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph + "[c0][c1][c2]hstack=3",
                    "-frames:v", "1", "-q:v", "4", str(out)], check=True)
    grey = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(out), "-vf", "scale=48:32,format=gray", "-f", "rawvideo", "-"],
                          check=True, capture_output=True).stdout
    return Path(out).read_bytes(), sum(grey) / max(len(grey), 1)


def _check_crops(animal, clips, work_dir):
    """Second look at the cropped pictures: animal cut off, too dark or badly framed -> out."""
    strips = []
    for c in clips:
        name = c["uid"].replace(":", "_")
        data, light = _crop_strip(work_dir / f"{name}_small.mp4", c, work_dir / f"{name}_crop.jpg")
        if light < cfg.MIN_CLIP_BRIGHTNESS:
            print(f"[footage]  x {c['uid']} too dark ({light:.0f})")
            continue
        strips.append((c, data))
    kept = []
    for start in range(0, len(strips), 8):
        part = strips[start:start + 8]
        data = ask_json(f"""These are clips for a full-screen vertical phone video about: {animal}. Each picture shows three moments
of one clip (left, middle, right third), already cropped as the viewer will see them. Be picky.
For every picture:
- "head_visible": true if head or face (or the whole animal, for jellyfish and similar) is well inside the frame in ALL
  three moments, not cut off at the edge.
- "sharp": true if the animal itself is in focus.
- "score": 1-10, how good it looks full-screen. Only a body part, an empty frame or a tiny animal is at most 4.
- "shows": 4 to 10 words, what is visible now.
Return JSON: {{"clips": [{{"picture": 0, "head_visible": true, "sharp": true, "score": 8, "shows": "..."}}]}}""",
                        temperature=0.1, media=[("image/jpeg", s) for _, s in part], strong=True, list_key="clips")
        for v in data.get("clips", []):
            if not isinstance(v, dict) or not str(v.get("picture", "")).isdigit() or int(v["picture"]) >= len(part):
                continue
            c = part[int(v["picture"])][0]
            ok = v.get("head_visible") is True and v.get("sharp") is True and float(v.get("score", 0)) >= cfg.MIN_CLIP_QUALITY
            print(f"[footage]  crop {'+' if ok else '-'} {c['uid']} {v.get('score')} {v.get('shows')}")
            if ok:
                kept.append({**c, "quality": float(v["score"]), "action": f"{c['action']} Visible: {v.get('shows')}"})
    return kept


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


def find_verified_clips(animal, pool, work_dir, limit=27):
    """Clips that really show the animal, best first."""
    work_dir = Path(work_dir)
    pool = pool[:limit]
    print(f"[footage] {animal}: {len(pool)} candidates")
    good = []
    for start in range(0, len(pool), 9):
        strips = []
        for c in pool[start:start + 9]:
            name = c["uid"].replace(":", "_")
            try:
                small = min(c["files"], key=lambda f: abs(f[1] - 400))
                _download(small[2], work_dir / f"{name}_small.mp4")
                strips.append((c, _contact_strip(work_dir / f"{name}_small.mp4", c["duration"], work_dir / f"{name}.jpg")))
            except (requests.RequestException, subprocess.CalledProcessError) as exc:
                print(f"[footage] {c['uid']} skipped ({exc.__class__.__name__})")
        if not strips:
            continue
        verdicts = _judge(animal, strips)
        for i, (c, _) in enumerate(strips):
            v = verdicts.get(i)
            if not v:
                continue
            ok = v.get("is_animal") is True and float(v.get("quality", 0)) >= cfg.MIN_CLIP_QUALITY
            print(f"[footage]  {'+' if ok else '-'} {c['uid']} q={v.get('quality')} [{v.get('seen')}] {v.get('action')}")
            if ok:
                xs = v.get("x") if isinstance(v.get("x"), list) and len(v["x"]) == 3 else [0.5] * 3
                good.append({**c, "action": str(v.get("action", "")), "quality": float(v["quality"]),
                             "x": [min(1.0, max(0.0, float(x))) for x in xs]})
    good.sort(key=lambda c: -c["quality"])
    good = _check_crops(animal, good[:16], work_dir) if len(good) >= cfg.MIN_CLIPS else good[:cfg.MIN_CLIPS - 1]
    good.sort(key=lambda c: -c["quality"])
    return good


def download_full(clip, work_dir):
    path = Path(work_dir) / f"{clip['uid'].replace(':', '_')}_full.mp4"
    if not path.exists():
        _download(_best_file(clip["files"])[2], path)
    return path

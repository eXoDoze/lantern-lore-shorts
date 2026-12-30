"""Two-step production with a reviewed script in between.

  prepare: data/animal_topics.json -> verified clips + source text = data/kits/<name>.json (plus a picture of all clips)
  render:  data/scripts/<name>.json (written and checked by hand) + kit -> finished video in output/
"""

import argparse
import json

import shutil
import subprocess
import traceback
from pathlib import Path

from . import animal_config as cfg
from .animal_facts_source import fetch_article
from .animal_footage import candidate_pool, download_full, find_verified_clips
from .animal_music import make_music
from .animal_quality_check import judge_video
from .animal_script_writer import words
from .animal_video_renderer import render
from .animal_voice import speed_up, synthesize

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "output"


def _overview(clips, work, out):
    """One row per clip: the cropped picture at three moments of its usable part."""
    rows = []
    for i, c in enumerate(clips):
        path = work / f"{c['uid'].replace(':', '_')}_small.mp4"
        low, high = c["span"]
        aspect = "9/16" if c["layout"] == "full" else "4/5"
        centres = [x for x in c["centres"] if x is not None]
        inputs, graph = [], ""
        for k in range(3):
            x = centres[min(k * len(centres) // 3, len(centres) - 1)]
            inputs += ["-ss", f"{low + (high - low) * (0.15 + 0.35 * k):.2f}", "-i", str(path)]
            graph += (f"[{k}:v]crop='min(iw,ih*{aspect})':ih:x='max(0,min(iw-ow,{x:.3f}*iw-ow/2))':y=0,scale=-2:300,"
                      f"pad=240:300:(ow-iw)/2:0[c{k}];")
        row = work / f"row_{i:02d}.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph + "[c0][c1][c2]hstack=3",
                        "-frames:v", "1", "-q:v", "4", str(row)], check=True)
        rows.append(row)
    while len(rows) % 3:
        rows.append(rows[-1])
    args = [a for r in rows for a in ("-i", str(r))]
    n = len(rows)
    graph = "".join(f"[{j}:v][{j + 1}:v][{j + 2}:v]hstack=3[r{j // 3}];" for j in range(0, n, 3))
    graph += "".join(f"[r{j}]" for j in range(n // 3)) + (f"vstack={n // 3}" if n > 3 else "null")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, "-filter_complex", graph, "-frames:v", "1", "-q:v", "4", str(out)], check=True)


def prepare():
    OUT.mkdir(exist_ok=True)
    for topic in json.loads((DATA / "animal_topics.json").read_text(encoding="utf-8")):
        name = topic["name"]
        work = ROOT / "build" / name
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            article = fetch_article(topic["wikipedia_title"])
            if not article:
                print(f"[kit] {name}: no solid article")
                continue
            clips = find_verified_clips(topic["animal"], candidate_pool(topic["animal"], topic["search_queries"]), work)
            print(f"[kit] {name}: {len(clips)} good clips")
            if len(clips) < cfg.MIN_CLIPS:
                continue
            clips = clips[:15]
            _overview(clips, work, OUT / f"{name}.jpg")
            (OUT / f"{name}.kit.json").write_text(json.dumps({**topic, "article": article, "clips": clips}, indent=1, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[kit] {name} failed: {exc.__class__.__name__}")
            traceback.print_tb(exc.__traceback__)


def render_all(names):
    OUT.mkdir(exist_ok=True)
    for name in names:
        work = ROOT / "build" / name
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            kit = json.loads((DATA / "kits" / f"{name}.kit.json").read_text(encoding="utf-8"))
            script = json.loads((DATA / "scripts" / f"{name}.json").read_text(encoding="utf-8"))
            category = next(c for c in cfg.CATEGORIES if c["key"] == kit["category"])
            clips = kit["clips"]
            wav, duration, timeline = synthesize(script, work)
            if duration > cfg.MAX_SECONDS:
                wav, duration, timeline = speed_up(wav, timeline, duration / cfg.MAX_SECONDS + 0.005)
            paths = {i: download_full(clips[i], work) for i in {c for s in script["scenes"] for c in s["clips"]}}
            video = OUT / f"{name}.mp4"
            render(script, clips, paths, timeline, wav, make_music(duration, category["mood"], work), duration, category, work, video)
            print(f"[render] {name}: {duration:.1f}s, {words(script)} words")
            try:
                print(f"[judge] {name}: {json.dumps(judge_video(video, kit['animal'], script, work), ensure_ascii=False)}")
            except RuntimeError as exc:
                print(f"[judge] {name}: not available ({exc})")
        except Exception as exc:  # noqa: BLE001
            print(f"[render] {name} failed: {exc.__class__.__name__}")
            traceback.print_tb(exc.__traceback__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["prepare", "render"])
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    prepare() if args.step == "prepare" else render_all(args.names)

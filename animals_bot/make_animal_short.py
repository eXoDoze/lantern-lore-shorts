"""Topic -> verified clips -> script from the source text -> voice -> video -> final check.

    python -m animals_bot.make_animal_short --categories superpowers,deep_sea   (test videos in output/)
"""

import argparse
import json
import random
import re
import shutil
import traceback
from pathlib import Path

from . import animal_config as cfg
from .animal_facts_source import fetch_article
from .animal_footage import candidate_pool, download_full, find_verified_clips
from .animal_music import make_music
from .animal_quality_check import judge_video
from .animal_script_writer import propose_topics, write_script
from .animal_video_renderer import render
from .animal_voice import speed_up, synthesize

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"


def make_one(category, used_animals, used_clips, work):
    topics = propose_topics(category, used_animals)
    random.shuffle(topics)
    ready = []
    for topic in topics:
        animal = str(topic["animal"])
        if animal.lower() not in {u.lower() for u in used_animals}:
            pool = candidate_pool(animal, [str(q) for q in topic["search_queries"]][:3], used_clips)
            print(f"[main] idea: {animal} ({len(pool)} clips) - {topic['angle']}")
            if len(pool) >= 2 * cfg.MIN_CLIPS:
                ready.append((min(len(pool), 25), topic, pool))
    for _, topic, pool in sorted(ready, key=lambda r: -r[0])[:5]:      # animals with much material first
        animal = str(topic["animal"])
        print(f"[main] {category['label']}: {animal} - {topic['angle']}")
        try:
            article = fetch_article(topic.get("wikipedia_title") or animal)
            if not article:
                print("[main] no solid article, next topic")
                continue
            clips = find_verified_clips(animal, pool, work)
            if len(clips) < cfg.MIN_CLIPS:
                print(f"[main] only {len(clips)} good clips, next topic")
                continue
            clips = clips[:11]
            feedback = ""
            for _ in range(2):
                script = write_script(category, topic, article, clips, feedback)
                wav, duration, timeline = synthesize(script, work)
                if duration > cfg.MAX_SECONDS and duration / cfg.MAX_SECONDS <= 1.1:
                    wav, duration, timeline = speed_up(wav, timeline, duration / cfg.MAX_SECONDS + 0.005)
                if cfg.MIN_SECONDS <= duration <= cfg.MAX_SECONDS:
                    break
                feedback = f"it took {duration:.0f} seconds to read, must be {cfg.MIN_SECONDS:.0f} to {cfg.MAX_SECONDS:.0f}"
            else:
                continue
            paths = {i: download_full(clips[i], work) for i in {c for s in script["scenes"] for c in s["clips"]}}
            music = make_music(duration, category["mood"], work)
            slug = re.sub(r"[^a-z0-9]+", "_", f"{category['key']}_{animal}".lower()).strip("_")
            video = OUT / f"{slug}.mp4"
            render(script, clips, paths, timeline, wav, music, duration, category, work, video)
            try:
                verdict = judge_video(video, animal, script, work)
            except RuntimeError as exc:
                verdict = {"score": 0, "problems": [f"check failed: {exc}"]}
            print(f"[judge] {json.dumps(verdict, ensure_ascii=False)}")
            info = {"category": category["key"], "animal": animal, "angle": topic["angle"], "title": script["title"],
                    "hook_text": script["hook_text"], "duration": round(duration, 1), "scenes": script["scenes"],
                    "description": script.get("description", ""), "tags": script.get("tags", []), "judge": verdict,
                    "source": article["url"], "clips": [{k: c[k] for k in ("uid", "action", "quality", "author", "source", "layout", "span")} for c in clips]}
            (OUT / f"{slug}.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
            return info
        except Exception as exc:  # noqa: BLE001
            print(f"[main] {animal} failed: {exc.__class__.__name__}: {exc if isinstance(exc, (RuntimeError, ValueError)) else ''}")
            traceback.print_tb(exc.__traceback__)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--categories", required=True)
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    animals, clips = [], []
    for key in args.categories.split(","):
        category = next(c for c in cfg.CATEGORIES if c["key"] == key.strip())
        work = ROOT / "build" / key.strip()
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            info = make_one(category, animals, clips, work)
        except Exception as exc:  # noqa: BLE001
            print(f"[main] category {key} failed: {exc.__class__.__name__}")
            info = None
        if info:
            animals.append(info["animal"])
            clips += [c["uid"] for c in info["clips"]]
        print(f"[main] {key}: {'done - ' + info['title'] if info else 'NOTHING GOOD ENOUGH'}")


if __name__ == "__main__":
    main()

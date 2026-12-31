"""Main entry point: topic -> script -> voice -> footage -> render -> upload -> history.

Usage:
    python -m shorts_bot.run_pipeline            # make + upload one Short
    python -m shorts_bot.run_pipeline --no-upload  # test run, video only saved in output/
    python -m shorts_bot.run_pipeline --series appalachian
"""

import argparse
import json
import os
import time
import shutil
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import channel_config as cfg
from .ambient_music import make_background
from .channel_stats import performance_hint, refresh_statistics, series_multipliers
from .history_repair import restore_lost_deep_dives
from .playlist_manager import add_video as add_to_series_playlist
from .footage_stock import choose_clips
from .story_writer import write_script
from .topic_planner import find_new_topic, load_history, pick_series, save_history, uploads_today
from .video_renderer import render
from .voice_tts import speed_up, synthesize

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"


def build_description(script, series, clips):
    credits = sorted({f'{c["author"]} ({c["source"]})' for c in clips if c["source"] != "generated"})
    footage = ("Footage: " + ", ".join(credits) + ".") if credits else "Visuals: original."
    if series["fiction"]:
        note = "An original fictional story, told for entertainment."
    else:
        note = "Based on folklore, legends and unverified accounts - retold for entertainment, not presented as proven fact."
    hashtags = " ".join(cfg.BASE_HASHTAGS + series.get("hashtags", []))
    return (
        f"{script.get('description', '').strip()}\n\n"
        f"{note}\n\n"
        f"{cfg.CHANNEL_NAME} - {cfg.CHANNEL_TAGLINE} New legends every day.\n\n"
        f"Narration: AI voice. {footage} Music: original.\n\n"
        f"{hashtags}"
    )


STATE_FILE = ROOT / "data" / "bot_state.json"


def _load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def set_short_thumbnail(video_id, work_dir, title, series_label):
    """Custom cover image for the Short, so the channel grid shows a fixed, readable title
    instead of a random frame. If YouTube refuses (channel not eligible yet), the bot only
    tries again every 14 days to save time."""
    from .video_renderer import brightest_scene, make_short_thumbnail
    from .youtube_uploader import set_thumbnail, wait_until_processed
    state = _load_state()
    retry_after = state.get("short_thumbnail_retry_after")
    if retry_after and datetime.now(timezone.utc).isoformat() < retry_after:
        print(f"[thumbnail] Skipped - YouTube refused Shorts thumbnails earlier, next try after {retry_after[:10]}")
        return
    try:
        thumb = Path(work_dir) / "short_thumbnail.jpg"
        make_short_thumbnail(brightest_scene(work_dir), title, series_label, thumb, work_dir)
        if not wait_until_processed(video_id):
            return
        if set_thumbnail(video_id, thumb):
            state.pop("short_thumbnail_retry_after", None)
        else:
            state["short_thumbnail_retry_after"] = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[thumbnail] Skipped ({exc})")


def write_summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def pick_length_variant(history):
    """Length test: always the other variant than the last published Short (starts with "short")."""
    names = list(cfg.LENGTH_VARIANTS)
    last = next((v["length_variant"] for v in reversed(history["videos"]) if v.get("length_variant") in names), None)
    return names[(names.index(last) + 1) % len(names)] if last else names[-1]


def make_one(history, series_key, upload_enabled, work_dir, multipliers=None, hint=""):
    series = pick_series(history, series_key, multipliers)
    print(f"[main] Series: {series['label']}")
    topic = find_new_topic(series, history)
    if topic is None:
        print("[main] No fresh topic found in this series -> switching to Campfire Tales")
        series = next(s for s in cfg.SERIES if s["fiction"])
        topic = find_new_topic(series, history)
        if topic is None:
            raise RuntimeError("No new topic could be found.")
    print(f"[main] Topic: {topic['subject']} - {topic['angle']}")

    variant = pick_length_variant(history)
    length = cfg.LENGTH_VARIANTS[variant]
    print(f"[main] Length variant: {variant} ({length['spoken']} s)")

    script, feedback = None, ""
    for _ in range(3):
        script = write_script(series, topic, length, feedback, hint)
        wav, duration, timeline = synthesize(script, work_dir)
        if duration < length["min_duration"]:
            feedback = (f"The previous version took only {duration:.0f} seconds to read - too short. "
                        f"Write {length['min_words'] + 10}-{length['max_words']} words.")
            print(f"[main] Narration too short ({duration:.1f}s), rewriting longer")
            continue
        if duration <= length["max_duration"]:
            break
        factor = duration / length["max_duration"]
        if factor <= cfg.MAX_SPEEDUP:
            wav, duration, timeline = speed_up(wav, timeline, factor + 0.005)
            break
        feedback = f"The previous version took {duration:.0f} seconds to read - it must be clearly shorter (max {length['max_words'] - 10} words)."
        print(f"[main] Narration too long ({duration:.1f}s), rewriting shorter")
    else:
        # A Short outside its test range is still better than no Short (length_in_target marks it).
        factor = duration / cfg.ABSOLUTE_MAX_SECONDS
        if duration >= cfg.ABSOLUTE_MIN_SECONDS and factor <= cfg.MAX_SPEEDUP:
            if factor > 1:
                wav, duration, timeline = speed_up(wav, timeline, factor + 0.005)
            print(f"[main] Keeping this version ({duration:.1f}s) after 3 attempts")
        else:
            raise RuntimeError("Narration length stayed outside the target after 3 attempts.")

    used_ids = set()
    for v in history["videos"][-300:]:
        used_ids.update(v.get("footage_ids", []))
    lengths = [sum(t["end"] - t["start"] for t in timeline if t["scene"] == i) + 1 for i in range(len(script["scenes"]))]
    clips = choose_clips(script["scenes"], lengths, work_dir, used_ids)

    music = make_background(duration, work_dir)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    OUTPUT_DIR.mkdir(exist_ok=True)
    out_path = OUTPUT_DIR / f"lantern_lore_{stamp}.mp4"
    render(clips, timeline, wav, music, duration, series["label"], work_dir, out_path, hook_title=script["title"])

    description = build_description(script, series, clips)
    tags = list(dict.fromkeys(script.get("tags", []) + ["legends", "folklore", "scary stories", "shorts"]))[:15]

    video_id, status = None, "not uploaded (test run)"
    if upload_enabled:
        from .youtube_uploader import upload
        video_id, status = upload(out_path, script["title"], description, tags)
        add_to_series_playlist(series["key"], video_id)
        set_short_thumbnail(video_id, work_dir, script["title"], series["label"])

    entry = {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "series": series["key"],
        "subject": topic["subject"],
        "aliases": topic.get("aliases", []),
        "title": script["title"],
        "duration": round(duration, 1),
        "length_variant": variant,
        "length_in_target": length["min_duration"] <= duration <= length["max_duration"] + 0.5,
        "video_id": video_id,
        "privacy": status,
        "footage_ids": [c["id"] for c in clips],
        # kept so the weekly compilation can re-tell the story in landscape format
        "scenes": script["scenes"],
        "description": script.get("description", ""),
        "fiction": series["fiction"],
    }
    write_summary([
        f"## {script['title']}",
        f"- Serie: {series['label']}",
        f"- Thema: {topic['subject']}",
        f"- Laenge: {duration:.1f} s (Variante {variant})",
        f"- Upload: {'https://youtube.com/shorts/' + video_id if video_id else status}",
        "",
        "```",
        " ".join(s["narration"] for s in script["scenes"]),
        "```",
    ])
    return entry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--series", default=os.environ.get("FORCE_SERIES", "").strip() or None)
    args = parser.parse_args()

    if os.environ.get("LL_PAUSED", "").strip().lower() in ("1", "true", "yes", "ja"):
        print("[main] Bot is paused (repository variable LL_PAUSED). Nothing to do.")
        return 0

    upload_enabled = not args.no_upload
    history = load_history()
    try:
        per_day = int(os.environ.get("SHORTS_PER_DAY") or cfg.DEFAULT_SHORTS_PER_DAY)
    except ValueError:
        per_day = cfg.DEFAULT_SHORTS_PER_DAY
    if upload_enabled and uploads_today(history) >= per_day:
        print(f"[main] Already {per_day} Shorts uploaded today. Skipping.")
        return 0

    multipliers, hint = None, ""
    if upload_enabled:
        restore_lost_deep_dives(history)
        refresh_statistics(history)
        multipliers = series_multipliers(history)
        hint = performance_hint(history)

    last_error = None
    for attempt in range(1, 4):
        work_dir = ROOT / "build" / f"attempt_{attempt}"
        shutil.rmtree(work_dir, ignore_errors=True)
        work_dir.mkdir(parents=True)
        try:
            entry = make_one(history, args.series, upload_enabled, work_dir, multipliers, hint)
            if upload_enabled:
                history["videos"].append(entry)
                save_history(history)
            print("[main] Done.")
            return 0
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            traceback.print_exc()
            print(f"[main] Attempt {attempt} failed: {exc}")
            if "Missing GitHub secrets" in str(exc) or "is missing" in str(exc):
                break
            if "Upload failed" in str(exc):
                # the video itself was fine - making a new one would not help
                break
    print(f"::error::No Short could be produced: {last_error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())

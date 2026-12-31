"""Weekly deep dive: ONE legend told in full (16:9, about 5-10 minutes).

Picks the legend whose Short got the most attention, collects background from Wikipedia and
tells the whole story: encounter, origin, witnesses, explanations. Runs in addition to the
weekly compilation. Without a solid source there is no video - nothing gets padded or invented.

Usage:
    python -m shorts_bot.legend_deep_dive              # build + upload
    python -m shorts_bot.legend_deep_dive --no-upload  # test run, video only in output/
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import channel_config as cfg
from .channel_stats import _score, refresh_statistics
from .history_repair import restore_lost_deep_dives
from .legend_identity import ask_which_are_known, is_known, names_of, unique_legends
from .llm_gemini_client import generate_json as _generate_json
from .playlist_manager import DEEP_DIVE_KEY, add_video as add_to_playlist
from .story_writer import _normalize, word_count
from .topic_planner import load_history, save_history
from .video_renderer import FPS, brightest_scene
from .weekly_compilation import _card, _duration, _narrated_segment, _run, _thumbnail, _timestamp

ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"
PREPARED_FILE = ROOT / "data" / "deep_dive_prepared.json"   # reviewed script, used by the next video run
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_HEADERS = {"User-Agent": "LanternLoreBot/1.0 (https://github.com/eXoDoze/lantern-lore-shorts)"}
LOOKBACK_DAYS = 90
MAX_CANDIDATES = 15         # legends tried per run until one has a solid source
MIN_SOURCE_WORDS = 900
MAX_SOURCE_CHARS = 24000
PAUSE_BETWEEN_REQUESTS = 6  # seconds
MIN_TOTAL_WORDS = 750       # about 5.5 minutes
MAX_TOTAL_WORDS = 1300      # about 9.5 minutes
DROP_SECTIONS = ("see also", "references", "notes", "external links", "further reading", "bibliography",
                 "citations", "sources", "footnotes")

SYSTEM = f"""You are the head writer and narrator of "{cfg.CHANNEL_NAME}", a channel that retells legends
in a calm, eerie storyteller voice. You now write a long video about ONE legend.
Style: vivid but plain spoken English that flows when read aloud, mixed sentence lengths, no profanity,
no gore, suspense over shock. Spell out numbers as words. Never use emojis or headings inside the narration.
Facts: use ONLY facts from the source text. Never invent names, dates, numbers, quotes or witnesses.
Present supernatural claims as legend or as what people reported, never as proven fact.
Retell in your own words - never copy sentences from the source.
Every scene must tell something concrete: who, what, where, what they saw, heard or did. Banned are empty filler
lines that would fit any legend, such as "But wait", "the story was far from over", "the whispers continued",
"some shadows never fade", "little did they know", and rows of adjectives like "terrifying", "ancient", "haunting"."""


def generate_json(prompt, **kwargs):
    """Long texts need more time, and the free tier allows only a few requests per minute."""
    time.sleep(PAUSE_BETWEEN_REQUESTS)
    return _generate_json(prompt, timeout=90, **kwargs)


# ------------------------------------------------------------------ choosing the legend
def pick_candidates(history):
    """Best performing real legends that had no deep dive yet."""
    done = {d.get("short_id") for d in history.get("deep_dives", [])}
    now = datetime.now(timezone.utc)
    pool = []
    for v in history["videos"]:
        try:
            age = now - datetime.fromisoformat(v["date"])
        except (KeyError, ValueError):
            continue
        fiction = v.get("fiction") or v.get("series") == "campfire_tales"
        if v.get("video_id") and v.get("stats") and not fiction and v["video_id"] not in done \
                and age <= timedelta(days=LOOKBACK_DAYS):
            pool.append(v)
    pool.sort(key=_score, reverse=True)
    told = history.get("deep_dives", [])
    pool = [v for v in unique_legends(pool) if not is_known(names_of(v), told)][:MAX_CANDIDATES]
    known = ask_which_are_known([f'{v["subject"]} (video: {v["title"]})' for v in pool],
                                [f'{d.get("subject", "")} (video: {d.get("title", "")})' for d in told])
    return [v for i, v in enumerate(pool) if i not in known]


# ------------------------------------------------------------------ source
def _wiki(params):
    r = requests.get(WIKI_API, params={"format": "json", "formatversion": 2, **params}, headers=WIKI_HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def _clean_article(text):
    kept, skipping = [], False
    for line in text.split("\n"):
        heading = re.match(r"^(=+)\s*(.*?)\s*=+$", line.strip())
        if heading:
            if len(heading.group(1)) == 2:
                skipping = heading.group(2).strip().lower() in DROP_SECTIONS
            if not skipping:
                kept.append(f"[{heading.group(2)}]")
        elif not skipping and line.strip():
            kept.append(line.strip())
    return "\n".join(kept)


def collect_source(story):
    """Returns {"text", "words", "pages": [(title, url)]} or None if there is no solid source."""
    subject = re.sub(r"^The\s+", "", story["subject"]).strip()
    titles = []
    for query in (subject, story["title"]):
        hits = _wiki({"action": "query", "list": "search", "srsearch": query, "srlimit": 4})
        titles += [h["title"] for h in hits.get("query", {}).get("search", []) if h["title"] not in titles]
    pages = []
    for title in titles[:6]:
        data = _wiki({"action": "query", "prop": "extracts|info", "explaintext": 1, "inprop": "url",
                      "redirects": 1, "titles": title})
        for p in data.get("query", {}).get("pages", []):
            text = _clean_article(p.get("extract") or "")
            if text and p["title"] not in [x["title"] for x in pages]:
                pages.append({"title": p["title"], "url": p.get("fullurl", ""), "text": text})
    if not pages:
        return None

    listing = "\n\n".join(f"{i}: {p['title']}\n{p['text'][:500]}" for i, p in enumerate(pages))
    told = " ".join(s["narration"] for s in story.get("scenes") or [])[:900]
    answer = generate_json(
        f"""A short video told this legend. Subject: {story['subject']}. Title: {story['title']}.
Narration: {told or '(not available)'}

Encyclopedia articles found:
{listing}

Which articles are about exactly this legend, creature or event itself? Lists, films, bands, general
overviews and similar but different legends do not count.
Return JSON: {{"matching": [article numbers, the main article first, empty list if none]}}""", temperature=0.0)
    chosen = [int(i) for i in (answer.get("matching") or []) if str(i).isdigit() and int(i) < len(pages)]
    picked = [pages[i] for i in dict.fromkeys(chosen)][:3]
    if not picked:
        return None
    text = "\n\n".join(f"ARTICLE: {p['title']}\n{p['text']}" for p in picked)[:MAX_SOURCE_CHARS]
    return {"text": text, "words": word_count(text), "pages": [(p["title"], p["url"]) for p in picked]}


# ------------------------------------------------------------------ writing
def _plan(story, source, total_words):
    prompt = f"""Plan a long YouTube video about this legend: {story['subject']}.

SOURCE TEXT:
{source['text']}

Total narration: about {total_words} words. Plan 5 to 7 chapters:
- Chapter 1 is a cold open: the single most unsettling reported moment. No greeting.
- Then, as far as the source supports it: place and time, origin of the legend, the reports or
  witnesses one by one, how people reacted, proposed explanations, what remains today.
- Films, games, books and merchandise get at most one sentence in the last chapter.
- Every fact belongs to exactly one chapter. No chapter without its own facts from the source.

Return JSON:
{{"title": "max 70 characters, starts with the well-known name of the legend so people find it in search, then what the video tells, e.g. 'The Van Meter Visitor: Five Nights of Terror in Iowa'. Only claims the source supports, no emojis",
 "chapters": [{{"title": "2 to 5 words", "facts": ["fact from the source", "..."]}}],
 "description": "3 sentences for the YouTube description",
 "thumbnail_text": "2 to 4 words in capitals, best the name of the legend",
 "tags": ["10 to 15 lowercase tags, first the legend's name and its known spellings"]}}"""
    for _ in range(2):
        plan = generate_json(prompt, system=SYSTEM, temperature=0.6)
        chapters = [c for c in (plan.get("chapters") or []) if isinstance(c, dict) and c.get("title") and c.get("facts")]
        if plan.get("title") and len(chapters) >= 4:
            plan["chapters"] = chapters[:7]
            return plan
    raise RuntimeError("No usable chapter plan")


def _write_chapter(story, source, plan, index, words, told):
    chapter = plan["chapters"][index]
    facts = "\n".join(f"- {f}" for f in chapter["facts"])
    last = index == len(plan["chapters"]) - 1
    role = ("This is the cold open. The first sentence has at most twelve words and drops the listener into the "
            "strangest moment. End on a concrete open question of the case." if index == 0 else
            "This is the final chapter. Close with a quiet, chilling line and one short question to the viewer." if last else
            "Continue naturally from the previous chapter. End with the last concrete fact, no teaser line.")
    prompt = f"""Write chapter {index + 1} of {len(plan['chapters'])}, "{chapter['title']}", of the video "{plan['title']}".
Facts for this chapter:
{facts}

{role}
Length: about {words} words, split into scenes of 25 to 40 words each.
Do not repeat what was already told. Do not mention "this chapter", "this video" or "the source".

ALREADY TOLD:
{told[-6000:] or '(nothing yet)'}

SOURCE TEXT (the only allowed facts):
{source['text']}

For every scene give THREE stock-footage search queries (2-4 plain English words, from specific to general):
landscapes, weather, buildings, objects, light. No people's faces, no monsters, no brand names. They must fit
place, season and era of the story.
Return JSON: {{"scenes": [{{"narration": "...", "footage_queries": ["specific", "medium", "general"]}}]}}"""
    best = None
    for _ in range(3):
        raw = generate_json(prompt, system=SYSTEM, temperature=0.8)
        draft = _normalize({**raw, "title": chapter["title"]} if isinstance(raw, dict) else raw)
        if not draft:
            continue
        count = sum(word_count(s["narration"]) for s in draft["scenes"])
        if best is None or abs(count - words) < abs(best[0] - words):
            best = (count, draft["scenes"])
        if count >= words * 0.85:
            break
    if best is None:
        raise RuntimeError(f"Chapter {index + 1} could not be written")
    return best[1]


def _verify(story, source, scenes):
    """Checks a chapter against the source. A failed check stops the video instead of publishing unverified text."""
    numbered = "\n".join(f"{i}: {s['narration']}" for i, s in enumerate(scenes))
    prompt = f"""You are a strict fact-checker for a video about: {story['subject']}.
Compare every narration line with the source text. A name, date, number, place, quote, witness or event
that is not in the source must be removed or replaced by what the source says. A supernatural claim told as
proven fact must become a report or legend. Also check the logic of time: dates must be in a possible order
("a year earlier" must really be earlier). Correct ONLY such errors. Leave mood, imagery, adjectives,
feelings and rhetorical lines exactly as they are - they are wanted and are not errors. Do not shorten the text.
Keep the number of lines and their order.

SOURCE TEXT:
{source['text']}

NARRATION:
{numbered}

Return JSON: {{"problems_found": ["..."], "lines": ["corrected line 0", "corrected line 1", "..."]}}"""
    for _ in range(3):
        data = generate_json(prompt, temperature=0.1)
        lines = data.get("lines") if isinstance(data, dict) else None
        if isinstance(lines, list) and len(lines) == len(scenes) and all(isinstance(x, str) and x.strip() for x in lines):
            if data.get("problems_found"):
                print(f"[deepdive] Fact-check fixed: {data['problems_found']}")
            clean = [re.sub(r"^\d+:\s*", "", x).strip() for x in lines]
            return [{**s, "narration": text} for s, text in zip(scenes, clean)]
    raise RuntimeError("Fact-check gave no usable answer")


def write_video_script(story, source):
    total = max(MIN_TOTAL_WORDS + 100, min(MAX_TOTAL_WORDS, int(source["words"] * 0.9)))
    plan = _plan(story, source, total)
    per_chapter = max(90, total // len(plan["chapters"]))
    told = ""
    for i, chapter in enumerate(plan["chapters"]):
        scenes = _write_chapter(story, source, plan, i, per_chapter, told)
        chapter["scenes"] = _verify(story, source, scenes)
        told += " " + " ".join(s["narration"] for s in chapter["scenes"])
    words = word_count(told)
    if words < MIN_TOTAL_WORDS:
        raise RuntimeError(f"Only {words} words - the source does not carry a long video")
    plan["title"] = re.sub(r"[#<>]", "", str(plan["title"])).strip()[:95]
    print(f"[deepdive] Script ready: '{plan['title']}' ({words} words, {len(plan['chapters'])} chapters)")
    for chapter in plan["chapters"]:
        print(f"[script] ## {chapter['title']}")
        for scene in chapter["scenes"]:
            print(f"[script] {scene['narration']}")
    return plan


def prepare(history):
    """First candidate with a solid source and a verified script."""
    for story in pick_candidates(history):
        try:
            source = collect_source(story)
            if not source or source["words"] < MIN_SOURCE_WORDS:
                print(f"[deepdive] {story['subject']}: not enough source material ({source['words'] if source else 0} words), next")
                continue
            print(f"[deepdive] {story['subject']}: {source['words']} source words from {[t for t, _ in source['pages']]}")
            return story, source, write_video_script(story, source)
        except Exception as exc:  # noqa: BLE001
            print(f"[deepdive] {story['subject']}: skipped ({exc})")
    return None


def save_prepared(prepared):
    story, source, plan = prepared
    PREPARED_FILE.write_text(json.dumps({"story": story, "source": source, "plan": plan}, indent=1, ensure_ascii=False),
                             encoding="utf-8")


def load_prepared(history):
    """A script written earlier with --script-only, unless that legend already has its video."""
    try:
        data = json.loads(PREPARED_FILE.read_text(encoding="utf-8"))
        told = history.get("deep_dives", [])
        if data["story"]["video_id"] in {d.get("short_id") for d in told} or is_known(names_of(data["story"]), told):
            return None
        print(f"[deepdive] Using the prepared script: {data['plan']['title']}")
        return data["story"], data["source"], data["plan"]
    except (OSError, ValueError, KeyError):
        return None


# ------------------------------------------------------------------ video
def build(history, upload_enabled):
    prepared = load_prepared(history) or prepare(history)
    if prepared is None:
        print("::warning::No legend with enough source material this week - no deep dive.")
        return None
    story, source, plan = prepared

    work = ROOT / "build" / "deep_dive"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    used_ids = {i for v in history["videos"][-60:] for i in v.get("footage_ids", [])}
    label = re.sub(r"^The\s+", "", story["subject"]).upper()

    parts, chapters, credits, cursor = [], [], set(), 0.0
    for n, chapter in enumerate(plan["chapters"]):
        chapters.append((cursor, chapter["title"]))
        if n > 0:   # the cold open starts without a title card
            card = work / f"{n:02d}_card.mp4"
            _card(chapter["title"], f"Chapter {n}", card)
            parts.append(card)
            cursor += _duration(card)
        seg = work / f"{n:02d}_chapter.mp4"
        clips = _narrated_segment(chapter["scenes"], label, work / f"chapter_{n:02d}", seg, used_ids)
        credits.update(f'{c["author"]} ({c["source"]})' for c in clips if c["source"] != "generated")
        parts.append(seg)
        cursor += _duration(seg)

    concat = work / "parts.txt"
    concat.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    OUTPUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    final = OUTPUT_DIR / f"lantern_lore_deep_dive_{stamp}.mp4"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", str(FPS),
          "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", str(final)])
    total = _duration(final)
    print(f"[deepdive] Finished {final} ({total / 60:.1f} min)")
    thumb = OUTPUT_DIR / f"lantern_lore_deep_dive_{stamp}.jpg"
    _thumbnail(brightest_scene(work / "chapter_00"), plan.get("thumbnail_text") or label, thumb, work)

    chapter_lines = "\n".join(f"{_timestamp(t)} {title}" for t, title in chapters)
    source_lines = "\n".join(f"- {title} (Wikipedia, CC BY-SA 4.0): {url}" for title, url in source["pages"])
    description = (
        f"{str(plan.get('description', '')).strip()}\n\n"
        f"Watch the Short: https://youtube.com/shorts/{story['video_id']}\n\n"
        f"Chapters:\n{chapter_lines}\n\n"
        f"Sources:\n{source_lines}\n\n"
        "Based on folklore, legends and reported accounts - retold for entertainment, not presented as proven fact.\n\n"
        f"Narration: AI voice. Footage: {', '.join(sorted(credits)) or 'original'}. Music: original.\n\n"
        "#legends #folklore #unexplained"
    )
    tags = list(dict.fromkeys([str(t)[:40] for t in plan.get("tags", [])] + ["legends", "folklore"]))[:15]
    entry = {"date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "title": plan["title"],
             "subject": story["subject"], "aliases": story.get("aliases", []), "short_id": story["video_id"], "short_title": story["title"],
             "sources": [url for _, url in source["pages"]], "duration_min": round(total / 60, 1), "youtube_id": None}
    if upload_enabled:
        from .youtube_uploader import set_thumbnail, upload
        vid, _ = upload(final, plan["title"], description, tags)
        entry["youtube_id"] = vid
        # remember it right away: a later hiccup must never lead to a second upload of the same legend
        history.setdefault("deep_dives", []).append(entry)
        save_history(history)
        PREPARED_FILE.unlink(missing_ok=True)
        set_thumbnail(vid, thumb)
        add_to_playlist(DEEP_DIVE_KEY, vid)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        link = f"https://youtube.com/watch?v={entry['youtube_id']}" if entry["youtube_id"] else "Testlauf, nicht hochgeladen"
        text = " ".join(s["narration"] for c in plan["chapters"] for s in c["scenes"])
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"## {plan['title']}\n- Legende: {story['subject']}\n- Laenge: {total / 60:.1f} min\n- Upload: {link}\n"
                     f"- Quellen: {', '.join(entry['sources'])}\n"
                     f"- Short verknuepfen (Feld 'Aehnliches Video'): https://studio.youtube.com/video/{story['video_id']}/edit\n\n"
                     f"```\n{chapter_lines}\n\n{text}\n```\n")
    return entry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--script-only", action="store_true", help="only write and log the script, no video")
    parser.add_argument("--repair-only", action="store_true", help="only add deep dives missing in the history")
    args = parser.parse_args()
    if os.environ.get("LL_PAUSED", "").strip().lower() in ("1", "true", "yes", "ja"):
        print("[deepdive] Bot is paused (repository variable LL_PAUSED).")
        return 0
    history = load_history()
    restore_lost_deep_dives(history)
    if args.repair_only:
        return 0
    if not (args.no_upload or args.script_only):
        refresh_statistics(history)
    if args.script_only:
        prepared = prepare(history)
        if prepared:
            save_prepared(prepared)
        return 0 if prepared else 1
    try:
        build(history, not args.no_upload)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        print(f"::error::Deep dive failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

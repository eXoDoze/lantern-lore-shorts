"""Chooses the next series and a fresh, never-used topic - fully automatic."""

import difflib
import json
import random
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import channel_config as cfg
from .legend_identity import ask_which_are_known, is_fiction, is_known
from .llm_gemini_client import generate_json

HISTORY_FILE = Path(__file__).resolve().parent.parent / "data" / "published_history.json"


def load_history():
    if HISTORY_FILE.exists():
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    return {"videos": []}


def save_history(history):
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")


def upload_day(moment):
    """Day an upload belongs to. It starts at 13:00 UTC, just before the first daily slot (13:17):
    GitHub often starts the evening slots only after midnight UTC, and those Shorts
    must not use up the limit of the following day."""
    return (moment.astimezone(timezone.utc) - timedelta(hours=13)).date()


def uploads_today(history, now=None):
    today = upload_day(now or datetime.now(timezone.utc))
    return sum(1 for v in history["videos"]
               if v.get("video_id") and v.get("date") and upload_day(datetime.fromisoformat(v["date"])) == today)


def _normalize(text):
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def is_duplicate(subject, used_subjects):
    norm = _normalize(subject)
    if not norm:
        return True
    for used in used_subjects:
        u = _normalize(used)
        if norm == u or difflib.SequenceMatcher(None, norm, u).ratio() > 0.82:
            return True
    return False


def pick_series(history, forced_key=None, multipliers=None):
    if forced_key:
        for s in cfg.SERIES:
            if s["key"] == forced_key:
                return s
        print(f"[topics] Unknown series '{forced_key}', choosing automatically.")
    window = history["videos"][-len(cfg.SERIES) * 3:]
    last_key = history["videos"][-1]["series"] if history["videos"] else None

    def score(series):
        recent = sum(1 for v in window if v.get("series") == series["key"])
        factor = (multipliers or {}).get(series["key"], 1.0)
        return recent / (series["weight"] * factor) + random.random() * 0.3

    candidates = [s for s in cfg.SERIES if s["key"] != last_key] or cfg.SERIES
    return min(candidates, key=score)


def find_new_topic(series, history):
    used = [v.get("subject", "") for v in history["videos"]]
    # legends of ALL series count: the Bell Witch once came back because only one series was compared
    told = [v for v in history["videos"] if is_fiction(v) == series["fiction"]]
    published = [f'{v.get("subject", "")} (video: {v.get("title", "")})' for v in told]
    avoid_list = "\n".join(f"- {s}" for s in published[-1500:]) or "- (nothing yet)"

    if series["fiction"]:
        task = (
            "Invent 6 different premises for ORIGINAL short horror stories. Each premise must be new, "
            "not based on an existing story, film, creepypasta or book."
        )
    else:
        task = (
            "List 8 different REAL legends, folklore subjects, places or historical mysteries that fit the "
            "series. They must genuinely exist in folklore or historical record (do not invent legends). "
            "Prefer lesser-known but intriguing subjects over the most famous ones about half of the time."
        )

    prompt = f"""You plan topics for the YouTube Shorts channel "{cfg.CHANNEL_NAME}".
Series: {series['label']}
Series description: {series['brief']}

{task}

Do NOT repeat or closely resemble any of these already published subjects, also not under another name:
{avoid_list}

Rules: nothing involving living private individuals, no crimes after 1975, no real victims of recent tragedies,
no sacred or closed Indigenous traditions (for example skinwalkers), nothing sexual, no gore.

Return JSON: {{"topics": [{{"subject": "short unique name of the subject (max 8 words)",
"angle": "one sentence: the eerie angle or hook the short will focus on",
"region": "place or region",
"also_known_as": ["other names of the same legend, empty list if none"]}}]}}"""

    for _ in range(3):
        data = generate_json(prompt, temperature=1.0)
        topics = data.get("topics", []) if isinstance(data, dict) else data
        random.shuffle(topics)
        fresh = []
        for t in topics:
            subject = str(t.get("subject", "")).strip() if isinstance(t, dict) else ""
            if not subject or is_duplicate(subject, used):
                continue
            aliases = t.get("also_known_as")
            aliases = [str(a).strip() for a in aliases if str(a).strip()][:6] if isinstance(aliases, list) else []
            if not series["fiction"] and is_known([subject, *aliases], told):
                print(f"[topics] Already told under another name: {subject}")
                continue
            fresh.append({"subject": subject, "angle": t.get("angle", ""), "region": t.get("region", ""),
                          "aliases": [] if series["fiction"] else aliases})
        if fresh and not series["fiction"]:
            known = ask_which_are_known(
                [f'{t["subject"]} ({t["region"]}; also: {", ".join(t["aliases"]) or "-"}) - {t["angle"]}' for t in fresh],
                published)
            fresh = [t for i, t in enumerate(fresh) if i not in known]
        if fresh:
            return fresh[0]
    return None

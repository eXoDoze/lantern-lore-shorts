"""Adds deep dives that are on YouTube but missing in the history.

If a run uploads its video and then cannot save the history, the bot would not know that this
legend was already told and could upload it a second time. Every deep dive names its Short in
the description, so the missing entry can be rebuilt from the channel itself.
"""

import re

from .topic_planner import save_history

SHORT_LINK = re.compile(r"^Watch the Short: https://youtube\.com/shorts/([\w-]{11})\s*$", re.M)


def _minutes(iso_duration):
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_duration or "")
    if not m:
        return None
    h, mins, s = (int(x or 0) for x in m.groups())
    return round(h * 60 + mins + s / 60, 1)


def missing_deep_dives(history, videos):
    """History entries for all deep dives among `videos` (YouTube API items) the history does not know."""
    known = {d.get("youtube_id") for d in history.get("deep_dives", [])}
    shorts = {v["video_id"]: v for v in history["videos"] if v.get("video_id")}
    entries = []
    for item in videos:
        snippet = item["snippet"]
        link = SHORT_LINK.search(snippet.get("description", ""))
        short = shorts.get(link.group(1)) if link else None
        if short is None or item["id"] in known:
            continue
        entries.append({
            "date": snippet["publishedAt"].replace("Z", "+00:00"),
            "title": snippet["title"],
            "subject": short["subject"],
            "aliases": short.get("aliases", []),
            "short_id": short["video_id"],
            "short_title": short["title"],
            "sources": re.findall(r"\(Wikipedia, CC BY-SA 4\.0\): (\S+)", snippet["description"]),
            "duration_min": _minutes(item.get("contentDetails", {}).get("duration")),
            "youtube_id": item["id"],
        })
    return sorted(entries, key=lambda e: e["date"])


def restore_lost_deep_dives(history):
    """Checks the 50 newest uploads of the channel and saves missing deep dives. Never raises."""
    try:
        from .youtube_uploader import get_client
        youtube = get_client()
        channel = youtube.channels().list(part="contentDetails", mine=True).execute()["items"][0]
        uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
        items = youtube.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50).execute()["items"]
        ids = [i["contentDetails"]["videoId"] for i in items]
        videos = youtube.videos().list(part="snippet,contentDetails", id=",".join(ids), maxResults=50).execute()["items"]
        entries = missing_deep_dives(history, videos)
        for entry in entries:
            print(f"[repair] Deep dive was missing in the history: {entry['title']} ({entry['youtube_id']})")
        if entries:
            history["deep_dives"] = sorted(history.get("deep_dives", []) + entries, key=lambda e: e["date"])
            save_history(history)
        else:
            print("[repair] All deep dives are in the history")
    except Exception as exc:  # noqa: BLE001
        print(f"[repair] Skipped ({exc})")

"""Background text about an animal from Wikipedia - the only allowed source of facts."""

import re

import requests

WIKI = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "AnimalShortsBot/1.0"}
DROP = ("see also", "references", "notes", "external links", "further reading", "taxonomy", "etymology", "citations",
        "bibliography", "in popular culture", "gallery", "sources")


def fetch_article(title, max_chars=22000):
    """{"title", "url", "text"} or None"""
    r = requests.get(WIKI, params={"action": "query", "format": "json", "formatversion": 2, "prop": "extracts|info",
                                   "explaintext": 1, "inprop": "url", "redirects": 1, "titles": title}, headers=HEADERS, timeout=30)
    r.raise_for_status()
    page = (r.json().get("query", {}).get("pages") or [{}])[0]
    text = page.get("extract") or ""
    kept, skip = [], False
    for line in text.split("\n"):
        m = re.match(r"^(=+)\s*(.*?)\s*=+$", line.strip())
        if m:
            if len(m.group(1)) == 2:
                skip = m.group(2).lower() in DROP
        elif not skip and line.strip():
            kept.append(line.strip())
    text = "\n".join(kept)
    if len(text.split()) < 400:
        return None
    return {"title": page["title"], "url": page.get("fullurl", ""), "text": text[:max_chars]}

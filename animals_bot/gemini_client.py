"""Small Gemini client (free tier) for text, pictures and finished videos.

strong=True asks the best full "flash" model first (scripts, fact checks, final judgement),
otherwise the light models come first, so the daily free quota lasts.
"""

import base64
import json
import os
import re
import time

import requests

API = "https://generativelanguage.googleapis.com/v1beta"
EXCLUDED = ("image", "tts", "audio", "live", "embedding", "robotics", "computer-use", "native", "gemma")
_models = None
_dead = set()
_slow = {}


def _key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is missing")
    return key


def _list_models():
    global _models
    if _models is None:
        found = []
        try:
            r = requests.get(f"{API}/models", params={"key": _key(), "pageSize": 1000}, timeout=30)
            r.raise_for_status()
            for m in r.json().get("models", []):
                name = m["name"].replace("models/", "")
                if ("generateContent" in m.get("supportedGenerationMethods", []) and name.startswith("gemini-")
                        and "flash" in name and not any(w in name for w in EXCLUDED)):
                    found.append(name)
        except requests.RequestException as exc:
            print(f"[llm] model list failed ({exc.__class__.__name__})")
        _models = found or ["gemini-flash-latest", "gemini-flash-lite-latest"]
    return _models


def _ordered(strong):
    def rank(n):
        version = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        return ("lite" in n) == strong, "preview" in n or "exp" in n, -(float(version.group(1)) if version else 0), len(n)
    models = sorted(_list_models(), key=rank)
    return [m for m in models if m not in _dead] or models


def _parse(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])


def ask_json(prompt, system=None, temperature=0.7, media=(), strong=False, timeout=150, list_key=None):
    """media: list of (mime_type, bytes), announced in the prompt by their order."""
    parts = [{"inlineData": {"mimeType": m, "data": base64.b64encode(b).decode()}} if m != "text" else {"text": b} for m, b in media]
    body = {"contents": [{"role": "user", "parts": parts + [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    last = "no model"
    for model in _ordered(strong)[:8]:
        for attempt in range(3):
            try:
                r = requests.post(f"{API}/models/{model}:generateContent", params={"key": _key()}, json=body, timeout=(10, timeout))
                if r.status_code != 200:
                    last = f"{model}: HTTP {r.status_code}"
                    if r.status_code >= 500 and attempt < 2:
                        time.sleep(8 + 12 * attempt)     # overloaded: waiting beats a weaker model
                        continue
                    if r.status_code >= 500:
                        break                              # busy now, may work again for the next question
                    print(f"[llm] {last}, next model")
                    _dead.add(model)
                    break
                cand = r.json()["candidates"][0]["content"]["parts"]
                result = _parse("".join(p.get("text", "") for p in cand if not p.get("thought")))
                if isinstance(result, list):          # some models drop the outer object
                    first = result[0] if len(result) == 1 and isinstance(result[0], dict) else None
                    result = first if first and (not list_key or list_key in first) else {list_key: result} if list_key else first
                if not isinstance(result, dict):
                    raise ValueError("not an object")
                result["_model"] = model
                time.sleep(3)
                return result
            except (KeyError, IndexError, ValueError) as exc:
                last = f"{model}: unusable answer ({exc.__class__.__name__}: {str(exc)[:80]})"
            except requests.RequestException as exc:
                # never print the exception itself: its text contains the address with the key
                last = f"{model}: {exc.__class__.__name__}"
                _slow[model] = _slow.get(model, 0) + 1
                if _slow[model] >= 2:
                    _dead.add(model)
                break
        print(f"[llm] {last}")
    raise RuntimeError(f"All models failed, last: {last}")

"""Minimal Gemini API client (free tier).

Model names change over time, so instead of hard-coding one model this client
asks the API which models exist and picks the best available "flash" model.
That keeps the bot running when Google retires older models.
"""

import json
import os
import re
import time

import requests

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
EXCLUDED_WORDS = ("image", "tts", "audio", "live", "embedding", "vision", "robotics", "computer-use", "native")

_cached_models = None
_exhausted = set()   # models that failed (quota, timeout, error) during this run -> skipped afterwards
_working = None      # last model that answered -> tried first next time (saves minutes per run)
STATE_FILE = __import__("pathlib").Path(__file__).resolve().parent.parent / "data" / "bot_state.json"


def _remembered_model():
    """Model that worked in the previous run (stored in data/bot_state.json)."""
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get("llm_working_model")
    except (OSError, ValueError):
        return None


def _remember_model(model):
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
        if state.get("llm_working_model") != model:
            state["llm_working_model"] = model
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is missing (GitHub secret not set).")
    return key


def _version_of(name):
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
    return float(m.group(1)) if m else 0.0


def list_candidate_models():
    """Return usable text models, best first."""
    global _cached_models
    if _cached_models is not None:
        return _cached_models

    override = os.environ.get("GEMINI_MODEL", "").strip()
    models = []
    try:
        url = f"{API_ROOT}/models"
        params = {"key": _api_key(), "pageSize": 1000}
        resp = requests.get(url, params=params, timeout=30)
        resp.raise_for_status()
        for m in resp.json().get("models", []):
            name = m.get("name", "").replace("models/", "")
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" not in methods or not name.startswith("gemini-"):
                continue
            if "flash" not in name or any(w in name for w in EXCLUDED_WORDS):
                continue
            models.append(name)
    except Exception as exc:  # noqa: BLE001
        print(f"[llm] Could not list models ({exc}); using built-in fallbacks.")

    def rank(name):
        unstable = ("preview" in name) or ("exp" in name)
        lite = "lite" in name
        # stable before preview, full flash before lite, newer before older
        return (unstable, lite, -_version_of(name), len(name))

    models = sorted(set(models), key=rank)
    fallbacks = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
    ordered = ([override] if override else []) + models + [f for f in fallbacks if f not in models]
    _cached_models = ordered
    print(f"[llm] Model candidates: {ordered[:6]}")
    return ordered


def _extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        if start < 0:
            raise
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[start:end + 1])


def generate_json(prompt, system=None, temperature=0.9, timeout=45):
    """Send a prompt and return the parsed JSON answer. Tries several models."""
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
        "safetySettings": [
            {"category": c, "threshold": "BLOCK_ONLY_HIGH"}
            for c in (
                "HARM_CATEGORY_HARASSMENT",
                "HARM_CATEGORY_HATE_SPEECH",
                "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                "HARM_CATEGORY_DANGEROUS_CONTENT",
            )
        ],
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}

    global _working
    last_error = None
    if _working is None:
        _working = _remembered_model()
    ordered = list_candidate_models()
    if _working and _working in ordered:
        ordered = [_working] + [m for m in ordered if m != _working]
    candidates = [m for m in ordered if m not in _exhausted] or ordered
    for model in candidates:
        for attempt in range(2):
            started = time.time()
            try:
                resp = requests.post(
                    f"{API_ROOT}/models/{model}:generateContent",
                    params={"key": _api_key()},
                    json=body,
                    timeout=(10, timeout),
                )
                if resp.status_code == 429:
                    # free-tier quota of this model used up -> do not wait, use the next model
                    last_error = f"{model}: HTTP 429 (quota)"
                    print(f"[llm] {model}: quota reached, switching model")
                    _exhausted.add(model)
                    break
                if resp.status_code in (500, 502, 503, 504):
                    last_error = f"{model}: HTTP {resp.status_code}"
                    if attempt == 0:
                        print(f"[llm] {model}: HTTP {resp.status_code} (overloaded), one more try")
                        time.sleep(4)
                        continue
                    print(f"[llm] {model}: still overloaded, switching model")
                    _exhausted.add(model)
                    break
                if resp.status_code >= 400:
                    # 400/403/404: model retired or not available on the free tier -> never retry it
                    last_error = f"{model}: HTTP {resp.status_code}"
                    print(f"[llm] {model}: not usable (HTTP {resp.status_code}), switching model")
                    _exhausted.add(model)
                    break
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                result = _extract_json(text)
                print(f"[llm] {model} answered in {time.time() - started:.0f}s")
                if _working != model:
                    _remember_model(model)
                _working = model
                return result
            except (KeyError, IndexError, json.JSONDecodeError) as exc:
                last_error = f"{model}: unusable answer ({exc})"
                print(f"[llm] {last_error}")
                time.sleep(1)
                continue
            except requests.Timeout:
                last_error = f"{model}: too slow"
                print(f"[llm] {model}: no answer within {timeout}s, switching model")
                _exhausted.add(model)
                break
            except requests.RequestException as exc:
                last_error = f"{model}: {exc}"
                print(f"[llm] {model}: network problem ({exc.__class__.__name__})")
                time.sleep(3)
                continue
        if _working == model and model in _exhausted:
            _working = None
    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")

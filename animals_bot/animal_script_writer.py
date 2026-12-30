"""Topic ideas, script, editor pass and fact check."""

import json
import re

from . import animal_config as cfg
from .gemini_client import ask_json

SYSTEM = """You write narration for a premium wildlife Shorts channel. Your voice: a clever friend who loves animals,
dry humour, concrete, never childish and never like an encyclopedia. You write for the ear: short, varied sentences,
everyday words, contractions. One idea per video, told as a tiny story with a question that is only answered late.
Rules:
- Only facts from the source text. Never invent numbers, places or studies. Do not turn "may" into "does".
- Say WHAT happens and HOW it works, with pictures in words ("as heavy as a car"), instead of praising.
- Forbidden: "Did you know", "Meet the", "nature's", "incredible", "amazing", "fascinating", "truly", "secret weapon",
  "little did", "in the wild world of", "believe it or not", "but here's the thing", "it's not just X, it's Y",
  rows of adjectives, exclamation marks, emojis, hashtags, calls to like or subscribe.
- Spell out numbers and units as words.

Example of the tone and craft (other animal, do not reuse its content):
"This octopus could swim away. It would rather walk. / Swimming is a bad deal for it, and the reason sits in its chest. /
An octopus has three hearts. Two push blood through the gills. / The third one does the rest of the body, and it has a flaw. /
The moment the animal starts swimming, that third heart stops beating. / So every quick escape leaves it running on
reserve. / Crawling keeps all three going, which is why it creeps along the seabed on eight arms. / Three hearts, and it
still gets tired from one short swim. / Suddenly my excuse for skipping the gym sounds scientific."
Notice: concrete, one chain of cause and effect, each line makes you want the next, a small joke at the end."""

SHAPE = """{"title": "max 55 characters, names the animal, honest and curious, no emojis",
"hook_text": "2 to 5 words shown on screen in the first two seconds, different wording than scene 1",
"scenes": [{"narration": "...", "clips": [0]}],
"description": "2 plain sentences", "tags": ["8 to 12 lowercase tags"]}"""

RULES = f"""Total {cfg.MIN_WORDS} to {cfg.MAX_WORDS} words in 7 to 11 scenes, every scene 8 to 18 words.
- Scene 1 is the hook: at most eleven words, names the animal or shows its strangest fact, opens a question in the
  viewer's head. No greeting, no scene-setting.
- Every following scene adds something new. The best detail comes in the last third.
- Last scene: a short dry punchline or a thought that sticks; it may lead back to the first sentence. If a question
  to the viewer fits naturally, use one of at most nine words, otherwise none.
- "clips": one or two clip numbers for the scene. What we see must match what is said: do not speak about jumping over
  a sleeping animal. Never use a clip in two neighbouring scenes and no clip more than twice in the whole
  video. Scenes with twelve or more words get two different clips. Strongest clip first. If no clip shows a claim, phrase the line so that the available picture still fits."""


def words(script):
    return len(re.findall(r"[A-Za-z0-9']+", " ".join(s["narration"] for s in script["scenes"])))


def propose_topics(category, used):
    used_text = "\n".join(f"- {u}" for u in used[-400:]) or "- (none yet)"
    data = ask_json(f"""Plan ideas for a wildlife Shorts channel. Category: {category['label']} - {category['brief']}

Give 8 ideas. For each: one specific animal of which free stock video sites (Pixabay) certainly have MANY real clips
(think of lion, tiger, elephant, giraffe, zebra, bear, wolf, fox, squirrel, hedgehog, deer, horse, cow, goat,
sheep, pig, cat, dog, rabbit, seal, penguin, swan, duck, goose, crow, owl, eagle, stork, flamingo, pelican, parrot, hummingbird, chicken,
turtle, crocodile, frog, snail, butterfly, dragonfly, spider, ant, bee, ladybug, monkey, gorilla, lemur, meerkat,
octopus, jellyfish, clownfish, sea turtle, shark, ray, seahorse, starfish, crab - eight DIFFERENT ones; no rare species), and one precise surprising
angle that is well documented on the animal's English Wikipedia page. The angle must be something most adults do not know.

Already used (no repeats of the same animal):
{used_text}

Return JSON: {{"topics": [{{"animal": "exact common name", "wikipedia_title": "article title",
"angle": "one sentence with the concrete surprising fact",
"search_queries": ["stock video search, 1-2 words", "alternative name", "animal + typical action"]}}]}}""",
                    temperature=1.0, list_key="topics")
    return [t for t in data.get("topics", []) if isinstance(t, dict) and t.get("animal") and t.get("angle") and t.get("search_queries")]


def _problem(script, clips):
    scenes = script.get("scenes")
    if not isinstance(scenes, list) or not 6 <= len(scenes) <= 13:
        return "needs 7 to 11 scenes"
    for s in scenes:
        if not isinstance(s, dict) or not str(s.get("narration", "")).strip():
            return "every scene needs narration"
        ids = s.get("clips")
        if not isinstance(ids, list) or not ids or any(not str(i).isdigit() or int(i) >= len(clips) for i in ids):
            return "every scene needs valid clip numbers"
        s["clips"] = [int(i) for i in ids][:2]
        s["narration"] = " ".join(str(s["narration"]).split())
    if len(scenes[0]["narration"].split()) > 13:
        return "scene 1 must have at most eleven words"
    order = [c for s in scenes for c in s["clips"]]
    if any(a == b for a, b in zip(order, order[1:])):
        return "the same clip is used twice in a row"
    if max(order.count(c) for c in order) > cfg.MAX_CLIP_USES:
        return f"clip {max(order, key=order.count)} is used too often, at most {cfg.MAX_CLIP_USES} times"
    n = words(script)
    if not cfg.MIN_WORDS - 3 <= n <= cfg.MAX_WORDS + 5:
        return f"has {n} words, must have {cfg.MIN_WORDS} to {cfg.MAX_WORDS}"
    if not script.get("title") or not script.get("hook_text"):
        return "title or hook_text missing"
    return ""


def write_script(category, topic, article, clips, feedback=""):
    clip_list = "\n".join(f"{i}: {c['action']} (quality {c['quality']:.0f}, {c['duration']}s)" for i, c in enumerate(clips))
    script, problem = None, feedback
    for _ in range(5):
        draft = ask_json(f"""Write one Short. Category: {category['label']} - {category['brief']}
Animal: {topic['animal']}. Angle: {topic['angle']}
If the source does not support the angle, take the most surprising supported fact close to it.

{RULES}
{('Fix this problem of the previous version: ' + problem) if problem else ''}

AVAILABLE CLIPS (all show the {topic['animal']}):
{clip_list}

SOURCE TEXT:
{article['text']}

Return JSON: {SHAPE}""", system=SYSTEM, temperature=0.9, strong=True)
        problem = _problem(draft, clips)
        print(f"[writer] draft by {draft.get('_model')}")
        if not problem:
            script = draft
            break
        print(f"[writer] draft rejected: {problem}")
    if script is None:
        raise RuntimeError(f"no valid script ({problem})")

    for role, instruction, temperature in (
        ("editor", "You are a merciless script editor. Improve this Short: sharpen the first sentence, remove every line that "
         "only repeats, praises or fills, make transitions logical, make it sound spoken, make the ending land. Keep it if it is "
         "already good. Same rules, same facts, check the clip match of every scene.", 0.6),
        ("fact-check", "You are a strict fact checker. Compare every sentence with the source text. Correct each number, cause, "
         "comparison or generalisation that the source does not support, also exaggerations such as 'every', 'only', 'never'. "
         "Change nothing else, keep the style and the length.", 0.1)):
        checked, problem = None, ""
        for _ in range(3):
            checked = ask_json(f"""{instruction}
{('Your previous answer broke a rule: ' + problem) if problem else ''}

RULES:
{RULES}

CLIPS:
{clip_list}

SOURCE TEXT:
{article['text']}

SCRIPT:
{json.dumps({k: v for k, v in script.items() if k != '_model'}, ensure_ascii=False)}

Return JSON in the same shape, plus "changes": ["what you changed and why"]: {SHAPE}""",
                               system=SYSTEM, temperature=temperature, strong=True)
            problem = _problem(checked, clips)
            if not problem:
                break
        if problem:
            if role == "fact-check":
                raise RuntimeError(f"fact check unusable ({problem})")
            print(f"[writer] editor version ignored: {problem}")
            continue
        print(f"[writer] {role} ({checked.get('_model')}): {checked.get('changes')}")
        script = checked
    script["title"] = re.sub(r"[#<>]", "", str(script["title"])).strip()[:90]
    print(f"[writer] '{script['title']}' ({words(script)} words)")
    return script

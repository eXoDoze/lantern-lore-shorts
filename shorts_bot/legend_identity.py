"""Recognises the same legend under different names.

"The Owlman of Mawnan" and "The Owlman of Cornwall" are one legend, "The Beast of Busco" and
"The Beast of Bray Road" are two. Two steps:
  1. a name comparison that ignores filler words, generic creature words and regions,
  2. a question to the language model for names that share no word at all
     (Flatwoods Monster = Braxton County Monster).
"""

import re
import unicodedata

from .llm_gemini_client import generate_json

# Names that mean the same legend but share no telling word
KNOWN_ALIASES = [("flatwoods monster", "braxton county monster")]

FILLER = set("""the a an and or of in on at from near to for by with its his her s
legend legends curse cursing mystery riddle secret tale tales story warning folklore haunting haunted incident
encounter sighting sightings enigma case myth lost old great strange""".split())
# Words that many different legends share: alone they never prove that two legends are the same
GENERIC = set("""monster beast creature ghost ghosts spirit spirits phantom demon devil witch witches serpent worm
dragon snake dog hound cat bird horse ape man men woman women lady girl boy child children people baby bride
giant goblin goblins fairy vampire werewolf mermaid army ship ships train coach carriage hitchhiker light lights
fire orb orbs footprints footsteps knock whistling wailing screaming weeping crying whispering echoing
invisible vanishing vanished headless black white red blue green grey gray silver gold golden dark
cave caves mine mines tunnel bridge road highway house castle fort hotel inn lighthouse prison penitentiary asylum
hospital church cemetery graveyard forest woods wood lake river creek stream sea ocean island islands isle isles
mountain mountains hill hills ridge valley gorge hollow swamp marsh desert bay cove canyon falls county town village
north south east west northern southern eastern western""".split())
REGIONS = set("""alabama alaska arizona arkansas california carolina carolinas colorado connecticut dakota delaware
florida georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan
minnesota mississippi missouri montana nebraska nevada hampshire jersey mexico york ohio oklahoma oregon
pennsylvania tennessee texas utah vermont virginia washington wisconsin wyoming appalachia appalachian ozark ozarks
america american africa african asia asian europe european australia australian canada canadian england english
britain british scotland scottish wales welsh ireland irish france french germany german spain spanish italy italian
norway norwegian sweden swedish iceland icelandic finland finnish denmark danish scandinavia scandinavian russia
russian poland polish romania romanian transylvania greece greek turkey turkish persia persian iran india indian
china chinese japan japanese korea korean java indonesia philippines philippine brazil brazilian argentina chile
peru colombia venezuela dominican caribbean cajun alps alpine cornwall devon kent orkney shetland amazon
antarctic antarctica arctic atlantic pacific""".split())


def _words(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"'s\b", "", text)
    return re.findall(r"[a-z0-9]+", text)


def _signature(name):
    """(telling words, generic words). 'The Owlman of Mawnan' -> ({'owlman'}, set())"""
    words = _words(name)
    # drop framing such as "The Legend of the ...", "The Curse of the ..."
    while words and words[0] in FILLER:
        words.pop(0)
    head = words
    for i, w in enumerate(words):
        if w in ("of", "in", "at", "from", "near", "on") and i > 0:
            head = words[:i]
            break
    telling = {w for w in head if w not in FILLER | GENERIC | REGIONS}
    if telling:
        return telling, set()
    # "Beast of Busco": only the place tells which beast it is
    return {w for w in words if w not in FILLER | GENERIC | REGIONS}, {w for w in head if w in GENERIC}


def _canonical(name):
    joined = " ".join(_words(name))
    for main, *others in KNOWN_ALIASES:
        for other in others:
            joined = joined.replace(other, main)
    return joined


def same_legend(name_a, name_b):
    name_a, name_b = _canonical(name_a), _canonical(name_b)
    if name_a == name_b:
        return bool(name_a)
    (telling_a, generic_a), (telling_b, generic_b) = _signature(name_a), _signature(name_b)
    if not telling_a or not telling_b:
        return False
    if generic_a and generic_b and not generic_a & generic_b:
        return False
    return len(telling_a & telling_b) / min(len(telling_a), len(telling_b)) >= 0.6


def is_fiction(video):
    return bool(video.get("fiction")) or video.get("series") == "campfire_tales"


def names_of(video):
    """All names under which a published video's legend is known."""
    return [n for n in [video.get("subject", ""), *(video.get("aliases") or [])] if n]


def is_known(names, videos):
    return any(same_legend(a, b) for v in videos for b in names_of(v) for a in names)


def unique_legends(videos):
    """Keeps the first video of every legend (fiction is always unique)."""
    kept = []
    for v in videos:
        if is_fiction(v) or not is_known(names_of(v), [k for k in kept if not is_fiction(k)]):
            kept.append(v)
    return kept


def ask_which_are_known(candidates, published):
    """Asks the model which candidates were already told under another name -> set of candidate indexes.
    candidates / published: lists of descriptive strings. If the model fails, only step 1 counts."""
    if not candidates or not published:
        return set()
    new = "\n".join(f"{i}: {c}" for i, c in enumerate(candidates))
    old = "\n".join(f"- {p}" for p in published[-1500:])
    try:
        answer = generate_json(f"""A folklore channel must never tell the same legend twice, not even under another name.

ALREADY PUBLISHED:
{old}

NEW CANDIDATES:
{new}

Which candidates are the SAME legend, creature, event or haunted place as a published one, only with another
name, spelling, language or place name? Example: "The Owlman of Cornwall" is the same as "The Owlman of Mawnan",
"The Braxton County Monster" is the same as "The Flatwoods Monster".
Merely similar legends (two different lake monsters, two different phantom hitchhikers) are NOT the same.
Return JSON: {{"same": [{{"candidate": number, "published": "name of the published one"}}]}}""", temperature=0.0)
        found = set()
        for item in (answer.get("same") or []) if isinstance(answer, dict) else []:
            number = str(item.get("candidate", "")) if isinstance(item, dict) else ""
            if number.isdigit() and int(number) < len(candidates):
                found.add(int(number))
                print(f"[topics] Already told: {candidates[int(number)][:70]} = {item.get('published')}")
        return found
    except Exception as exc:  # noqa: BLE001
        print(f"[topics] Same-legend check by the model skipped ({exc})")
        return set()

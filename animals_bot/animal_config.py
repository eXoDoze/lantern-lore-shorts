"""Central settings of the animal channel bot."""

CHANNEL_NAME = "Animals Are Amazing"

# ---------------------------------------------------------------- voice
KOKORO_VOICE = "af_heart"       # warm US female voice, clearly different from Lantern Lore
KOKORO_LANG = "en-us"
VOICE_SPEED = 1.06
EDGE_TTS_VOICE = "en-US-AvaNeural"
PAUSE_BETWEEN_SCENES = 0.16

# ---------------------------------------------------------------- length
MIN_WORDS, MAX_WORDS = 95, 125
MIN_SECONDS, MAX_SECONDS = 32.0, 55.0

# ---------------------------------------------------------------- quality gates
MIN_CLIPS = 5                   # different verified clips needed, otherwise the topic is dropped
MIN_CLIP_QUALITY = 6            # 1-10, judged from real frames of the clip
MIN_FINAL_SCORE = 7             # 1-10, judged on the finished video; below -> no upload
MAX_CLIP_USES = 2               # shots per clip within one video
MIN_GOOD_SECONDS = 2.6          # a clip must show the animal well framed for at least this long
MIN_CLIP_BRIGHTNESS = 40        # 0-255, darker clips look dead on a phone
MAX_SHOT_SECONDS = 3.8          # longer scenes are cut into two shots

DEFAULT_SHORTS_PER_DAY = 2

# color = BGR hex for the subtitle format (&HBBGGRR)
CATEGORIES = [
    {"key": "animal_facts", "label": "WILD FACTS", "color": "3CD2FF", "mood": "bright",
     "brief": "One surprising, verifiable thing a well-known animal does or has, and how it works."},
    {"key": "endangered", "label": "SAVE THEM", "color": "6EE07A", "mood": "calm",
     "brief": "An endangered animal: what makes it special, what threatens it, what is being done. Hopeful, never graphic."},
    {"key": "superpowers", "label": "ANIMAL SUPERPOWERS", "color": "3C9BFF", "mood": "bright",
     "brief": "A physical ability that sounds impossible: strength, speed, senses, regeneration, camouflage."},
    {"key": "deep_sea", "label": "OCEAN SECRETS", "color": "FFC84A", "mood": "calm",
     "brief": "Sea animals of reef, open ocean or deep sea with strange bodies or behaviour. Must be filmable (jellyfish, octopus, rays, seahorses ...)."},
    {"key": "animal_parents", "label": "ANIMAL PARENTS", "color": "B48CFF", "mood": "calm",
     "brief": "How an animal raises, protects or teaches its young. Surprising and warm."},
    {"key": "myths_busted", "label": "MYTH BUSTED", "color": "5A5AFF", "mood": "bright",
     "brief": "A thing most people believe about an animal that is wrong, and what is really true."},
]

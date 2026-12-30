"""The finished video is watched and heard by the model once more before it may go online."""

import subprocess
from pathlib import Path

from .gemini_client import ask_json


def judge_video(video, animal, script, work_dir):
    small = Path(work_dir) / "judge.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf", "scale=432:-2,fps=12", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k", str(small)], check=True)
    text = "\n".join(f"{i}: {s['narration']}" for i, s in enumerate(script["scenes"]))
    verdict = ask_json(f"""Watch and listen to this vertical wildlife Short about: {animal}. You are the last quality check of a
channel that would rather publish nothing than something mediocre. You are known for finding faults. First write down every
fault with its second, then give five separate scores from 1 to 10. Anchors: 10 = could run on a big wildlife channel,
7 = good, 5 = average automatic video, 3 = viewers swipe away.
Narration:
{text}

- picture: always the right animal, head in frame, sharp, bright, varied shots, no shot shown again and again
- match: what is said fits what is seen
- story: strong first sentence, every line adds something, logical chain, good ending, no empty phrases
- voice: natural, clear, right pronunciation, music pleasant and quiet enough
- design: captions readable and in time with the voice, they never hide the animal's face for long
Return JSON: {{"faults": ["second: fault"], "wrong_animal": false,
"scores": {{"picture": 1, "match": 1, "story": 1, "voice": 1, "design": 1}}}}""",
                       temperature=0.2, media=[("video/mp4", small.read_bytes())], strong=True, timeout=200)
    values = [float(v) for v in (verdict.get("scores") or {}).values() if isinstance(v, (int, float))]
    # the weakest part decides: beautiful pictures do not save a boring text
    verdict["score"] = min(values) if len(values) == 5 and not verdict.get("wrong_animal") else 0
    return verdict

"""The finished video is watched and heard by the model once more before it may go online."""

import subprocess
from pathlib import Path

from .gemini_client import ask_json


def judge_video(video, animal, script, work_dir):
    small = Path(work_dir) / "judge.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-vf", "scale=432:-2,fps=12", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k", str(small)], check=True)
    text = "\n".join(f"{i}: {s['narration']}" for i, s in enumerate(script["scenes"]))
    return ask_json(f"""Watch and listen to this vertical wildlife Short about: {animal}. You are the last quality check of a
channel that would rather publish nothing than something mediocre. Judge honestly, most videos deserve 5 to 7.
Narration:
{text}

Check: always the right animal and never cut off or out of frame? Do picture and words fit? Repeated or boring shots?
Voice natural, clear, no mispronounced words? Music pleasant and quiet enough? Captions readable? Strong first two seconds?
Return JSON: {{"score": 1-10, "wrong_animal": false, "problems": ["second and problem"], "strengths": ["..."]}}""",
                    temperature=0.2, media=[("video/mp4", small.read_bytes())], strong=True, timeout=180)

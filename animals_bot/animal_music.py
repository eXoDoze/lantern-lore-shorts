"""Original background music made from scratch (plucked chords, soft bass, light shaker) - no copyright claims."""

import random
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
PROGRESSIONS = {"bright": [[0, 4, 7], [7, 11, 14], [9, 12, 16], [5, 9, 12]],
                "calm": [[9, 12, 16], [5, 9, 12], [0, 4, 7], [7, 11, 14]]}


def _freq(semitone, root):
    return root * 2 ** (semitone / 12)


def _pluck(freq, seconds, soft):
    t = np.arange(int(seconds * SR)) / SR
    tone = sum(a * np.sin(2 * np.pi * freq * k * t) * np.exp(-t * d) for k, a, d in
               ((1, 1.0, 3.5), (2, 0.35, 6.0), (3, 0.0 if soft else 0.18, 9.0), (4, 0.06, 14.0)))
    return tone * np.minimum(1, t / 0.006)


def make_music(duration, mood, work_dir):
    rng = np.random.default_rng()
    bpm = random.randint(104, 116) if mood == "bright" else random.randint(76, 86)
    root = random.choice([220.0, 246.94, 261.63, 196.0])
    step = 60 / bpm / 2
    total = np.zeros(int((duration + 3) * SR))
    soft = mood == "calm"
    pattern = [0, 2, 1, 2, 0, 2, 1, 2] if not soft else [0, None, 1, None, 2, None, 1, None]

    def add(sound, at, gain):
        i = int(at * SR)
        n = min(len(sound), len(total) - i)
        if n > 0:
            total[i:i + n] += sound[:n] * gain

    bar = 0
    while bar * 8 * step < duration:
        chord = PROGRESSIONS[mood][bar % 4]
        start = bar * 8 * step
        add(_pluck(_freq(chord[0] - 12, root), 8 * step, True), start, 0.5)
        for n, idx in enumerate(pattern):
            if idx is not None:
                add(_pluck(_freq(chord[idx] + (12 if n == 7 and not soft else 0), root), 1.4, soft), start + n * step, 0.32)
            if not soft and n % 2 == 1:
                noise = rng.normal(0, 1, int(0.05 * SR))
                add(np.diff(noise, prepend=0) * np.exp(-np.arange(len(noise)) / (0.012 * SR)), start + n * step, 0.03)
        bar += 1
    delay = int(0.27 * SR)
    total[delay:] += 0.22 * total[:-delay].copy()
    total = total[: int(duration * SR)]
    fade = int(1.2 * SR)
    total[-fade:] *= np.linspace(1, 0, fade)
    total = total / (np.max(np.abs(total)) or 1) * 0.8
    out = Path(work_dir) / "music.wav"
    sf.write(str(out), np.column_stack([total, np.roll(total, 180)]), SR)
    return out

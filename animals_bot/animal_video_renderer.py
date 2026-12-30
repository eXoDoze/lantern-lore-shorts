"""Cuts the verified clips to the narration: bright natural look, crop that follows the animal, word captions."""

import subprocess
from pathlib import Path

from . import animal_config as cfg

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
W, H, FPS = 1080, 1920, 30


def _run(cmd):
    subprocess.run(cmd, check=True)


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "default=nw=1:nk=1", str(path)],
                         check=True, capture_output=True, text=True).stdout.split()
    return int(out[0]), int(out[1]), float(out[2])


def plan_shots(script, timeline, total):
    """[(clip index, seconds)] - long scenes get two shots, so there is always something new to see."""
    starts = [next(t["start"] for t in timeline if t["scene"] == i) for i in range(len(script["scenes"]))]
    starts[0] = 0.0
    starts.append(total)
    shots = []
    for i, scene in enumerate(script["scenes"]):
        length = starts[i + 1] - starts[i]
        ids = scene["clips"]
        if length > cfg.MAX_SHOT_SECONDS or (len(ids) == 2 and length > 3.0):
            shots += [(ids[0], length / 2), (ids[-1], length / 2)]
        else:
            shots.append((ids[0], length))
    return shots


def _shot(clip, path, start, seconds, out):
    w, h, dur = _probe(path)
    crop_w = min(w, int(h * 9 / 16) // 2 * 2)
    crop_h = min(h, int(crop_w * 16 / 9) // 2 * 2)
    # the crop window glides with the animal between the three measured positions
    points = list(zip((0.15 * dur, 0.5 * dur, 0.85 * dur), clip["x"]))

    def centre(t):
        if t <= points[0][0]:
            return points[0][1]
        for (t0, x0), (t1, x1) in zip(points, points[1:]):
            if t <= t1:
                return x0 + (x1 - x0) * (t - t0) / (t1 - t0)
        return points[-1][1]

    def left(t):
        return min(max(centre(t) * w - crop_w / 2, 0), w - crop_w)
    a, b = left(start), left(min(start + seconds, dur))
    x = f"{a:.1f}+({b - a:.1f})*min(t/{seconds:.3f}\\,1)"
    vf = (f"crop={crop_w}:{crop_h}:x='{x}':y=(ih-oh)/2,scale={W}:{H}:flags=lanczos,fps={FPS},"
          "eq=saturation=1.12:contrast=1.04:brightness=0.01,unsharp=5:5:0.35,setsar=1")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-i", str(path), "-t", f"{seconds:.3f}", "-an", "-vf", vf,
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out)])


def _time(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _clean(text):
    return text.replace("{", "(").replace("}", ")").replace("\\", " ").strip()


def _captions(timeline, color):
    """Up to three words at a time, the spoken word is coloured."""
    lines = []
    for item in timeline:
        ws = item["text"].split()
        if not ws:
            continue
        weights = [len(w) + 1.5 + (2.5 if w[-1] in ",;:-" else 0) for w in ws]
        span, t, times = item["end"] - item["start"], item["start"], []
        for weight in weights:
            times.append(t)
            t += span * weight / sum(weights)
        times.append(item["end"])
        groups, cur = [], []
        for i, w in enumerate(ws):
            if cur and (len(cur) == 3 or len(" ".join(ws[j] for j in cur + [i])) > 17 or ws[cur[-1]][-1] in ",;:"):
                groups.append(cur)
                cur = []
            cur.append(i)
        groups.append(cur)
        for g in groups:
            for i in g:
                text = " ".join((f"{{\\c&H{color}&}}{_clean(ws[j])}{{\\c&HFFFFFF&}}" if j == i else _clean(ws[j])) for j in g)
                lines.append(f"Dialogue: 0,{_time(times[i])},{_time(times[i + 1])},Caption,,0,0,0,,{text}")
    return lines


def render(script, clips, paths, timeline, narration, music, duration, category, work_dir, out_path):
    work_dir = Path(work_dir)
    shots, uses, parts = plan_shots(script, timeline, duration), {}, []
    total_uses = {i: sum(1 for c, _ in shots if c == i) for i, _ in shots}
    for n, (idx, seconds) in enumerate(shots):
        dur = _probe(paths[idx])[2]
        k = uses.get(idx, 0)
        uses[idx] = k + 1
        # every use of a clip shows another part of it
        room = max(dur - seconds - 0.1, 0)
        start = room * (0.12 if total_uses[idx] == 1 else k / max(total_uses[idx] - 1, 1) * 0.9 + 0.03)
        part = work_dir / f"shot_{n:02d}.mp4"
        _shot(clips[idx], paths[idx], start, min(seconds, dur), part)
        got = _probe(part)[2]
        if got < seconds - 0.05:      # clip shorter than the shot: hold the last frame
            longer = work_dir / f"shot_{n:02d}_hold.mp4"
            _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(part), "-vf", f"tpad=stop_mode=clone:stop_duration={seconds - got:.3f}",
                  "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(longer)])
            part = longer
        parts.append(part)
    listing = work_dir / "shots.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")

    color = category["color"]
    style = "0,0,0,0,100,100"
    ass = work_dir / "captions.ass"
    ass.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Lilita One,96,&H00FFFFFF,&H00FFFFFF,&H00201810,&H80000000,{style},1,0,1,8,3,2,70,70,560,1
Style: Label,Lilita One,46,&H00201810,&H00201810,&H00{color},&H00{color},{style},2,0,3,14,0,8,60,60,170,1
Style: Hook,Lilita One,122,&H00FFFFFF,&H00FFFFFF,&H00201810,&H80000000,{style},1,0,1,11,4,8,70,70,330,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 1,{_time(0)},{_time(duration)},Label,,0,0,0,,{category['label']}
Dialogue: 2,{_time(0)},{_time(2.3)},Hook,,0,0,0,,{{\\fad(0,250)\\t(0,180,\\fscx106\\fscy106)}}{_clean(str(script['hook_text'])).upper()}
""" + "\n".join(_captions(timeline, color)) + "\n", encoding="utf-8")
    graph = (f"[0:v]ass='{ass.resolve()}':fontsdir='{FONT_DIR.resolve()}'[v];"
             "[1:a]aformat=channel_layouts=stereo,aresample=44100,asplit=2[voice][key];"
             "[2:a]volume=0.30[m];[m][key]sidechaincompress=threshold=0.05:ratio=4:attack=30:release=350[duck];"
             "[voice][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=9,aresample=44100[a]")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(narration), "-i", str(music),
          "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "medium",
          "-crf", "21", "-maxrate", "9M", "-bufsize", "18M", "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k",
          "-movflags", "+faststart", str(out_path)])
    return shots

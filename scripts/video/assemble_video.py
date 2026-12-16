#!/usr/bin/env python3
"""Assembles the walkthrough video from record_video.mjs's scenes and make_voice.py's clips.

    python3 scripts/video/assemble_video.py --rec <recorder out dir> --vo <voice dir> --out <film.mp4> [--keep]

For each scene: the off-camera intervals are removed (frame times re-based onto on-camera time), the frames become a
30 fps segment, and a title card goes before it. Each beat's voice clip is placed where the beat starts on camera;
the narration is also written as subtitles (an .srt beside the film, and burned into it). Writes beside --out:
<name>.srt, <name>.timeline.json (each beat's time in the film) and the film itself.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FPS = 30
CARD_SECONDS = 3.2
OPEN_SECONDS, CLOSE_SECONDS = 6.0, 6.5
LEAD = 0.35                     # voice starts this long after the beat begins on camera
PERSONAS = {
    "s0": "Relationship manager", "s1": "Relationship manager · Compliance officer",
    "s2": "Relationship manager", "s3": "Credit analyst · Credit officer",
    "s4": "Credit analyst · Credit officer · Relationship manager", "s5": "Credit officer · Credit analyst",
    "s6": "Credit operations · Board committee", "s7": "Credit officer · Credit administration · Treasury",
    "s8": "Credit officer · Portfolio manager", "s9": "Compliance officer",
}


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def on_camera(t, start, cuts):
    """Seconds of on-camera time between the scene start and t."""
    off = 0.0
    for a, b in cuts:
        if t <= a:
            break
        off += min(t, b) - a
    return max(0.0, t - start - off)


def scene_segment(sdir, scene, out_mp4):
    frames = [json.loads(l) for l in open(os.path.join(sdir, "frames.jsonl"))]
    frames.sort(key=lambda f: f["t"])
    start, end, cuts = scene["start"], scene["end"], sorted(scene["cuts"])
    taus = [on_camera(f["t"], start, cuts) for f in frames]
    total = on_camera(end, start, cuts)
    lines = []
    for i, f in enumerate(frames):
        nxt = taus[i + 1] if i + 1 < len(frames) else total
        d = max(0.0, nxt - (0.0 if i == 0 else taus[i]))   # the first frame also covers the time before it
        if d <= 0:
            continue
        lines.append(f"file '{os.path.join(sdir, 'frames', f['f'])}'\nduration {d:.4f}")
    lines.append(f"file '{os.path.join(sdir, 'frames', frames[-1]['f'])}'")
    lst = os.path.join(sdir, "concat.txt")
    open(lst, "w").write("\n".join(lines) + "\n")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst,
         "-vf", f"fps={FPS},scale=1920:1080:flags=lanczos,format=yuv420p", "-t", f"{total:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), out_mp4])
    return total, {b["id"]: on_camera(b["t0"], start, cuts) for b in scene["beats"]}


def card_segment(png, seconds, out_mp4):
    fade = 0.45
    run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", png, "-t", f"{seconds:.3f}",
         "-vf", f"fade=t=in:st=0:d={fade},fade=t=out:st={seconds - fade:.3f}:d={fade},format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), out_mp4])
    return seconds


def chunks(text, limit=96):
    """The beat's text as subtitle chunks: sentences, long ones split at a comma or a colon."""
    out = []
    for s in re.split(r"(?<=[.!?])\s+", text.strip()):
        while len(s) > limit:
            cut = max(s.rfind(", ", 0, limit), s.rfind(": ", 0, limit))
            if cut < 30:
                cut = s.rfind(" ", 0, limit)
            out.append(s[:cut + 1].strip())
            s = s[cut + 1:].strip()
        if s:
            out.append(s)
    return out


def wrap(s, width=58):
    if len(s) <= width:
        return s
    words, best = s.split(), None
    for i in range(1, len(s.split())):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, a, b)
    return f"{best[1]}\n{best[2]}"


def ts(t, sep=","):
    h, r = divmod(max(0.0, t), 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}{sep}{int(round((s - int(s)) * 1000)):03d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rec", required=True)
    ap.add_argument("--vo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    beats_doc = json.load(open(os.path.join(HERE, "beats.json")))
    text = {b["id"]: b["text"] for s in beats_doc["scenes"] for b in s["beats"]}
    work = os.path.join(a.rec, "_assemble")
    os.makedirs(work, exist_ok=True)

    scenes = [s for s in beats_doc["scenes"] if os.path.exists(os.path.join(a.rec, s["id"], "scene.json"))]
    n = len(beats_doc["scenes"])
    cards = [{"name": "open", "logo": True, "big": True, "kicker": "Helix · wholesale credit",
              "title": "From first contact to a monitored loan",
              "sub": "Kestrel Auto Forgings Pvt Ltd · ₹150 crore term loan · one case, end to end",
              "foot": "AI assists · people decide · every figure computed"}]
    for i, s in enumerate(beats_doc["scenes"]):
        cards.append({"name": s["id"], "kicker": f"Chapter {i + 1} of {n}", "title": s["title"], "sub": PERSONAS.get(s["id"], "")})
    cards.append({"name": "close", "logo": True, "big": True, "title": "AI where it helps. People where it matters.",
                  "sub": "Every figure computed, every decision on the record.",
                  "lanes": [["#8b5cf6", "AI drafts and reads"], ["#22c55e", "People decide"], ["#3b82f6", "Engines compute"]]})
    json.dump(cards, open(os.path.join(work, "cards.json"), "w"), ensure_ascii=False)
    subprocess.run(["node", os.path.join(HERE, "render_cards.mjs"), os.path.join(work, "cards.json"), os.path.join(work, "cards")], check=True)

    parts, timeline, t = [], [], 0.0
    p = os.path.join(work, "open.mp4"); t += card_segment(os.path.join(work, "cards", "open.png"), OPEN_SECONDS, p); parts.append(p)
    for s in scenes:
        scene = json.load(open(os.path.join(a.rec, s["id"], "scene.json")))
        p = os.path.join(work, f"card_{s['id']}.mp4")
        t += card_segment(os.path.join(work, "cards", f"{s['id']}.png"), CARD_SECONDS, p); parts.append(p)
        p = os.path.join(work, f"seg_{s['id']}.mp4")
        length, beat_at = scene_segment(os.path.join(a.rec, s["id"]), scene, p)
        for bid, tau in beat_at.items():
            timeline.append({"beat": bid, "scene": s["id"], "at": round(t + tau + LEAD, 3)})
        print(f"{s['id']}: {length:.1f}s on camera")
        t += length; parts.append(p)
    p = os.path.join(work, "close.mp4"); t += card_segment(os.path.join(work, "cards", "close.png"), CLOSE_SECONDS, p); parts.append(p)
    total = t

    # The voice: every clip at its beat, on one track.
    rate = None
    track = None
    for e in timeline:
        with wave.open(os.path.join(a.vo, f"{e['beat']}.wav")) as w:
            rate = rate or w.getframerate()
            if track is None:
                track = np.zeros(int((total + 1) * rate), dtype=np.int32)
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        i = int(e["at"] * rate)
        track[i:i + len(pcm)] += pcm[: max(0, len(track) - i)]
        e["seconds"] = round(len(pcm) / rate, 3)
    voice = os.path.join(work, "voice.wav")
    with wave.open(voice, "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.clip(track, -32768, 32767).astype(np.int16).tobytes())

    # Subtitles: each beat's chunks share its clip's time in proportion to their length.
    subs = []
    for e in timeline:
        cs = chunks(text[e["beat"]])
        weights = [len(c) + 12 for c in cs]
        at = e["at"]
        for c, wgt in zip(cs, weights):
            d = e["seconds"] * wgt / sum(weights)
            subs.append((at, at + d - 0.05, wrap(c)))
            at += d
    base = os.path.splitext(a.out)[0]
    with open(base + ".srt", "w") as f:
        for i, (x, y, c) in enumerate(subs, 1):
            f.write(f"{i}\n{ts(x)} --> {ts(y)}\n{c}\n\n")
    ass = os.path.join(work, "subs.ass")
    with open(ass, "w") as f:
        f.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 2\n\n[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
                "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Sub,Inter,40,&H00FFFFFF,&H00FFFFFF,&H64101820,&H64101820,0,0,0,0,100,100,0,0,3,14,0,2,120,120,44,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
        for x, y, c in subs:
            f.write(f"Dialogue: 0,{ts(x, '.')[:-1]},{ts(y, '.')[:-1]},Sub,,0,0,0,,{c.replace(chr(10), chr(92) + 'N')}\n")
    json.dump({"total": round(total, 3), "beats": timeline}, open(base + ".timeline.json", "w"), indent=1)

    lst = os.path.join(work, "parts.txt")
    open(lst, "w").write("".join(f"file '{x}'\n" for x in parts))
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-i", voice,
         "-vf", f"ass={ass}", "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "medium", "-crf", "21",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
         "-t", f"{total:.3f}", "-movflags", "+faststart", a.out])
    print(f"{a.out}: {total / 60:.1f} min, {len(timeline)} beats, {len(subs)} subtitles")
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Voice every beat of scripts/video/beats.json with Piper (offline neural TTS).

    python3 scripts/video/make_voice.py --model <voice.onnx> --out <dir> [--length-scale 1.0]

Writes <out>/<beat id>.wav and <out>/durations.json ({beat id: seconds}). The spoken text applies SAY (how to
pronounce acronyms); the subtitles keep the written text.
"""
import argparse
import json
import os
import re
import subprocess
import wave

HERE = os.path.dirname(os.path.abspath(__file__))

SAY = [
    (r"\bKYC\b", "K Y C"), (r"\bCIN\b", "C I N"), (r"\bCAD\b", "C A D"), (r"\bGST\b", "G S T"),
    (r"\bAI\b", "A I"), (r"\bFinExtract\b", "Fin Extract"), (r"\bChakan\b", "Chaakan"),
    (r"\bthree-sixty\b", "three sixty"), (r"\bPAN\b", "pan"),
]


def spoken(text):
    for pat, rep in SAY:
        text = re.sub(pat, rep, text)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--length-scale", default="1.0")
    ap.add_argument("--beats", default=os.path.join(HERE, "beats.json"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    beats = [b for s in json.load(open(a.beats))["scenes"] for b in s["beats"]]
    durations = {}
    for b in beats:
        wav = os.path.join(a.out, f"{b['id']}.wav")
        subprocess.run(["piper", "--model", a.model, "--length_scale", a.length_scale, "--sentence_silence", "0.25",
                        "--output_file", wav], input=spoken(b["text"]).encode(), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with wave.open(wav) as w:
            durations[b["id"]] = round(w.getnframes() / w.getframerate(), 3)
        print(f"{b['id']}: {durations[b['id']]:.1f}s")
    json.dump(durations, open(os.path.join(a.out, "durations.json"), "w"), indent=1)
    print(f"total {sum(durations.values()):.0f}s over {len(beats)} beats")


if __name__ == "__main__":
    main()

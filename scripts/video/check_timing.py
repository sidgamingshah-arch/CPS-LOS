#!/usr/bin/env python3
"""Flags dead air in a recording: each beat's on-camera time against its voice clip.

    python3 scripts/video/check_timing.py --rec <recorder out dir> --durations <vo/durations.json> [--slack 5]

A beat runs from its start to the next beat's start (the last one to the scene's end), counted in on-camera seconds
(the off-camera cuts removed, as the assembler removes them). A beat longer than its clip by more than --slack
seconds is silence on screen and is flagged, with the cuts it contains.
"""
import argparse
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rec", required=True)
    ap.add_argument("--durations", required=True)
    ap.add_argument("--slack", type=float, default=5.0)
    a = ap.parse_args()
    dur = json.load(open(a.durations))
    flagged = 0
    for sid in sorted(d for d in os.listdir(a.rec) if os.path.exists(os.path.join(a.rec, d, "scene.json"))):
        s = json.load(open(os.path.join(a.rec, sid, "scene.json")))
        start, cuts = s["start"], sorted(s["cuts"])

        def oc(t):
            return t - start - sum(min(t, y) - x for x, y in cuts if t > x)

        beats = s["beats"]
        total = oc(s["end"])
        print(f"{sid} {s['title']}: {total:.1f}s on camera{'  FAILED: ' + s['failed'] if s.get('failed') else ''}")
        for i, b in enumerate(beats):
            t0 = oc(b["t0"])
            t1 = oc(beats[i + 1]["t0"]) if i + 1 < len(beats) else total
            voice = dur.get(b["id"], 0)
            extra = (t1 - t0) - voice
            mark = "  <-- dead air" if extra > a.slack else ""
            flagged += bool(mark)
            print(f"   {b['id']:6} {t1 - t0:6.1f}s on camera  {voice:5.1f}s voice  {extra:+6.1f}s{mark}")
    print(f"{flagged} beat(s) with more than {a.slack:.0f}s of dead air")


if __name__ == "__main__":
    main()

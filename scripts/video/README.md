# Walkthrough video — how to rebuild it

The film is recorded from the live app, voiced, subtitled and assembled by these scripts. `D` is any scratch folder.

```bash
D=/tmp/helix-video; mkdir -p $D
python3 scripts/video/make_voice.py --model <piper voice .onnx> --out $D/vo          # 33 clips + durations.json
bash scripts/video/run_stack.sh $D/data $D/prompts.jsonl                           # stack on the scripted provider + Vite
python3 scripts/video/prepare_stack.py --data $D/data                              # extra personas, seeded book, tidy inbox
node scripts/video/record_video.mjs --out=$D/rec --durations=$D/vo/durations.json --docs=<dir of the case PDFs>
python3 scripts/video/check_timing.py --rec $D/rec --durations $D/vo/durations.json  # dead-air check
python3 scripts/video/assemble_video.py --rec $D/rec --vo $D/vo --out $D/helix-walkthrough.mp4   # + .srt beside it
```

- Narration: `beats.json` (read-along copy: `docs/demo-video-script.md`). Piper voice `en_US-lessac-high`.
- The AI answers come from `scripted_llm.py` / `scripted_answers.py`, an OpenAI-compatible provider whose answers are
  built only from each request's own facts; a live model's wording will differ.
- The recorder hides the demo mode bar and the demo / simulated chips, stops at the first failed scene (re-run from
  it with `--from=sN` only on a stack whose state allows it), and writes a review screenshot per beat.
